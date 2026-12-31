"""
Reads old versions of the game from a version archive, the folder that
BuildArchiver makes: every file is a list of chunks, and chunks that several
versions have in common are stored once.

    index/<date>_<branch>.json.gz   the files of one version
    chunks/<ab>/<abcdef...>.z|.raw  named after the SHA-1 of their contents
"""
import bisect
import gzip
import hashlib
import io
import json
import os
import threading
import zlib

from collections import OrderedDict
from dataclasses import dataclass

CHUNK_MEMORY = 128*1024*1024 # bytes


@dataclass(frozen=True)
class Build:
    key: str # name of its index file
    date: str
    branch: str # "" for the normal one
    title: str = ""

    @property
    def name(self) -> str:
        return f"{self.date} {self.branch}".strip()


class ChunkStore:

    def __init__(self, folder: str):
        self.folder = folder
        self.memory: OrderedDict[str, bytes] = OrderedDict()
        self.size = 0
        self.lock = threading.Lock()

    def get(self, sha: str) -> bytes:
        with self.lock:
            if sha in self.memory:
                self.memory.move_to_end(sha)
                return self.memory[sha]
        data = self._read(sha)
        with self.lock:
            if sha not in self.memory:
                self.memory[sha] = data
                self.size += len(data)
                while self.size > CHUNK_MEMORY and len(self.memory) > 1:
                    self.size -= len(self.memory.popitem(last=False)[1])
        return data

    def _read(self, sha: str) -> bytes:
        for extension in (".z", ".raw"):
            path = os.path.join(self.folder, sha[:2], sha + extension)
            try:
                with open(path, "rb") as f:
                    data = f.read()
            except FileNotFoundError:
                continue
            try:
                data = zlib.decompress(data) if extension == ".z" else data
            except zlib.error:
                data = b""
            if hashlib.sha1(data).hexdigest() != sha:
                raise OSError(f"A part of the version archive is damaged: {path}")
            return data
        raise OSError(f"A part of this game version is missing in the version archive: {sha}")


class ChunkedFile(io.RawIOBase):

    def __init__(self, store: ChunkStore, size: int, chunks: list):
        self.store = store
        self.size = size
        self.chunks = sorted(chunks, key=lambda chunk: chunk[1]) # (SHA-1, offset, length)
        self.offsets = [chunk[1] for chunk in self.chunks]
        self.position = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.position

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        self.position = max(0, offset + {os.SEEK_SET: 0, os.SEEK_CUR: self.position, os.SEEK_END: self.size}[whence])
        return self.position

    def read(self, size: int = -1) -> bytes:
        end = self.size if size is None or size < 0 else min(self.size, self.position + size)
        parts = []
        while self.position < end:
            index = bisect.bisect_right(self.offsets, self.position) - 1
            if index < 0 or self.position >= self.offsets[index] + self.chunks[index][2]:
                raise OSError("The list of this game version has a gap")
            inside = self.position - self.offsets[index]
            part = self.store.get(self.chunks[index][0])[inside:inside + end - self.position]
            if not part:
                raise OSError("The list of this game version doesn't match its parts")
            parts.append(part)
            self.position += len(part)
        return b"".join(parts)

    def readall(self) -> bytes:
        return self.read()


class BuildSource:
    """
    The data folder of one version, for slim.GameData
    """

    def __init__(self, store: ChunkStore, index_path: str):
        with gzip.open(index_path, "rt", encoding="utf-8") as f:
            index = json.load(f)
        self.store = store
        self.files = {}
        for file in index["files"]:
            folder, _, name = file["name"].replace("\\", "/").rpartition("/")
            if folder == "data":
                self.files[name] = file

    def exists(self, name: str) -> bool:
        return name in self.files

    def open(self, name: str) -> ChunkedFile:
        file = self.files[name]
        return ChunkedFile(self.store, file["size"], file["chunks"])


class VersionArchive:

    def __init__(self, folder: str):
        """
        Raises ValueError if the folder is no version archive
        """
        self.folder = folder
        self.store = ChunkStore(os.path.join(folder, "chunks"))
        titles = self._read_titles()
        self.builds: list[Build] = [] # the newest first
        if os.path.isdir(os.path.join(folder, "index")) and os.path.isdir(self.store.folder):
            for file in os.listdir(os.path.join(folder, "index")):
                if file.endswith(".json.gz"):
                    key = file.removesuffix(".json.gz")
                    date, _, branch = key.partition("_")
                    self.builds.append(Build(key, date, branch.removesuffix("None").strip("_").replace("_", " " if branch.endswith("None") else "_"), titles.get((branch, date), "")))
        if not self.builds:
            raise ValueError("This folder is no version archive. It needs the folders index and chunks, which BuildArchiver makes.")
        self.builds.sort(key=lambda build: (build.date, build.branch), reverse=True)

    def _read_titles(self) -> dict[tuple[str, str], str]:
        """
        (branch, date) -> name of the patch
        """
        try:
            with open(os.path.join(self.folder, "builds.json"), encoding="utf-8") as f:
                data = json.load(f)
            return {(branch, date): build["patch_title"] for branch, builds in data.items() for date, build in builds.items()
                    if build.get("patch_title") not in (None, "", "No title")}
        except (OSError, ValueError, AttributeError, TypeError):
            return {}

    def get_build(self, key: str) -> Build | None:
        return next((build for build in self.builds if build.key == key), None)

    def open_build(self, build: Build) -> BuildSource:
        return BuildSource(self.store, os.path.join(self.folder, "index", f"{build.key}.json.gz"))

    def folder_of(self, build: Build) -> str:
        """
        A name for the data folder of this version, which doesn't exist on the disk
        """
        return os.path.join(self.folder, build.key, "data")


def find_archive(path: str) -> VersionArchive:
    """
    Accept the folder itself or one that is in it
    """
    for folder in (path, os.path.dirname(path)):
        try:
            return VersionArchive(folder)
        except ValueError as e:
            error = e
    raise error
