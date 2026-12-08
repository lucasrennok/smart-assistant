"""Inicia o servidor da assistente.

    python run.py

HTTP (porta 8000) é usado pelo ESP32 e pelo painel no PC.
Se existir certs/cert.pem + certs/key.pem (gere com scripts/gerar_certificado.py),
também sobe HTTPS (porta 8443) — necessário para usar o microfone do celular no painel.
"""
import asyncio
import socket
import sys
from pathlib import Path

# --background: sem janela (usado ao iniciar com o Windows); a saída vai para data/servidor.log
if "--background" in sys.argv:
    _log = Path(__file__).resolve().parent / "data" / "servidor.log"
    _log.parent.mkdir(exist_ok=True)
    if _log.exists() and _log.stat().st_size > 5_000_000:
        _log.replace(_log.with_suffix(".log.old"))
    sys.stdout = sys.stderr = open(_log, "a", encoding="utf-8", buffering=1)

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parent))
from app.env import ADMIN_TOKEN, DEVICE_TOKEN, HTTP_PORT, HTTPS_PORT, SERVER_DIR  # noqa: E402


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


async def main():
    from app.main import app

    cert = SERVER_DIR / "certs" / "cert.pem"
    key = SERVER_DIR / "certs" / "key.pem"
    servers = [uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=HTTP_PORT, ws_max_size=4 * 1024 * 1024))]
    if cert.exists() and key.exists():
        servers.append(uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=HTTPS_PORT,
                                                     ssl_certfile=str(cert), ssl_keyfile=str(key),
                                                     lifespan="off")))  # agendador roda só no HTTP

    ip = lan_ip()
    print("\n=================== Assistente ESP32 ===================")
    print(f" Painel no PC ........ http://localhost:{HTTP_PORT}")
    print(f" Painel na rede ...... http://{ip}:{HTTP_PORT}")
    if len(servers) > 1:
        print(f" Painel HTTPS (mic) .. https://{ip}:{HTTPS_PORT}")
    print(f" Servidor p/ ESP32 ... {ip}  porta {HTTP_PORT}")
    print(f" ADMIN_TOKEN ......... {ADMIN_TOKEN}")
    print(f" DEVICE_TOKEN ........ {DEVICE_TOKEN}")
    print("=========================================================\n")
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
