"""Textual form for editing authored scene camera and time."""

from datetime import datetime, timezone

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Label, Select, Static

from .camera_clock import Controls, PROJECTIONS, RADIUS_UNSUPPORTED, patch_controls
from .resources import safe


class CameraClock(ModalScreen[str | None]):
    CSS = """
    CameraClock { align: center middle; }
    CameraClock Vertical {
        width: 66; max-width: 95%; height: 95%; max-height: 29;
        border: round $accent; padding: 0 1; background: $surface;
    }
    CameraClock VerticalScroll { height: 1fr; }
    CameraClock Horizontal { height: 3; }
    CameraClock Horizontal Button { width: 1fr; }
    CameraClock #camera-clock-error { height: auto; color: $error; }
    """

    def __init__(self, text, settings):
        super().__init__()
        self.source = text
        self.settings = settings

    def compose(self) -> ComposeResult:
        settings = self.settings
        with Vertical():
            with VerticalScroll():
                yield Label("Camera & time")
                yield Label("Projection")
                yield Select(
                    ((p.replace("_", " ").title(), p) for p in PROJECTIONS),
                    value=settings.projection,
                    allow_blank=False,
                    id="camera-projection",
                )
                if settings.has_radius:
                    yield Checkbox(
                        "Clear authored radius for this projection",
                        disabled=settings.projection not in RADIUS_UNSUPPORTED,
                        id="camera-clear-radius",
                    )
                yield Label("View latitude (°); blank uses the scene default")
                yield Input(settings.latitude, id="camera-latitude")
                yield Label("View longitude (°); east is positive")
                yield Input(settings.longitude, id="camera-longitude")
                yield Label("Scene clock (desktop timing is set separately)")
                yield Select(
                    (("Live (current UTC)", "live"), ("Fixed UTC", "fixed")),
                    value="live" if settings.live else "fixed",
                    allow_blank=False,
                    id="scene-clock",
                )
                yield Input(
                    settings.utc,
                    id="camera-utc",
                    placeholder="YYYY-MM-DDTHH:MM:SSZ",
                    disabled=settings.live,
                )
                yield Static("", id="camera-clock-error", markup=False)
            with Horizontal():
                yield Button("Cancel", id="camera-clock-cancel")
                yield Button("Preview changes", id="camera-clock-preview", variant="primary")

    def on_select_changed(self, event):
        if event.select.id == "camera-projection" and self.settings.has_radius:
            clear = self.query_one("#camera-clear-radius", Checkbox)
            clear.value = False
            clear.disabled = event.value not in RADIUS_UNSUPPORTED
        elif event.select.id == "scene-clock":
            utc = self.query_one("#camera-utc", Input)
            utc.disabled = event.value != "fixed"
            if not utc.disabled and not utc.value:
                utc.value = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def on_button_pressed(self, event):
        if event.button.id == "camera-clock-cancel":
            self.dismiss(None)
        elif event.button.id == "camera-clock-preview":
            edited = Controls(
                self.query_one("#camera-projection", Select).value,
                self.query_one("#camera-latitude", Input).value,
                self.query_one("#camera-longitude", Input).value,
                self.query_one("#scene-clock", Select).value == "live",
                self.query_one("#camera-utc", Input).value.strip(),
            )
            try:
                clear_radius = (
                    self.settings.has_radius
                    and self.query_one("#camera-clear-radius", Checkbox).value
                )
                updated = patch_controls(self.source, edited, clear_radius=clear_radius)
            except ValueError as exc:
                self.query_one("#camera-clock-error", Static).update(safe(exc))
                self.query_one(VerticalScroll).scroll_end(animate=False)
                return
            self.dismiss(updated)

    def key_escape(self):
        self.dismiss(None)
