"""Discover authored feature use without implementing renderer field semantics."""

import json
from pathlib import Path
import tomllib

# Stable wire capability IDs. A wildcard walks one table key for per-body
# feature declarations; no values are validated or inferred here.
FEATURE_PATHS = ("maps.quality",)


def _contains(value, keys):
    if not keys:
        return True
    if not isinstance(value, dict):
        return False
    key, *rest = keys
    if key == "*":
        return any(_contains(item, rest) for item in value.values())
    return key in value and _contains(value[key], rest)


def required_scene_features(source, path):
    """Report feature keys present, leaving invalid syntax to native validation."""
    try:
        text = source.decode("utf-8")
        document = tomllib.loads(text) if Path(path).suffix.lower() == ".toml" else json.loads(text)
    except (ValueError, UnicodeError, RecursionError):
        return ()
    return tuple(path for path in FEATURE_PATHS if _contains(document, path.split(".")))


class UnsupportedSceneFeatures(ValueError):
    def __init__(self, missing):
        super().__init__(
            "The selected renderer does not advertise authored scene support for "
            + ", ".join(sorted(missing))
            + ". Choose a renderer that advertises these scene features, or omit the settings."
        )


def require_scene_features(required, advertised):
    if missing := set(required) - set(advertised):
        raise UnsupportedSceneFeatures(missing)


def check_local_renderer(source, path, binary):
    """Synchronous gate for native receipt review and standalone pack preview."""
    required = required_scene_features(source, path)
    if not required:
        return None
    import asyncio
    from .binary_diagnostics import probe
    from .resources import binary_signature, verified_identity

    stamp, digest = binary_signature(binary)
    report = asyncio.run(probe(binary))
    checked = verified_identity(binary, stamp, digest)
    require_scene_features(required, report.scene_features)
    return checked, digest
