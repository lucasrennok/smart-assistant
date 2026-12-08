"""Alarmes, timers e agenda (regras de negócio, sem rede)."""
import json
from datetime import datetime, timedelta

from . import db

DIAS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]


def compute_next(time_str: str, days: list[int], after: datetime) -> datetime:
    """Próximo horário em que um alarme HH:MM deve tocar depois de `after`."""
    hour, minute = (int(x) for x in time_str.split(":"))
    candidate = after.replace(hour=hour, minute=minute, second=0, microsecond=0)
    for offset in range(0, 8):
        moment = candidate + timedelta(days=offset)
        if moment <= after:
            continue
        if not days or moment.weekday() in days:
            return moment
    return candidate + timedelta(days=1)


def _row(alarm: dict) -> dict:
    alarm["days"] = json.loads(alarm["days"])
    alarm["enabled"] = bool(alarm["enabled"])
    return alarm


def list_alarms(only_enabled=False):
    sql = "SELECT * FROM alarms"
    if only_enabled:
        sql += " WHERE enabled = 1"
    sql += " ORDER BY enabled DESC, next_fire"
    return [_row(a) for a in db.query(sql)]


def get_alarm(alarm_id: int):
    rows = db.query("SELECT * FROM alarms WHERE id = ?", (alarm_id,))
    return _row(rows[0]) if rows else None


def create_alarm(time_str: str, days=None, label="", device_id=None, tomorrow=False, on_date=None):
    """Cria alarme. `days` = recorrente; `on_date` (date) = data única; `tomorrow` = amanhã."""
    days = sorted(set(int(d) for d in (days or []) if 0 <= int(d) <= 6))
    hour, minute = (int(x) for x in time_str.split(":"))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("Horário inválido")
    time_str = f"{hour:02d}:{minute:02d}"
    current = db.now()
    after = current
    if on_date and not days:
        after = datetime.combine(on_date, datetime.min.time(), tzinfo=current.tzinfo) - timedelta(seconds=1)
        if compute_next(time_str, [], after) <= current:  # mesmo dia da semana, mas já passou
            after += timedelta(days=7)
    elif tomorrow and not days:
        after = current.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1) - timedelta(seconds=1)
    next_fire = compute_next(time_str, days, after)
    alarm_id = db.execute(
        "INSERT INTO alarms(kind, label, time, days, next_fire, enabled, device_id, created_at) "
        "VALUES('alarm', ?, ?, ?, ?, 1, ?, ?)",
        (label, time_str, json.dumps(days), next_fire.isoformat(), device_id, db.now().isoformat()),
    )
    return get_alarm(alarm_id)


def create_timer(seconds: int, label="", device_id=None):
    if seconds <= 0:
        raise ValueError("Duração inválida")
    fire = db.now() + timedelta(seconds=seconds)
    alarm_id = db.execute(
        "INSERT INTO alarms(kind, label, time, days, next_fire, enabled, device_id, created_at) "
        "VALUES('timer', ?, NULL, '[]', ?, 1, ?, ?)",
        (label, fire.isoformat(), device_id, db.now().isoformat()),
    )
    return get_alarm(alarm_id)


def update_alarm(alarm_id: int, changes: dict):
    alarm = get_alarm(alarm_id)
    if not alarm:
        return None
    label = changes.get("label", alarm["label"])
    enabled = bool(changes.get("enabled", alarm["enabled"]))
    time_str = changes.get("time", alarm["time"])
    days = changes.get("days", alarm["days"])
    next_fire = alarm["next_fire"]
    if alarm["kind"] == "alarm" and enabled:
        next_fire = compute_next(time_str, days, db.now()).isoformat()
    db.execute(
        "UPDATE alarms SET label = ?, enabled = ?, time = ?, days = ?, next_fire = ? WHERE id = ?",
        (label, int(enabled), time_str, json.dumps(days), next_fire, alarm_id),
    )
    return get_alarm(alarm_id)


def delete_alarm(alarm_id: int):
    db.execute("DELETE FROM alarms WHERE id = ?", (alarm_id,))


def disable_all_alarms():
    db.execute("DELETE FROM alarms WHERE kind = 'timer'")
    db.execute("UPDATE alarms SET enabled = 0 WHERE enabled = 1")


def due_alarms(moment: datetime):
    due = []
    for alarm in list_alarms(only_enabled=True):
        if alarm["next_fire"] and datetime.fromisoformat(alarm["next_fire"]) <= moment:
            due.append(alarm)
    return due


def mark_fired(alarm: dict, moment: datetime):
    if alarm["kind"] == "alarm" and alarm["days"]:
        nxt = compute_next(alarm["time"], alarm["days"], moment)
        db.execute("UPDATE alarms SET next_fire = ? WHERE id = ?", (nxt.isoformat(), alarm["id"]))
    elif alarm["kind"] == "timer":
        db.execute("DELETE FROM alarms WHERE id = ?", (alarm["id"],))
    else:
        db.execute("UPDATE alarms SET enabled = 0 WHERE id = ?", (alarm["id"],))


def describe_alarm(alarm: dict) -> str:
    if alarm["kind"] == "timer":
        fire = datetime.fromisoformat(alarm["next_fire"])
        restante = fire - db.now()
        minutos = max(0, int(restante.total_seconds() // 60))
        if minutos == 0:
            txt = "timer que termina em menos de um minuto"
        else:
            txt = f"timer que termina em {minutos} minuto" + ("s" if minutos > 1 else "")
    else:
        days = alarm["days"]
        if not days:
            quando = ""
        elif days == list(range(7)):
            quando = " todos os dias"
        elif days == [0, 1, 2, 3, 4]:
            quando = " nos dias de semana"
        elif days == [5, 6]:
            quando = " no fim de semana"
        else:
            quando = " nas " + ", ".join(DIAS[d] + "s" for d in days)
        txt = f"alarme das {spoken_time(alarm['time'])}{quando}"
    if alarm["label"]:
        txt += f" ({alarm['label']})"
    return txt


def spoken_time(time_str: str) -> str:
    hour, minute = (int(x) for x in time_str.split(":"))
    if minute == 0:
        return f"{hour} horas" if hour != 1 else "1 hora"
    return f"{hour} e {minute:02d}" if minute < 10 else f"{hour} e {minute}"


# ---------------- agenda ----------------

def list_events(start: datetime | None = None, end: datetime | None = None):
    events = db.query("SELECT * FROM events ORDER BY start")
    result = []
    for ev in events:
        moment = datetime.fromisoformat(ev["start"])
        if start and moment < start:
            continue
        if end and moment >= end:
            continue
        result.append(ev)
    return result


def create_event(title: str, start: datetime, notes="", remind_minutes=None):
    if start.tzinfo is None:
        start = start.replace(tzinfo=db.tz())
    event_id = db.execute(
        "INSERT INTO events(title, start, notes, remind_minutes, reminded) VALUES(?, ?, ?, ?, 0)",
        (title, start.isoformat(), notes, remind_minutes),
    )
    return db.query("SELECT * FROM events WHERE id = ?", (event_id,))[0]


def update_event(event_id: int, changes: dict):
    rows = db.query("SELECT * FROM events WHERE id = ?", (event_id,))
    if not rows:
        return None
    ev = rows[0]
    title = changes.get("title", ev["title"])
    start = changes.get("start", ev["start"])
    start_dt = datetime.fromisoformat(start)
    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=db.tz())
    notes = changes.get("notes", ev["notes"])
    remind = changes.get("remind_minutes", ev["remind_minutes"])
    db.execute(
        "UPDATE events SET title = ?, start = ?, notes = ?, remind_minutes = ?, reminded = 0 WHERE id = ?",
        (title, start_dt.isoformat(), notes, remind, event_id),
    )
    return db.query("SELECT * FROM events WHERE id = ?", (event_id,))[0]


def delete_event(event_id: int):
    db.execute("DELETE FROM events WHERE id = ?", (event_id,))


def alarm_schedule(hours: int = 48, limit: int = 20) -> list[dict]:
    """Próximos disparos (epoch UTC) para o ESP32 guardar e tocar sozinho se o servidor cair."""
    now = db.now()
    end = now + timedelta(hours=hours)
    items = []
    for alarm in list_alarms(only_enabled=True):
        if not alarm["next_fire"]:
            continue
        moment = datetime.fromisoformat(alarm["next_fire"])
        while moment <= end and len(items) < limit * 2:
            items.append({"id": alarm["id"], "at": int(moment.timestamp()), "kind": alarm["kind"],
                          "device_id": alarm["device_id"]})
            if alarm["kind"] != "alarm" or not alarm["days"]:
                break
            moment = compute_next(alarm["time"], alarm["days"], moment)
    items.sort(key=lambda x: x["at"])
    return items[:limit]
