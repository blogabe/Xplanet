"""JTWC significant-weather advisories: active current invests only.

An invest's bulletin issue is used as its position time proxy. Previous
coordinates in prose are never promoted to a timed history or forecast arc.
Only a complete explicit dissipated stand-down can remove a listed invest.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
import re

from .errors import FeedError
from .storm_model import Storm, TrackPoint
from .storm_time import storm_season

MONTH = {name: number for number, name in enumerate(
    ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), 1)}
DAY_TIME = r"([0-9]{2})([0-9]{2})([0-9]{2})Z"
MONTH_YEAR = r"([A-Z]{3})(20[0-9]{2})"
# The start may omit its calendar date or explicitly include month and year.
INTERVAL_START = rf"{DAY_TIME}(?:{MONTH_YEAR})?-"
INTERVAL_END = rf"{DAY_TIME}{MONTH_YEAR}//[ \t]*\r?$"
ISSUE_STATUS = r"REISSUED[ \t]+CORRECTED|REISSUED|ISSUED|CORRECTED"
ISSUE = re.compile(rf"(?m)\b({ISSUE_STATUS})/{INTERVAL_START}{INTERVAL_END}")
# The December 1 ABPW reissue omitted minutes at both endpoints. Accept
# this narrower format only in its subject and with an exact WMO start match.
HOUR_REISSUE = re.compile(
    rf"(?m)\b(REISSUED)/([0-9]{{2}})([0-9]{{2}})Z-"
    rf"([0-9]{{2}})([0-9]{{2}})Z{MONTH_YEAR}//[ \t]*\r?$")
INDIAN_REGION = r"INDIAN(?:[ \t]+|[ \t]*\r?\n[ \t]*)OCEAN"
SUBJECT_ISSUE = re.compile(
    r"(?m)^SUBJ/SIGNIFICANT TROPICAL WEATHER ADVISORY FOR THE "
    rf"({INDIAN_REGION}|WESTERN AND SOUTH\s+PACIFIC OCEANS)/{INTERVAL_START}"
    rf"[ \t]*(?:\r?\n[ \t]*)?{INTERVAL_END}")
ISSUE_CUE = re.compile(rf"\b(?:{ISSUE_STATUS})"
                       r"(?=/|[ \t]+(?:[0-9]{4}|[0-9]{6})Z(?:[A-Z]{3}20[0-9]{2})?-)")
SUBJECT_CUE = re.compile(r"(?m)^SUBJ/")
REISSUE_SUBJECT = re.compile(
    r"(?m)^SUBJ/SIGNIFICANT TROPICAL WEATHER ADVISORY FOR THE "
    rf"({INDIAN_REGION}|WESTERN AND SOUTH\s+PACIFIC OCEANS)(?:/|\s+)"
    rf"({ISSUE_STATUS})/")
# Basin names and numbering are fixed; the parenthesized geography may wrap once.
AREA = re.compile(
    r"(?m)^([12])\.\s+(NORTH INDIAN OCEAN AREA|SOUTH INDIAN OCEAN AREA|"
    r"WESTERN NORTH PACIFIC AREA|SOUTH PACIFIC AREA)\b"
    r"(?:[ \t]+\([^()\r\n:]{1,100}\r?\n[^()\r\n:]{1,100}\):[ \t]*\r?$|[^\n]*:)")
SUMMARY = re.compile(r"(?m)^\s*([ABC])\.\s+(TROPICAL CYCLONE SUMMARY|"
                     r"TROPICAL DISTURBANCE SUMMARY|SUBTROPICAL SYSTEM SUMMARY):")
BLOCK = re.compile(r"(?m)^\s*\(([0-9]+)\)\s+")
INVEST = re.compile(r"\bINVEST\s+([0-9]{2}[A-Z])\b")
# A bulletin can give a retired predecessor a mismatched basin suffix, but
# only an explicit, same-area promotion can establish the new warning.
FOREIGN_PREDECESSOR = re.compile(r"9[0-9][ABPSW]")
# A newly introduced invest may supply its first fix in the leading subject.
# Do not accept bare LOCATED NEAR, or reuse a previous fix.
CURRENT = re.compile(r"\b(?:IS NOW LOCATED NEAR|HAS PERSISTED NEAR|"
                     r"THE\s+AREA\s+OF\s+CONVECTION\s+\(INVEST\s+[0-9]{2}[A-Z]\)"
                     r"\s+LOCATED\s+NEAR)\s+"
                     r"([0-9]{1,2}(?:\.[0-9]+)?)([NS])\s+"
                     r"([0-9]{1,3}(?:\.[0-9]+)?)([EW])\b")
DISSIPATED = re.compile(
    r"THE AREA OF CONVECTION \(INVEST ([0-9]{2}[A-Z])\) PREVIOUSLY LOCATED NEAR "
    r"([0-9]{1,2}(?:\.[0-9]+)?)([NS]) ([0-9]{1,3}(?:\.[0-9]+)?)([EW]) "
    r"HAS DISSIPATED AND IS (?:NO LONGER |NOT )SUSPECT FOR THE DEVELOPMENT OF A "
    r"SIGNIFICANT TROPICAL CYCLONE IN THE NEXT 24 HOURS\."
)
PROMOTED = re.compile(
    r"THE AREA OF CONVECTION \(INVEST ([0-9]{2}[A-Z])\) PREVIOUSLY LOCATED NEAR "
    r"([0-9]{1,2}(?:\.[0-9]+)?)([NS]) ([0-9]{1,3}(?:\.[0-9]+)?)([EW]) "
    r"IS NOW THE SUBJECT OF A TROPICAL CYCLONE WARNING\. SEE PARA\. "
    r"([12])\.A\.\(([0-9]+)\) FOR FURTHER DETAILS\."
)
WARNED = re.compile(r"\b(?:TYPHOON|CYCLONE|DEPRESSION|STORM)\s+([0-9]{2}[A-Z])\b")
AREAS = {
    "abio": (("NORTH INDIAN OCEAN AREA", "AB", "IO", "jtwc_indian"),
             ("SOUTH INDIAN OCEAN AREA", "S", "SH", "jtwc_south")),
    "abpw": (("WESTERN NORTH PACIFIC AREA", "W", "WP", "jtwc_west"),
             ("SOUTH PACIFIC AREA", "P", "SH", "jtwc_south")),
}


@dataclass(frozen=True)
class DissipatedInvest:
    identity: str
    code: str


@dataclass(frozen=True)
class AdvisoryArea:
    name: str
    group: str
    cyclone_none: bool
    warned_codes: tuple[str, ...]
    invests: tuple[Storm, ...]
    promotions: tuple[tuple[str, str], ...] = ()  # Invest code -> numbered warning code.
    final_codes: tuple[str, ...] = ()
    dissipated: tuple[DissipatedInvest, ...] = ()
    disturbance_none: bool = False


@dataclass(frozen=True)
class Advisory:
    issue_at: float                # Validity start stated in the body.
    valid_until_at: float          # Declared validity end, not based on the header.
    areas: tuple[AdvisoryArea, ...]
    issued_at: float               # WMO issue time, sometimes different from the start.
    reissued: bool

    @property
    def position_at(self):
        # For an early-header reissue, the bulletin cannot observe a future fix.
        return min(self.issue_at, self.issued_at)

    @property
    def invests(self):
        return tuple(invest for area in self.areas for invest in area.invests)


def reissue_matches_rss(issued_at, rss_issue):
    header_time = datetime.fromtimestamp(issued_at, timezone.utc)
    expected = ("reissued", header_time.strftime("%d/%H%MZ"))
    return rss_issue is not None and (rss_issue[0].lower(), rss_issue[1]) == expected


def _issue_interval(text, kind, rss_issue):
    missing_issue = f"Storm JTWC {kind.upper()} advisory lacks a dated issue interval"
    explicit = list(ISSUE.finditer(text))
    hourly = list(HOUR_REISSUE.finditer(text))
    subject = list(SUBJECT_ISSUE.finditer(text))
    issue_cues = list(ISSUE_CUE.finditer(text))
    subject_cues = list(SUBJECT_CUE.finditer(text))
    if len(subject_cues) > 1:
        raise FeedError(missing_issue)
    if subject:
        if len(subject) != 1 or issue_cues or len(subject_cues) != 1:
            raise FeedError(missing_issue)
        region, *parts = subject[0].groups()
        reissued = False
        corrected = False
    else:
        if len(issue_cues) != 1 or len(explicit) + len(hourly) != 1:
            raise FeedError(missing_issue)
        if subject_cues:
            heading = REISSUE_SUBJECT.search(text)
            if heading is None or heading.start() != subject_cues[0].start():
                raise FeedError(missing_issue)
            region = heading[1]
        else:
            region = None  # Header-only issue intervals have no subject region.
        if hourly:
            if kind != "abpw" or not subject_cues or hourly[0].start() != heading.start(2):
                raise FeedError(missing_issue)
            status, day, hour, end_day, end_hour, month, year = hourly[0].groups()
            parts = (day, hour, "00", None, None, end_day, end_hour, "00", month, year)
        else:
            status, *parts = explicit[0].groups()
        if subject_cues and heading[2] != status:
            raise FeedError(missing_issue)
        statuses = status.split()
        if len(statuses) == 2 and not subject_cues:
            raise FeedError(missing_issue)
        reissued = "REISSUED" in statuses
        corrected = "CORRECTED" in statuses
    if region is not None:
        expected_region = ("INDIAN OCEAN" if kind == "abio" else
                           "WESTERN AND SOUTH PACIFIC OCEANS")
        if " ".join(region.split()) != expected_region:
            raise FeedError("Storm JTWC advisory subject disagrees with region")
    day, hour, minute, start_month, start_year, end_day, end_hour, end_minute, month, year = parts
    try:
        until = datetime(int(year), MONTH[month], int(end_day), int(end_hour),
                         int(end_minute), tzinfo=timezone.utc)
        if start_month is not None:
            # Do not infer a different month when the bulletin supplies one.
            start_months = [(int(start_year), MONTH[start_month])]
        else:
            previous_month = until.month - 1 or 12
            previous_year = until.year - (until.month == 1)
            start_months = [(until.year, until.month), (previous_year, previous_month)]
    except (KeyError, ValueError):
        raise FeedError("Storm JTWC advisory validity interval is invalid") from None
    starts = []
    for candidate_year, candidate_month in start_months:
        try:
            start = datetime(candidate_year, candidate_month, int(day), int(hour),
                             int(minute), tzinfo=timezone.utc)
        except ValueError:
            continue
        if timedelta(0) < until - start <= timedelta(hours=24):
            starts.append(start)
    if len(starts) != 1:
        raise FeedError("Storm JTWC advisory validity interval is invalid")
    # The observed correction pairs COR with CORRECTED and keeps its issue time.
    # Do not grant it the later-header allowance reserved for a verified reissue.
    headers = re.findall(r"(?m)^" + kind.upper() +
                         r"10[ \t]+PGTW[ \t]+([0-9]{6})([ \t]+COR)?[ \t]*\r?$", text)
    if len(headers) != 1 or bool(headers[0][1]) != corrected:
        raise FeedError("Storm JTWC advisory header disagrees with issue time")
    start = starts[0]
    header = headers[0][0]
    header_day, header_hour, header_minute = int(header[:2]), int(header[2:4]), int(header[4:])
    issued = set()
    starts_early = reissued and not corrected and kind == "abpw"
    earliest = start - timedelta(hours=1) if starts_early else start
    months = {(earliest.year, earliest.month), (start.year, start.month),
              (until.year, until.month)}
    for year_month in months:
        try:
            candidate = datetime(*year_month, header_day, header_hour, header_minute,
                                 tzinfo=timezone.utc)
        except ValueError:
            continue
        if start <= candidate < until:
            issued.add(candidate)
        # A reissue header may predate the body interval by up to one hour
        # only when the exact RSS link corroborates its timestamp.
        elif (earliest <= candidate < start
              and reissue_matches_rss(candidate.timestamp(), rss_issue)):
            issued.add(candidate)
    if len(issued) != 1 or ((not reissued or corrected or hourly)
                            and next(iter(issued)) != start):
        raise FeedError("Storm JTWC advisory header disagrees with issue time")
    return start.timestamp(), until.timestamp(), issued.pop().timestamp(), reissued


def _current_position(text):
    matches = list(CURRENT.finditer(text))
    if (len(matches) != 1
            or (matches[0][0].startswith("THE") and matches[0].start() != 0)):
        raise FeedError("Storm JTWC invest lacks one explicit current position")
    lat, ns, lon, ew = matches[0].groups()
    lat = float(lat) * (-1 if ns == "S" else 1)
    lon = float(lon) * (-1 if ew == "W" else 1)
    if not all(map(math.isfinite, (lat, lon))) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise FeedError("Storm JTWC invest position is out of range")
    return lat, lon


def _dissipated(paragraph, code):
    """Return the previous fix of a complete explicit stand-down for validation only."""
    if not re.search(r"\b(?:DISSIPATED|NO LONGER SUSPECT)\b", paragraph):
        return None
    match = DISSIPATED.fullmatch(" ".join(paragraph.split()))
    if not match or match[1] != code:
        raise FeedError("Storm JTWC dissipated invest status is ambiguous")
    lat = float(match[2]) * (-1 if match[3] == "S" else 1)
    lon = float(match[4]) * (-1 if match[5] == "W" else 1)
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise FeedError("Storm JTWC previous invest position is out of range")
    return lat, lon


def _pacific_s_position(lat, lon):
    return lat < 0 and 135 <= lon <= 180


def _promoted_warning(paragraph, code, area_number, cyclone, warned_codes):
    """Accept only an explicit pointer from a retired invest to one warning."""
    prose = " ".join(paragraph.split())
    if "IS NOW THE SUBJECT OF A TROPICAL CYCLONE WARNING" not in prose:
        return None
    match = PROMOTED.fullmatch(prose)
    if not match or match[1] != code or int(match[6]) != area_number:
        raise FeedError("Storm JTWC promoted invest reference is ambiguous")
    lat = float(match[2]) * (-1 if match[3] == "S" else 1)
    lon = float(match[4]) * (-1 if match[5] == "W" else 1)
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise FeedError("Storm JTWC previous invest position is out of range")
    blocks = list(BLOCK.finditer(cyclone))
    if [int(item[1]) for item in blocks] != list(range(1, len(blocks) + 1)):
        raise FeedError("Storm JTWC promoted invest reference is ambiguous")
    number = int(match[7])
    if not 1 <= number <= len(blocks):
        raise FeedError("Storm JTWC promoted invest reference is ambiguous")
    end = blocks[number].start() if number < len(blocks) else len(cyclone)
    referenced = WARNED.findall(cyclone[blocks[number - 1].end():end])
    if len(referenced) != 1 or referenced[0] not in warned_codes:
        raise FeedError("Storm JTWC promoted invest reference is ambiguous")
    return referenced[0]


def _section_parts(body):
    matches = list(SUMMARY.finditer(body))
    if len(matches) != 3 or [m[1] for m in matches] != ["A", "B", "C"] or [
            m[2] for m in matches] != ["TROPICAL CYCLONE SUMMARY",
                                     "TROPICAL DISTURBANCE SUMMARY",
                                     "SUBTROPICAL SYSTEM SUMMARY"]:
        raise FeedError("Storm JTWC advisory lacks complete cyclone and disturbance sections")
    return (body[matches[0].end():matches[1].start()],
            body[matches[1].end():matches[2].start()],
            body[matches[2].end():])


def _final_warning_codes(cyclone, text):
    """Only explicitly cross-referenced final warnings may outlive RSS listing."""
    header = ' '.join(text.split('RMKS/', 1)[0].split())
    declarations = re.findall(
        r'\bREFS? ([A-Z](?: AND [A-Z])*) (?:IS A|ARE) TROPICAL CYCLONE (?:FINAL )?WARNINGS?\.',
        header)
    declared = [ref for declaration in declarations for ref in declaration.split(' AND ')]
    reference_pattern = r'\bSEE REF ([A-Z]) \([A-Z0-9 ]+\) FOR THE FINAL WARNING ON THIS SYSTEM\.'
    all_references = re.findall(reference_pattern, ' '.join(text.split()))
    blocks = list(BLOCK.finditer(cyclone))
    final = []
    for index, block in enumerate(blocks):
        end = blocks[index + 1].start() if index + 1 < len(blocks) else len(cyclone)
        paragraph = ' '.join(cyclone[block.end():end].split())
        refs = re.findall(reference_pattern, paragraph)
        if not refs:
            continue
        codes = WARNED.findall(paragraph)
        if (len(refs) != 1 or len(codes) != 1 or declared.count(refs[0]) != 1
                or len(re.findall(r'(?m)^REF/' + refs[0] + r'/MSG/', text)) != 1
                or all_references.count(refs[0]) != 1):
            raise FeedError('Storm JTWC final warning reference is ambiguous')
        final.append(codes[0])
    return tuple(final)


def parse_advisory(raw, kind, *, rss_issue=None):
    if kind not in AREAS:
        raise FeedError("Storm JTWC advisory region is unsupported")
    # JTWC has published numeric ranges with a UTF-8 en dash in remarks.
    # Normalize only that punctuation; the rest of the wire format stays ASCII.
    raw = re.sub(rb"(?<=[0-9])\xe2\x80\x93(?=[0-9])", b"-", raw)
    try:
        text = raw.decode("ascii")
    except UnicodeError:
        raise FeedError("Storm JTWC advisory is not ASCII") from None
    if not text or len(text) > 256 * 1024:
        raise FeedError("Storm JTWC advisory is empty or too large")
    valid_from_at, valid_until_at, issued_at, reissued = _issue_interval(text, kind, rss_issue)
    position_at = min(valid_from_at, issued_at)
    area_matches = list(AREA.finditer(text))
    expected = AREAS[kind]
    if len(area_matches) != 2 or [(m[1], m[2]) for m in area_matches] != [
            ("1", expected[0][0]), ("2", expected[1][0])]:
        raise FeedError("Storm JTWC advisory lacks both expected basin areas")
    result = []
    seen_invest_codes = set()
    seen_invest_ids = set()
    for index, match in enumerate(area_matches):
        end = area_matches[index + 1].start() if index == 0 else len(text)
        body = text[match.end():end]
        cyclone, disturbance, subtropical = _section_parts(body)
        # The last basin can be followed by a numbered justification footer.
        # Subtropical records have no adapter yet: require explicit empty
        # coverage rather than silently treating a populated C section as none.
        subtropical = re.split(r"(?m)^3\.\s+JUSTIFICATION FOR (?:REISSUE|CORRECTION):",
                               subtropical, maxsplit=1)[0].strip()
        subtropical = re.sub(r"(?m)^NNNN\s*$", "", subtropical).strip()
        subtropical = subtropical.removesuffix("//").strip()
        if not re.fullmatch(r"NONE\.?,?", subtropical):
            raise FeedError("Storm JTWC subtropical summary is unsupported or ambiguous")
        cyclone = cyclone.strip()
        if not cyclone:
            raise FeedError("Storm JTWC cyclone summary is empty")
        cyclone_none = bool(re.fullmatch(r"NONE\.?,?", cyclone))
        warned_codes = tuple(WARNED.findall(cyclone)) if not cyclone_none else ()
        if not cyclone_none and not warned_codes:
            raise FeedError("Storm JTWC cyclone summary is ambiguous")
        if len(warned_codes) != len(set(warned_codes)):
            raise FeedError("Storm JTWC cyclone summary repeats a warning")
        area_name, letters, basin, group = expected[index]
        for code in warned_codes:
            if code[-1] not in letters:
                raise FeedError("Storm JTWC warning code disagrees with basin")
        final_codes = _final_warning_codes(cyclone, text)
        disturbance = disturbance.strip()
        disturbance_none = bool(re.fullmatch(r"NONE\.?,?", disturbance))
        invests = []
        dissipated = []
        position_time = datetime.fromtimestamp(position_at, timezone.utc)
        promoted_warnings = set()
        promotions = []
        if not disturbance_none:
            blocks = list(BLOCK.finditer(disturbance))
            if not blocks or [int(m[1]) for m in blocks] != list(range(1, len(blocks) + 1)):
                raise FeedError("Storm JTWC disturbance summary is ambiguous")
            for i, item in enumerate(blocks):
                end_block = blocks[i + 1].start() if i + 1 < len(blocks) else len(disturbance)
                paragraph = disturbance[item.end():end_block]
                if re.fullmatch(r"NO OTHER SUSPECT AREAS\.?,?", paragraph.strip()):
                    continue
                # Repeated narrative mentions are one identity; different IDs remain ambiguous.
                codes = tuple(dict.fromkeys(INVEST.findall(paragraph)))
                if len(codes) != 1:
                    raise FeedError("Storm JTWC disturbance lacks one basin-valid invest code")
                code = codes[0]
                promoted = _promoted_warning(paragraph, code, index + 1,
                                             cyclone, warned_codes)
                # ABPW has published an active S invest east of ABIO's 135E
                # boundary, even in its northern section. Accept the geographic
                # case in either section so a corrected heading is harmless.
                # Keep the stated suffix and SH identity. The same geography
                # is required for an explicit stand-down's previous fix.
                # Numbered warning and promotion rules remain unchanged.
                pacific_s_invest = (kind == "abpw"
                                    and re.fullmatch(r"9[0-9]S", code) is not None)
                if code[-1] not in letters and not pacific_s_invest and (
                        promoted is None or not FOREIGN_PREDECESSOR.fullmatch(code)):
                    raise FeedError("Storm JTWC disturbance lacks one basin-valid invest code")
                if code in seen_invest_codes:
                    raise FeedError("Storm JTWC advisory repeats an invest code")
                seen_invest_codes.add(code)
                if promoted is not None:
                    if promoted in promoted_warnings:
                        raise FeedError("Storm JTWC promoted invests repeat a warning")
                    promoted_warnings.add(promoted)
                    promotions.append((code, promoted))
                    continue
                invest_basin = "SH" if pacific_s_invest else basin
                identity = invest_basin + code[:2] + str(storm_season(position_time, invest_basin))
                if identity in seen_invest_ids:
                    raise FeedError("Storm JTWC advisory repeats an invest")
                seen_invest_ids.add(identity)
                previous = _dissipated(paragraph, code)
                if previous is not None:
                    if pacific_s_invest and not _pacific_s_position(*previous):
                        raise FeedError("Storm JTWC disturbance lacks one basin-valid invest code")
                    dissipated.append(DissipatedInvest(identity, code))
                    continue
                lat, lon = _current_position(paragraph)
                if pacific_s_invest and not _pacific_s_position(lat, lon):
                    raise FeedError("Storm JTWC disturbance lacks one basin-valid invest code")
                invests.append(Storm(identity, "Invest " + code, "DEP",
                                     TrackPoint(position_at, lat, lon), None, (), None, (),
                                     "not_issued"))
        result.append(AdvisoryArea(area_name, group, cyclone_none, warned_codes,
                                   tuple(invests), tuple(promotions), final_codes,
                                   tuple(dissipated), disturbance_none))
    return Advisory(valid_from_at, valid_until_at, tuple(result), issued_at, reissued)
