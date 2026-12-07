# Legacy launcher scene selection

Save, selection and restart are separate actions. **Apply selects a reviewed,
immutable named-scene revision for the next desktop start/restart.** It never
starts/stops a renderer, registers jobs, refreshes providers or replaces personal
`xp.def`/`xp.conf`. An already running display remains unchanged. `start` stays
idempotent; explicitly restart when ready to replace a running display.

## Review, export and select

For Xplanet 2, use the [TOML review and selection guide](declarative-scenes.md#select-a-toml-scene-for-the-desktop). The commands below are for existing legacy 1.6.2 launcher checkouts only.

These compatibility operations work without Textual or a TTY through the selected Python 3.11+:

```sh
./scripts/xplanet.sh config --export-handoff /absolute/new-review-directory \
  --view /absolute/checkout/config/scenes/lunar.conf \
  --renderer /absolute/path/to/xplanet --geometry 1920x1080
./scripts/xplanet.sh setup --check-handoff /absolute/new-review-directory
./scripts/xplanet.sh config --show-selection
./scripts/xplanet.sh config --apply-handoff /absolute/new-review-directory \
  --expect-selected legacy
```

For an existing selection, use the exact current revision ID instead of `legacy`.
A wrong/missing expectation refuses the change. These commands install nothing;
`setup --check-handoff` returns before normal setup or custom configuration execution. Restart is
an independent management/CLI action, with its existing broad Stop contract.

## Ownership and defaults

`config/desktop.scene` is a small literal versioned revision reference.
`.state/xplanet/scenes/<revision-id>/` contains private native/captured files,
a native XML `deployment.plist`, literal `desktop.args` and `checks.tsv`.
The revision ID hashes the manifest, which binds arguments and resource checks.
Tool-managed revisions are never edited or overwritten; old revisions are retained.
They remain ordinary user-owned files, not filesystem-enforced immutable objects.
No automatic retention cleanup, symlink selection or shell evaluation is used.

No selector means the existing custom desktop path, including monthly-map
catch-up. An invalid selector or damaged selected revision fails clearly; it never
silently falls back. The scene-aware desktop path remains zsh-only, using native
`plutil`, `stat` and `shasum`. It passes literal argv and does not source generated
scene definitions. Lifecycle never needs the configurator's Python environment.
Selected rendering uses the revision as its working directory so checkout files
cannot shadow frozen relative resources. The launcher adds a fixed private
`-tmpdir` at `.state/xplanet/desktop-tmp`, outside the revision; linked scratch
directories are refused. Operational temporary output is not scene configuration.
Existing personal custom definitions retain their intentional shell semantics,
including existing Stop/process-name discovery; Apply itself never executes them.

The reviewed local executable and explicit geometry belong to this deployment;
saved foreign executable choices are not adopted. Moving the checkout or changing
the renderer/resources requires fresh review. No automatic monitor detection or
reinterpretation of a scene's camera occurs. A preview at any dimensions does not
certify another aspect ratio. `preview`/`render` legacy CLI commands remain separate
from the selected-scene desktop workflow.

Library edits do not change a selected revision. Captured observations remain
frozen; Now advances geometry, not the captured data. Fixed UTC uses `-timewarp 0`.
Monthly jobs keep their existing custom configuration purpose and do not rotate a selected
seasonal map. Producer schedules/state are not changed or rolled back.

## Integrity and resource limits

Export/check binds source identities, selected asset hashes, local renderer and
opaque custom configuration baseline hashes, including absence. Definitions are known literal
data, never sourced by review. Changed source identity, even metadata-only changes,
invalidates an unapplied review. Setup-created baselines require re-export afterward.

Apply rechecks the review, freezes native/captured bytes and changes only the
selector. Subsequent validation uses the frozen revision, not editable library
sources or custom configuration baseline hashes. Selected bundled assets remain hash-bound
references, avoiding another large copy. Startup verifies manifest/argument/native/
asset/renderer bytes with bounded reads before constructing the command.

Stock texture lookups are disclosed as unresolved; incidental-body textures, fonts
and compiled resources are not comprehensively bound. Hashes do not certify image
decoding, executable identity as Xplanet, desktop capability or astronomical
accuracy. This is local path-bound integrity, not authenticated scene sharing or
protection against a hostile same-user process continuously rewriting files.
Hashing bounded large assets can take time. Bundles/revisions can contain local
paths and frozen observation metadata; review before sharing. Nothing is uploaded.

## Restore and failures

Within the dialog, **Review previous selection** then **Confirm previous selection**
restores only the preceding reference, and only if the current selector still
matches the completed change. It does not restore assets, custom configuration files, schedules
or producer state. A prior revision must still validate. This single undo receipt
lasts for the dialog session; there is no automatic crash-replay journal.

Outside that session, explicitly select a retained revision or return to legacy:

```sh
./scripts/xplanet.sh config --select-revision PREVIOUS_ID --expect-selected CURRENT_ID
./scripts/xplanet.sh config --use-legacy --expect-selected CURRENT_ID
```

Selection changes use a cooperative lock and identity checks. Existing locks are
not discarded. A failed pre-publication change preserves the previous selector;
changed temporary material is retained. Revisions staged before a later failure
remain unselected for inspection, never force-deleted. An uncertain publication
returns a distinct error (CLI exit 5): inspect the selector before retrying. No
automatic rollback can overwrite a newer choice. Invalid selector repair requires
manual inspection; no force/bypass option is provided.

A failed later start/restart does not undo a selection automatically. Restore a
known reference deliberately after diagnosis. Custom configuration files and last-good producer
outputs are never part of this recovery operation.

## Validation scope

Fixture tests cover immutable snapshots, no-op/repeated selection, old/new revision
restoration, concurrent edits, symlinks, corrupted files, pending material, locks,
write/interrupt boundaries and uncertain outcomes. Native zsh tests construct args
without Python or live services; finite isolated renders exercise those arguments.
These checks are not host deployment or proof of actual selected-scene launchd activation,
login/reboot or a fresh installation. Earlier isolated UTM smoke tests covered
specific revisions/workflows; they do not validate every subsequent branch change.

## Inspect the next selected scene

`xplanet.sh config --show-selection` inspects the legacy next-start
selection, not the running desktop. Without a selector it reports the
custom configuration default. Invalid selections are reported as errors
rather than treated as the custom configuration.

The existing `--use-legacy` switch and `legacy` expected-selection token retain
their compatibility spellings; they refer to the custom `xp.def`/`xp.conf`
configuration, not an unsupported mode. Older directory-save formats are still
described as legacy formats where that distinction is relevant.
