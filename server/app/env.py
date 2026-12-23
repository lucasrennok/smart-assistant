"""Variáveis de ambiente, tokens de acesso e proteção contra força bruta.

Na primeira execução, se não existir server/.env, cria um com tokens aleatórios.
"""
import os
import re
import secrets
import socket
import time
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent.parent
# os testes apontam estas variáveis para uma pasta temporária (nunca mexem nos seus dados)
DATA_DIR = Path(os.environ.get("ASSISTENTE_DATA_DIR") or SERVER_DIR / "data")
ENV_FILE = Path(os.environ.get("ASSISTENTE_ENV_FILE") or SERVER_DIR / ".env")
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _load_env_file():
    if not ENV_FILE.exists():
        admin = secrets.token_urlsafe(16)
        device = secrets.token_urlsafe(12)
        ENV_FILE.write_text(
            "# Gerado automaticamente na primeira execução\n"
            f"ADMIN_TOKEN={admin}\n"
            f"DEVICE_TOKEN={device}\n"
            "HTTP_PORT=8000\n"
            "HTTPS_PORT=8443\n"
            "DEVICE_TLS_PORT=8444\n",
            encoding="utf-8",
        )
        print("\n[setup] Criei server/.env com tokens novos.")
        print(f"[setup]   DEVICE_TOKEN (vai no ESP32)     = {device}")
        print("[setup]   ADMIN_TOKEN  (só para scripts/API) está no .env")
        print("[setup]   Login do painel: admin / alexaclone (troque no primeiro acesso)\n")
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_env_file()

ADMIN_TOKEN = os.environ["ADMIN_TOKEN"]
DEVICE_TOKEN = os.environ["DEVICE_TOKEN"]
OLD_DEVICE_TOKENS: set[str] = set()   # aceitos até reiniciar o servidor, para migrar aparelhos
HTTP_PORT = int(os.environ.get("HTTP_PORT", "8000"))
HTTPS_PORT = int(os.environ.get("HTTPS_PORT", "8443"))
DEVICE_TLS_PORT = int(os.environ.get("DEVICE_TLS_PORT", "8444"))  # ESP32 ⇄ servidor criptografado (wss/https)
# só para depurar: aceitar ESP32 sem criptografia (ws://). Nunca deixe ligado no dia a dia.
ALLOW_INSECURE_DEVICES = os.environ.get("ALLOW_INSECURE_DEVICES", "0") == "1"
# painel aberto de OUTRO aparelho da rede por http:// é mandado para https:// (no próprio PC, localhost segue em http)
FORCE_HTTPS = os.environ.get("FORCE_HTTPS", "1") == "1"


def token_ok(given: str | None, expected: str) -> bool:
    return bool(given) and secrets.compare_digest(given, expected)


def device_token_ok(given: str | None) -> tuple[bool, bool]:
    """(aceito, é_token_antigo)"""
    if token_ok(given, DEVICE_TOKEN):
        return True, False
    if given and any(secrets.compare_digest(given, old) for old in OLD_DEVICE_TOKENS):
        return True, True
    return False, False


def rotate(name: str) -> str:
    """Gera um token novo para ADMIN_TOKEN ou DEVICE_TOKEN e grava no .env."""
    global ADMIN_TOKEN, DEVICE_TOKEN
    if name not in ("ADMIN_TOKEN", "DEVICE_TOKEN"):
        raise ValueError("token desconhecido")
    new = secrets.token_urlsafe(16 if name == "ADMIN_TOKEN" else 12)
    text = ENV_FILE.read_text(encoding="utf-8")
    text = re.sub(rf"^{re.escape(name)}=.*$", lambda _: f"{name}={new}", text, flags=re.M)
    ENV_FILE.write_text(text, encoding="utf-8")
    if name == "ADMIN_TOKEN":
        ADMIN_TOKEN = new
    else:
        OLD_DEVICE_TOKENS.add(DEVICE_TOKEN)
        DEVICE_TOKEN = new
    return new


# ---------------- limite de tentativas (por IP) ----------------
MAX_FAILS = 5
WINDOW_S = 600
BLOCK_S = 600
_fails: dict[str, dict] = {}


def is_blocked(ip: str) -> bool:
    info = _fails.get(ip)
    return bool(info and info.get("blocked_until", 0) > time.time())


def register_fail(ip: str):
    now = time.time()
    info = _fails.get(ip)
    if not info or now - info["first"] > WINDOW_S:
        info = {"first": now, "count": 0}
    info["count"] += 1
    if info["count"] >= MAX_FAILS:
        info["blocked_until"] = now + BLOCK_S
    _fails[ip] = info


def register_success(ip: str):
    _fails.pop(ip, None)


def lan_ip() -> str:
    """IP deste PC na rede local (o que o ESP32 e o celular usam)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"
