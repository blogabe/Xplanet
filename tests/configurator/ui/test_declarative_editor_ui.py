"""Opt-in declarative editor interactions with the pinned Textual runtime."""

import asyncio
from contextlib import redirect_stdout
import io
import json
import os
import shutil
import struct
import sys
from pathlib import Path
import tempfile
import unittest
import zlib
from unittest.mock import patch

from textual.css.query import NoMatches
from textual.widgets import Button, Input, Static, TextArea

from configurator.declarative import DEFAULT_SOURCE, DEFAULT_TOML_SOURCE
from configurator.declarative_ui import DiscardDraft, report_editor_outcome, SceneEditor
from configurator.selection import UncertainSelection
from tests.configurator.test_declarative_editor import fake_renderer
from tests.configurator.test_toml_handoff import BASE, SOURCES, fixture_renderer


def solid_png(red, green, blue):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    rows = (b"\0" + bytes((red, green, blue)) * 8) * 4
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 4, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


class DeclarativeEditorUITest(unittest.IsolatedAsyncioTestCase):
    async def click_review_dialog(self, pilot, selector):
        # Finishing the review worker queues the modal; it does not wait for
        # Textual to mount and lay out the modal's buttons.
        async with asyncio.timeout(10):
            while True:
                await pilot.pause()
                try:
                    button = pilot.app.screen.query_one(selector, Button)
                except NoMatches:
                    await asyncio.sleep(0.01)
                    continue
                if button.is_mounted and button.region.width and button.region.height:
                    break
                await asyncio.sleep(0.01)
        self.assertTrue(await pilot.click(selector))

    async def test_opt_in_editor_edits_validates_and_saves_copy(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path).resolve()
            anchor = root / "source.json"
            anchor.write_text(DEFAULT_SOURCE)
            app = SceneEditor(anchor, DEFAULT_SOURCE, fake_renderer(root))
            try:
                async with app.run_test(size=(106, 34)) as pilot:
                    text = app.query_one("#scene-source", TextArea)
                    updated = json.loads(DEFAULT_SOURCE)
                    updated["camera"]["latitude_deg"] = 0
                    text.load_text(json.dumps(updated))
                    await pilot.press("f6")
                    await app.active_worker.wait()
                    self.assertIn(
                        "Valid declarative scene.",
                        str(app.query_one("#scene-status", Static).content),
                    )
                    await pilot.press("f5")
                    await app.active_worker.wait()
                    self.assertFalse(app.query_one("#open-png", Button).disabled)
                    self.assertTrue(app.session.preview_snapshot.path.is_file())
                    self.assertEqual(app.query_one("#save-name", Input).value, "source-copy.json")
                    await pilot.click("#save")
                    await app.active_worker.wait()
                    self.assertEqual(anchor.read_text(), DEFAULT_SOURCE)
                    self.assertEqual(json.loads((root / "source-copy.json").read_text()), updated)
            finally:
                await app.session.close()

    async def test_toml_draft_keeps_comments_and_recognized_copy_name(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path).resolve()
            anchor = root / "source.scene.toml"
            anchor.write_text(DEFAULT_TOML_SOURCE)
            updated = DEFAULT_TOML_SOURCE + "# Keep this author comment.\n"
            app = SceneEditor(anchor, DEFAULT_TOML_SOURCE, fake_renderer(root))
            try:
                async with app.run_test(size=(106, 34)) as pilot:
                    app.query_one("#scene-source", TextArea).load_text(updated)
                    await pilot.press("f6")
                    await app.active_worker.wait()
                    self.assertIn(
                        "Valid declarative scene.",
                        str(app.query_one("#scene-status", Static).content),
                    )
                    await pilot.press("f5")
                    await app.active_worker.wait()
                    self.assertFalse(app.query_one("#open-png", Button).disabled)
                    filename = app.query_one("#save-name", Input).value
                    self.assertEqual(filename, "source-copy.scene.toml")
                    await pilot.click("#save")
                    await app.active_worker.wait()
                    self.assertEqual(anchor.read_text(), DEFAULT_TOML_SOURCE)
                    self.assertEqual((root / filename).read_text(), updated)
            finally:
                await app.session.close()

    async def test_repeated_ctrl_q_keeps_one_discard_confirmation(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path).resolve()
            anchor = root / "scene.toml"
            anchor.write_text(BASE)
            app = SceneEditor(anchor, BASE, fake_renderer(root))
            try:
                async with app.run_test(size=(106, 34)) as pilot:
                    draft = BASE + "# unsaved\n"
                    app.query_one("#scene-source", TextArea).load_text(draft)
                    await pilot.press("ctrl+q")
                    await pilot.pause()
                    confirmation = app.screen
                    self.assertIsInstance(confirmation, DiscardDraft)
                    await pilot.press("ctrl+q")
                    await pilot.pause()
                    self.assertIs(app.screen, confirmation)
                    await pilot.press("escape")
                    self.assertEqual(app.query_one("#scene-source", TextArea).text, draft)
                    self.assertEqual(anchor.read_text(), BASE)
            finally:
                await app.session.close()

    async def test_uncertain_apply_is_preserved_through_save_and_exit(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path).resolve()
            anchor = root / "scene.toml"
            anchor.write_text(BASE)
            app = SceneEditor(anchor, BASE, fake_renderer(root), launcher_root=root)
            try:
                async with app.run_test(size=(106, 34)) as pilot:
                    with patch(
                        "configurator.toml_handoff.switch",
                        side_effect=UncertainSelection("Injected interruption"),
                    ):
                        app.finish_apply(True, b"receipt", "custom", BASE)
                    report = str(app.query_one("#scene-report", Static).content)
                    self.assertIn("--show-toml-selection", report)
                    await pilot.click("#save")
                    await app.active_worker.wait()
                    status = str(app.query_one("#scene-status", Static).content)
                    self.assertIn("Previous Apply still needs inspection", status)
                    self.assertTrue(app.last_saved_result.is_file())
                    output = io.StringIO()
                    with redirect_stdout(output):
                        self.assertEqual(report_editor_outcome(app), 5)
                    self.assertIn("Apply result uncertain", output.getvalue())
                    self.assertNotIn("Desktop unchanged", output.getvalue())
            finally:
                await app.session.close()

    @unittest.skipUnless(sys.platform == "darwin", "requires the native launcher")
    async def test_applied_scene_keeps_changing_files_live(self):
        with tempfile.TemporaryDirectory(dir="/private/tmp") as path:
            root = Path(path).resolve() / "checkout"
            shutil.copytree(
                SOURCES / "scripts",
                root / "scripts",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            for name in ("config", "images", "markers"):
                (root / name).mkdir()
            # The monthly map link, TotalMarker output and a link outside the checkout.
            for name, color in (("november", (200, 0, 0)), ("december", (0, 0, 200))):
                (root / f"images/{name}.png").write_bytes(solid_png(*color))
            month = root / "images/earth.png"
            month.symlink_to("november.png")
            (root / "config/totalmarker.toml").write_text('[quake]\noutput = "markers/mine"\n')
            outside = root.parent / "shared-markers"
            outside.write_text('0 0 "" color=0xffffff\n')
            (root / "markers/shared").symlink_to(outside)
            quakes = root / "markers/mine"
            quakes.write_text('10 10 "" color=0xffffff\n')
            source = BASE.replace("solid_rgb = [80, 100, 130]", 'day = "images/earth.png"')
            source += '\n[layers]\nmarkers = ["markers/mine", "markers/shared"]\n'
            anchor = root / "config/xplanet.toml"
            anchor.write_text(source)
            renderer = root / ".state/xplanet/bin/xplanet2"
            renderer.parent.mkdir(parents=True, mode=0o700)
            fixture_renderer(renderer)
            selector = root / "config/desktop-v2.scene"

            async def render():
                child = await asyncio.create_subprocess_exec(
                    str(root / "scripts/xplanet.sh"),
                    "render",
                    cwd=root,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                output, _ = await asyncio.wait_for(child.communicate(), timeout=30)
                self.assertEqual(child.returncode, 0, output.decode())
                return (root / "output/preview/earth-render.png").read_bytes()

            app = SceneEditor(anchor, source, renderer, project_root=root, launcher_root=root)
            try:
                async with app.run_test(size=(106, 34)) as pilot:
                    await pilot.click("#review-apply")
                    await app.active_worker.wait()
                    await self.click_review_dialog(pilot, "#confirm-apply")
                    self.assertTrue(
                        selector.is_file(), str(app.query_one("#scene-report", Static).content)
                    )
            finally:
                await app.session.close()
            receipt = selector.read_bytes()
            frames = [await render()]
            month.unlink()
            month.symlink_to("december.png")
            frames.append(await render())
            quakes.write_text('-10 -20 "" color=0xffff00\n')
            frames.append(await render())
            outside.write_text('20 20 "" color=0x00ff00\n')
            frames.append(await render())
            self.assertEqual(selector.read_bytes(), receipt)
            if os.getenv("XPLANET_NATIVE_HANDOFF_TEST_RENDERER"):
                self.assertEqual(len(set(frames)), 4, "a changed file did not reach the frame")

    @unittest.skipUnless(sys.platform == "darwin", "requires the native launcher")
    async def test_review_cancel_refuse_stale_then_apply_saved_toml(self):
        with tempfile.TemporaryDirectory(dir="/private/tmp") as path:
            root = Path(path).resolve()
            shutil.copytree(
                SOURCES / "scripts",
                root / "scripts",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            folder = root / "config"
            folder.mkdir()
            (folder / "xplanet.toml").write_text(BASE)
            anchor = folder / "source.scene.toml"
            anchor.write_text(BASE)
            renderer = root / ".state/xplanet/bin/xplanet2"
            renderer.parent.mkdir(parents=True, mode=0o700)
            fixture_renderer(renderer)
            selector = folder / "desktop-v2.scene"
            app = SceneEditor(anchor, BASE, renderer, project_root=root, launcher_root=root)
            try:
                async with app.run_test(size=(106, 34)) as pilot:
                    await pilot.click("#review-apply")
                    await app.active_worker.wait()
                    async with asyncio.timeout(10):
                        while True:
                            await pilot.pause()
                            try:
                                summary = app.screen.query_one("#apply-review-summary", Static)
                            except NoMatches:
                                await asyncio.sleep(0.01)
                                continue
                            break
                    self.assertIn("Fixed UTC: 2026-12-05T00:00:00Z", str(summary.content))
                    await self.click_review_dialog(pilot, "#cancel-apply")
                    self.assertFalse(selector.exists())

                    app.query_one("#scene-source", TextArea).load_text(
                        BASE.replace("width = 64", "width = 96")
                    )
                    await pilot.click("#review-apply")
                    await app.active_worker.wait()
                    self.assertIn(
                        "Save a copy", str(app.query_one("#scene-report", Static).content)
                    )
                    await pilot.click("#save")
                    await app.active_worker.wait()
                    output = app.last_save
                    self.assertIsNotNone(output)

                    await pilot.click("#review-apply")
                    await app.active_worker.wait()
                    replacement = renderer.with_name("replacement")
                    shutil.copy2(renderer, replacement)
                    replacement.replace(renderer)
                    await self.click_review_dialog(pilot, "#confirm-apply")
                    self.assertFalse(selector.exists())
                    self.assertIn(
                        "Apply refused", str(app.query_one("#scene-status", Static).content)
                    )

                    await pilot.click("#review-apply")
                    await app.active_worker.wait()
                    await self.click_review_dialog(pilot, "#confirm-apply")
                    self.assertEqual(
                        json.loads(selector.read_bytes())["scene"], "config/" + output.name
                    )
                    self.assertEqual(anchor.read_text(), BASE)
                    self.assertIn(
                        "Running display unchanged",
                        str(app.query_one("#scene-status", Static).content),
                    )
                    completed = await asyncio.create_subprocess_exec(
                        str(root / "scripts/xplanet.sh"),
                        "render",
                        cwd=root,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.STDOUT,
                    )
                    (diagnostics, _) = await asyncio.wait_for(completed.communicate(), timeout=30)
                    self.assertEqual(completed.returncode, 0, diagnostics.decode())
                    frame = (root / "output/preview/earth-render.png").read_bytes()
                    self.assertEqual(struct.unpack(">I", frame[16:20])[0], 96)
            finally:
                await app.session.close()
