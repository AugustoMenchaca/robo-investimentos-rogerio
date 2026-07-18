"""
🔬 AUDITORIA DE IDs — Diagnóstico do Mapeador Universal v5.0

Script READ-ONLY que conecta na corretora e gera um relatório comparando:
  1. O ID que o Mapeador Universal injeta para cada ativo
  2. TODOS os IDs encontrados nos dados brutos de inicialização (por tipo de mercado)
  3. O ID nativo hardcoded na biblioteca (get_all_ACTIVES_OPCODE)
  4. O active_id real retornado pela corretora ao baixar uma vela

Resultado salvo em: logs/auditoria_ids.json

⚠️ Este script NUNCA dispara ordens. É puramente de leitura.
"""

import asyncio
import json
import sys
import os
import time
import copy

sys.stdout.reconfigure(encoding='utf-8')

# Garante que o import relativo funcione a partir da raiz do projeto
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from core.api_client import IQClient
import core.auth_manager as auth_manager
import iqoptionapi.constants as OP_code


async def auditar():
    # --- 1. CONEXÃO ---
    settings = auth_manager.load_settings()
    if not settings:
        print("❌ Nenhuma credencial salva encontrada em settings.json.")
        return

    email = settings["email"]
    senha = auth_manager.decode_password(settings["senha_b64"])
    ativos_salvos = settings.get("ativos", [])

    print(f"🔌 Conectando como {email} (PRACTICE)...")
    client = IQClient(email, senha, "PRACTICE")
    if not await client.connect():
        print("❌ Falha na conexão.")
        return
    print("✅ Conectado com sucesso.\n")

    # Aguarda o cache de payouts popular
    print("⏳ Aguardando cache de payouts popular (máx 15s)...")
    for _ in range(15):
        if client.payouts_cache:
            break
        await asyncio.sleep(1)

    # --- 2. COLETA DE DADOS BRUTOS ---
    # Snapshot dos IDs nativos da biblioteca ANTES de qualquer injeção
    ids_nativos = dict(client.api.get_all_ACTIVES_OPCODE())

    # Dados brutos de inicialização da corretora
    init_data = getattr(client.api.api, 'initialization_data', {})
    if not init_data:
        try:
            await client._run_in_executor(client.api.get_all_init)
            init_data = getattr(client.api.api, 'initialization_data', {})
        except Exception as e:
            print(f"⚠️ Não foi possível carregar init_data: {e}")

    # Init info (binary/turbo com prefixo 'front.')
    try:
        init_info = client.api.get_all_init()
    except:
        init_info = {}

    # --- 3. DEFINE ALVOS DE AUDITORIA ---
    # Audita os ativos salvos + todos os OTCs com payout
    ativos_payout = [a for a in client.payouts_cache.keys() if "-OTC" in a]
    todos_alvos = sorted(set(ativos_salvos + ativos_payout))

    print(f"🎯 Total de ativos para auditar: {len(todos_alvos)}")
    print(f"   ├── Salvos na carteira: {len(ativos_salvos)}")
    print(f"   └── Detectados por payout: {len(ativos_payout)}\n")

    MERCADOS = ['binary', 'turbo', 'digital', 'crypto', 'forex', 'cfd', 'stocks', 'indices', 'equities']
    resultados = {}

    for i, ativo in enumerate(todos_alvos, 1):
        print(f"[{i}/{len(todos_alvos)}] Auditando: {ativo}...", end=" ", flush=True)

        registro = {
            "id_nativo_lib": ids_nativos.get(ativo, None),
            "id_injetado": None,
            "ids_por_mercado": {},
            "ids_por_mercado_init_info": {},
            "fonte_injecao": None,
            "vela_active_id": None,
            "payout": client.get_payout(ativo),
            "na_carteira_salva": ativo in ativos_salvos,
            "status": "PENDENTE"
        }

        # --- 3a. Varredura MANUAL nos dados brutos (init_data) ---
        nome_limpo = ativo.upper().strip()
        nome_sem_otc = nome_limpo.replace("-OTC", "")

        for mercado in MERCADOS:
            if mercado in init_data:
                actives = init_data[mercado].get('actives', {})
                for act_id, data in actives.items():
                    name = data.get('name', '').upper()
                    # Match exato ou sem OTC ou sem espaços
                    if name == nome_limpo or name == nome_sem_otc or name.replace(" ", "") == nome_sem_otc:
                        registro["ids_por_mercado"][mercado] = int(act_id)

            # Também busca com prefixo 'front.' no init_info
            if isinstance(init_info, dict) and 'result' in init_info:
                if mercado in init_info['result']:
                    actives_dict = init_info['result'][mercado].get('actives', {})
                    for act_id, data in actives_dict.items():
                        name = data.get('name', '').upper()
                        if name == nome_limpo or name.endswith(f".{nome_limpo}"):
                            registro["ids_por_mercado_init_info"][mercado] = int(act_id)

        # --- 3b. Simula a injeção do Mapeador Universal ---
        # Limpa o ativo das constantes para forçar re-injeção
        snapshot_id_antes = OP_code.ACTIVES.get(ativo, None)
        if ativo in OP_code.ACTIVES:
            del OP_code.ACTIVES[ativo]

        client.inject_asset_into_constants(ativo)
        id_apos_injecao = OP_code.ACTIVES.get(ativo, None)
        registro["id_injetado"] = id_apos_injecao

        # Determina de onde veio o ID injetado
        if id_apos_injecao is not None:
            fonte = "desconhecida"
            # Checa se veio dos opcodes nativos
            opcodes_bin = client.api.get_all_ACTIVES_OPCODE()
            if nome_limpo in opcodes_bin and opcodes_bin[nome_limpo] == id_apos_injecao:
                fonte = "opcodes_binarios"
            elif nome_sem_otc in opcodes_bin and opcodes_bin.get(nome_sem_otc) == id_apos_injecao:
                fonte = "opcodes_binarios_fallback_sem_otc"
            else:
                # Checa em qual mercado do init_data bate
                for mercado, mid in registro["ids_por_mercado"].items():
                    if mid == id_apos_injecao:
                        fonte = f"init_data_{mercado}"
                        break
                if fonte == "desconhecida":
                    for mercado, mid in registro["ids_por_mercado_init_info"].items():
                        if mid == id_apos_injecao:
                            fonte = f"init_info_{mercado}"
                            break
            registro["fonte_injecao"] = fonte

        # --- 3c. Prova de Vida: Baixa 1 vela e verifica o active_id retornado ---
        if id_apos_injecao is not None:
            try:
                ts_agora = client.get_now_ts()
                velas = await asyncio.wait_for(
                    client._run_in_executor(client.api.get_candles, ativo, 300, 1, ts_agora),
                    timeout=3.0
                )
                if velas and len(velas) > 0:
                    vela = velas[0]
                    # A vela retornada tem o campo 'active_id' que é a verdade da corretora
                    vela_active_id = vela.get('active_id', None)
                    registro["vela_active_id"] = vela_active_id
            except asyncio.TimeoutError:
                registro["vela_active_id"] = "TIMEOUT"
            except Exception as e:
                registro["vela_active_id"] = f"ERRO: {e}"

        # --- 3d. Determina status ---
        todos_ids = set(registro["ids_por_mercado"].values())
        id_inj = registro["id_injetado"]
        id_nat = registro["id_nativo_lib"]
        id_vela = registro["vela_active_id"]

        if id_inj is None:
            registro["status"] = "SEM_ID"
        elif len(todos_ids) > 1:
            # Mesmo nome, IDs diferentes em mercados distintos → RISCO de colisão
            if id_inj in todos_ids:
                # Verifica se o ID injetado é do mercado binary/turbo (o correto para M5)
                id_binary = registro["ids_por_mercado"].get("binary")
                id_turbo = registro["ids_por_mercado"].get("turbo")
                if id_inj == id_binary or id_inj == id_turbo:
                    registro["status"] = "OK_COM_CONFLITO"
                else:
                    registro["status"] = "🚨 MISMATCH_MERCADO"
            else:
                registro["status"] = "🚨 ID_FANTASMA"
        elif id_vela is not None and isinstance(id_vela, int) and id_inj != id_vela:
            registro["status"] = "🚨 MISMATCH_VELA"
        elif id_nat is not None and id_inj != id_nat:
            registro["status"] = "⚠️ DIVERGE_NATIVO"
        elif id_inj is not None:
            registro["status"] = "OK"
        else:
            registro["status"] = "INDEFINIDO"

        # Restaura o snapshot para não poluir entre iterações
        if snapshot_id_antes is not None:
            OP_code.ACTIVES[ativo] = snapshot_id_antes
        elif ativo in OP_code.ACTIVES:
            del OP_code.ACTIVES[ativo]

        resultados[ativo] = registro
        print(registro["status"])

        # Cooldown anti-rate-limit entre ativos
        await asyncio.sleep(0.5)

    # --- 4. GERA RELATÓRIO ---
    os.makedirs("logs", exist_ok=True)
    relatorio_path = os.path.join("logs", "auditoria_ids.json")
    with open(relatorio_path, "w", encoding="utf-8") as f:
        json.dump(resultados, f, indent=4, ensure_ascii=False, default=str)

    # --- 5. RESUMO NO TERMINAL ---
    print(f"\n{'='*70}")
    print(f"📊 RELATÓRIO DE AUDITORIA DE IDs — {len(resultados)} ativos analisados")
    print(f"{'='*70}")

    ok = sum(1 for r in resultados.values() if r["status"] == "OK")
    ok_conflito = sum(1 for r in resultados.values() if r["status"] == "OK_COM_CONFLITO")
    mismatch = sum(1 for r in resultados.values() if "MISMATCH" in r["status"] or "FANTASMA" in r["status"])
    diverge = sum(1 for r in resultados.values() if "DIVERGE" in r["status"])
    sem_id = sum(1 for r in resultados.values() if r["status"] == "SEM_ID")

    print(f"  ✅ OK:              {ok}")
    print(f"  ⚠️  OK c/ conflito:  {ok_conflito}")
    print(f"  🚨 MISMATCH:        {mismatch}")
    print(f"  ⚠️  Diverge nativo:  {diverge}")
    print(f"  ❌ Sem ID:          {sem_id}")

    if mismatch > 0:
        print(f"\n🚨 ATIVOS COM MISMATCH CRÍTICO:")
        for nome, r in resultados.items():
            if "MISMATCH" in r["status"] or "FANTASMA" in r["status"]:
                print(f"  ├── {nome}")
                print(f"  │   ID Injetado: {r['id_injetado']} (Fonte: {r['fonte_injecao']})")
                print(f"  │   IDs por mercado: {r['ids_por_mercado']}")
                print(f"  │   Vela active_id: {r['vela_active_id']}")
                print(f"  │   Na carteira: {'SIM ⚠️' if r['na_carteira_salva'] else 'não'}")

    if ok_conflito > 0:
        print(f"\n⚠️  ATIVOS COM CONFLITO DE IDs (mas injeção correta por ora):")
        for nome, r in resultados.items():
            if r["status"] == "OK_COM_CONFLITO":
                print(f"  ├── {nome}: {r['ids_por_mercado']}")

    print(f"\n💾 Relatório completo salvo em: {relatorio_path}")


if __name__ == "__main__":
    asyncio.run(auditar())
