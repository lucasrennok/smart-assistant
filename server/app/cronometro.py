"""Cronômetro (conta o tempo para cima). Sobrevive a reinícios do servidor."""
from datetime import datetime

from . import db

KEY = "stopwatch"


def _get() -> dict:
    return db.get_state(KEY, {"running": False, "start": None, "accum": 0.0})


def elapsed() -> float:
    sw = _get()
    total = sw["accum"]
    if sw["running"] and sw["start"]:
        total += (db.now() - datetime.fromisoformat(sw["start"])).total_seconds()
    return total


def running() -> bool:
    return _get()["running"]


def start() -> bool:
    """Inicia ou continua. Retorna False se já estava rodando."""
    sw = _get()
    if sw["running"]:
        return False
    sw.update(running=True, start=db.now().isoformat())
    db.set_state(KEY, sw)
    return True


def stop() -> float:
    total = elapsed()
    db.set_state(KEY, {"running": False, "start": None, "accum": total})
    return total


def reset():
    db.set_state(KEY, None)


def spoken(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    parts = []
    if h:
        parts.append(f"{h} hora" + ("s" if h > 1 else ""))
    if m:
        parts.append(f"{m} minuto" + ("s" if m > 1 else ""))
    if s or not parts:
        parts.append(f"{s} segundo" + ("s" if s != 1 else ""))
    return " e ".join(parts) if len(parts) < 3 else f"{parts[0]}, {parts[1]} e {parts[2]}"
