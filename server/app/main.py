"""Servidor do Jorge: cria o app, liga o agendador e o Telegram, cabeçalhos de segurança e as rotas.

As rotas ficam em app/routes/ (uma por assunto) e o agendador em app/scheduler.py.
"""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
import re

from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import env, services, telegram_bot
from .env import SERVER_DIR
from .scheduler import scheduler_loop

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("assistente")


@asynccontextmanager
async def lifespan(app: FastAPI):
    asyncio.get_running_loop().run_in_executor(None, services.vosk_model)  # pré-carrega
    tasks = [asyncio.create_task(scheduler_loop()), asyncio.create_task(telegram_bot.run())]
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(title="Jorge", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=(self), bluetooth=(self)",
    # blob: para o microfone (AudioWorklet), data: para tocar a resposta falada
    "Content-Security-Policy": ("default-src 'self'; script-src 'self' 'unsafe-inline' blob:; "
                                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' data:; "
                                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"),
}


# o que pode ser pedido por http:// a partir da rede: o necessário para confiar no https
HTTP_ALLOWED = {"/device-ca.pem", "/painel-ca.crt", "/instalar-ca.html"}
HOST_RE = re.compile(r"^[A-Za-z0-9.\-]{1,253}$|^\[[0-9A-Fa-f:.]{2,45}\]$")


def _loopback(request: Request) -> bool:
    host = request.client.host if request.client else ""
    return host == "::1" or host.startswith("127.") or host == "localhost"


def _plain_http_from_network(request: Request):
    """Painel aberto por http:// de outro aparelho: senha e sessão iriam em texto puro pela rede."""
    if not env.FORCE_HTTPS or request.url.scheme != "http" or _loopback(request):
        return None
    path = request.url.path
    if path in HTTP_ALLOWED:
        return None
    if path.startswith("/api/") or path.startswith("/ota/"):
        return JSONResponse({"detail": f"Use o painel em https:// (porta {env.HTTPS_PORT})"}, status_code=403)
    host = (request.headers.get("host") or "").rsplit(":", 1)[0] if not (request.headers.get("host") or "").startswith("[") \
        else (request.headers.get("host") or "").split("]")[0] + "]"
    if not HOST_RE.match(host):
        return JSONResponse({"detail": "Host inválido"}, status_code=400)
    query = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(f"https://{host}:{env.HTTPS_PORT}{path}{query}", status_code=307)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = _plain_http_from_network(request) or await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# ======================= rotas =======================

from .routes import agenda as agenda_routes  # noqa: E402
from .routes import assistant as assistant_routes  # noqa: E402
from .routes import auth as auth_routes  # noqa: E402
from .routes import backup as backup_routes  # noqa: E402
from .routes import devices as device_routes  # noqa: E402
from .routes import lists as list_routes  # noqa: E402
from .routes import panel as panel_routes  # noqa: E402

for module in (auth_routes, panel_routes, assistant_routes, agenda_routes, list_routes, device_routes, backup_routes):
    app.include_router(module.router)


@app.exception_handler(HTTPException)
async def http_error(_, exc: HTTPException):
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


# painel web (PWA) — por último, para não esconder as rotas da API
app.mount("/", StaticFiles(directory=SERVER_DIR / "web", html=True), name="web")
