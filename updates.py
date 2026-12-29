"""
Checks GitHub for a newer version of the tool and of the soundbank names.
"""
import os
import threading

from dataclasses import dataclass
from typing import Callable

import requests

from log import logger

REPOSITORY = "IveConqueredAllTheChippy/hd2-audio-modder"
NAMES_REPOSITORY = "RaidingForPants/helldivers_audio_db"
TIMEOUT = 8

SYSTEM_NAMES = {
    "Windows": ("windows", "win64"),
    "Linux": ("linux",),
    "Darwin": ("macos", "darwin", "mac"),
}


@dataclass
class Release:
    version: str
    page: str
    assets: dict[str, str]

    def asset_for(self, system: str) -> str | None:
        for name, url in self.assets.items():
            if any(part in name.lower() for part in SYSTEM_NAMES.get(system, ())):
                return url
        return None


def parse_version(version: str) -> tuple[int, ...]:
    """
    "v1.20" -> (1, 20, 0). Raises ValueError if it isn't a version number.
    """
    parts = [int(part) for part in version.strip().lstrip("vV").split("-")[0].split(".")]
    return tuple(parts + [0]*(3 - len(parts)))


def get_latest_release(repository: str) -> Release:
    response = requests.get(f"https://api.github.com/repos/{repository}/releases/latest", timeout=TIMEOUT)
    response.raise_for_status()
    data = response.json()
    return Release(
        version=data["tag_name"],
        page=data["html_url"],
        assets={asset["name"]: asset["browser_download_url"] for asset in data["assets"]}
    )


def find_update(current_version: str, repository: str = REPOSITORY) -> Release | None:
    release = get_latest_release(repository)
    if parse_version(release.version) > parse_version(current_version):
        return release
    return None


def update_names(database_path: str, current_version: int) -> bool:
    """
    Download a newer names database. The old one stays if anything goes wrong.
    """
    release = get_latest_release(NAMES_REPOSITORY)
    if parse_version(release.version)[0] <= current_version or not release.assets:
        return False
    response = requests.get(next(iter(release.assets.values())), timeout=TIMEOUT)
    response.raise_for_status()
    if not response.content.startswith(b"SQLite format 3\x00"):
        raise ValueError("The downloaded names database is not valid")
    temp_path = f"{database_path}.tmp"
    with open(temp_path, "wb") as f:
        f.write(response.content)
    os.replace(temp_path, database_path)
    return True


def check_in_background(current_version: str, on_update: Callable[[Release], None]):
    def check():
        try:
            release = find_update(current_version)
        except Exception as e:
            logger.info(f"Update check failed: {e}")
            return
        if release is not None:
            on_update(release)
    threading.Thread(target=check, daemon=True).start()
