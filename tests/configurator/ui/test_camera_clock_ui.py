from pathlib import Path
import tomllib
from tempfile import TemporaryDirectory
import unittest

from textual.widgets import Button, Checkbox, Input, Select, Static, TextArea

from configurator.camera_clock_ui import CameraClock
from configurator.declarative import DEFAULT_TOML_SOURCE
from configurator.declarative_ui import SceneEditor
from tests.configurator.test_declarative_editor import fake_renderer


class CameraClockUI(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_cancel_and_preview_edit_only_the_draft(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            anchor = root / "original.toml"
            source = DEFAULT_TOML_SOURCE + "\n# Work in progress\n"
            anchor.write_text(source)
            app = SceneEditor(anchor, source, fake_renderer(root), project_root=root)
            try:
                async with app.run_test(size=(80, 30)) as pilot:
                    await pilot.click("#camera-clock")
                    self.assertIsInstance(app.screen, CameraClock)
                    app.screen.query_one("#camera-latitude", Input).value = "91"
                    await pilot.click("#camera-clock-preview")
                    self.assertIsInstance(app.screen, CameraClock)
                    self.assertIn(
                        "between -90 and 90",
                        str(app.screen.query_one("#camera-clock-error", Static).content),
                    )
                    await pilot.click("#camera-clock-cancel")
                    self.assertEqual(app.current_text(), source)

                    await pilot.click("#camera-clock")
                    app.screen.query_one("#camera-projection", Select).value = "rectangular"
                    app.screen.query_one("#camera-latitude", Input).value = "-15"
                    app.screen.query_one("#scene-clock", Select).value = "live"
                    await pilot.pause()
                    self.assertTrue(app.screen.query_one("#camera-utc", Input).disabled)
                    await pilot.click("#camera-clock-preview")
                    await pilot.pause()
                    await app.active_worker.wait()
                    text = app.query_one("#scene-source", TextArea).text
                    self.assertIn('projection = "rectangular"', text)
                    self.assertIn("latitude_deg = -15.0", text)
                    self.assertIn("# Work in progress", text)
                    self.assertNotIn("[clock]", text)
                    self.assertEqual(anchor.read_text(), source)
                    self.assertEqual(app.saved_text, source)
                    self.assertEqual(app.session.preview_snapshot.width, 1)
            finally:
                await app.session.close()

    async def test_projection_radius_is_preserved_unless_explicitly_cleared_in_draft(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            anchor = root / "original.toml"
            source = DEFAULT_TOML_SOURCE.replace("[camera]", "[camera]\nradius_percent = 45")
            anchor.write_text(source)
            app = SceneEditor(anchor, source, fake_renderer(root), project_root=root)
            try:
                async with app.run_test(size=(80, 34)) as pilot:
                    await pilot.click("#camera-clock")
                    form = app.screen
                    projection = form.query_one("#camera-projection", Select)
                    clear = form.query_one("#camera-clear-radius", Checkbox)
                    self.assertTrue(clear.disabled)
                    projection.value = "mercator"
                    await pilot.pause()
                    self.assertFalse(clear.disabled)
                    await pilot.click("#camera-clock-preview")
                    self.assertIs(app.screen, form)
                    self.assertIn(
                        "camera.radius_percent",
                        str(form.query_one("#camera-clock-error", Static).content),
                    )
                    self.assertEqual(app.current_text(), source)
                    clear.value = True
                    projection.value = "rectangular"
                    await pilot.pause()
                    self.assertFalse(clear.value, "Changing projections must reset approval")
                    clear.value = True
                    form.query_one("#camera-clock-preview", Button).press()
                    await pilot.pause()
                    self.assertIsNot(app.screen, form)
                    await app.active_worker.wait()
                    self.assertEqual(
                        tomllib.loads(app.current_text())["camera"]["projection"], "rectangular"
                    )
                    self.assertNotIn("radius_percent", tomllib.loads(app.current_text())["camera"])
                    self.assertEqual(anchor.read_text(), source)
            finally:
                await app.session.close()
