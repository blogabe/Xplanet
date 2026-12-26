"""Review and explicitly select a native v2 scene without changing any service."""

import argparse
import asyncio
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
from .scene_features import check_local_renderer, refuse_satellite_transport
from .resources import verified_identity

SELECTOR = "desktop-v2.scene"
RECEIPT_LIMIT = 16 * 1024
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
            or value["schema"] not in (2, 3)
            or not isinstance(value["scene"], str)
            or not isinstance(value["renderer"], str)
            or not HASH.fullmatch(value["source"]["sha256"])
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


def native(operation, root, binary, *args, raw=None):
    completed = subprocess.run(
        [str(binary), "--toml-handoff-v1", operation, str(root), *args],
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
    path = native("verify-review", root, binary, raw=raw)
    value = read_record(raw)
    scene = scene_path(root, value["scene"])
    if path != (str(scene) + "\n").encode():
        raise ValueError("Native TOML receipt did not return its reviewed scene.")
    return value, scene


async def build_review(root, scene):
    def review():
        binary = current_renderer(root)
        source, _ = read_file(scene, 1024 * 1024)
        refuse_satellite_transport(source, scene, "Desktop review")
        capability_identity = check_local_renderer(source, scene, binary)
        receipt = native("review", root, binary, scene.relative_to(root).as_posix())
        value, _ = verify(root, receipt, current_renderer(root))
        if value["source"]["sha256"] != digest(source):
            raise ValueError("Scene changed during capability review; review again.")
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
        if raw is not None:
            require_mode(root)
            value, reviewed_scene = verify(root, raw, current_renderer(root))
            source, _ = read_file(reviewed_scene, 1024 * 1024)
            if value["source"]["sha256"] != digest(source):
                raise ValueError("Scene changed before selection; review again.")
            refuse_satellite_transport(source, reviewed_scene, "New desktop approval")
        if raw == before[0]:
            return
        with pending(root / "config", raw or b"") as (fd, name):
            if selected(root) != before or not os.path.samestat(
                os.fstat(fd), (root / "config").lstat()
            ):
                raise ValueError("Selection or config directory changed before publication.")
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
    parser.add_argument("--expect-selected", metavar="custom_OR_REVIEW_ID")
    args = parser.parse_args()
    if bool(args.receipt) != bool(args.review_toml_handoff):
        parser.error("Review requires --receipt NEW.json; other commands do not accept it.")
    if bool(args.expect_selected) != bool(args.select_toml_handoff or args.use_custom_toml):
        parser.error("Changing the selection requires --expect-selected custom or the current ID.")
    try:
        root = real_path(args.root)
        if root != root.resolve(strict=True) or not root.is_dir():
            raise ValueError("Choose a real checkout directory.")
        if args.review_toml_handoff:
            require_mode(root)
            scene = scene_path(root, args.review_toml_handoff.absolute())
            receipt = asyncio.run(build_review(root, scene))
            export(args.receipt.absolute(), receipt)
            print(
                f"TOML review {selection_id(receipt)}: {scene.relative_to(root)}. Nothing selected."
            )
        elif args.select_toml_handoff or args.use_custom_toml:
            receipt = (
                read_file(real_path(args.select_toml_handoff.absolute()), RECEIPT_LIMIT)[0]
                if args.select_toml_handoff
                else None
            )
            switch(root, receipt, args.expect_selected)
            print(f"Desktop selection: {selection_id(receipt)}. Running display unchanged.")
        elif args.show_toml_selection:
            raw, _ = selected(root)
            print(f"Desktop selection: {selection_id(raw)}")
            if raw is not None:
                try:
                    value, _ = verify(root, raw, current_renderer(root))
                    print(f"Scene: {value['scene']} (review current)")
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
