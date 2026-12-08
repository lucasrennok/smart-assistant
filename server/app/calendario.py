"""Agenda unificada: usa o Google Agenda se estiver configurado, senão a agenda local (SQLite)."""
import time
from datetime import datetime, timedelta

from . import agenda, db, gcal

_cache: dict = {"ts": 0.0, "events": []}


def using_google() -> bool:
    return gcal.configured()


def _local(ev: dict) -> dict:
    start = datetime.fromisoformat(ev["start"])
    return {"id": f"l:{ev['id']}", "title": ev["title"], "start": ev["start"],
            "end": (start + timedelta(hours=1)).isoformat(), "notes": ev["notes"],
            "remind_minutes": ev["remind_minutes"], "all_day": False, "source": "local"}


async def list_events(start: datetime, end: datetime) -> list:
    if using_google():
        return await gcal.list_events(start, end)
    return [_local(e) for e in agenda.list_events(start, end)]


async def list_all() -> list:
    """Do início de hoje até 60 dias pra frente (painel)."""
    today = db.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return await list_events(today - timedelta(days=1), today + timedelta(days=60))


async def create_event(title: str, start: datetime, duration_minutes: int = 60, notes: str = "",
                       remind_minutes: int | None = None) -> dict:
    if start.tzinfo is None:
        start = start.replace(tzinfo=db.tz())
    _cache["ts"] = 0
    if using_google():
        end = start + timedelta(minutes=duration_minutes or 60)
        return await gcal.create_event(title, start, end, notes, remind_minutes)
    return _local(agenda.create_event(title, start, notes, remind_minutes))


async def delete_event(event_id: str):
    _cache["ts"] = 0
    kind, _, raw = str(event_id).partition(":")
    if kind == "g":
        await gcal.delete_event(raw)
    elif kind == "l":
        agenda.delete_event(int(raw))
    else:
        agenda.delete_event(int(event_id))


async def upcoming(hours: int = 36) -> list:
    """Eventos das próximas horas, com cache curto (o Google tem limite de requisições)."""
    if time.time() - _cache["ts"] < 300:
        return _cache["events"]
    now = db.now()
    events = await list_events(now - timedelta(hours=1), now + timedelta(hours=hours))
    _cache.update(ts=time.time(), events=events)
    return events


async def due_reminders(moment: datetime) -> list:
    default = db.get_setting("event_remind_default")
    announced = db.get_state("announced_reminders", {})
    due = []
    for ev in await upcoming():
        if ev["all_day"]:
            continue
        remind = ev["remind_minutes"] if ev["remind_minutes"] is not None else default
        if remind is None or remind == "":
            continue
        start = datetime.fromisoformat(ev["start"])
        key = f"{ev['id']}|{ev['start']}"
        if start - timedelta(minutes=int(remind)) <= moment < start and key not in announced:
            announced[key] = moment.isoformat()
            due.append(ev)
    if due:
        limit = moment - timedelta(days=2)
        announced = {k: v for k, v in announced.items() if datetime.fromisoformat(v) > limit}
        db.set_state("announced_reminders", announced)
    return due


async def describe_day(day: datetime) -> str:
    """'nenhum compromisso' ou '2 compromissos: X às 10 horas e Y às 15 horas'."""
    start = day.replace(hour=0, minute=0, second=0, microsecond=0)
    events = await list_events(start, start + timedelta(days=1))
    if not events:
        return "nenhum compromisso"
    partes = []
    for ev in events:
        if ev["all_day"]:
            partes.append(f"{ev['title']} o dia todo")
        else:
            t = datetime.fromisoformat(ev["start"]).strftime("%H:%M")
            partes.append(f"{ev['title']} às {agenda.spoken_time(t)}")
    if len(partes) == 1:
        return "1 compromisso: " + partes[0]
    return f"{len(partes)} compromissos: " + ", ".join(partes[:-1]) + " e " + partes[-1]
