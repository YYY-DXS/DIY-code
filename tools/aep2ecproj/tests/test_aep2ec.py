# -*- coding: utf-8 -*-
"""Unit tests for aep2ec (no EffectCraft needed except the integration test)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from aep2ec import cameras, mapping  # noqa: E402
from aep2ec import jsxgen, reader  # noqa: E402


def catalog():
    import json

    path = ROOT / "data" / "ec_catalog.json"
    if not path.exists():
        raise unittest.SkipTest("ec_catalog.json missing")
    return mapping.EffectCatalog(json.loads(path.read_text(encoding="utf-8")))


class MappingTests(unittest.TestCase):
    def test_blend_mode_table(self):
        self.assertEqual(mapping.BLEND_MODES[5212], "NORMAL")
        self.assertEqual(mapping.BLEND_MODES[5222], "SCREEN")
        self.assertEqual(mapping.AUTO_ORIENT[4214], "CAMERA_OR_POINT_OF_INTEREST")
        self.assertEqual(mapping.TRACK_MATTES[5013], "ALPHA")

    def test_effect_alias_vegas(self):
        cat = catalog()
        entry = cat.effect("APC Vegas", "勾画", "")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["name"], "Vegas")

    def test_effect_localized_name_does_not_matter(self):
        cat = catalog()
        entry = cat.effect("ADBE Linear Wipe", "线性擦除", "Linear Wipe")
        self.assertEqual(entry["name"], "Linear Wipe")

    def test_expression_controls(self):
        cat = catalog()
        entry = cat.effect("ADBE Checkbox Control", "Text turn on/off", "")
        self.assertEqual(entry["name"], "Checkbox Control")

    def test_match_layer_parameter_by_type(self):
        ec_params = [
            {"name": "Blob Layer", "path": ["Blob Layer"], "type": "layer", "match": ""},
            {"name": "Softness", "path": ["Softness"], "type": "scalar", "match": ""},
            {"name": "Using", "path": ["Using"], "type": "scalar", "match": ""},
        ]
        ae_effect = {
            "name": "CC Blobbylize",
            "params": [
                {"name": "Blob Layer", "match": "CC Blobbylize-0002",
                 "valueType": 6421, "value": 1},
                {"name": "Softness", "match": "CC Blobbylize-0004",
                 "valueType": 6417, "value": 15.2},
                {"name": "Using", "match": "CC Blobbylize-0022",
                 "valueType": 6417, "value": 1},
            ],
        }
        params, warnings = mapping.map_effect(ec_params, ae_effect, {})
        self.assertEqual(warnings, [])
        by_name = {p["name"]: p for p in params}
        self.assertEqual(by_name["Blob Layer"]["value"], 1)
        self.assertEqual(by_name["Softness"]["value"], 15.2)
        self.assertEqual(by_name["Using"]["value"], 1)

    def test_nested_path_from_probe(self):
        ec_params = [
            {"name": "Channels", "path": ["Channels"], "type": "scalar", "match": ""},
            {"name": "Exposure", "path": ["Master", "Exposure"], "type": "scalar", "match": ""},
            {"name": "Offset", "path": ["Master", "Offset"], "type": "scalar", "match": ""},
            {"name": "Exposure", "path": ["Red", "Exposure"], "type": "scalar", "match": ""},
        ]
        ae_effect = {
            "name": "Exposure",
            "params": [
                {"name": "通道:", "match": "ADBE Exposure2-0001", "valueType": 6417, "value": 1},
                {"name": "主", "match": "ADBE Exposure2-0002", "valueType": 6412, "value": 0},
                {"name": "曝光度", "match": "ADBE Exposure2-0003", "valueType": 6417, "value": 0.92},
                {"name": "红曝光度", "match": "ADBE Exposure2-0008", "valueType": 6417, "value": 0},
            ],
        }
        definitions = {
            "ADBE Exposure2-0001": "Channels",
            "ADBE Exposure2-0003": "Exposure",
            "ADBE Exposure2-0008": "Red Exposure",
        }
        params, _ = mapping.map_effect(ec_params, ae_effect, definitions)
        paths = [p["path"] for p in params]
        self.assertIn(["Master", "Exposure"], paths)
        # the second "Exposure" value belongs to Red
        red = [p for p in params if p["name"] == "Exposure"][-1]
        self.assertEqual(red["path"], ["Red", "Exposure"])


class TransformTests(unittest.TestCase):
    def test_normalize_2d_trims(self):
        transform = {
            "Position": {"value": [1, 2, 3]},
            "Scale": {"value": [50, 50, 100]},
        }
        out = jsxgen._normalize_transform(transform, three_d=False)
        self.assertEqual(out["Position"]["value"], [1, 2])
        self.assertEqual(out["Scale"]["value"], [50, 50])

    def test_normalize_3d_pads(self):
        out = jsxgen._normalize_transform({"Position": {"value": [1, 2]}}, True)
        self.assertEqual(out["Position"]["value"], [1, 2, 0])

    def test_separated_position_kept(self):
        transform = {
            "Position": {"value": [1, 2, 3], "separated": True},
            "X Position": {"value": 1},
            "Y Position": {"value": 2},
            "Z Position": {"value": 0, "expression": "index"},
        }
        out = jsxgen._normalize_transform(transform, True)
        self.assertIn("Z Position", out)
        self.assertTrue(out["Position"]["separated"])

    def test_normalize_drops_derived_split_when_not_separated(self):
        out = jsxgen._normalize_transform(
            {"Position": {"value": [1, 2, 3]}, "Z Position": {"value": 0}}, True
        )
        self.assertNotIn("Z Position", out)


class CameraBakeTests(unittest.TestCase):
    def test_bake_parented_camera(self):
        scene = {
            "comps": [
                {
                    "name": "comp",
                    "duration": 2.0,
                    "layers": [
                        {
                            "index": 0,
                            "name": "null",
                            "type": "null",
                            "transform": {
                                "Position": {"value": [960, 540, 0]},
                                "Anchor Point": {"value": [0, 0, 0]},
                                "Scale": {"value": [100, 100, 100]},
                                "Orientation": {
                                    "value": [0, 0, 0],
                                    "keys": [
                                        {"t": 0, "v": [0, 0, 0]},
                                        {"t": 2, "v": [0, 90, 0]},
                                    ],
                                },
                            },
                        },
                        {
                            "index": 1,
                            "name": "camera",
                            "type": "camera",
                            "parentIndex": 0,
                            "transform": {
                                "Position": {"value": [0, 0, -1000]},
                                "Point of Interest": {"value": [0, 0, 0]},
                            },
                        },
                    ],
                }
            ]
        }
        warnings = []
        cameras.bake_camera_parents(scene, warnings, sample_fps=10)
        cam = scene["comps"][0]["layers"][1]
        self.assertIsNone(cam["parentIndex"])
        self.assertTrue(cam["transform"]["Position"]["keys"])
        # a 90 degree parent rotation must move the camera off its local position
        last = cam["transform"]["Position"]["keys"][-1]["v"]
        # the 1000 px orbit radius is preserved and the camera stays at the
        # parent's height
        self.assertAlmostEqual(((last[0] - 960.0) ** 2 + (last[2]) ** 2) ** 0.5, 1000.0, places=1)
        self.assertAlmostEqual(last[1], 540.0, places=1)
        self.assertTrue(warnings)


class ReaderHelpers(unittest.TestCase):
    def test_clean_handles_nan(self):
        self.assertEqual(reader._clean(float("nan")), 0.0)
        self.assertEqual(reader._clean([1, float("inf")]), [1, 0.0])

    def test_shape_serialisation(self):
        class FakeShape:
            vertices = [[0, 0], [10, 0], [10, 10]]
            in_tangents = [[0, 0]] * 3
            out_tangents = [[0, 0]] * 3
            closed = True

        data = reader._shape_to_dict(FakeShape())
        self.assertEqual(data["vertices"][1], [10.0, 0.0])
        self.assertTrue(data["closed"])


AEP = Path(os.environ.get("AEP2EC_SAMPLE", "")) if os.environ.get("AEP2EC_SAMPLE") else None


@unittest.skipUnless(AEP and AEP.exists(), "set AEP2EC_SAMPLE to a sample .aep to run this")
class IntegrationTests(unittest.TestCase):
    def test_read_and_prepare(self):
        import json

        import py_aep

        app = py_aep.parse(str(AEP))
        scene = reader.read_project(AEP, app.project)
        self.assertEqual(len(scene["comps"]), 7)
        self.assertEqual(sum(len(c["layers"]) for c in scene["comps"]), 65)
        effects = sum(len(layer.get("effects", []) or []) for c in scene["comps"] for layer in c["layers"])
        self.assertEqual(effects, 10)

        cat = catalog()
        probed_path = ROOT / "data" / "ec_effect_params.json"
        probed = json.loads(probed_path.read_text(encoding="utf-8")) if probed_path.exists() else {}
        warnings = jsxgen.prepare(scene, cat, probed)
        self.assertEqual(scene["stats"]["effectsResolved"], 10)
        unresolved = [w for w in warnings if "not supported" in w]
        self.assertEqual(unresolved, [])

        jsx = jsxgen.build_jsx(scene, ROOT / "out" / "test.ecproj")
        self.assertIn("app.newProject()", jsx)
        self.assertIn("主合成", jsx)
        # z=index expressions must survive
        self.assertIn('"expression":"index"', jsx.replace(" ", ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
