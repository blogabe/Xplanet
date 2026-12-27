"""Edit the renderer's native TOML or JSON as data, independent of legacy desktop views."""

import asyncio
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

from .fileio import OwnedFiles, fingerprint, same_directory
from .owned_io import cleanup_io
from .png import normalize_png_stream
from .resources import (
    BoundedLog,
    binary_signature,
    renderer_environment,
    safe,
    verified_identity,
)
from .scene_features import (
    advertised_scene_features,
    required_scene_features,
    SceneCapabilitiesUnavailable,
    require_scene_features,
    satellite_paths,
    annotation_paths,
    snapshot_scene,
    UnsupportedSceneFeatures,
)
from .satellite_record_requirements import (
    CAPABILITY as SATELLITE_DIAGNOSTICS,
    LEGACY_WARNING,
    SatelliteDiagnosticsRequired,
    RecordFeaturesRequired,
    RecordInputError,
)
from .workspace import Workspace, renderer_path

SOURCE_LIMIT = 1024 * 1024
DIAGNOSTIC_LIMIT = 512 * 1024
# Match the renderer's surface envelope, while bounding each preview's
# capture and compressed/decoded streams independently.
PNG_LIMIT = 128 * 1024 * 1024
PREVIEW_PIXELS = 7680 * 4320
PREVIEW_SIDE = 32768
PREVIEW_DECODE_LIMIT = 4 * PREVIEW_PIXELS + PREVIEW_SIDE
DEFAULT_SOURCE = """{
  "schema_version": 1,
  "camera": {
    "body": "earth",
    "projection": "globe",
    "latitude_deg": 20,
    "longitude_deg": -105
  },
  "clock": { "utc": "2026-12-04T03:02:00Z" },
  "maps": { "solid_rgb": [83, 133, 167] },
  "output": { "width": 640, "height": 480 }
}
"""

DEFAULT_TOML_SOURCE = """# Xplanet 2 scene. Paths are relative to this file.
schema_version = 1

[target]
body = "earth"

[camera]
projection = "globe"
latitude_deg = 20
longitude_deg = -105

[clock]
utc = "2026-12-04T03:02:00Z"

[maps]
solid_rgb = [83, 133, 167]

[output]
width = 640
height = 480
"""


def scene_format(path):
    """The renderer selects the wire format from the filename, not the contents."""
    suffix = Path(path).suffix.lower()
    if suffix not in (".toml", ".json"):
        raise ValueError("Choose a TOML or JSON scene filename.")
    return suffix


def copy_name(path):
    name = path.name
    suffix = scene_format(path)
    extension_size = len(suffix)
    if name.lower().endswith(".scene" + suffix):
        extension_size += len(".scene")
    return name[:-extension_size] + "-copy" + name[-extension_size:]


def source_bytes(text):
    source = text.encode("utf-8")
    if len(source) > SOURCE_LIMIT:
        raise ValueError("Scene document exceeds 1 MiB.")
    return source


def read_scene(path, *, allow_new=True):
    """Bound the source file and discover its intended immutable path anchor."""
    target = Path(path).expanduser().absolute()
    scene_type = scene_format(target)
    if any(not c.isprintable() for c in str(target)):
        raise ValueError("Choose a scene filename without control characters.")
    target = target.parent.resolve(strict=True) / target.name
    try:
        text = read_scene_source(target)
    except FileNotFoundError:
        if not allow_new:
            raise
        text = DEFAULT_TOML_SOURCE if scene_type == ".toml" else DEFAULT_SOURCE
    return target, text


def read_scene_source(name, *, dir_fd=None):
    """Read an existing regular scene, optionally anchored to an open directory."""
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > SOURCE_LIMIT:
            raise ValueError("Open a regular TOML or JSON scene of at most 1 MiB.")
        source = stream.read(SOURCE_LIMIT + 1)
        try:
            current = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            raise ValueError("Scene changed while opening; reopen before editing.") from None
        if (
            len(source) > SOURCE_LIMIT
            or fingerprint(before) != fingerprint(os.fstat(stream.fileno()))
            or fingerprint(before) != fingerprint(current)
        ):
            raise ValueError("Scene changed while opening; reopen before editing.")
    return source.decode("utf-8")


def copy_destination(anchor, name):
    """Validate a new basename in the same format and asset directory."""
    if (
        not name
        or Path(name).name != name
        or "\\" in name
        or Path(name).suffix.lower() != scene_format(anchor)
        or any(not c.isprintable() for c in name)
    ):
        raise ValueError("Enter a new filename in the same scene format, not a path.")
    return anchor.parent / name


def save_copy(anchor, name, text):
    """Publish an exclusive draft copy alongside the input asset paths."""
    destination = copy_destination(anchor, name)
    data = source_bytes(text)
    parent = anchor.parent
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    owned = OwnedFiles(fd)
    try:
        same_directory(parent, fd)
        owned.write(name, data)
        os.fsync(fd)
        same_directory(parent, fd)
    except FileExistsError:
        raise ValueError(
            "That filename already exists. Choose a new name; nothing was overwritten."
        ) from None
    except BaseException:
        with cleanup_io():
            owned.cleanup()
        raise
    finally:
        os.close(fd)
    return destination


class BoundedBytes:
    def __init__(self, limit, purpose):
        self.limit = limit
        self.purpose = purpose
        self.data = bytearray()
        self.overflow = False

    def feed(self, chunk):
        room = self.limit - len(self.data)
        self.overflow |= len(chunk) > room
        if room:
            self.data.extend(chunk[:room])

    def value(self):
        if self.overflow:
            raise ValueError(f"Renderer {self.purpose} exceeds the editor's byte limit.")
        return bytes(self.data)


class BoundedFile:
    """Disk-backed stdout capture. Stop writing at the cap, but drain the pipe."""

    def __init__(self, stream, limit):
        self.stream = stream
        self.remaining = limit
        self.overflow = False
        self.error = None

    def feed(self, chunk):
        if self.overflow or self.error is not None:
            return
        if len(chunk) > self.remaining:
            self.overflow = True
            return
        try:
            self.stream.write(chunk)
            self.remaining -= len(chunk)
        except OSError as exc:
            # Asyncio invokes this sink directly from its pipe callback.
            # Preserve the action's error rather than dropping it into the event loop.
            self.error = exc

    def value(self):
        if self.error is not None:
            raise self.error
        if self.overflow:
            raise ValueError(
                "Renderer PNG exceeds the editor's encoded byte limit. "
                "Use the renderer CLI for full-size export."
            )
        self.stream.seek(0)
        return self.stream


def write_preview(source, destination):
    with destination.open("xb") as target:
        return normalize_png_stream(
            source,
            target,
            byte_limit=PNG_LIMIT,
            dimension=PREVIEW_SIDE,
            pixels_limit=PREVIEW_PIXELS,
            decode_limit=PREVIEW_DECODE_LIMIT,
        )


def open_preview(path):
    if sys.platform == "darwin":
        opener = "/usr/bin/open"
    elif sys.platform.startswith("linux"):
        # /usr/bin/open can be openvt, not a desktop file opener.
        opener = shutil.which("xdg-open")
    else:
        return False
    if opener is None or not Path(opener).is_absolute():
        return False
    try:
        subprocess.Popen(
            [opener, str(path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return False
    return True


@dataclass(frozen=True)
class ScenePreview:
    path: Path
    width: int
    height: int
    digest: str
    warnings: str
    replay: tuple[str, str] | None = None


class SceneSession:
    def __init__(self, anchor, renderer, project_root=None):
        self.anchor = anchor
        self.renderer = renderer
        self.project_root = (
            Path(project_root).expanduser().resolve(strict=True)
            if project_root is not None
            else None
        )
        if self.project_root is not None and (
            not self.project_root.is_dir() or not self.anchor.is_relative_to(self.project_root)
        ):
            raise ValueError("Choose a scene inside the explicit project asset root.")
        self.workspace = Workspace()
        self.preview_snapshot = None
        self.sequence_warnings = ""
        self._scene_capability_cache = None

    async def _check_scene_features(
        self, src, binary, stamp, digest, env, *, timeout, records=None
    ):
        required = required_scene_features(src, self.anchor)
        needs_record_probe = records is not None and records.has_rows
        probe_for = (*required, SATELLITE_DIAGNOSTICS) if needs_record_probe else required
        if records is not None:
            probe_for = (*probe_for, *records.required_features)
        if not probe_for:
            return False
        key = (binary, stamp[:4], digest)
        if self._scene_capability_cache is None or self._scene_capability_cache[0] != key:
            from .binary_diagnostics import probe

            report = await probe(binary, timeout=min(5, timeout), machine_only=True)
            await self.workspace.owned_io.run(verified_identity, binary, stamp, digest)
            advertised = advertised_scene_features(report, probe_for)
            self._scene_capability_cache = (key, advertised)
        else:
            advertised = self._scene_capability_cache[1]
        require_scene_features(required, advertised)
        if records is not None:
            records.require(advertised)
        legacy = needs_record_probe and SATELLITE_DIAGNOSTICS not in advertised
        if legacy and records.issues:
            raise SatelliteDiagnosticsRequired(records.issues)
        return legacy

    async def _invoke(self, text, *, validate, timeout, output=None, replay=None):
        if self.workspace.busy:
            raise ValueError("A scene operation is already running.")
        if not self.renderer:
            raise ValueError(
                "Choose an installed Rust v2 renderer using config --scene FILE --renderer BINARY."
            )
        src = source_bytes(text)
        binary = renderer_path(self.renderer)
        self.workspace.busy = True
        self.workspace.operation = "declarative scene"
        work = self.workspace.root
        env = renderer_environment(
            {**os.environ, "HOME": str(work), "TMPDIR": str(work), "XDG_CACHE_HOME": str(work)}
        )
        log = BoundedLog()
        if output is None:
            output = BoundedBytes(DIAGNOSTIC_LIMIT, "diagnostic report")
        try:
            stamp, digest = await self.workspace.owned_io.run(binary_signature, binary)
            asset_root = self.project_root or self.anchor.parent
            paths = satellite_paths(src, self.anchor)
            annotations = annotation_paths(src, self.anchor)
            records = await self.workspace.owned_io.run(
                snapshot_scene, asset_root, src, self.anchor
            )
            legacy_satellites = await self._check_scene_features(
                src, binary, stamp, digest, env, timeout=timeout, records=records
            )
            if paths or annotations:
                await self.workspace.owned_io.run(records.verify, asset_root)
            invocation = [
                str(binary),
                *(["--validate"] if validate else []),
                "--scene",
                str(self.anchor),
                *(
                    ["--project-root", str(self.project_root)]
                    if self.project_root is not None
                    else []
                ),
                "--stdin",
                *(["--replay-frame", *replay] if replay is not None else []),
                *([] if validate else ["--output", "-"]),
            ]
            try:
                code = await self.workspace._run_child(
                    invocation, work, env, log, timeout, source=src, stdout=output
                )
            except asyncio.TimeoutError as exc:
                raise ValueError(f"Renderer exceeded its {timeout:g}-second wait budget.") from exc
            await self.workspace.owned_io.run(verified_identity, binary, stamp, digest)
            if paths or annotations:
                await self.workspace.owned_io.run(records.verify, asset_root)
            details = log.ending()
            if legacy_satellites:
                details = LEGACY_WARNING + ("\n" + details if details else "")
            return code, output.value(), details, legacy_satellites
        finally:
            self.workspace.busy = False
            self.workspace.operation = None

    async def validate(self, text, timeout=20):
        try:
            code, raw, details, legacy_satellites = await self._invoke(
                text, validate=True, timeout=timeout
            )
        except RecordInputError as exc:
            return False, [{"severity": "error", "code": "record_input", "message": str(exc)}]
        except RecordFeaturesRequired as exc:
            return False, [
                {
                    "severity": "error",
                    "code": "renderer_capability",
                    "field": field,
                    "path": path,
                    "line": line,
                    "message": f"{message}; requires {capability}.",
                }
                for capability, field, path, line, message in exc.issues
            ]
        except SatelliteDiagnosticsRequired as exc:
            return False, [
                {
                    "severity": "error",
                    "code": "renderer_capability",
                    "field": "layers.satellites",
                    "path": path,
                    "line": line,
                    "message": f"{message}; requires {SATELLITE_DIAGNOSTICS}.",
                }
                for path, line, message in exc.issues
            ]
        except SceneCapabilitiesUnavailable as exc:
            return False, [
                {
                    "severity": "error",
                    "code": "renderer_capability_unavailable",
                    "message": str(exc),
                }
            ]
        except UnsupportedSceneFeatures as exc:
            return False, [
                {"severity": "error", "code": "renderer_capability", "message": str(exc)}
            ]
        try:
            result = json.loads(raw)
            version = result["schema_version"]
            valid = result["valid"]
            entries = result["diagnostics"]
            if (
                type(version) is not int
                or version != 1
                or type(valid) is not bool
                or valid != (code == 0)
                or not isinstance(entries, list)
                or any(not isinstance(item, dict) for item in entries)
                or (
                    not valid
                    and any(
                        item.get("code") == "arguments" and "--scene" in str(item.get("message"))
                        for item in entries
                    )
                )
            ):
                raise ValueError("unrecognized report")
        except (TypeError, KeyError, ValueError, UnicodeError, RecursionError) as exc:
            raise ValueError(
                "Renderer did not return a v2 scene validation report. Choose a compatible binary with --renderer."
                + (f" {safe(details)}" if details else "")
            ) from exc
        if legacy_satellites:
            entries.append(
                {
                    "severity": "warning",
                    "code": "legacy_satellite_validation",
                    "message": LEGACY_WARNING,
                }
            )
        return valid, entries

    async def preview(self, text, timeout=30, *, replay=None):
        work = None
        try:
            # An unnamed file owns renderer output until the child exits.
            # Decode and strip metadata in bounded blocks into a private image
            # that becomes visible to the editor only after validation.
            with tempfile.TemporaryFile(dir=self.workspace.root) as stream:
                code, captured, details, _ = await self._invoke(
                    text,
                    validate=False,
                    timeout=timeout,
                    output=BoundedFile(stream, PNG_LIMIT),
                    replay=replay,
                )
                if code != 0:
                    detail = safe(details) or "Choose a renderer that supports --scene."
                    if (
                        replay is not None
                        and "--replay-frame" not in detail
                        and ("usage:" in detail.lower() or "expected --output" in detail.lower())
                    ):
                        raise ValueError(
                            "Replay preview needs a renderer that supports --replay-frame."
                        )
                    raise ValueError(f"Renderer did not produce a preview (exit {code}). {detail}")
                work = Path(
                    tempfile.mkdtemp(prefix="declarative-preview-", dir=self.workspace.root)
                )
                image = work / "preview.png"
                width, height = await self.workspace.file_operation(write_preview, captured, image)
        except BaseException:
            if work is not None:
                shutil.rmtree(work, ignore_errors=True)
            raise
        snapshot = ScenePreview(
            image,
            width,
            height,
            hashlib.sha256(source_bytes(text)).hexdigest(),
            safe(details),
            replay,
        )
        previous, self.preview_snapshot = self.preview_snapshot, snapshot
        if previous is not None:
            shutil.rmtree(previous.path.parent, ignore_errors=True)
        return snapshot

    async def export_sequence(self, text, output, *, start, end, step, timeout=1200):
        """Export the exact draft to a new directory using the native timeline."""
        if self.workspace.busy:
            raise ValueError("A scene operation is already running.")
        if not self.renderer:
            raise ValueError("Choose an installed renderer for sequence export.")
        dest = Path(output).expanduser()
        if not dest.is_absolute() or any(not c.isprintable() for c in str(dest)):
            raise ValueError("Enter an absolute output directory.")
        if dest.exists() or dest.is_symlink() or not dest.parent.is_dir():
            raise ValueError("Choose a new directory inside an existing folder.")
        data = source_bytes(text)
        self.sequence_warnings = ""
        binary = renderer_path(self.renderer)
        work = self.workspace.root
        env = renderer_environment(
            {**os.environ, "HOME": str(work), "TMPDIR": str(work), "XDG_CACHE_HOME": str(work)}
        )
        args = [
            str(binary),
            "--timeline",
            start,
            end,
            str(step),
            "--output-dir",
            str(dest),
            "--warm",
            "--",
            "--scene",
            str(self.anchor),
            *(["--project-root", str(self.project_root)] if self.project_root is not None else []),
            "--stdin",
        ]
        self.workspace.busy = True
        self.workspace.operation = "sequence export"
        try:
            stamp, digest = await self.workspace.owned_io.run(binary_signature, binary)
            asset_root = self.project_root or self.anchor.parent
            records = await self.workspace.owned_io.run(
                snapshot_scene, asset_root, data, self.anchor
            )
            legacy_records = await self._check_scene_features(
                data, binary, stamp, digest, env, timeout=timeout, records=records
            )
            if records.paths or records.annotation_paths:
                await self.workspace.owned_io.run(records.verify, asset_root)
            log = BoundedLog()
            try:
                code = await self.workspace._run_child(
                    args,
                    work,
                    env,
                    log,
                    timeout,
                    source=data,
                    stdout=BoundedBytes(DIAGNOSTIC_LIMIT, "export report"),
                )
            except asyncio.TimeoutError as exc:
                raise ValueError(
                    "Sequence exceeded its wait budget. Check the output for partial frames."
                ) from exc
            await self.workspace.owned_io.run(verified_identity, binary, stamp, digest)
            if records.paths or records.annotation_paths:
                try:
                    await self.workspace.owned_io.run(records.verify, asset_root)
                except ValueError as exc:
                    raise ValueError(
                        f"{exc} Ordinary sequence output may contain unverified frames; retry to a new directory."
                    ) from exc
            if code != 0:
                detail = safe(log.ending())
                if "expected --scene file" in detail.lower():
                    detail = (
                        "Sequence export needs a renderer that accepts timeline drafts on stdin."
                    )
                raise ValueError(detail or f"Renderer exited with status {code}.")
            if not (dest / "index.tsv").is_file():
                raise ValueError("The renderer did not produce a complete sequence index.")
            self.sequence_warnings = (
                "Ordinary sequence export, not a dependency-certified replay snapshot."
            )
            if legacy_records:
                self.sequence_warnings += " " + LEGACY_WARNING
            return dest
        finally:
            self.workspace.busy = False
            self.workspace.operation = None

    async def save(self, name, text):
        return await self.workspace.file_operation(save_copy, self.anchor, name, text)

    async def close(self):
        await self.workspace.aclose()
