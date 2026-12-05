"""Local, read-only review of an external author's proposed scene TOML or JSON."""

import argparse
import asyncio
from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import sys
import tomllib

from .declarative import SceneSession, copy_destination, read_scene, scene_format, source_bytes

CHANGE_LIMIT = 80
DISPLAY_LIMIT = 320
_MISSING = object()


def literal(value):
    """Single-line JSON safe to print in a terminal, including author-controlled values."""
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ": "))


def parse_document(text, suffix=".json"):
    if suffix == ".toml":
        try:
            document = tomllib.loads(text)
            literal(document)  # Reject unquoted dates/times and nonfinite numbers.
            return document
        except (TypeError, ValueError) as exc:
            raise ValueError("expected a typed TOML scene with finite numbers") from exc

    def object_pairs(pairs):
        output = {}
        for key, value in pairs:
            if key in output:
                raise ValueError(f"duplicate key {literal(key)}")
            output[key] = value
        return output

    def finite(number):
        value = float(number)
        if not math.isfinite(value):
            raise ValueError("nonfinite JSON number")
        return value

    value = json.loads(
        text,
        object_pairs_hook=object_pairs,
        parse_float=finite,
        parse_constant=finite,
        parse_int=lambda raw: -0.0 if raw == "-0" else int(raw),
    )
    if not isinstance(value, dict):
        raise ValueError("a scene must be a JSON object")
    return value


def pointer(parent, key):
    return parent + "/" + str(key).replace("~", "~0").replace("/", "~1")


def compare_documents(before, after):
    """A bounded semantic diff; preserve types and array order."""
    changes = []
    count = 0
    partial = False

    def add(path, old, new):
        nonlocal count, partial
        count += 1
        if len(changes) >= CHANGE_LIMIT:
            partial = True
            return
        entry = {
            "operation": "add" if old is _MISSING else "remove" if new is _MISSING else "replace"
        }
        if len(literal(path)) > DISPLAY_LIMIT:
            entry["path_excerpt"] = literal(path)[:DISPLAY_LIMIT] + "…"
            partial = True
        else:
            entry["path"] = path
        for name, value in (("before", old), ("after", new)):
            if value is _MISSING:
                continue
            printable = literal(value)
            if len(printable) > DISPLAY_LIMIT:
                entry[name + "_excerpt"] = printable[:DISPLAY_LIMIT] + "…"
                partial = True
            else:
                entry[name] = value
        changes.append(entry)

    def compare(path, old, new):
        if isinstance(old, dict) and isinstance(new, dict):
            for key in sorted(old.keys() | new.keys()):
                compare(pointer(path, key), old.get(key, _MISSING), new.get(key, _MISSING))
        elif isinstance(old, list) and isinstance(new, list):
            for index in range(max(len(old), len(new))):
                a = old[index] if index < len(old) else _MISSING
                b = new[index] if index < len(new) else _MISSING
                compare(pointer(path, index), a, b)
        elif (
            type(old) is not type(new)
            or old != new
            or (isinstance(old, float) and math.copysign(1.0, old) != math.copysign(1.0, new))
        ):
            add(path, old, new)

    compare("", before, after)
    return {"change_count": count, "changes": changes, "partial": partial}


@dataclass(frozen=True)
class Snapshot:
    path: Path
    text: str
    digest: str

    @classmethod
    def load(cls, path):
        anchor, text = read_scene(path, allow_new=False)
        return cls(anchor, text, sha256(source_bytes(text)).hexdigest())

    def matches_disk(self):
        current = self.load(self.path)
        return current.path == self.path and current.digest == self.digest

    def description(self):
        return {"path": str(self.path), "sha256": self.digest}


def proposal_diff(source, candidate):
    try:
        suffix = scene_format(source.path)
        return compare_documents(
            parse_document(source.text, suffix), parse_document(candidate.text, suffix)
        )
    except (ValueError, RecursionError) as exc:
        return {"change_count": None, "changes": [], "partial": True, "diff_error": str(exc)}


def print_report(report):
    for label in ("source", "candidate"):
        metadata = report[label]
        print(f"{label.capitalize()}: {literal(metadata['path'])}")
        print(f"  SHA-256: {metadata['sha256']}")
    print("Candidate asset paths are resolved beside the source scene.")
    if "diff_error" in report:
        print("Cannot compute the diff:", literal(report["diff_error"]))
    else:
        print(f"Scene changes: {report['change_count']}")
    for item in report["changes"]:
        path = literal(item["path"]) if "path" in item else item["path_excerpt"]
        print(f"  {item['operation'].upper()} {path}")
        for name in ("before", "after"):
            if name in item:
                print(f"    {name}: {literal(item[name])}")
            elif name + "_excerpt" in item:
                print(f"    {name}: {item[name + '_excerpt']}")
    if report["partial"]:
        print("Review is incomplete. This proposal cannot be saved from this command.")
    print("Renderer validation:", "valid" if report["renderer_valid"] else "invalid")
    for item in report["diagnostics"]:
        print("  " + literal(item))


def confirm_copy(destination):
    print(f"Create only {literal(str(destination))}? Type yes to save: ", end="", flush=True)
    return sys.stdin.readline().strip().lower() == "yes"


async def run(args):
    if args.save_copy is not None and (not sys.stdin.isatty() or not sys.stdout.isatty()):
        raise ValueError(
            "Saving a proposal requires an interactive terminal. Run without --save-copy for read-only review."
        )
    source = Snapshot.load(args.review_scene)
    candidate = Snapshot.load(args.candidate)
    if scene_format(source.path) != scene_format(candidate.path):
        raise ValueError("Compare TOML with TOML or JSON with JSON; no conversion is performed.")
    diff = proposal_diff(source, candidate)
    destination = None
    if args.save_copy is not None:
        destination = copy_destination(source.path, args.save_copy)
        if destination.exists() or destination.is_symlink():
            raise ValueError("That filename already exists. Nothing was overwritten.")
    session = SceneSession(source.path, args.renderer)
    try:
        valid, diagnostics = await session.validate(candidate.text)
        report = {
            "schema_version": 1,
            "source": source.description(),
            "candidate": candidate.description(),
            "asset_anchor": str(source.path.parent),
            "renderer_valid": valid,
            "diagnostics": diagnostics,
            **diff,
        }
        if args.json:
            print(literal(report))
        else:
            print_report(report)
        if not valid or "diff_error" in diff:
            return 2
        if destination is None:
            return 0
        if diff["partial"]:
            return 2
        if not confirm_copy(destination):
            print("No copy saved.")
            return 3
        if not source.matches_disk() or not candidate.matches_disk():
            raise ValueError("A reviewed file changed. Review again before saving.")
        second = await session.validate(candidate.text)
        if second != (valid, diagnostics):
            raise ValueError("Renderer validation changed. Review again before saving.")
        if not source.matches_disk() or not candidate.matches_disk():
            raise ValueError("A reviewed file changed. Review again before saving.")
        saved = await session.save(destination.name, candidate.text)
        print("Saved copy:", literal(str(saved)))
        print("Source scene and desktop unchanged.")
        return 0
    finally:
        await session.close()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Review an authored scene proposal locally; do not run or activate the scene."
    )
    parser.add_argument("--review-scene", type=Path, required=True, metavar="SOURCE_SCENE")
    parser.add_argument("--candidate", type=Path, required=True, metavar="CANDIDATE_SCENE")
    parser.add_argument("--renderer", type=Path, required=True, metavar="BINARY")
    outputs = parser.add_mutually_exclusive_group()
    outputs.add_argument("--json", action="store_true", help="Write a read-only JSON review")
    outputs.add_argument("--save-copy", metavar="NEW_SCENE", help="Prompt before saving a new copy")
    args = parser.parse_args(argv)
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as exc:
        print("Scene proposal refused:", literal(str(exc)), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
