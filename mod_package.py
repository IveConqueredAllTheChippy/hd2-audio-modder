"""
Puts a patch in a zip file that the mod managers (Arsenal, HD2MM) can install
"""
import json
import os
import re
import shutil
import tempfile
import uuid
import zipfile

PATCH_NAME = "9ba626afa44a3aa3.patch_0"
ICON_TYPES = (".png", ".jpg", ".jpeg", ".webp")


def safe_file_name(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", name):
        name += "_mod"
    return name or "My sound mod"


def create_manifest(name: str, description: str = "", icon_name: str = "", guid: str = "") -> dict:
    return {
        "Guid": guid or str(uuid.uuid4()),
        "Name": name,
        "Description": description,
        "IconPath": icon_name,
    }


def read_manifest(path: str) -> dict:
    """
    The manifest of an existing zip; empty if there is none
    """
    try:
        with zipfile.ZipFile(path) as package:
            manifest = json.loads(package.read("manifest.json").decode("utf-8-sig"))
        return manifest if isinstance(manifest, dict) else {}
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return {}


def write_package(mod, output_file: str, name: str, description: str = "", icon: str = ""):
    """
    @exception
    - ValueError: nothing was changed
    """
    icon_name = "icon" + os.path.splitext(icon)[1].lower() if icon else ""
    # An update of a mod keeps its Guid, so mod managers replace the old version
    guid = read_manifest(output_file).get("Guid", "")
    with tempfile.TemporaryDirectory() as folder:
        mod.write_patch(folder, PATCH_NAME)
        patch_files = sorted(os.listdir(folder))
        if not has_changes(mod) or PATCH_NAME not in patch_files:
            raise ValueError("Nothing was changed yet, so there is no mod to export.")
        temp_file = output_file + ".tmp"
        try:
            with zipfile.ZipFile(temp_file, "w", zipfile.ZIP_DEFLATED) as package:
                package.writestr("manifest.json", json.dumps(create_manifest(name, description, icon_name, guid), indent=4, ensure_ascii=False))
                if icon:
                    package.write(icon, icon_name)
                for file in patch_files:
                    package.write(os.path.join(folder, file), file)
            shutil.move(temp_file, output_file)
        finally:
            if os.path.exists(temp_file):
                os.remove(temp_file)


def has_changes(mod) -> bool:
    return any(entry.modified for entries in (mod.get_wwise_streams(), mod.get_wwise_banks(), mod.get_text_banks(), mod.get_video_sources())
               for entry in entries.values())
