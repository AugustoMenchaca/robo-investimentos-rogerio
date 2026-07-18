"""
agents/rogerio_observer.py
===========================
Agente Observador Analítico — Rogério M5 HFT v3.1.0

Filosofia: Pensamento PURAMENTE analítico.
  - Não interfere na lógica do robô.
  - Lança o main.py como subprocess e alimenta os prompts automaticamente
    usando as configurações salvas (settings.json).
  - Monitora os arquivos de log em tempo real (tail + parse).
  - Classifica cada evento por categoria e severidade.
  - Ao encerrar (CTRL+C ou meta/stop), imprime relatório diagnóstico final.

Uso:
    cd C:\\Users\\augus\\Projetos\\ProjetoRoboInvestimentos
    python agents/rogerio_observer.py

Pré-requisito: settings.json presente (rode main.py uma vez para salvar).
"""

import asyncio
import os
import sys
import json
import re
import time
import subprocess
import threading
import signal
from datetime import datetime
from pathlib import Path
from dataclasses import dataclass, field
from collections import defaultdict
from typing import Dict, List, Optional
from enum import Enum

# === CWD → ROOT do projeto ===
ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except AttributeError:
        pass

# ─────────────────────────────────────────────
# ANSI
# ─────────────────────────────────────────────
class C:
    CYAN    = '\033[96m'
    GREEN   = '\033[92m'
    YELLOW  = '\033[93m'
    RED     = '\033[91m'
    BOLD    = '\033[1m'
    DIM     = '\033[2m'
    RESET   = '\033[0m'
    BLUE    = '\033[94m'
    MAGENTA = '\033[95m'
    WHITE   = '\033[97m'

# ─────────────────────────────────────────────
# TAXONOMIA DE EVENTOS
# ─────────────────────────────────────────────

class Sev(Enum):
    DEBUG   = 0
    INFO    = 1
    WARN    = 2
    ERROR   = 3
    FATAL   = 4

# (padrão regex, categoria, severidade)
REGRAS: List[tuple] = [
    # FATAIS
    (r"DEAD LETTER",                        "DEAD_LETTER",      Sev.FATAL),
    (r"FAIL-SAFE.*corrompido",              "FAIL_SAFE",        Sev.FATAL),

    # ERROS
    (r"LOCKDOWN ATIVADO",                   "LOCKDOWN",         Sev.ERROR),
    (r"Conexão perdida",                    "CONEXAO",          Sev.ERROR),
    (r"Erro ao conectar|Erro no socket",    "CONEXAO",          Sev.ERROR),
    (r"Timeout no disparo",                 "TRADE",            Sev.ERROR),
    (r"FALHA NO DISPARO",                   "TRADE",            Sev.ERROR),
    (r"Falha no disparo V9",               "TRADE",            Sev.ERROR),
    (r"Erro crítico no envio",             "TRADE",            Sev.ERROR),
    (r"Erro no monitor",                    "MONITOR",          Sev.ERROR),
    (r"Timeout no socket.*Deadlock",        "MONITOR",          Sev.ERROR),

    # WARNINGS
    (r"SNIPER ABORTADO",                    "SNIPER",           Sev.WARN),
    (r"Aguardando velas",                   "DADOS",            Sev.WARN),
    (r"LOSS V8",                            "TRADE",            Sev.WARN),
    (r"DISPARO V9|Gale V9",               "TRADE",            Sev.WARN),
    (r"REIDRATAÇÃO.*inválida",             "ESTADO",           Sev.WARN),
    (r"re-streaming|re-sync",              "CONEXAO",          Sev.WARN),
    (r"Calibração.*Latência.*[1-9]\d{2}ms", "LATENCIA",       Sev.WARN),  # >100ms

    # INFO — Estados M5
    (r"Degrau 1 OK.*Lockdown",             "ESTADO",           Sev.INFO),
    (r"Degrau 1 OK\. Prontidão",           "ESTADO",           Sev.INFO),
    (r"Degrau 1\.5 OK",                    "ESTADO",           Sev.INFO),
    (r"Instabilidade.*detectada",          "ESTADO",           Sev.INFO),
    (r"Degrau 3 OK",                       "ESTADO",           Sev.INFO),
    (r"Retornando a IDLE",                 "ESTADO",           Sev.INFO),
    (r"Sniper Ativo",                      "SNIPER",           Sev.INFO),
    (r"LOCKDOWN LIBERADO",                 "LOCKDOWN",         Sev.INFO),
    (r"WIN V8",                            "TRADE",            Sev.INFO),
    (r"WIN MG V9",                         "TRADE",            Sev.INFO),
    (r"DISPARO V8",                        "SNIPER",           Sev.INFO),

    # INFO — Boot / Infra
    (r"Conexão estabelecida",              "BOOT",             Sev.INFO),
    (r"Anti-Crash Patch aplicado",         "BOOT",             Sev.INFO),
    (r"Stable API Patch",                  "BOOT",             Sev.INFO),
    (r"streams ativos",                    "BOOT",             Sev.INFO),
    (r"Sincronizando",                     "BOOT",             Sev.INFO),
    (r"Recuperação.*Monitor",             "MONITOR",          Sev.INFO),

    # DEBUG — Latência normal
    (r"Calibração.*Latência",             "LATENCIA",         Sev.DEBUG),
]

SEV_COLOR = {
    Sev.DEBUG: C.DIM,
    Sev.INFO:  C.GREEN,
    Sev.WARN:  C.YELLOW,
    Sev.ERROR: C.RED,
    Sev.FATAL: C.RED + C.BOLD,
}

SEV_LABEL = {
    Sev.DEBUG: "DBG",
    Sev.INFO:  "INF",
    Sev.WARN:  "WRN",
    Sev.ERROR: "ERR",
    Sev.FATAL: "FAT",
}

# ─────────────────────────────────────────────
# ESTADO POR ATIVO
# ─────────────────────────────────────────────

@dataclass
class AtivoState:
    nome: str
    fase_atual: str = "?"
    conectou: bool = False
    sincronizou: bool = False
    last_latencia_ms: float = 0.0
    wins: int = 0
    losses: int = 0
    lockdowns: int = 0
    dead_letters: int = 0
    erros: int = 0
    warnings: int = 0
    sniper_disparos: int = 0
    gales: int = 0
    eventos_recentes: List[str] = field(default_factory=list)  # últimos 5

    def add_evento(self, msg: str):
        self.eventos_recentes.append(msg)
        if len(self.eventos_recentes) > 5:
            self.eventos_recentes.pop(0)

TS_RE      = re.compile(r"\[(\d{2}:\d{2}:\d{2})\]")
FASE_RE    = re.compile(r"\b(IDLE(?:_2)?|INSTABILITY|PAIR|SNIPER|RECONECTANDO|AGUARDANDO REDE|INICIALIZANDO)\b", re.I)
LAT_RE     = re.compile(r"Latência\s+([\d.]+)ms", re.I)
DRIFT_RE   = re.compile(r"Drift.*?([\d.]+)", re.I)


def classificar(linha: str):
    """Retorna (categoria, Sev) para uma linha de log, ou None se não há match."""
    for pattern, cat, sev in REGRAS:
        if re.search(pattern, linha, re.IGNORECASE):
            return cat, sev
    return None, None


def extrair_ts(linha: str) -> str:
    m = TS_RE.search(linha)
    return m.group(1) if m else datetime.now().strftime("%H:%M:%S")


# ─────────────────────────────────────────────
# MONITOR DE LOGS EM TEMPO REAL
# ─────────────────────────────────────────────

class LogMonitor:
    """
    Varre a pasta logs/ continuamente.
    Para cada arquivo log_<ATIVO>.txt, mantém um 'cursor' (posição de leitura)
    e processa apenas as novas linhas desde a última leitura (tail pattern).
    """

    def __init__(self, logs_dir: Path):
        self.logs_dir = logs_dir
        self.cursors: Dict[str, int] = {}          # arquivo → bytes lidos
        self.estados: Dict[str, AtivoState] = {}   # ativo → AtivoState
        self.evento_count = 0
        self._lock = threading.Lock()

    def _nome_ativo(self, path: Path) -> str:
        # log_EURUSD-OTC.txt → EURUSD-OTC
        return path.stem.replace("log_", "").replace("_", "/", 1) if "/" in path.stem else path.stem.replace("log_", "")

    def tick(self) -> List[tuple]:
        """
        Lê incrementalmente todos os arquivos de log.
        Retorna lista de (ativo, ts, categoria, sev, linha) para eventos novos.
        """
        novos_eventos = []
        try:
            arquivos = list(self.logs_dir.glob("log_*.txt"))
        except Exception:
            return novos_eventos

        for arq in arquivos:
            ativo = self._nome_ativo(arq)
            cursor = self.cursors.get(str(arq), 0)

            try:
                size = arq.stat().st_size
                if size <= cursor:
                    continue

                with open(arq, "r", encoding="utf-8", errors="replace") as f:
                    f.seek(cursor)
                    novas = f.readlines()
                    self.cursors[str(arq)] = f.tell()

            except Exception:
                continue

            with self._lock:
                if ativo not in self.estados:
                    self.estados[ativo] = AtivoState(nome=ativo)
                estado = self.estados[ativo]

            for linha in novas:
                linha = linha.strip()
                if not linha:
                    continue

                ts = extrair_ts(linha)
                cat, sev = classificar(linha)

                # Atualiza estado do ativo
                with self._lock:
                    # Fase
                    m = FASE_RE.search(linha)
                    if m:
                        estado.fase_atual = m.group(1).upper()

                    # Latência
                    m = LAT_RE.search(linha)
                    if m:
                        estado.last_latencia_ms = float(m.group(1))

                    # Contadores
                    if "Conexão estabelecida" in linha:
                        estado.conectou = True
                    if "Sincronizando" in linha:
                        estado.sincronizou = True
                    if "WIN V8" in linha or "WIN MG" in linha:
                        estado.wins += 1
                    if "LOCKDOWN ATIVADO" in linha:
                        estado.lockdowns += 1
                        estado.losses += 1
                    if "DEAD LETTER" in linha:
                        estado.dead_letters += 1
                    if "DISPARO V8" in linha:
                        estado.sniper_disparos += 1
                    if "V9" in linha and "DISPARO" in linha:
                        estado.gales += 1

                    if sev:
                        if sev == Sev.FATAL or sev == Sev.ERROR:
                            estado.erros += 1
                        elif sev == Sev.WARN:
                            estado.warnings += 1

                    if sev and sev.value >= Sev.WARN.value:
                        estado.add_evento(f"[{ts}][{cat}] {linha[:80]}")

                if cat and sev:
                    novos_eventos.append((ativo, ts, cat, sev, linha))
                    self.evento_count += 1

        return novos_eventos


# ─────────────────────────────────────────────
# PAINEL ANALÍTICO (atualizado a cada tick)
# ─────────────────────────────────────────────

def renderizar_painel(monitor: LogMonitor, proc_vivo: bool, inicio: float):
    os.system('cls' if os.name == 'nt' else 'clear')
    elapsed = int(time.time() - inicio)
    h, m, s = elapsed // 3600, (elapsed % 3600) // 60, elapsed % 60

    status_proc = f"{C.GREEN}RODANDO{C.RESET}" if proc_vivo else f"{C.RED}ENCERRADO{C.RESET}"

    print(f"{C.CYAN}{'━'*72}{C.RESET}")
    print(f" {C.BOLD}🔬 OBSERVADOR ANALÍTICO — Rogério M5 HFT{C.RESET}  "
          f"| main.py: {status_proc}  | ⏱ {h:02d}:{m:02d}:{s:02d}")
    print(f"{C.CYAN}{'━'*72}{C.RESET}")

    with monitor._lock:
        estados = dict(monitor.estados)

    if not estados:
        print(f"\n  {C.DIM}Aguardando logs... (main.py ainda inicializando){C.RESET}\n")
    else:
        # Cabeçalho da tabela
        print(f"\n  {'ATIVO':<18} {'FASE':<14} {'LAT':>7} {'WIN':>4} {'LCK':>4} {'ERR':>4} {'WRN':>4} {'DL':>4}  CONEXÃO")
        print(f"  {'─'*68}")

        for ativo, st in sorted(estados.items()):
            lat_str  = f"{st.last_latencia_ms:.0f}ms" if st.last_latencia_ms else "  N/A"
            conn_str = f"{C.GREEN}✔{C.RESET}" if st.conectou else f"{C.RED}✘{C.RESET}"
            sync_str = f"{C.GREEN}S{C.RESET}" if st.sincronizou else f"{C.YELLOW}?{C.RESET}"

            # Cor da fase
            fase_color = {
                "SNIPER": C.MAGENTA + C.BOLD,
                "PAIR": C.CYAN,
                "INSTABILITY": C.YELLOW,
                "IDLE": C.DIM,
                "IDLE_2": C.DIM,
                "RECONECTANDO": C.YELLOW,
            }.get(st.fase_atual, C.WHITE)

            err_color  = C.RED    if st.erros > 0    else C.DIM
            warn_color = C.YELLOW if st.warnings > 0 else C.DIM
            dl_color   = C.RED + C.BOLD if st.dead_letters > 0 else C.DIM

            print(
                f"  {ativo:<18} "
                f"{fase_color}{st.fase_atual:<14}{C.RESET} "
                f"{lat_str:>7} "
                f"{C.GREEN}{st.wins:>4}{C.RESET} "
                f"{C.RED}{st.lockdowns:>4}{C.RESET} "
                f"{err_color}{st.erros:>4}{C.RESET} "
                f"{warn_color}{st.warnings:>4}{C.RESET} "
                f"{dl_color}{st.dead_letters:>4}{C.RESET}  "
                f"{conn_str}{sync_str}"
            )

    print(f"\n{C.CYAN}{'─'*72}{C.RESET}")
    print(f"  {C.DIM}Eventos capturados: {monitor.evento_count} | "
          f"Ativos monitorados: {len(estados)} | "
          f"Pressione CTRL+C para encerrar e ver relatório final{C.RESET}")
    print(f"{C.CYAN}{'━'*72}{C.RESET}")


# ─────────────────────────────────────────────
# STREAM DE EVENTOS EM TEMPO REAL (linha inferior)
# ─────────────────────────────────────────────

def imprimir_evento(ativo: str, ts: str, cat: str, sev: Sev, linha: str):
    """Imprime o evento abaixo do painel de forma compacta."""
    cor = SEV_COLOR.get(sev, C.RESET)
    lbl = SEV_LABEL.get(sev, "???")
    # Trunca linha para caber na tela
    msg = linha.replace('\r', '')
    # Remove ANSI da mensagem para não poluir
    msg = re.sub(r'\033\[[0-9;]*m', '', msg)
    msg = msg[:65]
    print(f"  {C.DIM}[{ts}]{C.RESET} {cor}[{lbl}]{C.RESET} {C.BOLD}{ativo:<16}{C.RESET} [{cat:<12}] {cor}{msg}{C.RESET}")


# ─────────────────────────────────────────────
# RELATÓRIO FINAL
# ─────────────────────────────────────────────

def gerar_relatorio_final(monitor: LogMonitor, elapsed: float):
    print(f"\n\n{C.CYAN}{'━'*72}{C.RESET}")
    print(f" {C.BOLD}📊 RELATÓRIO DIAGNÓSTICO FINAL{C.RESET}")
    print(f" Duração da sessão: {int(elapsed//60)}m {int(elapsed%60)}s")
    print(f"{C.CYAN}{'━'*72}{C.RESET}\n")

    with monitor._lock:
        estados = dict(monitor.estados)

    if not estados:
        print(f"  {C.YELLOW}Nenhum dado de log coletado.{C.RESET}\n")
        return

    # ── Tabela de Saúde ──
    print(f"  {'ATIVO':<18} {'STATUS':^14} {'FASES OK':^10} {'WINS':>5} {'LOSS':>5} {'ERR':>5} {'DL':>4}")
    print(f"  {'─'*65}")

    for ativo, st in sorted(estados.items()):
        # Status global por ativo
        if st.dead_letters > 0:
            status = f"{C.RED + C.BOLD}💀 CRASH   {C.RESET}"
        elif st.erros > 2:
            status = f"{C.RED}✘ FALHA    {C.RESET}"
        elif st.warnings > 5:
            status = f"{C.YELLOW}⚠ ALERTA   {C.RESET}"
        elif st.conectou and st.sincronizou:
            status = f"{C.GREEN}✔ OK       {C.RESET}"
        else:
            status = f"{C.DIM}? INCON.   {C.RESET}"

        fases_ok = "SIM" if st.conectou and st.sincronizou else "NÃO"

        print(
            f"  {ativo:<18} {status:^14} "
            f"{'SIM' if fases_ok == 'SIM' else C.YELLOW + 'NÃO' + C.RESET:^10} "
            f"{C.GREEN}{st.wins:>5}{C.RESET} "
            f"{C.RED}{st.losses:>5}{C.RESET} "
            f"{C.RED if st.erros else C.DIM}{st.erros:>5}{C.RESET} "
            f"{C.RED + C.BOLD if st.dead_letters else C.DIM}{st.dead_letters:>4}{C.RESET}"
        )

    # ── Dead Letters detalhados ──
    ativos_com_dl = [(a, s) for a, s in estados.items() if s.dead_letters > 0]
    if ativos_com_dl:
        print(f"\n{C.RED + C.BOLD}── DEAD LETTERS (Exceções capturadas pelo Fail-Fast Handler) ──{C.RESET}")
        for ativo, st in ativos_com_dl:
            print(f"\n  {C.BOLD}[{ativo}]{C.RESET} — {st.dead_letters} ocorrência(s)")
            for ev in st.eventos_recentes:
                if "DEAD_LETTER" in ev or "FAIL_SAFE" in ev:
                    print(f"    {C.RED}{ev}{C.RESET}")

    # ── Problemas de conectividade ──
    sem_conexao = [(a, s) for a, s in estados.items() if not s.conectou]
    if sem_conexao:
        print(f"\n{C.YELLOW}── ATIVOS QUE NÃO CONECTARAM ──{C.RESET}")
        for ativo, _ in sem_conexao:
            print(f"  • {ativo}")

    # ── Latência alta ──
    alta_lat = [(a, s) for a, s in estados.items() if s.last_latencia_ms > 100]
    if alta_lat:
        print(f"\n{C.YELLOW}── LATÊNCIA ALTA (>100ms detectada) ──{C.RESET}")
        for ativo, st in alta_lat:
            print(f"  • {ativo}: {st.last_latencia_ms:.0f}ms")

    # ── Sniper e Gales ──
    print(f"\n{C.CYAN}── ATIVIDADE DE TRADING ──{C.RESET}")
    total_win = sum(s.wins for s in estados.values())
    total_loss = sum(s.losses for s in estados.values())
    total_sniper = sum(s.sniper_disparos for s in estados.values())
    total_gale = sum(s.gales for s in estados.values())
    total_ops = total_win + total_loss
    taxa = (total_win / total_ops * 100) if total_ops > 0 else 0.0
    print(f"  Disparos Sniper (V8): {total_sniper}")
    print(f"  Gales (V9):           {total_gale}")
    print(f"  Wins:  {C.GREEN}{total_win}{C.RESET}  |  Losses/Lockdowns: {C.RED}{total_loss}{C.RESET}")
    print(f"  Taxa de acerto:       {C.GREEN if taxa >= 60 else C.YELLOW}{taxa:.1f}%{C.RESET}" if total_ops else "  Sem operações.")

    # Salva JSON
    report_path = ROOT / "logs" / f"observer_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    try:
        data = {
            "timestamp": datetime.now().isoformat(),
            "duracao_segundos": int(elapsed),
            "ativos": {
                a: {
                    "fase_final": s.fase_atual,
                    "conectou": s.conectou,
                    "sincronizou": s.sincronizou,
                    "latencia_ms": s.last_latencia_ms,
                    "wins": s.wins,
                    "losses": s.losses,
                    "lockdowns": s.lockdowns,
                    "dead_letters": s.dead_letters,
                    "erros": s.erros,
                    "warnings": s.warnings,
                    "sniper_disparos": s.sniper_disparos,
                    "gales": s.gales,
                }
                for a, s in estados.items()
            }
        }
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        print(f"\n  {C.DIM}JSON salvo em: {report_path.name}{C.RESET}")
    except Exception as e:
        print(f"\n  {C.YELLOW}Não foi possível salvar JSON: {e}{C.RESET}")

    print(f"\n{C.CYAN}{'━'*72}{C.RESET}\n")


# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────

def main():
    os.system('cls' if os.name == 'nt' else 'clear')
    print(f"{C.CYAN}{'━'*72}{C.RESET}")
    print(f" {C.BOLD}🔬 OBSERVADOR ANALÍTICO — Rogério M5 HFT v3.1.0{C.RESET}")
    print(f" {C.DIM}Modo: Lançador + Monitor de Logs em Tempo Real{C.RESET}")
    print(f"{C.CYAN}{'━'*72}{C.RESET}\n")

    logs_dir = ROOT / "logs"
    logs_dir.mkdir(exist_ok=True)

    # ── Verifica settings.json ──
    settings_path = ROOT / "settings.json"
    if not settings_path.exists():
        print(f"{C.RED}✘ ERRO: settings.json não encontrado em {ROOT}{C.RESET}")
        print(f"  Execute o main.py uma vez e salve as configurações primeiro.")
        return

    with open(settings_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    print(f" Conta carregada: {C.BOLD}{cfg.get('email', '?')}{C.RESET} "
          f"| Tipo: {C.BOLD}{cfg.get('tipo_conta', '?')}{C.RESET} "
          f"| Ativos: {C.BOLD}{len(cfg.get('ativos', []))}{C.RESET}\n")

    print(f" {C.YELLOW}Lançando main.py...{C.RESET}")
    print(f" {C.DIM}(Alimentando prompts automaticamente via settings.json){C.RESET}\n")

    # ── Lança main.py como subprocess ──
    # Resposta automática para os 2 prompts interativos:
    #   [1] "Usar credenciais salvas? [S/n]:" → "\n" (Enter = Sim)
    #   [2] "Carregar última configuração? [S/n]:" → "\n" (Enter = Sim)
    auto_input = "\n\n".encode()  # Dois Enters seguidos

    python_exe = ROOT / ".venv" / "Scripts" / "python.exe"
    if not python_exe.exists():
        python_exe = sys.executable

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"  # FIX: evita UnicodeEncodeError ao imprimir caracteres UTF-8 (━) em subprocess cp1252

    proc = subprocess.Popen(
        [str(python_exe), str(ROOT / "main.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        cwd=str(ROOT),
        env=env,
        bufsize=1,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    # Envia 'S' e Enter duas vezes para confirmar o uso de configs salvas
    try:
        proc.stdin.write("S\nS\n")
        proc.stdin.flush()
    except Exception:
        pass

    inicio = time.time()
    monitor = LogMonitor(logs_dir)

    # Thread que consome stdout do main.py (evita deadlock no buffer do subprocess)
    stdout_buffer: List[str] = []
    stdout_lock = threading.Lock()

    def _reader():
        """Thread dedicada para drenar o stdout do main.py."""
        try:
            with open(ROOT / "logs" / "main_stdout.txt", "w", encoding="utf-8") as outf:
                for line in proc.stdout:
                    outf.write(line)
                    outf.flush()
                    with stdout_lock:
                        stdout_buffer.append(line.rstrip())
        except Exception:
            pass

    reader_thread = threading.Thread(target=_reader, daemon=True)
    reader_thread.start()

    # Painel: atualiza a cada 2s, imprime eventos novos abaixo
    PAINEL_INTERVAL = 2.0
    last_painel = 0.0
    pending_eventos: List[tuple] = []
    MAX_EVENTOS_TELA = 20  # Máximo de eventos visíveis por ciclo

    print(f" {C.GREEN}✔ main.py iniciado (PID: {proc.pid}){C.RESET}")
    print(f" {C.DIM}Aguardando logs... (10-15s para primeira inicialização){C.RESET}\n")

    try:
        while True:
            # Verifica se o processo ainda está vivo
            proc_vivo = proc.poll() is None

            # Coleta novos eventos de log
            novos = monitor.tick()
            pending_eventos.extend(novos)

            # Atualiza painel a cada 2s
            agora = time.time()
            if agora - last_painel >= PAINEL_INTERVAL:
                renderizar_painel(monitor, proc_vivo, inicio)

                # Imprime eventos coletados desde o último ciclo
                to_print = pending_eventos[-MAX_EVENTOS_TELA:]
                for (ativo, ts, cat, sev, linha) in to_print:
                    imprimir_evento(ativo, ts, cat, sev, linha)
                pending_eventos.clear()

                last_painel = agora

            # Se o processo morreu, aguarda um ciclo final de leitura de logs
            if not proc_vivo:
                time.sleep(2)
                novos = monitor.tick()
                renderizar_painel(monitor, False, inicio)
                for (ativo, ts, cat, sev, linha) in novos:
                    imprimir_evento(ativo, ts, cat, sev, linha)
                print(f"\n  {C.YELLOW}main.py encerrou (código: {proc.returncode}).{C.RESET}")
                break

            time.sleep(0.5)

    except KeyboardInterrupt:
        print(f"\n\n  {C.YELLOW}🛑 Observador encerrado pelo usuário.{C.RESET}")
        # Encerra o main.py se ainda estiver rodando
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                proc.kill()

    finally:
        elapsed = time.time() - inicio
        gerar_relatorio_final(monitor, elapsed)


if __name__ == "__main__":
    main()
