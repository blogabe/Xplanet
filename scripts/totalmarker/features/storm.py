"""Worldwide active storm markers and tracks with coherent last-good publication."""
import base64
import copy
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import re
import time

from ..diagnostics import Attempt, append_event, finish
from ..errors import DownloadError, FeedError, StorageError
from ..http import Fetcher
from ..labels import read_labels, refresh_all, storm_timestamp
from ..state import load_state, recover_pending, StormPublisher
from ..storm_model import render_arc, render_bodies, render_marker
from ..storm_sources import (collect_provider, cyclone_gaps, PROVIDER_GROUPS,
                             NHC_INDEX, NHC_ATCF, JTWC_RSS)


@dataclass(frozen=True)
class Result:
    outcome: str
    message: str
    installed_at: float | None
    successful_at: float | None
    source_at: float | None
    count: int | None


# Latest rejection only: bounded public response evidence, never headers/auth.
REJECT_CAPTURE = ".state/totalmarker/storm-rejected.json"
CAPTURE_BODY_LIMIT = 64 * 1024
CAPTURE_TOTAL_LIMIT = 256 * 1024
CAPTURE_RESPONSE_LIMIT = 32
MAX_GRACE = 6 * 3600


class _SourceCapture:
    def __init__(self, client):
        self.client, self.responses = client, []
        self.remaining, self.omitted = CAPTURE_TOTAL_LIMIT, 0
        self.other_responses = 0
        # Reserve space for both significant advisories fetched after large
        # tracks. Their rejected text is usually the most useful evidence.
        self.other_remaining = CAPTURE_TOTAL_LIMIT - 2 * CAPTURE_BODY_LIMIT

    def fetch(self, url, **kwargs):
        response = self.client.fetch(url, **kwargs)
        # Only source URLs constructed by the storm adapter may contribute
        # bytes. Store a public source identifier, never arbitrary URLs.
        source = {NHC_INDEX: "nhc/CurrentStorms.json", JTWC_RSS: "jtwc/rss"}.get(url)
        if source is None and url.startswith(NHC_ATCF):
            path = url[len(NHC_ATCF):]
            if re.fullmatch(r"(?:btk/b(?:al|ep|cp)[0-9]{6}\.dat|aid_public/a(?:al|ep|cp)[0-9]{6}\.dat\.gz)", path):
                source = "nhc/" + path
        prefix = "https://www.metoc.navy.mil/jtwc/products/"
        if source is None and url.startswith(prefix):
            path = url[len(prefix):]
            if re.fullmatch(r"(?:(?:abpw|abio)web\.txt|(?:wp|io|sh)[0-9]{4}web\.txt|(?:wp|io|sh)[0-9]{4}\.kmz)", path):
                source = "jtwc/" + path
        advisory = source in ("jtwc/abpwweb.txt", "jtwc/abioweb.txt")
        if (source is None or len(self.responses) >= CAPTURE_RESPONSE_LIMIT or
                (not advisory and self.other_responses >= CAPTURE_RESPONSE_LIMIT - 2)):
            self.omitted += 1
            return response
        body = response.body
        budget = self.remaining if advisory else min(self.remaining, self.other_remaining)
        saved = body[:min(CAPTURE_BODY_LIMIT, budget)]
        self.remaining -= len(saved)
        if not advisory:
            self.other_remaining -= len(saved)
            self.other_responses += 1
        self.responses.append({"source": source, "status": response.status,
                               "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(),
                               "captured_bytes": len(saved), "truncated": len(saved) != len(body),
                               "body_base64": base64.b64encode(saved).decode("ascii")})
        return response

    def save(self, fs, settings, now):
        try:
            target = fs.root / REJECT_CAPTURE
            # Refuse pre-existing aliases, even contained ones. RootFS also
            # rejects escaping paths and symlink races during atomic writes.
            if fs.resolve(REJECT_CAPTURE, write=True) != target:
                return
            paths = [getattr(settings, key) for key in
                     ("image", "labels", "state", "journal", "lock", "log")]
            for options in (settings.quake, settings.storm, settings.volcano,
                            settings.norad, settings.eclipse):
                paths.extend(getattr(options, key) for key in
                             ("marker", "arc", "satellite", "journal") if hasattr(options, key))
            paths.append(settings.norad.satellite + ".tle")
            folded_target = tuple(part.casefold() for part in target.parts)
            for path in paths:
                if not path:
                    continue
                folded = tuple(part.casefold() for part in fs.resolve(path, write=True).parts)
                # Protect configured files and parent/child aliases too.
                n = min(len(folded), len(folded_target))
                if folded[:n] == folded_target[:n]:
                    return
            payload = {"schema": 1, "at": now, "responses": self.responses,
                       "omitted_responses": self.omitted,
                       "body_limit": CAPTURE_BODY_LIMIT, "total_body_limit": CAPTURE_TOTAL_LIMIT}
            encoded = (json.dumps(payload, sort_keys=True) + "\n").encode()
            if len(encoded) <= 384 * 1024:
                fs.write(REJECT_CAPTURE, encoded, follow_symlinks=False)
        except (StorageError, OSError):
            pass  # Evidence capture must never replace the primary source failure.


def _source_key(fs, options):
    style = asdict(options)
    for name in ["journal", "interval", "timeout", "max_bytes", "warning"]:
        style.pop(name)
    for name in ["marker", "arc"]:
        style[name] = str(fs.resolve(getattr(options, name), write=True).relative_to(fs.root))
    # Recheck old combined snapshots before assigning independent lane facts.
    style["parser_version"] = 11
    style["sources"] = "NHC+JTWC-numbered+JTWC-invest-bulletins"
    return hashlib.sha256(json.dumps(style, sort_keys=True).encode()).hexdigest()


def _provider_part(provider, snapshot, style):
    marker, arc = render_bodies(snapshot, style, required_groups=PROVIDER_GROUPS[provider])
    # The renderer gives an empty layer one newline. Concatenated agency
    # parts omit that sentinel unless the entire combined layer is empty.
    marker = b"" if marker == b"\n" else marker
    arc = b"" if arc == b"\n" else arc
    return marker, arc, {"source_at": snapshot.oldest_source_at,
                        "valid_until_at": snapshot.valid_until_at,
                        "count": len(snapshot.storms),
                        "marker_bytes": len(marker), "arc_bytes": len(arc)}, tuple(sorted(s.id for s in snapshot.storms))


def _combine(parts):
    ordered = [parts[provider] for provider in PROVIDER_GROUPS if provider in parts]
    return ((b"".join(part[0] for part in ordered) or b"\n"),
            (b"".join(part[1] for part in ordered) or b"\n"))


def _part_facts(parts):
    facts = [part[2] for part in parts.values()]
    return (min((part["source_at"] for part in facts), default=None),
            min((part["valid_until_at"] for part in facts), default=None),
            sum(part["count"] for part in facts))


def _layout_digest(record):
    # An older launcher ignores the new invest entry and can leave it behind.
    # Bind the split to the exact state/body facts so a downgrade followed
    # by an upgrade cannot mistake old combined rows for a separate lane.
    facts = [record.get(name) for name in ("source_key", "body_sha256", "providers",
                                           "invests", "combined_jtwc", "lane_ids")]
    return hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()


def _published_parts(record, marker, arc):
    """Recover only verified, exactly partitioned marker and arc bodies."""
    providers = record.get("providers")
    if providers is None:
        return {}, False
    lanes = dict(providers)
    split = record.get("lane_layout") == _layout_digest(record)
    if split and "invests" in record:
        lanes["invests"] = record["invests"]
    combined = (record.get("combined_jtwc", False) if split else "jtwc" in lanes)
    marker_header, arc_header = marker.split(b"\n", 3), arc.split(b"\n", 3)
    if (len(marker_header) != 4 or len(arc_header) != 4
            or marker_header[0] != b"# This Storm marker file created by TotalMarker Python"
            or arc_header[0] != b"# This Storm great-arc file created by TotalMarker Python"
            or marker_header[2] != b"#" or arc_header[2] != b"#"):
        return {}, False
    marker, arc = marker_header[3], arc_header[3]
    parts = {}
    for lane in PROVIDER_GROUPS:
        if lane not in lanes:
            continue
        fact = lanes[lane]
        m, a = fact["marker_bytes"], fact["arc_bytes"]
        if len(marker) < m or len(arc) < a:
            return {}, False
        ids = record.get("lane_ids", {}).get(lane) if split else None
        if ids is not None and len(ids) != fact["count"]:
            ids = None  # Do not infer identities from rendered text.
        parts[lane] = marker[:m], arc[:a], fact, tuple(ids) if ids is not None else None
        marker, arc = marker[m:], arc[a:]
    if marker not in (b"", b"\n") or arc not in (b"", b"\n"):
        return {}, False
    return parts, combined


def _refresh_lanes(client, previous, combined, options, now):
    """Retain a failed lane as a bounded whole block, never per-storm state."""
    parts, failures, snapshots, gaps = {}, {}, {}, ()
    grace = min(2 * options.warning, MAX_GRACE)
    for lane in PROVIDER_GROUPS:
        try:
            snapshot = collect_provider(lane, client, now=now,
                                        timeout=options.timeout, max_bytes=options.max_bytes)
            parts[lane] = _provider_part(lane, snapshot, options)
            snapshots[lane] = snapshot
        except (DownloadError, FeedError) as error:
            failures[lane] = str(error)
            old = previous.get(lane)
            if old is not None and now <= old[2]["valid_until_at"] + grace:
                parts[lane] = old
    if "invests" in snapshots:
        gaps = snapshots["invests"].gaps
    if "jtwc" in snapshots and "invests" in snapshots:
        gaps += cyclone_gaps(snapshots["jtwc"], snapshots["invests"])
    # Numbered advisories can temporarily use a sub-90 invest code. The
    # December 20 capture contains INVEST 07P. A warning takes precedence,
    # including against a retained lane. Fresh invest rows can be filtered;
    # an opaque retained block is withdrawn as a whole on an overlap.
    combined = combined and "jtwc" in failures and "jtwc" in parts
    if combined:
        parts.pop("invests", None)
        failures.setdefault("invests", "legacy combined JTWC rows retained while warnings fail")
    elif "jtwc" in parts and "invests" in parts:
        warnings, invests = parts["jtwc"][3], parts["invests"][3]
        if warnings is None or invests is None:
            parts.pop("invests", None)
            failures.setdefault("invests", "retained lane identities unavailable")
        else:
            overlap = set(warnings) & set(invests)
            if overlap:
                if "jtwc" not in snapshots or "invests" not in snapshots:
                    gaps += tuple((identity, "numbered warning takes precedence over invest", "")
                                  for identity in sorted(overlap))
                if "invests" in snapshots:
                    snapshot = replace(snapshots["invests"], storms=tuple(
                        s for s in snapshots["invests"].storms if s.id not in overlap))
                    parts["invests"] = _provider_part("invests", snapshot, options)
                else:
                    # No per-storm persistence: an overlapping stale block
                    # cannot be safely sliced or retained alongside warnings.
                    parts.pop("invests", None)
    if gaps:
        reasons = [failures["invests"]] if "invests" in failures else []
        reasons.extend(f"{label}: {reason}" for label, reason, _ in gaps[:12])
        if len(gaps) > 12:
            reasons.append(f"{len(gaps)-12} more gaps")
        failures["invests"] = "; ".join(reasons)
    return parts, failures, gaps, combined


def _save_parts(record, parts, combined):
    oldest, deadline, count = _part_facts(parts)
    record.update(providers={lane: part[2] for lane, part in parts.items()
                             if lane != "invests"},
                  source_at=oldest, source_valid_until_at=deadline, count=count,
                  combined_jtwc=combined,
                  lane_ids={lane: list(part[3]) for lane, part in parts.items() if part[3] is not None})
    if "invests" in parts:
        record["invests"] = parts["invests"][2]
    else:
        record.pop("invests", None)


def run(fs, settings, *, fetcher=None, now=None):
    options = settings.storm
    with fs.lock(settings.lock):
        now = time.time() if now is None else now
        recover_pending(fs, settings)
        publisher = StormPublisher(fs, settings, now=now)
        state = load_state(fs, settings.state)
        record = state["products"].setdefault("storm", {})
        old_label = read_labels(fs, settings.labels)
        if record.get("installed_at") is None and record.get("legacy_label_at") is None:
            legacy = storm_timestamp(old_label)
            if legacy is not None:
                record["legacy_label_at"] = legacy  # Existing row is unverified.
        record["checked_at"] = now
        attempt = Attempt(fetcher if fetcher is not None else Fetcher())
        existing_marker = fs.read(options.marker, StormPublisher.LIMIT)
        existing_arc = fs.read(options.arc, StormPublisher.LIMIT)
        valid_existing = (existing_marker is not None and existing_arc is not None
                          and hashlib.sha256(existing_marker).hexdigest() == record.get("marker_sha256")
                          and hashlib.sha256(existing_arc).hexdigest() == record.get("arc_sha256"))
        key = _source_key(fs, options)
        matching = valid_existing and record.get("source_key") == key
        elapsed = now - record.get("fetched_at", -1e20)
        deadline = record.get("source_valid_until_at")
        cached = (matching and not record.get("provider_failures")
                  and not record.get("invest_failure") and record.get("lane_layout") == _layout_digest(record)
                  and 0 <= elapsed < options.interval
                  and deadline is not None and now <= deadline)
        outcome, message, marker, arc = "unchanged", "Cached storm tracks retained", None, None
        gaps = ()
        if not cached:
            before_attempt = copy.deepcopy(record)
            capture = _SourceCapture(attempt)
            previous, previous_combined = (_published_parts(record, existing_marker, existing_arc)
                                  if valid_existing else ({}, False))
            parts, failures, gaps, combined = _refresh_lanes(capture, previous, previous_combined,
                                                            options, now)
            try:
                # No unverified or unpartitionable legacy aggregate is used as
                # a lane. Preserve a still-bounded old pair only when *all*
                # lanes failed and there is no safe replacement available.
                grace = min(2 * options.warning, MAX_GRACE)
                keep_legacy = (not parts and valid_existing and not previous
                               and deadline is not None and now <= deadline + grace)
                if not keep_legacy and (parts or valid_existing):
                    marker_body, arc_body = _combine(parts)
                    body_hash = hashlib.sha256(marker_body + b"\0" + arc_body).hexdigest()
                    if not valid_existing or record.get("body_sha256") != body_hash:
                        marker, arc = render_marker(marker_body, now), render_arc(arc_body, now)
                        if max(len(marker), len(arc)) > StormPublisher.LIMIT:
                            raise FeedError("Storm marker or arc output exceeds the size limit")
                        record.update(marker_sha256=hashlib.sha256(marker).hexdigest(),
                                      arc_sha256=hashlib.sha256(arc).hexdigest(),
                                      body_sha256=body_hash, installed_at=now)
                        outcome, message = "changed", "Changed valid worldwide storm tracks published"
                    else:
                        message = "Identical storm markers and tracks retained"
                    _save_parts(record, parts, combined)
                    record["source_key"] = key
                    record["lane_layout"] = _layout_digest(record)
                if failures:
                    record["provider_failures"] = sorted(lane for lane in failures if lane != "invests")
                    record["invest_failure"] = "invests" in failures
                    outcome = "failed"
                    message = "; ".join(lane.upper() + ": " + error for lane, error in failures.items())
                    if marker is not None:
                        message += "; incomplete storm coverage published"
                    capture.save(fs, settings, now)
                else:
                    record.pop("provider_failures", None)
                    record.pop("invest_failure", None)
                    record["fetched_at"] = now
            except FeedError as error:
                outcome, message, marker, arc = "failed", str(error), None, None
                record.clear()
                record.update(before_attempt)
                record["provider_failures"] = ["jtwc", "nhc"]
                record["invest_failure"] = True
                capture.save(fs, settings, now)
                # Preserve a coherent pair. If output cannot be represented,
                # still withdraw expired verified rows rather than extend them.
                remaining = {lane: part for lane, part in previous.items()
                             if now <= part[2]["valid_until_at"] + min(2 * options.warning, MAX_GRACE)}
                if valid_existing and ((previous and remaining.keys() != previous.keys())
                                       or (not previous and deadline is not None and now > deadline + grace)):
                    mb, ab = _combine(remaining)
                    marker, arc = render_marker(mb, now), render_arc(ab, now)
                    record.update(marker_sha256=hashlib.sha256(marker).hexdigest(),
                                  arc_sha256=hashlib.sha256(arc).hexdigest(),
                                  body_sha256=hashlib.sha256(mb+b"\0"+ab).hexdigest(),
                                  installed_at=now)
                    _save_parts(record, remaining, previous_combined and "jtwc" in remaining)
                    record["lane_layout"] = _layout_digest(record)
                    message += "; expired storm tracks withdrawn"
        if outcome != "failed" and (marker is not None or valid_existing):
            record["successful_at"] = now
        elif "successful_at" not in record:
            # A partial publication must not turn its installation time into
            # the timestamp of a complete source observation.
            record["successful_at"] = before_attempt.get("installed_at") if valid_existing else None
        finish(record, now, outcome, message, attempt)
        label = (refresh_all(old_label, state, settings, now, fs=fs,
                             append_product="storm")
                 if settings.labels_enabled else None)
        if label == old_label:
            label = None
        publisher.publish(state, label, marker=marker, arc=arc)
        if settings.log:
            event = {"time": now, "feature": "storm", "outcome": outcome,
                     "message": message, "installed_at": record.get("installed_at"),
                     "successful_at": record.get("successful_at"),
                     "source_at": record.get("source_at"), "count": record.get("count")}
            if gaps:
                # Keep the log event bounded; the latest full public response
                # capture separately retains source evidence.
                event["invest_gaps"] = gaps[:16]
                event["omitted_gaps"] = max(0, len(gaps)-16)
            if not append_event(fs, settings.log, event):
                message += "; diagnostic log unavailable"
        return Result(outcome, message, record.get("installed_at"),
                      record.get("successful_at"),
                      record.get("source_at"), record.get("count"))
