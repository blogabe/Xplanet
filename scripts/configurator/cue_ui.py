"""Scene replay cue authoring, separate from preview and desktop selection."""

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Static

from .resources import safe
from .scene_cues import insert_cue


class CueEditor(ModalScreen[str | None]):
    CSS = """
    CueEditor { align: center middle; }
    CueEditor Vertical { width: 66; max-width: 95%; height: 90%; max-height: 24;
      border: round $accent; padding: 0 1; background: $surface; }
    CueEditor VerticalScroll { height: 1fr; }
    CueEditor Horizontal { height: 3; }
    CueEditor Horizontal Button { width: 1fr; }
    CueEditor #cue-status { height: auto; color: $error; }
    """

    def __init__(self, source, instant):
        super().__init__()
        self.source = source
        self.instant = instant

    def compose(self) -> ComposeResult:
        with Vertical():
            with VerticalScroll():
                yield Label("Add chapter and/or camera keyframe")
                for ident, caption, value in (
                    ("utc", "UTC", self.instant),
                    ("label", "Chapter label (optional)", ""),
                    ("lat", "Camera latitude (optional)", ""),
                    ("lon", "Camera longitude, east-positive (optional)", ""),
                ):
                    yield Label(caption)
                    yield Input(value, id=f"cue-{ident}")
                yield Static("", id="cue-status", markup=False)
            with Horizontal():
                yield Button("Cancel", id="cue-cancel")
                yield Button("Add to draft", id="cue-add", variant="primary")

    def on_button_pressed(self, event):
        if event.button.id == "cue-cancel":
            self.dismiss(None)
        elif event.button.id == "cue-add":
            field = lambda key: self.query_one(f"#cue-{key}", Input).value
            try:
                result = insert_cue(
                    self.source,
                    field("utc"),
                    label=field("label"),
                    latitude=field("lat"),
                    longitude=field("lon"),
                )
            except ValueError as exc:
                self.query_one("#cue-status", Static).update(safe(exc))
                self.query_one(VerticalScroll).scroll_end(animate=False)
            else:
                self.dismiss(result)

    def key_escape(self):
        self.dismiss(None)
