"""The Xplanet 2 scene editor, independent of legacy view files."""

import asyncio
import hashlib
import subprocess

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, OptionList, Static, TextArea
from textual.widgets.option_list import Option

from .camera_clock import read_controls
from .camera_clock_ui import CameraClock
from .declarative import SceneSession, copy_name, open_preview, read_scene, source_bytes
from .replay_ui import ExportDestination, ReplayTimeline
from .cue_ui import CueEditor
from .resources import safe
from .saved_scenes import list_saved_scenes, open_saved_scene
from .scene_gallery import GALLERY, gallery_draft
from .selection import UncertainSelection
from . import toml_handoff


class DiscardDraft(ModalScreen):
    CSS = """
    DiscardDraft { align: center middle; }
    DiscardDraft Vertical { width: 52; height: 8; border: round $warning;
        padding: 1 2; background: $surface; }
    """

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("Exit and discard the unsaved edits?")
            with Horizontal():
                yield Button("Keep editing", id="keep-editing", variant="primary")
                yield Button("Discard", id="discard")

    def on_button_pressed(self, event):
        self.dismiss(event.button.id == "discard")

    def key_escape(self):
        self.dismiss(False)


class BrowseScenes(ModalScreen[str | None]):
    CSS = """
    BrowseScenes { align: center middle; }
    BrowseScenes Vertical { width: 56; max-width: 95%; height: auto;
        border: round $accent; padding: 1 2; background: $surface; }
    BrowseScenes Button { width: 100%; }
    """

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("Open a shipped scene as an unsaved TOML draft.")
            for key, title in GALLERY.items():
                yield Button(title, id=f"gallery-{key}")
            yield Button("Cancel", id="gallery-cancel")

    def on_button_pressed(self, event):
        key = event.button.id.removeprefix("gallery-")
        self.dismiss(key if key in GALLERY else None)

    def key_escape(self):
        self.dismiss(None)


class SavedScenes(ModalScreen[str | None]):
    CSS = """
    SavedScenes { align: center middle; }
    SavedScenes Vertical { width: 70; max-width: 95%; height: 65%; max-height: 24;
        border: round $accent; padding: 1 2; background: $surface; }
    SavedScenes OptionList { height: 1fr; }
    SavedScenes Button { width: 100%; }
    """

    def __init__(self, names):
        super().__init__()
        self.names = names

    def compose(self) -> ComposeResult:
        with Vertical():
            if self.names:
                yield Static("Open a saved TOML from this checkout's config/ directory.")
                yield OptionList(
                    *(Option(Text(name), id=name) for name in self.names), id="saved-options"
                )
            else:
                yield Static("No saved scenes. Browse a shipped scene and save a copy first.")
            yield Button("Cancel", id="saved-cancel")

    def on_option_list_option_selected(self, event):
        self.dismiss(event.option_id)

    def on_button_pressed(self, event):
        self.dismiss(None)

    def key_escape(self):
        self.dismiss(None)


class ConfirmDesktopSelection(ModalScreen[bool]):
    CSS = """
    ConfirmDesktopSelection { align: center middle; }
    ConfirmDesktopSelection Vertical { width: 72; max-width: 95%; height: auto;
        border: round $warning; padding: 1 2; background: $surface; }
    ConfirmDesktopSelection Horizontal { height: 3; }
    """

    def __init__(self, scene, renderer, clock, coverage=""):
        super().__init__()
        self.scene = scene
        self.renderer = renderer
        self.clock = clock
        self.coverage = coverage

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(
                f"Scene: {safe(self.scene)}\nDesktop renderer: {safe(self.renderer)}\n"
                f"Desktop clock: {safe(self.clock)}\n{safe(self.coverage)}\n\n"
                "Apply selects this saved TOML for the next desktop start or restart. "
                "The selected scene uses its own clock and does not change the running display.",
                id="apply-review-summary",
                markup=False,
            )
            with Horizontal():
                yield Button("Cancel", id="cancel-apply")
                yield Button("Apply selection", id="confirm-apply", variant="warning")

    def on_button_pressed(self, event):
        self.dismiss(event.button.id == "confirm-apply")

    def key_escape(self):
        self.dismiss(False)


class SceneEditor(App):
    TITLE = "Xplanet Declarative Scene Editor"
    CSS = """
    SceneEditor Screen { padding: 0 1; }
    #scene-source { height: 1fr; min-height: 6; border: round $accent; }
    #scene-heading, #scene-actions, #save-row { height: 3; }
    #scene-path { width: 1fr; }
    #scene-actions Button, #save-row Button { min-width: 12; }
    #save-name { width: 1fr; }
    #scene-report { height: 6; overflow: auto; }
    #scene-status { height: 2; }
    """
    BINDINGS = [
        Binding("f5", "preview", "Preview", priority=True),
        Binding("f6", "validate", "Validate", priority=True),
        Binding("ctrl+c", "cancel_scene", "Cancel operation", priority=True),
        Binding("ctrl+q", "close_scene", "Exit", priority=True),
    ]

    def __init__(
        self, anchor, text, renderer, renderer_note="", project_root=None, launcher_root=None
    ):
        super().__init__()
        self.anchor = anchor
        self.text = text
        self.saved_text = text
        self.session = SceneSession(anchor, renderer, project_root)
        self.renderer_note = renderer_note
        self.launcher_root = launcher_root
        self.last_selection = None
        self.selection_uncertain = False
        self.last_save = None
        self.last_saved_result = None
        self.gallery_unsaved = False
        self.active_worker = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="scene-heading"):
            yield Static(safe(self.anchor), id="scene-path", markup=False)
            if self.launcher_root is not None:
                yield Button("Browse scenes", id="browse-scenes")
                yield Button("Saved scenes", id="saved-scenes")
            yield Button(
                "Camera & time", id="camera-clock", disabled=self.anchor.suffix.lower() != ".toml"
            )
            yield Button("Replay", id="replay", disabled=self.anchor.suffix.lower() != ".toml")
        yield TextArea(self.text, id="scene-source", show_line_numbers=True)
        with Horizontal(id="scene-actions"):
            yield Button("Validate", id="validate", variant="primary")
            yield Button("Preview", id="preview")
            yield Button("Open PNG", id="open-png", disabled=True)
            if (
                self.launcher_root is not None
                and self.anchor.suffix == ".toml"
                and self.anchor.is_relative_to(self.launcher_root)
            ):
                yield Button("Review desktop Apply", id="review-apply")
            yield Button("Exit", id="exit")
        with Horizontal(id="save-row"):
            name = self.anchor.name
            if self.anchor.exists():
                name = copy_name(self.anchor)
            yield Input(name, id="save-name", placeholder="New filename beside the scene")
            yield Button("Save copy", id="save")
        yield Static(safe(self.renderer_note), id="scene-report", markup=False)
        yield Static(
            "Edits affect only this draft. Nothing is applied to the desktop.",
            id="scene-status",
            markup=False,
        )
        yield Footer()

    def on_mount(self):
        self.query_one("#scene-source", TextArea).focus()

    def current_text(self):
        return self.query_one("#scene-source", TextArea).text

    def status(self, text, details=""):
        self.query_one("#scene-status", Static).update(safe(text))
        self.query_one("#scene-report", Static).update(safe(details))

    def start_operation(self, mode):
        if isinstance(self.screen, (ReplayTimeline, CueEditor, ExportDestination)):
            return
        if self.active_worker is not None and not self.active_worker.is_finished:
            self.status("Wait for the current operation or cancel it with Ctrl-C.")
            return
        text = self.current_text()
        name = self.query_one("#save-name", Input).value
        self.status(f"{mode.capitalize()} in progress…")
        self.active_worker = self.run_worker(self.run_operation(mode, text, name), exclusive=True)

    async def run_operation(self, mode, text, name):
        try:
            if mode == "validate":
                valid, items = await self.session.validate(text)
                details = []
                for item in items:
                    field = item.get("field")
                    prefix = f"{field}: " if field else ""
                    details.append(
                        f"{item.get('severity', 'issue')}: {prefix}{item.get('message', '')}"
                    )
                state = "Valid declarative scene." if valid else "Scene needs corrections."
                if text != self.current_text():
                    state += " Report is for the earlier draft."
                self.status(state, "\n".join(details) or "No diagnostics.")
            elif mode == "preview":
                preview = await self.session.preview(text)
                self.query_one("#open-png", Button).disabled = False
                state = f"Preview ready: {preview.width} × {preview.height}."
                if text != self.current_text():
                    state += " Image is for an earlier draft."
                self.status(state, f"{preview.path}\n{preview.warnings}".strip())
            elif mode == "review-apply":
                root = self.launcher_root
                if self.gallery_unsaved or text != self.saved_text:
                    raise ValueError("Save a copy of the current draft before reviewing Apply.")
                toml_handoff.require_mode(root)
                scene = toml_handoff.scene_path(root, self.last_save or self.anchor)
                current, _ = toml_handoff.selected(root)
                expected = toml_handoff.selection_id(current)
                clock = toml_handoff.clock_summary(text)
                receipt = await toml_handoff.build_review(root, scene)
                record = toml_handoff.read_record(receipt)
                if (
                    record["source"]["sha256"] != hashlib.sha256(source_bytes(text)).hexdigest()
                    or text != self.current_text()
                ):
                    raise ValueError("The saved file and editor differ. Reopen or save a new copy.")
                self.status("Review ready. Nothing selected.")
                self.push_screen(
                    ConfirmDesktopSelection(
                        record["scene"],
                        record["renderer"],
                        clock,
                        toml_handoff.receipt_summary(record),
                    ),
                    lambda confirmed: self.finish_apply(confirmed, receipt, expected, text),
                )
            else:
                self.last_save = await self.session.save(name, text)
                self.last_saved_result = self.last_save
                self.gallery_unsaved = False
                self.saved_text = text
                self.status(
                    f"Draft saved as {self.last_save.name}."
                    + (
                        " Previous Apply still needs inspection."
                        if self.selection_uncertain
                        else " No desktop selection made by Save."
                    ),
                    str(self.last_save),
                )
        except asyncio.CancelledError:
            self.status("Operation cancelled. Last successful preview is retained.")
            raise
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            self.status(f"{mode.capitalize()} failed.", str(exc))

    def finish_apply(self, confirmed, receipt, expected, text):
        if not confirmed:
            self.status("Apply cancelled. No new selection made.")
            return
        if text != self.current_text():
            self.status("Draft changed after review. Review Apply again.")
            return
        try:
            toml_handoff.switch(self.launcher_root, receipt, expected)
        except UncertainSelection as exc:
            self.selection_uncertain = True
            self.status(
                "Apply result uncertain. Inspect the selection before retrying.",
                f"{exc}\n{toml_handoff.INSPECT_SELECTION}",
            )
        except KeyboardInterrupt:
            self.selection_uncertain = True
            self.exit()
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            self.status("Apply refused.", str(exc))
        else:
            self.selection_uncertain = False
            self.last_selection = toml_handoff.read_record(receipt)["scene"]
            self.status(
                "Selected for the next desktop start or restart. Running display unchanged.",
                self.last_selection,
            )

    def on_button_pressed(self, event):
        mode = event.button.id
        if mode in ("validate", "preview", "save", "review-apply"):
            self.start_operation(mode)
        elif mode == "exit":
            self.action_close_scene()
        elif mode == "browse-scenes":
            self.action_browse_scenes()
        elif mode == "saved-scenes":
            self.action_saved_scenes()
        elif mode == "replay":
            self.action_replay()
        elif mode == "camera-clock":
            self.action_camera_clock()
        elif mode == "open-png":
            self.open_png()

    def action_replay(self):
        if self.active_worker is not None and not self.active_worker.is_finished:
            self.status("Wait for the current operation or cancel it with Ctrl-C.")
            return
        original = self.current_text()
        try:
            initial = read_controls(original).utc
        except ValueError:
            initial = ""
        self.push_screen(
            ReplayTimeline(self.session, original, initial, mission_root=self.launcher_root),
            lambda outcome: self.finish_replay(original, outcome),
        )

    def finish_replay(self, original, outcome):
        if outcome is None:
            return
        changed = outcome.source != original
        if changed:
            if self.current_text() != original:
                self.status("Draft changed. Reopen Replay to edit cues.")
                return
            self.query_one("#scene-source", TextArea).load_text(outcome.source)
        if outcome.rendered:
            preview = self.session.preview_snapshot
            self.query_one("#open-png", Button).disabled = False
            instant, _ = preview.replay
            matches = hashlib.sha256(source_bytes(outcome.source)).hexdigest() == preview.digest
            warning = "" if matches else " Image is for the earlier draft."
            self.status(f"Replay preview retained at {instant}.{warning}", str(preview.path))
        elif changed:
            self.status("Replay cues added to the draft. Nothing saved or applied.")

    def action_camera_clock(self):
        if self.active_worker is not None and not self.active_worker.is_finished:
            self.status("Wait for the current operation or cancel it with Ctrl-C.")
            return
        original = self.current_text()
        try:
            controls = read_controls(original)
        except ValueError as exc:
            self.status("Camera & time unavailable.", str(exc))
            return
        self.push_screen(
            CameraClock(original, controls),
            lambda updated: self.preview_camera_clock(original, updated),
        )

    def preview_camera_clock(self, original, updated):
        if updated is None:
            return
        if self.current_text() != original:
            self.status("Draft changed. Reopen Camera & time.")
            return
        if updated != original:
            self.query_one("#scene-source", TextArea).load_text(updated)
        self.start_operation("preview")

    def can_switch_scene(self):
        if self.active_worker is not None and not self.active_worker.is_finished:
            self.status("Wait for the current operation or cancel it with Ctrl-C.")
        elif self.current_text() != self.saved_text:
            self.status("Save a copy of your current edits before browsing scenes.")
        else:
            return True
        return False

    def action_browse_scenes(self):
        if self.can_switch_scene():
            self.push_screen(BrowseScenes(), self.choose_gallery_scene)

    def choose_gallery_scene(self, key):
        if key is not None:
            self.active_worker = self.run_worker(
                self.open_browsed_scene(key, shipped=True), exclusive=True
            )

    def action_saved_scenes(self):
        if self.can_switch_scene():
            self.active_worker = self.run_worker(self.show_saved_scenes(), exclusive=True)

    async def show_saved_scenes(self):
        try:
            names = await asyncio.to_thread(list_saved_scenes, self.launcher_root)
        except (OSError, ValueError) as exc:
            self.status("Could not list saved scenes.", str(exc))
            return
        if self.current_text() != self.saved_text:
            self.status("Save a copy of your current edits before browsing scenes.")
            return
        self.push_screen(SavedScenes(names), self.choose_saved_scene)

    def choose_saved_scene(self, name):
        if name is not None:
            self.active_worker = self.run_worker(
                self.open_browsed_scene(name, shipped=False), exclusive=True
            )

    async def open_browsed_scene(self, choice, *, shipped):
        try:
            if shipped:
                anchor, text = gallery_draft(self.launcher_root, choice)
            else:
                anchor, text = open_saved_scene(self.launcher_root, choice)
            session = SceneSession(anchor, self.session.renderer, self.launcher_root)
        except (OSError, ValueError) as exc:
            self.status(f"Could not open the {'shipped' if shipped else 'saved'} scene.", str(exc))
            return
        old_session = self.session
        self.session = session
        self.anchor = anchor
        self.saved_text = text
        self.last_save = None
        self.gallery_unsaved = shipped
        source = self.query_one("#scene-source", TextArea)
        source.load_text(text)
        source.focus()
        self.query_one("#scene-path", Static).update(safe(anchor))
        self.query_one("#camera-clock", Button).disabled = anchor.suffix.lower() != ".toml"
        self.query_one("#replay", Button).disabled = anchor.suffix.lower() != ".toml"
        self.query_one("#save-name", Input).value = copy_name(anchor)
        self.query_one("#open-png", Button).disabled = True
        if not self.query("#review-apply"):
            await self.query_one("#scene-actions", Horizontal).mount(
                Button("Review desktop Apply", id="review-apply"), before="#exit"
            )
        if shipped:
            self.status(
                "Shipped scene opened as a draft. Preview or save a copy; desktop unchanged."
            )
        else:
            self.status("Saved scene opened. Edits need a new copy; desktop unchanged.")
        await old_session.close()

    def open_png(self):
        preview = self.session.preview_snapshot
        if preview is None:
            return
        try:
            current = (
                hashlib.sha256(source_bytes(self.current_text())).hexdigest() == preview.digest
            )
        except ValueError:
            current = False
        if preview.replay is not None:
            instant, _ = preview.replay
            self.status(f"Opening Replay at {instant}, not a Live preview.", str(preview.path))
        elif not current:
            self.status(
                "Opening the last successful preview, not the current draft.", str(preview.path)
            )
        if not open_preview(preview.path):
            self.status(
                "Open the retained PNG with your image viewer while the editor is open.",
                str(preview.path),
            )

    def action_validate(self):
        self.start_operation("validate")

    def action_preview(self):
        self.start_operation("preview")

    def action_cancel_scene(self):
        if isinstance(self.screen, (CueEditor, ExportDestination)):
            self.screen.dismiss(None)
            return
        if isinstance(self.screen, ReplayTimeline):
            self.screen.cancel_replay()
            return
        if self.active_worker is not None and not self.active_worker.is_finished:
            self.active_worker.cancel()
        else:
            self.status("Use Ctrl-Q or Exit to leave the editor.")

    def action_close_scene(self):
        if isinstance(self.screen, DiscardDraft):
            return
        if isinstance(self.screen, (CueEditor, ExportDestination)):
            self.screen.dismiss(None)
            return
        if isinstance(self.screen, ReplayTimeline):
            self.screen.action_close_replay()
            return
        if self.active_worker is not None and not self.active_worker.is_finished:
            self.status("Wait or cancel the active operation before exiting.")
        elif self.current_text() != self.saved_text:
            self.push_screen(DiscardDraft(), lambda discard: self.exit() if discard else None)
        else:
            self.exit()


def run_editor(path, renderer, note, *, project_root=None, launcher_root=None):
    anchor, text = read_scene(path)
    app = SceneEditor(anchor, text, renderer, note, project_root, launcher_root)

    async def run():
        try:
            await app.run_async()
        finally:
            await app.session.close()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        if not app.selection_uncertain:
            print(
                "Editor interrupted. Before retrying Apply, run "
                f"{toml_handoff.INSPECT_SELECTION}. No restart was performed."
            )
            return 130
    return report_editor_outcome(app)


def report_editor_outcome(app):
    if app.selection_uncertain:
        print(
            "Apply result uncertain. Run "
            f"{toml_handoff.INSPECT_SELECTION} before retrying. No restart was performed."
        )
        return 5
    if app.last_selection is not None:
        print(
            "Desktop scene selected: " + safe(app.last_selection) + ". Running display unchanged."
        )
        return 0
    if app.last_saved_result is None:
        print("Scene editor closed without saving a copy. Desktop unchanged.")
        return 3
    print("Scene copy saved: " + safe(app.last_saved_result) + ". Desktop unchanged.")
    return 0
