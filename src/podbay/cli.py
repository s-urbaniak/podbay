"""`hal`: the client. Stdlib only, so it starts in a few tens of milliseconds.

Talks JSON lines over the daemon's Unix socket. With the LaunchAgent installed
(`hal install`), connecting starts the daemon; without it, the client spawns one.
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from . import config

EXIT_OK, EXIT_ERR, EXIT_INTERRUPTED, EXIT_NO_PHONE = 0, 1, 2, 3


def _connect(start: bool = True) -> socket.socket:
    deadline = time.monotonic() + 30
    spawned = False
    while True:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(str(config.SOCKET))
            return s
        except (FileNotFoundError, ConnectionRefusedError):
            s.close()
            if not start:
                raise
            if not spawned:  # no LaunchAgent: start a daemon ourselves
                config.STATE.mkdir(parents=True, exist_ok=True)
                with open(config.LOG, "ab") as log:
                    subprocess.Popen([sys.executable, "-m", "podbay", "serve"], stdout=log,
                                     stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
                spawned = True
            if time.monotonic() > deadline:
                sys.exit("hal: daemon did not come up, see " + str(config.LOG))
            time.sleep(0.2)


def request(req: dict, on_event=None, start: bool = True) -> dict:
    """Send one request; feed streamed events to on_event; return the final event."""
    with _connect(start) as s:
        s.sendall((json.dumps(req) + "\n").encode())
        for line in s.makefile("r", encoding="utf-8"):
            ev = json.loads(line)
            if ev.get("final"):
                return ev
            if on_event:
                on_event(ev)
    return {"event": "error", "error": "daemon closed the connection"}


def _session(args) -> str:
    return args.session or os.environ.get("HAL_SESSION") or Path.cwd().name


def _text(words: list[str]) -> str:
    if not words or words == ["-"]:
        return sys.stdin.read()
    return " ".join(words)


def _finish(ev: dict) -> int:
    e = ev.get("event")
    if e == "error":
        print("hal: " + ev.get("error", "error"), file=sys.stderr)
        return EXIT_NO_PHONE if ev.get("code") == "no_phone" else EXIT_ERR
    if e in ("interrupted", "timeout"):
        print("hal: " + e, file=sys.stderr)
        return EXIT_INTERRUPTED
    return EXIT_OK


def cmd_say(args) -> int:
    text = _text(args.text).strip()
    if not text:
        return EXIT_OK
    return _finish(request({"op": "say", "text": text, "session": _session(args), "bg": args.bg,
                            "interrupt": args.interrupt, "target": args.target}))


def cmd_ask(args) -> int:
    ev = request({"op": "ask", "text": _text(args.text).strip(), "session": _session(args),
                  "target": args.target, "timeout": args.timeout})
    if ev.get("event") == "answer":
        print(ev["text"])
    return _finish(ev)


def cmd_play(args) -> int:
    req = {"op": "play", "files": [str(Path(f).resolve()) for f in args.files],
           "session": _session(args), "bg": args.bg, "target": args.target}
    return _finish(request(req))


def cmd_listen(args) -> int:
    ev = request({"op": "listen", "session": _session(args), "timeout": args.timeout})
    if ev.get("event") == "utterance":
        print(ev["text"])
    return _finish(ev)


def cmd_render(args) -> int:
    if len(args.pairs) % 2:
        sys.exit("usage: hal render IN.txt OUT.wav [IN.txt OUT.wav ...]")
    pairs = [(str(Path(i).resolve()), str(Path(o).resolve()))
             for i, o in zip(args.pairs[::2], args.pairs[1::2])]
    ev = request({"op": "render", "pairs": pairs})
    if ev.get("event") == "done":
        for _, o in pairs:
            print(o)
    return _finish(ev)


def cmd_simple(op):
    def run(args) -> int:
        ev = request({"op": op})
        if op == "status":
            print(json.dumps({k: v for k, v in ev.items() if k not in ("final", "event")}, indent=2))
        return _finish(ev)
    return run


def cmd_status(args) -> int:
    try:
        ev = request({"op": "status"}, start=False)
    except (FileNotFoundError, ConnectionRefusedError):
        print("daemon: stopped")
        return EXIT_OK
    print(json.dumps({k: v for k, v in ev.items() if k not in ("final", "event")}, indent=2))
    return EXIT_OK


def cmd_serve(args) -> int:
    from . import daemon
    daemon.main(launchd=args.launchd)
    return EXIT_OK


def cmd_admin(name):
    def run(args) -> int:
        from . import admin
        return getattr(admin, name)(args) or EXIT_OK
    return run


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="hal", description="Hal's voice and ears, on a phone.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help):
        sp = sub.add_parser(name, help=help)
        sp.set_defaults(fn=fn)
        return sp

    def session_and_target(sp):
        sp.add_argument("--session", help="who is speaking (default: $HAL_SESSION or the directory name)")
        sp.add_argument("--target", choices=["auto", "phone", "mac"], default="auto",
                        help="auto: phone if connected, else Mac speakers")

    sp = add("say", cmd_say, "speak text (blocks until played)")
    sp.add_argument("text", nargs="*", help="text, or - / nothing for stdin")
    sp.add_argument("--bg", action="store_true", help="return once queued")
    sp.add_argument("--interrupt", action="store_true", help="clear the queue and cut off current speech")
    session_and_target(sp)

    sp = add("ask", cmd_ask, "speak a question, wait for a spoken answer, print it")
    sp.add_argument("text", nargs="*")
    sp.add_argument("--timeout", type=float, default=300, help="seconds to wait for the answer")
    session_and_target(sp)

    sp = add("play", cmd_play, "play audio files through Hal's channel (phone or Mac), no TTS")
    sp.add_argument("files", nargs="+", help="WAV/MP3/... files, played in order")
    sp.add_argument("--bg", action="store_true", help="return once queued")
    session_and_target(sp)

    sp = add("listen", cmd_listen, "wait for one unprompted utterance routed to this session, print it")
    sp.add_argument("--session")
    sp.add_argument("--timeout", type=float, default=0, help="seconds (0: forever)")

    sp = add("render", cmd_render, "render text files to WAV files, no playback")
    sp.add_argument("pairs", nargs="+", metavar="IN.txt OUT.wav")

    add("hum", cmd_simple("hum"), "preview the thinking sound on the phone for 12 seconds")
    add("warm", cmd_simple("warm"), "load the voice in the background")
    add("stop", cmd_simple("stop"), "silence Hal and clear the queue")
    add("status", cmd_status, "show daemon, models, phone and queue")

    sp = add("serve", cmd_serve, "run the daemon (launchd does this)")
    sp.add_argument("--launchd", action="store_true", help="take the control socket from launchd")

    add("setup", cmd_admin("setup"), "download the voice and speech models")
    add("install", cmd_admin("install"), "install the LaunchAgent, ~/bin/hal and the Claude Code skill")
    add("uninstall", cmd_admin("uninstall"), "remove what install added")
    sp = add("pair", cmd_admin("pair"), "install the phone app over USB and give it the pairing token")
    sp.add_argument("--apk", help="APK to install (default: the debug build in android/)")
    sp.add_argument("--serial", help="the phone's adb serial, when several are connected (default: $ANDROID_SERIAL)")
    sp.add_argument("--fresh", action="store_true",
                    help="uninstall first, so the launcher puts the icon on the home screen")

    args = p.parse_args(argv)
    sys.exit(args.fn(args))
