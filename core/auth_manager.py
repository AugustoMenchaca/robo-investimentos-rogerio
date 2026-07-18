import json
import os
import base64
import logging
from pathlib import Path
from typing import Optional, Dict, Any, List

logger = logging.getLogger('rogerio_m5')

SETTINGS_FILE = str(Path(__file__).parent.parent / "settings.json")

def save_settings(email: str, senha_b64: str, tipo_conta: str, ativos: list, valor_base: float, meta_lucro: float, stop_loss: float, auto_login: bool = False) -> None:
    data = {
        "email": email,
        "senha_b64": senha_b64,
        "tipo_conta": tipo_conta,
        "ativos": ativos,
        "valor_base": valor_base,
        "meta_lucro": meta_lucro,
        "stop_loss": stop_loss,
        "auto_login": auto_login
    }
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f)

def load_settings() -> Optional[Dict[str, Any]]:
    if not os.path.exists(SETTINGS_FILE):
        return None
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f"Falha ao carregar settings.json: {e}")
        return None

def _normalize_proxy(proxy: dict) -> Optional[dict]:
    """Sanitiza e valida um proxy do settings.json."""
    if not isinstance(proxy, dict):
        logger.warning(f"Proxy ignorado: entrada não é um dicionário: {proxy!r}")
        return None

    host = proxy.get("host")
    port = proxy.get("port")
    auth = proxy.get("auth")
    proxy_type = proxy.get("type", "http")

    if not isinstance(host, str) or not host.strip():
        logger.warning(f"Proxy ignorado: host inválido: {proxy!r}")
        return None

    if not isinstance(port, int) or not (1 <= port <= 65535):
        logger.warning(f"Proxy ignorado: porta inválida: {proxy!r}")
        return None

    normalized = {
        "host": host.strip(),
        "port": port,
        "type": str(proxy_type).lower() if isinstance(proxy_type, str) else "http",
    }

    if auth is not None:
        if isinstance(auth, list) and len(auth) == 2 and all(isinstance(item, str) for item in auth):
            normalized["auth"] = [auth[0], auth[1]]
        else:
            logger.warning(f"Proxy {host}:{port}: auth inválido, ignorado")

    return normalized


def load_proxies(settings_path: str = None) -> List[Dict[str, Any]]:
    """Carrega e normaliza a lista de proxies do settings.json."""
    try:
        if settings_path is None:
            settings = load_settings()
        else:
            if not os.path.exists(settings_path):
                return []
            with open(settings_path, "r", encoding="utf-8") as f:
                settings = json.load(f)
    except Exception as e:
        logger.warning(f"Falha ao carregar proxies: {e}")
        return []

    if not isinstance(settings, dict):
        return []

    proxies = settings.get("proxies", [])
    if not isinstance(proxies, list):
        logger.warning("Seção 'proxies' deve ser uma lista; ignorando.")
        return []

    normalized = []
    for proxy in proxies:
        clean = _normalize_proxy(proxy)
        if clean is not None:
            normalized.append(clean)

    return normalized


def get_proxy_for_worker(worker_index: int, settings_path: str = None) -> Optional[Dict[str, Any]]:
    """Retorna o proxy atribuído a um worker específico via round-robin."""
    proxies = load_proxies(settings_path)
    if not proxies:
        return None
    return proxies[worker_index % len(proxies)]


def encode_password(password: str) -> str:
    return base64.b64encode(password.encode("utf-8")).decode("utf-8")

def decode_password(b64_password: str) -> str:
    return base64.b64decode(b64_password.encode("utf-8")).decode("utf-8")