# Platform support in Xplanet 2

Xplanet 2 provides native renderer builds on all six targets. The launcher
has three support levels: managed on macOS, portable with optional
Plasma wallpaper on Linux, and render-only on Windows.

| Component | macOS: Apple silicon + Intel | Linux: x64 + ARM64 | Windows: x64 + ARM64 |
|---|---|---|---|
| **Renderer** | Native `xplanet2` | Native `xplanet2` | Native `xplanet2.exe` |
| **Launcher / setup** | Full `xp` workflow. Apple silicon: Homebrew and `xp update` from a Git checkout. Intel: no-Brew archive, upgraded side by side. | `xp render`, `preview`, and portable setup. No Homebrew or macOS lifecycle commands. | No native `xp` workflow. Invoke the renderer from PowerShell. |
| **Desktop / wallpaper** | Managed start, restart, stop, and refresh via the macOS presenter. On Intel, use the no-Homebrew Sequoia archive. See the qualification record for measured results and Gatekeeper coverage. | Opt-in foreground loop on **one KDE Plasma Wayland display**. See the qualification record for the tested Debian builds. GNOME and X11 aren't supported. A separate [Hyprland trial](../presenters/linux/HYPRLAND-WAYLAND.md) awaits native qualification. | No managed wallpaper. The Windows helper is a prototype, not part of the supported install. |
| **Automation** | Optional launchd jobs for wallpaper and selected feeds or map refreshes. | No Xplanet login service. The foreground wallpaper loop refreshes while it runs; schedule feeds separately with cron or systemd. | No scheduled jobs supplied or registered. |
| **TotalMarker** | Integrated manual and scheduled refresh with Python 3.11+. | Standalone Python 3.11+ refresh and health checks. Aurora overlay works on its own; compositing a night map needs Pillow. | Code is bundled, but native setup and feed automation aren’t qualified. Existing marker and arc files can still be rendered. |
| **Configurator** | TOML editing, validation, preview, and replay/export. Review and Apply selects the scene for the next managed start or restart. | Use the editor and preview/export separately from wallpaper. **Apply doesn’t switch the running Plasma scene**; restart the foreground loop with the saved TOML. | No qualified native Configurator workflow. The renderer still accepts TOML scenes. |

The complete portable archives include the seasonal maps and companion
textures. All six renderer builds include CSPICE; you supply the kernels.
Standalone 8K file output does not extend the wallpaper helper’s limits.

The opt-in [meteor shower overlay](meteor-showers.md) refreshes on live
custom Earth scenes in macOS one-shot desktop sessions and in the Plasma
foreground loop. Standalone renders use separately generated overlays;
this does not add Windows feed automation.

[Portable install](portable-install.md) · [Plasma limits](../presenters/linux/PLASMA-WAYLAND.md) · [TotalMarker](totalmarker-standalone.md) · [Configurator](configurator/user-guide.md) · [Release qualification](release-verification.md)
