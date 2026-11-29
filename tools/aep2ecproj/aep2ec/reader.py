"""Read an After Effects project into a language-neutral scene description.

The scene is plain data (dicts/lists) so it can be written to JSON, diffed and
unit-tested without EffectCraft. All times are seconds, all colours RGBA
0..1 and all geometry in composition pixels.
"""

from __future__ import annotations

import math
from pathlib import Path

from . import SCHEMA
from . import effectdefs

TRANSFORM_NAMES = {
    "Anchor Point",
    "Position",
    "X Position",
    "Y Position",
    "Z Position",
    "Scale",
    "Orientation",
    "Rotation",
    "X Rotation",
    "Y Rotation",
    "Z Rotation",
    "Point of Interest",
    "Opacity",
}

SPLIT_POSITION_NAMES = {"X Position", "Y Position", "Z Position"}

# Property value types (AE scripting constants).
VT_LAYER_INDEX = 6421
VT_COLOR = 6418
VT_SHAPE = 6423
VT_THREE_D_SPATIAL = 6413
VT_THREE_D = 6414
VT_TWO_D_SPATIAL = 6415
VT_TWO_D = 6416
VT_ONE_D = 6417

INTERPOLATION = {6612: "LINEAR", 6613: "BEZIER", 6614: "HOLD"}


def _get(obj, name, default=None):
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _num(value):
    """Convert numpy-ish numbers / tuples into plain Python values."""
    if isinstance(value, (bool, int, float, str)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_num(v) for v in value]
    try:
        return float(value)
    except Exception:
        pass
    try:
        return [_num(v) for v in value]
    except Exception:
        return str(value)


def _clean(value):
    """JSON-safe conversion of an AE property value."""
    value = _num(value)
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return 0.0
    return value


def _shape_to_dict(value):
    if value is None:
        return None
    try:
        vertices = [_clean([v[0], v[1]]) for v in value.vertices]
        in_tangents = [_clean([v[0], v[1]]) for v in value.in_tangents]
        out_tangents = [_clean([v[0], v[1]]) for v in value.out_tangents]
        closed = bool(value.closed)
    except Exception:
        return None
    return {
        "vertices": vertices,
        "inTangents": in_tangents,
        "outTangents": out_tangents,
        "closed": closed,
    }


def _keyframes(prop):
    keys = []
    try:
        source = list(prop.keyframes)
    except Exception:
        return keys
    for key in source:
        in_ease = _eases(_get(key, "in_temporal_ease"))
        out_ease = _eases(_get(key, "out_temporal_ease"))
        keys.append(
            {
                "t": _clean(_get(key, "time", 0.0)),
                "v": _clean(_get(key, "value")),
                "inInterp": INTERPOLATION.get(
                    int(_get(key, "in_interpolation_type", 6613) or 6613), "BEZIER"
                ),
                "outInterp": INTERPOLATION.get(
                    int(_get(key, "out_interpolation_type", 6613) or 6613), "BEZIER"
                ),
                "inEase": in_ease,
                "outEase": out_ease,
            }
        )
    return keys


def _eases(ease_list):
    result = []
    try:
        for ease in ease_list or []:
            result.append(
                {
                    "speed": _clean(_get(ease, "speed", 0.0)),
                    "influence": _clean(_get(ease, "influence", 33.0)),
                }
            )
    except Exception:
        return []
    return result


def _prop_dict(prop):
    """Serialise a leaf property (value + keyframes + metadata)."""
    value_type = int(_get(prop, "property_value_type", 0) or 0)
    try:
        value = prop.value
    except Exception:
        value = None
    if value_type == VT_SHAPE:
        value = _shape_to_dict(value)
    else:
        value = _clean(value)
    data = {
        "name": _get(prop, "name", ""),
        "match": _get(prop, "match_name", ""),
        "valueType": value_type,
        "value": value,
    }
    expression = _get(prop, "expression", None)
    if expression:
        data["expression"] = expression
    keys = _keyframes(prop)
    if keys:
        data["keys"] = keys
    return data


def _is_group(prop):
    """True when the object is a property group rather than a value."""
    if _get(prop, "property_value_type", None) is None:
        return True
    try:
        prop.value
    except Exception:
        return True
    return False


def _walk_children(group):
    try:
        return list(group.properties)
    except Exception:
        return []


def _transform(layer):
    out = {}
    group = _get(layer, "transform")
    if group is None:
        return out
    separated = False
    for prop in _walk_children(group):
        if _get(prop, "name", "") == "Position":
            separated = bool(_get(prop, "dimensions_separated", False))
            break
    for prop in _walk_children(group):
        name = _get(prop, "name", "")
        if name in SPLIT_POSITION_NAMES:
            if separated:
                out[name] = _prop_dict(prop)
            continue
        if name in TRANSFORM_NAMES and not _is_group(prop):
            data = _prop_dict(prop)
            if name == "Position" and separated:
                data["separated"] = True
            out[name] = data
    return out


def _camera_options(layer):
    out = {}
    group = _get(layer, "camera_options")
    if group is None:
        return out
    for prop in _walk_children(group):
        if not _is_group(prop):
            out[_get(prop, "name", "")] = _prop_dict(prop)
    return out


def _effects(layer):
    effects = []
    for effect in _get(layer, "effects", None) or []:
        params = []
        for prop in _walk_children(effect):
            if _is_group(prop):
                # "Effect Built In Params" (compositing options) and nested
                # parameter groups; both are mirrored by the JSX builder when
                # they carry ADBE match names, skipped otherwise.
                if _get(prop, "match_name", "").startswith("ADBE Effect Built"):
                    continue
                for child in _walk_children(prop):
                    if not _is_group(child):
                        params.append(_prop_dict(child))
                continue
            params.append(_prop_dict(prop))
        effects.append(
            {
                "name": _get(effect, "name", ""),
                "match": _get(effect, "match_name", ""),
                "enabled": bool(_get(effect, "enabled", True)),
                "params": params,
            }
        )
    return effects


def _masks(layer):
    masks = []
    for mask in _get(layer, "masks", None) or []:
        item = {
            "name": _get(mask, "name", "Mask"),
            "mode": int(_get(mask, "mask_mode", 6813) or 6813),
            "inverted": bool(_get(mask, "inverted", False)),
        }
        for prop in _walk_children(mask):
            name = _get(prop, "name", "")
            if name in ("Mask Path", "Mask Feather", "Mask Opacity", "Mask Expansion"):
                item[name] = _prop_dict(prop)
        masks.append(item)
    return masks


# ---------------------------------------------------------------------------
# Shape layers
# ---------------------------------------------------------------------------

# Vector graphic groups that py-aep exposes inside a shape layer's Contents.
SHAPE_LEAF_GROUPS = {
    "ADBE Vector Graphic - Stroke",
    "ADBE Vector Graphic - Fill",
    "ADBE Vector Graphic - G-Stroke",
    "ADBE Vector Graphic - G-Fill",
    "ADBE Vector Shape - Group",
}


def _shape_contents(group, depth=0):
    """Walk the vectors group; returns a list of shape items for the builder."""
    items = []
    for prop in _walk_children(group):
        match = _get(prop, "match_name", "")
        name = _get(prop, "name", "")
        if match == "ADBE Vector Group":
            item = {
                "kind": "group",
                "match": match,
                "name": name,
                "children": [],
                "transform": {},
            }
            inner = None
            transform_group = None
            for child in _walk_children(prop):
                child_match = _get(child, "match_name", "")
                if child_match == "ADBE Vectors Group" or _get(child, "name", "") == "Contents":
                    inner = child
                elif child_match == "ADBE Vector Transform Group":
                    transform_group = child
                elif child_match == "ADBE Vec3D Materials Group":
                    continue
            if inner is not None:
                item["children"] = _shape_contents(inner, depth + 1)
            if transform_group is not None:
                item["transform"] = {
                    _get(p, "name", ""): _prop_dict(p)
                    for p in _walk_children(transform_group)
                    if not _is_group(p)
                }
            items.append(item)
        elif match == "ADBE Vector Shape - Group":
            item = {"kind": "shape", "match": match, "name": name}
            for child in _walk_children(prop):
                child_match = _get(child, "match_name", "")
                if child_match == "ADBE Vector Shape":
                    item["path"] = _prop_dict(child)
                elif child_match == "ADBE Vector Shape Direction":
                    item["direction"] = _prop_dict(child)
            items.append(item)
        elif match in SHAPE_LEAF_GROUPS:
            item = {"kind": "leaf", "match": match, "name": name, "params": []}
            for child in _walk_children(prop):
                if _is_group(child):
                    # Dashes / Taper / Wave / Gradient: mirror when supported.
                    if _get(child, "match_name", "").startswith("ADBE Vector"):
                        sub = {"kind": "groupProps", "match": _get(child, "match_name", ""), "name": _get(child, "name", ""), "params": []}
                        for gc in _walk_children(child):
                            if not _is_group(gc):
                                sub["params"].append(_prop_dict(gc))
                        if sub["params"]:
                            item["params"].append(sub)
                    continue
                item["params"].append(_prop_dict(child))
            items.append(item)
        else:
            items.append(
                {
                    "kind": "unsupported",
                    "match": match,
                    "name": name,
                    "reason": "vector operator not supported",
                }
            )
    return items


def _shape_layer(layer):
    group = None
    for prop in _walk_children(layer):
        if _get(prop, "match_name", "") == "ADBE Root Vectors Group":
            group = prop
            break
    if group is None:
        return []
    return _shape_contents(group)


def _text(layer):
    for prop in _walk_children(layer):
        if _get(prop, "match_name", "") == "ADBE Text Properties":
            doc = None
            for child in _walk_children(prop):
                if _get(child, "match_name", "") == "ADBE Text Document":
                    try:
                        doc = child.value
                    except Exception:
                        doc = None
            if doc is None:
                return None
            return {
                "text": _get(doc, "text", ""),
                "font": _get(doc, "font", ""),
                "fontSize": _clean(_get(doc, "font_size", 0)),
                "fillColor": _clean(_get(doc, "fill_color", [1, 1, 1, 1])),
                "strokeColor": _clean(_get(doc, "stroke_color", [0, 0, 0, 1])),
                "applyFill": bool(_get(doc, "apply_fill", True)),
                "applyStroke": bool(_get(doc, "apply_stroke", False)),
                "justification": _get(doc, "justification", ""),
            }
    return None


def _source(layer):
    source = _get(layer, "source")
    if source is None:
        return None
    kind = type(source).__name__
    if kind == "CompItem":
        return {"type": "comp", "name": _get(source, "name", "")}
    if kind == "FootageItem":
        main = _get(source, "main_source")
        main_kind = type(main).__name__ if main is not None else ""
        file = _get(main, "file") if main is not None else _get(source, "file")
        color = _get(main, "color") if main is not None else None
        if main_kind == "SolidSource" or (file is None and color is not None):
            return {
                "type": "solid",
                "name": _get(source, "name", ""),
                "color": _clean(list(color)) if color else [1, 1, 1],
                "width": _clean(_get(source, "width", 0)),
                "height": _clean(_get(source, "height", 0)),
            }
        return {
            "type": "footage",
            "name": _get(source, "name", ""),
            "path": str(file) if file else None,
            "width": _clean(_get(source, "width", 0)),
            "height": _clean(_get(source, "height", 0)),
            "duration": _clean(_get(source, "duration", 0)),
            "fps": _clean(_get(source, "frame_rate", 0)),
        }
    return {"type": "unknown", "name": getattr(source, "name", "")}


def _layer_type(layer, source):
    cls = type(layer).__name__
    if cls == "CameraLayer":
        return "camera"
    if cls == "LightLayer":
        return "light"
    if cls == "TextLayer":
        return "text"
    if cls == "ShapeLayer":
        return "shape"
    if cls == "ParametricMeshLayer":
        return "mesh"
    if _get(layer, "adjustment_layer", False):
        return "adjustment"
    if source and source.get("type") == "solid" and _get(layer, "null_layer", False):
        return "null"
    if source and source.get("type") == "solid":
        return "solid"
    return "av"


def read_layer(layer):
    source = _source(layer)
    data = {
        "index": int(_get(layer, "index", 0) or 0),
        "name": _get(layer, "name", ""),
        "type": _layer_type(layer, source),
        "source": source,
        "threeD": bool(_get(layer, "three_d_layer", False) or _get(layer, "is_3d", False)),
        "blend": int(_get(layer, "blending_mode", 5212) or 5212),
        "parentIndex": (_get(layer.parent, "index") if _get(layer, "parent") else None),
        "inPoint": _clean(_get(layer, "in_point", 0.0)),
        "outPoint": _clean(_get(layer, "out_point", 0.0)),
        "startTime": _clean(_get(layer, "start_time", 0.0)),
        "stretch": _clean(_get(layer, "stretch", 100.0)),
        "enabled": bool(_get(layer, "enabled", True)),
        "autoOrient": int(_get(layer, "auto_orient", 4212) or 4212),
        "transform": _transform(layer),
        "effects": _effects(layer),
        "masks": _masks(layer),
    }
    matte_type = int(_get(layer, "track_matte_type", 5012) or 5012)
    matte_layer = _get(layer, "track_matte_layer")
    if matte_type != 5012 and matte_layer is not None:
        data["trackMatte"] = {
            "type": matte_type,
            "layerIndex": int(_get(matte_layer, "index", 0) or 0),
        }
    if data["type"] == "camera":
        data["camera"] = _camera_options(layer)
    if data["type"] == "text":
        text = _text(layer)
        if text:
            data["text"] = text
    if data["type"] == "shape":
        data["shapes"] = _shape_layer(layer)
    return data


def read_project(aep_path, project):
    """Build the scene description from a parsed py-aep project."""
    comps = []
    for comp in project.compositions:
        comp_data = {
            "name": _get(comp, "name", ""),
            "width": int(_get(comp, "width", 1920)),
            "height": int(_get(comp, "height", 1080)),
            "frameRate": float(_get(comp, "frame_rate", 30.0)),
            "duration": float(_get(comp, "duration", 10.0)),
            "background": _clean(_get(comp, "bg_color", [0, 0, 0])),
            "shutterAngle": _clean(_get(comp, "shutter_angle", 180.0)),
            "motionBlur": bool(_get(comp, "motion_blur", False)),
            "layers": [],
        }
        for layer in _get(comp, "layers", []) or []:
            try:
                comp_data["layers"].append(read_layer(layer))
            except Exception as exc:  # keep going: one bad layer must not stop
                comp_data["layers"].append(
                    {
                        "index": int(_get(layer, "index", 0) or 0),
                        "name": _get(layer, "name", ""),
                        "type": "error",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
        comps.append(comp_data)

    return {
        "schema": SCHEMA,
        "source": str(aep_path),
        "project": {
            "bitDepth": int(_get(project, "bits_per_channel", 8) or 8),
            "comps": len(comps),
        },
        "comps": comps,
    }
