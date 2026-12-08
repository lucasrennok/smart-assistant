"""Casa inteligente: Tasmota, URL HTTP (ex.: portão), Home Assistant e MQTT.

Cada aparelho cadastrado no painel tem: nome, tipo e dois campos (ligar/abrir e desligar/fechar):

    tasmota        ligar = IP da tomada/lâmpada (ex.: 192.168.0.50)        desligar = (vazio)
    http           ligar = URL para ligar/abrir (prefixo "POST " opcional)  desligar = URL para desligar/fechar
    homeassistant  ligar = entity_id (ex.: light.quarto)                    desligar = (vazio)
    mqtt           ligar = topico=payload  (ex.: casa/luz/set=ON)           desligar = topico=payload
"""
import asyncio
import re
import unicodedata

import httpx

from . import db

TYPES = ("tasmota", "http", "homeassistant", "mqtt")


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFD", (text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", " ", text).strip()


def _singular(word: str) -> str:
    for suffix, repl in (("oes", "ao"), ("aes", "ao"), ("es", ""), ("s", "")):
        if len(word) > 3 and word.endswith(suffix):
            return word[: -len(suffix)] + repl
    return word


def _words(text: str) -> list[str]:
    skip = {"o", "a", "os", "as", "do", "da", "dos", "das", "de", "no", "na", "todas", "todos", "tudo"}
    return [_singular(w) for w in _norm(text).split() if w not in skip]


def devices() -> list[dict]:
    items = db.get_setting("home_devices") or []
    return [d for d in items if d.get("name") and d.get("type") in TYPES]


def find(query: str) -> list[dict]:
    """Aparelhos cujo nome contém todas as palavras pedidas ('luz quarto', 'luzes' → todas as luzes)."""
    words = _words(query)
    if not words:
        return []
    if _norm(query) in ("tudo", "todos", "todas", "todos os aparelhos", "a casa toda"):
        return devices()
    found = []
    for dev in devices():
        name = [_singular(w) for w in _norm(dev["name"]).split()]
        if all(any(w == n or n.startswith(w) for n in name) for w in words):
            found.append(dev)
    return found


async def _http(url: str):
    method = "GET"
    if url.upper().startswith(("POST ", "PUT ", "GET ")):
        method, url = url.split(" ", 1)
    async with httpx.AsyncClient(timeout=8) as client:
        resp = await client.request(method.upper(), url.strip())
    if resp.status_code >= 400:
        raise RuntimeError(f"respondeu {resp.status_code}")


async def _homeassistant(entity: str, on: bool):
    s = db.get_settings()
    if not s["ha_url"] or not s["ha_token"]:
        raise RuntimeError("Home Assistant não configurado")
    domain = entity.split(".")[0]
    service = "turn_on" if on else "turn_off"
    if domain == "cover":
        service = "open_cover" if on else "close_cover"
    elif domain == "lock":
        service = "unlock" if on else "lock"
    url = f"{s['ha_url'].rstrip('/')}/api/services/{domain}/{service}"
    async with httpx.AsyncClient(timeout=8) as client:
        resp = await client.post(url, json={"entity_id": entity}, headers={"Authorization": f"Bearer {s['ha_token']}"})
    if resp.status_code >= 400:
        raise RuntimeError(f"Home Assistant respondeu {resp.status_code}")


def _mqtt_publish(spec: str):
    import paho.mqtt.publish as publish
    s = db.get_settings()
    if not s["mqtt_host"]:
        raise RuntimeError("MQTT não configurado")
    topic, _, payload = spec.partition("=")
    auth = {"username": s["mqtt_user"], "password": s["mqtt_password"]} if s["mqtt_user"] else None
    publish.single(topic.strip(), payload.strip(), hostname=s["mqtt_host"], port=int(s["mqtt_port"] or 1883), auth=auth)


async def set_power(dev: dict, on: bool):
    kind = dev["type"]
    if kind == "tasmota":
        ip = dev["on"].strip().removeprefix("http://").rstrip("/")
        await _http(f"http://{ip}/cm?cmnd=Power%20{'On' if on else 'Off'}")
    elif kind == "http":
        url = dev["on"] if on else dev.get("off", "")
        if not url:
            raise RuntimeError("sem URL para essa ação")
        await _http(url)
    elif kind == "homeassistant":
        await _homeassistant(dev["on"].strip(), on)
    elif kind == "mqtt":
        spec = dev["on"] if on else dev.get("off", "")
        if not spec:
            raise RuntimeError("sem tópico para essa ação")
        await asyncio.to_thread(_mqtt_publish, spec)


def _verb(dev: dict, on: bool, past=True) -> str:
    gate = re.search(r"\b(portao|porta|cortina|persiana|janela)\b", _norm(dev["name"]))
    if gate:
        return ("abri" if on else "fechei") if past else ("abrir" if on else "fechar")
    return ("liguei" if on else "desliguei") if past else ("ligar" if on else "desligar")


async def control(query: str, on: bool) -> str:
    """Executa e devolve a frase falada."""
    targets = find(query)
    if not targets:
        return ""
    ok, fail = [], []
    results = await asyncio.gather(*(set_power(d, on) for d in targets), return_exceptions=True)
    for dev, res in zip(targets, results):
        (fail if isinstance(res, Exception) else ok).append(dev)
    if ok and not fail:
        if len(ok) == 1:
            return f"Pronto, {_verb(ok[0], on)} {ok[0]['name'].lower()}."
        return f"Pronto, {_verb(ok[0], on)} {len(ok)} aparelhos."
    if fail and not ok:
        if len(fail) > 1:
            return f"Não consegui {_verb(fail[0], on, past=False)} {len(fail)} aparelhos. Confira se estão ligados na rede."
        return f"Não consegui {_verb(fail[0], on, past=False)} {fail[0]['name'].lower()}. Confira se ele está ligado na rede."
    return f"Consegui {len(ok)}, mas {len(fail)} não respondeu."
