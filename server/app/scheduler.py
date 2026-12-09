"""Agendador: alarmes, lembretes da agenda, resumo diário, rotinas e sincronização com os aparelhos."""
import asyncio
import logging
import time
from datetime import datetime

from . import agenda, assistant, calendario, db, devices, routines

log = logging.getLogger("assistente")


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
