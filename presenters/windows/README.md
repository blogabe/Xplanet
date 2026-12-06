# Windows desktop presenter feasibility

This is a read-only probe, **not** an enabled Windows presenter. It uses
Microsoft's documented [IDesktopWallpaper
interface](https://learn.microsoft.com/windows/win32/api/shobjidl_core/nn-shobjidl_core-idesktopwallpaper).
It reports whether each enumerated monitor is currently attached, its
wallpaper API rectangle dimensions, whether a wallpaper path is present,
and the aggregate wallpaper state flags. It does not print monitor device
IDs or filesystem paths and never calls SetWallpaper, Enable, SetPosition
or any slideshow setter.

Build with a Windows SDK-capable C++17 toolchain, for example at a Visual
Studio developer prompt:

```powershell
cl /nologo /EHsc /W4 /WX /std:c++17 wallpaper_probe.cpp ole32.lib uuid.lib /Fe:xplanet-windows-wallpaper-probe.exe
.\xplanet-windows-wallpaper-probe.exe --probe
```

The first native verification belongs in a disposable interactive
Windows x64 guest. Repeat with mixed DPI, portrait, a disabled display and
a theme/slideshow. Compare reported rectangles with the monitors' real
backing pixels; a successful API read or a cross-build does not prove
native display geometry or the currently visible wallpaper.

For the [write-capable prototype](WALLPAPER-APPLY.md), opt in explicitly, select only verified
attached monitor IDs, and stage complete validated PNGs atomically into a
private cache before calling the [documented
setter](https://learn.microsoft.com/windows/win32/api/shobjidl_core/nf-shobjidl_core-idesktopwallpaper-setwallpaper).
Retain original paths/settings for rollback. Account for disconnected
monitor records too when reading wallpaper references; if a reference
cannot be verified, do not delete its candidate. A set can take effect
only on some monitors: retain original and candidate files until readback,
and cap the pending generations and bytes by refusing a new attempt when
that budget cannot be reclaimed reliably. Do not use the all-monitors
null parameter or attempt to replace a configured slideshow without
explicit opt-in. No Explorer WorkerW or private desktop-layer hooks are
required for this file-backed route, and this probe makes no changes to
the Windows session.
