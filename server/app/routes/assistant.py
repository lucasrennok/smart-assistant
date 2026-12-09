"""Assistente: perguntas por texto e voz, clima, casa, rotinas e anúncios."""
import asyncio
import base64
from fastapi import APIRouter, HTTPException, Request

from .. import assistant, devices, home, routines, services, weather
from ..deps import AskBody, HomeBody, NameBody, SayBody, api, log
from ..scheduler import run_scheduled_routine

router = APIRouter()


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


@router.post("/api/ask", dependencies=[api])
async def ask(body: AskBody):
    return await _reply_payload(body.text, body.device_id, body.speak_on_device, body.want_audio, "painel")


@router.post("/api/voice", dependencies=[api])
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


@router.get("/api/weather", dependencies=[api])
async def get_weather(city: str | None = None, days_ahead: int = 0):
    try:
        data = await weather.get_weather(city or None, days_ahead)
    except Exception as exc:
        raise HTTPException(502, f"Open-Meteo indisponível: {exc}")
    if "erro" in data:
        raise HTTPException(404, data["erro"])
    return {"data": data, "text": await weather.describe(city or None, days_ahead)}


@router.post("/api/home/power", dependencies=[api])
async def home_power(body: HomeBody):
    said = await home.control(body.name, body.on)
    if not said:
        raise HTTPException(404, "Aparelho não encontrado")
    return {"message": said}


@router.post("/api/routines/run", dependencies=[api])
async def run_routine(body: NameBody):
    routine = next((r for r in routines.all_routines() if r["name"] == body.name), None)
    if not routine:
        raise HTTPException(404, "Rotina não encontrada (salve os ajustes antes)")
    asyncio.create_task(run_scheduled_routine(routine))
    return {"ok": True}


@router.post("/api/announce", dependencies=[api])
async def announce_all(body: SayBody):
    if not devices.DEVICES:
        raise HTTPException(404, "Nenhum aparelho conectado")
    await devices.apply_actions({"announce": body.text}, None)
    return {"ok": True}
