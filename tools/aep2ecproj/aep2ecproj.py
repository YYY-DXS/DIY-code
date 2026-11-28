#!/usr/bin/env python3
"""aep2ecproj -- convert an After Effects project (.aep) to EffectCraft (.ecproj).

Usage:
    python aep2ecproj.py project.aep -o project.ecproj
    python aep2ecproj.py project.aep -o out/project.ecproj --scene out/scene.json \\
        --jsx out/build.jsx --preview 0.5,2,4,6

The converter reads the AEP with py-aep (``pip install py-aep``), resolves
effects/parameters against EffectCraft's effect catalog, writes an inspectable
scene JSON and an EffectCraft JSX build script, then executes that script with
``effectcraft-cli`` to produce the .ecproj.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
PACKAGE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if not FROZEN:
    sys.path.insert(0, str(Path(__file__).resolve().parent))


def data_dir() -> Path:
    """Locate a writable cache directory for the effect catalog.

    A frozen exe cannot write next to itself (and %LOCALAPPDATA% can be
    read-only in locked-down setups), so try the usual candidates in order.
    """
    candidates = []
    if FROZEN:
        candidates += [
            Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "aep2ecproj",
            Path(sys.executable).resolve().parent / "aep2ecproj-data",
            Path(os.environ.get("TEMP") or Path.home()) / "aep2ecproj",
            Path.home() / ".aep2ecproj",
        ]
    else:
        candidates.append(Path(__file__).resolve().parent / "data")
    for base in candidates:
        try:
            base.mkdir(parents=True, exist_ok=True)
            probe = base / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            bundled = PACKAGE_DIR / "aep2ec" / "data"
            if bundled.exists():
                for item in bundled.glob("*.json"):
                    target = base / item.name
                    if not target.exists():
                        try:
                            target.write_bytes(item.read_bytes())
                        except OSError:
                            pass
            return base
        except OSError:
            continue
    return Path.cwd()


from aep2ec import __version__, ec, effectdefs, jsxgen, mapping, reader, report  # noqa: E402


def log(message: str, *, quiet: bool = False):
    if not quiet:
        print(message, flush=True)


def collect_effect_names(scene):
    names = []
    for comp in scene["comps"]:
        for layer in comp["layers"]:
            for effect in layer.get("effects", []) or []:
                names.append(effect.get("match", ""))
    return names


def default_comp(scene):
    """The composition no other composition uses (the top-level shot)."""
    used = set()
    for comp in scene["comps"]:
        for layer in comp["layers"]:
            source = layer.get("source") or {}
            if source.get("type") == "comp":
                used.add(source.get("name"))
    roots = [c["name"] for c in scene["comps"] if c["name"] not in used]
    if roots:
        return max(
            roots,
            key=lambda name: next(
                (c["width"] * c["height"] for c in scene["comps"] if c["name"] == name), 0
            ),
        )
    return scene["comps"][-1]["name"] if scene["comps"] else None


def render_previews(cli, project: Path, out_dir: Path, times, comp=None, quiet=False):
    out_dir.mkdir(parents=True, exist_ok=True)
    frames = []
    for t in times:
        target = out_dir / f"preview_{t:g}s.png"
        proc = ec.render_frame(cli, project, target, time=t, comp=comp, max_side=960)
        if proc.returncode == 0 and target.exists():
            frames.append(target)
            log(f"  preview {t:g}s -> {target.name}", quiet=quiet)
        else:
            log(f"  preview {t:g}s failed: {(proc.stderr or proc.stdout).strip()[:300]}", quiet=quiet)
    return frames


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Convert an After Effects .aep project to an EffectCraft .ecproj project."
    )
    parser.add_argument("input", help="source .aep file")
    parser.add_argument("-o", "--output", help="destination .ecproj (default: alongside source)")
    parser.add_argument("--cli", help="path to effectcraft-cli")
    parser.add_argument("--scene", help="write the intermediate scene JSON here")
    parser.add_argument("--jsx", help="write the generated build script here")
    parser.add_argument("--assets-dir", help="extra directory to look for missing footage")
    parser.add_argument("--dry-run", action="store_true", help="do not run EffectCraft")
    parser.add_argument("--preview", default="", help="comma separated times (s) to render as PNG")
    parser.add_argument("--preview-dir", default="", help="directory for preview frames")
    parser.add_argument("--comp", help="composition used for preview frames / check")
    parser.add_argument("--max-side", type=int, default=960, help="preview longest side in pixels")
    parser.add_argument("--report", help="write a Markdown conversion report here")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    source = Path(args.input).resolve()
    if not source.exists():
        parser.error(f"input not found: {source}")
    output = Path(args.output).resolve() if args.output else source.with_suffix(".ecproj")
    output.parent.mkdir(parents=True, exist_ok=True)
    scene_path = Path(args.scene) if args.scene else output.with_suffix(".scene.json")
    jsx_path = Path(args.jsx) if args.jsx else output.with_suffix(".build.jsx")

    started = time.time()
    log(f"aep2ec {__version__}: {source.name} -> {output.name}", quiet=args.quiet)

    # ---- read AEP --------------------------------------------------------
    import py_aep

    app = py_aep.parse(str(source))
    project = app.project
    scene = reader.read_project(source, project)
    log(
        f"  read {scene['stats']['comps']} comps, {scene['stats']['layers']} layers, "
        f"{scene['stats']['effects']} effects"
        if "stats" in scene
        else f"  read {len(scene['comps'])} comps",
        quiet=args.quiet,
    )

    # ---- EffectCraft catalog --------------------------------------------
    cli_path = ec.find_cli(args.cli)
    cache = data_dir()
    catalog_entries = ec.effect_catalog(cli_path, cache / "ec_catalog.json")
    catalog = mapping.EffectCatalog(catalog_entries)

    # ---- resolve names ---------------------------------------------------
    effect_names = collect_effect_names(scene)
    display_names = []
    for effect in effect_names:
        display = effectdefs.display_name(effect, "")
        entry = catalog.effect(effect, display, display)
        if entry:
            display_names.append(entry["name"])
    probed = ec.probe_effect_params(
        cli_path, sorted(set(display_names)), cache / "ec_effect_params.json"
    )
    warnings = jsxgen.prepare(scene, catalog, probed, args.assets_dir)
    stats = scene.get("stats", {})

    # ---- emit scene + script --------------------------------------------
    scene_path.write_text(json.dumps(scene, ensure_ascii=False, indent=1), encoding="utf-8")
    jsx = jsxgen.build_jsx(scene, output)
    jsx_path.write_text(jsx, encoding="utf-8")
    log(f"  scene -> {scene_path}", quiet=args.quiet)
    log(f"  jsx   -> {jsx_path}", quiet=args.quiet)

    result = {
        "source": str(source),
        "output": str(output),
        "scene": str(scene_path),
        "jsx": str(jsx_path),
        "stats": stats,
        "warnings": warnings,
        "jsxWarnings": [],
        "previews": [],
        "ok": False,
        "seconds": None,
    }

    if args.dry_run:
        result["ok"] = True
        result["seconds"] = round(time.time() - started, 2)
        _write_markdown(args, source, output, scene, warnings, [], result["seconds"])
        _emit_report(result, args)
        return 0

    # ---- run the build ---------------------------------------------------
    proc = ec.run_script(cli_path, jsx_path, cwd=output.parent, timeout=3600)
    if proc.stdout:
        for line in proc.stdout.splitlines():
            if line.startswith("aep2ec warning:"):
                result["jsxWarnings"].append(line.split(":", 1)[1].strip())
            elif line.startswith("aep2ec:"):
                log(f"  {line}", quiet=args.quiet)
    if proc.returncode != 0:
        result["error"] = (proc.stderr or proc.stdout).strip()[-4000:]
        result["seconds"] = round(time.time() - started, 2)
        _write_markdown(args, source, output, scene, warnings, result["jsxWarnings"], result["seconds"])
        _emit_report(result, args)
        return 2
    if not output.exists():
        result["error"] = "EffectCraft reported success but the .ecproj was not written"
        result["seconds"] = round(time.time() - started, 2)
        _write_markdown(args, source, output, scene, warnings, result["jsxWarnings"], result["seconds"])
        _emit_report(result, args)
        return 2

    # ---- previews --------------------------------------------------------
    times = [float(t) for t in args.preview.split(",") if t.strip()]
    if times:
        preview_comp = args.comp or default_comp(scene)
        preview_dir = (
            Path(args.preview_dir).resolve()
            if args.preview_dir
            else output.with_name(output.stem + "_preview")
        )
        result["previews"] = [
            str(p) for p in render_previews(cli_path, output, preview_dir, times, preview_comp, args.quiet)
        ]

    result["ok"] = True
    result["seconds"] = round(time.time() - started, 2)
    _write_markdown(args, source, output, scene, warnings, result["jsxWarnings"], result["seconds"])
    _emit_report(result, args)
    return 0


def _write_markdown(args, source, output, scene, warnings, jsx_warnings, seconds):
    if not getattr(args, "report", None):
        return
    report.write_report(
        Path(args.report), scene, warnings, jsx_warnings,
        source=str(source), output=str(output), seconds=seconds,
    )
    print(f"  report -> {args.report}", flush=True)


def _emit_report(report, args):
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return
    if args.quiet:
        return
    stats = report.get("stats") or {}
    print()
    print(f"done in {report['seconds']}s")
    print(
        f"  comps {stats.get('comps', 0)}, layers {stats.get('layers', 0)}, "
        f"effects {stats.get('effects', 0)} (resolved {stats.get('effectsResolved', 0)})"
    )
    warnings = report["warnings"] + report["jsxWarnings"]
    if warnings:
        print(f"  {len(warnings)} warning(s):")
        for warning in warnings[:40]:
            print(f"    - {warning}")
        if len(warnings) > 40:
            print(f"    ... and {len(warnings) - 40} more")
    if report.get("error"):
        print(f"  ERROR: {report['error']}")
    if report.get("ok"):
        print(f"  project: {report['output']}")


if __name__ == "__main__":
    sys.exit(main())
