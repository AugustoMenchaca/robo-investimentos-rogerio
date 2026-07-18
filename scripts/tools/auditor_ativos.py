import asyncio
import time
import logging
from core.api_client import IQClient

logger = logging.getLogger("rogerio_m5")

class AssetAuditor:
    def __init__(self, client: IQClient):
        self.client = client

    async def stress_test(self, ativos_info: list):
        """
        ativos_info: lista de dicts contendo {'nome': str, 'tipo_op': 'binary'}
        """
        print(f"🕵️ Auditando {len(ativos_info)} ativos em lotes de 10...")
        resultados = []
        lote_size = 10
        
        for i in range(0, len(ativos_info), lote_size):
            lote = ativos_info[i:i + lote_size]
            
            # Verificação de conexão antes de cada lote
            if not await self.client._run_in_executor(self.client.api.check_connect):
                print("⚠️ Conexão instável. Aguardando reconexão...")
                await self.client.connect(is_reconnect=True)
                await asyncio.sleep(2)

            tasks = [self._auditar_unico(info) for info in lote]
            resultados_lote = await asyncio.gather(*tasks)
            resultados.extend(resultados_lote)
            
            # Progresso
            print(f"✅ Lote {i//lote_size + 1} concluído ({len(resultados)}/{len(ativos_info)})")
            
            # Respiro para o socket não estourar
            await asyncio.sleep(1.5)

        return sorted(resultados, key=lambda x: x['score'], reverse=True)

    async def _auditar_unico(self, info):
        ativo = info['nome']
        tipo_op = info['tipo_op']
        
        try:
            # Busca candles (M1) via executor isolado do client
            ts_agora = int(time.time())
            candles = await self.client._run_in_executor(self.client.api.get_candles, ativo, 60, 100, ts_agora)
            
            if not candles or len(candles) < 5:
                return {
                    "ativo": ativo, "score": 0, "status": "MORTA", 
                    "motivo": "API Retornou Vazio (Fechado)", "tipo_op": tipo_op
                }

            # --- Métrica 1: Velas Mortas (Dojis) ---
            dojis = sum(1 for c in candles if c['open'] == c['close'])
            perc_doji = (dojis / len(candles)) * 100

            # --- Métrica 2: Gaps de Tempo ---
            timestamps = [c['from'] for c in candles]
            gaps = sum(1 for i in range(1, len(timestamps)) if timestamps[i] - timestamps[i-1] > 60)

            # Score base
            score = 100
            score -= (perc_doji * 3)
            score -= (gaps * 20)
            
            status = "ELITE" if score > 85 else "MÉDIA" if score > 55 else "TRASH"
            
            motivos = []
            if perc_doji > 10: motivos.append(f"{perc_doji:.0f}% Doji")
            if gaps > 0: motivos.append(f"{gaps} Gaps")

            return {
                "ativo": ativo,
                "score": max(0, score),
                "status": status,
                "motivo": " | ".join(motivos) if motivos else "Sinal Limpo",
                "tipo_op": tipo_op
            }

        except Exception as e:
            return {
                "ativo": ativo, "score": 0, "status": "ERRO", 
                "motivo": f"Falha: {str(e)[:20]}", "tipo_op": tipo_op
            }
