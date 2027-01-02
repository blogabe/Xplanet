# Running TotalMarker independently

TotalMarker runs on Linux with Python 3.11+ and the standard library; no pip
packages are required. Start with a checkout and a personal configuration:

```sh
git clone https://github.com/blogabe/Xplanet.git Xplanet
cd Xplanet
cp config/totalmarker.example.toml config/totalmarker.toml
```

Review `config/totalmarker.toml` before refreshing your sources. Configure a
real cloud source to replace the example's `.invalid` cloud URL. Volcanoes use
the Smithsonian GVP CAP feed only. See [volcano sources](technical-notes.md#volcano-sources) for the optional custom URL and freshness rules. Quakes use USGS and
storms use NHC/JTWC. NORAD and eclipse stay disabled until deliberately configured.

```sh
./scripts/run-totalmarker --help
./scripts/run-totalmarker quake
./scripts/run-totalmarker health --verbose
```

Use `clouds`, `storm`, or `volcano` in place of `quake` for other products.
`health` reads saved results; `health --live` validates configured sources
without updating normal outputs. An unrun product has unknown health.

The wrapper honors `TOTALMARKER_PYTHON`, then a saved project interpreter choice,
then finds Python 3.11+ on `PATH` and existing Homebrew locations. Set
`TOTALMARKER_PYTHON` to an absolute interpreter path to override discovery.
The [runtime selection details](python-runtime.md) also explain macOS management;
Linux users need neither Homebrew nor uv. It uses the checkout as its root, including
when called from another directory. Keep `scripts/totalmarker/` intact,
including its `data/` directory.

Default outputs are `images/clouds-4096.jpg`, `markers/quake`, `markers/volcano`,
`markers/storm`, `arcs/storm`, and `markers/updatelabel`, with persistent state in
`.state/totalmarker/` and events in `logs/totalmarker/events.jsonl`. Paths resolve
against the checkout root. Failed refreshes retain verified last-good data until its product-specific
expiry. A failed storm source does not stop validated peers from publishing,
even on first install. A failed satellite does not stop a validated peer
from refreshing after the layer has been initialized.

Linux users manage scheduling (for example, cron or systemd timers) and Xplanet
rendering separately. For Linux configuration and wallpaper, see
[portable setup](portable-install.md) and [desktop-wayland](../presenters/linux/README.md).
macOS Homebrew installation and launchd jobs do not apply to Linux.

## Offline tests

In a Git checkout, run `PYTHONPATH=scripts:. python3 -B -m tests.run_portable`
for the portable subset. `xplanet.sh test` runs the supported macOS suite and is
not the Linux entry point. Hosted CI also runs Ubuntu documentation,
Wayland transaction, paired renderer, and portable data/configuration checks.
These do not replace testing live desktop behavior or live provider access.

## Standalone aurora overlay

With `[aurora] enabled = true` in your TOML, run:

```sh
./scripts/run-totalmarker aurora --overlay-only
```

Schedule it independently every five minutes if desired. It writes a transparent
2:1 equirectangular PNG to `.state/totalmarker/aurora/overlay.png` and reports
observation, forecast, and expiry times as Unix timestamps. Consume that PNG
only while fresh; the saved file can remain for diagnostics after expiry.
No Xplanet process, display, cloud feed, or additional Python package is
needed. Optional night-map compositing on Linux needs Pillow available to the
selected interpreter; macOS uses the built-in graphics frameworks via Swift.
See [Aurora](management.md#aurora) for the local night-map handoff and disable
procedure.

See [meteor showers](meteor-showers.md) for the optional offline overlay and
its manual refresh command.
