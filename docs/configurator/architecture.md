# Configurator architecture

The shell entry point `scripts/xplanet.sh config` dispatches through
`scripts/run-configurator`. Help and the bundled guide need no Python.
The editor uses Textual in a project-private, lock-checked Python
environment. The headless review, selection, and pack helpers do not
require Textual.

- `renderer_discovery.py` resolves the checkout renderer and scene.
- `declarative_ui.py` handles drafts, scene browsing, preview, and saved
  TOML copies. `declarative.py` delegates scene interpretation and rendering
  to xplanet2. It bounds image and diagnostic output and retains the last
  successful preview if a new render fails.
- `toml_handoff.py` handles explicit v2 review and selection with the
  renderer's native receipt command. Selecting a scene does not manage jobs
  or replace the running desktop.
- `replay_ui.py`, `scene_cues.py` and `mission_replay.py` handle frame-time
  replay and the offline mission atlas. `replay_bundle.py`, `scene_pack.py`
  and `scene_registry.py` handle offline data and scene portability.
- The headless 1.6.2 launcher can still inspect or roll back an existing
  native selection. See [legacy launcher compatibility](apply-design.md)
  and the renderer's [legacy import path](import.md).

The editor trusts local scene references; it is not a security sandbox.
Pack and bundle boundaries have separate path, integrity, and size checks.
