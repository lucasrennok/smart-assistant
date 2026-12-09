"""Alarmes, timers e agenda (Google ou local)."""
from datetime import datetime
from fastapi import APIRouter, HTTPException

from .. import agenda, calendario, devices, gcal
from ..deps import AlarmBody, EventBody, api, sync_devices

router = APIRouter()


@router.get("/api/alarms", dependencies=[api])
def list_alarms():
    return [{**a, "descricao": agenda.describe_alarm(a)} for a in agenda.list_alarms()]


@router.post("/api/alarms", dependencies=[api])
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


@router.put("/api/alarms/{alarm_id}", dependencies=[api])
async def update_alarm(alarm_id: int, body: dict):
    alarm = agenda.update_alarm(alarm_id, body)
    if not alarm:
        raise HTTPException(404, "Alarme não encontrado")
    await sync_devices()
    return alarm


@router.delete("/api/alarms/{alarm_id}", dependencies=[api])
async def delete_alarm(alarm_id: int):
    agenda.delete_alarm(alarm_id)
    await sync_devices()
    return {"ok": True}


@router.post("/api/alarms/stop", dependencies=[api])
async def stop_alarms():
    await devices.stop_ringing()
    return {"ok": True}


@router.get("/api/events", dependencies=[api])
async def list_events():
    try:
        return {"source": "google" if calendario.using_google() else "local", "events": await calendario.list_all()}
    except Exception as exc:
        raise HTTPException(502, str(exc))


@router.post("/api/events", dependencies=[api])
async def create_event(body: EventBody):
    try:
        return await calendario.create_event(body.title, datetime.fromisoformat(body.start), body.duration_minutes,
                                             body.notes, body.remind_minutes)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(502, str(exc))


@router.delete("/api/events/{event_id}", dependencies=[api])
async def delete_event(event_id: str):
    try:
        await calendario.delete_event(event_id)
    except RuntimeError as exc:
        raise HTTPException(502, str(exc))
    return {"ok": True}


@router.post("/api/gcal/test", dependencies=[api])
async def test_gcal():
    if not gcal.configured():
        raise HTTPException(400, "Preencha o ID da agenda e a chave JSON da conta de serviço")
    try:
        return {"ok": True, "calendar": await gcal.test()}
    except Exception as exc:
        raise HTTPException(502, str(exc))
