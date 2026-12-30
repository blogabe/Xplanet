# Verify an Xplanet release

This is a maintainer checklist. Test installed software in disposable guests
with no personal configuration. Do not run these checks on a working desktop.

## Xplanet 2 release gate

1. **Freeze the pair.** Name the full public renderer and launcher commits and
   the tap commit. Record the candidate source archive digest, features and
   stock-data manifest, and require `assembly_status=release` for the final
   archive. Verify the latest paired CI run reports the exact two revisions;
   use the workflows' manual pin inputs when their default counterpart differs.
   When published, verify that both tags resolve to their recorded commits.
   Download every named release asset anonymously and
   check it against `SHA256SUMS`. GitHub's generated source snapshot is not the
   assembled source archive. Record the commits, their trees, and the SHA-256 of
   every final file before testing, then publish those same tested bytes. A
   development build or a rebuilt package does not count.
2. **Check what the packages actually contain.** Verify the tap's formula pin
   and the exact renderer/presenter versions. Check packaged notices, data hashes,
   source/build instructions and any declared native dependency floor. Run the
   stock Earth scene and an authored scene without a project-local palette or
   font. Verify the resolved helper and installed data directory. Check the
   shipped CSPICE support with a real SPK input. Scan the exact final
   portable contents and the installed Homebrew renderer and presenter for
   build-machine paths, including native debug and linker records. Prove
   the scan catches a test build root without exposing a personal path.
3. **Test Apple-silicon Homebrew.** Use the default prefix and test a fresh
   install of `blogabe/xplanet/xplanet2`, including `brew test`.
   Test the update from the historical 2.2.0 `xplanet2` formula without
   auto-cleanup. Check that a renderer saved from the retired `xplanet2-cspice`
   formula is refused, with the checkout, binding and keg unchanged.
   Confirm the new binding and keep the previous keg intact. Also upgrade from the
   release before this one, then roll back to it and render with its dependencies
   intact. Keep that release's downloads and tap path available. An unpublished
   rehearsal may use an isolated tap and a local source URL for the exact
   pinned archive. Repeat the download check after
   publication. The Homebrew formulas require macOS 15 or later on Apple silicon;
   use a separate portable install for any Intel runtime qualification.
4. **Test the managed desktop.** With the exact paired launcher, use a
   disposable signed-in desktop. Verify setup and the first frame; observe a
   later refresh without restarting the helper. Record the visible result and
   timing, then stop and confirm the native wallpaper is restored. Check that
   a bad scene is refused before an existing desktop session is stopped.
   Include a marker font that only mattered at a real display canvas. Record
   the incumbent process, last visible frame and failure status when a
   replacement fails. Check centered fit and label readability at high
   backing scale. Verify that a clean v2 checkout ships no legacy setup
   templates and refuses a fresh legacy install before invoking Homebrew.
   Verify rollback from a separate, configured 1.6.2 checkout.
   Log out and back in, and confirm that the desktop returns. Change a scratch
   monthly-map link and confirm that the next start or restart uses the new month.
   For the [prepared map cache](management.md), compare exact
   pixels with the cache off, on a miss, and on a hit, using the installed old and new
   presenters and the Santa and meteor wrapper. Confirm that its off switch
   still holds after a restart and a real login.
5. **Run each advertised binary on its own target.** Check version and
   architecture, a bare invocation and an authored render. Record installed
   stock checks and whether the loader and OS accept the binary as downloaded.
   Source builds or cross-compilation are not portable-package acceptance;
   language runtime, OS minimum, download warnings and managed desktop status
   are separate claims. Windows and Linux rendering does not imply that the
   launcher manages those desktops.
6. **Mix old and new versions.** Run the previous and new launcher with the
   previous and new renderer, all four pairs, and upgrade in both orders.
   In each pair, use Configurator preview and Apply, and check saved receipts
   made by the old and the new version. Scenes and saved receipts that already
   exist must keep working in all four pairs. Only a new feature that the older
   side does not support may be refused; the refusal must say what to do and
   leave the running desktop alone. This is a release blocker.

### Complete Xplanet archive gate

A stock render or a renderer-only package does not qualify the Xplanet
install. For each portable target, build from the checksum-verified native
renderer package and the same pinned launcher commit recorded inside it:

    python3 scripts/assemble-portable.py RENDERER_ARCHIVE \
      --input-sha256 INPUT_SHA256 --launcher LAUNCHER_SHA --renderer RENDERER_SHA \
      --target TARGET --output NEW_XPLANET_ARCHIVE

Run the same command with the Xplanet archive as the input and omit
`--input-sha256` and `--output` to recheck it. The gate checks the
full tracked map tree against Git, not just against a checksum list
generated from the archive. It requires 36 seasonal images, lights,
bump, specular and bathymetry, along with the launcher, tools, examples,
renderer, palette, rights notices and documentation.

Also qualify Apple silicon bootstrap with the pinned checkout and tap.
For each of the six target combinations, extract the exact staged
download into a clean account or guest. Follow the included install guide
without borrowing data or config from an existing checkout. Render
stock Earth, then render every seasonal family with its companion maps.
On platforms advertising setup and live refresh, prepare personal files,
refresh and render one supported provider's named-color markers, and
exercise the advertised desktop path and restore behavior. Record
optional dependencies, unsupported paths and any differences, including
the native Windows path rather than substituting WSL. Do not mark a
target qualified on the strength of another platform's pass.

### Qualification record

For each published release or candidate, record the exact commit pair,
archive SHA-256, OS version, architecture, package manager/toolchain, path
tested, result and untested limits. Store a public-safe summary with the
release; keep full logs that may contain local machine or account details
outside public repos. A successful test of an older package does not qualify
changed bytes. Keep the final checksum receipt outside the artifacts it
identifies: record it in the published release notes or a separate
qualification record on the repository's default branch.

For example, the published 2.0.1 CSPICE and legacy 1.6.2 installed pairs
each presented two distinct frames about 300 seconds apart in a disposable
Apple-silicon macOS guest. Both presenters exited cleanly and installed
binary hashes were unchanged. This checks the installed presenter paths,
not every launcher bootstrap, display arrangement or upgrade path.

#### Historical rehearsal (not the published package)

The initial 2.0.2 candidate (renderer `56c71b0`, launcher `2232d8d`)
passed fresh standard and CSPICE installs and the CSPICE 2.0.1 to 2.0.2
upgrade in an Apple-silicon macOS guest on Homebrew 7.0.19. Those formulas
used the same SHA-256-pinned source bytes as the draft but a local URL.
The result is not an anonymous download check or a timed desktop test
of 2.0.2. Recheck the final staged artifact after changes.

#### Published 2.0.2 identity

The [named 2.0.2 release](https://github.com/blogabe/xplanet-renderer/releases/tag/v2.0.2)
uses renderer `2cd26956ea3c83e968ace43ca7f3b2dac564bd9c` and launcher
`4465bab01dd37a50a42bdd3ffb44005cef6bf98c`. The assembled source SHA-256
is `340fb50d7c85843f815710efccf5ea070830f733ca1e4ce4e63d3b415b15d1c9`;
its stock-input SHA-256 is
`e95f758be7ab7235ab13814dac6d6be49cb1e0c154c84a904e6ba1dbe2cb3005`.
These pins identify the shipped bytes. Do not carry the rehearsal results
above forward as qualification of the final pair.


#### Published 2.1.x and 2.2.0

The full pins below come from `PACKAGE-PINS` in the named source archives.
Published copies matched their release checksum manifests. All three used
the same stock-source SHA-256,
`3d7ec24110d5a12570fb43f8a93c46e85d256be815fc0ebeab3592f63caab7ff`.
The [release pages](https://github.com/blogabe/xplanet-renderer/releases)
carry the SHA-256 manifests for the portable assets.

| Release | Renderer | Launcher | Homebrew tap merge | Assembled source SHA-256 |
| --- | --- | --- | --- | --- |
| [2.1.0](https://github.com/blogabe/xplanet-renderer/releases/tag/v2.1.0) | `806de78dff5b09a76ccda2f0eb2b7463f34e6ce3` | `a88f2999052850702f5174219e4a0770132d79d2` | [#46](https://github.com/blogabe/homebrew-xplanet/pull/46) (`3dcb79b`) | `cee854df6c2dbdf51e9a682b22fd8fea9e403670746e5f34f37a5858aedf56ae` |
| [2.1.5](https://github.com/blogabe/xplanet-renderer/releases/tag/v2.1.5) | `c5ad564e69fff4f32403c0e25e96133e43dc1968` | `659f85924550c6d219813ff030d0717520e889e2` | [#47](https://github.com/blogabe/homebrew-xplanet/pull/47) (`9fddc41`) | `370319d95502ea4302d7a04deac866859546d61dd43d843e6ed11bd8fb5ea353` |
| [2.2.0](https://github.com/blogabe/xplanet-renderer/releases/tag/v2.2.0) | `277904e29a6c03264a8e5a38038362a963fa54ab` | `34d0d993c0eb21c286e47f674188034cee0943da` | [#49](https://github.com/blogabe/homebrew-xplanet/pull/49) (`a593eab`) | `1b5dfb1b27d1e26db6db02656ee3ae0b5e2b56591b901d199cea95a38b80e5e8` |

- **2.1.0:** Both Apple-silicon macOS profiles built and rendered Earth
  from the final source. Full Homebrew install/upgrade rehearsal was on RC1,
  not the shipped archive. Both final Linux packages passed native smoke
  and 7680×4320 rendering on Debian 13 with glibc 2.41. Windows x64 and
  ARM64 verified their exact ZIP and executable and produced matching Earth
  and named-time-zone renders. Linux and Windows checks were standalone
  renders, not managed wallpaper tests.
- **2.1.5:** A Debian 13.8 KDE Plasma Wayland trial on x64 and ARM64
  showed two distinct frames, handled missing optional markers, kept the
  last good frame on a failed refresh and restored the native wallpaper on
  SIGTERM. The final Linux archives retained byte-identical tested runtime
  payloads; only provenance and checksum files changed. Both Apple-silicon
  macOS profiles built and rendered from the qualified source; the final
  source archive changed provenance only. Do not infer a Homebrew upgrade
  pass from these builds. The later standalone Windows ZIPs and build-source
  supplement matched `SHA256SUMS-WINDOWS` and embed the same release
  commits in the ZIPs. No managed Windows result is claimed.
- **2.2.0:** The exact shipped pair passed native Apple-silicon rendering and
  file/pipe comparison, plus launcher replay preview and warm sequence export
  in both the standard and CSPICE profiles. Both fresh Homebrew builds,
  formula tests and 2.1.5 upgrades passed in a macOS guest with local URLs
  for the checksum-matched source and otherwise matching production recipes.
  This was not a guest install from the public URL; download checks were
  separate. Homebrew pruned libraries needed by a saved 2.0.2 keg during
  teardown; the original binary reported its version after those libraries
  were restored. This does not establish an unattended rollback.
  Debian 13 x64/ARM64 and Windows 11 x64/ARM64 passed native stock and
  keyed replay checks; both Windows packages also passed file/pipe and
  time-zone checks. Exact-pair results were local, not the older
  counterpart-pinned CI results. These renderer and replay checks do not
  establish a complete live desktop lifecycle qualification.

The 2.2.0 Linux x64 and ARM64 binaries import glibc symbols up to
2.34 and 2.35 respectively. These are inspected symbol floors, not
runtime passes on distributions at those versions. No Intel macOS
Homebrew qualification is claimed for these releases.


#### Published 2.2.1

The [complete Xplanet archives](https://github.com/blogabe/Xplanet/releases/tag/v2.2.1)
use launcher `f85c8e21bff0bf685c82f9a1eb555c1b6ca46ebe`; the
[assembled Homebrew source](https://github.com/blogabe/xplanet-renderer/releases/tag/v2.2.1)
uses renderer `508f1751335a8409632406020f9b5efa7d8b439b`.
[Tap #50](https://github.com/blogabe/homebrew-xplanet/pull/50) merged as
`577d351833764333cf393f40fe217fe03cb4aee5` and pins the source archive
for the canonical Apple-silicon `xplanet2` formula. All six named public
assets were downloaded anonymously and matched their published `SHA256SUMS`.

| Named asset | SHA-256 |
| --- | --- |
| `xplanet-2.2.1-source.tar.gz` | `2282e745d7cdf35ad1bee1b977a5dd8dcd0eb2e7d06ec04fb8842573a2b25cad` |
| `xplanet-2.2.1-macos-x86_64.tar.gz` | `1eba43a338379b4c34653b68d3da1523e142d04908ce246fbdc26fae1e25c066` |
| `xplanet-2.2.1-linux-x64.tar.gz` | `63b726b5c5e65ba73da723dba564a4881de210e6e60fcc43d16eb91200eb1e68` |
| `xplanet-2.2.1-linux-arm64.tar.gz` | `78a666eeec4b6df01992ea5ff3315527a5888e39633724aeb43f9c8b92b5bb80` |
| `xplanet-2.2.1-windows-x64.zip` | `7f8c469c77441fd0b126285dbce2dccf696c5f4943bc028c6f531486b3c8531c` |
| `xplanet-2.2.1-windows-arm64.zip` | `a10d836044d671cbfbb8253dec74126946a304ff72416e08de913f2f553b6028` |

The renderer feature set includes PNG, GIF, PBM, JPEG, TIFF, FreeType,
authored TOML scenes and CSPICE N0067, with x86-64 runtime FMA dispatch
for resizing. Kernels are not bundled. Qualification evidence and its limits:

- **Apple silicon macOS:** A clean guest installed from the checksum-matched
  source using an isolated tap. Fresh install, canonical 2.2.0 upgrade,
  switch from the retired CSPICE formula and retained-keg rollback renders
  passed. The pinned launcher verified the 36 seasonal maps, refused a stale
  review, rendered after re-review and restored the original wallpaper on
  stop. The later public checksum check was separate from the install trial.
- **Intel macOS 15.8.3:** The final portable archive was tested without
  Homebrew. Clean setup, stock and seasonal renders, a real SPK, NORAD font
  inheritance and wallpaper start/stop were exercised. Sustained refresh
  and the first-run experience from a quarantined browser download were not
  established for these exact bytes. Per-file Gatekeeper approval was
  exercised on an earlier candidate, not this release.
- **Debian 13 x64 and ARM64:** The final portable packages passed setup,
  seasonal map and companion checks, a live quake overlay and a real SPK.
  Single-display Plasma Wayland foreground trials showed distinct frames
  and restored the original wallpaper. This does not qualify a login
  service or the minimum glibc releases.
- **Windows x64 and ARM64:** The final ZIPs passed native render, replay,
  seasonal texture and real SPK checks. No wallpaper management is claimed.

The routine CI counterpart defaults did not test this exact shipped pair,
and the earlier paired CI run does not qualify it. A later download audit
found build-machine path strings in all five portable renderer executables.
The portable archives also still contain the pre-release checklist; this
record supersedes it without replacing any published bytes.

#### Published 2.2.2

The [complete Xplanet archives](https://github.com/blogabe/Xplanet/releases/tag/v2.2.2)
use launcher `8c8feaf4c6b5b136eec7524b713e00fca3761e02`; the
[assembled Homebrew source](https://github.com/blogabe/xplanet-renderer/releases/tag/v2.2.2)
uses renderer `a46dd5373e2289e2bf74bfca68e666ffd65e11f4`.
Both public tags resolve to those commits.
[Tap #51](https://github.com/blogabe/homebrew-xplanet/pull/51) merged as
`1a6900e922a52f52c8669ec10c37207f1951d99a`; its public source pin check passed.
All seven named payloads and both checksum manifests were downloaded
anonymously and matched the qualified bytes.

| Named asset | SHA-256 |
| --- | --- |
| `xplanet-2.2.2-source.tar.gz` | `b04ea9862ccb64d3d771d040c4b9411b4cf69bdd71898608b042befd5e281b8f` |
| `xplanet-2.2.2-macos-x86_64.tar.gz` | `8829204ea7bf77278b40aae282fe07b1f680482719fc7135119e77fe9a87b04d` |
| `xplanet-2.2.2-linux-x64.tar.gz` | `33d6c1e3ae6bbe91b142f9596a458c884b393f6af6042f501a81265d69bf28e0` |
| `xplanet-2.2.2-linux-arm64.tar.gz` | `1d5218860beaeb4c1c6620e44b902af15bde2d7bd84e57b27b4b678501890ce9` |
| `xplanet-2.2.2-windows-x64.zip` | `32f4d9121cb168da2efe91a55faa7e39029ccf77145334aadb6f1e7bbb1f4aa0` |
| `xplanet-2.2.2-windows-arm64.zip` | `54d94f372c494291c1661c32f8c97ae2d6b89749175a9ddb4adfae45e56e7339` |
| `xplanet-2.2.2-windows-build-source.tar.gz` | `6a67f07aa2c77feb55523d9eb9e89910a591b3fc9f27c52991f83c7cc625ea2d` |

- **Intel macOS 15.8.3:** In a clean native x86-64 guest, the exact portable
  archive was downloaded through Safari; its checksum and quarantine were
  verified. After Gatekeeper approvals, launch from outside Downloads and
  fresh setup worked without Homebrew. The stock Earth desktop rendered,
  refreshed automatically 299 seconds later, and restored the original
  wallpaper on stop. The native build also passed a real CSPICE SPK render.
  This does not establish a test on macOS 15.0.
- **Apple silicon macOS:** In a clean macOS 27.2.1 guest with Homebrew 7.0.20,
  the exact source passed fresh install, `brew test`, 2.2.1 upgrade and a
  retained-keg rollback render. The renderer and presenter passed path
  scans; a real SPK rendered. The isolated tap used a local source URL;
  public download verification was separate.
- **Debian 13 x64 and ARM64:** Native archives passed setup, seasonal map
  and companion checks, and a real SPK render. Single-display Plasma
  Wayland foreground runs refreshed and restored the original wallpaper;
  no login service or minimum glibc runtime test is claimed.
- **Windows x64 and ARM64:** Both exact ZIPs passed native stock and real
  SPK renders. The SPK outputs matched across architectures. Browser
  download warnings and managed wallpaper were not tested.

The five portable renderer binaries and the bundled Intel presenter passed
the final build-path scan. [Launcher CI](https://github.com/blogabe/Xplanet/actions/runs/48115202260)
and [renderer CI](https://github.com/blogabe/xplanet-renderer/actions/runs/48115382237)
passed for the exact source pair. The separate published Linux replay job
in that run still checked 2.2.1.


### Configurator stabilization check (2026-12-07)

This is a check of an unreleased launcher change against renderer 2.2.0,
not a package replacement or an extension of the supported platforms.
The tested launcher code is `3ecf8f34ee4b8ef36475b1ae587c8c33f6364179`. Renderer source is
`277904e29a6c03264a8e5a38038362a963fa54ab`; the published source SHA-256
is `1b5dfb1b27d1e26db6db02656ee3ae0b5e2b56591b901d199cea95a38b80e5e8`.

- **Apple-silicon macOS:** 1,446 offline tests and 16 Configurator UI cases
  passed on Python 3.14. Both staged standard and CSPICE builds from the
  published source passed launcher import, preview, replay and warm
  export. With standard 2.2.0, Lambert, Mercator and Rectangular rendered
  after explicit clearance of the inherited radius. A scratch setup
  downloaded the pinned runtime from PyPI and recovered from interrupted
  preparation and a stale dependency lock without losing private state.
  An archived 1.x Earth configuration imported and previewed at
  640 × 400 with the source file unchanged. The archived Pluto–Charon
  example named unsupported settings and wrote no TOML.
  In a disposable macOS 27.2.1 guest the staged standard renderer and
  presenter displayed a reviewed fixed scene, accepted a restart, then
  refused a stale review without replacing the last good frame. Stop
  removed both test job slots and the original wallpaper was visible
  again. A subsequent editor-only change (`3809f392f621f067ea15c84e10eb488442a7bb27`) prevented stacked
  discard confirmations; both UI shards passed again with 17 cases.
- **Debian 13.8 ARM64:** with published archive SHA-256
  `6316b649f05884ccf51ee2d293041642ea6a5a63afbb4689d9a4bf85ce79e1e8`,
  fresh pinned runtime setup, real terminal F6/F5/Ctrl-Q, import and replay
  export passed. On the pre-change launcher used to reproduce the Plasma
  boundary, a native Wayland job kept its explicit scene across a
  different reviewed Apply and another refresh, then restored the
  original wallpaper on stop.
- **Intel macOS 15.8.3:** a scratch renderer built from the published
  source with JPEG and FreeType, plus standalone Python 3.13.18, passed
  first-run prepare from PyPI, import, replay preview/export and all five
  gallery renders in a native Intel guest. No Homebrew or managed desktop
  support is implied.

The native desktop trial used the staged renderer, not a new Homebrew
install or reinstall with an existing selection. A real Homebrew
upgrade with an existing selection and the full manual test inventory
were not rerun. No Windows Configurator qualification is claimed.


#### Published 2.2.3

[Renderer release](https://github.com/blogabe/xplanet-renderer/releases/tag/v2.2.3)
and [Xplanet release](https://github.com/blogabe/Xplanet/releases/tag/v2.2.3),
published December 12, 2026:

- Renderer: `768848fa5cef78a46d55f4d370b66bbd6d742736`.
- Launcher: `3d5d3c26c68a7804f98ed12d930a9d21408a4564`.
- [Renderer CI](https://github.com/blogabe/xplanet-renderer/actions/runs/49027286252)
  and [launcher CI](https://github.com/blogabe/Xplanet/actions/runs/49027172232)
  passed with those exact revisions supplied as manual inputs.
- Both release tags resolve to the recorded commits. The merged trees
  matched the tested candidate trees. The final portable archives differ
  from the tested archives only in the source receipts and package
  manifests; every executable and other payload file is unchanged. The
  final renderer source archive differs only in its source receipt.

| Download | SHA-256 |
| --- | --- |
| `xplanet-2.2.3-linux-arm64.tar.gz` | `a42a41a878afe10d8a804551182b6b18344f5488c216b05adf925daa16aa114a` |
| `xplanet-2.2.3-linux-x64.tar.gz` | `80b13d5826d40eabf979c30e69d13ea0dc178ec50498cca4a877094f89b1dc9d` |
| `xplanet-2.2.3-macos-x86_64.tar.gz` | `9aaa68e26f602461d658090d25c6b0da9052ffdbd3c7820ab6b578617af54893` |
| `xplanet-2.2.3-source.tar.gz` | `1fcffb1979bfeb2f3d9044f45a361f947cb889c5733cf9b29e64df7cbe2d1180` |
| `xplanet-2.2.3-windows-arm64.zip` | `301830bfe127e98d726e64c097a75e62099273fcfd9170e3ce16309e757f7e1a` |
| `xplanet-2.2.3-windows-build-source.tar.gz` | `478a2b61d743fa43dfa936704c2ae80cc7b805f8827d6748a6bda32d3adaf732` |
| `xplanet-2.2.3-windows-x64.zip` | `57e0541175b5a20770a497a1e1713829552445c6ebee1b6097a253c20fc80bf9` |

| Target | Verified in a disposable guest | Limits |
| --- | --- | --- |
| macOS ARM64 | Homebrew candidate install and test, 2.2.2 upgrade and retained keg, real CSPICE, meteor overlay, five-minute refresh, and wallpaper restoration | The rehearsal used a private tap; publication of the updated public formula is separate. |
| macOS x86-64 | Sequoia 15.8.3 portable setup without Homebrew, seasonal maps, real CSPICE, five-minute refresh, and wallpaper restoration | Direct guest transfer did not exercise browser-download Gatekeeper. |
| Linux ARM64 | Debian Trixie, seasonal maps, real CSPICE, meteor and quake overlays, and KDE Plasma 6.3.6 Wayland apply, refresh, and restoration | Single display only; no login service. |
| Linux x86-64 | Debian Trixie, seasonal maps, absent overlay handling, real CSPICE, and KDE Plasma 6.3.6 Wayland scheduled apply and restoration | Single display; fixed-clock refreshes may produce identical pixels. |
| Windows ARM64 | Native renderer, stock and seasonal scenes, absent overlay handling, and real CSPICE | No managed wallpaper or public-download SmartScreen test. |
| Windows x86-64 | Native renderer, stock and seasonal scenes, absent overlay handling, and real CSPICE | No managed wallpaper or public-download SmartScreen test. |

All five portable renderers and the Intel macOS native helper passed the
release path scan. Both Windows recipes in the build-source supplement
rebuilt successfully from the release source; the shipped ZIPs retain the
original guest-tested executables.


After publication, [tap #53](https://github.com/blogabe/homebrew-xplanet/pull/53)
verified a clean install and `brew test` from the public source, the upgrade
from standard 2.2.0, and the switch from the retired CSPICE formula, including
rollback and return to the new keg. Both retained executable hashes matched.

#### Published 2.2.4

[Renderer](https://github.com/blogabe/xplanet-renderer/releases/tag/v2.2.4)
and [Xplanet](https://github.com/blogabe/Xplanet/releases/tag/v2.2.4),
published December 12, 2026 Pacific. Public tags resolve to renderer
`9cd1a39bb897ccf9e04495c75bf890fd65eb5d2d` and launcher
`fd76645a100531db1eb74dafb0db18d9a545b8a1`. Their trees match the qualified
[renderer](https://github.com/blogabe/xplanet-renderer/actions/runs/49038926884)
and [launcher](https://github.com/blogabe/Xplanet/actions/runs/49038898233)
CI inputs. Only provenance and matching manifest rows changed in the
portable packages. Every final executable passed the build-path scan.
Both Windows source recipes rebuilt independently. All seven assets
were downloaded anonymously and matched the published manifests.

| Asset | SHA-256 |
| --- | --- |
| `xplanet-2.2.4-linux-arm64.tar.gz` | `3648d551a68266fa18a05945ecaeb5446f40f3c037548b3111ab44ced8696b3d` |
| `xplanet-2.2.4-linux-x64.tar.gz` | `7a35e90ed19a915a6c0a1debf5a4890c065cd5188983da5c2d8387f4079ef610` |
| `xplanet-2.2.4-macos-x86_64.tar.gz` | `5c7225a49cb93923d07c309cd27befc321c73a02b7154707e1da13364551b37f` |
| `xplanet-2.2.4-source.tar.gz` | `5db65704ac06a59a2d5e7b87f0a8700bf789035f3fcb0b60cd0803be58fd8d3a` |
| `xplanet-2.2.4-windows-arm64.zip` | `96cac6c68195a4c1f34cfc25b12ae921e90e8f75b7af6ee01d553824af7a1ea3` |
| `xplanet-2.2.4-windows-build-source.tar.gz` | `7e1790839d969e826a39eb18097cbca4665f970f1c44854edd5b7214b248cf94` |
| `xplanet-2.2.4-windows-x64.zip` | `5a9fc896035bfd02f8a4fbee6118e69b2264593b043b1b88ff21826ebd0df5b9` |


| Target | Qualification |
| --- | --- |
| macOS Apple silicon | Clean Homebrew candidate install, formula test, real SPK, accent pixels, and live refresh with wallpaper restoration. |
| macOS Intel | Separate no-Homebrew install on Sequoia, stock and real-SPK renders, accent pixels, and live refresh with restoration. |
| Linux ARM64 and x64 | Package inventories, companion maps, real SPK, accent pixels, and Plasma Wayland refresh with restoration. |
| Windows ARM64 and x64 | Native command-line renders, companion maps, real SPK, and explicit size precedence. No managed wallpaper claim. |

The platform support guide, management guide, and example TOML match the
qualified launcher tree in every portable package. Browser-download
Gatekeeper and SmartScreen prompts were not exercised.

## Legacy 1.6 verification reference

The following procedures apply to the C/C++ 1.6 release path, not the Xplanet 2 formulas. The renderer
source checks and the launcher's offline checks do not exercise a Homebrew
install and the signed-in desktop together. This is a **manual, guest-only**
checklist: its install and upgrade steps change the guest's package and desktop
state. Use a disposable macOS VM, a local signed-in user and a clean snapshot.
Do not run it on your working Mac or with personal configuration or credentials.

## Pin the exact inputs

For each case, record the macOS version and build, architecture, `brew --version`,
renderer release tag and full commit, tap commit, and launcher commit. Use the
oldest macOS version and each architecture you plan to advertise as verified,
in addition to the current primary target. Missing guest coverage is a limitation,
not a pass for that platform.

Obtain reviewed clones containing the baseline and candidate commits. The
renderer tag must resolve to the recorded commit (use
`git rev-parse "vVERSION^{commit}"` in the renderer clone). In the tap clone run:

```sh
./scripts/verify-release-asset.sh "$TAP_COMMIT"
```

Save the URL, SHA-256 and result. Require `verified_source=named release download`;
a cached file, a locally repacked archive or GitHub's autogenerated source
archive is not a substitute. Do not replace an already published archive to make
the gate pass.

For an unpublished rehearsal, build a fresh `make dist` archive from the exact
candidate renderer commit and pin its SHA-256 in the private guest tap. Install
it through Homebrew rather than copying a built renderer over the existing keg.
This can test the upgrade and desktop behavior before publication, but does not
substitute for checking the named release asset.

To rehearse without changing public branches, make private bare mirrors of the
reviewed tap and launcher clones **inside the guest**. Set each mirror's
`refs/heads/main` to the case's starting commit and its symbolic `HEAD` to that
branch. For example, after setting the absolute source directories and the full
starting commit IDs:

```sh
case_dir="$(mktemp -d "$HOME/xplanet-release-case.XXXXXXXX")"
git clone --bare -- "$TAP_SOURCE" "$case_dir/tap.git"
git clone --bare -- "$LAUNCHER_SOURCE" "$case_dir/launcher.git"
for origin in "$case_dir/tap.git" "$case_dir/launcher.git"; do
    git --git-dir="$origin" symbolic-ref HEAD refs/heads/main
done
git --git-dir="$case_dir/tap.git" update-ref refs/heads/main "$TAP_START"
git --git-dir="$case_dir/launcher.git" update-ref refs/heads/main "$LAUNCHER_START"
git clone --branch main -- "$case_dir/launcher.git" "$case_dir/install"
export HOMEBREW_NO_AUTO_UPDATE=1
brew tap blogabe/xplanet "$case_dir/tap.git"
```

Stop on any error. Use the real tap identity `blogabe/xplanet`: receipt
provenance is part of the test. Check `git rev-parse HEAD` in the guest launcher
checkout and in `brew --repository blogabe/xplanet` before starting. Keep
`HOMEBREW_NO_AUTO_UPDATE=1` for implicit Homebrew operations; the launcher's
explicit `brew update` must still be able to fetch the private tap mirror.
Move only the private mirrors' branches when staging an upgrade.

Use a fresh Homebrew trust configuration for the candidate launcher. Do not
grant whole-tap trust. Where a rehearsal command needs to load the formula
before the launcher runs (for example, the source fetch below), use
`brew trust --formula blogabe/xplanet/xplanet`. Separately run the candidate's
guided bootstrap from a clean snapshot with neither the tap nor formula trusted,
to verify the build menu loads before install. Check `brew trust` for the
formula entry and no whole-tap entry, then verify a subsequent launcher
`update` with only formula trust. Do not change trust on the host.

When changing the renderer pin, check whether its grid sample cap changed.
Keep the Configurator's renderer diagnostics and tests aligned with the
actual renderer limits.

## Fresh install and visible refresh

1. Start with the candidate tap and launcher refs and no installed Xplanet.
   Grant formula-only trust as above. Run
   `brew fetch --force --build-from-source blogabe/xplanet/xplanet` to check
   the source accepted by Homebrew, then run `./scripts/xplanet.sh install
   --defaults` from the guest launcher checkout in a Terminal. Allow setup to
   finish, but skip optional live data refreshes, login jobs and automatic
   desktop start. Do not preinstall a substitute renderer or helper.
2. Run `brew test blogabe/xplanet/xplanet`. In the installed prefix, confirm
   `bin/xplanet -version` reports the release version and `Frame pipe: 1`, and
   `bin/xplanet-desktop` is present. Compare the installed recipe with the
   committed formula. Record the Homebrew receipt's tap identity, tap commit
   and used options; the exact candidate tap commit is expected for this run:

   ```sh
   prefix="$(brew --prefix --installed blogabe/xplanet/xplanet)"
   git --git-dir="$case_dir/tap.git" show "$TAP_COMMIT:xplanet.rb" > "$case_dir/candidate.rb"
   cmp "$case_dir/candidate.rb" "$prefix/.brew/xplanet.rb"
   /usr/bin/plutil -extract source.tap raw -o - "$prefix/INSTALL_RECEIPT.json"
   /usr/bin/plutil -extract source.tap_git_head raw -o - "$prefix/INSTALL_RECEIPT.json"
   /usr/bin/plutil -extract used_options json -o - "$prefix/INSTALL_RECEIPT.json"
   ```
3. With the fresh stock Earth configuration, add `marker_file=release-gate`
   under its `[earth]` block and create the test marker in the guest checkout.
   Choose coordinates visible in the configured view; the example below is for
   a view that includes the western United States. Reuse the same coordinates
   when changing the label.

   ```sh
   printf '45 -110 "RELEASE GATE A" color=yellow fontsize=42\n' > markers/release-gate
   ./scripts/xplanet.sh start
   ```

   Show the desktop and capture **A** on the Earth frame. Change only the marker
   file while the helper stays running:

   ```sh
   marker="$(mktemp markers/.release-gate.XXXXXXXX)"
   printf '45 -110 "RELEASE GATE B" color=yellow fontsize=42\n' > "$marker"
   mv -f -- "$marker" markers/release-gate
   ```

   Within two refresh intervals (ten minutes), capture **B** in the same Space
   without calling start/restart again. Record UTC capture times and, before
   and after, the helper job PID from
   `launchctl print "gui/$(id -u)/local.xplanet.desktop"`. A `running` job,
   renderer exit status, or the offline package smoke alone is not evidence
   that either frame appeared. If it fails, keep the guest screenshots and
   relevant excerpts of `logs/xplanet-error.log` with the case record.
4. While still running, temporarily point the guest's `map=` at a nonexistent
   file. Confirm the next frame fails in the error log but the last frame
   remains on screen. Restore the map, change the marker to **C**, and capture
   recovery with the same helper PID and no restart. Then
   `./scripts/xplanet.sh stop` must reveal the native wallpaper. Optional
   observation: record what a newly created
   Space shows before activation and after a refresh while active. Do not
   infer coverage of inactive Spaces from this check.

## Upgrade and codec cases

Revert to the clean snapshot for each independent case. Use the same base
Homebrew version and the real matching older launcher/tap commits. Verify that
each baseline is an ancestor of its candidate before moving the two mirrors'
main refs to the candidate commits; then use the actual launcher's `update`
command, not a manually copied binary.

- **Ordinary upgrade:** Install the baseline formula and configure its launcher.
  Where supported, start the old display. Temporarily keep an unmistakable
  pre-upgrade marker, then replace it with a different one before updating.
  Advance both private mirrors. Run `./scripts/xplanet.sh update`, record its
  exit/output, launcher and tap commits, installed renderer features and
  updated receipt. Prove a new visible frame on the candidate using the
  marker sequence above and verify it continues refreshing. Exercise the
  shipped baseline entry point; it cannot run code that only exists in the
  candidate before it updates.
- **Applied scene:** Run `python3 tests/homebrew_scene_update.py --help` on a
  disposable Apple-silicon Mac, then run it with the final source archive. It
  updates the published pair with a scene applied, and covers the published
  launcher's refusal, a failed build, a cancelled build, and rollback.
- **Retired PNG opt-out:** Start from the 1.4.0 tap merge `ac20a2e`
  (resolve and record the full commit) and a corresponding pre-fileless
  launcher. Install with
  `brew install --build-from-source blogabe/xplanet/xplanet --without-libpng --without-giflib`
  after pinning that tap; verify both flags in its real receipt. On the next
  deployment, first verify the migration handling or the documented recovery.
  A supported migration must explain the required PNG change before leaving
  an unusable launcher, preserve the unrelated GIF opt-out, and finish with
  an installed pair that actually displays a new frame. Do not hand-edit the
  receipt, Git checkout or binaries to turn a failure into a pass.
- **Reviewed scene:** On a previous desktop-capable version, select a saved
  scene bound to the baseline renderer, start it and record the exact selector
  and helper PID. Stage a release that replaces that renderer. Run the public
  update path and record what is blocked before mutation. Verify that the
  launcher commit, installed receipt, renderer hash, selection and live helper
  PID did not change. Preserve the selected scene unless the user approves a fresh review; after following the published
  recovery/review path, verify the newly reviewed scene produces a visible
  frame. Do not silently fall back to stock or edit the stored renderer hash.
  If no older desktop-capable package can exercise this case, record it as
  unverified; the 1.4.0 package does not supply a fileless helper.
- **JPEG opt-out:** Fresh-install from the candidate with
  `./scripts/xplanet.sh install --without-jpeg-turbo`. The real
  `brew test blogabe/xplanet/xplanet` must still exercise the PNG transport.
  A config with required JPEG inputs must be rejected clearly before a
  managed start; then use the included monthly PNG day map and a PNG or
  supported TIFF night map (no JPEG cloud layer) and prove visible A/B refresh.
  Record both outcomes rather than treating the PNG smoke as stock support.

Keep a pass/fail/blocked record per case with the exact input commits, receipt,
exit results, and visible-frame evidence. A skipped, failed, or unverified
required case does not pass the release gate. Source-only or headless results
can be recorded separately.
