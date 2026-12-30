"""The v2 gallery reuses the normal editor without writing on open."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from textual.widgets import Input, Static, TextArea

from configurator.declarative import DEFAULT_TOML_SOURCE
from configurator.declarative_ui import SceneEditor
from configurator.planetary_scenes import STOCK_SCENES
from configurator.scene_gallery import gallery_draft
from tests.configurator.test_declarative_editor import fake_renderer


class GalleryUITest(unittest.IsolatedAsyncioTestCase):
    async def test_choose_preview_and_save_without_overwriting_template(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            config = root / "config"
            config.mkdir()
            template = root / STOCK_SCENES / "moon-mission-sites.scene.toml"
            template.parent.mkdir(parents=True)
            source = DEFAULT_TOML_SOURCE + "\n# Shipped template annotation.\n"
            template.write_text(source, encoding="utf-8")
            app = SceneEditor(
                config / "working.toml",
                DEFAULT_TOML_SOURCE,
                fake_renderer(root),
                project_root=root,
                launcher_root=root,
            )
            try:
                async with app.run_test(size=(80, 30)) as pilot:
                    area = app.query_one("#scene-source", TextArea)
                    area.load_text(DEFAULT_TOML_SOURCE + "\n# Personal edit.\n")
                    await pilot.click("#browse-scenes")
                    self.assertEqual(area.text, DEFAULT_TOML_SOURCE + "\n# Personal edit.\n")
                    self.assertIn(
                        "Save a copy", str(app.query_one("#scene-status", Static).content)
                    )
                    area.load_text(DEFAULT_TOML_SOURCE)
                    app.action_browse_scenes()
                    await pilot.pause()
                    await pilot.click("#gallery-cancel")
                    self.assertEqual(area.text, DEFAULT_TOML_SOURCE)
                    app.action_browse_scenes()
                    await pilot.pause()
                    await pilot.click("#gallery-moon")
                    await pilot.pause()
                    await app.active_worker.wait()
                    self.assertEqual(area.text, source)
                    self.assertEqual(app.session.project_root, root)
                    self.assertFalse(list(config.iterdir()))
                    self.assertTrue(app.gallery_unsaved)
                    await pilot.click("#review-apply")
                    await app.active_worker.wait()
                    self.assertIn(
                        "Save a copy", str(app.query_one("#scene-report", Static).content)
                    )
                    await pilot.press("f6")
                    await app.active_worker.wait()
                    await pilot.press("f5")
                    await app.active_worker.wait()
                    self.assertIsNotNone(app.session.preview_snapshot)
                    area.load_text(source + "# New draft edit.\n")
                    name = app.query_one("#save-name", Input).value
                    await pilot.click("#save")
                    await app.active_worker.wait()
                    self.assertEqual((config / name).read_text(), area.text)
                    self.assertEqual(template.read_text(), source)
                    self.assertFalse(app.gallery_unsaved)
                    self.assertFalse((config / "desktop-v2.scene").exists())
            finally:
                await app.session.close()

    def test_unlisted_scene_and_symlink_config_are_refused(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            template = root / STOCK_SCENES / "earth-september.scene.toml"
            template.parent.mkdir(parents=True)
            template.write_text(DEFAULT_TOML_SOURCE)
            with self.assertRaisesRegex(ValueError, "Choose a shipped"):
                gallery_draft(root, "../earth")
            (root / "config").symlink_to(template.parent, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "checkout config directory"):
                gallery_draft(root, "earth")
