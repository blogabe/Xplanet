"""Pack and verify a portable, offline authored-scene replay directory."""

import argparse
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import os
import re
import secrets
import shutil
import stat
import sys
import tomllib

from .fileio import fingerprint, same_directory
from .satellite_record_requirements import refuse_unbound_records
from .scene_pack import _directory, _exclusive_rename, _parent, _pathsafe, _path_consistency

MANIFEST = "replay-bundle.toml"
SCHEMA_VERSION = 1
DOCUMENT_LIMIT = 1024 * 1024
ASSET_LIMIT = 128 * 1024 * 1024
TOTAL_LIMIT = 512 * 1024 * 1024
MAX_ASSETS = 64
CHUNK = 1024 * 1024
SHA = re.compile(r"[0-9a-f]{64}")
DATA_SUFFIXES = {
    ".bsp",
    ".csv",
    ".dat",
    ".gif",
    ".jpeg",
    ".jpg",
    ".otf",
    ".pbm",
    ".pgm",
    ".png",
    ".pnm",
    ".ppm",
    ".tif",
    ".tiff",
    ".tle",
    ".toml",
    ".ttf",
    ".txt",
}
LIVE_PREFIXES = {
    "arcs/eclipse",
    "arcs/storm",
    "images/aurora",
    "images/clouds",
    "images/night-current",
    "markers/aurora",
    "markers/eclipse",
    "markers/norad",
    "markers/quake",
    "markers/santa",
    "markers/storm",
    "markers/updatelabel",
    "markers/volcano",
    "satellites/totalmarker",
}


@dataclass(frozen=True)
class Entry:
    path: str
    size: int
    digest: str


def _relative(value):
    if not _pathsafe(value) or value.casefold() == MANIFEST.casefold():
        raise ValueError(f"Not a portable project-relative file path: {value!r}.")
    return value


def _asset(value):
    path = _relative(value)
    lower = path.casefold()
    if any(
        lower == base or any(lower.startswith(base + separator) for separator in "/.-_")
        for base in LIVE_PREFIXES
    ) or lower.split("/")[0] in {"logs", "live", "runtime", "cache"}:
        raise ValueError(f"Archive the live or runtime asset under a new, dated path: {path}.")
    suffix = Path(path).suffix.lower()
    if suffix in DATA_SUFFIXES or (
        not suffix and lower.split("/")[0] in {"arcs", "markers", "satellites"}
    ):
        return path
    raise ValueError(f"Use an explicitly named replay data file, not code or settings: {path}.")


def _scene_name(path):
    path = _relative(path)
    if not path.lower().endswith(".toml"):
        raise ValueError("The authored scene must be a TOML file.")
    return path


def _read(root, path, limit, copy_to=None):
    """Hash a bounded regular file without following any link in its path."""
    with _parent(root, path) as (folder, name):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(name, flags, dir_fd=folder)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                raise ValueError(f"Not a bounded regular file: {path}.")
            digest = sha256()
            data = bytearray()
            count = 0
            while block := source.read(min(CHUNK, limit - count + 1)):
                count += len(block)
                if count > limit:
                    raise ValueError(f"Replay file exceeds its size limit: {path}.")
                digest.update(block)
                if copy_to is not None:
                    copy_to.write(block)
                elif limit <= DOCUMENT_LIMIT:
                    data.extend(block)
            expected = fingerprint(info)
            if (
                count != info.st_size
                or fingerprint(os.fstat(fd)) != expected
                or fingerprint(os.stat(name, dir_fd=folder, follow_symlinks=False)) != expected
            ):
                raise ValueError(f"Replay file changed while reading: {path}.")
    return Entry(path, count, digest.hexdigest()), bytes(data)


def _write(root, path, writer):
    with _parent(root, path, create=True) as (folder, name):
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(name, flags, 0o600, dir_fd=folder)
        with os.fdopen(fd, "wb") as stream:
            result = writer(stream)
            stream.flush()
            os.fsync(fd)
        os.fsync(folder)
    return result


def _document(raw, title):
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ValueError(f"Invalid UTF-8 TOML in {title}.") from None


def _scene_refs(raw, path):
    scene = _document(raw, path)
    if (
        type(scene.get("schema_version")) is not int
        or scene["schema_version"] != 1
        or not {"maps", "output"} <= scene.keys()
    ):
        raise ValueError("Use an authored renderer TOML scene with schema_version = 1.")
    refuse_unbound_records(scene, "Offline replay bundle")
    refs = []

    def table(name):
        value = scene.get(name, {})
        if not isinstance(value, dict):
            raise ValueError(f"Expected a [{name}] table in the authored scene.")
        return value

    def scalar(source, keys):
        refs.extend(_asset(source[key]) for key in keys if key in source)

    def arrays(source, keys):
        for key in keys:
            if key in source:
                value = source[key]
                if not isinstance(value, list):
                    raise ValueError(f"Expected an array of project-relative paths for {key}.")
                refs.extend(_asset(item) for item in value)

    scalar(scene, ("palette",))
    scalar(table("maps"), ("day", "night", "cloud", "bump", "specular"))
    scalar(table("output"), ("background_image",))
    scalar(table("camera"), ("observer_track",))
    scalar(table("label"), ("font",))
    layers = table("layers")
    scalar(layers, ("stars",))
    arrays(layers, ("markers", "optional_markers", "arcs", "sky_arcs", "satellites"))
    arrays(table("spice"), ("kernels",))
    return set(refs)


def _require_refs(scene_raw, scene, assets):
    if missing := _scene_refs(scene_raw, scene) - set(assets):
        raise ValueError(
            "Declare every referenced input with --asset: " + ", ".join(sorted(missing))
        )


def _manifest(scene, entries):
    # Portable paths permit neither quotes nor escapes.
    payload = [f"schema_version = {SCHEMA_VERSION}", f'scene = "{scene}"']
    for entry in entries:
        payload.extend(
            (
                "",
                "[[files]]",
                f'path = "{entry.path}"',
                f"size = {entry.size}",
                f'sha256 = "{entry.digest}"',
            )
        )
    return ("\n".join(payload) + "\n").encode("utf-8")


def _entries(raw):
    value = _document(raw, MANIFEST)
    if (
        value.keys() != {"schema_version", "scene", "files"}
        or type(value["schema_version"]) is not int
        or value["schema_version"] != SCHEMA_VERSION
        or not isinstance(value["files"], list)
        or not 1 <= len(value["files"]) <= MAX_ASSETS + 1
    ):
        raise ValueError("Unsupported replay bundle manifest.")
    scene = _scene_name(value["scene"])
    entries = {}
    for item in value["files"]:
        if not isinstance(item, dict) or item.keys() != {"path", "size", "sha256"}:
            raise ValueError("Invalid replay manifest file entry.")
        path = _relative(item["path"])
        if path != scene:
            _asset(path)
        limit = DOCUMENT_LIMIT if path == scene else ASSET_LIMIT
        size, digest = item["size"], item["sha256"]
        if (
            path in entries
            or type(size) is not int
            or not 0 <= size <= limit
            or not isinstance(digest, str)
            or not SHA.fullmatch(digest)
        ):
            raise ValueError(f"Invalid or duplicate replay manifest entry: {path}.")
        entries[path] = Entry(path, size, digest)
    if scene not in entries or sum(item.size for item in entries.values()) > TOTAL_LIMIT:
        raise ValueError("Missing scene or replay bundle exceeds its size limit.")
    _path_consistency(set(entries) | {MANIFEST})
    return scene, entries


def _inventory(fd, paths):
    expected = {}
    for path in (*paths, MANIFEST):
        parts = path.split("/")
        node = expected
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = None

    def check(folder, tree):
        # The expected tree bounds recursion; no walking arbitrary directories.
        with os.scandir(folder) as children:
            names = set()
            for child in children:
                if child.name not in tree:
                    raise ValueError(
                        f"Unlisted file or directory in replay bundle: {child.name!r}."
                    )
                names.add(child.name)
        if names != tree.keys():
            raise ValueError("Replay bundle is missing one or more listed files.")
        for name, nested in tree.items():
            if nested is not None:
                flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                child_fd = os.open(name, flags, dir_fd=folder)
                try:
                    check(child_fd, nested)
                finally:
                    os.close(child_fd)

    check(fd, expected)


def _verify(root):
    _, raw = _read(root, MANIFEST, DOCUMENT_LIMIT)
    scene, entries = _entries(raw)
    _inventory(root, entries)
    for path, entry in entries.items():
        limit = DOCUMENT_LIMIT if path == scene else ASSET_LIMIT
        actual, data = _read(root, path, limit)
        if actual != entry:
            raise ValueError(f"Replay file size or SHA-256 does not match: {path}.")
        if path == scene:
            _require_refs(data, scene, entries.keys() - {scene})
    return scene, len(entries) - 1


def verify(path):
    """Return the project-relative scene path and number of assets verified."""
    path = Path(path).expanduser().absolute()
    with _directory(path) as root:
        return _verify(root)


def pack(project, scene, assets, destination):
    """Stage a new directory and publish only after verifying it."""
    scene = _scene_name(scene)
    assets = [_asset(asset) for asset in assets]
    if scene in assets or len(assets) != len(set(assets)) or len(assets) > MAX_ASSETS:
        raise ValueError("Declare at most 64 distinct assets; do not list the scene as an asset.")
    _path_consistency({scene, MANIFEST, *assets})
    project = Path(project).expanduser().absolute()
    target = Path(destination).expanduser().absolute()
    if not target.name or not all(char.isprintable() for char in target.name):
        raise ValueError("Choose a new output directory with a printable name.")
    with _directory(project) as source, _directory(target.parent) as parent:
        _, scene_raw = _read(source, scene, DOCUMENT_LIMIT)
        _require_refs(scene_raw, scene, assets)
        stage = ".xplanet-replay-" + secrets.token_hex(12)
        os.mkdir(stage, 0o700, dir_fd=parent)
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        stage_fd = os.open(stage, flags, dir_fd=parent)
        try:
            _write(stage_fd, scene, lambda out: out.write(scene_raw))
            entries = [Entry(scene, len(scene_raw), sha256(scene_raw).hexdigest())]
            remaining = TOTAL_LIMIT - len(scene_raw)
            for asset in sorted(assets):
                limit = min(ASSET_LIMIT, remaining)
                entry, _ = _write(stage_fd, asset, lambda out: _read(source, asset, limit, out))
                entries.append(entry)
                remaining -= entry.size
            _write(stage_fd, MANIFEST, lambda out: out.write(_manifest(scene, entries)))
            _verify(stage_fd)
            os.fsync(stage_fd)
            same_directory(project, source)
            same_directory(target.parent, parent)
            same_directory(target.parent / stage, stage_fd)
            _exclusive_rename(parent, stage, parent, target.name)
            os.fsync(parent)
        finally:
            try:
                current = os.stat(stage, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                held = os.fstat(stage_fd)
                if (current.st_dev, current.st_ino) == (held.st_dev, held.st_ino):
                    shutil.rmtree(stage, dir_fd=parent)
            finally:
                os.close(stage_fd)
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("pack", help="write a new directory without overwriting")
    create.add_argument("--root", required=True, type=Path, help="source project root")
    create.add_argument("--scene", required=True, help="project-relative authored scene TOML")
    create.add_argument(
        "--asset", action="append", default=[], help="project-relative asset; repeat"
    )
    create.add_argument("--output", required=True, type=Path, help="new bundle directory")
    check = commands.add_parser("verify", help="verify the manifest and exact file contents")
    check.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    if sys.platform != "darwin" and not sys.platform.startswith("linux"):
        print("Replay bundle packaging and verification require macOS or Linux.", file=sys.stderr)
        return 1
    try:
        if args.command == "pack":
            target = pack(args.root, args.scene, args.asset, args.output)
            print(f"Created replay bundle: {target}")
        else:
            scene, count = verify(args.directory)
            print(f"Verified replay bundle: {scene} ({count} assets)")
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Replay bundle: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
