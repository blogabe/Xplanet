#!/usr/bin/env python3
"""Render the curated TOML catalog as native Xplanet marker records, offline."""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1] / "config" / "planetary-markers"
BODY_SIGN = {"moon": "east", "mars": "west", "titan": "west", "venus": "east"}
PACKS = {
    "moon": ("mission-sites", "landmarks"),
    "mars": ("mission-sites", "landmarks"),
    "titan": ("mission-sites",),
    "venus": ("mission-sites",),
}
STYLE = {
    "mission-sites": ("0xFFC76E", 4),
    "landmarks": ("0x91E6EF", 3),
}
DECIMAL = re.compile(r"-?[0-9]{1,3}(?:\.[0-9]{1,6})?")
ALIGN = {"left", "right", "above", "below"}


def number(value, maximum):
    if not isinstance(value, str) or not DECIMAL.fullmatch(value):
        raise ValueError(f"invalid coordinate: {value!r}")
    point = Decimal(value)
    if not -maximum <= point <= maximum:
        raise ValueError(f"coordinate out of range: {value!r}")
    return point


def show(point):
    return format(point.normalize(), "f") if point else "0"


def native_longitude(source, source_sign, body):
    if source_sign not in {"east", "west"} or body not in BODY_SIGN:
        raise ValueError("unknown longitude convention")
    native = source if source_sign == BODY_SIGN[body] else -source
    if native >= 180:
        native -= 360
    elif native < -180:
        native += 360
    return native


def record(row, body, layer, positive, sources):
    if set(row) != {"lat", "lon", "label", "source", "align"}:
        raise ValueError("incomplete or unknown row fields")
    label = row["label"]
    if (
        not isinstance(label, str)
        or not label
        or label != label.strip()
        or any(not c.isprintable() or c in '"\\%' for c in label)
        or len(label.encode("utf-8")) > 80
    ):
        raise ValueError(f"invalid label: {label!r}")
    if row["align"] not in ALIGN or row["source"] not in sources:
        raise ValueError("invalid label alignment or unknown source")
    lat = show(number(row["lat"], 90))
    lon = show(native_longitude(number(row["lon"], 360), positive, body))
    color, size = STYLE[layer]
    return (
        f'{lat} {lon} "{label}" color={color} symbolsize={size} '
        f'fontsize=14 align={row["align"]}\n'
    )


def generate(catalog):
    if set(catalog) != {"schema_version", "catalog_version", "as_of", "sources", *PACKS}:
        raise ValueError("unknown or missing catalog fields")
    version = catalog["catalog_version"]
    as_of = catalog["as_of"]
    if catalog["schema_version"] != 1 or type(version) is not int or version < 1 or type(as_of) is not date:
        raise ValueError("unknown schema or invalid catalog version or date")
    sources = catalog["sources"]
    if any(
        not isinstance(url, str)
        or not url.isprintable()
        or urlsplit(url).scheme != "https"
        or not urlsplit(url).hostname
        for url in sources.values()
    ):
        raise ValueError("sources must be HTTPS URLs")

    result = {}
    for body, layers in PACKS.items():
        if set(catalog[body]) != set(layers):
            raise ValueError(f"unexpected layer set for {body}")
        for name in layers:
            layer = catalog[body][name]
            if set(layer) != {"positive", "rows"} or layer["positive"] not in {"east", "west"}:
                raise ValueError(f"invalid layer metadata: {body}/{name}")
            rows = layer["rows"]
            if not 1 <= len(rows) <= 24:
                raise ValueError(f"expected 1–24 curated points: {body}/{name}")
            label_set = set()
            text = (
                f"# {body.title()} {name.replace('-', ' ')} | catalog v{version} ({as_of})\n"
                f"# Signed degrees north and {BODY_SIGN[body]}; {body} only.\n"
                "# Generated from catalog.toml; see docs/planetary-markers.md for provenance.\n"
            )
            for item in rows:
                line = record(item, body, name, layer["positive"], sources)
                if item["label"] in label_set:
                    raise ValueError(f'duplicate label: {item["label"]}')
                label_set.add(item["label"])
                text += (
                    f'# {item["source"]}: {sources[item["source"]]} '
                    f'(source N/{layer["positive"]}: {item["lat"]}, {item["lon"]})\n'
                    + line
                )
            result[Path(body) / f"{name}.markers"] = text.encode("utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="regenerate checked-in layer files")
    args = parser.parse_args()
    with (ROOT / "catalog.toml").open("rb") as file:
        outputs = generate(tomllib.load(file))
    different = []
    for relative, content in outputs.items():
        path = ROOT / relative
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError(f"refusing linked layer path: {relative}")
        if args.write:
            path.write_bytes(content)
        elif not path.is_file() or path.read_bytes() != content:
            different.append(str(relative))
    if different:
        parser.exit(1, "out of date: " + ", ".join(different) + "\n")
    print(f"{len(outputs)} planetary marker files {'generated' if args.write else 'verified'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
