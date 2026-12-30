# Terminal management

Use this guide for macOS setup, desktop control, and troubleshooting. For Linux,
see [portable setup](portable-install.md), [foreground Wayland wallpaper](../presenters/linux/README.md),
and [standalone TotalMarker](totalmarker-standalone.md).

## Quick start

1. Install through the [README one-liner](../README.md#install-on-macos), or clone
   into a new directory and run `./scripts/xplanet.sh` for guided management.
2. Follow Guided setup: prepare personal files, choose data sources, and review
   the proposed schedules. Keep unconfigured products disabled; cloud access
   needs your source and credentials. Volcanoes use automatic source selection.
3. Accept the optional start offer, or run `./scripts/xplanet.sh start` afterward.
   This asks launchd to run the configured renderer; it does not certify a frame.
4. Expect the live desktop to update asynchronously. If it does not, inspect
   `logs/xplanet-error.log` before retrying.
5. Run `./scripts/xplanet.sh health` for saved data status. Only an explicit
   `health --live` checks provider access. Failed refreshes retain older output.
6. To explore scenes independently, run `./scripts/xplanet.sh config` and
   confirm the one-time preparation if prompted. Saving, selecting, and restarting
   are separate actions; the [Configurator guide](configurator/user-guide.md) explains them.

## TotalMarker timing units

In `config/totalmarker.toml`, use whole units as named in each key:

- **Check intervals:** minutes for clouds, earthquakes, and storms; hours for
  volcanoes (`check_interval_hours = 23`), NORAD (`check_interval_hours = 2`),
  and eclipses (`check_interval_hours = 24`).
- **Label warnings:** hours for clouds, earthquakes, and storms; days for
  volcanoes and NORAD.
- **Other settings:** seconds for network timeouts, days for NORAD's
  `max_age_days`, and hours for eclipse `notify_hours`.

The scheduler (launchd plist, cron, or systemd timer) decides when
TotalMarker runs. The TOML `check_interval_*` is the minimum time between
fetches when saved data can still be reused. A manual run can also reuse
recent data. Lowering the TOML value does not make the scheduler run more
often; raising it above the scheduled interval can make a run skip a fetch.
For example, the quake plist runs every 20 minutes, but TotalMarker can
reuse valid saved quake data fetched less than 18 minutes ago.

Each setting has one name and unit. A name that only older versions read, or an
INI file, stops the command with a message that gives the current name. The [advanced TotalMarker overrides](technical-notes.md#advanced-totalmarker-overrides)
are available for deployments such as unusually large cloud maps.

## Show earthquake clusters

Set `clusters_enabled = true` in the existing `[quake]` section of
`config/totalmarker.toml`. Keep a Week or Month feed with reporting size All,
1.0 or 2.5 so it includes the smaller events. Existing configurations leave
clusters off. The next normal quake refresh picks up the change.

A cluster groups at least three M3.0+ earthquakes from the last seven days
of the USGS feed, all within 15 km of an M4.0+ member. The strongest eligible
events get first pick of nearby members, and each event is counted at most once.
To avoid overlapping labels, only the strongest eligible cluster is shown
within 50 km of a cluster already on the map. Its count is not enlarged.
In your Earth scene TOML, add `"markers/quake-clusters"` to
`[layers].markers`. Keep the existing `"markers/quake"` entry for ordinary
events. Renderer 2.2.4 and later skip a missing cluster file before the
first refresh. Keep existing scene settings if you are still using an
older renderer. In `[quake]`, `clusters_size_px = 24` sets the cluster circle
diameter (8–64), and `clusters_color = "0x865E50"` sets its RGB color.
The fill is 36% transparent. Ordinary quake rings use `pixel_factor`
(unless a `pixel_max` rule or custom image replaces that size), with a
maximum radius of 1024. Neither setting changes the other layer.
There is one short count per group, not a combined magnitude or hazard alert.
Overlapping circles are a display symbol anchored at the group location, not
individual epicenter positions. Events at or above the individual cutoff keep their
regular rings instead of receiving a second circle. Remove the cluster marker
line to hide this layer without changing ordinary quake markers.

If the optional cluster layer cannot be built or written, ordinary quake
markers still refresh. The run reports a `cluster_warning` and retains the
last good cluster layer. Invalid feed responses do not replace either layer.
TotalMarker retires unused sprites from known managed layers after a later
successful cluster refresh, giving an in-progress render time to finish.
It does not scan for or remove unrelated images.

## Choose a cloud provider

Setup copies the [complete TotalMarker template](../config/totalmarker.example.toml)
only when personal `config/totalmarker.toml` is missing. Edit that personal file,
not the shipped template; do not replace an existing configuration with a recipe.

- **Custom:** keep `provider = "custom"` in `[cloud]` and replace the `.invalid`
  `url_template` in `[cloud.custom]` with your permitted HTTPS source. Leave
  credentials empty for `auth_mode = "none"`; use supported authentication only
  when your source requires it.
- **Xeric:** set `provider = "xeric"` in `[cloud]`. The fixed HTTPS URL and Basic
  authentication settings already exist in `[cloud.xeric]`; supply your subscription
  credentials there or name the environment variables holding them. Never commit
  personal credentials. LaunchAgents do not inherit your interactive shell environment.

Set `[cloud].resolution` once; the URL and output filename templates follow it.
Configure the source before enabling refreshes. Keep existing paths, labels and
other products unchanged unless you deliberately want to change them.

## Choose a volcano source

New configurations use `provider = "auto"` under `[volcano]`. TotalMarker
checks the official CAP feed first and can fall back once to the official Weekly
Report HTML. Both formats describe the same Smithsonian/USGS weekly report.
Setup asks before a live refresh and before installing automation, but does not
ask you to choose a format.

Keep Auto unless you need to diagnose one feed, avoid a known problematic
endpoint, or use a custom CAP URL. To pin a source, set `provider = "cap"`
or `provider = "weekly_html"`; neither setting falls back. A custom HTTPS URL
requires `cap`. Set `enabled = false` to disable refreshes and omit new volcano
automation. Setup preserves existing personal settings and registered jobs.
See [volcano sources](technical-notes.md#volcano-sources) for validation and
cached-marker behavior.

## Optional ISS and solar-eclipse overlays

These Earth overlays are off by default. Guided setup offers refresh and
scheduling when they are enabled; start, restart, and update do not fetch them.
Edit your personal `config/totalmarker.toml`, not the shipped template, and
select a custom Earth TOML scene as described in the [v2 configuration guide](launcher-config-migration.md).
Change keys in their existing tables. The refresh commands write data; the
scene tells Xplanet what to draw. For 1.6.2 only, use the Earth section of
`config/xp.conf` instead of TOML scene layers.

### Show the ISS

In `[norad]`, set `enabled = true` and keep `catalog_ids = "25544"` for the
International Space Station. The shipped ISS profile supplies the caption and
style; an [imported icon](installed-satellite-icons.md) is optional. For other
satellites, IDs 100000–339999 need a renderer that reports Alpha-5 in
`xplanet2 --version` (1.6.2: `xplanet -version`).

Run from your checkout:

```sh
./scripts/xplanet.sh norad
```

With the default output path, a successful refresh produces
`satellites/totalmarker` and its matching `satellites/totalmarker.tle`.
Append `"satellites/totalmarker"` to `[layers].satellites` in your
Earth scene TOML; for 1.6.2 only, add `satellite_file=totalmarker` under
`[earth]` in `config/xp.conf`.

Keep the two files together and use current elements; the installed sample TLE
is historical. Xplanet estimates position from the elements, not from live
telemetry. Refresh explicitly and check `./scripts/xplanet.sh health --verbose`
before interpreting the overlay. TotalMarker tries each selected object even
when another fails. It may retain previously verified elements until
the configured age limit, then clears those expired rows at the next refresh
check, including during the provider retry interval. An incomplete refresh
does not advance the last successful time.

### Show a central solar-eclipse path

In `[eclipse]`, set `enabled = true`. Leave `path_url = ""` to discover a
current or upcoming central event, or set it to a NASA GSFC central-path table,
such as the [February 6, 2027 annular solar eclipse](https://eclipse.gsfc.nasa.gov/SEpath/SEpath2001/SE2027Feb06Apath.html).
Total, annular, and hybrid paths are supported; partial-only events are not.
Run:

```sh
./scripts/xplanet.sh eclipse
```

With the default output paths, append `"markers/eclipse"` to
`[layers].markers` and `"arcs/eclipse"` to `[layers].arcs` in your
Earth scene TOML. For 1.6.2 only, add `marker_file=eclipse arc_file=eclipse`
under `[earth]` in `config/xp.conf`.

These references draw `markers/eclipse` and `arcs/eclipse`. The producer writes
header-only files outside its display window, from the first timed path sample
minus `notify_hours` (48 hours by default) through one hour after the last timed
sample. A successful refresh of a distant event can therefore leave nothing to
draw. The overlay shows a published prediction, not a rendering of the eclipse
itself. Neither native overlay requires SPICE or an external ephemeris.

After editing the native configuration, try `./scripts/xplanet.sh preview` to
render a separate custom Earth frame before restarting the desktop. Visibility
also depends on framing, scene time, and whether the object or path is in view.

### Optional launchd examples

After a manual refresh works, you can choose to schedule either producer using
the [NORAD LaunchAgent example](../scripts/launchd/local.xplanet.norad.plist.example)
or the [eclipse LaunchAgent example](../scripts/launchd/local.xplanet.eclipse.plist.example).
Interactive setup offers a first Aurora, NORAD, or eclipse refresh when that
feature is enabled in the TOML. If you choose to register automation, enabled
NORAD and eclipse jobs are included even if you skip the first refresh. Setup
keeps compatible copied LaunchAgents in place. If it can't verify a copied
agent, it preserves it and lists the skipped job in the final warning
summary without blocking other jobs. Aurora is scheduled only when the desktop scene uses its night map;
an enabled Aurora forecast can still be refreshed manually. Scripted setup
keeps its existing answer sequence and does not offer these first-refresh
prompts. The jobs refresh the overlay files; they do not start,
stop, or restart Xplanet or edit your display settings.

- **NORAD** runs at :40 every three hours (00:40, 03:40, …, 21:40).
- **Eclipse** runs at 06:15 and 18:15.

Times are local to the Mac. These are opportunities to run the commands, not
guaranteed provider requests. TotalMarker applies its own cache and freshness
rules (default check intervals: two hours for NORAD and 24 hours for eclipse).
Eclipse can reevaluate when the display window changes; a successful run may
still draw nothing outside that window.

To register a job manually instead, make a separate personal copy without the
`.example` suffix. In a plist editor,
replace `__XPLANET_ROOT__` in the working directory, launcher argument, and both
log paths with the absolute checkout path. The checkout's `logs/` directory must
exist. Keep the launcher path and its command as separate arguments; do not use
`~` or shell variables in paths. Review the copy with
`/usr/bin/plutil -lint -- /absolute/path/to/your.plist` before deliberately
installing it as a per-user LaunchAgent. Do not overwrite an existing agent.
Check `logs/xplanet.log` and the product's own error log if a scheduled run fails.

### Optional compact update labels

To use the three-column product/date/time block, set
`compact_output = "markers/updatelabel-compact"` under `[labels]` in
`config/totalmarker.toml`, and point the Earth scene at
`"markers/updatelabel-compact"` in `[layers].markers` instead of
`"markers/updatelabel"` (1.6.2 only: `marker_file=updatelabel-compact`).
Setup initializes this display file when enabled. Outside setup, use
`./scripts/xplanet.sh label` to create it from saved status without fetching.
The original marker file remains the source for timestamp updates. Generated
rows for disabled feeds are hidden in the compact copy, not removed by the
compact formatter from the original marker file.

The update label tells you how current the saved data is, not whether the
most recent fetch succeeded:

| Status | What it means | Standard default | Compact color |
| --- | --- | --- | --- |
| Healthy (`ok`) | The saved timestamp is within the product's warning window. | Green | Same as the standard label |
| Warning (`warning`) | The saved data is older than the warning window, but not older than twice that window. | Yellow | Amber (`0xE5BC75`) |
| Error (`error`) | The timestamp is missing or invalid, or the saved data is more than twice the warning window old. | Red | Orange (`0xF2A878`) |

Aurora is the exception: a valid forecast is healthy until it expires,
warning once expired, and error if no valid forecast is available.

Set `ok` under `[labels.colors]` to a named color or a quoted `0xRRGGBB`
value. If you preferred the old compact blue-gray, use `ok = "0xA0B4C8"`.
The `warning` and `error` settings only change the standard label.
To match the bottom-left Earth caption to healthy update rows, use the same
color in the scene's `[label].color_rgb = [230, 238, 245]` and
`ok = "0xE6EEF5"` in
TotalMarker TOML (1.6.2 only: `XPLANET_LABEL_COLOR=0xE6EEF5` in `xp.def`).

### Explore a scene without changing the desktop

Use **Browse scenes** in [Configurator](configurator/user-guide.md) for
the shipped Earth and planetary scenes. Use [offline replay](configurator/eclipse-replay.md)
to preview a historical eclipse with recorded inputs. This does not
fetch historical data or change the desktop.

## Using management

Run `scripts/xplanet.sh` without arguments in a terminal to open management.
Opening management assesses saved health once when configured; it does not refresh providers or change configuration. Leaving or cancelling makes no operational changes. `q` or EOF exits;
Ctrl-C interrupts. In capable terminals, Up/Down moves the highlight, digits 1–9 or h
highlight an option (h selects 10, Help), and Enter activates it; q exits immediately. Limited terminals
use numbered line input. Windows smaller than 100 columns × 34 rows also use
numbered input and normal scrollback so full status remains available instead
of scrolling off the alternate screen. Enlarging then reopening restores arrows. With redirected input or output, no arguments prints usage instead. `--help` and named commands retain their direct behavior.

After a manual clone into a new directory, bare `xplanet.sh` is the interactive
front door. Direct `install` provisions Xplanet/Python and continues to setup;
`setup` prepares configuration/data/schedules using existing prerequisites.
Neither means overwriting or cloning over an existing checkout.

Guided install/setup checks prerequisites only when selected. It proposes missing
Homebrew installations before asking for approval; Homebrew itself must already
be installed. Compatible Python 3.11+ interpreters and `TOTALMARKER_PYTHON` remain
supported. [Advanced Python](python-runtime.md) offers an explicit later change between Homebrew
(recommended) and uv-managed Python, with explicit provisioning and save confirmation.
Existing scheduled interpreter overrides are preserved; see that page before switching.

Configuration-file presence distinguishes new, partial, and existing installations;
this is not a readiness or health check. Shell-style executable definitions are
left for setup to validate rather than evaluated while opening management.
Existing configurations are not automatically reinstalled. Guided setup
confirms preparation and automation and leaves existing jobs alone. On the v2
stock scene it only offers desktop startup at login: no feed jobs, refreshes,
or monthly map job. Configured project scenes can opt into additional jobs.
Only after setup completes does management offer an explicit desktop start.
Cancelling/stopping setup returns directly to the menu. After completed setup
and the optional start offer, new/partial flows acknowledge the summary and exit; existing installations
return to management. macOS may show a notice for the background job; it does
not need permission to control Finder.

`config` and the Configurator menu open the
[Xplanet 2 TOML editor](configurator/declarative-scenes.md). The editor can guide
you through private dependency preparation, and missing prerequisites leave
management usable. Saving, selecting for next start, and restarting are
separate actions. For an older `.conf`, use the [one-time importer](configurator/import.md). Management retains installation, schedules, and lifecycle.

Setup's apply-mode exit status is explicit: **0 completed**, **3 cancelled or
stopped**, **1 failed core steps**, **2 invalid setup or ended input**. Exit 3 is
an intentional change from the previous cancellation status of 0, including
when setup is reached through install/bootstrap. Early cancellation prepares
nothing; stopping after configuration review retains preparation already done.
To restore an existing installation when using the one-line bootstrap, wait
for `Step 1) Continue with Xplanet preparation?`. In another terminal, copy
the personal files you want to keep (`xplanet.toml`, `launcher.toml`,
`totalmarker.toml`, and `earth`, including referenced authored scene files;
`xp.conf` and `xp.def` only for 1.6.2) into the displayed `config/` directory. Then answer yes. Setup
checks for those files after you confirm and copies examples only for missing
ones. An installed renderer path change still needs its own confirmation.
For a fresh setup, answer yes without copying any files.

`setup --check` still uses 1 for preparation needed and 0 for ready;
`setup --dry-run` uses 0 for a successful inspection.

When `config/totalmarker.toml` is absent, saved health shows a setup hint without
starting Python or creating configuration. Update explains when
this checkout lacks a remote-tracking upstream before asking for confirmation.
The direct update command retains all of its validation and race checks.
Health exit 1 means the assessment completed and found source issues; management
shows an Issues result. Execution/configuration failures remain errors. Terminal
source names use green for current, yellow for stale/uncertain, red for recorded
failure, neutral for unassessed freshness with valid output, and dim for disabled.
Text labels remain authoritative; JSON and nonterminal output have no colors.

Management delegates start, stop, restart, update, and saved health to the existing
commands. It confirms lifecycle/update actions; stop removes the managed desktop
job and stops this user's normal/configured renderer processes, including finite
renders. `restart` preserves an owned, running v2 desktop until its replacement
is ready; the older restart path stops first.
The foreground launchd renderer has no automatic respawn after intentional stop.

The screen separates desktop process/job status, next-start selection, and saved
data health. Opening management assesses saved health once, locally, with a
five-second budget. This may start the selected Python, but never executes
`xp.def`, a renderer, provider refresh, or lifecycle command. Missing configuration
shows a setup hint; timeout or inspection failure leaves health unknown.
Choose **Saved health (7)** to retry or inspect details. Navigation and resizing
reuse the dated snapshot; this is not a live access check or polling dashboard.

Setup status indicates file presence, not validated settings. Next-start selection
is separate from the running display: **Running scene: not identified** means the
menu cannot establish which scene is displaying. Start revalidates selected assets
and the executable; invalid selection is not silently replaced with a custom scene.
Opening management does not import the selected scene into the configurator.
See [dashboard implementation](architecture.md#management-dashboard-and-terminal-input)
for the inspection, caching, and input contracts.

Desktop facts are read-only: normal `xplanet2` or legacy `xplanet` process-name detection for the current
user, and registration of `local.xplanet.desktop`. Registration does not establish
that a renderer is running. “Not detected” is neutral, and does not exclude a
custom executable with a different process name; inspection failure says unknown.

Capable terminals keep menus and actions in one alternate screen. Short results
and cancellations return automatically; saved health, completed Python selection,
executed updates, errors, and completed setup pause for **any key**. Ctrl-D exits
and Ctrl-C interrupts. There is no timed pause; real decisions still require
confirmation. Direct/noninteractive commands never acquire this pause.

Long output can scroll within the interactive screen, depending on the terminal.
For a complete scrollback transcript, run the corresponding named command directly.
Exiting management restores the original screen and terminal modes. `NO_COLOR`
disables color; limited terminals use plain output. Completion describes the
selected command, not renderer readiness or data health.

Guided setup separates prerequisites, missing dependency installation,
configuration/data/schedules, and optional desktop start with headings and spacing.
A fresh checkout uses the standard XP2 package, including CSPICE. An
existing 1.6.2 checkout stays on 1.6.2; an existing TOML checkout runs
setup with its configured renderer without installing another package.
Its final summary reports whether setup completed and start was skipped, succeeded,
or failed. Cancelling or stopping still retains any preparation already completed.
Installer failures keep their output on screen until acknowledged; direct install
and setup retain their documented exit statuses.

### Optional zsh tab completion

At the end of guided setup, you can copy the bundled
[`_xplanet.sh`](../scripts/completions/_xplanet.sh) into an existing completion
directory. In the interactive zsh where you want to use it, run:

```zsh
print -rl -- $fpath
```

Paste an absolute path (or a path starting with `~/`) from that list into the
setup prompt, or press Enter to skip. Choose a writable directory you own,
without symbolic links. Setup never creates a directory, replaces an existing
completion file, edits startup files, or runs `compinit` for you. Scripted setup
and preparation checks skip this offer.

Open a new zsh session that already runs `compinit`, then press Tab after
`xplanet.sh ` to complete a command. This also works when invoking the script
by path. Completion does not put the launcher on `PATH`. To install the file
manually instead, copy it to the chosen directory as `_xplanet.sh`.

## Desktop commands

Shell `preview` and `render` write replaceable images and renderer scratch beneath
`output/preview/`. Configurator preview is temporary; **Save copy** writes a new
scene file without overwriting the original. Replay can export PNG frames to a new
directory. Existing scenes and exports are left in place.

`setup --help` lists setup modes without inspecting configuration or prerequisites.


For Xplanet 2, both preview and render use the next-start scene at its
authored size and clock, with an optional `--at UTC` override. They do
not use an unsaved draft. See [Xplanet 2 configuration](launcher-config-migration.md).

For 1.6.2 only, without a scene selector, start uses `XPLANET_GEOMETRY`
from `xp.def` when nonempty; render uses the configured dimensions
and preview uses 1920×1080. Both use the checkout's custom Earth configuration.

Stop removes the managed job and signals current-user normal/configured Xplanet
processes, including matching finite renders and other checkouts. It does not
discover arbitrary executable names from historical scenes.
On macOS, `restart` of an owned, running v2 desktop starts a replacement in the
other launchd slot and waits for a visible frame on each selected display before
retiring the old job. It does not broadly signal unrelated finite renders during
that handoff. When there is no running v2 desktop to hand off, restart uses the
ordinary stop-then-start path. A custom desktop catches up a configured monthly
map; selected scenes retain their reviewed map.
Start asks launchd to run one foreground desktop, without
`RunAtLoad`, `KeepAlive`, or automatic respawn after stop. It registers the regular
`~/Library/LaunchAgents/local.xplanet.desktop.plist` file on a fresh start, then
explicitly kickstarts it. A reviewed restart can also use the alternate
`local.xplanet.desktop.alt.plist` slot. The launcher generates these from the
[tracked template](../scripts/launchd/README.md); do not copy, link, or edit it.
No logout or login is required. Repeated start leaves the running
renderer in place; stop unloads it and a later start registers it again. Python runs TotalMarker and the
isolated configurator; lifecycle remains zsh.

An existing desktop registration loaded from `.state/xplanet/desktop.plist`
requires explicit `restart` to migrate to the standard LaunchAgents pathname.
Plain `start` leaves it running and reports that instruction. Restart validates
configuration and destination before stopping; a foreign, linked, or edited
same-name plist or unverified loaded job is refused rather than overwritten.
If the generated plist goes missing while the job is still registered, run
`start` to recreate it without replacing a running renderer. `restart` can
also recover it before restarting. If the loaded job cannot be verified,
neither command takes it over. Leave other LaunchAgents alone.

The previous `.state` plist is retained unchanged. Existing file/directory
permissions are preserved, not repaired.

On the first start after upgrading from the old `-fork` launcher, an existing
unmanaged Xplanet process produces a request to use `restart`; setup never kills
it automatically. The existing login trigger stays compatible and can start the
display on a later login. Stopping a display does not disable login automation.
Start reports launchd's acceptance, not proof that the renderer produced an image;
renderer errors go to `logs/xplanet-error.log`. Normal and configured executable
names (including a resolved symlink target) are included in broad stop. Desktop
launch resolves executable symlinks. Unmanaged renderers with names outside this
set are not automatically discovered. Keep the normal `xplanet` executable name
for manual launches; historical scene metadata does not add names to Stop's scope.

### Fileless desktop

The default Xplanet 2 Homebrew installation is supported on Apple silicon
with macOS Sequoia (15) or later. The standalone presenter's macOS 13
build target is not a guarantee for the packaged renderer or desktop.
The legacy 1.6.2 formula declares a macOS 13 minimum; current Homebrew
support and dependency availability are separate requirements. On older
systems, keep the known-compatible launcher and renderer together.
If an update moved the launcher past its renderer, stop the job and restore
the backed-up launcher, renderer, and LaunchAgents while keeping your local
configuration and assets. If no launcher backup exists, use a separate checkout
of [the last pre-fileless launcher](https://github.com/blogabe/Xplanet/tree/571826a2af50649045f7d17d61d2965d1cfbde22)
only with its compatible renderer already installed, and copy your config
into it before starting.

`scripts/xplanet.sh start` displays the configured scene on the main display
without writing wallpaper images or changing your macOS wallpaper. Stopping
Xplanet reveals the wallpaper you already set. Use `preview` or `render`
when you want a file to keep. For an authored scene, the direct renderer
command is `xplanet2 --scene FILE.toml --output NEW.png` (add
`--project-root` for project-relative assets).

Setup and the desktop launcher require a renderer whose `-version` reports
`Frame pipe: 1` and that installs `xplanet-desktop` beside the renderer. If the
pair is missing, install or update the compatible package and try again. Xplanet
does not fall back to a system wallpaper setter, and a failed preflight does not
stop a running desktop. Between five-minute refreshes there may be no
`xplanet2` render worker process. Look for the desktop job and check
`logs/xplanet-error.log` if nothing is visible. `health` checks data sources.

Stock Earth uses JPEG day and night maps, and the supplied cloud products also
use JPEG. Keep JPEG support for those assets. If you build without JPEG, use
compatible textures in the active scene. With a reduced-codec renderer, start,
restart, and setup's automation step check resolved map files for unsupported
formats before changing the desktop or job registrations.

For Xplanet 2, set `transport = "warm-png"` in the `[desktop]` table of
`config/launcher.toml` and restart to opt into the persistent worker.
The default is one-shot PNG; `warm-rgbx` tries uncompressed RGBX on the
preferred canvas. Other canvases can use one-shot PNG. With a custom scene
selected (not `scene = "stock"`), set `[desktop].watch`
for selected project-relative assets if you want an early refresh on
changes. See [Xplanet 2 configuration](launcher-config-migration.md) for
transport examples. Without a watch list, the fixed interval still applies.
See the [launcher template](../config/launcher.example.toml) for the watch list. Scoped legacy settings
for the 1.6.2 renderer do not configure Xplanet 2.

If a previous config contains `XPLANET_WALLPAPER_BACKEND`, remove that former
setting from `xp.def`. It no longer selects a backend. After updating, run
`scripts/xplanet.sh restart` to replace an existing desktop job. To use an old system
wallpaper setter deliberately, invoke the renderer directly (for example,
`xplanet -wallpaper_backend appkit -num_times 1` or the legacy `finder`
equivalent on a renderer that supports it). These commands can create macOS
wallpaper cache entries. The managed desktop no longer uses those setters.

### Prepared map cache

On macOS, the desktop keeps an exact copy of a large grayscale relief map at
the size it draws, so later refreshes skip decoding the original. This needs
renderer 2.2.5 or later and an ordinary one-shot TOML scene; reviewed,
reactive, and warm sessions do not use it. The renderer still reads and checks
the original map each time, so pixels do not change and an edited map is
picked up on the next refresh.

The cache is in `~/Library/Caches/xplanet/prepared-maps`. It is usually about
15 MB with the bundled maps. It holds four maps, at most about 85.4 MiB, and
temporary files can briefly use the same again. It is used only if that folder
is private to you, nobody else can write to `~/Library/Caches/xplanet` or
`~/Library/Caches`, neither is a link, and none of the three has an access
control list (ACL) entry that allows access. Otherwise the desktop runs without
it, and there is nothing to delete.

To turn the cache off, replace the folder with an empty file. This stays in
effect after a restart or login:

```sh
./scripts/xplanet.sh stop
(cd ~/Library/Caches &&
  [ "$(pwd -P)" = "$(cd ~ && pwd -P)/Library/Caches" ] &&
  mkdir -p xplanet && cd xplanet &&
  [ "$(pwd -P)" = "$(cd ~ && pwd -P)/Library/Caches/xplanet" ] &&
  rm -rf prepared-maps && touch prepared-maps) || echo "Not changed: check that folder"
./scripts/xplanet.sh start
```

To turn it back on, or to clear it, stop the desktop first so that no renderer
is using it. Both sets of commands change nothing if a parent folder is a link:

```sh
./scripts/xplanet.sh stop
(cd ~/Library/Caches/xplanet &&
  [ "$(pwd -P)" = "$(cd ~ && pwd -P)/Library/Caches/xplanet" ] &&
  rm -rf prepared-maps) || echo "Not changed: check that folder"
./scripts/xplanet.sh start
```

## Renderer troubleshooting

For suspected build/support problems, use `scripts/xplanet.sh diagnostics` explicitly;
`diagnostics --show` reads the last evidence without running Xplanet. Before setup,
`diagnostics --renderer /absolute/path/to/xplanet` inspects a deliberate local choice.
See [renderer support evidence and limits](configurator/diagnostics.md#renderer-support-outside-the-editor).
Management's binary line is historical evidence, not a current/running build check.
Setup and normal start do not automatically run this diagnostic. Saved TotalMarker
health describes data sources, not compiled renderer capabilities.

## Help and troubleshooting in management

**9) Troubleshooting...** opens a small submenu. Opening it or highlighting an
option does not read a log, resolve a renderer, or run a probe.

- **View renderer log** runs the existing read-only `log-view` command against
  `logs/xplanet-error.log`. Repeated exact resize notices are counted, not removed
  from the original log. An absent log gets a clear message without creating it.
- **View saved renderer support** runs `diagnostics --show` to read
  historical evidence without resolving desktop policy or executing Xplanet.
- **Check renderer support now** asks before running `diagnostics --save --verbose`.
  It records private evidence without starting the desktop, refreshing providers,
  or changing services. An inconclusive probe reports unknown support, not missing
  features. Cancelling the confirmation returns immediately to the submenu.
- **Wallpaper storage** reports macOS gallery and cache sizes without deleting files.
- **Back to management** returns to the main screen; `b` is a shortcut. `q` exits
  management from either screen.

All completed reports, including the filtered renderer log, warnings, errors and
missing-log messages, stay visible until **Press any key to continue** is acknowledged.
Only then is the submenu redrawn. Already queued submission newlines do not dismiss
reports. Ctrl-D exits; Ctrl-C interrupts with terminal restoration. There is no
pause added to direct CLI commands. The submenu uses arrow/highlight-and-Enter
navigation in capable terminals and numbered line input in compact/plain terminals.
Use **Validate** and **Preview** in Configurator for scene-specific checks;
renderer support alone does not establish that a scene's files are available.

**10) Help** (h shortcut) displays the same intent-grouped usage as `xplanet.sh --help`: scene
exploration, installation/maintenance, desktop control, data refresh, diagnostics,
and housekeeping/development. Detailed switches and the
Configurator guide remain in the linked subcommand help. Help also
uses the existing any-key continuation; Ctrl-D exits and Ctrl-C interrupts
with terminal restoration. Arrows reach both entries; 1–9 and h highlight (h selects Help), Enter
activates. q remains the immediate exit shortcut. Limited terminals accept a numbered
line (10 for Help), or h followed by Enter. Merely opening/highlighting entries performs no probe.

## Concurrent desktop commands

Start, Stop, and Restart serialize through a native zsh advisory file lock in the
current user's macOS local runtime directory. The lock is shared across checkouts;
Restart holds it across the entire handoff or stop-then-start sequence, so
another cooperating command cannot remove a job during registration or replacement. Lock acquisition waits
up to ten seconds, then reports busy without changing the job. The kernel releases
the lock when its owning shell exits; the private empty lock file stays in place.
Do not remove held lock files. No PID database, stale-lock deletion, new daemon,
Python lifecycle dependency, or automatic renderer respawn is introduced.

This coordinates this version's commands, not arbitrary manual launchctl commands
or older scripts. Concurrent requests execute serially rather than guaranteeing
wall-clock invocation order. A later explicit Start can follow Stop. The original missing-job incident was subsequently reported working, but its
cause was not reproduced. This overlap correction does not prove that incident
resolved; recurring failures still need their exact log and job state.

**Xplanet build** summarizes the last recorded renderer diagnostic. Troubleshooting (9)
can show saved support or capture reported compile-time features and raw `-version`
output; it cannot recover the original compiler command. Menu entry does not probe the renderer.
**Custom setup** checks for `launcher.toml` or `xplanet.toml`, `earth`, and
`totalmarker.toml` in v2 (1.6.2: `xp.def`, `xp.conf`, `earth`, and
`totalmarker.toml`). “Existing” means all required files are present, not validated. “Configurator: option 2” points
to the editor menu entry, not a scene count. The custom configuration is the default
next-start choice when `config/desktop.scene` is absent.

Restart checks registration in the same GUI domain used for start and stop.
When using the stop-then-start path, restart waits up to five seconds for the
old service to disappear before starting another. For a v2 handoff, it waits
for the replacement's own generation to report displayed frames before
retiring the old job. These are condition-based waits, not fixed startup delays.

## Map layout upgrades

After updating a checkout, inspect `scripts/xplanet.sh setup --dry-run`, then
run `scripts/xplanet.sh setup` to review the link relocation. Git pull and the
update command do not run setup automatically.

Bundled maps now live in top-level `maps/`. Solar-system folders use
`SS-BB-name`, for example `03-01-moon` and `06-09-phoebe`. Setup's dry run lists recognized
old `images` links that it can relocate. It changes them only after preparation
is confirmed, preserving their selected month. The normal monthly-map command
can also replace its own exact old seasonal link with the current month in
`maps/`; it refuses unknown old custom targets. Custom regular files and custom
links are never silently replaced. An unsupported old custom link may need a
manual path edit; setup refuses it before preparing files.

Native legacy scenes may contain direct `assets/maps/` references. An
already selected legacy revision must be reviewed again after updating its
scene inputs; neither its selector nor the old revision is silently rewritten.

## Saved-health freshness

Health keeps provider access, successful refresh, output integrity, and source age
separate. No network request is made by saved health.

- Clouds use source-image creation time and the cloud warning policy.
- Earthquakes use [USGS feed generation time](https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php), not the newest event or last fetch.
  The application tolerance is `max(2 × configured refresh interval, 5 minutes)`,
  with at most 60 seconds of future clock skew. This is an application policy,
  not a USGS guarantee. Missing/invalid generation stays unassessed; stale empty
  feeds remain stale. Saved output must match the current quake settings.
- Storms use the saved bulletin-validity endpoint; volcanoes use weekly coverage.
- NORAD reuses the normal cached-TLE checksum, ID, and epoch validator with the
  configured maximum age, verified outputs, source settings, and icon checks.
  Missing or inconclusive evidence stays unassessed; expired epochs are stale.
- Eclipse predictions show event phase (upcoming, active, ended, or unknown) and
  whether the producer's overlay is enabled or hidden. Their age is not treated
  as generic observational freshness, and this does not verify desktop display.
- Disabled sources remain disabled.

A recorded refresh failure remains a failure even while retained source data is
recent. Cached success timestamps alone do not prove recent provider access.
Frozen quake captures remain unassessed because their manifest does not retain
the producer's refresh-interval policy; their source generation time is still shown.

## Wallpaper cache cleanup

Old system wallpaper setters using Finder or AppKit can leave macOS wallpaper
cache entries. The managed display no longer uses either setter. This is separate from
Xplanet’s temporary render files. There is no cleanup at login, and plain `restart` does not
clean anything.

From Terminal, use `./scripts/xplanet.sh health --wallpaper` to see the number
of custom gallery entries and the overall PNG and BMP cache counts and allocated
sizes. It is also available under Troubleshooting → Wallpaper storage in the
Terminal management menu. The report is read-only, includes non-Xplanet entries, and is not part
of ordinary health checks. It marks any unreadable store as unavailable.

To preview only the old cache files eligible for surgical cleanup:

```sh
./scripts/xplanet.sh cleanup --dry-run
```

To clean and resume in one command, use `./scripts/xplanet.sh restart --cleanup`.
Review the preview and type `CLEANUP` before anything changes. A running Xplanet 2
desktop is replaced first; the launcher then rechecks the plan and cleans the old
cache files. With a stopped desktop or the legacy 1.6.2 route, cleanup runs before
start. If no files qualify, it performs an ordinary restart. Cancelling leaves the
desktop alone. If cleanup fails, the replacement stays running, or the launcher
still attempts to start a stopped desktop, and reports the failure. Alternatively,
run `cleanup` from Terminal after `stop`, then run `start` yourself.

The command only removes user-owned cache files at least 24 hours old. It matches
BMPs to a known Xplanet temporary wallpaper path (including the current checkout’s
Configurator scene scratch directory), and cached PNGs to the explicit copy URL
macOS records for that original. If an existing Configurator scratch path
cannot be verified as safe (for example, because the checkout is group-writable),
the preview reports that it was skipped and still checks other eligible files.
Files newly eligible after preview are not
removed until a later confirmation. It protects
wallpaper paths still referenced by the display and Space settings, and skips
unknown or recently changed files. If it cannot verify the wallpaper metadata,
it stops rather than guessing. It never clears Wallpaper → Your Photos or
deletes wallpaper originals or anything from Photos. It can leave stale tiles
in Wallpaper settings and may reclaim only part of the space used by refreshes.
This is manual maintenance, not a cap on how much macOS can retain.

The command uses the same Python selection as TotalMarker. Run it from a logged-in
Terminal session, not a LaunchAgent or with `sudo`. macOS can deny access to the
wallpaper stores; in that case the command stops without changing permissions.

### Full reset (manual recovery only)

If you need to clear the custom wallpaper gallery too, use the Remove control
on the affected tiles in System Settings → Wallpaper when practical. A full
reset also removes entries for other custom wallpapers in the same macOS
account. It is not a fallback that Xplanet runs for you. For a full reset,
stop Xplanet, close Wallpaper settings, and back up any custom wallpaper
preferences or cache contents you want to keep. In Finder, review the contents
of these two cache locations before moving files to the Trash:

- `~/Library/Containers/com.apple.wallpaper.agent/Data/Library/Caches/com.apple.wallpaper.caches/extension-com.apple.wallpaper.extension.image`
- `~/Library/Containers/com.apple.wallpaper.extension.image/Data/Library/Caches`

Do not remove the directories themselves. This can affect the current wallpaper
or its preview, so start Xplanet again or select a wallpaper afterwards.
The gallery can still contain stale tiles because it is separate from the
files. On macOS versions using the observed `ChoiceRequests.ImageFiles`
preference, the following Terminal commands reset **all** custom gallery entries
for the current account, not the Photos library. This is unsupported macOS
maintenance; don't run it if you want to preserve that gallery. If access is
denied, stop rather than using `sudo` or changing permissions.

```sh
P="$HOME/Library/Containers/com.apple.wallpaper.extension.image/Data/Library/Preferences/com.apple.wallpaper.extension.image.plist"
killall WallpaperImageExtension
defaults delete "$P" ChoiceRequests.ImageFiles
killall WallpaperAgent
```

## Restart preflight and renderer updates

Restart validates the next command and any immutable selected-scene resources
before stopping the display, including custom monthly-map directories, source and
link prerequisites without changing them, then checks again at start. A new
filesystem change after preflight can still cause start to fail. Invalid selections fail
without falling back to custom settings. If a formula update changes the bound renderer bytes or path, update keeps
the selected scene and old renderer where possible, as explained under
[Homebrew updates with a selected scene](#homebrew-updates-with-a-selected-scene).
Reopen the saved scene with the new renderer and review/apply it before restarting. Existing
running processes are not stopped merely because that preflight fails; future
starts still require a valid reviewed revision.

Start verifies that an already registered desktop job belongs to this checkout
before requesting it. A different or unreadable job identity requires an explicit
restart/review. Stop removes the managed job, including its selected renderer,
and finds normal current-user Xplanet processes plus explicitly configured names
from the trusted personal `xp.def`. Historical scene argument files never grant
permission to signal unrelated process names. An unmanaged renderer with another
arbitrary executable name needs explicit identification rather than automatic
historical-name discovery.

Install continues to setup without changing the macOS wallpaper or running a
Finder approval frame.

## Checkout size

The bundled map tree is approximately 610 MiB. The reviewed full checkout was
about 1.3 GB on disk including Git objects, with about 0.7 GB of packed history;
these are size observations, not fixed download promises. Network transfer varies
with compression/history, and the private UI runtime, caches, and saved scenes add
space. Allow several gigabytes for working headroom. A manual `git clone --depth 1`
reduces downloaded history while retaining the complete current map tree and a
normal remote upstream. Bootstrap keeps its existing clone behavior. Shallow
history is less useful for development and historical comparisons.

## Troubleshooting

- Configurator unavailable: run `scripts/xplanet.sh config --prepare` to prepare
  a missing environment directly. For an existing environment that is no longer
  ready, follow the [Configurator guide](configurator/user-guide.md)
  to replace only the UI environment. Keep saved scenes and any historical drafts. Updates never install UI dependencies.
- Missing or changed selected revision: use `config --show-toml-selection`, reopen the saved scene explicitly
  and review/select it again. There is no silent fallback.
- Accepted start without a visible desktop: check `logs/xplanet-error.log`.
  Start is asynchronous; it does not verify that a frame was displayed.
- Restart reports that `local.xplanet.desktop` was not found: let any in-flight
  lifecycle request finish, then retry `restart` once. If it recurs, retain
  the exact error and desktop log instead of
  repeatedly stopping and starting.
- Source problems: run saved `health` first, then explicitly choose `health --live`
  if provider access should be checked. Retained output is not proof of freshness.

### Finder Automation permission

The fileless desktop does not use Finder Automation. The steps below are for
older installations or users who explicitly invoke the standalone Finder
wallpaper setter. If macOS asks, choose **Allow**. If already authorized, no action is needed.
A `Finder error -1743` (or `macOS error -1743` on older builds) warning in `logs/xplanet-error.log` means the Apple event
was not permitted; a rendered image alone does not prove a desktop update.
On newer builds, the log may also say “Finder Automation access was denied”
and link to these recovery steps.

First open **System Settings > Privacy & Security > Automation** and enable
**Finder** for the sender associated with your Xplanet run. Restart through your
usual launcher and verify an actual desktop update. Terminal-launched and
launchd runs may require separate approvals; check each launch method you use.

If the switch remains stuck, even after reboot, resetting Automation decisions
can allow a fresh approval. **Last resort only:** the following resets the
current user’s Apple Events permissions for **all apps**, not just Xplanet.
Both allows and denials are cleared; other apps and unattended workflows may
need reauthorization before they work again. Pause affected automation first.
Run this yourself in the affected user’s Terminal, **without sudo**, only if you
accept that impact:

```sh
/usr/bin/tccutil reset AppleEvents
```

This does not grant access automatically and is not a guaranteed fix. Restart
Xplanet through its intended launcher in the logged-in desktop session, approve
the expected Finder request, and verify the desktop updates. Review other apps’
permission prompts before resuming their workflows. Do not automate this reset
or substitute the broader `tccutil reset All` command. If denial persists, retain
the exact error, macOS version, and launch method rather than repeating resets.

An optional `tccutil` bundle ID identifies the **sending app**, not Finder; do
not guess one for a standalone binary or use `com.apple.finder` to target its
callers. See [Apple’s Automation settings guide](https://support.apple.com/guide/mac-help/mchl07817563/mac)
and `man tccutil` for the settings and reset scope.

## Disable desktop automation

On macOS, run `scripts/xplanet.sh stop` to unload a verified desktop job and
stop this user's normal/configured Xplanet processes as described above. If
ownership could not be verified, use the read-only command given in the
error, such as:

```sh
launchctl print "gui/$(id -u)/local.xplanet.desktop"
```

Check the loaded pathname, working directory, and program arguments against
your own checkout. Check the alternate label too if named in the error. A
matching label by itself is not proof. Use `plutil -p` on the exact plist
path reported by launchd to inspect the on-disk job. If it cannot be
verified, leave it alone and fix or recover the owning checkout first. If
the generated plist alone went missing, the owning checkout can try the
verified repair described under [Desktop commands](#desktop-commands).

For manual macOS removal, also inspect the individual login and data-refresh
agents you installed; `stop` does not unload those. Use
`launchctl bootout "gui/$(id -u)/VERIFIED_LABEL"` only after matching that exact
job to your own plist and checkout. Confirm the job is no longer loaded
before moving only its verified plist out of `~/Library/LaunchAgents`.
Do not bulk-remove files by label prefix or use sudo to bypass a refusal.

For Linux Wayland, use Ctrl-C in the foreground session; it installs no
login service. If interrupted, run
`./scripts/xplanet.sh desktop-wayland restore --cache PATH` from the
matching desktop with the exact cache used for that run. Never force
restoration or delete a still-referenced frame. See the
[Wayland recovery guide](../presenters/linux/README.md).

On either platform, back up personal TOMLs, saved scenes, custom maps, and
other assets before removing or moving a checkout. The renderer and any
package manager installation are separate. There is no automatic uninstall
or permission reset.

The managed macOS process logs one launcher commit, reported renderer
version, and renderer commit at the start of each session in
`logs/xplanet.log`. The Wayland presenter prints the same startup line in its foreground
terminal. An unpacked portable release can report the recorded commit when
the included checksum manifest matches the corresponding files; otherwise
an unverified commit is reported as `unknown`. The values are not added to
wallpaper labels or per-frame messages.


## Xplanet build choices

Xplanet 2 installs a fixed recipe including CSPICE. The following feature menu
and formula flags apply only to a separate 1.6.2 checkout.

Before a fresh legacy build, install shows the available features using the same shell
menu style as management. Defaults come from the tap: JPEG, PNG, GIF, and TIFF
are enabled; CSPICE, Pango, and PNM are optional. PNG remains checked because
macOS wallpaper handoff requires it. FreeType and required build tools are included. This is independent of TotalMarker and the configurator.
Use Up/Down to move, Space to toggle, and Enter on **Continue with these choices**.
On compact terminals, type a feature number to toggle it or press Enter to
continue. **Details** shows the corresponding Homebrew flags. Cancel, Ctrl-C and
Ctrl-D stop before building; prior tap or repository updates may already remain.
The feature choices live in the installed Homebrew receipt, not another project
configuration file.

For unattended installation, choose defaults explicitly:

```sh
./scripts/xplanet.sh install --defaults
```

Or supply exact options from `brew options blogabe/xplanet/xplanet`, for example:

```sh
./scripts/xplanet.sh install --with-cspice --without-giflib
```

These are choices for that invocation, not public defaults. Bootstrap accepts
an explicit package selector, defaults, or exact build flags, but not
`--keep-options`. Noninteractive
legacy install without an explicit choice stops before building. On Xplanet 2,
`--defaults` selects the fixed recipe and prepares missing files without prompts
or launching any jobs. Run `setup` separately to review automation. Legacy
build flags are for a separate 1.6.2 checkout and retain guided confirmation
before changing its renderer definition.


An installation with an older launcher still runs that launcher's updater the
first time. It cannot use these checks before its own Git advance. If you are
crossing from the legacy renderer, especially with an old PNG opt-out or a
selected scene, do not use the old launcher's `update` for the transition.
Keep the working launcher and renderer together while you verify the new
installation in a separate checkout and isolated macOS guest. Review build
choices first, retaining supported flags but omitting the retired PNG opt-out.
Use the verified newer launcher and package together. Do not replace a live
Homebrew package or its selected scene just to try the migration.

During `update`, the installed Homebrew receipt supplies the current choices.
The updater fetches Git and refreshes tap metadata, then checks the receipt,
recipe, and declared macOS requirement before advancing the launcher checkout.
When a rebuild is needed, the interactive review offers Continue or Cancel.
An unchanged recipe normally needs no rebuild or restart.

Supported recorded options are preserved, including the old JPEG alias and
all-optional-features shorthand. When the tap makes PNG mandatory, `update`
reports that a recorded `--without-libpng` choice will be retired, keeps the
other choices, and checks that the rebuilt renderer reports PNG support. Older
renderers without the fileless interface defer map format checks to the
rebuilt renderer before the desktop restarts or starts. Other unknown flags require manual review; the launcher never edits receipts.

If a Configurator scene is applied, `update` keeps it. See
[Homebrew updates with a selected scene](#homebrew-updates-with-a-selected-scene).
For a leftover 1.x selector, see
[migration and rollback](launcher-config-migration.md).

A direct Homebrew upgrade or reinstall can remove the executable that the
running fileless helper uses. For a custom configuration, run
`./scripts/xplanet.sh restart` after a successful direct Homebrew change.
For a selected Configurator scene, use `./scripts/xplanet.sh update` instead: a
direct change can remove the renderer the scene was reviewed with. An unchanged
tap recipe in a subsequent launcher `update` does not itself restart the helper.

If Homebrew fails to reinstall after the launcher advances, or the launcher
receives Ctrl-C, SIGHUP, or SIGTERM during the rebuild, the updater waits for
the foreground command to exit. It restores the previous launcher only when
the old renderer package is verifiably unchanged and Git can switch back
without overwriting local files. It never rolls back the Homebrew package
itself or restarts the display after an interruption. If it verifies a newly
rebuilt renderer, use `xplanet.sh restart` when you want to reload the desktop.

Recovery runs Git outside the terminal's process group so another Ctrl-C or
terminal close cannot interrupt the checkout. A rebuild that would also
advance the launcher checks for a usable Python 3 before it changes either
installation. If Git cannot confirm rollback, the updater keeps its recovery
record. Inspect `git status` and preserve local changes before retrying; the
updater does not force a reset.

The updater records the rollback point before advancing. If it cannot write
that record, it stops before rebuilding. A retry finishes the interrupted
launcher target before advancing to any newer upstream launcher commit.
The next `update` also shows the last caught interruption result, even if the
terminal was closed. If the checkout changed locally or the package cannot be
verified, inspect both installations before restarting.

Noninteractive `update`, or `update --keep-options`, keeps supported installed
choices without a menu. Changing an existing feature profile remains a
direct Homebrew operation. Missing receipts, unknown flags, or a renderer
from another tap require manual review. `setup` can continue to use an
existing renderer without migrating its installation. Binary feature
reports do not establish Homebrew provenance or original build flags.

## Aurora

Aurora is a new Xplanet layer, separate from the Perl TotalMarker migration.
It uses NOAA SWPC's [OVATION forecast](https://www.spaceweather.gov/products/aurora-30-minute-forecast)
to draw a subtle green glow with no markers. It is model output, not a local
visibility forecast.

New guided setups enable it when the bundled night map is available and you
choose to register automation. Setup initializes a fallback link offline; the
first scheduled run attempts the forecast. Existing `xp.conf` and TotalMarker
settings are never migrated automatically. To enable it manually, add this to
`config/totalmarker.toml`:

```toml
[aurora]
enabled = true
base_night_map = "maps/lights/earth_lights_4800.tiff"
```

The base can instead be your existing link, for example `images/lights.tiff`.
That link and its original map stay under your control. Keep these paths
inside this checkout. Then:

1. Run `./scripts/xplanet.sh aurora --prepare` to create the fallback link
   without fetching, or `./scripts/xplanet.sh aurora` to try the forecast now.
2. Set `night = ".state/totalmarker/aurora/night-current"` in the custom Earth
   scene's `[maps]` table (1.6.2 only: `night_map=.state/totalmarker/aurora/night-current`
   in `config/xp.conf`). Restart the existing service once if it is running.
3. Rerun guided setup to install automation, or use the
   [aurora plist example](../scripts/launchd/local.xplanet.aurora.plist.example).
   It checks every five minutes; cloud scheduling and maps are unaffected.

The job validates the complete forecast, produces the overlay, and builds
a separate composite from the original base (never from a prior composite).
It switches the renderer's link atomically. Xplanet opens the stable link
on redraw, with its usual day/night fade. The job checks for changes to your
base link before it reuses a composite. If the forecast expires, the next
job invocation selects the original map even if NOAA is unavailable. If the
job is stopped entirely, it cannot clear the last composite automatically.

When desktop update labels are enabled, the Aurora row appears below Clouds.
It shows the saved forecast's expiry: green while current (even if it predicts
no glow), yellow when expired, and red when no valid forecast is saved. Aurora
has no separate warning timer. `--overlay-only` does not touch desktop labels.

To turn it off, set `enabled = false` in `[aurora]` and run
`./scripts/xplanet.sh aurora --prepare` to restore the original map without
fetching or restarting. A still-registered job does no network work when
disabled. To stop the scheduled wake-ups too, unload the aurora LaunchAgent
after restoring the original map. Check the shared TotalMarker event log
for `aurora` refresh results and forecast timestamps.

### Homebrew install and upgrade

The launcher that writes accent labels needs xplanet2 2.2.4 or later.
Install checks both the scene setting and a marker row before setup.
If start, restart, or preview reports an older renderer, run
`./scripts/xplanet.sh diagnostics` to identify the selected executable. For the canonical
Homebrew formula, run `brew update && brew upgrade blogabe/xplanet/xplanet2`,
then confirm the selected version before retrying. On Intel or Linux,
use the matching complete archive. Existing wallpaper jobs are not
stopped when the version check fails.

From a fresh checkout on Apple silicon with macOS Sequoia (15) or later,
install the standard Xplanet 2 package:

```zsh
./scripts/xplanet.sh install --defaults
```

The current `xplanet2` formula includes CSPICE and prepares the bundled Earth
scene. Supply your own SPICE kernels for scenes that use them. Run
`./scripts/xplanet.sh start` explicitly when ready. This leaves the 1.6.2
`xplanet` command and presenter alone.

After setup, `./scripts/xplanet.sh update --keep-options` keeps your
build choices. The historical `--homebrew-v2-cspice` option is for the
2.2.0 tap only; switch the old installation once as described below.

Existing 1.6.2 configurations are not migrated by install or update.
Use the [one-time migration](launcher-config-migration.md) to review a
TOML replacement. The v2 checkout no longer ships setup templates for
`xp.conf` or `xp.def`. Keep the 1.6.2 keg and a separate legacy checkout
with its own configuration for rollback.

### Switch Homebrew variants

The `xplanet2-cspice` formula is retired.
Switch to the current `xplanet2` formula. Keep the installed
2.2.0 keg for rollback; the launcher does not unlink it or replace its
saved binding automatically.

To switch variants, first back up the checkout's personal configuration.
Check the backup destination before making any changes:

```zsh
test ! -e .state/xplanet/renderer.path.before-switch &&
  test ! -L .state/xplanet/renderer.path.before-switch
```

If either check fails, preserve that backup and stop here. If a reviewed
scene is selected, note it and return to custom using its exact current
selection ID. The new renderer needs a fresh review.

From the checkout:

```zsh
./scripts/xplanet.sh stop &&
  brew unlink xplanet2-cspice
```

Skip the unlink if the old formula is already unlinked. If the destination
formula is already installed, update and link it before launcher setup.
Launcher install deliberately keeps an existing keg; it does not upgrade
or link it for you:

```zsh
brew update &&
  HOMEBREW_NO_INSTALL_CLEANUP=1 brew upgrade blogabe/xplanet/xplanet2 &&
  brew link blogabe/xplanet/xplanet2
```

Skip those three commands if the destination formula is not yet installed.
Stop if any command fails. Preserve the old binding, then let the launcher
install or bind the selected formula:

```zsh
mv -n .state/xplanet/renderer.path .state/xplanet/renderer.path.before-switch &&
  test ! -e .state/xplanet/renderer.path &&
  test ! -L .state/xplanet/renderer.path &&
  HOMEBREW_NO_INSTALL_CLEANUP=1 ./scripts/xplanet.sh install --homebrew-v2 --defaults
```

If there is no saved binding, run just the install command.
If you set a custom `[renderer].path` in `launcher.toml`, check that it
names the intended renderer; setup does not silently change your policy.

Verify the exact selected executable, rather than whichever binary happens
to be on PATH:

```zsh
target_prefix=$(brew --prefix --installed blogabe/xplanet/xplanet2) &&
  "$target_prefix/bin/xplanet2" -version &&
  [[ "$(command -v xplanet2)" -ef "$target_prefix/bin/xplanet2" ]]
```

Confirm the version matches the current tap formula and that the output
contains a `CSPICE_N...` line. Verify the scene and re-review any fixed
selection before starting. On failure, keep the desktop stopped, unlink the new formula if
linked, relink the previous one, and restore the saved binding. Keep the old
keg until the new setup is confirmed. Leave the separate 1.6.2 `xplanet`
formula alone.

Rollback uses the retained installed keg, not a fresh install of the
retired formula. Do not run Homebrew cleanup until the switch is verified.

### Homebrew updates with a selected scene

An applied Configurator scene is tied to the exact renderer it was reviewed
with. When the tap has a newer xplanet2 version, `./scripts/xplanet.sh update`
installs it beside the old one. The scene, its receipt, and the old renderer
stay as they were, and the running desktop is not restarted. To move to the
new renderer:

1. Run `./scripts/xplanet.sh config`, open the scene, and choose
   **Review desktop Apply**.
2. Run `./scripts/xplanet.sh restart`. The old desktop stays until the
   replacement has drawn its first frame.

Until step 1, a desktop that was stopped, or a new login, will not start: the
launcher refuses the old review instead of showing another scene. To go back
to the old renderer, add the path that `update` printed to
`config/launcher.toml`, then restart:

```toml
[renderer]
path = "/opt/homebrew/Cellar/xplanet2/2.2.4/bin/xplanet2"
```

Before a new Apply, the original review still works with that renderer. After
one, review and apply the scene again. Remove the setting before the next
`update`.

`update` stops without changing anything if the old renderer could not be
kept, such as when the formula changed but its version did not. In that case,
return to the custom scene, update, and then review and apply the scene again.

If the build fails or you cancel it before Homebrew switches versions,
`update` restores the previous launcher, and the renderer and scene are as
they were. A failure after Homebrew has linked the new version is different:
`update` does not undo that, and the launcher stays at the new commit. The
scene, its receipt, the old renderer, and the running desktop are still
unchanged, and the message says where the old renderer is. Then either:

- run `update` again. If Homebrew recorded the new version as installed, this
  finishes the launcher update; review and apply the scene as above.
- set `[renderer]` to the old renderer as shown above to keep using it.

Before upgrading, `update` adds the selected scene's path to a `.keepme` file
in the old version's folder, so that `brew cleanup` leaves that version alone
while any scene is selected in this checkout. It keeps lines that are already
there, and stops before changing anything if the file is a link, is not plain
text, or cannot be written. A failed update leaves the line in place. When you
no longer need that version, remove this checkout's line, or the file if
there are no others, and run `brew cleanup xplanet2`.

Launchers from 2.2.4 and earlier refuse this update and ask you to clear the
selection. You don't need to. Update only the launcher first, from its checkout:

```sh
git pull --ff-only && ./scripts/xplanet.sh update
```

### Roll back a 2.x Homebrew update

Before changing the renderer, keep the prior launcher commit, personal
TOMLs, renderer binding, and the versioned path of the installed keg.
Use `HOMEBREW_NO_INSTALL_CLEANUP=1` for the upgrade. Do not rely on the
moving Homebrew `opt` symlink as a backup of a specific version.

If you need to roll back, stop the new desktop and use a separate checkout
of the saved launcher commit with copies of the prior settings. In that
checkout's `config/launcher.toml`, set `[renderer].path` to the absolute
versioned path of the old keg's executable, not the `opt` symlink. The
renderer and presenter must come from the same retained keg. Leave a
stale review receipt out of that checkout and review the intended scene
again. Preview there before starting the desktop.

For a switch from the retired `xplanet2-cspice` keg, you can instead unlink
the new `xplanet2` and relink the retained old keg with
`brew link xplanet2-cspice`, then restore the saved binding and use the
prior launcher. Do not force-overwrite links or treat this as a fresh
install of the old formula. If the prior keg or its dependencies are
gone, stop and recover from a saved package; don't assume this rollback
will work.

### Select a reviewed TOML desktop scene (Xplanet 2)

Use the configured v2 renderer to review the saved TOML scene, then explicitly
select the resulting local receipt. Paths are relative to the checkout root
in this example:

```sh
./scripts/xplanet.sh config --review-toml-handoff scripts/configurator/samples/scenes/moon-mission-sites.scene.toml --receipt moon-review.json
./scripts/xplanet.sh config --show-toml-selection
./scripts/xplanet.sh config --select-toml-handoff moon-review.json --expect-selected custom
./scripts/xplanet.sh render
./scripts/xplanet.sh restart
```

Replace `custom` with the current selection ID when changing an existing
selection. Review and selection never start or stop the desktop. The selected
scene supersedes the custom or reactive desktop scene and uses its own declared
fixed clock. For a live desktop, use the custom scene instead and enable
`[desktop].live`. Other launcher policy is unchanged. The receipt binds the renderer and
TOML file in this checkout; map and data files the scene references remain live.
Add `--fixed-files` to the review to [bind those files too](configurator/declarative-scenes.md#select-a-toml-scene-for-the-desktop).

Replacing the renderer—even with identical bytes—or editing the selected file
requires a fresh review. The launcher refuses to start or restart with a stale
receipt instead of displaying another scene. Bare `config` still opens a
recovery draft, not the stale selection. Reopen and review the intended scene,
or export a new receipt and select it against the current ID. To return to the custom settings, use
`config --use-custom-toml --expect-selected CURRENT_ID`. A Homebrew version
update keeps the selection; re-review afterwards.
For interactive selection, use the [declarative scene editor](configurator/declarative-scenes.md#select-a-toml-scene-for-the-desktop).
