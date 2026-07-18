import asyncio
import logging
import time
import random
import socket
import math
from datetime import datetime
from iqoptionapi.stable_api import IQ_Option
from typing import Optional, List, Dict
from concurrent.futures import ThreadPoolExecutor
from core.errors import AssetNotResolvedError
from core.auth_manager import load_proxies

logger = logging.getLogger("rogerio_m5")
logger.setLevel(logging.INFO)
if not logger.handlers:
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    logger.addHandler(ch)

class IQClient:
    def __init__(self, email, senha, tipo_conta="PRACTICE", proxy_config: Optional[dict] = None):
        self.api = IQ_Option(email, senha)
        self.tipo_lock = asyncio.Lock() # Lock para evitar colisão de cache no socket
        self.tipo_conta = tipo_conta
        self.proxy_config = proxy_config
        self._proxy_list: List[dict] = load_proxies() if proxy_config else []
        self._proxy_index = self._find_proxy_index(proxy_config)
        self._proxy_direct_fallback = False
        
        # --- INFRAESTRUTURA DE ALTA PERFORMANCE (v2.3) ---
        # Pool dedicado para isolar chamadas síncronas (I/O)
        self._executor = ThreadPoolExecutor(max_workers=25, thread_name_prefix="IQ_HFT_")
        
        self._apply_anti_crash_patch()
        self._apply_stable_api_patch()
        
        if self.proxy_config:
            from core.proxy_patch import apply_proxy_patches
            apply_proxy_patches(self.proxy_config)
        
        self.server_time_drift = 0.0
        self.network_latency = 0.05
        self.ideal_trigger_ms = 950
        self.ema_alpha = 0.3
        self.payouts_cache = {}
        self._candles_cache = {} # Cache de velas: {ativo: (timestamp, dados)}
        
        # Âncora de alta resolução da CPU (Win32 Performance Counter)
        self._perf_anchor = time.perf_counter()
        self._time_anchor = time.time()
        
        self.ativos_monitorados = []
        # asyncio.Event como flag atômico (Single-thread safe, sem race condition)
        # Substitui flags booleanos simples que eram vulneráveis a re-entrada em connect()
        self._monitor_started = asyncio.Event()
        self._payout_updater_started = asyncio.Event()
        self._cached_init_info = None
        self._resolved_assets: Dict[str, int] = {}

    def _find_proxy_index(self, proxy: Optional[dict]) -> int:
        """Retorna o índice do proxy atual na lista carregada de settings.json."""
        if not proxy or not self._proxy_list:
            return 0
        for i, p in enumerate(self._proxy_list):
            if p["host"] == proxy.get("host") and p["port"] == proxy.get("port"):
                return i
        return 0

    def _rotate_proxy(self) -> bool:
        """Tenta o próximo proxy da lista. Retorna True se há próximo proxy,
        False se a lista esgotou e deve tentar conexão direta."""
        from core.proxy_patch import apply_proxy_patches, remove_proxy_patches

        remove_proxy_patches()

        if self._proxy_index + 1 < len(self._proxy_list):
            self._proxy_index += 1
            self.proxy_config = self._proxy_list[self._proxy_index]
            apply_proxy_patches(self.proxy_config)
            logger.warning(
                f"🌐 Proxy falhou. Tentando próximo proxy "
                f"({self._proxy_index + 1}/{len(self._proxy_list)}): "
                f"{self.proxy_config['host']}:{self.proxy_config['port']}"
            )
            return True

        # Esgotou proxies — tenta conexão direta
        self._proxy_direct_fallback = True
        self.proxy_config = None
        logger.warning("🌐 Todos os proxies falharam. Tentando conexão direta (sem proxy).")
        return False

    def _apply_proxy_patches(self):
        """Aplica patches de proxy se houver proxy_config."""
        if self.proxy_config:
            from core.proxy_patch import apply_proxy_patches
            apply_proxy_patches(self.proxy_config)

    def _apply_anti_crash_patch(self):
        """O Monkey Patch Definitivo: Intercepta o pipeline nativo e evita o bug dict/int das Ações OTC."""
        try:
            import iqoptionapi.ws.client as ws_client
            import iqoptionapi.constants as OP_code

            def safe_candle_generated_realtime(api, message, dict_queue_add):
                if message.get("name") == "candle-generated":
                    active_id = message["msg"]["active_id"]
                    # Mapeia TODOS os nomes que dividem esse ID (ex: "ALIBABA" e "ALIBABA-OTC")
                    names = [k for k, v in OP_code.ACTIVES.items() if v == active_id]
                    
                    size = int(message["msg"]["size"])
                    from_ = int(message["msg"]["from"])
                    msg = message["msg"]
                    
                    for active in names:
                        if active in api.real_time_candles_maxdict_table and size in api.real_time_candles_maxdict_table[active]:
                            maxdict = api.real_time_candles_maxdict_table[active][size]
                            if isinstance(maxdict, dict): continue # Vacina: ignora se for dict
                            dict_queue_add(api.real_time_candles, maxdict, active, size, from_, msg)
                            api.candle_generated_check[active][size] = True

            ws_client.candle_generated_realtime = safe_candle_generated_realtime
            logger.info("🛡️ Anti-Crash Patch aplicado com sucesso na biblioteca base.")
        except Exception as e:
            logger.debug(f"Falha no patch: {e}")

    def _apply_stable_api_patch(self):
        """
        Intercepta a stable_api para silenciar o erro 'not found on consts' 
        e realizar injeção automática de ativos em tempo de execução.
        """
        try:
            from iqoptionapi.stable_api import IQ_Option
            import iqoptionapi.constants as OP_code
            import logging
            
            orig_get_candles = IQ_Option.get_candles
            parent_self = self # Referência ao IQClient

            def patched_get_candles(api_self, ACTIVES, interval, count, endtime):
                # Tenta injetar se não existir
                if ACTIVES not in OP_code.ACTIVES:
                    parent_self.inject_asset_into_constants(ACTIVES)
                
                # Se ainda não existir, alerta e interrompe o fluxo com erro explícito
                if ACTIVES not in OP_code.ACTIVES:
                    logger.warning(f"Ativo {ACTIVES} não resolvido em OP_code.ACTIVES ao obter candles.")
                    raise AssetNotResolvedError(f"Ativo '{ACTIVES}' não encontrado em OP_code.ACTIVES ao obter candles")
                
                return orig_get_candles(api_self, ACTIVES, interval, count, endtime)

            IQ_Option.get_candles = patched_get_candles
            logger.info("💉 Stable API Patch: Erros de constantes silenciados e injeção ativa.")
        except Exception as e:
            logger.debug(f"Falha ao patchear stable_api: {e}")

    async def _run_in_executor(self, func, *args):
        """Executa funções síncronas no pool isolado do robô."""
        # get_running_loop() é o correto para uso dentro de coroutines (Python 3.10+)
        # get_event_loop() está depreciado e pode criar loops órfãos em contextos nested.
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._executor, func, *args)

    def _check_network(self) -> bool:
        """Gatekeeper de rede: testa conectividade antes de bombardear a corretora."""
        try:
            # Usa HTTPS (443) em vez de DNS (53) pois firewalls costumam bloquear a 53 direta.
            socket.create_connection(("dns.google", 443), timeout=3.0)
            return True
        except OSError:
            pass
        return False

    async def connect(self, is_reconnect=False, status_dict_ref=None, ativo_name=None):
        """
        Sistema de Conexão Resiliente v4.0 (Gatekeeper + Exponential Backoff).
        Nunca desiste e protege o IP contra Rate Limits.
        """
        tentativa = 0
        proxy_tentativa = 0
        while True:
            # 0. APLICA PATCH DE PROXY (caso tenha rotacionado)
            if self.proxy_config and not self._proxy_direct_fallback:
                self._apply_proxy_patches()

            # 1. GATEKEEPER DE REDE
            if not await self._run_in_executor(self._check_network):
                logger.warning("🔌 Internet local offline. Aguardando rede retornar...")
                if status_dict_ref and ativo_name and ativo_name in status_dict_ref:
                    data = status_dict_ref[ativo_name]
                    data["fase"] = "AGUARDANDO REDE"
                    data["heartbeat"] = time.time()
                    status_dict_ref[ativo_name] = data
                await asyncio.sleep(5.0)
                continue # Pula a tentativa com a IQ Option

            # 2. TENTATIVA DE LOGIN/RECONEXÃO
            try:
                t_inicio = time.perf_counter()
                logger.debug("Chamando api.connect()...")
                task = asyncio.create_task(self._run_in_executor(self.api.connect))
                done, pending = await asyncio.wait([task], timeout=10.0)
                if not done:
                    raise TimeoutError("api.connect timed out in thread!")
                status, reason = task.result()
                logger.debug(f"api.connect() retornou status={status}, reason={reason}")
                t_socket = (time.perf_counter() - t_inicio) * 1000

                if status:
                    # Sucesso
                    logger.debug("Chamando change_balance...")
                    await self._run_in_executor(self.api.change_balance, self.tipo_conta)
                    logger.debug("Chamando sync_clock...")
                    await self.sync_clock(samples=10)
                    logger.debug("sync_clock concluído.")

                    if is_reconnect and self.ativos_monitorados:
                        await self.start_candles_stream(self.ativos_monitorados)

                    # asyncio.Event.set() é atômico no single-thread do asyncio:
                    # garante exatamente UMA task de monitor e UMA de payout por instância.
                    if not self._monitor_started.is_set():
                        self._monitor_started.set()
                        asyncio.create_task(self._monitor_connection())

                    if not self._payout_updater_started.is_set():
                        self._payout_updater_started.set()
                        asyncio.create_task(self._run_payout_updater())

                    logger.info(f"✅ Conexão estabelecida com sucesso ({t_socket:.1f}ms).")
                    
                    if status_dict_ref and ativo_name:
                         # Preserva o estado de lockdown e P&L injetado ou reidratado
                         data = status_dict_ref.get(ativo_name, {"pnl": 0.0, "lockdown": False})
                         data["fase"] = "CONECTADO"
                         data["heartbeat"] = time.time()
                         status_dict_ref[ativo_name] = data
                         
                    return True
                else:
                    if "invalid_credentials" in str(reason):
                        logger.error("\n❌ CREDENCIAIS INVÁLIDAS: E-mail ou Senha incorretos.")
                        return False 
                    
                    logger.warning(f"⚠️ Acesso negado pela corretora ({reason}).")

            except Exception as e:
                logger.error(f"🚨 Erro no socket de conexão: {e}")

            # 2.5 ROTACIONA PROXY SE CONFIGURADO
            if self.proxy_config and not self._proxy_direct_fallback:
                proxy_tentativa += 1
                if proxy_tentativa >= 3:
                    proxy_tentativa = 0
                    tentativa = 0  # reseta backoff ao mudar de proxy
                    if not self._rotate_proxy():
                        # Esgotou proxies; próxima iteração tenta conexão direta
                        pass
                    continue  # tenta imediatamente com novo proxy ou direto

            # 3. BACKOFF EXPONENCIAL
            tentativa += 1
            # Delay: 2, 4, 8, 16, 32, 60 (Teto de 60s para não ficar muito lento quando voltar)
            delay = min(math.pow(2, tentativa), 60) + random.uniform(1.0, 5.0)
            
            logger.warning(f"⏳ IQ Option bloqueou o IP temporariamente. Aguardando {delay:.1f}s (Tentativa {tentativa})...")

            
            if status_dict_ref and ativo_name and ativo_name in status_dict_ref:
                 data = status_dict_ref[ativo_name]
                 data["fase"] = "RECONECTANDO"
                 # Atualiza heartbeat ANTES de dormir
                 data["heartbeat"] = time.time()
                 status_dict_ref[ativo_name] = data
            
            # Loop de dormida fracionada para continuar pulsando o heartbeat
            tempo_dormido = 0.0
            while tempo_dormido < delay:
                 await asyncio.sleep(1.0)
                 tempo_dormido += 1.0
                 if status_dict_ref and ativo_name and ativo_name in status_dict_ref:
                     data = status_dict_ref[ativo_name]
                     data["heartbeat"] = time.time()
                     status_dict_ref[ativo_name] = data
            
            # 4. LIMPEZA DE ESTADO (A cada 3 tentativas)
            if tentativa % 3 == 0:
                logger.debug("🧹 Limpando instância da API para expurgar cookies/tokens...")
                email = self.api.email
                senha = self.api.password
                self.api = IQ_Option(email, senha)
    async def _run_payout_updater(self):
        """Atualiza o cache de payouts em background a cada 30 segundos."""
        while True:
            try:
                if await self._run_in_executor(self.api.check_connect):
                    payouts = await self._run_in_executor(self.api.get_all_profit)
                    for nome, p in payouts.items():
                        pay = float(p.get("turbo", 0) if isinstance(p, dict) else p)
                        self.payouts_cache[nome] = pay
            except Exception as e:
                logger.debug(f"[PAYOUT_UPDATER] {e}")
            await asyncio.sleep(30)

    def get_payout(self, ativo: str) -> float:
        return self.payouts_cache.get(ativo, 0.0)

    async def sync_clock(self, samples=3):
        """Calcula drift e latência com EMA ultra-rápida para HFT."""
        try:
            latencias = []
            drifts = []
            for _ in range(samples):
                t_envio = time.perf_counter()
                try:
                    # Uso de pool isolado e wait_for
                    server_ts = await asyncio.wait_for(
                        self._run_in_executor(self.api.get_server_timestamp), 
                        timeout=0.5
                    )
                except Exception as e:
                    logger.debug(f"[SYNC_CLOCK] Amostra descartada: {e}")
                    continue

                t_chegada = time.perf_counter()
                rtt = t_chegada - t_envio
                latencias.append(rtt / 2.0)
                
                # Drift em relação à âncora monotônica (Independente de saltos no time.time())
                local_high_res = self._time_anchor + (t_chegada - self._perf_anchor)
                drifts.append(server_ts - local_high_res)
                await asyncio.sleep(0.01)

            if not latencias: return

            avg_lat = sum(latencias) / len(latencias)
            avg_drift = sum(drifts) / len(drifts)

            # EMA de calibração
            self.network_latency = (self.ema_alpha * avg_lat) + ((1 - self.ema_alpha) * self.network_latency)
            self.server_time_drift = avg_drift
            
            # Calibração do gatilho Sniper
            self.ideal_trigger_ms = int(1000 - (self.network_latency * 1000) - 50)
            self.ideal_trigger_ms = max(500, min(990, self.ideal_trigger_ms))
            
            logger.debug(f"⚙️ Calibração: Latência {self.network_latency*1000:.1f}ms | Gatilho: :{self.ideal_trigger_ms}ms")
        except Exception as e:
            logger.warning(f"[SYNC_CLOCK] Calibração falhou: {e}")

    async def _monitor_connection(self):
        """Monitor de resiliência que reconecta automaticamente e mantém o worker vivo."""
        while True:
            await asyncio.sleep(10 + random.uniform(1.0, 5.0)) 
            try:
                is_connected = False
                try:
                    is_connected = await asyncio.wait_for(
                        self._run_in_executor(self.api.check_connect), 
                        timeout=5.0
                    )
                except asyncio.TimeoutError:
                    logger.error("🚨 Timeout no socket detectado (Deadlock).")
                
                if not is_connected:
                    logger.warning("⚠️ Conexão perdida! Monitor iniciando protocolo de recuperação passiva...")
                    await asyncio.sleep(random.uniform(0.5, 3.0))
                    # A reconexão agora é infinita e gerencia o backoff.
                    # Se retornar True, a rede/corretora voltou.
                    if await self.connect(is_reconnect=True):
                        logger.info("✅ Recuperação bem-sucedida pelo Monitor.")
                        self.needs_resync = True
                    else:
                        # Só chega aqui se forem credenciais inválidas durante o loop de reconexão (raro)
                        logger.error("🚨 Falha fatal na reconexão (Credenciais bloqueadas permanentemente).")
                else:
                    await self.sync_clock(samples=2)
            except Exception as e:
                logger.error(f"🚨 Erro no monitor: {e}")

    def get_now(self) -> datetime:
        return datetime.fromtimestamp(self.get_now_ts())

    def get_now_ts(self) -> float:
        """Relógio de alta resolução sincronizado com o drift do servidor."""
        elapsed = time.perf_counter() - self._perf_anchor
        return self._time_anchor + elapsed + self.server_time_drift

    def inject_asset_into_constants(self, ativo: str):
        """
        [MAPEADOR UNIVERSAL v5.0]
        Busca o ID real do ativo em TODOS os mercados da corretora (Binary, Digital, Crypto, Stocks)
        usando os dados brutos de inicialização, resolvendo 'not found on consts' até para sintéticos.
        """
        try:
            import iqoptionapi.constants as OP_code

            ativo_key = str(ativo).strip().upper()

            if ativo_key in self._resolved_assets:
                OP_code.ACTIVES[ativo] = self._resolved_assets[ativo_key]
                return

            if ativo in OP_code.ACTIVES:
                self._resolved_assets[ativo_key] = OP_code.ACTIVES[ativo]
                return
            
            # --- VACINA CONTRA ID NUMÉRICO DIRETO ---
            try:
                if isinstance(ativo, int) or (isinstance(ativo, str) and ativo.strip().isdigit()):
                    op_id = int(ativo)
                    OP_code.ACTIVES[str(ativo).strip()] = op_id
                    OP_code.ACTIVES[op_id] = op_id
                    logger.debug(f"💉 [VACINA] Ativo numérico detectado ({ativo}). Mapeado diretamente para ID {op_id} em OP_code.ACTIVES.")
                    return
            except Exception as ve:
                logger.debug(f"⚠️ Erro ao aplicar vacina de ID numérico para {ativo}: {ve}")
            
            # Se já está injetado, ignora
            if ativo in OP_code.ACTIVES:
                return

            # Busca o DNA completo da corretora (Digital, Binary, Turbo, etc)
            # Nota: self.api.api.initialization_data contém o dump do 'initialization-data'
            init_data = getattr(self.api.api, 'initialization_data', {})
            
            op_id = None
            nome_limpo = ativo.upper().strip()
            nome_sem_otc = nome_limpo.replace("-OTC", "")

            # 1. Tenta buscar no dicionário de Opcodes da API (Binárias/Turbo)
            opcodes_binarios = self.api.get_all_ACTIVES_OPCODE()
            if nome_limpo in opcodes_binarios:
                op_id = opcodes_binarios[nome_limpo]
            elif "-OTC" not in nome_limpo and nome_sem_otc in opcodes_binarios:
                # Só faz o fallback para o nome base se o ativo NÃO for expressamente OTC.
                # Isso impede que o ALIBABA-OTC pegue o ID 87 do ALIBABA aberto.
                op_id = opcodes_binarios[nome_sem_otc]

            # 2. Busca robusta pelo init_info oficial da corretora (Resolve o prefixo 'front.')
            if op_id is None:
                try:
                    if self._cached_init_info is None:
                        logger.info("📡 [BOOT] Baixando mapa de inicialização (get_all_init) da corretora pela primeira vez...")
                        self._cached_init_info = self.api.get_all_init()
                    init_info = self._cached_init_info
                    if isinstance(init_info, dict) and 'result' in init_info:
                        for inst_type in ['binary', 'turbo']:
                            if inst_type in init_info['result']:
                                actives_dict = init_info['result'][inst_type].get('actives', {})
                                for act_id, data in actives_dict.items():
                                    name = data.get('name', '').upper()
                                    # Corrige casos como 'FRONT.ALIBABA-OTC'
                                    if name == nome_limpo or name.endswith(f".{nome_limpo}"):
                                        op_id = int(act_id)
                                        break
                            if op_id: break
                except Exception as e:
                    logger.debug(f"⚠️ Erro ao varrer init_info em {ativo}: {e}")

            # 3. Se não achou, faz uma varredura profunda no DNA (Digital/Crypto/Stocks)
            if op_id is None and init_data:
                # O 'initialization_data' contém listas como 'binary', 'digital', 'turbo', etc.
                for instrument_type in ['binary', 'turbo', 'digital', 'crypto', 'forex', 'cfd', 'stocks', 'indices', 'equities']:
                    if instrument_type in init_data:
                        assets_list = init_data[instrument_type].get('actives', {})
                        for act_id, data in assets_list.items():
                            name = data.get('name', '').upper()
                            # Proteção estrita: impede match cruzado de ativos normais para OTC e vice-versa
                            if ("-OTC" in ativo and "-OTC" not in name) or ("-OTC" not in ativo and "-OTC" in name):
                                continue
                            if name == nome_limpo or name == nome_sem_otc or name.replace(" ", "") == nome_sem_otc:
                                op_id = int(act_id)
                                break
                    if op_id: break

            # Marca se o lookup direto (não sintético) já resolveu um ID
            direct_lookup_ok = op_id is not None

            # 4. Tratamento Especial para Sintéticos (ex: NVDA/AMD-OTC)
            if op_id is None and "/" in nome_sem_otc:
                # Muitos sintéticos são listados com nomes ligeiramente diferentes no init_data
                for instrument_type in ['digital', 'turbo']:
                    if instrument_type in init_data:
                        assets_list = init_data[instrument_type].get('actives', {})
                        for act_id, data in assets_list.items():
                            desc = data.get('description', '').upper()
                            # Extrai as partes para não depender da barra. (ex: GOOGLE e MSFT)
                            partes_nome = nome_sem_otc.split("/")
                            if all(parte in desc for parte in partes_nome):
                                op_id = int(act_id)
                                break
                    if op_id: break

            if op_id is not None and not direct_lookup_ok:
                logger.warning(f"⚠️ [FALLBACK SINTÉTICO] Ativo {ativo} resolvido por correspondência de partes. op_id={op_id}, nome_match={nome_sem_otc}")

            if op_id is not None:
                OP_code.ACTIVES[ativo] = op_id
                self._resolved_assets[ativo_key] = op_id
                logger.debug(f"💉 [UNIVERSAL] Ativo {ativo} -> ID {op_id} injetado com sucesso.")
            else:
                # Log visível para facilitar diagnóstico quando um ativo não é resolvido
                logger.warning(f"⚠️ [UNIVERSAL] ID não localizado para {ativo}")

        except Exception as e:
            logger.debug(f"❌ Erro no Mapeador Universal para {ativo}: {e}")

    async def start_candles_stream(self, ativos: List[str]) -> bool:
        """Inicia streams de velas com verificação de sucesso e injeção de segurança."""
        self.ativos_monitorados = []
        sucesso_total = True
        
        async def _start_single(ativo):
            try:
                self.inject_asset_into_constants(ativo)
                # Verifica se o ID foi realmente injetado antes de tentar o stream
                import iqoptionapi.constants as OP_code
                if ativo not in OP_code.ACTIVES:
                    logger.warning(f"🚫 [STREAM] Abortado: Ativo {ativo} sem ID nas constantes.")
                    return False

                t_stream = time.perf_counter()
                # Chama a API real via executor para não travar o loop
                await self._run_in_executor(self.api.start_candles_stream, ativo, 300, 20)
                t_total = (time.perf_counter() - t_stream) * 1000
                self.ativos_monitorados.append(ativo)
                logger.debug(f"📡 Stream: {ativo} (M5) iniciado em {t_total:.1f}ms")
                return True
            except Exception as e:
                logger.warning(f"⚠️ Erro ao iniciar stream para {ativo}: {e}")
                return False

        if ativos:
            results = await asyncio.gather(*[_start_single(a) for a in ativos])
            sucesso_total = all(results)
            logger.info(f"✅ {len(self.ativos_monitorados)}/{len(ativos)} streams ativos.")
        
        return sucesso_total

    async def get_latest_candles(self, ativo: str, count: int = 10, real_time: bool = True, bypass_cache: bool = False) -> List[dict]:
        """Recupera velas com isolamento de pool, cache inteligente e proteção anti-estagnação."""
        ts_agora = self.get_now_ts()
        
        # 1. Filtro de Cache (2s para HFT, exceto se bypass for solicitado)
        if not bypass_cache and real_time and ativo in self._candles_cache:
            ts_cache, dados_cache = self._candles_cache[ativo]
            if ts_agora - ts_cache < 2.0:
                logger.debug(f"📊 [CACHE] Retornando {len(dados_cache[-count:])} velas para {ativo} (Delay: {ts_agora - ts_cache:.2f}s)")
                return dados_cache[-count:]

        try:
            # 2. Modo Histórico (fallback ou análise profunda)
            if not real_time:
                res = await self._run_in_executor(self.api.get_candles, ativo, 300, count, ts_agora)
                logger.debug(f"📊 [HISTÓRICO] Velas brutas de {ativo}: {res}")
                return res if res else []

            # 3. Modo Real Time (via Thread Lock para integridade do socket)
            async with self.tipo_lock:
                res = await self._run_in_executor(self.api.get_realtime_candles, ativo, 300)
                if not isinstance(res, dict) or not res: 
                    logger.debug(f"⚠️ [REALTIME] Dicionário de velas vazio ou inválido para {ativo}: {res}")
                    return []

                velas = []
                # Ordena por timestamp para garantir cronologia
                sorted_ts = sorted(res.keys(), key=lambda x: int(x))
                for ts in sorted_ts:
                    try:
                        v = res[ts].copy()
                        v["from"] = int(ts)
                        # Garante que campos essenciais existam
                        if all(k in v for k in ("open", "close", "min", "max")):
                            velas.append(v)
                    except Exception as e:
                        logger.debug(f"[CANDLE_PARSER] Vela ignorada (ts={ts}): {e}")
                        continue
                
                # Vacina contra dados corrompidos ou insuficientes
                if not velas:
                    logger.debug(f"⚠️ [REALTIME] Nenhuma vela válida extraída para {ativo} a partir de {res}")
                    return []

                logger.debug(f"📊 [REALTIME] {len(velas)} velas extraídas para {ativo}. Última: {velas[-1]}")

                # 4. Proteção de Cache Ativa
                self._candles_cache[ativo] = (ts_agora, velas)
                return velas[-count:]

        except Exception as e:
            logger.debug(f"⚠️ Erro ao extrair velas para {ativo}: {e}")
            return []

    async def buy(self, valor, ativo, direcao, duracao):
        # --- VALIDAÇÃO DO ATIVO ANTES DE QUALQUER CHAMADA À API ---
        ativo = str(ativo).strip().upper()
        if ativo.isdigit():
            raise AssetNotResolvedError(f"Ativo inválido (numérico): {ativo}")

        import iqoptionapi.constants as OP_code
        self.inject_asset_into_constants(ativo)
        if ativo not in OP_code.ACTIVES:
            raise AssetNotResolvedError(f"Ativo não resolvido nas constantes da IQ Option: {ativo}")

        if not await self._run_in_executor(self.api.check_connect):
            if not await self.connect(is_reconnect=True):
                return False, "Erro de reconexão"
        try:
            saldo_antes = await self._run_in_executor(self.api.get_balance)
            logger.info(f"🔎 [AUDITORIA IQ] Verificando Saldo ANTES da entrada ({direcao.upper()} ${valor}): ${saldo_antes}")
            
            # Envelopado com timeout de 5 segundos para evitar congelamento no Sniper
            status, id_ordem = await asyncio.wait_for(
                self._run_in_executor(self.api.buy, valor, ativo, direcao, duracao),
                timeout=5.0
            )
            
            saldo_depois = await self._run_in_executor(self.api.get_balance)
            diferenca = saldo_antes - saldo_depois if saldo_antes and saldo_depois else 0
            logger.info(f"🔎 [AUDITORIA IQ] Saldo DEPOIS do disparo: ${saldo_depois} | Abatido da conta: ${diferenca:.2f} (Retorno Oficial API: {status})")
            
            return status, id_ordem
        except asyncio.TimeoutError:
            logger.error(f"❌ Timeout no disparo para {ativo}. A corretora não respondeu a tempo (Anti-Deadlock).")
            return False, "TIMEOUT"
        except Exception as e:
            logger.error(f"❌ Erro crítico no envio da ordem para {ativo}: {e}")
            return False, str(e)

    async def recover_lost_order(self, ativo, valor, direcao, timestamp_aprox):
        """Trincheira de Validação: Tenta encontrar uma ordem 'fantasma' na corretora baseada no valor e timing."""
        try:
            # get_optioninfo_v2 puxa o histórico mais recente (abertas/fechadas). 
            status, ordens = await self._run_in_executor(self.api.get_optioninfo_v2, 20)
            if status and isinstance(ordens, list):
                for ord_data in ordens:
                    created_ts = ord_data.get("created", 0)
                    amount = ord_data.get("amount", 0)
                    # Se foi criada numa janela de até 15s do nosso disparo e tem o valor exato da nossa tentativa
                    if abs(created_ts - timestamp_aprox) <= 15 and amount == valor:
                        return ord_data.get("id")
        except Exception as e:
            logger.debug(f"⚠️ Erro ao tentar recuperar ordem fantasma: {e}")
        return None

    async def check_win(self, id_ordem, valor, timeout=360):
        if id_ordem is None: return -valor
        deadline = self.get_now_ts() + timeout
        while self.get_now_ts() < deadline:
            try:
                win, lucro = await self._run_in_executor(self.api.check_win_v4, id_ordem)
                if win is not None: return float(lucro)
            except Exception as e:
                logger.debug(f"[CHECK_WIN] Polling ordem {id_ordem}: {e}")
            await asyncio.sleep(1)
        return -valor

    async def get_valid_otc_assets(self, min_payout: float = 0.70, ativos_alvo: List[str] = None) -> List[str]:
        """
        [MOTOR DE DESCOBERTA OTC v5.0 - ANTI-DEADLOCK & PROVA DE VIDA]
        Validando os ativos pelo Payout, injeção do ID, e forçando o download de um bloco M5 
        para garantir que a moeda não é fantasma e tem histórico suficiente para a MDE.
        """
        logger.info(f"🔍 Iniciando varredura rápida de ativos OTC (Min Payout: {int(min_payout*100)}%)...")
        
        try:
            if not getattr(self.api.api, 'initialization_data', None):
                await self._run_in_executor(self.api.get_all_init)
            
            payouts = self.payouts_cache
            
            if ativos_alvo:
                candidatos_nomes = ativos_alvo
            else:
                candidatos_nomes = [a for a in payouts.keys() if "-OTC" in a and payouts[a] >= min_payout]
            
            if not candidatos_nomes:
                return []

            for nome in candidatos_nomes:
                self.inject_asset_into_constants(nome)

            validos = []
            import iqoptionapi.constants as OP_code
            
            for ativo in candidatos_nomes:
                # 1. Se injetou com sucesso nas constantes da lib:
                if ativo in OP_code.ACTIVES:
                    # 2. Se o payout satisfaz a regra (caso venha do ativos_alvo)
                    if self.get_payout(ativo) < min_payout:
                        logger.debug(f"⚠️ [VITALIDADE] {ativo} rejeitado: Payout baixo ({int(self.get_payout(ativo)*100)}%).")
                        continue
                    
                    # 3. Prova de Vida Ativa: O ativo DEVE retornar pelo menos 15 velas para a MDE
                    try:
                        ts_agora = self.get_now_ts()
                        # Baixa 15 velas de 5 minutos (300s). Protegido contra deadlock com timeout rígido de 2s.
                        res_velas = await asyncio.wait_for(
                            self._run_in_executor(self.api.get_candles, ativo, 300, 15, ts_agora),
                            timeout=2.0
                        )
                        
                        if not res_velas or len(res_velas) < 15:
                            qtd_retornada = len(res_velas) if res_velas else 0
                            logger.debug(f"⚠️ [VITALIDADE] {ativo} rejeitado: Retornou apenas {qtd_retornada}/15 velas (Corrompido/Fechado).")
                            continue
                        
                        # Valida se as velas pertencem ao ciclo atual (tolerância de no máximo 30 minutos)
                        ultima_vela_ts = int(res_velas[-1].get("from", 0))
                        if ts_agora - ultima_vela_ts > 1800: # 30 min em segundos
                            logger.debug(f"⚠️ [VITALIDADE] {ativo} rejeitado: Histórico obsoleto (Drift de {(ts_agora - ultima_vela_ts)/60:.1f} min).")
                            continue
                            
                    except asyncio.TimeoutError:
                        logger.debug(f"⚠️ [VITALIDADE] {ativo} rejeitado: Timeout ao buscar histórico (Ativo Fantasma ou Congelado).")
                        continue
                    except Exception as e:
                        logger.debug(f"⚠️ [VITALIDADE] {ativo} rejeitado com erro na Prova de Vida: {e}")
                        continue
                    
                    validos.append(ativo)
                else:
                    logger.debug(f"⚠️ [VITALIDADE] {ativo} rejeitado: ID Oculto ou Inválido na corretora.")

            logger.info(f"✅ Varredura com Prova de Vida concluída. {len(validos)} ativos operáveis.")
            return sorted(validos)
            
        except Exception as e:
            logger.error(f"❌ Erro crítico na varredura OTC: {e}")
            return []
