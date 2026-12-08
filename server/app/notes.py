"""Notas rápidas: "lembra que a vaga do carro é a 32" → "onde parei o carro?"."""
import re
import unicodedata

from . import db

STOPWORDS = set("""a o as os um uma de da do das dos e em no na nos nas que eu meu minha meus minhas
voce seu sua e é foi ta esta onde qual quais quando quem como pra para por com se ja la aqui isso
isto essa esse lembra lembrar sabe disse falei""".split())


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", " ", text)


def _words(text: str) -> set[str]:
    words = set()
    for w in _norm(text).split():
        if w in STOPWORDS or len(w) < 2:
            continue
        words.add(w[:-1] if len(w) > 4 and w.endswith("s") else w)
    return words


def all_notes():
    return db.query("SELECT * FROM notes ORDER BY id DESC")


def add(text: str):
    text = text.strip().rstrip(".")
    note_id = db.execute("INSERT INTO notes(text, created_at) VALUES(?, ?)",
                         (text, db.now().isoformat(timespec="seconds")))
    return {"id": note_id, "text": text}


def delete(note_id: int):
    db.execute("DELETE FROM notes WHERE id = ?", (note_id,))


def search(question: str, minimum: int = 1):
    """Notas ordenadas por palavras em comum com a pergunta."""
    q = _words(question)
    scored = []
    for note in all_notes():
        score = len(q & _words(note["text"]))
        if score >= minimum:
            scored.append((score, note))
    scored.sort(key=lambda x: (-x[0], -x[1]["id"]))
    return [n for _, n in scored]


def forget(text: str):
    found = search(text, minimum=1)
    if found:
        delete(found[0]["id"])
        return found[0]
    return None


def for_prompt(limit: int = 30) -> str:
    notes = all_notes()[:limit]
    if not notes:
        return ""
    return "Coisas que o usuário pediu para você lembrar: " + "; ".join(n["text"] for n in notes) + ". "
