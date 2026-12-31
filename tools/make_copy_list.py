"""
Makes data/sound_copies.txt out of the installed game. Usage: make_copy_list.py <data folder of the game>
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import slim

from bank_list import BankList
from const import VORBIS
from core import GameArchive
from db import FriendlyNameLookup
from sound_copies import write_copies


def main(folder: str, output: str | None = None):
    slim.slim_init(folder)
    game = slim.get_game()
    archives = sorted({bank.archive for bank in BankList(FriendlyNameLookup(os.path.join(ROOT, "friendlynames.db"))).query(has=game.has)})
    banks_of: dict[int, set[int]] = {}
    for index, name in enumerate(archives):
        print(f"{index + 1} of {len(archives)}: {name}")
        try:
            archive = GameArchive.from_file(os.path.join(folder, name))
        except Exception as e: # one damaged file doesn't spoil the list
            print(f"    left out: {e}")
            continue
        for bank_id, bank in archive.get_wwise_banks().items() if archive is not None else ():
            for entry in bank.hierarchy.entries.values() if bank.hierarchy is not None else ():
                for source in getattr(entry, "sources", ()):
                    if source.plugin_id == VORBIS:
                        banks_of.setdefault(source.source_id, set()).add(bank_id)
    write_copies(banks_of, *([output] if output else []))


if __name__ == "__main__":
    main(*sys.argv[1:3])
