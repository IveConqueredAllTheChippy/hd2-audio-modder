"""
Many sounds are in several sound banks of the game, for example the shots of the
MG-206 are in the bank of the exosuit too. Which one the game plays when they
differ isn't known, so a mod can change all of them.
"""
import os

from env import DIR
from log import logger

COPIES_PATH = os.path.join(DIR, "data", "sound_copies.txt")

_copies: dict[int, tuple[int, ...]] | None = None


def load_copies(path: str = COPIES_PATH) -> dict[int, tuple[int, ...]]:
    """
    Sound -> all banks that it is in, for the sounds that are in several ones
    """
    copies = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip() and not line.startswith("#"):
                    banks, sounds = line.split("\t")
                    banks = tuple(map(int, banks.split()))
                    copies.update((int(sound), banks) for sound in sounds.split())
    except (OSError, ValueError) as e:
        logger.error(f"The list of copied sounds could not be read: {e}")
    return copies


def write_copies(banks_of: dict[int, set[int]], path: str = COPIES_PATH):
    groups: dict[tuple[int, ...], list[int]] = {}
    for sound, banks in banks_of.items():
        if len(banks) > 1:
            groups.setdefault(tuple(sorted(banks)), []).append(sound)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("# Made by tools/make_copy_list.py: IDs of sound banks, IDs of the sounds that are in all of them\n")
        for banks in sorted(groups):
            f.write(f"{' '.join(map(str, banks))}\t{' '.join(map(str, sorted(groups[banks])))}\n")


def other_banks(sounds, open_banks, copies: dict[int, tuple[int, ...]] | None = None) -> dict[int, int]:
    """
    Bank that isn't open -> how many of the sounds are in it too, the most first
    """
    global _copies
    if copies is None:
        if _copies is None:
            _copies = load_copies()
        copies = _copies
    count: dict[int, int] = {}
    for sound in sounds:
        for bank in copies.get(sound, ()):
            if bank not in open_banks:
                count[bank] = count.get(bank, 0) + 1
    return dict(sorted(count.items(), key=lambda item: (-item[1], item[0])))


def changed_sounds(mod) -> list[int]:
    return [sound_id for sound_id, sound in mod.get_audio_sources().items() if sound.modified]


def include_copies(mod, archives: list[str]) -> list[str]:
    """
    Open more archives, and make the changes of the mod in them too. Returns
    the archives that could not be opened.

    archives: paths
    """
    changes = {sound: bytes(mod.get_audio_source(sound).get_data()) for sound in changed_sounds(mod)}
    # The banks count their changed sounds, so all of them have to be there when a sound is changed
    for sound in changes:
        mod.get_audio_source(sound).revert_modifications()
    failed = []
    try:
        for archive in archives:
            try:
                if not mod.load_archive_file(archive) and os.path.basename(archive) not in mod.get_game_archives():
                    failed.append(archive)
            except (OSError, ValueError) as e:
                logger.error(f"Archive {archive} could not be opened: {e}")
                failed.append(archive)
    finally:
        for sound, data in changes.items():
            mod.set_sound(data, [sound])
    return failed
