"""Exercise a real renderer and launcher together without starting a desktop job."""

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib


ROOT = Path(__file__).resolve().parents[1]
WIDTH, HEIGHT = 192, 128


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(argv, project, env, *, input_bytes=None):
    result = subprocess.run(
        [str(item) for item in argv],
        cwd=project,
        env=env,
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60,
        check=False,
    )
    require(
        result.returncode == 0,
        f"{' '.join(map(str, argv[:3]))}: "
        f"{result.stderr.decode(errors='replace')} {result.stdout[-4096:].decode(errors='replace')}",
    )
    return result.stdout


def png_fixture():
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    scanlines = b"".join(
        b"\0" + bytes(value for x in range(64) for value in (x * 4, y * 8, (x + y) * 2))
        for y in range(32)
    )
    header = struct.pack(">IIBBBBB", 64, 32, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(scanlines))
        + chunk(b"IEND", b"")
    )


def rgb_from_png(raw):
    """Read the tiny RGB8 PNGs emitted by this test; compare pixels, not compression."""
    require(raw[:8] == b"\x89PNG\r\n\x1a\n", "expected a PNG frame")
    width, height, depth, kind, comp, filter_mode, interlace = struct.unpack(">IIBBBBB", raw[16:29])
    require((width, height) == (WIDTH, HEIGHT), "unexpected presenter canvas")
    require((depth, kind, comp, filter_mode, interlace) == (8, 2, 0, 0, 0), "expected RGB8")
    compressed = bytearray()
    offset = 8
    while offset < len(raw):
        size = struct.unpack_from(">I", raw, offset)[0]
        if raw[offset + 4 : offset + 8] == b"IDAT":
            compressed.extend(raw[offset + 8 : offset + size + 8])
        offset += size + 12
    stride = width * 3
    packed = zlib.decompress(compressed)
    require(len(packed) == (stride + 1) * height, "unexpected scanline size")
    previous = bytearray(stride)
    pixels = bytearray()
    for offset in range(0, len(packed), stride + 1):
        method = packed[offset]
        require(method <= 4, "unexpected PNG scanline filter")
        row = bytearray(packed[offset + 1 : offset + stride + 1])
        for x, sample in enumerate(row):
            left = row[x - 3] if x >= 3 else 0
            above = previous[x]
            upper_left = previous[x - 3] if x >= 3 else 0
            if method == 4:
                point = left + above - upper_left
                dl, da, du = (abs(point - value) for value in (left, above, upper_left))
                bias = left if dl <= da and dl <= du else above if da <= du else upper_left
            else:
                bias = (0, left, above, (left + above) // 2)[method]
            row[x] = (sample + bias) & 255
        pixels.extend(row)
        previous = row
    return bytes(pixels)


async def edit_preview(launcher, scene, renderer, *, project_root=None, default=False):
    sys.path.insert(0, str(launcher / "scripts"))
    try:
        from configurator import declarative

        if default:
            from configurator.renderer_discovery import default_authored_context

            context_scene, context_renderer, _ = default_authored_context(project_root)
            require(context_scene == scene, "bare Configurator chose a different scene")
            require(
                Path(context_renderer) == renderer, "bare Configurator chose a different renderer"
            )
            scene, renderer = context_scene, context_renderer

        anchor, source = declarative.read_scene(scene, allow_new=False)
        session = declarative.SceneSession(anchor, renderer, project_root=project_root)
        try:
            valid, diagnostics = await session.validate(source)
            require(valid, f"Configurator refused migrated TOML: {diagnostics}")
            result = await session.preview(source)
            return rgb_from_png(result.path.read_bytes())
        finally:
            await session.close()
    finally:
        sys.path.pop(0)


async def check_replay(launcher, renderer, scene, project, destination):
    """Exercise the Configurator against a real paired renderer, without its UI."""
    sys.path.insert(0, str(launcher / "scripts"))
    try:
        from configurator.declarative import SceneSession, read_scene
        from configurator.scene_cues import insert_cue

        anchor, source = read_scene(scene, allow_new=False)
        original = scene.read_bytes()
        start, mid, end = (
            "2026-12-04T03:42:00Z", "2026-12-04T04:12:00Z", "2026-12-04T04:42:00Z"
        )
        draft = insert_cue(source, start, label="Start", latitude="5", longitude="0")
        draft = insert_cue(draft, end, label="End", latitude="35", longitude="70")
        session = SceneSession(anchor, renderer, project_root=project)
        try:
            preview = await session.preview(draft, replay=(mid, start))
            pixels = rgb_from_png(preview.path.read_bytes())
            result = await session.export_sequence(draft, destination, start=start, end=end, step=1800)
            require(result == destination, "wrong Configurator export destination")
            require(sorted(p.name for p in result.iterdir()) == [
                "frame-00001.png", "frame-00002.png", "frame-00003.png", "index.tsv"
            ], "export did not publish exactly three frames and a complete index")
            first, middle, last = [
                rgb_from_png((result / f"frame-{i:05}.png").read_bytes()) for i in range(1, 4)
            ]
            require(middle == pixels, "replay preview differed from the exported frame")
            require(first != last, "negative control: replay endpoints did not move")
            require(scene.read_bytes() == original, "preview/export overwrote the saved scene")
        finally:
            await session.close()
    finally:
        sys.path.pop(0)


def check_native_dependency_pack(renderer, scratch, env):
    """Use the native inspector only when the selected renderer advertises it."""
    probed = subprocess.run(
        [str(renderer), "--capabilities"], cwd=scratch, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False,
    )
    if probed.returncode != 0:
        return
    try:
        capabilities = json.loads(probed.stdout)
    except ValueError:
        return
    if "dependencies.native.v1" not in capabilities.get("scene_features", []):
        return
    project = scratch / "native-pack-project"
    (project / "satellites").mkdir(parents=True)
    (project / "images").mkdir()
    selector = project / "satellites/test"
    features = capabilities.get("scene_features", [])
    v2 = {"records.satellites.v2", "records.arcs.v2"}.issubset(features)
    marker_v2 = "records.markers.v2" in features
    named_marker = "records.markers.body_position.v1" in features
    selector.write_text(
        '{} image=sat.png circle=5 arc_thickness=2 123456 trail={ground,-5,10,2}\n'
        if v2 else '123456 "" image=sat.png trail={ground,-5,10,2}\n', encoding="utf-8",
    )
    if v2:
        (project / "arcs").mkdir()
        ground_arc = project / "arcs/test"
        ground_arc.write_text('1 2 arc_thickness=2 3 4 color=red\n', encoding="utf-8")
    if marker_v2:
        (project / "markers").mkdir()
        marker = project / "markers/test"
        marker.write_text("{} 1 radius=1 2 min_radius_for_markers=0 max_radius=100 lang=fr\n" + ("position=Sun {} color=red\n" if named_marker else ""), encoding="utf-8")
    catalog = project / "satellites/test.omm.csv"
    catalog.write_text(
        "OBJECT_NAME,NORAD_CAT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE,"
        "ARG_OF_PERICENTER,MEAN_ANOMALY,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT\n"
        "Synthetic,123456,2004-01-05T12:40:00Z,15.66405366,0.0006431,51.6297,78.4979,"
        "344.6528,179.5204,0,0,0\n", encoding="utf-8",
    )
    icon = project / "images/sat.png"
    icon.write_bytes(png_fixture())
    source = project / "input.toml"
    source.write_text(
        "schema_version=1\n[camera]\nbody='earth'\nprojection='rectangular'\n"
        "[clock]\nutc='2004-01-05T12:40:00Z'\n[maps]\nsolid_rgb=[0,0,48]\n"
        "[layers]\nstar_frequency=0\nsatellites=['satellites/test']\n"
        + ("arcs=['arcs/test']\n" if v2 else "")
        + ("markers=['markers/test']\n" if marker_v2 else "")
        + f"[output]\nwidth={WIDTH}\nheight={HEIGHT}\n", encoding="utf-8",
    )
    paths = (selector, catalog, icon, ground_arc) if v2 else (selector, catalog, icon)
    if marker_v2:
        paths += (marker,)
    approvals = project / "approvals.json"
    approvals.write_text(json.dumps({
        path.relative_to(project).as_posix(): {
            "redistribution_confirmed": True, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "source": "Synthetic test asset", "license": "CC0-1.0",
        } for path in paths
    }), encoding="utf-8")
    command = [sys.executable, "-B", "-m", "configurator.scene_pack"]
    archive = scratch / "native-satellite.zip"
    export = [*command, "--export", source, "--renderer", renderer, "--provenance", approvals]
    run([*export, "--destination", archive], project, env)
    manifest = json.loads(run([*command, "--inspect", archive], project, env))
    require(manifest["version"] == 4 and set(manifest["assets"]) == {
        p.relative_to(project).as_posix() for p in paths
    }, "native pack omitted or added a selected dependency")
    restored = scratch / "native-import"
    run([*command, "--import", archive, "--renderer", renderer, "--destination", restored], project, env)
    require((restored / "scene.toml").read_bytes() == source.read_bytes(), "native pack changed source bytes")
    for path in paths:
        require((restored / path.relative_to(project)).read_bytes() == path.read_bytes(), "native pack changed dependency bytes")
    preview = scratch / "native-preview.png"
    run([*command, "--preview-pack", archive, "--renderer", renderer, "--destination", preview], project, env)
    expected = run([renderer, "--scene", source, "--project-root", project, "--output", "-"], project, env)
    require(rgb_from_png(preview.read_bytes()) == rgb_from_png(expected), "native pack changed rendered pixels")
    # Native-certified offline replay uses the same exact asset set but
    # retains an ordinary directory and rechecks every individual frame.
    replay = [sys.executable, "-B", "-m", "configurator.replay_bundle"]
    replay_root = scratch / "native-replay"
    choices = [item for path in paths for item in ("--asset", path.relative_to(project).as_posix())]
    run([*replay, "pack", "--root", project, "--scene", source.name, *choices, "--output", replay_root, "--renderer", renderer], project, env)
    run([*replay, "verify", replay_root, "--renderer", renderer], project, env)
    replay_frame = scratch / "certified-replay.png"
    replay_start = "2004-01-05T12:40:00Z"
    run([*replay, "render", replay_root, "--renderer", renderer, "--output", replay_frame, "--start", replay_start, "--frame", replay_start], project, env)
    original_frame = run([renderer, "--scene", source, "--project-root", project, "--replay-frame", replay_start, replay_start, "--output", "-"], project, env)
    require(rgb_from_png(replay_frame.read_bytes()) == rgb_from_png(original_frame), "certified replay changed exact frame pixels")
    replay_frames = scratch / "certified-sequence"
    run([*replay, "render-sequence", replay_root, "--renderer", renderer, "--output", replay_frames, "--start", replay_start, "--end", "2004-01-05T12:41:00Z", "--step", "60"], project, env)
    require(set(p.name for p in replay_frames.iterdir()) == {"frame-00001.png", "frame-00002.png", "index.tsv"}, "certified sequence is incomplete")
    require(rgb_from_png((replay_frames / "frame-00001.png").read_bytes()) == rgb_from_png(original_frame), "certified sequence changed exact first-frame pixels")
    print("PASS: native-certified offline replay exact selected inputs, one frame and checked sequence")
    if "handoff.native_dependencies.v2" in features:
        # The same archived inputs can be explicitly reviewed for a static
        # desktop; no desktop service or producer is started by this operation.
        from unittest.mock import patch

        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            from configurator import toml_handoff

            (project / "config").mkdir()
            (project / "config/xplanet.toml").write_bytes(source.read_bytes())
            with patch("configurator.toml_handoff.current_renderer", return_value=renderer):
                receipt = asyncio.run(toml_handoff.build_review(project, source, fixed_files=True))
                value = toml_handoff.read_record(receipt)
                require(value["schema"] == 4 and value["dependencies"]["count"] >= len(paths), "static review did not bind native dependencies")
                toml_handoff.switch(project, receipt, "custom")
                require(toml_handoff.native("verify", project, renderer) == (str(source) + "\n").encode(), "selected static receipt did not verify")
                former = icon.read_bytes()
                icon.write_bytes(former + b"changed")
                try:
                    toml_handoff.native("verify", project, renderer)
                except ValueError:
                    pass
                else:
                    raise RuntimeError("stale nested icon was accepted by schema-4 receipt")
                finally:
                    icon.write_bytes(former)
                require((project / "config/desktop-v2.scene").read_bytes() == receipt, "stale review changed selected receipt")
            print("PASS: native schema-4 archived satellite review, selected dependency and nested icon stale refusal")
        finally:
            sys.path.pop(0)

    # Keep selector fixed; a newly present TLE shadows the six-digit OMM and
    # must refuse instead of silently publishing a different satellite input.
    (project / "satellites/test.tle").write_text(
        "ISS (ZARYA)\n1 25544U 98067A   04005.51955591  .00019728  00000-0  19085-3 0  9701\n"
        "2 25544  51.6297  78.4979 0006431 344.6528 119.5204 15.66405360292643\n", encoding="utf-8",
    )
    refused = scratch / "shadowed.zip"
    result = subprocess.run(
        [str(item) for item in [*export, "--destination", refused]],
        cwd=project, env=env, capture_output=True, timeout=60, check=False,
    )
    require(result.returncode != 0 and not refused.exists(), "shadowed native companion did not refuse")
    print("PASS: native-certified six-digit OMM/icon pack, exact scene/pixels, TLE-shadow refusal" + ("; satellite and arc v2 grammar" if v2 else "") + ("; marker v2 grammar" if marker_v2 else "") + ("; named-body marker" if named_marker else ""))



def p2_status_font(renderer, env):
    """Use only the original checksum-pinned stock font for native label smoke."""
    # The smoke renderer itself receives a deliberately minimal environment;
    # fixture discovery is a host test concern and must not undo that isolation.
    fixture_env = {**os.environ, **env}
    font_paths = [
        Path(fixture_env["XP_REFERENCE_FONT"]) if fixture_env.get("XP_REFERENCE_FONT") else None,
        Path(fixture_env["RUNNER_TEMP"]) / "stock/fonts/FreeMonoBold.ttf" if fixture_env.get("RUNNER_TEMP") else None,
        renderer.parent.parent / "share/xplanet/fonts/FreeMonoBold.ttf",
    ]
    font = next((p for p in font_paths if p is not None and p.is_file()), None)
    require(font is not None, "native status-label gate needs the pinned stock FreeMono Bold fixture")
    font_data = font.read_bytes()
    require(hashlib.sha256(font_data).hexdigest() ==
            "16e5f1b5f769bb438800e293ed303e16bde830a0ee760a547206e999420704af",
            "status-label fixture font differs from pinned stock")
    return font_data


def check_advanced_scene_capabilities(renderer, scratch, env, renderer_source=None):
    """Independent native candidate lanes; no downloaded ephemerides or live assets."""
    probed = subprocess.run(
        [str(renderer), "--capabilities"],
        cwd=scratch,
        env=env,
        capture_output=True,
        timeout=10,
        check=False,
    )
    if probed.returncode != 0:
        return
    try:
        report = json.loads(probed.stdout)
    except ValueError:
        return
    features = set(report.get("scene_features", []))
    if not features:
        return
    conditional = {"layers.spice_annotations", "camera.observer_naif_id", "camera.aim_naif_id", "camera.naif_light_time.v1", "layers.spice_annotations.light_time.v1"}
    require(
        not features.intersection(conditional) or report.get("cspice", {}).get("compiled") is True,
        "conditional SPICE capability without compiled support",
    )
    label_features = {"label.title", "label.body", "label.altitude", "label.utc"}
    require(not features.intersection(label_features) or report.get("freetype") is True,
            "conditional status-label capability without compiled FreeType")
    head = 'schema_version=1\n[target]\nbody="earth"\n[camera]\n'
    tail = (
        '[clock]\nutc="2000-01-01T12:00:00Z"\nseed=1\n[maps]\nsolid_rgb=[80,100,130]\n[output]\n'
        + f"width={WIDTH}\nheight={HEIGHT}\n[layers]\nstar_frequency=0\n"
    )

    def package(name, source_text, files):
        project = scratch / f"advanced-{name}"
        project.mkdir()
        for path, data in files.items():
            target = project / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        scene = project / "scene.toml"
        scene.write_text(source_text, encoding="utf-8")
        approval = project / "approvals.json"
        approval.write_text(
            json.dumps(
                {
                    path: {
                        "redistribution_confirmed": True,
                        "sha256": hashlib.sha256(data).hexdigest(),
                        "source": ("Pinned Xplanet stock FreeMono Bold (historical font notice)"
                                   if path.endswith(".ttf") else
                                   "Renderer tracked synthetic test fixture" if path.endswith(".bsp")
                                   else "Synthetic local test asset"),
                        "license": ("GNU GPL (historical version unspecified)"
                                    if path.endswith(".ttf") else
                                    "GPL-2.0-or-later" if path.endswith(".bsp") else "CC0-1.0"),
                    }
                    for path, data in files.items()
                }
            ),
            encoding="utf-8",
        )
        command = [sys.executable, "-B", "-m", "configurator.scene_pack"]
        archive = scratch / f"advanced-{name}.zip"
        run(
            [
                *command,
                "--export",
                scene,
                "--provenance",
                approval,
                "--renderer",
                renderer,
                "--destination",
                archive,
            ],
            project,
            env,
        )
        dest = scratch / f"advanced-{name}-import"
        run(
            [*command, "--import", archive, "--renderer", renderer, "--destination", dest],
            project,
            env,
        )
        require(
            (dest / "scene.toml").read_bytes() == scene.read_bytes(), "advanced pack changed source"
        )
        for path, data in files.items():
            require((dest / path).read_bytes() == data, "advanced pack changed asset bytes")
        output = scratch / f"advanced-{name}.png"
        run(
            [*command, "--preview-pack", archive, "--renderer", renderer, "--destination", output],
            project,
            env,
        )
        direct = run(
            [renderer, "--scene", scene, "--project-root", project, "--output", "-"], project, env
        )
        require(
            rgb_from_png(output.read_bytes()) == rgb_from_png(direct),
            "advanced pack changed rendered pixels",
        )
        print(f"PASS: native-certified advanced {name} pack, exact source/assets and pixels")

    for feature, name, camera in (
        ("camera.observer_opposite_body", "opposite-observer",
         'projection="rectangular"\nobserver_opposite_body="sun"\n'),
        ("camera.projection_latitude_deg", "projection-latitude",
         'projection="gnomonic"\nlatitude_deg=13\nlongitude_deg=25\nprojection_latitude_deg=25\n'),
        ("camera.center_px", "projection-center",
         'projection="globe"\nlatitude_deg=13\nlongitude_deg=25\ncenter_px=[40,30]\n'),
    ):
        if feature in features:
            package(name, head + camera + tail, {})
    if "camera.observer_orbital_plane" in features:
        for side in ("above", "below"):
            for projection in ("globe", "orthographic"):
                package("orbital-plane-" + side + "-" + projection,
                        head + f'projection="{projection}"\nobserver_orbital_plane="{side}"\n' + tail,
                        {})
    if "camera.path_relative_to" in features:
        package("path-north",
                head + 'projection="globe"\nobserver_body="moon"\nnorth="path"\npath_relative_to="earth"\n' + tail,
                {})
    if {"camera.path_relative_to", "camera.aim_along_path"}.issubset(features):
        package("path-aim",
                head + 'projection="globe"\nobserver_body="moon"\npath_relative_to="earth"\naim_along_path=true\nfield_of_view_deg=150\n' + tail,
                {})
    if {"camera.separation_body", "camera.separation_deg"}.issubset(features):
        package("angular-separation",
                head + 'projection="globe"\nlatitude_deg=13\nlongitude_deg=25\nrange_body_radii=1000\nnorth="separation"\nseparation_body="sun"\nseparation_deg=30\n' + tail,
                {})
    if {"camera.observer_track_mode", "camera.observer_track_clamp"}.issubset(features):
        track = b"20000101 2 13 25\n20000101.060000 3 -20 80\n20000101.120000 4 25 110\n"
        for mode in ("interpolated", "step", "latest"):
            camera = ('projection="globe"\nobserver_body="earth"\nobserver_track="origin/track.txt"\n'
                      + f'observer_track_mode="{mode}"\n'
                      + ("" if mode == "latest" else "observer_track_clamp=true\n"))
            package("track-" + mode, head + camera + tail, {"origin/track.txt": track})
    if {"system.body_grid.v1", "system.body_ground_layers.v1"}.issubset(features):
        grid = (head + 'projection="globe"\nobserver_body="neptune"\nnorth="orbit"\nradius_percent=20\n'
                + tail
                + '[system.defaults]\nmagnify=18\n[system.defaults.layers.grid]\nenabled=true\nmajor=6\nminor=2\ncolor=[244,66,99]\n'
                + '[system.bodies.moon]\nmagnify=24\ncolor_rgb=[204,204,153]\n'
                + '[system.bodies.moon.maps]\nno_default_map=true\n'
                + '[system.bodies.moon.layers.grid]\nmajor=9\n')
        package("body-grid", grid, {})
    if {"layers.arc_spacing_deg", "layers.arc_thickness"}.issubset(features):
        arcs = (
            head + 'projection="globe"\nlatitude_deg=13\nlongitude_deg=25\n'
            + tail
            + 'arc_spacing_deg=2\narc_thickness=3\narcs=["arcs/ground.txt"]\nsky_arcs=["arcs/sky.txt"]\n'
        )
        package(
            "global-arc-style", arcs,
            {"arcs/ground.txt": b"1 2 3 4 color=0xff0000\n",
             "arcs/sky.txt": b"10 2 20 3 color=0x44ccff\n"},
        )
    if "layers.sun_glare_ratio" in features:
        package("sun-glare", head.replace('body="earth"', 'body="sun"')
                + 'projection="globe"\nradius_percent=8\n' + tail + 'sun_glare_ratio=2\n', {})
    if "camera.grs_longitude_deg" in features:
        package("jupiter-grs", head.replace('body="earth"', 'body="jupiter"')
                + 'projection="globe"\nlatitude_deg=13\nlongitude_deg=25\ngrs_longitude_deg=90\n'
                + tail.replace("solid_rgb=[80,100,130]", 'day="images/day.png"'),
                {"images/day.png": png_fixture()})
    if {"layers.star_base_magnitude", "layers.star_log_step"}.issubset(features):
        catalogue = "".join(
            f"{dec} {ra} {1 + ra % 8}\n"
            for dec in range(-75, 76, 15) for ra in range(24)
        ).encode("ascii")
        package("star-exposure", head + 'projection="globe"\nfield_of_view_deg=80\n' + tail
                + 'stars="stars/test.txt"\nstar_base_magnitude=4\nstar_log_step=0.2\n',
                {"stars/test.txt": catalogue})
    if label_features.issubset(features):
        # The shipping CI has already fetched and checksum-verified the stock
        # fixture. Local native runs may supply the same exact historical font.
        # Nothing is downloaded or embedded in this repository.
        font_data = p2_status_font(renderer, env)
        package("status-label", head + 'projection="globe"\nobserver_body="moon"\n' + tail
                + '[label]\nfont="fonts/FreeMonoBold.ttf"\noffset="+5+5"\ncolor_rgb=[255,0,0]\n'
                + 'title="Observer"\nbody="moon"\naltitude=true\nutc=true\n',
                {"fonts/FreeMonoBold.ttf": font_data})
    if "system.body_appearance.v1" in features:
        appearance = (
            head
            + 'projection="globe"\nobserver_body="neptune"\nnorth="orbit"\nradius_percent=20\n'
            + tail
            + '[system.defaults]\nmagnify=18\n[system.defaults.lighting]\ntwilight_deg=6\n[system.bodies.moon]\nmagnify=24\ncolor_rgb=[204,204,153]\n[system.bodies.moon.maps]\nday="assets/day.png"\nnight="assets/night.png"\n[system.bodies.moon.lighting]\nnight_shade_percent=45\n'
        )
        package(
            "body-appearance",
            appearance,
            {"assets/day.png": png_fixture(), "assets/night.png": png_fixture()},
        )
    if "system.body_ground_layers.v1" in features:
        body_layers = (
            head + 'projection="globe"\nobserver_body="mars"\nnorth="orbit"\nradius_percent=20\n'
            + tail
            + '[system.defaults]\nmagnify=18\n[system.bodies.moon]\nmagnify=40\ncolor_rgb=[204,204,153]\n[system.bodies.moon.maps]\nno_default_map=true\n[system.bodies.moon.layers]\nmarkers=["markers/pins.txt"]\narcs=["arcs/pins.txt"]\n'
        )
        package("body-ground-layers", body_layers, {"markers/pins.txt": b'1 2 "" color=red symbolsize=5\n', "arcs/pins.txt": b'1 2 3 4 color={0,0,255} thickness=2\n'})
    if "layers.sky_markers" in features:
        package("sky-markers",
                head + 'projection="globe"\nlatitude_deg=13\nlongitude_deg=25\n' + tail
                + 'sky_markers=["markers/sky.txt","markers/pixel.txt"]\n',
                {"markers/sky.txt": b"10 2 image=dot.png\n",
                 "markers/pixel.txt": b"30 40 image=dot.png position=absolute\n",
                 "images/dot.png": png_fixture()})
    if {"system.body_satellites.v1", "system.body_ground_layers.v1"}.issubset(features):
        orbit = (
            b"OBJECT_NAME,NORAD_CAT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE,"
            b"ARG_OF_PERICENTER,MEAN_ANOMALY,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT\n"
            b"Synthetic,25544,2000-01-01T12:00:00Z,15.66405366,0.0006431,51.6297,78.4979,"
            b"344.6528,119.5204,0,0,0\n"
        )
        records = {"satellites/iss": b'25544 "" image=dot.png color=0xff0000\n',
                   "satellites/iss.omm.csv": orbit, "images/dot.png": png_fixture()}
        package("body-satellite-inherited",
                head + 'projection="rectangular"\n' + tail
                + '[system.defaults.layers]\nsatellites=["satellites/iss"]\n', records)
        package("body-satellite-companion",
                head.replace('body="earth"', 'body="moon"')
                + 'projection="globe"\nobserver_body="mars"\nradius_percent=20\n' + tail
                + '[system.bodies.earth]\nmagnify=18\n'
                + '[system.bodies.earth.maps]\nno_default_map=true\n'
                + '[system.bodies.earth.layers]\nsatellites=["satellites/iss"]\n', records)
    if {"camera.observer_norad_id", "camera.norad_catalog"}.issubset(features):
        omm = (
            b"OBJECT_NAME,NORAD_CAT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE,"
            b"ARG_OF_PERICENTER,MEAN_ANOMALY,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT\n"
            b"Synthetic,123456,2004-01-05T12:40:00Z,15.66405366,0.0006431,51.6297,78.4979,"
            b"344.6528,179.5204,0,0,0\n"
        )
        norad_tail=tail.replace("2000-01-01T12:00:00Z", "2004-01-05T12:40:00Z")
        if {"camera.path_relative_norad_id", "camera.numeric_path.v1"}.issubset(features):
            camera = ('projection="globe"\nobserver_body="moon"\n'
                      'north="path"\npath_relative_norad_id=123456\n'
                      'norad_catalog="assets/orbit.omm.csv"\nlight_time=true\n')
            package("norad-path-reference", head + camera + norad_tail,
                    {"assets/orbit.omm.csv": omm})
        if "camera.numeric_projection.v1" in features:
            camera = ('projection="orthographic"\nobserver_norad_id=123456\n'
                      'norad_catalog="assets/orbit.omm.csv"\n')
            package("norad-observer-orthographic", head + camera + norad_tail,
                    {"assets/orbit.omm.csv": omm})
        for light in (False, True) if "camera.norad_light_time.v1" in features else (False,):
            mode="apparent" if light else "geometric"
            camera='projection="globe"\nobserver_norad_id=123456\nnorad_catalog="assets/orbit.omm.csv"\n'+f'light_time={str(light).lower()}\n'
            package("norad-observer-"+mode,head+camera+norad_tail,{"assets/orbit.omm.csv":omm})
            if "camera.aim_norad_id" in features:
                camera='projection="globe"\nobserver_body="moon"\naim_norad_id=123456\nnorad_catalog="assets/orbit.omm.csv"\nfield_of_view_deg=1\n'+f'light_time={str(light).lower()}\n'
                package("norad-aim-"+mode,head+camera+norad_tail,{"assets/orbit.omm.csv":omm})
    if "records.markers.body_position.light_time.v1" in features:
        named = head + 'projection="globe"\nobserver_body="moon"\nlight_time=true\n' + tail + 'markers=["markers/named.txt"]\n'
        package("named-marker-light-time",named,{"markers/named.txt":b'position=Sun {} color=red symbolsize=5\n'})
    if "records.markers.body_position.light_time_extended.v1" in features:
        named = (head + 'projection="gnomonic"\nlatitude_deg=13\nlongitude_deg=25\nlight_time=true\n'
                 + tail + 'markers=["markers/named.txt"]\n')
        package("named-marker-extended-light-time", named,
                {"markers/named.txt": b"position=Sun {} color=red symbolsize=5\n"})
        if "camera.observer_orbital_plane" in features:
            orbital_named = (head + 'projection="orthographic"\nobserver_orbital_plane="above"\nlight_time=true\n'
                             + tail + 'markers=["markers/named.txt"]\n')
            package("orbital-named-marker-light-time", orbital_named,
                    {"markers/named.txt": b"position=Sun {} color=red symbolsize=5\n"})
    if "records.markers.companion_body_position.v1" in features:
        for light in (False, True) if "records.markers.companion_body_position.light_time.v1" in features else (False,):
            named = (head + 'projection="globe"\nobserver_body="neptune"\nnorth="orbit"\nradius_percent=20\n'
                     + f'light_time={str(light).lower()}\n' + tail
                     + '[system.defaults]\nmagnify=18\n'
                     + '[system.bodies.moon]\nmagnify=24\ncolor_rgb=[204,204,153]\n'
                     + '[system.bodies.moon.maps]\nno_default_map=true\n'
                     + '[system.bodies.moon.layers]\nmarkers=["markers/named.txt"]\n')
            package("companion-named-marker-" + ("apparent" if light else "geometric"), named,
                    {"markers/named.txt": b"position=Sun {} color=red symbolsize=5\n"})
    if "records.markers.companion_body_position.track_light_time.v1" in features:
        track = b"20040105.110000 2 13 25\n20040105.140000 3 -20 80\n"
        for mode in ("interpolated", "latest"):
            named = (head.replace('body="earth"', 'body="moon"')
                     + 'projection="globe"\nobserver_body="mars"\nnorth="orbit"\nradius_percent=20\n'
                     + f'observer_track="origin/track.txt"\nobserver_track_mode="{mode}"\nlight_time=true\n'
                     + tail.replace("2000-01-01T12:00:00Z", "2004-01-05T12:40:00Z")
                     + '[system.defaults]\nmagnify=18\n'
                     + '[system.bodies.earth]\ncolor_rgb=[51,85,119]\n'
                     + '[system.bodies.earth.maps]\nno_default_map=true\n'
                     + '[system.bodies.earth.layers]\nmarkers=["markers/named.txt"]\n')
            package("companion-named-marker-track-" + mode, named,
                    {"markers/named.txt": b"position=Sun {} color=red symbolsize=5\n",
                     "origin/track.txt": track})
    if "system.body_annotation_style.v1" in features:
        style=head+'projection="rectangular"\n'+tail+'markers=["markers/pins.txt"]\narcs=["arcs/pins.txt"]\n[system.defaults.annotation]\nmarker_color_rgb=[244,66,99]\narc_color_rgb=[55,83,254]\narc_thickness=3\nmin_radius_for_markers_px=0\n'
        package("body-annotation-style",style,{"markers/pins.txt":b'1 2 "" symbolsize=5\n',"arcs/pins.txt":b'1 2 3 4 spacing=2\n'})
    if "ephemeris.jpl_file" in features:
        # Do not publish, fetch, or synthesize a DE ephemeris for this smoke.
        # An invalid local input must fail explicitly, never use analytic fallback.
        project = scratch / "advanced-jpl-invalid"
        project.mkdir()
        scene = project / "scene.toml"
        scene.write_text(
            head + 'projection="globe"\n' + tail + '[ephemeris]\njpl_file="invalid.405"\n',
            encoding="utf-8",
        )
        (project / "invalid.405").write_bytes(b"not a classic packed DE ephemeris")
        invalid = subprocess.run(
            [str(renderer), "--validate", "--scene", str(scene), "--project-root", str(project)],
            cwd=project,
            env=env,
            capture_output=True,
            timeout=30,
            check=False,
        )
        require(
            invalid.returncode != 0 and b"ephemeris.jpl_file" in invalid.stdout + invalid.stderr,
            "JPL invalid asset silently fell back",
        )
        print(
            "PASS: native JPL invalid local file refusal (genuine DE fixtures qualified separately)"
        )
    if "system.body_rayleigh.v1" in features and renderer_source is not None:
        import importlib.util

        reference = renderer_source / "reference"
        sys.path.insert(0, str(reference))
        try:
            spec = importlib.util.spec_from_file_location(
                "xplanet_rayleigh_fixture", reference / "check-runtime-rayleigh.py"
            )
            fixture = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(fixture)
            project = scratch / "advanced-rayleigh"
            project.mkdir()
            fixture.fixture(project)
        finally:
            sys.path.pop(0)
        source = project / "scene.toml"
        control = head + 'projection="globe"\nlatitude_deg=13\nlongitude_deg=25\n' + tail
        source.write_text(control, encoding="utf-8")
        args = [renderer, "--scene", source, "--project-root", project, "--output", "-"]
        baseline = rgb_from_png(run(args, project, env))
        atmosphere = '[lighting.rayleigh]\nrecipe="scattering/earth.recipe"\nscale=1.2\nlimb_scale=1.5\nemission_weight=0.3\n'
        source.write_text(control + atmosphere, encoding="utf-8")
        active = rgb_from_png(run(args, project, env))
        require(active != baseline, "Rayleigh active fixture did not change pixels")
        receipt = json.loads(
            run(
                [renderer, "--scene-dependencies-v1", "--scene", source, "--project-root", project],
                project,
                env,
            )
        )
        count = sum(
            row["sha256"] is not None and row["role"].startswith("rayleigh.")
            for row in receipt["entries"]
        )
        require(count >= 274, "active Rayleigh dependencies incomplete")
        archive = scratch / "rayleigh-excess.zip"
        denied = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "configurator.scene_pack",
                "--export",
                str(source),
                "--renderer",
                str(renderer),
                "--destination",
                str(archive),
            ],
            cwd=project,
            env=env,
            capture_output=True,
            timeout=60,
            check=False,
        )
        require(
            denied.returncode != 0
            and b"Rayleigh" in denied.stderr
            and b"local-only" in denied.stderr
            and not archive.exists(),
            "active Rayleigh escaped portable asset bound",
        )
        source.write_text(control + atmosphere.replace("scale=1.2", "scale=0"), encoding="utf-8")
        require(
            rgb_from_png(run(args, project, env)) == baseline, "disabled Rayleigh changed pixels"
        )
        receipt = json.loads(
            run(
                [renderer, "--scene-dependencies-v1", "--scene", source, "--project-root", project],
                project,
                env,
            )
        )
        require(
            not any(row["role"].startswith("rayleigh.") for row in receipt["entries"]),
            "inactive Rayleigh copied table dependencies",
        )
        print(
            "PASS: native active Rayleigh/disabled controls, mandatory table count, portable refusal"
        )
    if features.intersection(conditional) and renderer_source is not None:
        fixtures = renderer_source / "tests/fixtures"
        if "camera.numeric_projection.v1" in features and "camera.observer_naif_id" in features:
            package("naif-observer-orthographic", head + 'projection="orthographic"\nobserver_naif_id=-32\n'
                    + tail + '[spice]\nkernels=["reference.bsp","target.bsp"]\nbodies=[]\n',
                    {"reference.bsp": (fixtures / "spice-annotation-reference.bsp").read_bytes(),
                     "target.bsp": (fixtures / "spice-annotation-target.bsp").read_bytes()})
        if {"camera.numeric_path.v1", "camera.path_relative_naif_id",
            "camera.path_relative_norad_id"}.issubset(features):
            orbit = (
                b"OBJECT_NAME,NORAD_CAT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE,"
                b"ARG_OF_PERICENTER,MEAN_ANOMALY,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT\n"
                b"Synthetic,25544,2000-01-01T12:00:00Z,15.66405366,0.0006431,51.6297,78.4979,"
                b"344.6528,119.5204,0,0,0\n"
            )
            inputs = {"reference.bsp": (fixtures / "spice-annotation-reference.bsp").read_bytes(),
                      "target.bsp": (fixtures / "spice-annotation-target.bsp").read_bytes(),
                      "orbits/iss.omm.csv": orbit}
            for direction, camera in (
                ("naif-norad", 'observer_naif_id=-32\npath_relative_norad_id=25544\n'),
                ("norad-naif", 'observer_norad_id=25544\npath_relative_naif_id=-32\n'),
            ):
                package("mixed-path-" + direction,
                        head + 'projection="globe"\nnorad_catalog="orbits/iss.omm.csv"\n'
                        + camera + 'north="path"\nlight_time=true\n' + tail
                        + '[spice]\nkernels=["reference.bsp","target.bsp"]\nbodies=[]\n',
                        inputs)
        if "camera.numeric_mixed.v1" in features:
            orbit = (
                b"OBJECT_NAME,NORAD_CAT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE,"
                b"ARG_OF_PERICENTER,MEAN_ANOMALY,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT\n"
                b"Synthetic,25544,2000-01-01T12:00:00Z,15.66405366,0.0006431,51.6297,78.4979,"
                b"344.6528,119.5204,0,0,0\n"
            )
            inputs = {"reference.bsp": (fixtures / "spice-annotation-reference.bsp").read_bytes(),
                      "target.bsp": (fixtures / "spice-annotation-target.bsp").read_bytes(),
                      "orbits/iss.omm.csv": orbit}
            for direction, camera in (
                ("naif-norad", 'observer_naif_id=-32\naim_norad_id=25544\nfield_of_view_deg=30\n'),
                ("norad-naif", 'observer_norad_id=25544\naim_naif_id=-32\nfield_of_view_deg=90\n'),
            ):
                for light in (False, True):
                    package("mixed-" + direction + ("-apparent" if light else "-geometric"),
                            head + 'projection="globe"\nnorad_catalog="orbits/iss.omm.csv"\n'
                            + camera + f'light_time={str(light).lower()}\n' + tail
                            + '[spice]\nkernels=["reference.bsp","target.bsp"]\nbodies=[]\n',
                            inputs)
        if "layers.spice_annotations" in features:
            package(
                "spice-annotation",
                head
                + 'projection="rectangular"\n'
                + tail
                + 'spice_annotations=["annotations/test.txt"]\n[spice]\nkernels=["target.bsp"]\nbodies=[]\n',
                {
                    "target.bsp": (fixtures / "spice-annotation-target.bsp").read_bytes(),
                    "annotations/test.txt": b"-32 {} relative_to=399 image=dot.png\n",
                    "images/dot.png": png_fixture(),
                },
            )
        if "layers.spice_annotations.light_time.v1" in features:
            package("spice-annotation-apparent", head + 'projection="rectangular"\nlight_time=true\n' + tail + 'spice_annotations=["annotations/test.txt"]\n[spice]\nkernels=["target.bsp"]\nbodies=[]\n', {"target.bsp":(fixtures/"spice-annotation-target.bsp").read_bytes(),"annotations/test.txt":b'-32 {} relative_to=399 color=0xff0000 symbolsize=4\n'})
        if "camera.naif_light_time.v1" in features:
            for name,camera in (("observer",'projection="rectangular"\nobserver_naif_id=-32\n'),("aim",'projection="globe"\nobserver_body="moon"\naim_naif_id=-32\nfield_of_view_deg=20\n')):
                package("naif-"+name+"-apparent",head+camera+'light_time=true\n'+tail+'[spice]\nkernels=["reference.bsp", "target.bsp"]\nbodies=[]\n', {"reference.bsp":(fixtures/"spice-annotation-reference.bsp").read_bytes(),"target.bsp":(fixtures/"spice-annotation-target.bsp").read_bytes()})
        for name, camera in (
            ("observer_naif_id", 'projection="rectangular"\nobserver_naif_id=-32\n'),
            ("aim_naif_id", 'observer_body="earth"\naim_naif_id=-32\nfield_of_view_deg=30\n'),
        ):
            if "camera." + name in features:
                package(
                    name,
                    head + camera + tail + '[spice]\nkernels=["reference.bsp"]\nbodies=[]\n',
                    {"reference.bsp": (fixtures / "spice-annotation-reference.bsp").read_bytes()},
                )

def check(launcher, renderer, zsh, reference=None, require_toml_runtime=False, require_replay=False, renderer_source=None):
    with tempfile.TemporaryDirectory(prefix="xplanet-v2-cross-check-") as scratch:
        scratch = Path(scratch).resolve()
        project = scratch / "project"
        project.mkdir()
        shutil.copytree(
            launcher / "scripts", project / "scripts", ignore=shutil.ignore_patterns("__pycache__")
        )
        home = scratch / "home"
        home.mkdir()
        config = project / "config"
        config.mkdir()
        bins = scratch / "bin"
        bins.mkdir()
        (bins / "xplanet2").symlink_to(renderer)
        env = {
            "HOME": str(home),
            "TMPDIR": str(scratch),
            "PATH": os.defpath,
            "TZ": "UTC",
            "PYTHONPATH": str(launcher / "scripts"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }

        # Use a recording legacy stand-in to prove which interface the launcher
        # selects, even when both executables are present. Do not run launchd.
        legacy = scratch / "legacy-renderer"
        legacy_called = scratch / "legacy-called"
        legacy.write_text(f"#!/bin/sh\n: > {shlex.quote(str(legacy_called))}\n", encoding="utf-8")
        legacy.chmod(0o700)
        definition = config / "xp.def"
        definition.write_text(
            f"XPLANET_BIN={shlex.quote(str(legacy))}\n"
            f"XPLANET_HOME={shlex.quote(str(project))}\n"
            f"XPLANET_CONFIG={shlex.quote(str(config))}\n"
            "XPLANET_PROJECTION=orthographic\nXPLANET_LONGITUDE=0\n",
            encoding="utf-8",
        )
        launch = [zsh, project / "scripts/xplanet.sh"]
        legacy_conf = project / "old.conf"
        config.joinpath("xp.conf").write_text("[earth]\n", encoding="utf-8")
        run([*launch, "preview"], project, env | {"PATH": f"{bins}{os.pathsep}{os.defpath}"})
        require(legacy_called.exists(), "PATH alone selected v2 in a legacy checkout")
        legacy_called.unlink()

        # Use an actual imported scene with a redistributable synthetic texture.
        directory = project / "images"
        directory.mkdir()
        texture = directory / "day.png"
        texture.write_bytes(png_fixture())
        legacy_conf.write_text("[earth]\nmap=day.png\n", encoding="utf-8")
        scene = project / "earth.scene.toml"
        legacy_args = [
            "-target",
            "earth",
            "-projection",
            "orthographic",
            "-latitude",
            "18",
            "-longitude",
            "-70",
            "-date",
            "20261204.034200",
            "-geometry",
            f"{WIDTH}x{HEIGHT}",
            "-starfreq",
            "0",
        ]
        run(
            [renderer, "--import-legacy", legacy_conf, "--write", scene.name, "--", *legacy_args],
            project,
            env,
        )
        if require_toml_runtime:
            for command in (
                ["-config", legacy_conf, *legacy_args, "-output", "-"],
                ["--validate", "-config", legacy_conf, *legacy_args],
                ["--frame-pipe", f"{WIDTH}x{HEIGHT}", "-config", legacy_conf, *legacy_args],
                ["--frame-worker", f"{WIDTH}x{HEIGHT}", "-config", legacy_conf],
                ["--frame-worker-rgbx", f"{WIDTH}x{HEIGHT}", "-config", legacy_conf],
                [*legacy_args, "-output", "-"],
            ):
                refused = subprocess.run(
                    [renderer, *command],
                    cwd=project,
                    env=env,
                    capture_output=True,
                    timeout=15,
                )
                require(
                    refused.returncode != 0
                    and not refused.stdout
                    and b"--import-legacy" in refused.stderr,
                    f"legacy runtime did not refuse with migration guidance: {command}",
                )
        # Pin an absolute renderer outside PATH and a fixed clock. Opening the
        # workspace in v2 must not read the legacy definition.
        definition.write_text("return 74\n", encoding="utf-8")
        managed = config / "xplanet.toml"
        shutil.copy2(scene, managed)
        config.joinpath("launcher.toml").write_text(
            "schema_version = 1\n[desktop]\nlive = false\n"
            f"[renderer]\npath = {json.dumps(str(renderer))}\n",
            encoding="utf-8",
        )
        packaged = project / ".state/xplanet/bin"
        packaged.mkdir(parents=True)
        shutil.copy2(renderer, packaged / "xplanet2")
        baseline = rgb_from_png(run([renderer, "--scene", scene, "--output", "-"], project, env))
        if reference is not None:
            version = run([reference, "-version"], project, env).decode("utf-8")
            require("1.6.2" in version, "migration reference must be C++ Xplanet 1.6.2")
            frame = scratch / "legacy-reference.png"
            run(
                [
                    reference,
                    "-config",
                    legacy_conf,
                    "-searchdir",
                    project,
                    *legacy_args,
                    "-num_times",
                    "1",
                    "-output",
                    frame,
                ],
                project,
                env,
            )
            require(
                rgb_from_png(frame.read_bytes()) == baseline,
                "imported TOML differs from the C++ 1.6.2 configuration",
            )

        run([*launch, "render"], project, env)
        require(
            rgb_from_png((project / "output/preview/earth-render.png").read_bytes()) == baseline,
            "launcher render differs from the imported TOML in a minimal PATH",
        )
        require(not legacy_called.exists(), "TOML path ran the legacy renderer")

        selected = config / "desktop-v2.scene"
        selected.write_bytes(
            run(
                [renderer, "--toml-handoff-v1", "review", project, scene.name],
                project,
                env,
            )
        )
        require(
            asyncio.run(
                edit_preview(launcher, scene, renderer, project_root=project, default=True)
            )
            == baseline,
            "bare Configurator preview differs from the verified selected scene",
        )
        forbidden = scratch / "python-bootstrap-called"
        wrappers = {project / "scripts" / name for name in ("run-configurator", "run-totalmarker")}
        saved = {path: path.read_bytes() for path in wrappers}
        for path in wrappers:
            path.write_text("#!/bin/sh\n" + f": > {shlex.quote(str(forbidden))}\nexit 99\n")
        run([*launch, "render"], project, env | {"TOTALMARKER_PYTHON": "/missing-python"})
        require(not forbidden.exists(), "selected TOML invoked a Python bootstrap")
        last_good = (project / "output/preview/earth-render.png").read_bytes()
        original_scene = scene.read_bytes()
        scene.write_bytes(original_scene + b"\n# stale\n")
        refused = subprocess.run([*launch, "render"], cwd=project, env=env, capture_output=True)
        require(
            refused.returncode == 2
            and b"Stale TOML Configurator review" in refused.stderr
            and last_good == (project / "output/preview/earth-render.png").read_bytes()
            and not forbidden.exists(),
            "stale native receipt changed the last output or used Python",
        )
        scene.write_bytes(original_scene)
        selected.unlink()
        for path, content in saved.items():
            path.write_bytes(content)

        require(
            asyncio.run(edit_preview(launcher, scene, renderer)) == baseline,
            "Configurator preview differs from the imported TOML",
        )
        require(
            asyncio.run(edit_preview(launcher, managed, renderer, project_root=project))
            == baseline,
            "Configurator did not use checkout-root assets for the installed TOML",
        )

        if require_replay:
            asyncio.run(check_replay(launcher, renderer, managed, project, scratch / "replay"))
            print("PASS: Configurator preview and warm export of an unsaved keyed replay")

        provenance = scratch / "provenance.json"
        provenance.write_text(
            json.dumps(
                {
                    "images/day.png": {
                        "redistribution_confirmed": True,
                        "sha256": hashlib.sha256(texture.read_bytes()).hexdigest(),
                        "source": "Synthetic test asset",
                        "license": "CC0-1.0",
                    }
                }
            ),
            encoding="utf-8",
        )
        archive = scratch / "earth.xplanet.zip"
        pack_cli = [sys.executable, "-B", "-m", "configurator.scene_pack"]
        run(
            [
                *pack_cli,
                "--export",
                managed,
                "--project-root",
                project,
                "--provenance",
                provenance,
                "--destination",
                archive,
            ],
            project,
            env,
        )
        destination = scratch / "pack-preview.png"
        run(
            [
                *launch,
                "config",
                "--preview-pack",
                archive,
                "--renderer",
                renderer,
                "--destination",
                destination,
            ],
            project,
            env | {"TOTALMARKER_PYTHON": sys.executable},
        )
        require(rgb_from_png(destination.read_bytes()) == baseline, "packed scene pixels changed")
        check_native_dependency_pack(renderer, scratch, env)
        check_advanced_scene_capabilities(renderer, scratch, env, renderer_source)
        canvas = f"{WIDTH}x{HEIGHT}"
        cold = rgb_from_png(run([renderer, "--frame-pipe", canvas, "--scene", scene], project, env))
        require(cold == baseline, "fast PNG pipe changed authored pixels")
        stream = run(
            [renderer, "--frame-worker", canvas, "--scene", scene],
            project,
            env,
            input_bytes=b"FF",
        )
        require(stream.startswith(b"XPW1"), "renderer did not return a warm frame stream")
        offset = 16
        for _ in range(2):
            count = struct.unpack_from(">I", stream, offset)[0]
            offset += 4
            require(count > 0, "warm worker withheld a valid frame")
            require(
                rgb_from_png(stream[offset : offset + count]) == cold,
                "warm worker changed authored pixels",
            )
            offset += count
        require(offset == len(stream), "extra bytes after both warm frames")
        managed.unlink()
        # A policy owns its scene choice. No dummy config/xplanet.toml is needed.
        alternate = project / "reactive.scene.toml"
        alternate.write_text(
            'schema_version = 1\n[target]\nbody = "earth"\n'
            '[camera]\nprojection = "orthographic"\n'
            '[clock]\nutc = "2026-12-04T03:42:00Z"\n'
            "[maps]\nsolid_rgb = [200, 30, 80]\n"
            f"[output]\nwidth = {WIDTH}\nheight = {HEIGHT}\n",
            encoding="utf-8",
        )
        policy = project / "reactive.toml"
        policy.write_text(
            'schema_version = 1\nbaseline = "reactive.scene.toml"\nevents = []\n',
            encoding="utf-8",
        )
        config.joinpath("launcher.toml").write_text(
            'schema_version = 1\n[desktop]\nreactive_policy = "reactive.toml"\n'
            f"[renderer]\npath = {json.dumps(str(renderer))}\n",
            encoding="utf-8",
        )
        instant = "2026-12-04T03:42:00Z"
        run([*launch, "preview", "--at", instant], project, env)
        expected = rgb_from_png(
            run(
                [renderer, "--frame-pipe", canvas, "--reactive", policy, "--at", instant],
                project,
                env,
            )
        )
        require(expected != baseline, "reactive negative control did not change pixels")
        require(
            rgb_from_png((project / "output/preview/earth-manual.png").read_bytes()) == expected,
            "launcher preview differs from the reactive selection",
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", required=True, type=Path)
    parser.add_argument("--zsh", default=shutil.which("zsh"))
    parser.add_argument("--reference-1-6-2", type=Path, help="C++ 1.6.2 pixel oracle")
    parser.add_argument("--require-toml-runtime", action="store_true")
    parser.add_argument("--require-replay", action="store_true")
    parser.add_argument("--renderer-source", type=Path, help="optional exact renderer checkout for tracked synthetic CSPICE fixtures")
    args = parser.parse_args(argv)
    if not args.zsh:
        parser.error("zsh is required")
    reference = args.reference_1_6_2.resolve(strict=True) if args.reference_1_6_2 else None
    check(
        ROOT, args.renderer.resolve(strict=True), args.zsh, reference,
        args.require_toml_runtime, args.require_replay, args.renderer_source.resolve(strict=True) if args.renderer_source else None,
    )
    if reference is not None:
        print("PASS: imported TOML matches the C++ 1.6.2 frame")
    print(
        "PASS: explicit opt-in, minimal PATH, legacy import, TOML editor/pack, reactive preview, exact authored pipe"
    )


if __name__ == "__main__":
    main()
