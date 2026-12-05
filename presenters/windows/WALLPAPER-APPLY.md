# Windows file-backed wallpaper candidate

This is separate from the read-only geometry probe. It is not installed,
enabled, or called by the launcher. It uses Windows Imaging Component and
the documented IDesktopWallpaper interface, not Explorer WorkerW windows,
registry edits, elevation, or a scheduled service. Its only setter is
SetWallpaper with a non-null, exact, currently attached monitor device ID.

## Build and offline checks

A compatible x64 Windows SDK toolchain can build it with:

```powershell
cl /nologo /EHsc /W4 /WX /std:c++17 wallpaper_apply.cpp ole32.lib uuid.lib windowscodecs.lib advapi32.lib user32.lib /Fe:xplanet-windows-wallpaper-apply.exe
```

Host-side `tests/check-apply.sh` tests the portable transaction, CLI parsing,
PNG envelope, and receipt format without running any Windows binary. An
optional absolute real PNG path additionally exercises the envelope.

## Dry run and native gate

The `--apply` and `--restore` commands are dry runs unless the caller adds
`--commit`. Dry run validates syntax, absolute local-drive paths, and the
frame's PNG envelope, with no desktop COM, cache creation, or writes. It is
not a promise that the monitor exists or that WIC can decode its pixels.
The separate `--list-monitors` is a read-only inspection in a local,
non-elevated interactive Windows desktop and prints the exact attached IDs.

The native apply form needs `--monitor DEVICE --cache C:\private\cache
--frame C:\path\frame.png`; restore omits the frame. For a future guest
trial, choose a new dedicated private cache path in an existing local
user directory. Do not share it between monitors, sessions, or tools.
Avoid an external program setting a managed cache image as wallpaper.
Never run this as an administrator, in a service, or against the host's
working desktop as part of CI.

**Native writes are disabled in this candidate.** A Windows 11 x64 guest
in Spotlight mode reported the same COM enabled status and populated image
path that the old preflight accepted for a static desktop. The documented
[Cloud Data Store reader](https://learn.microsoft.com/en-us/windows/apps/develop/settings/readclouddatasettings-exe)
returned no wallpaper-mode data on that guest, so it cannot supply positive
Picture evidence there. Apply and restore with `--commit` refuse an unknown
or non-Picture mode before opening the cache or calling the setter. A
positive mode detector and native apply/restore qualification are still
required. The read-only probe and dry run are unaffected.

## Last-good and restore behavior

- The cache is created with a protected user/System/Administrators ACL. It
  must remain app-owned. Noncanonical paths, reparse points, unreadable
  references and unowned caches result in refusal. The two managed PNG
  slots are private and capped at 64 MiB each; at most one frame staging
  file of the same limit and a small receipt staging file can also exist.
  A cache lock serializes supported writers.
- The original wallpaper file is never overwritten, copied, or moved.
  Restore requests the exact saved original path. If that source is no
  longer readable, the adapter leaves the current wallpaper alone.
- Stage only an image not referenced by any monitor; checks include file
  identity, not just spelling. Persist a checksummed write-ahead receipt
  before the setter. Check the session and wallpaper references again
  immediately before it. Only the chosen monitor changes; read back the
  result and confirm the other monitored references have not changed
  before confirming success. The old slot remains in place on failure.
- If a setter fails or its effect is uncertain, keep the pending receipt
  and both files. A later call can finalize a result already visible in
  COM readback, or retry the **same** staged frame (or same pending
  restore). If the live state or another monitor has changed unexpectedly,
  refuse rather than guessing or reclaiming a potentially live file.
- Restore does not delete the cache. Later cleanup must verify that none
  of the managed assets is still used. Do not use an old cache receipt to
  overwrite a wallpaper a person set manually outside Xplanet.

Read-only COM discovery passed on one 800 × 600 Windows 11 x64 test
display. The setter and native restore have not been exercised. After a
positive Picture-mode detector is qualified, exercise commit/restore only
in a disposable Windows x64 guest:
normal picture versus a slideshow and a disabled background; two attached
monitors and one detached wallpaper record; mixed DPI; unchanged companion
wallpaper; locked/unreadable and aliased cache files; malformed WIC input;
and an interrupted publication. Verify visuals separately from COM
readback. Windows can transform or cache installed wallpaper paths; if an
ordinary set cannot be confirmed by identical path or file identity, the
current implementation intentionally leaves the operation pending.

- [Microsoft: SetWallpaper](https://learn.microsoft.com/windows/win32/api/shobjidl_core/nf-shobjidl_core-idesktopwallpaper-setwallpaper)
- [Microsoft: GetWallpaper](https://learn.microsoft.com/windows/win32/api/shobjidl_core/nf-shobjidl_core-idesktopwallpaper-getwallpaper)
- [Microsoft: monitor enumeration](https://learn.microsoft.com/windows/win32/api/shobjidl_core/nf-shobjidl_core-idesktopwallpaper-getmonitordevicepathcount)
