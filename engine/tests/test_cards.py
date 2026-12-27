"""Tests for seam cards, upright and leaning.

    python engine/tests/test_cards.py [Upright|Limbs|Placed|Spots|Engine ...]
(the groups don't depend on each other, so they can run side by side)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import json
import math
import os
import sys
import tempfile
import unittest

import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import measure  # noqa: E402
import mold_shell as ms  # noqa: E402
import seam  # noqa: E402
import shapes  # noqa: E402

EVERY = {**shapes.ALL, **shapes.POSED}


def make(name):
    shapes.clear()
    return EVERY[name]()


def tree(o):
    co, tris = ms._world_tris(o)
    return BVHTree.FromPolygons([tuple(v) for v in co], [tuple(t) for t in tris])


def arm_of(o):
    return next(q for q in seam.suggest(o)["openings"] if q["card"]["along"][0] > 0.5)


class Case(unittest.TestCase):
    def check(self, o, card, info, line, gap=0.0, ends=2.0):
        """Closed, flush along the whole marked line, out of the model and off the floor, and all in one plane."""
        self.assertFalse(ms._open_edges(card.data))
        co, tris = ms._world_tris(card)
        self.assertGreater(ms._tri_volume(co, tris), 0)
        t, m = tree(card), tree(o)
        far = [t.find_nearest(Vector(p))[3] for p in line]
        self.assertLess(np.percentile(far, 97), gap + 0.7)
        self.assertLess(max(far), gap + ends)
        inside = [m.find_nearest(Vector(p)) for p in co]
        self.assertLess(max((h[0] - Vector(p)).dot(h[1]) for h, p in zip(inside, co)), 0.1)  # nowhere in the model
        self.assertGreater(co[:, 2].min(), float(ms._world_tris(o)[0][:, 2].min()) - 0.01)
        off = np.abs((co - np.array(info["point"])) @ np.array(info["normal"]))
        self.assertLess(off.max(), max(info["thick"], 2.0) / 2 + 0.01)
        A = seam.flat_matrix(co, info["out"], info["normal"])
        flat = co @ A[:3, :3].T + A[:3, 3]
        self.assertLess(np.ptp(flat[:, 2]), max(info["thick"], 2.0) + 0.01)  # and it lies flat for printing
        self.assertAlmostEqual(float(flat.min()), 0.0, delta=1e-3)


class Upright(Case):
    def test_an_upright_card_is_made_as_it_always_was(self):
        """The numbers are from 0.26.0."""
        o = make("bust")
        s = seam.suggest(o)
        saved = {"point": s["point"], "out": s["out"], "top": s["top"]}  # as the app has always kept one
        a, ia = seam.card_solid(o, s["point"], s["out"], s["top"])
        b, ib = seam.solid(o, saved)
        self.assertEqual(ia, ib)
        pa, pb = ms._world_tris(a), ms._world_tris(b)
        self.assertTrue(np.array_equal(pa[0], pb[0]) and np.array_equal(pa[1], pb[1]))
        self.assertNotIn("normal", ib)
        self.assertFalse(ms._open_edges(b.data))
        self.assertEqual(s["openings"], [])
        c, ic = seam.solid(o, dict(saved, bottom=200.0))  # one that starts higher up, from 0.26.0
        self.assertEqual(ic["bottom"], 200.0)


class Limbs(Case):
    def test_every_marked_opening_takes_a_card(self):
        for name in ("raised_arm", "level_arm", "striding", "two_feet", "runner"):
            o = make(name)
            found = seam.suggest(o)["openings"]
            self.assertTrue(found, name)
            for q in found:
                self.assertIsNotNone(q["card"], name)
                card, info = seam.solid(o, q["card"])
                with self.subTest(name=name, ratio=q["ratio"]):
                    self.check(o, card, info, q["line"])
                    self.assertAlmostEqual(info["back"] + info["ahead"], q["card"]["back"] + q["card"]["ahead"], delta=0.6)

    def test_an_arm_held_straight_out(self):
        o = make("level_arm")
        q = arm_of(o)
        self.assertLess(abs(q["card"]["along"][2]), 0.1)
        for kw in ({"gap": 0.5}, {"rim_w": 8.0, "rim_t": 2.0}):
            card, info = seam.solid(o, q["card"], **kw)
            self.check(o, card, info, q["line"], kw.get("gap", 0.0))

    def test_the_card_stays_on_its_line_when_the_model_is_turned_and_sized(self):
        o = make("raised_arm")
        q = arm_of(o)
        M = Matrix.Translation((5, -8, 0)) @ Matrix.Rotation(math.radians(90), 4, "Z") @ Matrix.Diagonal((1.4, 1.0, 1.2, 1.0))
        o.data.transform(M)
        bpy.context.view_layer.update()
        R, c = M.to_3x3(), q["card"]
        a = R @ Vector(c["along"])
        moved = {"point": list(M @ Vector(c["point"])), "along": list(a.normalized()), "out": list(R @ Vector(c["out"])), "back": c["back"] * a.length, "ahead": c["ahead"] * a.length}
        card, info = seam.solid(o, moved)
        self.check(o, card, info, [list(M @ Vector(p)) for p in q["line"]], ends=4.0)  # sized more one way than another, its ends are no longer quite square


class Placed(Case):
    def test_one_leaned_by_hand(self):
        o = make("bust")
        t = tree(o)
        hit = t.ray_cast(Vector((500, 0, 90)), Vector((-1, 0, 0)))[0]
        a = math.radians(12)
        card, info = seam.solid(o, {"point": list(hit), "out": [1, 0, 0], "along": [0, math.sin(a), math.cos(a)], "back": 60, "ahead": 0})
        self.check(o, card, info, info["line"])
        self.assertAlmostEqual(info["back"], 60, delta=1)

    def test_a_card_that_cannot_serve_says_so(self):
        o = make("level_arm")
        c = arm_of(o)["card"]
        with self.assertRaises(RuntimeError):  # far longer than the arm
            seam.solid(o, dict(c, ahead=300))
        with self.assertRaises(RuntimeError):  # not on the model
            seam.solid(o, dict(c, point=[300, 0, 300]))
        o = make("dome")
        with self.assertRaises(RuntimeError):  # facing into the bench
            seam.solid(o, {"point": [0, 0, 0], "out": [0, 0, -1], "along": [1, 0, 0], "back": 20, "ahead": 20})

    def test_no_card_past_something_in_the_way(self):
        """Close under the arm of a figure there is no room for a flap along all of it."""
        import bmesh
        shapes.clear()
        bm = bmesh.new()
        shapes.rod(bm, (0, 0, -10), (0, 0, 150), 30)
        shapes.rod(bm, (0, 0, 130), (120, 0, 130), 10)
        shapes.rod(bm, (55, 0, -10), (55, 0, 118), 8)  # a post that ends 2 mm under the arm
        o = shapes._finish("post", bm, 1.0)
        c = {"point": [70, 0, 120], "out": [0, 0, -1], "along": [1, 0, 0], "back": 35, "ahead": 35}
        with self.assertRaises(RuntimeError) as e:
            seam.solid(o, c)
        self.assertIn("in the card's way", str(e.exception))
        seam.solid(o, dict(c, point=[70, 0, 140], out=[0, 0, 1]))  # on top there is


def turned(deg, at=(0, 0, 0)):
    a = math.radians(deg)
    return [(list(at), [-math.sin(a), math.cos(a), 0.0])]


class Spots(Case):
    """The other places Suggest a spot can pick from."""

    def test_every_place_opens_the_skin_as_far_as_the_first(self):
        for name in ("mushroom", "raised_arm", "striding", "two_feet"):
            o = make(name)
            s, z0, t = seam.suggest(o), float(ms._world_tris(o)[0][:, 2].min()), tree(o)
            got = seam.spots(o, turned(20, (2, 3, 0)))["spots"]
            self.assertTrue(got, name)
            self.assertIn([round(x, 6) for x in s["out"]], [[round(x, 6) for x in q["card"]["out"]] for q in got])  # the first is one of them
            for q in got:
                self.assertEqual(q["card"]["top"], s["top"])
                line = np.array(q["line"])
                self.assertLess(line[0, 2], z0 + 4)
                self.assertGreater(line[:, 2].max(), s["top"] - 0.03 * o.dimensions.z)
                self.assertLess(max(t.find_nearest(Vector(p))[3] for p in line), 0.6)

    def test_there_is_one_along_the_cut(self):
        o = make("mushroom")
        p, n = turned(35, (3, -4, 0))[0]
        on = [q for q in seam.spots(o, [(p, n)])["spots"] if abs((np.array(q["card"]["point"]) - p) @ n) < 0.1 and abs(np.array(q["card"]["out"]) @ n) < 1e-6]
        self.assertEqual(len(on), 2)  # one on each side
        for q in on:
            self.assertLess(np.abs((np.array(q["look"]["face"]) - p) @ n).max(), 0.2)
        self.assertEqual(len(seam.spots(o, [((0, 0, 50), (0, 0, 1))])["spots"]), 16)  # a level cut brings none

    def test_the_space_under_an_arm_is_not_the_first_choice(self):
        """Along the cut there are two sides: one is under the arm, and a card there would fill all of it."""
        for name in ("raised_arm", "level_arm"):
            got = [q for q in seam.spots(make(name), turned(0))["spots"] if abs(q["card"]["out"][1]) < 1e-6]
            best = min(got, key=lambda q: q["score"])
            self.assertLess(best["card"]["out"][0], 0, name)

    def test_a_limbs_places_take_a_real_card(self):
        o = make("raised_arm")
        q = next(x for x in seam.spots(o, turned(0))["spots"] if any(k["card"] and k["card"]["along"][0] > 0.5 for k in x["openings"]))
        arm = next(k for k in q["openings"] if k["card"]["along"][0] > 0.5)
        self.assertGreater(len(arm["spots"]), 4)
        flat = [s for s in arm["spots"] if abs(np.cross(s["card"]["along"], s["card"]["out"])[1]) > 0.9999 and abs(s["card"]["point"][1]) < 0.05]
        self.assertTrue(flat)  # one in the cut's own plane
        card, info = seam.solid(o, flat[0]["card"])
        self.check(o, card, info, info["line"])
        self.assertAlmostEqual(info["back"] + info["ahead"], arm["card"]["back"] + arm["card"]["ahead"], delta=1.0)

    def test_the_quick_look_is_close_to_the_made_card(self):
        for name in ("mushroom", "raised_arm"):
            o = make(name)
            s = seam.suggest(o)
            co, tris = ms._world_tris(o)
            for c in [{"point": s["point"], "out": s["out"], "top": s["top"]}] + [q["card"] for q in s["openings"]]:
                look = seam.outlook(co, tris, c)
                card, info = seam.solid(o, c)
                info = info if info.get("normal") else dict(info, **seam.faces(o, card, info))
                area = lambda q: len(q["face"]) * q["cell_mm2"]  # noqa: E731
                self.assertAlmostEqual(area(look) / area(info), 1.0, delta=0.12, msg=name)
                np.testing.assert_allclose(look["normal"], info["normal"], atol=1e-6)


class Engine(unittest.TestCase):
    def test_a_shell_built_with_a_leaning_card(self):
        os.environ["HOME"] = tempfile.mkdtemp()
        import server
        server.OUT_ROOT = tempfile.mkdtemp()
        o = make("raised_arm")
        path = os.path.join(server.OUT_ROOT, "in.stl")
        ms._write_stl(path, *ms._world_tris(o))
        with open(path, "rb") as f:
            server.job_load(f.read(), "arm.stl")
        latex = server._latex()
        q = arm_of(latex)
        seen = server.job_seam_preview([q["card"], dict(q["card"], point=[400, 0, 400])])
        self.assertTrue(seen["url"] and seen["cards"][0]["face"] and seen["cards"][0]["rim"])
        self.assertIn("error", seen["cards"][1])
        saved = server.job_seam_save([q["card"]])["files"]
        self.assertTrue(saved[0]["closed"])
        self.assertLess(saved[0]["size"][2], 1.0)
        c = server.job_suggest(0)
        r = server.job_build([{"point": c["point"], "normal": c["normal"]}], server.load_settings(), seam_cards=[q["card"]])
        self.assertEqual(r["seam_cards"], 1)
        self.assertFalse(r.get("open_pieces"))
        json.dumps(r)
        with self.assertRaises(RuntimeError):
            server.job_build([{"point": c["point"], "normal": c["normal"]}], server.load_settings(), seam_cards=[dict(q["card"], point=[400, 0, 400])])
        # sized and turned: the engine says how, so the card can go along
        before = np.array(ms._world_tris(server._latex())[0])
        for op, v in (("rotate", {"axis": "x", "deg": 90}), ("scale", [1.2, 1.0, 0.9])):
            M = np.array(server.job_prep(op, v)["moved"])
            after = np.array(ms._world_tris(server._latex())[0])
            self.assertLess(np.abs(before @ M[:3, :3].T + M[:3, 3] - after).max(), 0.01)
            before = after
        self.assertTrue(measure.signature(server._latex()))


if __name__ == "__main__":
    ok = unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a in ("Upright", "Limbs", "Placed", "Spots", "Engine")], exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
