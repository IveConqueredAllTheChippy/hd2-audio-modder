"""
Which sound banks there are and which archives they are in. This adds to
friendlynames.db, which only knows a part of the banks of the current game and
nothing about older versions.
"""
import os
import re

from dataclasses import dataclass
from typing import Callable

import db

from env import DIR
from log import logger

BANKS_PATH = os.path.join(DIR, "data", "sound_banks.txt")
KINDS = {
    "wep": "Weapon", "weapons": "Weapons", "stratagem": "Stratagem", "stratagems": "Stratagem", "obj": "Objective", "obbj": "Objective",
    "env": "Surroundings", "haz": "Hazard", "foley": "Movement", "gore": "Gore", "music": "Music", "ui": "Menu", "vo": "Voices",
    "bots": "Bot", "bugs": "Bug", "cyborg": "Bot, Cyborg", "illuminates": "Illuminate", "vehicle": "Vehicle", "vehi": "Vehicle", "seaf": "SEAF",
}
LANGUAGES = {"us": "English"} # the only one that the list has


@dataclass(frozen=True)
class Home:
    """
    An archive that a bank is in, and in which versions of the game
    """
    archive: str
    times: tuple[tuple[str, str], ...] # after this date, and before this one ("" for no limit)

    def existed(self, date: str) -> bool:
        return any(after < date and (not before or date < before) for after, before in self.times)


@dataclass(frozen=True)
class KnownBank:
    id: str
    name: str
    homes: tuple[Home, ...] # the best one first


def readable_name(name: str, bank_id: str = "") -> str:
    """
    content/audio/wep_sniper_rifle_duo is shown as "Weapon, Sniper Rifle Duo"
    """
    if not name:
        return f"Without a name, {bank_id}"
    words = [word for word in re.split(r"[_ ]+", name.rsplit("/", 1)[-1]) if word]
    kind = KINDS.get(words[0].lower()) if len(words) > 1 else None
    text = " ".join(word if any(letter.isupper() for letter in word) else word.capitalize() for word in (words[1:] if kind else words))
    return f"{kind}, {text}" if kind else text


def load_known_banks(path: str = BANKS_PATH) -> dict[str, KnownBank]:
    banks: dict[str, KnownBank] = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip() and not line.startswith("#"):
                    bank_id, name, *homes = line.rstrip("\n").split("\t")
                    banks[bank_id] = KnownBank(bank_id, name, tuple(map(_read_home, homes)))
    except (OSError, ValueError) as e:
        logger.error(f"The list of sound banks could not be read: {e}")
    return banks


def _read_home(text: str) -> Home:
    archive, *times = text.split()
    return Home(archive, tuple((after, before) for after, before in (time.split("..") for time in times)))


class BankList:

    def __init__(self, lookup: "db.FriendlyNameLookup | None", known: dict[str, KnownBank] | None = None):
        self.lookup = lookup
        self.known = load_known_banks() if known is None else known

    def query(self, language: str = "", has: Callable[[str], bool] | None = None, date: str = "") -> list[db.LookupResult]:
        """
        has: tells if an archive exists in the version of the game that is open
        date: of an old version of the game
        """
        results = []
        named = {bank.id: bank for bank in (self.lookup.query_soundbanks() if self.lookup is not None else ())}
        for bank_id in [*named, *(bank_id for bank_id in self.known if bank_id not in named)]:
            bank = named.get(bank_id)
            name = bank.name if bank is not None else self.known[bank_id].name
            spoken = bank.language if bank is not None else self._language(name)
            if language and spoken not in (language, "none"):
                continue
            archive = self._archive_of(bank_id, bank.archive if bank is not None else "", has, date)
            if archive:
                friendly = bank.friendlyname if bank is not None and (bank.friendlyname != name or "/" not in name) else readable_name(name, bank_id)
                results.append(db.LookupResult(bank_id, name, friendly, archive, spoken))
        return results

    def find(self, bank_id: int | str, has: Callable[[str], bool] | None = None, date: str = "") -> str:
        """
        The archive of a bank, or "" if it isn't known
        """
        result = self.lookup.lookup_soundbank(str(bank_id)) if self.lookup is not None else None
        return self._archive_of(str(bank_id), result.archive if result is not None and result.success else "", has, date)

    def _archive_of(self, bank_id: str, archive: str, has, date: str) -> str:
        homes = self.known[bank_id].homes if bank_id in self.known else ()
        if date and homes:
            candidates = [home.archive for home in homes if home.existed(date)]
        else:
            candidates = ([archive] if archive else []) + [home.archive for home in homes if any(not before for _, before in home.times)]
        return next((candidate for candidate in candidates if has is None or has(candidate)), "")

    @staticmethod
    def _language(name: str) -> str:
        return LANGUAGES.get(name.split("/")[-2], "none") if "/" in name else "none"
