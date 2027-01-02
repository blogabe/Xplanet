# Technical notes

## Labels and timestamps

TotalMarker shares `markers/updatelabel` across products. A product run re-ages configured rows, including when it retains existing output; `./scripts/xplanet.sh label` does this without fetching. A matching row keeps its position, order, and other options while its text and color change. Unrelated rows are retained. Older product labels spelling “Infomation” are corrected in place on refresh.

The cloud label uses the JPEG's embedded EarthDesk creation time, displayed in local time. Download time, local file modification time, and HTTP `Last-Modified` do not establish when the image was created. Missing, conflicting, or future-dated creation metadata displays `UNKNOWN` in red. Quake, storm, and volcano labels use the last confirmed successful refresh time. A valid check with unchanged output can advance that time; `installed_at` changes only when output bytes are published, while `checked_at` records a local check, including one that skips HTTP. Provider source times, such as a quake feed's generation time or a storm advisory's issue time, are separate from the label time.

A label is green through its configured warning interval, yellow through twice that interval, and red afterward. Missing or future-dated times are red. The label can age while its marker or image stays in place.

## Fetches and provider limits

The configured check interval can skip a network request when matching, valid local output was fetched recently. For clouds, `Cached image retained` means no HTTP request occurred; `Server reported no change` means HTTP 304. An identical HTTP 200 also leaves the installed image unchanged. A newer server modification time can still accompany an older embedded cloud creation time. Storm caching is additionally bounded by advisory validity. The default and example cloud, quake,
and volcano intervals leave a small margin below their launchd periods so
minor start-time jitter does not skip a whole cycle. Existing personal intervals
are preserved; strict interval comparisons are unchanged.

Storm refreshes use three independent source lanes: NHC Atlantic/East/Central
Pacific, JTWC numbered cyclones from the RSS warning and KMZ products, and
JTWC invests from the fixed ABPW and ABIO significant-weather bulletins.
Known formation-alert links are recognized but their text and tracks are
not fetched. An unfamiliar warning link or a missing numbered-warning
track fails the cyclone lane. Advisory prose can no longer stop an
independently validated numbered cyclone.

The bulletin's WMO header supplies the invest position time; the declared
expiry anchors its date and bounds freshness. If the dated end cannot be
read, resolve the header against the current UTC date and use header plus
24 hours. Reject ambiguous, future, or expired clocks. A fresh download
does not renew old content. An early reissue can precede the declared
24-hour interval by up to one hour; no RSS corroboration is needed. An
invest has no invented history or forecast.

A structurally complete bulletin may have an unreadable numbered paragraph.
Skip and report that paragraph, rather than guessing a position or claiming
all-clear. Missing basin headings, sections, or numbering fail the invest
lane as a whole. Explicit stand-downs and promotions remove the invest;
a previous position never becomes a current fix. An explicit same-basin
invest can have a number below 90, as in the December 20 bulletin. The
specific 90–99S exception under ABPW still requires a current (or explicitly
stood-down previous) fix south of the equator at 135–180°E.

Valid lanes publish independently on first install and after parser or
style changes. Each failed lane may retain its previously validated rows
until the source cutoff plus at most six hours (also limited by twice the
configured warning interval); they are withdrawn on the next check after
that deadline. For invests this is at most 31 hours from the header; for
JTWC numbered cyclones, at most 18 hours from the RSS date. If warning and
bulletin inventories disagree, keep the verified numbered warnings and
flag the gap. A warning listed only in a bulletin is not invented.

Each lane stores a small validated list of storm IDs, separately from the
legacy agency records. A numbered warning wins an exact-ID conflict.
Filter overlapping fresh invests; if a retained invest block overlaps a
warning, withdraw that whole stale block and flag it. Unknown IDs are not
inferred from rendered text. An old combined JTWC block can remain flagged
while the warning lane fails, but no new invest block is added beside it.
If the advisory is unreadable during the first upgrade and the warning
lane passes, existing unverifiable invests are withdrawn. Conceptual
promotion to a different ID can briefly show both flagged rows, bounded
by the old source cutoff.

Incomplete coverage returns failure, sets a red label, and does not
advance the last complete successful refresh time, even when no invests
can be read. An explicitly empty, healthy result requires all three lanes
to validate with no gaps. The marker and arc pair, state, and labels
continue using the same recoverable journal. The invest facts and ID
lists are outside the legacy two-agency map; an older launcher can recover
the journal and reload state without a reset. A downgrade can temporarily
show an overly optimistic label because the old launcher does not know
about invest gaps. Run a normal storm refresh after downgrading.

USGS quake freshness uses the feed generation time, not an event's age or
the last successful check. Default tolerance is twice the check interval
(at least five minutes), with up to one minute of remote clock skew. An old
feed, a missing timestamp, or an unverified HTTP 304 cannot renew the saved
data. Labels flag an outdated feed even if the last check was recent. A
failed refresh retains verified ordinary and cluster layers for a short
outage, then clears their rows after their own generation age exceeds both
the feed tolerance and twice the quake label warning interval. A new valid
feed restores them normally.

NORAD and eclipses are disabled by default. NORAD supports up to 16 selected
IDs. It requests CelesTrak TLE through ID 99999 and OMM JSON for IDs
100000–339999 if the bound renderer reports Alpha-5 support. It converts the
OMM data to Alpha-5 TLE for the renderer, but keeps numeric IDs in selector
files and messages. Group-discovery failures name the group; the last verified
selection can remain in place while refresh waits. Unrepresentable IDs are
skipped with a warning when supported members remain; an all-unsupported
selection fails rather than replacing the last verified pair. Failed checks
withdraw digest-verified rows once their elements exceed `max_age_days`, even
after a renderer or configuration change. For the default NORAD output, add
`"satellites/totalmarker"` to `[layers].satellites` in your scene TOML.

Eclipse handles NASA central total, annular, and hybrid paths, not partial-only
events. Add its marker and arc outputs to `[layers].markers` and `[layers].arcs`
to display them.

The GVP CAP feed must identify one seven-day reporting period. Coverage ends at midnight UTC after its final
day. Reports more than 14 days past that cutoff, more than one hour in the
future, or with missing, malformed, or conflicting dates cannot advance the
successful-refresh time. The last verified layer is flagged red when stale and
cleared on a failed refresh when both the 14-day freshness window and a grace
period of twice the volcano label warning interval have elapsed. CAP uses
headline coverage dates, not the alert sent time. The same freshness rules
apply to cached output and HTTP 304 responses.

Each normal refresh creates one fetch client. Its total network budget starts with
the first request: four times the configured socket timeout, with a 60-second
minimum and 300-second maximum (120 seconds for the usual 30-second timeout).
All requests and redirects in that refresh share the same monotonic deadline;
intermediate parsing consumes that remaining time too. Network-only workers bound
DNS, certificate setup, connect, headers, body reads, and IPC. On timeout or
interruption they are killed/reaped before the product lock is released; a worker
also watches its deadline and parent identity. Credentials are sent through a
private pipe, not command arguments. A deadline failure follows normal last-good
and error-recording rules; it adds no retries or provider-access workaround.
This budget does not bound lock waiting, final parsing/publication, or extraordinary
OS process failures. Injected offline transports are synchronous; a fetch client
reused by a custom caller retains its original deadline rather than resetting it.

## Failure and recovery

A provider download or validation failure reports `failed` and does not advance
its last successful label time. Verified prior rows can stay through the
product-specific expiry; some layers can still publish valid rows from other
sources. Labels continue aging. A fresh install without verified output has no affected layer until
validated data is available; storms may publish independently verified rows
with a red label before a complete refresh succeeds. Product commands return nonzero on
failure. Offline label aging does not clear a
saved provider failure. A later validated cloud response, not an attempted request,
advances its fetch time; failed checks are retried rather than treated as cached success.

TotalMarker writes only to approved runtime areas inside its project root: `images/`, `markers/`, `arcs/`, `satellites/`, `logs/totalmarker/`, and `.state/totalmarker/`. An internal output symlink is allowed only when its destination remains in an approved area; outside-root and protected source/configuration paths are rejected. A shared local lock serializes jobs in one installation. Product journals can replay an interrupted output/state/label publication on the next run using the same configuration. The files are not one atomic filesystem transaction, so a viewer can briefly see a partial update before recovery. This lock does not coordinate separate computers syncing the same folder.
Storage/configuration errors can prevent label aging. In particular, an incompatible
or ambiguous pending journal blocks all normal mutations: it contains shared state
and labels, so bypassing it could roll back another product on later replay. Preserve
the journal and restore its original configuration before retrying; do not delete it
to suppress an error. Saved health reports pending recovery without replaying it.

A failed storm refresh keeps the latest rejection evidence in
`.state/totalmarker/storm-rejected.json`. It records already-received fixed public
source responses, never request headers, credentials, or arbitrary URLs. Bodies are
base64 with hashes, original sizes, and explicit truncation: at most 64 KiB per body,
256 KiB total bodies, 32 responses, and 384 KiB JSON. Capacity is reserved for the
JTWC ABPW/ABIO advisories. Only the latest failed snapshot is retained; successful
and cached checks leave it intact. The product log also records up to 16
partial invest gaps per event, each with at most 2,000 characters of public
paragraph text and an omitted-count field. Configured-path collisions or unsafe aliases
suppress capture; capture failure does not replace the primary source failure.
Live health captures, if any, remain inside its disposable probe root. This evidence
may be incomplete and does not establish provider conventions by itself.

## First-install bootstrap

`xplanet.sh bootstrap` downloads `xp-bootstrap.sh`, which requires Homebrew and
Git, reserves `~/.xplanet`, clones the repository, and invokes the checkout's
`xplanet.sh install`. Existing destinations, including empty directories and
symlinks, are refused. A failed clone leaves its destination for inspection.
Both downloads finish successfully before execution; installer stdin is retained.
The entry point defaults to `main`; developers can select a branch or tag with
`XPLANET_BOOTSTRAP_REF`. For example, from a feature checkout whose branch is
available on GitHub:

```sh
XPLANET_BOOTSTRAP_REF=feature/your-branch ./scripts/xplanet.sh bootstrap
```

The local entry point, downloaded helper, and clone must use the same ref. Offline
tests exercise the README one-liner, failed downloads, destination protection,
stdin, exit status, and real Git clone mechanics with a local repository. They do
not perform a live first install. A tag checkout is intentionally detached and cannot
use branch fast-forward update; select a branch for installations that use `update`.

`install` installs `xplanet2` and offers an interactive Python choice (Homebrew is
recommended; uv is an alternative), then continues into setup. Noninteractive
installation requires `--defaults` or `--keep-options` and retains Homebrew
provisioning; see [install and update](management.md#install-and-update).
`install --defaults` prepares missing files without refreshing feeds, registering
automation, or starting the desktop. See [Python runtime](python-runtime.md). Setup creates
missing personal files from examples and preserves existing files. The example
cloud URL ends in `.invalid` and must be replaced before enabling cloud refreshes.
Setup offers product refreshes and launchd automation separately. A failed first
provider fetch does not veto scheduled retries when the operator enables that
source. Re-running setup validates on-disk personal plists with plutil and leaves
already registered labels unchanged. Loaded settings are explicitly unverified;
label presence does not prove configuration equality. Setup does not replace
personal schedules. All selected jobs are preflighted before registration: one
invalid personal plist blocks the whole batch, including marker refresh jobs.
A running desktop alone does not confirm those jobs were registered. Setup reports
the offending file/field and resolved versus expected path. Correct that personal
plist (and any source template you maintain), preserving its schedule, then rerun setup.
Paths such as `./Users/...` are relative to `WorkingDirectory`, not `/Users/...`.
Setup deliberately does not guess repairs or replace personal plists.

To rerun setup, use `./scripts/xplanet.sh setup`. Set
`TOTALMARKER_PYTHON` to an absolute Python 3.11+ executable only to override the
launcher's interpreter selection. No global `PATH` change is required.

For renderer build/support troubleshooting, run `./scripts/xplanet.sh diagnostics`
explicitly, or choose an absolute `--renderer` before setup. Use `--verbose` for
bounded version evidence and `--save` only to record it. No original compiler flags
are reconstructed, and setup/start do not run the diagnostics command. See [support evidence and limits](configurator/diagnostics.md#renderer-support-outside-the-editor).

## Setup checks and testing

`./scripts/xplanet.sh setup --dry-run` lists safe preparation without writing. `setup --check` returns 0 when directory, link, and personal-file preparation is ready; 1 when safe preparation remains; and 2 for invalid or unsafe input. It does not test live providers or prove launchd jobs will run. Setup verifies existing personal launchd plists and preserves them rather than replacing them; it renders only missing ones. A provider refresh that returns a valid failed TotalMarker result is reported as an optional warning; malformed results, configuration errors, and preparation or automation failures remain setup failures.

`./scripts/xplanet.sh test` runs offline tests with mocked HTTP, saved fixtures, and stubbed system commands. Passing tests do not establish future provider availability, a Homebrew build, or desktop and scheduled-job behavior on another Mac.
The CI workflow runs the full offline suite on macOS with Python 3.11 (the
minimum) and 3.15 (a newer compatibility check). The two isolated Configurator
UI shards run as separate steps before the full Python 3.11 macOS suite, using
one isolated environment. A final step verifies every expected outcome. Hosted Ubuntu checks cover
offline Wayland transactions, isolated Gio settings, documentation, style,
the portable data/configuration suite, synthetic Windows wallpaper checks,
and paired renderer integration. The full macOS suite also checks the native
presenter in isolation. These checks do not establish native desktop behavior. Use
`PYTHONPATH=scripts:. python -m tests.run_portable` for the portable
data/publication subset.

`earth` uses a directory lock to serialize monthly map selection. Normal signals
clean it up; a crash or SIGKILL can leave it behind. If the command reports an
existing lock, first ensure no map selection is running, then inspect/remove only
the reported lock directory before retrying. No automatic lock stealing occurs.
Desktop lifecycle uses zsh and macOS launchd; it does not require Python.
Start selects the monthly map on the custom configuration path and runs one
managed foreground renderer without automatic respawn after stop. A selected
scene retains its reviewed map. An existing unmanaged renderer prompts for
restart rather than being adopted. Stop removes the managed job and stops current-user
processes named `xplanet` or by the trusted configured renderer, including finite
renders. Arbitrary historical renderer names are not discovered.
Restart of a running v2 desktop starts the replacement first and retires the old
desktop only after a complete first frame batch; if that fails, the old desktop is
left running. Without a v2 desktop to hand off, restart performs that same stop before
starting a display. Custom manual-map
configs without `EARTH_MAP_PRE` stay manual.
To disable future scheduled runs, unload the relevant personal LaunchAgent with
`launchctl unload "$HOME/Library/LaunchAgents/<job>.plist"`; stopping Xplanet alone
does not disable its scheduled jobs. Preserve the personal plist for re-enabling.

## Source health

Human terminal summaries color source names: green for current data, yellow for
stale or unverified output, red for a recorded refresh/access/inspection failure,
and dim for disabled sources. Freshness not assessed remains neutral. Text labels
remain authoritative; redirected output, JSON, and `NO_COLOR` contain no colors.
A saved check performs no network request. Exit 1 means the assessment completed
with source/data issues; exit 2 means a local inspection/configuration/storage
error. Management distinguishes those outcomes in its result footer.

`./scripts/xplanet.sh health` reads saved state without fetching or writing.
The default is one line per enabled product with saved status and last success.
`--verbose` adds source URLs, check/attempt/success/publication times, coverage,
and dated errors. Disabled products share one summary line.
Errors recorded before the last success are omitted from the default summary.
A check time can include an offline cache check; an unknown attempt time is not
inferred from it. Cloud
success falls back to its last confirmed publication when no successful-refresh
time was saved. Missing state or unsupported freshness remains unknown.

`health --live` runs the normal product validators in disposable output roots.
Normal markers, labels, state, caches, and timestamps remain unchanged. It reports
access separately from content and freshness; valid content alone is not proof
of current coverage. Disabled optional products are skipped.
NORAD respects the saved provider cooldown, but probes do not persist
a new cooldown: avoid repeated live requests. No provider restriction is bypassed.

Use `--json` for structured results. Exit status is 1 for an access failure,
invalid content, stale data, or an enabled product's saved failed refresh
(`refresh_failed`), 2 for configuration/storage/recovery/probe errors, and 0 otherwise.
A local output error, even for a disabled product, is reported per product while the
remaining report continues. JSON adds `output.error` or `recovery_error` when relevant.
A successful isolated probe reports its own result without clearing the saved failure.
0 can include unknown health and is not an all-sources-current guarantee. This makes
saved failed refreshes nonzero; monitoring callers should handle exit 1 explicitly.
New checks persist bounded historical last-error facts alongside the product
result, even without logging. Older records fall back to the event log, which
may be unavailable or exceed the bounded diagnostic read. Health also exposes
last publication separately from last successful refresh. Saved results can predate config changes;
use `--live` to check the current configuration.

## Logs

The example launchd jobs send normal command output, including TotalMarker's JSON result, to `logs/xplanet.log`. Their stderr goes to separate files such as `logs/xplanet-clouds.log` or `logs/xplanet-storm.log`; an empty stderr file does not mean the refresh succeeded. TotalMarker also appends product outcome events to `logs/totalmarker/events.jsonl` when logging is configured. The supplied examples use `__XPLANET_ROOT__` path placeholders. Setup renders absolute working, launcher, and log paths for the actual checkout, without adding a Python environment override. Existing personal plist customization is preserved.

### Read-only text-log view

```sh
./scripts/xplanet.sh log-view
./scripts/xplanet.sh log-view --file logs/xplanet-storm.log
```

The default is `logs/xplanet-error.log` in this checkout. The view shows the first
complete, exact two-line Xplanet resize notice for each of night, bump, specular,
and cloud maps, then counts all occurrences and hidden repeats at the end. Other
warnings/errors, changed wording, and incomplete notices stay visible in order.
Invalid UTF-8 bytes and terminal controls are escaped rather than dropped. This
is a finite snapshot, not a live tail: reads stop at the initial file size. A
change detected while reading warns on stderr and returns 1; rerun for a fresh
view. A stable read returns 0, not an assertion that the log contains no errors.
Missing, unreadable, or nonregular files return 2. Symlink paths are refused.
A downstream reader such as `head` may close the pipe early; the view exits
quietly with status 0, without claiming the whole snapshot was displayed.

No renderer, pipeline, job, configuration, or raw log is changed. `xplanet.log`
keeps TotalMarker's normal JSON output, including unchanged results and failures.
The view needs no TotalMarker configuration. `--file` stays inside the selected
root; to inspect a separate installation without updating it, use this checkout's
`./scripts/run-totalmarker --root /absolute/installation/path log-view`.

Text logs grow without automatic rotation. Manual deletion/reset when needed is
an operator choice, not an added maintenance command or scheduled workflow.
Deleting an active log does not redirect its writer's open descriptor: a later
normal writer reopen is needed before new output appears at that pathname. This
view never deletes/truncates files or restarts anything for cleanup.

### Existing event-log trim

To inspect an optional manual trim:

```sh
./scripts/xplanet.sh log-trim --dry-run
./scripts/xplanet.sh log-trim --days 30
```

Only the configured `logs/totalmarker/*.jsonl` event log is eligible. The default
keeps 30 days, using each recognized event's `time`, not source or publication
dates. Exactly-at-cutoff, future, undated, incomplete, and unknown records remain.
Malformed/multiline/duplicate-key or oversized records preserve the entire file;
files over 512 MiB are skipped. JSON reports scanned, removed, retained,
`would_remove`, and per-path reasons. Dry-run writes nothing and returns estimates.

Rewriting shares the normal event writers' project lock and verifies file and
parent-directory identity before atomic replacement. Symlink/hardlink aliases,
configured state/output/journal collisions, and source-evidence captures are
excluded. Writers outside this protocol cannot be coordinated by a stat check;
launchd stdout/stderr `.log` files are therefore reported as skipped and preserved.
No trim has run merely because this command is installed.

## Provider parsing and live-health failures

Provider marker labels use Xplanet's literal quoted-label grammar, which has no
backslash escaping: embedded double quotes become apostrophes, backslashes become
slashes, and non-printable characters become spaces. This prevents provider text
from becoming marker options. Frozen observation capture applies the same rule;
unsafe older escaped labels are refused rather than silently rewriting a hash-bound
scene. Such a scene cannot be opened to recapture in place: start a new draft,
recapture from the producer explicitly, and save a new scene. Image transparency
uses Xplanet's RGB color-key syntax, `transparent={R,G,B}`, with each channel
0–255. This selects a transparent color; it is not numeric opacity. Bare digits
such as `transparent=30` are unsupported because the renderer drops those markers.

Leave `image_transparent` empty to disable color-key transparency, or choose the
RGB color in the image to hide, for example `"{0,0,0}"` for black.
Invalid scalar values fail configuration loading with exit 2, including saved
and live `health` and other commands that load the shared configuration. Fix the
setting even if that layer is disabled. `log-view` reads without loading it.

Detail templates are checked at configuration time against the minimum possible
UTF-8 marker-row size, including coordinates and style options. A row that cannot
fit Xplanet's 510-byte limit is refused before fetching. Variable substitutions
such as names and locations still require the runtime row-length guard; valid
configuration alone cannot guarantee that every provider value will fit.

Provider XML refuses document type declarations, including encoded XML. KMZ
members are bounded while decompressed, not solely by archive metadata. Failed
live-health prerequisites produce a nonzero error with access **not checked**;
that does not mean an HTTP request failed. Saved health remains network-free.

## Advanced TotalMarker overrides

The shipped example leaves these settings at their built-in defaults. Operators
with unusually large responses can set `max_bytes` in `[cloud]`, `[quake]`,
`[storm]`, `[volcano]`, `[norad]`, or `[eclipse]`. In `[norad]`,
`group_max_bytes` separately limits the group discovery response. These values
are whole bytes; retain the built-in limits unless a larger response is expected.

The `state`, `journal`, and `lock` keys in `[paths]` override the shared state,
cloud recovery journal, and job lock. The `journal` key in a product table
(`[quake]`, `[storm]`, `[volcano]`, `[norad]`, or `[eclipse]`) overrides
only that product's recovery journal. Keep the default paths unless
administering a deliberately isolated runtime. Keep paths distinct and do
not relocate an outstanding journal before recovery.

## Volcano sources

TotalMarker uses the structured Smithsonian/USGS
[Weekly Volcanic Activity Report CAP feed](https://volcano.si.edu/news/WeeklyVolcanoCAP.xml),
not a live eruption feed. A blank URL selects the official endpoint; a custom
HTTPS CAP URL is also supported.

An older official
report cannot replace newer verified markers. If CAP fails or is stale,
existing markers and their last successful timestamp are retained until the
normal coverage and retention windows expire. Logs distinguish stale CAP
coverage from access failure. Set `enabled = false` to skip requests.

Unexpected TotalMarker failures retain the generic JSON error and exit status 2.
Standard error additionally identifies the exception category and a project-relative
Python source location when available. It omits exception messages, locals, raw
tracebacks, URLs, and absolute host paths; keep the short diagnostic with a bug report.


## Santa overlay

The overlay is off by default and needs renderer 2.2.4 or later. To turn it on,
add this to `config/totalmarker.toml`, then restart the desktop:

```toml
[santa]
enabled = true
```

Each year, from December 24 at 10:00 UTC until just before December 25 at 10:00
UTC (2 a.m. to 2 a.m. in Pacific Standard Time), each desktop refresh draws
Santa's position and trail on the Earth scene. The route is bundled, so there are
no network requests, and your scene file is not changed.

It needs a live custom or stock Earth scene in an ordinary one-shot macOS
session, or the Wayland foreground loop. Reviewed, reactive, and warm sessions,
`./scripts/xplanet.sh preview`, and `./scripts/xplanet.sh render` do not show it. If the overlay cannot be prepared,
that refresh shows normal Earth. If the renderer itself fails, there is no such
fallback; it is an ordinary failed refresh.

For a separate offline replay, run
`./scripts/xplanet.sh santa --output-dir /absolute/path/to/new-directory`
(or add `--watch` to update the PNG until the replay ends). Use
`./scripts/xplanet.sh santa --help` for options. This does not start the desktop.

The earlier `run-totalmarker santa` feed is gone; it had no live provider. Its old
settings are refused with a message, and saved files from it are left alone.
