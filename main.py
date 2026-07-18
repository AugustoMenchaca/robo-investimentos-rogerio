import asyncio
import getpass
import logging
import sys
sys.stdout.reconfigure(encoding='utf-8')
import os
import time
import multiprocessing
import datetime
from core.api_client import IQClient
from core.worker import run_worker
from core.lockdown_bus import LockdownBus
import core.auth_manager as auth_manager
from core.auth_manager import load_proxies, get_proxy_for_worker
from core.config import Config

logger = logging.getLogger(__name__)

# --- ANSI COLORS ---
class C:
    CYAN = '\033[96m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    RED = '\033[91m'
    BOLD = '\033[1m'
    RESET = '\033[0m'
    BLUE = '\033[94m'

def limpar_terminal():
    if os.name == 'nt':
        os.system('') # Enable ANSI in Windows cmd
        os.system('cls')
    else:
        os.system('clear')

async def main():
    limpar_terminal()
    agora = datetime.datetime.now()
    limite = datetime.datetime(2026, 12, 31)
    if agora > limite:
        print(f"{C.RED}LICENÇA DE TESTE EXPIRADA ({limite.strftime('%d/%m/%Y')})! Entre em contato.{C.RESET}")
        sys.exit(1)

    print(f"{C.CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━{C.RESET}")
    print(f" {C.BOLD}ROGÉRIO M5 HFT ALGORITHMIC TRADING SYSTEM v3.0{C.RESET}")
    print(f" Status: {C.YELLOW}TESTE (Expira em {limite.strftime('%d/%m/%Y')}){C.RESET}")
    print(f"{C.CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━{C.RESET}\n")

    settings = auth_manager.load_settings()
    proxies_list = load_proxies() if settings else []
    email, senha, tipo_conta = None, None, None
    ativos_escolhidos, valor_base, meta_lucro, stop_loss = [], 2.0, 20.0, 30.0
    usar_login_salvo = False
    usar_carteira_salva = False

    # --- ETAPA 1: LOGIN (E-MAIL E SENHA) ---
    print(f"{C.BLUE}{C.BOLD}:: [1/3] AUTENTICAÇÃO DO SISTEMA ::{C.RESET}")
    if settings and "email" in settings:
        escolha = input(f" 💾 Credenciais de {C.BOLD}{settings['email']}{C.RESET} encontradas. Usar? [S/n]: ").strip().lower()
        if escolha != 'n':
            email = settings['email']
            senha = auth_manager.decode_password(settings['senha_b64'])
            usar_login_salvo = True
    
    if not email:
        email = input(" 📧 E-mail: ").strip()
        senha = getpass.getpass(" 🔑 Senha: ").strip()

    # --- ETAPA 2: CARTEIRA (CONTA, ATIVOS E VALORES) ---
    print(f"\n{C.BLUE}{C.BOLD}:: [2/3] CONFIGURAÇÃO DE OPERAÇÃO ::{C.RESET}")
    if settings and usar_login_salvo:
        msg = f" 💾 Carregar última configuração de Carteira ({C.BOLD}{settings['tipo_conta']}{C.RESET}, {len(settings.get('ativos', []))} ativos)? [S/n]: "
        escolha = input(msg).strip().lower()
        if escolha != 'n':
            tipo_conta = settings['tipo_conta']
            ativos_escolhidos = settings.get('ativos', [])
            valor_base = float(settings.get('valor_base', 2.0))
            meta_lucro = float(settings.get('meta_lucro', 20.0))
            stop_loss = float(settings.get('stop_loss', 30.0))
            usar_carteira_salva = True

    if not tipo_conta:
        escolha = input(f" 📊 [{C.YELLOW}1{C.RESET}] Treinamento  [{C.YELLOW}2{C.RESET}] Real → ").strip()
        tipo_conta = "REAL" if escolha == "2" else "PRACTICE"
    
    client = IQClient(email, senha, tipo_conta)
    print(f"\n 🔌 {C.YELLOW}Validando conexão de alta frequência...{C.RESET}")
    if not await client.connect():
        print(f" {C.RED}❌ Erro ao conectar. Verifique suas credenciais.{C.RESET}")
        return

    saldo = await client._run_in_executor(client.api.get_balance)
    print(f" 💰 Saldo Atual ({C.BOLD}{tipo_conta}{C.RESET}): {C.GREEN}${saldo:.2f}{C.RESET}")

    cfg = Config()
    if settings:
        cfg.payout_minimo = float(settings.get("payout_minimo", cfg.payout_minimo))

    if not usar_carteira_salva:
        print(f"\n 📈 {C.YELLOW}Sincronizando Mercado (Motor de Descoberta v4.0)...{C.RESET}")
        
        # Aguarda a API popular o cache de payouts
        for _ in range(15):
            if any("-OTC" in k for k in client.payouts_cache.keys()): break
            await asyncio.sleep(1)
        
        # --- DESCOBERTA DINÂMICA TOTAL (Triple Check Anti-Fantasmas) ---
        ativos_disponiveis = await client.get_valid_otc_assets(min_payout=cfg.payout_minimo)
        
        if not ativos_disponiveis:
            print(f" {C.RED}❌ ERRO FATAL: Nenhum ativo OTC operável detectado na corretora agora.{C.RESET}")
            print(f" {C.YELLOW}💡 Verifique se o mercado OTC está aberto ou sua conexão.{C.RESET}")
            return

        print(f"\n{C.BOLD} 📈 ATIVOS OTC 100% VALIDADOS PARA HFT ({len(ativos_disponiveis)}):{C.RESET}")
        for i, nome in enumerate(ativos_disponiveis, 1):
            payout = client.get_payout(nome)
            payout_txt = f"{C.GREEN}[{int(payout*100)}%]{C.RESET}"
            print(f" {i:2d}. {nome:15s} {payout_txt:10s}", end=" | " if i % 3 != 0 else "\n")
        
        # --- LOOP DE SELEÇÃO RIGOROSO ---
        while True:
            print(f"\n\n {C.CYAN}Modo de Seleção:{C.RESET}")
            print(f" [{C.YELLOW}A{C.RESET}] Automático (Todos os {len(ativos_disponiveis)} ativos)")
            print(f" [{C.YELLOW}ID{C.RESET}] Manual (ex: 1,3,5)")
            print(f" [{C.YELLOW}S{C.RESET}] Sair")
            
            txt = input(f"\n 🎯 Escolha: ").strip().upper()
            
            if txt == "S":
                print(f"\n {C.YELLOW}🛑 Sistema encerrado pelo usuário.{C.RESET}")
                return

            if txt == "A":
                ativos_escolhidos = ativos_disponiveis
                print(f" ✅ {C.GREEN}Seleção automática ativada: {len(ativos_escolhidos)} ativos.{C.RESET}")
                break

            if not txt:
                print(f" {C.RED}⚠️ Erro: Seleção vazia.{C.RESET}")
                continue

            try:
                indices = [int(x.strip()) - 1 for x in txt.split(",")]
                if any(i < 0 or i >= len(ativos_disponiveis) for i in indices):
                    print(f" {C.RED}❌ Erro: IDs fora da lista.{C.RESET}")
                    continue
                
                ativos_escolhidos = [ativos_disponiveis[i] for i in indices]
                break
                
            except ValueError:
                print(f" {C.RED}❌ Erro: Formato inválido.{C.RESET}")
                continue

        valor_base = float(input(f" 💵 Valor entrada (padrão {C.BOLD}2.0{C.RESET}): ").strip() or "2.0")
        meta_lucro = float(input(f" 🏆 Meta Lucro ($): ").strip() or "20.0")
        stop_loss = float(input(f" 🛑 Stop Loss ($): ").strip() or "30.0")
        
        salvar = input(f"\n 💾 Salvar credenciais e esta configuração como Padrão? [S/n]: ").strip().lower()
        if salvar != 'n':
            auth_manager.save_settings(
                email, auth_manager.encode_password(senha), tipo_conta, 
                ativos_escolhidos, valor_base, meta_lucro, stop_loss,
                auto_login=False
            )

    # --- VALIDAÇÃO UNIFICADA DOS ATIVOS ESCOLHIDOS ---
    print(f"\n 🛡️ {C.YELLOW}Realizando Health Check nos {len(ativos_escolhidos)} ativos escolhidos...{C.RESET}")

    # Aguarda a API popular o cache de payouts
    for _ in range(15):
        if any("-OTC" in k for k in client.payouts_cache.keys()): break
        await asyncio.sleep(1)

    ativos_antes_validacao = len(ativos_escolhidos)
    ativos_escolhidos = await client.get_valid_otc_assets(min_payout=cfg.payout_minimo, ativos_alvo=ativos_escolhidos)

    if not ativos_escolhidos:
        print(f" {C.RED}❌ ERRO FATAL: Nenhum dos ativos escolhidos está operável no momento (mercado fechado ou sem liquidez).{C.RESET}")
        return

    if len(ativos_escolhidos) < ativos_antes_validacao:
        print(f" ⚠️ {C.YELLOW}Atenção: Apenas {len(ativos_escolhidos)} dos {ativos_antes_validacao} ativos estão vivos. Os mortos foram removidos.{C.RESET}")
    else:
        print(f" ✅ {C.GREEN}Todos os ativos escolhidos passaram no Health Check!{C.RESET}")

    # --- SHARED MEMORY LOCKDOWN BUS (Hudson River Trading Pattern) ---
    # Substitui multiprocessing.Manager (500µs-2ms) por shared_memory (<100ns)
    bus = LockdownBus(create=True)
    manager = multiprocessing.Manager()
    status_dict = manager.dict()

    for ativo in ativos_escolhidos:
        nome_seguro = ativo.replace('/', '_')
        log_file = os.path.join("logs", f"log_{nome_seguro}.txt")
        if os.path.exists(log_file):
            try: os.remove(log_file)
            except Exception as e:
                logger.debug(f"[LOG_CLEANUP] Falha ao remover {log_file}: {e}")
                pass
        status_dict[ativo] = {"fase": "INICIALIZANDO", "pnl": 0.0, "lockdown": False}

    print(f"\n{C.BLUE}{C.BOLD}:: [3/3] INICIALIZAÇÃO DO MOTOR HFT ::{C.RESET}")
    print(f" 🚀 Disparando {C.BOLD}{len(ativos_escolhidos)}{C.RESET} robôs de alta performance...")
    print(f" ⏳ Aguarde o escalonamento estratégico (Anti-Rate Limit)...")
    
    status_dict["payout_minimo"] = cfg.payout_minimo

    processos = []
    stop_events = []
    spawn_times = {}
    restarts_count = {}
    MAX_RESTARTS = 3

    for i, ativo in enumerate(ativos_escolhidos):
        spawn_times[ativo] = time.time()
        restarts_count[ativo] = 0
        # Escalonamento (Staggering): 4s é o tempo ideal para o socket 'esquentar'
        if i > 0:
            await asyncio.sleep(4)

        proxy = get_proxy_for_worker(i)
        stop_event = multiprocessing.Event()
        p = multiprocessing.Process(
            target=run_worker,
            # Passa stop_event no 8º argumento para o controle de graceful shutdown
            args=(ativo, email, senha, tipo_conta, valor_base, status_dict, meta_lucro, stop_event, proxy),
            daemon=True
        )
        p.start()
        processos.append(p)
        stop_events.append(stop_event)
        print(f"   ✅ Ativo {C.CYAN}{ativo:15s}{C.RESET} conectado e em leitura.")
        if proxy:
            print(f"      🌐 Proxy: {C.YELLOW}{proxy['host']}:{proxy['port']}{C.RESET}")

    try:
        last_watchdog_spawn = 0.0
        while True:
            pnl_total = 0.0
            qualquer_em_lockdown = False
            # Lê o lockdown global via Shared Memory (<100ns vs 500µs+ do Manager)
            lock_global_ativo = bus.lockdown
            linhas_painel = []
            
            for i, ativo in enumerate(ativos_escolhidos):
                data = status_dict.get(ativo, {})
                fase = data.get("fase", "INICIALIZANDO")
                pnl_ativo = data.get("pnl", 0.0)
                lock_ativo = data.get("lockdown", False)
                if lock_ativo:
                    qualquer_em_lockdown = True
                heartbeat = data.get("heartbeat", time.time())
                
                limite_heartbeat = 300 if fase in ("RECONECTANDO", "AGUARDANDO REDE") else 60

                is_dead = not processos[i].is_alive()
                is_heartbeat_dead = (fase != "INICIALIZANDO" and (time.time() - heartbeat > limite_heartbeat))
                is_stuck_initializing = (fase == "INICIALIZANDO" and (time.time() - spawn_times.get(ativo, time.time()) > 45.0))

                if fase != "FALHA_FATAL" and (is_dead or is_heartbeat_dead or is_stuck_initializing):
                    if restarts_count.get(ativo, 0) >= MAX_RESTARTS:
                        status_dict[ativo] = {
                            "fase": "FALHA_FATAL",
                            "pnl": pnl_ativo,
                            "lockdown": lock_ativo,
                            "heartbeat": time.time()
                        }
                        logger.error(f"❌ [WATCHDOG] Ativo {ativo} atingiu o limite de {MAX_RESTARTS} tentativas e foi suspenso.")
                    else:
                        if time.time() - last_watchdog_spawn > 5.0:
                            if processos[i].is_alive():
                                stop_events[i].set()
                                processos[i].terminate()
                                processos[i].join()
                            
                            proxy = get_proxy_for_worker(i)
                            stop_event = multiprocessing.Event()
                            p = multiprocessing.Process(
                                target=run_worker,
                                args=(ativo, email, senha, tipo_conta, valor_base, status_dict, meta_lucro, stop_event, proxy),
                                daemon=True
                            )
                            p.start()
                            processos[i] = p
                            stop_events[i] = stop_event
                            status_dict[ativo] = {"fase": "RECONECTANDO", "pnl": pnl_ativo, "lockdown": lock_ativo, "heartbeat": time.time()}
                            spawn_times[ativo] = time.time()
                            restarts_count[ativo] = restarts_count.get(ativo, 0) + 1
                            last_watchdog_spawn = time.time()
                
                if fase == "FALHA_FATAL":
                    lock_icon = f"{C.RED}❌{C.RESET}"
                    fase_color = C.RED
                elif "RECONECTANDO" in fase:
                    lock_icon = f"{C.YELLOW}⚠{C.RESET}"
                    fase_color = C.YELLOW
                else:
                    if lock_ativo:
                        lock_icon = f"{C.RED}🔒{C.RESET}"
                        fase_color = C.RED
                    else:
                        lock_icon = f"{C.GREEN}⚡{C.RESET}"
                        fase_color = C.CYAN
                
                pnl_str = f"+${pnl_ativo:.2f}" if pnl_ativo > 0 else (f"-${abs(pnl_ativo):.2f}" if pnl_ativo < 0 else "$0.00")
                pnl_color = C.GREEN if pnl_ativo > 0 else (C.RED if pnl_ativo < 0 else C.RESET)
                
                linhas_painel.append(f"  {lock_icon}   {C.BOLD}{ativo:<13}{C.RESET} {fase_color}{fase:<25}{C.RESET} {pnl_color}{pnl_str:>12}{C.RESET}")
                pnl_total += pnl_ativo

            # --- MASTER MIND LOCKDOWN RELEASE ---
            if not qualquer_em_lockdown and lock_global_ativo:
                bus.lockdown = False
                lock_global_ativo = False

            limpar_terminal()
            print(f"{C.CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━{C.RESET}")
            
            p_str = f"+${pnl_total:.2f}" if pnl_total > 0 else (f"-${abs(pnl_total):.2f}" if pnl_total < 0 else "$0.00")
            p_clr = C.GREEN if pnl_total > 0 else (C.RED if pnl_total < 0 else C.RESET)
            
            print(f" {C.BOLD}MASTER MIND CORE v3.0{C.RESET} | P&L GLOBAL: {p_clr}{C.BOLD}{p_str}{C.RESET}")
            
            lock_color = C.RED if lock_global_ativo else C.GREEN
            lock_text = "ATIVO (Recuperação Real)" if lock_global_ativo else "INATIVO"
            print(f" {C.BOLD}ALVOS{C.RESET} | Meta: {C.GREEN}${meta_lucro}{C.RESET} | Stop: {C.RED}-${stop_loss}{C.RESET} | LOCKDOWN: {lock_color}{lock_text}{C.RESET}")
            print(f"{C.CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━{C.RESET}")
            
            print(f"  {C.BOLD}{'ST':<4} {'ATIVO':<13} {'FASE OPERACIONAL':<25} {'P&L DA SESSÃO':>12}{C.RESET}")
            print(f"{C.CYAN}─────────────────────────────────────────────────────────────────────────────{C.RESET}")
            for linha in linhas_painel: print(linha)
            print(f"{C.CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━{C.RESET}")
            print(f" {C.YELLOW}Logs gravados localmente. Pressione [CTRL+C] para abortar a sessão.{C.RESET}")

            if pnl_total >= meta_lucro:
                print(f"\n{C.GREEN}{C.BOLD}🏆 META ALCANÇADA! Lucro: ${pnl_total:.2f}{C.RESET}")
                break
            if pnl_total <= -stop_loss:
                print(f"\n{C.RED}{C.BOLD}🛑 STOP LOSS ATINGIDO! Perda: ${pnl_total:.2f}{C.RESET}")
                break

            if datetime.datetime.now() > limite:
                print(f"\n{C.RED}{C.BOLD}🛑 LICENÇA DE TESTE EXPIRADA! O robô será encerrado.{C.RESET}")
                break

            await asyncio.sleep(1)
            
    except KeyboardInterrupt:
        print(f"\n{C.YELLOW}🛑 Encerrando sistema em segurança...{C.RESET}")
    finally:
        # Envia sinal de graceful shutdown para os workers
        for stop_event in stop_events:
            try: stop_event.set()
            except: pass
        
        # Aguarda brevemente para que os workers finalizem em segurança e limpa o resto
        await asyncio.sleep(0.5)
        for p in processos:
            try:
                if p.is_alive(): p.terminate()
                p.join()
            except Exception as e:
                logger.warning(f"[SHUTDOWN] Falha ao terminar processo: {e}")
                pass
        # Libera o bloco de Shared Memory (apenas o master deve fazer isso)
        bus.cleanup()
        print(f" {C.GREEN}✅ Todos os processos foram desligados.{C.RESET}")
        try:
            from utils.relatorio import gerar_relatorio
            gerar_relatorio(ativos_escolhidos)
        except Exception as e:
            logger.warning(f"[RELATORIO] Falha ao gerar relatório final: {e}")
            pass

if __name__ == "__main__":
    multiprocessing.freeze_support()
    asyncio.run(main())
