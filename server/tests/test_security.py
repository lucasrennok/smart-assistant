"""Segurança: login, sessões, rotas protegidas, segredos, limites, arquivos e cabeçalhos."""
import re
import time
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute

from app import auth, db, env
from tests.conftest import TEST_PASSWORD

PUBLIC_API = {"/api/auth/login", "/api/auth/logout"}
LOGIN_ONLY = {"/api/auth/me", "/api/auth/password"}  # exigem sessão, mas valem antes de trocar a senha


def all_routes(routes):
    """Rotas do app, entrando nos APIRouter incluídos (o FastAPI novo guarda só um invólucro)."""
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from all_routes(inner.routes)
        else:
            yield route


def api_routes():
    from app.main import app
    for route in all_routes(app.routes):
        if isinstance(route, APIRoute) and route.path.startswith("/api/"):
            for method in route.methods - {"HEAD", "OPTIONS"}:
                yield method, route.path


def concrete(path):
    return re.sub(r"\{[^}]+\}", "1", path)


# ---------------------------------------------------------------- todas as rotas exigem login

def test_every_api_route_requires_login(client):
    checked = 0
    for method, path in api_routes():
        if path in PUBLIC_API:
            continue
        r = client.request(method, concrete(path), json={})
        assert r.status_code == 401, f"{method} {path} respondeu {r.status_code} sem login"
        checked += 1
    assert checked > 40  # se cair muito, alguém registrou rotas fora do padrão


def test_default_password_blocks_everything_until_changed(client):
    first = client.post("/api/auth/login", json={"username": "admin", "password": "alexaclone"}).json()
    assert first["must_change"] is True
    h = {"Authorization": f"Bearer {first['token']}"}
    for method, path in api_routes():
        if path in PUBLIC_API | LOGIN_ONLY:
            continue
        r = client.request(method, concrete(path), headers=h, json={})
        assert r.status_code == 403, f"{method} {path} liberado com a senha padrão"
    assert client.get("/api/auth/me", headers=h).status_code == 200


def test_bogus_token_rejected(client):
    for bad in ["", "Bearer", "Bearer x", "Bearer " + "a" * 43, "Basic YWRtaW46YWxleGFjbG9uZQ=="]:
        assert client.get("/api/status", headers={"Authorization": bad}).status_code == 401


def test_admin_api_token_works_for_scripts(client):
    h = {"Authorization": f"Bearer {env.ADMIN_TOKEN}"}
    assert client.get("/api/status", headers=h).status_code == 200


def test_token_in_query_string_not_accepted_for_panel(client, token):
    assert client.get(f"/api/status?token={token}").status_code == 401


# ---------------------------------------------------------------- senhas

def test_passwords_are_hashed_with_salt(clean_db):
    stored = db.query("SELECT password_hash FROM users")[0]["password_hash"]
    assert "alexaclone" not in stored and stored.startswith("pbkdf2_sha256$600000$")
    assert auth.hash_password("x") != auth.hash_password("x")  # sal aleatório
    assert auth.verify_password("alexaclone", stored)
    assert not auth.verify_password("alexaclonE", stored)
    assert not auth.verify_password("x", "lixo$sem$formato")


def test_password_change_rules(client):
    first = client.post("/api/auth/login", json={"username": "admin", "password": "alexaclone"}).json()["token"]
    h = {"Authorization": f"Bearer {first}"}
    cases = [({"current": "errada", "new": "senha-nova-123"}, "Senha atual incorreta"),
             ({"current": "alexaclone", "new": "curta"}, "pelo menos 8"),
             ({"current": "alexaclone", "new": "alexaclone"}, "diferente da padrão"),
             ({"current": "alexaclone", "new": "senha-nova-123", "username": ""}, None)]
    for body, error in cases[:3]:
        r = client.post("/api/auth/password", headers=h, json=body)
        assert r.status_code == 400 and error in r.json()["detail"]
    assert client.post("/api/auth/password", headers=h, json=cases[3][0]).status_code == 200


def test_login_is_case_insensitive_for_user_only(client, token):
    assert client.post("/api/auth/login", json={"username": "ADMIN", "password": TEST_PASSWORD}).status_code == 200
    assert client.post("/api/auth/login", json={"username": "admin", "password": TEST_PASSWORD.upper()}).status_code == 401


def test_login_error_does_not_reveal_if_user_exists(client):
    a = client.post("/api/auth/login", json={"username": "admin", "password": "x"}).json()
    b = client.post("/api/auth/login", json={"username": "ninguem", "password": "x"}).json()
    assert a == b


# ---------------------------------------------------------------- sessões

def test_session_tokens_are_stored_hashed(client, token):
    stored = [r["token_hash"] for r in db.query("SELECT token_hash FROM sessions")]
    assert token not in stored and all(len(h) == 64 for h in stored)


def test_logout_invalidates_session(client, auth_headers):
    assert client.get("/api/status", headers=auth_headers).status_code == 200
    client.post("/api/auth/logout", headers=auth_headers)
    assert client.get("/api/status", headers=auth_headers).status_code == 401


def test_password_change_ends_other_sessions(client, token):
    other = client.post("/api/auth/login", json={"username": "admin", "password": TEST_PASSWORD}).json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    assert client.post("/api/auth/password", headers=h,
                       json={"current": TEST_PASSWORD, "new": "outra-senha-456"}).status_code == 200
    assert client.get("/api/status", headers=h).status_code == 200
    assert client.get("/api/status", headers={"Authorization": f"Bearer {other}"}).status_code == 401


def test_expired_session_rejected(client, token):
    db.execute("UPDATE sessions SET expires = ?", ((db.now() - timedelta(minutes=1)).isoformat(),))
    assert client.get("/api/status", headers={"Authorization": f"Bearer {token}"}).status_code == 401


# ---------------------------------------------------------------- força bruta

def test_brute_force_blocks_ip(client, token):
    for _ in range(env.MAX_FAILS):
        assert client.post("/api/auth/login", json={"username": "admin", "password": "errada"}).status_code == 401
    r = client.post("/api/auth/login", json={"username": "admin", "password": TEST_PASSWORD})
    assert r.status_code == 429  # bloqueado mesmo com a senha certa
    assert client.get("/api/status", headers={"Authorization": f"Bearer {token}"}).status_code == 429


def test_block_expires(client):
    for _ in range(env.MAX_FAILS):
        client.post("/api/auth/login", json={"username": "admin", "password": "errada"})
    for info in env._fails.values():
        info["blocked_until"] = time.time() - 1
    assert client.post("/api/auth/login", json={"username": "admin", "password": "alexaclone"}).status_code == 200


# ---------------------------------------------------------------- segredos

def test_secrets_never_returned(client, auth_headers):
    secrets = {"llm_api_key": "sk-segredo-123", "telegram_token": "123:ABC", "ha_token": "eyJ-ha",
               "mqtt_password": "senha-mqtt", "stt_api_key": "gsk-xyz", "gcal_service_account": '{"private_key":"x"}'}
    client.put("/api/settings", headers=auth_headers, json=secrets)
    body = client.get("/api/settings", headers=auth_headers).text
    for value in secrets.values():
        assert value not in body
    assert db.get_setting("llm_api_key") == "sk-segredo-123"
    # salvar de novo com a máscara não apaga a chave
    client.put("/api/settings", headers=auth_headers, json={"llm_api_key": db.MASK})
    assert db.get_setting("llm_api_key") == "sk-segredo-123"


def test_unknown_settings_ignored(client, auth_headers):
    client.put("/api/settings", headers=auth_headers, json={"__class__": "x", "is_admin": True})
    assert db.query("SELECT key FROM settings WHERE key IN ('__class__', 'is_admin')") == []


def test_status_does_not_leak_tokens(client, auth_headers):
    body = client.get("/api/status", headers=auth_headers).text
    assert env.DEVICE_TOKEN not in body and env.ADMIN_TOKEN not in body


# ---------------------------------------------------------------- arquivos

@pytest.mark.parametrize("path", ["/../.env", "/%2e%2e/.env", "/..%2f.env", "/data/assistente.db",
                                  "/app/main.py", "/.env", "/data/tls/ca.key"])
def test_no_file_leaks(client, path):
    r = client.get(path)
    assert r.status_code in (404, 400) or (b"ADMIN_TOKEN" not in r.content and b"PRIVATE KEY" not in r.content)


def test_public_ca_has_no_private_key(client):
    r = client.get("/device-ca.pem")
    assert r.status_code == 200 and r.text.startswith("-----BEGIN CERTIFICATE-----")
    assert "PRIVATE" not in r.text


def test_api_docs_disabled(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        r = client.get(path)
        assert r.status_code == 404 or "swagger" not in r.text.lower()


# ---------------------------------------------------------------- cabeçalhos

def test_security_headers(client, auth_headers):
    for r in (client.get("/"), client.get("/api/status", headers=auth_headers)):
        assert r.headers["X-Frame-Options"] == "DENY"
        assert r.headers["X-Content-Type-Options"] == "nosniff"
        assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert client.get("/api/status", headers=auth_headers).headers["Cache-Control"] == "no-store"


# ---------------------------------------------------------------- firmware (OTA)

def test_firmware_upload_validates_image(client, auth_headers):
    bad = client.post("/api/firmware", headers={**auth_headers, "Content-Type": "application/octet-stream"},
                      content=b"<script>alert(1)</script>" * 10000)
    assert bad.status_code == 400
    good = client.post("/api/firmware", headers={**auth_headers, "Content-Type": "application/octet-stream"},
                       content=bytes([0xE9]) + b"\x00" * 200_000)
    assert good.status_code == 200 and good.json()["available"]


def test_firmware_download_only_encrypted_and_with_token(client, auth_headers):
    client.post("/api/firmware", headers={**auth_headers, "Content-Type": "application/octet-stream"},
                content=bytes([0xE9]) + b"\x00" * 200_000)
    assert client.get(f"/ota/firmware.bin?token={env.DEVICE_TOKEN}").status_code == 403  # http comum
    https = client.get(f"https://testserver/ota/firmware.bin?token={env.DEVICE_TOKEN}")
    assert https.status_code == 200 and "x-md5" in https.headers
    assert client.get("https://testserver/ota/firmware.bin?token=errado").status_code == 401


# ---------------------------------------------------------------- tokens

def test_rotate_device_token(client, auth_headers):
    old = env.DEVICE_TOKEN
    new = client.post("/api/tokens/rotate", headers=auth_headers, json={"name": "DEVICE_TOKEN"}).json()["token"]
    assert new != old and env.DEVICE_TOKEN == new
    assert env.device_token_ok(old) == (True, True)  # antigo ainda migra até reiniciar
    assert env.device_token_ok("qualquer") == (False, False)
    assert client.post("/api/tokens/rotate", headers=auth_headers, json={"name": "OUTRO"}).status_code == 400


def test_firmware_upload_rejects_huge_file(client, auth_headers):
    huge = b"\xe9" + b"\0" * (2 * 1024 * 1024 + 10)
    r = client.post("/api/firmware", headers={**auth_headers, "Content-Type": "application/octet-stream"},
                    content=huge)
    assert r.status_code == 413


def test_texto_com_muitos_espacos_nao_trava_o_parser():
    from app import intents, lists
    texto = "a" + " " * 50_000 + "e"
    inicio = time.monotonic()
    lists.split_items(texto + " ,")
    intents.clean(" ," * 20_000 + "x")
    assert time.monotonic() - inicio < 1
    assert lists.split_items("leite, ovos e  pão") == ["leite", "ovos", "pão"]
    assert intents.clean("Oi ,  tudo   bem ,") == "oi, tudo bem"


def test_rotate_recusa_nome_desconhecido():
    with pytest.raises(ValueError):
        env.rotate("OUTRO_TOKEN")
