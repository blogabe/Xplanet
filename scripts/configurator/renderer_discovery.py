"""Share safe local renderer discovery with TotalMarker."""

import os
from pathlib import Path
import shutil
import subprocess

from totalmarker.renderer_discovery import discover, executable

__all__ = ["discover", "discover_authored", "executable"]


def discover_authored(root, explicit=None):
    """An opened draft is not permission to change the desktop's renderer."""
    if explicit is not None:
        return discover(root, explicit)
    root = Path(root)
    if authored_checkout(root):
        try:
            binding = subprocess.run(
                ["/bin/zsh", str(root / "scripts/xplanet.sh"), "--v2-renderer-path"],
                cwd=root,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                text=True,
                timeout=8,
            ).stdout.removesuffix("\n")
            if executable(binding):
                return binding, "Renderer from the checkout's v2 launcher policy."
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        return "", "Cannot resolve this checkout's v2 renderer. Choose it with --renderer."

    candidate = find_xplanet2()
    if candidate:
        return candidate, "Local xplanet2 for this draft only; launcher settings unchanged."
    return "", "No local xplanet2 found. Install it or choose the v2 renderer with --renderer."


def find_xplanet2():
    candidates = [
        shutil.which("xplanet2"),
        "/opt/homebrew/bin/xplanet2",
        "/usr/local/bin/xplanet2",
    ]
    if home := os.environ.get("HOME"):
        candidates.append(str(Path(home) / ".homebrew/bin/xplanet2"))
    return next((path for path in candidates if path and executable(path)), "")


def authored_checkout(root):
    settings = (root / "config/xplanet.toml", root / "config/launcher.toml")
    return any(path.exists() or path.is_symlink() for path in settings)


def default_authored_context(root, explicit=None):
    """Find an editable project scene without copying files into a Homebrew keg."""
    root = Path(root).resolve()
    starter = root / "config/configurator-start.scene.toml"
    if not authored_checkout(root):
        if explicit is not None:
            renderer, note = discover(root, explicit)
            return starter, renderer, note
        renderer = find_xplanet2()
        return (
            starter,
            renderer,
            (
                "Project-local Earth starter; desktop settings unchanged."
                if renderer
                else "Install xplanet2 or reopen with config --renderer /absolute/path/to/xplanet2."
            ),
        )

    try:
        result = subprocess.run(
            ["/bin/zsh", str(root / "scripts/xplanet.sh"), "--v2-configurator-context"],
            cwd=root,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            timeout=8,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        detail = getattr(exc, "stderr", "") or ""
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", errors="replace")
        detail = detail.strip().removeprefix("xplanet.sh: ")
        raise ValueError(
            detail
            or "Cannot read the v2 desktop scene. Open a file explicitly with config --scene."
        ) from exc
    rows = result.stdout.removesuffix("\n").split("\n")
    if (
        len(rows) not in (2, 3)
        or not all(row.isprintable() for row in rows)
        or not executable(rows[0])
    ):
        raise ValueError("Cannot read the v2 Configurator context.")
    renderer, mode = rows[:2]
    if mode == "stock" and len(rows) == 2:
        scene = starter
        note = "Editable Earth starter; the installed stock scene stays unchanged."
    elif mode in ("project", "reactive", "recovery") and len(rows) == 3:
        scene = Path(rows[2])
        if scene.suffix != ".toml" or not scene.is_absolute() or not scene.is_relative_to(root):
            raise ValueError("The configured TOML scene is not inside this checkout.")
        if mode == "recovery":
            reason = next(
                (
                    line.removeprefix("xplanet recovery: ")
                    for line in (result.stderr or "").splitlines()
                    if line.startswith("xplanet recovery: ")
                    and line.isprintable()
                    and len(line) <= 160
                ),
                "",
            )
            note = (
                "Desktop selection could not be verified and was left in place. "
                "Desktop startup is blocked until you review and Apply again, or explicitly "
                "return to custom settings. This is a recovery draft, not the selected scene. "
                "Inspect the saved receipt with config --show-toml-selection. "
                "Open your scene with Saved scenes, or reopen with "
                'config --scene FILE --project-root "$PWD".'
            )
            if reason:
                note = reason + " " + note
        elif mode == "reactive":
            note = "Editing the base TOML; preview does not evaluate the reactive policy."
        else:
            note = "Scene and renderer from the checkout's v2 desktop policy."
    else:
        raise ValueError("Cannot read the v2 Configurator context.")
    if explicit is not None:
        return scene, explicit, note + " Explicit renderer for preview only."
    return scene, renderer, note
