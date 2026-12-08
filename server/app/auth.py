"""Login do painel: usuário e senha, com troca obrigatória da senha padrão no primeiro acesso.

Padrão de fábrica: usuário "admin", senha "alexaclone".
Senhas guardadas com PBKDF2-SHA256 (600 mil iterações) e sal aleatório.
Sessões: token aleatório entregue ao navegador; no banco fica só o hash dele.
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from . import db

DEFAULT_USER = "admin"
DEFAULT_PASSWORD = "alexaclone"
ITERATIONS = 600_000
SESSION_DAYS = 30
MIN_PASSWORD = 8


def _init():
    db.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        must_change INTEGER NOT NULL DEFAULT 1
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        expires TEXT NOT NULL
    )""")
    if not db.query("SELECT id FROM users"):
        reset_to_default()


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt, digest = stored.split("$")
        check = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
        return hmac.compare_digest(check.hex(), digest)
    except (ValueError, TypeError):
        return False


def reset_to_default():
    """Volta o login para admin / alexaclone (com troca obrigatória) e derruba todas as sessões."""
    db.execute("DELETE FROM sessions")
    db.execute("DELETE FROM users")
    db.execute("INSERT INTO users(username, password_hash, must_change) VALUES(?, ?, 1)",
               (DEFAULT_USER, hash_password(DEFAULT_PASSWORD)))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def login(username: str, password: str) -> dict | None:
    rows = db.query("SELECT * FROM users WHERE username = ?", ((username or "").strip().lower(),))
    if not rows:
        verify_password(password or "", hash_password("tempo-constante"))  # evita revelar se o usuário existe
        return None
    user = rows[0]
    if not verify_password(password or "", user["password_hash"]):
        return None
    token = secrets.token_urlsafe(32)
    expires = (db.now() + timedelta(days=SESSION_DAYS)).isoformat()
    db.execute("INSERT INTO sessions(token_hash, user_id, expires) VALUES(?, ?, ?)",
               (_token_hash(token), user["id"], expires))
    return {"token": token, "username": user["username"], "must_change": bool(user["must_change"])}


def session_user(token: str | None) -> dict | None:
    if not token:
        return None
    rows = db.query("SELECT u.*, s.expires FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
                    (_token_hash(token),))
    if not rows:
        return None
    user = rows[0]
    if datetime.fromisoformat(user["expires"]) < db.now():
        logout(token)
        return None
    return {"id": user["id"], "username": user["username"], "must_change": bool(user["must_change"])}


def logout(token: str):
    db.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def change_password(user_id: int, current: str, new: str, new_username: str | None = None) -> str | None:
    """Retorna mensagem de erro ou None se deu certo. Derruba as outras sessões."""
    rows = db.query("SELECT * FROM users WHERE id = ?", (user_id,))
    if not rows or not verify_password(current or "", rows[0]["password_hash"]):
        return "Senha atual incorreta"
    if len(new or "") < MIN_PASSWORD:
        return f"A nova senha precisa ter pelo menos {MIN_PASSWORD} caracteres"
    if new == DEFAULT_PASSWORD:
        return "Escolha uma senha diferente da padrão"
    username = (new_username or rows[0]["username"]).strip().lower()
    if not username or len(username) > 40:
        return "Usuário inválido"
    if db.query("SELECT id FROM users WHERE username = ? AND id != ?", (username, user_id)):
        return "Esse usuário já existe"
    db.execute("UPDATE users SET username = ?, password_hash = ?, must_change = 0 WHERE id = ?",
               (username, hash_password(new), user_id))
    return None


def end_other_sessions(user_id: int, keep_token: str):
    db.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash != ?", (user_id, _token_hash(keep_token)))


def using_default_password() -> bool:
    rows = db.query("SELECT must_change FROM users WHERE username = ?", (DEFAULT_USER,))
    return bool(rows and rows[0]["must_change"])


_init()
