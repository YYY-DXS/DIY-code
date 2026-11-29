"""Turn the scene description into an EffectCraft JSX build script."""

from __future__ import annotations

import json
from pathlib import Path

from . import cameras, effectdefs, mapping

# ---------------------------------------------------------------------------
# Scene preparation (resolving names, assets and effects)
# ---------------------------------------------------------------------------


def _unique_names(comps):
    """Rename duplicate composition names, returning a rename map."""
    seen = {}
    rename = {}
    for comp in comps:
        original = comp["name"]
        count = seen.get(original, 0) + 1
        seen[original] = count
        name = original if count == 1 else f"{original} ({count})"
        if name != original:
            rename.setdefault(original, name)
        comp["name"] = name
    return rename


def _sort_comps(comps):
    """Order comps so nested comps are created before their parents."""
    by_name = {c["name"]: c for c in comps}
    order = []
    state = {}

    def visit(name):
        if state.get(name) == "done" or name not in by_name:
            return
        if state.get(name) == "visiting":
            return  # cycle: keep the original order
        state[name] = "visiting"
        comp = by_name[name]
        for layer in comp.get("layers", []):
            source = layer.get("source") or {}
            if source.get("type") == "comp":
                visit(source.get("name"))
        state[name] = "done"
        order.append(comp)

    for comp in comps:
        visit(comp["name"])
    return order


def _find_asset(path, aep_dir, assets_dir):
    if not path:
        return None
    raw = Path(path)
    candidates = [raw]
    if raw.name:
        candidates += [
            aep_dir / raw.name,
            aep_dir / "(素材)" / raw.name,
            aep_dir / "assets" / raw.name,
        ]
        if assets_dir:
            candidates.append(Path(assets_dir) / raw.name)
    for candidate in candidates:
        try:
            if candidate.exists():
                return candidate
        except OSError:
            continue
    if raw.name:
        try:
            for idx, candidate in enumerate(aep_dir.rglob(raw.name)):
                if idx > 5000:
                    break
                if candidate.exists():
                    return candidate
        except OSError:
            pass
    return None


def _ec_type(vt: int) -> str:
    if vt == 6421:
        return "layer"
    if vt == 6418:
        return "color"
    if vt in (6413, 6414, 6415, 6416):
        return "vec2"
    if vt == 6422:
        return "scalar"
    return "scalar"


def _ec_param_list(entry, probed):
    """Return EffectCraft parameters as ``{name, path, type, match}``.

    The probed tree is authoritative: it carries nested group paths and
    properties that the catalog omits. The catalog is the fallback when
    probing was not possible.
    """
    if probed and probed.get("props"):
        return [
            {
                "name": p.get("name", ""),
                "path": p.get("path") or [p.get("name", "")],
                "type": _ec_type(int(p.get("vt") or 0)),
                "match": p.get("match", ""),
            }
            for p in probed["props"]
        ]
    return [
        {
            "name": p.get("name", ""),
            "path": [p.get("name", "")],
            "type": p.get("type", ""),
            "match": "",
        }
        for p in entry.get("params", []) or []
    ]


def _vec(value, dims, fill=0.0):
    if not isinstance(value, list):
        return value
    out = list(value[:dims])
    while len(out) < dims:
        out.append(fill)
    return out


def _scale_param(item, factor):
    """Scale a scalar parameter value and its keyframes in place."""
    if isinstance(item.get("value"), (int, float)):
        item["value"] = item["value"] * factor
    for key in item.get("keys", []) or []:
        if isinstance(key.get("v"), (int, float)):
            key["v"] = key["v"] * factor


def _normalize_transform(transform, three_d):
    """Force 2D/3D array lengths, keeping separated Position dimensions."""
    dims = 3 if three_d else 2
    separated = bool((transform.get("Position") or {}).get("separated"))
    result = {}
    for name, data in transform.items():
        if name in ("X Position", "Y Position", "Z Position") and not separated:
            continue
        data = dict(data)
        if name in ("Position", "Scale", "Anchor Point") and not (
            name == "Position" and separated
        ):
            fill = 100.0 if name == "Scale" else 0.0
            data["value"] = _vec(data.get("value"), dims, fill)
            for key in data.get("keys", []):
                key["v"] = _vec(key.get("v"), dims, fill)
        result[name] = data
    return result


def prepare(scene, catalog, probed, assets_dir=None):
    """Resolve names/effects in place and return the warning list."""
    warnings = []
    aep_dir = Path(scene["source"]).resolve().parent
    scene["assetsDir"] = assets_dir

    rename = _unique_names(scene["comps"])
    if rename:
        for comp in scene["comps"]:
            for layer in comp["layers"]:
                source = layer.get("source") or {}
                if source.get("type") == "comp" and source.get("name") in rename:
                    source["name"] = rename[source["name"]]

    # --- assets -----------------------------------------------------------
    assets = {}
    next_id = 1
    for comp in scene["comps"]:
        for layer in comp["layers"]:
            source = layer.get("source") or {}
            if source.get("type") != "footage":
                continue
            resolved = _find_asset(source.get("path"), aep_dir, assets_dir)
            key = str(resolved) if resolved else f"missing:{source.get('name')}"
            if key not in assets:
                assets[key] = {
                    "id": f"asset{next_id}",
                    "path": str(resolved) if resolved else None,
                    "name": source.get("name", ""),
                    "width": source.get("width", 0),
                    "height": source.get("height", 0),
                }
                next_id += 1
            source["assetId"] = assets[key]["id"]
            if resolved is None:
                warnings.append(
                    f"asset not found: {source.get('path')} ({source.get('name')})"
                )
    scene["assets"] = list(assets.values())

    # --- comps and layers -------------------------------------------------
    scene["comps"] = _sort_comps(scene["comps"])
    for comp in scene["comps"]:
        for layer in comp["layers"]:
            layer["blendName"] = mapping.BLEND_MODES.get(
                int(layer.get("blend", 5212) or 5212), "NORMAL"
            )
            layer["autoOrientName"] = mapping.AUTO_ORIENT.get(
                int(layer.get("autoOrient", 4212) or 4212), "NO_AUTO_ORIENT"
            )
            matte = layer.get("trackMatte")
            if matte:
                matte["name"] = mapping.TRACK_MATTES.get(
                    int(matte.get("type", 5012) or 5012), "NO_TRACK_MATTE"
                )
            if layer.get("transform"):
                layer["transform"] = _normalize_transform(
                    layer["transform"], bool(layer.get("threeD"))
                )

    # Cameras riding a rotating parent are baked into world space (see cameras.py).
    cameras.bake_camera_parents(scene, warnings)

    # --- effects ----------------------------------------------------------
    effect_pairs = []
    for comp in scene["comps"]:
        for layer in comp["layers"]:
            for ae_effect in layer.get("effects", []) or []:
                match = ae_effect.get("match", "")
                display = effectdefs.display_name(match, ae_effect.get("name", ""))
                entry = catalog.effect(match, ae_effect.get("name", ""), display)
                effect_pairs.append((ae_effect, entry, match))
                if entry is None:
                    warnings.append(
                        f"effect not supported by EffectCraft: {ae_effect.get('name')} "
                        f"({match}) on layer '{layer.get('name')}'"
                    )

    resolved = 0
    for ae_effect, entry, match in effect_pairs:
        if entry is None:
            continue
        template = effectdefs.effect_template(match)
        definitions = (template or {}).get("params", {})
        ec_params = _ec_param_list(entry, probed.get(entry.get("name", "")))
        params, param_warnings = mapping.map_effect(ec_params, ae_effect, definitions)
        warnings.extend(param_warnings)
        if match in ("APC Vegas", "ADBE Vegas"):
            for item in params:
                # AE's Threshold is 0-255 and Tolerance 0-5, EffectCraft's are
                # 0-100 and 0-1 (see the parameter ranges in Adobe's template).
                if item["aeMatch"].endswith("-0012"):
                    _scale_param(item, 100.0 / 255.0)
                elif item["aeMatch"].endswith("-0016"):
                    _scale_param(item, 1.0 / 5.0)
        ae_effect["ecName"] = entry.get("name", "")
        ae_effect["paramTotal"] = len(ae_effect.get("params", []))
        ae_effect["params"] = params
        resolved += 1
    scene["stats"] = {
        "comps": len(scene["comps"]),
        "layers": sum(len(c["layers"]) for c in scene["comps"]),
        "effects": sum(
            len(layer.get("effects", []) or [])
            for comp in scene["comps"]
            for layer in comp["layers"]
        ),
        "effectsResolved": resolved,
    }
    return warnings


# ---------------------------------------------------------------------------
# JSX emission
# ---------------------------------------------------------------------------

JSX_TEMPLATE = r"""// Generated by aep2ec -- After Effects project -> EffectCraft project
app.newProject();
var P = app.project;
var SCENE = __SCENE__;
var OUT = __OUT__;
var WARN = [];
function warn(message) { WARN.push(message); writeLn('aep2ec warning: ' + message); }
function isArray(v) { return v instanceof Array; }

var comps = {};
var layerMaps = {};
var footage = {};

// ---- compositions --------------------------------------------------------
for (var ci = 0; ci < SCENE.comps.length; ci++) {
  var cs = SCENE.comps[ci];
  try {
    var comp = P.items.addComp(cs.name, cs.width, cs.height, 1, cs.duration, cs.frameRate);
    try { comp.bgColor = cs.background; } catch (e) {}
    try { comp.shutterAngle = cs.shutterAngle; } catch (e) {}
    try { comp.motionBlur = !!cs.motionBlur; } catch (e) {}
    comps[cs.name] = comp;
    layerMaps[cs.name] = {};
  } catch (e) {
    warn('comp ' + cs.name + ': ' + e);
  }
}

// ---- footage -------------------------------------------------------------
for (var ai = 0; ai < SCENE.assets.length; ai++) {
  var asset = SCENE.assets[ai];
  if (!asset.path) { continue; }
  try {
    footage[asset.id] = P.importFile(new ImportOptions(new File(asset.path)));
  } catch (e) {
    warn('import ' + asset.path + ': ' + e);
  }
}

// ---- helpers -------------------------------------------------------------
function easeList(list, dims) {
  var out = [];
  if (!list || !list.length) { return out; }
  for (var i = 0; i < dims; i++) {
    var e = list[Math.min(i, list.length - 1)];
    out.push(new KeyframeEase(e.speed, e.influence));
  }
  return out;
}

function dimsOf(data) {
  if (data && isArray(data.value)) { return data.value.length; }
  if (data && data.keys && data.keys.length && isArray(data.keys[0].v)) {
    return data.keys[0].v.length;
  }
  return 1;
}

function setValue(pr, data, label) {
  if (!pr || !data) { return; }
  var keys = data.keys || [];
  var value = data.value;
  if (!keys.length) {
    if (value !== null && value !== undefined) {
      try { pr.setValue(value); }
      catch (e) { warn('set ' + label + ': ' + e); }
    }
    return;
  }
  for (var i = 0; i < keys.length; i++) {
    try { pr.setValueAtTime(keys[i].t, keys[i].v); }
    catch (e) { warn('key ' + label + ' @' + keys[i].t + ': ' + e); }
  }
  var dims = dimsOf(data);
  for (var k = 1; k <= pr.numKeys; k++) {
    var key = keys[k - 1];
    if (!key) { continue; }
    try {
      pr.setInterpolationTypeAtKey(
        k,
        KeyframeInterpolationType[key.inInterp || 'BEZIER'],
        KeyframeInterpolationType[key.outInterp || 'BEZIER']
      );
    } catch (e) { warn('interpolation ' + label + ': ' + e); }
    try {
      if (key.inEase && key.inEase.length) {
        pr.setTemporalEaseAtKey(k, easeList(key.inEase, dims), easeList(key.outEase || key.inEase, dims));
      }
    } catch (e) { warn('ease ' + label + ': ' + e); }
  }
}

function setExpression(pr, data, label) {
  if (!pr || !data || !data.expression) { return; }
  try { pr.expression = data.expression; }
  catch (e) { warn('expression ' + label + ': ' + e + ' :: ' + data.expression); }
}

function propAt(target, path) {
  var pr = target;
  for (var i = 0; i < path.length; i++) {
    if (!pr) { return null; }
    try { pr = pr.property(path[i]); } catch (e) { return null; }
  }
  return pr;
}

function makeShape(data) {
  var shape = new Shape();
  shape.vertices = data.vertices || [];
  shape.inTangents = data.inTangents || [];
  shape.outTangents = data.outTangents || [];
  shape.closed = !!data.closed;
  return shape;
}

function applyTransform(L, transform, isCamera) {
  var group = null;
  try { group = L.property('Transform'); } catch (e) { return; }
  var position = transform['Position'];
  if (position && position.separated) {
    try { group.property('Position').dimensionsSeparated = true; }
    catch (e) { warn('separate position dimensions: ' + e); }
  }
  for (var name in transform) {
    if (!transform.hasOwnProperty(name)) { continue; }
    if (name === 'Position' && position && position.separated) { continue; }
    var data = transform[name];
    var pr = null;
    try { pr = group.property(name); } catch (e) { pr = null; }
    if (!pr) {
      // Cameras have no Scale/Opacity in After Effects either.
      if (!(isCamera && (name === 'Scale' || name === 'Opacity'))) {
        warn('transform property missing: ' + name);
      }
      continue;
    }
    setValue(pr, data, name);
    setExpression(pr, data, name);
  }
}

function applyMasks(L, masks) {
  var group = null;
  try { group = L.property('Masks'); } catch (e) { return; }
  for (var i = 0; i < masks.length; i++) {
    var spec = masks[i];
    var mask = null;
    try { mask = group.addProperty('Mask'); } catch (e) { warn('mask: ' + e); continue; }
    try { mask.name = spec.name; } catch (e) {}
    if (spec.mode) { try { mask.maskMode = spec.mode; } catch (e) { warn('mask mode: ' + e); } }
    var path = spec['Mask Path'];
    if (path && path.value) {
      try { mask.property('Mask Path').setValue(makeShape(path.value)); }
      catch (e) { warn('mask path: ' + e); }
    }
    if (spec['Mask Feather']) { setValue(mask.property('Mask Feather'), spec['Mask Feather'], 'mask feather'); }
    if (spec['Mask Opacity']) { setValue(mask.property('Mask Opacity'), spec['Mask Opacity'], 'mask opacity'); }
    if (spec['Mask Expansion']) { setValue(mask.property('Mask Expansion'), spec['Mask Expansion'], 'mask expansion'); }
  }
}

function addLeafParams(target, params) {
  for (var i = 0; i < params.length; i++) {
    var spec = params[i];
    if (spec.kind === 'groupProps') {
      var grp = null;
      try { grp = target.property(spec.name); } catch (e) { grp = null; }
      if (grp) { addLeafParams(grp, spec.params || []); }
      continue;
    }
    var pr = null;
    try { pr = target.property(spec.name); } catch (e) { pr = null; }
    if (!pr) {
      if (spec.name !== 'Blend Mode' && !/^(Dash|Gap) \d/.test(spec.name)) {
        warn('shape parameter missing: ' + spec.name);
      }
      continue;
    }
    if (spec.name === 'Blend Mode') { continue; }
    setValue(pr, spec, 'shape ' + spec.name);
  }
}

function addShapeItems(group, items) {
  for (var i = 0; i < items.length; i++) {
    var item = items[i];
    if (item.kind === 'group') {
      var groupProp = null;
      try { groupProp = group.addProperty('ADBE Vector Group'); } catch (e) { warn('shape group: ' + e); continue; }
      try { groupProp.name = item.name; } catch (e) {}
      if (item.transform) {
        var transformGroup = null;
        try { transformGroup = groupProp.property('Transform'); } catch (e) { transformGroup = null; }
        if (transformGroup) {
          for (var tname in item.transform) {
            if (!item.transform.hasOwnProperty(tname)) { continue; }
            var tpr = null;
            try { tpr = transformGroup.property(tname); } catch (e) { tpr = null; }
            if (tpr) { setValue(tpr, item.transform[tname], 'shape transform ' + tname); }
          }
        }
      }
      var inner = null;
      try { inner = groupProp.property('Contents'); } catch (e) { inner = null; }
      if (inner) { addShapeItems(inner, item.children || []); }
    } else if (item.kind === 'shape') {
      var shapeGroup = null;
      try { shapeGroup = group.addProperty('ADBE Vector Shape - Group'); } catch (e) { warn('shape path: ' + e); continue; }
      try { shapeGroup.name = item.name; } catch (e) {}
      if (item.path && item.path.value) {
        try { shapeGroup.property('Path').setValue(makeShape(item.path.value)); }
        catch (e) { warn('shape path set: ' + e); }
      }
    } else if (item.kind === 'leaf') {
      var leaf = null;
      try { leaf = group.addProperty(item.match); } catch (e) { warn('shape item ' + item.match + ': ' + e); continue; }
      try { leaf.name = item.name; } catch (e) {}
      addLeafParams(leaf, item.params || []);
    } else {
      warn('shape item not supported: ' + (item.match || item.kind));
    }
  }
}

function applyCameraOptions(L, options) {
  if (!options) { return; }
  var group = null;
  try { group = L.property('Camera Options'); } catch (e) { return; }
  for (var name in options) {
    if (!options.hasOwnProperty(name)) { continue; }
    var pr = null;
    try { pr = group.property(name); } catch (e) { pr = null; }
    if (pr) { setValue(pr, options[name], 'camera ' + name); }
  }
}

function makeLayer(comp, spec) {
  var src = spec.source || {};
  if (spec.type === 'camera') {
    return comp.layers.addCamera(spec.name, [comp.width / 2, comp.height / 2]);
  }
  if (spec.type === 'shape') {
    return comp.layers.addShape();
  }
  if (spec.type === 'text') {
    var text = (spec.text && spec.text.text) || spec.name || 'Text';
    return comp.layers.addText(text);
  }
  if (spec.type === 'av' && src.type === 'comp') {
    return comp.layers.add(comps[src.name]);
  }
  if (spec.type === 'av' && src.type === 'footage') {
    var item = footage[src.assetId];
    if (item) { return comp.layers.add(item); }
    warn('footage missing, placeholder solid for ' + spec.name);
    return comp.layers.addSolid([0.2, 0.2, 0.2], spec.name,
      src.width || comp.width, src.height || comp.height, 1, comp.duration);
  }
  var color = src.color || [1, 1, 1];
  var w = src.width || (spec.type === 'null' ? 100 : comp.width);
  var h = src.height || (spec.type === 'null' ? 100 : comp.height);
  return comp.layers.addSolid(color, spec.name, w, h, 1, comp.duration);
}

// ---- layers --------------------------------------------------------------
for (var ci2 = 0; ci2 < SCENE.comps.length; ci2++) {
  var cs2 = SCENE.comps[ci2];
  var comp2 = comps[cs2.name];
  if (!comp2) { continue; }
  var layers = cs2.layers;
  for (var li = layers.length - 1; li >= 0; li--) {
    var spec = layers[li];
    if (spec.type === 'error' || spec.type === 'light' || spec.type === 'mesh') {
      warn('layer type not converted: ' + spec.type + ' (' + spec.name + ')');
      continue;
    }
    var L = null;
    try { L = makeLayer(comp2, spec); }
    catch (e) { warn('layer ' + spec.name + ': ' + e); continue; }
    if (!L) { continue; }
    layerMaps[cs2.name][spec.index] = L;
    try { L.name = spec.name; } catch (e) {}
    if (spec.threeD) { try { L.threeDLayer = true; } catch (e) { warn('3D switch ' + spec.name + ': ' + e); } }
    if (spec.type === 'null') { try { L.nullLayer = true; } catch (e) {} }
    if (spec.type === 'adjustment') { try { L.adjustmentLayer = true; } catch (e) {} }
    try { L.blendingMode = BlendingMode[spec.blendName]; } catch (e) { warn('blend ' + spec.name + ': ' + e); }
    try { L.autoOrient = AutoOrientType[spec.autoOrientName]; } catch (e) {}
    try { L.startTime = spec.startTime; } catch (e) {}
    try { L.inPoint = spec.inPoint; L.outPoint = spec.outPoint; } catch (e) { warn('timing ' + spec.name + ': ' + e); }
    if (spec.stretch !== 100) { try { L.stretch = spec.stretch; } catch (e) {} }
    if (spec.enabled === false) { try { L.enabled = false; } catch (e) {} }
    applyTransform(L, spec.transform || {}, spec.type === 'camera');
    if (spec.camera) { applyCameraOptions(L, spec.camera); }
  }
}

// ---- effects / masks / shapes (after every layer exists) -----------------
for (var ci3 = 0; ci3 < SCENE.comps.length; ci3++) {
  var cs3 = SCENE.comps[ci3];
  var map3 = layerMaps[cs3.name] || {};
  for (var li3 = 0; li3 < cs3.layers.length; li3++) {
    var spec3 = cs3.layers[li3];
    var L3 = map3[spec3.index];
    if (!L3) { continue; }
    var effects = spec3.effects || [];
    if (effects.length) {
      var fxGroup = null;
      try { fxGroup = L3.property('Effects'); } catch (e) { fxGroup = null; }
      for (var ei = 0; fxGroup && ei < effects.length; ei++) {
        var fxSpec = effects[ei];
        if (!fxSpec.ecName) { continue; }
        var fx = null;
        try { fx = fxGroup.addProperty(fxSpec.ecName); }
        catch (e) { warn('effect ' + fxSpec.ecName + ' on ' + spec3.name + ': ' + e); continue; }
        if (fxSpec.enabled === false) { try { fx.enabled = false; } catch (e) {} }
        for (var pi = 0; pi < fxSpec.params.length; pi++) {
          var p = fxSpec.params[pi];
          var pr = propAt(fx, p.path || [p.name]);
          if (!pr) { warn('effect parameter missing: ' + fxSpec.ecName + ' / ' + p.name); continue; }
          if (p.ecType === 'layer') {
            var index = p.value;
            if (index && map3[index]) {
              try { pr.setValue(map3[index]); } catch (e) { warn('layer parameter ' + p.name + ': ' + e); }
            }
            continue;
          }
          setValue(pr, p, fxSpec.ecName + ' / ' + p.name);
          setExpression(pr, p, fxSpec.ecName + ' / ' + p.name);
        }
      }
    }
    if (spec3.masks && spec3.masks.length) { applyMasks(L3, spec3.masks); }
    if (spec3.type === 'shape' && spec3.shapes && spec3.shapes.length) {
      try { addShapeItems(L3.property('Contents'), spec3.shapes); }
      catch (e) { warn('shape layer ' + spec3.name + ': ' + e); }
    }
  }
}

// ---- parenting and track mattes ------------------------------------------
for (var ci4 = 0; ci4 < SCENE.comps.length; ci4++) {
  var cs4 = SCENE.comps[ci4];
  var map4 = layerMaps[cs4.name] || {};
  for (var li4 = 0; li4 < cs4.layers.length; li4++) {
    var spec4 = cs4.layers[li4];
    var L4 = map4[spec4.index];
    if (!L4) { continue; }
    if (spec4.parentIndex !== null && spec4.parentIndex !== undefined && map4[spec4.parentIndex]) {
      try { L4.parent = map4[spec4.parentIndex]; }
      catch (e) { warn('parent ' + spec4.name + ': ' + e); }
    }
    var matte = spec4.trackMatte;
    if (matte && map4[matte.layerIndex] !== undefined) {
      try {
        L4.trackMatteLayer = map4[matte.layerIndex];
        L4.trackMatteType = TrackMatteType[matte.name];
      } catch (e) { warn('track matte ' + spec4.name + ': ' + e); }
    }
  }
}

// ---- save ----------------------------------------------------------------
P.saveAs(new File(OUT));
writeLn('aep2ec: saved ' + OUT + ' with ' + WARN.length + ' warning(s)');
"""


def build_jsx(scene, out_path: Path) -> str:
    scene_json = json.dumps(scene, ensure_ascii=False, separators=(",", ":"))
    out = str(Path(out_path).resolve()).replace("\\", "/")
    jsx = JSX_TEMPLATE.replace("__SCENE__", scene_json).replace(
        "__OUT__", json.dumps(out)
    )
    return jsx
