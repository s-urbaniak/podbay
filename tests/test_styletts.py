"""Model downloads and offline voice loading. Opt in to GPU synthesis with PODBAY_TEST_VOICE=1."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, patch

import numpy as np
from huggingface_hub.errors import LocalEntryNotFoundError

from podbay import admin, config, styletts
from podbay.voice import Voice


class StyleTTSTest(unittest.TestCase):
    def test_setup_and_offline_load_share_a_pinned_revision(self):
        with (
            patch("shutil.which", return_value="/usr/bin/espeak-ng"),
            patch.object(admin, "_run") as run,
            patch.object(admin, "_fetch"),  # Piper
            patch("huggingface_hub.snapshot_download"),  # Whisper
            patch("nltk.tokenize.punkt_model_available", return_value=False),
            patch("nltk.download") as download,
            patch("huggingface_hub.hf_hub_download", side_effect=lambda repo, name, **kw: name) as hub,
        ):
            admin.setup(None)
            run.assert_not_called()
            download.assert_called_once_with("punkt_tab", raise_on_error=True)
            paths = styletts.model_files(local_files_only=True)

        self.assertRegex(styletts.REVISION, r"^[0-9a-f]{40}$")
        self.assertEqual(paths, (Path("config.yml"), Path("hal9000.pth")))
        self.assertEqual(hub.call_args_list, [
            call("tizerk/hal9000", name, revision=styletts.REVISION, local_files_only=offline)
            for offline in (False, True) for name in ("config.yml", "hal9000.pth")
        ])

    def test_partial_cache_points_to_setup(self):
        with patch("huggingface_hub.hf_hub_download",
                   side_effect=["config.yml", LocalEntryNotFoundError("missing")]):
            with self.assertRaisesRegex(FileNotFoundError, "hal setup"):
                styletts.load("cpu", 20)

    def test_bundled_profile(self):
        profile = np.load(styletts.PROFILE, allow_pickle=False)
        self.assertEqual(profile.shape, (1, 256))
        self.assertEqual(profile.dtype, np.float32)
        self.assertTrue(np.isfinite(profile).all())
        self.assertGreater(np.std(profile), 0)

    @unittest.skipUnless(os.getenv("PODBAY_TEST_VOICE") == "1", "requires hal setup")
    def test_offline_synthesis_and_reload(self):
        cache = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(config, "CACHE", cache))
        self.enterContext(patch.dict(os.environ, HAL_ENGINE="styletts"))
        voice = Voice()
        self.addCleanup(voice.unload)
        for text in ("All systems are working.", "The voice is back."):
            samples = voice.render(text)
            self.assertEqual(voice.engine, "styletts")
            self.assertEqual(samples.ndim, 1)
            self.assertEqual(samples.dtype, np.int16)
            self.assertGreater(np.std(samples), 0)
            voice.unload()
            self.assertFalse(voice.loaded)
