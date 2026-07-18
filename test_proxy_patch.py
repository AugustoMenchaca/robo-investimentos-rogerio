"""test_proxy_patch.py — Testes TDD para monkey-patches de proxy HTTP.

Estes testes provam que ``apply_proxy_patches`` repassa corretamente as
configurações de proxy para:

1. O construtor ``IQOptionAPI`` (usado pelo ``requests``);
2. O ``WebSocketApp.run_forever`` (websocket-client);
3. E que ``IQClient`` persiste a configuração de proxy recebida.
"""
import threading

import pytest
import websocket
from iqoptionapi.api import IQOptionAPI
from iqoptionapi.stable_api import IQ_Option
import iqoptionapi.global_value as global_value

from core.api_client import IQClient
from core.proxy_patch import apply_proxy_patches, remove_proxy_patches


PROXY_FULL = {
    "host": "proxy.example.com",
    "port": 8080,
    "auth": ["user", "pass"],
}

PROXY_FULL_URL = "http://user:pass@proxy.example.com:8080"


@pytest.fixture(autouse=True)
def cleanup_proxy_patches():
    """Garante que os patches de proxy são removidos ao final de cada teste."""
    yield
    remove_proxy_patches()


def test_apply_proxy_patches_passes_proxies_to_api(monkeypatch):
    """O patch deve injetar o dict ``proxies`` no construtor ``IQOptionAPI``."""
    remove_proxy_patches()
    apply_proxy_patches(PROXY_FULL)

    captured = {}

    def fake_init(self, *args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs

    monkeypatch.setattr(IQOptionAPI, "__init__", fake_init)

    option = IQ_Option("email", "pass")
    try:
        option.connect()
    except Exception:
        # A conexão real pode falhar; só queremos capturar o construtor.
        pass

    assert captured.get("kwargs", {}).get("proxies") == {
        "http": PROXY_FULL_URL,
        "https": PROXY_FULL_URL,
    }


def test_apply_proxy_patches_passes_proxy_to_websocket(monkeypatch):
    """O patch deve repassar http_proxy_* para ``WebSocketApp.run_forever``."""
    remove_proxy_patches()
    apply_proxy_patches(PROXY_FULL)

    captured = {}

    class FakeWebSocketApp:
        """WebSocketApp falso que expõe ``wss`` (compatível com a property
        ``IQOptionAPI.websocket``) e registra os kwargs de ``run_forever``."""

        def __init__(self, *args, **kwargs):
            self.wss = self
            self.init_kwargs = kwargs

        def run_forever(self, **kwargs):
            captured["run_forever_kwargs"] = kwargs
            global_value.check_websocket_if_connect = 1

    monkeypatch.setattr(websocket, "WebSocketApp", FakeWebSocketApp)

    # Faz com que ``Thread.start`` execute o alvo de forma síncrona,
    # eliminando a corrida com o ``while True`` de ``start_websocket``.
    def fake_thread_start(self):
        self._target(*self._args, **self._kwargs)

    monkeypatch.setattr(threading.Thread, "start", fake_thread_start)

    # ``IQOptionAPI.start_websocket`` precisa de um objeto com callbacks
    # no atributo ``websocket_client`` antes de sobrescrevê-lo.
    fake_ws_client = type(
        "FakeWebsocketClient",
        (),
        {
            "on_message": lambda *a, **k: None,
            "on_error": lambda *a, **k: None,
            "on_close": lambda *a, **k: None,
            "on_open": lambda *a, **k: None,
        },
    )()

    api = IQOptionAPI("iqoption.com", "email", "pass")
    api.websocket_client = fake_ws_client

    try:
        api.start_websocket()
    except Exception:
        pass

    run_kwargs = captured["run_forever_kwargs"]
    assert run_kwargs["http_proxy_host"] == "proxy.example.com"
    assert run_kwargs["http_proxy_port"] == 8080
    assert run_kwargs["http_proxy_auth"] == ("user", "pass")
    assert run_kwargs["proxy_type"] == "http"


def test_apply_proxy_patches_no_proxy_does_nothing():
    """Com ``proxy=None`` nenhum monkeypatch deve ser aplicado."""
    remove_proxy_patches()
    original_connect = IQ_Option.connect

    apply_proxy_patches(None)

    assert IQ_Option.connect is original_connect
    assert not hasattr(IQ_Option, "_original_connect")


def test_iqclient_stores_proxy_config():
    """``IQClient`` deve expor a configuração de proxy recebida."""
    remove_proxy_patches()

    client = IQClient("email", "pass", "PRACTICE", {"host": "p", "port": 1})

    assert client.proxy_config == {"host": "p", "port": 1}
