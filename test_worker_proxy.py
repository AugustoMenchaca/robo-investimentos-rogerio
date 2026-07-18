"""test_worker_proxy.py — Testes de integração da distribuição de proxy por worker.

Validam que:
- Cada worker recebe um proxy distinto (round-robin).
- IQClient repassa o proxy recebido do worker.
- Worker sem proxy funciona normalmente (backcompat).
"""
import json
import os
import tempfile

import pytest
import core.auth_manager as auth_manager
from core.proxy_patch import remove_proxy_patches


def write_temp_settings(data: dict) -> str:
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


@pytest.fixture(autouse=True)
def cleanup_proxy_patches():
    yield
    remove_proxy_patches()


def test_three_workers_get_three_distinct_proxies():
    """Com 3 proxies, workers 0, 1, 2 devem receber proxies diferentes."""
    path = write_temp_settings({
        "email": "test@example.com",
        "proxies": [
            {"host": "proxy-a.example.com", "port": 8080},
            {"host": "proxy-b.example.com", "port": 8080},
            {"host": "proxy-c.example.com", "port": 8080},
        ],
    })
    try:
        p0 = auth_manager.get_proxy_for_worker(0, path)
        p1 = auth_manager.get_proxy_for_worker(1, path)
        p2 = auth_manager.get_proxy_for_worker(2, path)

        assert p0["host"] == "proxy-a.example.com"
        assert p1["host"] == "proxy-b.example.com"
        assert p2["host"] == "proxy-c.example.com"
        assert p0["host"] != p1["host"] != p2["host"]
    finally:
        os.remove(path)


def test_worker_index_three_reuses_first_proxy():
    """Round-robin: worker 3 com 3 proxies deve receber o mesmo proxy do worker 0."""
    path = write_temp_settings({
        "email": "test@example.com",
        "proxies": [
            {"host": "proxy-a.example.com", "port": 8080},
            {"host": "proxy-b.example.com", "port": 8080},
            {"host": "proxy-c.example.com", "port": 8080},
        ],
    })
    try:
        p0 = auth_manager.get_proxy_for_worker(0, path)
        p3 = auth_manager.get_proxy_for_worker(3, path)

        assert p0["host"] == p3["host"] == "proxy-a.example.com"
    finally:
        os.remove(path)


def test_iqclient_stores_proxy_from_worker_signature():
    """IQClient deve armazenar o proxy recebido (simulando passagem do worker)."""
    from core.api_client import IQClient

    proxy = {"host": "worker-proxy.example.com", "port": 3128}
    client = IQClient("email", "pass", "PRACTICE", proxy)

    assert client.proxy_config == proxy


def test_worker_without_proxy_gets_none():
    """Se settings.json não tem proxies, get_proxy_for_worker retorna None."""
    path = write_temp_settings({"email": "test@example.com"})
    try:
        proxy = auth_manager.get_proxy_for_worker(0, path)
        assert proxy is None
    finally:
        os.remove(path)
