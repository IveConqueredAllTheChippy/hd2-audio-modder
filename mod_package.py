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
    manifest = {
        "Guid": guid or str(uuid.uuid4()),
        "Name": name,
        "Description": description,
    }
    if icon_name:
        manifest["IconPath"] = icon_name
    return manifest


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


def list_patches(path: str) -> list[str]:
    """
    The patches in the zip of a mod, which can have several versions to choose from

    @exception
    - ValueError: there are none
    """
    try:
        with zipfile.ZipFile(path) as package:
            names = [name for name in package.namelist() if re.search(r"\.patch_\d+$", name)]
    except zipfile.BadZipFile as e:
        raise ValueError(f"{os.path.basename(path)} can't be opened: {e}")
    if not names:
        raise ValueError(f"{os.path.basename(path)} has no patch file in it.")
    return names


def unpack_patch(path: str, patch: str, folder: str) -> str:
    """
    Unpack one of the patches into a new folder and return its path

    @exception
    - ValueError
    """
    try:
        with zipfile.ZipFile(path) as package:
            os.makedirs(folder, exist_ok=True)
            folder = tempfile.mkdtemp(dir=folder)
            for name in patch, patch + ".stream", patch + ".gpu_resources":
                if name in package.namelist():
                    # Only the last part of the name, so nothing ends up outside of the folder
                    with package.open(name) as source, open(os.path.join(folder, re.split(r"[/\\]", name)[-1]), "wb") as f:
                        shutil.copyfileobj(source, f)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as e:
        raise ValueError(f"{os.path.basename(path)} can't be unpacked: {e}")
    return os.path.join(folder, re.split(r"[/\\]", patch)[-1])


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
