#!/usr/bin/env python3
"""Assemble or verify a complete Xplanet archive from a pinned renderer package."""
import argparse
from contextlib import contextmanager
import gzip
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile

TARGETS = ("macos-x86_64", "macos-arm64", "linux-x64", "linux-arm64",
           "windows-x64", "windows-arm64")
PIN_PATHS = ("PACKAGE-PINS", "share/doc/xplanet2/PACKAGE-PINS")
STOCK_PALETTE = "share/xplanet/rgb.txt"
STOCK_FONT = "share/xplanet/fonts/FreeMonoBold.ttf"
ENTRIES = ("config", "docs", "maps", "scripts", "presenters/linux",
           "README.md", "LICENSE", "LICENSE-NOTICE.md")
REQUIRED = {
    "LICENSE", "LICENSE-NOTICE.md", "README.md", "docs/portable-install.md",
    "docs/asset-credits.md", "scripts/xplanet.sh", "scripts/xp-setup.sh",
    "presenters/linux/PLASMA-WAYLAND.md", "presenters/linux/managed_plasma.py",
    "presenters/linux/HYPRLAND-WAYLAND.md", "presenters/linux/managed_hyprland.py",
    "presenters/linux/hyprland_wallpaper.py", "presenters/linux/plasma_wallpaper.py",
    "presenters/linux/gnome_wallpaper.py",
    "scripts/totalmarker/santa_replay.py",
    "scripts/totalmarker/santa_wallpaper.py", "scripts/lib/xplanet/santa-renderer",
    "config/replays/santa/route.toml",
    "scripts/totalmarker/meteor_frame.py", "scripts/totalmarker/meteor_model.py",
    "scripts/totalmarker/features/meteor.py",
    "scripts/totalmarker/data/meteor-imo-2026.toml",
    "scripts/totalmarker/data/meteor-imo-2027.toml", "docs/meteor-showers.md",
    "scripts/run-configurator", "scripts/run-totalmarker", "scripts/totalmarker/__main__.py",
    "scripts/configurator/__main__.py", "config/xplanet.example.toml",
    "config/launcher.example.toml", "config/totalmarker.example.toml",
    "maps/bump/gebco_08_rev_elev_21600x10800.png", "maps/lights/earth_lights_4800.tiff",
    "maps/specular/specular.png", "maps/bathymetry/gebco_bathy.21601x10801.jpg",
    "maps/solarsystem/body-maps.txt",
    *(f"maps/{family}/{family}.2004{month:02d}.3x5400x2700.png"
      for family in ("world", "world.topo", "world.topo.bathy") for month in range(1, 13)),
}
XP = b"""#!/bin/sh
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
export XPLANET_V2_MANAGED_BIN="$root/bin/xplanet2"
exec "$root/scripts/xplanet.sh" "$@"
"""
STOCK = b'schema_version = 1\n\n[desktop]\nscene = "stock"\nlive = true\n'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def digest(stream, algorithm="sha256", header=b""):
    result = hashlib.new(algorithm)
    result.update(header)
    while block := stream.read(1024 * 1024):
        result.update(block)
    return result.hexdigest()


def safe_name(name):
    parts = name.split("/")
    require(all(p and p not in (".", "..") and
                re.fullmatch(r"[A-Za-z0-9._+() -]+", p) for p in parts),
            f"unsafe archive path: {name!r}")
    return parts


def launcher_index(repo, revision):
    require(re.fullmatch(r"[0-9a-f]{40}", revision), "use a full launcher commit SHA")
    require(git(repo, "rev-parse", f"{revision}^{{commit}}").decode().strip() == revision,
            "launcher pin does not name a commit")
    entries = {}
    raw = git(repo, "ls-tree", "-rz", revision, "--", *ENTRIES)
    for row in raw.split(b"\0"):
        if not row:
            continue
        meta, name = row.decode().split("\t", 1)
        mode, kind, blob = meta.split()
        safe_name(name)
        require(kind == "blob" and mode in ("100644", "100755"),
                f"launcher entry is not a regular Git file: {name}")
        entries[name] = int(mode[-3:], 8), blob
    require(REQUIRED <= entries.keys(), f"incomplete launcher tree: {REQUIRED - entries.keys()}")
    return entries


@contextmanager
def archive_entries(path):
    """Yield regular members with an opener; reject aliases and special files."""
    if path.name.endswith(".zip"):
        with zipfile.ZipFile(path) as archive:
            yield ((m.filename, m.is_dir(), m.external_attr >> 16, m.file_size,
                    lambda m=m: archive.open(m)) for m in archive.infolist())
    else:
        with tarfile.open(path, "r:gz") as archive:
            def rows():
                for m in archive:
                    require(m.isdir() or m.isfile(), f"special archive member: {m.name}")
                    mode = m.mode | (stat.S_IFDIR if m.isdir() else stat.S_IFREG)
                    yield m.name, m.isdir(), mode, m.size, lambda m=m: archive.extractfile(m)
            yield rows()


def members(rows):
    root, seen, slots = None, set(), {}
    for name, is_dir, mode, size, open_file in rows:
        require(stat.S_IFMT(mode) in (0, stat.S_IFDIR if is_dir else stat.S_IFREG),
                f"special archive member: {name}")
        parts = safe_name(name.removesuffix("/") if is_dir else name)
        root = root or parts[0]
        require(root == parts[0] and (is_dir or len(parts) >= 2),
                "archive must contain exactly one top-level directory")
        for index in range(1, len(parts) + 1):
            prefix = "/".join(parts[:index])
            folded = prefix.casefold()
            role = index < len(parts) or is_dir
            require(slots.setdefault(folded, (prefix, role)) == (prefix, role),
                    f"conflicting archive path: {prefix}")
        file_name = "/".join(parts)
        require(file_name.casefold() not in seen, f"duplicate archive path: {file_name}")
        seen.add(file_name.casefold())
        if not is_dir:
            yield root, "/".join(parts[1:]), mode, size, open_file


def unpack(path, destination):
    with archive_entries(path) as rows:
        for _, name, mode, _, opener in members(rows):
            out = destination / name
            out.parent.mkdir(parents=True, exist_ok=True)
            with opener() as source, out.open("xb") as handle:
                shutil.copyfileobj(source, handle)
            out.chmod(0o755 if mode & 0o111 else 0o644)


def portable_scene(repo, blob):
    example = git(repo, "cat-file", "blob", blob)
    placeholder = b'# palette = "share/xplanet/rgb.txt"'
    require(example.count(placeholder) == 1, "missing portable palette placeholder")
    return example.replace(placeholder, placeholder[2:], 1)


def renderer_entries(target):
    if target.startswith("macos"):
        notices = "share/doc/xplanet2/"
    else:
        notices = ""
    common = {STOCK_PALETTE, STOCK_FONT, notices + "CSPICE-NOTICE.md",
              notices + "THIRD-PARTY-NOTICES/RENDERER-LICENSE",
              notices + "THIRD-PARTY-NOTICES/SHA256SUMS"}
    if target.startswith("windows"):
        return common | {"xplanet2.exe"}
    if target.startswith("linux"):
        return common | {"bin/xplanet2"}
    return common | {"bin/xplanet2", "bin/xplanet-desktop"}


def launcher_tree(repo, revision):
    return git(repo, "rev-parse", f"{revision}^{{tree}}").decode().strip()


def pins(data, repo, revision, renderer):
    values = {}
    for line in data.decode().splitlines():
        key, sep, value = line.partition("=")
        require(sep and key not in values, "malformed or duplicate package pin")
        values[key] = value
    require(values.get("launcher") == revision and
            values.get("launcher_tree") == launcher_tree(repo, revision), "renderer launcher pin mismatch")
    require(re.fullmatch(r"[0-9a-f]{40}", renderer) and
            values.get("renderer_release_commit", values.get("renderer")) == renderer,
            "renderer commit pin mismatch")
    version = values.get("identity", "")
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version), "invalid renderer release version")
    require({"png-codec", "toml-runtime", "jpeg-turbo-codec", "freetype-text", "tiff-codec",
             "gif-codec", "pnm-codec", "cspice"} <= set(values.get("features", "").split(",")),
            "renderer does not declare the full release feature set")
    return version


def verify(path, repo, revision, renderer, target):
    index = launcher_index(repo, revision)
    files = {}
    manifest = package_pins = None
    expected_root = None
    with archive_entries(path) as rows:
        for root, name, mode, size, opener in members(rows):
            with opener() as stream:
                if name in (*PIN_PATHS, "SHA256SUMS"):
                    require(size <= 512 * 1024, f"oversized metadata: {name}")
                    data = stream.read()
                    if name == "SHA256SUMS":
                        manifest = data.decode()
                        continue
                    require(package_pins is None, "multiple PACKAGE-PINS files")
                    package_pins = data
                    expected_root = f"xplanet-{pins(data, repo, revision, renderer)}-{target}"
                    stream = io.BytesIO(data)
                if name in index:
                    expected_mode, expected_blob = index[name]
                    require(bool(mode & 0o111) == bool(expected_mode & 0o111), f"mode mismatch: {name}")
                    blob = hashlib.sha1(f"blob {size}\0".encode())
                    sha = hashlib.sha256()
                    while block := stream.read(1024 * 1024):
                        blob.update(block)
                        sha.update(block)
                    require(blob.hexdigest() == expected_blob, f"wrong tracked launcher bytes: {name}")
                    files[name] = sha.hexdigest()
                else:
                    files[name] = digest(stream)
    require(expected_root and root == expected_root, "missing pins or wrong archive target directory")
    expected = set(index) | renderer_entries(target) | {"config/xplanet.toml"}
    if not target.startswith("windows"):
        expected |= {"bin/xp", "config/launcher.toml"}
    require(expected <= files.keys(), f"missing packaged files: {sorted(expected - files.keys())}")
    require({p for p in files if p.startswith("maps/")} == {p for p in index if p.startswith("maps/")},
            "archive map tree does not match the pinned launcher")
    require(STOCK_PALETTE in files and files[STOCK_PALETTE] != hashlib.sha256(b"").hexdigest(),
            "bundled palette is empty")
    scene = portable_scene(repo, index["config/xplanet.example.toml"][1])
    require(files["config/xplanet.toml"] == hashlib.sha256(scene).hexdigest(),
            "wrong portable scene or palette reference")
    if not target.startswith("windows"):
        require(files["bin/xp"] == hashlib.sha256(XP).hexdigest() and
                files["config/launcher.toml"] == hashlib.sha256(STOCK).hexdigest(),
                "wrong portable entry point or stock default")
    require(manifest == "".join(f"{sha}  {name}\n" for name, sha in sorted(files.items())),
            "archive checksum manifest does not match its contents")
    return len(index), sum(name.startswith("maps/") for name in index)


def write_archive(path, root):
    paths = sorted(p for p in root.rglob("*") if p.is_file())
    with path.open("xb") as stream:
        if path.name.endswith(".zip"):
            with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as out:
                for source in paths:
                    info = zipfile.ZipInfo(f"{root.name}/{source.relative_to(root).as_posix()}")
                    info.create_system = 3
                    info.external_attr = (stat.S_IFREG | stat.S_IMODE(source.stat().st_mode)) << 16
                    info.compress_type = zipfile.ZIP_DEFLATED
                    with source.open("rb") as file, out.open(info, "w") as entry:
                        shutil.copyfileobj(file, entry)
        else:
            with gzip.GzipFile(fileobj=stream, mode="wb", filename="", mtime=0, compresslevel=3) as compressed:
                with tarfile.open(fileobj=compressed, mode="w") as out:
                    for source in paths:
                        info = out.gettarinfo(str(source), f"{root.name}/{source.relative_to(root).as_posix()}")
                        info.uid = info.gid = info.mtime = 0
                        info.uname = info.gname = ""
                        with source.open("rb") as file:
                            out.addfile(info, file)


def build(args):
    with args.archive.open("rb") as source:
        require(digest(source) == args.input_sha256, "input renderer archive SHA-256 mismatch")
    index = launcher_index(args.repo, args.launcher)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".xplanet-portable-", dir=args.output.parent) as tmp:
        stage = Path(tmp) / "stage"
        unpack(args.archive, stage)
        found = [stage / p for p in PIN_PATHS if (stage / p).is_file()]
        require(len(found) == 1, "missing or ambiguous renderer PACKAGE-PINS")
        version = pins(found[0].read_bytes(), args.repo, args.launcher, args.renderer)
        expected_ext = ".zip" if args.target.startswith("windows") else ".tar.gz"
        root = Path(tmp) / f"xplanet-{version}-{args.target}"
        require(args.output.name == root.name + expected_ext, "output filename must match version and target")
        stage.rename(root)
        require(all((root / p).is_file() for p in renderer_entries(args.target)),
                "input renderer package lacks required binaries or stock assets")
        # These trees belong to the launcher. Never carry arbitrary local config
        # or maps forward from an installed/staged renderer directory.
        for directory in ("config", "docs", "scripts", "maps", "presenters"):
            candidate = root / directory
            if candidate.is_dir():
                shutil.rmtree(candidate)
        with subprocess.Popen(["git", "-C", str(args.repo), "archive", args.launcher, "--",
                               *ENTRIES], stdout=subprocess.PIPE) as process:
            try:
                with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
                    for member in archive:
                        if member.isdir():
                            continue
                        require(member.isfile() and member.name in index,
                                f"unexpected launcher file: {member.name}")
                        path = root / member.name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        with archive.extractfile(member) as source, path.open("wb") as dest:
                            shutil.copyfileobj(source, dest)
                        path.chmod(index[member.name][0])
            finally:
                process.stdout.close()
            require(process.wait() == 0, "launcher git archive failed")
        (root / "config/xplanet.toml").write_bytes(
            portable_scene(args.repo, index["config/xplanet.example.toml"][1]))
        if not args.target.startswith("windows"):
            (root / "bin/xp").write_bytes(XP)
            (root / "bin/xp").chmod(0o755)
            (root / "config/launcher.toml").write_bytes(STOCK)
        sums = []
        for path in sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix()):
            name = path.relative_to(root).as_posix()
            if path.is_file() and name != "SHA256SUMS":
                with path.open("rb") as source:
                    sums.append(f"{digest(source)}  {name}\n")
        (root / "SHA256SUMS").write_text("".join(sums), encoding="utf-8", newline="\n")
        for path in root.rglob("*"):
            if path.is_file():
                path.chmod(0o755 if path.stat().st_mode & 0o111 else 0o644)
        archive = Path(tmp) / args.output.name
        write_archive(archive, root)
        result = verify(archive, args.repo, args.launcher, args.renderer, args.target)
        # Same filesystem: publish the verified file locally without overwriting.
        os.link(archive, args.output)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="renderer input (build) or Xplanet archive (verify)")
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--launcher", required=True, help="full pinned launcher commit")
    parser.add_argument("--renderer", required=True, help="full pinned renderer commit")
    parser.add_argument("--target", required=True, choices=TARGETS)
    parser.add_argument("--output", type=Path, help="new archive; omit to verify only")
    parser.add_argument("--input-sha256", help="independently recorded renderer archive SHA-256")
    args = parser.parse_args()
    if bool(args.output) != bool(args.input_sha256):
        parser.error("--output and --input-sha256 must be supplied together")
    try:
        count, maps = (build(args) if args.output else
                       verify(args.archive, args.repo, args.launcher, args.renderer, args.target))
    except (OSError, ValueError, tarfile.TarError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Xplanet portable archive: {error}\n")
    print(f"{args.target}: verified {count} tracked launcher files, including {maps} map-tree files")


if __name__ == "__main__":
    main()
