"""Share safe local renderer discovery with TotalMarker."""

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
    scene_settings = (root / "config/xplanet.toml", root / "config/launcher.toml")
    if any(path.exists() or path.is_symlink() for path in scene_settings):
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

    candidate = shutil.which("xplanet2")
    if candidate is not None and executable(candidate):
        return candidate, "xplanet2 from PATH for this draft only; launcher settings unchanged."
    # Support older Rust worktrees whose executable is still named xplanet.
    return discover(root)
