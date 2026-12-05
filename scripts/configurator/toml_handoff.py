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
import uuid

from .declarative import SOURCE_LIMIT, SceneSession
from .handoff import canonical, digest, file_record, real_path
from .selection import prepare_state, read_file, UncertainSelection

SELECTOR = "desktop-v2.scene"
RECEIPT_LIMIT = 16 * 1024
MODES = ("config/xplanet.toml", "config/launcher.toml")
HASH = re.compile(r"[0-9a-f]{64}")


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
        raise ValueError("Clear the legacy Configurator selection before selecting a TOML scene.")


def read_record(raw):
    try:
        value = json.loads(raw)
        if (
            set(value) != {"schema", "root", "scene", "renderer", "source", "binary"}
            or type(value["schema"]) is not int
            or value["schema"] != 1
            or any(not isinstance(value[k], str) for k in ("root", "scene", "renderer"))
            or not Path(value["root"]).is_absolute()
            or Path(value["scene"]).is_absolute()
            or not Path(value["renderer"]).is_absolute()
            or raw != canonical(value)
        ):
            raise ValueError
        for key in ("source", "binary"):
            stamp = value[key]
            if (
                set(stamp) != {"present", "sha256", "size", "fingerprint"}
                or stamp["present"] is not True
                or not HASH.fullmatch(stamp["sha256"])
                or type(stamp["size"]) is not int
                or not isinstance(stamp["fingerprint"], list)
            ):
                raise ValueError
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise ValueError("Invalid TOML handoff receipt; no custom configuration fallback.") from exc
    return value


def selected(root):
    path = real_path(root / "config" / SELECTOR)
    try:
        raw, identity = read_file(path, RECEIPT_LIMIT)
    except FileNotFoundError:
        if os.path.lexists(path):
            raise
        return None, None
    read_record(raw)
    return raw, identity


def selection_id(raw):
    return "custom" if raw is None else digest(raw)


def verify(root, raw, binary):
    value = read_record(raw)
    try:
        scene = scene_path(root, value["scene"])
        if (
            value["root"] != str(root)
            or value["scene"] != scene.relative_to(root).as_posix()
            or value["renderer"] != str(binary)
            or value["source"] != file_record(scene, SOURCE_LIMIT)
            or value["binary"] != file_record(binary)
        ):
            raise ValueError("Reviewed identity changed.")
    except (OSError, ValueError) as exc:
        raise ValueError(
            "Stale TOML Configurator review: renderer or scene changed. "
            "Export a fresh review and explicitly select it; no custom fallback."
        ) from exc
    return value, scene


async def build_review(root, scene):
    binary = current_renderer(root)
    source = file_record(scene, SOURCE_LIMIT)
    executable = file_record(binary)
    raw, _ = read_file(scene, SOURCE_LIMIT)
    if digest(raw) != source["sha256"]:
        raise ValueError("Scene changed while opening; review it again.")
    session = SceneSession(scene, str(binary), root)
    try:
        valid, diagnostics = await session.validate(raw.decode("utf-8"))
    finally:
        await session.close()
    if not valid:
        raise ValueError(
            "Renderer rejected TOML scene: " + json.dumps(diagnostics, ensure_ascii=True)
        )
    receipt = canonical(
        {
            "schema": 1,
            "root": str(root),
            "scene": scene.relative_to(root).as_posix(),
            "renderer": str(binary),
            "source": source,
            "binary": executable,
        }
    )
    if len(receipt) > RECEIPT_LIMIT:
        raise ValueError("Review is too large to save.")
    verify(root, receipt, current_renderer(root))
    return receipt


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
    lock.mkdir(mode=0o700)
    identity = lock.lstat()
    published = False
    try:
        before = selected(root)
        if selection_id(before[0]) != expected:
            raise ValueError("Selection differs from --expect-selected; inspect and review again.")
        if raw is not None:
            require_mode(root)
            verify(root, raw, current_renderer(root))
        if raw == before[0]:
            return
        with pending(root / "config", raw or b"") as (fd, name):
            if selected(root) != before or not os.path.samestat(
                os.fstat(fd), (root / "config").lstat()
            ):
                raise ValueError("Selection or config directory changed before publication.")
            if raw is None:
                os.unlink(SELECTOR, dir_fd=fd)
            elif before[0] is None:
                os.link(name, SELECTOR, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            else:
                os.replace(name, SELECTOR, src_dir_fd=fd, dst_dir_fd=fd)
            published = True
            os.fsync(fd)
            if selected(root)[0] != raw or not os.path.samestat(
                os.fstat(fd), (root / "config").lstat()
            ):
                raise ValueError("Selection or config directory changed after publication.")
    except BaseException as exc:
        if published:
            raise UncertainSelection("Selection was published; inspect before retrying.") from exc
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
    commands.add_argument("--toml-handoff-runtime", type=Path, metavar="RENDERER")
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
        else:
            require_mode(root)
            before = selected(root)
            if before[0] is None:
                raise ValueError("The TOML selection was removed concurrently; retry explicitly.")
            value, scene = verify(root, before[0], args.toml_handoff_runtime)
            if selected(root) != before:
                raise ValueError("The TOML selection changed during startup; retry explicitly.")
            print(scene)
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
