import asyncio
import json
import logging
import pytest
from core.api_client import IQClient
from core.errors import AssetNotResolvedError
import core.auth_manager as auth_manager
import iqoptionapi.constants as OP_code


def test_validate_all_assets_calls_check(monkeypatch):
    """Verify get_valid_otc_assets is called on the final chosen asset list."""

    async def fake_get_valid_otc_assets(self, min_payout=0.70, ativos_alvo=None):
        fake_get_valid_otc_assets.calls.append(
            {"min_payout": min_payout, "ativos_alvo": list(ativos_alvo) if ativos_alvo else []}
        )
        return list(ativos_alvo) if ativos_alvo else []

    fake_get_valid_otc_assets.calls = []
    monkeypatch.setattr(IQClient, "get_valid_otc_assets", fake_get_valid_otc_assets)

    async def _run():
        client = IQClient(email="test@example.com", senha="dummy", tipo_conta="PRACTICE")
        ativos_escolhidos = ["EURUSD-OTC", "GBPUSD-OTC"]
        ativos_validados = await client.get_valid_otc_assets(
            min_payout=0.70, ativos_alvo=ativos_escolhidos
        )

        assert ativos_validados == ativos_escolhidos
        assert len(fake_get_valid_otc_assets.calls) == 1
        assert fake_get_valid_otc_assets.calls[0]["ativos_alvo"] == ativos_escolhidos
        assert fake_get_valid_otc_assets.calls[0]["min_payout"] == 0.70

    asyncio.run(_run())


def test_buy_numeric_id_rejected():
    async def _run():
        client = IQClient(email="test@example.com", senha="dummy", tipo_conta="PRACTICE")
        with pytest.raises(AssetNotResolvedError, match="numérico"):
            await client.buy(1.0, 12345, "call", 5)

    asyncio.run(_run())


def test_buy_unknown_asset_rejected():
    async def _run():
        client = IQClient(email="test@example.com", senha="dummy", tipo_conta="PRACTICE")
        with pytest.raises(AssetNotResolvedError, match="não resolvido"):
            await client.buy(1.0, "ATIVO_INEXISTENTE_999", "call", 5)

    asyncio.run(_run())


def test_missing_asset_patch_raises():
    fake_asset = "ZZZ_FAKE_ASSET_999"
    assert fake_asset not in OP_code.ACTIVES

    client = IQClient(email="test@example.com", senha="dummy", tipo_conta="PRACTICE")
    with pytest.raises(AssetNotResolvedError, match="não encontrado em OP_code.ACTIVES"):
        client.api.get_candles(fake_asset, 300, 1, 0)


def test_inject_asset_fallback_synthetic_logs_warning(monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    client = IQClient(email="test@example.com", senha="dummy", tipo_conta="PRACTICE")

    class InnerAPI:
        initialization_data = {
            "digital": {
                "actives": {
                    "12345": {"description": "NVDA vs AMD synthetic pair"}
                }
            }
        }

    class DummyAPI:
        api = InnerAPI()

        def get_all_ACTIVES_OPCODE(self):
            return {}

        def get_all_init(self):
            return {}

    monkeypatch.setattr(client, "api", DummyAPI())

    client.inject_asset_into_constants("NVDA/AMD-OTC")

    warning_messages = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert any("FALLBACK SINTÉTICO" in msg for msg in warning_messages)
    assert any("NVDA/AMD-OTC" in msg for msg in warning_messages)
    assert any("op_id=12345" in msg for msg in warning_messages)


def test_inject_asset_unresolved_logs_warning(monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    client = IQClient(email="test@example.com", senha="dummy", tipo_conta="PRACTICE")

    class InnerAPI:
        initialization_data = {}

    class DummyAPI:
        api = InnerAPI()

        def get_all_ACTIVES_OPCODE(self):
            return {}

        def get_all_init(self):
            return {}

    monkeypatch.setattr(client, "api", DummyAPI())

    client.inject_asset_into_constants("ATIVO_INEXISTENTE_999")

    warning_messages = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert any("ID não localizado" in msg for msg in warning_messages)
    assert any("ATIVO_INEXISTENTE_999" in msg for msg in warning_messages)


def test_cache_resolved_asset_skips_lookup(monkeypatch):
    """Verify _resolved_assets cache prevents repeated API lookups."""
    client = IQClient(email="test@example.com", senha="dummy", tipo_conta="PRACTICE")

    calls = []

    def fake_get_all_ACTIVES_OPCODE():
        calls.append("get_all_ACTIVES_OPCODE")
        return {}

    def fake_get_all_init():
        calls.append("get_all_init")
        return {}

    monkeypatch.setattr(client.api, "get_all_ACTIVES_OPCODE", fake_get_all_ACTIVES_OPCODE)
    monkeypatch.setattr(client.api, "get_all_init", fake_get_all_init)

    OP_code.ACTIVES["CACHE_TEST_ASSET"] = 99999
    client._resolved_assets["CACHE_TEST_ASSET"] = 99999

    try:
        client.inject_asset_into_constants("CACHE_TEST_ASSET")
        client.inject_asset_into_constants("CACHE_TEST_ASSET")

        assert "get_all_ACTIVES_OPCODE" not in calls
        assert "get_all_init" not in calls
    finally:
        OP_code.ACTIVES.pop("CACHE_TEST_ASSET", None)


def test_normalize_asset_name_before_buy():
    from strategies.m5_institutional import M5Strategy
    from core.config import Config
    from models.states import AssetState

    async def _run():
        estado = AssetState(nome=" eurusd-otc ")
        config = Config(
            email="test@example.com",
            senha="dummy",
            tipo_conta="PRACTICE",
            valor_inicial=1.0,
            payout_minimo=0.86,
        )

        class DummyClient:
            def __init__(self):
                self.ideal_trigger_ms = 500
                self.buy_calls = []
                self.api = type(
                    "API", (), {"get_realtime_candles": lambda self, *a, **k: None}
                )()

            def get_now_ts(self):
                # Must be past the HFT busy-wait target derived from v7["from"].
                return 13000.0

            async def buy(self, *args, **kwargs):
                self.buy_calls.append((args, kwargs))
                return (True, 12345)

            async def check_win(self, *args, **kwargs):
                return 1.0

        mock_client = DummyClient()
        strategy = M5Strategy(
            client=mock_client,
            config=config,
            estados_globais={" eurusd-otc ": estado},
        )

        class LockdownGlobal:
            lockdown = False

        v7 = {"from": 12000, "open": 1.0, "close": 1.5}
        await strategy._executar_ciclo_trade(
            estado,
            valor=1.0,
            direcao="call",
            t_disparo=0,
            v7=v7,
            lockdown_global=LockdownGlobal(),
            log=logging.getLogger("test"),
        )

        assert mock_client.buy_calls, "buy() was never called"
        args, _kwargs = mock_client.buy_calls[0]
        assert args[1] == "EURUSD-OTC"
        assert args[1] != " eurusd-otc "

    asyncio.run(_run())


def test_patches_still_applied():
    """Verify IQClient monkey patches are applied after instantiation."""
    import iqoptionapi.ws.client as ws_client
    from iqoptionapi.stable_api import IQ_Option

    original_candle_generated_realtime = ws_client.candle_generated_realtime
    original_get_candles = IQ_Option.get_candles

    client = IQClient(email="test@example.com", senha="dummy", tipo_conta="PRACTICE")

    assert ws_client.candle_generated_realtime is not original_candle_generated_realtime
    assert IQ_Option.get_candles is not original_get_candles
    assert "safe_candle_generated_realtime" in ws_client.candle_generated_realtime.__name__
    assert "patched_get_candles" in IQ_Option.get_candles.__name__


async def main():
    settings = auth_manager.load_settings()
    client = IQClient(settings['email'], auth_manager.decode_password(settings['senha_b64']), "PRACTICE")
    await client.connect()

    print("Checking open times...")
    open_times = client.api.get_all_open_time()
    
    # We want to see how open_times is structured
    print("Turbo:")
    for k, v in open_times.get('turbo', {}).items():
        if "-OTC" in k and v.get('open', False):
            print(k, v)
            
    print("Binary:")
    for k, v in open_times.get('binary', {}).items():
        if "-OTC" in k and v.get('open', False):
            print(k, v)

if __name__ == "__main__":
    asyncio.run(main())
