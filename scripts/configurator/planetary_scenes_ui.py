"""Browse and explicitly preview shipped TOML scenes without touching a draft."""

import asyncio
from pathlib import Path
import subprocess

from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Select, Static
from textual.worker import WorkerCancelled, WorkerFailed

from .declarative import SceneSession
from .planetary_scenes import PLANETARY_SCENES, preview_project, verify_preview_font
from .renderer_discovery import discover_authored
from .resources import safe


class PlanetaryStockScenes(ModalScreen[None]):
    DEFAULT_CSS = """
    PlanetaryStockScenes { align: center middle; }
    PlanetaryStockScenes > VerticalScroll { width: 92%; max-width: 100; height: 85%;
      border: round $accent; padding: 1 2; background: $surface; }
    PlanetaryStockScenes Static { margin-bottom: 1; }
    """
    BINDINGS = [
        Binding("escape", "back", "Back", priority=True),
        Binding("ctrl+c", "back", "Cancel", priority=True),
        Binding("ctrl+q", "back", "Back", priority=True),
        Binding("ctrl+d", "back", "Back", priority=True),
    ]

    def __init__(self, project, renderer=None):
        super().__init__()
        self.project = Path(project).resolve(strict=True)
        self.renderer = renderer
        self.session = None
        self.preview_worker = None
        self.closing = False

    def compose(self):
        with VerticalScroll():
            yield Static("Planetary stock scenes · Xplanet 2", markup=False)
            yield Static(
                "Local maps and fixed landing sites. Browsing does not alter your draft, "
                "fetch data, or change the desktop.",
                markup=False,
            )
            yield Select(
                [(scene.title, name) for name, scene in PLANETARY_SCENES.items()],
                value="moon",
                allow_blank=False,
                id="planetary-stock-choice",
            )
            yield Static("", id="planetary-stock-description", markup=False)
            with Horizontal():
                yield Button("Preview", id="planetary-stock-preview", variant="primary")
                yield Button("Open PNG", id="planetary-stock-image", disabled=True)
                yield Button("Back", id="planetary-stock-back")
            yield Static("", id="planetary-stock-status", markup=False)

    def on_mount(self):
        self.describe()

    def choice(self):
        return self.query_one("#planetary-stock-choice", Select).value

    def describe(self):
        scene = PLANETARY_SCENES.get(self.choice())
        if scene is not None:
            self.query_one("#planetary-stock-description", Static).update(
                f"{scene.description}\nTOML: {scene.relative_path.as_posix()}"
            )

    def status(self, text):
        self.query_one("#planetary-stock-status", Static).update(safe(text))

    def on_select_changed(self, event):
        if event.select.id == "planetary-stock-choice":
            self.describe()
            self.query_one("#planetary-stock-image", Button).disabled = True
            self.status("")

    def on_button_pressed(self, event):
        event.stop()
        mode = event.button.id
        if mode == "planetary-stock-back":
            self.action_back()
        elif mode == "planetary-stock-preview" and not self.closing:
            self.query_one("#planetary-stock-choice", Select).disabled = True
            self.query_one("#planetary-stock-preview", Button).disabled = True
            self.query_one("#planetary-stock-image", Button).disabled = True
            self.status("Checking and rendering the selected stock scene…")
            self.preview_worker = self.run_worker(self.preview(self.choice()))
        elif mode == "planetary-stock-image" and self.session is not None:
            image = self.session.preview_snapshot
            if image is not None and not event.button.disabled:
                if Path("/usr/bin/open").is_file():
                    try:
                        subprocess.Popen(
                            ["/usr/bin/open", str(image.path)],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                    except OSError:
                        self.status(f"Open the retained PNG with your image viewer: {image.path}")
                else:
                    self.status(f"Open the retained PNG with your image viewer: {image.path}")

    async def preview(self, name):
        try:
            await self.close_session()
            renderer, note = await asyncio.to_thread(discover_authored, self.project, self.renderer)
            if not renderer:
                raise ValueError(note)
            with preview_project(self.project, name, renderer) as (project, anchor, source, font):
                self.session = SceneSession(anchor, renderer, project)
                valid, diagnostics = await self.session.validate(source)
                if not valid:
                    detail = "\n".join(
                        f"{item.get('field', 'Scene')}: {item.get('message', '')}"
                        for item in diagnostics
                    )
                    raise ValueError(detail)
                image = await self.session.preview(source)
                verify_preview_font(font)
            self.status(
                f"Preview ready: {image.width} × {image.height}.\n{image.path}"
                + (f"\n{image.warnings}" if image.warnings else "")
            )
            self.query_one("#planetary-stock-image", Button).disabled = False
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            self.status(f"Preview unavailable: {exc}")
        finally:
            if not self.closing:
                self.query_one("#planetary-stock-choice", Select).disabled = False
                self.query_one("#planetary-stock-preview", Button).disabled = False

    async def close_session(self):
        if self.session is not None:
            await self.session.close()
            self.session = None

    def action_back(self):
        if not self.closing:
            self.closing = True
            self.query_one("#planetary-stock-back", Button).disabled = True
            self.run_worker(self.close_gallery())

    async def close_gallery(self):
        if self.preview_worker is not None and not self.preview_worker.is_finished:
            self.preview_worker.cancel()
            try:
                await self.preview_worker.wait()
            except (WorkerCancelled, WorkerFailed):
                pass
        await self.close_session()
        self.dismiss(None)
