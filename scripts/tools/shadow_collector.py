import asyncio
import logging
import os
import csv
import time
from datetime import datetime, timedelta
from core.api_client import IQClient
import core.auth_manager as auth_manager
from main import MOEDAS_ELITE

# Configuração do Logger
os.makedirs("dataset", exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s][%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler("dataset/shadow_collector.log", encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger("ShadowCollector")

DATASET_FILE = "dataset/hft_ai_dataset.csv"

def init_csv():
    if not os.path.exists(DATASET_FILE):
        with open(DATASET_FILE, mode='w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow([
                "timestamp", "ativo", "payout", 
                "t3_estavel", "t2_instavel", "t1_par", 
                "v7_cor", "v8_win", "v9_win", "loss_total",
                "v7_open", "v7_high", "v7_low", "v7_close", "v7_vol",
                "v8_open", "v8_high", "v8_low", "v8_close", "v8_vol",
                "v9_open", "v9_high", "v9_low", "v9_close", "v9_vol",
                "v7_body", "v7_upper_wick", "v7_lower_wick", 
                "v8_gap", "v9_gap"
            ])

def cor_da_vela(v: dict) -> tuple[str, bool, bool]:
    if not v or "close" not in v or "open" not in v: return "DOJI", False, False
    if v["close"] > v["open"]: return "CALL", True, False
    if v["close"] < v["open"]: return "PUT", False, True
    return "DOJI", False, False

def checar_instabilidade(velas_bloco) -> bool:
    if len(velas_bloco) < 3: return False
    _, is_c1, is_p1 = cor_da_vela(velas_bloco[0])
    _, is_c2, is_p2 = cor_da_vela(velas_bloco[1])
    _, is_c3, is_p3 = cor_da_vela(velas_bloco[2])
    
    if (not is_c1 and not is_p1) or (not is_c2 and not is_p2): return False # Doji anula instabilidade
    if is_c1 == is_c2: return False
    return (is_c1 and is_p2 and is_c3) or (is_p1 and is_c2 and is_p3)

def extrair_bloco(velas, timestamp_inicio):
    bloco = []
    for v in velas:
        if timestamp_inicio <= v["from"] < timestamp_inicio + 900:
            bloco.append(v)
    return sorted(bloco, key=lambda x: x["from"])

async def coletas_assincronas(client: IQClient):
    logger.info("🕵️ Shadow Collector iniciado. Monitorando 61 ativos de Elite...")
    init_csv()
    
    # Lista otimizada de ativos OTC e Tradicionais
    ativos_monitorados = MOEDAS_ELITE
    
    while True:
        agora = datetime.now()
        minuto_atual = agora.minute
        segundo_atual = agora.second
        
        # A coleta perfeita ocorre no minuto 15, 30, 45, 00, quando o quadrante HFT anterior fecha completamente (inclusive a V9)
        if (minuto_atual % 15 == 0) and (2 <= segundo_atual <= 15):
            minuto_base = minuto_atual - (minuto_atual % 15)
            inicio_quadrante = agora.replace(minute=minuto_base, second=0, microsecond=0) - timedelta(minutes=15)
            ts_inicio = int(inicio_quadrante.timestamp())
            
            logger.info(f"📊 Analisando quadrante fechado às {inicio_quadrante.strftime('%H:%M')}")
            
            for ativo in ativos_monitorados:
                try:
                    # Busca 12 velas (60 minutos de histórico) para cobrir T-3, T-2, T-1 e T(Atual)
                    velas = await client._run_in_executor(client.api.get_candles, ativo, 300, 12, int(agora.timestamp()))
                    if not velas or len(velas) < 12:
                        continue
                        
                    payout = await client._run_in_executor(client.api.get_all_profit)
                    payout_val = float(payout.get(ativo, {}).get("turbo", 0.0) if isinstance(payout.get(ativo), dict) else payout.get(ativo, 0.0))
                    
                    # T-3 (45m a 60m atrás)
                    b_t3 = extrair_bloco(velas, ts_inicio - 2700)
                    t3_instavel = checar_instabilidade(b_t3)
                    t3_estavel = not t3_instavel
                    
                    # T-2 (30m a 45m atrás)
                    b_t2 = extrair_bloco(velas, ts_inicio - 1800)
                    t2_instavel = checar_instabilidade(b_t2)
                    
                    # T-1 (15m a 30m atrás)
                    b_t1 = extrair_bloco(velas, ts_inicio - 900)
                    if len(b_t1) < 3: continue
                    _, c1, _ = cor_da_vela(b_t1[0])
                    _, c2, _ = cor_da_vela(b_t1[1])
                    _, c3, _ = cor_da_vela(b_t1[2])
                    t1_par = (c1 == c2) or (c2 == c3)
                    
                    # T (Quadrante Recém-Fechado: 0 a 15m)
                    b_t = extrair_bloco(velas, ts_inicio)
                    if len(b_t) < 3: continue
                    v7, v8, v9 = b_t[0], b_t[1], b_t[2]
                    
                    txt_v7, is_c7, is_p7 = cor_da_vela(v7)
                    txt_v8, is_c8, is_p8 = cor_da_vela(v8)
                    txt_v9, is_c9, is_p9 = cor_da_vela(v9)
                    
                    v8_win = (is_c7 and is_c8) or (is_p7 and is_p8)
                    v9_win = False
                    loss_total = False
                    
                    if not v8_win:
                        # V9 deve seguir a cor de FECHAMENTO da V8
                        v9_win = (is_c8 and is_c9) or (is_p8 and is_p9)
                        if not v9_win:
                            loss_total = True
                            
                    # --- Features Avançadas HFT para a IA ---
                    v7_body = round(abs(v7["close"] - v7["open"]), 6)
                    v7_upper_wick = round(v7["max"] - max(v7["open"], v7["close"]), 6)
                    v7_lower_wick = round(min(v7["open"], v7["close"]) - v7["min"], 6)
                    
                    v8_gap = round(v8["open"] - v7["close"], 6)
                    v9_gap = round(v9["open"] - v8["close"], 6)
                            
                    # Escrevendo no CSV
                    with open(DATASET_FILE, mode='a', newline='', encoding='utf-8') as f:
                        writer = csv.writer(f)
                        writer.writerow([
                            datetime.fromtimestamp(ts_inicio).strftime('%Y-%m-%d %H:%M:%S'), 
                            ativo, round(payout_val, 2), 
                            int(t3_estavel), int(t2_instavel), int(t1_par), 
                            txt_v7, int(v8_win), int(v9_win), int(loss_total),
                            v7["open"], v7["max"], v7["min"], v7["close"], v7["volume"],
                            v8["open"], v8["max"], v8["min"], v8["close"], v8["volume"],
                            v9["open"], v9["max"], v9["min"], v9["close"], v9["volume"],
                            v7_body, v7_upper_wick, v7_lower_wick,
                            v8_gap, v9_gap
                        ])
                        
                except Exception as e:
                    logger.debug(f"Erro ao extrair {ativo}: {e}")
            
            logger.info("✅ Coleta de ciclo concluída. Aguardando o próximo fechamento (15 minutos).")
            await asyncio.sleep(60) # Evita coleta duplicada no mesmo minuto
            
        await asyncio.sleep(1)

async def main():
    print("="*60)
    print(" 👻 SHADOW COLLECTOR v4.0 - AQUISIÇÃO QUANTITATIVA")
    print("="*60)
    
    settings = auth_manager.load_settings()
    if not settings or "email" not in settings:
        print("❌ Arquivo settings.json não encontrado. Faça login no robô principal primeiro.")
        return
        
    email = settings['email']
    senha = auth_manager.decode_password(settings['senha_b64'])
    tipo_conta = "PRACTICE" # Sempre usa conta demo para não correr nenhum risco
    
    client = IQClient(email, senha, tipo_conta)
    if not await client.connect():
        print("❌ Erro ao conectar na corretora.")
        return
        
    print("🔌 Conectado! O modo fantasma está operante. Logs sendo salvos em dataset/")
    await coletas_assincronas(client)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n🛑 Shadow Collector finalizado.")
