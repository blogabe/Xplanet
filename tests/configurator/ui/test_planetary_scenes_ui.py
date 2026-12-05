from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from textual.widgets import Button, Input, Select, Static

from configurator.planetary_scenes import PLANETARY_SCENES
from configurator.planetary_scenes_ui import PlanetaryStockScenes
from tests.configurator.ui.fixtures import click, setup_editor


class PlanetaryGalleryTests(IsolatedAsyncioTestCase):
    asyncSetUp = setup_editor

    async def test_gallery_lists_only_optional_shipped_scenes_and_preserves_draft(self):
        with patch(
            "configurator.planetary_scenes_ui.discover_authored",
            return_value=(self.app.renderer, "fixture"),
        ) as discover:
            async with self.app.run_test(size=(80, 24)) as pilot:
                self.app.query_one("#latitude", Input).value = "17"
                await click(pilot, "#planetary-stock")
                gallery = self.app.screen
                self.assertIsInstance(gallery, PlanetaryStockScenes)
                choices = gallery.query_one("#planetary-stock-choice", Select)
                for body, preset in PLANETARY_SCENES.items():
                    choices.value = body
                    await pilot.pause()
                    description = gallery.query_one("#planetary-stock-description", Static)
                    self.assertIn(str(preset.relative_path), str(description.render()))
                discover.assert_not_called()
                await click(pilot, "#planetary-stock-preview")
                await gallery.preview_worker.wait()
                status = gallery.query_one("#planetary-stock-status", Static)
                self.assertIn("Preview unavailable:", str(status.render()))
                self.assertTrue(gallery.query_one("#planetary-stock-image", Button).disabled)
                await pilot.press("escape")
                await pilot.pause()
                self.assertEqual(self.app.query_one("#latitude", Input).value, "17")
                self.assertEqual(list((Path(self.root) / "config").iterdir()), [])
                await pilot.press("escape")

    async def test_preview_passes_explicit_local_renderer_not_scene_metadata(self):
        self.app.renderer_explicit = True
        with patch(
            "configurator.planetary_scenes_ui.discover_authored",
            return_value=("", "No matching v2 renderer"),
        ) as discover:
            async with self.app.run_test(size=(100, 40)) as pilot:
                await click(pilot, "#planetary-stock")
                gallery = self.app.screen
                await click(pilot, "#planetary-stock-preview")
                await gallery.preview_worker.wait()
                discover.assert_called_once_with(self.root, self.app.renderer)
                self.assertIn(
                    "No matching v2 renderer",
                    str(gallery.query_one("#planetary-stock-status", Static).render()),
                )
                await click(pilot, "#planetary-stock-back")
                await pilot.press("escape")
