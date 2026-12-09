"""Backup e restauração pelo painel (sempre com login)."""
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from .. import backup, db
from ..deps import api, log, sync_devices

router = APIRouter()
MAX_UPLOAD = 5 * 1024 * 1024


class ExportBody(BaseModel):
    password: str | None = None


@router.post("/api/backup/export", dependencies=[api])
def export(body: ExportBody):
    """POST (e não GET) para a senha do backup ir no corpo, nunca na URL."""
    try:
        doc = backup.export_backup(body.password or None)
    except backup.BackupError as exc:
        raise HTTPException(400, str(exc)) from None
    name = f"jorge-backup-{db.now():%Y%m%d-%H%M}.json"
    return Response(json.dumps(doc, ensure_ascii=False, indent=1), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/api/backup/restore", dependencies=[api])
async def restore(request: Request):
    raw = await request.body()
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "Arquivo de backup grande demais")
    try:
        body = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "Arquivo de backup ilegível") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "Arquivo de backup ilegível")
    password = body.get("password")
    if password is not None and not isinstance(password, str):
        raise HTTPException(400, "Senha inválida")
    try:
        summary = backup.restore(body.get("backup"), password or None)
    except backup.BackupError as exc:
        raise HTTPException(400, str(exc)) from None
    log.warning("Backup restaurado pelo painel: %s", summary)
    await sync_devices()
    return {"ok": True, "restored": summary}


@router.get("/api/backup/local", dependencies=[api])
def local_backups():
    return backup.list_local()


@router.post("/api/backup/local/{name}/restore", dependencies=[api])
async def restore_local(name: str):
    try:
        summary = backup.restore_local(name)
    except backup.BackupError as exc:
        raise HTTPException(404 if "encontrado" in str(exc) else 400, str(exc)) from None
    log.warning("Backup local %s restaurado: %s", name, summary)
    await sync_devices()
    return {"ok": True, "restored": summary}
