import asyncio
import logging
import math
import os
import json
import time
from datetime import datetime, timedelta
from core.api_client import IQClient
from core.config import Config
from models.states import AssetState, Phase
from typing import List, Dict, Optional

logger = logging.getLogger("rogerio_m5")

class M5Strategy:
    def __init__(self, client: IQClient, config: Config, estados_globais: Dict[str, AssetState]):
        self.client = client
        self.cfg = config
        self.estados_globais = estados_globais
        self._lock = asyncio.Lock()

    def _logger(self, ativo):
        return logging.getLogger(f"worker_{ativo}")

    def cor_da_vela(self, v: dict) -> tuple[str, bool, bool]:
        if not v or not isinstance(v, dict) or "close" not in v or "open" not in v:
            return "DESCONHECIDA ⚪", False, False
        if v["close"] > v["open"]: return "CALL 🟢", True, False
        if v["close"] < v["open"]: return "PUT  🔴", False, True
        return "DOJI ⚪", False, False

    def extrair_velas_bloco(self, velas: list[dict], agora: datetime, offset_minutos: int = 0, log=None, ativo_nome=None) -> tuple[dict, dict, dict]:
        if not velas: return None, None, None
        minuto_base = agora.minute - (agora.minute % 15)
        inicio_bloco = agora.replace(minute=minuto_base, second=0, microsecond=0) - timedelta(minutes=offset_minutos)
        t1 = int((inicio_bloco - timedelta(minutes=15)).timestamp())
        t2 = t1 + 300
        t3 = t1 + 600
        v1, v2, v3 = None, None, None
        
        info_log = []
        if ativo_nome:
            info_log.append(f"\n[{agora.strftime('%d/%m %H:%M:%S')}] --- ANÁLISE DE EXTRAÇÃO DE BLOCO (Offset: {offset_minutos}m) ---")
            info_log.append(f"🔎 [MATEMÁTICA] Hora Base do Cálculo: {agora.strftime('%H:%M:%S')}")
            info_log.append(f"🔎 [ALVOS] O robô PRECISA destas 3 velas exatas da corretora:")
            info_log.append(f"   -> T1: {t1} ({datetime.fromtimestamp(t1).strftime('%d/%m %H:%M:%S')})")
            info_log.append(f"   -> T2: {t2} ({datetime.fromtimestamp(t2).strftime('%d/%m %H:%M:%S')})")
            info_log.append(f"   -> T3: {t3} ({datetime.fromtimestamp(t3).strftime('%d/%m %H:%M:%S')})")
            info_log.append(f"📦 [DADOS CRUS] A corretora entregou {len(velas)} velas no total. Lendo as últimas:")
            for v in velas[-7:]: # Mostra as últimas 7 para amplo contexto
                ts_v = v.get('from', 0)
                hora_v = datetime.fromtimestamp(ts_v).strftime('%d/%m %H:%M:%S') if ts_v else 'N/A'
                match = " <--- ALVO ENCONTRADO!" if ts_v in [t1, t2, t3] else ""
                info_log.append(f"   -> T={ts_v} ({hora_v}) | O={v.get('open')} | C={v.get('close')}{match}")

        for v in velas:
            if v.get("from") == t1: v1 = v
            elif v.get("from") == t2: v2 = v
            elif v.get("from") == t3: v3 = v
            
        if ativo_nome:
            txt1, _, _ = self.cor_da_vela(v1) if v1 else ("N/A", False, False)
            txt2, _, _ = self.cor_da_vela(v2) if v2 else ("N/A", False, False)
            txt3, _, _ = self.cor_da_vela(v3) if v3 else ("N/A", False, False)
            
            info_log.append(f"✅ [RESULTADO FILTRADO E CORES]:")
            info_log.append(f"  V1: [{txt1}] {v1}")
            info_log.append(f"  V2: [{txt2}] {v2}")
            info_log.append(f"  V3: [{txt3}] {v3}")
            if not all([v1, v2, v3]):
                info_log.append("  -> ⚠️ FALTAM VELAS!")
                # --- FIX BUG #3: Diagnóstico de Drift de Clock ---
                # Se NENHUM alvo foi encontrado, indica possível dessincronização de relógio.
                # Loga o delta entre o timestamp alvo e o último timestamp recebido da corretora.
                if not any([v1, v2, v3]) and velas:
                    ultimo_ts_vela = velas[-1].get('from', 0)
                    delta_t1 = t1 - ultimo_ts_vela
                    info_log.append(f"  -> 🕐 [DRIFT DIAGNÓSTICO] Nenhum alvo encontrado! Delta T1 vs última vela: {delta_t1}s. Se positivo, relógio local está adiantado em relação à corretora.")
            info_log.append("---------------------------------------------------------")
            
            try:
                base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                logs_dir = os.path.join(base_dir, "logs")
                os.makedirs(logs_dir, exist_ok=True)
                nome_seguro = ativo_nome.replace('/', '_')
                leitura_file = os.path.join(logs_dir, f"leitura_{nome_seguro}.txt")
                with open(leitura_file, "a", encoding="utf-8") as f:
                    f.write("\n".join(info_log) + "\n")
            except Exception as e:
                logger.debug(f"Falha ao gravar log de leitura para {ativo_nome}: {e}")
            
            if log:
                log.info(f"🔍 [BLOCO] Extraídas: V1=[{txt1}] | V2=[{txt2}] | V3=[{txt3}]")
            
        return v1, v2, v3

    def checar_instabilidade(self, v1, v2, v3) -> bool:
        if not all([v1, v2, v3]): return False
        txt1, is_c1, is_p1 = self.cor_da_vela(v1)
        txt2, is_c2, is_p2 = self.cor_da_vela(v2)
        txt3, is_c3, is_p3 = self.cor_da_vela(v3)
        if "DOJI" in txt1 or "DOJI" in txt2: return False
        if is_c1 == is_c2: return False
        return (is_c1 and is_p2 and is_c3) or (is_p1 and is_c2 and is_p3)

    async def sincronizar_estado_inicial(self, estado: AssetState):
        log = self._logger(estado.nome)
        log.info(f"🔄 [{estado.nome}] Sincronizando...")
        estado.reset()
        
        if estado.em_lockdown:
            log.info(f"🔒 [{estado.nome}] Ativo em Lockdown. Sincronia pretérita abortada para forçar 2 ciclos reais.")
            estado.fase = Phase.IDLE
            return
            
        agora = self.client.get_now()
        async with self._lock:
            velas_list = await self.client.get_latest_candles(estado.nome, 35, real_time=False)
        if not velas_list: return

        v1, v2, v3 = self.extrair_velas_bloco(velas_list, agora, 0, log, estado.nome)
        v1v, v2v, v3v = self.extrair_velas_bloco(velas_list, agora, 15, log, estado.nome)
        v1v2, v2v2, v3v2 = self.extrair_velas_bloco(velas_list, agora, 30, log, estado.nome)

        # --- FIX BUG #2: GUARDA CONTRA VELAS FALTANTES NA SINCRONIZAÇÃO ---
        # checar_instabilidade(None, None, None) retorna False, que é indistinguível
        # de um bloco estável genuíno e causa saltos indevidos de fase (IDLE → INSTABILITY).
        # Com moedas recém-adicionadas, o stream ainda não estabilizou e gaps são frequentes.
        # IDLE é o único estado seguro quando o histórico está incompleto.
        if not all([v1, v2, v3]) or not all([v1v, v2v, v3v]) or not all([v1v2, v2v2, v3v2]):
            t1_ok = sum([v1 is not None, v2 is not None, v3 is not None])
            t2_ok = sum([v1v is not None, v2v is not None, v3v is not None])
            t3_ok = sum([v1v2 is not None, v2v2 is not None, v3v2 is not None])
            log.warning(
                f"⚠️ [{estado.nome}] Histórico incompleto para sincronia. "
                f"T-1: {t1_ok}/3 | T-2: {t2_ok}/3 | T-3: {t3_ok}/3 velas. "
                f"Forçando IDLE para aguardar ciclo real."
            )
            estado.fase = Phase.IDLE
            return

        # Histórico completo: marca o bloco atual como processado para evitar reprocessamento duplo no tick seguinte
        min_base = agora.minute - (agora.minute % 15)
        estado.ultimo_bloco_processado_min = min_base

        inst_t1 = self.checar_instabilidade(v1, v2, v3)
        inst_t2 = self.checar_instabilidade(v1v, v2v, v3v)
        inst_t3 = self.checar_instabilidade(v1v2, v2v2, v3v2)
        
        txt1, is_c1, is_p1 = self.cor_da_vela(v1); txt2, is_c2, is_p2 = self.cor_da_vela(v2); txt3, is_c3, is_p3 = self.cor_da_vela(v3)
        # FIX: Comparar strings de cor, não booleanos. (is_c1 == is_c2) falha pois False==False=True para duas PUTs.
        # PAR exige coincidência EXPLÍCITA de direção (ambas CALL ou ambas PUT), excluindo DOJI.
        cor1 = txt1.strip(); cor2 = txt2.strip(); cor3 = txt3.strip()
        par_t1 = ("DOJI" not in cor1 and "DOJI" not in cor2 and cor1 == cor2) or \
                 ("DOJI" not in cor2 and "DOJI" not in cor3 and cor2 == cor3)

        log.info(f"📊 [{estado.nome}] T-3:{inst_t3} | T-2:{inst_t2} | T-1:{inst_t1} (PAR:{par_t1})")

        if not inst_t3 and inst_t2 and par_t1 and not inst_t1:
            min_base = agora.minute - (agora.minute % 15)
            if agora.minute < min_base + 5:
                estado.fase = Phase.SNIPER
                estado.v7_from = int(agora.replace(minute=min_base, second=0, microsecond=0).timestamp())
                log.info(f"🎯 [{estado.nome}] Sniper Ativo via Sincronia.")
                return
        if not inst_t2 and inst_t1:
            estado.fase = Phase.PAIR; return
        if not inst_t1:
            estado.fase = Phase.INSTABILITY; return
        
        estado.fase = Phase.IDLE

    async def monitorar_ativo_v7(self, estado: AssetState, lockdown_global, ts_agora: float):
        agora = datetime.fromtimestamp(ts_agora)
        min_atual = agora.minute
        seg_atual = agora.second
        log = self._logger(estado.nome)

        if (min_atual % 15 == 0) and (2 <= seg_atual <= 55):
            min_base = min_atual - (min_atual % 15)
            if estado.ultimo_bloco_processado_min == min_base:
                return
            
            ultima_tent = getattr(estado, "ultima_tentativa_velas", 0)
            if ts_agora - ultima_tent < 5.0:
                return
            setattr(estado, "ultima_tentativa_velas", ts_agora)
            
            async with self._lock: 
                # Busca velas históricas (REST) para garantir que blocos fechados sejam encontrados mesmo com delay no stream
                velas = await self.client.get_latest_candles(estado.nome, 15, real_time=False)
            
            v1, v2, v3 = self.extrair_velas_bloco(velas, agora, 0, log, estado.nome)
            
            if not all([v1, v2, v3]):
                # Velas ainda não chegaram da corretora, tenta novamente no próximo loop (segundo)
                log.warning("⚠️ Aguardando velas chegarem da corretora...")
                return
                
            estado.ultimo_bloco_processado_min = min_base
            inst = self.checar_instabilidade(v1, v2, v3)
            
            txt1, is_c1, _ = self.cor_da_vela(v1); txt2, is_c2, _ = self.cor_da_vela(v2); txt3, is_c3, _ = self.cor_da_vela(v3)
            # FIX: Comparar strings de cor explicitamente, excluindo DOJIs.
            cor1 = txt1.strip(); cor2 = txt2.strip(); cor3 = txt3.strip()
            par = ("DOJI" not in cor1 and "DOJI" not in cor2 and cor1 == cor2) or \
                  ("DOJI" not in cor2 and "DOJI" not in cor3 and cor2 == cor3)
            
            log.info(f"🧬 [LÓGICA M5] Cores: V1=[{txt1}] | V2=[{txt2}] | V3=[{txt3}] => Instável? {inst} | Tem Par? {par}")
            
            # --- GATEKEEPER DE LOCKDOWN GLOBAL ---
            if lockdown_global.lockdown and not estado.em_lockdown:
                if estado.fase != Phase.IDLE:
                    estado.fase = Phase.IDLE
                    log.info("🛑 FSM Abortada e travada em IDLE devido ao Lockdown Global Ativo noutro ativo.")
                # Retorna silenciosamente nos próximos ticks para não causar jitter de log
                return
            
            if estado.fase == Phase.IDLE:
                if not inst:
                    if estado.em_lockdown:
                        estado.fase = Phase.IDLE_2; log.info("✅ Degrau 1 OK (Recuperação - Exigindo 2º Bloco Estável).")
                    else:
                        estado.fase = Phase.INSTABILITY; log.info("✅ Degrau 1 OK. Prontidão para Instabilidade.")
            
            elif estado.fase == Phase.IDLE_2:
                if not inst:
                    estado.fase = Phase.INSTABILITY; log.info("✅ Degrau 1.5 OK (2º Bloco Estável Confirmado). Prontidão para Instabilidade.")
                else:
                    estado.fase = Phase.IDLE; log.info("🔴 Esperava 2º Estável, mas veio Instável. Retornando a IDLE.")
            
            elif estado.fase == Phase.INSTABILITY:
                if inst:
                    estado.fase = Phase.PAIR; log.info("✅ Instabilidade (T-2) detectada. Avançando para buscar o Par (T-1).")
                else:
                    estado.fase = Phase.INSTABILITY; log.info("✅ Estabilidade contínua. Mantendo prontidão para Instabilidade.")
            
            elif estado.fase == Phase.PAIR:
                txt1, is_c1, _ = self.cor_da_vela(v1); txt2, is_c2, _ = self.cor_da_vela(v2); txt3, is_c3, _ = self.cor_da_vela(v3)
                # FIX: Mesma correção — comparar cores explicitamente, não booleanos.
                cor1 = txt1.strip(); cor2 = txt2.strip(); cor3 = txt3.strip()
                par = ("DOJI" not in cor1 and "DOJI" not in cor2 and cor1 == cor2) or \
                      ("DOJI" not in cor2 and "DOJI" not in cor3 and cor2 == cor3)
                if not inst and par:
                    estado.fase = Phase.SNIPER
                    estado.v7_from = int(agora.replace(second=0, microsecond=0).timestamp())
                    log.info(f"🎯 Degrau 3 OK. Sniper em :{min_atual+4:02d}")
                else: 
                    estado.reset()
                    log.info("🔴 Falha no T-1 (Faltou Par ou veio Instável). Retornando a IDLE.")
            return

        if estado.fase == Phase.SNIPER:
            v8_start_ts = estado.v7_from + 300
            target_ts = v8_start_ts - (1.0 - (self.client.ideal_trigger_ms / 1000.0))
            if ts_agora > v8_start_ts + 2: 
                log.warning(f"⏳ [SNIPER ABORTADO] Janela de disparo perdida (Atraso de processamento). TS Agora: {ts_agora:.1f}, Limite: {v8_start_ts + 2}")
                estado.reset(); return

            if ts_agora >= target_ts - 3.0:
                payout = self.client.get_payout(estado.nome)
                async with self._lock: velas = await self.client.get_latest_candles(estado.nome, 5)
                v7 = next((v for v in velas if v["from"] == estado.v7_from), (velas[-1] if velas else None))
                
                if not v7:
                    log.warning(f"⚠️ [SNIPER ABORTADO] Falha ao extrair vela V7 do cache para {estado.nome}. Cancelando entrada para evitar risco.")
                    estado.reset(); return
                
                txt_v7, is_call, _ = self.cor_da_vela(v7)
                direcao = "call" if is_call else "put"
                
                preco_open_v7 = v7.get('open', 0)
                
                # Busy Wait Exato
                while self.client.get_now_ts() < target_ts:
                    await asyncio.sleep(0)
                
                t_tiro = self.client.get_now_ts()
                
                # --- HFT ZERO-LATENCY CHECK (Trava de Último Milissegundo) ---
                # Acesso O(1) direto em memória sem invocar funções auxiliares
                res_velas = self.client.api.get_realtime_candles(estado.nome, 300)
                if res_velas:
                    v7_rt = res_velas.get(str(estado.v7_from)) or res_velas.get(estado.v7_from)
                    if v7_rt:
                        v7['close'] = v7_rt.get('close', v7.get('close', 0))
                
                preco_close_v7 = v7.get('close', 0)
                
                if preco_close_v7 == preco_open_v7:
                    log.info("⚪ 🚫 SNIPER ABORTADO OBRIGATORIAMENTE: A vela V7 fechou sem cor (DOJI ⚪). Retornando para IDLE.")
                    estado.reset(); return
                    
                direcao = "call" if preco_close_v7 > preco_open_v7 else "put"
                
                # Leitura NATIVA em memória C (Ultrarrápida)
                lock_global_ativo = lockdown_global.lockdown

                if lock_global_ativo and not estado.em_lockdown:
                    log.warning(f"🔒 [BLOQUEIO GLOBAL] Outro ativo em recuperação. Entrada de V8 suspensa em {estado.nome}.")
                    estado.reset()
                    return

                # Valor agressivo: usa a memória do último Gale se em Lockdown
                valor_v8_real = estado.valor_recuperacao if estado.em_lockdown else self.cfg.valor_inicial

                # Disparo REAL sempre, independentemente de Lockdown (Recuperação agressiva com capital real)
                if estado.em_lockdown:
                    log.info(f"🔒 [RECUPERAÇÃO REAL] Disparando V8 {direcao.upper()} com valor de socorro: ${valor_v8_real}")
                    
                log.info(f"🎯 Iniciando Task de disparo HFT para V8 em {estado.nome} -> {direcao.upper()}")
                asyncio.create_task(self._executar_ciclo_trade(estado, valor_v8_real, direcao, t_tiro, v7, lockdown_global, log))
                estado.reset()

    async def _executar_ciclo_trade(self, estado, valor, direcao, t_disparo, v7, lockdown_global, log):
        ativo = str(estado.nome).strip().upper()
        status, id_ordem = await self.client.buy(valor, ativo, direcao, 5)
        if not status:
            log.error(f"❌ FALHA NO DISPARO V8: A corretora recusou a ordem para {estado.nome}. Motivo: {id_ordem}")
            # HACK: Melhoria para contornar Rate Limit/Sincronia. Se falhar, reseta o estado e permite tentar na próxima janela.
            estado.reset()
            return
            
        preco_v7_open = v7.get('open', 0)
        preco_v7_close = v7.get('close', 0)
        log.info(f"🔥 DISPARO V8 {direcao.upper()} ${valor} | Exec: {(self.client.get_now_ts()-t_disparo)*1000:.1f}ms | Base V7(O:{preco_v7_open} C:{preco_v7_close})")
        
        v8_start_ts = v7["from"] + 300
        v9_start_ts = v8_start_ts + 300
        
        # Alvo de tempo exato para atirar o Gale V9 (frações de segundo antes da virada da vela)
        target_ts_v9 = v9_start_ts - (1.0 - (self.client.ideal_trigger_ms / 1000.0))
        
        # Tarefa em background para checar o resultado oficial da V8 na corretora sem travar o código
        check_v8_task = asyncio.create_task(self.client.check_win(id_ordem, valor))
        
        # --- HFT PRE-COMPUTATION (Cálculos antecipados para Zero Latency) ---
        valor_v9 = round(valor * 2.2, 2)
        pnl_antes = estado.pnl_acumulado - valor

        # Busy wait de altíssima precisão até o milissegundo do Gale
        while self.client.get_now_ts() < target_ts_v9:
            await asyncio.sleep(0)

        t_tiro_gale = self.client.get_now_ts()

        # Leitura da vela V8 em TEMPO REAL DIRETO DO SOCKET EM MEMÓRIA (0ms delay de rede)
        res_velas = self.client.api.get_realtime_candles(estado.nome, 300)
        v8 = None
        if res_velas:
            # Extração atômica via hash map C do Python
            v8 = res_velas.get(str(v8_start_ts)) or res_velas.get(v8_start_ts)

        if not v8:
            log.warning("⚠️ Vela V8 não encontrada no stream. Aguardando resultado oficial da corretora...")
            lucro = await check_v8_task
            await self._processar_resultado(estado, lucro, valor, direcao, v8_start_ts, lockdown_global, log)
            return

        is_c8 = v8.get('close', 0) > v8.get('open', 0)
        is_p8 = v8.get('close', 0) < v8.get('open', 0)

        # Lógica Preditiva ultraleve
        venceu_grafico = (direcao == "call" and is_c8) or (direcao == "put" and is_p8)
        empate_grafico = not is_c8 and not is_p8

        if venceu_grafico or empate_grafico:
            log.info(f"⏳ V8 aparentemente a nosso favor (O:{v8.get('open')} C:{v8.get('close')}). Aguardando liquidação oficial...")
            lucro = await check_v8_task
            await self._processar_resultado(estado, lucro, valor, direcao, v8_start_ts, lockdown_global, log)
            return

        # --- LOSS DETECTADO LOCALMENTE -> DISPARO HFT IMEDIATO (Zero I/O overhead) ---
        direcao_v9 = "call" if is_c8 else "put"

        # DISPARO ANTES DE QUALQUER LOGGER OU MENSAGEM NO DISCO!
        status_mg, id_mg = await self.client.buy(valor_v9, ativo, direcao_v9, 5)

        # Só agora as mensagens de disco (Lentas) podem ser executadas
        log.warning(f"🔴 LOSS V8 Preditivo Detectado (O:{v8.get('open')} C:{v8.get('close')}). Disparando Gale V9 instantâneo!")
        if status_mg:
            log.info(f"🔥 DISPARO V9 {direcao_v9.upper()} ${valor_v9} | Exec: {(self.client.get_now_ts()-t_tiro_gale)*1000:.1f}ms")
        else:
            log.error("❌ Falha no disparo V9. Iniciando Trincheira de Validação...")
            id_fantasma = await self.client.recover_lost_order(estado.nome, valor_v9, direcao_v9, t_tiro_gale)
            if id_fantasma:
                log.warning(f"🛡️ Ordem fantasma da V9 recuperada (ID:{id_fantasma})! Seguindo fluxo de lucro.")
                status_mg = True
                id_mg = id_fantasma
            else:
                log.error("❌ Ordem fantasma não encontrada. Falha definitiva no Gale V9.")

        # Agora o robô aguarda os resultados oficiais com calma, em background
        lucro_v8 = await check_v8_task
        lucro_v9 = await self.client.check_win(id_mg, valor_v9) if status_mg else -valor_v9

        # Tratamento de anomalias da corretora (Delay de gap que nos deu Win oficial na V8)
        if lucro_v8 > 0:
            log.warning(f"⚠️ Correção: A corretora deu WIN na V8 oficial (Gap/Delay)! Somando lucros.")
            estado.pnl_acumulado += lucro_v8
            if lucro_v9 > 0: estado.pnl_acumulado += lucro_v9
            else: estado.pnl_acumulado -= valor_v9 # Perdemos o Gale que não devia ter sido disparado
            if estado.em_lockdown:
                estado.recuperacao_pendente -= lucro_v8
                if lucro_v9 > 0: estado.recuperacao_pendente -= lucro_v9
                if estado.recuperacao_pendente <= 0.01:
                    estado.liberar_lockdown()
                    log.info(f"🔓 [LOCKDOWN LIBERADO] Prejuízo do {estado.nome} 100% recuperado. Aguardando Master Mind liberar o Global.")
                else:
                    log.info(f"🛡️ [LOCKDOWN] Recuperação parcial. Faltam ${estado.recuperacao_pendente:.2f} para liberar.")
        else:
            if lucro_v9 > 0:
                log.info(f"✅ WIN MG V9! +${lucro_v9 - valor:.2f}")
                estado.pnl_acumulado += (lucro_v9 - valor)
                if estado.em_lockdown:
                    estado.recuperacao_pendente -= (lucro_v9 - valor)
                    if estado.recuperacao_pendente <= 0.01:
                        estado.liberar_lockdown()
                        log.info(f"🔓 [LOCKDOWN LIBERADO] Prejuízo do {estado.nome} 100% recuperado. Aguardando Master Mind liberar o Global.")
                    else:
                        log.info(f"🛡️ [LOCKDOWN] Recuperação parcial. Faltam ${estado.recuperacao_pendente:.2f} para liberar.")
            else:
                perda_total = valor + valor_v9
                log.error(f"🚨 LOCKDOWN ATIVADO. Prejuízo Total: -${perda_total:.2f}")
                estado.pnl_acumulado -= perda_total

                # Se já estava em lockdown, soma a perda nova na pendência, senão inicia nova.
                nova_pendencia = estado.recuperacao_pendente + perda_total if estado.em_lockdown else perda_total
                estado.ativar_lockdown(pnl_antes, valor_v9, nova_pendencia)
                lockdown_global.lockdown = True

        estado.reset()

    async def _processar_resultado(self, estado, lucro, valor_v8, direcao_v8, t8_ts, lockdown_global, log):
        # Esta função agora só é executada se NÃO disparamos o Gale Preditivo e o resultado for processado normalmente
        if lucro > 0:
            log.info(f"✅ WIN V8! +${lucro:.2f}")
            estado.pnl_acumulado += lucro
            if estado.em_lockdown:
                estado.recuperacao_pendente -= lucro
                if estado.recuperacao_pendente <= 0.01:
                    estado.liberar_lockdown()
                    log.info(f"🔓 [LOCKDOWN LIBERADO] P&L do {estado.nome} recuperado. Aguardando Master Mind liberar o Global.")
                else:
                    log.info(f"🛡️ [LOCKDOWN] Recuperação parcial. Faltam ${estado.recuperacao_pendente:.2f} para liberar.")
            estado.reset()
            return

        # Se chegou aqui perdendo (sem o APG), o tempo de Gale já passou. Aceita a perda para não atirar atrasado.
        log.error(f"🚨 LOSS V8 Oficial Tardio. Atraso evitou o Gale V9 com segurança. Computando prejuízo: -${valor_v8:.2f}")
        pnl_antes = estado.pnl_acumulado - valor_v8
        valor_v9 = round(valor_v8 * 2.2, 2)
        estado.pnl_acumulado -= valor_v8
        nova_pendencia = estado.recuperacao_pendente + valor_v8 if estado.em_lockdown else valor_v8
        estado.ativar_lockdown(pnl_antes, valor_v9, nova_pendencia)
        lockdown_global.lockdown = True
        estado.reset()
