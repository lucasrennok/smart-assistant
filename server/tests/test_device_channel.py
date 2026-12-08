"""Comunicação com o ESP32: criptografia (TLS com CA própria), autenticação e protocolo."""
import asyncio
import json
import ssl
import threading
import time

import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtensionOID, NameOID

from app import env, tls
from tests.conftest import free_port


# ---------------------------------------------------------------- certificados

def test_ca_is_a_real_ca():
    _, ca = tls.ensure_ca()
    bc = ca.extensions.get_extension_for_oid(ExtensionOID.BASIC_CONSTRAINTS).value
    assert bc.ca is True and bc.path_length == 0
    assert isinstance(ca.public_key(), ec.EllipticCurvePublicKey)


def test_device_cert_made_for_esp32_mbedtls():
    cert_path, _ = tls.ensure_device_cert("192.168.0.10")
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    assert cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value == "192.168.0.10"
    with pytest.raises(x509.ExtensionNotFound):  # sem SAN: o mbedTLS 2.x compara o CN com o IP
        cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME)
    assert cert.not_valid_before_utc.year == 1970  # vale antes do ESP32 acertar o relógio
    _, ca = tls.ensure_ca()
    cert.verify_directly_issued_by(ca)


def test_device_cert_follows_ip_but_ca_stays():
    fp = tls.ca_fingerprint()
    a = tls.ensure_device_cert("192.168.0.10")[0].read_bytes()
    b = tls.ensure_device_cert("192.168.0.10")[0].read_bytes()
    c = tls.ensure_device_cert("10.0.0.5")[0].read_bytes()
    assert a == b and a != c and tls.ca_fingerprint() == fp  # o ESP32 continua confiando


def test_invalid_ip_rejected():
    with pytest.raises(ValueError):
        tls.ensure_device_cert("192.168.0.10; rm -rf /")


# ---------------------------------------------------------------- servidor TLS de verdade

@pytest.fixture
def tls_server(clean_db):
    import uvicorn
    from app.main import app
    port = free_port()
    cert, key = tls.ensure_device_cert("127.0.0.1")
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", log_level="warning",
                                           ssl_certfile=str(cert), ssl_keyfile=str(key)))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield port
    server.should_exit = True
    thread.join(timeout=5)


def pinned_context():
    ctx = ssl.create_default_context(cadata=tls.ca_pem())
    ctx.check_hostname = False  # o Python exige SAN; o ESP32 confere o CN (testado acima)
    return ctx


def test_wss_with_pinned_ca_works(tls_server):
    import websockets

    async def scenario():
        url = f"wss://127.0.0.1:{tls_server}/ws/device?token={env.DEVICE_TOKEN}&id=esp-tls&fw=1.3.0"
        async with websockets.connect(url, ssl=pinned_context()) as ws:
            first = json.loads(await asyncio.wait_for(ws.recv(), 3))
            second = json.loads(await asyncio.wait_for(ws.recv(), 3))
            return first["type"], second["type"]

    assert asyncio.run(scenario()) == ("config", "alarms")


def test_wss_rejects_server_from_other_ca(tls_server):
    import websockets
    other_ca = ssl.create_default_context()  # CAs públicas, não a nossa
    other_ca.check_hostname = False

    async def scenario():
        url = f"wss://127.0.0.1:{tls_server}/ws/device?token={env.DEVICE_TOKEN}&id=x"
        async with websockets.connect(url, ssl=other_ca):
            pass

    with pytest.raises(ssl.SSLCertVerificationError):
        asyncio.run(scenario())


def test_wss_wrong_token_rejected(tls_server):
    import websockets

    async def scenario():
        url = f"wss://127.0.0.1:{tls_server}/ws/device?token=token-errado&id=x"
        async with websockets.connect(url, ssl=pinned_context()) as ws:
            await asyncio.wait_for(ws.recv(), 3)

    with pytest.raises(Exception):
        asyncio.run(scenario())


def test_https_ota_over_tls(tls_server, auth_headers, client):
    import httpx
    client.post("/api/firmware", headers={**auth_headers, "Content-Type": "application/octet-stream"},
                content=bytes([0xE9]) + b"\x01" * 150_000)
    ctx = pinned_context()
    r = httpx.get(f"https://127.0.0.1:{tls_server}/ota/firmware.bin?token={env.DEVICE_TOKEN}", verify=ctx)
    assert r.status_code == 200 and len(r.content) == 150_001


# ---------------------------------------------------------------- sem criptografia: recusado

def test_plain_ws_refused(client):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws/device?token={env.DEVICE_TOKEN}&id=esp-x") as ws:
            ws.receive_text()


def test_plain_ws_refused_does_not_count_token(client, monkeypatch):
    """Mesmo com o token certo, ws:// é recusado (o token nem deveria ter saído em texto puro)."""
    from starlette.websockets import WebSocketDisconnect
    monkeypatch.setattr(env, "ALLOW_INSECURE_DEVICES", False)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws/device?token={env.DEVICE_TOKEN}&id=esp-x") as ws:
            ws.receive_text()


# ---------------------------------------------------------------- protocolo (modo depuração sem TLS)

@pytest.fixture
def insecure(monkeypatch):
    monkeypatch.setattr(env, "ALLOW_INSECURE_DEVICES", True)


def test_device_protocol_handshake(client, insecure, devices_reset):
    with client.websocket_connect(f"/ws/device?token={env.DEVICE_TOKEN}&id=esp-p&fw=1.3.0") as ws:
        msgs = [ws.receive_json() for _ in range(3)]
    assert [m["type"] for m in msgs] == ["config", "alarms", "state"]
    cfg = msgs[0]
    assert set(cfg) >= {"mode", "volume", "led", "night", "alarm_volume", "mic_gain"}
    assert cfg["mode"] == "wake"  # padrão: palavra "jorge"


def test_device_bad_token_and_missing_id(client, insecure):
    from starlette.websockets import WebSocketDisconnect
    for url in ("/ws/device?token=errado&id=x", f"/ws/device?token={env.DEVICE_TOKEN}"):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(url) as ws:
                ws.receive_json()


def test_device_long_id_truncated(client, insecure, devices_reset):
    from app import db
    with client.websocket_connect(f"/ws/device?token={env.DEVICE_TOKEN}&id={'a' * 200}") as ws:
        ws.receive_json()
    assert all(len(d["id"]) <= 40 for d in db.list_devices())


def test_device_garbage_messages_ignored(client, insecure, devices_reset):
    with client.websocket_connect(f"/ws/device?token={env.DEVICE_TOKEN}&id=esp-g") as ws:
        for _ in range(3):
            ws.receive_json()
        ws.send_text("não é json")
        ws.send_text(json.dumps({"type": "tipo-desconhecido", "x": "<script>"}))
        ws.send_text(json.dumps({"type": "alarm_stopped", "id": "não-é-número"}))
        ws.send_text(json.dumps({"type": "button"}))
        assert ws.receive_json() == {"type": "state", "state": "listening"}  # continua funcionando


def test_settings_reach_device_immediately(client, insecure, auth_headers, devices_reset):
    with client.websocket_connect(f"/ws/device?token={env.DEVICE_TOKEN}&id=esp-s") as ws:
        for _ in range(3):
            ws.receive_json()
        r = client.put("/api/settings", headers=auth_headers,
                       json={"night_enabled": True, "night_start": "00:00", "night_end": "23:59", "night_volume": 12})
        assert r.json()["_applied_to"] == 1
        cfg = ws.receive_json()
        assert cfg["type"] == "config" and cfg["volume"] == 12 and cfg["night"] is True
        assert ws.receive_json()["type"] == "alarms"


def test_alarm_change_pushes_schedule(client, insecure, auth_headers, devices_reset):
    with client.websocket_connect(f"/ws/device?token={env.DEVICE_TOKEN}&id=esp-a") as ws:
        for _ in range(3):
            ws.receive_json()
        client.post("/api/alarms", headers=auth_headers, json={"kind": "alarm", "time": "07:00", "days": [0, 1, 2, 3, 4]})
        msgs = [ws.receive_json() for _ in range(2)]
        schedule = next(m for m in msgs if m["type"] == "alarms")
        assert schedule["items"] and all(isinstance(i["at"], int) for i in schedule["items"])


def test_old_token_gets_migrated(client, insecure, auth_headers, devices_reset):
    old = env.DEVICE_TOKEN
    client.post("/api/tokens/rotate", headers=auth_headers, json={"name": "DEVICE_TOKEN"})
    with client.websocket_connect(f"/ws/device?token={old}&id=esp-m") as ws:
        first = ws.receive_json()
    assert first == {"type": "set_token", "token": env.DEVICE_TOKEN}


def test_ota_command_uses_https(client, insecure, auth_headers, devices_reset):
    client.post("/api/firmware", headers={**auth_headers, "Content-Type": "application/octet-stream"},
                content=bytes([0xE9]) + b"\x00" * 120_000)
    with client.websocket_connect(f"/ws/device?token={env.DEVICE_TOKEN}&id=esp-o") as ws:
        for _ in range(3):
            ws.receive_json()
        assert client.post("/api/devices/esp-o/ota", headers=auth_headers).status_code == 200
        msg = None
        for _ in range(5):
            msg = ws.receive_json()
            if msg["type"] == "ota":
                break
        assert msg["url"].startswith("https://")


def test_server_info_gives_ca_for_bluetooth_setup(client, auth_headers):
    info = client.get("/api/server-info", headers=auth_headers).json()
    assert info["ca"].startswith("-----BEGIN CERTIFICATE-----") and info["tls_port"] == env.DEVICE_TLS_PORT
    assert "PRIVATE" not in info["ca"]
