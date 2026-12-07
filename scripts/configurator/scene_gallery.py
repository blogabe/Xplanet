"""Open exact shipped TOML templates as unsaved launcher-project drafts."""

from pathlib import Path

from .declarative import read_scene
from .planetary_scenes import PLANETARY_SCENES, STOCK_SCENES, read_planetary_scene

GALLERY = {
    "earth": "Earth: fixed September imagery",
    **{key: entry.title for key, entry in PLANETARY_SCENES.items()},
}


def gallery_draft(project, key):
    """Return a virtual config anchor and the unchanged template text."""
    project = Path(project).resolve(strict=True)
    if key not in GALLERY:
        raise ValueError("Choose a shipped TOML scene.")
    if key == "earth":
        template = project / STOCK_SCENES / "earth-september.scene.toml"
        if template.parent.resolve(strict=True) != template.parent:
            raise ValueError("The shipped scene directory must not use symlinks.")
        template, text = read_scene(template, allow_new=False)
    else:
        template, text = read_planetary_scene(project, key)
    config = project / "config"
    if config.resolve(strict=True) != config or not config.is_dir():
        raise ValueError("A regular checkout config directory is required.")
    return config / template.name, text
