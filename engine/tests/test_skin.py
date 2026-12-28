"""Tests for a shell designed from the original: the skin worked out round it,
and the real distance from the original to the shell that is built.

    blender -b --factory-startup --python engine/tests/test_skin.py
or, with the bpy package installed:  python engine/tests/test_skin.py [Surface|Gaps|Engine|Finished ...]
(the groups don't depend on each other, so they can run side by side)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import math
import os
import sys
import tempfile
import unittest
from unittest import mock

import bmesh
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import mold_shell as ms  # noqa: E402
import shapes  # noqa: E402
import skin  # noqa: E402


# ------------------------------------------------------------ made-up originals

def boxes(name, *blocks):
    """Blocks (x0, y0, z0, x1, y1, z1) joined into one solid; "-" takes one away."""
    o = None
    for b in blocks:
        op, b = ("DIFFERENCE", b[1:]) if b[0] == "-" else ("UNION", b)
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        for v in bm.verts:
            v.co = Vector([b[i] if v.co[i] < 0 else b[i + 3] for i in range(3)])
        n = ms._new_obj(name, bm)
        if o is None:
            o = n
        else:
            ms._apply_booleans(o, [n], op)
            ms._remove(n)
    return o


def step():      # flat sides and an inside corner
    return boxes("step", (-40, -30, 0, 40, 30, 25), (-40, -30, 20, 0, 30, 80))


def slot(gap=4.0):  # two walls with a narrow gap between them, 30 mm deep
    return boxes("slot", (-40, -25, 0, 40, 25, 70), ("-", -gap / 2, -30, 40, gap / 2, 30, 80))


def bottle():    # a hollow with a mouth narrower than two skins, wide inside
    return boxes("bottle", (-35, -35, 0, 35, 35, 80), ("-", -20, -20, 30, 20, 20, 60), ("-", -2.5, -2.5, 55, 2.5, 2.5, 90))


def column(r=30):  # curved
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=128, radius1=r, radius2=r, depth=90, matrix=Matrix.Translation((0, 0, 45)))
    return ms._new_obj("column", bm)


def feet():      # stands on two feet: two openings at the base
    return boxes("feet", (-50, -20, 0, -15, 20, 40), (15, -20, 0, 50, 20, 40), (-50, -20, 35, 50, 20, 70))


# ------------------------------------------------------------ measuring

def tree(o):
    co, t = ms._world_tris(o)
    return BVHTree.FromPolygons(co.tolist(), t.tolist())


def spread(o, n=6000):
    """Points spread evenly over a surface, with the way each faces."""
    co, t = ms._world_tris(o)
    a, b, c = co[t[:, 0]], co[t[:, 1]], co[t[:, 2]]
    cr = np.cross(b - a, c - a)
    ar = np.linalg.norm(cr, axis=1)
    rng = np.random.default_rng(1)
    k = rng.choice(len(t), n, p=ar / ar.sum())
    r1, r2 = np.sqrt(rng.random(n)), rng.random(n)
    p = a[k] * (1 - r1)[:, None] + b[k] * (r1 * (1 - r2))[:, None] + c[k] * (r1 * r2)[:, None]
    return p, cr[k] / ar[k][:, None]


def dist(tr, pts):
    return np.array([tr.find_nearest(Vector(p))[3] for p in pts])


def solid(test, o):
    test.assertTrue(len(o.data.polygons))
    test.assertEqual(ms._open_edges(o.data), 0, o.name)


HALVES = [((0, 0.7, 0), (0, 1, 0), [])]


def build(outer, spouts=(), **kw):
    """The two halves of the shell round outer."""
    p, n, _ = HALVES[0]
    pcs = [{"id": "0.1p", "hs": [(p, n)]}, {"id": "0.1n", "hs": [(p, tuple(-x for x in n))]}]
    out, rep = ms.build_shell(outer, auto_cut=False, test_slices=False, cuts=HALVES, pieces=pcs, frame=((1, 0, 0), (0, 1, 0)),
                              units="MM", explode_mm=0, spouts=list(spouts), **kw)
    return out, rep


def from_original(test, o, d, near=0.12, **kw):
    """Build round the original's skin, and measure from the original to the
    plastic. Returns the distance for points spread over the original, those
    points, and which way each faces."""
    outer, _ = skin.make(o, d)
    solid(test, outer)
    pieces, _ = build(outer, **dict({"holes_per_corner": 0}, **kw))  # the bungee channels aren't what is measured
    test.assertEqual(len(pieces), 2)
    orig = tree(o)
    for q in pieces:
        solid(test, q)
        pts, _ = spread(q)
        test.assertGreater(dist(orig, pts).min(), d - near, f"{o.name}, {d} mm: the shell is too close")
    trees = [tree(q) for q in pieces]
    pts, nrm = spread(o)
    up = pts[:, 2] > 1.5 + d  # above the shell's own floor gap
    pts, nrm = pts[up], nrm[up]
    return np.min([dist(t, pts) for t in trees], axis=0), pts, nrm


class Surface(unittest.TestCase):
    """The real distance from the original to the built shell."""

    def check_all_round(self, make, ds, near=0.12, where=None, **kw):
        for d in ds:
            shapes.clear()
            o = make()
            got, pts, nrm = from_original(self, o, d, near, **kw)
            if where is not None:
                got = got[where(pts, nrm, d)]
            self.assertGreater(len(got), 500)
            lo, hi = np.percentile(got, [0.5, 99])
            self.assertGreater(lo, d - near, (o.name, d))
            self.assertLess(hi, d + near, (o.name, d))

    @staticmethod
    def off_the_corner(p, n, d):
        """Not right in the inside corner, where the rubber is thicker."""
        return ~((p[:, 0] > -0.1) & (p[:, 0] < d + 0.5) & (p[:, 2] > 24.9) & (p[:, 2] < 25.5 + d))

    def test_flat_and_inside_corner(self):
        self.check_all_round(step, (1.0, 3.7, 10.0), where=self.off_the_corner)
        got, p, _ = from_original(self, step(), 3.7)
        got = got[~self.off_the_corner(p, None, -0.2)]
        self.assertAlmostEqual(float(np.median(got)), 3.7 * math.sqrt(2), delta=0.35)  # the corner itself fills, square

    def test_curved(self):
        self.check_all_round(column, (2.1, 10.0))
        self.check_all_round(shapes.dome, (3.7,))

    def test_undercut(self):
        self.check_all_round(shapes.mushroom, (3.7,))

    def test_contour_shell(self):
        self.check_all_round(step, (3.7,), where=self.off_the_corner, shell_style="CONTOUR")

    def test_the_grid_follows_the_size(self):
        self.assertEqual(skin.grid_size(100, 3.7), skin.GRID_FINE)
        self.assertLess(skin.grid_size(2000, 2.0), 1.01)  # a thin skin on a big piece is still worked out finely enough


class Gaps(unittest.TestCase):
    def skin_of(self, o, d):
        outer, info = skin.make(o, d)
        solid(self, outer)
        self.assertEqual(len(ms._split_loose(outer)), 1)
        places, over = skin.find_bridges(o, outer, d, info["hollows"])
        return outer, places, over

    def test_a_narrow_gap_fills_solid_and_is_reported(self):
        shapes.clear()
        o = slot(4.0)
        outer, places, over = self.skin_of(o, 3.7)
        self.assertEqual(len(places), 1)
        p = places[0]
        self.assertAlmostEqual(p["gap_mm"][0], 4.0, delta=0.1)
        self.assertAlmostEqual(p["area_mm2"], 50 * 30, delta=150)
        self.assertLess(abs(p["at"][0]), 0.5)
        self.assertGreater(int(over.sum()), 0)
        # nothing of the shell is left in the gap
        pieces, _ = build(outer)
        for q in pieces:
            solid(self, q)
            co, _ = ms._world_tris(q)
            self.assertFalse(((np.abs(co[:, 0]) < 2) & (co[:, 2] > 42) & (co[:, 2] < 68) & (np.abs(co[:, 1]) < 24)).any())

    def test_a_wide_gap_stays_open_and_is_not_reported(self):
        shapes.clear()
        outer, places, over = self.skin_of(slot(12.0), 3.7)
        self.assertEqual((places, int(over.sum())), ([], 0))
        self.assertIsNone(tree(outer).ray_cast(Vector((0, -60, 60)), Vector((0, 1, 0)))[0])

    def test_an_inside_corner_is_not_a_bridge(self):
        shapes.clear()
        self.assertEqual(self.skin_of(step(), 3.7)[1], [])

    def test_a_hollow_it_closes_over_is_filled(self):
        shapes.clear()
        o = bottle()
        outer, places, _ = self.skin_of(o, 3.7)  # one closed solid, so no loose lump inside
        hollow = [p for p in places if "hollow_mm3" in p]
        self.assertEqual(len(hollow), 1)
        self.assertAlmostEqual(hollow[0]["hollow_mm3"] / ((40 - 7.4) ** 2 * (30 - 7.4)), 1, delta=0.1)
        pieces, _ = build(outer)
        self.assertEqual(len(pieces), 2)

    def test_the_base_stays_open_and_level(self):
        for make in (step, feet):
            shapes.clear()
            o = make()
            outer, _ = skin.make(o, 3.7)
            co, _ = ms._world_tris(outer)
            self.assertAlmostEqual(float(co[:, 2].min()), 0.0, places=3)
            for q in build(outer)[0]:
                solid(self, q)
                pts, nrm = spread(q)
                self.assertAlmostEqual(float(pts[:, 2].min()), 1.0, places=2)  # the usual floor gap, no more
                floor = tree(o)
                under = [p for p in pts if floor.ray_cast(Vector((p[0], p[1], -5)), Vector((0, 0, 1)))[0] is not None and p[2] < 5
                         and floor.ray_cast(Vector((p[0], p[1], -5)), Vector((0, 0, 1)))[0].z < 0.01]
                self.assertEqual(under, [], "plastic across the opening")

    def test_a_spout_keeps_its_end_open(self):
        shapes.clear()
        o = step()
        d = 3.7
        work, rec = ms.add_spout(o, (-20, 0, 80), (0, 0, 1), 20, 30)
        outer, _ = skin.make(work, d, [rec])
        solid(self, outer)
        self.assertAlmostEqual(float(ms._world_tris(outer)[0][:, 2].max()), 110.0, delta=0.05)  # level with the spout
        pieces, _ = build(outer, skin.grow_spouts([rec], d))
        for q in pieces:
            solid(self, q)
        ts = [tree(q) for q in pieces]
        for r in (0, 10, 13):  # straight in through the end, the rubber's own thickness included
            for t in ts:
                self.assertIsNone(t.ray_cast(Vector((-20 + r, 0.3, 200)), Vector((0, 0, -1)), 95)[0])


def specs():
    p, n = [0, 0.7, 0], [0, 1, 0]
    sl = {"point": [0, 0, 60], "normal": [1, 0, 0], "alt": None, "why": "top"}
    return ([{"id": 1, "point": p, "normal": n, "scope": []}],
            [{"id": "0.1p", "hs": [[p, n]], "pull": n, "order": 1, "slice": sl}, {"id": "0.1n", "hs": [[p, [0, -1, 0]]], "pull": [0, -1, 0], "order": 1}],
            [[1, 0, 0], [0, 1, 0]])


class Engine(unittest.TestCase):
    """The engine itself, with its own Documents folder."""

    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.home, "Documents"))
        os.environ["HOME"] = os.environ["USERPROFILE"] = cls.home
        import server
        cls.sv, cls.stl = server, {}
        for name, make in (("step", step), ("dome", shapes.dome), ("tub", lambda: column(70))):
            shapes.clear()
            path = os.path.join(cls.home, name + ".stl")
            ms._write_stl(path, *ms._world_tris(make()))
            with open(path, "rb") as f:
                cls.stl[name] = f.read()

    def plan(self, t=3.2, c=0.5, material="latex"):
        return self.sv.job_prep("skin", {"model": "original", "material": material, "thickness_mm": t, "clearance_mm": c})["skin"]

    def now(self):
        return self.sv._skin(self.sv._latex())

    def test_choice_is_saved_undone_and_reopened(self):
        sv = self.sv
        info = sv.job_load(self.stl["step"], "Bird.stl")
        self.assertEqual(info["skin"]["model"], "finished")
        self.assertEqual(info["skin"]["suggest"], "latex")
        self.assertIs(sv._outer(sv._latex())[0], sv._latex())  # today's way: the scan itself
        got = self.plan()
        self.assertEqual((got["model"], got["dims"]), ("original", [87.4, 67.4, 83.7]))
        self.plan(9.5, 0.5, "urethane_brush")
        back = sv.job_prep("undo")
        self.assertEqual((back["skin"]["thickness_mm"], back["skin"]["dims"][0]), (3.2, 87.4))
        self.assertEqual(sv.job_prep("undo")["skin"]["model"], "finished")
        self.assertEqual(sv.job_prep("redo")["skin"]["thickness_mm"], 3.2)
        # another scan, and back
        self.assertEqual(sv.job_load(self.stl["dome"], "Dome.stl")["skin"]["model"], "finished")
        again = sv.job_load_recent("Bird")
        self.assertEqual((again["skin"]["model"], again["skin"]["thickness_mm"], again["skin"]["clearance_mm"]), ("original", 3.2, 0.5))
        self.assertEqual(sv.job_prep("reset")["skin"]["model"], "original")
        # a resize keeps the skin's thickness
        self.assertEqual(sv.job_prep("scale", 2)["skin"]["dims"], [167.4, 127.4, 163.7])
        # the same file again keeps the choice; another file by that name starts over
        self.assertEqual(sv.job_load(self.stl["step"], "Bird.stl")["skin"]["model"], "original")
        self.assertEqual(sv.job_load(self.stl["dome"], "Bird.stl")["skin"]["model"], "finished")

    def test_the_inside_stays_on_the_original(self):
        sv = self.sv
        a = sv.job_load(self.stl["step"], "In.stl")
        m = sv.job_advise({})
        self.plan(9.5)
        b = sv._scan_info(sv._latex())
        self.assertEqual((a["volume_mm3"], a["dims"]), (b["volume_mm3"], b["dims"]))
        self.assertLess(a["cast"]["cast_mm3"], b["cast"]["cast_mm3"])  # a finished skin's rubber isn't cast, an original is cast whole
        self.assertAlmostEqual(b["cast"]["cast_mm3"], b["volume_mm3"], delta=b["volume_mm3"] * 1e-3)
        look = sv.job_advise(None, True)
        self.assertEqual((look["methods"], look["again"], look["inputs"]["casts"]), ([], True, m["inputs"]["casts"]))  # the mother mold lies on something else now
        with mock.patch.object(sv.measure, "measure", side_effect=AssertionError("measured the original again")):
            k = sv.job_advise({})
        plain = lambda q: {x: v for x, v in q["measures"].items() if x not in ("cast_mm3", "fill_mm3", "mother")}  # noqa: E731
        self.assertEqual(plain(m), plain(k))
        self.assertEqual((m["measures"]["mother"]["on_skin"], k["measures"]["mother"]["on_skin"]), (False, True))
        self.assertEqual(sv.job_advise(None, True)["measures"]["mother"], k["measures"]["mother"])  # and kept
        self.assertTrue(any("skin already on it" in t for t in m["unknown"]))
        self.assertFalse(any("skin already on it" in t for t in k["unknown"]))
        self.assertIn("skin", next(x for x in k["methods"] if x["id"] == "latex")["links"])

    def test_bad_numbers_are_refused(self):
        self.sv.job_load(self.stl["step"], "Bad.stl")
        for t, c in ((0.1, 0.5), (40, 0.5), ("thick", 0.5), (3, -1), (3, 11), (float("nan"), 0)):
            with self.assertRaises(RuntimeError):
                self.plan(t, c)
        self.assertEqual(self.now()["model"], "finished")

    def built(self, name):
        path = os.path.join(self.sv.PREVIEW_DIR, name + ".stl")
        had = set(bpy.data.objects)
        bpy.ops.wm.stl_import(filepath=path)
        return next(o for o in bpy.data.objects if o not in had)

    def test_box_contour_and_slices(self):
        sv = self.sv
        cuts, pcs, frame = specs()
        for style in ("BOX", "CONTOUR"):
            sv.job_load(self.stl["step"], "Build.stl")
            self.plan()
            s = dict(sv.load_settings(), shell_style=style)
            r = sv.job_build(cuts, s, pcs, frame)
            self.assertEqual((r["pieces"], r["open_pieces"]), (2, []))
            self.assertEqual(r["skin"]["thickness_mm"], 3.2)
            orig = tree(sv._latex())
            names = [p["name"] for p in r["previews"]]
            self.assertIn("SHELL_WHOLE_TEST", names)
            for n in names:
                pts, _ = spread(self.built(n))
                got = dist(orig, pts)
                self.assertGreater(got.min(), 3.7 - 0.12, (style, n))
                self.assertLess(got.min(), 3.7 + 0.12, (style, n))
        only = sv.job_build(cuts, s, pcs, frame, slices_only=True)
        self.assertEqual(only["open_pieces"], [])

    def test_insert(self):
        sv = self.sv
        cuts, pcs, frame = specs()
        sv.job_load(self.stl["tub"], "Tub.stl")
        ins = dict(shape="round", w=60, h=60, wall=3, peg_d=10)
        s = dict(sv.load_settings(), split_big_pieces=False)
        a = sv.job_insert_only(ins, cuts, s, frame)["insert"]
        self.plan(9.5, 0.5)
        b = sv.job_insert_only(ins, cuts, s, frame)["insert"]
        self.assertAlmostEqual(a["thinnest_mm"], b["thinnest_mm"], delta=0.2)  # the concrete didn't change
        # the slots moved out with the box, and what the rubber takes is off their plastic
        for x, y in zip(a["lock_room_mm"], b["lock_room_mm"]):
            self.assertGreater(x, 0)
            self.assertGreater(y, x - 0.3)
        self.assertEqual(sv.job_build(cuts, s, pcs, frame, insert=ins)["open_pieces"], [])


class Finished(unittest.TestCase):
    def test_a_finished_skin_is_built_round_the_scan_itself(self):
        self.assertEqual(skin.check(None), {"model": "finished"})
        self.assertEqual(skin.check({"model": "finished", "thickness_mm": 5}), {"model": "finished"})
        self.assertEqual(skin.check({"model": "original", "thickness_mm": 3})["clearance_mm"], skin.CLEARANCE_MM)


if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if a.split(".")[0] in ("Surface", "Gaps", "Engine", "Finished")] or None
    ok = unittest.main(argv=[sys.argv[0]] + (names or []), exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
