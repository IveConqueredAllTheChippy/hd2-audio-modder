"""
Decoded audio and the edits that can be made to it. No interface code in here.
"""
import os
import struct
import subprocess
import uuid
import wave

from dataclasses import dataclass
from fractions import Fraction

import numpy as np

import env

SAMPLE_WIDTH_SCALE = {1: 128.0, 2: 32768.0, 3: 8388608.0, 4: 2147483648.0}
SILENCE_DB = -120.0


@dataclass
class WemInfo:
    channels: int
    sample_rate: int
    samples: int

    @property
    def duration(self) -> float:
        return self.samples / self.sample_rate


def read_wem_info(data: bytes | bytearray) -> WemInfo | None:
    """
    Read the header of a Wwise Vorbis file. None if it is something else.
    """
    if len(data) < 48 or data[:4] != b"RIFF" or data[12:16] != b"fmt " or data[20:22] != b"\xff\xff":
        return None
    channels, sample_rate = struct.unpack_from("<HI", data, 22)
    samples, = struct.unpack_from("<I", data, 44)
    if not channels or not sample_rate:
        return None
    return WemInfo(channels, sample_rate, samples)


def to_db(amplitude: float) -> float:
    return 20*np.log10(amplitude) if amplitude > 1e-6 else SILENCE_DB


def from_db(db: float) -> float:
    return 10**(db/20)


class AudioClip:
    """
    `samples` is a float32 array of shape (frames, channels) from -1 to 1.
    Edits return a new clip, so an undo list can simply keep the old ones.
    Ranges are frame numbers, the end is not included.
    """

    def __init__(self, samples: np.ndarray, sample_rate: int):
        samples = np.asarray(samples, dtype=np.float32)
        if samples.ndim == 1:
            samples = samples[:, None]
        self.samples = samples
        self.sample_rate = sample_rate

    # --- files

    @classmethod
    def from_wav(cls, path: str) -> "AudioClip":
        """
        PCM and float files with any number of bits. The wave module can't read all of these.
        """
        with open(path, "rb") as f:
            data = f.read()
        if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
            raise ValueError(f"{os.path.basename(path)} is not a wav file.")
        fmt, body, position = b"", None, 12
        while position + 8 <= len(data) and body is None:
            size, = struct.unpack_from("<I", data, position + 4)
            if data[position:position+4] == b"fmt ":
                fmt = data[position+8:position+8+size]
            elif data[position:position+4] == b"data":
                body = memoryview(data)[position+8:position+8+size]
            position += 8 + size + size%2
        if len(fmt) < 16 or body is None:
            raise ValueError(f"{os.path.basename(path)} is damaged.")
        kind, channels, sample_rate, _, _, bits = struct.unpack_from("<HHIIHH", fmt)
        if kind == 0xFFFE and len(fmt) >= 26:
            kind, = struct.unpack_from("<H", fmt, 24)
        width = bits//8
        if not channels or not sample_rate or (kind, width) not in ((1, 1), (1, 2), (1, 3), (1, 4), (3, 4), (3, 8)):
            raise ValueError(f"{os.path.basename(path)} has an unknown format.")
        frames = len(body) // (width*channels)
        body = body[:frames*width*channels]
        if kind == 3:
            values = np.nan_to_num(np.frombuffer(body, "<f4" if width == 4 else "<f8").astype(np.float32))
        elif width == 1: # unsigned
            values = np.frombuffer(body, np.uint8).astype(np.float32) - 128
        elif width == 3:
            raw = np.frombuffer(body, np.uint8).reshape(-1, 3)
            padded = np.zeros((len(raw), 4), np.uint8)
            padded[:, 1:] = raw
            values = (padded.view("<i4")[:, 0] >> 8).astype(np.float32)
        else:
            values = np.frombuffer(body, "<i2" if width == 2 else "<i4").astype(np.float32)
        scale = 1.0 if kind == 3 else SAMPLE_WIDTH_SCALE[width]
        return cls(values.reshape(frames, channels) / scale, sample_rate)

    @classmethod
    def decode(cls, source: str | bytes | bytearray, extension: str = ".wem") -> "AudioClip":
        """
        Decode a file, or the contents of one. Everything but normal wav files needs vgmstream.
        """
        if isinstance(source, str):
            try:
                return cls.from_wav(source)
            except ValueError:
                pass # another kind of file, whatever its name says
        temp_name = os.path.join(env.TMP, f"decode_{uuid.uuid4().hex}")
        temp_source, temp_wav = temp_name + extension, temp_name + "_out.wav"
        try:
            if isinstance(source, str):
                path = source
            else:
                path = temp_source
                with open(path, "wb") as f:
                    f.write(source)
            process = subprocess.run([env.VGMSTREAM, "-i", "-o", temp_wav, path], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, creationflags=env.NO_WINDOW)
            if process.returncode != 0 or not os.path.exists(temp_wav):
                name = os.path.basename(source) if isinstance(source, str) else "This sound"
                raise ValueError(f"{name} could not be decoded. If it plays in other programs, save it as .wav or .mp3 there first.")
            return cls.from_wav(temp_wav)
        finally:
            for path in (temp_source, temp_wav):
                if os.path.exists(path):
                    os.remove(path)

    def to_wav(self, path: str):
        values = np.clip(np.round(self.samples*32767), -32768, 32767).astype("<i2")
        with wave.open(path, "wb") as f:
            f.setnchannels(self.channels)
            f.setsampwidth(2)
            f.setframerate(self.sample_rate)
            f.writeframes(values.tobytes())

    # --- information

    @property
    def frames(self) -> int:
        return self.samples.shape[0]

    @property
    def channels(self) -> int:
        return self.samples.shape[1]

    @property
    def duration(self) -> float:
        return self.frames / self.sample_rate

    def peak(self) -> float:
        return float(np.abs(self.samples).max()) if self.samples.size else 0.0

    def loudness(self) -> float:
        """
        RMS in dB of the parts that can be heard, so silence at the end of a
        sound doesn't make it count as quieter
        """
        block = max(1, self.sample_rate // 50)
        blocks = self.frames // block
        if blocks == 0:
            return to_db(float(np.sqrt(np.mean(self.samples**2)))) if self.samples.size else SILENCE_DB
        power = np.mean(self.samples[:blocks*block].reshape(blocks, -1)**2, axis=1)
        loudest = power.max()
        if loudest <= 0:
            return SILENCE_DB
        return to_db(float(np.sqrt(np.mean(power[power >= loudest*0.01]))))

    def envelope(self, columns: int, start: int = 0, end: int | None = None) -> np.ndarray:
        """
        Lowest and highest value for each column of a drawing: shape (columns, channels, 2)
        """
        end = self.frames if end is None else min(end, self.frames)
        result = np.zeros((columns, self.channels, 2), np.float32)
        length = end - start
        if length <= 0 or columns <= 0:
            return result
        edges = start + (np.arange(columns + 1, dtype=np.int64)*length)//columns
        part = self.samples[start:end]
        if length < columns:
            values = self.samples[np.minimum(edges[:-1], end - 1)]
            result[:, :, 0] = np.minimum(values, 0)
            result[:, :, 1] = np.maximum(values, 0)
            return result
        offsets = edges[:-1] - start
        result[:, :, 0] = np.minimum.reduceat(part, offsets, axis=0)
        result[:, :, 1] = np.maximum.reduceat(part, offsets, axis=0)
        return result

    # --- edits

    def _new(self, samples: np.ndarray) -> "AudioClip":
        return AudioClip(samples, self.sample_rate)

    def _range(self, start: int, end: int | None) -> tuple[int, int]:
        end = self.frames if end is None else end
        start, end = max(0, min(start, self.frames)), max(0, min(end, self.frames))
        return min(start, end), max(start, end)

    def _apply(self, start: int, end: int | None, func) -> "AudioClip":
        start, end = self._range(start, end)
        samples = self.samples.copy()
        samples[start:end] = func(samples[start:end])
        return self._new(samples)

    def slice(self, start: int, end: int | None = None) -> "AudioClip":
        start, end = self._range(start, end)
        return self._new(self.samples[start:end].copy())

    def delete(self, start: int, end: int | None = None) -> "AudioClip":
        start, end = self._range(start, end)
        return self._new(np.concatenate([self.samples[:start], self.samples[end:]]))

    def insert(self, position: int, other: "AudioClip") -> "AudioClip":
        other = other.converted(self.sample_rate, self.channels)
        position = max(0, min(position, self.frames))
        return self._new(np.concatenate([self.samples[:position], other.samples, self.samples[position:]]))

    def mix(self, position: int, other: "AudioClip", gain_db: float = 0) -> "AudioClip":
        """
        Lay another sound over this one; gets longer if the other one sticks out
        """
        other = other.converted(self.sample_rate, self.channels)
        position = max(0, position)
        samples = np.zeros((max(self.frames, position + other.frames), self.channels), np.float32)
        samples[:self.frames] = self.samples
        samples[position:position+other.frames] += other.samples*from_db(gain_db)
        return self._new(samples)

    def silence(self, start: int, end: int | None = None) -> "AudioClip":
        return self._apply(start, end, np.zeros_like)

    def gain(self, db: float, start: int = 0, end: int | None = None) -> "AudioClip":
        return self._apply(start, end, lambda part: part*from_db(db))

    def normalize(self, peak_db: float = -1.0, start: int = 0, end: int | None = None) -> "AudioClip":
        peak = self.slice(start, end).peak()
        if peak <= 0:
            return self
        return self.gain(peak_db - to_db(peak), start, end)

    def match_loudness(self, target_db: float, max_peak_db: float = -0.3) -> "AudioClip":
        """
        Change the volume to a loudness, but never so far that it distorts
        """
        peak = self.peak()
        if peak <= 0 or target_db <= SILENCE_DB:
            return self
        return self.gain(min(target_db - self.loudness(), max_peak_db - to_db(peak)))

    def fade_in(self, start: int = 0, end: int | None = None) -> "AudioClip":
        return self._apply(start, end, lambda part: part*fade_curve(len(part)))

    def fade_out(self, start: int = 0, end: int | None = None) -> "AudioClip":
        return self._apply(start, end, lambda part: part*fade_curve(len(part))[::-1])

    def reverse(self, start: int = 0, end: int | None = None) -> "AudioClip":
        return self._apply(start, end, lambda part: part[::-1].copy())

    def trim_silence(self, threshold_db: float = -50.0) -> "AudioClip":
        loud = np.flatnonzero(np.abs(self.samples).max(axis=1) > from_db(threshold_db)) if self.samples.size else []
        if len(loud) == 0:
            return self
        margin = self.sample_rate // 200
        return self.slice(max(0, loud[0] - margin), loud[-1] + 1 + margin)

    def change_speed(self, factor: float) -> "AudioClip":
        """
        Like playing a tape faster or slower: changes the length and the pitch
        """
        if factor <= 0:
            raise ValueError("The speed must be more than 0.")
        ratio = 1/Fraction(factor).limit_denominator(1000)
        return self._new(resample(self.samples, max(1, round(self.frames*ratio)), ratio))

    def filter(self, low_hz: float = 0, high_hz: float = 0, start: int = 0, end: int | None = None) -> "AudioClip":
        """
        Keep what is between the two frequencies; 0 means no limit on that side
        """
        def apply(part):
            if len(part) < 2:
                return part
            size = fast_length(len(part) + self.sample_rate // 10)
            frequencies = np.fft.rfftfreq(size, 1/self.sample_rate)
            response = np.ones(len(frequencies))
            # The same slope as a second order Butterworth filter
            if low_hz > 0:
                response *= 1/np.sqrt(1 + (low_hz/np.maximum(frequencies, 1e-3))**4)
            if high_hz > 0:
                response *= 1/np.sqrt(1 + (frequencies/high_hz)**4)
            return np.fft.irfft(np.fft.rfft(part, size, axis=0)*response[:, None], size, axis=0)[:len(part)]
        return self._apply(start, end, apply)

    def converted(self, sample_rate: int, channels: int) -> "AudioClip":
        samples = self.samples
        if channels != self.channels:
            if self.channels == 1:
                samples = np.repeat(samples, channels, axis=1)
            elif channels == 1:
                samples = samples.mean(axis=1, keepdims=True)
            else:
                matched = np.zeros((self.frames, channels), np.float32)
                shared = min(channels, self.channels)
                matched[:, :shared] = samples[:, :shared]
                samples = matched
        if sample_rate != self.sample_rate and len(samples):
            samples = resample(samples, max(1, round(len(samples)*sample_rate/self.sample_rate)),
                               Fraction(sample_rate, self.sample_rate))
        return AudioClip(samples, sample_rate)


def fade_curve(length: int) -> np.ndarray:
    return np.sin(np.linspace(0, np.pi/2, length, dtype=np.float32))[:, None]


def fast_length(length: int) -> int:
    """
    The next length that only has small factors, which an FFT is much quicker with
    """
    best = 1 << (length - 1).bit_length()
    for odd in (3, 5, 9, 15, 25, 27, 45, 75, 81, 125):
        candidate = odd
        while candidate < length:
            candidate *= 2
        best = min(best, candidate)
    return best


def resample(samples: np.ndarray, frames: int, ratio: Fraction | None = None) -> np.ndarray:
    """
    Change the number of frames by cutting off or adding high frequencies

    ratio: the exact ratio, if frames is a rounded number
    """
    source_frames = len(samples)
    if frames == source_frames or source_frames == 0:
        return samples
    if ratio is None:
        ratio = Fraction(frames / source_frames).limit_denominator(1000)
    # Silence at the end, because the transform takes the sound for an endless loop
    needed = source_frames + max(64, min(source_frames, 4800))
    parts = fast_length(-(-needed // ratio.denominator))
    size, new_size = parts*ratio.denominator, parts*ratio.numerator
    bins = min(size, new_size)//2 + 1
    # Fade out the last few percent instead of a hard edge, which would ring
    slope = np.ones(bins, np.float32)
    faded = max(1, bins//25)
    slope[-faded:] = 0.5 + 0.5*np.cos(np.linspace(0, np.pi, faded, dtype=np.float32))
    result = np.empty((frames, samples.shape[1]), np.float32)
    for channel in range(samples.shape[1]):
        spectrum = np.fft.rfft(samples[:, channel], size)[:bins]*slope
        converted = np.fft.irfft(spectrum, new_size)*(new_size/size)
        result[:, channel] = np.resize(converted, frames) if len(converted) < frames else converted[:frames]
    return result
