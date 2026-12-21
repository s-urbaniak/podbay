"""CLI lifecycle checks without launchd, a phone, or voice models."""
import io
import signal
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from podbay import admin, cli, config


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.state = root / "state"
        self.stopped = self.state / "stopped"
        self.enterContext(patch.multiple(
            config, HOME=root, STATE=self.state, SOCKET=self.state / "hal.sock",
            LOG=self.state / "daemon.log", DAEMON_STOPPED=self.stopped,
            DAEMON_LOCK=self.state / "daemon.lock", create=True,
        ))
        self.plist = root / "local.podbay.plist"
        self.enterContext(patch.object(admin, "PLIST", self.plist))
        self.launchctl = self.enterContext(patch.object(
            subprocess, "run", return_value=subprocess.CompletedProcess(
                ["launchctl"], 113, "", "Could not find service",
            ),
        ))
        self.spawn = self.enterContext(patch.object(subprocess, "Popen"))
        self.spawn.return_value.poll.return_value = None

    def run_hal(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr), self.assertRaises(SystemExit) as exited:
            cli.main(list(args))
        code = exited.exception.code
        output = stdout.getvalue() + stderr.getvalue()
        return (1, output + code) if isinstance(code, str) else (code, output)

    def pause_daemon(self):
        self.state.mkdir()
        self.stopped.touch()

    def test_daemon_stop_keeps_playback_from_starting_it(self):
        code, output = self.run_hal("daemon", "stop")
        self.assertEqual(code, 0, output)
        self.assertTrue(self.stopped.exists())
        with patch.object(cli.socket, "socket") as socket:
            code, output = self.run_hal("say", "Hello.")
        self.assertNotEqual(code, 0)
        self.assertIn("hal daemon start", output)
        socket.assert_not_called()
        self.spawn.assert_not_called()

    def test_daemon_stop_retries_when_detached_socket_is_not_ready(self):
        status = {"event": "status", "pid": 1234}
        with (
            patch.object(cli.os, "kill") as kill,
            patch.object(cli, "_daemon_running", side_effect=[True, True, False]),
            patch.object(cli, "request", side_effect=[ConnectionRefusedError(), status]) as request,
            patch.object(cli.time, "sleep"),
        ):
            code, output = self.run_hal("daemon", "stop")
        self.assertEqual(code, 0, output)
        self.assertTrue(self.stopped.exists())
        self.assertEqual(request.call_count, 2)
        kill.assert_called_once_with(status["pid"], signal.SIGTERM)

    def test_status_reports_explicit_stop_without_connecting(self):
        self.pause_daemon()
        with patch.object(cli.socket, "socket") as socket:
            code, output = self.run_hal("status")
        self.assertEqual(code, 0, output)
        self.assertIn("daemon: shut down", output)
        socket.assert_not_called()
        self.spawn.assert_not_called()

    def test_daemon_start_clears_stop_and_spawns_daemon(self):
        self.pause_daemon()
        with patch.object(cli.socket, "socket") as socket, patch.object(cli.time, "sleep"):
            connection = socket.return_value
            connection.connect.side_effect = [FileNotFoundError(), None]
            connection.__enter__.return_value = connection
            connection.makefile.return_value = iter(['{"event": "status", "final": true}\n'])
            code, output = self.run_hal("daemon", "start")
        self.assertEqual(code, 0, output)
        self.assertFalse(self.stopped.exists())
        self.spawn.assert_called_once()
        self.assertEqual(self.spawn.call_args.args[0][1:], ["-m", "podbay", "serve"])

    def test_installed_daemon_unloads_and_reloads_its_launch_agent(self):
        self.plist.touch()
        loaded = True

        def launchctl(args, **kwargs):
            nonlocal loaded
            command = args[1]
            if command in ("bootout", "bootstrap"):
                loaded = command == "bootstrap"
            return subprocess.CompletedProcess(args, 113 if command == "print" and not loaded else 0)

        self.launchctl.side_effect = launchctl
        with patch.object(admin.shutil, "which", return_value="/bin/launchctl"):
            code, output = self.run_hal("daemon", "stop")
            self.assertEqual(code, 0, output)
            self.assertFalse(loaded)
            self.assertTrue(self.plist.exists())
            with patch.object(cli, "request", return_value={"event": "status"}):
                code, output = self.run_hal("daemon", "start")
            self.assertEqual(code, 0, output)
        self.assertTrue(loaded)
        self.assertFalse(self.stopped.exists())

    def test_failed_daemon_start_restores_stop(self):
        self.pause_daemon()
        self.spawn.side_effect = OSError("test startup failure")
        with patch.object(cli.socket, "socket") as socket:
            socket.return_value.connect.side_effect = FileNotFoundError()
            code, output = self.run_hal("daemon", "start")
        self.assertNotEqual(code, 0)
        self.assertIn("test startup failure", output)
        self.assertTrue(self.stopped.exists())

    def test_silence_and_stop_send_the_same_playback_request(self):
        for command in ("silence", "stop"):
            with self.subTest(command=command), patch.object(
                cli, "request", return_value={"event": "done"},
            ) as request:
                code, output = self.run_hal(command)
                self.assertEqual(code, 0, output)
                request.assert_called_once_with({"op": "stop"})
                self.assertFalse(self.stopped.exists())
