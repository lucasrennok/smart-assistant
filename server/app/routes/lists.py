"""Listas (compras, afazeres...) e notas."""
from fastapi import APIRouter, HTTPException

from .. import db, lists, notes
from ..deps import NameBody, api

router = APIRouter()


@router.get("/api/lists", dependencies=[api])
def get_lists():
    return lists.all_lists()


@router.post("/api/lists", dependencies=[api])
def create_list(body: NameBody):
    if not body.name.strip():
        raise HTTPException(400, "Nome vazio")
    return lists.create_list(body.name)


@router.delete("/api/lists/{list_id}", dependencies=[api])
def delete_list(list_id: int):
    lists.delete_list(list_id)
    return {"ok": True}


@router.post("/api/lists/{list_id}/items", dependencies=[api])
def add_list_item(list_id: int, body: NameBody):
    for text in lists.split_items(body.name) if body.split else [body.name]:
        lists.add_item_by_id(list_id, text)
    return {"ok": True}


@router.post("/api/lists/{list_id}/clear_done", dependencies=[api])
def clear_done(list_id: int):
    db.execute("DELETE FROM list_items WHERE list_id = ? AND done = 1", (list_id,))
    return {"ok": True}


@router.put("/api/items/{item_id}", dependencies=[api])
def update_item(item_id: int, body: dict):
    lists.set_done(item_id, bool(body.get("done")))
    return {"ok": True}


@router.delete("/api/items/{item_id}", dependencies=[api])
def delete_item(item_id: int):
    lists.delete_item(item_id)
    return {"ok": True}


@router.get("/api/notes", dependencies=[api])
def get_notes():
    return notes.all_notes()


@router.post("/api/notes", dependencies=[api])
def add_note(body: NameBody):
    if not body.name.strip():
        raise HTTPException(400, "Nota vazia")
    return notes.add(body.name)


@router.delete("/api/notes/{note_id}", dependencies=[api])
def delete_note(note_id: int):
    notes.delete(note_id)
    return {"ok": True}
