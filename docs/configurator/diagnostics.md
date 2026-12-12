# Configurator diagnostics

**Validate** uses the selected renderer to check camera, document, and
asset references. It is not a rendered preview. **Preview** shows the
last successful PNG until a new render succeeds. See the
[editor guide](declarative-scenes.md) for bounds and asset roots.

<a id="renderer-support-outside-the-studio"></a>

## Renderer support outside the editor

Run this from the checkout:

```sh
./scripts/xplanet.sh diagnostics
./scripts/xplanet.sh diagnostics --verbose
./scripts/xplanet.sh diagnostics --renderer /absolute/path/to/xplanet2
```

The default report resolves the renderer and scene that the next start would
use, compares it with the executable on PATH, and reports what the scene
validator and advertised desktop capabilities establish. This is read-only
and does not identify a running process. It does not render a frame, run a
provider refresh, activate the desktop, or install anything. Reactivity,
legacy scene resources, and Plasma's explicit foreground arguments may need
a separate platform check. An invalid desktop selection is not replaced
with a PATH fallback. With no desktop config, PATH is marked as a fallback;
`--renderer` tests only the explicit choice.

A missing marker or arc is an input issue, not evidence of unsupported
renderer features. For known generated overlays, check whether TotalMarker
has published the file or remove the reference if the overlay is disabled.
On 2.2.2, a direct render can skip a missing arc even though scene validation
blocks desktop start. Diagnostics does not change the scene or run refresh.

The probe passes only `-version` to the trusted local executable using a
private temporary HOME and workspace. Version and presenter probes have a
five-second wait budget and scene validation has fifteen seconds; owned
process cleanup and bounded output draining can add time. This is not a
sandbox for untrusted executable or legacy shell configuration. The
existing compatible Python selection is required, but Textual is not.

`--verbose` includes the resolved path, file identity, UTC, and bounded raw
version evidence. Review local paths before sharing. To explicitly record
evidence and read it later:

```sh
./scripts/xplanet.sh diagnostics --save
./scripts/xplanet.sh diagnostics --show --verbose
```

Only `--save` writes the private owner-only
`.state/configurator/binary-evidence.json`. The management menu asks before
doing this. It records the last completed version probe, not a success
log. `--show` never executes a renderer or resolves desktop policy. With
`--renderer` it can compare saved metadata with that explicit choice;
without it, the evidence is historical. A match is not a fresh byte audit.

Exit 0 means the version report was recognized and no definite scene or
desktop failure was found, or the requested saved evidence was usable.
Untested conditions such as live rendering can still appear in the report.
Exit 1 means the report was inconclusive or stale, or an input or desktop
requirement failed. Exit 2 means resolution, storage, or inspection failed.
