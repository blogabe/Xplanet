"""Strict adapters for official NHC and JTWC worldwide active-storm products.

NHC supplies AL/EP/CP current positions plus ATCF best and official forecasts.
JTWC RSS discovers WP/Indian/Southern warning text and KMZ best-track history.
Each agency must prove its own coverage before contributing to the layer.
"""
from dataclasses import dataclass, replace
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
from .storm_advisory import parse_advisory
from .storm_time import nearest_report_time, storm_season
from .storm_model import (ForecastPoint, Storm, StormSnapshot, TrackPoint,
                          validate_snapshot)

NHC_INDEX = "https://www.nhc.noaa.gov/CurrentStorms.json"
JTWC_RSS = "https://www.metoc.navy.mil/jtwc/rss/jtwc.rss"
JTWC_RSS2_NAMESPACE = "http://backend.userland.com/rss2"
NHC_ATCF = "https://ftp.nhc.noaa.gov/atcf/"
JTWC_ADVISORY = "https://www.metoc.navy.mil/jtwc/products/{}web.txt"
PROVIDER_GROUPS = {"nhc": frozenset({"nhc"}),
                   "jtwc": frozenset({"jtwc_west", "jtwc_indian", "jtwc_south"}),
                   "invests": frozenset({"jtwc_abpw", "jtwc_abio"})}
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
        self.links = []
        self.text = []
        self._href = None
        self._label = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._label = []

    def handle_data(self, data):
        self.text.append(data)
        if self._href is not None:
            self._label.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, "".join(self._label).strip()))
            self._href = None
            self._label = []


def _jtwc_url(url):
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise FeedError("Storm RSS linked an invalid JTWC product URL") from None
    if (parsed.scheme != "https" or parsed.hostname != "www.metoc.navy.mil"
            or port is not None or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment
            or not re.fullmatch(r"/jtwc/products/[A-Za-z0-9_.-]+", parsed.path)):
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
    for item in root.findall("./channel/item", namespaces):
        title = item.findtext("title", "", namespaces).strip()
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
            # Do not silently lose a warning when the filename or the human
            # text of its link changes. Known graphics/data links are not
            # warning text or forecast track products.
            warning_text = bool(re.search(r"(?:warning|tcfa).*text", label, re.I))
            auxiliary = ((label == "Prognostic Reasoning" and re.fullmatch(r"(?:wp|io|sh)[0-9]{4}prog\.txt", name))
                         or (label == "Satellite Fix Bulletin" and re.fullmatch(r"(?:wp|io|sh)[0-9]{4}fix\.txt", name)))
            if auxiliary:
                continue
            if name.endswith(".txt") or name.endswith(".kmz") or warning_text:
                if name in product_links:
                    raise FeedError("Storm JTWC RSS repeats a product link")
                product_links[name] = (url, label)
        products = []
        for filename, (url, label) in product_links.items():
            match = JTWC_FILE.fullmatch(filename)
            if not match:
                if filename.endswith(".txt") or re.search(r"(?:warning|tcfa).*text", label, re.I):
                    raise FeedError("Storm JTWC RSS has an unfamiliar product link")
                if re.fullmatch(r"(?:wp|io|sh)[0-9]{4}\.kmz", filename) and (
                        filename[:-4] + "web.txt" not in product_links):
                    raise FeedError("Storm JTWC RSS contains a track without a recognized product")
                continue
            prefix, number, year = match.groups()
            if (category == "north" and prefix not in {"wp", "io"}
                    or category == "south" and prefix != "sh"):
                raise FeedError("Storm JTWC RSS product is in the wrong region")
            basename = filename[:-7]
            kmz_name = basename + ".kmz"
            if label == "TC Warning Text":
                kind = "warning"
                if not 0 < int(number) < 90:
                    raise FeedError("Storm JTWC RSS warning has an invalid cyclone number")
                if kmz_name not in product_links:
                    raise FeedError("Storm JTWC RSS warning lacks a KMZ track")
            elif label == "TCFA Text":
                # An explicitly labeled alert is not a numbered warning;
                # JTWC can reuse a numbered identity for a dissipated cyclone.
                if int(number) == 0:
                    raise FeedError("Storm JTWC RSS formation alert has an invalid invest number")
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
        empty_text = " ".join(" ".join(links.text).lower().split()).removesuffix(".")
        known_empty = {"no current tropical cyclone warnings", "no active tropical systems"}
        if category == "north":
            known_empty.add("no current tropical cyclone warnings. * includes bay of bengal and arabian sea")
        if not products and empty_text not in known_empty:
            raise FeedError("Storm JTWC RSS does not confirm an empty region")
        items[category] = (date, products)
    if set(items) != {"north", "south"}:
        raise FeedError("Storm JTWC RSS lacks worldwide coverage categories")
    north_at, north = items["north"]
    south_at, south = items["south"]
    return (tuple(north + south),
            {"jtwc_west": north_at, "jtwc_indian": north_at,
             "jtwc_south": south_at})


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


def _collect_jtwc(get, now):
    """Only numbered warnings belong to the RSS lane."""
    products, source_times = parse_jtwc_rss(get(JTWC_RSS, 2 * 1024 * 1024).body)
    rss_times = source_times.copy()
    deadlines = []
    for group, at in rss_times.items():
        _fresh(at, now, 12 * 3600, group + " RSS")
        deadlines.append(at + 12 * 3600)
    storms, codes = [], set()
    for product in products:
        if product.kind == "formation_alert":
            continue  # A known alert link is coverage, never a requested product.
        current, name, wind, forecast, code = parse_jtwc_warning(
            get(product.warning_url).body, product.identity, rss_times[product.group])
        if code in codes:
            raise FeedError("Storm JTWC warnings repeat a storm code")
        codes.add(code)
        _fresh(current.at, now, 30 * 3600, "JTWC warning")
        deadlines.append(current.at + 30 * 3600)
        history = parse_jtwc_kmz(get(product.kmz_url).body, current, product.identity, name)
        storms.append(Storm(product.identity, name, "STO", current, wind, history,
                            current, forecast, "issued"))
        source_times[product.group] = min(source_times[product.group], current.at)
    snapshot = StormSnapshot(tuple(storms), tuple(sorted(source_times.items())), True,
                             min(deadlines))
    return validate_snapshot(snapshot, required_groups=PROVIDER_GROUPS["jtwc"])


def _collect_invests(get, now):
    """Both fixed bulletins must be readable before replacing an invest lane."""
    by_kind = {kind: parse_advisory(get(JTWC_ADVISORY.format(kind), 256 * 1024).body,
                                   kind, now=now) for kind in ("abpw", "abio")}
    abpw, abio = by_kind.values()
    conflicts = abpw.identities & abio.identities
    gaps = tuple(g for advisory in by_kind.values() for g in advisory.gaps)
    gaps += tuple((identity, "advisories disagree about this invest", "")
                  for identity in sorted(conflicts))
    snapshot = StormSnapshot(
        tuple(storm for advisory in by_kind.values() for storm in advisory.invests
              if storm.id not in conflicts),
        tuple(("jtwc_" + kind, advisory.issued_at) for kind, advisory in by_kind.items()),
        True, min(a.valid_until_at for a in by_kind.values()),
        gaps=gaps, listed=abpw.listed | abio.listed, final=abpw.final | abio.final)
    return validate_snapshot(snapshot, required_groups=PROVIDER_GROUPS["invests"])


def cyclone_gaps(warnings, invests):
    active = {storm.id[:4] for storm in warnings.storms}
    overlap = {storm.id for storm in warnings.storms} & {storm.id for storm in invests.storms}
    return (tuple((code, "listed in bulletin but not warning feed", "")
                  for code in sorted(invests.listed - invests.final - active))
            + tuple((code, "warning not listed in significant bulletin", "")
                    for code in sorted(active - invests.listed))
            + tuple((identity, "numbered warning takes precedence over invest", "")
                    for identity in sorted(overlap)))


def collect_provider(provider, fetcher, *, now, timeout=30, max_bytes=16 * 1024 * 1024):
    get = _bound_get(fetcher, timeout, max_bytes)
    if provider == "nhc":
        return _collect_nhc(get, now, *_read_nhc(get))
    if provider == "jtwc":
        return _collect_jtwc(get, now)
    if provider == "invests":
        return _collect_invests(get, now)
    raise ValueError("Unknown storm provider")


def collect_snapshot(fetcher, *, now, timeout=30, max_bytes=16 * 1024 * 1024):
    """Collect a worldwide fixture/diagnostic snapshot, preserving gaps.

    Publication uses independent lanes so a failed request cannot stop the
    other two. Callers that require the complete packet can use this helper.
    """
    providers = tuple((name, collect_provider(name, fetcher, now=now, timeout=timeout,
                      max_bytes=max_bytes)) for name in PROVIDER_GROUPS)
    parts = dict(providers)
    overlap = {s.id for s in parts["jtwc"].storms} & {s.id for s in parts["invests"].storms}
    gaps = parts["invests"].gaps + cyclone_gaps(parts["jtwc"], parts["invests"])
    if overlap:
        parts["invests"] = replace(parts["invests"], storms=tuple(
            s for s in parts["invests"].storms if s.id not in overlap))
        providers = tuple(parts.items())
    snapshot = StormSnapshot(tuple(s for _, p in providers for s in p.storms),
                             tuple(sorted(t for _, p in providers for t in p.source_times)),
                             True, min(p.valid_until_at for _, p in providers), providers,
                             gaps=gaps)
    return validate_snapshot(snapshot, required_groups=REQUIRED_GROUPS)
