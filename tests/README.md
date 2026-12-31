# Tests

The public tests live here; `dev/` is ignored local evidence and working material.
Run the supported macOS stdlib suite with:

```sh
./scripts/xplanet.sh test
```

The data/configurator-model portable subset can run separately; it does not claim
macOS or Textual coverage:

```sh
PYTHONPATH=scripts:. TZ=Pacific/Auckland python3 -B -m tests.run_portable
```

Textual interactions are deliberately separate from stdlib discovery. After
explicitly preparing the isolated configurator runtime, run:

```sh
PYTHONPATH=scripts:. .state/configurator/venv/bin/python -B -m unittest discover -s tests/configurator/ui -v
```

GitHub runs the same UI suite in two separate steps before the full Python 3.11
macOS suite, using one isolated environment. Modules stay together and new modules
go in shard 2 unless assigned to shard 1 for balance. The macOS check requires
both shards to succeed. To reproduce one locally:

```sh
PYTHONPATH=scripts:. TZ=UTC .state/configurator/venv/bin/python -B -m tests.run_configurator_ui --shard 1
```

Fixtures are offline/synthetic or attributed public captures. Preserve raw fixture
bytes and `.gitattributes`.
Tests use disposable roots and stub operations; do not point them at a working
installation. See [architecture](../docs/architecture.md#verification-boundaries).

The supported macOS runner requires zero skips. The portable
runner permits only explicitly named zsh shell-boundary cases to
skip only when their required `/bin/zsh` or PATH executable is unavailable. It
does not exempt arbitrary skips by reason text. Other required checks, including
Git-index privacy, must still run; this is a capability boundary, not evidence
that the portable suite has run on every Linux host. Use a complete Git
checkout for release verification. Running selected tests directly
in a source-only copy is useful development evidence, not a verified release.
UI fixtures are plain helpers; blocking PTY tests use synchronous runners with
explicit geometry. File-identity tests use local `/tmp` storage with nanosecond
ctime/mtime evidence; a filesystem without that evidence is outside those fixtures
(the production safety checks are not weakened to make the tests pass).
## Launcher command contracts

The shell entrypoint's surviving command/help inventory, arguments (including
aliases), output channels, exit codes, and refusals are exercised by
`test_launcher_wiring.py`. Its offline providers stand in for operations that
would fetch data, select a runtime, install software, or apply a scene.

The existing deeper suites remain authoritative for command behavior:

- `test_cli_contract.py` and `test_health_launcher.py`: product result fields,
  status codes, and health options.
- `test_bootstrap.py`, `test_launcher_install.py`, `test_setup.py`, and
  `test_launcher_update.py`: install/update option handling and transactions.
- `test_launcher_render.py`, `test_monthly_map.py`, `test_desktop_agent.py`, and
  `test_desktop_transport.py`: finite frames, scene/clock selection, and native
  desktop lifecycle, including startup without the Python runtime.
- `tests/configurator/`: configuration, diagnostics, receipts, and preview/apply.
- `test_wallpaper_*` and the Linux presenter tests: desktop-specific transactions.

The command entrypoint is tested with zsh on macOS and Linux. The Linux suite
records supported Wayland entrypoints and the current refusal of macOS-only
lifecycle operations; it does not assert Linux managed-desktop parity. Windows
has no `xp` shell entrypoint. None of these fixtures access a real desktop,
update a live installation, or rely on user-specific paths.

To run the front-door and product contracts in isolation:

```sh
PYTHONPATH=scripts:. TZ=UTC python3 -B -m unittest -v tests.test_launcher_wiring tests.test_cli_contract
```

## Pull request checks

`Launcher PR gate` reports the combined PR result. Only regular additions
or edits to the root README and lower-case Markdown paths under `docs/`
(including the `README.md` indexes) qualify for the docs-only lane. Deletes,
mode changes, mixed changes, and changes to the release verification record
use the full lane. If the exact tested merge and its parents cannot be
classified, run the full lane. The gate refuses a missing plan, a failed or
cancelled required check, or a skip that the plan did not authorize.

The docs-only lane uses Linux and runs the documented bootstrap commands with
test doubles, checks local links and anchors, reads the Configurator guide
through its command, and checks the release index and exact monthly-map
example with the real shipped files. Reproduce it in a complete checkout:

```sh
PYTHONPATH=scripts:. TZ=UTC python3 -B -m tests.run_docs
```

The full PR lane adds macOS (including headless native presenter), Linux
Wayland transactions and portable data/configuration, synthetic Windows
wallpaper checks, Configurator UI/style, and renderer integration checks.
The UI shards fail on unexpected skipped tests; the Windows checks exercise
portable C++ logic, not the native Windows desktop. Main-branch pushes and manual dispatches
retain their full suites. The release qualification process and published
renderer pin are unchanged.

## Indexed privacy and fixture receipts

Release checks apply one shared path policy to every index entry and scan known
private identifiers in indexed text, including `.dat` and `.geojson` provider
fixtures. Working-tree replacements cannot substitute for indexed bytes. Text
and non-map binary source/fixtures each have 5 MiB per-file / 64 MiB aggregate
review budgets. Binary payloads are not decoded for arbitrary secret detection;
large shipped maps use the separate asset byte/mode checks. This is not a general
secret or license scanner.

[Selected fixture receipts](fixtures/provenance.json) pin current bytes and state
where original retrieval metadata is unknown. The historical scene
[goldens](fixtures/configurator/scenes/README.md) retain their hashes and versions.
Do not regenerate fixture bytes to accommodate current parsers.

## Independent launcher and renderer upgrades

Neither component requires a paired release. Before accepting a new handoff
protocol or releasing either component, exercise the published 2.2.4 renderer
and the 2.2.4-era launcher against both exact candidate revisions:

```sh
python3 -B tests/independent_upgrade_matrix.py \
  --old-launcher /absolute/path/to/published-launcher-checkout \
  --old-renderer /absolute/path/to/published-xplanet2 \
  --new-renderer /absolute/path/to/candidate-xplanet2
```

The macOS gate checks all four pairings, both in-place upgrade orders with
already applied satellite scenes, ordinary schema-3 receipts whose files stay
live, `--fixed-files` schema-4 receipts, exact preview frames, and installed-prerequisite pack/replay
verification. The script only writes disposable projects. For an installed
layout witness with real stock assets, also pass `--stock-share` naming a
read-only share directory to copy into the disposable fixture.

The **Renderer integration** workflow runs this gate on macOS when a candidate
renderer revision is selected rather than the published baseline. Dispatch
it with the exact launcher and renderer commit IDs before updating the
release pin; a green smoke test of the old pin alone is not a release gate
for the candidate pair. Neither the matrix nor its CI changes install,
upgrade, or select a renderer on the user's actual desktop.

## Explicit native overlay check

With an installed Xplanet binary supporting PNG, verify finite renders of the
ISS and a central solar-eclipse path:

```sh
PYTHONPATH=scripts:. python3 -B -m tests.native_renderer_overlays /absolute/path/to/xplanet
```

The check uses a historical public ISS TLE at its recorded epoch and a captured
NASA annular-eclipse table. It compares overlay-on/off pixels and checks a path
sample against its expected map position. Each frame has a 30-second timeout.
The files and temporary HOME are isolated under `/tmp`, with no provider
requests, wallpaper changes, launchd operations or extra dependencies. This is
finite renderer evidence, not a live feed, orbital-accuracy or desktop handoff
test. The offline suite remains renderer-independent.
