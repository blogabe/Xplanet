# Review a proposed scene locally

Use a TOML or JSON file from another author as a proposal, not as a command.
The review compares it to an existing source scene and asks the selected
Rust renderer to validate the candidate. It does not render, activate
wallpaper, run hooks, contact a model, or fetch anything.

```sh
./scripts/xplanet.sh config --review-scene current.scene.toml \
  --candidate proposed.scene.toml --renderer /path/to/xplanet2
```

The report shows changed fields by JSON Pointer and includes SHA-256
identities for the reviewed files. Inserted, removed, and replaced values
are displayed as JSON. Use `--json` for a read-only structured report.
Both inputs are bounded UTF-8 files in the same format. Invalid or ambiguous input has no
approvable diff. If the diff is too large to show in full, split the
proposal into smaller changes before saving.

Candidate asset paths are resolved next to **the source scene**, not
next to the proposal file. The validator reads the referenced assets;
this is not a file-access sandbox. Use a trusted renderer and a scene
directory you intend it to inspect.

To keep a valid, completely reviewed proposal as a new file, add
`--save-copy revised.scene.toml` (or a JSON filename for a JSON proposal). It requires an interactive terminal and an
explicit **yes** after the report. It checks both input snapshots again,
reruns validation and exclusively creates the chosen filename beside the
source scene. It refuses to overwrite an existing file or symlink. It
never changes the source, active scene, launcher jobs, or desktop.

This is the local review and approval step, not an AI authoring service.
The command does not generate the proposal or upload your scene.
