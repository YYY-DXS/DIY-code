"""Thin wrapper around the EffectCraft command line (effectcraft-cli)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

DEFAULT_WINDOWS_PATH = Path(r"C:\Program Files\EffectCraft\effectcraft-cli.exe")


def find_cli(explicit: str | None = None) -> Path:
    for candidate in (
        explicit,
        os.environ.get("EFFECTCRAFT_CLI"),
        shutil.which("effectcraft-cli"),
        str(DEFAULT_WINDOWS_PATH) if DEFAULT_WINDOWS_PATH.exists() else None,
        r"C:\Program Files\EffectCraft\effectcraft-cli.exe",
    ):
        if not candidate:
            continue
        path = Path(candidate)
        if path.exists():
            return path
    raise FileNotFoundError(
        "effectcraft-cli not found. Pass --cli PATH or set EFFECTCRAFT_CLI."
    )


def run(cli: Path, args, *, cwd: Path | None = None, timeout: int = 600):
    command = [str(cli), *map(str, args)]
    return subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def effect_catalog(cli: Path, cache_path: Path) -> list:
    """Return EffectCraft's effect catalog, cached on disk."""
    if cache_path.exists():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(data, list) and data and "params" in data[0]:
                return data
        except Exception:
            pass
    proc = run(cli, ["--empty", "exec", "effect.list", "--json"], timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(f"effect.list failed: {proc.stderr or proc.stdout}")
    data = json.loads(proc.stdout)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def run_script(cli: Path, jsx_path: Path, *, cwd: Path | None = None, timeout: int = 1800):
    return run(cli, ["--empty", "script", str(jsx_path)], cwd=cwd, timeout=timeout)


def render_frame(cli: Path, project: Path, out_png: Path, *, time: float,
                 comp: str | None = None, max_side: int = 960, timeout: int = 600):
    args = [
        "--project",
        str(project),
        "render-frame",
        "--time",
        f"{time:.4f}",
        "--max-side",
        str(max_side),
        "--out",
        str(out_png),
    ]
    if comp:
        args.extend(["--comp", comp])
    return run(cli, args, timeout=timeout)


def probe_effect_params(cli: Path, effect_names, cache_path: Path) -> dict:
    """Return the real JSX property tree (names + paths) for effects.

    ``effect.list`` omits a few implicit properties and does not expose nested
    parameter groups, so a temporary EffectCraft project is asked directly.
    The result is cached next to the effect catalog.
    """
    cache = {}
    if cache_path.exists():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            cache = {}
    missing = [name for name in effect_names if name not in cache]
    if not missing:
        return cache

    payload = json.dumps(missing, ensure_ascii=False)
    jsx = (
        "app.newProject();\n"
        "var p = app.project;\n"
        "var c = p.items.addComp('probe', 64, 64, 1, 1, 30);\n"
        "var l = c.layers.addSolid([0,0,0], 'probe', 64, 64, 1, 1);\n"
        "var names = " + payload + ";\n"
        "function walk(group, prefix) {\n"
        "  var out = [];\n"
        "  for (var j = 1; j <= group.numProperties; j++) {\n"
        "    var pr = group.property(j);\n"
        "    var path = prefix.concat([pr.name]);\n"
        "    if (pr.numProperties > 0) {\n"
        "      out = out.concat(walk(pr, path));\n"
        "    } else {\n"
        "      out.push({name: pr.name, path: path, match: pr.matchName, vt: pr.propertyValueType});\n"
        "    }\n"
        "  }\n"
        "  return out;\n"
        "}\n"
        "var out = {};\n"
        "for (var i = 0; i < names.length; i++) {\n"
        "  try {\n"
        "    var fx = l.property('Effects').addProperty(names[i]);\n"
        "    out[names[i]] = {match: fx.matchName, props: walk(fx, [])};\n"
        "  } catch (e) {\n"
        "    out[names[i]] = null;\n"
        "  }\n"
        "}\n"
        "writeLn('PROBE_JSON:' + JSON.stringify(out));\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "probe_effects.jsx"
        path.write_text(jsx, encoding="utf-8")
        proc = run_script(cli, path, cwd=Path(tmp), timeout=300)
    if proc.returncode != 0:
        return cache
    marker = "PROBE_JSON:"
    for line in proc.stdout.splitlines():
        if line.startswith(marker):
            try:
                cache.update(json.loads(line[len(marker):]))
            except Exception:
                pass
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    return cache
