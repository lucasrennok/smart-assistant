"""Peças compartilhadas pelas rotas: login, permissão, modelos e sincronização com os aparelhos."""
import logging

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel

from . import auth, devices, env
from .env import token_ok

log = logging.getLogger("assistente")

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
