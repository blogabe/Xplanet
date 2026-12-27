"""Bounded consumer of the renderer's native immutable dependency inventory."""

import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from .exchange import unique_object
from .resources import BoundedLog, binary_signature, verified_identity, renderer_environment, safe
from .scene_features import (
    advertised_scene_features,
    require_scene_features,
    required_scene_features,
    snapshot_scene,
)

CAPABILITY = "dependencies.native.v1"
ENTRY_LIMIT = 4096
FILE_LIMIT = 512 * 1024 * 1024
TOTAL_LIMIT = 4 * 1024 * 1024 * 1024
ENTRIES_LIMIT = 2 * 1024 * 1024
REPORT_LIMIT = ENTRIES_LIMIT + 4096
SOURCE_LIMIT = 1024 * 1024
HASH = re.compile(r"[0-9a-f]{64}")
ROLE = re.compile(r"[a-z][a-z0-9._-]{0,127}")


def _path(value):
    return (
        type(value) is str
        and len(value) <= 4096
        and all(
            part not in ("", ".", "..")
            and all(character.isprintable() and character not in "\\:" for character in part)
            for part in value.split("/")
        )
    )


def parse_report(raw):
    if len(raw) > REPORT_LIMIT:
        raise ValueError("Native dependency report exceeds its byte limit.")
    try:
        report = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError("Invalid native dependency report JSON or duplicate keys.") from None
    return validate_report(report)


def validate_report(report):
    """Check exact schema and serde compact-array digest, not asset semantics."""
    if (
        not isinstance(report, dict)
        or set(report) != {"schema_version", "count", "total_bytes", "sha256", "entries"}
        or type(report["schema_version"]) is not int
        or report["schema_version"] != 1
        or type(report["count"]) is not int
        or not 0 <= report["count"] <= ENTRY_LIMIT
        or type(report["total_bytes"]) is not int
        or not 0 <= report["total_bytes"] <= TOTAL_LIMIT
        or not isinstance(report["sha256"], str)
        or not HASH.fullmatch(report["sha256"])
        or not isinstance(report["entries"], list)
        or len(report["entries"]) != report["count"]
    ):
        raise ValueError("Invalid native dependency report schema/count/size.")
    normalized, seen, by_file, by_target, total = [], set(), {}, {}, 0
    for row in report["entries"]:
        if (
            not isinstance(row, dict)
            or set(row)
            not in (
                {"role", "scope", "path", "sha256", "size"},
                {"role", "scope", "path", "resolved_path", "sha256", "size"},
            )
            or not isinstance(row["role"], str)
            or not ROLE.fullmatch(row["role"])
            or row["scope"] not in ("project", "installed")
            or not _path(row["path"])
        ):
            raise ValueError("Invalid native dependency entry role, scope or path.")
        key = (row["role"], row["scope"], row["path"])
        if key in seen:
            raise ValueError("Duplicate native dependency selection.")
        seen.add(key)
        alias = "resolved_path" in row
        if alias and (
            row["scope"] != "project"
            or not _path(row["resolved_path"])
            or row["resolved_path"] == row["path"]
        ):
            raise ValueError("Invalid native dependency alias.")
        digest, size = row["sha256"], row["size"]
        if digest is None and size is None:
            # A contained linked parent can resolve to a not-yet-present
            # optional leaf; both alias target and absence are still bound.
            pass
        elif (
            not isinstance(digest, str)
            or not HASH.fullmatch(digest)
            or type(size) is not int
            or not 0 <= size <= FILE_LIMIT
        ):
            raise ValueError("Invalid native dependency hash or byte size.")
        else:
            total += size
        file_key = key[1:]
        stamp = (digest, size, row.get("resolved_path"))
        if by_file.setdefault(file_key, stamp) != stamp:
            raise ValueError("Conflicting native dependency file stamps.")
        target_key = (row["scope"], row.get("resolved_path", row["path"]))
        if by_target.setdefault(target_key, (digest, size)) != (digest, size):
            raise ValueError("Conflicting native dependency target stamps.")
        # serde serializes this struct in exactly this order, dropping
        # resolved_path when absent. JSON object order in stored packs differs.
        canonical = {"role": key[0], "scope": key[1], "path": key[2]}
        if alias:
            canonical["resolved_path"] = row["resolved_path"]
        normalized.append(canonical | {"sha256": digest, "size": size})
    try:
        encoded = json.dumps(
            normalized, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (UnicodeError, ValueError):
        raise ValueError("Invalid native dependency entry encoding.") from None
    if (
        len(encoded) > ENTRIES_LIMIT
        or total != report["total_bytes"]
        or hashlib.sha256(encoded).hexdigest() != report["sha256"]
    ):
        raise ValueError("Native dependency digest or total byte count does not match entries.")
    return {**report, "entries": normalized}


class Inspector:
    """One trusted executable, stamped across all stages of one operation."""

    def __init__(self, binary):
        from .binary_diagnostics import probe

        binary = Path(binary).expanduser()
        if not binary.is_absolute() or not binary.is_file() or not os.access(binary, os.X_OK):
            raise ValueError("Choose an explicit absolute native dependency renderer.")
        self.binary = binary.resolve(strict=True)
        self.stamp, self.digest = binary_signature(self.binary)
        report = asyncio.run(probe(self.binary, machine_only=True))
        self.verify_binary()
        self.features = advertised_scene_features(report, (CAPABILITY,))
        require_scene_features((CAPABILITY,), self.features)

    def verify_binary(self):
        self.stamp = verified_identity(self.binary, self.stamp, self.digest)

    @property
    def sha256(self):
        return self.digest.hex()

    async def _invoke(self, scene, root, flag):
        from .declarative import BoundedBytes
        from .workspace import Workspace

        workspace = Workspace()
        out = BoundedBytes(REPORT_LIMIT, "native dependency or validation report")
        log = BoundedLog()
        try:
            work = workspace.root
            env = renderer_environment(
                {
                    "PATH": os.defpath,
                    "HOME": str(work),
                    "TMPDIR": str(work),
                    "XDG_CACHE_HOME": str(work),
                    "TZ": "UTC",
                    "PYTHONDONTWRITEBYTECODE": "1",
                }
            )
            try:
                code = await workspace._run_child(
                    [
                        str(self.binary),
                        flag,
                        "--scene",
                        str(scene),
                        "--project-root",
                        str(root),
                    ],
                    work,
                    env,
                    log,
                    90,
                    stdout=out,
                )
            except asyncio.TimeoutError:
                raise ValueError("Native dependency inspection timed out; retry.") from None
            if code != 0 or "inherited output pipe remained open" in log.ending():
                detail = (
                    safe(log.ending())
                    .replace(str(root), "<project>")
                    .replace(str(self.binary), "<renderer>")
                )
                raise ValueError(
                    "Native dependency inspection refused the scene or inputs."
                    + (f" {detail}" if detail else " Validate locally for details.")
                )
            return out.value()
        finally:
            workspace.close()

    def inventory(self, scene, root, source, *, expected_identity=None):
        from .selection import read_file

        scene, root = Path(scene), Path(root)
        before, stamp = read_file(scene, SOURCE_LIMIT)
        if before != source or (expected_identity is not None and stamp != expected_identity):
            raise ValueError("Authored source changed before native dependency inspection.")
        require_scene_features(required_scene_features(source, scene), self.features)
        records = snapshot_scene(root, source, scene, allow_external=False)
        records.require(self.features)
        self.verify_binary()
        report = parse_report(asyncio.run(self._invoke(scene, root, "--scene-dependencies-v1")))
        self.verify_binary()
        after, final_stamp = read_file(scene, SOURCE_LIMIT)
        if after != source or final_stamp != stamp:
            raise ValueError("Authored source changed during native dependency inspection.")
        records.verify(root)
        return report

    def validate_stage(self, scene, root, source):
        """Show native warnings for a staged scene; never embed them in a pack."""
        from .selection import read_file

        before, stamp = read_file(scene, SOURCE_LIMIT)
        if before != source:
            raise ValueError("Staged source changed before native validation.")
        require_scene_features(required_scene_features(source, scene), self.features)
        records = snapshot_scene(root, source, scene, allow_external=False)
        records.require(self.features)
        self.verify_binary()
        raw = asyncio.run(self._invoke(scene, root, "--validate"))
        self.verify_binary()
        after, final_stamp = read_file(scene, SOURCE_LIMIT)
        if after != source or stamp != final_stamp:
            raise ValueError("Staged source changed during native validation.")
        try:
            result = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
            if (
                not isinstance(result, dict)
                or type(result.get("schema_version")) is not int
                or result["schema_version"] != 1
                or result.get("valid") is not True
                or not isinstance(result.get("diagnostics"), list)
                or any(
                    not isinstance(item, dict) or item.get("severity") not in ("info", "warning")
                    for item in result["diagnostics"]
                )
            ):
                raise ValueError
        except (ValueError, UnicodeError, RecursionError):
            raise ValueError(
                "Renderer did not return a valid native staged-scene report."
            ) from None
        records.verify(root)
        warnings = [item for item in result["diagnostics"] if item.get("severity") == "warning"]
        for item in warnings[:16]:
            message = (
                safe(str(item.get("message", "scene warning"))[:512])
                .replace(str(root), "<project>")
                .replace(str(self.binary), "<renderer>")
            )
            print(f"Native scene warning: {message}", file=sys.stderr)
        if len(warnings) > 16:
            print(
                f"Native scene warning: {len(warnings) - 16} additional warnings; Validate locally for details.",
                file=sys.stderr,
            )
