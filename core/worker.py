import asyncio
import sys
import os
import math
import time
import traceback
from datetime import datetime
from core.api_client import IQClient
from core.config import Config
from core.lockdown_bus import LockdownBus
from models.states import AssetState, Phase
from strategies.m5_institutional import M5Strategy
from utils.logger import setup_logger

def run_worker(ativo, email, senha, conta, valor_inicial, status_dict, meta, stop, proxy=None):
    """
    WORKER v7.4: LockdownBus (Shared Memory) + Fail-Fast Dead Letter Handler + Proxy por worker.
    """
    # Inicializa o Logger exclusivo deste ativo
    nome_seguro = ativo.replace('/', '_')
    log_file = os.path.join("logs", f"log_{nome_seguro}.txt")
    log = setup_logger(f"worker_{ativo}", log_file)

    # Abre o LockdownBus (shared memory criada pelo master em main.py)
    bus = LockdownBus(create=False)

    async def _bridge_stop(mp_stop, async_stop):
        """Polls the multiprocessing.Event and bridges it to the asyncio.Event."""
        while not mp_stop.is_set():
            await asyncio.sleep(0.5)
        async_stop.set()

    async def worker_loop():
        client = IQClient(email, senha, conta, proxy_config=proxy)
        if not await client.connect(status_dict_ref=status_dict, ativo_name=ativo):
            return

        payout_min = float(status_dict.get("payout_minimo", 0.86))
        cfg = Config(
            email=email,
            senha=senha,
            tipo_conta=conta,
            valor_inicial=valor_inicial,
            payout_minimo=payout_min
        )
        estado = AssetState(nome=ativo)
        
        # --- REIDRATAÇÃO VIA RAM ---
        dados_antigos = status_dict.get(ativo, {})
        if dados_antigos:
            estado.reidratar(dados_antigos)

        status_dict[ativo] = {"pnl": estado.pnl_acumulado, "fase": estado.fase.name, "lockdown": estado.em_lockdown}

        strategy = M5Strategy(client, cfg, {ativo: estado})
        
        # --- VALIDAÇÃO DE TEMPO DA V8 ---
        ts_agora = client.get_now_ts()
        if estado.fase == Phase.SNIPER:
            v8_start_ts = estado.v7_from + 300
            if ts_agora > v8_start_ts:
                estado.reset()
                await strategy.sincronizar_estado_inicial(estado)
            else:
                pass
        else:
            await strategy.sincronizar_estado_inicial(estado)
        
        # Inicia o stream de velas em tempo real com verificação
        if not await client.start_candles_stream([ativo]):
            log.error(f"🚫 [STREAM] Falha ao assinar stream de velas para {ativo}")
            status_dict[ativo] = {
                "fase": "FALHA_INICIALIZACAO",
                "pnl": estado.pnl_acumulado,
                "lockdown": estado.em_lockdown,
                "heartbeat": time.time()
            }
            return

        stop_event = asyncio.Event()
        last_status_update = 0.0

        # Bridge: conecta o multiprocessing.Event ao asyncio.Event para graceful shutdown
        bridge_task = asyncio.create_task(_bridge_stop(stop, stop_event))

        try:
            while not stop_event.is_set():
                try:
                    ts_agora = client.get_now_ts()
                    
                    # --- RESILIÊNCIA DE REDE ---
                    if getattr(client, 'needs_resync', False):
                        client.needs_resync = False
                        await strategy.sincronizar_estado_inicial(estado)
                    
                    # Executa monitoramento (passa o bus no lugar do lockdown_global antigo).
                    await strategy.monitorar_ativo_v7(estado, bus, ts_agora)
                    
                    # --- UI REFRESH OTIMIZADO (1x por segundo) ---
                    if ts_agora - last_status_update > 1.0:
                        # Garante que apenas membros válidos do enum Phase são persistidos (Anti-RISCO-05)
                        fase_name = estado.fase.name if isinstance(estado.fase, Phase) else "IDLE"
                        status_dict[ativo] = {
                            "pnl": round(estado.pnl_acumulado, 2),
                            "pnl_virtual": round(estado.pnl_virtual_acumulado, 2),
                            "fase": fase_name,
                            "lockdown": estado.em_lockdown,
                            "pnl_alvo": round(estado.pnl_alvo, 2),
                            "recuperacao_pendente": round(getattr(estado, 'recuperacao_pendente', 0.0), 2),
                            "valor_recuperacao": round(estado.valor_recuperacao, 2),
                            "heartbeat": time.time(),
                            "v7_from": estado.v7_from,
                            "virtual_dir": estado.virtual_dir,
                            "virtual_start_ts": estado.virtual_start_ts,
                            "circuit": estado.circuit.name,
                            "half_open_count": estado.half_open_count,
                            "is_virtual_gale": estado.is_virtual_gale
                        }
                        last_status_update = ts_agora

                    # Yield adaptativo
                    await asyncio.sleep(0.5 if estado.fase != Phase.SNIPER else 0.001)
                    
                except Exception as exc:
                    # --- FAIL-FAST DEAD LETTER HANDLER (Padrão Two Sigma / Virtu) ---
                    # Nunca engolir exceções silenciosamente em sistemas HFT.
                    # O contexto completo é preservado para auditoria pós-sessão.
                    fase_atual = estado.fase.name if estado and isinstance(estado.fase, Phase) else "UNKNOWN"
                    log.error(
                        f"💀 [DEAD LETTER] Exceção não tratada | "
                        f"Fase: {fase_atual} | Tipo: {type(exc).__name__} | Msg: {exc}"
                    )
                    log.debug(f"📋 [STACK TRACE]\n{traceback.format_exc()}")

                    # Fail-Safe: Exceções de estado corrompido acionam reset defensivo
                    if isinstance(exc, (AttributeError, KeyError, TypeError)):
                        log.warning("⚠️ [FAIL-SAFE] Estado potencialmente corrompido detectado. Resetando para IDLE.")
                        try:
                            estado.reset()
                        except Exception:
                            pass  # Se o próprio reset falhar, continua o backoff abaixo

                    await asyncio.sleep(1)

        finally:
            # Cancela a bridge task no cleanup para evitar leak de coroutines
            bridge_task.cancel()
            try:
                await bridge_task
            except asyncio.CancelledError:
                pass

    try:
        asyncio.run(worker_loop())
    except Exception as e:
        log.critical(f"💀 Erro fatal no loop de execução do worker: {e}\n{traceback.format_exc()}")
        status_dict[ativo] = {
            "pnl": 0.0,
            "fase": "FALHA_INICIALIZACAO",
            "lockdown": False,
            "heartbeat": time.time()
        }
    finally:
        # Fecha o handle local do bus (sem destruir o bloco — isso é tarefa do master)
        bus.close()

if __name__ == "__main__":
    pass
