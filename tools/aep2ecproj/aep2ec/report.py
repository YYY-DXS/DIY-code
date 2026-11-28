"""Markdown conversion report."""

from __future__ import annotations

from pathlib import Path


def _effect_rows(scene):
    rows = []
    for comp in scene.get("comps", []):
        for layer in comp.get("layers", []):
            for effect in layer.get("effects", []) or []:
                rows.append(
                    {
                        "comp": comp.get("name", ""),
                        "layer": layer.get("name", ""),
                        "ae": effect.get("name", ""),
                        "match": effect.get("match", ""),
                        "ec": effect.get("ecName", ""),
                        "params": len(effect.get("params", []) or []),
                        "total": effect.get("paramTotal") or len(effect.get("params", []) or []),
                    }
                )
    return rows


def write_report(path, scene, warnings, jsx_warnings, *, source, output, seconds=None):
    stats = scene.get("stats", {})
    lines = [
        f"# 转换报告：{Path(source).name} → {Path(output).name}",
        "",
        "## 概览",
        "",
        f"- 源工程：`{source}`",
        f"- 输出工程：`{output}`",
        f"- 合成：{stats.get('comps', 0)}",
        f"- 图层：{stats.get('layers', 0)}",
        f"- 效果：{stats.get('effects', 0)}（解析 {stats.get('effectsResolved', 0)}）",
    ]
    if seconds is not None:
        lines.append(f"- 耗时：{seconds}s")
    lines += ["", "## 效果映射", ""]
    rows = _effect_rows(scene)
    if rows:
        lines += [
            "| 合成 | 图层 | AE 效果 | match name | EffectCraft | 参数 |",
            "|---|---|---|---|---|---|",
        ]
        for row in rows:
            lines.append(
                f"| {row['comp']} | {row['layer']} | {row['ae']} | `{row['match']}` | "
                f"{row['ec'] or '**未解析**'} | {row['params']}/{row['total']} |"
            )
    else:
        lines.append("（无效果）")

    all_warnings = list(warnings) + list(jsx_warnings)
    lines += ["", "## 告警", ""]
    if all_warnings:
        for warning in all_warnings:
            lines.append(f"- {warning}")
    else:
        lines.append("无")

    lines += [
        "",
        "## 已知差异",
        "",
        "- EffectCraft 与 After Effects 的渲染器不同，效果参数按 ADBE 定义对齐，但不承诺逐像素一致。",
        "- 相机若挂在旋转的父级上，父级变换会被烘焙进相机世界坐标；不再继承父级。",
        "- 图层样式、复杂矢量操作、第三方插件未实现的部分会出现在告警里。",
        "",
    ]
    Path(path).write_text("\n".join(lines), encoding="utf-8")
