"""`hal serve`: the daemon.

- Control: JSON lines on a Unix socket (from launchd, or bound here).
- The process stays up while any client is connected, then exits HAL_IDLE_MINUTES after
  the last one left. Voice and Whisper each unload after HAL_MODEL_IDLE_MINUTES unused.
- Speech is a FIFO queue; each utterance streams sentence by sentence to the phone,
  or to the Mac speakers when no phone is connected (target auto).
"""
import asyncio
import contextlib
import ctypes
import fcntl
import itertools
import json
import logging
import os
import signal
import socket
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import config, hum, phone as ph
from .ears import Ears
from .voice import RATE, Voice, chunks

log = logging.getLogger("hal")


@dataclass
class Utt:
    id: int
    text: str
    session: str
    target: str
    pcm: np.ndarray | None = None     # pre-rendered 24 kHz mono, no TTS
    done: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())
    cancelled: bool = False

    def finish(self, outcome: str, **extra) -> None:
        if not self.done.done():
            self.done.set_result({"event": outcome, **extra})


class Daemon:
    def __init__(self) -> None:
        s = config.settings()
        self.idle = float(s["HAL_IDLE_MINUTES"]) * 60
        self.model_idle = float(s["HAL_MODEL_IDLE_MINUTES"]) * 60
        self.port = int(s["HAL_PORT"])
        self.started = time.monotonic()
        self.clients = 0
        self.last_client = time.monotonic()
        self.voice, self.ears = Voice(), Ears()
        self.voice_exec = ThreadPoolExecutor(1, thread_name_prefix="voice")
        self.ears_exec = ThreadPoolExecutor(1, thread_name_prefix="ears")
        self.voice_used = self.ears_used = time.monotonic()
        self.ids = itertools.count(1)
        self.queue: asyncio.Queue[Utt] = asyncio.Queue()
        self.current: Utt | None = None
        self._stop_current = asyncio.Event()
        self.floor: str | None = None
        self.listeners: dict[str, list[asyncio.Future]] = {}
        self.inbox: dict[str, list[str]] = {}
        self.ask: asyncio.Future | None = None
        self.mic = bytearray()
        self.mic_open = False
        self.ears_open = False     # last value told to the phone: is anyone listening?
        self.played: dict[int, asyncio.Future] = {}
        self.hum_task: asyncio.Task | None = None
        self.hum_fade = asyncio.Event()
        self.phone = ph.PhoneLink(self.on_phone_frame)
        self.phone.on_connect = self.on_phone_connect
        self.adb = ph.AdbWatcher(self.port)
        self.afplay: asyncio.subprocess.Process | None = None

    # ---------------------------------------------------------------- lifecycle

    async def run(self, ctl: socket.socket) -> None:
        loop = asyncio.get_running_loop()
        self.exit = loop.create_future()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, lambda: self.exit.done() or self.exit.set_result(None))
        ctl_srv = await asyncio.start_unix_server(self.on_client, sock=ctl)
        phone_srv = await asyncio.start_server(self.phone.handle, host="0.0.0.0", port=self.port)
        dns_sd = await ph.advertise(self.port)
        tasks = [asyncio.create_task(c) for c in (self.speaker(), self.janitor(), self.adb.run())]
        log.info("ready (control %s, phone port %d)", config.SOCKET, self.port)
        try:
            await self.exit
        finally:
            log.info("shutting down")
            if self.afplay and self.afplay.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    self.afplay.terminate()
            for t in tasks:
                t.cancel()
            if self.phone.connected:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.phone.send(ph.STATE, {"state": "gone"}), timeout=1)
            with contextlib.suppress(ProcessLookupError):
                dns_sd.terminate()
            ctl_srv.close()
            phone_srv.close()
            self.voice_exec.shutdown(wait=False, cancel_futures=True)
            self.ears_exec.shutdown(wait=False, cancel_futures=True)

    async def janitor(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            await asyncio.sleep(10)
            now = time.monotonic()
            busy = self.clients or self.current or not self.queue.empty()
            if busy:
                self.last_client = now
            elif now - self.last_client > self.idle:
                log.info("idle for %.0f min, exiting", self.idle / 60)
                self.exit.set_result(None)
                return
            if self.voice.loaded and not self.current and now - self.voice_used > self.model_idle:
                loop.run_in_executor(self.voice_exec, self.voice.unload)
            if self.ears.loaded and now - self.ears_used > self.model_idle:
                loop.run_in_executor(self.ears_exec, self.ears.unload)

    def warm_voice(self) -> None:
        self.voice_used = time.monotonic()
        if not self.voice.loaded:
            asyncio.get_running_loop().run_in_executor(self.voice_exec, self.voice.load)

    async def update_ears(self, force: bool = False) -> None:
        """Hands-free mode only opens the phone's microphone while someone can hear it."""
        open_ = bool(self.ask and not self.ask.done()) or any(self.listeners.values())
        if open_ != self.ears_open or force:
            self.ears_open = open_
            await self.phone.send(ph.EARS, {"open": open_})

    # ---------------------------------------------------------------- control clients

    async def on_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.clients += 1
        self.last_client = time.monotonic()

        async def emit(ev: dict, final: bool = False) -> None:
            writer.write((json.dumps({**ev, "final": final}) + "\n").encode())
            await writer.drain()

        try:
            req = json.loads(await reader.readline())
            op = req.get("op")
            handler = getattr(self, f"op_{op}", None)
            if handler is None:
                await emit({"event": "error", "error": f"unknown op {op!r}"}, final=True)
                return
            # the client hanging up (EOF) cancels a blocking request
            hangup = asyncio.create_task(reader.read())
            work = asyncio.create_task(handler(req, emit))
            done, _ = await asyncio.wait({work, hangup}, return_when=asyncio.FIRST_COMPLETED)
            if work in done:
                hangup.cancel()
                await emit(work.result(), final=True)
            else:
                work.cancel()
        except Exception as exc:
            log.exception("request failed")
            with contextlib.suppress(Exception):
                await emit({"event": "error", "error": repr(exc)}, final=True)
        finally:
            self.clients -= 1
            self.last_client = time.monotonic()
            writer.close()

    async def op_say(self, req: dict, emit) -> dict:
        if req.get("interrupt"):
            await self.interrupt()
        if req.get("target") == "phone" and not await self.wait_phone():
            return {"event": "error", "error": "phone not connected", "code": "no_phone"}
        utt = Utt(next(self.ids), req["text"], req.get("session") or "?", req.get("target", "auto"))
        self.warm_voice()
        return await self.enqueue(utt, req.get("bg", False))

    async def enqueue(self, utt: Utt, background: bool = False) -> dict:
        await self.queue.put(utt)
        if background:
            return {"event": "queued", "id": utt.id}
        try:
            return await asyncio.shield(utt.done)
        except asyncio.CancelledError:   # client hung up: drop this utterance
            await self.cancel(utt)
            raise

    async def op_play(self, req: dict, emit) -> dict:
        """Play audio files (WAV/MP3/...) through the normal channel, no TTS."""
        import soundfile as sf
        from scipy.signal import resample_poly
        parts = []
        for f in req["files"]:
            data, rate = sf.read(f, dtype="float32", always_2d=False)
            if data.ndim > 1:
                data = data.mean(axis=1)
            if rate != RATE:
                data = resample_poly(data, RATE, rate)
            parts.append(data)
        wav = np.concatenate(parts) if parts else np.zeros(0, np.float32)
        peak = float(np.max(np.abs(wav))) if wav.size else 0.0
        if peak > 0:
            wav = wav / peak * 0.9
        pcm = (np.clip(wav, -1, 1) * 32767).astype(np.int16)
        utt = Utt(next(self.ids), " ".join(Path(f).name for f in req["files"]),
                  req.get("session") or "?", req.get("target", "auto"), pcm=pcm)
        return await self.enqueue(utt, req.get("bg", False))

    async def op_hum(self, req: dict, emit) -> dict:
        pcm = await asyncio.to_thread(hum.preview)
        return await self.enqueue(Utt(next(self.ids), "", self.floor or "podbay", "phone", pcm=pcm))

    async def op_ask(self, req: dict, emit) -> dict:
        if not await self.wait_phone():
            return {"event": "error", "error": "phone not connected: Hal needs its ears", "code": "no_phone"}
        session = req.get("session") or "?"
        if req.get("text"):
            res = await self.op_say({**req, "target": "phone", "bg": False}, emit)
            # tapping to talk while Hal is still asking cuts the question short: that's the answer starting
            if res["event"] != "done" and not (res["event"] == "interrupted" and self.mic_open):
                return res
        self.floor = session
        await self.phone.send(ph.FLOOR, {"session": session})
        if self.ask and not self.ask.done():
            self.ask.cancel()
        self.ask = asyncio.get_running_loop().create_future()
        await self.phone.send(ph.STATE, {"state": "awaiting"})
        await self.update_ears()
        try:
            text = await asyncio.wait_for(asyncio.shield(self.ask), req.get("timeout") or None)
            return {"event": "answer", "text": text}
        except asyncio.TimeoutError:
            return {"event": "timeout"}
        finally:
            self.ask = None
            await self.phone.send(ph.STATE, {"state": "idle"})
            await self.update_ears()

    async def op_listen(self, req: dict, emit) -> dict:
        session = req.get("session") or "?"
        self.inbox.setdefault(session, [])
        if self.inbox[session]:
            return {"event": "utterance", "text": self.inbox[session].pop(0)}
        if self.floor is None:
            self.floor = session
            await self.phone.send(ph.FLOOR, {"session": session})
        fut = asyncio.get_running_loop().create_future()
        self.listeners.setdefault(session, []).append(fut)
        await self.update_ears()
        try:
            text = await asyncio.wait_for(fut, req.get("timeout") or None)
            return {"event": "utterance", "text": text}
        except asyncio.TimeoutError:
            return {"event": "timeout"}
        finally:
            with contextlib.suppress(ValueError):
                self.listeners[session].remove(fut)
            # a session in Hal mode restarts `hal listen` right away: don't flap the phone's mic
            await asyncio.sleep(0)
            asyncio.get_running_loop().call_later(3, lambda: asyncio.ensure_future(self.update_ears()))

    async def op_render(self, req: dict, emit) -> dict:
        import numpy as np
        import soundfile as sf
        loop = asyncio.get_running_loop()
        self.voice_used = time.monotonic()
        for txt, out in req["pairs"]:
            text = Path(txt).read_text(encoding="utf-8")
            parts = [await loop.run_in_executor(self.voice_exec, self.voice.render, t)
                     for t in chunks(text)]  # same chunks as say: shared cache
            pcm = np.concatenate(parts) if parts else np.zeros(0, np.int16)
            await loop.run_in_executor(None, lambda: sf.write(out, pcm, RATE, subtype="PCM_16"))
            self.voice_used = time.monotonic()
        return {"event": "done"}

    async def op_warm(self, req: dict, emit) -> dict:
        self.warm_voice()
        return {"event": "done"}

    async def op_stop(self, req: dict, emit) -> dict:
        await self.interrupt()
        await self.phone.send(ph.STATE, {"state": "awaiting" if self.ask else "idle"})
        return {"event": "done"}

    async def op_status(self, req: dict, emit) -> dict:
        return {"event": "status", "pid": os.getpid(), "uptime_s": round(time.monotonic() - self.started),
                "clients": self.clients - 1, "voice": self.voice.engine or "unloaded",
                "ears": "loaded" if self.ears.loaded else "unloaded",
                "phone": f"{self.phone.device} via {self.phone.via}" if self.phone.connected else "not connected",
                "usb_devices": sorted(self.adb.devices), "speaking": self.current.text[:60] if self.current else None,
                "queued": self.queue.qsize(), "floor": self.floor,
                "listening": sorted(s for s, f in self.listeners.items() if f)}

    # ---------------------------------------------------------------- speaking

    async def wait_phone(self, seconds: float = 4) -> bool:
        """A freshly started daemon or a USB phone gets a moment to (re)connect."""
        if self.phone.connected:
            return True
        if not (self.adb.devices or time.monotonic() - self.started < 10):
            return False
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not self.phone.connected:
            await asyncio.sleep(0.1)
        return self.phone.connected

    async def speaker(self) -> None:
        while True:
            utt = await self.queue.get()
            if utt.cancelled:
                continue
            self.current = utt
            self._stop_current.clear()
            try:
                await self.speak(utt)
            except Exception as exc:
                log.exception("speaking failed")
                await self.hum_stop()
                await self.phone.send(ph.STATE, {"state": "idle"})
                utt.finish("error", error=repr(exc))
            finally:
                self.current = None
                self.voice_used = time.monotonic()

    async def speak(self, utt: Utt) -> None:
        loop = asyncio.get_running_loop()
        to_phone = utt.target != "mac" and await self.wait_phone()
        if utt.target == "phone" and not to_phone:
            return utt.finish("error", error="phone not connected", code="no_phone")
        if self.floor != utt.session:
            self.floor = utt.session
            await self.phone.send(ph.FLOOR, {"session": utt.session})
        # submit every chunk now: the single voice thread renders them in order,
        # so chunk n+1 renders while chunk n plays
        if utt.pcm is not None:
            texts = [utt.text]
            ready = loop.create_future()
            ready.set_result(utt.pcm)
            renders = [ready]
        else:
            texts = chunks(utt.text)
            renders = [loop.run_in_executor(self.voice_exec, self.voice.render, t) for t in texts]
        if to_phone:
            if utt.pcm is None and not self.voice.loaded:
                await self.phone.send(ph.STATE, {"state": "thinking"})
            await self.phone.send(ph.WAKE)
            played = self.played[utt.id] = loop.create_future()
        try:
            for index, (text, fut) in enumerate(zip(texts, renders)):
                pcm = await self._unless_stopped(fut)
                if pcm is None:
                    break
                if index == 0:
                    # UTT_START cools the lens. Stay orange through voice synthesis.
                    await self.hum_stop(fade=True)
                    if self._stop_current.is_set():
                        break
                    if to_phone:
                        await self.phone.send(ph.UTT_START, {"id": utt.id, "rate": RATE})
                    else:
                        await self.phone.send(ph.STATE, {"state": "idle"})
                if to_phone:
                    if text:
                        await self.phone.send(ph.SENTENCE, {"id": utt.id, "text": text})
                    if not await self.phone.send_pcm(pcm.tobytes()):
                        return utt.finish("interrupted", reason="phone disconnected")
                else:
                    await self.play_local(pcm)
                if self._stop_current.is_set():
                    break
            if to_phone and not self._stop_current.is_set():
                await self.phone.send(ph.UTT_END, {"id": utt.id})
                if not await self._unless_stopped(played, disconnect_ends=True):
                    return utt.finish("interrupted")
        finally:
            for f in renders:
                f.cancel()
            self.played.pop(utt.id, None)
        utt.finish("interrupted" if self._stop_current.is_set() else "done")

    async def _unless_stopped(self, fut, disconnect_ends: bool = False):
        """fut's result, or None once Hal is told to stop (or the phone goes away)."""
        fut = asyncio.ensure_future(fut)
        helpers = {asyncio.create_task(self._stop_current.wait())}
        if disconnect_ends:
            helpers.add(asyncio.create_task(self._phone_gone()))
        await asyncio.wait(helpers | {fut}, return_when=asyncio.FIRST_COMPLETED)
        for h in helpers:
            h.cancel()
        if self._stop_current.is_set() or not fut.done() or fut.cancelled():
            return None
        if fut.exception():
            raise fut.exception()
        return fut.result()

    async def _phone_gone(self) -> None:
        while self.phone.connected:
            await asyncio.sleep(0.5)

    async def play_local(self, pcm) -> None:
        import soundfile as sf
        with tempfile.NamedTemporaryFile(suffix=".wav") as f:
            sf.write(f.name, pcm, RATE, subtype="PCM_16")
            self.afplay = await asyncio.create_subprocess_exec("/usr/bin/afplay", f.name)
            try:
                await self.afplay.wait()
            finally:
                self.afplay = None

    async def cancel(self, utt: Utt) -> None:
        utt.cancelled = True
        if self.current is utt:
            await self.stop_current()
        utt.finish("interrupted")

    async def stop_current(self) -> None:
        self._stop_current.set()
        await self.hum_stop()
        if self.afplay and self.afplay.returncode is None:
            self.afplay.terminate()
        await self.phone.send(ph.STOP)
        await self.phone.send(ph.STATE, {"state": "idle"})

    async def interrupt(self) -> None:
        await self.hum_stop()
        while not self.queue.empty():
            u = self.queue.get_nowait()
            u.cancelled = True
            u.finish("interrupted")
        if self.current:
            await self.stop_current()

    # ---------------------------------------------------------------- the ship's hum

    def hum_start(self) -> None:
        """Loop the pre-rendered hum on the phone while a session is thinking."""
        if config.settings()["HAL_HUM"] != "on" or not self.phone.connected or self.current:
            return
        if self.hum_task and not self.hum_task.done():
            return
        self.hum_fade.clear()
        self.hum_task = asyncio.create_task(self._hum_loop())

    async def hum_stop(self, *, fade: bool = False) -> None:
        task = self.hum_task
        if not task or task.done():
            return
        if fade:
            self.hum_fade.set()
        else:
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        if not fade:
            await self.phone.send(ph.STOP)

    async def _hum_loop(self) -> None:
        try:
            pcm = await asyncio.to_thread(hum.render)
            if not pcm.size or self.hum_fade.is_set():
                return
            # Android queues PCM without backpressure. Stay about 200 ms ahead
            # of the playhead, then append a short fade before the first word.
            loop = asyncio.get_running_loop()
            deadline = loop.time() - 0.2
            chunk = RATE // 10
            samples = hum.fade_in(pcm)
            while True:
                for i in range(0, samples.size, chunk):
                    block = samples[i:i + chunk]
                    if self.hum_fade.is_set():
                        tail = block * np.linspace(1, 0, block.size)
                        await self.phone.send_pcm(tail.astype(np.int16).tobytes())
                        return
                    if not await self.phone.send_pcm(block.tobytes()):
                        return
                    deadline = max(deadline + block.size / RATE, loop.time() - 0.2)
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self.hum_fade.wait(), deadline - loop.time())
                samples = pcm
        except Exception:
            log.exception("hum playback failed")

    # ---------------------------------------------------------------- phone events

    async def on_phone_connect(self) -> None:
        await self.hum_stop()
        if self.floor:
            await self.phone.send(ph.FLOOR, {"session": self.floor})
        await self.phone.send(ph.STATE, {"state": "awaiting" if self.ask else "idle"})
        await self.update_ears(force=True)

    async def on_phone_frame(self, ftype: int, payload: bytes) -> None:
        loop = asyncio.get_running_loop()
        if ftype == ph.PLAYED:
            f = self.played.get(json.loads(payload).get("id"))
            if f and not f.done():
                f.set_result(True)
        elif ftype == ph.TAP_STOP:
            log.info("silenced from the phone")
            await self.interrupt()
        elif ftype == ph.MIC_START:
            self.mic, self.mic_open = bytearray(), True
            await self.hum_stop()   # you are talking now: the ship falls silent
            if self.current:  # talking over Hal silences Hal
                await self.interrupt()
            self.ears_used = time.monotonic()
            if not self.ears.loaded:
                loop.run_in_executor(self.ears_exec, self.ears.load)
            self.warm_voice()  # an answer is likely to follow
        elif ftype == ph.MIC:
            self.mic += payload
        elif ftype == ph.MIC_END:
            audio, self.mic, self.mic_open = bytes(self.mic), bytearray(), False
            await self.phone.send(ph.STATE, {"state": "thinking"})
            text = await loop.run_in_executor(self.ears_exec, self.ears.transcribe, audio)
            self.ears_used = time.monotonic()
            await self.route(text)

    async def route(self, text: str) -> None:
        state = "awaiting" if self.ask else "idle"
        if not text:
            await self.hum_stop()
            await self.phone.send(ph.STATE, {"state": state})
            return
        log.info("heard: %s", text)
        thinking = False
        if self.ask and not self.ask.done():
            self.ask.set_result(text)
            dest = self.floor
        else:
            waiting = [s for s, fs in self.listeners.items() if fs]
            dest = self.floor if self.floor in self.listeners else (waiting[-1] if waiting else None)
            if dest is None:
                await self.hum_stop()
                await self.phone.send(ph.USER_TEXT, {"text": text, "to": None})
                await self.phone.send(ph.STATE, {"state": "idle"})
                return
            if self.listeners.get(dest):
                self.listeners[dest].pop(0).set_result(text)
                # a listener got the words: the lens pulses (and the ship hums) from
                # recognition until the session speaks again (UTT_START resets the phone)
                thinking = True
            else:
                self.inbox.setdefault(dest, []).append(text)
        await self.phone.send(ph.USER_TEXT, {"text": text, "to": dest})
        await self.phone.send(ph.STATE, {"state": "thinking" if thinking else state})
        if thinking:
            self.hum_start()
        else:
            await self.hum_stop()


# -------------------------------------------------------------------- startup

def launchd_socket(name: str = "Control") -> socket.socket:
    libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    fds, cnt = ctypes.POINTER(ctypes.c_int)(), ctypes.c_size_t()
    err = libc.launch_activate_socket(name.encode(), ctypes.byref(fds), ctypes.byref(cnt))
    if err or cnt.value < 1:
        raise OSError(err, f"launch_activate_socket({name}) failed")
    fd = fds[0]
    libc.free(fds)
    return socket.socket(socket.AF_UNIX, socket.SOCK_STREAM, fileno=fd)


def own_socket() -> socket.socket:
    with contextlib.suppress(FileNotFoundError):
        config.SOCKET.unlink()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(str(config.SOCKET))
    os.chmod(config.SOCKET, 0o600)
    s.listen(16)
    return s


def main(launchd: bool = False) -> None:
    config.STATE.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    lock = config.DAEMON_LOCK.open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.info("another daemon is running")
        return
    if config.DAEMON_STOPPED.exists():
        return
    ctl = launchd_socket() if launchd else own_socket()
    ctl.setblocking(False)
    asyncio.run(Daemon().run(ctl))
    os._exit(0)  # don't wait for a render thread stuck in the GPU
