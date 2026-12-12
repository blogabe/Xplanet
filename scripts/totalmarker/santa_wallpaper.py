"""Frame-local offline Santa overlay for the existing desktop render loops."""
from contextlib import contextmanager, ExitStack
from datetime import UTC, date, datetime, time
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import tomllib

from totalmarker.santa_replay import END, ROUTE, START, frame_at, read_route, write_overlays

LIMIT = 1024 * 1024


def read_document(path):
    with path.open("rb") as source:
        raw = source.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("Santa input is larger than 1 MiB")
    return json.loads(raw) if path.suffix == ".json" else tomllib.loads(raw.decode("utf-8"))


def toml_value(value):
    """Serialize parsed TOML values without changing the renderer's schema."""
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{toml_value(k)} = {toml_value(v)}" for k, v in value.items()) + " }"
    if isinstance(value, list):
        return "[" + ", ".join(map(toml_value, value)) + "]"
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return json.dumps(value, ensure_ascii=False, allow_nan=False).replace(chr(127), r"")


def enabled(launcher_root):
    try:
        section = read_document(launcher_root / "config/totalmarker.toml").get("santa_replay", {})
    except FileNotFoundError:
        return False
    if not isinstance(section, dict) or type(section.get("enabled", False)) is not bool:
        raise ValueError("santa_replay.enabled must be a TOML boolean")
    return section.get("enabled", False)


def position(args, flag):
    if args.count(flag) != 1:
        raise ValueError(f"expected one {flag}")
    index = args.index(flag) + 1
    if index == len(args):
        raise ValueError(f"expected a path after {flag}")
    return index


@contextmanager
def frame_args(args, launcher_root, now):
    """Keep the reviewed/user scene untouched; make a private, per-render copy."""
    if not START <= now < END or not enabled(launcher_root) or "--scene" not in args:
        yield args
        return
    scene_index = position(args, "--scene")
    root_index = position(args, "--project-root")
    root = Path(args[root_index]).resolve(strict=True)
    scene = Path(args[scene_index]).resolve(strict=True)
    if not scene.is_relative_to(root):
        raise ValueError("Santa scene must be within its project")
    document = read_document(scene)
    if document.get("clock") is not None and "--live" not in args:
        yield args
        return
    body = document.get("target", {}).get("body", document.get("camera", {}).get("body", "earth"))
    if body.lower() != "earth":
        yield args
        return
    frame = frame_at(now, read_route(launcher_root / ROUTE))
    stock = root != launcher_root and scene == root / "default.scene.toml"
    work_root = launcher_root if stock else root
    # The stock package is never modified. User scenes still resolve all
    # their existing resources against the very same project root.
    state = work_root / ".state"
    state.mkdir(mode=0o700, exist_ok=True)
    if state.is_symlink() or not state.is_dir():
        raise ValueError("Santa needs a real project .state directory")
    with tempfile.TemporaryDirectory(prefix="santa-frame-", dir=state) as folder:
        scratch = Path(folder)
        if stock:
            for filename in (document.get("palette"), document.get("maps", {}).get("day")):
                if not filename:
                    continue
                candidate = root / filename
                resolved = candidate.resolve(strict=True)
                if not resolved.is_relative_to(root) or not resolved.is_file():
                    raise ValueError("invalid packaged stock scene asset")
                target = scratch / candidate.relative_to(root)
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.link(resolved, target)
                except OSError:
                    shutil.copyfile(resolved, target)
            root = scratch
        write_overlays(scratch, frame)
        layers = document.setdefault("layers", {})
        for key, filename in (("markers", "santa-marker.txt"), ("arcs", "santa-trail.txt")):
            layers.setdefault(key, []).append((scratch / filename).relative_to(root).as_posix())
        derived = scratch / ("santa-scene.toml" if scene.suffix.lower() == ".toml" else "santa-scene.json")
        if derived.suffix == ".toml":
            payload = "".join(f"{toml_value(key)} = {toml_value(value)}\n" for key, value in document.items())
        else:
            payload = json.dumps(document, allow_nan=False)
        derived.write_text(payload, encoding="utf-8")
        updated = list(args)
        updated[scene_index], updated[root_index] = str(derived), str(root)
        yield updated


def run(args, renderer, launcher_root, now, **kwargs):
    # Enter separately so that a renderer failure is never mistaken for
    # missing Santa data. If the overlay cannot be built, keep normal Earth.
    with ExitStack() as stack:
        try:
            effective = stack.enter_context(frame_args(args, launcher_root, now))
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            print("Xplanet Santa replay unavailable; rendering the normal scene.", file=sys.stderr)
            effective = args
        return subprocess.run([str(renderer), *effective], **kwargs)


def main(argv):
    launcher_root = Path(__file__).resolve().parents[2]
    if argv == ["--enabled"]:
        try:
            return 0 if enabled(launcher_root) else 1
        except (OSError, ValueError, RecursionError):
            print("Xplanet Santa replay settings could not be read.", file=sys.stderr)
            return 2
    if not argv or not Path(argv[0]).is_absolute():
        return 2

    def interrupted(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    return run(argv[1:], argv[0], launcher_root, datetime.now(UTC),
               timeout=120, stdin=subprocess.DEVNULL).returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
