"""Conservative lexical satellite-selector requirements, not a row/value parser."""

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import stat

from .fileio import fingerprint

CAPABILITY = "records.satellites.diagnostics.v1"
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
MAX_DIAGNOSTICS = 16
LEGACY_WARNING = (
    "Legacy satellite validation: the selected renderer does not advertise complete "
    "satellite record diagnostics. Only baseline lexical syntax was checked; "
    "malformed known values or absent catalog records may still be skipped. "
    "Use a diagnostics-capable renderer for full validation."
)


def paths_from_document(document):
    if not isinstance(document, dict) or not isinstance(document.get("layers"), dict):
        return ()
    paths = document["layers"].get("satellites", [])
    if not isinstance(paths, list) or any(type(path) is not str for path in paths):
        raise ValueError("layers.satellites must be an array of explicit project-relative paths.")
    if len(paths) > MAX_SELECTORS:
        raise ValueError("Satellite selector preflight supports at most 16 explicit files.")
    for path in paths:
        if any(
            part in ("", ".", "..") or any(not c.isprintable() or c in '\\:"<>|?*' for c in part)
            for part in path.split("/")
        ):
            raise ValueError("layers.satellites must use portable project-relative paths.")
    return tuple(dict.fromkeys(paths))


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


def lexical_requirements(raw, relative):
    """Return whether rows exist and located syntax that needs diagnostics."""
    issues = []
    has_rows = False

    def issue(line, message):
        if len(issues) < MAX_DIAGNOSTICS:
            issues.append((relative, line, message))

    lines = raw.split(b"\n", LINE_LIMIT)
    if lines[-1] == b"":
        lines.pop()
    for line, payload in enumerate(lines, 1):
        if line > LINE_LIMIT:
            issue(line, "selector exceeds the baseline line limit")
            has_rows = True
            break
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
                    issue(line, "title before catalog ID needs diagnostic validation")
            elif token.startswith("{"):
                issue(line, "brace title needs diagnostic validation")
            elif "=" in token:
                key, value = token.split("=", 1)
                if key not in BASELINE_KEYS:
                    issue(line, f"new or unknown key {key[:64]!r}")
                elif key == "trail_output":
                    issue(line, "trail_output is ignored by legacy authored rendering")
                elif not value or not ids:
                    issue(line, f"ambiguous option {key!r} before ID or with no value")
            elif re.fullmatch(r"\+?[0-9]{1,9}", token):
                ids += 1
                if index or ids > 1:
                    issue(line, "catalog ID is not the first unique token")
            else:
                issue(line, "unrecognized selector token")
        if ids != 1:
            issue(line, "expected one catalog ID")
    return has_rows, tuple(issues)


@dataclass(frozen=True)
class RecordSnapshot:
    paths: tuple
    files: tuple
    has_rows: bool
    issues: tuple

    def verify(self, root):
        try:
            current = snapshot(root, self.paths)
        except (OSError, ValueError) as error:
            raise ValueError(
                "Satellite selector or companion changed or became unavailable; retry."
            ) from error
        if self != current:
            raise ValueError("Satellite selector or companion changed during the operation; retry.")


def _file(root_fd, relative, limit, *, optional=False):
    from .scene_pack import _parent

    with _parent(root_fd, relative) as (parent, name):
        parent_before = fingerprint(os.fstat(parent))
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        except FileNotFoundError:
            if optional:
                return None, (relative, parent_before, None)
            raise ValueError(f"Satellite selector is missing: {relative}.") from None
        with os.fdopen(fd, "rb") as stream:
            before = fingerprint(os.fstat(stream.fileno()))
            if not stat.S_ISREG(before[2]) or before[3] > limit:
                raise ValueError(f"Satellite asset is not a bounded regular file: {relative}.")
            raw = stream.read(limit + 1)
            if (
                len(raw) != before[3]
                or before != fingerprint(os.fstat(stream.fileno()))
                or before != fingerprint(os.stat(name, dir_fd=parent, follow_symlinks=False))
                or parent_before != fingerprint(os.fstat(parent))
            ):
                raise ValueError(f"Satellite asset changed while checking: {relative}.")
        return raw, (relative, parent_before, before, hashlib.sha256(raw).digest())


def snapshot(root, paths):
    if not paths:
        return RecordSnapshot((), (), False, ())
    from .scene_pack import _directory

    root = Path(root)
    files, issues = [], []
    has_rows, remaining = False, TOTAL_LIMIT
    with _directory(root) as folder:
        for path in paths:
            raw, stamp = _file(folder, path, min(SELECTOR_LIMIT, remaining))
            files.append(stamp)
            remaining -= len(raw)
            rows, found = lexical_requirements(raw, path)
            has_rows |= rows
            issues.extend(found[: MAX_DIAGNOSTICS - len(issues)])
            # Native companion precedence is .tle, then .omm.csv. Include
            # presence/absence of both to detect a newly introduced shadow.
            for suffix in (".tle", ".omm.csv"):
                raw, stamp = _file(
                    folder, path + suffix, min(CATALOG_LIMIT, remaining), optional=True
                )
                files.append(stamp)
                if raw is not None:
                    remaining -= len(raw)
    return RecordSnapshot(paths, tuple(files), has_rows, tuple(issues))


def refuse_unbound_records(document, transport):
    if paths := paths_from_document(document):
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
