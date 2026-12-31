"""
Tests of old game versions, of bringing their sounds into the installed game,
and of the copies of sounds in other banks. All files are made up.
"""
import gzip
import hashlib
import json
import os
import struct
import tempfile
import unittest
import zlib

from types import SimpleNamespace as Fake

from lz4 import block

import old_sounds
import slim
import sound_copies
import sound_events
from bank_list import BankList, Home, KnownBank, readable_name
from old_sounds import audio_data, make_plan
from version_archive import VersionArchive, find_archive


def dsar(parts: list[bytes], compress: bool = True) -> bytes:
    table, body = b"", b""
    position = 0x20 + 0x20*len(parts)
    offset = 0
    for part in parts:
        packed = block.compress(part, store_size=False) if compress else part
        table += struct.pack("<QQIIBB6x", offset, position + len(body), len(part), len(packed), 3 if compress else 0, 2)
        body += packed
        offset += len(part)
    return b"DSAR" + bytes(4) + struct.pack("<I", len(parts)) + bytes(0x14) + table + body


def package_list(packages: dict[str, tuple[int, list]]) -> bytes:
    header = 0x18 + 0x18*len(packages)
    body, table = b"", b""
    for name, (size, items) in packages.items():
        name_offset = header + len(body)
        body += name.encode() + b"\0"
        item_offset = header + len(body)
        body += b"".join(struct.pack("<QI3xB", *item) for item in items)
        table += struct.pack("<QIII4x", size, name_offset, len(items), item_offset)
    return bytes(0x10) + struct.pack("<I4x", len(packages)) + table + body


class TestVersionArchive(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = temporary.name
        os.mkdir(os.path.join(self.folder, "index"))
        self.add_build("2024-02-08_None", {"data/aaaa": b"toc of aaaa"*50, "data/aaaa.stream": dsar([b"x"*1000, b"y"*500]),
                                           "data/game/x": b"no", "bin/aaaa": b"wrong folder"})
        parts = [b"A"*300, b"B"*200, b"C"*100]
        self.add_build("2025-12-02_prod_slim", {
            "data/bundles.nxa": dsar([package_list({"bbbb": (400, [(0, 300, 0), (200, 500, 0), (300, 0, 1)]), "bbbb.stream": (300, [(0, 0, 0)])})]),
            "data/bundles.00.nxa": dsar(parts), "data/bundles.01.nxa": dsar([b"D"*100], compress=False)})
        with open(os.path.join(self.folder, "builds.json"), "w") as f:
            json.dump({"prod_slim": {"2025-12-02": {"patch_title": "Slim"}}, "None": {"2024-02-08": {"patch_title": "No title"}}}, f)
        self.archive = VersionArchive(self.folder)

    def add_build(self, key, files):
        entries = []
        for name, data in files.items():
            chunks = []
            for offset in range(0, len(data), 128):
                part = data[offset:offset + 128]
                sha = hashlib.sha1(part).hexdigest()
                os.makedirs(os.path.join(self.folder, "chunks", sha[:2]), exist_ok=True)
                packed = offset % 256 == 0
                with open(os.path.join(self.folder, "chunks", sha[:2], sha + (".z" if packed else ".raw")), "wb") as f:
                    f.write(zlib.compress(part) if packed else part)
                chunks.append([sha, offset, len(part)])
            entries.append({"name": name, "size": len(data), "chunks": chunks})
        with gzip.open(os.path.join(self.folder, "index", key + ".json.gz"), "wt") as f:
            json.dump({"files": entries}, f)

    def open(self, key):
        build = self.archive.get_build(key)
        folder = self.archive.folder_of(build)
        slim.add_version(folder, self.archive.open_build(build))
        return folder

    def test_builds(self):
        self.assertEqual([(build.name, build.title) for build in self.archive.builds], [("2025-12-02 prod_slim", "Slim"), ("2024-02-08", "")])
        self.assertEqual(find_archive(os.path.join(self.folder, "index")).folder, self.folder)
        with self.assertRaises(ValueError):
            find_archive(os.path.join(self.folder, "chunks", "ab", "cd"))

    def test_separate_files(self):
        folder = self.open("2024-02-08_None")
        self.assertEqual(slim.load_package(os.path.join(folder, "aaaa")), (b"toc of aaaa"*50, b"", b"x"*1000 + b"y"*500))
        self.assertFalse(slim.get_version(folder).has("x"))
        self.assertFalse(any(slim.load_package(os.path.join(folder, "cccc"))))

    def test_bundles(self):
        folder = self.open("2025-12-02_prod_slim")
        toc, _, stream = slim.load_package(os.path.join(folder, "bbbb"))
        self.assertEqual(bytes(toc), b"B"*200 + b"C"*100 + b"D"*100)
        self.assertEqual(bytes(stream), b"A"*300)
        self.assertTrue(slim.get_version(folder).has("bbbb"))

    def test_damaged_and_missing_parts(self):
        folder = self.open("2024-02-08_None")
        sha = hashlib.sha1((b"toc of aaaa"*50)[:128]).hexdigest()
        path = os.path.join(self.folder, "chunks", sha[:2], sha + ".z")
        with open(path, "wb") as f:
            f.write(zlib.compress(b"something else"))
        with self.assertRaisesRegex(OSError, "damaged"):
            slim.load_package(os.path.join(folder, "aaaa"))
        os.remove(path)
        with self.assertRaisesRegex(OSError, "missing"):
            slim.load_package(os.path.join(folder, "aaaa"))


class TestBankList(unittest.TestCase):

    def setUp(self):
        names = [Fake(id="1", name="content/audio/wep_known", friendlyname="Known Gun", archive="old", language="none"),
                 Fake(id="2", name="content/audio/es/Voice", friendlyname="Voice", archive="spanish", language="Spanish")]
        lookup = Fake(query_soundbanks=lambda: names,
                      lookup_soundbank=lambda key: next((Fake(archive=bank.archive, success=True) for bank in names if bank.id == key), Fake(archive=key, success=False)))
        self.banks = BankList(lookup, {
            "1": KnownBank("1", "content/audio/wep_known", (Home("moved", (("2025-01-01", ""),)), Home("old", (("", "2025-01-01"),)))),
            "3": KnownBank("3", "content/audio/us/Radio_VO", (Home("gone", (("", "2025-01-01"),)),)),
        })

    def found(self, **options):
        return {bank.friendlyname: bank.archive for bank in self.banks.query(**options)}

    def test_versions(self):
        self.assertEqual(self.found(date="2024-06-01"), {"Known Gun": "old", "Voice": "spanish", "Radio VO": "gone"})
        self.assertEqual(self.found(date="2025-06-01", has={"moved"}.__contains__), {"Known Gun": "moved"})
        self.assertEqual(self.found(has={"moved", "gone"}.__contains__), {"Known Gun": "moved"})
        self.assertEqual(self.found(language="English", date="2024-06-01"), {"Known Gun": "old", "Radio VO": "gone"})
        self.assertEqual(self.banks.find(1), "old")
        self.assertEqual(self.banks.find(99), "")

    def test_names(self):
        self.assertEqual(readable_name("content/audio/wep_sniper_rifle_duo"), "Weapon, Sniper Rifle Duo")
        self.assertEqual(readable_name("content/audio/music"), "Music")
        self.assertEqual(readable_name("", "5"), "Without a name, 5")

    def test_shipped_lists(self):
        self.assertGreater(len(BankList(None).known), 500)
        self.assertGreater(len(sound_copies.load_copies()), 10000)


def wem(data: bytes, extra: bytes = b"") -> bytes:
    body = b"WAVE" + b"fmt " + struct.pack("<I", 4) + b"abcd" + extra + b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class TestOldSounds(unittest.TestCase):

    @staticmethod
    def make_mod(events, sounds):
        """
        events: name -> {sequence: (volume, sounds)}
        """
        traced = [Fake(id=name, name=name, sources=[source for _, sources in layers.values() for source in sources],
                       layers=[Fake(id=layer, gain=volume, sources=sources, entry=Fake(hierarchy_type=sound_events.SEQUENCE))
                               for layer, (volume, sources) in layers.items()]) for name, layers in events.items()]
        bank = Fake(events=traced)
        sources = {source: Fake(get_data=lambda data=data: data) for source, data in sounds.items()}
        return Fake(get_wwise_banks=lambda: {7: bank}, get_audio_sources=lambda: sources, get_game_archives=lambda: {"archive": None})

    def plan(self, chosen=None, **options):
        old = self.make_mod({"fire": {1: (0.0, [10, 11]), 2: (-3.0, [12]), 5: (0.0, [15]), 6: (-192.0, [15])}, "reload": {3: (0.0, [13])}},
                            {10: wem(b"old1"), 11: wem(b"old2"), 12: wem(b"same", b"akd \4\0\0\0abcd"), 13: wem(b"old reload"), 15: b""})
        new = self.make_mod({"fire": {1: (0.0, [10, 20, 21, 22]), 2: (-9.0, [12]), 4: (0.0, [23])}, "reload": {3: (0.0, [13])}, "draw": {8: (0.0, [24])}},
                            {source: wem(b"same" if source == 12 else b"new%d" % source) for source in (10, 12, 13, 20, 21, 22, 23, 24)})
        return make_plan(old_sounds.save_sounds(old, lambda bank: bank, chosen), new, lambda bank: bank, **options)

    def test_everything(self):
        plan = self.plan()
        self.assertEqual(plan.replace, {10: 10, 13: 13, 20: 10, 21: 11, 22: 10})
        self.assertEqual(plan.same, [12])
        self.assertEqual(plan.volumes, {7: {2: 6.0}})
        self.assertEqual(plan.new, {"fire": [23], "draw": [24]})
        self.assertEqual(plan.silence, [])
        self.assertEqual(plan.gone, {"fire": 1})
        text = old_sounds.describe(plan)
        for part in ("5 sounds replaced", "1 sequence is", "+6.0", "2 sounds didn't exist", "fire: 1 missing"):
            self.assertIn(part, text)

    def test_chosen_events(self):
        plan = self.plan(chosen={7: {"fire"}}, silence_new=True, with_volumes=False)
        self.assertEqual(plan.replace, {10: 10, 20: 10, 21: 11, 22: 10})
        self.assertEqual(plan.silence, [23])
        self.assertEqual(plan.volumes, {})

    def test_new_events_are_not_silenced(self):
        self.assertEqual(self.plan(silence_new=True).silence, [23])

    def test_renamed_bank_and_loud_sequence(self):
        old = self.make_mod({"fire": {1: (20.0, [10]), 9: (0.0, [12])}}, {10: wem(b"old"), 12: wem(b"voice")})
        new = self.make_mod({"fire": {1: (0.0, [11]), 3: (0.0, [12])}}, {11: wem(b"new"), 12: wem(b"voice")})
        bank = new.get_wwise_banks()[7]
        other = self.make_mod({"other": {4: (0.0, [12])}}, {}).get_wwise_banks()[7]
        new.get_wwise_banks = lambda: {5: other, 8: bank}
        plan = make_plan(old_sounds.save_sounds(old, lambda bank: bank), new, lambda bank: bank)
        self.assertEqual((plan.replace, plan.same, plan.volumes, plan.gone, plan.limited), ({11: 10}, [12], {8: {1: 12.0}}, {}, 1))
        self.assertIn("even louder", old_sounds.describe(plan))

    def test_audio_data(self):
        self.assertEqual(audio_data(wem(b"1234", b"hash\3\0\0\0abc\0")), b"1234")
        self.assertEqual(audio_data(b"broken"), b"broken")


class TestCopies(unittest.TestCase):

    def test_list(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "copies.txt")
            sound_copies.write_copies({1: {5, 6}, 2: {5}, 3: {6, 5}, 4: {6, 7}}, path)
            copies = sound_copies.load_copies(path)
        self.assertEqual(copies, {1: (5, 6), 3: (5, 6), 4: (6, 7)})
        self.assertEqual(sound_copies.other_banks([1, 2, 3, 4], {5}, copies), {6: 3, 7: 1})
        self.assertEqual(sound_copies.other_banks([2], {5}, copies), {})


if __name__ == "__main__":
    unittest.main()
