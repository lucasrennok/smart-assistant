"""Variáveis de ambiente e tokens de acesso.

Na primeira execução, se não existir server/.env, cria um com tokens aleatórios.
"""
import os
import secrets
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = SERVER_DIR / "data"
ENV_FILE = SERVER_DIR / ".env"
DATA_DIR.mkdir(exist_ok=True)


def _load_env_file():
    if not ENV_FILE.exists():
        admin = secrets.token_urlsafe(16)
        device = secrets.token_urlsafe(12)
        ENV_FILE.write_text(
            "# Gerado automaticamente na primeira execução\n"
            f"ADMIN_TOKEN={admin}\n"
            f"DEVICE_TOKEN={device}\n"
            "HTTP_PORT=8000\n"
            "HTTPS_PORT=8443\n",
            encoding="utf-8",
        )
        print("\n[setup] Criei server/.env com tokens novos. Guarde-os:")
        print(f"[setup]   ADMIN_TOKEN  (login do painel) = {admin}")
        print(f"[setup]   DEVICE_TOKEN (vai no ESP32)    = {device}\n")
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_env_file()

ADMIN_TOKEN = os.environ["ADMIN_TOKEN"]
DEVICE_TOKEN = os.environ["DEVICE_TOKEN"]
HTTP_PORT = int(os.environ.get("HTTP_PORT", "8000"))
HTTPS_PORT = int(os.environ.get("HTTPS_PORT", "8443"))


def token_ok(given: str | None, expected: str) -> bool:
    return bool(given) and secrets.compare_digest(given, expected)
