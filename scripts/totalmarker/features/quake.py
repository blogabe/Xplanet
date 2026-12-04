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
from ..quake_geojson import parse_geojson, render_body, render_marker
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


def _cluster_assets_valid(fs, marker):
    for digest in set(re.findall(rb" image=totalmarker-quake-clusters/([0-9a-f]{64})\.png ", marker)):
        path = f"{QUAKE_CLUSTER_IMAGES}/{digest.decode()}.png"
        art = fs.read(path, ASSET_LIMIT, follow_symlinks=False)
        if art is None or hashlib.sha256(art).hexdigest().encode() != digest:
            return False
    return True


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
        matching = valid_existing and record.get("source_key") == key
        existing_cluster = None
        if options.clusters_enabled or "cluster_marker_sha256" in record:
            existing_cluster = fs.read(QUAKE_CLUSTER_MARKER, 1024 * 1024, follow_symlinks=False)
            if existing_cluster is not None and not existing_cluster.startswith(MARKER_HEADER):
                raise StorageError("Refusing to replace an unmanaged quake cluster marker file")
        if options.clusters_enabled:
            matching = (matching and existing_cluster is not None
                        and hashlib.sha256(existing_cluster).hexdigest() == record.get("cluster_marker_sha256")
                        and _cluster_assets_valid(fs, existing_cluster))
        elif "cluster_marker_sha256" in record:
            if existing_cluster is not None and existing_cluster != MARKER_HEADER:
                fs.write(QUAKE_CLUSTER_MARKER, MARKER_HEADER, follow_symlinks=False)
            record.pop("cluster_marker_sha256")
            record.pop("cluster_count", None)
        elapsed = now - record.get("fetched_at", -1e20)
        cached = matching and 0 <= elapsed < options.interval
        outcome, message, marker = "unchanged", "Cached quake markers retained", None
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
                elif response.status == 200:
                    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    if content_type not in {"", "application/json", "application/geo+json",
                                            "application/octet-stream"}:
                        raise FeedError("Quake response has an unsupported content type")
                    groups = []
                    if options.clusters_enabled:
                        candidates, generated_at = parse_geojson(
                            response.body, min(options.minimum, MEMBER_MAGNITUDE))
                        events = [event for event in candidates if event.magnitude >= options.minimum]
                        groups = find_clusters(candidates, generated_at)
                    else:
                        events, generated_at = parse_geojson(response.body, options.minimum)
                    body = render_body(events, options)
                    cluster_marker, cluster_assets = (cluster_layer(groups, options)
                                                      if options.clusters_enabled else (None, {}))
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
                    # The independent layer swaps atomically once all its immutable
                    # sprites are present. Neither a failed feed nor a partial sprite
                    # write can replace the old cluster marker.
                    if cluster_marker is not None:
                        for path, art in cluster_assets.items():
                            if len(art) > ASSET_LIMIT:
                                raise FeedError("Earthquake cluster image exceeds the size limit")
                            if fs.read(path, ASSET_LIMIT, follow_symlinks=False) != art:
                                fs.write(path, art, follow_symlinks=False)
                        if existing_cluster != cluster_marker:
                            fs.write(QUAKE_CLUSTER_MARKER, cluster_marker, follow_symlinks=False)
                            if marker is None:
                                outcome, message = "changed", "Changed valid quake clusters published"
                        record["cluster_marker_sha256"] = hashlib.sha256(cluster_marker).hexdigest()
                    record["count"] = len(events)
                    if options.clusters_enabled:
                        record["cluster_count"] = len(groups)
                    else:
                        record.pop("cluster_count", None)
                    record["source_key"] = key
                    record["feed_generated_at"] = generated_at
                    record["latest_origin_at"] = max((e.origin_at for e in events), default=None)
                    record["latest_revision_at"] = max(
                        (e.revised_at for e in events if e.revised_at is not None), default=None)
                else:
                    raise DownloadError("Unexpected quake HTTP response")
                store_validators(record, response)
                record["source_modified_at"] = modified_time(record.get("last_modified"))
                record["fetched_at"] = now
            except (DownloadError, FeedError) as error:
                outcome, message, marker = "failed", str(error), None
                record.clear()
                record.update(before_attempt)
        if outcome != "failed" and (marker is not None or valid_existing):
            record["successful_at"] = now
        finish(record, now, outcome, message, attempt)
        label = (refresh_all(old_label, state, settings, now, fs=fs,
                             append_product="quake" if marker is not None or valid_existing else None)
                 if settings.labels_enabled else None)
        if label == old_label:
            label = None
        publisher.publish(state, label, marker=marker)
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
            if not append_event(fs, settings.log, event):
                message += "; diagnostic log unavailable"
        return Result(outcome, message, record.get("installed_at"),
                      record.get("successful_at"),
                      record.get("feed_generated_at"), record.get("latest_origin_at"),
                      record.get("latest_revision_at"), record.get("count"),
                      record.get("cluster_count"))
