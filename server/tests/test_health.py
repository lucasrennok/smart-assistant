"""Saúde do aparelho: o servidor guarda só campos conhecidos e transforma números em avisos pro painel."""
import asyncio

from app import devices
from tests.conftest import make_device

GOOD = {"type": "health", "fw": "1.4.0", "heap": 120_000, "min_heap": 90_000, "max_block": 60_000, "rssi": -55,
        "ssid": "Casa", "uptime": 3600, "reset": "energia", "reset_bad": False, "tls_fail": 0, "disconnects": 1,
        "alarms": 2, "clock_ok": True, "last_error": ""}


def _report(msg):
    async def scenario():
        dev, _ = make_device()
        try:
            await dev.on_message(msg)
            return dev.health, devices.status_list()
        finally:
            devices.DEVICES.pop(dev.id, None)
    return asyncio.run(scenario())


def test_health_stored_and_shown(client, auth_headers):
    health, listed = _report(GOOD)
    assert health["heap"] == 120_000 and health["rssi"] == -55 and health["reset"] == "energia"
    dev = next(d for d in listed if d["id"] == "esp-teste")
    assert dev["health"]["uptime"] == 3600
    assert dev["warnings"] == []
    assert dev["fw"] == "1.4.0"  # a versão do relatório vale mais que a do momento da conexão


def test_health_drops_unknown_fields_and_bad_types():
    health, _ = _report({**GOOD, "heap": "muito", "rssi": True, "evil": "<script>", "reset_bad": "sim",
                         "admin": {"x": 1}})
    assert "evil" not in health and "admin" not in health
    assert "heap" not in health  # texto no lugar de número: descarta
    assert "rssi" not in health  # bool não conta como número
    assert "reset_bad" not in health


def test_health_limits_sizes_and_ranges():
    health, _ = _report({**GOOD, "last_error": "x" * 5000, "ssid": "a\x00b\x1bc", "heap": 10 ** 12, "rssi": -999})
    assert len(health["last_error"]) == 120
    assert health["ssid"] == "abc"  # caracteres de controle somem
    assert health["heap"] == 1 << 22
    assert health["rssi"] == -127


def test_health_warnings():
    health, listed = _report({**GOOD, "heap": 20_000, "rssi": -85, "reset_bad": True, "reset": "travou (panic)",
                              "clock_ok": False, "tls_fail": 7, "last_error": "atualização falhou"})
    warns = next(d for d in listed if d["id"] == "esp-teste")["warnings"]
    assert "pouca memória livre" in warns
    assert "sinal do Wi-Fi fraco" in warns
    assert "reiniciou sozinho (travou (panic))" in warns
    assert "relógio sem hora certa" in warns
    assert "falhas na conexão segura" in warns
    assert "último erro: atualização falhou" in warns


def test_no_health_yet_means_no_warnings():
    assert devices.health_warnings(None) == []
