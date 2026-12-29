import asyncio
import json
import os
import pickle
import tempfile
import threading
import time
import unittest

import config
import updates
from tasks import TaskManager, UIQueue, async_task, task


class Exploit:
    def __reduce__(self):
        return (os.system, ("exit 1",))


class TestConfig(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.new = os.path.join(self.folder.name, "config.json")
        self.old = os.path.join(self.folder.name, "config.pickle")

    def tearDown(self):
        self.folder.cleanup()

    def test_migrates_old_config(self):
        old = config.Config(self.folder.name, theme="light_mode", workspace_paths={self.folder.name, "/does/not/exist"})
        del old.wwise_path # not in every old version
        with open(self.old, "wb") as f:
            pickle.dump(old, f)
        for _ in range(2): # from the pickle, then from the new file
            loaded = config.load_config(self.new, self.old)
            self.assertEqual(loaded.theme, "light_mode")
            self.assertEqual(loaded.workspace_paths, {self.folder.name})
            self.assertEqual(loaded.wwise_path, "")
            self.assertTrue(os.path.exists(self.new))

    def test_refuses_code_in_old_config(self):
        with open(self.old, "wb") as f:
            pickle.dump(Exploit(), f)
        self.assertIsNone(config._read_config(self.new, self.old))

    def test_invalid_values(self):
        with open(self.new, "w") as f:
            json.dump({"game_data_path": self.folder.name, "ui_scale": "big", "unknown": 1}, f)
        loaded = config.load_config(self.new, self.old)
        self.assertEqual(loaded.ui_scale, 1.0)

    def test_find_game_data(self):
        data = os.path.join(self.folder.name, "steamapps", "common", "Helldivers 2", "data")
        os.makedirs(os.path.join(data, "game"))
        for start in [data, os.path.dirname(data), os.path.join(data, "game"), os.path.join(self.folder.name, "steamapps"),
                      os.path.join(self.folder.name, "steamapps", "common"), self.folder.name]:
            self.assertEqual(config.find_game_data_path(start), data)
        self.assertIsNone(config.find_game_data_path(os.path.dirname(self.folder.name)))


class TestTasks(unittest.TestCase):

    def setUp(self):
        self.ui = UIQueue()
        self.errors = []
        self.tasks = TaskManager(self.ui, on_error=lambda name, error: self.errors.append((name, str(error))))

    def wait(self):
        end = time.time() + 5
        while self.tasks.is_busy() and time.time() < end:
            self.ui.process()
            time.sleep(0.005)
        self.assertFalse(self.tasks.is_busy())

    def test_order_and_threads(self):
        log, main = [], threading.get_ident()

        @task
        def work(value):
            log.append(("task", value, threading.get_ident() == main))
            return value

        def done(value):
            log.append(("done", value, threading.get_ident() == main))
            if value == 1:
                self.tasks.schedule("late", done, work, 3)

        self.tasks.schedule("a", done, work, 1)
        self.tasks.schedule("b", done, work, 2)
        self.wait()
        self.assertEqual(log, [(kind, v, kind == "done") for v in (1, 2, 3) for kind in ("task", "done")])

    def test_errors_are_reported_and_do_not_block(self):
        done = []

        def fail():
            raise ValueError("broken")

        self.tasks.schedule("bad", None, fail)
        self.tasks.schedule("bad callback", lambda: fail(), lambda: ())
        self.tasks.schedule("good", done.append, task(lambda: 5))
        self.wait()
        self.assertEqual(self.errors, [("bad", "broken"), ("bad callback", "broken")])
        self.assertEqual(done, [5])

    def test_async(self):
        done = []

        @async_task
        async def work(value):
            await asyncio.sleep(0.01)
            if value == 2:
                raise ValueError("two")
            return value

        for value in range(3):
            self.tasks.schedule_async(str(value), done.append, work, value)
        self.wait()
        self.assertEqual(sorted(done), [0, 1])
        self.assertEqual(self.errors, [("2", "two")])


class TestUpdates(unittest.TestCase):

    def test_versions(self):
        self.assertGreater(updates.parse_version("v1.21"), updates.parse_version("1.20.2"))
        self.assertEqual(updates.parse_version("v2"), (2, 0, 0))

    def test_asset_by_name(self):
        release = updates.Release("v1", "", {"Tool.macOS.zip": "m", "Tool.Windows.zip": "w", "Tool.Linux.zip": "l"})
        self.assertEqual([release.asset_for(s) for s in ("Windows", "Linux", "Darwin")], ["w", "l", "m"])


if __name__ == "__main__":
    unittest.main()
