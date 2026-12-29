"""
Tests that need no game files. Run with: python -m unittest tests.core_test
"""
import json
import os
import struct
import tempfile
import unittest

import core
from const import BANK, BANK_VERSION_KEY, PREFETCH_STREAM, TEXT_BANK, VORBIS, WWISE_BANK, WWISE_DEP
from util import MemoryStream




def make_entry(entry_type: int, entry_id: int, payload: bytes = b"") -> bytes:
    return struct.pack("<BII", entry_type, len(payload) + 4, entry_id) + payload


def make_chunk(tag: bytes, data: bytes) -> bytes:
    return tag + struct.pack("<I", len(data)) + data


def make_bank(entries: list[bytes] | None, media: dict[int, bytes] | None = None, before: bytes = b"", after: bytes = b"") -> bytes:
    data = make_chunk(b"BKHD", struct.pack("<I", 154 ^ BANK_VERSION_KEY) + bytes(16))
    if media:
        didx, blob = b"", b""
        for media_id in sorted(media):
            blob += bytes(-len(blob) % 16)
            didx += struct.pack("<III", media_id, len(blob), len(media[media_id]))
            blob += media[media_id]
        data += make_chunk(b"DIDX", didx) + make_chunk(b"DATA", blob)
    data += before
    if entries is not None:
        data += make_chunk(b"HIRC", struct.pack("<I", len(entries)) + b"".join(entries))
    return data + after


def make_dep(name: str) -> bytes:
    encoded = name.encode() + b"\x00"
    return struct.pack("<II", 0, len(encoded)) + encoded


def make_archive(files: list[tuple[int, int, bytes]]) -> bytes:
    types = {type_id for _, type_id, _ in files}
    toc = struct.pack("<IIII56s", 0xF0000011, len(types), len(files), 0, bytes(56))
    toc += b"".join(struct.pack("<QQQII", 0, t, 1, 16, 64) for t in types)
    offset = len(toc) + 80*len(files)
    entries, body = b"", b""
    for index, (file_id, type_id, data) in enumerate(files):
        entries += struct.pack("<QQQQQQQIIIIII", file_id, type_id, offset + len(body), 0, 0, 0, 0, len(data), 0, 0, 0, 0, index)
        body += data + bytes(-len(data) % 16)
    return toc + entries + body


def make_text(entries: dict[int, str], language: int = 5) -> bytes:
    offsets, strings, written = b"", b"", {}
    start = 16 + 8*len(entries)
    for text in entries.values():
        if text not in written:
            written[text] = start + len(strings)
            strings += text.encode() + b"\x00"
        offsets += struct.pack("<I", written[text])
    return b"\xae\xf3\x85\x3e\x01\x00\x00\x00" + struct.pack("<II", len(entries), language) \
        + b"".join(struct.pack("<I", i) for i in entries) + offsets + strings


def load_archive(files, name="archive") -> core.GameArchive:
    archive = core.GameArchive()
    archive.name = name
    archive.path = name
    assert archive.load(MemoryStream(make_archive(files)), MemoryStream())
    return archive


def parse(bank_data: bytes) -> tuple[dict, dict[int, bytes]]:
    parser = core.BankParser()
    parser.load(bank_data)
    media = core.MediaIndex()
    media.load(parser.GetChunk("DIDX"), parser.GetChunk("DATA"))
    return parser.chunks, {k: bytes(v) for k, v in media.data.items()}


class FakeSource:
    def __init__(self, source_id, stream_type, mem_size):
        self.plugin_id = VORBIS
        self.source_id = source_id
        self.stream_type = stream_type
        self.mem_size = mem_size


class FakeSound:
    def __init__(self, *sources):
        self.sources = list(sources)


class FakeHierarchy:
    def __init__(self, sounds):
        self.sounds = sounds
        self.entries = {1: None}
        self.saved_sizes = []

    def get_sounds(self):
        return self.sounds

    def get_music_tracks(self):
        return []

    def get_data(self):
        self.saved_sizes = [s.mem_size for sound in self.sounds for s in sound.sources]
        return bytes(4)


def make_audio(source_id, data, stream_type=BANK):
    audio = core.AudioSource()
    audio.short_id = source_id
    audio.stream_type = stream_type
    audio.set_data(data, set_modified=False, notify_subscribers=False)
    return audio


class TestBankGeneration(unittest.TestCase):

    def generate(self, sources, audio):
        bank = core.WwiseBank()
        bank.hierarchy = FakeHierarchy([FakeSound(s) for s in sources])
        bank.media_index = [s.source_id for s in sources]
        data = bank.generate({a.short_id: a for a in audio})
        return bank, parse(data)

    def test_media_is_sorted_and_aligned(self):
        sources = [FakeSource(9, BANK, 5), FakeSource(3, BANK, 20)]
        _, (chunks, media) = self.generate(sources, [make_audio(9, b"a"*5), make_audio(3, b"b"*20)])
        entries = [struct.unpack_from("<III", chunks["DIDX"], 12*i) for i in range(2)]
        self.assertEqual([e[0] for e in entries], [3, 9])
        self.assertTrue(all(e[1] % 16 == 0 for e in entries))
        self.assertEqual(media, {3: b"b"*20, 9: b"a"*5})

    def test_short_prefetch_replacement(self):
        """A replacement shorter than the prefetch used to shift everything after it"""
        sources = [FakeSource(1, PREFETCH_STREAM, 100), FakeSource(2, BANK, 7)]
        bank, (_, media) = self.generate(sources, [make_audio(1, b"a"*30, PREFETCH_STREAM), make_audio(2, b"b"*7)])
        self.assertEqual(media, {1: b"a"*30, 2: b"b"*7})
        self.assertEqual(bank.hierarchy.saved_sizes, [30, 7])
        self.assertEqual(sources[0].mem_size, 100, "the loaded data must not change on save")

    def test_media_size_is_updated(self):
        bank, _ = self.generate([FakeSource(1, BANK, 7)], [make_audio(1, b"a"*50)])
        self.assertEqual(bank.hierarchy.saved_sizes, [50])

    def test_media_only_bank_keeps_its_media(self):
        raw = make_bank(None, {5: b"x"*33, 6: b"y"*2})
        archive = load_archive([(1, WWISE_BANK, bytes(16) + raw)])
        self.assertEqual(bytes(archive.wwise_banks[1].generate(archive.audio_sources)), raw)

    def test_chunk_order_and_shared_ids(self):
        """The Init bank has effects and buses with the same ID, and chunks before HIRC"""
        entries = [make_entry(0x12, 7, b"bus"), make_entry(0x12, 8, b"other"), make_entry(0x10, 7, b"effect")]
        raw = make_bank(entries, None, make_chunk(b"INIT", b"abc"), make_chunk(b"ENVS", b"defg"))
        archive = load_archive([(1, WWISE_BANK, bytes(16) + raw)])
        self.assertEqual(bytes(archive.wwise_banks[1].generate({})), raw)

    def test_dependency_before_bank(self):
        raw = make_bank([])
        archive = load_archive([(1, WWISE_DEP, make_dep("content/audio/test")), (1, WWISE_BANK, bytes(16) + raw)])
        self.assertEqual(archive.wwise_banks[1].get_name().strip("\x00"), "content/audio/test")

    def test_bad_magic(self):
        archive = core.GameArchive()
        self.assertFalse(archive.load(MemoryStream(bytes(200)), MemoryStream()))


class TestMergeChildren(unittest.TestCase):

    def test_children_stay_sorted(self):
        def container(*children):
            mixer = core.wwise_hierarchy_154.ActorMixer()
            mixer.children = core.wwise_hierarchy_154.ContainerChildren()
            mixer.children.children = list(children)
            mixer.children.numChildren = len(children)
            mixer.size = 4*len(children)
            return mixer
        first, second = container(2, 8), container(5, 8)
        core.merge_children(first, second)
        self.assertEqual(first.children.children, [2, 5, 8])
        self.assertEqual((first.children.numChildren, first.size), (3, 12))


class TestTextBank(unittest.TestCase):

    def load(self, data):
        bank = core.TextBank()
        bank.set_data(data)
        return bank

    def test_round_trip_with_shared_and_empty_strings(self):
        entries = {1: "Hello", 2: "", 3: "Hello", 4: "Grüße"}
        data = make_text(entries)
        bank = self.load(data)
        self.assertEqual({k: v.get_text() for k, v in bank.entries.items()}, entries)
        self.assertEqual(bytes(bank.generate()), data)

    def test_empty_bank(self):
        data = b"\xae\xf3\x85\x3e\x00\x00\x00\x00\x00\x00\x00\x00"
        self.assertEqual(bytes(self.load(data).generate()), data)

    def test_import_json_folder(self):
        mod = core.Mod("test", None)
        bank = self.load(make_text({1: "old", 2: "same"}))
        bank.file_id = 77
        mod.text_banks[77] = bank
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, "77.json"), "w") as f:
                json.dump({"entries": {"1": "new", "2": "same"}}, f)
            self.assertEqual(mod.import_all_textbanks_json(folder), (1, 1, 0))
        self.assertEqual(bank.entries[1].get_text(), "new")
        self.assertTrue(bank.modified)
        bank.revert_modifications()
        self.assertFalse(bank.modified)
        self.assertEqual(bank.entries[1].get_text(), "old")


class TestMod(unittest.TestCase):

    def test_find_by_resource_id(self):
        mod = core.Mod("test", None)
        audio = make_audio(5, b"abc", stream_type=2)
        audio.resource_id = 1 << 40
        mod.audio_sources[5] = audio
        for _ in range(2):
            self.assertIs(mod.get_audio_source(1 << 40), audio)
        mod.audio_sources.clear()
        with self.assertRaises(KeyError):
            mod.get_audio_source(1 << 40)

    def test_patch_round_trip(self):
        mod = core.Mod("test", None)
        mod.add_game_archive(load_archive([(9, TEXT_BANK, make_text({1: "a", 2: "b"}))]))
        mod.add_game_archive(load_archive([(10, TEXT_BANK, make_text({1: "a"}))], "untouched"))
        mod.get_string_entry(9, 1).set_text("changed")
        with tempfile.TemporaryDirectory() as folder:
            mod.write_patch(folder)
            mod.get_text_bank(9).revert_modifications()
            self.assertTrue(mod.import_patch(os.path.join(folder, "9ba626afa44a3aa3.patch_0")))
            self.assertEqual(mod.get_string_entry(9, 1).get_text(), "changed")
        with tempfile.TemporaryDirectory() as folder:
            mod.write_separate_patches(folder)
            self.assertEqual(os.listdir(folder), ["archive.patch_0"], "no patch for unchanged archives")

    def test_import_rejects_other_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "x.patch_0")
            with open(path, "wb") as f:
                f.write(b"not a patch at all")
            self.assertFalse(core.Mod("test", None).import_patch(path))


class TestDownmix(unittest.TestCase):

    def test_keeps_front_channels(self):
        for width in (1, 2, 3, 4):
            frame = b"".join(bytes([c])*width for c in range(6))
            stereo = core.SoundHandler.downmix_to_stereo(None, frame*3 + b"\x01", 6, width, 100)
            self.assertEqual(stereo, frame[:2*width]*3)


if __name__ == "__main__":
    unittest.main()
