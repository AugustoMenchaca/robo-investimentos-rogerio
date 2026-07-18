"""core/proxy_patch.py — Monkey-patches controlados para proxy HTTP na IQ Option API.

A biblioteca ``iqoptionapi`` (versão 7.1.1) não repassa parâmetros de proxy no
``IQ_Option`` nem no websocket. Este módulo aplica patches em runtime para:

1. Injetar ``proxies`` no construtor ``IQOptionAPI`` (usado pelo ``requests``).
2. Injetar ``http_proxy_host/port/auth/type`` no ``WebSocketApp.run_forever``.

Os patches são idempotentes e 100% reversíveis via ``remove_proxy_patches()``.
"""
import logging
from typing import Optional

logger = logging.getLogger("rogerio_m5")


def _build_requests_proxies(proxy: dict) -> dict:
    """Monta o dict de proxies consumido pela ``requests.Session``.

    Exemplo de retorno::

        {"http": "http://user:pass@proxy.example.com:8080",
         "https": "http://user:pass@proxy.example.com:8080"}
    """
    host = proxy["host"]
    port = proxy["port"]
    auth = proxy.get("auth")

    if auth and len(auth) == 2:
        url = f"http://{auth[0]}:{auth[1]}@{host}:{port}"
    else:
        url = f"http://{host}:{port}"

    return {"http": url, "https": url}


def _build_websocket_proxy_kwargs(proxy: dict) -> dict:
    """Monta os kwargs de proxy para ``WebSocketApp.run_forever``.

    O websocket-client espera::

        http_proxy_host, http_proxy_port, http_proxy_auth=(user, pass), proxy_type
    """
    kwargs = {
        "http_proxy_host": proxy["host"],
        "http_proxy_port": proxy["port"],
        "proxy_type": proxy.get("type", "http"),
    }

    auth = proxy.get("auth")
    if auth and len(auth) == 2:
        kwargs["http_proxy_auth"] = (auth[0], auth[1])

    return kwargs


def apply_proxy_patches(proxy: Optional[dict]) -> None:
    """Aplica monkey-patches para usar ``proxy`` nas chamadas HTTP/websocket.

    Args:
        proxy: dict no formato ``{"host": str, "port": int,
        "auth": [user, pass], "type": "http"}``. Se ``None`` ou vazio, a função
        não faz nada (preserva comportamento original).
    """
    if not proxy:
        return

    try:
        from iqoptionapi.stable_api import IQ_Option
        from iqoptionapi.api import IQOptionAPI
        import websocket
    except ImportError as exc:
        logger.error(f"Não foi possível importar iqoptionapi/websocket: {exc}")
        return

    host = proxy.get("host")
    port = proxy.get("port")
    if not host or not port:
        logger.warning("Proxy ignorado: host ou porta ausentes.")
        return

    # ---- Patch 1: IQ_Option.connect cria IQOptionAPI com proxies ----
    if not hasattr(IQ_Option, "_original_connect"):
        IQ_Option._original_connect = IQ_Option.connect

    original_connect = IQ_Option._original_connect
    proxies = _build_requests_proxies(proxy)

    def _patched_connect(self, sms_code=None):
        """Versão patcheada que passa proxies para IQOptionAPI."""
        try:
            self.api.close()
        except Exception:
            pass

        self.api = IQOptionAPI(
            "iqoption.com", self.email, self.password, proxies=proxies
        )
        logger.debug(f"IQOptionAPI criada com proxy HTTP: {host}:{port}")

        # 2FA — replicação fiel do fluxo original
        if sms_code is not None:
            self.api.setTokenSMS(self.resp_sms)
            status, reason = self.api.connect2fa(sms_code)
            if not status:
                return status, reason

        self.api.set_session(headers=self.SESSION_HEADER, cookies=self.SESSION_COOKIE)
        status, reason = self.api.connect()
        return status, reason

    if IQ_Option.connect is not _patched_connect:
        IQ_Option.connect = _patched_connect

    # ---- Patch 2: IQOptionAPI.start_websocket passa proxy no run_forever ----
    if not hasattr(IQOptionAPI, "_original_start_websocket"):
        IQOptionAPI._original_start_websocket = IQOptionAPI.start_websocket

    original_start_websocket = IQOptionAPI._original_start_websocket
    ws_kwargs = _build_websocket_proxy_kwargs(proxy)

    def _patched_start_websocket(self):
        """Versão patcheada que dispara o websocket através do proxy."""
        import iqoptionapi.global_value as global_value
        import ssl
        import threading

        global_value.check_websocket_if_connect = None
        global_value.check_websocket_if_error = False
        global_value.websocket_error_reason = None

        self.websocket_client = websocket.WebSocketApp(
            self.wss_url,
            on_message=self.websocket_client.on_message,
            on_error=self.websocket_client.on_error,
            on_close=self.websocket_client.on_close,
            on_open=self.websocket_client.on_open,
        )

        sslopt = {
            "check_hostname": False,
            "cert_reqs": ssl.CERT_NONE,
            "ca_certs": "cacert.pem",
        }

        self.websocket_thread = threading.Thread(
            target=self.websocket.run_forever,
            kwargs={"sslopt": sslopt, **ws_kwargs},
        )
        self.websocket_thread.daemon = True
        self.websocket_thread.start()

        while True:
            try:
                if global_value.check_websocket_if_error:
                    return False, global_value.websocket_error_reason
                if global_value.check_websocket_if_connect == 0:
                    return False, "Websocket connection closed."
                elif global_value.check_websocket_if_connect == 1:
                    return True, None
            except Exception:
                pass

    if IQOptionAPI.start_websocket is not _patched_start_websocket:
        IQOptionAPI.start_websocket = _patched_start_websocket

    logger.info(f"🌐 Proxy HTTP ativado: {host}:{port}")


def remove_proxy_patches() -> None:
    """Restaura as implementações originais de ``IQ_Option.connect`` e
    ``IQOptionAPI.start_websocket`` se os backups existirem."""
    try:
        from iqoptionapi.stable_api import IQ_Option
        from iqoptionapi.api import IQOptionAPI
    except ImportError:
        return

    if hasattr(IQ_Option, "_original_connect"):
        IQ_Option.connect = IQ_Option._original_connect
        delattr(IQ_Option, "_original_connect")

    if hasattr(IQOptionAPI, "_original_start_websocket"):
        IQOptionAPI.start_websocket = IQOptionAPI._original_start_websocket
        delattr(IQOptionAPI, "_original_start_websocket")

    logger.info("🌐 Proxy patches removidos.")
