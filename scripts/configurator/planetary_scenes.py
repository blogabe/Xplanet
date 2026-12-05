"""Explicit catalogue of optional, offline authored stock scenes."""

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from .declarative import read_scene
from .resources import file_identity
from .workspace import renderer_path

STOCK_SCENES = Path("scripts/configurator/samples/scenes")


@dataclass(frozen=True)
class PlanetaryScene:
    body: str
    title: str
    description: str
    texture: str

    @property
    def assets(self):
        layers = (
            ("mission-sites", "landmarks") if self.body in ("moon", "mars") else ("mission-sites",)
        )
        return (
            Path("maps/solarsystem") / self.texture,
            *(
                Path("config/planetary-markers") / self.body / (layer + ".markers")
                for layer in layers
            ),
        )

    @property
    def relative_path(self):
        return STOCK_SCENES / f"{self.body}-mission-sites.scene.toml"


PLANETARY_SCENES = {
    scene.body: scene
    for scene in (
        PlanetaryScene(
            "moon",
            "Moon: Apollo and other landings",
            "Mission Sites and Landmarks",
            "03-01-moon/moon-4k.png",
        ),
        PlanetaryScene(
            "mars",
            "Mars: landers and rover touchdowns",
            "Mission Sites and Landmarks",
            "04-00-mars/Mars_2k-050104.png",
        ),
        PlanetaryScene(
            "titan",
            "Titan: Huygens touchdown",
            "Mission Sites",
            "06-06-titan/Titan.png",
        ),
        PlanetaryScene(
            "venus",
            "Venus: Venera 13 and 14 landings",
            "Mission Sites; requires JPEG",
            "02-00-venus/venussurface__praesepe.jpg",
        ),
    )
}


def read_planetary_scene(project, name):
    """Open an exact shipped template, never a caller-selected path or symlink."""
    if name not in PLANETARY_SCENES:
        raise ValueError("Choose one of the shipped planetary scenes.")
    project = Path(project).resolve(strict=True)
    path = project / PLANETARY_SCENES[name].relative_path
    if path.parent.resolve(strict=True) != path.parent:
        raise ValueError("The shipped scene directory must not use symlinks.")
    return read_scene(path, allow_new=False)


FONT_PATH = Path("fonts/FreeMonoBold.ttf")
FONT_LIMIT = 2 * 1024 * 1024
SURFACE_LIMIT = 32 * 1024 * 1024
MARKER_LIMIT = 32 * 1024
FONT_HELP = (
    "Preview needs FreeMonoBold.ttf from the selected renderer's share/xplanet/fonts "
    "or a regular project-local fonts/FreeMonoBold.ttf. See Stock scenes in the Configurator guide."
)


def bounded_asset(root, relative, limit):
    path = root / relative
    if path.resolve(strict=True) != path:
        raise ValueError(f"Preview asset must not use symlinks: {relative}")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
        raise ValueError(f"Preview asset is not a bounded regular file: {relative}")
    return path, info


def snapshot_asset(root, relative, scratch, limit, *, digest=False):
    """Copy a bounded, stable file to a private preview, never write the source."""
    source, info = bounded_asset(root, relative, limit)
    target = scratch / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    checksum = hashlib.sha256() if digest else None
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as asset:
        if file_identity(os.fstat(asset.fileno())) != file_identity(info):
            raise ValueError(f"Preview asset changed: {relative}")
        remaining = info.st_size
        with target.open("xb") as output:
            while remaining:
                chunk = asset.read(min(65536, remaining))
                if not chunk:
                    raise ValueError(f"Preview asset changed: {relative}")
                output.write(chunk)
                if checksum is not None:
                    checksum.update(chunk)
                remaining -= len(chunk)
        if (
            asset.read(1)
            or file_identity(os.fstat(asset.fileno())) != file_identity(info)
            or file_identity(source.lstat()) != file_identity(info)
        ):
            raise ValueError(f"Preview asset changed: {relative}")
    return (target, checksum.digest()) if checksum is not None else None


@contextmanager
def preview_project(project, name, renderer):
    """Snapshot only the exact listed files into a short-lived private project.

    No install, redistributable copies or symlinks escape the renderer's
    project boundary. Prefer the selected renderer's adjacent stock font;
    a checkout-local font also supports an unpackaged developer binary.
    """
    project = Path(project).resolve(strict=True)
    anchor, text = read_planetary_scene(project, name)
    binary = renderer_path(renderer)
    data_root = binary.parent.parent / "share/xplanet"
    try:
        bounded_asset(data_root, FONT_PATH, FONT_LIMIT)
    except FileNotFoundError:
        data_root = project
        try:
            bounded_asset(data_root, FONT_PATH, FONT_LIMIT)
        except FileNotFoundError:
            raise ValueError(FONT_HELP) from None

    with TemporaryDirectory(prefix="xplanet-planetary-preview-") as directory:
        scratch = Path(directory).resolve(strict=True)
        # read_in_project(--stdin) allows a not-yet-written anchor inside root.
        for relative in PLANETARY_SCENES[name].assets:
            limit = SURFACE_LIMIT if relative.parts[0] == "maps" else MARKER_LIMIT
            snapshot_asset(project, relative, scratch, limit)
        font = snapshot_asset(data_root, FONT_PATH, scratch, FONT_LIMIT, digest=True)
        yield scratch, scratch / anchor.name, text, font


def verify_preview_font(snapshot):
    """The rendered image may only be shown after verifying the staged font."""
    path, digest = snapshot
    bounded_asset(path.parent, Path(path.name), FONT_LIMIT)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as font:
        if hashlib.sha256(font.read(FONT_LIMIT + 1)).digest() != digest:
            raise ValueError("The preview font changed; reopen the preview.")
