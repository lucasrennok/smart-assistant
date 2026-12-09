"""Criptografia entre o servidor e os ESP32 (wss:// e https:// na porta DEVICE_TLS_PORT).

Como funciona:
- O servidor cria uma autoridade certificadora (CA) própria, uma vez, em data/tls/.
- Com ela emite o certificado do servidor para o IP atual do PC (refeito se o IP mudar).
- O ESP32 guarda o certificado da CA (recebido pelo Bluetooth, ou no primeiro contato)
  e só aceita um servidor assinado por ela: um impostor na rede não consegue se passar
  pelo servidor nem ler o áudio, o token ou os comandos.

Detalhes pensados para o ESP32 (mbedTLS 2.x do Arduino core 2):
- Chaves ECDSA P-256: rápidas no ESP32 e com certificado pequeno (cabe em poucas escritas BLE).
- O certificado do servidor tem o IP no CN e NÃO tem SAN: o mbedTLS 2.x só compara nomes DNS
  do SAN e cairia em erro; sem SAN ele compara o CN com o IP usado na conexão.
- Validade a partir de 1970: o ESP32 pode conectar antes de acertar o relógio pela internet.

Painel no navegador (HTTPS na porta HTTPS_PORT):
- Uma SEGUNDA CA, só para navegadores ("Jorge CA do painel"), com restrição de nomes: ela só
  vale para localhost, *.local e IPs de rede local. Instalar essa CA no celular ou no PC é seguro:
  mesmo que alguém roubasse a chave dela, não conseguiria se passar por sites da internet.
- A CA dos aparelhos fica separada e nunca vai para navegadores (o ESP32 ignora restrição de nomes).
- O certificado do painel segue as regras dos navegadores (SAN, até 397 dias) e é refeito
  sozinho quando o IP muda ou faltam menos de 30 dias para vencer.
"""
import datetime
import ipaddress
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from .env import DATA_DIR

TLS_DIR = DATA_DIR / "tls"
CA_KEY = TLS_DIR / "ca.key"
CA_CERT = TLS_DIR / "ca.pem"
DEV_KEY = TLS_DIR / "device-server.key"
DEV_CERT = TLS_DIR / "device-server.pem"
PANEL_CA_KEY = TLS_DIR / "panel-ca.key"
PANEL_CA_CERT = TLS_DIR / "panel-ca.pem"
PANEL_KEY = TLS_DIR / "panel.key"
PANEL_CERT = TLS_DIR / "panel.pem"

# onde a CA do painel pode valer: só a rede local
LOCAL_NETWORKS = ["127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
                  "::1/128", "fc00::/7", "fe80::/10"]
PANEL_DAYS = 397          # limite aceito por Chrome e Safari
PANEL_RENEW_DAYS = 30

NOT_BEFORE = datetime.datetime(1970, 1, 2, tzinfo=datetime.timezone.utc)
NOT_AFTER = datetime.datetime(2049, 12, 31, tzinfo=datetime.timezone.utc)  # limite do formato UTCTime


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _write_key(path: Path, key):
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    try:
        path.chmod(0o600)
    except OSError:
        pass


def ensure_ca():
    TLS_DIR.mkdir(parents=True, exist_ok=True)
    if CA_KEY.exists() and CA_CERT.exists():
        key = serialization.load_pem_private_key(CA_KEY.read_bytes(), password=None)
        return key, x509.load_pem_x509_certificate(CA_CERT.read_bytes())
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Jorge CA local")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(NOT_BEFORE).not_valid_after(NOT_AFTER)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                     data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                     crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    _write_key(CA_KEY, key)
    CA_CERT.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return key, cert


def _cert_ip(path: Path) -> str | None:
    try:
        cert = x509.load_pem_x509_certificate(path.read_bytes())
        return cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value
    except (OSError, ValueError, IndexError):
        return None


def ensure_device_cert(ip: str) -> tuple[Path, Path]:
    """Certificado do servidor para o IP atual, assinado pela CA local. Refaz se o IP mudou."""
    ipaddress.ip_address(ip)  # valida
    ca_key, ca_cert = ensure_ca()
    if DEV_KEY.exists() and DEV_CERT.exists() and _cert_ip(DEV_CERT) == ip:
        return DEV_CERT, DEV_KEY
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, ip)]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(NOT_BEFORE).not_valid_after(NOT_AFTER)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    _write_key(DEV_KEY, key)
    DEV_CERT.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return DEV_CERT, DEV_KEY


# ======================= painel (navegadores) =======================

def _local_only() -> x509.NameConstraints:
    permitted = [x509.DNSName("localhost"), x509.DNSName("local")]  # "local" cobre nome.local
    permitted += [x509.IPAddress(ipaddress.ip_network(net)) for net in LOCAL_NETWORKS]
    return x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None)


def ensure_panel_ca():
    TLS_DIR.mkdir(parents=True, exist_ok=True)
    if PANEL_CA_KEY.exists() and PANEL_CA_CERT.exists():
        key = serialization.load_pem_private_key(PANEL_CA_KEY.read_bytes(), password=None)
        return key, x509.load_pem_x509_certificate(PANEL_CA_CERT.read_bytes())
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Jorge CA do painel (só rede local)")])
    now = _now()
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(NOT_AFTER)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                     data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                     crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(_local_only(), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    _write_key(PANEL_CA_KEY, key)
    PANEL_CA_CERT.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return key, cert


def is_local_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in ipaddress.ip_network(net) for net in LOCAL_NETWORKS)


def _panel_cert_ok(ips: list[str]) -> bool:
    try:
        cert = x509.load_pem_x509_certificate(PANEL_CERT.read_bytes())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        have = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
        left = cert.not_valid_after_utc - _now()
        return have == set(ips) and left > datetime.timedelta(days=PANEL_RENEW_DAYS)
    except (OSError, ValueError, x509.ExtensionNotFound):
        return False


def ensure_panel_cert(ip: str) -> tuple[Path, Path]:
    """Certificado HTTPS do painel para localhost e o IP do PC na rede, assinado pela CA do painel."""
    ips = sorted({"127.0.0.1", ip} if is_local_ip(ip) else {"127.0.0.1"})
    ca_key, ca_cert = ensure_panel_ca()
    if PANEL_KEY.exists() and PANEL_CERT.exists() and _panel_cert_ok(ips):
        return PANEL_CERT, PANEL_KEY
    key = ec.generate_private_key(ec.SECP256R1())
    now = _now()
    names = [x509.DNSName("localhost")] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Jorge painel")]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(hours=1))
        .not_valid_after(now + datetime.timedelta(days=PANEL_DAYS))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                     data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                     crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    _write_key(PANEL_KEY, key)
    PANEL_CERT.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return PANEL_CERT, PANEL_KEY


def panel_ca_der() -> bytes:
    _, cert = ensure_panel_ca()
    return cert.public_bytes(serialization.Encoding.DER)


def panel_ca_fingerprint() -> str:
    _, cert = ensure_panel_ca()
    return cert.fingerprint(hashes.SHA256()).hex(":").upper()


def ca_pem() -> str:
    ensure_ca()
    return CA_CERT.read_text(encoding="ascii")


def ca_fingerprint() -> str:
    _, cert = ensure_ca()
    return cert.fingerprint(hashes.SHA256()).hex(":").upper()
