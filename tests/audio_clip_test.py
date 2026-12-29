import os
import struct
import tempfile
import unittest
import wave

import numpy as np

from audio_clip import AudioClip, fast_length, read_wem_info, to_db


def tone(frequency=440.0, seconds=1.0, rate=48000, channels=2, level=0.5):
    t = np.arange(int(seconds*rate))/rate
    return AudioClip(np.repeat((level*np.sin(2*np.pi*frequency*t))[:, None], channels, axis=1), rate)


def pitch(clip):
    spectrum = np.abs(np.fft.rfft(clip.samples[:, 0]*np.hanning(clip.frames)))
    return np.argmax(spectrum)*clip.sample_rate/clip.frames


class TestAudioClip(unittest.TestCase):

    def test_wav_round_trip(self):
        clip = tone(seconds=0.1)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.wav")
            clip.to_wav(path)
            loaded = AudioClip.from_wav(path)
        self.assertEqual((loaded.sample_rate, loaded.samples.shape), (48000, clip.samples.shape))
        self.assertLess(np.abs(loaded.samples - clip.samples).max(), 1e-4)

    def test_sample_widths(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.wav")
            for width, half in ((1, b"\xc0"), (2, b"\x00\x40"), (3, b"\x00\x00\x40"), (4, b"\x00\x00\x00\x40")):
                with wave.open(path, "wb") as f:
                    f.setnchannels(1)
                    f.setsampwidth(width)
                    f.setframerate(8000)
                    f.writeframes(half*4)
                np.testing.assert_allclose(AudioClip.from_wav(path).samples, 0.5)

    def test_editing(self):
        clip = AudioClip(np.arange(10, dtype=np.float32)/10, 10)
        values = lambda c: [round(float(v)*10) for v in c.samples[:, 0]]
        self.assertEqual(values(clip.slice(2, 5)), [2, 3, 4])
        self.assertEqual(values(clip.delete(2, 9)), [0, 1, 9])
        self.assertEqual(values(clip.silence(0, 8)), [0]*8 + [8, 9])
        self.assertEqual(values(clip.reverse(7)), [0, 1, 2, 3, 4, 5, 6, 9, 8, 7])
        self.assertEqual(values(clip.slice(0, 3).insert(1, clip.slice(8))), [0, 8, 9, 1, 2])
        self.assertEqual(values(clip.slice(0, 3).mix(2, clip.slice(3, 5))), [0, 1, 5, 4])
        self.assertEqual(values(clip), list(range(10)), "edits must not change the original")

    def test_fades(self):
        clip = AudioClip(np.ones(1000), 1000)
        faded = clip.fade_in(0, 500).fade_out(500, 1000).samples[:, 0]
        self.assertAlmostEqual(float(faded[0]), 0)
        self.assertAlmostEqual(float(faded[-1]), 0)
        self.assertAlmostEqual(float(faded[499]), 1)

    def test_volume(self):
        clip = tone(level=0.1)
        self.assertAlmostEqual(to_db(clip.normalize(-1).peak()), -1, places=2)
        target = tone(level=0.3).loudness()
        self.assertAlmostEqual(clip.match_loudness(target).loudness(), target, places=2)
        self.assertLessEqual(to_db(clip.match_loudness(20).peak()), -0.29)
        padded = clip.insert(clip.frames, AudioClip(np.zeros((96000, 2)), 48000))
        self.assertAlmostEqual(padded.loudness(), clip.loudness(), places=1)

    def test_speed_and_sample_rate(self):
        clip = tone(1000)
        faster = clip.change_speed(2)
        self.assertEqual(faster.frames, 24000)
        self.assertAlmostEqual(pitch(faster), 2000, delta=3)
        self.assertAlmostEqual(faster.peak(), 0.5, delta=0.02)
        converted = clip.converted(44100, 1)
        self.assertEqual((converted.channels, converted.frames), (1, 44100))
        self.assertAlmostEqual(pitch(converted), 1000, delta=2)
        # A tone above half the new rate has to disappear instead of folding back
        self.assertLess(tone(20000).converted(22050, 1).slice(1000, 21000).peak(), 0.01)

    def test_filter(self):
        clip = tone(100)
        self.assertLess(to_db(clip.filter(low_hz=2000).slice(9000, 39000).peak()), -40)
        self.assertGreater(clip.filter(high_hz=2000).slice(9000, 39000).peak(), 0.49)

    def test_trim_silence(self):
        quiet = AudioClip(np.zeros((48000, 2)), 48000)
        clip = quiet.insert(48000, tone(seconds=0.5)).insert(72000, quiet)
        self.assertAlmostEqual(clip.trim_silence().duration, 0.5, delta=0.02)
        self.assertEqual(quiet.trim_silence().frames, 48000)

    def test_envelope(self):
        clip = tone(seconds=1)
        envelope = clip.envelope(100)
        self.assertEqual(envelope.shape, (100, 2, 2))
        np.testing.assert_allclose(envelope[:, :, 1], 0.5, atol=0.01)
        np.testing.assert_allclose(envelope[:, :, 0], -0.5, atol=0.01)
        self.assertEqual(clip.envelope(100, 10, 20).shape, (100, 2, 2))
        self.assertEqual(clip.envelope(50, 5, 5).max(), 0)

    def test_fast_length(self):
        for length in (1, 2, 17, 1000, 48001):
            self.assertGreaterEqual(fast_length(length), length)
            self.assertLess(fast_length(length), max(2, length*1.3))

    def test_wem_header(self):
        fmt = struct.pack("<HHIIHHHHI", 0xFFFF, 2, 48000, 0, 0, 0, 0x30, 0, 0) + struct.pack("<I", 24000)
        data = b"RIFF" + bytes(4) + b"WAVEfmt " + struct.pack("<I", 0x42) + fmt
        info = read_wem_info(data + bytes(40))
        self.assertEqual((info.channels, info.duration), (2, 0.5))
        self.assertIsNone(read_wem_info(b"RIFF"))


if __name__ == "__main__":
    unittest.main()
