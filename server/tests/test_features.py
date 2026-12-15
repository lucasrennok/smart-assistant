"""Regressão das funções do assistente: reset, rotinas, casa, notas, IA, aparelho, agenda, Telegram."""
import asyncio
import json
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app import (agenda, assistant, auth, calendario, db, devices, factory, gcal, home, lists, music, notes,
                 routines, services, telegram_bot)
from tests.conftest import free_port, make_device


def ask(text, device_id=None, source="teste"):
    return asyncio.run(assistant.handle_text(text, device_id, source))


# ---------------------------------------------------------------- reset de fábrica por voz

def test_voice_reset_needs_confirmation(clean_db):
    db.update_settings({"assistant_name": "Outro", "llm_api_key": "sk-1"})
    lists.add_items("compras", ["leite"])
    agenda.create_alarm("07:00")
    reply, _ = ask("resetar resetar resetar")
    assert reply == "Realmente deseja resetar os padrões?"
    reply, _ = ask("sim")
    assert "padrões de fábrica" in reply
    assert db.get_setting("assistant_name") == "Jorge" and db.get_setting("llm_api_key") == ""
    assert auth.using_default_password()
    assert lists.items("compras")[0]["text"] == "leite"  # dados do usuário ficam
    assert agenda.list_alarms()


def test_voice_reset_cancel_and_timeout(clean_db):
    db.update_settings({"assistant_name": "Outro"})
    ask("resetar resetar resetar")
    assert ask("não")[0] == "Ok, não resetei nada."
    ask("reseta reseta reseta")
    assistant._pending_reset["teste"] -= 120  # passou do prazo de 60 s
    assert ask("sim")[0] != "" and db.get_setting("assistant_name") == "Outro"


def test_reset_needs_three_words(clean_db):
    assert ask("resetar")[0] != "Realmente deseja resetar os padrões?"
    assert ask("resetar resetar")[0] != "Realmente deseja resetar os padrões?"


def test_confirmation_is_per_device(clean_db):
    db.update_settings({"assistant_name": "Outro"})
    ask("resetar resetar resetar", device_id="quarto")
    ask("sim", device_id="sala")  # outro aparelho não confirma o reset do quarto
    assert db.get_setting("assistant_name") == "Outro" and "quarto" in assistant._pending_reset
    assistant._pending_reset.clear()


# ---------------------------------------------------------------- rotinas

def test_routine_runs_in_order_and_music_last(clean_db):
    db.update_settings({"routines": [{"name": "Boa noite", "phrases": [
        "adiciona pão na lista de compras", "toca minhas músicas por 30 minutos", "que horas são"], "time": "", "days": []}]})
    routine = routines.match("executa a rotina boa noite")
    assert routine and routines.match("boa noite") and routines.match("modo boa noite")
    reply, actions = asyncio.run(assistant.run_routine(routine, None, "teste"))
    assert reply == "" and actions["music"]["sleep"] == 1800
    assert actions["music"]["intro"].startswith("Adicionei pão") and "São " in actions["music"]["intro"]


def test_scheduled_routine_runs_once_per_day(clean_db):
    db.update_settings({"routines": [{"name": "manhã", "phrases": ["que horas são"], "time": "07:00", "days": []}]})
    moment = db.now().replace(hour=7, minute=0)
    assert len(routines.due(moment)) == 1
    assert routines.due(moment) == []
    assert routines.due(moment.replace(hour=8)) == []


def test_routine_respects_weekdays(clean_db):
    moment = db.now().replace(hour=7, minute=0)
    other_day = (moment.weekday() + 1) % 7
    db.update_settings({"routines": [{"name": "x", "phrases": ["oi"], "time": "07:00", "days": [other_day]}]})
    assert routines.due(moment) == []


# ---------------------------------------------------------------- casa inteligente

@pytest.fixture
def fake_home():
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(("GET", self.path))
            self.send_response(500 if "quebrado" in self.path else 200)
            self.end_headers()

        def do_POST(self):
            calls.append(("POST", self.path))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    port = free_port()
    server = HTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield port, calls
    server.shutdown()
    server.server_close()


def test_home_control(clean_db, fake_home):
    port, calls = fake_home
    base = f"127.0.0.1:{port}"
    db.update_settings({"home_devices": [
        {"name": "Luz do quarto", "type": "tasmota", "on": base, "off": ""},
        {"name": "Luz da sala", "type": "http", "on": f"http://{base}/on", "off": f"http://{base}/off"},
        {"name": "Portão", "type": "http", "on": f"POST http://{base}/abrir", "off": f"POST http://{base}/fechar"},
        {"name": "Ventilador", "type": "http", "on": f"http://{base}/quebrado", "off": ""}]})
    assert ask("liga a luz do quarto")[0] == "Pronto, liguei luz do quarto."
    assert ask("apaga as luzes")[0] == "Pronto, desliguei 2 aparelhos."
    assert ask("abre o portão")[0] == "Pronto, abri portão."
    assert "Não consegui ligar ventilador" in ask("liga o ventilador")[0]
    assert ("GET", "/cm?cmnd=Power%20On") in calls and ("POST", "/abrir") in calls


def test_home_unknown_device_falls_through(clean_db):
    db.update_settings({"home_devices": [{"name": "Luz", "type": "tasmota", "on": "127.0.0.1:9", "off": ""}]})
    assert asyncio.run(home.control("geladeira", True)) == ""


def test_home_ignores_invalid_entries(clean_db):
    db.update_settings({"home_devices": [{"name": "", "type": "tasmota"}, {"name": "X", "type": "shell"}]})
    assert home.devices() == []


# ---------------------------------------------------------------- notas, pesquisa, resumo (sem IA)

def test_notes_answer_without_ai(clean_db):
    notes.add("a vaga do carro é a 32")
    assert ask("onde está a vaga do carro?")[0] == "Você me disse que a vaga do carro é a 32."


def test_search_without_ai(clean_db):
    reply, _ = ask("pesquisa sobre buracos negros")
    assert reply.startswith("Segundo exemplo.org:") and "Buracos negros" in reply


def test_no_ai_message(clean_db):
    assert "Configure uma no painel" in ask("me conta uma piada")[0]


def test_briefing(clean_db):
    lists.add_items("afazeres", ["estudar cripto"])
    reply, _ = ask("bom dia")
    assert "Campinas" in reply and "estudar cripto" in reply and "Na agenda" in reply


# ---------------------------------------------------------------- IA com ferramentas (simulada)

def test_llm_tool_loop(clean_db, monkeypatch):
    db.update_settings({"llm_base_url": "http://ia-falsa/v1", "llm_api_key": "x", "llm_model": "falso"})
    calls = []

    async def fake_chat(messages, tools=None):
        calls.append(messages[-1])
        if messages[-1]["role"] == "user":
            return {"role": "assistant", "content": None, "tool_calls": [
                {"id": "1", "type": "function", "function": {"name": "list_add", "arguments": json.dumps(
                    {"list": "compras", "items": ["arroz"]})}},
                {"id": "2", "type": "function", "function": {"name": "remember", "arguments": json.dumps(
                    {"text": "o wi-fi da casa da vó é vovo123"})}}]}
        return {"role": "assistant", "content": "**Pronto!** Anotei. https://link.com"}

    monkeypatch.setattr(services, "llm_chat", fake_chat)
    reply, _ = ask("põe arroz nas compras e lembra da senha da vó")
    assert reply == "Pronto! Anotei."  # sem markdown nem link na fala
    assert lists.items("compras")[0]["text"] == "arroz" and notes.all_notes()
    assert "vovo123" in assistant.system_prompt()  # notas vão para a IA


def test_llm_error_is_friendly(clean_db, monkeypatch):
    db.update_settings({"llm_base_url": "http://ia-falsa/v1", "llm_api_key": "x"})

    async def broken(messages, tools=None):
        raise RuntimeError("401 chave inválida")

    monkeypatch.setattr(services, "llm_chat", broken)
    assert "Confira a chave" in ask("quem descobriu o Brasil")[0]


def test_bad_tool_arguments_do_not_crash(clean_db):
    ctx = {"device_id": None, "actions": {}}
    result = asyncio.run(assistant.run_tool("create_alarm", {"time": "99:99"}, ctx))
    assert "erro" in result
    assert "erro" in asyncio.run(assistant.run_tool("ferramenta_inexistente", {}, ctx))


# ---------------------------------------------------------------- aparelho (sessão)

def test_follow_up_listens_again(devices_reset, monkeypatch):
    async def scenario():
        dev, ws = make_device()

        async def fake_handle(text, device_id=None, source="web"):
            return "Quer que eu marque?", {}

        async def fake_stt(pcm):
            return "marca dentista"

        monkeypatch.setattr(services, "transcribe", fake_stt)
        monkeypatch.setattr(assistant, "handle_text", fake_handle)
        dev.run(dev._process(b"\x00" * 32000))
        await asyncio.sleep(0.4)
        return ws.states(), dev.listen_timeout

    states, timeout = asyncio.run(scenario())
    assert states[-1] == "listening" and timeout == 4.0


def test_no_follow_up_when_disabled(devices_reset, monkeypatch):
    db.update_settings({"follow_up": False})

    async def scenario():
        dev, ws = make_device()

        async def fake_handle(text, device_id=None, source="web"):
            return "Quer que eu marque?", {}

        async def fake_stt(pcm):
            return "x"

        monkeypatch.setattr(services, "transcribe", fake_stt)
        monkeypatch.setattr(assistant, "handle_text", fake_handle)
        dev.run(dev._process(b"\x00" * 32000))
        await asyncio.sleep(0.4)
        return ws.states()

    assert asyncio.run(scenario())[-1] == "idle"


def test_announce_reaches_all_devices(devices_reset):
    async def scenario():
        _, ws1 = make_device("quarto")
        _, ws2 = make_device("sala")
        await assistant.handle_text("anuncia que o jantar está pronto", None, "painel")
        await asyncio.sleep(0.3)
        return ws1.types(), ws2.types()

    t1, t2 = asyncio.run(scenario())
    assert "audio_start" in t1 and "audio_start" in t2


def test_night_mode_limits_volume(devices_reset):
    db.update_settings({"night_enabled": True, "night_start": "00:00", "night_end": "23:59", "night_volume": 20,
                        "night_led": False})

    async def scenario():
        dev, _ = make_device()
        return dev.effective_config()

    cfg = asyncio.run(scenario())
    assert cfg["volume"] == 20 and cfg["led"] is False and cfg["night"] is True and cfg["alarm_volume"] == 80


def test_night_window_crossing_midnight(clean_db, monkeypatch):
    db.update_settings({"night_enabled": True, "night_start": "22:00", "night_end": "07:00"})
    for hhmm, expected in [("23:30", True), ("03:00", True), ("07:00", False), ("12:00", False)]:
        h, m = map(int, hhmm.split(":"))
        monkeypatch.setattr(db, "now", lambda h=h, m=m: db.datetime(2030, 1, 7, h, m, tzinfo=db.tz()))
        assert devices.is_night() is expected, hhmm


@pytest.mark.skipif(not music.ffmpeg_path(), reason="ffmpeg não encontrado")
def test_music_streams_and_sleep_timer(devices_reset, tmp_path):
    import math
    import struct
    import wave
    folder = tmp_path / "musicas"
    folder.mkdir()
    with wave.open(str(folder / "Banda - Teste.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 20))) for i in range(22050 * 3)))
    db.update_settings({"music_folder": str(folder)})
    opened = []
    original = music.open_decoder

    def tracking(source):
        proc = original(source)
        opened.append(proc)
        return proc

    async def scenario():
        dev, ws = make_device()
        assert await dev.play_music("banda teste", sleep_s=1) is None
        await asyncio.sleep(2.5)
        return ws

    music.open_decoder = tracking
    try:
        ws = asyncio.run(scenario())
    finally:
        music.open_decoder = original
    assert opened and all(p.returncode is not None for p in opened)  # ffmpeg encerrado, sem processo sobrando
    assert all(p.stdout.closed for p in opened)
    starts = [m for m in ws.sent if isinstance(m, dict) and m.get("type") == "audio_start"]
    assert any(s["rate"] == music.MUSIC_RATE for s in starts)
    audio = sum(n for kind, n in (m for m in ws.sent if isinstance(m, tuple)))
    assert 0 < audio < 3 * 48000  # parou antes do fim por causa do timer de sono


def test_alarm_ring_and_stop(devices_reset):
    async def scenario():
        dev, ws = make_device()
        alarm = agenda.create_alarm("07:00")
        await devices.ring_alarm(alarm)
        assert alarm["id"] in devices.RINGING
        await dev.on_message({"type": "alarm_stopped", "id": alarm["id"]})
        await asyncio.sleep(0.3)
        return ws.types()

    types = asyncio.run(scenario())
    assert "alarm" in types and "audio_start" in types and not devices.RINGING


# ---------------------------------------------------------------- agenda local e lembretes

def test_local_calendar_and_reminder_once(clean_db):
    start = db.now() + timedelta(minutes=5)
    ev = asyncio.run(calendario.create_event("Dentista", start, 30, "", 10))
    assert ev["id"].startswith("l:") and ev["source"] == "local"
    calendario._cache["ts"] = 0
    assert [e["title"] for e in asyncio.run(calendario.due_reminders(db.now()))] == ["Dentista"]
    calendario._cache["ts"] = 0
    assert asyncio.run(calendario.due_reminders(db.now())) == []
    asyncio.run(calendario.delete_event(ev["id"]))
    assert agenda.list_events() == []


def test_google_calendar_signs_jwt(clean_db, monkeypatch):
    import base64
    import httpx
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    db.update_settings({"gcal_calendar_id": "eu@gmail.com", "gcal_service_account": json.dumps(
        {"client_email": "svc@proj.iam.gserviceaccount.com", "private_key": pem})})
    seen = {}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, data=None, **k):
            seen["assertion"] = data["assertion"]
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600}, request=httpx.Request("POST", url))

        async def request(self, method, url, headers=None, **k):
            seen["url"] = url
            return httpx.Response(200, json={"items": [{"id": "abc", "summary": "Prova",
                                                        "start": {"dateTime": "2030-01-08T10:00:00-03:00"},
                                                        "end": {"dateTime": "2030-01-08T11:00:00-03:00"}}]},
                                  request=httpx.Request(method, url))

    monkeypatch.setattr(gcal.httpx, "AsyncClient", FakeClient)
    gcal._token.update(value=None, exp=0, account=None)
    events = asyncio.run(calendario.list_events(db.now(), db.now() + timedelta(days=400)))
    assert events[0]["id"] == "g:abc" and "eu%40gmail.com" in seen["url"]
    header, claims, sig = seen["assertion"].split(".")
    pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
    key.public_key().verify(base64.urlsafe_b64decode(pad(sig)), f"{header}.{claims}".encode(),
                            padding.PKCS1v15(), hashes.SHA256())


# ---------------------------------------------------------------- Telegram

def test_telegram_only_answers_authorized_chats(clean_db, monkeypatch):
    sent = []

    async def fake_send(client, token, chat, text):
        sent.append((chat, text))

    monkeypatch.setattr(telegram_bot, "_send", fake_send)
    db.update_settings({"telegram_token": "x", "telegram_chats": "42, -100123"})
    asyncio.run(telegram_bot._handle(None, "x", {"chat": {"id": 7}, "text": "adiciona café na lista de compras"}))
    assert lists.items("compras") == [] and "chat ID é 7" in sent[-1][1]  # estranho: nada é executado
    asyncio.run(telegram_bot._handle(None, "x", {"chat": {"id": 42}, "text": "adiciona café na lista de compras"}))
    assert lists.items("compras")[0]["text"] == "café"
    assert telegram_bot.allowed_chats() == {42, -100123}


def test_telegram_notify_queue(clean_db):
    async def scenario():
        telegram_bot._queue = asyncio.Queue()
        db.update_settings({"telegram_token": "x", "telegram_chats": "1,2", "telegram_notify": True})
        devices.telegram_notify("⏰ teste")
        size = telegram_bot._queue.qsize()
        db.update_settings({"telegram_notify": False})
        devices.telegram_notify("não vai")
        return size, telegram_bot._queue.qsize()

    assert asyncio.run(scenario()) == (2, 2)
