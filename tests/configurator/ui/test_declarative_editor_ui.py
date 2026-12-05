"""Opt-in declarative editor interactions with the pinned Textual runtime."""

import json
from pathlib import Path
import tempfile
import unittest

from textual.widgets import Button, Input, Static, TextArea

from configurator.declarative import DEFAULT_SOURCE, DEFAULT_TOML_SOURCE
from configurator.declarative_ui import SceneEditor
from tests.configurator.test_declarative_editor import fake_renderer


class DeclarativeEditorUITest(unittest.IsolatedAsyncioTestCase):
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
