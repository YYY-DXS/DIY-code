"""Translate AE enum values and effect parameters to EffectCraft names.

EffectCraft implements the After Effects popup enums with the same 1-based
values that the AEP stores, so enum payloads are copied verbatim. The
interesting part is *which* EffectCraft parameter an AE parameter belongs to:
AEP parameter names are localised (Chinese here), while EffectCraft exposes
untranslated ADBE property names and, for effects with parameter groups,
nested property paths such as ``Master > Exposure``.

py-aep ships Adobe's effect templates which contain the untranslated parameter
names keyed by match name (see :mod:`aep2ec.effectdefs`); EffectCraft's real
property tree is probed once and cached (see :mod:`aep2ec.ec`). Matching
therefore happens on the English names plus the ADBE match-name numbering,
never on the localised text.
"""

from __future__ import annotations

import re

# AE blend-mode constants -> EffectCraft BlendingMode member names.
BLEND_MODES = {
    5212: "NORMAL",
    5213: "DISSOLVE",
    5214: "DANCING_DISSOLVE",
    5215: "DARKEN",
    5216: "MULTIPLY",
    5217: "LINEAR_BURN",
    5218: "COLOR_BURN",
    5219: "CLASSIC_COLOR_BURN",
    5220: "ADD",
    5221: "LIGHTEN",
    5222: "SCREEN",
    5223: "LINEAR_DODGE",
    5224: "COLOR_DODGE",
    5225: "CLASSIC_COLOR_DODGE",
    5226: "OVERLAY",
    5227: "SOFT_LIGHT",
    5228: "HARD_LIGHT",
    5229: "LINEAR_LIGHT",
    5230: "VIVID_LIGHT",
    5231: "PIN_LIGHT",
    5232: "HARD_MIX",
    5233: "DIFFERENCE",
    5234: "CLASSIC_DIFFERENCE",
    5235: "EXCLUSION",
    5236: "HUE",
    5237: "SATURATION",
    5238: "COLOR",
    5239: "LUMINOSITY",
    5240: "STENCIL_ALPHA",
    5241: "STENCIL_LUMA",
    5242: "SILHOUETE_ALPHA",
    5243: "SILHOUETTE_LUMA",
    5244: "ALPHA_ADD",
    5245: "LUMINESCENT_PREMUL",
    5246: "LIGHTER_COLOR",
    5247: "DARKER_COLOR",
    5248: "SUBTRACT",
    5249: "DIVIDE",
}

TRACK_MATTES = {
    5012: "NO_TRACK_MATTE",
    5013: "ALPHA",
    5014: "ALPHA_INVERTED",
    5015: "LUMA",
    5016: "LUMA_INVERTED",
}

AUTO_ORIENT = {
    4212: "NO_AUTO_ORIENT",
    4213: "ALONG_PATH",
    4214: "CAMERA_OR_POINT_OF_INTEREST",
    4215: "CHARACTERS_TOWARD_CAMERA",
}

# Effects whose AE match name differs from EffectCraft's display name.
EFFECT_ALIASES = {
    "APC Vegas": "Vegas",
    "ADBE Vegas": "Vegas",
    "ADBE Box Blur2": "Box Blur",
    "ADBE Brightness & Contrast 2": "Brightness & Contrast",
    "ADBE Color Balance 2": "Color Balance",
    "ADBE Difference Matte2": "Difference Matte",
    "ADBE Noise Alpha2": "Noise Alpha",
    "ADBE Noise HLS Auto2": "Noise HLS Auto",
    "ADBE Noise HLS2": "Noise HLS",
    "ADBE Noise2": "Noise",
    "ADBE Set Matte3": "Set Matte",
    "ADBE Threshold2": "Threshold",
    "ADBE Unsharp Mask2": "Unsharp Mask",
    # Expression controls (pseudo effects) keep their EffectCraft control name.
    "ADBE Slider Control": "Slider Control",
    "ADBE Color Control": "Color Control",
    "ADBE Checkbox Control": "Checkbox Control",
    "ADBE Point Control": "Point Control",
    "ADBE Angle Control": "Angle Control",
    "ADBE Layer Control": "Layer Control",
    "ADBE Dropdown Control": "Dropdown Menu Control",
}

# AE property value types.
VT_LAYER_INDEX = 6421
VT_MASK_INDEX = 6422
VT_COLOR = 6418
VT_SHAPE = 6423
VT_SPATIAL = {6413, 6414, 6415, 6416}
VT_ONE_D = {6417, 6412}

# EffectCraft catalog parameter types -> accepted AE value types.
TYPE_COMPAT = {
    "layer": {VT_LAYER_INDEX},
    "color": {VT_COLOR},
    "vec2": VT_SPATIAL,
    "vec3": VT_SPATIAL,
    "scalar": VT_ONE_D | {VT_MASK_INDEX, VT_LAYER_INDEX},
    "enum": VT_ONE_D,
    "bool": VT_ONE_D,
    "path": {VT_SHAPE},
}


def normalize(name: str) -> str:
    """Lower-case alphanumerics only, for fuzzy name comparisons."""
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def match_number(match_name: str) -> str:
    """'APC Vegas-0024' -> '24', 'ec.blur.ccradialfast-0002' -> '2'."""
    found = re.search(r"-(\d{3,})$", match_name or "")
    if not found:
        return ""
    return str(int(found.group(1)))


class EffectCatalog:
    """Index of EffectCraft's effect catalog (``effect.list`` output)."""

    def __init__(self, entries):
        self.entries = list(entries or [])
        self.by_name = {}
        self.by_id = {}
        for entry in self.entries:
            self.by_id[entry.get("id", "")] = entry
            self.by_name.setdefault(entry.get("name", "").lower(), entry)

    def effect(self, ae_match: str, ae_name: str, display: str):
        """Resolve an AE effect to an EffectCraft catalog entry."""
        alias = EFFECT_ALIASES.get(ae_match)
        candidates = [c for c in (alias, display, ae_name) if c]
        for candidate in candidates:
            entry = self.by_name.get(candidate.lower())
            if entry:
                return entry
        for key in (ae_match, f"ADBE {ae_name}"):
            entry = self.by_id.get(key)
            if entry:
                return entry
        target = normalize(display or ae_name)
        if target:
            best = None
            for entry in self.entries:
                name = normalize(entry.get("name", ""))
                if name == target:
                    return entry
                if target and (target in name or name in target):
                    if best is None or abs(len(name) - len(target)) < abs(
                        len(normalize(best.get("name", ""))) - len(target)
                    ):
                        best = entry
            if best:
                return best
        return None


def _score(ae_param, english_name, ec_param, ae_match):
    """Score how likely ``ae_param`` maps to ``ec_param`` (0 = no match)."""
    a = normalize(english_name)
    b = normalize(ec_param.get("name", ""))
    if not a or not b:
        return 0
    if a == b:
        score = 100
    elif b.endswith(a) or a.endswith(b):
        score = 90
    elif a in b or b in a:
        score = 80
    else:
        score = 0
    if not score:
        ae_number = match_number(ae_match)
        if ae_number and ae_number == match_number(ec_param.get("match", "")):
            score = 70
    if not score:
        return 0
    # prefer the parameter whose kind agrees with the AE value type
    ec_type = ec_param.get("type", "")
    value_type = int(ae_param.get("valueType", 0) or 0)
    if ec_type == "layer" and value_type == VT_LAYER_INDEX:
        score += 5
    elif ec_type == "color" and value_type == VT_COLOR:
        score += 5
    elif ec_type == "vec2" and value_type in VT_SPATIAL:
        score += 5
    elif ec_type in ("scalar", "enum", "bool") and value_type in VT_ONE_D:
        score += 5
    elif ec_type in ("scalar", "enum") and value_type == VT_MASK_INDEX:
        score += 1
    return score


def compatible(ae_value_type: int, ec_type: str) -> bool:
    accepted = TYPE_COMPAT.get(ec_type)
    if accepted is None:
        return True
    return ae_value_type in accepted


def map_effect(ec_params, ae_effect, definitions):
    """Resolve parameters of one AE effect against its EffectCraft parameter tree.

    ``ec_params`` items need ``name``, ``path`` (list), ``type`` and ``match``.
    Returns ``(params, warnings)``.
    """
    warnings = []
    params = []
    ae_params = [
        p
        for p in ae_effect.get("params", [])
        if p.get("valueType") != 6412 or p.get("keys")
    ]
    used = set()
    for ae in ae_params:
        english = definitions.get(ae.get("match", "")) or ae.get("name", "")
        best = None
        best_score = 0
        for index, ec in enumerate(ec_params):
            if index in used:
                continue
            if not compatible(int(ae.get("valueType", 0) or 0), ec.get("type", "")):
                continue
            score = _score(ae, english, ec, ae.get("match", ""))
            if score > best_score:
                best, best_score = index, score
        if best is None:
            warnings.append(
                f"effect {ae_effect.get('name')}: parameter '{english or ae.get('name')}' "
                f"({ae.get('match')}) has no EffectCraft counterpart"
            )
            continue
        used.add(best)
        ec = ec_params[best]
        params.append(
            {
                "name": ec.get("name", ""),
                "path": ec.get("path") or [ec.get("name", "")],
                "ecType": ec.get("type", ""),
                "value": ae.get("value"),
                "keys": ae.get("keys", []),
                "aeName": english or ae.get("name", ""),
                "aeMatch": ae.get("match", ""),
            }
        )
    return params, warnings
