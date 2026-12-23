"""Serviços externos: IA (LLM), pesquisa na web, reconhecimento de voz (STT) e voz (TTS)."""
import asyncio
import io
import json
import logging
import wave
from pathlib import Path

import httpx

from . import db
from .env import SERVER_DIR

log = logging.getLogger("assistente")
SAMPLE_RATE = 16000


# ======================= IA (API compatível com OpenAI) =======================

def llm_configured() -> bool:
    s = db.get_settings()
    base = s["llm_base_url"] or ""
    local = "localhost" in base or "127.0.0.1" in base
    return bool(base and s["llm_model"] and (s["llm_api_key"] or local))


async def llm_chat(messages: list, tools: list | None = None) -> dict:
    s = db.get_settings()
    payload = {"model": s["llm_model"], "messages": messages, "temperature": 0.4, "max_tokens": 400}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    headers = {"Authorization": f"Bearer {s['llm_api_key'] or 'local'}"}
    url = s["llm_base_url"].rstrip("/") + "/chat/completions"
    async with httpx.AsyncClient(timeout=45) as client:
        resp = await client.post(url, json=payload, headers=headers)
    if resp.status_code >= 400:
        raise RuntimeError(f"IA respondeu {resp.status_code}: {resp.text[:300]}")
    return resp.json()["choices"][0]["message"]


# ======================= Pesquisa na web =======================

def _search_sync(query: str, max_results: int) -> list:
    try:
        from ddgs import DDGS
    except ImportError:
        from duckduckgo_search import DDGS  # nome antigo do pacote
    results = DDGS().text(query, region="br-pt", max_results=max_results)
    return [{"titulo": r.get("title", ""), "resumo": r.get("body", ""), "link": r.get("href", "")}
            for r in results or []]


async def web_search(query: str, max_results: int = 5) -> list:
    try:
        return await asyncio.to_thread(_search_sync, query, max_results)
    except Exception as exc:
        log.warning("Falha na pesquisa: %s", exc)
        return [{"erro": f"pesquisa indisponível: {exc}"}]


# ======================= Reconhecimento de voz =======================

_vosk_model = None
_vosk_error = None
_vosk_path = None


def vosk_model():
    """Carrega o modelo Vosk (de novo, se a pasta mudar nos ajustes). None se não estiver instalado."""
    global _vosk_model, _vosk_error, _vosk_path
    path = Path(db.get_setting("vosk_model_path"))
    if not path.is_absolute():
        path = SERVER_DIR / path
    if _vosk_model is not None and path == _vosk_path:
        return _vosk_model
    _vosk_model, _vosk_path = None, path
    if not path.exists():
        _vosk_error = f"modelo Vosk não encontrado em {path} (rode scripts/baixar_modelo_vosk.py)"
        return None
    try:
        from vosk import Model, SetLogLevel
        SetLogLevel(-1)
        _vosk_model = Model(str(path))
        _vosk_error = None
        log.info("Modelo Vosk carregado: %s", path)
    except Exception:
        log.exception("Erro ao carregar o modelo Vosk de %s", path)
        _vosk_error = "erro ao carregar Vosk (detalhes no log do servidor)"
    return _vosk_model


def vosk_status() -> str | None:
    """None = ok; senão, a mensagem de erro."""
    vosk_model()
    return _vosk_error


def make_recognizer(grammar: list[str] | None = None):
    model = vosk_model()
    if model is None:
        return None
    from vosk import KaldiRecognizer
    if grammar:
        return KaldiRecognizer(model, SAMPLE_RATE, json.dumps(grammar, ensure_ascii=False))
    return KaldiRecognizer(model, SAMPLE_RATE)


def _vosk_transcribe(pcm: bytes) -> str:
    rec = make_recognizer()
    if rec is None:
        raise RuntimeError(_vosk_error or "Vosk indisponível")
    step = 8000
    for i in range(0, len(pcm), step):
        rec.AcceptWaveform(pcm[i:i + step])
    return json.loads(rec.FinalResult()).get("text", "").strip()


def pcm_to_wav(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)
    return buf.getvalue()


async def _api_transcribe(pcm: bytes) -> str:
    s = db.get_settings()
    key = s["stt_api_key"] or s["llm_api_key"]
    url = s["stt_base_url"].rstrip("/") + "/audio/transcriptions"
    files = {"file": ("fala.wav", pcm_to_wav(pcm), "audio/wav")}
    data = {"model": s["stt_model"], "language": "pt", "response_format": "json"}
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(url, files=files, data=data, headers={"Authorization": f"Bearer {key}"})
    if resp.status_code >= 400:
        raise RuntimeError(f"STT respondeu {resp.status_code}: {resp.text[:200]}")
    return resp.json().get("text", "").strip()


async def transcribe(pcm: bytes) -> str:
    if len(pcm) < SAMPLE_RATE * 2 * 0.3:  # menos de 0,3 s
        return ""
    if db.get_setting("stt_engine") == "api":
        return await _api_transcribe(pcm)
    return await asyncio.to_thread(_vosk_transcribe, pcm)


# ======================= Voz (TTS) =======================
# Edge TTS (online, vozes neurais) e Piper (offline). Modo "auto": Edge e, se falhar, Piper.

async def tts_mp3(text: str) -> bytes:
    import edge_tts
    s = db.get_settings()
    communicate = edge_tts.Communicate(text, s["tts_voice"], rate=s["tts_rate"] or "+0%")
    audio = bytearray()
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            audio.extend(chunk["data"])
    if not audio:
        raise RuntimeError("TTS não retornou áudio")
    return bytes(audio)


def to_pcm(audio: bytes) -> bytes:
    """Qualquer MP3/WAV → PCM 16 bits mono 16 kHz."""
    import miniaudio
    decoded = miniaudio.decode(audio, output_format=miniaudio.SampleFormat.SIGNED16,
                               nchannels=1, sample_rate=SAMPLE_RATE)
    return decoded.samples.tobytes()


mp3_to_pcm = to_pcm  # nome antigo

_piper_voice = None
_piper_path = None


def piper_status() -> str | None:
    """None = ok; senão, o motivo."""
    try:
        import piper  # noqa: F401
    except ImportError:
        return "pacote piper-tts não instalado (pip install piper-tts)"
    path = _piper_model_path()
    if not path.exists():
        return f"voz Piper não encontrada em {path} (rode scripts/baixar_voz_piper.py)"
    return None


def _piper_model_path() -> Path:
    path = Path(db.get_setting("piper_model_path"))
    return path if path.is_absolute() else SERVER_DIR / path


def _piper_wav(text: str) -> bytes:
    global _piper_voice, _piper_path
    problem = piper_status()
    if problem:
        raise RuntimeError(problem)
    from piper import PiperVoice
    path = _piper_model_path()
    if _piper_voice is None or _piper_path != path:
        _piper_voice = PiperVoice.load(str(path))
        _piper_path = path
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        if hasattr(_piper_voice, "synthesize_wav"):   # piper-tts >= 1.3
            _piper_voice.synthesize_wav(text, wav)
        else:                                          # versões antigas
            _piper_voice.synthesize(text, wav)
    return buf.getvalue()


async def tts_audio(text: str) -> tuple[bytes, str]:
    """Retorna (áudio, mime) conforme o motor escolhido."""
    engine = db.get_setting("tts_engine") or "auto"
    if engine in ("edge", "auto"):
        try:
            return await tts_mp3(text), "audio/mpeg"
        except Exception as exc:
            if engine == "edge":
                raise
            log.info("Edge TTS indisponível (%s), usando Piper", exc)
    return await asyncio.to_thread(_piper_wav, text), "audio/wav"


async def tts_pcm(text: str) -> bytes:
    """Fala pronta para o ESP32 (PCM 16 kHz)."""
    audio, _ = await tts_audio(text)
    return await asyncio.to_thread(to_pcm, audio)
