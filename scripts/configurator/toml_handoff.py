"""Review and explicitly select a native v2 scene without changing any service."""

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import uuid

from .handoff import digest, real_path
from .selection import prepare_state, read_file, UncertainSelection
from .scene_features import check_local_renderer
from .native_dependencies import (
    CAPABILITY as NATIVE_DEPENDENCIES,
    Inspector,
    ENTRY_LIMIT,
    TOTAL_LIMIT,
)
from .resources import verified_identity

SELECTOR = "desktop-v2.scene"
RECEIPT_LIMIT = 16 * 1024
HANDOFF_CAPABILITY = "handoff.native_dependencies.v2"
MODES = ("config/xplanet.toml", "config/launcher.toml")
HASH = re.compile(r"[0-9a-f]{64}")
INSPECT_SELECTION = "./scripts/xplanet.sh config --show-toml-selection"


def clock_summary(text):
    """Reviewed snapshots use a fixed clock; the native review validates its UTC."""
    clock = tomllib.loads(text).get("clock")
    if clock is None:
        raise ValueError(
            "Desktop Apply requires Fixed UTC. To use a live clock, configure this scene "
            "as the custom desktop scene with [desktop].live = true instead."
        )
    utc = clock.get("utc") if isinstance(clock, dict) else None
    if not isinstance(utc, str):
        raise ValueError("Desktop Apply requires a valid clock.utc timestamp. Use Camera & time.")
    return f"Fixed UTC: {utc}"


def scene_path(root, name):
    scene = real_path(root / name)
    if (
        scene.suffix != ".toml"
        or scene != scene.resolve(strict=True)
        or not scene.is_relative_to(root)
        or scene.is_relative_to(root / ".state")
        or scene == root / "config/launcher.toml"
    ):
        raise ValueError(
            "Choose a regular TOML scene in this checkout, not launcher policy or state."
        )
    return scene


def current_renderer(root):
    command = [str(root / "scripts/xplanet.sh"), "--v2-renderer-path"]
    completed = subprocess.run(command, capture_output=True, text=True, cwd=root, timeout=20)
    if completed.returncode != 0:
        raise ValueError(
            "Could not resolve the configured v2 renderer: " + completed.stderr.strip()
        )
    return real_path(Path(completed.stdout.removesuffix("\n")).resolve(strict=True))


def require_mode(root):
    if not any(os.path.lexists(root / name) for name in MODES):
        raise ValueError("This checkout has not opted into v2 TOML scenes.")
    if os.path.lexists(root / "config/desktop.scene"):
        raise ValueError(
            "Clear the legacy Configurator selection (config/desktop.scene) first. "
            "Run ./scripts/xplanet.sh config --show-selection, then "
            "./scripts/xplanet.sh config --use-legacy --expect-selected CURRENT_ID "
            "with the displayed ID. If inspection fails, see docs/launcher-config-migration.md."
        )


def read_record(raw):
    """Read display metadata only; native verification is authoritative."""
    try:
        value = json.loads(raw)
        if (
            not isinstance(value, dict)
            or type(value.get("schema")) is not int
            or value["schema"] not in (2, 3, 4)
            or not isinstance(value["scene"], str)
            or not isinstance(value["renderer"], str)
            or not HASH.fullmatch(value["source"]["sha256"])
        ):
            raise ValueError
        if value["schema"] == 4:
            stamp = value.get("dependencies")
            if (
                not isinstance(stamp, dict)
                or set(stamp) != {"schema_version", "count", "total_bytes", "sha256"}
                or type(stamp["schema_version"]) is not int
                or stamp["schema_version"] != 1
                or type(stamp["count"]) is not int
                or not 0 <= stamp["count"] <= ENTRY_LIMIT
                or type(stamp["total_bytes"]) is not int
                or not 0 <= stamp["total_bytes"] <= TOTAL_LIMIT
                or not isinstance(stamp["sha256"], str)
                or not HASH.fullmatch(stamp["sha256"])
            ):
                raise ValueError
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise ValueError(
            "Invalid TOML handoff receipt; review and explicitly Apply again."
        ) from exc
    return value


def selected(root):
    path = real_path(root / "config" / SELECTOR)
    try:
        raw, identity = read_file(path, RECEIPT_LIMIT)
    except FileNotFoundError:
        if os.path.lexists(path):
            raise
        return None, None
    # Read old bytes for compare-and-swap so explicit Apply can replace them.
    return raw, identity


def selection_id(raw):
    return "custom" if raw is None else digest(raw)


def receipt_summary(value):
    if value["schema"] == 4:
        return (
            "Fixed-file review: every file the scene uses is checked. "
            "If one changes, the desktop needs a new review."
        )
    return (
        "The scene, renderer and SPICE kernels are checked. Maps, markers and other files "
        "stay live: later changes appear without a new review and are not checked."
    )


def native(operation, root, binary, *args, raw=None, protocol=None):
    # Apply uses v1, whose map and data files stay live. Only an explicit
    # fixed-file review uses v2. Verification follows the exact receipt schema
    # and never downgrades a stale schema-4 receipt.
    if protocol is None:
        receipt = raw
        if operation == "verify" and receipt is None:
            receipt, _ = selected(root)
        protocol = 2 if receipt is not None and read_record(receipt)["schema"] == 4 else 1
    if protocol not in (1, 2):
        raise ValueError("Invalid native desktop receipt protocol.")
    completed = subprocess.run(
        [str(binary), f"--toml-handoff-v{protocol}", operation, str(root), *args],
        input=raw if raw is not None else b"",
        capture_output=True,
        timeout=30,
        cwd=root,
    )
    if completed.returncode:
        raise ValueError(
            completed.stderr.decode("utf-8", errors="replace").strip()
            or "Native TOML receipt command failed; use the matching xplanet2 build."
        )
    return completed.stdout


def verify(root, raw, binary):
    value = read_record(raw)
    path = native("verify-review", root, binary, raw=raw)
    scene = scene_path(root, value["scene"])
    if path != (str(scene) + "\n").encode():
        raise ValueError("Native TOML receipt did not return its reviewed scene.")
    return value, scene


def _maybe_static_inspector(binary):
    from .binary_diagnostics import probe

    capabilities = asyncio.run(probe(binary, machine_only=True))
    if capabilities is not None and HANDOFF_CAPABILITY in capabilities.scene_features:
        if NATIVE_DEPENDENCIES not in capabilities.scene_features:
            raise ValueError(
                "Renderer advertises native handoff v2 without dependency inventory support."
            )
        inspector = Inspector(binary)
        if HANDOFF_CAPABILITY not in inspector.features:
            raise ValueError(
                "Renderer capability changed during native handoff negotiation; retry."
            )
        return inspector
    return None


def _reject_mutable_dependencies(root, report):
    """Fixed review is exact bytes, never permission to track live producers."""
    from .replay_bundle import is_live_asset
    from totalmarker.config import load_bytes, QUAKE_CLUSTER_MARKER, QUAKE_CLUSTER_IMAGES
    from totalmarker.paths import RootFS, OUTPUT_PREFIXES
    from totalmarker.errors import TotalMarkerError
    from totalmarker.aurora_status import DIR as AURORA_RUNTIME

    paths = {}
    defaults = {
        "markers/meteor",
        "arcs/meteor",
        QUAKE_CLUSTER_MARKER,
        QUAKE_CLUSTER_IMAGES,
        AURORA_RUNTIME,
    }

    def refusal(path, reason):
        raise ValueError(
            f"{reason}: {path}. Archive the input at a new dated path or use the custom live scene."
        )

    for row in report["entries"]:
        if row["scope"] != "project":
            continue
        logical = row["path"]
        target = row.get("resolved_path", logical)
        if logical.casefold() == "images/earth.png" and target != logical:
            refusal(logical, "A managed map alias cannot be statically reviewed")
        paths.setdefault(logical, logical)
        paths.setdefault(target, logical)
    for path, logical in paths.items():
        folded = path.casefold()
        if is_live_asset(path) or any(
            folded == prefix.casefold()
            or any(folded.startswith(prefix.casefold() + sep) for sep in ("/", ".", "-", "_"))
            for prefix in defaults
        ):
            refusal(
                logical if logical == path else f"{logical} -> {path}",
                "A managed producer dependency cannot be statically reviewed",
            )
    # Use the producer's existing output parser, not a second config grammar.
    # Only paths inside its allowed write areas warrant reading its config;
    # unrelated ephemerides/fonts must not be blocked by unused producer state.
    if not any(
        tuple(part.casefold() for part in Path(path).parts)[: len(prefix)] == prefix
        for path in paths
        for prefix in OUTPUT_PREFIXES
    ):
        return
    config = root / "config/totalmarker.toml"
    if not os.path.lexists(config):
        return
    try:
        fs = RootFS(root)
        raw, _ = read_file(config, 1024 * 1024)
        settings = load_bytes(fs, raw, "config/totalmarker.toml")
        outputs = (
            settings.image,
            settings.labels,
            settings.compact_labels,
            settings.quake.marker,
            settings.storm.marker,
            settings.storm.arc,
            settings.volcano.marker,
            settings.norad.satellite,
            settings.norad.satellite + ".tle",
            settings.norad.satellite + ".omm.csv",
            settings.eclipse.marker,
            settings.eclipse.arc,
            settings.santa.marker,
            settings.meteor.marker,
            settings.meteor.arc,
        )
        resolved = set()
        for path in outputs:
            if path:
                logical = Path(path) if Path(path).is_absolute() else root / path
                resolved.add(logical.relative_to(root).as_posix().casefold())
                resolved.add(fs.resolve(path, write=True).relative_to(root).as_posix().casefold())
    except (OSError, ValueError, TotalMarkerError) as exc:
        raise ValueError(
            "Cannot establish static review while the local TotalMarker output configuration is unavailable or invalid."
        ) from exc
    for path, logical in paths.items():
        if path.casefold() in resolved:
            refusal(
                logical if logical == path else f"{logical} -> {path}",
                "A configured TotalMarker output cannot be statically reviewed",
            )


def _static_report(inspector, root, scene, source, source_identity, value=None):
    report = inspector.inventory(scene, root, source, expected_identity=source_identity)
    _reject_mutable_dependencies(root, report)
    if value is not None:
        stamp = {key: report[key] for key in ("schema_version", "count", "total_bytes", "sha256")}
        if value["schema"] != 4 or value["dependencies"] != stamp:
            raise ValueError(
                "Native receipt does not bind the exact current dependency inventory; review again."
            )
    return report


async def build_review(root, scene, *, fixed_files=False):
    """Review a scene for the desktop; its map and data files stay live by default.

    ``fixed_files`` binds every dependency instead, and refuses changing files.
    """

    def review():
        binary = current_renderer(root)
        source, source_identity = read_file(scene, 1024 * 1024)
        capability_identity = check_local_renderer(source, scene, binary)
        inspector = _maybe_static_inspector(binary) if fixed_files else None
        if fixed_files and inspector is None:
            raise ValueError(
                "The selected renderer cannot make a fixed-file review. "
                "Review without --fixed-files, or select a newer renderer."
            )
        if inspector is None:
            capability_identity = check_local_renderer(source, scene, binary, root=root)
        before = (
            _static_report(inspector, root, scene, source, source_identity)
            if inspector is not None
            else None
        )
        receipt = native(
            "review",
            root,
            binary,
            scene.relative_to(root).as_posix(),
            protocol=2 if inspector is not None else 1,
        )
        value, _ = verify(root, receipt, current_renderer(root))
        if value["source"]["sha256"] != digest(source):
            raise ValueError("Scene changed during capability review; review again.")
        if (value["schema"] == 4) != (inspector is not None):
            raise ValueError(
                "Renderer returned a receipt that does not match the negotiated handoff protocol."
            )
        if (
            inspector is not None
            and _static_report(inspector, root, scene, source, source_identity, value) != before
        ):
            raise ValueError("Native dependencies changed during review; review again.")
        if capability_identity is not None:
            verified_identity(binary, *capability_identity)
        return receipt

    # A cancelled UI review may finish its read-only subprocess; publishing
    # still requires a separate explicit Apply.
    return await asyncio.to_thread(review)


@contextmanager
def pending(directory, raw):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    name = ".toml-handoff-" + uuid.uuid4().hex
    held = None
    try:
        held = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        with os.fdopen(os.dup(held), "wb") as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        yield fd, name
    finally:
        if held is not None:
            try:
                current = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if os.path.samestat(current, os.fstat(held)):
                    os.unlink(name, dir_fd=fd)
            except FileNotFoundError:
                pass
            os.close(held)
        os.close(fd)


def export(destination, raw):
    destination = real_path(destination)
    with pending(destination.parent, raw) as (fd, name):
        os.link(name, destination.name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        os.fsync(fd)


def switch(root, raw, expected):
    # The confirmation callback is synchronous: publication must resolve before
    # the editor can accept another operation. The native inspector has its
    # own bounded async subprocess loop; do not nest it in Textual's loop.
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _switch(root, raw, expected)
    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(_switch, root, raw, expected).result()


def _switch(root, raw, expected):
    prepare_state(root)
    lock = root / ".state/xplanet/toml-selection.lock.d"
    try:
        lock.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise ValueError(
            "Another TOML selection may be in progress. Run "
            f"{INSPECT_SELECTION}. If no Apply or selection command is running, "
            "see docs/configurator/declarative-scenes.md (selection lock recovery)."
        ) from exc
    identity = lock.lstat()
    publication_started = False
    try:
        before = selected(root)
        if selection_id(before[0]) != expected:
            raise ValueError("Selection differs from --expect-selected; inspect and review again.")
        inspector = report = None
        if raw is not None:
            require_mode(root)
            binary = current_renderer(root)
            value, reviewed_scene = verify(root, raw, binary)
            source, source_identity = read_file(reviewed_scene, 1024 * 1024)
            if value["source"]["sha256"] != digest(source):
                raise ValueError("Scene changed before selection; review again.")
            if value["schema"] == 4:
                inspector = _maybe_static_inspector(binary)
                if inspector is None:
                    raise ValueError(
                        "Renderer no longer advertises native handoff v2; retry or review again."
                    )
                report = _static_report(
                    inspector, root, reviewed_scene, source, source_identity, value
                )
            else:
                check_local_renderer(source, reviewed_scene, binary, root=root)
        if raw == before[0]:
            return
        with pending(root / "config", raw or b"") as (fd, name):
            if selected(root) != before or not os.path.samestat(
                os.fstat(fd), (root / "config").lstat()
            ):
                raise ValueError("Selection or config directory changed before publication.")
            if inspector is not None:
                current = current_renderer(root)
                if current != inspector.binary:
                    raise ValueError("Selected renderer changed before static receipt publication.")
                verify(root, raw, current)
                if (
                    _static_report(inspector, root, reviewed_scene, source, source_identity, value)
                    != report
                ):
                    raise ValueError("Native dependencies changed before selection publication.")
            publication_started = True
            if raw is None:
                os.unlink(SELECTOR, dir_fd=fd)
            elif before[0] is None:
                os.link(name, SELECTOR, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            else:
                os.replace(name, SELECTOR, src_dir_fd=fd, dst_dir_fd=fd)
            os.fsync(fd)
            if selected(root)[0] != raw or not os.path.samestat(
                os.fstat(fd), (root / "config").lstat()
            ):
                raise ValueError("Selection or config directory changed after publication.")
            if inspector is not None:
                current = current_renderer(root)
                if (
                    current != inspector.binary
                    or native("verify", root, current) != (str(reviewed_scene) + "\n").encode()
                ):
                    raise ValueError("Published static native selection did not verify.")
                if (
                    _static_report(inspector, root, reviewed_scene, source, source_identity, value)
                    != report
                    or selected(root)[0] != raw
                ):
                    raise ValueError("Published static receipt or dependencies changed.")
    except BaseException as exc:
        if publication_started:
            raise UncertainSelection(
                f"Selection publication was attempted. Run {INSPECT_SELECTION} before retrying."
            ) from exc
        raise
    finally:
        try:
            if os.path.samestat(lock.lstat(), identity):
                lock.rmdir()
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    commands = parser.add_mutually_exclusive_group(required=True)
    commands.add_argument("--review-toml-handoff", type=Path, metavar="SCENE.toml")
    commands.add_argument("--select-toml-handoff", type=Path, metavar="RECEIPT.json")
    commands.add_argument("--use-custom-toml", action="store_true")
    commands.add_argument("--show-toml-selection", action="store_true")
    parser.add_argument("--receipt", type=Path, metavar="NEW.json")
    parser.add_argument(
        "--fixed-files",
        action="store_true",
        help="also bind every map and data file, and refuse files that change",
    )
    parser.add_argument("--expect-selected", metavar="custom_OR_REVIEW_ID")
    args = parser.parse_args()
    if bool(args.receipt) != bool(args.review_toml_handoff):
        parser.error("Review requires --receipt NEW.json; other commands do not accept it.")
    if args.fixed_files and not args.review_toml_handoff:
        parser.error("--fixed-files is only for --review-toml-handoff.")
    if bool(args.expect_selected) != bool(args.select_toml_handoff or args.use_custom_toml):
        parser.error("Changing the selection requires --expect-selected custom or the current ID.")
    try:
        root = real_path(args.root)
        if root != root.resolve(strict=True) or not root.is_dir():
            raise ValueError("Choose a real checkout directory.")
        if args.review_toml_handoff:
            require_mode(root)
            scene = scene_path(root, args.review_toml_handoff.absolute())
            receipt = asyncio.run(build_review(root, scene, fixed_files=args.fixed_files))
            export(args.receipt.absolute(), receipt)
            print(
                f"TOML review {selection_id(receipt)}: {scene.relative_to(root)}. Nothing selected."
            )
            print(receipt_summary(read_record(receipt)))
        elif args.select_toml_handoff or args.use_custom_toml:
            receipt = (
                read_file(real_path(args.select_toml_handoff.absolute()), RECEIPT_LIMIT)[0]
                if args.select_toml_handoff
                else None
            )
            switch(root, receipt, args.expect_selected)
            print(f"Desktop selection: {selection_id(receipt)}. Running display unchanged.")
            if receipt is not None:
                print(receipt_summary(read_record(receipt)))
        elif args.show_toml_selection:
            raw, _ = selected(root)
            print(f"Desktop selection: {selection_id(raw)}")
            if raw is not None:
                try:
                    value, _ = verify(root, raw, current_renderer(root))
                    print(f"Scene: {value['scene']} (review current)")
                    print(receipt_summary(value))
                except (OSError, ValueError) as exc:
                    print(f"Review unavailable: {exc}")
                    try:
                        candidate = scene_path(root, read_record(raw)["scene"])
                    except (OSError, ValueError):
                        pass
                    else:
                        if candidate.is_file():
                            print(f"Recorded scene (not verified): {candidate.relative_to(root)}")
                    print("Reopen the scene as a draft, then review and Apply again.")
        return 0
    except UncertainSelection as exc:
        print(f"Uncertain TOML selection: {exc}", file=sys.stderr)
        return 5
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"TOML handoff refused: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
