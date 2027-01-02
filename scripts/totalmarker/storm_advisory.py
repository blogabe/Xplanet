"""JTWC significant-weather advisories: active current invests only.

An invest's bulletin issue is used as its position time proxy. Previous
coordinates in prose are never promoted to a timed history or forecast arc.
Only a complete explicit dissipated stand-down can remove a listed invest.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import math
import re

from .errors import FeedError
from .storm_model import Storm, TrackPoint
from .storm_time import nearest_report_time, storm_season

MONTH = {name: number for number, name in enumerate(
    ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), 1)}
# Only the WMO header and dated end constrain the invest clock. Remarks
# and reissue prose can vary without invalidating numbered cyclone warnings.
HEADER = r"%s10[ \t]+PGTW[ \t]+([0-9]{2})([0-9]{2})([0-9]{2})(?:[ \t]+COR)?[ \t]*"
DECLARED_END = re.compile(r"-[ \t]*(?:\r?\n[ \t]*)?([0-9]{2})([0-9]{2})([0-9]{2})?Z([A-Z]{3})(20[0-9]{2})//")
DAY = 24 * 3600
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
class Advisory:
    issued_at: float
    valid_until_at: float
    invests: tuple[Storm, ...]
    identities: frozenset[str]    # Includes explicit stand-downs and promotions.
    listed: frozenset[str]        # Numbered cyclone identities without the season.
    final: frozenset[str]
    gaps: tuple[tuple[str, str, str], ...]


def _clock(text, kind, now):
    header = re.compile(HEADER % kind.upper())
    lines = text.splitlines()
    match = header.fullmatch(lines[0]) if lines else None
    if match is None or sum(header.fullmatch(line) is not None for line in lines) != 1:
        raise FeedError(f"Storm JTWC {kind.upper()} advisory lacks one dated header")
    ends = DECLARED_END.findall(text.split("RMKS/", 1)[0])
    if len(ends) > 1:
        raise FeedError("Storm JTWC advisory expiry is ambiguous")
    until = None
    if ends:
        day, hour, minute, month, year = ends[0]
        try:
            until = datetime(int(year), MONTH[month], int(day), int(hour),
                             int(minute or 0), tzinfo=timezone.utc).timestamp()
        except (ValueError, KeyError):
            raise FeedError("Storm JTWC advisory expiry is invalid") from None
    issue = nearest_report_time(*map(int, match.groups()), now if until is None else until)
    if issue is None:
        raise FeedError("Storm JTWC advisory header date is invalid")
    issued = issue.timestamp()
    if until is None:
        until = issued + DAY
    # Early reissues can have a header at most one hour before a declared
    # 24-hour interval. A later HTTP receipt cannot shift either clock.
    if not 0 < until - issued <= DAY + 3600:
        raise FeedError("Storm JTWC advisory header disagrees with its expiry")
    if issued > now:
        raise FeedError("Storm JTWC advisory is future-dated")
    if now > until:
        raise FeedError("Storm JTWC advisory is stale")
    return issued, until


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


SUFFIX_BASIN = {"W": "WP", "A": "IO", "B": "IO", "P": "SH", "S": "SH"}
NONE = re.compile(r"NONE\.?,?")
NO_OTHER = re.compile(r"NO OTHER SUSPECT AREAS\.?,?")


def _identity(code, at):
    # JTWC occasionally calls a previously numbered cyclone an invest (07P
    # in the captured Dec 20 bulletin). A same-basin explicit designation is
    # valid; lane reconciliation gives a numbered warning precedence.
    if not re.fullmatch(r"[0-9]{2}[ABPSW]", code) or int(code[:2]) == 0:
        raise FeedError("Storm JTWC disturbance lacks one basin-valid invest code")
    basin = SUFFIX_BASIN[code[-1]]
    return basin + code[:2] + str(storm_season(datetime.fromtimestamp(at, timezone.utc), basin))


def _disturbance(paragraph, kind, index, letters, cyclone, warned_codes, at):
    codes = tuple(dict.fromkeys(INVEST.findall(paragraph)))
    if len(codes) != 1:
        raise FeedError("Storm JTWC disturbance lacks one basin-valid invest code")
    code = codes[0]
    identity = _identity(code, at)
    promoted = _promoted_warning(paragraph, code, index, cyclone, warned_codes)
    pacific_s = kind == "abpw" and re.fullmatch(r"9[0-9]S", code) is not None
    if code[-1] not in letters and not pacific_s and (
            promoted is None or not FOREIGN_PREDECESSOR.fullmatch(code)):
        raise FeedError("Storm JTWC disturbance lacks one basin-valid invest code")
    if promoted is not None:
        return identity, None, promoted
    previous = _dissipated(paragraph, code)
    lat, lon = previous if previous is not None else _current_position(paragraph)
    if pacific_s and not _pacific_s_position(lat, lon):
        raise FeedError("Storm JTWC disturbance lacks one basin-valid invest code")
    if previous is not None:
        return identity, None, None
    return identity, Storm(identity, "Invest " + code, "DEP", TrackPoint(at, lat, lon),
                           None, (), None, (), "not_issued"), None


def _numbered_blocks(text, label):
    blocks = list(BLOCK.finditer(text))
    if (not blocks or text[:blocks[0].start()].strip()
            or [int(m[1]) for m in blocks] != list(range(1, len(blocks) + 1))):
        raise FeedError(f"Storm JTWC {label} summary is ambiguous")
    return [text[m.end():blocks[i+1].start() if i+1 < len(blocks) else len(text)]
            for i, m in enumerate(blocks)]


def parse_advisory(raw, kind, *, now):
    """Read an invest lane bulletin. Unreadable paragraphs are explicit gaps.

    Only a structurally complete, fresh bulletin can supply partial rows.
    No guessed position, promotion, or missing-section all-clear is allowed.
    """
    if kind not in AREAS:
        raise FeedError("Storm JTWC advisory region is unsupported")
    if not raw or len(raw) > 256 * 1024:
        raise FeedError("Storm JTWC advisory is empty or too large")
    text = raw.decode("ascii", errors="replace")
    issued, until = _clock(text, kind, now)
    matches = list(AREA.finditer(text))
    if [(m[1], m[2]) for m in matches] != [
            (str(i), area[0]) for i, area in enumerate(AREAS[kind], 1)]:
        raise FeedError("Storm JTWC advisory lacks both expected basin areas")
    entries, seen, conflicts, promotions, listed, final, gaps = {}, set(), set(), set(), set(), set(), []

    def gap(label, error, body):
        gaps.append((label, str(error), " ".join(body.split())[:2000]))

    for i, (_, letters, basin, _) in enumerate(AREAS[kind]):
        stop = matches[i+1].start() if i+1 < len(matches) else len(text)
        cyclone, disturbance, subtropical = _section_parts(text[matches[i].end():stop])
        where = f"{kind.upper()} {i+1}"
        subtropical = re.split(r"(?m)^3\.\s+JUSTIFICATION FOR (?:REISSUE|CORRECTION):",
                               subtropical, maxsplit=1)[0]
        subtropical = re.sub(r"(?m)^NNNN\s*$", "", subtropical).strip().removesuffix("//").strip()
        if not NONE.fullmatch(subtropical):
            gap(where + ".C", "subtropical summary is unsupported", subtropical)
        codes = ()
        if not NONE.fullmatch(cyclone.strip()):
            _numbered_blocks(cyclone, "cyclone")
            codes = tuple(WARNED.findall(cyclone))
            if not codes or len(set(codes)) != len(codes) or any(
                    c[-1] not in letters or not 0 < int(c[:2]) < 90 for c in codes):
                gap(where + ".A", "cyclone summary is ambiguous", cyclone)
            listed.update(basin + c[:2] for c in codes
                          if c[-1] in letters and 0 < int(c[:2]) < 90)
            try:
                final.update(basin + c[:2] for c in _final_warning_codes(cyclone, text)
                             if c[-1] in letters and 0 < int(c[:2]) < 90)
            except FeedError as error:
                gap(where + ".A", error, cyclone)

        if NONE.fullmatch(disturbance.strip()):
            continue
        paragraphs = _numbered_blocks(disturbance, "disturbance")
        for j, paragraph in enumerate(paragraphs):
            if NO_OTHER.fullmatch(paragraph.strip()):
                if j != len(paragraphs)-1:
                    raise FeedError("Storm JTWC disturbance all-clear is not last")
                continue
            codes_in_paragraph = tuple(dict.fromkeys(INVEST.findall(paragraph)))
            label = codes_in_paragraph[0] if len(codes_in_paragraph) == 1 else f"{where}.B.({j+1})"
            identities = {_identity(c, issued) for c in codes_in_paragraph
                          if re.fullmatch(r"[0-9]{2}[ABPSW]", c) and int(c[:2]) != 0}
            duplicates = identities & seen
            if duplicates:
                conflicts.update(duplicates)
                gap(label, "invest is listed twice", paragraph)
            seen.update(identities)
            try:
                identity, storm, promoted = _disturbance(paragraph, kind, i+1, letters,
                                                         cyclone, codes, issued)
            except FeedError as error:
                conflicts.update(identities)
                gap(label, error, paragraph)
                continue
            if promoted is not None:
                if promoted in promotions:
                    gap(label, "multiple invest promotions point to one warning", paragraph)
                promotions.add(promoted)
            if storm is not None:
                entries[identity] = storm
    return Advisory(issued, until, tuple(s for k,s in entries.items() if k not in conflicts),
                    frozenset(seen), frozenset(listed), frozenset(final), tuple(gaps))
