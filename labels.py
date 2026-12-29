"""
Names that the user gives to sounds. The game only has numbers for them.
"""
import json
import os

from env import DIR
from log import logger

LABELS_PATH = os.path.join(DIR, "sound_names.json")


class SoundLabels:

    def __init__(self, path: str = LABELS_PATH):
        self.path = path
        self.labels: dict[int, str] = {}
        self.unreadable = False
        try:
            with open(path, encoding="utf-8") as f:
                self.labels = {int(sound_id): str(name) for sound_id, name in json.load(f).items()}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError) as e:
            # Don't overwrite a file that may only have a typing mistake in it
            self.unreadable = True
            logger.error(f"Unable to read the names in {path}: {e}")

    def get(self, sound_id: int) -> str:
        return self.labels.get(sound_id, "")

    def set(self, sound_id: int, name: str):
        name = " ".join(name.split())
        if name == self.get(sound_id):
            return
        if name:
            self.labels[sound_id] = name
        else:
            del self.labels[sound_id]
        self.save()

    def save(self):
        if self.unreadable:
            os.replace(self.path, self.path + ".unreadable")
            self.unreadable = False
        temp_path = f"{self.path}.tmp"
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump({str(sound_id): name for sound_id, name in sorted(self.labels.items())}, f, indent=4, ensure_ascii=False)
        os.replace(temp_path, self.path)

    def display_name(self, sound_id: int, file_name: str) -> str:
        name = self.get(sound_id)
        return f"{name}  ({file_name})" if name else file_name
