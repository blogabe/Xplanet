"""Captured official JTWC invest-to-warning transition, tested without live feeds."""
from contextlib import redirect_stdout
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
from unittest.mock import patch

from totalmarker.cli import main as cli_main
from totalmarker.errors import FeedError
from totalmarker.features.storm import run
from totalmarker.http import Response
from totalmarker.storm_advisory import parse_advisory
from totalmarker.storm_sources import collect_snapshot, parse_jtwc_rss
from .support import Sandbox
from .support_storm import formation_fetcher


CAPTURE = Path(__file__).parent / "fixtures/storm/live-20261020-promotion"
EARLIER = Path(__file__).parent / "fixtures/storm/live-20261020"
NOW = datetime(2026, 10, 20, 16, 5, tzinfo=timezone.utc).timestamp()
EARLIER_AT = datetime(2026, 10, 20, 6, 5, tzinfo=timezone.utc).timestamp()


class CapturedFetcher:
    def __init__(self, *, advisory=None, abpw=None):
        records = json.loads((CAPTURE / "manifest.json").read_text())["records"]
        self.responses = {record["url"]: record for record in records}
        self.advisory = advisory
        self.abpw = abpw
        self.calls = []

    def fetch(self, url, **_kwargs):
        self.calls.append(url)
        record = self.responses[url]
        body = (CAPTURE / record["path"]).read_bytes()
        if record["path"] == "jtwc-abio-advisory.txt" and self.advisory is not None:
            body = self.advisory
        if record["path"] == "jtwc-abpw-advisory.txt" and self.abpw is not None:
            body = self.abpw
        headers = {key.lower(): value for key, value in record["headers"].items()}
        return Response(record["status"], headers, body)


def contradictory_invest_bodies():
    """Synthetic conflict: the captured promotion also lists 93S as active."""
    raw = (CAPTURE / "jtwc-abio-advisory.txt").read_bytes()
    empty = b"(2) NO OTHER SUSPECT AREAS."
    assert raw.count(empty) == 1
    promoted_first = raw.replace(
        empty,
        b"(2) THE AREA OF CONVECTION (INVEST 93S) IS NOW LOCATED NEAR 3.2S 57.1E.")
    start = raw.index(b"(1) THE AREA OF CONVECTION (INVEST 93S)")
    end = raw.index(empty, start)
    promotion = raw[start:end].strip().replace(b"(1)", b"(2)", 1)
    active_first = (raw[:start]
                    + b"(1) THE AREA OF CONVECTION (INVEST 93S) "
                      b"IS NOW LOCATED NEAR 3.2S 57.1E.\r\n      "
                    + promotion + raw[end + len(empty):])
    return promoted_first, active_first


class StormPromotionTests(Sandbox):
    def test_explicit_promotion_retires_predecessor_not_warning(self):
        snapshot = collect_snapshot(CapturedFetcher(), now=NOW)
        self.assertEqual({s.id for s in snapshot.storms}, {"WP292026","SH022027"})
        self.assertEqual(snapshot.gaps, ())
        self.assertTrue(all(s.forecast for s in snapshot.storms))

    def test_promotion_conflict_omits_invest_and_flags_gap(self):
        for body in contradictory_invest_bodies():
            with self.subTest(sha=hashlib.sha256(body).hexdigest()):
                result = collect_snapshot(CapturedFetcher(advisory=body), now=NOW)
                self.assertEqual({s.id for s in result.storms}, {"WP292026","SH022027"})
                self.assertTrue(result.gaps)
