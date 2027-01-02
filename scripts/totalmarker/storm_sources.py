"""Strict adapters for official NHC and JTWC worldwide active-storm products.

NHC supplies AL/EP/CP current positions plus ATCF best and official forecasts.
JTWC RSS discovers WP/Indian/Southern warning text and KMZ best-track history.
Each agency must prove its own coverage before contributing to the layer.
"""
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import gzip
from html.parser import HTMLParser
from io import BytesIO
import json
import re
import zlib
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile
import xml.etree.ElementTree as ET

from .errors import FeedError
from .xmlsafe import parse as parse_xml
from .storm_advisory import AREAS, DissipatedInvest, parse_advisory, reissue_matches_rss
from .storm_time import nearest_report_time, storm_season
from .storm_model import (ForecastPoint, Storm, StormSnapshot, TrackPoint,
                          validate_snapshot)

NHC_INDEX = "https://www.nhc.noaa.gov/CurrentStorms.json"
JTWC_RSS = "https://www.metoc.navy.mil/jtwc/rss/jtwc.rss"
JTWC_RSS2_NAMESPACE = "http://backend.userland.com/rss2"
NHC_ATCF = "https://ftp.nhc.noaa.gov/atcf/"
JTWC_ADVISORIES = {"abpw": "abpwweb.txt", "abio": "abioweb.txt"}
PROVIDER_GROUPS = {"nhc": frozenset({"nhc"}),
                   "jtwc": frozenset({"jtwc_west", "jtwc_indian", "jtwc_south"})}
REQUIRED_GROUPS = frozenset().union(*PROVIDER_GROUPS.values())
NHC_ID = re.compile(r"^(AL|EP|CP)([0-9]{2})(20[0-9]{2})$")
JTWC_FILE = re.compile(r"^(wp|io|sh)([0-9]{2})([0-9]{2})web\.txt$")
POSITION = re.compile(r"\b([0-9]{1,2}(?:\.[0-9]+)?)([NS])\s+([0-9]{1,3}(?:\.[0-9]+)?)([EW])\b")
KML_NS = {"k": "http://www.opengis.net/kml/2.2"}


def _stamp(value):
    try:
        if not isinstance(value, str):
            raise ValueError
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError):
        raise FeedError("Storm source timestamp is invalid") from None


def _http_stamp(value):
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.timestamp()
    except (ValueError, TypeError, OverflowError):
        raise FeedError("Storm source date header is invalid") from None


def _date10(value):
    try:
        return datetime.strptime(value, "%Y%m%d%H").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        raise FeedError("Storm ATCF cycle is invalid") from None


def _coordinate(value):
    match = re.fullmatch(r"([0-9]{1,4})([NSEW])", value.strip())
    if not match:
        raise FeedError("Storm ATCF coordinate is invalid")
    number = int(match[1]) / 10
    return -number if match[2] in "SW" else number


def _atcf_rows(body, identity):
    try:
        lines = body.decode("ascii").splitlines()
    except UnicodeError:
        raise FeedError("Storm ATCF product is not ASCII") from None
    if len(lines) > 250_000:
        raise FeedError("Storm ATCF product has too many rows")
    rows = []
    for line in lines:
        cells = [part.strip() for part in line.split(",")]
        if len(cells) < 8:
            raise FeedError("Storm ATCF row is incomplete")
        if cells[0].upper() != identity[:2] or cells[1].zfill(2) != identity[2:4]:
            raise FeedError("Storm ATCF product has a different identity")
        rows.append(cells)
    if not rows:
        raise FeedError("Storm ATCF product is empty")
    return rows


def parse_nhc_best(body, identity, current_at):
    points = {}
    for row in _atcf_rows(body, identity):
        if row[4] != "BEST":
            continue
        stamp = _date10(row[2])
        if stamp > current_at:
            continue  # Best-track revisions can run ahead of the current JSON advisory.
        point = TrackPoint(stamp, _coordinate(row[6]), _coordinate(row[7]))
        if stamp in points and points[stamp] != point:
            raise FeedError("Storm best-track cycle has conflicting positions")
        points[stamp] = point
    if not points:
        raise FeedError("Storm best-track product has no usable positions")
    return tuple(points[at] for at in sorted(points) if at < current_at)


def parse_nhc_forecast(body, identity, current_at):
    try:
        with gzip.GzipFile(fileobj=BytesIO(body)) as stream:
            raw = stream.read(32 * 1024 * 1024 + 1)
    except (OSError, EOFError, zlib.error):
        raise FeedError("Storm official forecast gzip is invalid") from None
    if len(raw) > 32 * 1024 * 1024:
        raise FeedError("Storm official forecast exceeds the size limit")
    cycles = {}
    for row in _atcf_rows(raw, identity):
        if row[4] != "OFCL":
            continue
        at = _date10(row[2])
        if at > current_at:
            continue
        try:
            lead = int(row[5])
        except ValueError:
            raise FeedError("Storm forecast lead is invalid") from None
        if not 0 <= lead <= 240:
            continue
        point = TrackPoint(at + lead * 3600, _coordinate(row[6]), _coordinate(row[7]))
        group = cycles.setdefault(at, {})
        if lead in group and group[lead] != point:
            raise FeedError("Storm official forecast has conflicting positions")
        group[lead] = point
    if not cycles:
        raise FeedError("Storm official forecast has no issued cycle")
    cycle = max(cycles)
    values = cycles[cycle]
    # NHC advisories normally arrive every six hours. Allow delayed index
    # updates, but never publish an old OFCL deck as a current forecast.
    if current_at - cycle > 24 * 3600:
        raise FeedError("Storm official forecast cycle is stale")
    if 0 not in values or not any(lead > 0 for lead in values):
        raise FeedError("Storm official forecast has no complete track")
    if not any(point.at > current_at for lead, point in values.items() if lead > 0):
        raise FeedError("Storm official forecast has no future positions")
    return values[0], tuple(ForecastPoint(lead, values[lead].at,
                                         values[lead].lat, values[lead].lon)
                            for lead in sorted(values) if lead > 0)


@dataclass(frozen=True)
class JtwcProduct:
    identity: str
    warning_url: str
    kmz_url: str | None
    group: str
    kind: str = "warning"


class _Anchors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
        self.links = []
        self._href = None
        self._label = []
        self.entries = []
        self._item_urls = None
        self._item_text = None

    def handle_starttag(self, tag, attrs):
        if tag == "li":
            self._item_urls, self._item_text = [], []
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.urls.append(href)
                self._href = href
                self._label = []
                if self._item_urls is not None:
                    self._item_urls.append(href)

    def handle_data(self, data):
        if self._item_text is not None:
            self._item_text.append(data)
        if self._href is not None:
            self._label.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, "".join(self._label).strip()))
            self._href = None
            self._label = []
        if tag == "li" and self._item_text is not None:
            self.entries.append((tuple(self._item_urls), " ".join(self._item_text)))
            self._item_urls, self._item_text = None, None


def _jtwc_url(url):
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise FeedError("Storm RSS linked an invalid JTWC product URL") from None
    if (parsed.scheme != "https" or parsed.hostname != "www.metoc.navy.mil"
            or port is not None or parsed.query or parsed.fragment
            or not parsed.path.startswith("/jtwc/products/")):
        raise FeedError("Storm RSS linked outside official JTWC products")
    return parsed.path.rsplit("/", 1)[-1]


def parse_jtwc_rss(body):
    try:
        root = parse_xml(body)
    except ET.ParseError:
        raise FeedError("Storm JTWC RSS is invalid XML") from None
    if root.tag == "rss":
        namespaces = None
    elif (root.tag == f"{{{JTWC_RSS2_NAMESPACE}}}rss"
          and root.get("version") == "2.0"):
        # JTWC can publish RSS 2.0 with a default XML namespace. Interpret
        # only exact RSS tags in that namespace, not arbitrary local names.
        namespaces = {"": JTWC_RSS2_NAMESPACE}
    else:
        raise FeedError("Storm JTWC RSS root is invalid")
    titles = {
        "Current Northwest Pacific/North Indian Ocean* Tropical Systems": "north",
        "Current Southern Hemisphere Tropical Systems": "south",
    }
    # JTWC collapses the regional warning categories into this single item
    # when no warnings are active. This says nothing about advisory invests.
    worldwide_empty_title = (
        "No Active Tropical Warnings in the Northwest Pacific, North Indian Ocean, "
        "Central Pacific, Eastern Pacific, or Southern Hemisphere")
    worldwide_empty_description = (
        "There are no active tropical warnings in the Northwest Pacific/North Indian "
        "Ocean, Central/Eastern Pacific, or Southern Hemisphere at this time.")
    items = {}
    advisories = None
    for item in root.findall("./channel/item", namespaces):
        title = item.findtext("title", "", namespaces).strip()
        if title == "Current Significant Tropical Weather Advisories":
            if advisories is not None:
                raise FeedError("Storm JTWC RSS duplicates significant advisories")
            description = item.findtext("description", namespaces=namespaces)
            if description is None:
                raise FeedError("Storm JTWC RSS lacks significant advisory links")
            anchors = _Anchors()
            anchors.feed(description)
            found = {}
            for url in anchors.urls:
                filename = _jtwc_url(url)
                for kind, expected in JTWC_ADVISORIES.items():
                    if filename == expected:
                        if kind in found:
                            raise FeedError("Storm JTWC RSS duplicates an advisory link")
                        entries = [text for urls, text in anchors.entries if url in urls]
                        stamps = (re.findall(r"\b(Reissued|Issued)\s+at\s+([0-9]{2}/[0-9]{4}Z)\b",
                                             entries[0], flags=re.I) if len(entries) == 1 else [])
                        found[kind] = (url, stamps[0] if len(stamps) == 1 else None)
            if set(found) != set(JTWC_ADVISORIES):
                raise FeedError("Storm JTWC RSS lacks both significant advisories")
            advisories = found
            continue
        if " ".join(title.split()) == worldwide_empty_title:
            if items:
                raise FeedError("Storm JTWC RSS duplicates a coverage category")
            description = item.findtext("description", "", namespaces)
            if " ".join(description.split()) != worldwide_empty_description:
                raise FeedError("Storm JTWC RSS does not confirm worldwide empty warnings")
            date = _http_stamp(item.findtext("pubDate", namespaces=namespaces))
            items.update(north=(date, []), south=(date, []))
            continue
        if title not in titles:
            continue
        category = titles[title]
        if category in items:
            raise FeedError("Storm JTWC RSS duplicates a coverage category")
        date = _http_stamp(item.findtext("pubDate", namespaces=namespaces))
        description = item.findtext("description", namespaces=namespaces)
        if description is None:
            raise FeedError("Storm JTWC RSS category lacks a description")
        links = _Anchors()
        links.feed(description)
        product_links = {}
        for url, label in links.links:
            name = _jtwc_url(url)
            if name.endswith("web.txt") or name.endswith(".kmz"):
                if name in product_links:
                    raise FeedError("Storm JTWC RSS repeats a product link")
                product_links[name] = (url, label)
        products = []
        for filename, (url, label) in product_links.items():
            match = JTWC_FILE.fullmatch(filename)
            if not match:
                continue
            prefix, number, year = match.groups()
            if (category == "north" and prefix not in {"wp", "io"}
                    or category == "south" and prefix != "sh"):
                raise FeedError("Storm JTWC RSS product is in the wrong region")
            basename = filename[:-7]
            kmz_name = basename + ".kmz"
            if label == "TC Warning Text":
                kind = "warning"
                if kmz_name not in product_links:
                    raise FeedError("Storm JTWC RSS warning lacks a KMZ track")
            elif label == "TCFA Text":
                kind = "formation_alert"
            else:
                raise FeedError("Storm JTWC RSS product type is ambiguous")
            group = ("jtwc_south" if category == "south" else
                     "jtwc_west" if prefix == "wp" else "jtwc_indian")
            products.append(JtwcProduct(prefix.upper() + number + "20" + year,
                                        url, product_links[kmz_name][0] if kmz_name in product_links else None,
                                        group, kind))
        # A category with no warning link must say so explicitly. Unrecognized
        # templating or a partly published RSS item cannot erase last-good data.
        if not products and not re.search(r"\b(?:no active|none active|no current)\b",
                                          description, flags=re.I):
            raise FeedError("Storm JTWC RSS does not confirm an empty region")
        items[category] = (date, products)
    if set(items) != {"north", "south"}:
        raise FeedError("Storm JTWC RSS lacks worldwide coverage categories")
    if advisories is None:
        raise FeedError("Storm JTWC RSS lacks significant advisories")
    north_at, north = items["north"]
    south_at, south = items["south"]
    return (tuple(north + south),
            {"jtwc_west": north_at, "jtwc_indian": north_at,
             "jtwc_south": south_at}, advisories)


def _warning_coordinate(text):
    match = POSITION.search(text)
    if not match:
        raise FeedError("Storm JTWC warning position is invalid")
    lat, ns, lon, ew = match.groups()
    return (float(lat) * (-1 if ns == "S" else 1),
            float(lon) * (-1 if ew == "W" else 1))


def _jtwc_code_matches(identity, code):
    return (code[:2] == identity[2:4]
            and code[-1] in {"WP": "W", "IO": "AB", "SH": "PS"}.get(identity[:2], ""))


def parse_jtwc_formation_alert(body, identity, rss_at):
    """Validate an active TCFA; cancellation is a distinct product state."""
    current, code, cancelled = _parse_jtwc_formation_product(body, identity, rss_at)
    if cancelled:
        raise FeedError("Storm JTWC formation alert is cancelled")
    return current, code


def _parse_jtwc_formation_product(body, identity, rss_at):
    """Validate active/cancelled TCFA identity and fix, never publish it directly."""
    try:
        lines = body.decode("ascii").splitlines()
    except UnicodeError:
        raise FeedError("Storm JTWC formation alert is not ASCII") from None
    if len(lines) > 5000:
        raise FeedError("Storm JTWC formation alert has too many lines")
    subjects = [line for line in lines if line.startswith("SUBJ/")]
    if len(subjects) != 1:
        raise FeedError("Storm JTWC formation alert lacks one subject")
    subject = re.fullmatch(r"SUBJ/TROPICAL CYCLONE FORMATION ALERT[ \t]*"
                           r"\(INVEST ([0-9]{2}[A-Z])\)(?: (CANCELLATION|REISSUED|CORRECTED))?//", subjects[0])
    if not subject or not _jtwc_code_matches(identity, subject[1]):
        raise FeedError("Storm JTWC formation alert identity disagrees with RSS")
    # REISSUED remains active and must corroborate against the advisory.
    cancelled = subject[2] == "CANCELLATION"
    cancellation_cue = bool(re.search(r"\bTHIS CANCELS REF A\b", "\n".join(lines)))
    if cancelled != cancellation_cue:
        raise FeedError("Storm JTWC formation alert cancellation is ambiguous")
    if set(re.findall(r"\bINVEST\s+([0-9]{2}[A-Z])\b", "\n".join(lines))) != {subject[1]}:
        raise FeedError("Storm JTWC formation alert repeats a different invest")
    header = re.fullmatch(r"WT[A-Z]{2}[0-9]{2}\s+PGTW\s+([0-9]{6})( COR)?", lines[0]) if lines else None
    if not header:
        raise FeedError("Storm JTWC formation alert lacks a dated header")
    if (subject[2] == "CORRECTED") != bool(header[2]):
        raise FeedError("Storm JTWC formation alert correction disagrees with header")
    day, hour, minute = map(int, (header[1][:2], header[1][2:4], header[1][4:]))
    observed = nearest_report_time(day, hour, minute, rss_at)
    if observed is None:
        raise FeedError("Storm JTWC formation alert date is invalid")
    if abs(observed.timestamp() - rss_at) > 48 * 3600:
        raise FeedError("Storm JTWC formation alert date disagrees with RSS")
    season = storm_season(observed, identity[:2])
    if int(identity[-4:]) != season:
        raise FeedError("Storm JTWC formation alert season disagrees with RSS")
    current = list(re.finditer(r"\bIS\s+NOW\s+LOCATED\s+NEAR\s+" + POSITION.pattern,
                              "\n".join(lines)))
    if len(current) != 1:
        raise FeedError("Storm JTWC formation alert lacks one current position")
    lat, ns, lon, ew = current[0].groups()
    latitude = float(lat) * (-1 if ns == "S" else 1)
    longitude = float(lon) * (-1 if ew == "W" else 1)
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise FeedError("Storm JTWC formation alert position is out of range")
    return TrackPoint(observed.timestamp(), latitude, longitude), subject[1], cancelled


def parse_jtwc_warning(body, identity, rss_at):
    try:
        lines = body.decode("ascii").splitlines()
    except UnicodeError:
        raise FeedError("Storm JTWC warning is not ASCII") from None
    if len(lines) > 5000:
        raise FeedError("Storm JTWC warning has too many lines")
    header = re.search(r"(?m)^SUBJ/[^\n]*?\b([0-9]{2}[A-Z])\s+\(([^)]+)\)\s+WARNING", "\n".join(lines))
    if not header:
        raise FeedError("Storm JTWC warning lacks a named storm header")
    if not _jtwc_code_matches(identity, header[1]):
        raise FeedError("Storm JTWC warning identity disagrees with RSS")
    base_line = next((i for i, line in enumerate(lines) if "WARNING POSITION:" in line), None)
    if base_line is None or base_line + 1 >= len(lines):
        raise FeedError("Storm JTWC warning lacks its observed position")
    line = lines[base_line + 1]
    valid = re.search(r"\b([0-9]{2})([0-9]{2})([0-9]{2})Z\b", line)
    if not valid:
        raise FeedError("Storm JTWC warning lacks a dated position")
    day, hour, minute = map(int, valid.groups())
    observed = nearest_report_time(day, hour, minute, rss_at)
    if observed is None:
        raise FeedError("Storm JTWC warning position date is invalid")
    base_at = observed.timestamp()
    if abs(base_at - rss_at) > 48 * 3600:
        raise FeedError("Storm JTWC warning position disagrees with RSS date")
    season = storm_season(observed, identity[:2])
    if int(identity[-4:]) != season:
        raise FeedError("Storm JTWC warning season disagrees with RSS")
    lat, lon = _warning_coordinate(line)
    current = TrackPoint(base_at, lat, lon)
    wind = None
    for line in lines[base_line + 1:]:
        match = re.search(r"MAX SUSTAINED WINDS\s*-\s*([0-9]{2,3})\s*KT", line)
        if match:
            wind = int(match[1])
            break
    forecasts = []
    for i, line in enumerate(lines):
        match = re.search(r"\b([0-9]{1,3}) HRS, VALID AT:", line)
        if not match:
            continue
        if i + 1 >= len(lines):
            raise FeedError("Storm JTWC forecast lead lacks a position")
        lead = int(match[1])
        lat, lon = _warning_coordinate(lines[i + 1])
        at = base_at + lead * 3600
        valid = datetime.fromtimestamp(at, timezone.utc).strftime("%d%H%M") + "Z"
        if not re.search(r"\b" + valid + r"\b", lines[i + 1]):
            raise FeedError("Storm JTWC forecast valid time disagrees with lead")
        forecasts.append(ForecastPoint(lead, at, lat, lon))
    if not forecasts:
        raise FeedError("Storm JTWC warning lacks issued forecast points")
    name = header[2].title()
    return current, name, wind, tuple(forecasts), header[1]


def parse_jtwc_kmz(body, current, identity, name):
    try:
        with ZipFile(BytesIO(body)) as archive:
            members = archive.infolist()
            if (len(members) > 100 or sum(member.file_size for member in members) > 8 * 1024 * 1024):
                raise FeedError("Storm JTWC KMZ exceeds safe bounds")
            member = archive.getinfo("doc.kml")
            if member.file_size > 4 * 1024 * 1024:
                raise FeedError("Storm JTWC KML exceeds the size limit")
            with archive.open(member) as stream:
                raw = stream.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024:
                raise FeedError("Storm JTWC KML exceeds the size limit")
            root = parse_xml(raw)
    except (BadZipFile, KeyError, ET.ParseError, OSError, zlib.error,
            NotImplementedError, RuntimeError):
        raise FeedError("Storm JTWC KMZ is invalid") from None
    documents = root.findall("k:Document", KML_NS)
    storm_folders = documents[0].findall("k:Folder", KML_NS) if len(documents) == 1 else []
    if len(storm_folders) != 1:
        raise FeedError("Storm JTWC KMZ lacks one storm identity")
    storm_folder = storm_folders[0]
    kmz_name = storm_folder.findtext("k:name", default="", namespaces=KML_NS)
    description = storm_folder.findtext("k:description", default="", namespaces=KML_NS)
    headers = list(re.finditer(r"\b([0-9]{2}[A-Z])\s+\(([^)]+)\)\s+WARNING\b",
                               description, flags=re.I))
    normalized = lambda value: " ".join(value.split()).casefold()
    if (len(headers) != 1 or
            not _jtwc_code_matches(identity, headers[0][1].upper()) or
            normalized(headers[0][2]) != normalized(name) or
            normalized(kmz_name) != normalized(name)):
        raise FeedError("Storm JTWC KMZ identity disagrees with warning")
    history_folders = [folder for folder in storm_folder.findall(".//k:Folder", KML_NS)
                       if folder.findtext("k:name", default="", namespaces=KML_NS)
                       == "Previous Best Track Posits"]
    if len(history_folders) != 1:
        raise FeedError("Storm JTWC KMZ lacks one previous best-track folder")
    history_folder = history_folders[0]
    points = {}
    for place in history_folder.findall("k:Placemark", KML_NS):
        name = place.findtext("k:name", default="", namespaces=KML_NS)
        coord = place.findtext(".//k:Point/k:coordinates", default="", namespaces=KML_NS)
        if not coord:
            continue  # The folder also contains a whole-track LineString.
        if not re.fullmatch(r"[0-9]{8}Z", name):
            raise FeedError("Storm JTWC history time is invalid")
        try:
            at = datetime.strptime(name, "%y%m%d%HZ").replace(tzinfo=timezone.utc).timestamp()
            lon, lat = [float(value) for value in coord.strip().split(",")[:2]]
        except (ValueError, IndexError):
            raise FeedError("Storm JTWC history coordinate is invalid") from None
        if at > current.at:
            continue
        point = TrackPoint(at, lat, lon)
        if at in points and points[at] != point:
            raise FeedError("Storm JTWC history has conflicting positions")
        points[at] = point
    if not points:
        raise FeedError("Storm JTWC KMZ has no usable history")
    return tuple(points[at] for at in sorted(points) if at < current.at)


def _fresh(at, now, max_age, label):
    if at > now + 3600 or now - at > max_age:
        raise FeedError("Storm " + label + " is stale or future-dated")


def _fresh_advisory(advisory, now, kind):
    # Bound both stamps so the early-header window cannot add clock skew.
    if max(advisory.issued_at, advisory.issue_at) > now + 3600:
        raise FeedError("Storm JTWC " + kind.upper() + " advisory is future-dated")
    if now > advisory.valid_until_at:
        raise FeedError("Storm JTWC " + kind.upper() + " advisory is stale")


@dataclass(frozen=True)
class FormationAlert:
    fix: TrackPoint
    code: str
    cancelled: bool


@dataclass(frozen=True)
class AdvisoryDissipation:
    invest: DissipatedInvest
    at: float
    bulletin: str


@dataclass(frozen=True)
class AdvisoryInvest:
    storm: Storm
    bulletin: str


def _reconcile_jtwc(
    warning_codes: set[str],
    advisory_codes: set[str],
    final_codes: set[str],
    formation_alerts: Mapping[str, FormationAlert],
    advisory_invests: Sequence[AdvisoryInvest],
    advisory_promotions: Mapping[str, str],
    advisory_dissipations: Sequence[AdvisoryDissipation],
    advisory_all_clear: Mapping[str, float],
) -> tuple[Storm, ...]:
    """Cross-check parsed products without fetching, timing, or publication."""
    # Active advisories still require warning products. Explicit final warnings
    # may remain in a bulletin after RSS retires them, or briefly remain listed.
    if (advisory_codes - final_codes) - warning_codes or warning_codes - advisory_codes:
        raise FeedError("Storm JTWC warnings disagree with significant advisories")
    # A promotion can refer to a predecessor with a mismatched basin suffix,
    # but that same identifier cannot also describe an active or dissipated
    # system in the current worldwide snapshot.
    current_or_dissipated = warning_codes | {
        invest.storm.name.removeprefix("Invest ") for invest in advisory_invests
    } | {dissipation.invest.code for dissipation in advisory_dissipations}
    if current_or_dissipated.intersection(advisory_promotions):
        raise FeedError("Storm JTWC promoted invest also listed as active or dissipated")
    invests_by_id: dict[str, list[AdvisoryInvest]] = defaultdict(list)
    for invest in advisory_invests:
        invests_by_id[invest.storm.id].append(invest)
    dissipations_by_id: dict[str, list[AdvisoryDissipation]] = defaultdict(list)
    for dissipation in advisory_dissipations:
        dissipations_by_id[dissipation.invest.identity].append(dissipation)
    for identity, formation in formation_alerts.items():
        alert, code, cancelled = formation.fix, formation.code, formation.cancelled
        matching = invests_by_id.get(identity, ())
        dissipations = dissipations_by_id.get(identity, ())
        # Cancellation alone cannot erase an invest, create a track, or override
        # its fix. Only a fresh bulletin can corroborate a stand-down.
        product_name = "formation alert cancellation" if cancelled else "formation alert"
        disagreement = f"Storm JTWC {product_name} disagrees with significant advisories: {identity} ({code}) "
        if matching and dissipations:
            raise FeedError(disagreement + "matches both active and dissipated advisory invests")
        if not matching:
            promoted = advisory_promotions.get(code)
            if promoted is not None:
                # Retain fail-closed behavior until a captured source sequence
                # establishes when a residual alert can safely be superseded.
                raise FeedError(disagreement + f"still listed after promotion to {promoted}")
            if not dissipations:
                # Only an explicit, newer all-clear for this suffix can retire
                # a residual cancellation. Missing rows are not all-clear.
                cleared_at = advisory_all_clear.get(code[-1])
                if cancelled and cleared_at is not None and cleared_at > alert.at:
                    continue
                raise FeedError(disagreement + "has no active advisory invest")
            if len(dissipations) != 1 or dissipations[0].invest.code != code:
                raise FeedError(disagreement + "has ambiguous advisory dissipation")
            if not cancelled:
                raise FeedError(disagreement + "dissipated but its formation alert is active")
            stand_down = dissipations[0]
            if stand_down.at < alert.at:
                raise FeedError(disagreement + f"is newer than {stand_down.bulletin} advisory dissipation")
            # The advisory gives a *previous* location, not a current fix.
            continue
        if len(matching) != 1:
            raise FeedError(disagreement + "matches multiple advisory invests")
        if matching[0].storm.name != "Invest " + code:
            raise FeedError(disagreement + "has a different advisory invest code")
        current = matching[0].storm.current
        # A newer advisory can update the observed fix; no position is inferred
        # between the alert and advisory. Same-time observations must agree.
        if current.at < alert.at:
            alert_time = datetime.fromtimestamp(alert.at, timezone.utc).isoformat()
            advisory_time = datetime.fromtimestamp(current.at, timezone.utc).isoformat()
            kind = matching[0].bulletin
            raise FeedError(disagreement + f"is newer than {kind} advisory fix "
                            f"({alert_time} > {advisory_time})")
        if (current.at == alert.at and
                (current.lat, current.lon) != (alert.lat, alert.lon)):
            raise FeedError(disagreement + "has a conflicting same-time position")
    # Without a formation product, the same contradiction is still ambiguous.
    if invests_by_id.keys() & dissipations_by_id.keys():
        raise FeedError("Storm JTWC identity matches both active and dissipated advisory invests")
    if any(len(entries) != 1 for entries in dissipations_by_id.values()):
        raise FeedError("Storm JTWC advisories have ambiguous advisory dissipation")
    return tuple(invest.storm for invest in advisory_invests)


def _bound_get(fetcher, timeout, max_bytes):
    def get(url, limit=max_bytes):
        response = fetcher.fetch(url, timeout=timeout, max_bytes=limit)
        if response.status != 200:
            raise FeedError("Storm source unexpectedly returned not-modified")
        return response
    return get


def _read_nhc(get):
    nhc_response = get(NHC_INDEX, 2 * 1024 * 1024)
    try:
        index = json.loads(nhc_response.body)
    except (ValueError, UnicodeError):
        raise FeedError("Storm NHC active index is invalid JSON") from None
    if not isinstance(index, dict) or not isinstance(index.get("activeStorms"), list):
        raise FeedError("Storm NHC active index lacks its storm list")
    return nhc_response, index


def _collect_nhc(get, now, nhc_response, index):
    source_times, deadlines = {}, []
    storms, nhc_times = [], []
    for item in index["activeStorms"]:
        if not isinstance(item, dict):
            raise FeedError("Storm NHC index contains an invalid entry")
        identity = str(item.get("id", "")).upper()
        if not NHC_ID.fullmatch(identity):
            raise FeedError("Storm NHC index contains an unsupported identity")
        at = _stamp(item.get("lastUpdate"))
        _fresh(at, now, 30 * 3600, "NHC advisory")
        deadlines.append(at + 30 * 3600)
        nhc_times.append(at)
        try:
            lat, lon = float(item["latitudeNumeric"]), float(item["longitudeNumeric"])
            wind = float(item["intensity"]) if item.get("intensity") is not None else None
            name = item["name"].strip()
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            raise FeedError("Storm NHC active position is invalid") from None
        current = TrackPoint(at, lat, lon)
        history = parse_nhc_best(get(NHC_ATCF + "btk/b" + identity.lower() + ".dat").body,
                                 identity, at)
        if item.get("forecastTrack") is None:
            forecast_base, forecast, forecast_status = None, (), "not_issued"
        else:
            aid = get(NHC_ATCF + "aid_public/a" + identity.lower() + ".dat.gz")
            forecast_base, forecast = parse_nhc_forecast(aid.body, identity, at)
            forecast_status = "issued"
        storms.append(Storm(identity, name, "DEP" if name.upper().startswith("INVEST") else "STO",
                            current, wind, history, forecast_base, forecast, forecast_status))
    if nhc_times:
        source_times["nhc"] = min(nhc_times)
    else:
        source_times["nhc"] = _http_stamp(nhc_response.headers.get("date"))
    _fresh(source_times["nhc"], now, 30 * 3600, "NHC index")
    deadlines.append(source_times["nhc"] + 30 * 3600)
    snapshot = StormSnapshot(tuple(storms), tuple(source_times.items()), True, min(deadlines))
    return validate_snapshot(snapshot, required_groups=PROVIDER_GROUPS["nhc"])


def _collect_jtwc(get, now, jtwc_response):
    discovered, source_times, advisory_urls = parse_jtwc_rss(jtwc_response.body)
    rss_times = source_times.copy()
    deadlines = []
    for group, at in source_times.items():
        _fresh(at, now, 12 * 3600, group + " RSS")
        deadlines.append(at + 12 * 3600)
    storms = []
    warning_codes = set()
    formation_alerts: dict[str, FormationAlert] = {}
    for product in discovered:
        if product.kind == "formation_alert":
            current, code, cancelled = _parse_jtwc_formation_product(
                get(product.warning_url).body, product.identity,
                rss_times[product.group])
            if product.identity in formation_alerts or code in warning_codes:
                raise FeedError("Storm JTWC formation alerts repeat a storm")
            _fresh(current.at, now, 30 * 3600, "JTWC formation alert")
            formation_alerts[product.identity] = FormationAlert(current, code, cancelled)
            deadlines.append(current.at + 30 * 3600)
            source_times[product.group] = min(source_times[product.group], current.at)
            continue
        if product.identity in formation_alerts:
            raise FeedError("Storm JTWC formation alert and warning repeat a storm")
        current, name, wind, forecast, warning_code = parse_jtwc_warning(
            get(product.warning_url).body, product.identity, rss_times[product.group])
        if warning_code in warning_codes:
            raise FeedError("Storm JTWC warnings repeat a storm code")
        warning_codes.add(warning_code)
        _fresh(current.at, now, 30 * 3600, "JTWC warning")
        deadlines.append(current.at + 30 * 3600)
        history = parse_jtwc_kmz(get(product.kmz_url).body, current, product.identity, name)
        storms.append(Storm(product.identity, name,
                            "DEP" if name.upper().startswith("INVEST") else "STO",
                            current, wind, history, current, forecast, "issued"))
        source_times[product.group] = min(source_times[product.group], current.at)
    advisory_codes = set()
    final_codes = set()
    advisory_invests: list[AdvisoryInvest] = []
    advisory_promotions = {}
    advisory_dissipations = []
    advisory_all_clear: dict[str, float] = {}
    for kind, (url, rss_issue) in advisory_urls.items():
        advisory = parse_advisory(get(url, 256 * 1024).body, kind, rss_issue=rss_issue)
        if (advisory.issued_at != advisory.issue_at
                and not reissue_matches_rss(advisory.issued_at, rss_issue)):
            raise FeedError("Storm JTWC " + kind.upper() + " reissue disagrees with RSS")
        _fresh_advisory(advisory, now, kind)
        deadlines.append(advisory.valid_until_at)
        for area, (_, suffixes, _, _) in zip(advisory.areas, AREAS[kind], strict=True):
            if (area.cyclone_none and area.disturbance_none
                    and max(advisory.issued_at, advisory.issue_at) <= now):
                for suffix in suffixes:
                    advisory_all_clear[suffix] = advisory.position_at
            for old_code, warning in area.promotions:
                if old_code in advisory_promotions:
                    raise FeedError("Storm JTWC advisories repeat a promoted invest code")
                advisory_promotions[old_code] = warning
            advisory_dissipations.extend(AdvisoryDissipation(invest, advisory.position_at, kind.upper())
                                         for invest in area.dissipated)
            source_times[area.group] = min(source_times[area.group], advisory.position_at)
            for code in area.warned_codes:
                if code in advisory_codes:
                    raise FeedError("Storm JTWC advisories repeat a warning code")
                advisory_codes.add(code)
            final_codes.update(area.final_codes)
        advisory_invests.extend(AdvisoryInvest(invest, kind.upper()) for invest in advisory.invests)
    # The publication heading is not necessarily an invest's basin.
    # An active or explicitly dissipated S invest in ABPW prevents an
    # otherwise empty ABIO section from supplying an S-wide all-clear.
    for invest in advisory_invests:
        advisory_all_clear.pop(invest.storm.name[-1], None)
    for dissipation in advisory_dissipations:
        advisory_all_clear.pop(dissipation.invest.code[-1], None)
    storms.extend(_reconcile_jtwc(warning_codes, advisory_codes, final_codes,
                                  formation_alerts, advisory_invests, advisory_promotions,
                                  advisory_dissipations, advisory_all_clear))
    snapshot = StormSnapshot(tuple(storms), tuple(sorted(source_times.items())), True,
                             min(deadlines))
    return validate_snapshot(snapshot, required_groups=PROVIDER_GROUPS["jtwc"])


def collect_provider(provider, fetcher, *, now, timeout=30, max_bytes=16 * 1024 * 1024):
    get = _bound_get(fetcher, timeout, max_bytes)
    if provider == "nhc":
        return _collect_nhc(get, now, *_read_nhc(get))
    if provider == "jtwc":
        return _collect_jtwc(get, now, get(JTWC_RSS, 2 * 1024 * 1024))
    raise ValueError("Unknown storm provider")


def collect_snapshot(fetcher, *, now, timeout=30, max_bytes=16 * 1024 * 1024):
    """Require proof of complete worldwide coverage for a first publication."""
    get = _bound_get(fetcher, timeout, max_bytes)
    nhc = _read_nhc(get)
    jtwc = get(JTWC_RSS, 2 * 1024 * 1024)
    providers = (
        ("nhc", _collect_nhc(get, now, *nhc)),
        ("jtwc", _collect_jtwc(get, now, jtwc)),
    )
    snapshot = StormSnapshot(tuple(storm for _, snap in providers for storm in snap.storms),
        tuple(sorted(entry for _, snap in providers for entry in snap.source_times)),
        True, min(snap.valid_until_at for _, snap in providers), providers)
    return validate_snapshot(snapshot, required_groups=REQUIRED_GROUPS)
