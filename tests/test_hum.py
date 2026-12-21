"""Sound and phone streaming checks. No device or voice models required."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import numpy as np

from podbay import hum, phone
from podbay.daemon import Daemon, Utt
from podbay.voice import RATE


class SoundTest(unittest.TestCase):
    def test_loop_and_preview(self):
        pcm = hum._synth()
        self.assertEqual(pcm.dtype, np.int16)
        self.assertEqual(pcm.size, RATE * hum.HUM_SECONDS)
        x = pcm.astype(float) / 32768
        self.assertLess(np.max(np.abs(x)), 0.5)
        self.assertLess(abs(x[0] - x[-1]), 4 * np.std(np.diff(x)))
        # Guard against slow, wave-like swells across the revolution.
        levels = np.std(x.reshape(-1, RATE // 2), axis=1)
        self.assertLess(20 * np.log10(levels.max() / levels.min()), 1.5)
        # Retain audible engine texture above a small speaker's bass cutoff.
        spectrum = np.fft.rfft(x)
        freq = np.fft.rfftfreq(x.size, 1 / RATE)
        power = np.abs(spectrum) ** 2
        self.assertGreater(power[(freq > 220) & (freq < 700)].sum(), 0.05 * power.sum())
        with patch.object(hum, "render", return_value=pcm):
            preview = hum.preview()
        self.assertEqual(preview.size, 12 * RATE)
        self.assertEqual(preview[0], 0)
        self.assertEqual(preview[-1], 0)
        np.testing.assert_array_equal(preview[RATE:-RATE], pcm[RATE:11 * RATE])


class ThinkingTest(unittest.IsolatedAsyncioTestCase):
    async def test_thinking_lasts_until_first_audio(self):
        daemon = Daemon()
        daemon.phone = AsyncMock(connected=True)
        daemon.hum_stop = AsyncMock()
        loop = asyncio.get_running_loop()
        rendered = loop.create_future()
        utt = Utt(1, "Hello.", "desk", "phone")

        async def send(frame, payload=None):
            if frame == phone.UTT_END:
                daemon.played[utt.id].set_result(True)
            return True

        daemon.phone.send.side_effect = send
        with patch.object(loop, "run_in_executor", return_value=rendered):
            speech = asyncio.create_task(daemon.speak(utt))
            await asyncio.sleep(0)
            daemon.phone.send.assert_any_await(phone.STATE, {"state": "thinking"})
            daemon.hum_stop.assert_not_awaited()
            self.assertNotIn(phone.UTT_START, [c.args[0] for c in daemon.phone.send.await_args_list])
            rendered.set_result(np.zeros(480, np.int16))
            await asyncio.wait_for(speech, 1)
        daemon.hum_stop.assert_awaited_once_with(fade=True)
        daemon.phone.send.assert_any_await(phone.UTT_START, {"id": 1, "rate": RATE})
        self.assertEqual(utt.done.result()["event"], "done")

    async def test_listener_feedback_and_stop(self):
        daemon = Daemon()
        daemon.phone = AsyncMock(connected=True)
        sent = asyncio.Event()
        blocks = []

        async def capture(block):
            blocks.append(np.frombuffer(block, np.int16))
            sent.set()
            return True

        daemon.phone.send_pcm.side_effect = capture
        received = asyncio.get_running_loop().create_future()
        daemon.listeners["desk"] = [received]
        with patch("podbay.config.settings", return_value={"HAL_HUM": "on"}), \
                patch.object(hum, "render", return_value=np.full(RATE, 1000, np.int16)):
            await daemon.route("hello")
            self.assertEqual(received.result(), "hello")
            await asyncio.wait_for(sent.wait(), 1)
            await daemon.hum_stop(fade=True)
            self.assertEqual(blocks[0][0], 0)
            self.assertEqual(blocks[-1][-1], 0)
            self.assertLess(sum(map(len, blocks)), RATE)

            sent.clear()
            daemon.hum_start()
            await asyncio.wait_for(sent.wait(), 1)
            await daemon.interrupt()
            daemon.phone.send.assert_awaited_with(phone.STOP)
            self.assertTrue(daemon.hum_task.done())
