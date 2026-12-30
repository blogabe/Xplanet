"""Reopen a saved TOML without changing the selected desktop scene."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from textual.widgets import Button, Input, OptionList, Static, TextArea

from configurator.declarative import DEFAULT_TOML_SOURCE, SOURCE_LIMIT
from configurator.declarative_ui import SavedScenes, SceneEditor
from configurator.saved_scenes import list_saved_scenes, open_saved_scene
from tests.configurator.test_declarative_editor import fake_renderer


class SavedSceneFilesTest(unittest.TestCase):
    def test_filters_non_scenes_and_rechecks_selected_path(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            config = root / "config"
            config.mkdir()
            for name in ("z.scene.toml", "A.toml"):
                (config / name).write_text(DEFAULT_TOML_SOURCE)
            for name in ("configurator-start.scene.toml", "xplanet.example.toml"):
                (config / name).write_text(DEFAULT_TOML_SOURCE)
            (config / "launcher-copy.toml").write_text("schema_version = 1\n[maps]\n")
            (config / "totalmarker-backup.toml").write_text("[quake]\nenabled = true\n")
            (config / "unfinished.scene.toml").write_text("[target\n")
            (config / "not-a-scene.toml").write_text("[target\n")
            (config / "large.scene.toml").write_bytes(b" " * (SOURCE_LIMIT + 1))
            os.mkfifo(config / "pipe.scene.toml")
            (config / "link.scene.toml").symlink_to(config / "A.toml")
            nested = config / "nested"
            nested.mkdir()
            (nested / "hidden.scene.toml").write_text(DEFAULT_TOML_SOURCE)
            self.assertEqual(
                list_saved_scenes(root), ["A.toml", "unfinished.scene.toml", "z.scene.toml"]
            )
            self.assertEqual(
                open_saved_scene(root, "A.toml"), (config / "A.toml", DEFAULT_TOML_SOURCE)
            )
            with self.assertRaises(ValueError):
                open_saved_scene(root, "../A.toml")
            with self.assertRaises(OSError):
                open_saved_scene(root, "link.scene.toml")
            (config / "A.toml").write_text("[desktop]\n")
            with self.assertRaisesRegex(ValueError, "no longer"):
                open_saved_scene(root, "A.toml")

    def test_clockless_scene_with_default_camera_can_be_reopened(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "config").mkdir()
            name = "default-camera.toml"
            source = "schema_version = 1\n[maps]\nsolid_rgb = [1, 2, 3]\n[output]\nwidth = 32\nheight = 24\n"
            path = root / "config" / name
            path.write_text(source)
            self.assertEqual(list_saved_scenes(root), [name])
            self.assertEqual(open_saved_scene(root, name), (path, source))

    def test_refuses_a_symlink_config_root(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "config").symlink_to(root, target_is_directory=True)
            with self.assertRaises(OSError):
                list_saved_scenes(root)


class SavedSceneUITest(unittest.IsolatedAsyncioTestCase):
    async def test_save_reopen_preview_and_make_another_copy(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            config = root / "config"
            config.mkdir()
            anchor = config / "working.toml"
            anchor.write_text(DEFAULT_TOML_SOURCE)
            edited = DEFAULT_TOML_SOURCE + "\n# Keep my notes.\n"
            app = SceneEditor(
                anchor,
                DEFAULT_TOML_SOURCE,
                fake_renderer(root),
                project_root=root,
                launcher_root=root,
            )
            try:
                async with app.run_test(size=(80, 30)) as pilot:
                    source = app.query_one("#scene-source", TextArea)
                    source.load_text(edited)
                    await pilot.click("#saved-scenes")
                    self.assertIn(
                        "Save a copy", str(app.query_one("#scene-status", Static).content)
                    )
                    self.assertEqual(source.text, edited)

                    await pilot.press("f5")
                    await app.active_worker.wait()
                    old_png = app.session.preview_snapshot.path
                    self.assertTrue(old_png.exists())
                    await pilot.click("#save")
                    await app.active_worker.wait()
                    saved = config / "working-copy.toml"
                    self.assertEqual(saved.read_text(), edited)
                    await pilot.click("#saved-scenes")
                    await app.active_worker.wait()
                    await pilot.pause()
                    self.assertIsInstance(app.screen, SavedScenes)
                    options = app.screen.query_one("#saved-options", OptionList)
                    self.assertEqual(options.option_count, 2)
                    self.assertEqual(options.get_option_at_index(0).id, "working-copy.toml")
                    options.focus()
                    options.highlighted = 0
                    await pilot.press("enter")
                    await app.active_worker.wait()

                    self.assertEqual(app.anchor, saved)
                    self.assertEqual(app.session.project_root, root)
                    self.assertEqual(source.text, edited)
                    self.assertFalse(app.gallery_unsaved)
                    self.assertTrue(app.query_one("#open-png", Button).disabled)
                    self.assertFalse(old_png.exists())
                    self.assertEqual(
                        app.query_one("#save-name", Input).value, "working-copy-copy.toml"
                    )
                    await pilot.press("f6")
                    await app.active_worker.wait()
                    self.assertIn(
                        "Valid declarative scene",
                        str(app.query_one("#scene-status", Static).content),
                    )
                    await pilot.press("f5")
                    await app.active_worker.wait()
                    self.assertEqual(app.session.preview_snapshot.width, 1)

                    source.load_text(edited + "# One more edit.\n")
                    await pilot.click("#save")
                    await app.active_worker.wait()
                    self.assertEqual((config / "working-copy-copy.toml").read_text(), source.text)
                    self.assertEqual(saved.read_text(), edited)
                    self.assertEqual(anchor.read_text(), DEFAULT_TOML_SOURCE)
                    self.assertFalse((config / "desktop-v2.scene").exists())
            finally:
                await app.session.close()
