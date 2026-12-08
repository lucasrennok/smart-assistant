"""Rotinas: uma frase (ou um horário) que dispara vários comandos em sequência.

Exemplo: "boa noite" → ["desliga a luz do quarto", "quais alarmes eu tenho", "toca música calma",
"desliga a música em 30 minutos"]. Cada comando é processado como se você tivesse falado.
"""
import re
import unicodedata
from datetime import datetime

from . import db


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFD", (text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", text).split())


def all_routines() -> list[dict]:
    result = []
    for r in db.get_setting("routines") or []:
        phrases = [p.strip() for p in (r.get("phrases") or []) if p and p.strip()]
        if r.get("name") and phrases:
            result.append({"name": r["name"].strip(), "phrases": phrases, "time": r.get("time") or "",
                           "days": r.get("days") or []})
    return result


def match(text: str) -> dict | None:
    """Rotina disparada pela frase: o nome exato, ou 'rotina X', 'executa a rotina X', 'modo X'."""
    t = _norm(text)
    t = re.sub(r"^(executa|execute|roda|rode|inicia|inicie|ativa|ative|liga|ligue)\s+", "", t)
    t = re.sub(r"^(a\s+)?(rotina|modo)\s+", "", t)
    for routine in all_routines():
        if _norm(routine["name"]) == t:
            return routine
    return None


def due(moment: datetime) -> list[dict]:
    """Rotinas agendadas para este minuto (cada uma roda uma vez por dia)."""
    hhmm = moment.strftime("%H:%M")
    ran = db.get_state("routines_ran", {})
    today = moment.date().isoformat()
    result = []
    for routine in all_routines():
        if routine["time"] != hhmm:
            continue
        if routine["days"] and moment.weekday() not in routine["days"]:
            continue
        key = _norm(routine["name"])
        if ran.get(key) == today:
            continue
        ran[key] = today
        result.append(routine)
    if result:
        db.set_state("routines_ran", ran)
    return result
