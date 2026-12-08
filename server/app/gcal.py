"""Google Agenda via conta de serviço (sem tela de login).

Como configurar está no README: crie uma conta de serviço no Google Cloud, baixe a
chave JSON, compartilhe sua agenda com o e-mail da conta de serviço com permissão
"Fazer alterações nos eventos" e cole a chave + o ID da agenda no painel.
"""
import base64
import json
import time
from datetime import datetime

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from . import db

SCOPE = "https://www.googleapis.com/auth/calendar"
API = "https://www.googleapis.com/calendar/v3"
_token: dict = {"value": None, "exp": 0, "account": None}


def configured() -> bool:
    s = db.get_settings()
    return bool(s["gcal_calendar_id"] and s["gcal_service_account"])


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _account() -> dict:
    raw = db.get_setting("gcal_service_account")
    try:
        info = json.loads(raw)
        info["client_email"], info["private_key"]
    except (ValueError, KeyError, TypeError):
        raise RuntimeError("A chave JSON da conta de serviço é inválida")
    return info


async def _access_token() -> str:
    info = _account()
    if _token["value"] and _token["account"] == info["client_email"] and time.time() < _token["exp"] - 60:
        return _token["value"]
    now = int(time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    claims = {"iss": info["client_email"], "scope": SCOPE, "aud": "https://oauth2.googleapis.com/token",
              "iat": now, "exp": now + 3600}
    signing_input = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(claims).encode())}"
    key = serialization.load_pem_private_key(info["private_key"].encode(), password=None)
    signature = key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
    assertion = f"{signing_input}.{_b64(signature)}"
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post("https://oauth2.googleapis.com/token", data={
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion})
    if resp.status_code >= 400:
        raise RuntimeError(f"Google recusou a chave: {resp.text[:200]}")
    data = resp.json()
    _token.update(value=data["access_token"], exp=now + data.get("expires_in", 3600), account=info["client_email"])
    return _token["value"]


async def _request(method: str, path: str, **kwargs):
    token = await _access_token()
    url = f"{API}/calendars/{_quote(db.get_setting('gcal_calendar_id'))}{path}"
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.request(method, url, headers={"Authorization": f"Bearer {token}"}, **kwargs)
    if resp.status_code == 404:
        raise RuntimeError("Agenda não encontrada. Confira o ID e se ela foi compartilhada com a conta de serviço.")
    if resp.status_code == 403:
        raise RuntimeError("Sem permissão. Compartilhe a agenda com a conta de serviço com 'Fazer alterações nos eventos'.")
    if resp.status_code >= 400:
        raise RuntimeError(f"Google Agenda respondeu {resp.status_code}: {resp.text[:200]}")
    return resp.json() if resp.content else {}


def _quote(text: str) -> str:
    from urllib.parse import quote
    return quote(text, safe="")


def _parse_time(value: dict) -> tuple[datetime, bool]:
    """Retorna (início, dia_inteiro)."""
    if "dateTime" in value:
        return datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00")).astimezone(db.tz()), False
    day = datetime.fromisoformat(value["date"])
    return day.replace(tzinfo=db.tz()), True


def _normalize(ev: dict) -> dict:
    start, all_day = _parse_time(ev["start"])
    end, _ = _parse_time(ev.get("end", ev["start"]))
    remind = None
    reminders = ev.get("reminders") or {}
    overrides = reminders.get("overrides") or []
    if overrides:
        remind = min(o.get("minutes", 10) for o in overrides)
    return {"id": f"g:{ev['id']}", "title": ev.get("summary", "(sem título)"), "start": start.isoformat(),
            "end": end.isoformat(), "notes": ev.get("description", ""), "remind_minutes": remind,
            "all_day": all_day, "source": "google"}


async def list_events(start: datetime, end: datetime) -> list:
    data = await _request("GET", "/events", params={
        "timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
        "orderBy": "startTime", "maxResults": 100})
    return [_normalize(ev) for ev in data.get("items", []) if ev.get("status") != "cancelled"]


async def create_event(title: str, start: datetime, end: datetime, notes="", remind_minutes=None) -> dict:
    body = {"summary": title, "description": notes,
            "start": {"dateTime": start.isoformat(), "timeZone": db.get_setting("timezone")},
            "end": {"dateTime": end.isoformat(), "timeZone": db.get_setting("timezone")}}
    if remind_minutes is not None:
        body["reminders"] = {"useDefault": False, "overrides": [{"method": "popup", "minutes": int(remind_minutes)}]}
    return _normalize(await _request("POST", "/events", json=body))


async def delete_event(event_id: str):
    await _request("DELETE", f"/events/{_quote(event_id)}")


async def test() -> str:
    data = await _request("GET", "")
    return data.get("summary", "agenda")
