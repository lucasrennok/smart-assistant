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

NOT_BEFORE = datetime.datetime(1970, 1, 2, tzinfo=datetime.timezone.utc)
NOT_AFTER = datetime.datetime(2049, 12, 31, tzinfo=datetime.timezone.utc)  # limite do formato UTCTime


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


def ca_pem() -> str:
    ensure_ca()
    return CA_CERT.read_text(encoding="ascii")


def ca_fingerprint() -> str:
    _, cert = ensure_ca()
    return cert.fingerprint(hashes.SHA256()).hex(":").upper()
