"""Tests for overhang that counts what is hidden behind other parts, and for a
relief's thickness without its backing, on shapes whose answer is known.

    blender -b --factory-startup --python engine/tests/test_overhang.py
or, with the bpy package installed:  python engine/tests/test_overhang.py [Hidden|OneNumber|ReliefThickness ...]
OneNumber also needs node, for the screen's own count.
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import bmesh
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import measure  # noqa: E402
import mold_shell as ms  # noqa: E402
import shapes  # noqa: E402

PI = math.pi
AWAY = 2 * PI * 30.0 ** 2 * (1 - math.sin(math.radians(2)))  # of that ball, what faces away from a pull by more than the 2 degrees that are let go
R, W, T = 30.0, 100.0, 6.0  # a ball, and a plate W x W x T standing 40 mm in front of it (toward -y)


def slab(bm, lo, hi, step=2.0):
    """A block with its faces cut into small squares, as a scan's are."""
    lo, hi = np.array(lo, float), np.array(hi, float)
    seen = {}

    def vert(p):
        k = tuple(np.round(p, 4))
        if k not in seen:
            seen[k] = bm.verts.new(p)
        return seen[k]
    for ax in range(3):
        a, b = (ax + 1) % 3, (ax + 2) % 3
        na, nb = (max(1, round((hi[k] - lo[k]) / step)) for k in (a, b))
        for end in (lo, hi):
            def at(i, j):
                p = np.zeros(3)
                p[ax], p[a], p[b] = end[ax], lo[a] + (hi[a] - lo[a]) * i / na, lo[b] + (hi[b] - lo[b]) * j / nb
                return vert(p)
            for i in range(na):
                for j in range(nb):
                    q = [at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)]
                    bm.faces.new(q if end is hi else q[::-1])


def made(build):
    shapes.clear()
    bm = bmesh.new()
    build(bm)
    return shapes._finish("known", bm, 0)


def ball_behind_plate(half=False):
    def build(bm):
        shapes.ball(bm, (0, 0, 60), R, sub=6)
        slab(bm, (0 if half else -W / 2, -40 - T, 10), (W / 2, -40, 110))
    return made(build)


def catching(o):
    return ms.Catching(*ms._world_tris(o))


def every(C):
    return np.ones(len(C.area), bool)


class Hidden(unittest.TestCase):
    def near(self, got, want, share=0.012):
        self.assertAlmostEqual(got / want, 1, delta=share, msg=(got, want))

    def test_a_ball_behind_a_plate(self):
        C = catching(ball_behind_plate())
        half, plate = 2 * PI * R * R, W * W
        # toward the plate: the ball's far half faces away, its near half is hidden, and the plate's back faces away
        self.near(C.over(every(C), (0, -1, 0)), half + half + plate)
        # the other way: half the ball and the plate's front face away, and the ball hides its own outline on the plate
        self.near(C.over(every(C), (0, 1, 0)), AWAY + plate + PI * R * R)
        # sideways and up nothing is in front of anything
        self.near(C.over(every(C), (0, 0, 1)), AWAY + W * T)
        self.near(C.over(every(C), (1, 0, 0)), AWAY + W * T)

    def test_half_a_plate_hides_half(self):
        C = catching(ball_behind_plate(half=True))
        self.near(C.over(every(C), (0, -1, 0)), 1.5 * 2 * PI * R * R + W * W / 2)

    def test_a_cut_frees_what_was_hidden_only_when_it_lets_the_piece_go_another_way(self):
        C = catching(ball_behind_plate())
        n = np.array([1.0, 0, 0])
        both = [[((0, 0, 60), n)], [((0, 0, 60), -n)]]  # through the ball and the plate: each half goes sideways
        self.assertLess(measure._left(C, both)[0], 0.05)
        n = np.array([0, 1.0, 0])
        between = [[((0, -35, 60), n)], [((0, -35, 60), -n)]]  # between them: the plate's piece can go up, the ball's has to pass half the ball
        got, parts = measure._left(C, between)
        self.assertAlmostEqual(got, 100 * (AWAY + W * T) / C.total, delta=0.2)
        for q in parts:
            faces = np.all([(C.cen - np.array(p)) @ np.array(m) >= 0 for p, m in q["hs"]], axis=0)
            best = min(C.over(faces, d) for d in ((1, 0, 0), (-1, 0, 0), (0, 0, 1), q["hs"][0][1]))
            self.assertLess(C.over(faces, q["pull"]), best * 1.02 + 1)

    def test_a_mushroom_lifted_off(self):
        """Up: the cap's underside faces away, and the whole stalk is under the cap."""
        def build(bm):
            slab(bm, (-10, -10, 0), (10, 10, 80))
            slab(bm, (-40, -40, 80.5), (40, 40, 100))
        C = catching(made(build))
        base = (C.nrm[:, 2] < -0.98) & (C.cen[:, 2] < 1)
        self.near(C.over(~base, (0, 0, 1)), 80 * 80 + 4 * 20 * 80 + 20 * 20)

    def test_nothing_hides_on_a_shape_that_curves_out_everywhere(self):
        rng = np.random.default_rng(3)

        def build(bm):
            shapes.ball(bm, (0, 0, 120), 100, (1, 0.7, 1.2), 6)
            for v in bm.verts:  # as rough as a scan
                v.co += v.co.normalized() * float(rng.normal(0, 0.05))
        o = made(build)
        C = catching(o)
        for d in rng.normal(size=(25, 3)):
            hid = C.mask(d) & (C.nrm @ (d / np.linalg.norm(d)) >= -C.tol)
            self.assertLess(100 * C.area[hid].sum() / C.total, 0.02, d)

    def test_it_agrees_with_rays(self):
        for name in ("figure", "intricate"):
            shapes.clear()
            o = shapes.ALL[name]()
            co, tris = ms._world_tris(o)
            C, tree, size = ms.Catching(co, tris), BVHTree.FromPolygons(co.tolist(), tris.tolist()), float(np.ptp(co, axis=0).max())
            some = np.random.default_rng(0).choice(len(C.area), 6000, p=C.area / C.total)
            for d in ((0, 0, 1), (1, 0, 0), (0, -1, 0), (0.6, 0.3, 0.2)):
                d = np.array(d, float) / np.linalg.norm(d)
                ray = [C.nrm[i] @ d < -C.tol or tree.ray_cast(Vector(C.cen[i] + C.nrm[i] * 4e-3 * size), Vector(d))[0] is not None for i in some]
                got = C.mask(d)[some]
                self.assertLess(abs(100 * (np.mean(ray) - got.mean())), 1.2, (name, d))
                self.assertLess(100 * np.mean(got & ~np.array(ray)), 0.6, (name, d))  # and it hardly ever sees what is not there


class OneNumber(unittest.TestCase):
    """The advisor, the marks on the model and the Cuts tab, for the same pieces."""

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_same_percentage_everywhere(self):
        for make in (shapes.figure, shapes.relief, shapes.hip_arm, ball_behind_plate, lambda: plaque(BLOCK, FIN), shapes.intricate):  # the plaque's upright walls lie right between two bins of the pull search
            shapes.clear()
            o = make()
            co, tris = ms._world_tris(o)
            curve, cuts, parts = measure._cuts(o, 6, 2.0, ms.Catching(co, tris))
            with tempfile.TemporaryDirectory() as d:
                co[tris].astype("<f4").tofile(os.path.join(d, "model.f32"))
                with open(os.path.join(d, "places.json"), "w") as f:
                    json.dump({"cuts": cuts, "overhang": parts, "draft_deg": 2.0}, f)
                r = subprocess.run(["node", os.path.join(HERE, "overhang_on_screen.mjs"), d], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            for n, x in curve:
                tab, marks = json.loads(r.stdout)["out"][str(n)]
                self.assertAlmostEqual(x, tab, delta=0.05, msg=(o.name, n))
                self.assertAlmostEqual(x, marks, delta=0.05, msg=(o.name, n))

    def test_a_result_measured_before_is_marked_and_can_be_measured_again(self):
        import results
        old = {"scan": "Gnome", "app": "0.35.0", "measure_version": 1, "measures": {"cuts": [[2, 0.41]]}}
        self.assertFalse(results.numbers(old, measure.VERSION)[1])
        self.assertEqual(results.standing(old, measure.VERSION, lambda scan: True), "older")
        self.assertEqual(results.standing(dict(old, again={"version": measure.VERSION, "measures": {"cuts": [[2, 0.53]]}}), measure.VERSION, lambda scan: True), "again")

    def test_measurements_from_before_are_taken_again(self):
        import server
        shapes.clear()
        o = shapes.dome()
        lim = {k: v["value"] for k, v in advisor.load_data()["limits"].items()}
        s = {k: 2 for k in ("draft_deg", "auto_max_pieces", "pour_from", "vent_d_mm", "vent_min_mm3", "pour_d_mm")}
        now = server._advice_key(o, s, lim)
        self.assertEqual(now, server._advice_key(o, s, lim))
        self.assertNotEqual(now, ["places 4", 1] + now[2:])
        self.assertNotEqual(now, server._advice_key(o, s, dict(lim, relief_height=0.2)))  # what a relief is decides how its thickness is judged


BACK = 8.0  # the slab of the reliefs below, thinner than what counts as thin


def plaque(*parts, thick=BACK):
    def build(bm):
        slab(bm, (-100, -80, 0), (100, 80, thick), 2.5)
        for lo, hi in parts:
            slab(bm, lo, hi, 1.0)
    return made(build)


BLOCK = ((-60, -50, BACK), (-10, 50, BACK + 30))  # a thick part of the figure
FIN = ((30, -50, BACK), (34, 50, BACK + 30))      # 4 mm thick, standing up from the slab


class ReliefThickness(unittest.TestCase):
    def test_a_thin_backing_is_no_thin_part(self):
        m = measure.measure(plaque(BLOCK))
        self.assertTrue(advisor._is_relief(m, {k: v["value"] for k, v in advisor.load_data()["limits"].items()}))
        self.assertEqual((m["thin_pct"], m["places"]["thin"]), (0.0, []))
        # through the slab, it would all have been
        co, tris = ms._world_tris(plaque(BLOCK))
        cen, nrm, area = ms._tri_data(co, tris)
        t, _ = measure._thickness(co, tris, cen, nrm, area, (nrm[:, 2] < -0.98) & (cen[:, 2] < 0.5))
        self.assertGreater((t < 10).mean(), 0.4)

    def test_a_thin_part_of_the_figure_is_one_on_any_backing(self):
        fin = 2 * 100 * 30  # its two broad sides
        for thick in (BACK, 25.0):
            up = [tuple((x, y, z + thick - BACK) for x, y, z in q) for q in (BLOCK, FIN)]
            m = measure.measure(plaque(*up, thick=thick))
            C = catching(plaque(*up, thick=thick))
            front = C.total - 200 * 160
            self.assertAlmostEqual(m["thinnest"], 4.0, delta=0.1)
            self.assertAlmostEqual(m["thin_pct"], 100 * fin / front, delta=1.5)
            for x, y, z, *_ in m["places"]["thin"]:
                self.assertTrue(29 < x < 35 and z > thick - 0.1, (x, y, z))

    def test_whichever_way_it_stands(self):
        o = plaque(BLOCK, FIN)
        o.data.transform(Euler((math.radians(90), 0, math.radians(25))).to_matrix().to_4x4())
        o.data.transform(Matrix.Translation((0, 0, -min(v.co.z for v in o.data.vertices))))
        o.data.update()
        m = measure.measure(o)
        self.assertAlmostEqual(m["thinnest"], 4.0, delta=0.1)
        self.assertAlmostEqual(m["thin_pct"], measure.measure(plaque(BLOCK, FIN))["thin_pct"], delta=1.5)

    def test_a_full_figure_is_measured_as_before(self):
        def build(bm):
            slab(bm, (-50, -50, 0), (50, 50, 8))
            slab(bm, (-20, -20, 7), (20, 20, 150))
        m = measure.measure(made(build))
        self.assertGreater(m["thin_pct"], 10)  # the thin foot it stands on is part of it

    def test_the_advice_goes_by_the_figure(self):
        for parts, thin in (((BLOCK,), False), ((BLOCK, FIN), True)):
            x = {q["id"]: q for q in advisor.advise(measure.measure(plaque(*parts)))["methods"]}
            for key in ("urethane_pour", "plaster_piece"):
                self.assertEqual(any((r.get("show") or {}).get("what") == "thin" for r in x[key]["reasons"]), thin, (key, thin))


if __name__ == "__main__":
    ok = unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a in ("Hidden", "OneNumber", "ReliefThickness")], exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
