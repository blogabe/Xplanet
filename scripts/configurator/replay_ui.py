"""Read-only timeline controls for the authoring draft."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import subprocess
import tempfile
from pathlib import Path
import webbrowser

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Static

from .declarative import open_preview
from .cue_ui import CueEditor
from .scene_cues import chapters
from .mission_replay import MISSION, write_player
from .replay import FORMAT, ReplayRange, timeline_time, whole_number
from .resources import safe


@dataclass(frozen=True)
class ReplayOutcome:
    source: str
    rendered: bool


class ExportDestination(ModalScreen[str | None]):
    CSS = """
    ExportDestination { align: center middle; }
    ExportDestination Vertical { width: 70; max-width: 95%; height: auto;
      border: round $accent; padding: 1 2; background: $surface; }
    ExportDestination Horizontal { height: 3; }
    ExportDestination Horizontal Button { width: 1fr; }
    """

    def __init__(self, count):
        super().__init__()
        self.count = count

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(f"Export {self.count:,} PNG frames from this draft.")
            yield Static("Enter a new absolute output directory. Nothing is overwritten.")
            yield Input(placeholder="~/Movies/xplanet-replay", id="export-destination")
            with Horizontal():
                yield Button("Cancel", id="export-cancel")
                yield Button("Export", id="export-confirm", variant="primary")

    def on_button_pressed(self, event):
        if event.button.id == "export-cancel":
            self.dismiss(None)
        elif event.button.id == "export-confirm":
            value = self.query_one("#export-destination", Input).value.strip()
            if value:
                self.dismiss(value)

    def key_escape(self):
        self.dismiss(None)


class ReplayTimeline(ModalScreen[ReplayOutcome]):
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
        self.end = None
        try:
            cues = chapters(source)
            if cues:
                self.start = timeline_time(cues[0][0])
                self.end = timeline_time(cues[-1][0])
        except ValueError:
            pass

    def compose(self) -> ComposeResult:
        latest = datetime.max.replace(tzinfo=timezone.utc)
        end = self.end or (self.start + min(timedelta(hours=6), latest - self.start))
        with Vertical():
            with VerticalScroll():
                yield Label("Replay timeline")
                yield Static(
                    "Replay uses the authored camera cues. Local maps and markers may contain current data."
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
                yield Label("Jump to chapter")
                yield Select(self.chapter_options(), id="replay-chapter")
                yield Button("Add chapter or camera keyframe", id="replay-add-cue")
                yield Static("Choose a frame to preview.", id="replay-status", markup=False)
            with Horizontal():
                yield Button("Close", id="replay-close")
                if self.mission is not None and (self.mission / "mission.toml").is_file():
                    yield Button("Voyager 1", id="replay-voyager")
                yield Button("Open PNG", id="replay-open", disabled=True)
                yield Button("Preview frame", id="replay-preview", variant="primary")
                yield Button("Export sequence", id="replay-export")

    def chapter_options(self):
        try:
            return [(f"{label}  ·  {utc}", utc) for utc, label in chapters(self.source)]
        except ValueError:
            return []

    def on_select_changed(self, event):
        if event.select.id != "replay-chapter" or not isinstance(event.value, str):
            return
        # This is a seek command, not a persistent choice. Picking the same
        # chapter after stepping to another frame must seek again.
        event.select.clear()
        if self.worker and not self.worker.is_finished:
            self.status("Wait for this frame, or cancel it with Ctrl-C.")
            return
        try:
            spec = self._spec()
            instant = timeline_time(event.value)
            if instant < spec.start:
                raise ValueError("This chapter precedes the replay start. Move the start earlier.")
            if instant > spec.end:
                raise ValueError("This chapter follows the replay end. Move the end later.")
        except ValueError as exc:
            self.status(str(exc))
            return
        self.status(f"Rendering Replay chapter · {event.value}")
        self.worker = self.run_worker(
            self.render_replay_frame(None, spec.count, event.value, spec.frame(1)), exclusive=True
        )

    def author_cue(self):
        if self.worker and not self.worker.is_finished:
            self.status("Wait for this frame, or cancel it with Ctrl-C.")
            return
        try:
            spec = self._spec()
            raw = self.query_one("#replay-frame", Input).value.strip()
            index = whole_number(raw, spec.count, f"Choose a frame from 1 to {spec.count:,}.")
        except ValueError as exc:
            self.status(str(exc))
            return
        self.app.push_screen(CueEditor(self.source, spec.frame(index)), self.accept_cue)

    def accept_cue(self, source):
        if source is not None:
            self.source = source
            self.query_one("#replay-chapter", Select).set_options(self.chapter_options())
            self.status("Cue added to the draft only. Preview it, or close Replay to edit or save.")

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
        position = "chapter" if number is None else f"{number:,}/{count:,}"
        self.status(f"Replay {position} · {instant} · {preview.width} × {preview.height}")

    def on_input_submitted(self, event):
        if event.input.id == "replay-frame":
            self.preview()

    def on_button_pressed(self, event):
        match event.button.id:
            case "replay-close":
                self.action_close_replay()
            case "replay-add-cue":
                self.author_cue()
            case "replay-export":
                self.start_export()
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

    def start_export(self):
        if self.worker and not self.worker.is_finished:
            self.status("Wait for the current operation, or cancel it with Ctrl-C.")
            return
        try:
            spec = self._spec()
        except ValueError as exc:
            self.status(str(exc))
            return
        self.app.push_screen(ExportDestination(spec.count), lambda dest: self.export_to(spec, dest))

    def export_to(self, spec, dest):
        if dest is not None:
            self.status(f"Exporting {spec.count:,} replay frames. Ctrl-C cancels.")
            self.worker = self.run_worker(self.run_export(spec, dest), exclusive=True)

    async def run_export(self, spec, dest):
        try:
            path = await self.session.export_sequence(
                self.source, dest, start=spec.frame(1), end=spec.frame(spec.count), step=spec.step
            )
        except asyncio.CancelledError:
            self.status("Export cancelled. Any completed frames remain; check for index.tsv.")
            raise
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            self.status(f"Export failed. {exc}")
        else:
            warning = (
                self.session.sequence_warnings
                or "Ordinary sequence export, not a dependency-certified replay snapshot."
            )
            self.status(f"Exported {spec.count:,} PNG frames and index.tsv to {path}. {warning}")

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
            self.dismiss(ReplayOutcome(self.source, self.last_frame is not None))
