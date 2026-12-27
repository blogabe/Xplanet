"""Pack and verify a portable, offline authored-scene replay directory."""

import argparse
import asyncio
from dataclasses import dataclass
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import os
import re
import secrets
import shutil
import stat
import time
import sys
import tomllib
from tempfile import TemporaryDirectory

from .fileio import fingerprint, same_directory
from .satellite_record_requirements import refuse_unbound_records
from .scene_pack import (
    _directory,
    _exclusive_rename,
    _parent,
    _pathsafe,
    _path_consistency,
    _native_asset_limits,
    _native_source_paths,
    _portable_native_report,
    _native_inventory_difference,
    _publish,
)
from .exchange import encode
from .native_dependencies import Inspector, parse_report
from .selection import read_file
from .replay import ReplayRange, timeline_time

MANIFEST = "replay-bundle.toml"
SCHEMA_VERSION = 1
NATIVE_SCHEMA_VERSION = 2
NATIVE_REPORT = "native-dependencies.json"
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
    if not _pathsafe(value) or value.casefold() in (MANIFEST.casefold(), NATIVE_REPORT.casefold()):
        raise ValueError(f"Not a portable project-relative file path: {value!r}.")
    return value


def is_live_asset(path):
    """Shared lexical policy for known live producers and runtime roots."""
    lower = path.casefold()
    return lower.split("/")[0] in {"logs", "live", "runtime", "cache"} or any(
        lower == base or any(lower.startswith(base + separator) for separator in "/.-_")
        for base in LIVE_PREFIXES
    )


def _asset(value, *, native=False):
    path = _relative(value)
    lower = path.casefold()
    if is_live_asset(path):
        raise ValueError(f"Archive the live or runtime asset under a new, dated path: {path}.")
    suffix = Path(path).suffix.lower()
    if (
        suffix in DATA_SUFFIXES
        or (native and (suffix in {".200", ".405", ".406", ".bin"} or path == "stars/BSC"))
        or (not suffix and lower.split("/")[0] in {"arcs", "markers", "satellites"})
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


def _manifest(scene, entries, *, report_sha=None, renderer_sha=None):
    # Portable paths permit neither quotes nor escapes.
    version = NATIVE_SCHEMA_VERSION if report_sha is not None else SCHEMA_VERSION
    payload = [f"schema_version = {version}", f'scene = "{scene}"']
    if report_sha is not None:
        payload.extend(
            (f'native_report_sha256 = "{report_sha}"', f'renderer_sha256 = "{renderer_sha}"')
        )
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
    native = value.get("schema_version") == NATIVE_SCHEMA_VERSION
    expected = {"schema_version", "scene", "files"}
    if native:
        expected.update(("native_report_sha256", "renderer_sha256"))
    if (
        value.keys() != expected
        or type(value["schema_version"]) is not int
        or value["schema_version"] not in (SCHEMA_VERSION, NATIVE_SCHEMA_VERSION)
        or not isinstance(value["files"], list)
        or not 1 <= len(value["files"]) <= MAX_ASSETS + 1
    ):
        raise ValueError("Unsupported replay bundle manifest.")
    if native and any(
        not isinstance(value[key], str) or not SHA.fullmatch(value[key])
        for key in ("native_report_sha256", "renderer_sha256")
    ):
        raise ValueError("Invalid native replay provenance digest.")
    scene = _scene_name(value["scene"])
    entries = {}
    for item in value["files"]:
        if not isinstance(item, dict) or item.keys() != {"path", "size", "sha256"}:
            raise ValueError("Invalid replay manifest file entry.")
        path = _relative(item["path"])
        if path != scene:
            _asset(path, native=native)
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
    _path_consistency(set(entries) | {MANIFEST, NATIVE_REPORT})
    return scene, entries, value.get("native_report_sha256")


def _inventory(fd, paths, *, native=False):
    expected = {}
    for path in (*paths, MANIFEST, *((NATIVE_REPORT,) if native else ())):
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


def _native_policy(report):
    paths, stamps = _native_asset_limits(
        report, asset_limit=ASSET_LIMIT, max_assets=MAX_ASSETS, allow_jpl=True
    )
    # Even absent optional paths may be mutable producer paths. Do not bind
    # or copy them into an offline snapshot under those names.
    for row in report["entries"]:
        if row["scope"] == "project":
            _asset(row["path"], native=True)
            # Source links are checked by the common static producer policy
            # before copying; portable stored reports contain no aliases.
    return paths, stamps


def _match_entries(report, entries, scene):
    paths, stamps = _native_policy(report)
    if set(paths) != set(entries) - {scene}:
        missing, extra = set(paths) - set(entries), set(entries) - set(paths) - {scene}
        raise ValueError(
            "Replay must bind exactly the native present project dependencies: "
            f"missing={sorted(missing)}, extra={sorted(extra)}."
        )
    if any((entries[key].size, entries[key].digest) != stamp for key, stamp in stamps.items()):
        raise ValueError("Replay asset size or SHA-256 disagrees with native dependencies.")


def _verify(root):
    _, raw = _read(root, MANIFEST, DOCUMENT_LIMIT)
    scene, entries, report_sha = _entries(raw)
    _inventory(root, entries, native=report_sha is not None)
    report = None
    if report_sha is not None:
        entry, report_raw = _read(root, NATIVE_REPORT, DOCUMENT_LIMIT)
        if entry.digest != report_sha:
            raise ValueError("Native replay dependency report SHA-256 does not match.")
        report = parse_report(report_raw)
        if report != _portable_native_report(report):
            raise ValueError("Portable native dependencies must not contain source aliases.")
        _match_entries(report, entries, scene)
    for path, entry in entries.items():
        limit = DOCUMENT_LIMIT if path == scene else ASSET_LIMIT
        actual, data = _read(root, path, limit)
        if actual != entry:
            raise ValueError(f"Replay file size or SHA-256 does not match: {path}.")
        if path == scene:
            if report is None:
                _require_refs(data, scene, entries.keys() - {scene})
            scene_raw = data
    return scene, entries, report, scene_raw, sha256(raw).hexdigest()


def _match_inventory(inspector, root, scene, source, expected, *, expected_identity=None):
    actual = inspector.inventory(root / scene, root, source, expected_identity=expected_identity)
    if actual != expected:
        raise ValueError(
            "Native replay dependency inventory changed or does not match the bundle: "
            + _native_inventory_difference(expected, actual)
            + "."
        )


def _certify(inspector, root, scene, source, report):
    _match_inventory(inspector, root, scene, source, report)
    inspector.validate_stage(root / scene, root, source)
    _match_inventory(inspector, root, scene, source, report)


def verify(path, *, renderer=None):
    """Return verified scene path and asset count; native v2 needs an actual renderer."""
    path = Path(path).expanduser().absolute()
    with _directory(path) as root:
        expected = _verify(root)
        scene, entries, report, source, _manifest_sha = expected
        if report is not None:
            if renderer is None:
                raise ValueError(
                    "Native replay bundles require an explicit compatible renderer for verification."
                )
            inspector = Inspector(renderer)
            _certify(inspector, path, scene, source, report)
            if _verify(root) != expected:
                raise ValueError("Replay bundle changed during native verification.")
            same_directory(path, root)
        return scene, len(entries) - 1


def pack(project, scene, assets, destination, *, renderer=None):
    """Stage a new directory and publish only after verifying it."""
    scene = _scene_name(scene)
    assets = [_asset(asset, native=renderer is not None) for asset in assets]
    if scene in assets or len(assets) != len(set(assets)) or len(assets) > MAX_ASSETS:
        raise ValueError("Declare at most 64 distinct assets; do not list the scene as an asset.")
    _path_consistency({scene, MANIFEST, NATIVE_REPORT, *assets})
    project = Path(project).expanduser().absolute()
    target = Path(destination).expanduser().absolute()
    if not target.name or not all(char.isprintable() for char in target.name):
        raise ValueError("Choose a new output directory with a printable name.")
    with _directory(project) as source, _directory(target.parent) as parent:
        _, scene_raw = _read(source, scene, DOCUMENT_LIMIT)
        inspector = Inspector(renderer) if renderer is not None else None
        report = report_raw = None
        if inspector is None:
            _require_refs(scene_raw, scene, assets)
        else:
            exact, source_identity = read_file(project / scene, DOCUMENT_LIMIT)
            if exact != scene_raw:
                raise ValueError("Replay source changed before native inspection.")
            report = inspector.inventory(
                project / scene, project, scene_raw, expected_identity=source_identity
            )
            from .toml_handoff import _reject_mutable_dependencies

            _reject_mutable_dependencies(project, report)
            paths, stamps = _native_policy(report)
            source_paths = _native_source_paths(report)
            if set(assets) != set(paths):
                raise ValueError(
                    "Declare exactly every native present input with --asset: "
                    f"missing={sorted(set(paths) - set(assets))}, extra={sorted(set(assets) - set(paths))}."
                )
            portable = _portable_native_report(report)
            report_raw = encode(portable)
            if len(report_raw) > DOCUMENT_LIMIT:
                raise ValueError("Native replay dependency report exceeds its manifest byte limit.")
        stage = ".xplanet-replay-" + secrets.token_hex(12)
        os.mkdir(stage, 0o700, dir_fd=parent)
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        stage_fd = os.open(stage, flags, dir_fd=parent)
        try:
            _write(stage_fd, scene, lambda out: out.write(scene_raw))
            entries = [Entry(scene, len(scene_raw), sha256(scene_raw).hexdigest())]
            remaining = TOTAL_LIMIT - len(scene_raw)
            for asset in sorted(assets):
                limit = (
                    min(ASSET_LIMIT, remaining, paths[asset])
                    if inspector is not None
                    else min(ASSET_LIMIT, remaining)
                )
                selected = source_paths[asset] if inspector is not None else asset
                entry, _ = _write(stage_fd, asset, lambda out: _read(source, selected, limit, out))
                if inspector is not None and (entry.size, entry.digest) != stamps[asset]:
                    raise ValueError(f"Native dependency changed before copy: {asset}.")
                entries.append(Entry(asset, entry.size, entry.digest))
                remaining -= entry.size
            if inspector is None:
                _write(stage_fd, MANIFEST, lambda out: out.write(_manifest(scene, entries)))
                _verify(stage_fd)
            else:
                _write(stage_fd, NATIVE_REPORT, lambda out: out.write(report_raw))
                _write(
                    stage_fd,
                    MANIFEST,
                    lambda out: out.write(
                        _manifest(
                            scene,
                            entries,
                            report_sha=sha256(report_raw).hexdigest(),
                            renderer_sha=inspector.sha256,
                        )
                    ),
                )
                expected = _verify(stage_fd)
                staged = target.parent / stage
                _certify(inspector, staged, scene, scene_raw, portable)
                if _verify(stage_fd) != expected:
                    raise ValueError("Staged replay changed during native verification.")
                _match_inventory(
                    inspector, project, scene, scene_raw, report, expected_identity=source_identity
                )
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


@contextmanager
def _certified_snapshot(bundle, renderer, destination):
    """Private copy of the exact native-certified project; never render live paths."""
    bundle = Path(bundle).expanduser().absolute()
    destination = Path(destination).expanduser().absolute()
    if destination.resolve().is_relative_to(bundle.resolve()):
        raise ValueError("Keep rendered output outside the verified replay bundle.")
    inspector = Inspector(renderer)
    with _directory(bundle) as root:
        expected = _verify(root)
        scene, entries, report, source, _manifest_sha = expected
        if report is None:
            raise ValueError(
                "Certified rendering requires a native dependency replay bundle (schema 2)."
            )
        _certify(inspector, bundle, scene, source, report)
        with TemporaryDirectory(prefix="xplanet-certified-replay-") as temporary:
            project = Path(temporary).resolve() / "project"
            pack(bundle, scene, sorted(set(entries) - {scene}), project, renderer=inspector.binary)
            if _verify(root) != expected:
                raise ValueError("Replay bundle changed while copying the certified snapshot.")
            same_directory(bundle, root)
            inspector.verify_binary()
            with _directory(project) as staged:
                if _verify(staged)[:4] != expected[:4]:
                    raise ValueError("Copied replay differs from the verified dependency set.")
                yield inspector, project, scene, source, report


def _render_verified(inspector, project, scene, source, report, frame, start):
    """Native dependency recheck around each individual replay render."""
    from .declarative import SceneSession, PNG_LIMIT

    _match_inventory(inspector, project, scene, source, report)

    async def render():
        session = SceneSession(project / scene, inspector.binary, project_root=project)
        try:
            preview = await session.preview(
                source.decode("utf-8"), timeout=90, replay=(frame, start)
            )
            if preview.warnings:
                detail = preview.warnings.replace(str(project), "<project>").replace(
                    str(inspector.binary), "<renderer>"
                )
                print(f"Native replay warning: {detail[:4096]}", file=sys.stderr)
            with _directory(preview.path.parent) as folder:
                from .scene_pack import _approved_bytes

                return _approved_bytes(folder, preview.path.name, PNG_LIMIT)
        finally:
            await session.close()

    raw = asyncio.run(render())
    _match_inventory(inspector, project, scene, source, report)
    return raw


def render_frame(bundle, destination, *, renderer, frame, start):
    """Publish one normalized PNG only after static native dependency checks."""
    timeline_time(frame)
    timeline_time(start)
    destination = Path(destination).expanduser().absolute()
    if destination.suffix.lower() != ".png" or os.path.lexists(destination):
        raise ValueError("Choose a new PNG destination; nothing is overwritten.")
    with _certified_snapshot(bundle, renderer, destination) as snapshot:
        raw = _render_verified(*snapshot, frame, start)
        return _publish(destination, {"pack": raw}, as_directory=False)


def render_sequence(bundle, destination, *, renderer, start, end, step):
    """Render exact static replay frames with per-frame checks, publish atomically."""
    spec = ReplayRange.parse(start, end, str(step))
    destination = Path(destination).expanduser().absolute()
    if (
        not destination.name
        or not all(c.isprintable() for c in str(destination))
        or os.path.lexists(destination)
    ):
        raise ValueError("Choose a new output directory; nothing is overwritten.")
    with (
        _certified_snapshot(bundle, renderer, destination) as snapshot,
        _directory(destination.parent) as parent,
    ):
        temp_name = ".xplanet-certified-frames-" + secrets.token_hex(12)
        os.mkdir(temp_name, 0o700, dir_fd=parent)
        folder = os.open(temp_name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            total = 0
            deadline = time.monotonic() + 1200
            index = ["frame\tutc\tfile"]
            for i in range(1, spec.count + 1):
                if time.monotonic() >= deadline:
                    raise ValueError(
                        "Certified sequence exceeded its 20-minute render budget; shorten the range."
                    )
                utc = spec.frame(i)
                raw = _render_verified(*snapshot, utc, start)
                if time.monotonic() >= deadline:
                    raise ValueError(
                        "Certified sequence exceeded its 20-minute render budget; shorten the range."
                    )
                total += len(raw)
                if total > TOTAL_LIMIT:
                    raise ValueError(
                        "Certified sequence exceeds its 512 MiB output budget; shorten the range."
                    )
                name = f"frame-{i:05}.png"
                _write(folder, name, lambda output: output.write(raw))
                index.append(f"{i}\t{utc}\t{name}")
            _write(
                folder,
                "index.tsv",
                lambda output: output.write(("\n".join(index) + "\n").encode("utf-8")),
            )
            os.fsync(folder)
            same_directory(destination.parent, parent)
            same_directory(destination.parent / temp_name, folder)
            _exclusive_rename(parent, temp_name, parent, destination.name)
            os.fsync(parent)
        finally:
            try:
                current = os.stat(temp_name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                if folder is None:
                    os.rmdir(temp_name, dir_fd=parent)
                else:
                    held = os.fstat(folder)
                    if (current.st_dev, current.st_ino) == (held.st_dev, held.st_ino):
                        shutil.rmtree(temp_name, dir_fd=parent)
            finally:
                if folder is not None:
                    os.close(folder)
    return destination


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
    create.add_argument(
        "--renderer", type=Path, help="actual native dependency renderer (schema 2)"
    )
    check = commands.add_parser("verify", help="verify the manifest and exact file contents")
    check.add_argument("directory", type=Path)
    check.add_argument("--renderer", type=Path, help="required for native dependency bundles")
    for name in ("render", "render-sequence"):
        render = commands.add_parser(name, help="render only from a certified static bundle")
        render.add_argument("directory", type=Path)
        render.add_argument("--renderer", type=Path, required=True)
        render.add_argument("--output", type=Path, required=True)
        render.add_argument("--start", required=True, help="replay start UTC")
        if name == "render":
            render.add_argument("--frame", required=True, help="frame UTC")
        else:
            render.add_argument("--end", required=True)
            render.add_argument("--step", required=True)
    args = parser.parse_args(argv)
    if sys.platform != "darwin" and not sys.platform.startswith("linux"):
        print("Replay bundle packaging and verification require macOS or Linux.", file=sys.stderr)
        return 1
    try:
        if args.command == "pack":
            target = pack(args.root, args.scene, args.asset, args.output, renderer=args.renderer)
            print(f"Created replay bundle: {target}")
        elif args.command == "verify":
            scene, count = verify(args.directory, renderer=args.renderer)
            print(f"Verified replay bundle: {scene} ({count} assets)")
        elif args.command == "render":
            target = render_frame(
                args.directory,
                args.output,
                renderer=args.renderer,
                frame=args.frame,
                start=args.start,
            )
            print(f"Rendered certified replay frame: {target}")
        else:
            target = render_sequence(
                args.directory,
                args.output,
                renderer=args.renderer,
                start=args.start,
                end=args.end,
                step=args.step,
            )
            print(f"Rendered certified replay sequence: {target}")
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Replay bundle: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
