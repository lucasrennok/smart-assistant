"""Painel em HTTPS: CA do painel só para a rede local, certificado aceito por navegadores e redirecionamento."""
import datetime
import ssl
import threading
import time
import urllib.request

import pytest
from cryptography import x509
from fastapi.testclient import TestClient

from app import env, tls
from tests.test_device_channel import free_port


# ---------------------------------------------------------------- certificados

def test_panel_ca_is_limited_to_local_network():
    _, ca = tls.ensure_panel_ca()
    nc = ca.extensions.get_extension_for_class(x509.NameConstraints)
    assert nc.critical  # navegador que não entende a restrição recusa a CA em vez de ignorar
    permitted = {str(n.value) for n in nc.value.permitted_subtrees}
    assert {"localhost", "local", "192.168.0.0/16", "10.0.0.0/8", "127.0.0.0/8"} <= permitted
    assert ca.extensions.get_extension_for_class(x509.BasicConstraints).value.path_length == 0


def test_panel_ca_is_not_the_device_ca():
    assert tls.panel_ca_fingerprint() != tls.ca_fingerprint()


def test_panel_cert_follows_browser_rules():
    cert_path, _ = tls.ensure_panel_cert("192.168.0.50")
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "localhost" in san.get_values_for_type(x509.DNSName)
    assert {str(i) for i in san.get_values_for_type(x509.IPAddress)} == {"127.0.0.1", "192.168.0.50"}
    days = (cert.not_valid_after_utc - cert.not_valid_before_utc).days
    assert days <= 398  # Chrome e Safari recusam validade maior
    eku = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert x509.oid.ExtendedKeyUsageOID.SERVER_AUTH in eku


def test_panel_cert_redone_when_ip_changes_and_kept_otherwise():
    tls.ensure_panel_cert("192.168.0.50")
    first = tls.PANEL_CERT.read_bytes()
    tls.ensure_panel_cert("192.168.0.50")
    assert tls.PANEL_CERT.read_bytes() == first
    tls.ensure_panel_cert("10.0.0.7")
    assert tls.PANEL_CERT.read_bytes() != first
    fp = tls.panel_ca_fingerprint()
    tls.ensure_panel_cert("192.168.0.50")
    assert tls.panel_ca_fingerprint() == fp  # a CA instalada no celular continua valendo


def test_panel_cert_renewed_before_expiry(monkeypatch):
    tls.ensure_panel_cert("192.168.0.50")
    first = tls.PANEL_CERT.read_bytes()
    later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=tls.PANEL_DAYS - 10)
    monkeypatch.setattr(tls, "_now", lambda: later)
    assert not tls._panel_cert_ok(["127.0.0.1", "192.168.0.50"])
    tls.ensure_panel_cert("192.168.0.50")
    assert tls.PANEL_CERT.read_bytes() != first  # faltando menos de 30 dias, faz um novo


def test_public_ip_never_goes_in_panel_cert():
    cert_path, _ = tls.ensure_panel_cert("8.8.8.8")
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert {str(i) for i in san.get_values_for_type(x509.IPAddress)} == {"127.0.0.1"}


# ---------------------------------------------------------------- HTTPS de verdade, como um navegador

@pytest.fixture
def panel_server(clean_db):
    import uvicorn
    from app.main import app
    port = free_port()
    cert, key = tls.ensure_panel_cert("127.0.0.1")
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


def _browser_context(cadata: str) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cadata=cadata)  # confere nome (SAN) e cadeia, como um navegador
    return ctx


def test_browser_trusting_panel_ca_opens_https(panel_server):
    ctx = _browser_context(tls.PANEL_CA_CERT.read_text())
    for host in ("localhost", "127.0.0.1"):
        with urllib.request.urlopen(f"https://{host}:{panel_server}/", context=ctx, timeout=5) as r:
            assert r.status == 200


def test_browser_with_only_device_ca_refuses_panel(panel_server):
    ctx = _browser_context(tls.ca_pem())
    with pytest.raises(Exception):
        urllib.request.urlopen(f"https://localhost:{panel_server}/", context=ctx, timeout=5)


# ---------------------------------------------------------------- http:// pela rede

@pytest.fixture
def lan_client(client, monkeypatch):
    from app.main import app
    monkeypatch.setattr(env, "FORCE_HTTPS", True)
    return TestClient(app, base_url="http://192.168.0.20:8000", client=("192.168.0.30", 50000),
                      follow_redirects=False)


def test_panel_from_network_redirects_to_https(lan_client):
    r = lan_client.get("/index.html?x=1")
    assert r.status_code == 307
    assert r.headers["location"] == f"https://192.168.0.20:{env.HTTPS_PORT}/index.html?x=1"


def test_api_over_plain_http_from_network_is_refused(lan_client):
    r = lan_client.post("/api/auth/login", json={"username": "admin", "password": "alexaclone"})
    assert r.status_code == 403  # a senha nem chega a ser conferida em texto puro
    assert lan_client.get("/ota/firmware.bin").status_code == 403


def test_certificate_files_still_on_http(lan_client):
    r = lan_client.get("/painel-ca.crt")
    assert r.status_code == 200 and r.headers["content-type"] == "application/x-x509-ca-cert"
    assert r.content == tls.panel_ca_der()
    assert lan_client.get("/device-ca.pem").status_code == 200  # ESP32 no primeiro contato
    page = lan_client.get("/instalar-ca.html")
    assert page.status_code == 200 and tls.panel_ca_fingerprint() in page.text


def test_bad_host_header_not_reflected(lan_client):
    r = lan_client.get("/", headers={"host": "evil.com/\r\nSet-Cookie: x=1"})
    assert r.status_code in (400, 307)
    if r.status_code == 307:
        assert "\n" not in r.headers["location"] and "Set-Cookie" not in r.headers["location"]


def test_localhost_keeps_http(client, monkeypatch):
    from app.main import app
    monkeypatch.setattr(env, "FORCE_HTTPS", True)
    local = TestClient(app, client=("127.0.0.1", 50000), follow_redirects=False)
    assert local.get("/").status_code == 200
    assert local.post("/api/auth/login", json={"username": "x", "password": "y"}).status_code == 401


def test_stolen_panel_ca_cannot_impersonate_internet_sites():
    """Mesmo com a chave da CA do painel, um certificado para um site da internet é recusado."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    from cryptography.x509.verification import PolicyBuilder, Store, VerificationError

    ca_key, ca_cert = tls.ensure_panel_ca()
    now = datetime.datetime.now(datetime.timezone.utc)

    def leaf(name):
        key = ec.generate_private_key(ec.SECP256R1())
        return (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
                .issuer_name(ca_cert.subject).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(hours=1)).not_valid_after(now + datetime.timedelta(days=30))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .sign(ca_key, hashes.SHA256()))

    def verify(name):
        verifier = PolicyBuilder().store(Store([ca_cert])).time(now).build_server_verifier(x509.DNSName(name))
        verifier.verify(leaf(name), [])

    verify("jorge.local")  # rede local: ok
    with pytest.raises(VerificationError):
        verify("www.google.com")
    with pytest.raises(VerificationError):
        verify("banco.com.br")
