"""Bounded local discovery of authored scenes and explicit scene packs."""

import argparse
from datetime import datetime
import os
from pathlib import Path
import re
import stat
import sys

from . import scene_pack
from .declarative import PREVIEW_PIXELS, PREVIEW_SIDE
from .exchange import digest, encode
from .fileio import native_error

SCHEMA = "xplanet.local-scene-registry"
VERSION = 1
MAX_CANDIDATES = 96
MAX_DIRECTORY_ENTRIES = 512
MAX_READ_BYTES = 64 * 1024 * 1024
MAX_OVERLAYS = 32
BODY = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,23}")
UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
DIRECTORY = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_DIRECTORY", 0)
SORTS = ("name", "kind", "body", "time")


def _instant(value):
    if isinstance(value, str) and UTC.fullmatch(value):
        try:
            datetime.fromisoformat(value)
            return value
        except ValueError:
            pass
    return None


def _keyword(value):
    return value.lower() if isinstance(value, str) and BODY.fullmatch(value) else None


def _summary(raw, scene_name, *, native_manifest=None):
    """Inspect structure; never invoke a renderer or open referenced assets."""
    scene = scene_pack.read_scene_object(raw, scene_name)
    layers = scene.get("layers", {})
    if not isinstance(layers, dict):
        raise ValueError("Invalid authored layer list")
    native_count = {}
    common_layers = dict(layers)
    for key in scene_pack.NATIVE_LAYER_FIELDS:
        native = layers.get(key, [])
        if (
            not isinstance(native, list)
            or len(native) > MAX_OVERLAYS
            or not all(scene_pack._pathsafe(path) for path in native)
        ):
            raise ValueError("Unsupported native references")
        native_count[key] = len(native)
        if key in common_layers:
            common_layers[key] = []

    # Use the existing pack envelope/path validator for scene fields. Native
    # references can be listed here without being copied or opened; the pack
    # implementation still refuses them.
    if native_manifest is None:
        common_doc = {**scene, "layers": common_layers}
        assets = scene_pack._document_asset_limits(common_doc, scene_name)
    else:
        # The archive has already passed structural integrity checks. Its
        # exact dependency references are data, not a local renderer verdict.
        assets = native_manifest["assets"]
    camera = scene.get("camera", {})
    target = scene.get("target", {})
    output = scene["output"]
    width = output["width"]
    height = output["height"]
    if (
        type(width) is not int
        or type(height) is not int
        or not 1 <= width <= PREVIEW_SIDE
        or not 1 <= height <= PREVIEW_SIDE
        or width * height > PREVIEW_PIXELS
    ):
        raise ValueError("Invalid output dimensions")

    return {
        "body": _keyword(target.get("body", camera.get("body", "earth"))),
        "projection": _keyword(camera.get("projection", "globe")),
        "scene_utc": _instant(scene.get("clock", {}).get("utc")),
        "dimensions": [width, height],
        "native_reference_counts": native_count,
        "packable_reference_subset": native_manifest is None and not any(native_count.values()),
        "asset_count": len(assets),
        "scene_sha256": digest(raw),
    }


def _read_candidate(fd, path, allowance):
    # Precharge the bounded amount before actually opening. Recheck with the
    # shared scene-pack path walker, so a race cannot expand a file's read.
    scope, _, relative = path.partition("/")
    folder = os.open(scope, DIRECTORY, dir_fd=fd)
    try:
        with scene_pack._parent(folder, relative) as (parent, filename):
            info = os.stat(filename, dir_fd=parent, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                return None, 0, "nonregular"
            if info.st_size > (scene_pack.LIMIT if scope == "packs" else scene_pack.SCENE_LIMIT):
                return None, 0, "file-limit"
            if info.st_size > allowance:
                return None, 0, "aggregate-read-limit"
            try:
                raw = scene_pack._approved_bytes(folder, relative, info.st_size)
            except (OSError, ValueError):
                return None, info.st_size, "unreadable-or-changed"
            return raw, info.st_size, None
    finally:
        os.close(folder)


def _candidates(root_fd, scope):
    try:
        fd = os.open(scope, DIRECTORY, dir_fd=root_fd)
    except FileNotFoundError:
        return []
    except OSError:
        raise ValueError(f"The {scope}/ registry scope must be a real directory.") from None
    try:
        names = []
        with os.scandir(fd) as entries:
            for i, item in enumerate(entries, start=1):
                if i > MAX_DIRECTORY_ENTRIES:
                    raise ValueError(f"The {scope}/ registry scope exceeds its entry limit.")
                name = item.name
                if not scene_pack._pathsafe(name):
                    continue
                if scope == "packs":
                    if name.endswith(".xplanet.zip"):
                        names.append(f"{scope}/{name}")
                elif name.lower().endswith((".scene.json", ".scene.toml")):
                    names.append(f"{scope}/{name}")
                elif item.is_dir(follow_symlinks=False):
                    # Only the fixed names used by import_pack; no recursive
                    # walk or scan of the imported bundle's other contents.
                    try:
                        bundle = os.open(name, DIRECTORY, dir_fd=fd)
                    except OSError:
                        continue
                    try:
                        for member in dict.fromkeys(scene_pack.SCENE_MEMBERS.values()):
                            try:
                                info = os.stat(member, dir_fd=bundle, follow_symlinks=False)
                            except OSError:
                                continue
                            # The other format's member name may legally be
                            # an asset directory in this pack version.
                            if not stat.S_ISDIR(info.st_mode):
                                names.append(f"{scope}/{name}/{member}")
                    finally:
                        os.close(bundle)
        return names
    finally:
        os.close(fd)


def _entry(path, raw):
    parts = path.split("/")
    suffix = ".xplanet.zip" if parts[0] == "packs" else ".scene" + Path(parts[1]).suffix
    label = parts[1] if len(parts) == 3 else parts[1][: -len(suffix)]
    fields = {"path": path, "name": label}
    if path.startswith("packs/"):
        pack_sha256 = digest(raw)
        manifest, files = scene_pack.verify_pack(raw)
        member = scene_pack.SCENE_MEMBERS[manifest["version"]]
        native = manifest if manifest["version"] in scene_pack.NATIVE_VERSIONS else None
        info = _summary(files[member], member, native_manifest=native)
        return {
            "id": "pack-sha256:" + pack_sha256,
            "kind": "pack",
            **fields,
            "pack_sha256": pack_sha256,
            "validation": "local-pack-integrity",
            **info,
            "provenance": [
                {
                    "path": name,
                    "source": item["source"],
                    "license": item["license"],
                    "sha256": item["sha256"],
                    "bytes": item["bytes"],
                }
                for name, item in sorted(manifest["assets"].items())
            ],
        }
    info = _summary(raw, parts[-1])
    return {
        "id": "scene-sha256:" + info["scene_sha256"],
        "kind": "scene",
        **fields,
        "pack_sha256": None,
        "validation": "structure-only",
        "provenance": [],
        **info,
    }


def _sort_key(entry, order):
    by_name = entry["name"].casefold(), entry["name"], entry["path"]
    if order == "name":
        return by_name
    if order == "kind":
        return (entry["kind"], *by_name)
    key = entry["scene_utc"] if order == "time" else entry["body"]
    return (key is None, key or "", *by_name)


def inspect(root, *, order="name", kind=None):
    """Read only one explicit local discovery root; return stable JSON metadata."""
    if order not in SORTS or kind not in (None, "scene", "pack"):
        raise ValueError("Unsupported scene registry sort or kind.")
    root = Path(root).expanduser()
    scopes = ("scenes", "packs") if kind is None else ("scenes",) if kind == "scene" else ("packs",)
    entries, refused = [], []
    with scene_pack._directory(root) as fd:
        candidates = [path for scope in scopes for path in _candidates(fd, scope)]
        if len(candidates) > MAX_CANDIDATES:
            raise ValueError("The selected library contains too many registry candidates.")
        allowance = MAX_READ_BYTES
        for path in sorted(candidates, key=lambda name: (name.casefold(), name)):
            try:
                raw, charged, reason = _read_candidate(fd, path, allowance)
            except FileNotFoundError:
                # An ordinary subdirectory without an imported scene
                # is not an error and must not become another discovery root.
                if path.count("/") > 1:
                    continue
                raw, charged, reason = None, 0, "missing"
            except (OSError, ValueError):
                raw, charged, reason = None, 0, "unreadable-or-changed"
            allowance -= charged
            if reason is not None:
                refused.append({"path": path, "reason": reason})
                continue
            try:
                entries.append(_entry(path, raw))
            except (ValueError, TypeError, UnicodeError, RecursionError, KeyError):
                refused.append({"path": path, "reason": "unsupported-or-invalid"})

    return {
        "schema": SCHEMA,
        "version": VERSION,
        "sort": order,
        "entries": sorted(entries, key=lambda entry: _sort_key(entry, order)),
        "refused": refused,
        "candidate_count": len(candidates),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--sort", choices=SORTS, default="name")
    parser.add_argument("--kind", choices=("scene", "pack"), help="Only inspect this kind")
    args = parser.parse_args(argv)
    try:
        result = inspect(args.root, order=args.sort, kind=args.kind)
        print(encode(result).decode(), end="")
        return 0
    except (OSError, ValueError) as error:
        print("Scene registry: " + native_error(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
