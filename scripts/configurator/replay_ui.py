"""Read-only timeline controls for the authoring draft."""

import asyncio
from datetime import datetime, timedelta, timezone
import subprocess
import tempfile
from pathlib import Path
import webbrowser

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Static

from .declarative import open_preview
from .mission_replay import MISSION, write_player
from .replay import FORMAT, ReplayRange, timeline_time, whole_number
from .resources import safe


class ReplayTimeline(ModalScreen[bool]):
    BINDINGS = [Binding("escape", "close_replay", "Close replay", priority=True)]
    CSS = """
    ReplayTimeline { align: center middle; }
    ReplayTimeline Vertical {
        width: 72; max-width: 96%; height: 96%; max-height: 32;
        border: round $accent; padding: 0 1; background: $surface;
    }
    ReplayTimeline VerticalScroll { height: 1fr; }
    ReplayTimeline Horizontal { height: 3; }
    ReplayTimeline Horizontal Button { width: 1fr; min-width: 10; }
    ReplayTimeline #replay-frame { width: 1fr; }
    ReplayTimeline #replay-status { height: auto; }
    """

    def __init__(self, session, source, initial_utc="", mission_root=None):
        super().__init__()
        self.session = session
        self.source = source
        self.mission = mission_root / MISSION if mission_root is not None else None
        try:
            self.start = timeline_time(initial_utc)
        except ValueError:
            self.start = datetime.now(timezone.utc).replace(microsecond=0)
        self.worker = None
        self.last_frame = None

    def compose(self) -> ComposeResult:
        latest = datetime.max.replace(tzinfo=timezone.utc)
        end = self.start + min(timedelta(hours=6), latest - self.start)
        with Vertical():
            with VerticalScroll():
                yield Label("Replay timeline")
                yield Static(
                    "Moves the render clock only. Local maps and markers may contain current data."
                )
                yield Label("Start (UTC)")
                yield Input(self.start.strftime(FORMAT), id="replay-start")
                yield Label("End (UTC)")
                yield Input(end.strftime(FORMAT), id="replay-end")
                yield Label("Seconds per frame")
                yield Input("3600", id="replay-step")
                yield Label("Seek to frame (starts at 1)")
                with Horizontal():
                    yield Button("Previous", id="replay-prev")
                    yield Input("1", id="replay-frame")
                    yield Button("Next", id="replay-next")
                yield Static("Choose a frame to preview.", id="replay-status", markup=False)
            with Horizontal():
                yield Button("Close", id="replay-close")
                if self.mission is not None and (self.mission / "mission.toml").is_file():
                    yield Button("Voyager 1", id="replay-voyager")
                yield Button("Open PNG", id="replay-open", disabled=True)
                yield Button("Preview frame", id="replay-preview", variant="primary")

    def status(self, message):
        self.query_one("#replay-status", Static).update(safe(message))
        self.query_one(VerticalScroll).scroll_end(animate=False)

    def _spec(self):
        return ReplayRange.parse(
            self.query_one("#replay-start", Input).value.strip(),
            self.query_one("#replay-end", Input).value.strip(),
            self.query_one("#replay-step", Input).value.strip(),
        )

    def preview(self, move=0):
        if self.worker and not self.worker.is_finished:
            self.status("Wait for this frame, or cancel it with Ctrl-C.")
            return
        try:
            spec = self._spec()
            field = self.query_one("#replay-frame", Input)
            message = f"Choose a frame from 1 to {spec.count:,}."
            number = whole_number(field.value.strip(), spec.count, message) + move
            instant = spec.frame(number)
            field.value = str(number)
        except ValueError as exc:
            self.status(str(exc))
            return
        self.status(f"Rendering Replay {number:,}/{spec.count:,} · {instant}")
        self.worker = self.run_worker(
            self.render_replay_frame(number, spec.count, instant, spec.frame(1)), exclusive=True
        )

    async def render_replay_frame(self, number, count, instant, start):
        try:
            preview = await self.session.preview(self.source, replay=(instant, start))
        except asyncio.CancelledError:
            self.status("Replay preview cancelled. The last successful frame is retained.")
            raise
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            self.status(f"Replay {instant} failed. {exc}")
            return
        self.last_frame = preview
        self.query_one("#replay-open", Button).disabled = False
        self.status(f"Replay {number:,}/{count:,} · {instant} · {preview.width} × {preview.height}")

    def on_input_submitted(self, event):
        if event.input.id == "replay-frame":
            self.preview()

    def on_button_pressed(self, event):
        match event.button.id:
            case "replay-close":
                self.action_close_replay()
            case "replay-voyager":
                self.open_voyager()
            case "replay-prev":
                self.preview(-1)
            case "replay-next":
                self.preview(1)
            case "replay-preview":
                self.preview()
            case "replay-open" if self.last_frame is not None:
                if not open_preview(self.last_frame.path):
                    self.status(f"Open {self.last_frame.path} while the editor is open.")

    def open_voyager(self):
        try:
            with_output = Path(tempfile.mkdtemp(prefix="mission-", dir=self.session.workspace.root))
            output = write_player(self.mission, with_output / "Voyager-1-Replay.html")
            shown = webbrowser.open(output.as_uri())
        except (KeyError, TypeError, OSError, ValueError) as exc:
            self.status(f"Could not open Voyager 1 Replay. {exc}")
        else:
            self.status(
                "Voyager 1 opened in your browser." if shown else f"Open {output} in your browser."
            )

    def cancel_replay(self):
        if self.worker and not self.worker.is_finished:
            self.worker.cancel()

    def action_close_replay(self):
        if self.worker and not self.worker.is_finished:
            self.status("Wait for this frame, or cancel it with Ctrl-C before closing.")
        else:
            self.dismiss(self.last_frame is not None)
