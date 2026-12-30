"""
Makes the folder and zip file for a release, on the system it is for.

    python -m pip install -r requirements.txt pyinstaller
    python build.py

The encoder (third_party/wem-encoder/build.sh) has to be built before, and
vgmstream is downloaded if its folder isn't there.
"""
import glob
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
NAME = "HD2 Audio Modder"
VGMSTREAM = {
    "Windows": ("vgmstream-win64", "vgmstream-win64.zip"),
    "Linux": ("vgmstream-linux", "vgmstream-linux-cli.tar.gz"),
    "Darwin": ("vgmstream-macos", "vgmstream-mac-cli.tar.gz"),
}
VGMSTREAM_URL = "https://github.com/vgmstream/vgmstream-releases/releases/download/nightly/"


def get_version() -> str:
    with open(os.path.join(ROOT, "audio_modder.py"), encoding="utf-8") as f:
        return re.search(r'^VERSION = "(.+)"', f.read(), re.MULTILINE).group(1)


def add_encoder(folder: str):
    source = os.path.join(ROOT, "third_party", "wem-encoder")
    program = "encode.exe" if platform.system() == "Windows" else "encode"
    os.makedirs(folder, exist_ok=True)
    shutil.copy(os.path.join(source, "build", program), folder)
    for file in ("packed_codebooks_aoTuV_603.bin", "LICENSE", "THIRD_PARTY.md"):
        shutil.copy(os.path.join(source, file), folder)


def add_vgmstream(folder: str):
    name, archive = VGMSTREAM[platform.system()]
    source = os.path.join(ROOT, name)
    if not os.path.exists(source):
        path, _ = urllib.request.urlretrieve(VGMSTREAM_URL + archive)
        if archive.endswith(".zip"):
            with zipfile.ZipFile(path) as f:
                f.extractall(source)
        else:
            with tarfile.open(path) as f:
                f.extractall(source, filter="data")
    shutil.copytree(source, os.path.join(folder, name), dirs_exist_ok=True)


def main():
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", NAME,
                    "--icon", os.path.join(ROOT, "icon.ico"), "--collect-all", "tkinterdnd2",
                    "--distpath", os.path.join(ROOT, "dist"), "--workpath", os.path.join(ROOT, "build"), "--specpath", os.path.join(ROOT, "build"),
                    os.path.join(ROOT, "audio_modder.py")], check=True)
    folder = os.path.join(ROOT, "dist", NAME)
    for path in glob.glob(os.path.join(folder, "_internal", "api-ms-win-*.dll")) + glob.glob(os.path.join(folder, "_internal", "ucrtbase.dll")):
        os.remove(path) # parts of Windows 10 and later, some Python distributions have old copies
    for file in ("azure.tcl", "icon.ico", "LICENSE", "THIRD_PARTY.md", "README.md"):
        shutil.copy(os.path.join(ROOT, file), folder)
    shutil.copytree(os.path.join(ROOT, "theme"), os.path.join(folder, "theme"), dirs_exist_ok=True)
    shutil.copytree(os.path.join(ROOT, "data"), os.path.join(folder, "data"), dirs_exist_ok=True)
    add_encoder(os.path.join(folder, "wem-encoder"))
    add_vgmstream(folder)
    system = {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}[platform.system()]
    print(shutil.make_archive(os.path.join(ROOT, "dist", f"hd2-audio-modder-{get_version()}-{system}"), "zip", os.path.join(ROOT, "dist"), NAME))


if __name__ == "__main__":
    main()
