import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from textual.widgets import Button, Input, Static

from configurator.declarative import DEFAULT_TOML_SOURCE
from configurator.declarative_ui import SceneEditor
from configurator.replay_ui import ReplayTimeline
from tests.configurator.test_declarative_editor import fake_renderer


class ReplayTimelineUI(unittest.IsolatedAsyncioTestCase):
    async def test_seek_step_and_return_to_editor_does_not_save_retime_or_apply(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            anchor = root / "scene.toml"
            original = DEFAULT_TOML_SOURCE + "\n# Keep my working scene\n"
            anchor.write_text(original)
            app = SceneEditor(anchor, original, fake_renderer(root), project_root=root)
            try:
                async with app.run_test(size=(80, 33)) as pilot:
                    await pilot.click("#replay")
                    screen = app.screen
                    self.assertIsInstance(screen, ReplayTimeline)
                    start = "2026-12-06T00:00:00Z"
                    screen.query_one("#replay-start", Input).value = start
                    screen.query_one("#replay-end", Input).value = "2026-12-06T04:00:00Z"
                    field = screen.query_one("#replay-frame", Input)
                    field.value = "3"
                    await pilot.click("#replay-preview")
                    await screen.worker.wait()
                    self.assertEqual(
                        app.session.preview_snapshot.replay, ("2026-12-06T02:00:00Z", start)
                    )
                    screen.query_one("#replay-prev", Button).press()
                    await pilot.pause()
                    await screen.worker.wait()
                    self.assertEqual(field.value, "2")
                    self.assertEqual(
                        app.session.preview_snapshot.replay, ("2026-12-06T01:00:00Z", start)
                    )
                    field.value = "6"
                    await pilot.click("#replay-preview")
                    self.assertIn(
                        "Choose a frame from 1 to 5",
                        str(screen.query_one("#replay-status", Static).content),
                    )
                    self.assertEqual(app.session.preview_snapshot.replay[0], "2026-12-06T01:00:00Z")
                    await pilot.click("#replay-close")
                    self.assertEqual(app.current_text(), original)
                    self.assertEqual(anchor.read_text(), original)
                    self.assertEqual(app.saved_text, original)
                    self.assertFalse(app.query_one("#open-png", Button).disabled)
                    self.assertIn(
                        "Replay preview retained",
                        str(app.query_one("#scene-status", Static).content),
                    )
                    await pilot.press("f5")
                    await app.active_worker.wait()
                    self.assertIsNone(app.session.preview_snapshot.replay)
            finally:
                await app.session.close()
