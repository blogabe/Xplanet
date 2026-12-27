# Xplanet 2 macOS desktop presenter

This is a native AppKit presenter for the existing Xplanet PNG frame pipe.
It contains no renderer or updater and does not set System Settings wallpaper.
The Xplanet 2 Homebrew package installs it beside the matching renderer
inside the keg. The launcher manages its lifetime separately.

## Behavior

- Resolve each active AppKit display by its Core Graphics display UUID.
  Use the display's AppKit backing dimensions, in pixels, separately from
  point layout. In a scaled mode this is the drawable size, not necessarily
  the physical panel scan-out size. Render mirrored outputs once when their
  source is in the inventory. Display UUIDs are used internally, never logged
  or persisted. Unsupported sizes and missing/duplicate identities are
  skipped with a diagnostic.
- Start with the primary display under the budget, then sort the others by
  identity. Use one window per selected display and reuse a render when the
  frame dimensions and typography scale match. The target plan allows at
  most eight windows and 48 million distinct pixels. A canvas without fit
  or placement is limited to 24 million pixels. Centered fit supports
  canvases up to 7680×4320; explicit placement allows a composite canvas
  up to 36 million pixels while still bounding the renderer input.
  Render only one canvas at a time. A bounded trial attempt is one complete
  pass over the display plan.
- Desktop and whole-system sleep suspend work separately; no rendering
  resumes until both have cleared. Wake or a display change coalesces
  notifications, re-resolves the screen inventory, aborts superseded work
  and refreshes. Rendering does not happen inside notification callbacks.
  A generation check and a fresh inventory check prevent outdated results
  from replacing an image. A failed frame keeps that display's last good
  image; a disconnected display's window is closed.
- The existing configured cadence is unchanged. Every trigger uses
  `Layer.refresh()`; it re-resolves screens and queues a coalesced pass.
  One-shot PNG remains the default. Warm transport is opt-in.

## Centered desktop fit

Set `fit = "contain"` under `[desktop]` in `config/launcher.toml` for an
authored TOML scene. Remove any `placement` entry. The presenter takes the
aspect ratio from the scene's output dimensions, centers the largest
undistorted frame on each display, and fills unused space with black.
For example, a 2:1 scene on a 7680×3240 backing raster uses 6480×3240
with 600-pixel side bars.

In this mode, the paired renderer sizes status and marker text for the
fitted desktop rather than treating a label's size as literal backing
pixels. A 12-unit label uses 24 raster pixels at 2×. File exports,
explicit placement, and scene files are unchanged. Centered fit currently
uses one-shot PNG.

## Build and test

`presenters/macos/build.sh /absolute/output/directory` builds the helper with
the macOS SDK and Apple Swift 6. The standalone build targets macOS 13
or later. Set `XP_SWIFT_TARGET=x86_64-apple-macos13.0` to cross-build the
Intel helper. This is a compile target, not a Homebrew support promise:
the default Xplanet 2 Homebrew package is supported on Apple silicon with
macOS Sequoia (15) or later. Building does not start a window or register a job.

`presenters/macos/tests/check.sh /absolute/path/to/rust-renderer` runs
the display planner, actual headless Swift helper, and malformed-stream
checks. The renderer argument additionally exercises three synthetic
scene sizes, including 5120×2160, against a direct Rust render. As tested
on Apple silicon (Xcode Swift 6.4.2, macOS SDK 27.2), 88 planning
assertions, three exact PNG digest checks, and five failure cases passed.
An Intel target build is not an Intel runtime test.

To qualify changes to display behavior, test on a disposable macOS desktop:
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
[Xplanet Legacy](https://github.com/blogabe/xplanet-legacy) on commit `51728f0`, primarily introduced by
`7a718c4` with the activation-policy correction in `413f6aa`. This
component retains GPL-2.0-or-later terms; `COPYING` is the source project's
GPL version 2 text. See the [Xplanet license notice](../../LICENSE-NOTICE.md)
for the launcher and retained historical MIT notices.

### Warm frame transport

One-shot PNG is the default. To opt into warm PNG or raw RGBX for an
authored scene, configure `[desktop].transport` in `config/launcher.toml`
as shown in the [launcher configuration guide](../../docs/launcher-config-migration.md).
The helper advertises `Warm frame transport: 1`; a missing or invalid
worker protocol falls back to one-shot PNG, and a withheld frame leaves
the last good image visible. Headless developer checks are available via
`--check-warm-frames` and `--check-raw-frames`.

For a v2 `restart`, the paired helper first renders and decodes an
off-screen frame for every active desktop target. It uses the same fitted
geometry, label scale and selected frame transport as the live helper.
Mirrored targets share their source display. A failed frame, unsupported
display, unstable display plan or missing helper capability refuses the
restart before launchd is touched. With an owned v2 desktop already
running, the launcher stages the replacement in a second fixed launchd
slot; the old job stays registered until the new helper acknowledges its
whole first display batch for its verified PID and launch generation.
A rejected or timed-out replacement leaves the old display running. An
interrupted restart may leave both known slots registered; explicit
`stop` verifies and removes both. The legacy v1 path still stops before
starting.

Use `xplanet.sh health --desktop` to see the last good frame and any
more recent failure. A failed refresh leaves the last image visible. The
report is local and private, and a former presenter's report is not used
for a new launchd process.

When running a reviewed Configurator scene, the presenter revalidates
the native selection before and after drawing, including the exact dependency
inventory in native schema-4 static receipts (`--toml-handoff-v2`). Legacy
schema-2/3 receipts route to `--toml-handoff-v1`; ordinary map, marker and
catalog bytes are not bound by that legacy protocol. If the selected document,
receipt, renderer, or a bound dependency changes, it withholds the new frame and keeps
the last good one. Review the scene again and restart to apply it; this
does not stop ordinary live data updates in a custom scene.
