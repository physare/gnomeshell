"""Tests for the Mold advisor, on made-up shapes.

    blender -b --factory-startup --python engine/tests/test_advisor.py
or, with the bpy package installed:  python engine/tests/test_advisor.py [Measuring|Ranking|Data ...]
(the three groups don't depend on each other, so they can run side by side)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
from mathutils import Euler, Matrix, Vector
import json
import math
import os
import sys
import unittest
from unittest import mock
from urllib.parse import urlparse

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import measure  # noqa: E402
import mold_shell as ms  # noqa: E402
import shapes  # noqa: E402

CACHE = {}


def model(name, **kw):
    key = name + json.dumps(kw, sort_keys=True)
    if key not in CACHE:
        shapes.clear()
        CACHE[key] = measure.measure(shapes.ALL[name](**kw))
    return json.loads(json.dumps(CACHE[key]))  # a copy, and proof it can be saved


def ranks(m, **inputs):
    return {x["id"]: x for x in advisor.advise(m, inputs)["methods"]}


def best(m, **inputs):
    return advisor.advise(m, inputs)["methods"][0]


class Measuring(unittest.TestCase):
    def test_numbers_match_known_shapes(self):
        m = model("dome")
        self.assertAlmostEqual(m["volume_mm3"] / (2 / 3 * 3.14159 * 90 * 90 * 99), 1, delta=0.02)
        self.assertEqual((m["lift_pct"], m["stretch"], m["gaps_cm2"]), (0.0, 1.0, []))
        self.assertTrue(m["closed"])

    def test_gaps_and_stretch_come_from_the_existing_tools(self):
        shapes.clear()
        o = shapes.figure()
        import seam
        import web
        m = model("figure")
        shapes.clear()
        o = shapes.figure()
        self.assertEqual(m["stretch"], seam.suggest(o)["ratio"])
        self.assertEqual(m["gaps_cm2"], [w["area"] for w in web.find(o)])
        self.assertGreaterEqual(len(m["gaps_cm2"]), 1)

    def test_the_scene_is_left_as_it_was(self):
        shapes.clear()
        o = shapes.mushroom()
        p = ms.suggest_cut(o, verbose=False)["object"]
        p.location.x += 7
        bpy.context.view_layer.update()
        was = [list(r) for r in p.matrix_world]
        names = sorted(x.name for x in bpy.data.objects)
        measure.measure(o)
        self.assertEqual(sorted(x.name for x in bpy.data.objects), names)
        self.assertEqual([list(r) for r in bpy.data.objects["CUT_auto"].matrix_world], was)

    def test_coarse_mesh_does_not_claim_to_know_the_detail(self):
        self.assertFalse(model("bust")["detail_seen"])
        self.assertIn("too coarse", " ".join(advisor.advise(model("bust"))["unknown"]))
        self.assertGreater(model("intricate")["detail_pct"], 20)


def turned(name, x=0.0, y=0.0, z=0.0):
    """A made-up shape turned (degrees) and stood on the bench again."""
    shapes.clear()
    o = shapes.ALL.get(name, shapes.POSED.get(name))()
    o.data.transform(Euler((math.radians(x), math.radians(y), math.radians(z))).to_matrix().to_4x4())
    low = min(v.co.z for v in o.data.vertices)
    o.data.transform(Matrix.Translation((0, 0, -low)))
    o.data.update()
    return o


def flat_back(o, L):
    co, tris = ms._world_tris(o)
    b = measure._flat_back(co, *ms._tri_data(co, tris), flat=L["relief_flat"])
    return b, b and {"flat": min(1.0, b[0]), "depth_ratio": b[1], "depth": b[3]}


class FlatBack(unittest.TestCase):
    L = {k: v["value"] for k, v in advisor.load_data()["limits"].items()}

    def test_a_relief_is_one_whichever_way_it_stands(self):
        for turn in ({}, {"x": 90}, {"x": -90}, {"y": 90}, {"x": 90, "z": 33}, {"x": 62, "z": 20}, {"x": 25, "y": 40}, {"x": 180}):
            b, back = flat_back(turned("relief", **turn), self.L)
            self.assertTrue(advisor._is_relief({"back": back}, self.L), (turn, back))
            out = Euler([math.radians(turn.get(k, 0)) for k in "xyz"]).to_matrix() @ Vector((0, 0, -1))
            self.assertGreater(float(Vector(b[2]) @ out), 0.999, turn)
            self.assertAlmostEqual(back["depth"], 23, delta=0.5, msg=turn)

    def test_a_standing_mask_is_told_to_lie_down(self):
        m = measure.measure(turned("relief", x=90, z=30))
        x = advisor.advise(m)["methods"][0]
        self.assertEqual((x["id"], x["seam"]["name"]), ("urethane_pour", "Open-face block"))
        self.assertIn("Lay flat", x["seam"]["why"])

    def test_a_full_figure_is_never_one(self):
        for name in ("mushroom", "figure", "bust", "intricate", *shapes.POSED):
            for turn in ({}, {"x": 90}, {"x": 62, "z": 20}):
                _, back = flat_back(turned(name, **turn), self.L)
                self.assertFalse(advisor._is_relief({"back": back}, self.L), (name, turn, back))


class TwoPieces(unittest.TestCase):
    def test_two_pieces_count_their_best_pull(self):
        """Straight apart is not always the way a half comes off with the least that catches."""
        shapes.clear()
        o = shapes.figure()
        C = ms.Catching(*ms._world_tris(o))
        n = np.array([0.0, math.cos(math.radians(30)), math.sin(math.radians(30))])
        p = [0.0, 0.0, 150.0]
        with mock.patch.object(measure.ms, "suggest_cut", return_value={"point": p, "normal": n, "overhang_pct": 50.0}):
            curve, _, parts = measure._cuts(o, 2, 2.0, C)
        side = (C.cen - p) @ n >= 0
        straight = 100 * (C.over(side, n) + C.over(~side, -n)) / C.total
        best = 100 * sum(C.over(s, q["pull"]) for s, q in zip((side, ~side), parts[2])) / C.total
        self.assertEqual(curve, [[2, round(best, 2)]])
        self.assertLess(best, straight)


class Ranking(unittest.TestCase):
    def test_different_shapes_get_different_answers(self):
        self.assertEqual(best(model("relief"))["id"], "urethane_pour")
        self.assertEqual(best(model("relief"))["seam"]["name"], "Open-face block")
        self.assertEqual(best(model("mushroom"))["id"], "latex")
        self.assertEqual(best(model("figure"))["id"], "latex")
        self.assertEqual(best(model("bust"))["id"], "latex")
        self.assertEqual(best(model("bust"))["mothers"][0]["id"], "fiberglass")
        self.assertEqual(best(model("intricate"), casting="resin")["id"], "silicone_pour")
        self.assertEqual(best(model("intricate"))["id"], "urethane_pour")  # in concrete, which wears silicone, with a softer urethane for its thin parts
        self.assertEqual(best(model("dome"))["seam"]["id"], "glove")

    def test_size(self):
        small, big = ranks(model("figure", s=0.3)), ranks(model("figure", s=2.5))
        self.assertGreater(small["silicone_pour"]["score"], big["silicone_pour"]["score"])
        self.assertGreater(small["urethane_pour"]["score"], big["urethane_pour"]["score"])
        self.assertGreater(big["latex"]["score"], small["latex"]["score"])
        self.assertEqual(big["urethane_pour"]["verdict"], "unsuitable")

    def test_overhang(self):
        m = model("mushroom")
        m["mother"]["two"] = None  # every rubber by the same pieces
        scores = []
        for left in (0.2, 1.5, 6.0):  # what still catches truly holds a piece, but for the first
            m["cuts"] = m["mother"]["cuts"] = [[2, left]]
            m["mother"]["hooks"] = {"2": [{"piece": 1, "depth_mm": 9, "area_mm2": 400, "at": [0, 0, 0], "fill_mm3": 5000, "freed": False}] if left > 1 else []}
            m["plaster"] = {"pieces": 2, "free": left < 1, "left_cm2": left, "left_pct": left, "deep_mm": 9 if left > 1 else 0, "most": 8}  # plaster has cuts of its own
            scores.append(ranks(m))
        rigid = [s["plaster_piece"]["score"] for s in scores]
        self.assertTrue(rigid[0] > rigid[1] > rigid[2] or (rigid[0] > rigid[1] and scores[2]["plaster_piece"]["out"]))
        self.assertEqual(scores[1]["plaster_piece"]["verdict"], "possible")  # one place that catches locks plaster
        self.assertEqual(scores[2]["plaster_piece"]["verdict"], "unsuitable")
        self.assertGreater(scores[0]["latex"]["score"], scores[2]["latex"]["score"])
        self.assertLess(scores[0]["urethane_brush"]["score"], scores[2]["urethane_brush"]["score"])

    def test_stretch(self):
        m, plans = model("mushroom"), []
        for r in (1.1, 2.5, 8.0):
            m["stretch"] = r
            plans.append(ranks(m))
        self.assertEqual([p["latex"]["seam"]["id"] for p in plans], ["glove", "slit", "two_piece"])
        for k in ("latex", "urethane_brush", "silicone_brush", "urethane_pour", "silicone_pour"):
            s = [p[k]["score"] for p in plans]
            self.assertTrue(s[0] >= s[1] >= s[2] and s[0] > s[2], (k, s))

    def test_real_stalks_change_the_seam(self):
        self.assertEqual(ranks(model("mushroom", stalk=62.0))["latex"]["seam"]["id"], "glove")
        self.assertEqual(ranks(model("mushroom"))["latex"]["seam"]["id"], "slit")

    def test_choices(self):
        m = model("figure")
        self.assertEqual(ranks(m, casting="resin")["latex"]["verdict"], "unsuitable")
        self.assertEqual(ranks(m, original="clay_sulfur")["silicone_brush"]["verdict"], "unsuitable")
        self.assertEqual(best(model("mushroom"), casting="slip")["id"], "plaster_piece")
        few, many = ranks(m, casts=1), ranks(m, casts=200)
        self.assertGreater(many["urethane_brush"]["score"], few["urethane_brush"]["score"])
        for bad in ({"casting": "lava"}, {"casts": 0}, {"casts": "x"}, {"casts": 2.5}, {"original": "cheese"}):
            with self.assertRaises(RuntimeError):
                advisor.advise(m, bad)

    def test_every_method_explains_its_score(self):
        P = advisor.load_data()["points"]
        for name in shapes.ALL:
            for x in advisor.advise(model(name))["methods"]:
                pts = sum(r["points"] for r in x["reasons"] if r["points"] > -100)
                self.assertAlmostEqual(x["score"], P["start"] + pts, places=3, msg=(name, x["id"]))
                self.assertTrue(x["reasons"] and x["support"]["text"] and x["seam"]["why"])
                self.assertGreater(x["amount"]["kg"], 0)

    def test_links_only_where_the_app_has_the_tool(self):
        r = ranks(model("figure"))
        self.assertEqual(r["latex"]["links"], ["skin", "cuts", "seam", "webs", "vents"])
        self.assertNotIn("seam", r["silicone_pour"]["links"])
        self.assertNotIn("skin", r["silicone_pour"]["links"])
        self.assertIn("box", r["silicone_pour"]["links"])
        self.assertNotIn("box", r["latex"]["links"])
        self.assertIn("builds the mold box", r["silicone_pour"]["support"]["text"])
        self.assertIn("box", r["plaster_piece"]["links"])
        self.assertIn("does not build a mold that would lock", r["plaster_piece"]["support"]["text"])


class Products(unittest.TestCase):
    """Which product of a material: softer for undercuts and thin parts, firmer for wear."""

    def pick(self, m, key, **inputs):
        x = ranks(m, **inputs)[key]
        self.assertEqual(x["product"], x["products"][0]["id"])
        return x["product"]

    def plain(self, **kw):
        m = model("dome")
        return dict(m, **kw)

    def test_the_shape_and_the_work_decide_the_hardness(self):
        m = self.plain()
        self.assertEqual(self.pick(m, "urethane_brush"), "brushon50")
        self.assertEqual(self.pick(m, "urethane_brush", casts=100), "brushon60")
        self.assertEqual(self.pick(self.plain(stretch=2.5), "urethane_brush"), "brushon40")
        self.assertEqual(self.pick(self.plain(stretch=2.5, thin_pct=20), "urethane_brush"), "brushon35")
        self.assertEqual(self.pick(self.plain(stretch=2.5, thin_pct=20), "silicone_pour", casting="resin"), "moldstar15")
        self.assertEqual(self.pick(m, "latex"), "hx974")

    def test_a_choice_is_kept_and_carries_its_own_facts(self):
        x = ranks(self.plain(), products={"urethane_brush": "brushon35", "latex": "rl451", "silicone_brush": "nonsense", "nothing": "x"})
        self.assertEqual((x["urethane_brush"]["product"], x["urethane_brush"]["facts"]["hardness_shore_a"]["value"]), ("brushon35", 35))
        self.assertEqual(x["urethane_brush"]["example"], "Brush-On 35")
        self.assertEqual(x["silicone_brush"]["product"], x["silicone_brush"]["products"][0]["id"])
        self.assertEqual(x["latex"]["amount"]["thickness_mm"], 6.4)

    def test_changing_back_leaves_nothing_behind(self):
        d = advisor.load_data()
        once = advisor.with_products(d, {"urethane_brush": "brushon35"})
        back = advisor.with_products(once, {"urethane_brush": "brushon50"})
        self.assertEqual(back["materials"]["urethane_brush"]["facts"], d["materials"]["urethane_brush"]["facts"])

    def test_every_product_can_be_worked_out(self):
        for name in ("dome", "bust", "relief"):
            for k, mat in advisor.load_data()["materials"].items():
                for p in mat.get("products") or []:
                    self.assertGreater(ranks(model(name), products={k: p["id"]})[k]["amount"]["kg"], 0, p["id"])


class Data(unittest.TestCase):
    def test_facts_have_a_source_and_unknowns_stay_blank(self):
        d = advisor.load_data()
        for group in ("materials", "mothers"):
            for k, mat in d[group].items():
                for name, f in mat["facts"].items():
                    if f["value"] is None:
                        self.assertIsNone(f["source"], (k, name))
                    elif name != "coats":
                        self.assertIn(f["source"], d["sources"], (k, name))
        for k, mat in d["materials"].items():
            for p in mat.get("products") or []:
                for name, f in p["facts"].items():
                    self.assertIn(name, mat["facts"], (p["id"], name))
                    self.assertEqual(f["value"] is None, f["source"] is None, (p["id"], name))
                    self.assertTrue(f["source"] is None or f["source"] in d["sources"], (p["id"], name))
        for s in d["sources"].values():
            self.assertEqual(urlparse(s["url"]).scheme, "https")
            self.assertRegex(s["read"], r"^\d{4}-\d\d-\d\d$")
        self.assertTrue(all(v["basis"] == "judgment" for v in d["limits"].values()))
        with open(advisor.DATA_FILE, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("\u2014", text)
        self.assertNotIn("$", text)

    def test_own_limits(self):
        d = advisor.load_data({"glove_latex": 4.0, "nonsense": 3, "slit_latex": -5})
        self.assertEqual((d["limits"]["glove_latex"]["value"], d["limits"]["slit_latex"]["value"]), (4.0, 6.0))
        self.assertEqual({x["id"]: x for x in advisor.advise(model("mushroom"), None, d)["methods"]}["latex"]["seam"]["id"], "glove")


if __name__ == "__main__":
    ok = unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a in ("Measuring", "FlatBack", "TwoPieces", "Ranking", "Products", "Data")], exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
