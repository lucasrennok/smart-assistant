"""Conexão com os ESP32: áudio, palavra de ativação, fim de fala, fala e alarmes."""
import array
import asyncio
import json
import logging
import math
import time

from fastapi import WebSocket

from . import assistant, db, music, services

log = logging.getLogger("assistente")

BYTES_PER_SECOND = services.SAMPLE_RATE * 2
SEND_CHUNK = 4096  # 128 ms de áudio por pacote

# alarmes tocando agora: id -> {label, kind, since}
RINGING: dict[int, dict] = {}


def rms(pcm: bytes) -> float:
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


class Device:
    def __init__(self, ws: WebSocket, device_id: str, fw: str = ""):
        self.ws = ws
        self.id = device_id
        self.fw = fw
        self.ip = ws.client.host if ws.client else ""
        self.connected_at = time.time()
        self.state = "idle"
        self.send_lock = asyncio.Lock()
        self.task: asyncio.Task | None = None
        self.buffer = bytearray()
        self.listen_started = 0.0
        self.speech_started = False
        self.speech_ms = 0.0
        self.silence_ms = 0.0
        self.noise = 150.0
        self.wake_rec = None
        self.wake_phrase = None
        self.last_text = ""
        self.last_reply = ""
        # música
        self.music_title = ""
        self.music_queue: list = []
        self.music_resume = asyncio.Event()
        self.music_resume.set()
        self.music_skip = False

    # ---------- envio ----------
    async def send_json(self, obj: dict):
        async with self.send_lock:
            await self.ws.send_text(json.dumps(obj, ensure_ascii=False))

    async def send_bytes(self, data: bytes):
        async with self.send_lock:
            await self.ws.send_bytes(data)

    def settings(self) -> dict:
        return db.get_device(self.id)

    async def push_config(self):
        cfg = self.settings()
        await self.send_json({"type": "config", "mode": cfg["mode"], "volume": cfg["volume"],
                              "led": cfg["led"], "mic_gain": cfg["mic_gain"], "name": cfg["name"]})

    async def set_state(self, state: str):
        self.state = state
        await self.send_json({"type": "state", "state": state})

    # ---------- escuta ----------
    async def start_listening(self):
        self.buffer.clear()
        self.listen_started = time.time()
        self.speech_started = False
        self.speech_ms = self.silence_ms = 0.0
        await self.set_state("listening")

    def _wake_recognizer(self):
        phrase = (db.get_setting("wake_phrase") or "").strip().lower()
        if not phrase:
            return None
        if self.wake_rec is None or self.wake_phrase != phrase:
            self.wake_phrase = phrase
            self.wake_rec = services.make_recognizer([phrase, "[unk]"])
        return self.wake_rec

    async def feed(self, pcm: bytes):
        if self.state == "listening":
            await self._feed_listening(pcm)
        elif self.state == "idle":
            level = rms(pcm)
            self.noise = self.noise * 0.95 + min(level, 3000) * 0.05
            if self.settings()["mode"] == "wake":
                rec = self._wake_recognizer()
                if rec is None:
                    return
                if rec.AcceptWaveform(pcm):
                    heard = json.loads(rec.Result()).get("text", "")
                else:
                    heard = json.loads(rec.PartialResult()).get("partial", "")
                if self.wake_phrase and self.wake_phrase in heard:
                    rec.Reset()
                    log.info("[%s] palavra de ativação detectada", self.id)
                    await self.start_listening()

    async def _feed_listening(self, pcm: bytes):
        s = db.get_settings()
        self.buffer.extend(pcm)
        dur_ms = len(pcm) / BYTES_PER_SECOND * 1000
        threshold = max(float(s["vad_threshold"]), self.noise * 2.5)
        if rms(pcm) > threshold:
            self.speech_started = True
            self.speech_ms += dur_ms
            self.silence_ms = 0
        elif self.speech_started:
            self.silence_ms += dur_ms
        elapsed = time.time() - self.listen_started
        if self.speech_started and self.silence_ms >= float(s["silence_ms"]):
            await self.finish_listening()
        elif elapsed >= float(s["max_command_s"]):
            await self.finish_listening()
        elif not self.speech_started and elapsed > 6:
            log.info("[%s] ninguém falou, voltando a esperar", self.id)
            await self.set_state("idle")

    async def finish_listening(self):
        pcm = bytes(self.buffer)
        self.buffer.clear()
        await self.set_state("thinking")
        self.run(self._process(pcm))

    async def _process(self, pcm: bytes):
        try:
            text = await services.transcribe(pcm)
            log.info("[%s] ouvi: %r", self.id, text)
            if not text:
                await self.send_json({"type": "no_speech"})
                await self.set_state("idle")
                return
            self.last_text = text
            reply, actions = await assistant.handle_text(text, self.id, source="voz")
            self.last_reply = reply
            if self.task is not asyncio.current_task():
                return  # a ação (ex.: música) já assumiu o aparelho
            if reply:
                await self.speak(reply)
            else:
                await self.set_state("idle")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("[%s] erro no processamento: %s", self.id, exc)
            await self.speak("Desculpe, deu um erro aqui.", fallback_ok=False)

    # ---------- fala ----------
    async def speak(self, text: str, fallback_ok: bool = True):
        try:
            mp3 = await services.tts_mp3(text)
            pcm = await asyncio.to_thread(services.mp3_to_pcm, mp3)
        except Exception as exc:
            log.error("TTS falhou: %s", exc)
            await self.send_json({"type": "beep", "kind": "error"})
            await self.set_state("idle")
            return
        await self.play_pcm(pcm)

    async def play_pcm(self, pcm: bytes):
        await self.set_state("speaking")
        await self.send_json({"type": "audio_start", "rate": services.SAMPLE_RATE, "kind": "voice"})
        try:
            pause = SEND_CHUNK / BYTES_PER_SECOND * 0.7  # um pouco mais rápido que tempo real
            for i in range(0, len(pcm), SEND_CHUNK):
                await self.send_bytes(pcm[i:i + SEND_CHUNK])
                await asyncio.sleep(pause)
        finally:
            await self.send_json({"type": "audio_end"})
            self.state = "idle"
            await self.send_json({"type": "state", "state": "idle"})

    # ---------- música ----------
    async def play_music(self, query: str) -> str | None:
        """Procura e começa a tocar. Retorna mensagem de erro (para falar) ou None."""
        try:
            tracks, origem = await music.resolve(query)
        except RuntimeError as exc:
            return str(exc)
        self.music_queue = tracks
        self.run(self._music_loop(announce=True))
        return None

    async def _music_loop(self, announce: bool):
        try:
            first = True
            while self.music_queue:
                track = self.music_queue.pop(0)
                self.music_title = track.title
                if announce and first:
                    await self.speak(f"Tocando {track.title}.")
                first = False
                await self.stream_music(track)
        finally:
            self.music_title = ""
            self.music_queue = []
            if self.state == "music":
                self.state = "idle"
                try:
                    await self.send_json({"type": "state", "state": "idle"})
                except Exception:
                    pass

    async def stream_music(self, track):
        try:
            proc = await asyncio.to_thread(music.open_decoder, track.source)
        except RuntimeError as exc:
            await self.speak(str(exc))
            return
        bytes_per_s = music.MUSIC_RATE * 2
        chunk = bytes_per_s // 10  # 100 ms
        self.music_skip = False
        self.music_resume.set()
        await self.set_state("music")
        await self.send_json({"type": "audio_start", "rate": music.MUSIC_RATE, "kind": "music"})
        try:
            started, sent = time.monotonic(), 0.0
            while not self.music_skip:
                if not self.music_resume.is_set():
                    await self.send_json({"type": "audio_end"})
                    await self.set_state("paused")
                    await self.music_resume.wait()
                    await self.set_state("music")
                    await self.send_json({"type": "audio_start", "rate": music.MUSIC_RATE, "kind": "music"})
                    started, sent = time.monotonic(), 0.0
                data = await asyncio.to_thread(proc.stdout.read, chunk)
                if not data:
                    break
                await self.send_bytes(data)
                sent += len(data) / bytes_per_s
                ahead = sent - (time.monotonic() - started)
                if ahead > 0.5:  # mantém ~0,5 s de folga no ESP32
                    await asyncio.sleep(ahead - 0.5)
        finally:
            proc.kill()
            try:
                await self.send_json({"type": "audio_end"})
            except Exception:
                pass

    def music_active(self) -> bool:
        return self.state in ("music", "paused") or bool(self.music_title)

    def run(self, coro):
        """Executa uma tarefa (fala, música, processamento), cancelando a anterior."""
        if self.task and not self.task.done() and self.task is not asyncio.current_task():
            self.task.cancel()
        self.task = asyncio.create_task(coro)

    async def stop_activity(self):
        self.music_resume.set()
        if self.task and not self.task.done() and self.task is not asyncio.current_task():
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass
        if self.state != "idle":
            await self.set_state("idle")

    # ---------- mensagens do ESP32 ----------
    async def on_message(self, msg: dict):
        kind = msg.get("type")
        if kind == "button":
            if self.music_active():
                await self.stop_activity()  # para a música e já começa a ouvir
                await self.start_listening()
            elif self.state in ("speaking", "thinking"):
                await self.stop_activity()
            elif self.state == "listening":
                await self.finish_listening()
            else:
                await self.start_listening()
        elif kind == "alarm_stopped":
            alarm_id = msg.get("id")
            info = RINGING.pop(alarm_id, None) if alarm_id is not None else None
            await broadcast({"type": "alarm_stop"}, exclude=self.id)
            if info:
                self.run(self._after_alarm(info))
        elif kind == "stop":
            await self.stop_activity()


    async def _after_alarm(self, info: dict):
        text = alarm_message(info)
        if info.get("kind") == "alarm" and db.get_setting("briefing_on_alarm"):
            try:
                text = await assistant.day_briefing(greet=True)
                if info.get("label"):
                    text += f" Lembrete do alarme: {info['label']}."
            except Exception as exc:
                log.warning("Resumo do dia falhou: %s", exc)
        await self.speak(text)


def alarm_message(info: dict) -> str:
    agora = db.now().strftime("%H:%M")
    from .agenda import spoken_time
    if info.get("kind") == "timer":
        return f"O timer acabou. {info['label']}".strip() if info.get("label") else "O timer acabou."
    base = f"São {spoken_time(agora)}."
    return f"{base} {info['label']}." if info.get("label") else base


# ======================= gerenciador =======================

DEVICES: dict[str, Device] = {}


async def broadcast(obj: dict, exclude: str | None = None):
    for dev in list(DEVICES.values()):
        if dev.id == exclude:
            continue
        try:
            await dev.send_json(obj)
        except Exception:
            pass


async def apply_actions(actions: dict, device_id: str | None) -> str | None:
    """Executa ações no(s) aparelho(s). Pode devolver um texto que substitui a resposta."""
    if not actions:
        return None
    targets = [DEVICES[device_id]] if device_id in DEVICES else list(DEVICES.values())
    override = None
    for dev in targets:
        changes = {}
        if "volume" in actions:
            changes["volume"] = actions["volume"]
        if "volume_delta" in actions:
            changes["volume"] = max(0, min(100, dev.settings()["volume"] + actions["volume_delta"]))
        if changes:
            db.save_device(dev.id, changes)
            await dev.push_config()
    if "volume" in actions and device_id is None and not DEVICES:
        db.update_settings({"default_volume": actions["volume"]})

    if actions.get("stop"):
        for dev in targets:
            if dev.music_active() or dev.state != "listening":
                await dev.stop_activity()

    cmd = actions.get("music")
    if cmd:
        if not targets:
            return "Não tem nenhum alto-falante conectado para tocar música."
        # música toca num aparelho só: o que pediu, ou o primeiro conectado
        dev = targets[0]
        kind = cmd.get("cmd")
        if kind == "play":
            override = await dev.play_music(cmd.get("query", ""))
            if override is None:
                override = ""  # o próprio aparelho anuncia o que vai tocar
        elif kind == "stop":
            await dev.stop_activity()
            override = ""
        elif kind == "pause":
            dev.music_resume.clear()
            override = ""
        elif kind == "resume":
            dev.music_resume.set()
            override = "" if dev.music_active() else "Não tem nenhuma música pausada."
        elif kind == "next":
            if dev.music_queue:
                dev.music_skip = True
                dev.music_resume.set()
                override = ""
            else:
                override = "Não tem próxima música na fila."
        elif kind == "now":
            override = f"Está tocando {dev.music_title}." if dev.music_title else "Não está tocando nada."
    return override


async def ring_alarm(alarm: dict):
    RINGING[alarm["id"]] = {"label": alarm["label"], "kind": alarm["kind"], "since": time.time()}
    targets = [DEVICES[alarm["device_id"]]] if alarm.get("device_id") in DEVICES else list(DEVICES.values())
    for dev in targets:
        if dev.music_active() or dev.state == "speaking":
            await dev.stop_activity()
    msg = {"type": "alarm", "id": alarm["id"], "label": alarm["label"], "kind": alarm["kind"]}
    if alarm.get("device_id") in DEVICES:
        await DEVICES[alarm["device_id"]].send_json(msg)
    else:
        await broadcast(msg)


async def stop_ringing():
    RINGING.clear()
    await broadcast({"type": "alarm_stop"})


async def announce(text: str, device_id: str | None = None):
    targets = [DEVICES[device_id]] if device_id in DEVICES else list(DEVICES.values())
    for dev in targets:
        if dev.state == "idle":
            dev.run(dev.speak(text))


def status_list() -> list:
    result = []
    for cfg in db.list_devices():
        dev = DEVICES.get(cfg["id"])
        cfg["online"] = dev is not None
        if dev:
            cfg.update({"state": dev.state, "ip": dev.ip, "fw": dev.fw, "music": dev.music_title,
                        "last_text": dev.last_text, "last_reply": dev.last_reply})
        result.append(cfg)
    return result
