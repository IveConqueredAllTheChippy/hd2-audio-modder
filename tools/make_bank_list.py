"""
Makes data/sound_banks.txt out of a list of the sound banks of many versions of
the game: {"builds": {version: {archive: [[bank ID, name], ...]}}, "names": {bank ID: name}}
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main(path: str):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    builds, names = data["builds"], data["names"]
    dates = {version: version.split("_")[0] for version in builds}
    versions = sorted(builds, key=dates.get)
    seen: dict[str, dict[str, list[int]]] = {} # bank -> archive -> versions
    for index, version in enumerate(versions):
        for archive, banks in builds[version].items():
            for bank_id, _ in banks:
                seen.setdefault(bank_id, {}).setdefault(archive, []).append(index)
    with open(os.path.join(ROOT, "data", "sound_banks.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("# Made by tools/make_bank_list.py: bank ID, name, and every archive that it is or was in with the times\n"
                "# (after..before). The dates are those of the versions in which it was not there.\n")
        for bank_id in sorted(seen, key=lambda key: (names.get(key, ""), key)):
            homes = []
            # The newest first, and the archive with the least other things in it
            for archive, indices in sorted(seen[bank_id].items(), key=lambda home: (-home[1][-1], len(builds[versions[home[1][-1]]][home[0]]), home[0])):
                times = []
                for index in indices:
                    if times and times[-1][1] == index:
                        times[-1][1] = index + 1
                    else:
                        times.append([index, index + 1])
                homes.append(" ".join([archive, *(f"{dates[versions[start - 1]] if start else ''}..{dates[versions[end]] if end < len(versions) else ''}" for start, end in times)]))
            f.write("\t".join([bank_id, names.get(bank_id, ""), *homes]) + "\n")
    print(len(seen), "banks of", len(versions), "versions")


if __name__ == "__main__":
    main(sys.argv[1])
