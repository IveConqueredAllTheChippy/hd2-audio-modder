"""
The parts of the interface that work without a window
"""
import json
import os
import sys
import tempfile
import types
import unittest
import zipfile

import numpy as np

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import mod_package

from audio_clip import AudioClip
from editor import History
from labels import SoundLabels
from waveform import format_time


class FolderTest(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def path(self, name):
        return os.path.join(self.folder, name)


class TestHistory(unittest.TestCase):

    def clip(self, frames=10):
        return AudioClip(np.zeros((frames, 1), np.float32), 48000)

    def test_undo_and_redo(self):
        first, second, third = self.clip(), self.clip(), self.clip()
        history = History(first)
        self.assertEqual((history.undo_name(), history.redo_name()), ("", ""))
        history.add("Cut", second)
        history.undo()
        self.assertIs(history.clip, first)
        self.assertEqual(history.redo_name(), "Cut")
        history.redo()
        self.assertIs(history.clip, second)
        history.undo()
        history.add("Fade", third)
        self.assertEqual(history.redo_name(), "")
        history.undo()
        history.undo()
        self.assertIs(history.clip, first)

    def test_memory_limit(self):
        history = History(self.clip(), limit=100)
        for index in range(10):
            history.add(str(index), self.clip())
        self.assertEqual(len(history.versions), 2) # the last step can always be undone
        self.assertEqual(history.undo_name(), "9")


class TestLabels(FolderTest):

    def test_names_are_kept(self):
        labels = SoundLabels(self.path("names.json"))
        labels.set(5, "  Big \n boom ")
        labels.set(6, "Click")
        labels.set(6, "")
        labels = SoundLabels(self.path("names.json"))
        self.assertEqual(labels.labels, {5: "Big boom"})
        self.assertEqual(labels.display_name(5, "5.wem"), "Big boom  (5.wem)")
        self.assertEqual(labels.display_name(6, "6.wem"), "6.wem")

    def test_unreadable_file_is_not_lost(self):
        with open(self.path("names.json"), "w") as f:
            f.write('{"5": "Big boom",}')
        labels = SoundLabels(self.path("names.json"))
        labels.set(6, "Click")
        with open(self.path("names.json.unreadable")) as f:
            self.assertIn("Big boom", f.read())


class TestPackage(FolderTest):

    def mod(self, modified=True):
        def write_patch(folder, name):
            for file in (name, name + ".stream"):
                with open(os.path.join(folder, file), "wb") as f:
                    f.write(b"data")
        entry = types.SimpleNamespace(modified=modified)
        return types.SimpleNamespace(write_patch=write_patch, get_wwise_streams=lambda: {}, get_wwise_banks=lambda: {1: entry},
                                     get_text_banks=lambda: {}, get_video_sources=lambda: {})

    def test_package(self):
        with open(self.path("My picture.PNG"), "wb") as f:
            f.write(b"picture")
        mod_package.write_package(self.mod(), self.path("mod.zip"), "Mod \u00e9", "Text", self.path("My picture.PNG"))
        with zipfile.ZipFile(self.path("mod.zip")) as package:
            self.assertEqual(sorted(package.namelist()), ["9ba626afa44a3aa3.patch_0", "9ba626afa44a3aa3.patch_0.stream", "icon.png", "manifest.json"])
            manifest = json.loads(package.read("manifest.json"))
        self.assertEqual((manifest["Name"], manifest["Description"], manifest["IconPath"]), ("Mod \u00e9", "Text", "icon.png"))
        mod_package.write_package(self.mod(), self.path("mod.zip"), "Other name")
        self.assertEqual(mod_package.read_manifest(self.path("mod.zip"))["Guid"], manifest["Guid"])

    def test_unpack(self):
        mod_package.write_package(self.mod(), self.path("mod.zip"), "Mod")
        patches = mod_package.list_patches(self.path("mod.zip"))
        self.assertEqual(patches, ["9ba626afa44a3aa3.patch_0"])
        patch = mod_package.unpack_patch(self.path("mod.zip"), patches[0], self.path("cache"))
        self.assertEqual(sorted(os.listdir(os.path.dirname(patch))), ["9ba626afa44a3aa3.patch_0", "9ba626afa44a3aa3.patch_0.stream"])
        with zipfile.ZipFile(self.path("evil.zip"), "w") as package:
            package.writestr("../../a.patch_0", b"data")
        self.assertTrue(mod_package.unpack_patch(self.path("evil.zip"), "../../a.patch_0", self.path("cache")).startswith(self.path("cache")))
        with zipfile.ZipFile(self.path("two.zip"), "w") as package:
            package.writestr("A/a.patch_0", b"data")
            package.writestr("B/a.patch_0", b"data")
        with open(self.path("bad.zip"), "wb") as f:
            f.write(b"no zip")
        self.assertEqual(mod_package.list_patches(self.path("two.zip")), ["A/a.patch_0", "B/a.patch_0"])
        with zipfile.ZipFile(self.path("empty.zip"), "w") as package:
            package.writestr("readme.txt", b"data")
        for name in ("empty.zip", "bad.zip"):
            with self.assertRaises(ValueError):
                mod_package.list_patches(self.path(name))

    def test_nothing_changed(self):
        with self.assertRaises(ValueError):
            mod_package.write_package(self.mod(modified=False), self.path("mod.zip"), "Mod")
        self.assertEqual(os.listdir(self.folder), [])

    def test_file_names(self):
        for name, expected in (("A/B: C?", "AB C"), ("...", "My sound mod"), ("con", "con_mod"), ("Boom.", "Boom")):
            self.assertEqual(mod_package.safe_file_name(name), expected)


class TestTime(unittest.TestCase):

    def test_format(self):
        self.assertEqual(format_time(0), "0:00.00")
        self.assertEqual(format_time(61.5), "1:01.50")
        self.assertEqual(format_time(59.999), "1:00.00")


if __name__ == "__main__":
    unittest.main()
