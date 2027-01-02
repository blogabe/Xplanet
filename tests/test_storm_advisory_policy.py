"""Guard the new time, structure and partial-invest rules on real bulletin bytes."""
from datetime import datetime, timezone
from pathlib import Path
import json
import unittest

from totalmarker.errors import FeedError
from totalmarker.storm_advisory import parse_advisory
from .support_storm import FIXTURES

BASELINE = json.loads((FIXTURES / "lane-baseline.json").read_text())["bulletins"]


def record_for(folder, name):
    key = folder + "/" + name
    r = next(r for r in BASELINE if r["file"] == key)
    return r, (FIXTURES / key).read_bytes()


def read(folder, name, *, mutation=None, now=None):
    record, raw = record_for(folder, name)
    return parse_advisory(mutation(raw) if mutation else raw, record["kind"],
                          now=record["issued_at"]+1 if now is None else now)


class AdvisoryPolicyTests(unittest.TestCase):
    def test_every_declared_expiry_is_inclusive_and_never_renewed(self):
        for r in BASELINE:
            raw = (FIXTURES / r["file"]).read_bytes()
            with self.subTest(file=r["file"]):
                a = parse_advisory(raw, r["kind"], now=r["valid_until_at"])
                self.assertEqual(a.valid_until_at, r["valid_until_at"])
                with self.assertRaisesRegex(FeedError, "stale"):
                    parse_advisory(raw, r["kind"], now=r["valid_until_at"]+1)
                with self.assertRaises(FeedError):
                    parse_advisory(raw, r["kind"], now=r["issued_at"]-1)

    def test_fallback_24_hours_including_year_rollover(self):
        record, raw = record_for("live-20270101-initial-position","abpwweb.txt")
        raw = raw.replace(b"020600ZJAN2027//", b"unreadable end//")
        first = parse_advisory(raw, "abpw", now=record["issued_at"]+1)
        self.assertEqual(first.valid_until_at, record["issued_at"]+86400)
        with self.assertRaisesRegex(FeedError, "stale"):
            parse_advisory(raw, "abpw", now=record["issued_at"]+86401)
        # Synthetic Dec 31 header and Jan 1 reference.
        rollover = raw.replace(b"010600",b"310600")
        jan1 = datetime(2027,1,1,0,tzinfo=timezone.utc).timestamp()
        a = parse_advisory(rollover, "abpw", now=jan1)
        self.assertEqual(a.issued_at, datetime(2026,12,31,6,tzinfo=timezone.utc).timestamp())
        self.assertEqual(a.valid_until_at,a.issued_at+86400)

    def test_ambiguous_or_invalid_declared_expiry_and_bad_header_fail_whole_lane(self):
        r, raw = record_for("live-20270101-initial-position","abpwweb.txt")
        for changed in (
            raw.split(b"\n",1)[1],
            b"error page\n"+raw,
            raw.split(b"\n",1)[0]+b"\n"+raw,
            raw.replace(b"ABPW10",b"ABIO10",1),
            raw.replace(b"020600ZJAN2027//",b"320600ZJAN2027//"),
            raw.replace(b"RMKS/",b"EXTRA/-020600ZJAN2027//\r\nRMKS/",1),
            raw.replace(b"020600ZJAN2027//",b"020600ZDEC2026//"),
            raw.replace(b"020600ZJAN2027//",b"040600ZJAN2027//"),
            b"", b"<html>error</html>",
        ):
            with self.subTest(body=changed[:80]), self.assertRaises(FeedError):
                parse_advisory(changed,"abpw",now=r["issued_at"]+1)

    def test_wrapped_basin_heading_keeps_structure(self):
        r,raw=record_for("live-20261125-wrapped-basin","abioweb.txt")
        a=parse_advisory(raw,"abio",now=r["issued_at"]+1)
        self.assertEqual({s.id for s in a.invests},{"SH972027","SH982027"})
        for change in (b"COAST OF \r\nAFRICA:", b"COAST OF \r\nTHE \r\nAFRICA):"):
            with self.subTest(change=change), self.assertRaisesRegex(FeedError,"both expected basin areas"):
                parse_advisory(raw.replace(b"COAST OF \r\nAFRICA):",change,1),"abio",now=r["issued_at"]+1)
        with self.assertRaises(FeedError):
            parse_advisory(raw.replace(b"2. SOUTH INDIAN OCEAN AREA",b"2. UNKNOWN OCEAN AREA"),"abio",now=r["issued_at"]+1)

    def test_structural_damage_cannot_be_a_partial_or_empty_success(self):
        r,raw=record_for("live-20270102-misfiled-invest","abpw-0900.txt")
        for changed in (
            raw.replace(b"2. SOUTH PACIFIC AREA",b"2. UNKNOWN OCEAN AREA"),
            raw.replace(b"B. TROPICAL DISTURBANCE SUMMARY:",b"X. TROPICAL DISTURBANCE SUMMARY:",1),
            raw.replace(b"(1) THE AREA OF CONVECTION",b"(4) THE AREA OF CONVECTION",1),
            raw.replace(b"(1) THE AREA OF CONVECTION",b"UNNUMBERED THE AREA OF CONVECTION",1),
            raw.replace(b"(1) THE AREA OF CONVECTION",b"Unknown paragraph\r\n      (1) THE AREA OF CONVECTION",1),
        ):
            with self.subTest(body=changed[-250:]),self.assertRaises(FeedError):
                parse_advisory(changed,"abpw",now=r["issued_at"]+1)

    def test_one_bad_invest_leaves_other_and_reports_bounded_prose(self):
        r,raw=record_for("live-20270102-misfiled-invest","abpw-0900.txt")
        start=raw.index(b"(INVEST 97S)")
        stop=raw.index(b"NO OTHER SUSPECT AREAS",start)
        bad=raw[:start]+raw[start:stop].replace(b"HAS PERSISTED NEAR",b"UNKNOWN POSITION",1)+raw[stop:]
        a=parse_advisory(bad,"abpw",now=r["issued_at"]+1)
        self.assertEqual([s.id for s in a.invests],["SH992027"])
        self.assertTrue(a.gaps)
        self.assertEqual(a.gaps[0][0],"97S")
        self.assertLessEqual(len(a.gaps[0][2]),2000)

    def test_prose_punctuation_is_irrelevant_to_required_fields(self):
        r,raw=record_for("live-20261220-en-dash","abpwweb.txt")
        original=parse_advisory(raw,"abpw",now=r["issued_at"]+1)
        self.assertEqual([s.id for s in original.invests],["SH072027","SH942027"])
        for value in ("24—48 HOURS".encode(),b"24\xff48 HOURS",b"24-48 HOURS"):
            self.assertEqual(parse_advisory(raw.replace("24–48 HOURS".encode(),value),"abpw",now=r["issued_at"]+1),original)
        changed=parse_advisory(raw.replace(b"INVEST 94P",b"INVEST 94W"),"abpw",now=r["issued_at"]+1)
        self.assertEqual([s.id for s in changed.invests],["SH072027"])
        self.assertTrue(changed.gaps)

    def test_initial_position_wrap_and_ambiguous_current_fields(self):
        r,raw=record_for("live-20270101-initial-position","abpwweb.txt")
        original=parse_advisory(raw,"abpw",now=r["issued_at"]+1)
        self.assertEqual(parse_advisory(raw.replace(b") LOCATED NEAR 8.9S",b")\r\nLOCATED NEAR 8.9S"),"abpw",now=r["issued_at"]+1),original)
        position=b"THE AREA OF CONVECTION (INVEST 99P) LOCATED NEAR 8.9S 155.4E"
        for substitute in (position.replace(b") LOCATED NEAR",b") PREVIOUSLY LOCATED NEAR"),
                           b"INVEST 99P LOCATED NEAR 8.9S 155.4E", b"MODELS TRACK "+position,
                           position+b". IS NOW LOCATED NEAR 9.1S 155.5E",
                           position.replace(b"8.9S",b"91.0S"),
                           position.replace(b"155.4E",b"181.0E"),
                           position.replace(b"99P",b"99W")):
            with self.subTest(substitute=substitute):
                a=parse_advisory(raw.replace(position,substitute),"abpw",now=r["issued_at"]+1)
                self.assertEqual(a.invests,())
                self.assertTrue(a.gaps)

    def test_same_narrative_identity_allowed_distinct_or_duplicate_paragraph_flagged(self):
        r,raw=record_for("live-20261105-slash-reissue","jtwc-abio-advisory.txt")
        end=raw.rindex(b"      (2) NO OTHER SUSPECT AREAS.")
        altered=raw[:end]+b"MODELS CONTINUE TO TRACK INVEST 94S. INVEST 94S REMAINS ACTIVE.\r\n"+raw[end:]
        a=parse_advisory(altered,"abio",now=r["issued_at"]+1)
        self.assertEqual(a,parse_advisory(raw,"abio",now=r["issued_at"]+1))
        bad=altered.replace(b"MODELS CONTINUE TO TRACK INVEST 94S",b"MODELS CONTINUE TO TRACK INVEST 93S")
        a=parse_advisory(bad,"abio",now=r["issued_at"]+1)
        self.assertEqual(a.invests,())
        self.assertTrue(a.gaps)

    def test_explicit_stand_down_retires_invest_ambiguous_stays_degraded(self):
        r,raw=record_for("live-20261224-dissipated","abpwweb.txt")
        a=parse_advisory(raw,"abpw",now=r["issued_at"]+1)
        self.assertEqual(a.invests,())
        self.assertIn("SH952027",a.identities)
        self.assertEqual(a.gaps,())
        self.assertEqual(a,parse_advisory(raw.replace(b"IS NOT SUSPECT",b"IS NO LONGER SUSPECT"),"abpw",now=r["issued_at"]+1))
        for old,new in ((b"IS NOT SUSPECT",b"IS SUSPECT"),(b"HAS DISSIPATED",b"HAS WEAKENED"),
                        (b"13.2S 138.7E",b"93.2S 138.7E"),(b"INVEST 95P",b"INVEST 95W")):
            bad=parse_advisory(raw.replace(old,new),"abpw",now=r["issued_at"]+1)
            self.assertEqual(bad.invests,())
            self.assertTrue(bad.gaps)
