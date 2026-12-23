"""Backup e restauração dos ajustes e dos dados do Jorge.

O que vai no arquivo: ajustes, ajustes de cada aparelho, alarmes, agenda local, listas e notas.
O que NÃO vai: histórico de conversas, login do painel e tokens do .env (os ESP32 continuam conectados).

Segredos (chaves de API, tokens do Telegram/Home Assistant, senha do MQTT...):
- sem senha, o backup sai sem eles;
- com senha, vão cifrados com AES-256-GCM (chave da senha por PBKDF2-SHA256, 600 mil rodadas), e o
  arquivo INTEIRO fica autenticado: senha errada ou qualquer alteração no arquivo e nada é restaurado.

A restauração confere cada campo (nome, tipo e tamanho) ANTES de gravar e troca tudo de uma vez
(uma transação só): ou volta tudo, ou nada muda.

Antes de um reset de fábrica o servidor guarda um backup local em data/backups/ (com os segredos,
como já estão no banco do próprio PC), que dá para restaurar pelo painel.
"""
import base64
import json
import os
import re
from datetime import datetime

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from . import agenda, db
from .env import DATA_DIR

FORMAT = "jorge-backup"
VERSION = 1
ITERATIONS = 600_000
BACKUP_DIR = DATA_DIR / "backups"
KEEP_LOCAL = 5
MIN_PASSWORD = 8
MAX_ITEMS = 5000
LOCAL_NAME = re.compile(r"^[a-z0-9\-]{1,40}-\d{8}-\d{6}\.json$")
DEVICE_ID = re.compile(r"^[\w.\-]{1,64}$")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class BackupError(ValueError):
    """Arquivo inválido, senha errada ou arquivo alterado."""


# ======================= exportar =======================

def _plain_data() -> dict:
    settings = db.get_settings()
    lists = []
    for row in db.query("SELECT id, name FROM lists ORDER BY id"):
        items = db.query("SELECT text, done, created_at FROM list_items WHERE list_id = ? ORDER BY id", (row["id"],))
        lists.append({"name": row["name"], "items": [{**i, "done": bool(i["done"])} for i in items]})
    devices = {}
    for row in db.query("SELECT id, settings FROM devices ORDER BY id"):
        devices[row["id"]] = json.loads(row["settings"])
    alarms = [{"label": a["label"], "time": a["time"], "days": json.loads(a["days"]), "enabled": bool(a["enabled"]),
               "next_fire": a["next_fire"], "device_id": a["device_id"]}
              for a in db.query("SELECT * FROM alarms WHERE kind = 'alarm' ORDER BY id")]
    events = [{"title": e["title"], "start": e["start"], "notes": e["notes"], "remind_minutes": e["remind_minutes"]}
              for e in db.query("SELECT * FROM events ORDER BY start")]
    notes = db.query("SELECT text, created_at FROM notes ORDER BY id")
    return {
        "settings": {k: v for k, v in settings.items() if k not in db.SECRET_KEYS},
        "devices": devices, "alarms": alarms, "events": events, "lists": lists, "notes": notes,
    }


def _secrets() -> dict:
    settings = db.get_settings()
    return {k: settings[k] for k in sorted(db.SECRET_KEYS) if settings.get(k)}


def _canonical(doc: dict) -> bytes:
    body = {k: v for k, v in doc.items() if k not in ("secrets", "secrets_local")}
    return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def _key(password: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITERATIONS)
    return kdf.derive(password.encode())


def export_backup(password: str | None = None) -> dict:
    doc = {"format": FORMAT, "version": VERSION, "created": db.now().isoformat(timespec="seconds"),
           **_plain_data(), "secrets": None}
    if password:
        if len(password) < MIN_PASSWORD:
            raise BackupError(f"A senha do backup precisa ter pelo menos {MIN_PASSWORD} caracteres")
        salt, nonce = os.urandom(16), os.urandom(12)
        # AAD = o resto do arquivo: mexer em qualquer campo invalida a restauração
        data = AESGCM(_key(password, salt)).encrypt(nonce, json.dumps(_secrets()).encode(), _canonical(doc))
        b64 = lambda raw: base64.b64encode(raw).decode()  # noqa: E731
        doc["secrets"] = {"kdf": "pbkdf2-sha256", "iterations": ITERATIONS, "cipher": "aes-256-gcm",
                          "salt": b64(salt), "nonce": b64(nonce), "data": b64(data)}
    return doc


# ======================= validar =======================

def _text(value, limit: int, field: str, allow_none=False) -> str | None:
    if value is None and allow_none:
        return None
    if not isinstance(value, str) or len(value) > limit:
        raise BackupError(f"Campo inválido: {field}")
    return value


def _int(value, lo: int, hi: int, field: str, allow_none=False) -> int | None:
    if value is None and allow_none:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        raise BackupError(f"Campo inválido: {field}")
    return value


def _iso(value, field: str, allow_none=False) -> str | None:
    if value is None and allow_none:
        return None
    _text(value, 40, field)
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise BackupError(f"Data inválida: {field}") from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=db.tz())
    return moment.isoformat()


def _list(value, field: str) -> list:
    if not isinstance(value, list) or len(value) > MAX_ITEMS:
        raise BackupError(f"Campo inválido: {field}")
    return value


def _same_type(default, value) -> bool:
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        return isinstance(value, int) and not isinstance(value, bool)
    if isinstance(default, str):
        return isinstance(value, str) and len(value) <= 20_000
    if isinstance(default, list):
        return isinstance(value, list) and len(json.dumps(value)) <= 200_000
    return False


def _clean_settings(raw) -> dict:
    if not isinstance(raw, dict):
        raise BackupError("Campo inválido: settings")
    out = {}
    for key, value in raw.items():
        if key in db.SECRET_KEYS or key not in db.DEFAULT_SETTINGS:
            continue  # chave desconhecida (versão futura) ou segredo fora da parte cifrada: ignora
        if not _same_type(db.DEFAULT_SETTINGS[key], value):
            raise BackupError(f"Ajuste inválido: {key}")
        out[key] = value
    return out


def _clean_devices(raw) -> dict:
    if not isinstance(raw, dict) or len(raw) > 100:
        raise BackupError("Campo inválido: devices")
    out = {}
    for dev_id, cfg in raw.items():
        if not DEVICE_ID.match(dev_id) or not isinstance(cfg, dict):
            raise BackupError("Aparelho inválido no backup")
        clean = {}
        if "name" in cfg:
            clean["name"] = _text(cfg["name"], 60, "devices.name")
        if cfg.get("mode") is not None:
            if cfg["mode"] not in ("button", "wake"):
                raise BackupError("Campo inválido: devices.mode")
            clean["mode"] = cfg["mode"]
        if cfg.get("volume") is not None:
            clean["volume"] = _int(cfg["volume"], 0, 100, "devices.volume")
        if "led" in cfg:
            if not isinstance(cfg["led"], bool):
                raise BackupError("Campo inválido: devices.led")
            clean["led"] = cfg["led"]
        if "mic_gain" in cfg:
            clean["mic_gain"] = _int(cfg["mic_gain"], 1, 64, "devices.mic_gain")
        out[dev_id] = clean
    return out


def _clean_alarms(raw) -> list:
    out = []
    for a in _list(raw, "alarms"):
        if not isinstance(a, dict):
            raise BackupError("Alarme inválido")
        time_str = _text(a.get("time"), 5, "alarms.time")
        if not HHMM.match(time_str):
            raise BackupError("Horário de alarme inválido")
        days = _list(a.get("days", []), "alarms.days")
        if len(days) > 7 or any(not isinstance(d, int) or isinstance(d, bool) or not 0 <= d <= 6 for d in days):
            raise BackupError("Dias de alarme inválidos")
        device = _text(a.get("device_id"), 64, "alarms.device_id", allow_none=True)
        if device is not None and not DEVICE_ID.match(device):
            raise BackupError("Campo inválido: alarms.device_id")
        out.append({"label": _text(a.get("label", ""), 200, "alarms.label"), "time": time_str,
                    "days": sorted(set(days)), "enabled": bool(a.get("enabled", True)),
                    "next_fire": _iso(a.get("next_fire"), "alarms.next_fire", allow_none=True), "device_id": device})
    return out


def _clean_events(raw) -> list:
    out = []
    for e in _list(raw, "events"):
        if not isinstance(e, dict):
            raise BackupError("Compromisso inválido")
        out.append({"title": _text(e.get("title"), 300, "events.title"), "start": _iso(e.get("start"), "events.start"),
                    "notes": _text(e.get("notes", ""), 5000, "events.notes"),
                    "remind_minutes": _int(e.get("remind_minutes"), 0, 60 * 24 * 30, "events.remind_minutes",
                                           allow_none=True)})
    return out


def _clean_lists(raw) -> list:
    out, names = [], set()
    for lst in _list(raw, "lists"):
        if not isinstance(lst, dict):
            raise BackupError("Lista inválida")
        name = _text(lst.get("name"), 100, "lists.name").strip()
        if not name or name.lower() in names:
            raise BackupError("Nome de lista vazio ou repetido")
        names.add(name.lower())
        items = []
        for item in _list(lst.get("items", []), "lists.items"):
            if not isinstance(item, dict):
                raise BackupError("Item de lista inválido")
            items.append({"text": _text(item.get("text"), 500, "lists.items.text"), "done": bool(item.get("done")),
                          "created_at": _iso(item.get("created_at") or db.now().isoformat(), "lists.items.created_at")})
        out.append({"name": name, "items": items})
    return out


def _clean_notes(raw) -> list:
    out = []
    for n in _list(raw, "notes"):
        if not isinstance(n, dict):
            raise BackupError("Nota inválida")
        out.append({"text": _text(n.get("text"), 5000, "notes.text"),
                    "created_at": _iso(n.get("created_at") or db.now().isoformat(), "notes.created_at")})
    return out


def _clean_secrets(raw) -> dict:
    if not isinstance(raw, dict):
        raise BackupError("Segredos inválidos")
    out = {}
    for key, value in raw.items():
        if key not in db.SECRET_KEYS:
            continue
        out[key] = _text(value, 20_000, key)
    return out


def _decrypt(doc: dict, password: str | None) -> dict:
    box = doc.get("secrets")
    if not box:
        return {}
    if not password:
        raise BackupError("Este backup tem chaves e senhas cifradas: informe a senha do backup")
    try:
        salt = base64.b64decode(box["salt"], validate=True)
        nonce = base64.b64decode(box["nonce"], validate=True)
        data = base64.b64decode(box["data"], validate=True)
        iterations = box["iterations"]
        if box.get("kdf") != "pbkdf2-sha256" or box.get("cipher") != "aes-256-gcm" or iterations != ITERATIONS \
                or len(salt) != 16 or len(nonce) != 12:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise BackupError("Parte cifrada do backup está corrompida") from None
    try:
        plain = AESGCM(_key(password, salt)).decrypt(nonce, data, _canonical(doc))
    except InvalidTag:
        raise BackupError("Senha errada ou arquivo de backup alterado") from None
    return _clean_secrets(json.loads(plain))


def validate(doc, password: str | None = None, local: bool = False) -> dict:
    """Confere o arquivo inteiro e devolve os dados limpos. Não grava nada.
    local=True só para os backups que o próprio servidor guardou em data/backups/."""
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise BackupError("Isto não é um backup do Jorge")
    if doc.get("version") != VERSION:
        raise BackupError("Versão de backup não suportada")
    secrets = _decrypt(doc, password)
    if doc.get("secrets_local") is not None:
        if not local:  # fora da parte autenticada: num arquivo enviado não é aceito
            raise BackupError("Arquivo de backup alterado")
        secrets = {**_clean_secrets(doc["secrets_local"]), **secrets}
    return {
        "settings": _clean_settings(doc.get("settings", {})),
        "devices": _clean_devices(doc.get("devices", {})),
        "alarms": _clean_alarms(doc.get("alarms", [])),
        "events": _clean_events(doc.get("events", [])),
        "lists": _clean_lists(doc.get("lists", [])),
        "notes": _clean_notes(doc.get("notes", [])),
        "secrets": secrets,
    }


# ======================= restaurar =======================

def _next_fire(alarm: dict, moment: datetime) -> tuple[str | None, bool]:
    if alarm["days"]:
        return agenda.compute_next(alarm["time"], alarm["days"], moment).isoformat(), alarm["enabled"]
    fire = alarm["next_fire"]
    if not fire or datetime.fromisoformat(fire) <= moment:
        return fire, False  # alarme de uma vez que já passou: fica desligado, não toca na hora
    return fire, alarm["enabled"]


def restore(doc, password: str | None = None, local: bool = False) -> dict:
    data = validate(doc, password, local)
    moment = db.now()
    created = moment.isoformat()
    conn = db._conn
    with db._lock:
        try:
            conn.execute("BEGIN")
            conn.execute("DELETE FROM settings")
            for key, value in {**data["settings"], **data["secrets"]}.items():
                conn.execute("INSERT INTO settings(key, value) VALUES(?, ?)", (key, json.dumps(value)))
            conn.execute("DELETE FROM devices")
            for dev_id, cfg in data["devices"].items():
                stored = {k: cfg.get(k, db.DEFAULT_DEVICE[k]) for k in db.DEFAULT_DEVICE}
                conn.execute("INSERT INTO devices(id, settings, last_seen) VALUES(?, ?, NULL)",
                             (dev_id, json.dumps(stored)))
            conn.execute("DELETE FROM alarms")
            for a in data["alarms"]:
                fire, enabled = _next_fire(a, moment)
                conn.execute("INSERT INTO alarms(kind, label, time, days, next_fire, enabled, device_id, created_at) "
                             "VALUES('alarm', ?, ?, ?, ?, ?, ?, ?)",
                             (a["label"], a["time"], json.dumps(a["days"]), fire, int(enabled), a["device_id"], created))
            conn.execute("DELETE FROM events")
            for e in data["events"]:
                reminded = int(datetime.fromisoformat(e["start"]) <= moment)
                conn.execute("INSERT INTO events(title, start, notes, remind_minutes, reminded) VALUES(?, ?, ?, ?, ?)",
                             (e["title"], e["start"], e["notes"], e["remind_minutes"], reminded))
            conn.execute("DELETE FROM list_items")
            conn.execute("DELETE FROM lists")
            names = {lst["name"].lower() for lst in data["lists"]}
            for default in ("compras", "afazeres"):  # listas padrão sempre existem
                if default not in names:
                    data["lists"].append({"name": default, "items": []})
            for lst in data["lists"]:
                list_id = conn.execute("INSERT INTO lists(name) VALUES(?)", (lst["name"],)).lastrowid
                for item in lst["items"]:
                    conn.execute("INSERT INTO list_items(list_id, text, done, created_at) VALUES(?, ?, ?, ?)",
                                 (list_id, item["text"], int(item["done"]), item["created_at"]))
            conn.execute("DELETE FROM notes")
            for n in data["notes"]:
                conn.execute("INSERT INTO notes(text, created_at) VALUES(?, ?)", (n["text"], n["created_at"]))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return {"settings": len(data["settings"]), "secrets": len(data["secrets"]), "devices": len(data["devices"]),
            "alarms": len(data["alarms"]), "events": len(data["events"]), "lists": len(data["lists"]),
            "notes": len(data["notes"])}


# ======================= backups locais (antes do reset) =======================

def save_local(reason: str) -> str:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    doc = export_backup()
    doc["secrets_local"] = _secrets()  # fica só no PC, como no próprio banco; nunca vai no download
    name = f"{re.sub(r'[^a-z0-9-]', '', reason.lower())[:40] or 'backup'}-{db.now():%Y%m%d-%H%M%S}.json"
    path = BACKUP_DIR / name
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    for old in sorted(BACKUP_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime)[:-KEEP_LOCAL]:
        old.unlink(missing_ok=True)
    return name


def list_local() -> list[dict]:
    if not BACKUP_DIR.exists():
        return []
    out = []
    for path in sorted(BACKUP_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        if LOCAL_NAME.match(path.name):
            out.append({"name": path.name, "size": path.stat().st_size,
                        "created": datetime.fromtimestamp(path.stat().st_mtime, db.tz()).isoformat(timespec="seconds")})
    return out


def restore_local(name: str) -> dict:
    if not LOCAL_NAME.match(name) or not BACKUP_DIR.exists():
        raise BackupError("Backup não encontrado")
    # Procura o arquivo na pasta em vez de montar o caminho com o nome recebido
    path = next((p for p in BACKUP_DIR.glob("*.json") if p.name == name and p.is_file()), None)
    if path is None:
        raise BackupError("Backup não encontrado")
    return restore(json.loads(path.read_text(encoding="utf-8")), local=True)
