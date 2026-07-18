from dataclasses import dataclass

@dataclass
class Config:
    email: str = ""
    senha: str = ""
    tipo_conta: str = "PRACTICE"
    valor_inicial: float = 2.0
    meta_lucro: float = 20.0
    limite_perda: float = -30.0
    max_ativos: int = 5
    # Unificado com o filtro real de get_valid_otc_assets() — fonte única da verdade
    payout_minimo: float = 0.86
    duracao_vela: int = 300      # 5 minutos (M5)
    timeout_resultado: int = 360
    cooldown_ciclo: int = 800    # Evita repetir o mesmo sinal no mesmo bloco

    # --- CONFIGURAÇÃO DE INFRAESTRUTURA ---
    ema_alpha: float = 0.5       # Sensibilidade da latência (0.1 a 1.0)
    cache_candles_sec: int = 2   # Tempo de vida do cache de velas em segundos
    watchdog_timeout: int = 90   # Tempo limite para inatividade

    # --- LISTAS DE ATIVOS (Regras de Ouro) ---
    blacklist: list = None
    prioridade_otc: list = None

    def __post_init__(self):
        if self.blacklist is None:
            self.blacklist = ["AUDUSD-OTC"]
        if self.prioridade_otc is None:
            self.prioridade_otc = [
                "EURUSD-OTC", "GBPUSD-OTC", "EURJPY-OTC", "USDCHF-OTC",
                "EURGBP-OTC", "GBPJPY-OTC", "USDJPY-OTC", "AUDJPY-OTC"
            ]
