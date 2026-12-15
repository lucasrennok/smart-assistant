"""Música: encontra o que tocar (pasta local, rádio ou YouTube) e decodifica com ffmpeg.

O áudio é convertido para PCM 16 bits mono 24 kHz e enviado ao ESP32 em tempo real
(veja Device.stream_music em devices.py).
"""
import asyncio
import logging
import random
import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from . import db
from .env import SERVER_DIR

log = logging.getLogger("assistente")
MUSIC_RATE = 24000
AUDIO_EXT = {".mp3", ".flac", ".wav", ".ogg", ".m4a", ".opus", ".aac", ".wma"}


@dataclass
class Track:
    title: str
    source: str          # caminho do arquivo ou URL
    live: bool = False   # rádio (não tem fim)


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def ffmpeg_path() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def music_dir() -> Path:
    path = Path(db.get_setting("music_folder") or "musicas")
    if not path.is_absolute():
        path = SERVER_DIR / path
    path.mkdir(parents=True, exist_ok=True)
    return path


def local_tracks() -> list[Track]:
    root = music_dir()
    files = sorted(p for p in root.rglob("*") if p.suffix.lower() in AUDIO_EXT)
    return [Track(p.stem, str(p)) for p in files]


def radios() -> dict[str, str]:
    result = {}
    for line in (db.get_setting("radios") or "").splitlines():
        if "=" in line:
            name, url = line.split("=", 1)
            if name.strip() and url.strip():
                result[name.strip()] = url.strip()
    return result


def _search_local(query: str) -> list[Track]:
    words = _norm(query).split()
    root = music_dir()
    found = []
    for track in local_tracks():
        haystack = _norm(str(Path(track.source).relative_to(root)))
        if all(w in haystack for w in words):
            found.append(track)
    return found


def _search_youtube(query: str) -> Track | None:
    import yt_dlp
    opts = {"format": "bestaudio/best", "quiet": True, "no_warnings": True, "noplaylist": True,
            "skip_download": True, "default_search": "ytsearch"}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch1:{query}", download=False)
    entries = info.get("entries") or [info]
    if not entries:
        return None
    entry = entries[0]
    return Track(entry.get("title") or query, entry["url"])


async def resolve(query: str) -> tuple[list[Track], str]:
    """Retorna (faixas, de_onde). Lança RuntimeError com mensagem falável."""
    q = _norm(query)
    q = re.sub(r"^(a |o |uma |um )?(musica|musicas|som|cancao|cancoes)( de| do| da| dos| das)?\b", "", q).strip()
    shuffle_words = {"", "minhas", "minhas musicas", "alguma coisa", "algo", "aleatorio", "qualquer coisa",
                     "qualquer uma", "uma musica", "musica"}

    # rádio
    radio_q = re.sub(r"^(a |o )?radio\s*", "", q).strip()
    for name, url in radios().items():
        if radio_q and (radio_q in _norm(name) or _norm(name) in radio_q):
            return [Track(f"rádio {name}", url, live=True)], "rádio"
    if q.startswith("radio") and radio_q not in shuffle_words:
        raise RuntimeError(f"Não achei a rádio {radio_q}. Cadastre em Ajustes, Música.")

    # pasta local
    if q in shuffle_words:
        tracks = local_tracks()
        if not tracks:
            raise RuntimeError("Sua pasta de músicas está vazia. Peça uma música pelo nome.")
        random.shuffle(tracks)
        return tracks, "pasta"
    found = _search_local(q)
    if found:
        return found, "pasta"

    # YouTube
    try:
        track = await asyncio.to_thread(_search_youtube, query)
    except ImportError:
        raise RuntimeError("Para tocar músicas da internet, instale o yt-dlp.")
    except Exception as exc:
        log.warning("yt-dlp falhou: %s", exc)
        raise RuntimeError("Não consegui achar essa música na internet.")
    if not track:
        raise RuntimeError("Não achei essa música.")
    return [track], "youtube"


def open_decoder(source: str) -> subprocess.Popen:
    exe = ffmpeg_path()
    if not exe:
        raise RuntimeError("Não encontrei o ffmpeg. Rode pip install imageio-ffmpeg.")
    args = [exe, "-nostdin", "-loglevel", "error"]
    if source.startswith("http"):
        args += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
    args += ["-i", source, "-vn", "-f", "s16le", "-ac", "1", "-ar", str(MUSIC_RATE), "-"]
    flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    return subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=flags)


def close_decoder(proc: subprocess.Popen) -> None:
    """Encerra o ffmpeg de verdade: mata, fecha o cano e espera sair (senão sobra processo e handle aberto)."""
    try:
        proc.kill()
    except OSError:
        pass
    try:
        if proc.stdout:
            proc.stdout.close()
    except OSError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        log.warning("ffmpeg não fechou em 5 s (pid %s)", proc.pid)


def decode_bytes(data: bytes, rate: int = 16000) -> bytes:
    """Decodifica qualquer áudio (ex.: mensagem de voz .ogg do Telegram) para PCM 16 bits mono."""
    exe = ffmpeg_path()
    if not exe:
        raise RuntimeError("ffmpeg não encontrado")
    flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    proc = subprocess.run([exe, "-nostdin", "-loglevel", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "1",
                           "-ar", str(rate), "pipe:1"], input=data, capture_output=True, timeout=60, creationflags=flags)
    if proc.returncode != 0:
        raise RuntimeError("não consegui decodificar o áudio")
    return proc.stdout
