"""Banco SQLite: configurações, alarmes, agenda, histórico e dispositivos."""
import json
import sqlite3
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

from .env import DATA_DIR

DB_PATH = DATA_DIR / "assistente.db"
_lock = threading.RLock()
_conn = sqlite3.connect(DB_PATH, check_same_thread=False)
_conn.row_factory = sqlite3.Row

SECRET_KEYS = {"llm_api_key", "stt_api_key", "gcal_service_account", "telegram_token", "ha_token", "mqtt_password"}
MASK = "••••••••"

DEFAULT_SETTINGS = {
    "assistant_name": "Jorge",
    "wake_phrase": "jorge",
    "timezone": "America/Sao_Paulo",
    "personality": "Seja simpático, direto e bem-humorado.",
    # Reconhecimento de voz: "vosk" (offline) ou "api" (Whisper compatível com OpenAI, ex.: Groq)
    "stt_engine": "vosk",
    "vosk_model_path": "models/vosk-model-small-pt-0.3",
    "stt_base_url": "https://api.groq.com/openai/v1",
    "stt_api_key": "",
    "stt_model": "whisper-large-v3",
    # IA (qualquer API compatível com OpenAI: Groq, OpenAI, Gemini, Ollama, Anthropic...)
    "llm_base_url": "https://api.groq.com/openai/v1",
    "llm_api_key": "",
    "llm_model": "llama-3.3-70b-versatile",
    "web_search": True,
    # Voz
    "tts_engine": "auto",             # edge | piper | auto (Edge e, sem internet, Piper)
    "tts_voice": "pt-BR-AntonioNeural",
    "tts_rate": "+0%",
    "piper_model_path": "models/piper/pt_BR-faber-medium.onnx",
    # Detecção de fim de fala
    "vad_threshold": 600,
    "silence_ms": 1100,
    "max_command_s": 10,
    "follow_up": True,                # volta a ouvir quando a resposta termina em pergunta
    # Padrões para dispositivos novos
    "default_volume": 70,
    "default_mode": "wake",
    # Clima (Open-Meteo, grátis e sem chave)
    "weather_city": "Campinas",
    "weather_country": "BR",
    # Google Agenda (conta de serviço). Vazio = agenda local
    "gcal_calendar_id": "",
    "gcal_service_account": "",
    # Rotina
    "event_remind_default": 10,       # minutos antes do compromisso
    "briefing_on_alarm": True,        # resumo do dia ao desligar o despertador
    "briefing_time": "",              # HH:MM para falar o resumo todo dia ("" = desligado)
    # Música
    "music_folder": "musicas",
    "radios": "",                     # uma por linha: Nome=URL
    # Modo noite
    "night_enabled": False,
    "night_start": "22:00",
    "night_end": "07:00",
    "night_volume": 25,
    "night_led": False,               # LED ligado no modo noite?
    "alarm_volume": 80,
    # Casa inteligente
    "home_devices": [],               # [{name, type, on, off}]
    "ha_url": "",
    "ha_token": "",
    "mqtt_host": "",
    "mqtt_port": 1883,
    "mqtt_user": "",
    "mqtt_password": "",
    # Rotinas: [{name, phrases: [...], time: "HH:MM" | "", days: [0..6]}]
    "routines": [],
    # Telegram
    "telegram_token": "",
    "telegram_chats": "",             # IDs autorizados, separados por vírgula
    "telegram_notify": True,          # mandar alarmes/lembretes para o Telegram
}

DEFAULT_DEVICE = {"name": "", "mode": None, "volume": None, "led": True, "mic_gain": 16}


def _init():
    with _lock:
        _conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS alarms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL DEFAULT 'alarm',      -- alarm | timer
                label TEXT NOT NULL DEFAULT '',
                time TEXT,                               -- HH:MM (alarmes)
                days TEXT NOT NULL DEFAULT '[]',         -- [0..6], 0 = segunda; [] = uma vez
                next_fire TEXT,                          -- ISO com fuso
                enabled INTEGER NOT NULL DEFAULT 1,
                device_id TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                start TEXT NOT NULL,                     -- ISO com fuso
                notes TEXT NOT NULL DEFAULT '',
                remind_minutes INTEGER,
                reminded INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                source TEXT NOT NULL,
                device_id TEXT,
                user_text TEXT NOT NULL,
                reply TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS lists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS list_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                list_id INTEGER NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
                text TEXT NOT NULL,
                done INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS devices (
                id TEXT PRIMARY KEY,
                settings TEXT NOT NULL DEFAULT '{}',
                last_seen TEXT
            );
            """
        )
        _conn.commit()


_init()


def query(sql, params=()):
    with _lock:
        return [dict(r) for r in _conn.execute(sql, params).fetchall()]


def execute(sql, params=()):
    with _lock:
        cur = _conn.execute(sql, params)
        _conn.commit()
        return cur.lastrowid


# ---------------- configurações ----------------

def get_settings() -> dict:
    data = dict(DEFAULT_SETTINGS)
    for row in query("SELECT key, value FROM settings"):
        data[row["key"]] = json.loads(row["value"])
    return data


def get_setting(key):
    return get_settings().get(key)


def public_settings() -> dict:
    """Configurações para o painel, com chaves secretas mascaradas."""
    data = get_settings()
    for key in SECRET_KEYS:
        data[key] = MASK if data.get(key) else ""
    return data


def update_settings(new: dict):
    for key, value in new.items():
        if key not in DEFAULT_SETTINGS:
            continue
        if key in SECRET_KEYS and value == MASK:
            continue  # campo não foi alterado no painel
        execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )


def tz() -> ZoneInfo:
    try:
        return ZoneInfo(get_setting("timezone"))
    except Exception:
        return ZoneInfo("America/Sao_Paulo")


def now() -> datetime:
    return datetime.now(tz())


# ---------------- estado interno (cronômetro, lembretes já avisados...) ----------------

def get_state(key, default=None):
    rows = query("SELECT value FROM state WHERE key = ?", (key,))
    return json.loads(rows[0]["value"]) if rows else default


def set_state(key, value):
    if value is None:
        execute("DELETE FROM state WHERE key = ?", (key,))
        return
    execute(
        "INSERT INTO state(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value)),
    )


# ---------------- dispositivos ----------------

def get_device(device_id: str) -> dict:
    rows = query("SELECT * FROM devices WHERE id = ?", (device_id,))
    data = dict(DEFAULT_DEVICE)
    if rows:
        data.update(json.loads(rows[0]["settings"]))
        data["last_seen"] = rows[0]["last_seen"]
    settings = get_settings()
    if data.get("mode") not in ("button", "wake"):
        data["mode"] = settings["default_mode"]
    if data.get("volume") is None:
        data["volume"] = settings["default_volume"]
    data["id"] = device_id
    return data


def save_device(device_id: str, changes: dict):
    current = get_device(device_id)
    for key in DEFAULT_DEVICE:
        if key in changes:
            current[key] = changes[key]
    stored = {k: current[k] for k in DEFAULT_DEVICE}
    execute(
        "INSERT INTO devices(id, settings, last_seen) VALUES(?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET settings = excluded.settings, last_seen = excluded.last_seen",
        (device_id, json.dumps(stored), now().isoformat(timespec="seconds")),
    )
    return get_device(device_id)


def list_devices():
    return [get_device(r["id"]) for r in query("SELECT id FROM devices ORDER BY id")]


def delete_device(device_id: str):
    execute("DELETE FROM devices WHERE id = ?", (device_id,))


def factory_reset_settings():
    """Apaga todos os ajustes e os ajustes de cada aparelho (volta aos padrões de fábrica).
    Alarmes, listas, notas, agenda e histórico são dados do usuário e ficam."""
    execute("DELETE FROM settings")
    execute("DELETE FROM devices")
    execute("DELETE FROM state WHERE key IN ('routines_ran', 'last_briefing')")


# ---------------- histórico ----------------

def add_history(source, device_id, user_text, reply):
    execute(
        "INSERT INTO history(ts, source, device_id, user_text, reply) VALUES(?, ?, ?, ?, ?)",
        (now().isoformat(timespec="seconds"), source, device_id, user_text, reply),
    )
