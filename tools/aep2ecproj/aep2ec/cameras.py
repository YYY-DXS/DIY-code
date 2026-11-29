# -*- coding: utf-8 -*-
"""Parent baking for cameras.

EffectCraft aims a parented camera at the point of interest in world space,
while After Effects transforms that point with the parent. A camera riding a
rotating null therefore ends up pointing away from the artwork. Sampling the
parent transform into world-space Position / Point of Interest keys keeps the
shot framed and preserves the orbit.
"""

from __future__ import annotations

import math


def _value_at(data, t, default):
    """Linear interpolation of a property dict's keyframes at time t."""
    keys = (data or {}).get("keys")
    if not keys:
        value = (data or {}).get("value")
        return value if value is not None else default
    if t <= keys[0]["t"]:
        return keys[0]["v"]
    if t >= keys[-1]["t"]:
        return keys[-1]["v"]
    for i in range(len(keys) - 1):
        a, b = keys[i], keys[i + 1]
        if a["t"] <= t <= b["t"]:
            span = b["t"] - a["t"]
            f = 0.0 if span <= 0 else (t - a["t"]) / span
            av, bv = a["v"], b["v"]
            if isinstance(av, (int, float)) and isinstance(bv, (int, float)):
                return av + (bv - av) * f
            return [x + (y - x) * f for x, y in zip(av, bv)]
    return keys[-1]["v"]


def _matmul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _euler_matrix(rot_deg):
    """Z * Y * X rotation matrix as a 3x3 list of rows."""
    x, y, z = (math.radians(v) for v in rot_deg)
    cx, sx = math.cos(x), math.sin(x)
    cy, sy = math.cos(y), math.sin(y)
    cz, sz = math.cos(z), math.sin(z)
    rx = [[1, 0, 0], [0, cx, -sx], [0, sx, cx]]
    ry = [[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]]
    rz = [[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]]
    return _matmul(rz, _matmul(ry, rx))


def _as3(value, fill=0.0):
    if isinstance(value, (int, float)):
        return [float(value)] * 3
    if not isinstance(value, (list, tuple)):
        return [fill, fill, fill]
    out = [float(v) for v in value[:3]]
    while len(out) < 3:
        out.append(fill)
    return out


def _apply(m, v, pivot):
    return [sum(m[i][j] * (v[j] - pivot[j]) for j in range(3)) for i in range(3)]


def bake_camera_parents(scene, warnings, sample_fps=30.0):
    for comp in scene["comps"]:
        layers = {layer["index"]: layer for layer in comp["layers"]}
        duration = comp.get("duration") or 10.0
        for layer in comp["layers"]:
            if layer.get("type") != "camera" or layer.get("parentIndex") is None:
                continue
            parent = layers.get(layer["parentIndex"])
            if not parent:
                continue
            transform = parent.get("transform") or {}
            orientation = transform.get("Orientation") or {}
            rotation = transform.get("Rotation") or {}
            has_rotation = bool(
                orientation.get("keys")
                or any(orientation.get("value") or [])
                or any(rotation.get("value") or [])
                or rotation.get("keys")
            )
            if not has_rotation:
                continue

            parent_pos = transform.get("Position") or {}
            parent_anchor = _as3((transform.get("Anchor Point") or {}).get("value"), 0.0)
            parent_scale = [
                v / 100.0 for v in _as3((transform.get("Scale") or {}).get("value"), 100.0)
            ]
            cam_transform = layer.setdefault("transform", {})
            cam_pos = cam_transform.get("Position") or {"value": [0, 0, 0]}
            cam_poi = cam_transform.get("Point of Interest") or {"value": [0, 0, 0]}

            steps = max(2, int(duration * sample_fps) + 1)
            positions, pois = [], []
            for i in range(steps):
                t = duration * i / (steps - 1)
                rot = _as3(_value_at(orientation, t, [0, 0, 0]))
                m = _euler_matrix(rot)
                base = _as3(_value_at(parent_pos, t, [0, 0, 0]))
                local = _as3(_value_at(cam_pos, t, [0, 0, 0]))
                poi_local = _as3(_value_at(cam_poi, t, [0, 0, 0]))
                # parent = T(position) * R * S * T(-anchor)
                local_v = [(local[j] - parent_anchor[j]) * parent_scale[j] for j in range(3)]
                poi_v = [(poi_local[j] - parent_anchor[j]) * parent_scale[j] for j in range(3)]
                pos = [base[k] + _apply(m, local_v, [0, 0, 0])[k] for k in range(3)]
                poi = [base[k] + _apply(m, poi_v, [0, 0, 0])[k] for k in range(3)]
                positions.append([round(v, 4) for v in pos])
                pois.append([round(v, 4) for v in poi])

            def keys_for(values):
                return [
                    {"t": duration * i / (steps - 1), "v": values[i],
                     "inInterp": "LINEAR", "outInterp": "LINEAR"}
                    for i in range(steps)
                ]

            cam_transform["Position"] = {
                "name": "Position", "match": "ADBE Position", "valueType": 6413,
                "value": positions[0], "keys": keys_for(positions),
            }
            cam_transform["Point of Interest"] = {
                "name": "Point of Interest", "match": "ADBE Anchor Point", "valueType": 6413,
                "value": pois[0], "keys": keys_for(pois),
            }
            layer["parentIndex"] = None
            warnings.append(
                f"camera '{layer.get('name')}': parent transform baked into world-space "
                f"Position/Point of Interest ({steps} samples)"
            )
