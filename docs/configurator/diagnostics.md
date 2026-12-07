# Configurator diagnostics

**Validate** uses the selected renderer to check camera, document and
asset references. It is not a rendered preview. **Preview** shows the
last successful PNG until a new render succeeds. See the
[editor guide](declarative-scenes.md) for bounds and asset roots.

<a id="renderer-support-outside-the-studio"></a>

## Renderer support outside the editor

From the checkout, explicitly capture the renderer selected for the next desktop
start (immutable scene selection wins, otherwise the trusted legacy xp.def):

```sh
./scripts/xplanet.sh diagnostics
./scripts/xplanet.sh diagnostics --show
# Before setup, or to inspect another local executable deliberately:
./scripts/xplanet.sh diagnostics --renderer /absolute/path/to/xplanet
```

Without desktop configuration, the default command identifies its PATH choice
explicitly. An invalid selector/configuration does not silently fall back. An
explicit `--renderer` inspects that choice, not necessarily the desktop choice.
Custom configuration resolution uses the same trusted shell definitions as start; this is not an
arbitrary-config import tool. This diagnostic needs the existing compatible Python
selection, but does not need Textual or its prepared environment. It installs nothing.

The version child receives only finite-output arguments and a private temporary
HOME/configuration/workspace. Its wait budget is five seconds; owned process cleanup
and bounded output draining can add time. A pipe still held by a detached child
is annotated and closed on the parent side after two seconds of draining; the
escaped child is not signaled and such an incomplete version report stays unknown. Binary identity reads (up to 512 MiB) and
filesystem operations are not hard wall-clock guarantees. A selected executable is
trusted local code: this is not a sandbox for untrusted programs. No provider fetch,
service operation or desktop activation is requested.

The bounded combined stdout/stderr excerpt, UTC, resolved path, identity, exit and
recognized support list are atomically saved in the private owner-only file
`.state/configurator/binary-evidence.json`. It holds one last completed probe, even
when that probe failed; it is not a success log. Controls are escaped on display;
non-UTF-8 bytes are represented with replacement characters. Truncation is explicit.
Review local paths before sharing. Concurrent completed probes replace the cache
atomically; they cannot leave a partially written report.

`--show` reads the cache without executing Xplanet and compares its recorded file
metadata against the currently resolved choice. A different/replaced executable
makes this evidence stale; metadata equality is not a fresh byte audit or proof of
running-process identity. Full explicit probes verify stable executable bytes across
the attempt. Exit 0 means recognized support (and matching metadata for `--show`),
1 means inconclusive/stale support, and 2 means resolution, storage or inspection
failure. A missing cache is unknown. No failure is interpreted as unsupported.

Management displays only the last recorded outcome/time, explicitly unverified for
next start/running; it does not source xp.def, hash executables or invoke Python to
populate that line. Use the explicit diagnostic to revalidate. Normal startup and
source health remain independent of this probe.
