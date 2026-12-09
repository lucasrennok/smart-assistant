"""Configuração dos testes: tudo roda numa pasta temporária, sem internet e sem tocar nos seus dados.

    cd server
    pip install -r requirements-dev.txt
    python -m playwright install chromium     # só para os testes do painel
    python -m pytest
"""
import json
import os
import socket
import sys
import tempfile
from pathlib import Path

import pytest

# precisa vir ANTES de importar o app: banco, .env e certificados vão para uma pasta temporária
_TMP = Path(tempfile.mkdtemp(prefix="jorge-testes-"))
os.environ["ASSISTENTE_DATA_DIR"] = str(_TMP / "data")
os.environ["ASSISTENTE_ENV_FILE"] = str(_TMP / ".env")
os.environ.pop("ALLOW_INSECURE_DEVICES", None)
os.environ["FORCE_HTTPS"] = "0"  # TestClient não vem de 127.0.0.1; os testes de https ligam de novo
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import auth, db, env, services, weather  # noqa: E402

TEST_PASSWORD = "senha-de-teste-123"


# ---------------------------------------------------------------- sem rede nos testes

@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Nenhum teste fala com a internet: voz, IA, pesquisa e clima são simulados."""
    async def fake_tts_audio(text):
        return b"RIFF-fake-audio", "audio/wav"

    async def fake_tts_pcm(text):
        return b"\x00\x00" * 1600  # 0,1 s de silêncio

    async def fake_search(query, max_results=5):
        return [{"titulo": "Teste", "resumo": "Buracos negros são regiões do espaço. Nada escapa.",
                 "link": "https://exemplo.org/artigo"}]

    async def fake_geocode(city):
        if not city or "inexistente" in city.lower():
            return None
        return {"name": city.split(",")[0].strip().title(), "lat": -22.9, "lon": -47.06, "region": "SP", "country": "Brasil"}

    async def fake_forecast(place):
        return {"current": {"temperature_2m": 24.4, "apparent_temperature": 25.1, "relative_humidity_2m": 60,
                            "weather_code": 2, "wind_speed_10m": 5},
                "daily": {"time": [f"2030-01-0{i + 1}" for i in range(7)], "weather_code": [61] * 7,
                          "temperature_2m_max": [29.6] * 7, "temperature_2m_min": [18.2] * 7,
                          "precipitation_probability_max": [70] * 7}}

    monkeypatch.setattr(services, "tts_audio", fake_tts_audio)
    monkeypatch.setattr(services, "tts_pcm", fake_tts_pcm)
    monkeypatch.setattr(services, "web_search", fake_search)
    monkeypatch.setattr(weather, "geocode", fake_geocode)
    monkeypatch.setattr(weather, "forecast", fake_forecast)
    env._fails.clear()  # limite de tentativas zerado a cada teste
    yield
    env._fails.clear()


# ---------------------------------------------------------------- banco limpo

@pytest.fixture
def clean_db():
    for table in ("settings", "alarms", "events", "history", "devices", "state", "notes", "list_items"):
        db.execute(f"DELETE FROM {table}")
    db.execute("DELETE FROM lists WHERE name NOT IN ('compras', 'afazeres')")
    auth.reset_to_default()
    yield


# ---------------------------------------------------------------- API

@pytest.fixture
def client(clean_db):
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)  # sem "with": não sobe agendador nem Telegram


@pytest.fixture
def token(client):
    """Sessão de um usuário que já trocou a senha padrão."""
    r = client.post("/api/auth/login", json={"username": "admin", "password": "alexaclone"})
    first = r.json()["token"]
    client.post("/api/auth/password", headers={"Authorization": f"Bearer {first}"},
                json={"current": "alexaclone", "new": TEST_PASSWORD})
    r = client.post("/api/auth/login", json={"username": "admin", "password": TEST_PASSWORD})
    return r.json()["token"]


@pytest.fixture
def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------- aparelho falso

class FakeWS:
    """Imita o WebSocket do ESP32 para testar a sessão do aparelho sem rede."""

    def __init__(self, host="192.168.0.10:8444"):
        self.sent = []
        self.client = None
        self.headers = {"host": host}

    async def send_text(self, text):
        self.sent.append(json.loads(text))

    async def send_bytes(self, data):
        self.sent.append(("bin", len(data)))

    def types(self):
        return [m["type"] if isinstance(m, dict) else "bin" for m in self.sent]

    def states(self):
        return [m["state"] for m in self.sent if isinstance(m, dict) and m.get("type") == "state"]


def make_device(device_id="esp-teste"):
    """Cria um aparelho falso conectado. Chame DENTRO do asyncio.run do teste."""
    from app import devices
    ws = FakeWS()
    dev = devices.Device(ws, device_id, "1.3.0")
    devices.DEVICES[dev.id] = dev
    db.save_device(dev.id, {})
    return dev, ws


@pytest.fixture
def devices_reset(clean_db):
    from app import devices
    yield
    for dev in list(devices.DEVICES.values()):
        if dev.task and not dev.task.done():
            dev.task.cancel()
    devices.DEVICES.clear()
    devices.RINGING.clear()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
