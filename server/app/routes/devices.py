"""Aparelhos (ESP32): ajustes, comandos, música, firmware pelo Wi-Fi e a conexão WebSocket."""
import hashlib
import json
from datetime import datetime
from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from .. import db, devices, env
from ..deps import MusicBody, SayBody, api, client_ip, log
from ..env import DATA_DIR

router = APIRouter()
FIRMWARE = DATA_DIR / "firmware.bin"


@router.get("/api/devices", dependencies=[api])
def list_devices():
    return devices.status_list()


@router.put("/api/devices/{device_id}", dependencies=[api])
async def update_device(device_id: str, body: dict):
    if body.get("mode") not in (None, "button", "wake"):
        raise HTTPException(400, "Modo inválido")
    cfg = db.save_device(device_id, body)
    if device_id in devices.DEVICES:
        await devices.DEVICES[device_id].push_config()
    return cfg


@router.delete("/api/devices/{device_id}", dependencies=[api])
def delete_device(device_id: str):
    db.delete_device(device_id)
    return {"ok": True}


@router.post("/api/devices/{device_id}/say", dependencies=[api])
async def device_say(device_id: str, body: SayBody):
    dev = devices.DEVICES.get(device_id)
    if not dev:
        raise HTTPException(404, "Dispositivo offline")
    dev.run(dev.speak(body.text))
    return {"ok": True}


@router.post("/api/devices/{device_id}/listen", dependencies=[api])
async def device_listen(device_id: str):
    dev = devices.DEVICES.get(device_id)
    if not dev:
        raise HTTPException(404, "Dispositivo offline")
    await dev.stop_activity()
    await dev.start_listening()
    return {"ok": True}


@router.post("/api/devices/{device_id}/music", dependencies=[api])
async def device_music(device_id: str, body: MusicBody):
    if device_id not in devices.DEVICES:
        raise HTTPException(404, "Dispositivo offline")
    message = await devices.apply_actions({"music": {"cmd": body.cmd, "query": body.query}}, device_id)
    return {"ok": not message, "message": message or ""}


@router.post("/api/devices/{device_id}/beep", dependencies=[api])
async def device_beep(device_id: str):
    dev = devices.DEVICES.get(device_id)
    if not dev:
        raise HTTPException(404, "Dispositivo offline")
    await dev.send_json({"type": "beep", "kind": "ok"})
    return {"ok": True}


def firmware_info() -> dict:
    if not FIRMWARE.exists():
        return {"available": False}
    data = FIRMWARE.read_bytes()
    return {"available": True, "size": len(data), "md5": hashlib.md5(data).hexdigest(),
            "uploaded": datetime.fromtimestamp(FIRMWARE.stat().st_mtime).isoformat(timespec="seconds")}


@router.get("/api/firmware", dependencies=[api])
def get_firmware():
    return firmware_info()


# A partição de app do min_spiffs.csv tem 1,9 MB: nada maior que isso é um firmware válido.
MAX_FIRMWARE = 2 * 1024 * 1024


@router.post("/api/firmware", dependencies=[api])
async def upload_firmware(request: Request):
    # lê em pedaços e para no limite, sem guardar na memória um envio gigante
    data = bytearray()
    async for parte in request.stream():
        data += parte
        if len(data) > MAX_FIRMWARE:
            raise HTTPException(413, "Arquivo grande demais para o ESP32 (máximo 2 MB)")
    data = bytes(data)
    if len(data) < 100_000 or data[0] != 0xE9:  # imagens do ESP32 começam com o byte mágico 0xE9
        raise HTTPException(400, "Isso não parece um firmware.bin do ESP32")
    FIRMWARE.write_bytes(data)
    return firmware_info()


@router.post("/api/devices/{device_id}/ota", dependencies=[api])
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


@router.get("/ota/firmware.bin")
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


@router.websocket("/ws/device")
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
