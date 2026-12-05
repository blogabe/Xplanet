# Xplanet v2 macOS desktop presenter candidate

This is a native AppKit presenter for the existing Xplanet PNG frame pipe.
It contains no renderer or updater and does not set System Settings wallpaper.
It is not installed or enabled by default. A deliberate launcher trial can
use it when the executable is staged beside the configured renderer.

## Behavior

- Resolve each active AppKit display by its Core Graphics display UUID.
  Use the display's AppKit backing dimensions, in pixels, separately from
  point layout. In a scaled mode this is the drawable size, not necessarily
  the physical panel scan-out size. Render mirrored outputs once when their
  source is in the inventory. Display UUIDs are used internally, never logged
  or persisted. Unsupported sizes and missing/duplicate identities are
  skipped with a diagnostic.
- Start with the primary display under the budget, then sort the others by
  identity. Use one window per selected display, one render for screens
  with the same pixel dimensions, at most eight windows, and at most
  48 million distinct pixels in the target plan. Each canvas retains the
  renderer's existing 24 million-pixel limit. Render only one canvas at a
  time; each bounded trial attempt is one complete pass over the display plan.
- Desktop and whole-system sleep suspend work separately; no rendering
  resumes until both have cleared. Wake or a display change coalesces
  notifications, re-resolves the screen inventory, aborts superseded work
  and refreshes. Rendering does not happen inside notification callbacks.
  A generation check and a fresh inventory check prevent outdated results
  from replacing an image. A failed frame keeps that display's last good
  image; a disconnected display's window is closed.
- The existing configured cadence is unchanged. Every trigger uses
  `Layer.refresh()`; it re-resolves screens and queues a coalesced pass.
  Future asset-change scheduling can request a refresh through this hook.
  The candidate keeps the PNG stream and its existing validation as the
  fallback/reference when considering faster transport.

## Build and test

`presenters/macos/build.sh /absolute/output/directory` builds the helper with
the macOS SDK and Apple Swift 6, targeting macOS 13 or later. Set
`XP_SWIFT_TARGET=x86_64-apple-macos13.0` to cross-build the Intel helper.
Neither command starts a window or registers a job.

`presenters/macos/tests/check.sh /absolute/path/to/rust-renderer` runs
the display planner, actual headless Swift helper, and malformed-stream
checks. The renderer argument additionally exercises three synthetic
scene sizes, including 5120×2160, against a direct Rust render. As tested
on Apple silicon (Xcode Swift 6.4.2, macOS SDK 27.2), 47 planning
assertions, three exact PNG digest checks, and five failure cases passed.
An Intel target build is not an Intel runtime test.

Before enabling this by default, test on a disposable macOS desktop:
1. Compare reported backing dimensions and visible border/corner markers
   on a Retina and non-Retina pair. Change the primary, switch scaling
   and portrait mode, mirror/unmirror, and disconnect/reconnect.
2. Sleep/wake the displays, then sleep/wake the host; repeat with an active
   render. Confirm no old-size image publishes, same helper PID survives,
   and timer scheduling resumes. Verify last-good preservation on an
   injected failure and a subsequent good refresh.
3. Re-run launchd stop/restart, Rust-vs-legacy renderer rollback, and
   Dock/Spaces/window-layer behavior in a guest. A guest with one virtual
   display can verify lifecycle but not physical mixed-DPI behavior.
4. Use a supported Intel desktop or guest to check Intel runtime
   behavior if Intel macOS is a target; the packaged helper version and
   renderer pair matter, not only the compiler target triple.

## Integration boundary

Source belongs under `Xplanet/presenters/macos` with the launcher and
presenter package, not in the Rust renderer or the legacy C++ source tree.
Stage a tested executable alongside the chosen renderer to retain the
existing capability handshake, or change the launcher to validate an
explicit, versioned presenter receipt when packaging is separate. Keep
the current launchd job schema, ownership checks, stop/restart and rollback
until that migration is tested. Installing this source does not change the
existing startup path by itself.

Keep the same one-frame contract across presenters. On Linux, choose a
tested desktop/compositor-specific adapter rather than assuming all Wayland
sessions expose a wallpaper API; give unsupported sessions a headless
file/pipe path, with no X11 fallback. On Windows, make per-monitor DPI
handling explicit and qualify a documented desktop API first; don't define
support in terms of undocumented shell windows. Windows x64 and Linux guest
coverage for Rust output does not prove either desktop adapter.

## Provenance and license

The original Swift helper, transport, and lifetime conventions are from
`blogabe/xplanet-src` on commit `51728f0`, primarily introduced by
`7a718c4` with the activation-policy correction in `413f6aa`. This
component retains GPL-2.0-or-later terms; `COPYING` is the source project's
GPL version 2 text. It is not relicensed under the parent launcher's current
MIT notice. Do not change either repo's root license or publish a package
as part of testing this candidate.

### Warm frame transport trial

This candidate defaults to the existing one-shot PNG pipe. When staged
beside a compatible renderer, the launcher opt-in is
`XPLANET_DESKTOP_TRANSPORT=warm-png` or `warm-rgbx` in a personal
`config/xp.def`. The headless `--capabilities` command advertises the exact
line `Warm frame transport: 1`; an older helper stays on one-shot PNG.
For a direct developer trial only, `XPLANET_V2_WARM=1` enables the
versioned PNG worker for the preferred canvas, and `XPLANET_V2_WARM=raw`
tries uncompressed RGBX. The launcher discards inherited values and sets
this variable itself only after the local opt-in. Raw is never the default
and is capped at 64 MiB per frame. Other canvas sizes still use one-shot
PNG to avoid multiplying the memory occupied by retained maps. A missing
or invalid worker protocol returns to the one-shot path; a withheld frame
leaves the last good image visible. `--check-warm-frames` and
`--check-raw-frames` request three frames headlessly for qualification.

For an asset-invalidation trial, set `XPLANET_V2_REFRESH_WATCH` to a
newline-separated list of known scene-relative asset paths. No list
means the fixed timer is unchanged. With a list, snapshots follow a
monthly-map symlink and notice atomic replacements even when a producer
preserves the old size and modification time. The configured interval
still bounds refreshes when no change is visible to the watcher. This
prototype also accepts `XPLANET_V2_REFRESH_MOTION=1` for a fixed-camera,
live-clock, rectangular Earth scene. It estimates solar movement from
drawable width and waits at least 30 seconds between successful refreshes
under this trial. Other projections keep their configured interval.
This is not a per-pixel measurement; validate desktop visibility and power
before choosing a default. The warm renderer checks asset bytes separately
from the metadata watcher.
