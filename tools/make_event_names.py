"""
Makes data/event_names.txt from a list of names.

    python tools/make_event_names.py names.txt ids.txt

names.txt: one name per line, for example hashes/thinhashes.txt of Filediver
ids.txt: the Wwise IDs that occur in the game, one number per line. Only their names are kept.
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sound_events import EVENT_NAMES_PATH, load_names, wwise_id

HEADER = """# Names of the sound events, switches and parameters of Helldivers 2.
# The game only contains the numbers (FNV-1). The names were found by Filediver,
# its contributors and the Norftech edition of it, see THIRD_PARTY.md.
"""


def main(names_path: str, ids_path: str):
    with open(ids_path, encoding="utf-8") as f:
        ids = {int(line) for line in f if line.strip()}
    names = load_names() if os.path.exists(EVENT_NAMES_PATH) else {}
    with open(names_path, encoding="utf-8") as f:
        for name in map(str.strip, f):
            if name and not name.startswith("//") and wwise_id(name) in ids:
                names.setdefault(wwise_id(name), name)
    with open(EVENT_NAMES_PATH, "w", encoding="utf-8", newline="\n") as f:
        f.write(HEADER + "".join(f"{name}\n" for name in sorted(names.values())))
    print(f"{len(names)} names")


if __name__ == "__main__":
    main(*sys.argv[1:])
