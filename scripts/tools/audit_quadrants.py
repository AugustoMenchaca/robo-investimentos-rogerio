import asyncio
import getpass
from datetime import datetime, timedelta
from iqoptionapi.stable_api import IQ_Option

def cor_da_vela(v):
    if not v: return "⚪", False, False
    if v["close"] > v["open"]: return "🟢", True, False
    if v["close"] < v["open"]: return "🔴", False, True
    return "⚪", False, False

def checar_instabilidade(v1, v2, v3):
    if not all([v1, v2, v3]): return False
    _, is_c1, is_p1 = cor_da_vela(v1)
    _, is_c2, is_p2 = cor_da_vela(is_c2 if 'is_c2' in locals() else v2) # Fix for scope
    _, is_c2, is_p2 = cor_da_vela(v2)
    _, is_c3, is_p3 = cor_da_vela(v3)
    if v1["open"] == v1["close"] or v2["open"] == v2["close"]: return False
    if is_c1 == is_c2: return False
    return (is_c1 and is_p2 and is_c3) or (is_p1 and is_c2 and is_p3)

async def audit_asset(api, ativo):
    print(f"\n🔍 Auditando {ativo} (REST Isolation)...")
    # Pede 120 minutos para garantir os blocos de 15m
    velas = api.get_candles(ativo, 300, 24, datetime.now().timestamp())
    if not velas:
        print(f"❌ Falha ao obter dados para {ativo}")
        return

    agora = datetime.now()
    min_atual = agora.minute
    dt_ref = agora.replace(minute=(min_atual - (min_atual % 15)), second=0, microsecond=0)
    
    # Blocos de 15m
    quadrantes = []
    for i in range(1, 4): # Últimos 3 quadrantes
        inicio = dt_ref - timedelta(minutes=15 * i)
        t1, t2, t3 = int(inicio.timestamp()), int((inicio + timedelta(minutes=5)).timestamp()), int((inicio + timedelta(minutes=10)).timestamp())
        
        v1 = next((v for v in velas if v["from"] == t1), None)
        v2 = next((v for v in velas if v["from"] == t2), None)
        v3 = next((v for v in velas if v["from"] == t3), None)
        
        inst = checar_instabilidade(v1, v2, v3)
        quadrantes.append({
            "inicio": inicio.strftime("%H:%M"),
            "instabilidade": inst,
            "velas": [cor_da_vela(v)[0] for v in [v1, v2, v3]]
        })

    for q in reversed(quadrantes):
        status = "⚠️ INSTÁVEL" if q["instabilidade"] else "🟢 ESTÁVEL"
        print(f"  [{q['inicio']}] Seq: {' '.join(q['velas'])} | Status: {status}")

async def main():
    email = input("📧 E-mail: ").strip()
    senha = getpass.getpass("🔑 Senha: ").strip()
    api = IQ_Option(email, senha)
    status, _ = api.connect()
    if not status:
        print("❌ Erro de login.")
        return

    ativos = ["EURUSD-OTC", "GBPUSD-OTC", "EURJPY-OTC", "USDCHF-OTC"]
    for a in ativos:
        await audit_asset(api, a)
    
    api.api.close()

if __name__ == "__main__":
    asyncio.run(main())
