"""Exercise all four released/candidate pairs using actual launcher commands.

No launchd, wallpaper, package install, or existing checkout is changed.
Run with two independently built renderer executables and the exact older
launcher checkout; the selected checkout supplies the new launcher scripts.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import zlib

from v2_cross_repo_smoke import HEIGHT, WIDTH, png_fixture, require, rgb_from_png, p2_status_font


HERE = Path(__file__).resolve().parents[1]
BASE = f"""schema_version = 1
[target]
body = "earth"
[camera]
projection = "rectangular"
[clock]
utc = "2004-01-05T12:40:00Z"
[maps]
day = "images/day.png"
[output]
width = {WIDTH}
height = {HEIGHT}
"""
TLE = """ISS (ZARYA)
1 25544U 98067A   04005.51955591  .00019728  00000-0  19085-3 0  9701
2 25544  51.6297  78.4979 0006431 344.6528 119.5204 15.66405360292643
"""


def solid_png(red, green, blue):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\0" + bytes((red, green, blue)) * 2))
        + chunk(b"IEND", b"")
    )


def command(args, root, env, *, ok=True):
    result = subprocess.run(
        list(map(str, args)), cwd=root, env=env, capture_output=True, timeout=90
    )
    if ok is not None:
        require(
            (result.returncode == 0) == ok,
            f"{' '.join(map(str, args[:4]))}: {result.returncode}\n"
            + (result.stdout + result.stderr).decode(errors="replace")[-4000:],
        )
    return result


def fixture(root, launcher, renderer):
    root.mkdir()
    shutil.copytree(
        launcher / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__")
    )
    for path in ("config", "images", "markers", "satellites", "archives", ".state/xplanet/bin"):
        (root / path).mkdir(parents=True, mode=0o700)
    (root / "config/xplanet.toml").write_text(BASE, encoding="utf-8")
    (root / "config/launcher.toml").write_text(
        "schema_version = 1\n[desktop]\nlive = false\n[renderer]\npath = "
        + json.dumps(str(renderer))
        + "\n",
        encoding="utf-8",
    )
    shutil.copy2(renderer, root / ".state/xplanet/bin/xplanet2")
    (root / "images/day.png").write_bytes(png_fixture())
    (root / "images/alias.png").symlink_to("day.png")
    (root / "satellites/iss").write_text('25544 "" color=0xff0000 trail={ground,-5,10,2}\n')
    (root / "satellites/iss.tle").write_text(TLE)
    external = root.parent / "outside.png"
    external.write_bytes(png_fixture())
    (root / "images/external.png").symlink_to(external)
    (root / "images/november.png").write_bytes(png_fixture())
    (root / "images/earth.png").symlink_to("november.png")
    (root / "config/totalmarker.toml").write_text('[quake]\noutput = "markers/mine"\n')
    for name in ("mine", "quake"):
        (root / "markers" / name).write_text('1 2 "" color=red\n')
    (root.parent / "outside-marker").write_text('5 6 "" color=red\n')
    (root / "markers/outside").symlink_to(root.parent / "outside-marker")
    return {
        "flat": BASE,
        "globe": BASE.replace('"rectangular"', '"globe"'),
        "satellites": BASE.replace("[output]", '[layers]\nsatellites=["satellites/iss"]\n[output]'),
        "contained-link": BASE.replace("images/day.png", "images/alias.png"),
        "optional-absent": BASE.replace(
            "[output]", '[layers]\noptional_markers=["archives/absent.txt"]\n[output]'
        ),
        "monthly-link": BASE.replace("images/day.png", "images/earth.png"),
        "outside-link": BASE.replace("images/day.png", "images/external.png"),
        "totalmarker": BASE.replace(
            "[output]",
            '[layers]\nmarkers=["markers/mine", "markers/quake", "markers/outside"]\n[output]',
        ),
    }


def pair(root, launcher, renderer, *, new_launcher, new_renderer, env):
    scenes = fixture(root, launcher, renderer)
    launched = ["/bin/zsh", root / "scripts/xplanet.sh"]
    selection = "custom"
    selector = root / "config/desktop-v2.scene"
    can_fix_files = new_launcher and new_renderer
    png = root / "output/preview/earth-render.png"
    for name, source in scenes.items():
        path, receipt = root / f"config/{name}.toml", root / f"{name}.json"
        path.write_text(source, encoding="utf-8")
        command(
            [*launched, "config", "--review-toml-handoff", path, "--receipt", receipt], root, env
        )
        raw = receipt.read_bytes()
        record = json.loads(raw)
        require(
            record["schema"] == 3, f"unexpected receipt schema for {name}: {record['schema']}"
        )
        require("dependencies" not in record, "receipt misrepresents native coverage")
        command(
            [*launched, "config", "--select-toml-handoff", receipt, "--expect-selected", selection],
            root,
            env,
        )
        selection = hashlib.sha256(raw).hexdigest()
        require(selector.read_bytes() == raw, "launcher selected different receipt bytes")
        show = command([*launched, "config", "--show-toml-selection"], root, env)
        require(b"review current" in show.stdout, f"{name}: selected receipt not current")
        command([*launched, "render"], root, env)
        direct = command(
            [renderer, "--scene", path, "--project-root", root, "--output", "-"], root, env
        )
        require(
            rgb_from_png(png.read_bytes()) == rgb_from_png(direct.stdout),
            f"{name}: launcher/direct pixels differ",
        )

    # Files a selected scene uses stay live: every change reaches the next frame.
    # The last scene in the loop, "totalmarker", is still selected.
    changed = solid_png(255, 0, 0)
    originals = {}
    for path, data in (
        (root / "images/day.png", changed),
        (root / "markers/mine", b'40 50 "" color=0xffff00\n'),
        (root.parent / "outside-marker", b'-40 -50 "" color=0x00ff00\n'),
    ):
        originals[path] = path.read_bytes()
        before = rgb_from_png(png.read_bytes())
        path.write_bytes(data)
        command([*launched, "render"], root, env)
        require(rgb_from_png(png.read_bytes()) != before, f"{path.name}: change did not appear")
    require(selector.read_bytes() == raw, "a live file change altered the selected receipt")
    for path, data in originals.items():
        path.write_bytes(data)
    command([*launched, "config", "--use-custom-toml", "--expect-selected", selection], root, env)
    require(not selector.exists(), "custom selection retained a receipt")

    if new_launcher:
        # A fixed-file review binds the same files instead, and only a renderer
        # with the v2 protocol can make one. It never becomes an ordinary review.
        fixed = {name: name in ("flat", "satellites", "contained-link") for name in scenes}
        for name in ("flat", "satellites", "contained-link", "monthly-link", "outside-link", "totalmarker"):
            receipt = root / f"{name}-fixed.json"
            accepted = can_fix_files and fixed[name]
            command(
                [
                    *launched, "config", "--review-toml-handoff", root / f"config/{name}.toml",
                    "--receipt", receipt, "--fixed-files",
                ],
                root, env, ok=accepted,
            )
            require(receipt.exists() == accepted, f"{name}: fixed-file policy differs")
        if can_fix_files:
            raw = (root / "flat-fixed.json").read_bytes()
            require(json.loads(raw)["schema"] == 4, "fixed-file review is not certified")
            command(
                [
                    *launched, "config", "--select-toml-handoff", root / "flat-fixed.json",
                    "--expect-selected", "custom",
                ],
                root, env,
            )
            command([*launched, "render"], root, env)
            before = png.read_bytes()
            (root / "images/day.png").write_bytes(changed)
            command([*launched, "render"], root, env, ok=False)
            require(png.read_bytes() == before, "failed verification replaced the last good frame")
            (root / "images/day.png").write_bytes(originals[root / "images/day.png"])
            command(
                [
                    *launched, "config", "--use-custom-toml",
                    "--expect-selected", hashlib.sha256(raw).hexdigest(),
                ],
                root, env,
            )

    if new_launcher:
        feature = root / "config/new-feature.toml"
        feature.write_text(BASE.replace("[maps]", '[maps]\nquality="linear"'), encoding="utf-8")
        receipt = root / "new-feature.json"
        result = command(
            [*launched, "config", "--review-toml-handoff", feature, "--receipt", receipt],
            root,
            env,
            ok=new_renderer,
        )
        if not new_renderer:
            require(
                b"maps.quality" in result.stderr, "unsupported feature was not explicitly named"
            )
            require(not receipt.exists(), "unsupported new feature received a review")
        # These are actual review/select/render entry points, not stub binaries.
        # A previously merged renderer can advertise v2 receipts without any
        # of these later P2 controls, so gate each ID independently.
        advertised = json.loads(command([renderer, "--capabilities"], root, env).stdout)
        features = set(advertised.get("scene_features", []))
        label_ids = {"label.title", "label.body", "label.altitude", "label.utc"}
        if features.intersection(label_ids):
            require(advertised.get("freetype") is True, "status-label capability without FreeType")
            (root / "fonts").mkdir(exist_ok=True)
            (root / "fonts/FreeMonoBold.ttf").write_bytes(p2_status_font(renderer, env))
        for capability, projection, setting in (
            ("camera.observer_opposite_body", "rectangular", 'observer_opposite_body="sun"'),
            ("camera.observer_orbital_plane", "globe", 'observer_orbital_plane="above"'),
            ("camera.projection_latitude_deg", "gnomonic", "projection_latitude_deg=25"),
            ("camera.center_px", "globe", "center_px=[40,30]"),
            ("layers.arc_spacing_deg", None, "arc_spacing_deg=2"),
            ("layers.arc_thickness", None, "arc_thickness=3"),
            ("camera.grs_longitude_deg", "globe", "grs_longitude_deg=90"),
            ("layers.sun_glare_ratio", None, "sun_glare_ratio=2"),
            ("layers.star_base_magnitude", None, "star_base_magnitude=4"),
            ("layers.star_log_step", None, "star_log_step=0.2"),
            ("label.title", None, 'title="Observer"'),
            ("label.body", None, 'body="moon"'),
            ("label.altitude", None, "altitude=true"),
            ("label.utc", None, "utc=true"),
        ):
            token = capability.rsplit(".", 1)[-1]
            path = root / "config" / f"p2-{token}.toml"
            source = (
                BASE.replace('projection = "rectangular"', f'projection = "{projection}"\n{setting}')
                if projection is not None
                else BASE.replace("[output]", f"[layers]\n{setting}\n[output]")
            )
            if capability in label_ids:
                source = BASE + '[label]\nfont="fonts/FreeMonoBold.ttf"\noffset="+5+5"\ncolor_rgb=[255,0,0]\n' + setting + "\n"
            path.write_text(source, encoding="utf-8")
            p2_receipt = root / f"p2-{token}.json"
            supported = capability in features
            result = command(
                [*launched, "config", "--review-toml-handoff", path, "--receipt", p2_receipt],
                root, env, ok=supported,
            )
            if not supported:
                require(capability.encode() in result.stderr, f"missing refusal: {capability}")
                require(not p2_receipt.exists(), "unsupported P2 setting received a review")
                continue
            require(json.loads(p2_receipt.read_bytes())["schema"] == 3, "wrong P2 review protocol")
            command(
                [*launched, "config", "--select-toml-handoff", p2_receipt, "--expect-selected", "custom"],
                root, env,
            )
            command([*launched, "render"], root, env)
            direct = command(
                [renderer, "--scene", path, "--project-root", root, "--output", "-"], root, env,
            )
            require(rgb_from_png(png.read_bytes()) == rgb_from_png(direct.stdout), "P2 Apply differs")
            selected = hashlib.sha256(p2_receipt.read_bytes()).hexdigest()
            command([*launched, "config", "--use-custom-toml", "--expect-selected", selected], root, env)
    print(
        f"PASS: launcher={'new' if new_launcher else '2.2.4-era'}, renderer={'new' if new_renderer else '2.2.4'}; real review/select/render, live files and fixed-file policy",
        flush=True,
    )


def upgrade_in_place(root, old_launcher, old_renderer, new_renderer, env, *, renderer_first):
    """Existing selections survive launcher-only upgrades; a new exact
    executable requires re-review, as it did in 2.2.4."""
    scenes = fixture(root, old_launcher, old_renderer)
    launched = ["/bin/zsh", root / "scripts/xplanet.sh"]
    path = root / "config/satellite.toml"
    path.write_text(scenes["satellites"], encoding="utf-8")
    policy = root / "config/launcher.toml"
    image = root / "output/preview/earth-render.png"

    def select(expected, name):
        receipt = root / (name + ".json")
        command(
            [*launched, "config", "--review-toml-handoff", path, "--receipt", receipt], root, env
        )
        raw = receipt.read_bytes()
        require(json.loads(raw)["schema"] == 3, "wrong in-place review protocol")
        command(
            [*launched, "config", "--select-toml-handoff", receipt, "--expect-selected", expected],
            root,
            env,
        )
        command([*launched, "render"], root, env)
        return hashlib.sha256(raw).hexdigest()

    selection = select("custom", "baseline")
    before_pixels = rgb_from_png(image.read_bytes())

    def launcher_upgrade():
        shutil.rmtree(root / "scripts")  # fixture-owned copy only
        shutil.copytree(
            HERE / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__")
        )
        show = command([*launched, "config", "--show-toml-selection"], root, env)
        require(
            b"review current" in show.stdout, "launcher-only upgrade invalidated legacy receipt"
        )
        require(
            selection.encode() in show.stdout, "launcher-only upgrade replaced selected receipt"
        )
        command([*launched, "render"], root, env)
        require(
            rgb_from_png(image.read_bytes()) == before_pixels,
            "launcher-only upgrade changed the selected frame",
        )

    def renderer_upgrade(label):
        old_image = image.read_bytes()
        policy.write_text(
            policy.read_text().replace(
                json.dumps(str(old_renderer)), json.dumps(str(new_renderer))
            ),
            encoding="utf-8",
        )
        # A receipt is bound to the exact renderer; a binary replacement
        # requires explicit re-review, not forced paired launcher upgrade.
        command([*launched, "render"], root, env, ok=False)
        require(image.read_bytes() == old_image, "stale receipt replaced the last good frame")
        return select(selection, label)

    if renderer_first:
        selection = renderer_upgrade("new-renderer-old-launcher")
        before_pixels = rgb_from_png(image.read_bytes())
        launcher_upgrade()
        # Legacy selection still works; an explicit re-review replaces it.
        selection = select(selection, "both-new")
    else:
        launcher_upgrade()
        selection = renderer_upgrade("new-launcher-new-renderer")
    require(len(selection) == 64, "upgrade did not leave a reviewed scene")
    print(
        f"PASS: in-place {'renderer-first' if renderer_first else 'launcher-first'} upgrade; legacy selection preserved and stale binary requires explicit re-review",
        flush=True,
    )


def installed_transport(root, candidate, env, stock_share=None):
    """Use a real installed layout, not a bare binary that has no prerequisites."""
    package = root / "package"
    (package / "bin").mkdir(parents=True)
    share = package / "share/xplanet"
    if stock_share is not None:
        shutil.copytree(stock_share, share)
    renderer = package / "bin/xplanet2"
    shutil.copy2(candidate, renderer)
    stars = share / "stars/BSC"
    stars.parent.mkdir(parents=True, exist_ok=True)
    # A stock installation may omit the optional star catalog. Supply a
    # synthetic valid catalogue solely in this isolated installation fixture.
    stars.write_text("1.0 1.0 1.0\n2.0 2.0 2.0\n", encoding="ascii")
    project = root / "project"
    (project / "archived-images").mkdir(parents=True)
    (project / "images").symlink_to("archived-images", target_is_directory=True)
    (project / "markers").mkdir()
    (project / "images/day.png").write_bytes(png_fixture())
    (project / "images/saved-dot.png").write_bytes(png_fixture())
    (project / "images/dot.png").symlink_to("saved-dot.png")
    markers = [f"markers/archive-{i:02}.txt" for i in range(27)]
    for path in markers:
        (project / path).write_text("1 2 image=dot.png\n", encoding="ascii")
    source = project / "scene.toml"
    source.write_text(
        BASE.replace('"rectangular"', '"globe"').replace(
            "[output]", "[layers]\nstar_frequency=0\nmarkers=" + json.dumps(markers) + "\n[output]"
        )
    )
    assets = ["images/day.png", "images/dot.png", *markers]
    provenance = root / "approvals.json"
    provenance.write_text(
        json.dumps(
            {
                path: {
                    "redistribution_confirmed": True,
                    "sha256": hashlib.sha256((project / path).read_bytes()).hexdigest(),
                    "source": "Synthetic test data",
                    "license": "CC0-1.0",
                }
                for path in assets
            }
        )
    )
    env = {**env, "PYTHONPATH": str(HERE / "scripts")}
    pack = [sys.executable, "-B", "-m", "configurator.scene_pack"]
    replay = [sys.executable, "-B", "-m", "configurator.replay_bundle"]
    archive = root / "scene.zip"
    command(
        [
            *pack,
            "--export",
            source,
            "--project-root",
            project,
            "--renderer",
            renderer,
            "--provenance",
            provenance,
            "--destination",
            archive,
        ],
        project,
        env,
    )
    manifest = json.loads(command([*pack, "--inspect", archive], project, env).stdout)
    require(set(manifest["assets"]) == set(assets), "installed pack lost or copied extra assets")
    require(
        any(
            row["scope"] == "installed" and row["path"] == "stars/BSC" and row["sha256"]
            for row in manifest["dependencies"]["entries"]
        ),
        "installed star prerequisite was not bound",
    )
    restored = root / "restored"
    command(
        [*pack, "--import", archive, "--renderer", renderer, "--destination", restored],
        project,
        env,
    )
    require(
        not (restored / "images").is_symlink()
        and not (restored / "images/dot.png").is_symlink()
        and not (restored / "archived-images").exists()
        and not (restored / "stars/BSC").exists(),
        "pack copied source links or installed data",
    )
    preview = root / "pack.png"
    command(
        [*pack, "--preview-pack", archive, "--renderer", renderer, "--destination", preview],
        project,
        env,
    )
    original = command(
        [renderer, "--scene", source, "--project-root", project, "--output", "-"], project, env
    )
    require(
        rgb_from_png(preview.read_bytes()) == rgb_from_png(original.stdout),
        "installed pack changed pixels",
    )
    bundle = root / "replay"
    choices = [item for path in assets for item in ("--asset", path)]
    command(
        [
            *replay,
            "pack",
            "--root",
            project,
            "--scene",
            source.name,
            *choices,
            "--renderer",
            renderer,
            "--output",
            bundle,
        ],
        project,
        env,
    )
    command([*replay, "verify", bundle, "--renderer", renderer], project, env)
    replay_frame = root / "replay.png"
    t = "2004-01-05T12:40:00Z"
    command(
        [
            *replay,
            "render",
            bundle,
            "--renderer",
            renderer,
            "--output",
            replay_frame,
            "--start",
            t,
            "--frame",
            t,
        ],
        project,
        env,
    )
    direct = command(
        [
            renderer,
            "--scene",
            source,
            "--project-root",
            project,
            "--replay-frame",
            t,
            t,
            "--output",
            "-",
        ],
        project,
        env,
    )
    require(
        rgb_from_png(replay_frame.read_bytes()) == rgb_from_png(direct.stdout),
        "installed replay changed pixels",
    )
    stars.write_text("3.0 3.0 3.0\n", encoding="ascii")
    for args in (
        [*pack, "--import", archive, "--renderer", renderer, "--destination", root / "bad"],
        [*replay, "verify", bundle, "--renderer", renderer],
    ):
        refused = command(args, project, env, ok=False)
        require(
            b"installed:stars/BSC" in refused.stderr, "changed installation dependency not named"
        )
    require(not (root / "bad").exists(), "changed installed dependency published unverified pack")
    print(
        "PASS: installed globe, 29 approved files, contained alias materialized, exact pack/replay pixels, installed hash change refused",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old-launcher", type=Path, required=True)
    parser.add_argument("--old-renderer", type=Path, required=True)
    parser.add_argument("--new-renderer", type=Path, required=True)
    parser.add_argument(
        "--stock-share",
        type=Path,
        help="optional real installed stock data copied only to the fixture",
    )
    args = parser.parse_args()
    old, new = args.old_renderer.resolve(strict=True), args.new_renderer.resolve(strict=True)
    require(old != new, "provide two distinct actual renderer executables")
    env = {
        **os.environ,
        "TOTALMARKER_PYTHON": sys.executable,
        "PYTHONDONTWRITEBYTECODE": "1",
        "TZ": "UTC",
    }
    with TemporaryDirectory(prefix="xplanet-independent-upgrades-") as temp:
        root = Path(temp).resolve()
        old_caps = json.loads(command([old, "--capabilities"], root, env).stdout)
        new_caps = json.loads(command([new, "--capabilities"], root, env).stdout)
        require(
            old_caps["version"] == "2.2.4"
            and "handoff.native_dependencies.v2" not in old_caps.get("scene_features", ()),
            "old renderer is not the published protocol baseline",
        )
        require(
            "handoff.native_dependencies.v2" in new_caps.get("scene_features", ()),
            "candidate does not advertise v2 native receipts",
        )
        for i, launcher in enumerate((args.old_launcher.resolve(strict=True), HERE)):
            for j, renderer in enumerate((old, new)):
                pair(
                    root / f"pair-{i}-{j}",
                    launcher,
                    renderer,
                    new_launcher=bool(i),
                    new_renderer=bool(j),
                    env=env,
                )
        for renderer_first in (False, True):
            upgrade_in_place(
                root / f"upgrade-{int(renderer_first)}",
                args.old_launcher.resolve(strict=True),
                old,
                new,
                env,
                renderer_first=renderer_first,
            )
        installed_transport(root / "installed-transport", new, env, args.stock_share)
    print("Independent upgrade matrix: 4/4 combinations passed.")


if __name__ == "__main__":
    main()
