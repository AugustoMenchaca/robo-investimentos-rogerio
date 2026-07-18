import asyncio
import json
from core.api_client import IQClient
import core.auth_manager as auth_manager
import iqoptionapi.constants as OP_code

async def main():
    settings = auth_manager.load_settings()
    client = IQClient(settings['email'], auth_manager.decode_password(settings['senha_b64']), "PRACTICE")
    await client.connect()

    print("Conectado. Buscando dados de inicialização profundos...")
    
    # Força a atualização do init_data
    init_data = getattr(client.api.api, 'initialization_data', {})
    
    ativos_alvo = ["EURUSD-OTC", "ALIBABA-OTC", "APPLE-OTC", "AUDCHF-OTC"]
    
    resultados = {}
    
    for ativo in ativos_alvo:
        nome_limpo = ativo.replace("-OTC", "")
        encontrado_em = []
        op_id = None
        
        for inst_type in ['binary', 'turbo', 'digital', 'crypto', 'forex', 'cfd', 'stocks']:
            if inst_type in init_data:
                actives = init_data[inst_type].get('actives', {})
                for act_id, data in actives.items():
                    name = data.get('name', '').upper()
                    if name == ativo or name == nome_limpo:
                        encontrado_em.append(inst_type)
                        op_id = act_id
                        
        resultados[ativo] = {
            "id": op_id,
            "instrumentos": encontrado_em,
            "in_constants": ativo in OP_code.ACTIVES
        }
        
    print(json.dumps(resultados, indent=4))
    
    # Testa a função get_all_ACTIVES_OPCODE nativa
    print("\nOpcodes Nativos da Biblioteca:")
    nativo = client.api.get_all_ACTIVES_OPCODE()
    for a in ativos_alvo:
        print(f"{a}: {nativo.get(a, 'Não encontrado')}")

if __name__ == "__main__":
    asyncio.run(main())