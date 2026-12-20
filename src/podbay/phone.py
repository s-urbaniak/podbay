"""The phone link: TCP server (USB via adb reverse, Wi-Fi via Bonjour) and adb housekeeping.

Frames: type u8, payload length u32 big-endian, payload (JSON, or raw s16le PCM).
"""
import asyncio
import hmac
import json
import logging
import socket
import struct

from . import config

log = logging.getLogger("hal.phone")

# Mac -> phone
WAKE, UTT_START, SENTENCE, PCM, UTT_END, FLOOR, STATE, STOP, USER_TEXT, HELLO_OK, EARS = range(1, 12)
# phone -> Mac
HELLO, PLAYED, TAP_STOP, MIC_START, MIC, MIC_END, PING = range(64, 71)

PCM_CHUNK = 24000 * 2 // 5  # 200 ms of 24 kHz s16le


def token() -> str:
    return config.TOKEN_FILE.read_text().strip() if config.TOKEN_FILE.exists() else ""


class PhoneLink:
    """At most one phone; the newest authenticated connection wins."""

    def __init__(self, on_frame) -> None:
        self.on_frame = on_frame          # async (type, payload) -> None
        self.on_connect = None            # async () -> None
        self.writer: asyncio.StreamWriter | None = None
        self.device = ""
        self.via = ""
        self._lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        return self.writer is not None and not self.writer.is_closing()

    async def send(self, ftype: int, payload: bytes | dict = b"") -> bool:
        if isinstance(payload, dict):
            payload = json.dumps(payload).encode()
        w = self.writer
        if w is None or w.is_closing():
            return False
        async with self._lock:
            try:
                w.write(struct.pack(">BI", ftype, len(payload)) + payload)
                await w.drain()
                return True
            except (ConnectionError, OSError):
                self._drop(w)
                return False

    async def send_pcm(self, pcm: bytes) -> bool:
        for i in range(0, len(pcm), PCM_CHUNK):
            if not await self.send(PCM, pcm[i:i + PCM_CHUNK]):
                return False
        return True

    def _drop(self, w: asyncio.StreamWriter) -> None:
        if self.writer is w:
            self.writer = None
            log.info("phone disconnected")
        w.close()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        try:
            ftype, payload = await asyncio.wait_for(read_frame(reader), 5)
            hello = json.loads(payload) if ftype == HELLO else {}
            want = token()
            if not want or not hmac.compare_digest(str(hello.get("token", "")), want):
                log.warning("rejected phone from %s (bad token)", peer)
                writer.close()
                return
            if self.writer is not None:
                self._drop(self.writer)
            self.writer, self.device = writer, hello.get("device", "phone")
            self.via = "usb" if peer and peer[0] in ("127.0.0.1", "::1") else "wifi"
            log.info("phone %s connected via %s", self.device, self.via)
            await self.send(HELLO_OK, {})
            if self.on_connect:
                await self.on_connect()
            while True:
                ftype, payload = await asyncio.wait_for(read_frame(reader), 20)  # phone pings every 5 s
                if self.writer is not writer:
                    break  # replaced by a newer connection
                await self.on_frame(ftype, payload)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, OSError, ValueError):
            pass
        finally:
            self._drop(writer)


async def read_frame(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    ftype, n = struct.unpack(">BI", await reader.readexactly(5))
    if n > 4 << 20:
        raise ValueError("frame too large")
    return ftype, await reader.readexactly(n)


async def advertise(port: int) -> asyncio.subprocess.Process:
    """Bonjour via the system mDNSResponder; the registration lives as long as dns-sd."""
    name = f"Hal on {socket.gethostname().split('.')[0]}"
    return await asyncio.create_subprocess_exec(
        "/usr/bin/dns-sd", "-R", name, "_hal._tcp", "local", str(port),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)


async def _adb(*args: str) -> tuple[int, str]:
    try:
        p = await asyncio.create_subprocess_exec(config.adb(), *args, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.STDOUT)
    except FileNotFoundError:
        return 127, "adb not found"
    out, _ = await p.communicate()
    return p.returncode, out.decode(errors="replace")


class AdbWatcher:
    """When a phone with the app shows up on USB: forward the port and start the app."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.devices: set[str] = set()   # serials with the app installed

    async def run(self) -> None:
        tried: dict[str, float] = {}   # serial -> last setup attempt (app may get installed later)
        loop = asyncio.get_running_loop()
        while True:
            rc, out = await _adb("devices")
            now = {l.split()[0] for l in out.splitlines()[1:] if l.endswith("\tdevice")} if rc == 0 else set()
            for serial in now - self.devices:
                if loop.time() - tried.get(serial, -1e9) > 15:
                    tried[serial] = loop.time()
                    await self._setup(serial)
            self.devices &= now
            tried = {s: t for s, t in tried.items() if s in now}
            await asyncio.sleep(3)

    async def _setup(self, serial: str) -> None:
        rc, out = await _adb("-s", serial, "shell", "pm", "path", config.ANDROID_PACKAGE)
        if rc != 0 or "package:" not in out:
            return
        self.devices.add(serial)
        await _adb("-s", serial, "reverse", f"tcp:{self.port}", f"tcp:{self.port}")
        await _adb("-s", serial, "shell", "am", "start", "-n", f"{config.ANDROID_PACKAGE}/.LensActivity")
        log.info("adb: %s set up (reverse tcp:%d, app started)", serial, self.port)
