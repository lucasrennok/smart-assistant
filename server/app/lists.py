"""Listas: compras, afazeres e qualquer outra que você criar."""
import re
import unicodedata

from . import db

DEFAULT_LISTS = ["compras", "afazeres"]
ALIASES = {
    "mercado": "compras", "supermercado": "compras", "feira": "compras", "compra": "compras",
    "tarefas": "afazeres", "tarefa": "afazeres", "a fazer": "afazeres", "afazer": "afazeres", "pendencias": "afazeres",
}


def _key(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", text).strip()


def _ensure_defaults():
    for name in DEFAULT_LISTS:
        db.execute("INSERT OR IGNORE INTO lists(name) VALUES(?)", (name,))


_ensure_defaults()


def canonical(name: str) -> str:
    key = _key(name or "afazeres")
    key = re.sub(r"^(lista (de |do |da )?)", "", key).strip()
    return ALIASES.get(key, key) or "afazeres"


def all_lists():
    result = []
    for lst in db.query("SELECT * FROM lists ORDER BY id"):
        lst["items"] = db.query("SELECT * FROM list_items WHERE list_id = ? ORDER BY done, id", (lst["id"],))
        result.append(lst)
    return result


def get_list(name: str, create=False):
    name = canonical(name)
    rows = db.query("SELECT * FROM lists WHERE name = ?", (name,))
    if not rows and create:
        db.execute("INSERT INTO lists(name) VALUES(?)", (name,))
        rows = db.query("SELECT * FROM lists WHERE name = ?", (name,))
    return rows[0] if rows else None


def create_list(name: str):
    return get_list(name, create=True)


def delete_list(list_id: int):
    db.execute("DELETE FROM list_items WHERE list_id = ?", (list_id,))
    db.execute("DELETE FROM lists WHERE id = ?", (list_id,))


def items(name: str, include_done=False):
    lst = get_list(name)
    if not lst:
        return None
    sql = "SELECT * FROM list_items WHERE list_id = ?" + ("" if include_done else " AND done = 0") + " ORDER BY id"
    return db.query(sql, (lst["id"],))


def add_items(name: str, texts: list[str]):
    lst = get_list(name, create=True)
    added = []
    existing = {_key(i["text"]) for i in items(lst["name"]) or []}
    for text in texts:
        text = text.strip(" .,;")
        if not text or _key(text) in existing:
            continue
        db.execute("INSERT INTO list_items(list_id, text, done, created_at) VALUES(?, ?, 0, ?)",
                   (lst["id"], text, db.now().isoformat(timespec="seconds")))
        existing.add(_key(text))
        added.append(text)
    return lst["name"], added


def add_item_by_id(list_id: int, text: str):
    db.execute("INSERT INTO list_items(list_id, text, done, created_at) VALUES(?, ?, 0, ?)",
               (list_id, text.strip(), db.now().isoformat(timespec="seconds")))


def find_item(name: str, text: str):
    target = _key(text)
    for item in items(name, include_done=True) or []:
        key = _key(item["text"])
        if key == target or target in key or key in target:
            return item
    return None


def remove_item(name: str, text: str):
    item = find_item(name, text)
    if item:
        db.execute("DELETE FROM list_items WHERE id = ?", (item["id"],))
    return item


def set_done(item_id: int, done: bool):
    db.execute("UPDATE list_items SET done = ? WHERE id = ?", (int(done), item_id))


def delete_item(item_id: int):
    db.execute("DELETE FROM list_items WHERE id = ?", (item_id,))


def clear(name: str, only_done=False):
    lst = get_list(name)
    if not lst:
        return False
    sql = "DELETE FROM list_items WHERE list_id = ?" + (" AND done = 1" if only_done else "")
    db.execute(sql, (lst["id"],))
    return True


def split_items(text: str) -> list[str]:
    """'leite, ovos e pão' -> ['leite', 'ovos', 'pão']"""
    text = " ".join(text.split())  # junta espaços antes do split (evita regex lento)
    parts = re.split(r",|;| e (?=\S)", text)
    return [p.strip() for p in parts if p.strip()]


def join_spoken(words: list[str]) -> str:
    if not words:
        return ""
    if len(words) == 1:
        return words[0]
    return ", ".join(words[:-1]) + " e " + words[-1]


def describe(name: str, limit=12) -> str:
    lst = get_list(name)
    if not lst:
        return f"Não encontrei a lista {canonical(name)}."
    pending = [i["text"] for i in items(lst["name"])]
    if not pending:
        return f"A lista de {lst['name']} está vazia."
    extra = f" e mais {len(pending) - limit}" if len(pending) > limit else ""
    return f"Na lista de {lst['name']} tem {join_spoken(pending[:limit])}{extra}."
