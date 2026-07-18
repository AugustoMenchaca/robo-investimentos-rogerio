from dataclasses import dataclass, field
from enum import Enum, auto
from typing import List, Dict
import logging

logger = logging.getLogger("rogerio_m5")

class Phase(Enum):
    IDLE        = auto() # Buscando T-3 (Estável)
    IDLE_2      = auto() # Buscando 2º T-3 (Estável) durante Lockdown
    INSTABILITY = auto() # Buscando T-2 (Instável)
    PAIR        = auto() # Buscando T-1 (Par)
    SNIPER      = auto() # Executando T (Entrada V8)

class CircuitState(Enum):
    """
    Circuit Breaker de 3 estados (Padrão Citadel / Jane Street).
    CLOSED    -> Operação normal. Entradas permitidas.
    OPEN      -> Lockdown ativo. Novas entradas bloqueadas até recuperação.
    HALF_OPEN -> Modo de sondagem (probe). Exige 2 blocos estáveis consecutivos para liberar.
    """
    CLOSED    = auto()
    OPEN      = auto()
    HALF_OPEN = auto()

@dataclass
class AssetState:
    nome: str
    fase: Phase = Phase.IDLE
    minuto_alvo: int = -1
    v7_from: int = 0
    ultimo_ciclo_ts: float = 0.0
    ultima_leitura_ts: float = 0.0
    em_lockdown: bool = False
    pnl_alvo: float = 0.0
    recuperacao_pendente: float = 0.0
    valor_recuperacao: float = 0.0
    sinal_ignorado: bool = False
    pnl_acumulado: float = 0.0
    ultimo_bloco_processado_min: int = -1

    # --- Circuit Breaker FSM (Padrão Citadel / Jane Street) ---
    circuit: CircuitState = CircuitState.CLOSED
    half_open_count: int = 0  # Blocos estáveis confirmados em HALF_OPEN

    # --- Sandbox Virtual ---
    pnl_virtual_acumulado: float = 0.0
    virtual_dir: str = ""
    virtual_start_ts: int = 0
    is_virtual_gale: bool = False

    def reset(self):
        self.fase = Phase.IDLE
        self.minuto_alvo = -1
        self.v7_from = 0
        self.virtual_dir = ""
        self.virtual_start_ts = 0
        self.is_virtual_gale = False

    def reidratar(self, data: dict):
        """Recupera dados vitais de persistência (Lockdown, P&L e Fase)."""
        self.pnl_acumulado = data.get("pnl", 0.0)
        self.em_lockdown = data.get("lockdown", False)
        self.pnl_virtual_acumulado = data.get("pnl_virtual", 0.0)
        # Se estava em lockdown, o alvo é voltar ao P&L de antes da queda
        if self.em_lockdown:
            self.pnl_alvo = data.get("pnl_alvo", self.pnl_acumulado)
            self.recuperacao_pendente = data.get("recuperacao_pendente", 0.0)
            self.valor_recuperacao = data.get("valor_recuperacao", 0.0)

            # Trava de segurança extra contra valor 0 em lockdown
            if self.valor_recuperacao <= 0.0:
                self.valor_recuperacao = 2.0  # Fallback seguro para evitar erro na API

        # --- Validação de fase_str (Anti-RISCO-05) ---
        # Garante que strings de UI ('RECONECTANDO', 'INICIALIZANDO', etc.) não corrompam o enum.
        fase_str = data.get("fase", "IDLE")
        if fase_str not in Phase.__members__:
            logger.warning(f"⚠️ [REIDRATAÇÃO] Fase inválida '{fase_str}' ignorada. Usando IDLE.")
            self.fase = Phase.IDLE
        else:
            self.fase = Phase[fase_str]

        # --- Reidratação do Circuit Breaker ---
        circuit_str = data.get("circuit", "CLOSED")
        if circuit_str not in CircuitState.__members__:
            self.circuit = CircuitState.CLOSED
        else:
            self.circuit = CircuitState[circuit_str]
        self.half_open_count = data.get("half_open_count", 0)

        self.v7_from = data.get("v7_from", 0)
        self.virtual_dir = data.get("virtual_dir", "")
        self.virtual_start_ts = data.get("virtual_start_ts", 0)
        self.is_virtual_gale = data.get("is_virtual_gale", False)

    def liberar_lockdown(self):
        """Fecha o Circuit Breaker (CLOSED): P&L recuperado, operação normal retomada."""
        self.em_lockdown = False
        self.circuit = CircuitState.CLOSED
        self.half_open_count = 0
        self.pnl_alvo = 0.0
        self.recuperacao_pendente = 0.0
        self.valor_recuperacao = 0.0
        self.sinal_ignorado = False
        self.pnl_virtual_acumulado = 0.0

    def ativar_lockdown(self, pnl_antes_da_perda: float, valor_v9: float, perda_total: float = 0.0):
        """Abre o Circuit Breaker (OPEN): Bloqueia novas entradas até recuperação."""
        self.em_lockdown = True
        self.circuit = CircuitState.OPEN
        self.half_open_count = 0
        self.pnl_alvo = pnl_antes_da_perda
        self.recuperacao_pendente = perda_total
        self.valor_recuperacao = valor_v9
        self.sinal_ignorado = False
        self.pnl_virtual_acumulado = 0.0

@dataclass
class TradeResult:
    ativo: str
    horario: str
    fase: str
    resultado: str
    lucro: float
