"""Comandos locais em português (rápidos e sem gastar IA).

Hora, data, alarmes, timers, cronômetro, lembretes, agenda, resumo do dia, clima,
listas (compras/afazeres), notas, casa inteligente, anúncios, música, volume e "parar".
O que não for reconhecido aqui vai para a IA (com ferramentas).
"""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import agenda, calendario, cronometro, db, home, lists, notes, weather

UNITS = {"zero": 0, "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5,
         "seis": 6, "sete": 7, "oito": 8, "nove": 9}
TEENS = {"dez": 10, "onze": 11, "doze": 12, "treze": 13, "catorze": 14, "quatorze": 14, "quinze": 15,
         "dezesseis": 16, "dezasseis": 16, "dezessete": 17, "dezoito": 18, "dezenove": 19}
TENS = {"vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50, "sessenta": 60, "setenta": 70,
        "oitenta": 80, "noventa": 90}
WEEKDAYS = {"segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6}
STOP_WORDS = {"para", "pare", "parar", "chega", "cancela", "cancelar", "silencio", "cala a boca", "esquece",
              "deixa pra la", "nada", "obrigado", "obrigada", "valeu", "nao", "nada nao"}


@dataclass
class IntentResult:
    reply: str
    actions: dict = field(default_factory=dict)


def strip_accents(text: str) -> str:
    """Remove acentos mantendo o mesmo tamanho da string (1 caractere -> 1 caractere)."""
    return "".join(unicodedata.normalize("NFD", ch)[0] for ch in text)


def clean(text: str) -> str:
    text = text.lower().replace("-", " ")
    text = re.sub(r"[^\w\s:,]", " ", text)
    text = " ".join(text.split())  # junta espaços antes (evita regex lento)
    text = re.sub(r" ?, ?", ", ", text).strip(" ,")
    return " ".join(text.split())


def words_to_digits(text: str) -> str:
    tokens = text.split()
    out, i = [], 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in TENS:
            value = TENS[tok]
            if i + 2 < len(tokens) and tokens[i + 1] == "e" and tokens[i + 2] in UNITS:
                value += UNITS[tokens[i + 2]]
                i += 2
            out.append(str(value))
        elif tok == "cem":
            out.append("100")
        elif tok in TEENS:
            out.append(str(TEENS[tok]))
        elif tok in UNITS:
            out.append(str(UNITS[tok]))
        else:
            out.append(tok)
        i += 1
    return " ".join(out)


def find_time(t: str):
    """Encontra um horário no texto já normalizado. Retorna (hora, minuto) ou None."""
    hm = None
    if re.search(r"\bmeio dia\b", t):
        hm = (12, 30 if re.search(r"\bmeio dia e meia\b", t) else 0)
    elif re.search(r"\bmeia noite\b", t):
        hm = (0, 30 if re.search(r"\bmeia noite e meia\b", t) else 0)
    else:
        patterns = [
            r"\b(\d{1,2})\s*(?::|h)\s*(\d{2})\b",
            r"\b(\d{1,2})\s*(?:horas?\s*)?e\s*(meia|\d{1,2})\b(?!\s*segundos?)",
            r"\b(\d{1,2})\s*(?:h|horas?)\b",
            r"\b(?:as|a|das|pras|pra|para as)\s+(\d{1,2})\b",
        ]
        for pat in patterns:
            m = re.search(pat, t)
            if m:
                hour = int(m.group(1))
                minute = 0
                if m.lastindex and m.lastindex >= 2:
                    minute = 30 if m.group(2) == "meia" else int(m.group(2))
                hm = (hour, minute)
                break
    if not hm:
        return None
    hour, minute = hm
    if re.search(r"\bda (tarde|noite)\b", t):
        if hour == 12 and "noite" in t:
            hour = 0
        elif hour < 12:
            hour += 12
    elif re.search(r"\bda (manha|madrugada)\b", t) and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    return hour, minute


def find_duration(t: str) -> int:
    seconds = 0
    for num, unit in re.findall(r"\b(\d+)\s*(horas?|minutos?|segundos?)\b", t):
        n = int(num)
        seconds += n * (3600 if unit.startswith("hora") else 60 if unit.startswith("minuto") else 1)
    if re.search(r"\bhoras? e meia\b", t):
        seconds += 1800
    if re.search(r"\bmeia hora\b", t):
        seconds += 1800
    if re.search(r"\bmeio minuto\b", t):
        seconds += 30
    return seconds


def find_days(t: str):
    """Retorna (dias_recorrentes, data_unica)."""
    if re.search(r"\b(todos os dias|todo dia|diariamente|toda manha|toda noite)\b", t):
        return list(range(7)), None
    if re.search(r"\b(dias? de semana|dias? uteis|de segunda a sexta)\b", t):
        return [0, 1, 2, 3, 4], None
    if re.search(r"\b(fins? de semana|final de semana)\b", t):
        return [5, 6], None
    found = [WEEKDAYS[w] for w in re.findall(r"\b(segunda|terca|quarta|quinta|sexta|sabado|domingo)s?\b", t)]
    if found and re.search(r"\b(toda|todo|todas|todos)\b", t):
        return sorted(set(found)), None
    if found:
        today = db.now().date()
        delta = (found[0] - today.weekday()) % 7
        return [], today + timedelta(days=delta)
    return [], None


def extract_label(base: str, original: str) -> str:
    """Extrai 'tirar o bolo' de 'me lembra de tirar o bolo em 10 minutos'."""
    m = re.search(
        r"\b(?:lembr\w*|avis\w*)\s+(?:me\s+)?(?:de|para|pra|que)\s+(.+?)"
        r"(?=\s+(?:em|daqui|as|amanha|hoje|todo|toda|todos|todas|na|no|ao|a)\b|$)",
        base,
    )
    if not m:
        return ""
    return original[m.start(1):m.end(1)].strip()


def _say_time(moment: datetime) -> str:
    return agenda.spoken_time(moment.strftime("%H:%M"))


@dataclass
class Text:
    """O mesmo pedido em três formas, com o mesmo tamanho nas duas primeiras."""
    original: str   # minúsculo, com acentos (para extrair nomes e itens)
    base: str       # sem acentos
    t: str          # sem acentos e com números em dígitos


def _slice(tx: Text, m: re.Match, group: int) -> str:
    return tx.original[m.start(group):m.end(group)].strip()


async def _agenda_phrase(prefix: str, day: datetime) -> str:
    try:
        desc = await calendario.describe_day(day)
    except Exception as exc:
        return f"Não consegui ler a agenda: {exc}"
    if desc == "nenhum compromisso":
        return f"{prefix} você não tem nenhum compromisso."
    return f"{prefix} você tem {desc}."


# ---------------------------------------------------------------- música

MUSIC_WORDS = r"(musicas?|som|radio|playlist|album|banda|cancao|cancoes|funk|rap|rock|samba|pagode|sertanejo|trap|mpb)"


def music_intent(tx: Text) -> IntentResult | None:
    b = tx.base
    # timer de sono: "desliga a música em 30 minutos", "para de tocar daqui a 20 minutos"
    if re.match(rf"^(para|pare|parar|desliga|desligue|encerra)\s+(a |o |de )?({MUSIC_WORDS}|tocar)\b", b):
        seconds = find_duration(tx.t)
        if seconds:
            return IntentResult(f"Ok, desligo a música em {cronometro.spoken(seconds)}.",
                                {"music": {"cmd": "sleep", "seconds": seconds}})
    if re.match(rf"^(para|pare|parar|desliga|desligue|chega de|encerra)\s+(a |o |de )?{MUSIC_WORDS}\b", b):
        return IntentResult("", {"music": {"cmd": "stop"}})
    if re.match(r"^(pausa|pause|pausar)\b", b):
        return IntentResult("", {"music": {"cmd": "pause"}})
    if re.match(r"^(continua|continue|despausa|volta a tocar|retoma|retome|play)\b", b):
        return IntentResult("", {"music": {"cmd": "resume"}})
    if re.match(r"^(proxima|pula|pule|pular|passa|passe)\b", b):
        return IntentResult("", {"music": {"cmd": "next"}})
    if re.search(r"\b(que musica e essa|qual (e )?essa musica|o que (esta|ta) tocando)\b", b):
        return IntentResult("", {"music": {"cmd": "now"}})
    m = re.match(r"^(toca|toque|tocar|play|coloca|coloque|bota|bote|poe|ponha)\s*(.*)$", b)
    if m:
        verb, rest = m.group(1), m.group(2)
        if verb not in ("toca", "toque", "tocar", "play") and not re.search(rf"\b{MUSIC_WORDS}\b", rest):
            return None
        query = _slice(tx, m, 2)
        actions = {"music": {"cmd": "play", "query": query}}
        sleep = re.search(r"\s+(?:por|durante)\s+(.+?(?:minutos?|horas?|meia hora))$", query)
        if sleep and find_duration(words_to_digits(strip_accents(sleep.group(1)))):
            actions["music"]["query"] = query[:sleep.start()].strip()
            actions["music"]["sleep"] = find_duration(words_to_digits(strip_accents(sleep.group(1))))
        return IntentResult("", actions)
    return None


# ---------------------------------------------------------------- cronômetro

def stopwatch_intent(tx: Text) -> IntentResult | None:
    t = tx.t
    if not re.search(r"\bcronometro\b", t):
        if re.search(r"\bquanto tempo (passou|deu|ja foi|esta)\b", t) and cronometro.running():
            return IntentResult(f"O cronômetro está em {cronometro.spoken(cronometro.elapsed())}.")
        return None
    if find_duration(t):
        return None  # "cronômetro de 5 minutos" é timer
    if re.search(r"\b(zera|zere|zerar|reinicia|reinicie|reseta|resete)\b", t):
        cronometro.reset()
        return IntentResult("Cronômetro zerado.")
    if re.search(r"\b(para|pare|parar|pausa|pause|finaliza|termina|desliga|encerra|stop)\b", t):
        if not cronometro.running():
            return IntentResult("O cronômetro não está rodando.")
        return IntentResult(f"Cronômetro parado em {cronometro.spoken(cronometro.stop())}.")
    if re.search(r"\b(quanto|tempo|marca|mostra)\b", t) and not re.search(r"\b(inicia|comeca|liga)\w*", t):
        if cronometro.elapsed() == 0:
            return IntentResult("O cronômetro está zerado.")
        estado = "está em" if cronometro.running() else "parou em"
        return IntentResult(f"O cronômetro {estado} {cronometro.spoken(cronometro.elapsed())}.")
    if cronometro.start():
        return IntentResult("Cronômetro iniciado." if cronometro.elapsed() < 1 else "Cronômetro continuando.")
    return IntentResult(f"O cronômetro já está rodando: {cronometro.spoken(cronometro.elapsed())}.")


# ---------------------------------------------------------------- clima

WEATHER_RE = (r"\b(previsao|clima|temperatura|vai chover|chove|chover|chovendo|faz frio|faz calor|"
              r"quantos graus|como (esta|vai estar|ta|fica|vai ficar) o tempo|tempo (hoje|amanha|agora|em|na|no|la))\b")


async def weather_intent(tx: Text) -> IntentResult | None:
    t, b = tx.t, tx.base
    if not re.search(WEATHER_RE, t):
        return None
    offset = 0
    if re.search(r"\bdepois de amanha\b", t):
        offset = 2
    elif re.search(r"\bamanha\b", t):
        offset = 1
    elif re.search(r"\b(fim|final) de semana\b", t):
        offset = weather.weekday_offset(5)
    else:
        day = re.search(r"\b(segunda|terca|quarta|quinta|sexta|sabado|domingo)\b", t)
        if day:
            offset = weather.weekday_offset(WEEKDAYS[day.group(1)])
    city = None
    stop = (r"(?=\s+(?:hoje|amanha|depois|agora|neste|nesse|nessa|esta|essa|este|no fim|no final|na segunda|"
            r"na terca|na quarta|na quinta|na sexta|no sabado|no domingo|semana|para|pra)\b|$)")
    for prep in ("em", "para|pra"):
        m = re.search(rf"\b(?:{prep})\s+(?!o |a |os |as |hoje|amanha|semana)([a-z][a-z ]*?){stop}", b)
        if m and _slice(tx, m, 1) not in ("casa", "aqui"):
            city = _slice(tx, m, 1)
            break
    return IntentResult(await weather.describe(city, min(offset, 6)))


# ---------------------------------------------------------------- listas

ADD_VERBS = r"(?:adiciona|adicione|adicionar|coloca|coloque|colocar|poe|ponha|bota|bote|inclui|inclua|anota|anote|acrescenta|acrescente|salva|salve)"


def lists_intent(tx: Text) -> IntentResult | None:
    b = tx.base

    m = re.search(r"\b(?:cria|crie|criar|faz|faca|fazer|nova)\s+(?:uma\s+)?(?:nova\s+)?lista\s+(?:chamada\s+|de\s+|do\s+|da\s+|para\s+)?(.+)$", b)
    if m:
        lst = lists.create_list(_slice(tx, m, 1))
        return IntentResult(f"Criei a lista {lst['name']}.")

    m = re.match(rf"^{ADD_VERBS}\s+(.+?)\s+(?:na|a|para a|pra|pra a|em)\s+(?:minha\s+)?lista(?:\s+(?:de|do|da|dos|das))?\s+(.+)$", b)
    if not m:
        m = re.match(rf"^{ADD_VERBS}\s+(.+?)\s+(?:nas|na|em)\s+(compras|afazeres|tarefas)$", b)
    if m:
        name, added = lists.add_items(_slice(tx, m, 2), lists.split_items(_slice(tx, m, 1)))
        if not added:
            return IntentResult(f"Isso já está na lista de {name}.")
        return IntentResult(f"Adicionei {lists.join_spoken(added)} na lista de {name}.")

    m = re.match(r"^(?:preciso|tenho que|temos que|falta|faltou|acabou o|acabou a|acabou)\s+(?:comprar\s+)?(.+)$", b)
    if m and (b.startswith(("falta", "acabou")) or " comprar " in f" {b} "):
        name, added = lists.add_items("compras", lists.split_items(_slice(tx, m, 1)))
        return IntentResult(f"Anotei {lists.join_spoken(added)} na lista de compras." if added else "Já estava na lista de compras.")

    m = re.match(r"^(?:anota|anote|anotar|lembrete)\s*(?:ai|aí)?\s*(?:que\s+)?(?:eu\s+)?(?:preciso\s+|tenho que\s+)?(.+)$", b)
    if m and "lista" not in b:
        name, added = lists.add_items("afazeres", [_slice(tx, m, 1)])
        return IntentResult("Anotei nos afazeres." if added else "Isso já está nos afazeres.")

    m = re.match(r"^(?:tira|tire|tirar|remove|remova|apaga|apague|risca|risque|exclui|exclua)\s+(?:o |a |os |as )?(.+?)\s+da\s+(?:minha\s+)?lista(?:\s+(?:de|do|da|dos|das))?\s+(.+)$", b)
    if m:
        item = lists.remove_item(_slice(tx, m, 2), _slice(tx, m, 1))
        return IntentResult(f"Tirei {item['text']} da lista." if item else "Não achei esse item na lista.")

    m = re.match(r"^(?:ja\s+)?(?:comprei|peguei)\s+(?:o |a |os |as )?(.+)$", b)
    if m:
        removed = [i["text"] for i in (lists.remove_item("compras", x) for x in lists.split_items(_slice(tx, m, 1))) if i]
        return IntentResult(f"Tirei {lists.join_spoken(removed)} da lista de compras." if removed else "Não achei isso na lista de compras.")

    m = re.match(r"^(?:ja\s+)?(?:fiz|terminei|conclui|acabei)\s+(?:de\s+)?(?:o |a )?(.+)$", b)
    if not m:
        m = re.match(r"^(?:marca|marque)\s+(.+?)\s+como\s+(?:feit[oa]|concluid[oa]|pront[oa])", b)
    if m:
        for lst in lists.all_lists():
            item = lists.find_item(lst["name"], _slice(tx, m, 1))
            if item:
                lists.set_done(item["id"], True)
                return IntentResult(f"Marquei {item['text']} como feito.")
        return None

    m = re.search(r"\b(?:limpa|limpe|limpar|esvazia|esvazie|zera|zere|apaga|apague)\s+(?:a\s+)?(?:minha\s+)?lista(?:\s+(?:de|do|da|dos|das))?\s+(.+)$", b)
    if m:
        ok = lists.clear(_slice(tx, m, 1))
        return IntentResult(f"Limpei a lista de {lists.canonical(_slice(tx, m, 1))}." if ok else "Não achei essa lista.")

    if re.search(r"\b(o que (eu )?(preciso|tenho que) comprar|lista de compras|o que falta comprar)\b", b):
        return IntentResult(lists.describe("compras"))
    if re.search(r"\b(quais (sao )?(as |os )?(minhas |meus )?(tarefas|afazeres)|lista de (afazeres|tarefas)|o que (eu )?tenho (que|pra) fazer)\b", b):
        return IntentResult(lists.describe("afazeres"))
    m = re.search(r"\b(?:o que tem|quais|le|leia|ler|mostra|fala|diz|qual e|como esta)\b.*\blista(?:\s+(?:de|do|da|dos|das))?\s+(.+)$", b)
    if m:
        return IntentResult(lists.describe(_slice(tx, m, 1)))
    if re.search(r"\b(quais|que) listas\b", b):
        names = [lst["name"] for lst in lists.all_lists()]
        return IntentResult(f"Você tem as listas: {lists.join_spoken(names)}.")
    return None


# ---------------------------------------------------------------- alarmes e timers

def alarms_intent(tx: Text, device_id: str | None) -> IntentResult | None:
    t, base, original = tx.t, tx.base, tx.original
    now = db.now()
    is_alarm_word = re.search(r"\b(alarmes?|despert\w*|acord\w*|timers?|temporizador\w*|cronometro)\b", t)

    if is_alarm_word and re.search(r"\b(cancel\w*|apag\w*|desativ\w*|remov\w*|desliga\w*|tira\w*|exclu\w*)\b", t):
        alarms = agenda.list_alarms(only_enabled=True)
        if not alarms:
            return IntentResult("Você não tem alarmes ativos.")
        hm = find_time(t)
        if hm:
            alvo = f"{hm[0]:02d}:{hm[1]:02d}"
            matching = [a for a in alarms if a["time"] == alvo]
            for a in matching:
                agenda.update_alarm(a["id"], {"enabled": False})
            if matching:
                return IntentResult(f"Pronto, desativei o alarme das {agenda.spoken_time(alvo)}.")
            return IntentResult(f"Não achei alarme para as {agenda.spoken_time(alvo)}.")
        if re.search(r"\b(todos|tudo|alarmes|timers)\b", t) or len(alarms) == 1:
            agenda.disable_all_alarms()
            return IntentResult("Pronto, desativei todos os alarmes." if len(alarms) > 1 else "Pronto, alarme desativado.")
        return IntentResult(f"Você tem {len(alarms)} alarmes. Diga qual horário quer cancelar ou diga cancelar todos.")

    if is_alarm_word and re.search(r"\b(quais|quantos|lista\w*|tenho|tem|meus|ativos)\b", t) and not find_time(t):
        alarms = agenda.list_alarms(only_enabled=True)
        if not alarms:
            return IntentResult("Você não tem nenhum alarme ativo.")
        desc = [agenda.describe_alarm(a) for a in alarms]
        if len(desc) == 1:
            return IntentResult(f"Você tem um {desc[0]}.")
        return IntentResult(f"Você tem {len(desc)} alarmes: " + "; ".join(desc) + ".")

    label = extract_label(base, original)
    wants_reminder = re.search(r"\b(lembr\w*|avis\w*|cham\w*)\b", t)

    duration = find_duration(t)
    if duration and (re.search(r"\b(timer|temporizador|cronometro|daqui|dentro de)\b", t)
                     or ((is_alarm_word or wants_reminder) and re.search(r"\bem \d+|\bem meia\b", t))):
        timer = agenda.create_timer(duration, label=label, device_id=device_id)
        extra = f" para {label}" if label else ""
        return IntentResult(f"Timer de {cronometro.spoken(duration)}{extra} iniciado.", {"alarm_id": timer["id"]})

    if is_alarm_word or wants_reminder:
        hm = find_time(t)
        if hm:
            days, on_date = find_days(t)
            tomorrow = bool(re.search(r"\bamanha\b", t))
            alarm = agenda.create_alarm(f"{hm[0]:02d}:{hm[1]:02d}", days, label=label,
                                        device_id=device_id, tomorrow=tomorrow, on_date=on_date)
            fire = datetime.fromisoformat(alarm["next_fire"])
            if days:
                return IntentResult(f"Combinado, {agenda.describe_alarm(alarm)}.")
            if fire.date() == now.date():
                dia = "hoje"
            elif fire.date() == (now + timedelta(days=1)).date():
                dia = "amanhã"
            else:
                dia = agenda.DIAS[fire.weekday()]
            tipo = "lembrete" if wants_reminder and not is_alarm_word else "alarme"
            extra = f" para {label}" if label else ""
            return IntentResult(f"Ok, {tipo}{extra} {dia} às {agenda.spoken_time(alarm['time'])}.")
    return None


# ---------------------------------------------------------------- notas

def notes_intent(tx: Text) -> IntentResult | None:
    b = tx.base
    m = re.match(r"^(?:lembra|lembre|lembrar|guarda|guarde|grava|grave|memoriza|memorize|anota|anote|salva|salve)"
                 r"\s+(?:(?:se|de|ai|isso)\s+)?que\s+(?!(?:eu\s+)?(?:preciso|tenho que|tenho de)\b)(.+)$", b)
    if m:
        notes.add(_slice(tx, m, 1))
        return IntentResult("Ok, vou lembrar disso.")
    m = re.match(r"^(?:esquece|esqueca|apaga|apague)\s+(?:a nota\s+|que\s+|sobre\s+|o que eu disse sobre\s+)(.+)$", b)
    if m:
        note = notes.forget(_slice(tx, m, 1))
        return IntentResult("Pronto, esqueci." if note else "Não achei nenhuma nota sobre isso.")
    if re.search(r"\b(quais (sao )?(as )?(minhas )?notas|o que eu (te )?pedi (pra|para) (voce )?lembrar|o que voce lembra)\b", b):
        m = re.search(r"\b(?:sobre|de|do|da)\s+(.+)$", b)
        found = notes.search(_slice(tx, m, 1)) if m else notes.all_notes()
        if not found:
            return IntentResult("Não tenho nada anotado sobre isso." if m else "Você ainda não me pediu para lembrar de nada.")
        textos = [n["text"] for n in found[:5]]
        return IntentResult("Você me disse que " + "; e que ".join(textos) + ".")
    return None


# ---------------------------------------------------------------- casa inteligente

async def home_intent(tx: Text) -> IntentResult | None:
    if not home.devices():
        return None
    m = re.match(r"^(liga|ligue|ligar|acende|acenda|acender|abre|abra|abrir|desliga|desligue|desligar|apaga|apague|"
                 r"apagar|fecha|feche|fechar)\s+(?:o |a |os |as |todas as |todos os )?(.+)$", tx.base)
    if not m:
        return None
    target = _slice(tx, m, 2)
    if not home.find(target):
        return None
    on = m.group(1).startswith(("lig", "acend", "abr"))
    return IntentResult(await home.control(target, on))


# ---------------------------------------------------------------- anúncio

def announce_intent(tx: Text) -> IntentResult | None:
    m = re.match(r"^(?:avisa|avise|anuncia|anuncie|fala|fale|diz|diga)\s+(?:pra |para )?(?:todo mundo|todos|"
                 r"a casa toda|na casa toda|em todos os aparelhos|em todos|em casa)\s+(?:que\s+)?(.+)$", tx.base)
    if not m:
        m = re.match(r"^(?:anuncia|anuncie|faz um anuncio|faca um anuncio)\s+(?:que\s+|:\s*)?(.+)$", tx.base)
    if m:
        text = _slice(tx, m, 1)
        return IntentResult("Anunciado.", {"announce": text[:1].upper() + text[1:]})
    return None


# ---------------------------------------------------------------- principal

async def parse(text: str, device_id: str | None = None) -> IntentResult | None:
    original = clean(text)
    base = strip_accents(original)
    tx = Text(original, base, words_to_digits(base))
    t = tx.t
    if not t:
        return None
    now = db.now()

    if t in STOP_WORDS or base in STOP_WORDS:
        return IntentResult("", {"stop": True})

    result = music_intent(tx)
    if result:
        return result

    if re.search(r"\b(que horas?|horas? sao|hora certa|hora e agora|horas agora)\b", t):
        return IntentResult(f"São {_say_time(now)}.")
    if re.search(r"\b(que dia e hoje|qual (e )?a data|data de hoje|dia de hoje|que dia da semana)\b", t):
        dia = agenda.DIAS[now.weekday()]
        meses = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
                 "setembro", "outubro", "novembro", "dezembro"]
        return IntentResult(f"Hoje é {dia}, {now.day} de {meses[now.month - 1]} de {now.year}.")

    result = stopwatch_intent(tx)
    if result:
        return result

    if re.search(r"\bvolume\b", t):
        m = re.search(r"\b(\d{1,3})\b", t)
        if m:
            level = max(0, min(100, int(m.group(1))))
            return IntentResult(f"Volume em {level}.", {"volume": level})
        if re.search(r"\b(aumenta|aumente|sobe|suba|mais alto|aumentar)\b", t):
            return IntentResult("Aumentei o volume.", {"volume_delta": 15})
        if re.search(r"\b(abaixa|abaixe|diminui|diminua|baixa|mais baixo|diminuir|abaixar)\b", t):
            return IntentResult("Abaixei o volume.", {"volume_delta": -15})

    result = await weather_intent(tx)
    if result:
        return result

    result = notes_intent(tx)
    if result:
        return result

    result = alarms_intent(tx, device_id)
    if result:
        return result

    result = await home_intent(tx)
    if result:
        return result

    result = lists_intent(tx)
    if result:
        return result

    result = announce_intent(tx)
    if result:
        return result

    # resumo do dia
    if re.search(r"^(bom dia|boa tarde|boa noite)$|\b(como (esta|vai ser|e|ta) (o )?meu dia|resumo do dia|"
                 r"o que tenho (pra|para) hoje|minhas tarefas de hoje)\b", t):
        return IntentResult("", {"briefing": True})

    # agenda (criar compromisso fica com a IA, que entende melhor datas e títulos)
    creating = re.search(r"\b(marc\w*|adicion\w*|anot\w*|cri\w*|coloc\w*|agende|agendar|agenda (um|uma))\b", t)
    if not creating and re.search(r"\b(agenda|compromissos?|o que (eu )?tenho|tenho algo|reunioes?)\b", t):
        if re.search(r"\bamanha\b", t):
            return IntentResult(await _agenda_phrase("Amanhã", now + timedelta(days=1)))
        if re.search(r"\b(hoje|agenda|compromissos?)\b", t):
            return IntentResult(await _agenda_phrase("Hoje", now))

    return None
