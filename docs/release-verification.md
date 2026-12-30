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
   intact. Keep that release's downloads and tap path available. On a disposable
   Mac, run `tests/homebrew_scene_update.py` with the final source archive: it
   updates the published pair with a scene applied, and covers a failed build, a
   cancelled build and rollback. An unpublished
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
   backing scale. In a checkout without `config/xplanet.toml` or
   `config/launcher.toml`, confirm that `start` and `render` stop with one
   message that says how to set up, and change nothing. Verify rollback to the
   previous 2.x release from a separate, configured checkout.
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

#### Archived records

Each link opens the record at a fixed commit, with its commit pins, checksums,
tested platforms and limits. Those records do not change.

- [2.2.4](https://github.com/blogabe/Xplanet/blob/8d3016d630ea62fd6d0a084244063b4283a5b438/docs/release-verification.md#published-224)
- [2.2.3](https://github.com/blogabe/Xplanet/blob/8d3016d630ea62fd6d0a084244063b4283a5b438/docs/release-verification.md#published-223)
- [Configurator stabilization check, 7 December 2026](https://github.com/blogabe/Xplanet/blob/8d3016d630ea62fd6d0a084244063b4283a5b438/docs/release-verification.md#configurator-stabilization-check-2026-12-07)
- [2.2.2](https://github.com/blogabe/Xplanet/blob/8d3016d630ea62fd6d0a084244063b4283a5b438/docs/release-verification.md#published-222)
- [2.2.1](https://github.com/blogabe/Xplanet/blob/8d3016d630ea62fd6d0a084244063b4283a5b438/docs/release-verification.md#published-221)
- [2.1.0, 2.1.5 and 2.2.0](https://github.com/blogabe/Xplanet/blob/8d3016d630ea62fd6d0a084244063b4283a5b438/docs/release-verification.md#published-21x-and-220)
- [2.0.2](https://github.com/blogabe/Xplanet/blob/8d3016d630ea62fd6d0a084244063b4283a5b438/docs/release-verification.md#published-202-identity)
- [2.0.2 rehearsal, not the published package](https://github.com/blogabe/Xplanet/blob/8d3016d630ea62fd6d0a084244063b4283a5b438/docs/release-verification.md#historical-rehearsal-not-the-published-package)
- [2.0.1 and 1.6.2 installed pairs, timed desktop check](https://github.com/blogabe/Xplanet/blob/8d3016d630ea62fd6d0a084244063b4283a5b438/docs/release-verification.md#qualification-record)
- [C/C++ 1.6 manual checklist, with install, refresh and upgrade cases](https://github.com/blogabe/Xplanet/blob/8d3016d630ea62fd6d0a084244063b4283a5b438/docs/release-verification.md#legacy-16-verification-reference)

When adding the record of a new release, link the one it replaces here at a
fixed commit.
