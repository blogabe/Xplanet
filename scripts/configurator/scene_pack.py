"""Exchange authored v2 scenes and explicitly approved assets as inert data."""

import argparse
from contextlib import contextmanager
import ctypes
import errno
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import zipfile

from .declarative import scene_format
from .scene_features import check_local_renderer
from .satellite_record_requirements import refuse_unbound_records
from .resources import verified_identity
from .native_dependencies import Inspector, validate_report
from .selection import read_file
from .exchange import (
    LIMIT,
    PREVIEW_LIMIT,
    PREVIEW_MAX_PIXELS,
    PREVIEW_MAX_SIDE,
    digest,
    encode,
    preview_bytes,
    read_stored_archive,
    unique_object,
    write_stored_archive,
)
from .fileio import OwnedFiles, fingerprint, native_error, same_directory
from .owned_io import checkpoint

SCHEMA = "xplanet.authored-scene-pack"
VERSION = 1  # JSON wire format retained for existing packs.
TOML_VERSION = 2
NATIVE_VERSION = 3
NATIVE_TOML_VERSION = 4
NATIVE_VERSIONS = (NATIVE_VERSION, NATIVE_TOML_VERSION)
SCENE = "scene.json"
TOML_SCENE = "scene.toml"
SCENE_MEMBERS = {
    VERSION: SCENE,
    TOML_VERSION: TOML_SCENE,
    NATIVE_VERSION: SCENE,
    NATIVE_TOML_VERSION: TOML_SCENE,
}
MANIFEST = "scene-pack.json"
RECEIPT = "scene-pack-receipt.json"
SCENE_LIMIT = 1024 * 1024
META_LIMIT = 32 * 1024
NATIVE_META_LIMIT = 256 * 1024
PALETTE_LIMIT = 128 * 1024
MAX_ASSETS = 10  # Five maps, background, stars, palette, label font, observer track.
MAX_NATIVE_ASSETS = 128  # Native scenes may contain many independently approved small files.
COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
HASH = re.compile(r"[0-9a-f]{64}")
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".pbm", ".pgm", ".ppm", ".pnm"}
STAR_SUFFIXES = {".dat", ".txt"}
PALETTE_SUFFIXES = {".txt"}
FONT_SUFFIXES = {".ttf", ".otf"}
TRACK_SUFFIXES = {".txt", ".dat", ".csv"}
RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(10)),
}


def _object(raw, limit, name):
    if len(raw) > limit:
        raise ValueError(f"{name} exceeds its size limit.")
    try:
        item = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
        if not isinstance(item, dict):
            raise ValueError
        encode(item)  # Reject NaN and infinite numbers even in optional values.
    except (ValueError, UnicodeError, RecursionError, TypeError, OverflowError):
        raise ValueError(
            f"Invalid {name}; expected bounded UTF-8 JSON without duplicate keys."
        ) from None
    return item


def read_scene_object(raw, scene_name=SCENE):
    if scene_format(scene_name) == ".json":
        return _object(raw, SCENE_LIMIT, "authored scene")
    if len(raw) > SCENE_LIMIT:
        raise ValueError("Authored scene exceeds its size limit.")
    try:
        scene = tomllib.loads(raw.decode("utf-8"))
        # Reject TOML-only dates/times in place of the renderer's typed
        # scene fields, and reject nonfinite numbers before indexing.
        encode(scene)
        return scene
    except (ValueError, UnicodeError, RecursionError, TypeError, OverflowError):
        raise ValueError(
            "Invalid authored scene; expected bounded UTF-8 TOML with typed scene fields."
        ) from None


def _pathsafe(path):
    return (
        isinstance(path, str)
        and len(path) <= 220
        and 1 <= len(path.split("/")) <= 5
        and all(
            COMPONENT.fullmatch(part)
            and not part.endswith(".")
            and part.split(".", 1)[0].upper() not in RESERVED
            for part in path.split("/")
        )
    )


def _path_consistency(paths):
    claimed = {}
    for path in sorted(paths):
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            segment = "/".join(parts[:i])
            key = segment.casefold()
            entry = (segment, i == len(parts))
            prior = claimed.setdefault(key, entry)
            if prior != entry:
                raise ValueError("Asset paths collide or have an inconsistent directory prefix.")


def _fields(scene, section, allowed, required=()):
    result = scene.get(section, {})
    if (
        not isinstance(result, dict)
        or set(result) - set(allowed)
        or not set(required) <= set(result)
    ):
        raise ValueError(f"Unsupported {section} fields in authored scene version 1.")
    return result


def _scene_asset_limits(raw, scene_name=SCENE):
    """Validate the exchange envelope and return per-file byte limits."""
    return _document_asset_limits(read_scene_object(raw, scene_name), scene_name)


NATIVE_LAYER_FIELDS = ("markers", "optional_markers", "arcs", "satellites")


def _document_asset_limits(scene, scene_name):
    toml = scene_format(scene_name) == ".toml"
    allowed = {
        "schema_version",
        "camera",
        "clock",
        "maps",
        "lighting",
        "layers",
        "palette",
        "output",
    }
    if toml:
        allowed.update(("target", "system", "label"))
    if (
        type(scene.get("schema_version")) is not int
        or scene["schema_version"] != 1
        or not {"maps", "output"} <= set(scene)
        or set(scene) - allowed
    ):
        raise ValueError("Use an authored renderer scene with schema_version 1.")
    camera = _fields(
        scene,
        "camera",
        (
            "body",
            "projection",
            "latitude_deg",
            "longitude_deg",
            "roll_deg",
            "range_body_radii",
            "field_of_view_deg",
            "radius_percent",
            "observer_body",
            "local_solar_time_hours",
            "north",
        )
        + (("observer_track", "light_time") if toml else ()),
    )
    label = {}
    if toml:
        if "target" in scene:
            target = _fields(scene, "target", ("body", "magnify"), ("body",))
            if "body" in camera or not isinstance(target["body"], str):
                raise ValueError("Use one explicit body in target.body or camera.body.")
        if "system" in scene:
            system = _fields(scene, "system", ("defaults", "bodies"))
            style = (
                "name",
                "color_rgb",
                "magnify",
                "draw_orbit",
                "orbit_window",
                "orbit_color_rgb",
            )
            _fields(system, "defaults", style)
            bodies = system.get("bodies", {})
            if not isinstance(bodies, dict):
                raise ValueError("Expected a table of authored body styles.")
            for body in bodies:
                _fields(bodies, body, style)
        if "label" in scene:
            label = _fields(
                scene,
                "label",
                ("font", "offset", "color_rgb", "size", "accent_size_offset", "date_format"),
                ("font", "offset", "color_rgb"),
            )
    if "clock" in scene:
        _fields(scene, "clock", ("utc", "seed"), ("utc",))
    maps = _fields(
        scene,
        "maps",
        (
            "day",
            "solid_rgb",
            "night",
            "cloud",
            "bump",
            "specular",
            "quality",
            "bounds_deg",
            "bounds_fallback_rgb",
            "cloud_ssec",
            "cloud_threshold",
            "cloud_gamma",
            "bump_scale",
            "bump_shade",
        ),
    )
    if "quality" in maps and (
        type(maps["quality"]) is not str or maps["quality"] not in ("legacy", "linear")
    ):
        raise ValueError('maps.quality must be "legacy" or "linear".')
    if "bounds_deg" in maps:
        bounds = maps["bounds_deg"]
        if (
            not isinstance(bounds, list)
            or len(bounds) != 4
            or any(
                type(value) not in (int, float)
                or not -sys.float_info.max <= value <= sys.float_info.max
                or not math.isfinite(value)
                for value in bounds
            )
        ):
            raise ValueError("maps.bounds_deg must contain four finite degree values.")
        north, west, south, east = map(float, bounds)
        if not (-90 <= south < north <= 90 and 0 < abs(east - west) <= 360):
            raise ValueError(
                "maps.bounds_deg must be [north, west, south, east] with valid latitude order and longitude span."
            )
        if maps.get("day") is None:
            raise ValueError("maps.bounds_deg requires maps.day.")
    if "bounds_fallback_rgb" in maps:
        color = maps["bounds_fallback_rgb"]
        if (
            not isinstance(color, list)
            or len(color) != 3
            or any(type(channel) is not int or not 0 <= channel <= 255 for channel in color)
        ):
            raise ValueError(
                "maps.bounds_fallback_rgb must contain three integers from 0 through 255."
            )
        if "bounds_deg" not in maps:
            raise ValueError("maps.bounds_fallback_rgb requires maps.bounds_deg.")
    if "cloud_ssec" in maps:
        if type(maps["cloud_ssec"]) is not bool:
            raise ValueError("maps.cloud_ssec must be true or false.")
        if maps["cloud_ssec"] and (maps.get("day") is None or maps.get("cloud") is None):
            raise ValueError("maps.cloud_ssec requires maps.day and maps.cloud.")
    for field, maximum in (("cloud_threshold", 255), ("bump_shade", 100)):
        if field in maps and (type(maps[field]) is not int or not 0 <= maps[field] <= maximum):
            raise ValueError(f"maps.{field} must be an integer from 0 through {maximum}.")
    for field, minimum in (("cloud_gamma", sys.float_info.min), ("bump_scale", 0)):
        if field in maps and (
            type(maps[field]) not in (int, float) or not minimum <= maps[field] <= 100
        ):
            raise ValueError(
                f"maps.{field} must be a finite number in the supported range {minimum} through 100."
            )
    _fields(scene, "lighting", ("twilight_deg", "night_shade_percent"))
    layers = _fields(
        scene,
        "layers",
        (*NATIVE_LAYER_FIELDS, "stars", "star_frequency", "grid"),
    )
    density = layers.get("star_frequency")
    if density is not None and (type(density) not in (int, float) or not 0 <= density <= 1):
        raise ValueError("Generated star density must be a number from 0 through 1.")
    if layers.get("grid") is not None:
        grid = _fields(layers, "grid", ("major", "minor", "color"), ("major", "minor", "color"))
        color = grid["color"]
        if (
            type(grid["major"]) is not int
            or not 0 <= grid["major"] <= 90
            or type(grid["minor"]) is not int
            or not 0 <= grid["minor"] <= 2**32 - 1
            or not isinstance(color, list)
            or len(color) != 3
            or any(type(channel) is not int or not 0 <= channel <= 255 for channel in color)
        ):
            raise ValueError("Use a valid geographic grid density and RGB color.")
    output = _fields(
        scene,
        "output",
        ("width", "height", "transparent", "background_rgb", "background_image"),
        ("width", "height"),
    )
    refuse_unbound_records(scene, "Portable scene pack")
    if any(layers.get(field, []) != [] for field in NATIVE_LAYER_FIELDS):
        raise ValueError(
            "This pack version cannot contain native marker, arc or satellite records."
        )
    axes = [("image", maps.get(key)) for key in ("day", "night", "cloud", "bump", "specular")]
    axes += [
        ("image", output.get("background_image")),
        ("stars", layers.get("stars")),
        ("palette", scene.get("palette")),
        ("font", label.get("font")),
        ("track", camera.get("observer_track")),
    ]
    policies = {
        "image": (IMAGE_SUFFIXES, LIMIT),
        "stars": (STAR_SUFFIXES, LIMIT),
        "palette": (PALETTE_SUFFIXES, PALETTE_LIMIT),
        "font": (FONT_SUFFIXES, LIMIT),
        "track": (TRACK_SUFFIXES, LIMIT),
    }
    refs = {}
    for role, path in axes:
        if path is None:
            continue
        suffixes, limit = policies[role]
        if not _pathsafe(path) or Path(path).suffix.lower() not in suffixes:
            raise ValueError(
                "Pack assets must use portable relative paths and supported data types."
            )
        refs[path] = min(refs.get(path, LIMIT), limit)
    _path_consistency(set(refs) | {TOML_SCENE if toml else SCENE, MANIFEST, RECEIPT})
    return refs


def scene_assets(raw, scene_name=SCENE):
    """Check envelope/path structure, not the renderer's camera or pixel semantics."""
    return set(_scene_asset_limits(raw, scene_name))


def _provenance(entries, paths):
    if not isinstance(entries, dict) or set(entries) != paths:
        raise ValueError("Provenance must approve exactly the scene's referenced assets.")
    for record in entries.values():
        if (
            not isinstance(record, dict)
            or set(record) != {"sha256", "source", "license", "redistribution_confirmed"}
            or record["redistribution_confirmed"] is not True
            or not isinstance(record["sha256"], str)
            or not HASH.fullmatch(record["sha256"])
            or any(
                not isinstance(record[key], str)
                or not record[key].strip()
                or not record[key].isprintable()
                or len(record[key]) > 300
                for key in ("source", "license")
            )
        ):
            raise ValueError(
                "Each asset needs an approved SHA-256, source, license and redistribution confirmation."
            )


@contextmanager
def _directory(path):
    if (
        not path.is_absolute()
        or path != path.resolve()
        or not path.is_dir()
        or any(not ch.isprintable() for ch in str(path))
    ):
        raise ValueError("Choose an absolute existing directory without symlink components.")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            nxt = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        same_directory(path, fd)
        yield fd
        same_directory(path, fd)
    finally:
        os.close(fd)


@contextmanager
def _parent(root, relative, *, create=False):
    parts = relative.split("/")
    fd = os.dup(root)
    try:
        for part in parts[:-1]:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                    os.fsync(fd)
                except FileExistsError:
                    pass
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        yield fd, parts[-1]
    finally:
        os.close(fd)


def _approved_bytes(root, relative, limit):
    with _parent(root, relative) as (fd, name):
        source = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(source, "rb") as stream:
            expected = os.fstat(source)
            if not stat.S_ISREG(expected.st_mode) or expected.st_size > limit:
                raise ValueError("Approved asset is not a bounded regular file.")
            raw = stream.read(limit + 1)
            if (
                len(raw) > limit
                or fingerprint(expected) != fingerprint(os.fstat(source))
                or fingerprint(expected)
                != fingerprint(os.stat(name, dir_fd=fd, follow_symlinks=False))
            ):
                raise ValueError("Approved asset changed or exceeded its size limit while reading.")
    return raw


def _read_input(path, limit):
    path = Path(path).expanduser()
    if not path.name or any(not ch.isprintable() for ch in path.name):
        raise ValueError("Choose an explicit regular input file with a printable name.")
    with _directory(path.parent) as parent:
        return _approved_bytes(parent, path.name, limit)


def _exclusive_rename(source_fd, source_name, destination_fd, destination_name):
    # Plain rename can replace an empty directory. Require the OS's
    # exclusive primitive; never use a check-then-rename fallback.
    if sys.platform == "darwin":
        symbol, flags = "renameatx_np", 4  # <sys/stdio.h> RENAME_EXCL
    elif sys.platform.startswith("linux"):
        symbol, flags = "renameat2", 1  # RENAME_NOREPLACE
    else:
        raise ValueError("Exclusive atomic scene-pack publication is supported on macOS and Linux.")
    fn = getattr(ctypes.CDLL(None, use_errno=True), symbol, None)
    if fn is None:
        raise ValueError("This system does not expose exclusive atomic publication.")
    fn.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    fn.restype = ctypes.c_int
    if fn(
        source_fd, os.fsencode(source_name), destination_fd, os.fsencode(destination_name), flags
    ):
        error = ctypes.get_errno()
        if error == errno.EEXIST:
            raise ValueError("Destination already exists. Nothing was overwritten.")
        if error in {errno.ENOTSUP, errno.ENOSYS, errno.EINVAL}:
            raise ValueError(
                "The destination filesystem does not support exclusive atomic publication."
            )
        raise OSError(error, os.strerror(error))


def _publish(destination, files, *, as_directory):
    target = Path(destination).expanduser()
    if (
        not target.is_absolute()
        or target.name in ("", ".", "..")
        or any(not ch.isprintable() for ch in str(target))
    ):
        raise ValueError("Choose an absolute new file or directory in an existing real parent.")
    with _directory(target.parent) as parent_fd:
        stage = ".xplanet-scene-pack-" + secrets.token_hex(12)
        os.mkdir(stage, 0o700, dir_fd=parent_fd)
        stage_fd = None
        committed = False
        try:
            stage_fd = os.open(
                stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd
            )
            for relative, data in files.items():
                with _parent(stage_fd, relative, create=True) as (folder, name):
                    OwnedFiles(folder).write(name, data)
                    os.fsync(folder)
            os.fsync(stage_fd)
            checkpoint()
            same_directory(target.parent, parent_fd)
            same_directory(target.parent / stage, stage_fd)
            if as_directory:
                _exclusive_rename(parent_fd, stage, parent_fd, target.name)
            else:
                _exclusive_rename(stage_fd, "pack", parent_fd, target.name)
            committed = True
            try:
                os.fsync(parent_fd)
            except OSError:
                raise ValueError(
                    "The complete result was published, but directory durability could not be confirmed. Inspect the destination before retrying."
                ) from None
        finally:
            if stage_fd is not None:
                try:
                    try:
                        current = os.stat(stage, dir_fd=parent_fd, follow_symlinks=False)
                    except FileNotFoundError:
                        current = None
                    held = os.fstat(stage_fd)
                    if current is not None and (current.st_dev, current.st_ino) == (
                        held.st_dev,
                        held.st_ino,
                    ):
                        shutil.rmtree(stage, dir_fd=parent_fd)
                finally:
                    os.close(stage_fd)
            elif not committed:
                try:
                    os.rmdir(stage, dir_fd=parent_fd)
                except OSError:
                    pass
    return target


def _native_asset_limits(
    report, *, asset_limit=LIMIT, max_assets=MAX_NATIVE_ASSETS, allow_jpl=True
):
    """Select only authorized, portable present project files, never guess dependencies."""
    report = validate_report(report)
    paths, stamps = {}, {}
    image_roles = {
        "maps.day",
        "maps.implicit_day",
        "maps.night",
        "maps.cloud",
        "maps.bump",
        "maps.specular",
        "output.background_image",
        "marker.image",
        "satellite.image",
        "spice_annotation.image",
    }
    font_roles = {
        "label.font",
        "marker.font",
        "satellite.font",
        "system.default_font",
        "spice_annotation.font",
    }
    record_roles = {
        "layers.markers",
        "layers.optional_markers",
        "layers.arcs",
        "layers.sky_arcs",
        "layers.sky_markers",
        "satellite.selector",
        "layers.spice_annotations",
    }
    for row in report["entries"]:
        role, relative = row["role"], row["path"]
        if row["scope"] == "installed":
            # Installation resources are prerequisites, not redistributable
            # project assets. Keep their exact role/name/hash in the report;
            # the selected receiving renderer must resolve the same bytes.
            if (
                not (
                    (role == "layers.stars" and relative == "stars/BSC")
                    or (role == "palette" and relative == "rgb.txt")
                    or (
                        role in font_roles
                        and relative.startswith("fonts/")
                        and Path(relative).suffix.lower() in FONT_SUFFIXES
                    )
                    or (
                        (
                            role in image_roles
                            or re.fullmatch(
                                r"system\.[a-z0-9_-]+\.(?:day|night|bump|cloud|specular)", role
                            )
                        )
                        and relative.startswith("images/")
                        and Path(relative).suffix.lower() in IMAGE_SUFFIXES
                    )
                )
                or not _pathsafe(relative)
                or "resolved_path" in row
            ):
                raise ValueError(f"Unsupported installed native prerequisite {role}: {relative}.")
            continue
        if not _pathsafe(relative):
            raise ValueError(f"Native dependency path is not portable in scene packs: {relative}.")
        suffix = Path(relative).suffix.lower()
        limit = asset_limit
        if role in image_roles or re.fullmatch(
            r"system\.[a-z0-9_-]+\.(?:day|night|bump|cloud|specular)", role
        ):
            allowed = suffix in IMAGE_SUFFIXES
        elif role in font_roles or re.fullmatch(
            r"system\.[a-z0-9_-]+\.annotation\.marker_font", role
        ):
            allowed = suffix in FONT_SUFFIXES
        elif role == "palette":
            allowed, limit = suffix in PALETTE_SUFFIXES, PALETTE_LIMIT
        elif role == "camera.observer_track":
            allowed = suffix in TRACK_SUFFIXES
        elif role == "layers.stars":
            allowed = suffix in STAR_SUFFIXES or relative == "stars/BSC"
        elif role in record_roles or re.fullmatch(
            r"system\.[a-z0-9_-]+\.layers\.(?:markers|arcs)", role
        ):
            allowed = suffix in ("", ".txt", ".dat")
        elif role in {"satellite.catalog", "camera.norad_catalog"}:
            allowed = suffix == ".tle" or relative.lower().endswith(".omm.csv")
            if role == "camera.norad_catalog":
                limit = min(limit, 16 * 1024 * 1024)
        elif role == "spice.kernels":
            allowed = suffix == ".bsp"
        elif role in {"rayleigh.recipe", "rayleigh.table"}:
            # Native active Rayleigh has ≥273 mandatory tables plus its recipe.
            # Neither bounded portable format fits an active table family.
            raise ValueError(
                "Rayleigh recipe and table sets are local-only: their mandatory dependency count exceeds portable pack and replay limits."
            )
        elif role == "ephemeris.jpl_file" and allow_jpl:
            # Native inspection establishes the packed DE header; never accept
            # arbitrary binary paths by extension alone.
            allowed = suffix in (".200", ".405", ".406", ".bin")
        else:
            raise ValueError(f"Unsupported native pack dependency role: {role}.")
        if not allowed:
            raise ValueError(f"Unsupported native pack asset type for {role}: {relative}.")
        if row["sha256"] is not None:
            if row["size"] > limit:
                raise ValueError(f"Native dependency exceeds scene pack size limit: {relative}.")
            paths[relative] = min(paths.get(relative, asset_limit), limit)
            stamps[relative] = (row["size"], row["sha256"])
    _path_consistency(
        {row["path"] for row in report["entries"] if row["scope"] == "project"}
        | {SCENE, TOML_SCENE, MANIFEST, RECEIPT}
    )
    if len(paths) > max_assets:
        raise ValueError(f"Native dependency pack exceeds its {max_assets}-asset limit.")
    return paths, stamps


def _native_source_paths(report):
    """Use the renderer's contained resolved targets, not pathname re-resolution.

    The source is re-inspected before publication and every copied byte is
    checked against the original stamp. A staged pack materializes aliases as
    regular logical files; the receiving machine never follows a source link.
    """
    return {
        row["path"]: row.get("resolved_path", row["path"])
        for row in validate_report(report)["entries"]
        if row["scope"] == "project" and row["sha256"] is not None
    }


def _portable_native_report(report):
    normalized = validate_report(report)
    rows = [
        {key: value for key, value in row.items() if key != "resolved_path"}
        for row in normalized["entries"]
    ]
    canonical = json.dumps(rows, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )
    return validate_report({**normalized, "entries": rows, "sha256": digest(canonical)})


def _native_inventory_difference(expected, actual):
    def keyed(report):
        return {(row["scope"], row["role"], row["path"]): row for row in report["entries"]}

    before, after = keyed(expected), keyed(actual)
    keys = sorted(set(before) | set(after))
    changes = [
        f"{scope}:{path} ({role})"
        for scope, role, path in keys
        if before.get((scope, role, path)) != after.get((scope, role, path))
    ]
    if not changes:
        return "dependency ordering or digest changed"
    return ", ".join(changes[:8]) + (f", and {len(changes) - 8} more" if len(changes) > 8 else "")


def _match_native_inventory(inspector, project, scene_member, source, expected):
    actual = inspector.inventory(project / scene_member, project, source)
    if actual != expected:
        raise ValueError(
            "Native scene dependency inventory changed or does not match the pack: "
            + _native_inventory_difference(expected, actual)
            + "."
        )


def _certify_native_files(inspector, manifest, files):
    """Stage exact approved bytes, then ask the actual renderer to resolve them."""
    scene_member = SCENE_MEMBERS[manifest["version"]]
    with TemporaryDirectory(prefix="xplanet-native-pack-check-") as directory:
        root = Path(directory).resolve()
        project = _publish(root / "project", files, as_directory=True)
        _match_native_inventory(
            inspector, project, scene_member, files[scene_member], manifest["dependencies"]
        )
        inspector.validate_stage(project / scene_member, project, files[scene_member])
        _match_native_inventory(
            inspector, project, scene_member, files[scene_member], manifest["dependencies"]
        )


def export_pack(source, destination, *, provenance=None, project_root=None, renderer=None):
    source = Path(source).expanduser()
    if (
        not source.is_absolute()
        or not source.name
        or any(not ch.isprintable() for ch in str(source))
    ):
        raise ValueError("Choose an explicit absolute authored scene file with a printable name.")
    asset_root = source.parent if project_root is None else Path(project_root).expanduser()
    try:
        relative_scene = source.relative_to(asset_root)
    except ValueError:
        raise ValueError("The authored scene must be inside the explicit project root.") from None
    if not relative_scene.parts or ".." in relative_scene.parts:
        raise ValueError("The authored scene must be inside the explicit project root.")
    version = (
        (NATIVE_TOML_VERSION if scene_format(source) == ".toml" else NATIVE_VERSION)
        if renderer is not None
        else (TOML_VERSION if scene_format(source) == ".toml" else VERSION)
    )
    scene_member = SCENE_MEMBERS[version]
    with _directory(asset_root) as parent:
        scene = _approved_bytes(parent, relative_scene.as_posix(), SCENE_LIMIT)
        inspector = Inspector(renderer) if renderer is not None else None
        if inspector is not None:
            exact_scene, source_identity = read_file(source, SCENE_LIMIT)
            if exact_scene != scene:
                raise ValueError("Authored source changed before native dependency export.")
            report = inspector.inventory(
                source, asset_root, scene, expected_identity=source_identity
            )
            from .toml_handoff import _reject_mutable_dependencies

            _reject_mutable_dependencies(asset_root, report)
            asset_limits, native_stamps = _native_asset_limits(report)
            source_paths = _native_source_paths(report)
        else:
            asset_limits = _scene_asset_limits(scene, scene_member)
            if len(asset_limits) > MAX_ASSETS:
                raise ValueError(f"Legacy scene pack exceeds its {MAX_ASSETS}-asset limit.")
        paths = set(asset_limits)
        meta_limit = NATIVE_META_LIMIT if inspector is not None else META_LIMIT
        approvals = (
            {}
            if provenance is None
            else _object(_read_input(provenance, meta_limit), meta_limit, "asset provenance")
        )
        _provenance(approvals, paths)
        files = {scene_member: scene}
        manifest = {
            "schema": SCHEMA,
            "version": version,
            "scene": {"bytes": len(scene), "sha256": digest(scene)},
            "assets": {},
        }
        logical = {scene_member: scene}
        if inspector is not None:
            manifest["dependencies"] = _portable_native_report(report)
            manifest["renderer_sha256"] = inspector.sha256
        left = LIMIT - meta_limit - len(scene) - (len(paths) + 2) * 128
        for index, relative in enumerate(sorted(paths)):
            selected = source_paths[relative] if inspector is not None else relative
            raw = _approved_bytes(parent, selected, min(left, asset_limits[relative]))
            entry = approvals[relative]
            if digest(raw) != entry["sha256"]:
                raise ValueError("Asset changed since approval; review the redistribution again.")
            if inspector is not None:
                if (len(raw), digest(raw)) != native_stamps[relative]:
                    raise ValueError(f"Native dependency changed before copy: {relative}.")
                logical[relative] = raw
            left -= len(raw)
            member = f"asset-{index:02}"
            files[member] = raw
            manifest["assets"][relative] = entry | {"member": member, "bytes": len(raw)}
        if inspector is not None:
            _certify_native_files(inspector, manifest, logical)
            if (
                inspector.inventory(source, asset_root, scene, expected_identity=source_identity)
                != report
            ):
                raise ValueError("Native dependency inventory changed during pack staging.")
    manifest_raw = encode(manifest)
    if len(manifest_raw) > meta_limit:
        raise ValueError("Scene pack provenance is too large.")
    files[MANIFEST] = manifest_raw
    return _publish(destination, {"pack": write_stored_archive(files)}, as_directory=False)


def verify_pack(raw):
    """Check archive integrity; native dependency completeness needs a selected renderer."""
    if len(raw) > LIMIT:
        raise ValueError("Scene pack exceeds 20 MiB.")
    try:
        files = read_stored_archive(
            raw, min_files=2, max_files=MAX_NATIVE_ASSETS + 2, member_limit=LIMIT
        )
        manifest_raw = files.pop(MANIFEST)
        manifest = _object(manifest_raw, NATIVE_META_LIMIT, "scene pack manifest")
        native = manifest.get("version") in NATIVE_VERSIONS
        if not native and (len(manifest_raw) > META_LIMIT or len(files) > MAX_ASSETS + 1):
            raise ValueError("Legacy scene pack exceeds its asset or manifest limit.")
        expected_fields = {"schema", "version", "scene", "assets"}
        if native:
            expected_fields.update(("dependencies", "renderer_sha256"))
        if (
            set(manifest) != expected_fields
            or manifest["schema"] != SCHEMA
            or type(manifest["version"]) is not int
            or manifest["version"] not in SCENE_MEMBERS
            or encode(manifest) != manifest_raw
        ):
            raise ValueError("Unsupported or noncanonical scene pack manifest.")
        scene_member = SCENE_MEMBERS[manifest["version"]]
        scene = files.pop(scene_member)
        if native:
            read_scene_object(scene, scene_member)
            if not isinstance(manifest["renderer_sha256"], str) or not HASH.fullmatch(
                manifest["renderer_sha256"]
            ):
                raise ValueError("Invalid producer renderer digest in native pack.")
            asset_limits, native_stamps = _native_asset_limits(manifest["dependencies"])
            if manifest["dependencies"] != _portable_native_report(manifest["dependencies"]):
                raise ValueError("Portable native dependencies must not contain source aliases.")
        else:
            asset_limits = _scene_asset_limits(scene, scene_member)
        paths = set(asset_limits)
        statement = manifest["scene"]
        if (
            statement != {"bytes": len(scene), "sha256": digest(scene)}
            or type(statement["bytes"]) is not int
        ):
            raise ValueError("Scene pack document integrity check failed.")
        entries = manifest["assets"]
        if not isinstance(entries, dict) or set(entries) != paths:
            raise ValueError("Asset list does not match authored scene.")
        verified = {scene_member: scene}
        provenance = {}
        for index, relative in enumerate(sorted(paths)):
            entry = entries[relative]
            member = f"asset-{index:02}"
            if not isinstance(entry, dict) or entry.get("member") != member:
                raise ValueError("Scene pack member does not match its approved slot.")
            payload = files.pop(member)
            if len(payload) > asset_limits[relative]:
                raise ValueError("Asset exceeds its scene pack size limit.")
            if type(entry.get("bytes")) is not int or entry["bytes"] != len(payload):
                raise ValueError("Asset size does not match manifest.")
            if entry.get("sha256") != digest(payload):
                raise ValueError("Asset digest does not match manifest.")
            if native and (len(payload), digest(payload)) != native_stamps[relative]:
                raise ValueError("Asset bytes do not match the native dependency inventory.")
            provenance[relative] = {
                key: value for key, value in entry.items() if key not in {"member", "bytes"}
            }
            verified[relative] = payload
        _provenance(provenance, paths)
        if files:
            raise ValueError("Unmanifested scene pack members were refused.")
        return manifest, verified
    except (
        KeyError,
        TypeError,
        zipfile.BadZipFile,
        NotImplementedError,
        OverflowError,
        UnicodeError,
        RecursionError,
        RuntimeError,
    ):
        raise ValueError("Invalid or unsupported scene pack.") from None


def _restore_pack(source, destination, *, renderer=None):
    raw = _read_input(source, LIMIT)
    manifest, files = verify_pack(raw)
    inspector = None
    if manifest["version"] in NATIVE_VERSIONS:
        if renderer is None:
            raise ValueError(
                "Native dependency packs require an explicit compatible renderer for import."
            )
        inspector = Inspector(renderer)
        _certify_native_files(inspector, manifest, files)
    files[RECEIPT] = encode({"archive_sha256": digest(raw), "activated": False, "pack": manifest})
    return (
        _publish(destination, files, as_directory=True),
        SCENE_MEMBERS[manifest["version"]],
        manifest,
        inspector,
    )


def import_pack(source, destination, *, renderer=None):
    return _restore_pack(source, destination, renderer=renderer)[0]


def preview_pack(source, destination, *, renderer):
    destination = Path(destination).expanduser()
    executable = Path(renderer).expanduser()
    if destination.suffix.lower() != ".png" or not destination.is_absolute():
        raise ValueError("Choose an absolute new PNG path for the preview.")
    if os.path.lexists(destination):
        raise ValueError("Destination already exists. Nothing was overwritten.")
    if (
        not executable.is_absolute()
        or not executable.is_file()
        or not os.access(executable, os.X_OK)
    ):
        raise ValueError("Choose an explicit absolute renderer executable.")
    executable = executable.resolve(strict=True)
    with TemporaryDirectory(prefix="xplanet-pack-preview-") as staging:
        root = Path(staging).resolve()
        bundle, scene_member, manifest, inspector = _restore_pack(
            source, root / "bundle", renderer=executable
        )
        scene = bundle / scene_member
        scene_source = _read_input(scene, SCENE_LIMIT)
        output = read_scene_object(scene_source, scene_member)["output"]
        width, height = output["width"], output["height"]
        # The pack may carry an 8K scene, but exchanging its illustrative
        # preview has a smaller envelope. Reject that preview before rendering.
        if (
            type(width) is not int
            or type(height) is not int
            or not 1 <= width <= PREVIEW_MAX_SIDE
            or not 1 <= height <= PREVIEW_MAX_SIDE
            or width * height > PREVIEW_MAX_PIXELS
        ):
            raise ValueError(
                "The pack preview exceeds 4,096 pixels per side or 8,388,608 pixels total. "
                "Import the pack and open its scene in the Configurator for a full-size preview."
            )
        if inspector is not None:
            _match_native_inventory(
                inspector, bundle, scene_member, scene_source, manifest["dependencies"]
            )
            capability_identity = None
        else:
            capability_identity = check_local_renderer(scene_source, scene, executable)
        frame = root / "preview.png"
        try:
            with open(root / "renderer.log", "wb") as log:
                completed = subprocess.run(
                    [
                        str(executable),
                        "--scene",
                        str(scene),
                        "--output",
                        str(frame),
                    ],
                    cwd=root,
                    env={"PATH": os.defpath, "HOME": str(root), "TMPDIR": str(root), "TZ": "UTC"},
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=log,
                    timeout=90,
                    check=False,
                )
        except subprocess.TimeoutExpired:
            raise ValueError("The renderer timed out before completing a preview.") from None
        if capability_identity is not None:
            verified_identity(executable, *capability_identity)
        if inspector is not None:
            _match_native_inventory(
                inspector, bundle, scene_member, scene_source, manifest["dependencies"]
            )
        if completed.returncode:
            raise ValueError("The renderer refused this scene. Use a compatible v2 renderer.")
        return _publish(
            destination,
            {"pack": preview_bytes(_read_input(frame, PREVIEW_LIMIT))},
            as_directory=False,
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--export", type=Path, metavar="AUTHORED_SCENE")
    modes.add_argument("--import", dest="archive", type=Path, metavar="PACK")
    modes.add_argument("--inspect", type=Path, metavar="PACK")
    modes.add_argument("--preview-pack", type=Path, metavar="PACK")
    parser.add_argument("--renderer", type=Path)
    parser.add_argument(
        "--project-root",
        type=Path,
        help="For export, resolve assets from this project instead of beside the scene.",
    )
    parser.add_argument("--destination", type=Path)
    parser.add_argument(
        "--provenance", type=Path, help="Explicit asset hash/source/license approvals"
    )
    args = parser.parse_args(argv)
    if (args.inspect is None) != (args.destination is not None):
        parser.error("Export, import and preview require --destination; inspection does not write.")
    if args.preview_pack is not None and args.renderer is None:
        parser.error("--preview-pack requires --renderer.")
    if args.inspect is not None and args.renderer is not None:
        parser.error("--inspect is data-only and does not take --renderer.")
    if args.export is None and (args.provenance is not None or args.project_root is not None):
        parser.error("--provenance and --project-root are only for export.")
    try:
        if args.inspect:
            manifest, _ = verify_pack(_read_input(args.inspect, LIMIT))
            if manifest["version"] in NATIVE_VERSIONS:
                print(
                    "Archive integrity checked; native completeness requires import or preview with an explicit renderer.",
                    file=sys.stderr,
                )
            print(encode(manifest).decode(), end="")
        elif args.preview_pack:
            target = preview_pack(args.preview_pack, args.destination, renderer=args.renderer)
            print(f"Scene-pack preview ready: {target}. Desktop settings unchanged.")
        else:
            target = (
                export_pack(
                    args.export,
                    args.destination,
                    provenance=args.provenance,
                    project_root=args.project_root,
                    renderer=args.renderer,
                )
                if args.export
                else import_pack(args.archive, args.destination, renderer=args.renderer)
            )
            print(f"Scene pack ready: {target}. Nothing rendered or activated.")
        return 0
    except (OSError, ValueError) as error:
        print("Scene pack refused: " + native_error(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
