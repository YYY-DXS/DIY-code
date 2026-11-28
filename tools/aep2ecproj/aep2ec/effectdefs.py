"""English effect/parameter names for After Effects effects.

py-aep ships Adobe's baked ``.sspc`` effect templates (``py_aep/data/effects``).
Each template contains the parameter tree with the *untranslated* parameter
names and match names, which is exactly what we need to map a localised
(Chinese, Japanese, ...) AEP onto EffectCraft's English property names.

Only the effect being converted is parsed, so a conversion stays fast.
"""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

from py_aep.binary.chunk import read_chunks
from py_aep.data.builtin_effects import BUILTIN_EFFECTS, EFFECTS_DIR
from py_aep.parsers.effect import parse_effect_param_defs


def _file_for_match_name(match_name: str) -> Path | None:
    """Return the .sspc template for an effect match name, if bundled."""
    # Builtin effects are stored as ``<match name>.sspc`` with '/' -> '_'.
    filename = match_name.replace("/", "_") + ".sspc"
    path = EFFECTS_DIR / filename
    return path if path.exists() else None


@lru_cache(maxsize=256)
def effect_template(match_name: str) -> dict | None:
    """Return ``{"display": str, "params": {match_name: english_name}}``.

    ``None`` when py-aep has no baked template for the effect (third-party
    plug-ins such as the CC effects).
    """
    path = _file_for_match_name(match_name)
    if path is None:
        return None
    try:
        raw = path.read_bytes()
        roots = read_chunks(io.BytesIO(raw), len(raw))
        if not roots:
            return None
        param_defs = parse_effect_param_defs(roots[0].chunks, 0)
    except Exception:  # pragma: no cover - defensive: a corrupt template
        return None
    params = {
        match: (definition or {}).get("name") or ""
        for match, definition in param_defs.items()
    }
    return {
        "display": BUILTIN_EFFECTS.get(match_name, match_name),
        "params": params,
    }


def display_name(match_name: str, fallback: str = "") -> str:
    template = effect_template(match_name)
    if template and template["display"]:
        return template["display"]
    return fallback or match_name


def param_name(match_name: str, parameter_match: str, fallback: str = "") -> str:
    template = effect_template(match_name)
    if template:
        name = template["params"].get(parameter_match)
        if name:
            return name
    return fallback
