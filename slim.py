"""
Reads the archives of Helldivers 2, as separate files or packed in bundles
(bundles.nxa), from the folder of the game or from a version archive
"""
import os
import struct
import sys

from lz4 import block

# chunk type flags
START = 0x02

# compression
COMPRESSED = 0x03

DSAR_MAGIC = b"DSAR"
PARTS = ("", ".gpu_resources", ".stream")
UNUSED = ".gpu_resources" # models and pictures


class FolderSource:
    """
    The data folder of an installed game
    """

    def __init__(self, folder: str):
        self.folder = folder

    def exists(self, name: str) -> bool:
        return os.path.isfile(os.path.join(self.folder, name))

    def open(self, name: str):
        return open(os.path.join(self.folder, name), "rb")


class Dsar:
    """
    A file of compressed chunks
    """

    def __init__(self, file):
        self.file = file
        header = file.read(0x20)
        if header[:4] != DSAR_MAGIC:
            raise ValueError("not a DSAR file")
        count, = struct.unpack_from("<I", header, 8)
        table = file.read(0x20*count)
        # uncompressed offset, compressed offset, uncompressed size, compressed size, compression, flags
        self.chunks = [struct.unpack_from("<QQIIBB", table, 0x20*index) for index in range(count)]
        self.by_offset = {chunk[0]: index for index, chunk in enumerate(self.chunks)}

    def read_chunk(self, index: int) -> bytes:
        _, offset, size, compressed_size, compression, _ = self.chunks[index]
        self.file.seek(offset)
        data = self.file.read(compressed_size)
        return block.decompress(data, uncompressed_size=size) if compression == COMPRESSED else data

    def read_all(self) -> bytes:
        return b"".join(self.read_chunk(index) for index in range(len(self.chunks)))

    def read(self, offset: int, size: int) -> bytes:
        """
        offset: has to be the start of a chunk
        """
        index = self.by_offset[offset]
        data, length = [], 0
        while length < size and index < len(self.chunks):
            data.append(self.read_chunk(index))
            length += len(data[-1])
            index += 1
        return b"".join(data)[:size]


class GameData:

    def __init__(self, source):
        self.source = source
        self.bundles: dict[int, Dsar] = {}
        self.packages: dict[str, tuple[int, list[tuple[int, int, int]]]] = {} # name -> size, (offset in the package, offset in the bundle, bundle)
        if source.exists("bundles.nxa"):
            self._read_package_list()

    def _read_package_list(self):
        with self.source.open("bundles.nxa") as f:
            data = Dsar(f).read_all()
        count, = struct.unpack_from("<I", data, 0x10)
        for index in range(count):
            size, name_offset, item_count, item_offset = struct.unpack_from("<QIII", data, 0x18 + index*0x18)
            name = data[name_offset:data.index(b"\0", name_offset)].decode()
            items = [struct.unpack_from("<QI3xB", data, item_offset + 0x10*item) for item in range(item_count)]
            self.packages[name] = (size, items)

    def has(self, name: str) -> bool:
        return name in self.packages or self.source.exists(name)

    def _bundle(self, index: int) -> Dsar:
        if index not in self.bundles:
            self.bundles[index] = Dsar(self.source.open(f"bundles.{index:02d}.nxa"))
        return self.bundles[index]

    def _read_part(self, name: str) -> bytes | bytearray:
        if self.source.exists(name):
            with self.source.open(name) as f:
                return read_file(f)
        if name not in self.packages:
            return bytearray()
        size, items = self.packages[name]
        result = bytearray(size)
        for index, (offset, bundle_offset, bundle) in enumerate(items):
            end = items[index + 1][0] if index + 1 < len(items) else size
            data = self._bundle(bundle).read(bundle_offset, end - offset)
            result[offset:offset+len(data)] = data
        return result

    def load(self, name: str) -> tuple[bytes | bytearray, bytes | bytearray, bytes | bytearray]:
        """
        The three parts of an archive: contents, gpu_resources (always left
        out) and stream. They are empty if they don't exist.
        """
        try:
            return tuple(self._read_part(name + part) if part != UNUSED else b"" for part in PARTS)
        finally:
            for bundle in self.bundles.values():
                bundle.file.close()
            self.bundles = {}


def read_file(f) -> bytes:
    is_compressed = f.read(4) == DSAR_MAGIC
    f.seek(0)
    return Dsar(f).read_all() if is_compressed else f.read()


_game: GameData | None = None
_other_versions: dict[str, GameData] = {}


def slim_init(folder: str):
    """
    Choose the folder of the installed game
    """
    global _game
    _game = None
    _game = GameData(FolderSource(folder))


def get_game() -> GameData | None:
    return _game


def add_version(folder: str, source):
    """
    Read archives in this folder, which doesn't have to exist, from another source
    """
    _other_versions[os.path.normcase(folder)] = GameData(source)


def get_version(folder: str) -> GameData | None:
    return _other_versions.get(os.path.normcase(folder))


def load_package(path: str) -> tuple[bytes | bytearray, bytes | bytearray, bytes | bytearray]:
    folder, name = os.path.split(path)
    version = get_version(folder)
    if version is not None:
        return version.load(name)
    if folder and os.path.exists(path):
        return tuple(_read_loose(path + part) if part != UNUSED else b"" for part in PARTS)
    if _game is None:
        return bytearray(), bytearray(), bytearray()
    return _game.load(name)


def _read_loose(path: str) -> bytes | bytearray:
    if not os.path.exists(path):
        return bytearray()
    with open(path, "rb") as f:
        return read_file(f)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: <game data folder> <package name> [<output folder>]")
        sys.exit()
    slim_init(sys.argv[1])
    for part, content in zip(PARTS, load_package(sys.argv[2])):
        if content:
            with open(os.path.join(sys.argv[3] if len(sys.argv) > 3 else ".", sys.argv[2] + part), "wb") as f:
                f.write(content)
