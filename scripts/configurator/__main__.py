"""Interactive entry point for the Xplanet 2 scene editor."""

import argparse
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(
        description="Edit and preview Xplanet 2 scenes without automatically changing the desktop.",
        epilog="Guide: scripts/xplanet.sh config --guide.",
    )
    parser.add_argument(
        "--guide", action="store_true", help="Print the bundled user guide without opening the UI"
    )
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument(
        "--renderer",
        help="Explicit local xplanet2 executable; otherwise use the checkout’s v2 renderer or an installed xplanet2",
    )
    parser.add_argument(
        "--scene",
        type=Path,
        help="Edit an Xplanet 2 TOML or JSON scene.",
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        help="With --scene, resolve assets from this project instead of beside the scene.",
    )
    # Name the migration path even when this module is run directly.
    if {"--legacy-1.6", "--view"}.intersection(sys.argv[1:]):
        parser.error(
            "The 1.x Studio was removed. Import a legacy .conf with xplanet2 --import-legacy."
        )
    args = parser.parse_args()
    if args.project_root is not None and args.scene is None:
        parser.error("--project-root is only available with --scene.")
    if args.guide:
        from .guide import read_guide

        try:
            print(read_guide(), end="")
            return 0
        except (OSError, ValueError, UnicodeError) as exc:
            print("Guide unavailable: " + str(exc), file=sys.stderr)
            return 2
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error("The configurator requires an interactive terminal.")
    from .declarative_ui import run_editor
    from .renderer_discovery import default_authored_context, discover_authored

    root = args.root.resolve()
    try:
        if args.scene is None:
            scene, renderer, note = default_authored_context(root, args.renderer)
            asset_root = root
        else:
            scene = args.scene
            renderer, note = discover_authored(root, args.renderer)
            asset_root = args.project_root
        return run_editor(scene, renderer, note, project_root=asset_root, launcher_root=root)
    except (OSError, ValueError) as exc:
        from .resources import safe

        print("Cannot open scene: " + safe(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
