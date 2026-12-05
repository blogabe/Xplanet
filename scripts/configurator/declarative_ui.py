"""An opt-in Textual editor for declarative scenes, not a legacy view converter."""

import asyncio
import hashlib
import subprocess
from pathlib import Path

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, Static, TextArea

from .declarative import SceneSession, copy_name, read_scene, source_bytes
from .resources import safe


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


class SceneEditor(App):
    TITLE = "Xplanet Declarative Scene Editor"
    CSS = """
    SceneEditor Screen { padding: 0 1; }
    #scene-source { height: 1fr; min-height: 6; border: round $accent; }
    #scene-actions, #save-row { height: 3; }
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

    def __init__(self, anchor, text, renderer, renderer_note="", project_root=None):
        super().__init__()
        self.anchor = anchor
        self.text = text
        self.saved_text = text
        self.session = SceneSession(anchor, renderer, project_root)
        self.renderer_note = renderer_note
        self.last_save = None
        self.active_worker = None

    def compose(self) -> ComposeResult:
        yield Static(safe(self.anchor), markup=False)
        yield TextArea(self.text, id="scene-source", show_line_numbers=True)
        with Horizontal(id="scene-actions"):
            yield Button("Validate", id="validate", variant="primary")
            yield Button("Preview", id="preview")
            yield Button("Open PNG", id="open-png", disabled=True)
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
            else:
                self.last_save = await self.session.save(name, text)
                self.saved_text = text
                self.status(
                    f"Draft saved as {self.last_save.name}. Desktop unchanged.", str(self.last_save)
                )
        except asyncio.CancelledError:
            self.status("Operation cancelled. Last successful preview is retained.")
            raise
        except (OSError, ValueError) as exc:
            self.status(f"{mode.capitalize()} failed.", str(exc))

    def on_button_pressed(self, event):
        mode = event.button.id
        if mode in ("validate", "preview", "save"):
            self.start_operation(mode)
        elif mode == "exit":
            self.action_close_scene()
        elif mode == "open-png":
            self.open_png()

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
        if not current:
            self.status(
                "Opening the last successful preview, not the current draft.", str(preview.path)
            )
        if Path("/usr/bin/open").is_file():
            try:
                subprocess.Popen(
                    ["/usr/bin/open", str(preview.path)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except OSError:
                pass
        self.status(
            "Open the retained PNG with your image viewer while the editor is open.",
            str(preview.path),
        )

    def action_validate(self):
        self.start_operation("validate")

    def action_preview(self):
        self.start_operation("preview")

    def action_cancel_scene(self):
        if self.active_worker is not None and not self.active_worker.is_finished:
            self.active_worker.cancel()
        else:
            self.status("Use Ctrl-Q or Exit to leave the editor.")

    def action_close_scene(self):
        if self.active_worker is not None and not self.active_worker.is_finished:
            self.status("Wait or cancel the active operation before exiting.")
        elif self.current_text() != self.saved_text:
            self.push_screen(DiscardDraft(), lambda discard: self.exit() if discard else None)
        else:
            self.exit()


def run_editor(path, renderer, note, *, project_root=None):
    anchor, text = read_scene(path)
    app = SceneEditor(anchor, text, renderer, note, project_root)

    async def run():
        try:
            await app.run_async()
        finally:
            await app.session.close()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        return 130
    if app.last_save is None:
        print("Scene editor closed without saving a copy. Desktop unchanged.")
        return 3
    print("Scene copy saved: " + safe(app.last_save) + ". Desktop unchanged.")
    return 0
