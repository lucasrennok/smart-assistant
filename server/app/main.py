"""Servidor da assistente: API do painel, WebSocket do ESP32 e agendador."""
import asyncio
import base64
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import agenda, assistant, calendario, cronometro, db, devices, gcal, lists, music, services, weather
from .env import ADMIN_TOKEN, DEVICE_TOKEN, SERVER_DIR, token_ok

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("assistente")


# ======================= agendador =======================

async def scheduler_loop():
    while True:
        try:
            moment = db.now()
            for alarm in agenda.due_alarms(moment):
                log.info("Disparando %s %s", alarm["kind"], alarm["id"])
                agenda.mark_fired(alarm, moment)
                await devices.ring_alarm(alarm)
            try:
                for ev in await calendario.due_reminders(moment):
                    hora = agenda.spoken_time(datetime.fromisoformat(ev["start"]).strftime("%H:%M"))
                    text = f"Lembrete: {ev['title']} às {hora}."
                    devices.RINGING[f"r:{ev['id']}"] = {"label": text, "kind": "reminder", "since": time.time()}
                    await devices.announce(text)
            except Exception as exc:
                if int(moment.timestamp()) % 300 == 0:
                    log.warning("Lembretes da agenda indisponíveis: %s", exc)
            briefing_at = db.get_setting("briefing_time")
            today = moment.date().isoformat()
            if briefing_at and moment.strftime("%H:%M") == briefing_at and db.get_state("last_briefing") != today:
                db.set_state("last_briefing", today)
                await devices.announce(await assistant.day_briefing(greet=True))
            for key, info in list(devices.RINGING.items()):
                if time.time() - info["since"] > 120:
                    devices.RINGING.pop(key, None)
        except Exception as exc:
            log.exception("Erro no agendador: %s", exc)
        await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    asyncio.get_running_loop().run_in_executor(None, services.vosk_model)  # pré-carrega
    task = asyncio.create_task(scheduler_loop())
    yield
    task.cancel()


app = FastAPI(title="Assistente ESP32", lifespan=lifespan)


# ======================= autenticação =======================

def require_admin(request: Request):
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else request.query_params.get("token")
    if not token_ok(token, ADMIN_TOKEN):
        raise HTTPException(401, "Token inválido")


api = Depends(require_admin)


# ======================= modelos =======================

class AskBody(BaseModel):
    text: str
    device_id: str | None = None
    speak_on_device: bool = False
    want_audio: bool = True


class AlarmBody(BaseModel):
    kind: str = "alarm"
    time: str | None = None
    days: list[int] = []
    date: str | None = None
    seconds: int | None = None
    label: str = ""
    device_id: str | None = None


class EventBody(BaseModel):
    title: str
    start: str
    duration_minutes: int = 60
    notes: str = ""
    remind_minutes: int | None = None


class NameBody(BaseModel):
    name: str
    split: bool = False


class MusicBody(BaseModel):
    cmd: str
    query: str = ""


class SayBody(BaseModel):
    text: str


# ======================= rotas =======================

@app.post("/api/login", dependencies=[api])
def login():
    return {"ok": True}


@app.get("/api/status", dependencies=[api])
def status():
    return {
        "time": db.now().isoformat(timespec="seconds"),
        "devices": devices.status_list(),
        "ringing": [{"id": k, **v} for k, v in devices.RINGING.items()],
        "llm_configured": services.llm_configured(),
        "vosk_error": services.vosk_status(),
        "stt_engine": db.get_setting("stt_engine"),
        "next_alarms": [{**a, "descricao": agenda.describe_alarm(a)} for a in agenda.list_alarms(True)[:3]],
        "calendar": "google" if calendario.using_google() else "local",
        "stopwatch": {"running": cronometro.running(), "elapsed": round(cronometro.elapsed())},
        "ffmpeg": bool(music.ffmpeg_path()),
    }


@app.get("/api/settings", dependencies=[api])
def get_settings():
    return db.public_settings()


@app.put("/api/settings", dependencies=[api])
async def put_settings(body: dict):
    db.update_settings(body)
    for dev in list(devices.DEVICES.values()):
        await dev.push_config()
    return db.public_settings()


@app.post("/api/llm/test", dependencies=[api])
async def test_llm():
    if not services.llm_configured():
        raise HTTPException(400, "Configure URL, modelo e chave da IA primeiro")
    try:
        msg = await services.llm_chat([{"role": "user", "content": "Responda só: funcionando"}])
        return {"ok": True, "reply": msg.get("content")}
    except Exception as exc:
        raise HTTPException(502, str(exc))


# ---- assistente ----

async def _reply_payload(text: str, body_device: str | None, speak_on_device: bool, want_audio: bool, source: str):
    reply, actions = await assistant.handle_text(text, body_device, source=source)
    payload = {"text": text, "reply": reply, "audio": None}
    if reply and speak_on_device and body_device in devices.DEVICES:
        dev = devices.DEVICES[body_device]
        dev.run(dev.speak(reply))
    elif reply and want_audio:
        try:
            payload["audio"] = base64.b64encode(await services.tts_mp3(reply)).decode()
        except Exception as exc:
            log.warning("TTS para o navegador falhou: %s", exc)
    return payload


@app.post("/api/ask", dependencies=[api])
async def ask(body: AskBody):
    return await _reply_payload(body.text, body.device_id, body.speak_on_device, body.want_audio, "painel")


@app.post("/api/voice", dependencies=[api])
async def voice(request: Request):
    """Áudio do microfone do navegador: PCM 16 bits, mono, 16 kHz."""
    pcm = await request.body()
    try:
        text = await services.transcribe(pcm)
    except Exception as exc:
        raise HTTPException(500, f"Reconhecimento de voz falhou: {exc}")
    if not text:
        return {"text": "", "reply": "", "audio": None}
    device_id = request.query_params.get("device_id") or None
    on_device = request.query_params.get("speak_on_device") == "1"
    return await _reply_payload(text, device_id, on_device, True, "painel-voz")


# ---- alarmes ----

@app.get("/api/alarms", dependencies=[api])
def list_alarms():
    return [{**a, "descricao": agenda.describe_alarm(a)} for a in agenda.list_alarms()]


@app.post("/api/alarms", dependencies=[api])
def create_alarm(body: AlarmBody):
    try:
        if body.kind == "timer":
            return agenda.create_timer(int(body.seconds or 0), body.label, body.device_id)
        on_date = datetime.strptime(body.date, "%Y-%m-%d").date() if body.date else None
        return agenda.create_alarm(body.time or "", body.days, body.label, body.device_id, on_date=on_date)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc))


@app.put("/api/alarms/{alarm_id}", dependencies=[api])
def update_alarm(alarm_id: int, body: dict):
    alarm = agenda.update_alarm(alarm_id, body)
    if not alarm:
        raise HTTPException(404, "Alarme não encontrado")
    return alarm


@app.delete("/api/alarms/{alarm_id}", dependencies=[api])
def delete_alarm(alarm_id: int):
    agenda.delete_alarm(alarm_id)
    return {"ok": True}


@app.post("/api/alarms/stop", dependencies=[api])
async def stop_alarms():
    await devices.stop_ringing()
    return {"ok": True}


# ---- agenda (Google Agenda ou local) ----

@app.get("/api/events", dependencies=[api])
async def list_events():
    try:
        return {"source": "google" if calendario.using_google() else "local", "events": await calendario.list_all()}
    except Exception as exc:
        raise HTTPException(502, str(exc))


@app.post("/api/events", dependencies=[api])
async def create_event(body: EventBody):
    try:
        return await calendario.create_event(body.title, datetime.fromisoformat(body.start), body.duration_minutes,
                                             body.notes, body.remind_minutes)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(502, str(exc))


@app.delete("/api/events/{event_id}", dependencies=[api])
async def delete_event(event_id: str):
    try:
        await calendario.delete_event(event_id)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc))
    return {"ok": True}


@app.post("/api/gcal/test", dependencies=[api])
async def test_gcal():
    if not gcal.configured():
        raise HTTPException(400, "Preencha o ID da agenda e a chave JSON da conta de serviço")
    try:
        return {"ok": True, "calendar": await gcal.test()}
    except Exception as exc:
        raise HTTPException(502, str(exc))


# ---- listas ----

@app.get("/api/lists", dependencies=[api])
def get_lists():
    return lists.all_lists()


@app.post("/api/lists", dependencies=[api])
def create_list(body: NameBody):
    if not body.name.strip():
        raise HTTPException(400, "Nome vazio")
    return lists.create_list(body.name)


@app.delete("/api/lists/{list_id}", dependencies=[api])
def delete_list(list_id: int):
    lists.delete_list(list_id)
    return {"ok": True}


@app.post("/api/lists/{list_id}/items", dependencies=[api])
def add_list_item(list_id: int, body: NameBody):
    for text in lists.split_items(body.name) if body.split else [body.name]:
        lists.add_item_by_id(list_id, text)
    return {"ok": True}


@app.post("/api/lists/{list_id}/clear_done", dependencies=[api])
def clear_done(list_id: int):
    db.execute("DELETE FROM list_items WHERE list_id = ? AND done = 1", (list_id,))
    return {"ok": True}


@app.put("/api/items/{item_id}", dependencies=[api])
def update_item(item_id: int, body: dict):
    lists.set_done(item_id, bool(body.get("done")))
    return {"ok": True}


@app.delete("/api/items/{item_id}", dependencies=[api])
def delete_item(item_id: int):
    lists.delete_item(item_id)
    return {"ok": True}


# ---- clima ----

@app.get("/api/weather", dependencies=[api])
async def get_weather(city: str | None = None, days_ahead: int = 0):
    try:
        data = await weather.get_weather(city or None, days_ahead)
    except Exception as exc:
        raise HTTPException(502, f"Open-Meteo indisponível: {exc}")
    if "erro" in data:
        raise HTTPException(404, data["erro"])
    return {"data": data, "text": await weather.describe(city or None, days_ahead)}


# ---- histórico ----

@app.get("/api/history", dependencies=[api])
def history(limit: int = 50):
    return db.query("SELECT * FROM history ORDER BY id DESC LIMIT ?", (limit,))


@app.delete("/api/history", dependencies=[api])
def clear_history():
    db.execute("DELETE FROM history")
    return {"ok": True}


# ---- dispositivos ----

@app.get("/api/devices", dependencies=[api])
def list_devices():
    return devices.status_list()


@app.put("/api/devices/{device_id}", dependencies=[api])
async def update_device(device_id: str, body: dict):
    if body.get("mode") not in (None, "button", "wake"):
        raise HTTPException(400, "Modo inválido")
    cfg = db.save_device(device_id, body)
    if device_id in devices.DEVICES:
        await devices.DEVICES[device_id].push_config()
    return cfg


@app.delete("/api/devices/{device_id}", dependencies=[api])
def delete_device(device_id: str):
    db.delete_device(device_id)
    return {"ok": True}


@app.post("/api/devices/{device_id}/say", dependencies=[api])
async def device_say(device_id: str, body: SayBody):
    dev = devices.DEVICES.get(device_id)
    if not dev:
        raise HTTPException(404, "Dispositivo offline")
    dev.run(dev.speak(body.text))
    return {"ok": True}


@app.post("/api/devices/{device_id}/listen", dependencies=[api])
async def device_listen(device_id: str):
    dev = devices.DEVICES.get(device_id)
    if not dev:
        raise HTTPException(404, "Dispositivo offline")
    await dev.stop_activity()
    await dev.start_listening()
    return {"ok": True}


@app.post("/api/devices/{device_id}/music", dependencies=[api])
async def device_music(device_id: str, body: MusicBody):
    if device_id not in devices.DEVICES:
        raise HTTPException(404, "Dispositivo offline")
    message = await devices.apply_actions({"music": {"cmd": body.cmd, "query": body.query}}, device_id)
    return {"ok": not message, "message": message or ""}


@app.post("/api/devices/{device_id}/beep", dependencies=[api])
async def device_beep(device_id: str):
    dev = devices.DEVICES.get(device_id)
    if not dev:
        raise HTTPException(404, "Dispositivo offline")
    await dev.send_json({"type": "beep", "kind": "ok"})
    return {"ok": True}


# ======================= WebSocket do ESP32 =======================

@app.websocket("/ws/device")
async def device_ws(ws: WebSocket):
    token = ws.query_params.get("token")
    device_id = (ws.query_params.get("id") or "").strip()[:40]
    if not token_ok(token, DEVICE_TOKEN) or not device_id:
        await ws.close(code=1008)
        log.warning("Conexão de dispositivo recusada (token ou id inválido)")
        return
    await ws.accept()
    old = devices.DEVICES.get(device_id)
    if old:
        try:
            await old.ws.close()
        except Exception:
            pass
    dev = devices.Device(ws, device_id, ws.query_params.get("fw", ""))
    devices.DEVICES[device_id] = dev
    db.save_device(device_id, {})  # registra / atualiza last_seen
    log.info("Dispositivo conectado: %s (%s)", device_id, dev.ip)
    try:
        await dev.push_config()
        await dev.set_state("idle")
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            if message.get("bytes"):
                await dev.feed(message["bytes"])
            elif message.get("text"):
                try:
                    await dev.on_message(json.loads(message["text"]))
                except json.JSONDecodeError:
                    pass
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        log.warning("Dispositivo %s caiu: %s", device_id, exc)
    finally:
        if devices.DEVICES.get(device_id) is dev:
            devices.DEVICES.pop(device_id, None)
            if dev.task and not dev.task.done():
                dev.task.cancel()
        db.save_device(device_id, {})
        log.info("Dispositivo desconectado: %s", device_id)


@app.exception_handler(HTTPException)
async def http_error(_, exc: HTTPException):
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


# painel web (PWA) — por último, para não esconder as rotas da API
app.mount("/", StaticFiles(directory=SERVER_DIR / "web", html=True), name="web")
