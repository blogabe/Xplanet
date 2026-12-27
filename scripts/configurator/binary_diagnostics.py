"""Explicit renderer support evidence; no Textual, providers or service operations."""

import argparse, asyncio, json, os, stat, sys, tempfile
from dataclasses import asdict
from pathlib import Path
from .resources import (
    Capabilities,
    BoundedLog,
    binary_signature,
    capabilities,
    capabilities_v1,
    safe,
    renderer_environment,
)

CACHE = Path(".state/configurator/binary-evidence.json")
LIMIT = 256 * 1024


def location(root, create=False):
    root = Path(root).resolve()
    for part in (root / ".state", root / ".state/configurator"):
        if not create and not part.exists() and not part.is_symlink():
            raise FileNotFoundError(part)
        if create:
            try:
                part.mkdir(mode=0o700)
            except FileExistsError:
                pass
        if part.is_symlink() or not part.is_dir() or part.resolve() != part:
            raise ValueError("Diagnostic state directory is absent or linked.")
    return root / CACHE


def store(root, report):
    path = location(root, True)
    if path.is_symlink() or path.exists() and not path.is_file():
        raise ValueError("Diagnostic evidence destination is not a regular file.")
    data = asdict(report)
    data["renderer"] = str(report.renderer)
    data = {"schema": 1, "report": data}
    raw = json.dumps(data, ensure_ascii=True).encode()
    if len(raw) > LIMIT:
        raise ValueError("Diagnostic evidence exceeds its bound.")
    fd, name = tempfile.mkstemp(prefix=".binary-evidence-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def load(root):
    path = location(root)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > LIMIT:
            raise ValueError("Diagnostic evidence is not a bounded regular file.")
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("Diagnostic evidence exceeds its bound.")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise ValueError("Unknown diagnostic evidence format.")
    row = data["report"]
    if not isinstance(row, dict) or set(row) != {
        "renderer",
        "binary_identity",
        "status",
        "features",
        "raw",
        "log_bytes",
        "completed_utc",
        "exit_code",
        "truncated",
    }:
        raise ValueError("Invalid diagnostic evidence fields.")
    if not isinstance(row["renderer"], str) or not Path(row["renderer"]).is_absolute():
        raise ValueError("Invalid diagnostic executable.")
    if (
        not isinstance(row["binary_identity"], list)
        or len(row["binary_identity"]) != 5
        or any(type(v) is not int for v in row["binary_identity"])
    ):
        raise ValueError("Invalid diagnostic identity.")
    for key in ("status", "raw", "completed_utc"):
        if not isinstance(row[key], str):
            raise ValueError("Invalid diagnostic text.")
    if not isinstance(row["features"], list) or any(
        not isinstance(v, str) or len(v) > 200 or any(not c.isprintable() for c in v)
        for v in row["features"]
    ):
        raise ValueError("Invalid diagnostic support list.")
    if (
        type(row["log_bytes"]) is not int
        or row["log_bytes"] < 0
        or type(row["truncated"]) is not bool
        or row["exit_code"] is not None
        and type(row["exit_code"]) is not int
    ):
        raise ValueError("Invalid diagnostic result.")
    row["renderer"] = Path(row["renderer"])
    row["binary_identity"] = tuple(row["binary_identity"])
    row["features"] = tuple(row["features"])
    return Capabilities(**row)


def cached(root):
    try:
        return load(root)
    except (OSError, ValueError, KeyError, TypeError, UnicodeError, RecursionError):
        return None


async def inspect(executable, arguments, timeout=5, *, separate_stdout=False):
    """Run trusted local inspection in scratch with the existing cleanup rules."""
    from .workspace import Workspace

    log = BoundedLog()
    output = BoundedLog() if separate_stdout else None
    code = None
    workspace = Workspace()
    try:
        with tempfile.TemporaryDirectory(prefix="xplanet-diagnostics-") as folder:
            env = renderer_environment(
                {
                    **os.environ,
                    "HOME": folder,
                    "TMPDIR": folder,
                    "XDG_CACHE_HOME": folder,
                    "PYTHONDONTWRITEBYTECODE": "1",
                }
            )
            try:
                code = await workspace._run_child(
                    [str(executable), *arguments], Path(folder), env, log, timeout, stdout=output
                )
            except (OSError, asyncio.TimeoutError) as exc:
                log.feed(("\nProbe runtime error: " + (str(exc) or type(exc).__name__)).encode())
    finally:
        workspace.close()
    return code, log, output


async def probe(renderer, timeout=5, *, machine_only=False):
    binary = Path(renderer).expanduser().resolve(strict=True)
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError("Renderer must be an executable regular file.")
    stamp, digest = binary_signature(binary)
    code, log, output = await inspect(binary, ["--capabilities"], timeout, separate_stdout=True)
    raw, _, truncated = output.excerpt()
    if (
        code == 0
        and not truncated
        and capabilities_v1(raw) is not None
        and "inherited output pipe remained open" not in log.ending()
    ):
        return capabilities(binary, stamp, output, code, expected_hash=digest)
    # Scene requirements need genuine machine evidence. Legacy version
    # fallback can identify a binary and its codecs, but cannot distinguish
    # an unsupported scene field from a transient capabilities failure.
    if machine_only:
        return None
    code, log, _ = await inspect(binary, ["--version"], timeout)
    result = capabilities(binary, stamp, log, code, expected_hash=digest)
    # Classic Xplanet may implement only the historical single-dash spelling.
    if result.status == "runtime/probe failure (support unknown)" and code is not None:
        legacy_code, legacy_log, _ = await inspect(binary, ["-version"], timeout)
        legacy = capabilities(binary, stamp, legacy_log, legacy_code, expected_hash=digest)
        if legacy.status == "reported":
            return legacy
    return result


GENERATED_OVERLAYS = {
    "markers/quake",
    "markers/storm",
    "markers/volcano",
    "markers/eclipse",
    "markers/meteor",
    "markers/updatelabel",
    "markers/updatelabel-compact",
    "arcs/storm",
    "arcs/eclipse",
    "arcs/meteor",
}


def input_issues(rows, root):
    errors = [row for row in rows if row.get("severity") == "error"]
    overlays = []
    for row in errors:
        field, path = row.get("field"), row.get("path")
        if (
            row.get("code") != "missing_file"
            or not isinstance(field, str)
            or not field.endswith((".marker_file", ".arc_file"))
            or not isinstance(path, str)
        ):
            continue
        relative = Path(path)
        if relative.is_absolute():
            try:
                relative = relative.relative_to(root)
            except ValueError:
                pass
        arc = field.endswith(".arc_file")
        if relative.parent == Path("."):
            relative = Path("arcs" if arc else "markers") / relative
        label = "arc" if arc else "marker"
        where = str(relative)
        display = safe(where) if where.isprintable() and len(where) <= 160 else repr(where[:160])
        if where in GENERATED_OVERLAYS and not os.path.lexists(root / relative):
            message = (
                f"generated {label} overlay {display} has not been published here; "
                "check TotalMarker, or remove the reference if the overlay is disabled"
            )
        else:
            message = (
                f"{label} overlay {display} is missing or unreadable; check the scene reference"
            )
        if arc:
            message += (
                " (direct rendering may skip a missing arc, but validation blocks desktop start)"
            )
        overlays.append(message)
    if not errors or len(overlays) < len(errors):
        overlays.append(
            "check the scene and asset paths; run the renderer's scene validation for details"
        )
    return "; ".join(overlays[:3]) + (
        "; more scene inputs need review" if len(overlays) > 3 else ""
    )


async def scene_status(report, args):
    if args.scene is None:
        if args.mode == "reactive":
            return None, "not checked; reactive scenes need a desktop preflight"
        if args.mode == "legacy":
            return None, "not checked; this is a legacy desktop configuration"
        return None, "not checked; no next-start scene was resolved"
    if not report.toml_runtime:
        return None, "unknown; the version probe did not identify a TOML renderer"
    # Native record diagnostics are authoritative. For older renderers the
    # same bounded lexical preflight applies to read-only desktop diagnostics.
    from .declarative import read_scene_source
    from .scene_features import (
        advertised_scene_features,
        satellite_paths,
        annotation_paths,
        required_scene_features,
        require_scene_features,
    )
    from .satellite_record_requirements import (
        CAPABILITY,
        LEGACY_WARNING,
        SatelliteDiagnosticsRequired,
        snapshot,
    )

    legacy_records = False
    try:
        source_path = Path(args.scene)
        source = read_scene_source(source_path).encode("utf-8")
        paths = satellite_paths(source, source_path)
        annotations = annotation_paths(source, source_path)
        records = snapshot(Path(args.scene_root).resolve(), paths, annotations)
        required = required_scene_features(source, source_path)
        if required or records.has_rows or records.required_features:
            machine = await probe(report.renderer, machine_only=True)
            features = advertised_scene_features(
                machine,
                (
                    *required,
                    *records.required_features,
                    *((CAPABILITY,) if records.has_rows else ()),
                ),
            )
            require_scene_features(required, features)
            records.require(features)
            legacy_records = records.has_rows and CAPABILITY not in features
            if legacy_records and records.issues:
                raise SatelliteDiagnosticsRequired(records.issues)
            records.verify(Path(args.scene_root).resolve())
    except (OSError, ValueError) as error:
        return False, "input or capability issue: " + safe(str(error))
    code, log, output = await inspect(
        report.renderer,
        ["--validate", "--scene", args.scene, "--project-root", args.scene_root],
        15,
        separate_stdout=True,
    )
    raw, _, truncated = output.excerpt()
    try:
        if paths or annotations or required:
            records.verify(Path(args.scene_root).resolve())
            if source != read_scene_source(source_path).encode("utf-8"):
                raise ValueError("Scene changed during capability or record validation; retry.")
    except (OSError, ValueError) as error:
        return False, "input issue: " + safe(str(error))
    try:
        result = json.loads(raw)
        if (
            truncated
            or "inherited output pipe remained open" in log.ending()
            or code not in (0, 1, 2)
            or not isinstance(result, dict)
            or type(result.get("schema_version")) is not int
            or result["schema_version"] != 1
            or type(result.get("valid")) is not bool
            or not isinstance(result.get("diagnostics"), list)
            or any(not isinstance(row, dict) for row in result["diagnostics"])
            or not report.matches(report.renderer)
        ):
            raise ValueError
    except (ValueError, RecursionError):
        return None, "unknown; the renderer did not return a complete scene validation report"
    if result["valid"] and code == 0:
        warnings = sum(row.get("severity") == "warning" for row in result["diagnostics"])
        note = f" ({warnings} validation warning{'s' if warnings != 1 else ''})" if warnings else ""
        if legacy_records:
            note += "; " + LEGACY_WARNING
        return True, "passes read-only validation" + note
    if not result["valid"]:
        return False, "input issue: " + input_issues(result["diagnostics"], Path(args.scene_root))
    return None, "unknown; the renderer did not exit successfully"


async def desktop_status(report, args):
    if not args.mode:
        return None, "not checked; no next-start desktop mode was resolved"
    if sys.platform != "darwin":
        return None, "not checked; the Plasma foreground command takes its own renderer and scene"
    if report.status != "reported":
        return None, "unknown; the selected renderer's version probe was inconclusive"
    if not report.frame_pipe_v1:
        return (
            None,
            "unknown; the renderer did not advertise Frame pipe: 1. Check the packaged pair",
        )
    helper = report.renderer.with_name("xplanet-desktop")
    if helper.is_symlink() or not helper.is_file() or not os.access(helper, os.X_OK):
        return False, "packaged xplanet-desktop is missing beside the renderer; repair the install"
    requested = {
        "Desktop centered fit: 1": args.fit,
        "Desktop placement: 1": args.placement,
        "Warm frame transport: 1": args.transport != "one-shot"
        and not args.fit
        and args.mode != "reactive",
    }
    if args.fit and not report.advertises("display_label_scale", "Display label scale: 1"):
        return (
            None,
            "centered fit is unverified; the renderer did not advertise display label scaling",
        )
    if any(requested.values()):
        code, evidence, _ = await inspect(helper, ["--capabilities"])
        raw, _, truncated = evidence.excerpt()
        lines = raw.splitlines()
        if code != 0 or truncated or "inherited output pipe remained open" in raw:
            return None, "unknown; presenter capabilities could not be verified"
        for feature in ("Desktop centered fit: 1", "Desktop placement: 1"):
            if requested[feature] and feature not in lines:
                return None, "unknown; the presenter did not advertise the requested mode"
        if requested["Warm frame transport: 1"] and (
            "Warm frame transport: 1" not in lines
            or (
                args.mode == "authored"
                and not report.advertises("authored_frame_worker", "Authored frame worker: 1")
            )
        ):
            return True, "one-shot PNG fallback; warm transport was not advertised"
    if args.fit:
        mode = "centered fit, one-shot PNG"
    elif args.placement:
        mode = "placement, " + args.transport
    elif args.mode == "reactive":
        mode = "reactive, one-shot PNG"
    else:
        mode = args.transport
    return True, f"{mode}: advertised requirements are present; no desktop frame was tested"


def single_line(value):
    return safe(str(value)).replace("\n", r"\n")


def print_report(report, args):
    if args.verbose:
        print("\n\n".join(report.sections()))
        print(
            "Evidence contains local paths; review before sharing. No original compiler flags are reconstructed."
        )


async def fresh_report(args):
    report = await probe(args.renderer)
    scene_valid, scene = await scene_status(report, args)
    desktop_valid, desktop = await desktop_status(report, args)
    labels = {
        "configured": "Renderer for next start",
        "explicit": "Explicit test renderer (next-start choice not checked)",
        "path": "PATH fallback (no configured desktop selection)",
    }
    print(f"{labels[args.selection]}: {single_line(report.renderer)}")
    if args.path_choice:
        try:
            match = Path(args.path_choice).resolve(strict=True) == report.renderer
        except (OSError, RuntimeError):
            match = False
        desc = "same executable" if match else "different executable"
        print(f"PATH: {single_line(args.path_choice)} ({desc})")
    else:
        print("PATH: no xplanet2 or xplanet executable found")
    print(f"Scene: {scene}\nDesktop mode: {desktop}")
    if report.status != "reported":
        print("Version support: unknown; use --verbose for probe details.")
    print("This does not identify a running process.")
    if args.save:
        store(args.root, report)
        print("Saved private version evidence; use diagnostics --show to read it.")
    print_report(report, args)
    return int(
        report.status != "reported"
        or (args.scene is not None and scene_valid is not True)
        or (args.mode is not None and sys.platform == "darwin" and desktop_valid is not True)
    )


def main():
    parser = argparse.ArgumentParser(
        description="On-demand renderer support evidence; never starts the desktop."
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--renderer")
    parser.add_argument(
        "--selection", choices=("configured", "explicit", "path"), default="explicit"
    )
    parser.add_argument("--path-choice", default="")
    parser.add_argument("--mode", choices=("authored", "reactive", "legacy"))
    parser.add_argument("--scene")
    parser.add_argument("--scene-root")
    parser.add_argument(
        "--transport", choices=("one-shot", "warm-png", "warm-rgbx"), default="one-shot"
    )
    parser.add_argument("--fit", action="store_true")
    parser.add_argument("--placement", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    cache = parser.add_mutually_exclusive_group()
    cache.add_argument(
        "--show", action="store_true", help="Read evidence without executing the renderer"
    )
    cache.add_argument("--save", action="store_true", help="Write owner-only version evidence")
    args = parser.parse_args()
    if not args.show and not args.renderer:
        parser.error("--renderer is required for a fresh probe")
    if bool(args.scene) != bool(args.scene_root):
        parser.error("--scene and --scene-root must be supplied together")
    try:
        if not args.show:
            return asyncio.run(fresh_report(args))
        try:
            report = load(args.root)
        except FileNotFoundError:
            print("No saved evidence. Run diagnostics --save to capture it.")
            return 1
        match = args.renderer is None or report.matches(args.renderer)
        print(f"Cached evidence for {single_line(report.renderer)}: {single_line(report.status)}.")
        if not match:
            print("STALE or different from the explicit choice; its support is unknown.")
        elif args.renderer is None:
            print("Historical only; no current desktop selection or renderer was checked.")
        else:
            print("Metadata matches the explicit choice; no fresh probe was run.")
        print("This does not identify a running process.")
        print_report(report, args)
        return int(not match or report.status != "reported")
    except KeyboardInterrupt:
        print("Renderer diagnostic interrupted; capabilities unknown.", file=sys.stderr)
        return 130
    except (OSError, ValueError, KeyError, TypeError, RecursionError, RuntimeError) as exc:
        print("Renderer capabilities unknown: " + safe(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
