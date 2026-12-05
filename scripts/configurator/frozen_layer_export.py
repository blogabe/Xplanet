"""Export explicitly selected saved Earth observations without editing a scene."""

import argparse
from dataclasses import dataclass
import hashlib
from pathlib import Path
import sys
import time

from totalmarker.config import load_bytes
from totalmarker.errors import TotalMarkerError
from totalmarker.layer_inventory import SCHEMA, VERSION, inspect
from totalmarker.paths import RootFS

from .cloud_capture import CaptureError, CaptureRace, json_bytes, publication_pending, read_stable
from .fileio import native_error, new_directory
from .observation_capture import FrozenObservations, META_FILE, TEXT_LIMIT, capture_existing, names

INVENTORY = "layer-inventory.json"
CONFIG_LIMIT = 1024 * 1024
SUPPORTED = {"quake": "markers", "storm": "marker-arcs", "volcano": "markers"}


@dataclass(frozen=True, repr=False)
class FrozenSelection:
    observations: FrozenObservations
    inventory: bytes

    def files(self):
        """Existing capture and inventory contracts, with the index written last."""
        files = self.observations.files()
        manifest = files.pop(META_FILE)
        return (*sorted(files.items()), (META_FILE, manifest), (INVENTORY, self.inventory))


def _rows(inventory, selection, *, allow_stale):
    if inventory["schema"] != SCHEMA or inventory["version"] != VERSION:
        raise CaptureError("Unsupported saved layer inventory version.")
    by_id = {row["id"]: row for row in inventory["layers"]}
    result = []
    for layer in selection:
        row = by_id[layer]
        if (
            not row["enabled"]
            or row["body"] != "earth"
            or row["kind"] != SUPPORTED[layer]
            or row["availability"] not in {"verified", "valid-empty"}
        ):
            raise CaptureError(f"{layer}: no eligible verified saved publication.")
        if row["freshness"] == "stale" and not allow_stale:
            raise CaptureError(
                f"{layer}: saved publication is stale; use --allow-stale to keep it."
            )
        if row["freshness"] not in {"current", "stale", "unknown"}:
            raise CaptureError(f"{layer}: saved publication has invalid freshness.")
        roles = ("markers", "arcs") if layer == "storm" else ("markers",)
        if tuple(asset["role"] for asset in row["assets"]) != roles or any(
            asset["verification"] != "verified" or asset["path"] is None for asset in row["assets"]
        ):
            raise CaptureError(f"{layer}: saved assets are not fully verified.")
        result.append(row)
    return result


def capture_selection(
    root, selection, config="config/totalmarker.toml", *, now=None, allow_stale=False
):
    """Return an offline frozen snapshot and original inventory facts for selected layers."""
    selection = tuple(selection)
    if (
        not selection
        or len(set(selection)) != len(selection)
        or not set(selection) <= SUPPORTED.keys()
    ):
        raise CaptureError("Choose explicit, distinct layers: quake, storm and/or volcano.")
    selection = sorted(selection)
    if not Path(root).is_absolute():
        raise CaptureError("Choose an absolute saved TotalMarker root.")
    now = time.time() if now is None else now
    try:
        fs = RootFS(root)
        initial_config = read_stable(fs, config, CONFIG_LIMIT)
        settings = load_bytes(fs, initial_config, config)
        first = inspect(fs.root, settings, now=now)
        rows = _rows(first, selection, allow_stale=allow_stale)
        # The adapter independently verifies recorded hashes, validates and
        # normalizes native syntax, and checks the producer's shared journals.
        captured = capture_existing(fs.root, selection, config, now=now)
        files = dict(captured.payload)
        facts = captured.metadata["products"]
        if any(names(layer)[2] in files for layer in selection):
            raise CaptureError(
                "Nested marker images are not verified by this inventory; export refused."
            )
        for row in rows:
            layer = row["id"]
            for asset, key in zip(
                row["assets"], ("source_marker_sha256", "source_arc_sha256"), strict=False
            ):
                target = fs.resolve(asset["path"], write=True, follow_symlinks=False)
                data = read_stable(fs, target, TEXT_LIMIT)
                if asset["sha256"] != facts[layer][key] or (
                    len(data) != asset["bytes"]
                    or hashlib.sha256(data).hexdigest() != asset["sha256"]
                ):
                    raise CaptureRace("Saved bytes changed across inventory and capture.")
            marker, arc, _icon = names(layer)
            if row["availability"] == "valid-empty" and any(
                len(files[name].splitlines()) > 1 for name in (marker, arc) if name in files
            ):
                raise CaptureError(f"{layer}: zero count disagrees with saved geometry.")
        final = inspect(fs.root, settings, now=now)
        if (
            [row for row in final["layers"] if row["id"] in selection]
            != [row for row in first["layers"] if row["id"] in selection]
            or initial_config != read_stable(fs, config, CONFIG_LIMIT)
            or publication_pending(fs, settings)
        ):
            raise CaptureRace(
                "Saved config or publication changed during export; retry explicitly."
            )
    except TotalMarkerError:
        raise CaptureError("Saved TotalMarker inputs could not be inspected safely.") from None
    # Preserve the existing inventory contract without exporting operational
    # producer filenames. Relative staged names/hashes live in observations.json.
    for row in rows:
        for asset in row["assets"]:
            asset["path"] = None
    return FrozenSelection(captured, json_bytes({**first, "layers": rows}))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--config", default="config/totalmarker.toml")
    parser.add_argument("--layer", choices=sorted(SUPPORTED), action="append", required=True)
    parser.add_argument(
        "--output", required=True, type=Path, help="New absolute directory outside the source root"
    )
    parser.add_argument(
        "--at",
        type=int,
        metavar="UNIX_SECONDS",
        help="Controlled freshness time; not historical lookup",
    )
    parser.add_argument(
        "--allow-stale",
        action="store_true",
        help="Preserve verified stale bytes and their stale status",
    )
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        if args.output.resolve().is_relative_to(root):
            raise CaptureError("Export must be outside the TotalMarker source root.")
        selection = capture_selection(
            args.root, args.layer, args.config, now=args.at, allow_stale=args.allow_stale
        )
        new_directory(args.output, selection.files())
    except (CaptureError, OSError, ValueError) as exc:
        print(f"Frozen layer export: {native_error(exc)}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
