"""Build a native legacy pair in test scratch space for launcher compatibility checks."""

from dataclasses import replace
from pathlib import Path

from configurator.model import View
from configurator.workspace import scene_prefix


def write_pair(destination, view, renderer):
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    prefix = scene_prefix(target.stem + ".")
    for name, raw in view.auxiliary_files().items():
        target.with_name(prefix + name).write_bytes(raw)
    target.write_bytes(view.body(prefix))
    target.with_suffix(".def").write_text(view.definition(renderer, asset_prefix=prefix))
    return target


def orbital(**changes):
    base = View(
        target="earth",
        projection="space",
        observer="moon",
        camera_mode="lunar_orbit",
        time_mode="fixed",
        utc="2000-01-18T12:00:00Z",
        framing="fov",
        fov=120,
        rotation=-90,
        frame_x=50,
        frame_y=100 * 900 / 1080,
    )
    return replace(base, **changes)
