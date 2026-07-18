import json
import os
import tempfile
from typing import List, Dict, Any

import pytest
import core.auth_manager as auth_manager


def write_temp_settings(data: dict) -> str:
    """Cria um arquivo settings.json temporário e retorna o caminho."""
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


def test_load_proxies_empty_when_no_section():
    path = write_temp_settings({"email": "test@example.com"})
    try:
        proxies = auth_manager.load_proxies(path)
        assert proxies == []
    finally:
        os.remove(path)


def test_load_proxies_valid_list():
    path = write_temp_settings({
        "email": "test@example.com",
        "proxies": [
            {"host": "proxy1.example.com", "port": 8080, "auth": ["user", "pass"], "type": "HTTP"},
            {"host": "proxy2.example.com", "port": 3128},
        ],
    })
    try:
        proxies = auth_manager.load_proxies(path)
        assert isinstance(proxies, list)
        assert len(proxies) == 2
        assert proxies[0] == {
            "host": "proxy1.example.com",
            "port": 8080,
            "type": "http",
            "auth": ["user", "pass"],
        }
        assert proxies[1] == {
            "host": "proxy2.example.com",
            "port": 3128,
            "type": "http",
        }
    finally:
        os.remove(path)


def test_load_proxies_skips_invalid():
    path = write_temp_settings({
        "email": "test@example.com",
        "proxies": [
            {"host": "", "port": 8080},
            {"host": "proxy2.example.com", "port": 70000},
            {"host": "proxy3.example.com", "port": 1080, "auth": ["only_user"]},
            {"host": "proxy4.example.com", "port": 1080},
        ],
    })
    try:
        proxies = auth_manager.load_proxies(path)
        # Host vazio e porta inválida são ignorados; auth mal formatado é descartado,
        # mas o proxy ainda é mantido sem a chave auth.
        assert len(proxies) == 2
        assert proxies[0]["host"] == "proxy3.example.com"
        assert proxies[0]["port"] == 1080
        assert "auth" not in proxies[0]
        assert proxies[1]["host"] == "proxy4.example.com"
        assert proxies[1]["port"] == 1080
    finally:
        os.remove(path)


def test_get_proxy_for_worker_round_robin():
    proxies: List[Dict[str, Any]] = [
        {"host": "proxyA.example.com", "port": 8080},
        {"host": "proxyB.example.com", "port": 3128},
    ]

    def fake_load_proxies(settings_path=None):
        return proxies

    original = auth_manager.load_proxies
    auth_manager.load_proxies = fake_load_proxies
    try:
        assert auth_manager.get_proxy_for_worker(0)["host"] == "proxyA.example.com"
        assert auth_manager.get_proxy_for_worker(1)["host"] == "proxyB.example.com"
        assert auth_manager.get_proxy_for_worker(2)["host"] == "proxyA.example.com"
        assert auth_manager.get_proxy_for_worker(3)["host"] == "proxyB.example.com"
    finally:
        auth_manager.load_proxies = original


def test_get_proxy_for_worker_no_proxies():
    def fake_load_proxies(settings_path=None):
        return []

    original = auth_manager.load_proxies
    auth_manager.load_proxies = fake_load_proxies
    try:
        assert auth_manager.get_proxy_for_worker(0) is None
        assert auth_manager.get_proxy_for_worker(99) is None
    finally:
        auth_manager.load_proxies = original
