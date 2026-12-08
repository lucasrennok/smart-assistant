"""Inicia o servidor da assistente.

    python run.py

HTTP (porta 8000) é usado pelo ESP32 e pelo painel no PC.
Se existir certs/cert.pem + certs/key.pem (gere com scripts/gerar_certificado.py),
também sobe HTTPS (porta 8443) — necessário para usar o microfone do celular no painel.
"""
import asyncio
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
from app.env import DEVICE_TLS_PORT, DEVICE_TOKEN, HTTP_PORT, HTTPS_PORT, SERVER_DIR, lan_ip  # noqa: E402


async def main():
    from app import auth, tls
    from app.main import app

    cert = SERVER_DIR / "certs" / "cert.pem"
    key = SERVER_DIR / "certs" / "key.pem"
    servers = [uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=HTTP_PORT, ws_max_size=4 * 1024 * 1024))]
    # canal criptografado dos ESP32 (wss/https) com o certificado da CA local para o IP atual
    ip = lan_ip()
    dev_cert, dev_key = tls.ensure_device_cert(ip)
    servers.append(uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=DEVICE_TLS_PORT, lifespan="off",
                                                 ssl_certfile=str(dev_cert), ssl_keyfile=str(dev_key),
                                                 ws_max_size=4 * 1024 * 1024)))
    if cert.exists() and key.exists():
        servers.append(uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=HTTPS_PORT,
                                                     ssl_certfile=str(cert), ssl_keyfile=str(key),
                                                     lifespan="off")))  # agendador roda só no HTTP

    print("\n======================== Jorge ========================")
    print(f" Painel no PC ........ http://localhost:{HTTP_PORT}")
    print(f" Painel na rede ...... http://{ip}:{HTTP_PORT}")
    if len(servers) > 2:
        print(f" Painel HTTPS (mic) .. https://{ip}:{HTTPS_PORT}")
    print(f" Servidor p/ ESP32 ... {ip}  (criptografado: wss porta {DEVICE_TLS_PORT})")
    print(f" CA dos aparelhos .... {tls.ca_fingerprint()[:47]}…")
    if auth.using_default_password():
        print(" Login do painel ..... admin / alexaclone  (troque no primeiro acesso)")
    print(f" Configurar ESP32 .... http://localhost:{HTTP_PORT}/configurar.html  (Bluetooth)")
    print(f" DEVICE_TOKEN ........ {DEVICE_TOKEN}")
    print("=========================================================\n")
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
