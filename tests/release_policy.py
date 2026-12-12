"""Public-tree privacy policy used only by offline repository tests."""
from pathlib import PurePosixPath

CLUTTER = {".DS_Store", "Thumbs.db", "desktop.ini", "__MACOSX",
           ".git", ".state", "__pycache__"}
PRIVATE_SUFFIXES = {".ini", ".toml", ".plist", ".log", ".key", ".pem"}
SOURCE_PRIVATE_SUFFIXES = {".ini", ".log", ".key", ".pem", ".pyc", ".pyo", ".pyd"}
SOURCE_PRIVATE_COMPONENTS = {name.casefold() for name in CLUTTER} | {".tmp", ".cache"}
MANAGED_DESKTOP_TEMPLATE = "scripts/launchd/local.xplanet.desktop.plist.template"
LAUNCHD_SOURCE = {"scripts/launchd/README.md", MANAGED_DESKTOP_TEMPLATE}
SANTA_ROUTE = "config/replays/santa-2026/route.toml"
PLANETARY_CONFIG = {
    "config/configurator-start.scene.toml",
    "config/replays/voyager-1/mission.toml",
    "config/replays/voyager-1/trajectory.tsv",
    "config/replays/voyager-1/sources.md",
    "config/planetary-markers/catalog.toml",
    *(f"config/planetary-markers/{body}/{name}" for body in ("moon", "mars", "titan", "venus")
      for name in ("mission-sites.markers", "preview.scene.toml")),
    "config/planetary-markers/moon/landmarks.markers",
    "config/planetary-markers/mars/landmarks.markers",
}


def private_source_path(name):
    """Reject known private/runtime names, not arbitrary fixture contents."""
    parts = PurePosixPath(name).parts
    return (any(part.casefold() in SOURCE_PRIVATE_COMPONENTS or
                part.casefold().startswith(".env") or part.startswith("._")
                for part in parts) or
            PurePosixPath(name).suffix.lower() in SOURCE_PRIVATE_SUFFIXES)

def excluded_name(name):
    return (name in CLUTTER or name.startswith("._") or
            name.startswith(".env") or PurePosixPath(name).suffix.lower() in PRIVATE_SUFFIXES)

def check_source_paths(entries):
    """Keep personal config, development history and runtime outputs out."""
    allowed_config = {"config/earth.example", "config/totalmarker.example.toml",
                      "config/xplanet.example.toml", "config/launcher.example.toml"}
    reviewed_authored_config = PLANETARY_CONFIG | {SANTA_ROUTE}
    runtime = ("images/", "markers/", "arcs/", "satellites/", "logs/", ".state/", "output/")
    for name, metadata in entries.items():
        if (private_source_path(name) or metadata.startswith("120000 ") or
                name.startswith(runtime) or
                (name.startswith(("maps/", "assets/")) and
                 (not metadata.startswith(("100644 ", "100755 ")) or
                  any(excluded_name(part) for part in PurePosixPath(name).parts[1:]))) or
                name.startswith("examples/") or
                (name.startswith("config/") and name not in allowed_config and
                 (name not in reviewed_authored_config or not metadata.startswith("100644 "))) or
                name.startswith("dev/") or
                (name.startswith("scripts/launchd/") and
                 not name.endswith(".plist.example") and name not in LAUNCHD_SOURCE)):
            raise RuntimeError(f"unsafe source entry: {name}")


TEXT_SUFFIXES={'.py','.zsh','.sh','.md','.txt','.toml','.xml','.conf','.def','.example','.json','.yml','.yaml','.tsv','.html','.origin','.dat','.geojson','.markers'}
TEXT_LIMIT=5*1024*1024
TEXT_TOTAL_LIMIT=64*1024*1024
BINARY_LIMIT=5*1024*1024
BINARY_TOTAL_LIMIT=64*1024*1024

def index_text(root):
    """Read bounded text blobs by immutable index identities, with no filters."""
    import subprocess
    raw=subprocess.check_output(['git','ls-files','--stage','-z'],cwd=root)
    rows={}
    text=[]
    binary=[]
    for row in raw.split(b'\0'):
        if not row:
            continue
        metadata,name=row.split(b'\t',1)
        name=name.decode()
        mode,identity,stage=metadata.decode().split()
        if stage!='0':
            raise RuntimeError('Unmerged index entry: '+name)
        rows[name]=metadata.decode()
        path=PurePosixPath(name)
        if name == MANAGED_DESKTOP_TEMPLATE or path.suffix.lower() in TEXT_SUFFIXES or path.name in {'LICENSE','.gitignore','.gitattributes','.mailmap','run-totalmarker','run-configurator','import-satellite-icons'}:
            text.append((name,identity))
        elif not name.startswith(('maps/','assets/')):
            binary.append((name,identity))
    check_source_paths(rows)
    # Binary fixtures are not decoded by the identifier scan. Bound their indexed
    # sizes separately; shipped imagery has its own regular-file/asset checks.
    if binary:
        request=''.join(identity+'\n' for _,identity in binary).encode()
        checked=subprocess.check_output(['git','cat-file','--batch-check'],cwd=root,input=request).splitlines()
        sizes=[int(line.split()[2]) for line in checked]
        if any(size>BINARY_LIMIT for size in sizes) or sum(sizes)>BINARY_TOTAL_LIMIT:
            raise RuntimeError('Indexed binary source/fixtures exceed the reviewed size budget')
    if not text:
        return []
    request=''.join(identity+'\n' for _,identity in text).encode()
    checked=subprocess.check_output(['git','cat-file','--batch-check'],cwd=root,input=request).splitlines()
    sizes=[int(line.split()[2]) for line in checked]
    if any(size>TEXT_LIMIT for size in sizes) or sum(sizes)>TEXT_TOTAL_LIMIT:
        raise RuntimeError('Indexed text exceeds the reviewed privacy-scan budget')
    raw=subprocess.check_output(['git','cat-file','--batch'],cwd=root,input=request)
    import io
    stream=io.BytesIO(raw)
    result=[]
    for (name,identity),size in zip(text,sizes):
        header=stream.readline().decode().strip().split()
        if header!=[identity,'blob',str(size)]:
            raise RuntimeError('Unexpected indexed text object')
        data=stream.read(size)
        if len(data)!=size or stream.read(1)!=b'\n':
            raise RuntimeError('Incomplete indexed text object')
        result.append((name,data))
    return result
