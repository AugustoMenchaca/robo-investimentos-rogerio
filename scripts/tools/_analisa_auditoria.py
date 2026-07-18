import json, sys
sys.stdout.reconfigure(encoding='utf-8')

data = json.load(open('logs/auditoria_ids.json', 'r', encoding='utf-8'))

print("=== EURUSD-OTC ===")
print(json.dumps(data.get('EURUSD-OTC', {}), indent=2))

print("\n=== APPLE-OTC ===")
print(json.dumps(data.get('APPLE-OTC', {}), indent=2))

print("\n=== NVDA/AMD-OTC ===")
print(json.dumps(data.get('NVDA/AMD-OTC', {}), indent=2))

print("\n--- Ativos com id_nativo_lib NOT null ---")
nativos = [k for k, v in data.items() if v.get('id_nativo_lib') is not None]
print(f"Total: {len(nativos)}")
for n in nativos[:20]:
    print(f"  {n}: nativo={data[n]['id_nativo_lib']} injetado={data[n]['id_injetado']}")

print("\n--- Ativos com ids_por_mercado com >1 mercado ---")
conflitos = [k for k, v in data.items() if len(v.get('ids_por_mercado', {})) > 1]
print(f"Total: {len(conflitos)}")
for k in conflitos:
    print(f"  {k}: {data[k]['ids_por_mercado']}")

print("\n--- Ativos com IDs DIFERENTES entre mercados ---")
divergentes = []
for k, v in data.items():
    ids_mercado = v.get('ids_por_mercado', {})
    ids_init_info = v.get('ids_por_mercado_init_info', {})
    all_ids = set(ids_mercado.values()) | set(ids_init_info.values())
    if len(all_ids) > 1:
        divergentes.append(k)
        print(f"  {k}: mercado={ids_mercado} init_info={ids_init_info} injetado={v['id_injetado']}")
print(f"Total divergentes: {len(divergentes)}")

print("\n--- Fontes de injecao ---")
from collections import Counter
fontes = Counter(v.get('fonte_injecao') for v in data.values())
for fonte, count in fontes.most_common():
    print(f"  {fonte}: {count}")

print("\n--- Ativos com vela_active_id preenchido ---")
com_vela = [k for k, v in data.items() if v.get('vela_active_id') is not None]
print(f"Total: {len(com_vela)}")
for k in com_vela[:10]:
    print(f"  {k}: vela_id={data[k]['vela_active_id']} injetado={data[k]['id_injetado']}")

print("\n--- Ativos da carteira salva ---")
carteira = [k for k, v in data.items() if v.get('na_carteira_salva')]
for k in carteira:
    v = data[k]
    print(f"  {k}: injetado={v['id_injetado']} fonte={v['fonte_injecao']} mercados={v['ids_por_mercado_init_info']}")
