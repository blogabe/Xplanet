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
    MARKER_BODY_LIGHT_TIME,
    MARKER_BODY_LIGHT_TIME_EXTENDED,
    MARKER_COMPANION_POSITION,
    MARKER_COMPANION_LIGHT_TIME,
    MARKER_COMPANION_TRACK_LIGHT_TIME,
    RecordInputError,
    snapshot,
    paths_from_document,
    scene_satellite_paths,
    arc_paths_from_document,
    marker_paths_from_document,
    refuse_unbound_records,
)

# Stable wire capability IDs. A wildcard walks one table key for per-body
# feature declarations; no values are validated or inferred here.
FEATURE_PATHS = ("maps.quality", "maps.bounds_deg", "maps.bounds_fallback_rgb", "maps.cloud_ssec")
# Renderer-native feature IDs independent of version or other features.
# Presence, including explicit false/empty/invalid values, is a request;
# only the selected native parser validates the values.
AUTHORED_FEATURE_PATHS = {
    # Renderer-facing parity controls. Explicit presence requests the
    # capability even if the value is false, zero or syntactically invalid.
    **{
        path: (path,)
        for path in (
            "camera.observer_opposite_body",
            "camera.observer_orbital_plane",
            "camera.projection_latitude_deg",
            "camera.center_px",
            "camera.path_relative_to",
            "camera.path_relative_naif_id",
            "camera.path_relative_norad_id",
            "camera.aim_along_path",
            "camera.separation_body",
            "camera.separation_deg",
            "camera.observer_track_mode",
            "camera.observer_track_clamp",
            "layers.sun_glare_ratio",
            "camera.grs_longitude_deg",
            "layers.star_base_magnitude",
            "layers.star_log_step",
            "label.title",
            "label.body",
            "label.altitude",
            "label.utc",
            "layers.sky_markers",
            "layers.arc_spacing_deg",
            "layers.arc_thickness",
        )
    },
    "system.body_grid.v1": (
        "system.defaults.layers.grid",
        "system.bodies.*.layers.grid",
    ),
    "system.body_satellites.v1": (
        "system.defaults.layers.satellites",
        "system.bodies.*.layers.satellites",
    ),
    "ephemeris.jpl_file": ("ephemeris.jpl_file",),
    "system.body_appearance.v1": (
        "system.bodies.*.maps",
        "system.bodies.*.lighting",
        "system.defaults.maps",
        "system.defaults.lighting",
    ),
    "system.body_rayleigh.v1": (
        "lighting.rayleigh",
        "system.defaults.lighting.rayleigh",
        "system.bodies.*.lighting.rayleigh",
    ),
    "layers.spice_annotations": ("layers.spice_annotations",),
    "camera.observer_naif_id": ("camera.observer_naif_id",),
    "camera.aim_naif_id": ("camera.aim_naif_id",),
    "camera.observer_norad_id": ("camera.observer_norad_id",),
    "camera.aim_norad_id": ("camera.aim_norad_id",),
    "camera.norad_catalog": ("camera.norad_catalog",),
    "system.body_annotation_style.v1": ("system.bodies.*.annotation", "system.defaults.annotation"),
    "system.body_ground_layers.v1": (
        "system.bodies.*.layers",
        "system.defaults.layers",
    ),
}
CONDITIONAL_SPICE_FEATURES = frozenset(
    (
        "layers.spice_annotations",
        "camera.observer_naif_id",
        "camera.aim_naif_id",
        "camera.naif_light_time.v1",
        "camera.numeric_mixed.v1",
        "camera.path_relative_naif_id",
        "layers.spice_annotations.light_time.v1",
    )
)
CONDITIONAL_FREETYPE_FEATURES = frozenset(
    ("label.title", "label.body", "label.altitude", "label.utc")
)
KNOWN_SCENE_FEATURES = (
    *FEATURE_PATHS,
    *AUTHORED_FEATURE_PATHS,
    CAPABILITY,
    SATELLITES_V2,
    ARCS_V2,
    MARKERS_V2,
    MARKER_BODY_POSITION,
    MARKER_BODY_LIGHT_TIME,
    MARKER_BODY_LIGHT_TIME_EXTENDED,
    MARKER_COMPANION_POSITION,
    MARKER_COMPANION_LIGHT_TIME,
    MARKER_COMPANION_TRACK_LIGHT_TIME,
    "camera.norad_light_time.v1",
    "camera.naif_light_time.v1",
    "camera.numeric_mixed.v1",
    "camera.numeric_projection.v1",
    "camera.numeric_path.v1",
    "layers.spice_annotations.light_time.v1",
    "dependencies.native.v1",
    "handoff.native_dependencies.v2",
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


def _light_time(document):
    camera = document.get("camera") if isinstance(document, dict) else None
    return isinstance(camera, dict) and camera.get("light_time") is True


def _extended_named_light_time(document):
    if not _light_time(document):
        return False
    camera = document["camera"]
    projection = camera.get("projection", "globe")
    return any(
        key in camera
        for key in (
            "observer_naif_id",
            "observer_norad_id",
            "aim_naif_id",
            "aim_norad_id",
            "observer_opposite_body",
            "observer_orbital_plane",
            "observer_track",
        )
    ) or (
        isinstance(projection, str)
        and projection not in ("globe", "rectangular", "lambert", "orthographic")
    )


def required_scene_features(source, path):
    """Report feature keys present, leaving invalid syntax to native validation."""
    document = scene_document(source, path)
    norad_light_time = _light_time(document) and any(
        _contains(document, ["camera", key]) for key in ("observer_norad_id", "aim_norad_id")
    )
    naif_light_time = _light_time(document) and any(
        _contains(document, ["camera", key]) for key in ("observer_naif_id", "aim_naif_id")
    )
    # The existing ID keys do not, on their own, prove support for mixed
    # ephemerides or expanded observer projections. Detect these specific
    # syntactic combinations; the renderer still owns geometry validity.
    camera = document.get("camera") if isinstance(document, dict) else None
    numeric_mixed = False
    numeric_projection = False
    numeric_path = False
    if isinstance(camera, dict):
        numeric_mixed = ("observer_naif_id" in camera and "aim_norad_id" in camera) or (
            "observer_norad_id" in camera and "aim_naif_id" in camera
        )
        numeric_path = (
            camera.get("north") == "path" or camera.get("aim_along_path") is True
        ) and any(
            key in camera
            for key in (
                "observer_naif_id",
                "observer_norad_id",
                "path_relative_naif_id",
                "path_relative_norad_id",
            )
        )
        direct = not any(key in camera for key in ("aim_naif_id", "aim_norad_id"))
        projection = camera.get("projection", "globe")
        if direct and isinstance(projection, str):
            numeric_projection = ("observer_norad_id" in camera and projection != "globe") or (
                "observer_naif_id" in camera and projection not in ("globe", "rectangular")
            )
    layers = document.get("layers") if isinstance(document, dict) else None
    annotations = layers.get("spice_annotations") if isinstance(layers, dict) else None
    annotation_light_time = (
        _light_time(document) and isinstance(annotations, list) and bool(annotations)
    )
    return (
        *(path for path in FEATURE_PATHS if _contains(document, path.split("."))),
        *(
            feature
            for feature, paths in AUTHORED_FEATURE_PATHS.items()
            if any(_contains(document, path.split(".")) for path in paths)
        ),
        *(("camera.norad_light_time.v1",) if norad_light_time else ()),
        *(("camera.naif_light_time.v1",) if naif_light_time else ()),
        *(("camera.numeric_mixed.v1",) if numeric_mixed else ()),
        *(("camera.numeric_projection.v1",) if numeric_projection else ()),
        *(("camera.numeric_path.v1",) if numeric_path else ()),
        *(("layers.spice_annotations.light_time.v1",) if annotation_light_time else ()),
    )


def satellite_paths(source, path):
    return scene_satellite_paths(scene_document(source, path))


def annotation_paths(source, path):
    return _annotation_paths(scene_document(source, path))


def _annotation_paths(document):
    records = [*arc_paths_from_document(document), *marker_paths_from_document(document)]
    system = document.get("system") if isinstance(document, dict) else None
    if isinstance(system, dict):
        bodies = system.get("bodies")
        scopes = [system.get("defaults"), *(bodies.values() if isinstance(bodies, dict) else ())]
        for scope in scopes:
            if isinstance(scope, dict):
                records.extend(
                    (field, item)
                    for field in ("markers", "arcs")
                    for item in paths_from_document(scope, field)
                )
    records = tuple(dict.fromkeys(records))
    if len(records) > 4096:
        raise RecordInputError(
            "Authored scoped records exceed the bounded 4096-file preflight limit."
        )
    return records


def _companion_named_paths(document):
    """Distinguish a target-scoped existing named marker from companion use.

    Inherited lists reach companions. Preserve the existing deduplicated
    record inventory; only tag paths for the additional lexical capability.
    Malformed body/target values remain the native validator's concern.
    """
    if not isinstance(document, dict):
        return ()
    camera = document.get("camera")
    target = document.get("target")
    body = target.get("body") if isinstance(target, dict) else None
    if body is None and isinstance(camera, dict):
        body = camera.get("body")
    target_name = body.lower() if isinstance(body, str) else "earth"
    system = document.get("system")
    if not isinstance(system, dict):
        return ()
    result = list(paths_from_document(system.get("defaults"), "markers"))
    bodies = system.get("bodies")
    if isinstance(bodies, dict):
        for name, scope in bodies.items():
            if name.lower() != target_name:
                result.extend(paths_from_document(scope, "markers"))
    return tuple(dict.fromkeys(result))


def snapshot_scene(root, source, path, *, allow_external=True):
    document = scene_document(source, path)
    light_time = _light_time(document)
    return snapshot(
        root,
        scene_satellite_paths(document),
        _annotation_paths(document),
        light_time,
        allow_external=allow_external,
        named_light_time_extended=_extended_named_light_time(document),
        companion_named_paths=_companion_named_paths(document),
        companion_track_light_time=(
            light_time and _contains(document, ["camera", "observer_track"])
        ),
    )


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


def check_local_renderer(source, path, binary, *, root=None):
    """Synchronous gate for native receipt review and standalone pack preview."""
    required = required_scene_features(source, path)
    records = snapshot_scene(root, source, path) if root is not None else None
    record_required = records.required_features if records is not None else ()
    if not required and not record_required:
        return None
    import asyncio
    from .binary_diagnostics import probe
    from .resources import binary_signature, verified_identity

    stamp, digest = binary_signature(binary)
    report = asyncio.run(probe(binary, machine_only=True))
    checked = verified_identity(binary, stamp, digest)
    features = advertised_scene_features(report, (*required, *record_required))
    require_scene_features(required, features)
    if records is not None:
        records.require(features)
        records.verify(root)
    return checked, digest
