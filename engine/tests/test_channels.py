"""Tests for the bungee channels: the wall between them and the cavity along
their whole length, on models that fill their box into the corners, and no
change for models that had room already.

    blender -b --factory-startup --python engine/tests/test_channels.py
or, with the bpy package installed:  python engine/tests/test_channels.py [Corners|Room|Carve|Engine ...]
(the groups don't depend on each other, so they can run side by side)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import math
import os
import sys
import tempfile
import unittest

import bmesh
import numpy as np
from mathutils import Matrix, Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import mold_shell as ms  # noqa: E402
import shapes  # noqa: E402
import skin  # noqa: E402
from test_skin import HALVES, boxes, build, column, solid, spread, specs, tree  # noqa: E402

WALL, EDGE, R = ms.DEFAULTS["wall_mm"], ms.DEFAULTS["hole_edge_mm"], ms.DEFAULTS["hole_d_mm"] / 2
LEAST = ms.CHANNEL_EDGE_MIN_MM


def square(h=120):
    return boxes("square", (-50, -40, 0, 50, 40, h))


def rounded(rad, h=120, w=50, d=40):
    """The same block with its upright corners rounded."""
    bm = bmesh.new()
    pts = [(sx * (w - rad) + rad * math.cos(a), sy * (d - rad) + rad * math.sin(a))
           for k, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1)))
           for a in np.linspace(k * math.pi / 2, (k + 1) * math.pi / 2, 25)]
    lo, hi = [bm.verts.new((*p, 0)) for p in pts], [bm.verts.new((*p, h)) for p in pts]
    bm.faces.new(lo[::-1])
    bm.faces.new(hi)
    for i in range(len(pts)):
        j = (i + 1) % len(pts)
        bm.faces.new((lo[i], lo[j], hi[j], hi[i]))
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    return ms._new_obj("rounded", bm)


def least_plastic(outer, pieces, floor, cuts=HALVES):
    """The thinnest plastic anywhere on the built pieces: from their outside,
    channels included, to the model. Measured on the pieces themselves; only
    the cavity, the open face and the cuts are left out."""
    model, worst = tree(outer), 1e9
    for q in pieces:
        pts, _ = spread(q, 40000)
        pts = pts[pts[:, 2] > floor + 0.05]
        for p, n, _ in cuts:
            pts = pts[np.abs((pts - np.array(p)) @ np.array(n)) > 0.05]
        got = np.array([model.find_nearest(Vector(p))[3] for p in pts])
        worst = min(worst, float(got[got > 0.05].min()))
    return worst


class Corners(unittest.TestCase):
    def check(self, outer, **kw):
        pieces, rep = build(outer, **kw)
        self.assertEqual(len(pieces), 2)
        for q in pieces:
            solid(self, q)
        if kw.get("pour_extend_mm"):  # the cavity goes on down through the collar
            outer = ms.make_pour_extension(outer, kw["pour_extend_mm"], kw["pour_flare_deg"])
        self.assertGreater(least_plastic(outer, pieces, rep["box_frame"][2]), kw.get("wall_mm", WALL) - 0.03)
        self.assertGreater(rep["channel_clearance_mm"], kw.get("wall_mm", WALL) - 0.03)
        return pieces, rep

    def test_square_corner_finished_skin(self):
        shapes.clear()
        o = square()
        _, rep = self.check(o)
        self.assertEqual((rep["channels"], rep["skipped_channels"], rep["moved_channels"]), (16, 0, 16))
        self.assertAlmostEqual(rep["channel_edge_mm"], LEAST, delta=0.15)
        # no bigger than it has to be, and alike on every side
        need = (LEAST + 2 * R + WALL) / math.sqrt(2) - WALL
        self.assertAlmostEqual(rep["box_grown_mm"], need, delta=0.11)
        x0, y0, _, x1, y1, z1 = rep["box_frame"]
        self.assertAlmostEqual(x0 + x1, 0, places=3)
        self.assertAlmostEqual(y0 + y1, 0, places=3)
        self.assertAlmostEqual(z1, 120 + WALL, places=3)  # not taller

    def test_square_corner_original(self):
        shapes.clear()
        o = square()
        outer, _ = skin.make(o, 3.7)
        _, rep = self.check(outer)
        self.assertEqual((rep["channels"], rep["moved_channels"]), (16, 16))

    def test_other_settings(self):
        for kw in (dict(channel_pairs=True), dict(hole_d_mm=10.0), dict(wall_mm=3.0), dict(wall_mm=12.0), dict(hole_edge_mm=1.0),
                   dict(pour_extend_mm=20.0, pour_flare_deg=10.0)):
            shapes.clear()
            with self.subTest(**kw):
                _, rep = self.check(square(), **kw)
                self.assertEqual(rep["channels"], 32 if "channel_pairs" in kw else 16)
                self.assertGreaterEqual(rep.get("channel_edge_mm", 99), min(LEAST, kw.get("hole_edge_mm", 99)) - 0.05)

    def test_a_turned_box(self):
        shapes.clear()
        o = square()
        o.data.transform(Matrix.Rotation(math.radians(30), 4, "Z"))
        n = (-math.sin(math.radians(30)), math.cos(math.radians(30)), 0)
        cuts = [((0, 0, 0), n, [])]
        pieces, rep = ms.build_shell(o, auto_cut=False, test_slices=False, cuts=cuts, units="MM", explode_mm=0)
        self.assertEqual((len(pieces), rep["channels"]), (2, 16))
        self.assertGreater(least_plastic(o, pieces, rep["box_frame"][2], cuts), WALL - 0.03)

    def test_only_moved_out_when_there_is_room(self):
        shapes.clear()
        _, rep = self.check(rounded(18))
        self.assertNotIn("box_grown_mm", rep)
        self.assertEqual(rep["moved_channels"], 16)
        self.assertGreater(rep["channel_edge_mm"], LEAST)

    def test_only_the_channels_that_need_it(self):
        """A square foot under a round column."""
        shapes.clear()
        o = column(40)
        foot = boxes("foot", (-40, -40, 0, 40, 40, 20))
        ms._apply_booleans(o, [foot], "UNION")
        ms._remove(foot)
        _, rep = self.check(o)
        self.assertEqual((rep["channels"], rep["moved_channels"]), (16, 4))


class Room(unittest.TestCase):
    """Models that had room build as they did before 0.20.1: volume, surface area and size from 0.20.0."""

    def test_unchanged(self):
        for name, make, kw in FINE:
            shapes.clear()
            with self.subTest(name):
                pieces, rep = build(make(), **kw)
                self.assertNotIn("box_grown_mm", rep)
                self.assertNotIn("moved_channels", rep)
                for got, old in zip(measures(pieces), GOLDEN[name], strict=True):
                    for a, b in zip(got, old, strict=True):
                        self.assertAlmostEqual(a / b, 1, delta=2e-5)

    def test_a_channel_a_cut_runs_through_moves_nothing(self):
        shapes.clear()
        z = 1 + (120 + WALL - 1) / 2  # one channel at each corner, at half height
        p, n = (0, 0, z), (0, 0, 1)
        _, rep = ms.build_shell(square(), auto_cut=False, test_slices=False, cuts=[(p, n, [])], frame=((1, 0, 0), (0, 1, 0)), units="MM",
                                explode_mm=0, holes_per_corner=1, pieces=[{"id": "a", "hs": [(p, n)]}, {"id": "b", "hs": [(p, (0, 0, -1))]}])
        self.assertEqual((rep["channels"], rep["skipped_channels"]), (0, 4))
        self.assertNotIn("box_grown_mm", rep)
        self.assertEqual(rep["box_mm"][0], round(100 + 2 * WALL, 1))

    def test_no_channels_no_bigger_box(self):
        shapes.clear()
        for kw in (dict(holes_per_corner=0), dict(shell_style="CONTOUR")):
            _, rep = build(square(), **kw)
            self.assertNotIn("box_grown_mm", rep)


class Carve(unittest.TestCase):
    """The latex is cut out of the shell by the quick solver, and by the Exact one where that leaves something inside."""

    def carved(self, latex, how):
        bpy.ops.mesh.primitive_cube_add(size=100)
        shell = bpy.context.object
        how(shell, latex)
        self.assertEqual(ms._open_edges(shell.data), 0)
        return ms._volume(shell), len(set(ms._bodies(*ms._world_tris(shell)).tolist()))

    def both(self, latex):
        exact, asked = ms._apply_booleans, []
        want = self.carved(latex, lambda s, x: exact(s, [x]))
        ms._apply_booleans = lambda *a: asked.append(1) or exact(*a)
        try:
            got = self.carved(latex, ms._cut_latex)
        finally:
            ms._apply_booleans = exact
        self.assertAlmostEqual(got[0] / want[0], 1, delta=1e-4)
        self.assertEqual(got[1], want[1])
        return len(asked)

    def test_a_clean_scan_needs_no_exact_solver(self):
        shapes.clear()
        bpy.ops.mesh.primitive_uv_sphere_add(radius=30, location=(0, 0, -40))  # out through the base
        self.assertEqual(self.both(bpy.context.object), 0)
        bpy.ops.mesh.primitive_uv_sphere_add(radius=30)  # the shell goes all round it
        self.assertEqual(self.both(bpy.context.object), 0)

    def test_bodies_in_one_another_leave_no_lump(self):
        shapes.clear()
        balls = []
        for x in (-10, 10):
            bpy.ops.mesh.primitive_uv_sphere_add(radius=20, location=(x, x / 9, x / 7))
            balls.append(bpy.context.object)
        with bpy.context.temp_override(active_object=balls[0], selected_editable_objects=balls):
            bpy.ops.object.join()
        self.assertEqual(self.both(balls[0]), 0)
        joined, ms.solid_copy = ms.solid_copy, lambda o, name: ms._new_obj(name, o.data.copy(), matrix=o.matrix_world)
        try:  # where they can't be joined
            self.assertEqual(self.both(balls[0]), 1)
        finally:
            ms.solid_copy = joined


FINE = (("column", lambda: column(45), {}), ("column in pairs", lambda: column(45), {"channel_pairs": True}),
        ("dome", shapes.dome, {}), ("rounded", lambda: rounded(26), {}))
GOLDEN = {
    "column": [[214407.435, 46276.284, 102.7, 50.65, 95.35], [216904.987, 47080.096, 102.7, 52.05, 95.35]],
    "column in pairs": [[210204.724, 48455.977, 102.7, 50.65, 95.35], [212702.276, 49259.788, 102.7, 52.05, 95.35]],
    "dome": [[1100461.934, 99372.058, 192.579, 95.593, 104.301], [1109270.426, 100364.273, 192.579, 96.993, 104.301]],
    "rounded": [[207639.365, 58863.305, 112.7, 45.65, 125.35], [210757.047, 59863.031, 112.7, 47.05, 125.35]],
}


def measures(pieces):
    """Volume, surface area and size of each piece."""
    out = []
    for q in pieces:
        co, _ = ms._world_tris(q)
        out.append((abs(ms._volume(q)), sum(p.area for p in q.data.polygons), *map(float, np.ptp(co, axis=0))))
    return out


class Engine(unittest.TestCase):
    """The engine itself, with its own Documents folder: the box the screen
    shows, the box that is built and the holder made on its own agree."""

    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.home, "Documents"))
        os.environ["HOME"] = os.environ["USERPROFILE"] = cls.home
        import server
        cls.sv = server

    def load(self, o, name):
        path = os.path.join(self.home, name + ".stl")
        ms._write_stl(path, *ms._world_tris(o))
        with open(path, "rb") as f:
            data = f.read()
        shapes.clear()
        self.sv.job_load(data, name + ".stl")

    def test_square_with_an_insert(self):
        sv = self.sv
        cuts, pcs, frame = specs()
        shapes.clear()
        self.load(boxes("tub", (-70, -70, 0, 70, 70, 110)), "Tub")
        s = dict(sv.load_settings(), split_big_pieces=False)
        ins = dict(shape="round", w=60, h=60, wall=3, peg_d=10)
        room = sv.job_box(cuts, s, frame)
        self.assertTrue(room["tight"])
        alone = sv.job_insert_only(ins, cuts, s, frame)["insert"]
        r = sv.job_build(cuts, s, pcs, frame, insert=ins)
        self.assertEqual(r["open_pieces"], [])
        self.assertEqual(r["box_grown_mm"], room["grown_mm"])
        self.assertAlmostEqual(r["box_mm"][0], 140 + 2 * (WALL + room["grown_mm"]), delta=0.11)
        self.assertEqual((r["channels"], r["moved_channels"]), (16, 16))
        for k in ("holder_mm", "lock_room_mm", "thinnest_mm", "lock_channel_gap_mm"):
            self.assertEqual(alone[k], r["insert"][k], k)
        self.assertGreater(r["insert"]["lock_channel_gap_mm"], 0)  # the slots end below the lowest channel

    def test_round_needs_nothing(self):
        cuts, _, frame = specs()
        shapes.clear()
        self.load(column(45), "Round")
        self.assertEqual(self.sv.job_box(cuts, self.sv.load_settings(), frame), {"grown_mm": 0, "tight": False})


if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if a.split(".")[0] in ("Corners", "Room", "Carve", "Engine")] or None
    ok = unittest.main(argv=[sys.argv[0]] + (names or []), exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
