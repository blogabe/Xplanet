"""Versioned, read-only catalog of local TotalMarker publication receipts.

This is discovery, not a snapshot exporter or permission to render a path
from an untrusted manifest. Consumers select assets and verify them again
when opening or staging them. No provider I/O or publication recovery.
"""

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import time

from . import health
from .aurora_status import OVERLAY, read_record as read_aurora
from .config import load
from .diagnostics import observation
from .errors import StorageError, TotalMarkerError
from .features import quake
from .paths import RootFS
from .state import load_state

SCHEMA = "xplanet.layer-inventory"
VERSION = 1
OUTPUT_LIMIT = 32 * 1024 * 1024
AUX_LIMIT = 4 * 1024 * 1024
MAX_TIMESTAMP = 32503680000  # Same UTC range as the publication records.
_SOURCE_TIME = {
    "clouds": "source_created_at",
    "quake": "feed_generated_at",
    "storm": "source_at",
    "volcano": "source_report_at",
    "norad": "oldest_epoch_at",
    "aurora": "forecast_at",
}


class _CatalogFS(RootFS):
    """Open nonblocking before testing type, so a local FIFO cannot hang a scan."""

    def read(self, path, limit=34 * 1024 * 1024, *, follow_symlinks=True):
        try:
            with self.parent(path, follow_symlinks=follow_symlinks) as (parent, name):
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                with os.fdopen(os.open(name, flags, dir_fd=parent), "rb") as source:
                    info = os.fstat(source.fileno())
                    if not stat.S_ISREG(info.st_mode):
                        raise StorageError("Expected a regular file")
                    if info.st_size > limit:
                        raise StorageError("File exceeds the configured size limit")
                    data = source.read(limit + 1)
                    if len(data) > limit:
                        raise StorageError("File exceeds the configured size limit")
                    return data
        except FileNotFoundError:
            return None
        except OSError:
            raise StorageError("Contained file read failed") from None


@dataclass(frozen=True)
class _Layer:
    id: str
    product: str
    kind: str
    source: str
    enabled: bool
    files: tuple  # (role, configured path, receipt digest field, maximum bytes)
    journal: str | None


def _layers(settings):
    q, s, v, n, e, a = (
        settings.quake,
        settings.storm,
        settings.volcano,
        settings.norad,
        settings.eclipse,
        settings.aurora,
    )

    def marker(opts):
        return ("markers", opts.marker, "marker_sha256", OUTPUT_LIMIT)

    def arc(opts):
        return ("arcs", opts.arc, "arc_sha256", OUTPUT_LIMIT)

    return (
        _Layer(
            "clouds",
            "clouds",
            "cloud-map",
            "configured-cloud-provider",
            True,
            (("cloud-texture", settings.image, "image_sha256", settings.max_bytes),),
            settings.journal,
        ),
        _Layer("quake", "quake", "markers", "usgs", True, (marker(q),), q.journal),
        _Layer(
            "quake-clusters",
            "quake",
            "markers",
            "usgs",
            q.clusters_enabled,
            (("markers", quake.QUAKE_CLUSTER_MARKER, "cluster_marker_sha256", 1024 * 1024),),
            q.journal,
        ),
        _Layer("storm", "storm", "marker-arcs", "nhc-jtwc", True, (marker(s), arc(s)), s.journal),
        _Layer(
            "volcano",
            "volcano",
            "markers",
            "configured-volcano-provider",
            v.enabled,
            (marker(v),),
            v.journal,
        ),
        _Layer(
            "norad",
            "norad",
            "satellite-track",
            "celestrak",
            n.enabled,
            (
                ("satellites", n.satellite, "satellite_sha256", OUTPUT_LIMIT),
                ("tle", n.satellite + ".tle", "tle_sha256", OUTPUT_LIMIT),
            ),
            n.journal,
        ),
        _Layer(
            "eclipse",
            "eclipse",
            "marker-arcs",
            "configured-eclipse-provider",
            e.enabled,
            (marker(e), arc(e)),
            e.journal,
        ),
        _Layer(
            "aurora",
            "aurora",
            "aurora-overlay",
            "noaa-swpc-ovation",
            a.enabled,
            (("aurora-overlay", OVERLAY, "overlay_sha256", AUX_LIMIT),),
            None,
        ),
    )


def _asset(fs, role, path, digest, limit, *, fixed=False, observe=False):
    item = {"role": role, "path": None, "sha256": None, "bytes": None, "verification": "unreadable"}
    try:
        target = fs.resolve(path, write=True, follow_symlinks=not fixed)
        item["path"] = (fs.root / path).relative_to(fs.root).as_posix()
        raw = fs.read(target, limit, follow_symlinks=False)
        if fs.resolve(path, write=True, follow_symlinks=not fixed) != target:
            return item, None
    except (StorageError, ValueError, OSError):
        return item, None
    if raw is None:
        item["verification"] = "missing"
        return item, None
    actual = hashlib.sha256(raw).hexdigest()
    item.update(
        sha256=actual,
        bytes=len(raw),
        verification=(
            "observed"
            if observe
            else "unverified"
            if digest is None
            else "verified"
            if digest == actual
            else "mismatch"
        ),
    )
    return item, raw


def _pending(fs, journal):
    if journal is None:
        return False
    try:
        return fs.file_stat(journal) is not None
    except StorageError:
        return True  # Cannot establish a clean publication boundary.


def _valid_time(value):
    return value if type(value) in (float, int) and 0 <= value <= MAX_TIMESTAMP else None


def _make_row(fs, settings, layer, record, now):
    product = layer.product
    is_cluster = layer.id == "quake-clusters"
    facts = observation(record)
    availability = "unverified" if layer.enabled else "disabled"
    row = {
        "id": layer.id,
        "body": "earth",
        "kind": layer.kind,
        "enabled": layer.enabled,
        "availability": availability,
        "freshness": "unknown",
        "assets": [],
        "count": None,
        "retained": False,
        "refresh_outcome": (
            facts["last_outcome"]
            if facts["last_outcome"] in {"changed", "unchanged", "failed"}
            else None
        ),
        "provenance": {
            "provider": layer.source,
            "source_at": _valid_time(record.get(_SOURCE_TIME.get(product))),
            "published_at": _valid_time(
                record.get("fetched_at") if product == "aurora" else facts["published_at"]
            ),
            "successful_at": _valid_time(
                record.get("fetched_at") if product == "aurora" else facts["successful_at"]
            ),
            "coverage": facts["coverage"] if product == "volcano" else None,
        },
    }
    if not layer.enabled:
        return row
    if _pending(fs, layer.journal):
        row["availability"] = "updating"
        return row

    assets = []
    matching = True
    for role, path, key, limit in layer.files:
        asset, raw = _asset(
            fs, role, path, record.get(key), limit, fixed=is_cluster or product == "aurora"
        )
        assets.append(asset)
        matching &= asset["verification"] == "verified"
        if is_cluster and matching and raw is not None:
            sprites = sorted(quake._sprite_digests(raw))
            if len(sprites) > 1024:
                asset["verification"] = "unverified"
            else:
                for digest in sprites:
                    sprite, _ = _asset(
                        fs,
                        "sprite",
                        quake._sprite_path(digest),
                        digest,
                        quake.ASSET_LIMIT,
                        fixed=True,
                    )
                    assets.append(sprite)
    if product == "norad" and matching:
        for name in record.get("icons", []):
            icon, _ = _asset(fs, "icon", f"images/{name}", None, AUX_LIMIT, observe=True)
            assets.append(icon)
    row["assets"] = assets

    bad_states = {asset["verification"] for asset in assets} - {"verified", "observed"}
    for condition in ("unreadable", "missing", "mismatch", "unverified"):
        if condition in bad_states:
            row["availability"] = "unverified" if condition == "mismatch" else condition
            return row

    count = record.get("cluster_count") if is_cluster else record.get("count")
    count = count if type(count) is int and 0 <= count <= 1_000_000 else None
    row["count"] = count
    row["availability"] = "valid-empty" if count == 0 else "verified"
    if product == "eclipse":
        row["event"] = health.eclipse_relevance(record, now)
        if record.get("active") is False:
            row["availability"] = "hidden"
    if product == "aurora":
        row["provenance"].update(
            observed_at=record.get("observed_at"),
            forecast_at=record.get("forecast_at"),
            expires_at=record.get("expires_at"),
        )
    if product == "norad":
        freshness = health.saved_norad_freshness(fs, settings, record, {"verified": True}, now)
    else:
        freshness = health._freshness(product, record, settings, now)
    if product == "quake":
        try:
            if record.get("source_key") != quake._source_key(fs, settings.quake):
                freshness = "unknown"
        except StorageError:
            freshness = "unknown"
    if is_cluster and (record.get("cluster_pending") or record.get("cluster_warning")):
        # The ordinary feed can be current while this optional output was not
        # replaced. Its own generation time is not stored, so don't borrow now.
        freshness = "unknown"
        row["layer_refresh"] = "degraded"
    row["freshness"] = freshness
    row["retained"] = (
        freshness == "stale"
        or row["refresh_outcome"] == "failed"
        or row.get("layer_refresh") == "degraded"
    )
    if _pending(fs, layer.journal):
        _invalidate(row)
    return row


def _invalidate(row):
    row.update(availability="updating", freshness="unknown", assets=[], count=None, retained=False)
    row.pop("event", None)


def inspect(root, settings, *, now=None):
    """Return a JSON-safe inventory without running a provider, renderer or publisher."""
    now = time.time() if now is None else now
    if _valid_time(now) is None:
        raise ValueError("Invalid inventory timestamp; expected UTC Unix seconds")
    fs = _CatalogFS(root)
    state = load_state(fs, settings.state)["products"]
    aurora = read_aurora(fs) if settings.aurora.enabled else {}
    layers = _layers(settings)
    rows = [
        _make_row(
            fs,
            settings,
            item,
            aurora if item.product == "aurora" else state.get(item.product, {}),
            now,
        )
        for item in layers
    ]

    # A producer can commit between any two reads. Compare both receipts and
    # refuse to advertise a mixed generation; the inventory is not a lease.
    following_state = load_state(fs, settings.state)["products"]
    following_aurora = read_aurora(fs) if settings.aurora.enabled else {}
    for layer, row in zip(layers, rows, strict=True):
        if row["enabled"] and (
            aurora != following_aurora
            if layer.product == "aurora"
            else state.get(layer.product) != following_state.get(layer.product)
        ):
            _invalidate(row)
    return {"schema": SCHEMA, "version": VERSION, "checked_at": now, "layers": rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", required=True, type=Path, help="Explicit TotalMarker root")
    parser.add_argument("--config", required=True, type=Path, help="TOML or INI within the root")
    parser.add_argument(
        "--at", type=int, metavar="UNIX_SECONDS", help="UTC time for freshness tests"
    )
    args = parser.parse_args(argv)
    try:
        fs = _CatalogFS(args.root)
        report = inspect(fs.root, load(fs, args.config), now=args.at)
        print(json.dumps(report, allow_nan=False, separators=(",", ":")))
    except (TotalMarkerError, ValueError) as error:
        print(f"Layer inventory: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
