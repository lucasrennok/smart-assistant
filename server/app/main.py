"""Servidor da assistente: API do painel, WebSocket do ESP32 e agendador."""
import asyncio
import base64
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
import hashlib

from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import (agenda, assistant, auth, calendario, cronometro, db, devices, env, gcal, home, lists, music, notes,
               routines, services, telegram_bot, tls, weather)
from .env import DATA_DIR, SERVER_DIR, token_ok

FIRMWARE = DATA_DIR / "firmware.bin"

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
                    devices.telegram_notify(f"📅 {text}")
            except Exception as exc:
                if int(moment.timestamp()) % 300 == 0:
                    log.warning("Lembretes da agenda indisponíveis: %s", exc)
            briefing_at = db.get_setting("briefing_time")
            today = moment.date().isoformat()
            if briefing_at and moment.strftime("%H:%M") == briefing_at and db.get_state("last_briefing") != today:
                db.set_state("last_briefing", today)
                briefing = await assistant.day_briefing(greet=True)
                await devices.announce(briefing)
                devices.telegram_notify(f"☀️ {briefing}")
            for routine in routines.due(moment):
                log.info("Rotina agendada: %s", routine["name"])
                asyncio.create_task(run_scheduled_routine(routine))
            if int(moment.timestamp()) % 5 == 0:
                for dev in list(devices.DEVICES.values()):
                    await dev.push_config(only_if_changed=True)   # modo noite entrando/saindo
                    await dev.push_schedule(only_if_changed=True)  # alarmes mudaram
            for key, info in list(devices.RINGING.items()):
                if time.time() - info["since"] > 120:
                    devices.RINGING.pop(key, None)
        except Exception as exc:
            log.exception("Erro no agendador: %s", exc)
        await asyncio.sleep(1)


async def run_scheduled_routine(routine: dict):
    try:
        reply, actions = await assistant.run_routine(routine, None, "rotina")
        override = await devices.apply_actions(actions, None)
        reply = override if override is not None else reply
        if reply:
            await devices.announce(reply)
            devices.telegram_notify(f"🔁 {routine['name']}: {reply}")
        db.add_history("rotina", None, routine["name"], reply or "(ok)")
    except Exception as exc:
        log.exception("Rotina %s falhou: %s", routine["name"], exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    asyncio.get_running_loop().run_in_executor(None, services.vosk_model)  # pré-carrega
    tasks = [asyncio.create_task(scheduler_loop()), asyncio.create_task(telegram_bot.run())]
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(title="Jorge", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=(self), bluetooth=(self)",
    # blob: para o microfone (AudioWorklet), data: para tocar a resposta falada
    "Content-Security-Policy": ("default-src 'self'; script-src 'self' 'unsafe-inline' blob:; "
                                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' data:; "
                                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"),
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# ======================= autenticação =======================

def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _bearer(request: Request) -> str | None:
    auth_header = request.headers.get("authorization", "")
    return auth_header[7:] if auth_header.lower().startswith("bearer ") else None


def current_user(request: Request) -> dict:
    """Sessão do painel (usuário e senha) ou ADMIN_TOKEN do .env (para scripts)."""
    ip = client_ip(request)
    if env.is_blocked(ip):
        raise HTTPException(429, "Muitas tentativas erradas. Espere 10 minutos.")
    token = _bearer(request)
    user = auth.session_user(token)
    if user:
        return user
    if token and token_ok(token, env.ADMIN_TOKEN):
        return {"id": 0, "username": "api", "must_change": False}
    raise HTTPException(401, "Faça login")


def require_admin(request: Request):
    user = current_user(request)
    if user["must_change"]:
        raise HTTPException(403, "Troque a senha padrão antes de continuar")


api = Depends(require_admin)


async def sync_devices():
    """Aplica na hora os ajustes e alarmes em todos os aparelhos conectados."""
    for dev in list(devices.DEVICES.values()):
        dev.wake_rec = None  # recria a palavra de ativação se ela mudou
        await dev.push_config()
        await dev.push_schedule()
    return len(devices.DEVICES)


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


class HomeBody(BaseModel):
    name: str
    on: bool


class MusicBody(BaseModel):
    cmd: str
    query: str = ""


class SayBody(BaseModel):
    text: str


# ======================= rotas =======================

class LoginBody(BaseModel):
    username: str
    password: str


class PasswordBody(BaseModel):
    current: str
    new: str
    username: str | None = None


@app.post("/api/auth/login")
def login(body: LoginBody, request: Request):
    ip = client_ip(request)
    if env.is_blocked(ip):
        raise HTTPException(429, "Muitas tentativas erradas. Espere 10 minutos.")
    result = auth.login(body.username, body.password)
    if not result:
        env.register_fail(ip)
        log.warning("Login errado vindo de %s", ip)
        raise HTTPException(401, "Usuário ou senha incorretos")
    env.register_success(ip)
    return result


@app.get("/api/auth/me")
def me(request: Request):
    return current_user(request)


@app.post("/api/auth/logout")
def logout(request: Request):
    token = _bearer(request)
    if token:
        auth.logout(token)
    return {"ok": True}


@app.post("/api/auth/password")
def change_password(body: PasswordBody, request: Request, user: dict = Depends(current_user)):
    # Depends: o login é conferido ANTES de validar o corpo (sem login → 401, nunca 422)
    if not user["id"]:
        raise HTTPException(400, "Entre com usuário e senha para trocar a senha")
    error = auth.change_password(user["id"], body.current, body.new, body.username)
    if error:
        raise HTTPException(400, error)
    auth.end_other_sessions(user["id"], _bearer(request))
    return {"ok": True}


@app.get("/api/server-info", dependencies=[api])
def server_info(request: Request):
    """Dados para configurar um ESP32 novo pelo Bluetooth."""
    return {"host": env.lan_ip(), "port": env.HTTP_PORT, "tls_port": env.DEVICE_TLS_PORT,
            "token": env.DEVICE_TOKEN, "ca": tls.ca_pem(), "ca_fingerprint": tls.ca_fingerprint()}


@app.get("/device-ca.pem")
def device_ca():
    """Certificado PÚBLICO da CA local (não é segredo). O ESP32 que não recebeu a CA pelo Bluetooth
    baixa daqui no primeiro contato e depois só aceita servidores assinados por ela."""
    return Response(tls.ca_pem(), media_type="application/x-pem-file")


@app.get("/configurar.html")
def setup_page():
    """Página de configuração por Bluetooth (o mesmo arquivo pode ir para o GitHub Pages)."""
    return FileResponse(SERVER_DIR.parent / "docs" / "configurar.html", media_type="text/html")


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
    applied = await sync_devices()
    return {**db.public_settings(), "_applied_to": applied}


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
    payload = {"text": text, "reply": reply, "audio": None, "audio_mime": None}
    if reply and speak_on_device and body_device in devices.DEVICES:
        dev = devices.DEVICES[body_device]
        if dev.task is None or dev.task.done() or not dev.music_active():
            dev.run(dev.speak(reply))
    elif reply and want_audio:
        try:
            audio, mime = await services.tts_audio(reply)
            payload["audio"], payload["audio_mime"] = base64.b64encode(audio).decode(), mime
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
async def create_alarm(body: AlarmBody):
    try:
        if body.kind == "timer":
            alarm = agenda.create_timer(int(body.seconds or 0), body.label, body.device_id)
        else:
            on_date = datetime.strptime(body.date, "%Y-%m-%d").date() if body.date else None
            alarm = agenda.create_alarm(body.time or "", body.days, body.label, body.device_id, on_date=on_date)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc))
    await sync_devices()
    return alarm


@app.put("/api/alarms/{alarm_id}", dependencies=[api])
async def update_alarm(alarm_id: int, body: dict):
    alarm = agenda.update_alarm(alarm_id, body)
    if not alarm:
        raise HTTPException(404, "Alarme não encontrado")
    await sync_devices()
    return alarm


@app.delete("/api/alarms/{alarm_id}", dependencies=[api])
async def delete_alarm(alarm_id: int):
    agenda.delete_alarm(alarm_id)
    await sync_devices()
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


# ---- notas ----

@app.get("/api/notes", dependencies=[api])
def get_notes():
    return notes.all_notes()


@app.post("/api/notes", dependencies=[api])
def add_note(body: NameBody):
    if not body.name.strip():
        raise HTTPException(400, "Nota vazia")
    return notes.add(body.name)


@app.delete("/api/notes/{note_id}", dependencies=[api])
def delete_note(note_id: int):
    notes.delete(note_id)
    return {"ok": True}


# ---- casa inteligente ----

@app.post("/api/home/power", dependencies=[api])
async def home_power(body: HomeBody):
    said = await home.control(body.name, body.on)
    if not said:
        raise HTTPException(404, "Aparelho não encontrado")
    return {"message": said}


# ---- rotinas e anúncios ----

@app.post("/api/routines/run", dependencies=[api])
async def run_routine(body: NameBody):
    routine = next((r for r in routines.all_routines() if r["name"] == body.name), None)
    if not routine:
        raise HTTPException(404, "Rotina não encontrada (salve os ajustes antes)")
    asyncio.create_task(run_scheduled_routine(routine))
    return {"ok": True}


@app.post("/api/announce", dependencies=[api])
async def announce_all(body: SayBody):
    if not devices.DEVICES:
        raise HTTPException(404, "Nenhum aparelho conectado")
    await devices.apply_actions({"announce": body.text}, None)
    return {"ok": True}


# ---- Telegram, voz offline ----

@app.get("/api/integrations", dependencies=[api])
def integrations():
    return {"telegram": telegram_bot.status(), "piper": services.piper_status(),
            "ffmpeg": bool(music.ffmpeg_path())}


# ---- segurança ----

@app.post("/api/tokens/rotate", dependencies=[api])
async def rotate_token(body: NameBody):
    if body.name not in ("ADMIN_TOKEN", "DEVICE_TOKEN"):
        raise HTTPException(400, "Use ADMIN_TOKEN ou DEVICE_TOKEN")
    new = env.rotate(body.name)
    if body.name == "DEVICE_TOKEN":
        for dev in list(devices.DEVICES.values()):
            await dev.send_json({"type": "set_token", "token": new})
    log.info("%s trocado pelo painel", body.name)
    return {"name": body.name, "token": new}


# ---- atualização de firmware (OTA) ----

def firmware_info() -> dict:
    if not FIRMWARE.exists():
        return {"available": False}
    data = FIRMWARE.read_bytes()
    return {"available": True, "size": len(data), "md5": hashlib.md5(data).hexdigest(),
            "uploaded": datetime.fromtimestamp(FIRMWARE.stat().st_mtime).isoformat(timespec="seconds")}


@app.get("/api/firmware", dependencies=[api])
def get_firmware():
    return firmware_info()


@app.post("/api/firmware", dependencies=[api])
async def upload_firmware(request: Request):
    data = await request.body()
    if len(data) < 100_000 or data[0] != 0xE9:  # imagens do ESP32 começam com o byte mágico 0xE9
        raise HTTPException(400, "Isso não parece um firmware.bin do ESP32")
    FIRMWARE.write_bytes(data)
    return firmware_info()


@app.post("/api/devices/{device_id}/ota", dependencies=[api])
async def device_ota(device_id: str):
    dev = devices.DEVICES.get(device_id)
    if not dev:
        raise HTTPException(404, "Dispositivo offline")
    if not FIRMWARE.exists():
        raise HTTPException(400, "Envie o firmware.bin primeiro")
    host = dev.server_host  # o mesmo endereço que o ESP32 usou para conectar
    if not host:
        raise HTTPException(500, "Não sei o endereço do servidor visto pelo aparelho")
    url = f"https://{host}/ota/firmware.bin?token={env.DEVICE_TOKEN}"  # mesma conexão criptografada do aparelho
    dev.ota_status = "atualizando…"
    await dev.stop_activity()
    await dev.send_json({"type": "ota", "url": url})
    return {"ok": True}


@app.get("/ota/firmware.bin")
def ota_download(request: Request, token: str = ""):
    if request.url.scheme != "https" and not env.ALLOW_INSECURE_DEVICES:
        raise HTTPException(403, "Firmware só é entregue pela conexão criptografada")
    accepted, _ = env.device_token_ok(token)
    if not accepted:
        env.register_fail(client_ip(request))
        raise HTTPException(401, "Token inválido")
    if not FIRMWARE.exists():
        raise HTTPException(404, "Sem firmware")
    return FileResponse(FIRMWARE, media_type="application/octet-stream",
                        headers={"x-MD5": firmware_info()["md5"]})


# ======================= WebSocket do ESP32 =======================

@app.websocket("/ws/device")
async def device_ws(ws: WebSocket):
    token = ws.query_params.get("token")
    device_id = (ws.query_params.get("id") or "").strip()[:40]
    ip = ws.client.host if ws.client else "?"
    if ws.url.scheme != "wss" and not env.ALLOW_INSECURE_DEVICES:
        await ws.close(code=1008)
        log.warning("Conexão sem criptografia recusada de %s (o ESP32 deve usar wss na porta %s)",
                    ip, env.DEVICE_TLS_PORT)
        return
    accepted, old_token = env.device_token_ok(token)
    if env.is_blocked(ip) or not accepted or not device_id:
        if not env.is_blocked(ip):
            env.register_fail(ip)
        await ws.close(code=1008)
        log.warning("Conexão de dispositivo recusada de %s (token ou id inválido)", ip)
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
        if old_token:  # token foi trocado no painel: entrega o novo para o aparelho
            await dev.send_json({"type": "set_token", "token": env.DEVICE_TOKEN})
        await dev.push_config()
        await dev.push_schedule()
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
