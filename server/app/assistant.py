"""Cérebro da assistente: comandos locais primeiro, depois IA com ferramentas."""
import json
import logging
import re
import time
from datetime import datetime, timedelta

from . import agenda, calendario, db, home, intents, lists, notes, routines, services, weather

log = logging.getLogger("assistente")

# memória curta de conversa (por dispositivo/origem), expira após alguns minutos
_conversations: dict[str, dict] = {}
CONVERSATION_TTL = 300
MAX_TURNS = 6

def _fn(name, description, properties=None, required=None):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties or {}, "required": required or []}}}


TOOLS = [
    _fn("web_search", "Pesquisa na internet. Use para notícias, resultados de jogos, preços, fatos recentes "
        "ou qualquer coisa que você não tenha certeza. Depois resuma a resposta em fala curta.",
        {"query": {"type": "string"}}, ["query"]),
    _fn("get_weather", "Previsão do tempo. city vazio = cidade padrão do usuário. days_ahead: 0 hoje, 1 amanhã... até 6.",
        {"city": {"type": "string"}, "days_ahead": {"type": "integer"}}),
    _fn("create_alarm", "Cria alarme/despertador. days: dias da semana para repetir (0=segunda ... 6=domingo); "
        "vazio = uma vez. date: data única opcional YYYY-MM-DD.",
        {"time": {"type": "string", "description": "HH:MM, 24h"}, "days": {"type": "array", "items": {"type": "integer"}},
         "date": {"type": "string"}, "label": {"type": "string"}}, ["time"]),
    _fn("create_timer", "Cria um timer/lembrete que toca daqui a N segundos.",
        {"seconds": {"type": "integer"}, "label": {"type": "string"}}, ["seconds"]),
    _fn("list_alarms", "Lista alarmes e timers ativos (com id)."),
    _fn("delete_alarm", "Apaga um alarme/timer pelo id.", {"id": {"type": "integer"}}, ["id"]),
    _fn("add_event", "Adiciona um compromisso na agenda (Google Agenda, se configurado). start: YYYY-MM-DDTHH:MM. "
        "duration_minutes padrão 60. remind_minutes: avisar quantos minutos antes (opcional).",
        {"title": {"type": "string"}, "start": {"type": "string"}, "duration_minutes": {"type": "integer"},
         "notes": {"type": "string"}, "remind_minutes": {"type": "integer"}}, ["title", "start"]),
    _fn("list_events", "Lista compromissos entre duas datas (YYYY-MM-DD, fim exclusivo).",
        {"from_date": {"type": "string"}, "to_date": {"type": "string"}}, ["from_date", "to_date"]),
    _fn("delete_event", "Apaga um compromisso pelo id (texto, como veio de list_events).",
        {"id": {"type": "string"}}, ["id"]),
    _fn("list_add", "Adiciona itens a uma lista (compras, afazeres ou outra; cria se não existir).",
        {"list": {"type": "string"}, "items": {"type": "array", "items": {"type": "string"}}}, ["list", "items"]),
    _fn("list_show", "Mostra os itens pendentes de uma lista. list vazio = todas as listas.",
        {"list": {"type": "string"}}),
    _fn("list_remove", "Remove um item de uma lista.", {"list": {"type": "string"}, "item": {"type": "string"}},
        ["list", "item"]),
    _fn("list_clear", "Apaga todos os itens de uma lista.", {"list": {"type": "string"}}, ["list"]),
    _fn("day_summary", "Resumo do dia: hora, clima, compromissos de hoje e afazeres pendentes."),
    _fn("play_music", "Toca música no alto-falante. query: nome da música/artista/rádio; vazio = músicas da pasta local.",
        {"query": {"type": "string"}}),
    _fn("music_control", "Controla a música: stop, pause, resume ou next.",
        {"cmd": {"type": "string", "enum": ["stop", "pause", "resume", "next"]}}, ["cmd"]),
    _fn("set_volume", "Muda o volume do alto-falante (0 a 100).", {"level": {"type": "integer"}}, ["level"]),
    _fn("music_sleep", "Desliga a música depois de N minutos (timer de sono).",
        {"minutes": {"type": "integer"}}, ["minutes"]),
    _fn("home_control", "Liga/desliga, abre/fecha aparelhos da casa (luzes, tomadas, portão). "
        "device: nome ou parte do nome (ex.: 'luz do quarto', 'luzes', 'portão'). on=true liga/abre.",
        {"device": {"type": "string"}, "on": {"type": "boolean"}}, ["device", "on"]),
    _fn("remember", "Guarda uma informação que o usuário pediu para lembrar.",
        {"text": {"type": "string"}}, ["text"]),
    _fn("forget", "Apaga uma informação guardada.", {"text": {"type": "string"}}, ["text"]),
    _fn("announce", "Fala um aviso em todos os alto-falantes da casa.", {"text": {"type": "string"}}, ["text"]),
]


def system_prompt() -> str:
    s = db.get_settings()
    now = db.now()
    dia = agenda.DIAS[now.weekday()]
    return (
        f"Você é {s['assistant_name']}, assistente de voz que fala português do Brasil, "
        "funcionando num alto-falante inteligente feito com ESP32. "
        "Sua resposta será convertida em fala: responda em 1 a 3 frases curtas, naturais, "
        "sem markdown, sem listas, sem emojis, sem links e sem abreviações estranhas. "
        "Escreva números de forma que soem bem falados. "
        f"Agora é {dia}, {now.strftime('%Y-%m-%d %H:%M')} (fuso {s['timezone']}). "
        "Calcule datas relativas (amanhã, sexta que vem) a partir disso. "
        "Use as ferramentas para alarmes, timers, agenda, listas, clima, música e volume. "
        f"A cidade padrão do usuário é {s['weather_city']}. "
        + (f"Aparelhos da casa que você controla com home_control: {', '.join(d['name'] for d in home.devices())}. "
           if home.devices() else "")
        + notes.for_prompt()
        + ("Use web_search sempre que a pergunta depender de informação atual ou que você não saiba com certeza. "
           if s["web_search"] else "Você não tem acesso à internet. ")
        + (s.get("personality") or "")
    )


def to_speech(text: str) -> str:
    """Remove formatação que fica ruim falada."""
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_#`>|]", "", text)
    text = re.sub(r"^\s*[-•]\s*", "", text, flags=re.M)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


async def run_tool(name: str, args: dict, ctx: dict) -> object:
    device_id = ctx.get("device_id")
    try:
        if name == "web_search":
            if not db.get_setting("web_search"):
                return {"erro": "pesquisa desativada"}
            return await services.web_search(args.get("query", ""))
        if name == "create_alarm":
            on_date = datetime.strptime(args["date"], "%Y-%m-%d").date() if args.get("date") else None
            alarm = agenda.create_alarm(args["time"], args.get("days") or [], args.get("label", ""),
                                        device_id=device_id, on_date=on_date)
            return {"ok": True, "id": alarm["id"], "toca_em": alarm["next_fire"]}
        if name == "create_timer":
            timer = agenda.create_timer(int(args["seconds"]), args.get("label", ""), device_id=device_id)
            return {"ok": True, "id": timer["id"], "termina_em": timer["next_fire"]}
        if name == "list_alarms":
            return [{"id": a["id"], "descricao": agenda.describe_alarm(a), "proximo": a["next_fire"]}
                    for a in agenda.list_alarms(only_enabled=True)]
        if name == "delete_alarm":
            agenda.delete_alarm(int(args["id"]))
            return {"ok": True}
        if name == "add_event":
            start = datetime.fromisoformat(args["start"])
            ev = await calendario.create_event(args["title"], start, int(args.get("duration_minutes") or 60),
                                               args.get("notes", ""), args.get("remind_minutes"))
            return {"ok": True, "id": ev["id"], "agenda": ev["source"]}
        if name == "list_events":
            tz = db.tz()
            start = datetime.fromisoformat(args["from_date"][:10]).replace(tzinfo=tz)
            end = datetime.fromisoformat(args["to_date"][:10]).replace(tzinfo=tz)
            if end <= start:
                end = start + timedelta(days=1)
            return [{"id": e["id"], "titulo": e["title"], "inicio": e["start"], "dia_inteiro": e["all_day"],
                     "notas": e["notes"]} for e in await calendario.list_events(start, end)]
        if name == "delete_event":
            await calendario.delete_event(str(args["id"]))
            return {"ok": True}
        if name == "get_weather":
            return await weather.get_weather(args.get("city") or None, int(args.get("days_ahead") or 0))
        if name == "list_add":
            list_name, added = lists.add_items(args["list"], args.get("items") or [])
            return {"ok": True, "lista": list_name, "adicionados": added}
        if name == "list_show":
            if args.get("list"):
                pending = lists.items(args["list"])
                return {"erro": "lista não existe"} if pending is None else [i["text"] for i in pending]
            return {lst["name"]: [i["text"] for i in lst["items"] if not i["done"]] for lst in lists.all_lists()}
        if name == "list_remove":
            return {"ok": bool(lists.remove_item(args["list"], args["item"]))}
        if name == "list_clear":
            return {"ok": lists.clear(args["list"])}
        if name == "day_summary":
            return {"resumo": await day_briefing(greet=False)}
        if name == "play_music":
            ctx.setdefault("actions", {})["music"] = {"cmd": "play", "query": args.get("query", "")}
            return {"ok": True, "obs": "a música vai começar depois da sua resposta; responda só algo curto"}
        if name == "music_control":
            ctx.setdefault("actions", {})["music"] = {"cmd": args.get("cmd", "stop")}
            return {"ok": True}
        if name == "music_sleep":
            ctx.setdefault("actions", {})["music"] = {"cmd": "sleep", "seconds": int(args["minutes"]) * 60}
            return {"ok": True}
        if name == "home_control":
            said = await home.control(args["device"], bool(args.get("on", True)))
            return {"resultado": said or "aparelho não encontrado",
                    "aparelhos": [d["name"] for d in home.devices()]}
        if name == "remember":
            notes.add(args["text"])
            return {"ok": True}
        if name == "forget":
            return {"ok": bool(notes.forget(args["text"]))}
        if name == "announce":
            ctx.setdefault("actions", {})["announce"] = args["text"]
            return {"ok": True}
        if name == "set_volume":
            ctx.setdefault("actions", {})["volume"] = max(0, min(100, int(args["level"])))
            return {"ok": True}
        return {"erro": f"ferramenta desconhecida {name}"}
    except Exception as exc:
        log.warning("Ferramenta %s falhou: %s", name, exc)
        return {"erro": str(exc)}


def _history_for(key: str) -> list:
    conv = _conversations.get(key)
    if not conv or time.time() - conv["ts"] > CONVERSATION_TTL:
        conv = {"ts": time.time(), "messages": []}
        _conversations[key] = conv
    conv["ts"] = time.time()
    return conv["messages"]


async def ask_llm(text: str, ctx: dict) -> str:
    key = ctx.get("device_id") or ctx.get("source", "web")
    history = _history_for(key)
    messages = [{"role": "system", "content": system_prompt()}] + history + [{"role": "user", "content": text}]
    for _ in range(5):
        msg = await services.llm_chat(messages, TOOLS)
        calls = msg.get("tool_calls") or []
        if not calls:
            reply = to_speech(msg.get("content") or "")
            history.extend([{"role": "user", "content": text}, {"role": "assistant", "content": reply}])
            del history[:-MAX_TURNS * 2]
            return reply or "Não consegui pensar numa resposta."
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for call in calls:
            fn = call["function"]
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            result = await run_tool(fn["name"], args, ctx)
            log.info("ferramenta %s(%s)", fn["name"], args)
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": json.dumps(result, ensure_ascii=False, default=str)[:6000]})
    return "Desculpe, me enrolei tentando responder isso."


async def day_briefing(greet: bool = True) -> str:
    """Resumo falado: saudação, hora, clima, compromissos e afazeres."""
    now = db.now()
    partes = []
    if greet:
        saudacao = "Bom dia" if now.hour < 12 else "Boa tarde" if now.hour < 18 else "Boa noite"
        partes.append(f"{saudacao}! São {agenda.spoken_time(now.strftime('%H:%M'))}.")
    clima = await weather.describe(short=True, quiet=True)
    if clima:
        partes.append(f"Hoje em {db.get_setting('weather_city')}: {clima}")
    try:
        desc = await calendario.describe_day(now)
        partes.append("Na agenda, nenhum compromisso." if desc == "nenhum compromisso" else f"Na agenda, {desc}.")
    except Exception as exc:
        log.warning("Resumo: agenda indisponível: %s", exc)
    pendentes = [i["text"] for i in lists.items("afazeres") or []]
    if pendentes:
        mostrar = pendentes[:5]
        extra = f" e mais {len(pendentes) - 5}" if len(pendentes) > 5 else ""
        partes.append(f"Nos afazeres: {lists.join_spoken(mostrar)}{extra}.")
    return " ".join(partes)


SEARCH_RE = re.compile(r"^(?:pesquis\w*|procur\w*|busc\w*|o que e|o que sao|quem e|quem foi|qual e|quando foi|onde fica)\s+"
                       r"(?:na internet\s+|no google\s+)?(?:sobre\s+|por\s+|o que\s+|a respeito de\s+)?(.+)$")


async def search_without_llm(text: str) -> str | None:
    """Sem IA configurada: responde pesquisas com o resumo do primeiro resultado."""
    norm = intents.strip_accents(intents.clean(text))
    m = SEARCH_RE.match(norm)
    if not m or not db.get_setting("web_search"):
        return None
    query = text if norm.startswith(("o que", "quem", "qual", "quando", "onde")) else intents.clean(text)[m.start(1):]
    results = await services.web_search(query, 3)
    for r in results:
        resumo = (r.get("resumo") or "").strip()
        if resumo:
            frases = re.split(r"(?<=[.!?])\s+", resumo)
            site = re.sub(r"^https?://(www\.)?", "", r.get("link", "")).split("/")[0]
            return f"Segundo {site}: {' '.join(frases[:2])}"
    return "Não encontrei nada sobre isso."


async def _answer(text: str, device_id: str | None, source: str) -> tuple[str, dict]:
    """Resposta + ações para uma frase (sem executar as ações)."""
    ctx = {"device_id": device_id, "source": source, "actions": {}}
    result = await intents.parse(text, device_id)
    if result is not None:
        reply, actions = result.reply, result.actions
        if actions.pop("briefing", False):
            reply = await day_briefing(greet=True)
        return reply, actions
    if services.llm_configured():
        try:
            return await ask_llm(text, ctx), ctx["actions"]
        except Exception as exc:
            log.error("Erro na IA: %s", exc)
            return "Tive um problema para falar com a inteligência artificial. Confira a chave e o modelo no painel.", {}
    # sem IA: tenta as notas guardadas e depois a pesquisa
    if re.search(r"\?$|^(onde|qual|quais|quando|quem|como|que)\b", intents.strip_accents(text.lower())):
        found = notes.search(text, minimum=2)
        if found:
            return f"Você me disse que {found[0]['text']}.", {}
    reply = await search_without_llm(text)
    return reply or "Ainda não tenho uma IA configurada para responder isso. Configure uma no painel.", {}


async def run_routine(routine: dict, device_id: str | None, source: str) -> tuple[str, dict]:
    """Executa os comandos da rotina em ordem. A música (se houver) começa no fim, depois das falas."""
    from . import devices

    replies, music = [], None
    for phrase in routine["phrases"]:
        reply, actions = await _answer(phrase, device_id, source)
        cmd = actions.get("music") or {}
        if cmd.get("cmd") == "play":
            music = actions.pop("music")
        override = await devices.apply_actions(actions, device_id)
        reply = override if override is not None else reply
        if reply:
            replies.append(reply)
    spoken = " ".join(replies)
    if music:
        music["intro"] = spoken
        return "", {"music": music}
    return spoken or f"Rotina {routine['name']} pronta.", {}


# ---------------- reset de fábrica por voz ----------------
# "resetar resetar resetar" → "Realmente deseja resetar os padrões?" → "sim" (em até 60 s)
RESET_RE = re.compile(r"^(?:(?:reset\w*|rezet\w*|resset\w*|recet\w*)[\s,.!]*){3,}$")
YES_RE = re.compile(r"^(?:sim|isso|confirmo|confirma|pode|quero|claro|com certeza|positivo)\b")
_pending_reset: dict[str, float] = {}


async def _reset_flow(text: str, key: str) -> str | None:
    """Trata o reset por voz. Retorna a resposta, ou None se a frase não é sobre isso."""
    from . import factory
    norm = intents.strip_accents(intents.clean(text))
    asked = _pending_reset.pop(key, None)
    if asked and time.time() - asked < 60:
        if YES_RE.match(norm):
            await factory.factory_reset()
            return ("Pronto, voltei aos padrões de fábrica. O login do painel agora é admin com a senha alexaclone, "
                    "e você vai precisar trocar a senha no primeiro acesso.")
        return "Ok, não resetei nada."
    if RESET_RE.match(norm):
        _pending_reset[key] = time.time()
        return "Realmente deseja resetar os padrões?"
    return None


async def handle_text(text: str, device_id: str | None = None, source: str = "web") -> tuple[str, dict]:
    """Processa um pedido, executa as ações (volume, música...) e retorna (resposta falada, ações)."""
    from . import devices  # import tardio: devices também importa este módulo

    text = (text or "").strip()
    if not text:
        return "", {}
    reset_reply = await _reset_flow(text, device_id or source)
    if reset_reply is not None:
        db.add_history(source, device_id, text, reset_reply)
        return reset_reply, {}
    routine = routines.match(text)
    if routine:
        reply, actions = await run_routine(routine, device_id, source)
    else:
        reply, actions = await _answer(text, device_id, source)
    override = await devices.apply_actions(actions, device_id)
    if override is not None:
        reply = override
    db.add_history(source, device_id, text, reply or "(ok)")
    return reply, actions
