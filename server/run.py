"""Inicia o servidor da assistente.

    python run.py

Portas:
- 8443 HTTPS: painel (no celular e em outros PCs). Certificado da "CA do painel", que só vale na rede local;
  instale-a uma vez pelo http://IP-DO-PC:8000/instalar-ca.html.
- 8444 HTTPS/WSS: canal criptografado dos ESP32 (CA dos aparelhos, separada).
- 8000 HTTP: painel só no próprio PC (localhost) e arquivos públicos (certificados, página de instalação).
  Quem abrir pela rede em http:// é mandado para https://.
Para usar um certificado seu no painel, defina PANEL_CERT_FILE e PANEL_KEY_FILE no .env.
"""
import asyncio
import os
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
from app.env import DEVICE_TLS_PORT, DEVICE_TOKEN, HTTP_PORT, HTTPS_PORT, lan_ip  # noqa: E402


async def main():
    from app import auth, tls
    from app.main import app

    own_cert, own_key = os.environ.get("PANEL_CERT_FILE"), os.environ.get("PANEL_KEY_FILE")
    servers = [uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=HTTP_PORT, ws_max_size=4 * 1024 * 1024))]
    # canal criptografado dos ESP32 (wss/https) com o certificado da CA local para o IP atual
    ip = lan_ip()
    dev_cert, dev_key = tls.ensure_device_cert(ip)
    servers.append(uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=DEVICE_TLS_PORT, lifespan="off",
                                                 ssl_certfile=str(dev_cert), ssl_keyfile=str(dev_key),
                                                 ws_max_size=4 * 1024 * 1024)))
    # painel em HTTPS: certificado seu (PANEL_CERT_FILE/PANEL_KEY_FILE) ou o automático da CA do painel
    if own_cert and own_key:
        cert, key = Path(own_cert), Path(own_key)
    else:
        cert, key = tls.ensure_panel_cert(ip)
    servers.append(uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=HTTPS_PORT,
                                                 ssl_certfile=str(cert), ssl_keyfile=str(key),
                                                 lifespan="off")))  # agendador roda só no HTTP

    print("\n======================== Jorge ========================")
    print(f" Painel no PC ........ http://localhost:{HTTP_PORT}")
    print(f" Painel na rede ...... https://{ip}:{HTTPS_PORT}")
    print(f" Instalar certificado  http://{ip}:{HTTP_PORT}/instalar-ca.html  (uma vez em cada celular/PC)")
    print(f" CA do painel ........ {tls.panel_ca_fingerprint()[:47]}…")
    print(f" Servidor p/ ESP32 ... {ip}  (criptografado: wss porta {DEVICE_TLS_PORT})")
    print(f" CA dos aparelhos .... {tls.ca_fingerprint()[:47]}…")
    if auth.using_default_password():
        print(" Login do painel ..... admin / alexaclone  (troque no primeiro acesso)")
    print(f" Configurar ESP32 .... http://localhost:{HTTP_PORT}/configurar.html  (Bluetooth; no celular:"
          f" https://{ip}:{HTTPS_PORT}/configurar.html)")
    print(f" DEVICE_TOKEN ........ {DEVICE_TOKEN}")
    print("=========================================================\n")
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
