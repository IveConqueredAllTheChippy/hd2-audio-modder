import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import core
import env
import wem_encoder

from audio_clip import AudioClip, read_wem_info


def tone(seconds=0.5, rate=44100, channels=1, level=0.5) -> AudioClip:
    t = np.arange(int(seconds*rate))/rate
    samples = np.repeat((np.sin(2*np.pi*440*t)*level).astype(np.float32)[:, None], channels, axis=1)
    return AudioClip(samples, rate)


@unittest.skipUnless(wem_encoder.is_available(), "the encoder isn't built")
class TestEncoder(unittest.TestCase):

    def setUp(self):
        os.makedirs(env.TMP, exist_ok=True)

    def test_format(self):
        for channels in (1, 2):
            info = read_wem_info(wem_encoder.encode_wem(tone(channels=channels)))
            self.assertEqual((info.channels, info.sample_rate), (channels, 48000))
            self.assertAlmostEqual(info.duration, 0.5, places=3)

    def test_surround_becomes_stereo(self):
        self.assertEqual(read_wem_info(wem_encoder.encode_wem(tone(channels=6))).channels, 2)

    def test_very_short(self):
        for frames in (1, 100, 3000):
            clip = AudioClip(np.full((frames, 1), 0.25, dtype=np.float32), 48000)
            self.assertIsNotNone(read_wem_info(wem_encoder.encode_wem(clip)))

    def test_empty(self):
        with self.assertRaises(wem_encoder.WemError):
            wem_encoder.encode_wem(AudioClip(np.zeros((0, 1), dtype=np.float32), 48000))

    def test_no_files_left(self):
        before = set(os.listdir(env.TMP))
        wem_encoder.encode_wem(tone())
        self.assertEqual(before, set(os.listdir(env.TMP)))


@unittest.skipUnless(wem_encoder.is_available() and os.path.exists(env.VGMSTREAM), "the encoder or vgmstream is missing")
class TestImport(unittest.TestCase):

    def setUp(self):
        os.makedirs(env.TMP, exist_ok=True)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.mod = core.Mod("test", None)
        self.sources = []
        for i in range(2):
            audio = core.AudioSource()
            audio.short_id = i + 1
            audio.data = bytearray(wem_encoder.encode_wem(tone(level=0.1)))
            self.sources.append(audio)
        self.mod.get_audio_source = lambda audio_id: {1: self.sources[0], 2: self.sources[1]}[audio_id]

    def wav(self, name, clip):
        path = os.path.join(self.folder.name, name)
        clip.to_wav(path)
        return path

    def test_wav(self):
        self.mod.import_files({self.wav("new.wav", tone(1)): [1, 2]})
        for audio in self.sources:
            self.assertTrue(audio.modified)
            self.assertAlmostEqual(read_wem_info(audio.get_data()).duration, 1, places=3)

    def test_match_volume(self):
        original = AudioClip.decode(self.sources[0].get_data()).loudness()
        self.mod.import_files({self.wav("loud.wav", tone(1, level=0.9)): [1]}, match_volume=True)
        self.assertAlmostEqual(AudioClip.decode(self.sources[0].get_data()).loudness(), original, delta=0.5)

    def test_one_bad_file_does_not_stop_the_others(self):
        bad = os.path.join(self.folder.name, "bad.mp3")
        with open(bad, "wb") as f:
            f.write(b"not music")
        with self.assertRaises(RuntimeError) as error:
            self.mod.import_files({bad: [1], self.wav("good.wav", tone()): [2]})
        self.assertIn("bad.mp3", str(error.exception))
        self.assertFalse(self.sources[0].modified)
        self.assertTrue(self.sources[1].modified)

    def test_unknown_target(self):
        with self.assertRaises(RuntimeError):
            self.mod.import_files({self.wav("new.wav", tone()): [99]})


if __name__ == "__main__":
    unittest.main()
