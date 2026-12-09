"""Painel: status, ajustes, histórico, integrações, tokens e arquivos públicos (CA, página de Bluetooth)."""
from fastapi import APIRouter, HTTPException, Request
import html

from fastapi.responses import FileResponse, HTMLResponse, Response

from .. import agenda, calendario, cronometro, db, devices, env, music, services, telegram_bot, tls
from ..deps import NameBody, api, log, sync_devices
from ..env import SERVER_DIR

router = APIRouter()


@router.get("/api/server-info", dependencies=[api])
def server_info(request: Request):
    """Dados para configurar um ESP32 novo pelo Bluetooth."""
    return {"host": env.lan_ip(), "port": env.HTTP_PORT, "tls_port": env.DEVICE_TLS_PORT,
            "token": env.DEVICE_TOKEN, "ca": tls.ca_pem(), "ca_fingerprint": tls.ca_fingerprint(),
            "panel_https": f"https://{env.lan_ip()}:{env.HTTPS_PORT}"}


@router.get("/device-ca.pem")
def device_ca():
    """Certificado PÚBLICO da CA local (não é segredo). O ESP32 que não recebeu a CA pelo Bluetooth
    baixa daqui no primeiro contato e depois só aceita servidores assinados por ela."""
    return Response(tls.ca_pem(), media_type="application/x-pem-file")


@router.get("/painel-ca.crt")
def panel_ca():
    """CA do painel para instalar no celular/PC. Pública, e só vale para endereços da rede local."""
    return Response(tls.panel_ca_der(), media_type="application/x-x509-ca-cert",
                    headers={"Content-Disposition": 'attachment; filename="jorge-painel-ca.crt"'})


@router.get("/instalar-ca.html", response_class=HTMLResponse)
def install_ca_page():
    """Passo a passo para confiar no HTTPS do painel. Funciona por http:// (ainda sem confiança)."""
    ip = env.lan_ip()
    panel = f"https://{ip}:{env.HTTPS_PORT}"
    finger = html.escape(tls.panel_ca_fingerprint())
    return INSTALL_PAGE.format(panel=html.escape(panel), finger=finger, port=env.HTTPS_PORT)


INSTALL_PAGE = """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Jorge · instalar certificado</title>
<style>body{{font-family:system-ui,sans-serif;max-width:640px;margin:24px auto;padding:0 16px;line-height:1.5;
background:#0f1115;color:#e8e8ea}}a{{color:#7cc4ff}}code{{background:#1c2029;padding:2px 6px;border-radius:6px;
word-break:break-all}}.btn{{display:inline-block;background:#3b82f6;color:#fff;padding:10px 16px;border-radius:10px;
text-decoration:none;font-weight:600}}h2{{margin-top:28px}}.box{{background:#171b23;border:1px solid #2a3040;
border-radius:12px;padding:12px 16px}}</style></head><body>
<h1>🔒 Painel do Jorge em HTTPS</h1>
<p>Para abrir o painel pela rede sem aviso de segurança (e para o microfone e o Bluetooth funcionarem no
celular), instale uma vez o certificado do Jorge neste aparelho.</p>
<div class="box">Ele <b>só vale para a sua rede local</b> (localhost, nomes .local e IPs como 192.168.x.x):
não dá para usá-lo para imitar sites da internet.</div>
<p><a class="btn" href="/painel-ca.crt">⬇ Baixar certificado</a></p>
<p><b>Confira</b> se a impressão digital abaixo é igual à mostrada na janela do servidor no PC
(linha "CA do painel"). Se for diferente, não instale.</p>
<p><code>{finger}</code></p>
<h2>Android</h2>
<ol><li>Toque em <b>Baixar certificado</b>.</li>
<li>Configurações → Segurança → Mais configurações → Criptografia e credenciais → <b>Instalar um certificado</b>
→ <b>Certificado de CA</b> (o nome do menu muda um pouco entre marcas).</li>
<li>Toque em "Instalar assim mesmo" e escolha <code>jorge-painel-ca.crt</code>.</li></ol>
<h2>iPhone / iPad</h2>
<ol><li>Abra esta página no <b>Safari</b> e toque em <b>Baixar certificado</b> → Permitir.</li>
<li>Ajustes → <b>Perfil Transferido</b> → Instalar.</li>
<li>Ajustes → Geral → Sobre → <b>Ajustes de Confiança de Certificados</b> → ligue "Jorge CA do painel".</li></ol>
<h2>Windows</h2>
<ol><li>Baixe e dê dois cliques em <code>jorge-painel-ca.crt</code> → <b>Instalar Certificado</b>.</li>
<li>Escolha <b>Usuário Atual</b> → "Colocar todos os certificados no repositório a seguir" →
<b>Autoridades de Certificação Raiz Confiáveis</b> → Concluir.</li>
<li>Feche e abra o navegador de novo. (O Firefox usa a lista dele: Configurações → Privacidade e Segurança →
Certificados → Autoridades → Importar.)</li></ol>
<h2>Pronto</h2>
<p>Abra <a href="{panel}">{panel}</a>. A configuração do ESP32 pelo Bluetooth fica em
<a href="{panel}/configurar.html">{panel}/configurar.html</a> (Chrome no Android, ou Chrome/Edge no PC).</p>
<p style="color:#9aa3b2;font-size:.9rem">Se o IP do PC mudar, não precisa instalar de novo: o servidor refaz o
certificado do site sozinho, assinado pelo mesmo certificado do Jorge.</p>
</body></html>"""


@router.get("/configurar.html")
def setup_page():
    """Página de configuração por Bluetooth (o mesmo arquivo pode ir para o GitHub Pages)."""
    return FileResponse(SERVER_DIR.parent / "docs" / "configurar.html", media_type="text/html")


@router.get("/api/status", dependencies=[api])
def status():
    return {
        "time": db.now().isoformat(timespec="seconds"),
        "devices": devices.status_list(),
        "ringing": [{"id": k, **v} for k, v in devices.RINGING.items()],
        "llm_configured": services.llm_configured(),
        "vosk_error": services.vosk_status(),
        "stt_engine": db.get_setting("stt_engine"),
        "next_alarms": [{**a, "descricao": agenda.describe_alarm(a)} for a in agenda.list_alarms(True)[:3]],
        "calendar": "google" if calendario.using_google() else "local",
        "stopwatch": {"running": cronometro.running(), "elapsed": round(cronometro.elapsed())},
        "ffmpeg": bool(music.ffmpeg_path()),
    }


@router.get("/api/settings", dependencies=[api])
def get_settings():
    return db.public_settings()


@router.put("/api/settings", dependencies=[api])
async def put_settings(body: dict):
    db.update_settings(body)
    applied = await sync_devices()
    return {**db.public_settings(), "_applied_to": applied}


@router.post("/api/llm/test", dependencies=[api])
async def test_llm():
    if not services.llm_configured():
        raise HTTPException(400, "Configure URL, modelo e chave da IA primeiro")
    try:
        msg = await services.llm_chat([{"role": "user", "content": "Responda só: funcionando"}])
        return {"ok": True, "reply": msg.get("content")}
    except Exception as exc:
        raise HTTPException(502, str(exc))


@router.get("/api/history", dependencies=[api])
def history(limit: int = 50):
    return db.query("SELECT * FROM history ORDER BY id DESC LIMIT ?", (limit,))


@router.delete("/api/history", dependencies=[api])
def clear_history():
    db.execute("DELETE FROM history")
    return {"ok": True}


@router.get("/api/integrations", dependencies=[api])
def integrations():
    return {"telegram": telegram_bot.status(), "piper": services.piper_status(),
            "ffmpeg": bool(music.ffmpeg_path())}


@router.post("/api/tokens/rotate", dependencies=[api])
async def rotate_token(body: NameBody):
    if body.name not in ("ADMIN_TOKEN", "DEVICE_TOKEN"):
        raise HTTPException(400, "Use ADMIN_TOKEN ou DEVICE_TOKEN")
    new = env.rotate(body.name)
    if body.name == "DEVICE_TOKEN":
        for dev in list(devices.DEVICES.values()):
            await dev.send_json({"type": "set_token", "token": new})
    log.info("%s trocado pelo painel", body.name)
    return {"name": body.name, "token": new}
