"""Native desktop handoff through the real launcher entry point, without launchd."""

import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from configurator import toml_handoff

SOURCES = Path(__file__).resolve().parents[2]
BASE = """schema_version = 1
[target]
body = "earth"
[camera]
projection = "orthographic"
[clock]
utc = "2026-12-05T00:00:00Z"
[maps]
solid_rgb = [80, 100, 130]
[output]
width = 64
height = 64
"""
FAKE = """#!/usr/bin/env python3
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import tomllib
a = sys.argv[1:]
if a == ["-version"]:
    print("Frame pipe: 1")
elif "--launcher-policy-v1" in a:
    root = Path(a[a.index("--launcher-policy-v1") + 1])
    p = root / "config/launcher.toml"
    renderer = tomllib.loads(p.read_text()).get("renderer", {}).get("path") if p.exists() else None
    print("policy\\t1\\nscene\\tconfig/xplanet.toml\\nlive\\ttrue\\ntransport\\tone-shot")
    if renderer:
        print("renderer\\t" + renderer)
elif a[0] == "--toml-handoff-v1":
    operation, root, *rest = a[1:]
    root = Path(root)
    binary = Path(sys.argv[0]).resolve()
    def stamp(path):
        st = path.stat()
        return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "size": st.st_size, "identity": [st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns]}
    def record(relative):
        return {"schema": 2, "root": str(root), "scene": relative, "renderer": str(binary),
                "source": stamp(root / relative), "binary": stamp(binary)}
    if operation == "review":
        document = tomllib.loads((root / rest[0]).read_text())
        if document.get("schema_version") != 1:
            sys.exit(2)
        if "clock" not in document:
            print("a reviewed desktop snapshot requires clock.utc", file=sys.stderr)
            sys.exit(2)
        print(json.dumps(record(rest[0]), separators=(",", ":")))
    else:
        try:
            raw = sys.stdin.buffer.read() if operation == "verify-review" else (root / "config/desktop-v2.scene").read_bytes()
            value = json.loads(raw)
            if value["schema"] != 2:
                raise ValueError
        except (OSError, ValueError, TypeError, KeyError):
            print("Invalid TOML handoff receipt", file=sys.stderr)
            sys.exit(2)
        if value != record(value["scene"]):
            print("Stale TOML Configurator review", file=sys.stderr)
            sys.exit(2)
        print(root / value["scene"])
elif "--validate" in a:
    data = tomllib.loads(sys.stdin.read() if "--stdin" in a else Path(a[a.index("--scene")+1]).read_text())
    valid = data.get("schema_version") == 1
    print(json.dumps({"schema_version":1,"valid":valid,"diagnostics":[]}))
    sys.exit(0 if valid else 2)
elif "--frame-pipe" in a:
    data = tomllib.loads(Path(a[a.index("--scene")+1]).read_text())
    if os.getenv("FIXTURE_REVIEW_CHANGE") == "1":
        scene = Path(a[a.index("--scene")+1]); scene.write_text(scene.read_text()+"# changed during render\\n")
    sys.stdout.buffer.write(b"\\x89PNG\\r\\n\\x1a\\n" + b"\\0\\0\\0\\rIHDR" + struct.pack(">II", data["output"]["width"], 64))
else:
    sys.exit(77)
"""


def fixture_renderer(path):
    real = os.getenv("XPLANET_NATIVE_HANDOFF_TEST_RENDERER")
    if real:
        shutil.copy2(real, path)
    else:
        path.write_text(FAKE.replace("#!/usr/bin/env python3", "#!" + sys.executable, 1))
        path.chmod(0o755)


class PublicationUncertaintyTests(unittest.TestCase):
    def test_interruption_after_unlink_is_not_reported_as_unchanged(self):
        with TemporaryDirectory() as path:
            root = Path(path).resolve()
            selector = root / "config" / toml_handoff.SELECTOR
            selector.parent.mkdir()
            raw = b"previous selection"
            selector.write_bytes(raw)
            unlink = os.unlink

            def interrupted(name, **kwargs):
                unlink(name, **kwargs)
                if name == toml_handoff.SELECTOR:
                    raise KeyboardInterrupt

            with (
                patch("configurator.toml_handoff.os.unlink", side_effect=interrupted),
                self.assertRaisesRegex(toml_handoff.UncertainSelection, "--show-toml-selection"),
            ):
                toml_handoff.switch(root, None, toml_handoff.selection_id(raw))
            self.assertFalse(selector.exists())
            self.assertFalse((root / ".state/xplanet/toml-selection.lock.d").exists())


class StaticNativeReceiptTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from tests.configurator.test_native_dependencies import CAPS

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for part in ("config", "archives", "images", "markers"):
            (self.root / part).mkdir()
        self.scene = self.root / "config/candidate.toml"
        self.scene.write_text(BASE + '\n[layers]\nsatellites=["archives/orbit.txt"]\n')
        (self.root / "config/xplanet.toml").write_text(BASE)
        self.assets = {
            "archives/orbit.txt": b'123456 "" image=sat.png\n',
            "archives/orbit.txt.omm.csv": b"synthetic orbital bytes",
            "images/sat.png": b"synthetic icon bytes",
        }
        for path, data in self.assets.items():
            (self.root / path).write_bytes(data)
        self.binary = self.root / "renderer"
        caps = {
            **CAPS,
            "scene_features": [
                *CAPS["scene_features"],
                "records.satellites.diagnostics.v1",
                "handoff.native_dependencies.v2",
            ],
        }
        self.binary.write_text(
            f"#!{sys.executable}\n"
            + """import hashlib,json,sys,tomllib
from pathlib import Path
args=sys.argv[1:]
def sha(data): return hashlib.sha256(data).hexdigest()
def stamp(path):
    info=path.stat(); return dict(sha256=sha(path.read_bytes()),size=info.st_size,identity=[info.st_dev,info.st_ino,info.st_mtime_ns,info.st_ctime_ns])
def inventory(root,scene):
    doc=tomllib.loads(scene.read_text()); rows=[]; layers=doc.get('layers',{})
    pairs=[]
    if layers.get('satellites'):
        pairs=[('satellite.selector','archives/orbit.txt'),('satellite.catalog','archives/orbit.txt.omm.csv'),('satellite.image','images/sat.png')]
    for path in layers.get('markers',[]):pairs.append(('layers.markers',path))
    for role,path in pairs:
        data=(root/path).read_bytes(); rows.append(dict(role=role,scope='project',path=path,sha256=sha(data),size=len(data)))
    encoded=json.dumps(rows,ensure_ascii=False,separators=(',',':')).encode()
    return dict(schema_version=1,count=len(rows),total_bytes=sum(r['size'] for r in rows),sha256=sha(encoded),entries=rows)
def record(root,relative,schema):
    binary=Path(sys.argv[0]).resolve()
    value=dict(schema=schema,root=str(root),scene=relative,renderer=str(binary),source=stamp(root/relative),binary=stamp(binary))
    if schema==4:
        report=inventory(root,root/relative);value['dependencies']={k:report[k] for k in ('schema_version','count','total_bytes','sha256')}
    return value
if args==['--capabilities']:
    print(CAPS_TEXT);sys.exit(0)
if args[0]=='--scene-dependencies-v1':
    root=Path(args[args.index('--project-root')+1]); scene=Path(args[args.index('--scene')+1]); print(json.dumps(inventory(root,scene)));sys.exit(0)
if args[0] in ('--toml-handoff-v1','--toml-handoff-v2'):
    schema=4 if args[0].endswith('v2') else 3
    mode,root,*rest=args[1:];root=Path(root)
    if mode=='review': print(json.dumps(record(root,rest[0],schema)));sys.exit(0)
    try:
        data=json.loads(sys.stdin.buffer.read() if mode=='verify-review' else (root/'config/desktop-v2.scene').read_bytes())
        if data!=record(root,data['scene'],schema):raise ValueError
    except (OSError,ValueError,TypeError,KeyError):
        print('Stale TOML Configurator review',file=sys.stderr);sys.exit(2)
    print(root/data['scene']);sys.exit(0)
sys.exit(1)
""".replace("CAPS_TEXT", repr(json.dumps(caps)))
        )
        self.binary.chmod(0o700)
        self.selector = self.root / "config/desktop-v2.scene"
        patcher = patch("configurator.toml_handoff.current_renderer", return_value=self.binary)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_schema4_static_receipt_binds_selector_companion_and_icon(self):
        raw = await toml_handoff.build_review(self.root, self.scene, fixed_files=True)
        value = toml_handoff.read_record(raw)
        self.assertEqual(value["schema"], 4)
        self.assertEqual(value["dependencies"]["count"], 3)
        self.assertFalse(self.selector.exists())
        path = self.root / "archives/orbit.txt.omm.csv"
        old = path.read_bytes()
        path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Stale TOML"):
            toml_handoff.switch(self.root, raw, "custom")
        self.assertFalse(self.selector.exists())
        path.write_bytes(old)
        fresh = await toml_handoff.build_review(self.root, self.scene, fixed_files=True)
        toml_handoff.switch(self.root, fresh, "custom")
        self.assertEqual(self.selector.read_bytes(), fresh)
        (self.root / "images/sat.png").write_bytes(b"changed icon")
        with self.assertRaisesRegex(ValueError, "Stale TOML"):
            toml_handoff.verify(self.root, fresh, self.binary)
        self.assertEqual(self.selector.read_bytes(), fresh)

    async def test_new_renderer_preserves_old_launcher_protocol_and_legacy_selection(self):
        legacy = toml_handoff.native(
            "review", self.root, self.binary, "config/candidate.toml", protocol=1
        )
        self.assertEqual(toml_handoff.read_record(legacy)["schema"], 3)
        self.assertIn("stay live", toml_handoff.receipt_summary(toml_handoff.read_record(legacy)))
        with self.assertRaisesRegex(ValueError, "Stale TOML"):
            toml_handoff.native("verify-review", self.root, self.binary, raw=legacy, protocol=2)
        toml_handoff.switch(self.root, legacy, "custom")
        self.assertEqual(self.selector.read_bytes(), legacy)
        (self.root / "images/sat.png").write_bytes(b"new ordinary asset")
        self.assertEqual(toml_handoff.verify(self.root, legacy, self.binary)[0]["schema"], 3)
        self.assertEqual(
            toml_handoff.native("verify", self.root, self.binary), (str(self.scene) + "\n").encode()
        )
        static = await toml_handoff.build_review(self.root, self.scene, fixed_files=True)
        self.assertEqual(toml_handoff.read_record(static)["schema"], 4)
        with self.assertRaisesRegex(ValueError, "Stale TOML"):
            toml_handoff.native("verify-review", self.root, self.binary, raw=static, protocol=1)

    async def test_apply_accepts_changing_files_and_keeps_them_live(self):
        (self.root / "config/totalmarker.toml").write_text('[quake]\noutput="markers/mine"\n')
        (self.root / "images/month.png").write_bytes(b"november")
        (self.root / "images/earth.png").symlink_to("month.png")
        with TemporaryDirectory() as outside:
            shared = Path(outside).resolve() / "shared"
            shared.write_text('1 2 ""\n')
            (self.root / "markers/shared").symlink_to(shared)
            paths = ["markers/mine", "markers/quake", "markers/shared", "images/earth.png"]
            for name in ("mine", "quake"):
                (self.root / "markers" / name).write_text('1 2 ""\n')
            self.scene.write_text(BASE + "\n[layers]\nmarkers=" + json.dumps(paths[:3]) + "\n")
            raw = await toml_handoff.build_review(self.root, self.scene)
            value = toml_handoff.read_record(raw)
            self.assertEqual(value["schema"], 3)
            self.assertIn("not checked", toml_handoff.receipt_summary(value))
            toml_handoff.switch(self.root, raw, "custom")
            for path in paths:
                (self.root / path).write_text('3 4 ""\n')
            self.assertEqual(
                toml_handoff.native("verify", self.root, self.binary),
                (str(self.scene) + "\n").encode(),
            )
            self.scene.write_text(self.scene.read_text() + "# edited\n")
            with self.assertRaisesRegex(ValueError, "Stale TOML"):
                toml_handoff.native("verify", self.root, self.binary)

    async def test_missing_handoff_capability_refuses_only_a_fixed_file_review(self):
        self.binary.write_text(
            self.binary.read_text().replace("handoff.native_dependencies.v2", "unknown.future.id")
        )
        raw = await toml_handoff.build_review(self.root, self.scene)
        self.assertEqual(toml_handoff.read_record(raw)["schema"], 3)
        with self.assertRaisesRegex(ValueError, "cannot make a fixed-file review"):
            await toml_handoff.build_review(self.root, self.scene, fixed_files=True)
        toml_handoff.switch(self.root, raw, "custom")
        self.assertEqual(self.selector.read_bytes(), raw)

    async def test_managed_declared_output_and_alias_are_not_static_trust(self):
        config = self.root / "config/totalmarker.toml"
        config.write_text(
            '[cloud]\nprovider="custom"\ncustom.url_template="https://cloud.example.invalid/map.jpg"\n[quake]\noutput="markers/custom-producer"\n'
        )
        path = self.root / "markers/custom-producer"
        path.write_text('1 2 ""\n')
        self.scene.write_text(BASE + '\n[layers]\nmarkers=["markers/custom-producer"]\n')
        with self.assertRaisesRegex(
            ValueError, "configured TotalMarker output.*markers/custom-producer"
        ):
            await toml_handoff.build_review(self.root, self.scene, fixed_files=True)
        self.assertFalse(self.selector.exists())
        with self.assertRaisesRegex(ValueError, "managed map alias"):
            toml_handoff._reject_mutable_dependencies(
                self.root,
                {
                    "entries": [
                        {
                            "scope": "project",
                            "path": "images/earth.png",
                            "resolved_path": "images/month.png",
                        }
                    ]
                },
            )
        with self.assertRaisesRegex(
            ValueError,
            "configured TotalMarker output.*archives/link.txt -> markers/custom-producer",
        ):
            toml_handoff._reject_mutable_dependencies(
                self.root,
                {
                    "entries": [
                        {
                            "scope": "project",
                            "path": "archives/link.txt",
                            "resolved_path": "markers/custom-producer",
                        }
                    ]
                },
            )
        toml_handoff._reject_mutable_dependencies(
            self.root,
            {
                "entries": [
                    {
                        "scope": "project",
                        "path": "archives/link.txt",
                        "resolved_path": "archives/fixed.txt",
                    }
                ]
            },
        )
        for folder in ("logs", "live", "runtime", "cache"):
            with (
                self.subTest(folder=folder),
                self.assertRaisesRegex(ValueError, f"archives/link.txt -> {folder}/generated"),
            ):
                toml_handoff._reject_mutable_dependencies(
                    self.root,
                    {
                        "entries": [
                            {
                                "scope": "project",
                                "path": "archives/link.txt",
                                "resolved_path": folder + "/generated",
                            }
                        ]
                    },
                )
        config.unlink()
        archived = self.root / "archives/fixed.txt"
        archived.write_text('1 2 ""\n')
        self.scene.write_text(BASE + '\n[layers]\nmarkers=["archives/fixed.txt"]\n')
        self.assertEqual(
            toml_handoff.read_record(
                await toml_handoff.build_review(self.root, self.scene, fixed_files=True)
            )["schema"],
            4,
        )

    async def test_post_publication_verification_failure_reports_uncertain(self):
        raw = await toml_handoff.build_review(self.root, self.scene, fixed_files=True)
        original = toml_handoff.native

        def fail(root_operation, *args, **kwargs):
            if root_operation == "verify":
                raise ValueError("changed during selection")
            return original(root_operation, *args, **kwargs)

        with (
            patch("configurator.toml_handoff.native", side_effect=fail),
            self.assertRaisesRegex(toml_handoff.UncertainSelection, "--show-toml-selection"),
        ):
            toml_handoff.switch(self.root, raw, "custom")
        self.assertEqual(self.selector.read_bytes(), raw)
        self.assertFalse((self.root / ".state/xplanet/toml-selection.lock.d").exists())

    def test_schema4_stamp_is_strict(self):
        value = {
            "schema": 4,
            "scene": "config/candidate.toml",
            "renderer": str(self.binary),
            "source": {"sha256": "0" * 64},
            "dependencies": {"schema_version": 1, "count": 0, "total_bytes": 0, "sha256": "1" * 64},
        }
        self.assertEqual(toml_handoff.read_record(json.dumps(value).encode()), value)
        for corrupt in (
            {"count": True},
            {"schema_version": 2},
            {"total_bytes": -1},
            {"sha256": "short"},
        ):
            with self.assertRaisesRegex(ValueError, "Invalid TOML handoff receipt"):
                toml_handoff.read_record(
                    json.dumps(
                        {**value, "dependencies": {**value["dependencies"], **corrupt}}
                    ).encode()
                )


@unittest.skipUnless(sys.platform == "darwin", "native launcher regression uses macOS tools")
class NativeTomlHandoffTests(unittest.TestCase):
    def setUp(self):
        base = TemporaryDirectory(prefix="xplanet-native-toml-test-", dir="/private/tmp")
        self.addCleanup(base.cleanup)
        self.root = Path(base.name).resolve()
        shutil.copytree(
            SOURCES / "scripts", self.root / "scripts", ignore=shutil.ignore_patterns("__pycache__")
        )
        self.config = self.root / "config"
        self.config.mkdir()
        self.custom = self.config / "xplanet.toml"
        self.custom.write_text(BASE)
        self.scene = self.config / "candidate.toml"
        self.scene.write_text(BASE.replace("width = 64", "width = 96"))
        self.selector = self.config / "desktop-v2.scene"
        state = self.root / ".state/xplanet/bin"
        state.mkdir(parents=True, mode=0o700)
        self.policy_binary = state / "xplanet2"
        self.binary = self.root / "override-xplanet2"
        for binary in (self.policy_binary, self.binary):
            fixture_renderer(binary)
        # The installed-policy executable and effective renderer intentionally
        # differ; use the latter for review, replacement and desktop execution.
        (self.config / "launcher.toml").write_text(
            'schema_version = 1\n[renderer]\npath = "' + str(self.binary) + '"\n'
        )
        self.receipt = self.root / "review.json"
        self.png = self.root / "output/preview/earth-render.png"
        self.env = {
            **os.environ,
            "TOTALMARKER_PYTHON": sys.executable,
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def call(self, *args, status=0):
        completed = subprocess.run(
            ["/bin/zsh", str(self.root / "scripts/xplanet.sh"), *map(str, args)],
            env=self.env,
            cwd=self.root,
            text=True,
            capture_output=True,
            timeout=40,
        )
        self.assertEqual(completed.returncode, status, completed.stdout + completed.stderr)
        return completed.stdout + completed.stderr

    def review(self, path):
        out = self.call("config", "--review-toml-handoff", self.scene, "--receipt", path)
        return out.split()[2].removesuffix(":")

    def choose(self, receipt, expected, status=0):
        return self.call(
            "config", "--select-toml-handoff", receipt, "--expect-selected", expected, status=status
        )

    def width(self):
        return struct.unpack(">I", self.png.read_bytes()[16:20])[0]

    def test_native_review_select_render_and_recover_after_same_path_reinstall(self):
        self.call("render")
        self.assertEqual(self.width(), 64)
        first = self.review(self.receipt)
        self.assertFalse(self.selector.exists())
        self.assertEqual(stat.S_IMODE(self.receipt.stat().st_mode), 0o600)
        self.choose(self.receipt, "custom")
        self.assertEqual(self.selector.read_bytes(), self.receipt.read_bytes())
        self.assertIn("review current", self.call("config", "--show-toml-selection"))
        self.assertEqual(
            self.call("--v2-configurator-context").splitlines(),
            [str(self.binary), "project", str(self.scene)],
        )
        self.call("render")
        self.assertEqual(self.width(), 96)
        former = self.png.read_bytes()
        # Replace the actual renderer's inode while saving identical bytes.
        replacement = self.binary.with_suffix(".new")
        shutil.copy2(self.binary, replacement)
        old_bytes = self.binary.read_bytes()
        replacement.replace(self.binary)
        self.assertEqual(self.binary.read_bytes(), old_bytes)
        self.assertIn("Stale TOML Configurator review", self.call("render", status=2))
        # Stale start must refuse before touching launchd.
        self.assertIn("Stale TOML Configurator review", self.call("start", status=2))
        self.assertEqual(self.png.read_bytes(), former)
        inspection = self.call("config", "--show-toml-selection")
        self.assertIn(first, inspection)
        self.assertIn("Recorded scene (not verified): config/candidate.toml", inspection)
        self.assertEqual(
            self.call("--v2-configurator-context").splitlines(),
            [
                str(self.binary),
                "recovery",
                str(self.custom),
                "xplanet recovery: The renderer or the reviewed scene changed.",
            ],
        )
        self.assertEqual(self.selector.read_bytes(), self.receipt.read_bytes())
        self.assertIn("Stale TOML Configurator review", self.choose(self.receipt, first, status=2))
        second_receipt = self.root / "fresh.json"
        second = self.review(second_receipt)
        self.assertNotEqual(first, second)
        self.assertIn("differs", self.choose(second_receipt, "custom", status=2))
        self.choose(second_receipt, first)
        self.call("render")
        self.assertEqual(self.width(), 96)
        self.call("config", "--use-custom-toml", "--expect-selected", second)
        self.call("render")
        self.assertEqual(self.width(), 64)

    @unittest.skipIf(
        os.getenv("XPLANET_NATIVE_HANDOFF_TEST_RENDERER"), "stub-specific capability refusal"
    )
    def test_review_refuses_unadvertised_scene_feature_before_receipt(self):
        self.scene.write_text(BASE.replace("[maps]", '[maps]\nquality = "legacy"'))
        self.assertIn(
            "maps.quality",
            self.call(
                "config", "--review-toml-handoff", self.scene, "--receipt", self.receipt, status=2
            ),
        )
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.selector.exists())

    @unittest.skipIf(
        os.getenv("XPLANET_NATIVE_HANDOFF_TEST_RENDERER"), "legacy stub-specific receipt coverage"
    )
    def test_satellite_receipt_review_preserves_legacy_apply(self):
        (self.root / "satellites").mkdir()
        (self.root / "satellites/test").write_text('25544 "ISS" color=red\n')
        (self.root / "satellites/test.tle").write_text("synthetic orbit")
        self.scene.write_text(BASE + '\n[layers]\nsatellites = ["satellites/test"]\n')
        first = self.review(self.receipt)
        self.assertEqual(toml_handoff.read_record(self.receipt.read_bytes())["schema"], 2)
        out = self.choose(self.receipt, "custom")
        self.assertIn("stay live", out)
        self.assertEqual(self.selector.read_bytes(), self.receipt.read_bytes())
        self.assertIn(first, self.call("config", "--show-toml-selection"))
        self.call("render")
        self.assertEqual(self.width(), 64)

    @unittest.skipIf(os.getenv("XPLANET_NATIVE_HANDOFF_TEST_RENDERER"), "stub mutation test")
    def test_preview_keeps_last_frame_when_review_changes_mid_render(self):
        self.review(self.receipt)
        self.choose(self.receipt, "custom")
        self.call("render")
        old = self.png.read_bytes()
        self.env["FIXTURE_REVIEW_CHANGE"] = "1"
        self.assertIn("Stale TOML Configurator review", self.call("render", status=2))
        self.assertEqual(self.png.read_bytes(), old)
        self.assertEqual(self.selector.read_bytes(), self.receipt.read_bytes())

    @unittest.skipIf(
        os.getenv("XPLANET_NATIVE_HANDOFF_TEST_RENDERER"), "stub-specific lexical gate"
    )
    def test_legacy_review_refuses_explicit_new_marker_grammar(self):
        (self.root / "markers").mkdir()
        marker = self.root / "markers/test"
        marker.write_text("position=Sun {}\n")
        self.scene.write_text(BASE + '\n[layers]\nmarkers=["markers/test"]\n')
        rejection = self.call(
            "config", "--review-toml-handoff", self.scene, "--receipt", self.receipt, status=2
        )
        self.assertIn("records.markers.body_position.v1", rejection)
        self.assertFalse(self.receipt.exists())
        marker.write_text('1 2 ""\n')
        self.review(self.receipt)
        self.choose(self.receipt, "custom")
        self.assertTrue(self.selector.is_file())

    @unittest.skipIf(
        os.getenv("XPLANET_NATIVE_HANDOFF_TEST_RENDERER"), "stub-specific shell routing witness"
    )
    def test_shell_v2_receipt_routes_to_explicit_protocol_never_falls_back(self):
        script = self.binary.read_text()
        insertion = """
if a[0] in ('--toml-handoff-v1','--toml-handoff-v2') and a[1]=='verify':
    root=Path(a[2]); log=root/'protocol.log'
    with log.open('a') as out:out.write(a[0]+'\\n')
    value=json.loads((root/'config/desktop-v2.scene').read_bytes())
    if a[0]!='--toml-handoff-v2' or value.get('stale'):
        print('native v2 receipt refused',file=sys.stderr);sys.exit(2)
    print(root/'config/candidate.toml');sys.exit(0)
"""
        self.binary.write_text(
            script.replace("a = sys.argv[1:]\n", "a = sys.argv[1:]\n" + insertion)
        )
        self.selector.write_text('{"schema":4}')
        self.assertIn(str(self.scene), self.call("--v2-configurator-context"))
        self.call("render")
        self.assertEqual(self.width(), 96)
        self.assertTrue(
            all(
                line == "--toml-handoff-v2"
                for line in (self.root / "protocol.log").read_text().splitlines()
            )
        )
        prior = self.png.read_bytes()
        self.selector.write_text('{"schema":4,"stale":true}')
        self.assertIn("native v2 receipt refused", self.call("render", status=2))
        self.assertEqual(prior, self.png.read_bytes())
        self.assertTrue(
            all(
                line == "--toml-handoff-v2"
                for line in (self.root / "protocol.log").read_text().splitlines()
            )
        )

    def test_review_requires_fixed_clock_while_editor_can_preview_live(self):
        self.scene.write_text(BASE.replace('[clock]\nutc = "2026-12-05T00:00:00Z"\n', ""))
        self.assertIn(
            "requires clock.utc",
            self.call(
                "config", "--review-toml-handoff", self.scene, "--receipt", self.receipt, status=2
            ),
        )
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.selector.exists())

    def test_selection_lock_is_preserved_and_inspectable(self):
        self.review(self.receipt)
        lock = self.root / ".state/xplanet/toml-selection.lock.d"
        lock.mkdir(mode=0o700)
        identity = lock.stat().st_ino
        refusal = self.choose(self.receipt, "custom", status=2)
        self.assertIn("--show-toml-selection", refusal)
        self.assertIn("docs/configurator/declarative-scenes.md", refusal)
        self.assertEqual(lock.stat().st_ino, identity)
        self.assertFalse(self.selector.exists())
        self.assertIn("Desktop selection: custom", self.call("config", "--show-toml-selection"))

    def test_scene_changes_and_legacy_conflicts_are_refused(self):
        first = self.review(self.receipt)
        self.choose(self.receipt, "custom")
        self.scene.write_text(self.scene.read_text() + "# changed since review\n")
        self.assertIn("Stale TOML Configurator review", self.call("render", status=2))
        self.call("config", "--use-custom-toml", "--expect-selected", first)
        old = self.config / "desktop.scene"
        old.symlink_to("not-present")
        self.assertIn(
            "Clear the legacy",
            self.call(
                "config",
                "--review-toml-handoff",
                self.scene,
                "--receipt",
                self.root / "new.json",
                status=2,
            ),
        )
        for command in (("render",), ("start",), ("--v2-configurator-context",)):
            error = self.call(*command, status=2)
            self.assertIn("config --show-selection", error)
            self.assertIn("config --use-legacy --expect-selected CURRENT_ID", error)
        self.assertTrue(old.is_symlink())
        self.assertFalse(self.selector.exists())

    def test_bad_receipt_never_falls_back_to_custom_scene(self):
        self.selector.write_bytes(b"not JSON")
        self.assertIn("Invalid TOML handoff receipt", self.call("render", status=2))
        self.assertFalse(self.png.exists())

    def test_explicit_fresh_review_can_replace_obsolete_receipt(self):
        from hashlib import sha256

        old = b'{"schema":1}'
        self.selector.write_bytes(old)
        self.assertIn("Invalid TOML handoff receipt", self.call("render", status=2))
        self.review(self.receipt)
        self.assertEqual(self.selector.read_bytes(), old)
        self.choose(self.receipt, sha256(old).hexdigest())
        self.call("render")
        self.assertEqual(self.width(), 96)

    def test_no_v2_policy_never_executes_legacy_when_native_state_exists(self):
        self.custom.unlink()
        (self.config / "launcher.toml").unlink()
        self.selector.symlink_to("not-present")
        for command in ("preview", "render", "start"):
            self.assertIn("a TOML Configurator scene is selected", self.call(command, status=2))

    def test_foreground_worker_passes_reviewed_toml_to_packaged_presenter_entry(self):
        presenter = self.root / "xplanet-desktop"
        trace = self.root / "presenter.json"
        presenter.write_text(
            "#!" + sys.executable + "\n"
            "import json, sys\n"
            "from pathlib import Path\n"
            f"Path({str(trace)!r}).write_text(json.dumps(sys.argv[1:]))\n"
        )
        presenter.chmod(0o700)
        self.review(self.receipt)
        self.choose(self.receipt, "custom")
        worker = self.root / "scripts/lib/xplanet/desktop.zsh"

        def run_worker():
            return subprocess.run(
                ["/bin/zsh", str(worker)],
                env=self.env,
                cwd=self.root,
                text=True,
                capture_output=True,
                timeout=30,
            )

        outcome = run_worker()
        self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
        args = json.loads(trace.read_text())
        self.assertEqual(args[0:2], [str(self.binary), str(self.root)])
        self.assertEqual(
            args[args.index("--") + 1 :],
            ["--scene", str(self.scene), "--project-root", str(self.root)],
        )
        trace.unlink()
        self.scene.write_text(self.scene.read_text() + "# changed since review\n")
        outcome = run_worker()
        self.assertEqual(outcome.returncode, 2, outcome.stdout + outcome.stderr)
        self.assertIn("Stale TOML Configurator review", outcome.stderr)
        self.assertFalse(trace.exists())
