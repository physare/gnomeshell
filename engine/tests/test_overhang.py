"""Tests for overhang that counts what is hidden behind other parts, and for a
relief's thickness without its backing, on shapes whose answer is known.

    blender -b --factory-startup --python engine/tests/test_overhang.py
or, with the bpy package installed:  python engine/tests/test_overhang.py [Hidden|Buried|Outside|SameBits|SideBySide|OneNumber|ReliefThickness ...]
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
import room  # noqa: E402
import seam  # noqa: E402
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

    def test_a_wide_base_that_leans_a_hair_does_not_hide_itself(self):
        def build(bm):
            slab(bm, (-200, -200, 0), (200, 200, 20))
            slab(bm, (-10, -10, 20), (10, 10, 400))
            for v in bm.verts:
                if abs(v.co.z) < 1e-6:
                    v.co.z = 0.01 * v.co.x  # 0.6 degrees, inside the 2 that are let go
        C = catching(made(build))
        under = (C.nrm[:, 2] < -0.98) & (C.cen[:, 2] < 4)
        self.assertGreater(under.sum(), 1000)
        for d in ((-1, 0, 0), (1, 0, 0), (-0.9, 0.3, 0)):
            self.assertEqual(C.over(under, d), 0.0, d)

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


def two_bodies():
    """A block with a narrower one pushed 10 mm down into it, as parts of a scan are."""
    return made(lambda bm: (slab(bm, (-20, -20, 0), (20, 20, 40)), slab(bm, (-10, -10, 30), (10, 10, 70))))


def cap_on_a_stalk():
    """A mushroom made of overlapping bodies, its foot holding a second block inside."""
    def build(bm):
        slab(bm, (-30, -30, 0), (30, 30, 40))
        slab(bm, (-28, -28, 2), (28, 28, 38))
        slab(bm, (-10, -10, 36), (10, 10, 80))
        slab(bm, (-16, -16, 76), (16, 16, 90))
    return made(build)


class Buried(unittest.TestCase):
    """What lies inside another body of the model is not surface."""

    def test_it_is_left_out(self):
        C = catching(two_bodies())
        self.assertAlmostEqual(C.total, 2 * 40 * 40 + 4 * 40 * 40 + 4 * 20 * 30, delta=1)  # the outside of the two together
        base = (C.nrm[:, 2] < -0.98) & (C.cen[:, 2] < 1)
        self.assertEqual(C.over(~base, (0, 0, 1)), 0.0)  # the upper block's underside is inside the lower one

    def test_one_body_has_nothing_buried(self):
        for make in (shapes.figure, shapes.hip_arm):
            shapes.clear()
            self.assertFalse(ms.buried(*ms._world_tris(make())).any())

    def test_nothing_hooks_on_it_and_a_hook_still_does(self):
        self.assertEqual(ms.held_pieces(two_bodies(), [{"hs": [], "pull": (0, 0, 1)}]), [None])
        o = cap_on_a_stalk()
        specs = [{"hs": [], "pull": (0, 0, 1)}]
        self.assertIsNotNone(ms.held_pieces(o, specs)[0])  # under the cap
        free, info = room.clear(o, specs)
        self.assertEqual(ms.held_pieces(free, specs), [None])
        under = (32 * 32 - 20 * 20) * 36  # the hollow under the cap: not the stalk, and though the union takes volume away
        self.assertGreater(info[0]["fill_mm3"], 0.5 * under)
        self.assertLess(info[0]["fill_mm3"], 1.2 * under)


def ring_through_a_ball():
    """A ball on a neck, and a pin right through the neck into the ball: a loop
    round the pin inside it is far smaller than any round the neck."""
    def build(bm):
        slab(bm, (-30, -30, 0), (30, 30, 20))
        slab(bm, (-12, -12, 15), (12, 12, 60))
        slab(bm, (-30, -30, 55), (30, 30, 100))
        slab(bm, (-3, -3, 10), (3, 3, 70))
    return made(build)


class Outside(unittest.TestCase):
    """What is measured with lines, rays and rings meets nothing inside the model."""

    def test_the_bodies_as_one(self):
        co, tris = ms.outside(two_bodies())
        self.assertFalse(ms.buried(co, tris).any())
        cen, nrm, area = ms._tri_data(co, tris)
        self.assertAlmostEqual(area.sum(), 2 * 40 * 40 + 4 * 40 * 40 + 4 * 20 * 30, delta=1)
        o = shapes.hip_arm()
        for a, b in zip(ms.outside(o), ms._world_tris(o)):  # a model of one body as it is
            np.testing.assert_array_equal(a, b)

    def test_the_stretch_is_the_welded_models(self):
        o = ring_through_a_ball()
        loose = seam.suggest(o)["ratio"]
        co, tris = ms.outside(o)
        shapes.clear()
        me = bpy.data.meshes.new("welded")
        me.from_pydata(co.tolist(), [], np.asarray(tris).tolist())
        self.assertAlmostEqual(loose, seam.suggest(ms._new_obj("welded", me))["ratio"], delta=0.02)
        self.assertLess(loose, 60 / 24 + 0.4)  # a neck 24 across under a head 60 across, never the pin of 6

    def test_no_thin_part_and_no_line_inside(self):
        o = ring_through_a_ball()
        m = measure.measure(o)
        self.assertGreater(m["thinnest"], 15)  # the pin inside is 6 across
        for c in m["places"]["cuts"]["2"]:
            for line in c["lines"] if isinstance(c, dict) and "lines" in c else []:
                q = np.abs(np.array(line))
                self.assertFalse(((q[:, 0] < 3.1) & (q[:, 1] < 3.1) & (q[:, 2] > 21) & (q[:, 2] < 69)).all())


class SameBits(unittest.TestCase):
    """The quick way to search for a pull gives exactly what the plain sums do."""

    def test_search(self):
        C = catching(cap_on_a_stalk())
        P, faces = C.search(), C.cen[:, 0] > 0
        spots = faces[C.spots]
        np.testing.assert_array_equal(P.held(spots), spots.astype(np.float32) @ P.H)
        w = np.bincount(P.bins[faces], weights=C.area[faces], minlength=P.nb).astype(np.float32)
        over = w @ P.M + P.held(spots)
        self.assertEqual(P.best(faces, held=P.held(spots))[0], float(over.min()))

    def test_triangles_read_in_one_go(self):
        for make in (shapes.POSED["player"], two_bodies):  # triangles only, and a block of squares
            me = make().data
            me.calc_loop_triangles()
            self.assertEqual(ms._corners(me).tolist(), [v for t in me.loop_triangles for v in t.vertices])


class SideBySide(unittest.TestCase):
    def test_in_order_and_errors_come_through(self):
        self.assertEqual(ms.side_by_side(lambda x: x * x, range(9)), [x * x for x in range(9)])
        self.assertEqual(ms.side_by_side(lambda x: x, []), [])
        with self.assertRaises(ZeroDivisionError):
            ms.side_by_side(lambda x: 1 / x, [1, 0, 2])

    def test_the_cuts_are_those_found_one_at_a_time(self):
        o, most = shapes.POSED["player"](), ms.WORKERS
        try:
            ms.WORKERS = 1
            alone = measure._cuts(o, 6, 2.0, catching(o))
        finally:
            ms.WORKERS = most
        self.assertEqual(json.dumps(alone), json.dumps(measure._cuts(o, 6, 2.0, catching(o))))


class OneNumber(unittest.TestCase):
    """The advisor, the marks on the model and the Cuts tab, for the same pieces."""

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_same_percentage_everywhere(self):
        for make in (shapes.figure, shapes.relief, shapes.hip_arm, ball_behind_plate, lambda: plaque(BLOCK, FIN), cap_on_a_stalk, shapes.intricate):  # the plaque's upright walls lie right between two bins of the pull search
            shapes.clear()
            o = make()
            co, tris = ms._world_tris(o)
            curve, cuts, parts = measure._cuts(o, 6, 2.0, ms.Catching(co, tris))
            with tempfile.TemporaryDirectory() as d:
                co[tris].astype("<f4").tofile(os.path.join(d, "model.f32"))
                with open(os.path.join(d, "places.json"), "w") as f:
                    json.dump({"cuts": cuts, "overhang": parts, "draft_deg": 2.0, "buried": np.flatnonzero(ms.buried(co, tris)).tolist()}, f)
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
    ok = unittest.main(argv=[sys.argv[0]] + [a for a in sys.argv[1:] if a in ("Hidden", "Buried", "Outside", "SameBits", "SideBySide", "OneNumber", "ReliefThickness")], exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
