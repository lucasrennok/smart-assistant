"""Reset de fábrica: ajustes, login e ajustes dos aparelhos voltam ao padrão.

Mantém os dados do usuário (alarmes, listas, notas, agenda, histórico) e os tokens do .env,
para os ESP32 continuarem conectados. O Wi-Fi do ESP32 só é apagado segurando o botão por 10 s.
"""
import logging

from . import auth, db

log = logging.getLogger("assistente")


async def factory_reset():
    from . import devices
    db.factory_reset_settings()
    auth.reset_to_default()
    for dev in list(devices.DEVICES.values()):
        db.save_device(dev.id, {})
        dev.wake_rec = None
        await dev.push_config()
    log.warning("Reset de fábrica feito: ajustes e login voltaram ao padrão")
