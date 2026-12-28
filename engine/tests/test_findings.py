"""Tests for where the Mold advisor's findings are on the model.

    python engine/tests/test_findings.py [Gaps|Seams|Limbs|Shown ...]
(the groups don't depend on each other, so they can run side by side)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import json
import math
import os
import sys
import unittest

import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import measure  # noqa: E402
import mold_shell as ms  # noqa: E402
import seam  # noqa: E402
import shapes  # noqa: E402
import web  # noqa: E402

EVERY = {**shapes.ALL, **shapes.POSED}


def make(name):
    shapes.clear()
    return EVERY[name]()


def tree(o):
    co, tris = ms._world_tris(o)
    return BVHTree.FromPolygons([tuple(v) for v in co], [tuple(t) for t in tris])


def off(t, pts):
    return max(t.find_nearest(Vector(p))[3] for p in pts)


class Gaps(unittest.TestCase):
    def check_gap(self, o, g, near):
        """The mark is round the gap: its middle where the gap is, open straight through, with the model at its edge."""
        self.assertLess(np.linalg.norm(np.array(g["point"]) - near), 12, g["point"])
        t, d = tree(o), Vector(web.direction(g["az"], g["tilt"]))
        for s in (1, -1):
            self.assertIsNone(t.ray_cast(Vector(g["point"]), d * s)[0])
        q = np.array(g["loops"][0])
        self.assertLess(np.ptp(q @ np.array(d)), 0.3)  # flat, facing the way it's looked at
        c = q.mean(0)
        blocked = lambda p: any(t.ray_cast(Vector(p), d * s)[0] is not None for s in (1, -1)) or t.ray_cast(Vector(p) - d * 500, d)[0] is not None  # noqa: E731
        out = [p + (p - c) / np.linalg.norm(p - c) * 3.0 for p in q]
        self.assertGreater(np.mean([blocked(p) for p in out]), 0.95)
        self.assertGreater(np.mean([not blocked(p - (p - c) / np.linalg.norm(p - c) * 3.0) for p in q]), 0.95)

    def test_marks_are_on_the_gaps_and_agree_with_find_gaps(self):
        for name, at in (("striding", [(0, 0, 50)]), ("hip_arm", [(55, 0, 150)]), ("two_gaps", [(0, 0, 50), (58, 0, 164)])):
            o = make(name)
            m = measure.measure(o)
            got = m["places"]["gaps"]
            self.assertEqual(len(got), len(at), name)
            self.assertEqual(m["gaps_cm2"], [w["area"] for w in web.find(o)])
            for g, near in zip(got, at):
                self.check_gap(o, g, near)

    def test_no_gap_no_mark(self):
        for name in ("dome", "mushroom", "raised_arm"):
            self.assertEqual(web.find(make(name)), [])

    def test_a_web_takes_its_gap_off_the_list(self):
        o = make("two_gaps")
        g = web.find(o)
        webbed, _ = web.add_web(o, g[1]["point"], g[1]["az"], g[1]["tilt"])
        left = web.find(webbed)
        self.assertEqual(len(left), 1)
        self.assertLess(np.linalg.norm(np.array(left[0]["point"]) - g[0]["point"]), 5)

    def test_marks_follow_a_model_that_is_turned_and_sized(self):
        o = make("hip_arm")
        M = Matrix.Rotation(math.radians(35), 4, "Z") @ Matrix.Scale(1.6, 4)
        near = M @ Vector((55, 0, 150))
        o.data.transform(M)
        bpy.context.view_layer.update()
        g = web.find(o)
        self.assertEqual(len(g), 1)
        g[0]["loops"] = web.outline(o, g)[0]
        self.check_gap(o, g[0], np.array(near))


class Seams(unittest.TestCase):
    def test_the_slit_lies_on_the_model_from_the_bottom_to_the_widest_part(self):
        for name in ("mushroom", "striding", "runner", "figure", "two_feet"):
            o = make(name)
            s = seam.suggest(o)
            line, z0 = np.array(s["line"]), float(ms._world_tris(o)[0][:, 2].min())
            self.assertLess(off(tree(o), line), 0.6, name)
            self.assertLess(line[0, 2], z0 + 4, name)
            self.assertAlmostEqual(line[-1, 2], s["top"], delta=0.03 * o.dimensions.z, msg=name)
            side = (line[:, :2] - np.array(s["point"])[:2]) @ np.array([-s["out"][1], s["out"][0]])
            self.assertLess(np.abs(side).max(), 0.5, name)  # and straight, where the seam card stands

    def test_parting_lines_and_cuts_lie_on_the_model_and_in_their_planes(self):
        for name in ("figure", "relief"):
            o = make(name)
            p = measure.measure(o)["places"]
            t = tree(o)
            self.assertGreater(len(p["cuts"]), 1)
            for cuts in (*p["cuts"].values(), p["upright"]):
                for c in cuts:
                    self.assertTrue(c["lines"], (name, c["id"]))
                    for q in c["lines"]:
                        self.assertLess(off(t, q), 1.0)
                        self.assertLess(np.abs((np.array(q) - c["point"]) @ np.array(c["normal"])).max(), 0.2)
                        for pt, n in measure._sides(c["parent"], cuts) if c["parent"] else ():
                            self.assertGreater(((np.array(q) - pt) @ np.array(n)).min(), -0.2)

    def test_the_parting_line_is_the_one_the_tools_use(self):
        import moldbox
        o = make("mushroom")
        p, n = moldbox._parting(o, {})
        u = measure.measure(o)["places"]["upright"][0]
        self.assertLess((Vector(u["point"]) - p).length + (Vector(u["normal"]) - n).length, 1e-3)

    def test_a_seam_card_stands_on_the_floor_unless_told_where_to_start(self):
        o = make("mushroom")
        s = seam.suggest(o)
        a, ia = seam.card_solid(o, s["point"], s["out"], s["top"])
        self.assertLess(ia["bottom"], 1)
        b, ib = seam.card_solid(o, s["point"], s["out"], s["top"], bottom=40)
        self.assertEqual(ib["bottom"], 40)
        self.assertGreater(ms._world_tris(b)[0][:, 2].min(), 39.9)
        self.assertFalse(ms._open_edges(b.data))


class Limbs(unittest.TestCase):
    def test_a_part_standing_clear_is_measured_on_its_own(self):
        o = make("raised_arm")
        s = seam.suggest(o)
        self.assertLess(s["body"], 1.7)
        self.assertAlmostEqual(s["ratio"], 21 / 9, delta=0.2)  # the fist over the arm
        arm = s["openings"][0]
        self.assertGreater(arm["line"][-1][0], 85)  # out to the fist
        self.assertLess(off(tree(o), arm["line"]), 0.2)

    def test_a_leg_held_out_behind(self):
        found = seam.suggest(make("runner"))["openings"]
        leg = [q for q in found if q["line"][-1][1] > 90]
        self.assertEqual(len(leg), 1)
        self.assertTrue(leg[0]["card"])

    def test_two_feet_each_open(self):
        s = seam.suggest(make("two_feet"))
        self.assertGreater(s["ratio"], 2.5)
        x = s["line"][0][0]
        leg = [q for q in s["openings"] if q["line"][0][2] < 5]
        self.assertEqual(len(leg), 1)
        self.assertLess(leg[0]["line"][0][0] * x, 0)  # the foot the main seam doesn't open

    def test_nothing_where_there_is_nothing(self):
        for name in ("dome", "relief", "mushroom", "bust"):
            self.assertEqual(seam.suggest(make(name))["openings"], [], name)
        arm = [q for q in seam.suggest(make("hip_arm"))["openings"] if q["line"][-1][0] > 60]
        self.assertEqual(arm, [])  # an arm on the hip is a closed gap

    def test_the_reason_says_so(self):
        m = measure.measure(make("raised_arm"))
        x = {q["id"]: q for q in advisor.advise(m)["methods"]}["latex"]
        self.assertEqual(x["seam"]["id"], "slit")
        self.assertIn("opening of its own", x["seam"]["why"])
        self.assertEqual(x["seam_show"]["limbs"], [0])


class Shown(unittest.TestCase):
    def test_every_reason_that_can_be_shown_has_a_place(self):
        for name in ("dome", "figure", "two_gaps", "relief"):
            m = json.loads(json.dumps(measure.measure(make(name))))
            P = m["places"]
            for x in advisor.advise(m)["methods"]:
                for s in [x["seam_show"]] + [r["show"] for r in x["reasons"]]:
                    if s is None:
                        continue
                    if s["what"] in ("gaps", "thin"):
                        self.assertTrue(P[s["what"]], (name, x["id"], s))
                    elif s["what"] == "slit":
                        self.assertTrue(P["slit"]["line"] if s["main"] else s["limbs"], (name, x["id"], s))
                    elif s["what"] == "upright":
                        self.assertTrue(P["upright"][0]["lines"])
                    else:
                        at = P[s["of"]] if s.get("of") else P  # plaster and the mother mold have cuts of their own
                        self.assertTrue(at[s["what"]][str(s["n"])], (name, x["id"], s))
                if name == "dome":
                    self.assertIsNone(x["seam_show"])

    def test_thin_spots_are_thin(self):
        o = make("figure")
        P = measure.measure(o)["places"]["thin"]
        t = tree(o)
        for p in P[::20]:
            d = -Vector(p[3:])
            self.assertLess(t.ray_cast(Vector(p[:3]) + d * 0.01, d)[3], 10.5)


if __name__ == "__main__":
    ok = unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a in ("Gaps", "Seams", "Limbs", "Shown")], exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
