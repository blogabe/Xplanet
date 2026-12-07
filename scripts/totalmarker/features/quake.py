"""USGS earthquake markers with last-good retention and data-change labels."""
import copy
from dataclasses import asdict, dataclass
import hashlib
import json
import re
import time

from ..config import QUAKE_CLUSTER_IMAGES, QUAKE_CLUSTER_MARKER
from ..diagnostics import Attempt, append_event, finish
from ..errors import DownloadError, FeedError, StorageError
from ..http import Fetcher, conditional_validators, store_validators
from ..labels import read_labels, quake_timestamp, refresh_all
from ..quake_cluster_art import ASSET_LIMIT, MARKER_HEADER, cluster_layer
from ..quake_clusters import MEMBER_MAGNITUDE, find_clusters
from ..quake_geojson import (feed_freshness, feed_max_age, parse_geojson, render_body,
                            render_marker, validate_generation)
from ..state import load_state, MarkerPublisher, recover_pending
from .clouds import modified_time


@dataclass(frozen=True)
class Result:
    outcome: str
    message: str
    installed_at: float | None
    successful_at: float | None
    feed_generated_at: float | None
    latest_origin_at: float | None
    latest_revision_at: float | None
    count: int | None
    cluster_count: int | None = None
    cluster_warning: str | None = None


def _source_key(fs, options):
    style = asdict(options)
    for name in ["journal", "interval", "timeout", "max_bytes", "warning"]:
        style.pop(name)
    if not options.clusters_enabled:
        for name in ("clusters_enabled", "clusters_size_px", "clusters_color"):
            style.pop(name)  # Keep existing conditional cache keys.
    style["marker"] = str(fs.resolve(options.marker, write=True).relative_to(fs.root))
    # Revalidate engine-safe literal labels, line bounds and RGB color keys.
    style["parser_version"] = 2
    return hashlib.sha256(json.dumps(style, sort_keys=True).encode()).hexdigest()


def _sprite_digests(marker):
    return {digest.decode() for digest in re.findall(
        rb" image=totalmarker-quake-clusters/([0-9a-f]{64})\.png ", marker)}


def _sprite_path(digest):
    return f"{QUAKE_CLUSTER_IMAGES}/{digest}.png"


def _cluster_assets_valid(fs, marker):
    for digest in _sprite_digests(marker):
        art = fs.read(_sprite_path(digest), ASSET_LIMIT, follow_symlinks=False)
        if art is None or hashlib.sha256(art).hexdigest() != digest:
            return False
    return True


def _read_cluster_marker(fs):
    marker = fs.read(QUAKE_CLUSTER_MARKER, 1024 * 1024, follow_symlinks=False)
    if marker is not None and not marker.startswith(MARKER_HEADER):
        raise StorageError("Refusing to replace an unmanaged quake cluster marker file")
    return marker


def _matches_cluster(marker, record):
    return (marker is not None
            and hashlib.sha256(marker).hexdigest() == record.get("cluster_marker_sha256"))


def _publish_cluster(fs, record, old_marker, marker, assets, count):
    # Install immutable sprites before swapping the marker. Do not overwrite
    # an unexpected file even if its name looks like a managed digest.
    missing = {}
    for path, art in assets.items():
        if len(art) > ASSET_LIMIT:
            raise FeedError("Earthquake cluster image exceeds the size limit")
        current = fs.read(path, ASSET_LIMIT, follow_symlinks=False)
        if current is None:
            missing[path] = art
        elif current != art:
            raise StorageError("Refusing to replace an unexpected quake cluster image")
    changed = marker != old_marker
    previous = _sprite_digests(old_marker) if _matches_cluster(old_marker, record) else set()
    active = _sprite_digests(marker) if marker is not None else set()
    created = []
    try:
        for path, art in missing.items():
            fs.write(path, art, follow_symlinks=False)
            created.append(hashlib.sha256(art).hexdigest())
        if changed:
            fs.write(QUAKE_CLUSTER_MARKER, marker, follow_symlinks=False)
    except StorageError:
        # Only roll back newly created files if the original marker is still
        # in place. A successful rename followed by a failed fsync must never
        # leave the new marker pointing to deleted sprites.
        try:
            if _read_cluster_marker(fs) == old_marker:
                old_references = _sprite_digests(old_marker) if old_marker is not None else set()
                for digest in set(created) - old_references:
                    _remove_owned_sprite(fs, digest)
        except StorageError:
            pass  # The original publication error takes priority.
        raise
    # Only retire assets from confirmed managed layers, never scan the image
    # directory. Keep the just-replaced generation for a renderer already
    # reading the old marker file; a successful later refresh can prune it.
    warning = _retire_cluster_assets(fs, record, previous, active)
    if count is None:
        record.pop("cluster_marker_sha256", None)
        record.pop("cluster_count", None)
    else:
        record["cluster_marker_sha256"] = hashlib.sha256(marker).hexdigest()
        record["cluster_count"] = count
    return changed, warning


def _remove_owned_sprite(fs, digest):
    path = _sprite_path(digest)
    art = fs.read(path, ASSET_LIMIT, follow_symlinks=False)
    if art is not None and hashlib.sha256(art).hexdigest() == digest:
        fs.unlink(path, follow_symlinks=False)


def _retire_cluster_assets(fs, record, previous, active):
    pending = set()
    for digest in set(record.get("cluster_retired_assets", ())) - active - previous:
        try:
            _remove_owned_sprite(fs, digest)
        except StorageError:
            pending.add(digest)
    retired = sorted((previous - active) | pending)
    if retired:
        record["cluster_retired_assets"] = retired[:512]
    else:
        record.pop("cluster_retired_assets", None)
    return "Could not prune some retired quake cluster images" if pending else None


def run(fs, settings, *, fetcher=None, now=None):
    options = settings.quake
    with fs.lock(settings.lock):
        now = time.time() if now is None else now
        recover_pending(fs, settings)
        publisher = MarkerPublisher(fs, settings, "quake", now=now)
        state = load_state(fs, settings.state)
        record = state["products"].setdefault("quake", {})
        old_label = read_labels(fs, settings.labels)
        if record.get("installed_at") is None and record.get("legacy_label_at") is None:
            legacy = quake_timestamp(old_label)
            if legacy is not None:
                record["legacy_label_at"] = legacy  # Existing row is unverified.
        record["checked_at"] = now
        attempt = Attempt(fetcher if fetcher is not None else Fetcher())
        existing = fs.read(options.marker, 32 * 1024 * 1024)
        existing_hash = hashlib.sha256(existing).hexdigest() if existing is not None else None
        valid_existing = (existing_hash is not None
                          and existing_hash == record.get("marker_sha256"))
        key = _source_key(fs, options)
        matching = (valid_existing and record.get("source_key") == key
                    and feed_freshness(record.get("feed_generated_at"), now,
                                       options.interval) == "current")
        existing_cluster = None
        cluster_generation = record.get("cluster_feed_generated_at", record.get("feed_generated_at"))
        cluster_warning = None
        if options.clusters_enabled or "cluster_marker_sha256" in record:
            try:
                existing_cluster = _read_cluster_marker(fs)
                if _matches_cluster(existing_cluster, record) and cluster_generation is not None:
                    record.setdefault("cluster_feed_generated_at", cluster_generation)
            except StorageError as error:
                cluster_warning = str(error)
            if options.clusters_enabled:
                matching = (matching and _matches_cluster(existing_cluster, record)
                            and not record.get("cluster_pending")
                            and not record.get("cluster_warning"))
                if matching:
                    try:
                        matching = _cluster_assets_valid(fs, existing_cluster)
                    except StorageError:
                        matching = False  # A fresh response may not need the old sprite.
        elapsed = now - record.get("fetched_at", -1e20)
        cached = matching and 0 <= elapsed < options.interval
        outcome, message, marker = "unchanged", "Cached quake markers retained", None
        cluster_response = None
        not_modified = False
        if not cached:
            before_attempt = copy.deepcopy(record)
            try:
                validators = conditional_validators(record) if matching else {}
                response = attempt.fetch(
                    options.url, validators=validators, credentials=None,
                    timeout=options.timeout, max_bytes=options.max_bytes)
                if response.status == 304:
                    if not matching:
                        raise DownloadError("Not-modified response lacks matching quake markers")
                    message = "Source reported no change"
                    not_modified = True
                elif response.status == 200:
                    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    if content_type not in {"", "application/json", "application/geo+json",
                                            "application/octet-stream"}:
                        raise FeedError("Quake response has an unsupported content type")
                    events, generated_at = parse_geojson(response.body, options.minimum)
                    validate_generation(generated_at, now, options.interval)
                    body = render_body(events, options)
                    cluster_response = response
                    body_hash = hashlib.sha256(body).hexdigest()
                    if not valid_existing or record.get("body_sha256") != body_hash:
                        marker = render_marker(body, now)
                        if len(marker) > 32 * 1024 * 1024:
                            raise FeedError("Quake marker output exceeds the size limit")
                        record["marker_sha256"] = hashlib.sha256(marker).hexdigest()
                        record["body_sha256"] = body_hash
                        record["installed_at"] = now
                        outcome, message = "changed", "Changed valid quake markers published"
                    else:
                        message = "Identical quake markers retained"
                    record["count"] = len(events)
                    record["source_key"] = key
                    record["feed_generated_at"] = generated_at
                    record["latest_origin_at"] = max((e.origin_at for e in events), default=None)
                    record["latest_revision_at"] = max(
                        (e.revised_at for e in events if e.revised_at is not None), default=None)
                else:
                    raise DownloadError("Unexpected quake HTTP response")
                store_validators(record, response)
                if options.clusters_enabled and cluster_response is not None:
                    # A process exit between the two publications must not
                    # let a cached response strand the old cluster layer.
                    record["cluster_pending"] = True
                record["source_modified_at"] = modified_time(record.get("last_modified"))
                record["fetched_at"] = now
            except (DownloadError, FeedError) as error:
                outcome, message, marker = "failed", str(error), None
                record.clear()
                record.update(before_attempt)
        # A verified last good layer may survive a short outage, but not
        # indefinitely. Never clear a file that the state cannot prove we own.
        retire_after = max(feed_max_age(options.interval), 2 * options.warning)
        generated = record.get("feed_generated_at")
        expired = outcome == "failed" and generated is not None and now - generated > retire_after
        if expired and valid_existing and record.get("count", 0):
            marker = render_marker(b"", now)
            record.update(marker_sha256=hashlib.sha256(marker).hexdigest(),
                          body_sha256=hashlib.sha256(b"").hexdigest(), count=0)
            message += "; expired quake markers withdrawn"
        if outcome != "failed" and (marker is not None or valid_existing):
            record["successful_at"] = now
        finish(record, now, outcome, message, attempt)
        label = (refresh_all(old_label, state, settings, now, fs=fs,
                             append_product="quake" if marker is not None or valid_existing else None)
                 if settings.labels_enabled else None)
        if label == old_label:
            label = None
        publisher.publish(state, label, marker=marker)
        # Refresh the optional layer only after the feed, HTTP validators,
        # and ordinary marker publication have all succeeded. Disabling the
        # optional layer does not depend on a healthy feed.
        cluster_before = copy.deepcopy(record)
        cluster_replaced = False
        if cluster_warning is None:
            try:
                if options.clusters_enabled and outcome != "failed" and cluster_response is not None:
                    candidates, generated_at = parse_geojson(
                        cluster_response.body, min(options.minimum, MEMBER_MAGNITUDE))
                    groups = find_clusters(candidates, generated_at)
                    cluster_marker, assets = cluster_layer(groups, options)
                    changed, cluster_warning = _publish_cluster(
                        fs, record, existing_cluster, cluster_marker, assets, len(groups))
                    record.pop("cluster_pending", None)
                    record["cluster_feed_generated_at"] = generated_at
                    cluster_replaced = True
                    if changed and outcome != "changed":
                        outcome, message = "changed", "Changed valid quake clusters published"
                elif not_modified and options.clusters_enabled and "cluster_retired_assets" in record:
                    cluster_warning = _retire_cluster_assets(
                        fs, record, set(), _sprite_digests(existing_cluster))
                elif not options.clusters_enabled and (
                        "cluster_marker_sha256" in record or "cluster_retired_assets" in record):
                    # Never create a file merely to turn a missing layer off.
                    if existing_cluster is None and "cluster_marker_sha256" not in record:
                        existing_cluster = _read_cluster_marker(fs)
                    _, cluster_warning = _publish_cluster(
                        fs, record, existing_cluster,
                        MARKER_HEADER if existing_cluster is not None else None, {}, None)
            except (FeedError, StorageError) as error:
                cluster_warning = str(error)
        if (options.clusters_enabled and cluster_generation is not None
                and now - cluster_generation > retire_after
                and not cluster_replaced
                and record.get("cluster_count", 0) and _matches_cluster(existing_cluster, record)):
            try:
                _, prune_warning = _publish_cluster(
                    fs, record, existing_cluster, MARKER_HEADER, {}, 0)
                cluster_warning = cluster_warning or prune_warning
                message += "; expired quake clusters withdrawn"
            except StorageError as error:
                cluster_warning = str(error)
        if cluster_warning:
            record["cluster_warning"] = cluster_warning
            message += f"; quake clusters: {cluster_warning}"
        elif (cluster_response is not None and outcome != "failed") or not options.clusters_enabled:
            record.pop("cluster_warning", None)
        if not options.clusters_enabled:
            record.pop("cluster_pending", None)
            record.pop("cluster_feed_generated_at", None)
        if record != cluster_before or outcome != record.get("last_outcome"):
            finish(record, now, outcome, message, attempt)
            publisher.publish(state, None)
        cluster_warning = record.get("cluster_warning")
        if settings.log:
            event = {"time": now, "feature": "quake", "outcome": outcome,
                     "message": message, "installed_at": record.get("installed_at"),
                     "successful_at": record.get("successful_at"),
                     "feed_generated_at": record.get("feed_generated_at"),
                     "latest_origin_at": record.get("latest_origin_at"),
                     "latest_revision_at": record.get("latest_revision_at"),
                     "count": record.get("count")}
            if "cluster_count" in record:
                event["cluster_count"] = record["cluster_count"]
            if cluster_warning:
                event["cluster_warning"] = cluster_warning
            if not append_event(fs, settings.log, event):
                message += "; diagnostic log unavailable"
        return Result(outcome, message, record.get("installed_at"),
                      record.get("successful_at"),
                      record.get("feed_generated_at"), record.get("latest_origin_at"),
                      record.get("latest_revision_at"), record.get("count"),
                      record.get("cluster_count"), cluster_warning)
