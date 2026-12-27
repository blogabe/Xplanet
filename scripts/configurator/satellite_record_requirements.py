"""Conservative lexical satellite, arc, and marker requirements, not a row/value parser."""

from dataclasses import dataclass
import hashlib
import io
import os
from pathlib import Path
import re
import stat

from .fileio import fingerprint

CAPABILITY = "records.satellites.diagnostics.v1"
SATELLITES_V2 = "records.satellites.v2"
ARCS_V2 = "records.arcs.v2"
MARKERS_V2 = "records.markers.v2"
MARKER_BODY_POSITION = "records.markers.body_position.v1"
MARKER_BODY_LIGHT_TIME = "records.markers.body_position.light_time.v1"
MARKER_BODY_LIGHT_TIME_EXTENDED = "records.markers.body_position.light_time_extended.v1"
MARKER_COMPANION_POSITION = "records.markers.companion_body_position.v1"
MARKER_COMPANION_LIGHT_TIME = "records.markers.companion_body_position.light_time.v1"
MARKER_COMPANION_TRACK_LIGHT_TIME = "records.markers.companion_body_position.track_light_time.v1"
# Renderer 4eaaf65 adds named position; no body-name or geometry validation here.
# Exact new lexical forms from renderer 893292c, src/overlay/{satellites,arcs}.rs.
# Neither this registry nor the scan interprets field values.
SATELLITE_V2_KEYS = frozenset(("circle", "arc_thickness"))
ARC_V2_KEYS = frozenset(("arc_thickness",))
# Exact new marker field names from renderer 01386b9, src/overlay/markers.rs.
MARKER_V2_KEYS = frozenset(("radius", "min_radius", "max_radius", "min_radius_for_markers", "lang"))
# Generated from the string alternatives of the pinned 2.2.4 (9cd1a39)
# satellite selector's match k in src/overlay/satellites.rs. Do not copy
# the meaning, value parsers, or render logic into the launcher.
BASELINE_KEYS = frozenset(
    (
        "align",
        "altcirc",
        "color",
        "font",
        "fontsize",
        "image",
        "spacing",
        "thickness",
        "trail",
        "trail_output",
        "transparent",
    )
)
SELECTOR_LIMIT = 4 * 1024 * 1024
CATALOG_LIMIT = 16 * 1024 * 1024
TOTAL_LIMIT = 64 * 1024 * 1024
LINE_LIMIT = 8192
LINE_BYTES = 511
MAX_SELECTORS = 16
MAX_RECORD_FILES = 4096
MAX_DIAGNOSTICS = 16
LEGACY_WARNING = (
    "Legacy satellite validation: the selected renderer does not advertise complete "
    "satellite record diagnostics. Only baseline lexical syntax was checked; "
    "malformed known values or absent catalog records may still be skipped. "
    "Use a diagnostics-capable renderer for full validation."
)


class RecordInputError(ValueError):
    """An invalid explicit record reference must never be opened."""


def paths_from_document(document, field="satellites"):
    if not isinstance(document, dict) or not isinstance(document.get("layers"), dict):
        return ()
    paths = document["layers"].get(field, [])
    if not isinstance(paths, list) or any(type(path) is not str for path in paths):
        raise RecordInputError(
            f"layers.{field} must be an array of explicit project-relative paths."
        )
    # The native explicit satellite and sky-arc arrays are bounded at 16.
    # Ground records have no such per-list bound in 2.2.4; enforce only a
    # large aggregate safety cap across all lists and companion files.
    limit = (
        MAX_SELECTORS if field in ("satellites", "sky_arcs", "sky_markers") else MAX_RECORD_FILES
    )
    if len(paths) > limit:
        raise RecordInputError(f"layers.{field} preflight supports at most {limit} explicit files.")
    for path in paths:
        if any(
            part in ("", ".", "..") or any(not c.isprintable() or c in '\\:"<>|?*' for c in part)
            for part in path.split("/")
        ):
            raise RecordInputError(f"layers.{field} must use portable project-relative paths.")
    return tuple(dict.fromkeys(paths))


def scene_satellite_paths(document):
    """Bound each explicit selector list, then deduplicate across body scopes.

    Do not implement the renderer's inheritance or body/target semantics in
    the launcher; preflight every explicitly referenced selector conservatively.
    Native validation decides which scope is valid, selected or overridden.
    """
    paths = list(paths_from_document(document))
    system = document.get("system") if isinstance(document, dict) else None
    if isinstance(system, dict):
        bodies = system.get("bodies")
        scopes = [system.get("defaults"), *(bodies.values() if isinstance(bodies, dict) else ())]
        for scope in scopes:
            if isinstance(scope, dict):
                paths.extend(paths_from_document(scope))
    result = tuple(dict.fromkeys(paths))
    if len(result) > MAX_RECORD_FILES // 3:
        raise RecordInputError(
            "Authored satellite records exceed the bounded preflight file limit."
        )
    return result


def _tokens(line):
    """Recognize only lexical boundaries: ASCII space, quotes, braces, comment."""
    tokens, start, closer = [], None, None
    for i, character in enumerate(line):
        if closer:
            if character == closer:
                closer = None
        elif character in " \t\r\n\v\f#":
            if start is not None:
                tokens.append(line[start:i])
                start = None
            if character == "#":
                return tokens
        else:
            if start is None:
                start = i
            if character == '"':
                closer = '"'
            elif character == "{":
                closer = "}"
    if closer:
        return None
    if start is not None:
        tokens.append(line[start:])
    return tokens


def _satellite_scan(raw, relative):
    """Return whether rows exist and located syntax that needs diagnostics."""
    issues, v2 = [], []
    has_rows = False

    def issue(line, message):
        if len(issues) < MAX_DIAGNOSTICS:
            issues.append((relative, line, message))

    def require_v2(line, message):
        if len(v2) < MAX_DIAGNOSTICS:
            v2.append((SATELLITES_V2, "layers.satellites", relative, line, message))
        issue(line, message)

    for line, payload in enumerate(io.BytesIO(raw), 1):
        payload = payload.removesuffix(b"\n")
        if line == LINE_LIMIT + 1:
            issue(line, "selector exceeds the baseline line limit")
            has_rows = True
        if len(payload) > LINE_BYTES:
            issue(line, "overlong selector row")
            has_rows = True
            continue
        try:
            tokens = _tokens(payload.decode("utf-8"))
        except UnicodeError:
            tokens = None
        if tokens is None:
            issue(line, "invalid UTF-8 or unclosed quoted/braced token")
            has_rows = True
            continue
        if not tokens:
            continue
        has_rows = True
        ids = 0
        for index, token in enumerate(tokens):
            if token.startswith('"') and token.endswith('"'):
                if not ids:
                    require_v2(line, "title before catalog ID")
            elif token.startswith("{"):
                require_v2(line, "brace title")
            elif "=" in token:
                key, value = token.split("=", 1)
                if key in SATELLITE_V2_KEYS:
                    require_v2(line, f"new key {key!r}")
                elif key not in BASELINE_KEYS:
                    issue(line, f"new or unknown key {key[:64]!r}")
                elif key == "trail_output":
                    issue(line, "trail_output is ignored by legacy authored rendering")
                elif not ids:
                    require_v2(line, f"option {key!r} before ID")
                elif not value:
                    issue(line, f"ambiguous option {key!r} with no value")
            elif re.fullmatch(r"\+?[0-9]{1,9}", token):
                ids += 1
                if ids > 1:
                    issue(line, "catalog ID is not the first unique token")
                elif index:
                    require_v2(line, "catalog ID is not first")
            else:
                issue(line, "unrecognized selector token")
        if ids != 1:
            issue(line, "expected one catalog ID")
    return has_rows, tuple(issues), tuple(v2)


def lexical_requirements(raw, relative):
    rows, issues, _ = _satellite_scan(raw, relative)
    return rows, issues


def _arc_scan(raw, relative, field):
    issues = []
    for line, payload in enumerate(io.BytesIO(raw), 1):
        # Invalid rows are the native validator's job, but do not stop
        # finding a later explicit v2 request when diagnostics are bounded.
        try:
            tokens = _tokens(payload.decode("utf-8"))
        except UnicodeError:
            continue
        if not tokens:
            continue
        coordinates = 0
        for token in tokens:
            if "=" not in token:
                coordinates += 1
                continue
            key = token.split("=", 1)[0]
            if key in ARC_V2_KEYS or coordinates < 4:
                message = (
                    f"new arc key {key!r}"
                    if key in ARC_V2_KEYS
                    else "option before four arc coordinates"
                )
                if len(issues) < MAX_DIAGNOSTICS:
                    issues.append((ARCS_V2, f"layers.{field}", relative, line, message))
    return tuple(issues)


def arc_paths_from_document(document):
    return tuple(
        (field, path)
        for field in ("arcs", "sky_arcs")
        for path in paths_from_document(document, field)
    )


def _marker_scan(raw, relative, field):
    by_feature = {}

    def flag(capability, line, message):
        issues = by_feature.setdefault(capability, [])
        if len(issues) < MAX_DIAGNOSTICS:
            issues.append((capability, f"layers.{field}", relative, line, message))

    def is_title(token):
        return (token.startswith('"') and token.endswith('"')) or (
            token.startswith("{") and token.endswith("}")
        )

    for line, payload in enumerate(io.BytesIO(raw), 1):
        if len(payload.removesuffix(b"\n")) > LINE_BYTES:
            continue  # Native authored validator rejects malformed rows.
        try:
            tokens = _tokens(payload.decode("utf-8"))
        except UnicodeError:
            continue
        if not tokens:
            continue
        # A non-pixel/absolute position is a named-body request, not evidence
        # that its value is a supported catalogue body. No coordinate pair is
        # required for a different body; that semantic decision is native.
        named = any(
            token.startswith("position=")
            and not is_title(token)
            and token.split("=", 1)[1] not in ("pixel", "absolute")
            for token in tokens
        )
        has_coordinate_token = any("=" not in token and not is_title(token) for token in tokens)
        if named and field != "sky_markers":
            flag(MARKER_BODY_POSITION, line, "named marker body position")
        coords = 0
        for token in tokens:
            title = is_title(token)
            interleaved = coords < 2 and (not named or has_coordinate_token)
            if title:
                message = "title before two marker coordinates" if interleaved else None
            elif "=" in token:
                key = token.split("=", 1)[0]
                message = (
                    f"new marker key {key!r}"
                    if key in MARKER_V2_KEYS
                    else ("option before two marker coordinates" if interleaved else None)
                )
            else:
                coords += 1
                message = None
            if message:
                flag(MARKERS_V2, line, message)
    return tuple(item for issues in by_feature.values() for item in issues)


def marker_paths_from_document(document):
    return tuple(
        (field, path)
        for field in ("markers", "optional_markers", "sky_markers")
        for path in paths_from_document(document, field)
    )


@dataclass(frozen=True)
class RecordSnapshot:
    paths: tuple
    files: tuple
    has_rows: bool
    issues: tuple
    annotation_paths: tuple = ()
    v2_issues: tuple = ()
    named_light_time: bool = False
    allow_external: bool = True
    named_light_time_extended: bool = False
    companion_named_paths: tuple = ()
    companion_track_light_time: bool = False

    @property
    def required_features(self):
        return tuple(sorted({item[0] for item in self.v2_issues}))

    def require(self, advertised):
        missing = tuple(item for item in self.v2_issues if item[0] not in advertised)
        if missing:
            raise RecordFeaturesRequired(missing)

    def verify(self, root):
        try:
            current = snapshot(
                root,
                self.paths,
                self.annotation_paths,
                self.named_light_time,
                allow_external=self.allow_external,
                named_light_time_extended=self.named_light_time_extended,
                companion_named_paths=self.companion_named_paths,
                companion_track_light_time=self.companion_track_light_time,
            )
        except (OSError, ValueError) as error:
            raise ValueError(
                "Record selector, annotation or companion changed or became unavailable; retry."
            ) from error
        if self != current:
            raise ValueError(
                "Record selector, annotation or companion changed during the operation; retry."
            )


def _file(root, root_fd, relative, limit, *, optional=False, allow_external=True):
    """Follow the renderer's explicit linked record, bind its resolved bytes.

    Local compatibility follows ordinary project and external symlinks. Native
    certification allows only contained targets. Open resolved parent components
    with NOFOLLOW and re-resolve the authored name before returning the stamp.
    """
    from .scene_pack import _directory, _parent

    logical = root / relative

    def resolve_link():
        try:
            return logical.resolve(strict=False)
        except (OSError, RuntimeError) as error:
            raise RecordInputError(
                f"Record link could not be resolved safely: {relative}."
            ) from error

    target = resolve_link()
    contained = target.is_relative_to(root)
    if not contained and not allow_external:
        raise RecordInputError(
            f"Native static review requires a contained record target: {relative}."
        )

    def read_at(parent, name):
        parent_before = fingerprint(os.fstat(parent))
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            before = fingerprint(os.fstat(stream.fileno()))
            if not stat.S_ISREG(before[2]) or before[3] > limit:
                raise RecordInputError(f"Record asset is not a bounded regular file: {relative}.")
            raw = stream.read(limit + 1)
            if (
                len(raw) != before[3]
                or before != fingerprint(os.fstat(stream.fileno()))
                or before != fingerprint(os.stat(name, dir_fd=parent, follow_symlinks=False))
                or parent_before != fingerprint(os.fstat(parent))
                or resolve_link() != target
            ):
                raise RecordInputError(f"Record asset or link changed while checking: {relative}.")
        return raw, (relative, str(target), parent_before, before, hashlib.sha256(raw).digest())

    try:
        if contained:
            if target == root:
                raise RecordInputError(f"Record asset is not a regular file: {relative}.")
            with _parent(root_fd, target.relative_to(root).as_posix()) as (parent, name):
                return read_at(parent, name)
        # The local explicit renderer input can be outside the project. Its
        # resolved parent is still walked safely; we never read an unrelated
        # implicit external file or permit this in native transport.
        if not target.parent.exists():
            raise FileNotFoundError
        with _directory(target.parent) as parent:
            return read_at(parent, target.name)
    except FileNotFoundError as error:
        if optional and resolve_link() == target:
            return None, (relative, str(target), None)
        raise RecordInputError(f"Record input is missing or changed: {relative}.") from error
    except RecordInputError:
        raise
    except (OSError, RuntimeError, ValueError) as error:
        raise RecordInputError(
            f"Record asset or link could not be opened safely: {relative}."
        ) from error


def snapshot(
    root,
    paths,
    annotation_paths=(),
    named_light_time=False,
    *,
    allow_external=True,
    named_light_time_extended=False,
    companion_named_paths=(),
    companion_track_light_time=False,
):
    if not paths and not annotation_paths:
        return RecordSnapshot(
            (),
            (),
            False,
            (),
            named_light_time=named_light_time,
            allow_external=allow_external,
            named_light_time_extended=named_light_time_extended,
            companion_named_paths=companion_named_paths,
            companion_track_light_time=companion_track_light_time,
        )
    from .scene_pack import _directory

    root = Path(root).resolve(strict=True)
    if 3 * len(paths) + len(annotation_paths) > MAX_RECORD_FILES:
        raise RecordInputError(
            f"Record preflight exceeds {MAX_RECORD_FILES} total files including companions."
        )
    files, issues, v2 = [], [], []
    has_rows, remaining = False, TOTAL_LIMIT
    with _directory(root) as folder:
        for path in paths:
            raw, stamp = _file(
                root,
                folder,
                path,
                min(SELECTOR_LIMIT, remaining),
                optional=True,
                allow_external=allow_external,
            )
            files.append(stamp)
            if raw is None:
                # No selected rows yet; the native renderer can draw the
                # rest of the scene. The missing selector is still stamped.
                continue
            remaining -= len(raw)
            rows, found, new = _satellite_scan(raw, path)
            if new and not any(item[0] == SATELLITES_V2 for item in v2):
                v2.extend(new)
            has_rows |= rows
            issues.extend(found[: MAX_DIAGNOSTICS - len(issues)])
            # Native companion precedence is .tle, then .omm.csv. Include
            # presence/absence of both to detect a newly introduced shadow.
            for suffix in (".tle", ".omm.csv"):
                raw, stamp = _file(
                    root,
                    folder,
                    path + suffix,
                    min(CATALOG_LIMIT, remaining),
                    optional=True,
                    allow_external=allow_external,
                )
                files.append(stamp)
                if raw is not None:
                    remaining -= len(raw)
        for field, path in annotation_paths:
            limit = 512 * 1024 if field == "sky_arcs" else SELECTOR_LIMIT
            # Let the native diagnostic distinguish an unpublished generated
            # ground arc or marker from a genuinely invalid scene; stamp absence and
            # reject appearance during the operation. Missing sky arcs fail native validation; absent optional markers
            # are valid, and their absence is explicitly snapshotted.
            raw, stamp = _file(
                root,
                folder,
                path,
                min(limit, remaining),
                optional=True,
                allow_external=allow_external,
            )
            files.append(stamp)
            if raw is None:
                continue
            remaining -= len(raw)
            new = (
                _marker_scan(raw, path, field)
                if field in ("markers", "optional_markers", "sky_markers")
                else _arc_scan(raw, path, field)
            )
            # Bound diagnostics per feature, never let one feature or one
            # prolific file suppress a different requested capability.
            existing = {item[0] for item in v2}
            v2.extend(item for item in new if item[0] not in existing)
            for required, enabled, detail in (
                (
                    MARKER_BODY_LIGHT_TIME,
                    named_light_time,
                    "named marker body position with camera.light_time=true",
                ),
                (
                    MARKER_BODY_LIGHT_TIME_EXTENDED,
                    named_light_time_extended,
                    "named marker body position with extended light-time camera",
                ),
                (
                    MARKER_COMPANION_POSITION,
                    field == "markers" and path in companion_named_paths,
                    "named marker body position in a companion or inherited marker list",
                ),
                (
                    MARKER_COMPANION_LIGHT_TIME,
                    named_light_time and field == "markers" and path in companion_named_paths,
                    "companion named marker body position with camera.light_time=true",
                ),
                (
                    MARKER_COMPANION_TRACK_LIGHT_TIME,
                    companion_track_light_time
                    and field == "markers"
                    and path in companion_named_paths,
                    "companion named marker body position with retarded observer track",
                ),
            ):
                if enabled and required not in existing:
                    for capability, label, relative, line, _ in new:
                        if capability == MARKER_BODY_POSITION:
                            v2.append((required, label, relative, line, detail))
                            break
    return RecordSnapshot(
        paths,
        tuple(files),
        has_rows,
        tuple(issues),
        annotation_paths,
        tuple(v2),
        named_light_time,
        allow_external,
        named_light_time_extended,
        companion_named_paths,
        companion_track_light_time,
    )


def refuse_unbound_records(document, transport):
    if paths := scene_satellite_paths(document):
        raise ValueError(
            f"{transport} cannot yet bind satellite selector and companion bytes: "
            + ", ".join(paths)
            + ". Use local Validate or Preview; no record-aware receipt or export was created."
        )


class SatelliteDiagnosticsRequired(ValueError):
    def __init__(self, issues):
        self.issues = issues
        super().__init__(
            "The selected renderer does not advertise "
            + CAPABILITY
            + ". "
            + "; ".join(f"{path}:{line}: {message}" for path, line, message in issues)
            + ". Choose a renderer with satellite diagnostics; these records would not be reliably diagnosed by the old renderer."
        )


class RecordFeaturesRequired(ValueError):
    def __init__(self, issues):
        self.issues = issues
        super().__init__(
            "Unsupported record grammar: "
            + "; ".join(
                f"{path}:{line}: {message}; requires {capability}"
                for capability, _field, path, line, message in issues
            )
        )
