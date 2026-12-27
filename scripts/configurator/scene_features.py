"""Discover authored feature use without implementing renderer field semantics."""

import json
from pathlib import Path
import tomllib

from .satellite_record_requirements import (
    CAPABILITY,
    SATELLITES_V2,
    ARCS_V2,
    MARKERS_V2,
    MARKER_BODY_POSITION,
    paths_from_document,
    arc_paths_from_document,
    marker_paths_from_document,
    refuse_unbound_records,
)

# Stable wire capability IDs. A wildcard walks one table key for per-body
# feature declarations; no values are validated or inferred here.
FEATURE_PATHS = ("maps.quality", "maps.bounds_deg", "maps.bounds_fallback_rgb", "maps.cloud_ssec")
KNOWN_SCENE_FEATURES = (
    *FEATURE_PATHS,
    CAPABILITY,
    SATELLITES_V2,
    ARCS_V2,
    MARKERS_V2,
    MARKER_BODY_POSITION,
    "dependencies.native.v1",
)


def _contains(value, keys):
    if not keys:
        return True
    if not isinstance(value, dict):
        return False
    key, *rest = keys
    if key == "*":
        return any(_contains(item, rest) for item in value.values())
    return key in value and _contains(value[key], rest)


def scene_document(source, path):
    try:
        text = source.decode("utf-8")
        return tomllib.loads(text) if Path(path).suffix.lower() == ".toml" else json.loads(text)
    except (ValueError, UnicodeError, RecursionError):
        return None


def required_scene_features(source, path):
    """Report feature keys present, leaving invalid syntax to native validation."""
    document = scene_document(source, path)
    return tuple(path for path in FEATURE_PATHS if _contains(document, path.split(".")))


def satellite_paths(source, path):
    return paths_from_document(scene_document(source, path))


def annotation_paths(source, path):
    document = scene_document(source, path)
    return (*arc_paths_from_document(document), *marker_paths_from_document(document))


def refuse_satellite_transport(source, path, transport):
    refuse_unbound_records(scene_document(source, path), transport)


class UnsupportedSceneFeatures(ValueError):
    def __init__(self, missing):
        super().__init__(
            "The selected renderer does not advertise authored scene support for "
            + ", ".join(sorted(missing))
            + ". Choose a renderer that advertises these scene features, or omit the settings."
        )


class SceneCapabilitiesUnavailable(ValueError):
    def __init__(self, required):
        super().__init__(
            "Could not read the renderer's capabilities for "
            + ", ".join(sorted(required))
            + ". Retry with the selected executable; its authored feature support has not been established."
        )


def advertised_scene_features(report, required):
    """Only genuine, successful machine evidence may establish a feature set."""
    if report is None or report.status != "reported":
        raise SceneCapabilitiesUnavailable(required)
    return report.scene_features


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
    report = asyncio.run(probe(binary, machine_only=True))
    checked = verified_identity(binary, stamp, digest)
    require_scene_features(required, advertised_scene_features(report, required))
    return checked, digest
