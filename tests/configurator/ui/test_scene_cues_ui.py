"""Drive authored chapter and camera actions through the real Textual editor."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from textual.widgets import Button, Input, Select

from configurator.cue_ui import CueEditor
from configurator.declarative import DEFAULT_TOML_SOURCE
from configurator.declarative_ui import SceneEditor
from configurator.scene_cues import chapters
from tests.configurator.test_declarative_editor import fake_renderer


class CueUI(unittest.IsolatedAsyncioTestCase):
    async def test_author_exact_chapter_and_keyframe_preview_then_keep_draft(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            scene = root / "original.scene.toml"
            original = DEFAULT_TOML_SOURCE
            scene.write_text(original)
            app = SceneEditor(scene, original, fake_renderer(root), project_root=root)
            try:
                async with app.run_test(size=(90, 34)) as pilot:
                    await pilot.click("#replay")
                    screen = app.screen
                    screen.query_one("#replay-start", Input).value = "2024-04-08T15:40:00Z"
                    screen.query_one("#replay-end", Input).value = "2024-04-08T21:20:00Z"
                    screen.query_one("#replay-add-cue", Button).press()
                    await pilot.pause()
                    author = app.screen
                    self.assertIsInstance(author, CueEditor)
                    for key, value in (
                        ("utc", "2024-04-08T18:17:18Z"),
                        ("label", "Greatest eclipse"),
                        ("lat", "25.2867"),
                        ("lon", "-104.1383"),
                    ):
                        author.query_one(f"#cue-{key}", Input).value = value
                    await pilot.click("#cue-add")
                    await pilot.pause()
                    self.assertIs(app.screen, screen)
                    self.assertEqual(
                        chapters(screen.source),
                        [
                            ("2024-04-08T18:17:18Z", "Greatest eclipse"),
                        ],
                    )
                    screen.query_one("#replay-chapter", Select).value = "2024-04-08T18:17:18Z"
                    await pilot.pause()
                    await screen.worker.wait()
                    self.assertEqual(
                        app.session.preview_snapshot.replay,
                        (
                            "2024-04-08T18:17:18Z",
                            "2024-04-08T15:40:00Z",
                        ),
                    )
                    await pilot.click("#replay-close")
                    self.assertIn("longitude_deg = -104.1383", app.current_text())
                    self.assertEqual(app.saved_text, original)
                    self.assertEqual(scene.read_text(), original)
            finally:
                await app.session.close()

    async def test_can_jump_to_the_same_chapter_after_stepping_frames(self):
        from textual.widgets import Static

        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            scene = root / "replay.scene.toml"
            cue = "2024-04-08T18:17:18Z"
            draft = DEFAULT_TOML_SOURCE + f'\n[[replay.chapters]]\nutc = "{cue}"\nlabel = "Peak"\n'
            scene.write_text(draft)
            app = SceneEditor(scene, draft, fake_renderer(root), project_root=root)
            try:
                async with app.run_test(size=(90, 34)) as pilot:
                    await pilot.click("#replay")
                    screen = app.screen
                    screen.query_one("#replay-start", Input).value = "2024-04-08T18:00:00Z"
                    end = screen.query_one("#replay-end", Input)
                    end.value = "2024-04-08T18:10:00Z"
                    chapter = screen.query_one("#replay-chapter", Select)
                    chapter.value = cue
                    await pilot.pause()
                    status = screen.query_one("#replay-status", Static)
                    self.assertIn("follows the replay end", str(status.content))
                    self.assertIsNone(screen.worker)

                    end.value = "2024-04-08T19:00:00Z"
                    chapter.value = cue
                    await pilot.pause()
                    await screen.worker.wait()
                    self.assertEqual(app.session.preview_snapshot.replay[0], cue)

                    screen.query_one("#replay-preview", Button).press()
                    await pilot.pause()
                    await screen.worker.wait()
                    self.assertEqual(app.session.preview_snapshot.replay[0], "2024-04-08T18:00:00Z")

                    chapter.value = cue
                    await pilot.pause()
                    await screen.worker.wait()
                    self.assertEqual(app.session.preview_snapshot.replay[0], cue)
            finally:
                await app.session.close()

    async def test_export_button_gets_explicit_new_destination_and_current_draft(self):
        from unittest.mock import AsyncMock, patch

        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            scene = root / "original.scene.toml"
            scene.write_text(DEFAULT_TOML_SOURCE)
            draft = DEFAULT_TOML_SOURCE + "\n# Unsaved draft.\n"
            app = SceneEditor(scene, draft, fake_renderer(root), project_root=root)
            try:
                async with app.run_test(size=(92, 34)) as pilot:
                    await pilot.click("#replay")
                    screen = app.screen
                    screen.query_one("#replay-start", Input).value = "2024-04-08T18:20:00Z"
                    screen.query_one("#replay-end", Input).value = "2024-04-08T18:40:01Z"
                    screen.query_one("#replay-step", Input).value = "600"
                    destination = root / "new-frames"
                    with patch.object(
                        app.session, "export_sequence", new=AsyncMock(return_value=destination)
                    ) as export:
                        await pilot.click("#replay-export")
                        app.screen.query_one("#export-destination", Input).value = str(destination)
                        await pilot.click("#export-confirm")
                        await screen.worker.wait()
                    export.assert_awaited_once_with(
                        draft,
                        str(destination),
                        start="2024-04-08T18:20:00Z",
                        end="2024-04-08T18:40:00Z",
                        step=600,
                    )
                    self.assertEqual(scene.read_text(), DEFAULT_TOML_SOURCE)
            finally:
                await app.session.close()
