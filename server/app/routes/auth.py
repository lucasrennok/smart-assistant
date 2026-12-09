"""Login do painel: entrar, sair, trocar a senha."""
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Request

from .. import auth, env
from ..deps import client_ip, current_user, log, _bearer

router = APIRouter()


class LoginBody(BaseModel):
    username: str
    password: str


class PasswordBody(BaseModel):
    current: str
    new: str
    username: str | None = None


@router.post("/api/auth/login")
def login(body: LoginBody, request: Request):
    ip = client_ip(request)
    if env.is_blocked(ip):
        raise HTTPException(429, "Muitas tentativas erradas. Espere 10 minutos.")
    result = auth.login(body.username, body.password)
    if not result:
        env.register_fail(ip)
        log.warning("Login errado vindo de %s", ip)
        raise HTTPException(401, "Usuário ou senha incorretos")
    env.register_success(ip)
    return result


@router.get("/api/auth/me")
def me(request: Request):
    return current_user(request)


@router.post("/api/auth/logout")
def logout(request: Request):
    token = _bearer(request)
    if token:
        auth.logout(token)
    return {"ok": True}


@router.post("/api/auth/password")
def change_password(body: PasswordBody, request: Request, user: dict = Depends(current_user)):
    # Depends: o login é conferido ANTES de validar o corpo (sem login → 401, nunca 422)
    if not user["id"]:
        raise HTTPException(400, "Entre com usuário e senha para trocar a senha")
    error = auth.change_password(user["id"], body.current, body.new, body.username)
    if error:
        raise HTTPException(400, error)
    auth.end_other_sessions(user["id"], _bearer(request))
    return {"ok": True}
