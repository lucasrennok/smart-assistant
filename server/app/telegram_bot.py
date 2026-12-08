"""Bot do Telegram: fale com a assistente de qualquer lugar e receba alarmes e lembretes no celular.

1. No Telegram, fale com o @BotFather → /newbot → copie o token.
2. Cole o token no painel (Ajustes → Telegram) e salve.
3. Mande qualquer mensagem para o seu bot: ele responde com o seu chat ID.
4. Coloque esse ID em "Chats autorizados" no painel. Pronto.

Só os chats autorizados conseguem comandar a assistente.
"""
import asyncio
import logging

import httpx

from . import db

log = logging.getLogger("assistente")
API = "https://api.telegram.org"
_queue: asyncio.Queue | None = None
_status = {"ok": False, "bot": "", "error": ""}

HELP = ("Oi! Sou a sua assistente. Me mande texto ou áudio, como no alto-falante:\n"
        "• que horas são / previsão do tempo\n"
        "• adiciona leite na lista de compras / o que tem na lista de compras\n"
        "• me acorda às 7 / timer de 10 minutos\n"
        "• o que tenho amanhã / marca dentista sexta às 14h\n"
        "• liga a luz da sala / abre o portão\n"
        "• anuncia que o jantar está pronto\n"
        "• toca uma música (no alto-falante de casa)")


def status() -> dict:
    return dict(_status)


def allowed_chats() -> set[int]:
    raw = db.get_setting("telegram_chats") or ""
    result = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            result.add(int(part))
    return result


def notify(text: str):
    """Agenda o envio de uma notificação para todos os chats autorizados (não bloqueia)."""
    if _queue is None or not db.get_setting("telegram_token") or not db.get_setting("telegram_notify"):
        return
    for chat in allowed_chats():
        _queue.put_nowait((chat, text))


async def _call(client: httpx.AsyncClient, token: str, method: str, **params):
    resp = await client.post(f"{API}/bot{token}/{method}", json=params, timeout=40)
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(data.get("description", "erro do Telegram"))
    return data["result"]


async def _send(client, token, chat_id: int, text: str):
    for start in range(0, len(text), 4000):
        await _call(client, token, "sendMessage", chat_id=chat_id, text=text[start:start + 4000])


async def _voice_to_text(client, token, file_id: str) -> str:
    from . import music, services
    info = await _call(client, token, "getFile", file_id=file_id)
    resp = await client.get(f"{API}/file/bot{token}/{info['file_path']}", timeout=60)
    pcm = await asyncio.to_thread(music.decode_bytes, resp.content, services.SAMPLE_RATE)
    return await services.transcribe(pcm)


async def _handle(client, token, msg: dict):
    from . import assistant
    chat_id = msg["chat"]["id"]
    if chat_id not in allowed_chats():
        await _send(client, token, chat_id,
                    f"Seu chat ID é {chat_id}. Para eu responder, adicione esse número em "
                    "Ajustes → Telegram → Chats autorizados, no painel da assistente.")
        return
    text = (msg.get("text") or "").strip()
    prefix = ""
    if not text and (msg.get("voice") or msg.get("audio")):
        media = msg.get("voice") or msg.get("audio")
        try:
            text = await _voice_to_text(client, token, media["file_id"])
        except Exception as exc:
            await _send(client, token, chat_id, f"Não consegui ouvir o áudio: {exc}")
            return
        if not text:
            await _send(client, token, chat_id, "Não entendi o áudio.")
            return
        prefix = f"🎤 “{text}”\n"
    if not text:
        return
    if text in ("/start", "/ajuda", "/help"):
        await _send(client, token, chat_id, HELP)
        return
    reply, _ = await assistant.handle_text(text.lstrip("/"), None, source="telegram")
    await _send(client, token, chat_id, prefix + (reply or "Feito."))


async def _sender(client):
    while True:
        chat, text = await _queue.get()
        token = db.get_setting("telegram_token")
        if not token:
            continue
        try:
            await _send(client, token, chat, text)
        except Exception as exc:
            log.warning("Telegram: falha ao notificar: %s", exc)


async def run():
    """Loop principal (long polling). Fica quieto enquanto não houver token."""
    global _queue
    _queue = asyncio.Queue()
    offset = 0
    current = None
    async with httpx.AsyncClient() as client:
        sender = asyncio.create_task(_sender(client))
        try:
            while True:
                token = db.get_setting("telegram_token")
                if not token:
                    _status.update(ok=False, bot="", error="")
                    await asyncio.sleep(5)
                    continue
                if token != current:
                    try:
                        me = await _call(client, token, "getMe")
                        _status.update(ok=True, bot=me.get("username", ""), error="")
                        current = token
                        log.info("Telegram conectado: @%s", _status["bot"])
                    except Exception as exc:
                        _status.update(ok=False, error=str(exc))
                        await asyncio.sleep(30)
                        continue
                try:
                    updates = await _call(client, token, "getUpdates", offset=offset, timeout=25,
                                          allowed_updates=["message"])
                except Exception as exc:
                    _status.update(error=str(exc))
                    await asyncio.sleep(10)
                    continue
                for upd in updates:
                    offset = upd["update_id"] + 1
                    if "message" in upd:
                        asyncio.create_task(_safe(_handle(client, token, upd["message"])))
        finally:
            sender.cancel()


async def _safe(coro):
    try:
        await coro
    except Exception as exc:
        log.warning("Telegram: erro ao responder: %s", exc)
