"""Reset de fábrica: ajustes, login e ajustes dos aparelhos voltam ao padrão.

Mantém os dados do usuário (alarmes, listas, notas, agenda, histórico) e os tokens do .env,
para os ESP32 continuarem conectados. O Wi-Fi do ESP32 só é apagado segurando o botão por 10 s.
Antes de apagar, guarda um backup local (data/backups/) que pode ser restaurado pelo painel.
"""
import logging

from . import auth, backup, db

log = logging.getLogger("assistente")


async def factory_reset():
    from . import devices
    try:
        name = backup.save_local("antes-do-reset")
        log.warning("Backup antes do reset guardado em data/backups/%s", name)
    except Exception:  # o reset por voz não pode falhar por causa do backup
        log.exception("Não consegui guardar o backup antes do reset")
    db.factory_reset_settings()
    auth.reset_to_default()
    for dev in list(devices.DEVICES.values()):
        db.save_device(dev.id, {})
        dev.wake_rec = None
        await dev.push_config()
    log.warning("Reset de fábrica feito: ajustes e login voltaram ao padrão")
