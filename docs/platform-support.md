# Platform support in Xplanet 2

Xplanet 2 provides native renderer builds on all six targets. The launcher
has three support levels: managed on macOS, portable with optional
Wayland wallpaper on Linux, and render-only on Windows.

| Component | macOS: Apple silicon + Intel | Linux: x64 + ARM64 | Windows: x64 + ARM64 |
|---|---|---|---|
| **Renderer** | Native `xplanet2` | Native `xplanet2` | Native `xplanet2.exe` |
| **Launcher / setup** | Full `xp` workflow. Apple silicon: Homebrew and `xp update` from a Git checkout. Intel: no-Brew archive, upgraded side by side. | `xp render`, `preview`, and portable setup. No Homebrew or macOS lifecycle commands. | No native `xp` workflow. Invoke the renderer from PowerShell. |
| **Desktop / wallpaper** | Managed start, restart, stop, and refresh via the macOS presenter. On Intel, use the no-Homebrew Sequoia archive. See the qualification record for measured results and Gatekeeper coverage. | [Opt-in foreground Wayland loop](../presenters/linux/README.md) on one display. See the Linux wallpaper support table below. No X11 fallback. | No managed wallpaper. The Windows helper is a prototype, not part of the supported install. |
| **Automation** | Optional launchd jobs for wallpaper and selected feeds or map refreshes. | No Xplanet login service. The foreground wallpaper loop refreshes while it runs; schedule feeds separately with cron or systemd. | No scheduled jobs supplied or registered. |
| **TotalMarker** | Integrated manual and scheduled refresh with Python 3.11+. | Standalone Python 3.11+ refresh and health checks. Aurora overlay works on its own; compositing a night map needs Pillow. | Code is bundled, but native setup and feed automation aren’t qualified. Existing marker and arc files can still be rendered. |
| **Configurator** | TOML editing, validation, preview, and replay/export. Review and Apply selects the scene for the next managed start or restart. | Use the editor and preview/export separately from wallpaper. **Apply doesn’t switch the running Wayland scene**; restart the foreground loop with the saved TOML. | No qualified native Configurator workflow. The renderer still accepts TOML scenes. |

The complete portable archives include the seasonal maps and companion
textures. All six renderer builds include CSPICE; you supply the kernels.
Standalone 8K file output does not extend the wallpaper helper’s limits.

The opt-in [meteor shower overlay](meteor-showers.md) refreshes on live
custom Earth scenes in macOS one-shot desktop sessions and in the Wayland
foreground loop. Standalone renders use separately generated overlays;
this does not add Windows feed automation.

## Linux wallpaper support

Xplanet 2.2.5 was tested on these desktops in virtual machines. On each one
the original wallpaper came back after a normal stop and after a crash.
Versions not listed have not been tested.

| Desktop | Tested with 2.2.5 | Full checks | Shorter checks |
|---|---|---|---|
| KDE Plasma | Plasma 6.3.6 on Debian 13.8 | ARM64 | x64: start and stop only |
| GNOME | GNOME 51 on Ubuntu 26.10 | ARM64 | x64 |
| Hyprland | Hyprland 0.56.2 with hyprpaper 0.8.4 on Ubuntu 26.10 | ARM64 | x64 |
| Omarchy | Omarchy 4.6.3 with Hyprland 0.57.2 | x64 | None; ARM64 not tested |
| Sway | Sway 1.12 with swaybg 1.2.2 on Ubuntu 26.10 | ARM64 | x64 |
| Niri | Not yet tested | None | None |

The full checks cover refresh, stop, crash recovery, failed renders, a second
launcher, and login or lock changes. The shorter checks cover refresh, stop,
and crash recovery. Plasma on x64 is the exception: only starting, and
restoring the wallpaper after SIGTERM and Ctrl-C, were tested there. The
[2.2.5 record](release-verification.md#published-225) lists what was not
tested on each desktop.

Other Wayland desktops and X11 are not supported by this route.
See the [Linux wallpaper guide](../presenters/linux/README.md) for
dependencies, limits, and recovery.

[Portable install](portable-install.md) · [Wayland limits](../presenters/linux/README.md) · [TotalMarker](totalmarker-standalone.md) · [Configurator](configurator/user-guide.md) · [Release qualification](release-verification.md)
