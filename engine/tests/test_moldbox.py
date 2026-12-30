"""Tests for the mold boxes, on made-up originals: the real rubber thickness,
the amount to pour, joints with room in them, and parts that pull straight off.

    blender -b --factory-startup --python engine/tests/test_moldbox.py
or, with the bpy package installed:
    python engine/tests/test_moldbox.py [Face|Block|Halves|Overhangs|Hand|Limbs|Printer|Choices|Engine ...]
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
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import mold_shell as ms  # noqa: E402
import moldbox as mb  # noqa: E402
import shapes  # noqa: E402

DATA = advisor.load_data()
L = mb.limits(DATA)
T = 12.7
SET = {"pour_d_mm": 20, "vent_d_mm": 6, "vent_min_mm3": 100, "peg_d_mm": 8, "peg_len_mm": 10, "peg_clear_mm": 0.2}


# ------------------------------------------------------------ made-up originals

def solid_of(name, *parts, voxel=0):
    """Blocks ("b", x0, y0, z0, x1, y1, z1), balls ("o", x, y, z, r) and round
    bars ("c", x, y, z0, z1, r0, r1) joined into one closed solid."""
    out = None
    for p in parts:
        bm = bmesh.new()
        if p[0] == "b":
            bmesh.ops.create_cube(bm, size=1.0)
            for v in bm.verts:
                v.co = Vector([p[1 + i] if v.co[i] < 0 else p[4 + i] for i in range(3)])
        elif p[0] == "o":
            shapes.ball(bm, p[1:4], p[4], sub=5)
        else:
            shapes.rod(bm, (p[1], p[2], p[3]), (p[1], p[2], p[4]), p[5], p[6], 96)
        o = ms._new_obj(name, bm)
        if out is None:
            out = o
        else:
            ms._fast_union(out, o)
            ms._remove(o)
    ms.mend_closed(out)
    return out


def plaque():      # 80 x 60, 12 thick, with a 30 x 20 step 8 higher on it
    return solid_of("plaque", ("b", -40, -30, 0, 40, 30, 12), ("b", -15, -10, 11, 15, 10, 20))


def peg():         # a straight round post
    return solid_of("peg", ("c", 0, 0, 0, 70, 20, 20))


def vase():        # a foot, a narrow neck and a wider top: catches a little
    return solid_of("vase", ("c", 0, 0, 0, 30, 25, 20), ("c", 0, 0, 29, 60, 20, 27), ("c", 0, 0, 59, 70, 27, 27))


def egg():         # touches the bench at a point: no way in through its base
    return solid_of("egg", ("o", 0, 0, 30, 30))


def egg_z(at):
    return 30 - math.sqrt(900 - at[0] ** 2 - at[1] ** 2)


def lamp(up=22):   # a post with a wide plate and a block hanging from it: air stays in the block
    return solid_of("lamp", ("c", 0, 0, 0, up + 20, 14, 14), ("c", 0, 0, up + 18, up + 30, 40, 40), ("b", 22, -6, up, 34, 6, up + 25))


def ledges():      # a post with a ledge out over the parting plane on one side and one under it on the other
    return solid_of("ledges", ("b", -20, -15, 0, 20, 15, 70), ("b", 19, 5, 20, 45, 13, 55), ("b", -45, -13, 20, -19, -5, 55))


def roof(shut=False):  # a wide plate over the first side, on a post: the bed has to stand up under it. shut: with a foot below that the plate hangs over
    more = [("b", -45, -12, 0, 45, -4, 70)] if shut else []
    return solid_of("roof", ("b", -15, -15, 0, 15, 30, 70), ("b", -45, 20, 0, 45, 30, 70), *more)


def twist():       # round parts out over the parting plane on one side and under it on the other
    return solid_of("twist", ("c", 0, 0, 0, 90, 20, 20), ("o", 22, 10, 60, 10), ("o", 37, 15, 58, 12), ("o", -22, -10, 45, 10), ("o", -37, -15, 43, 13))


def hook(shut):    # air stays in the end of the hook over the first side; the way to it runs under a rail, all along (shut) or part of it
    return solid_of("hook", ("b", -20, -15, 0, 20, 15, 70), ("b", 19, 5, 40, 45, 16, 55), ("b", 34, 5, 12, 44, 13, 50), ("b", 19, 14, 0, 45, 17, 12.5 if shut else 5),
                    ("b", -55, -13, 20, -19, -5, 65))


def legs(wide=0):  # two feet: a way in through one leaves the other's air behind
    return solid_of("legs", ("b", -40 - wide, -15, 50, 40 + wide, 15, 90), ("b", -40 - wide, -15, 0, -14 - wide, 15, 51), ("b", 14 + wide, -15, 0, 40 + wide, 15, 51))


def tee(foot=False):  # a post with an arm out each way, and a foot under one of them
    more = [("b", 14, -15, 0, 50, 15, 8)] if foot else []
    return solid_of("tee", ("b", -15, -15, 0, 15, 15, 60), ("b", -50, -15, 40, 50, 15, 60), *more)


# ------------------------------------------------------------ measuring

def tree(o):
    co, t = ms._world_tris(o)
    return BVHTree.FromPolygons(co.tolist(), t.tolist())


def spread(o, n=4000):
    co, t = ms._world_tris(o)
    a, b, c = co[t[:, 0]], co[t[:, 1]], co[t[:, 2]]
    cr = np.cross(b - a, c - a)
    ar = np.linalg.norm(cr, axis=1)
    rng = np.random.default_rng(1)
    k = rng.choice(len(t), n, p=ar / ar.sum())
    r1, r2 = np.sqrt(rng.random(n)), rng.random(n)
    return a[k] * (1 - r1)[:, None] + b[k] * (r1 * (1 - r2))[:, None] + c[k] * (r1 * r2)[:, None], cr[k] / ar[k][:, None]


def dist(tr, pts):
    return np.array([tr.find_nearest(Vector(p))[3] for p in pts])


def shared(a, b, move=(0, 0, 0)):
    """How much of b is inside a moved by `move`, mm³."""
    co, _ = ms._world_tris(a)
    bo, _ = ms._world_tris(b)
    lo, hi = co.min(0) + move, co.max(0) + move
    if (lo >= bo.max(0) - 1e-3).any() or (hi <= bo.min(0) + 1e-3).any():
        return 0.0
    c = mb._copy(a, "t_moved", Matrix.Translation(Vector(move)) @ a.matrix_world)
    m = c.modifiers.new("x", "BOOLEAN")
    m.operation, m.solver, m.object = "INTERSECT", "MANIFOLD", b
    bpy.context.view_layer.update()
    me = bpy.data.meshes.new_from_object(c.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    bm = bmesh.new()
    bm.from_mesh(me)
    v = abs(bm.calc_volume()) if len(bm.faces) else 0.0
    bm.free()
    bpy.data.meshes.remove(me)
    ms._remove(c)
    return v


class Box(unittest.TestCase):
    def make(self, make, kind="auto", settings=SET, **spec):
        shapes.clear()
        o = make()
        P = mb.plan(o, dict({"kind": kind}, **spec), DATA, settings)
        parts, looks, rep = mb.build(o, P)
        self.o, self.P, self.rep = o, P, rep
        self.parts = {q["name"]: q for q in parts}
        self.looks = {q["name"]: q for q in looks}
        for q in parts + looks:
            self.assertTrue(len(q["obj"].data.polygons), q["name"])
            self.assertEqual(ms._welded_open_edges(q["obj"].data), 0, q["name"])
            if q["name"] != "ORIGINAL":
                self.assertEqual(len(ms._pieces_by_area(self.bm(q["obj"]))), 1, (q["name"], "is in bits"))
        return P

    def bm(self, o):
        bm = bmesh.new()
        bm.from_mesh(o.data)
        self.addCleanup(bm.free)
        return bm

    def obj(self, n):
        return (self.parts.get(n) or self.looks.get(n))["obj"]

    def apart(self, a, b, move=(0, 0, 0), most=1.0):
        v = shared(self.obj(a), self.obj(b), move)
        self.assertLess(v, most, f"{a} runs into {b} by {v:.1f} mm³, moved {move}")

    def pulls_off(self, name, others, far=None):
        """Straight off, a little at a time, clear of everything still there."""
        q = self.parts.get(name) or self.looks[name]
        d = np.array(q["pull"])
        for s in (0.0, 0.3, 1.0, 2.5, 6.0, 15.0, 40.0) + ((far,) if far else ()):
            for n in others:
                self.apart(name, n, tuple(d * s))

    def rubber(self, name="RUBBER_1"):
        return self.obj(name)

    def walls(self):
        return [n for n in self.parts if n.startswith(("BOX_END", "BOX_SIDE"))]

    def check_wall(self, t=T, depth=T):
        """From the original to the plastic round it, measured on the parts."""
        orig = tree(self.obj("ORIGINAL"))
        lows = []
        for n in self.walls():
            q = self.parts[n]
            if q["label"] == "Pour end":
                continue  # the original stands on this one
            pts, nrm = spread(q["obj"])
            inward = nrm @ np.array(q["pull"]) < -0.99
            lows.append(dist(orig, pts[inward]).min())
        self.assertGreater(min(lows), t - 0.05)
        self.assertLess(min(lows), t + 0.4)
        return lows


class Face(Box):
    def test_thickness_and_amount(self):
        for t, d in ((T, T), (9.0, 15.0)):
            self.make(plaque, "face", wall_mm=t, depth_mm=d)
            self.check_wall(t)
            co, _ = ms._world_tris(self.rubber())
            self.assertAlmostEqual(float(co[:, 2].max()), 20 + d, places=2)  # over the highest point
            s = L["box_seat_mm"]
            want = (80 + 2 * t) * (60 + 2 * t) * (20 + d - s) - 80 * 60 * (12 - s) - 30 * 20 * 8
            self.assertAlmostEqual(self.rep["pours_mm3"][0] / want, 1, delta=0.001)

    def test_bodies_in_one_another_are_poured_round_as_one(self):
        def loose():  # the same plaque, its step a body of its own that goes 6 mm down into it
            a, b = solid_of("plaque", ("b", -40, -30, 0, 40, 30, 12)), solid_of("step", ("b", -15, -10, 6, 15, 10, 20))
            with bpy.context.temp_override(active_object=a, selected_editable_objects=[a, b]):
                bpy.ops.object.join()
            return a
        self.make(plaque, "face")
        one, own = self.rep["pours_mm3"][0], self.rep["lift_mm3"]
        self.make(loose, "face")
        self.assertAlmostEqual(self.rep["pours_mm3"][0] / one, 1, delta=1e-4)
        self.assertAlmostEqual(self.rep["lift_mm3"] / own, 1, delta=1e-4)

    def test_the_fill_line_is_where_the_rubber_ends(self):
        self.make(plaque, "face")
        top = float(ms._world_tris(self.rubber())[0][:, 2].max())
        for n in self.walls():
            co, _ = ms._world_tris(self.obj(n))
            self.assertTrue((np.abs(co[:, 2] - top) < 1e-3).any(), n)  # the line's lower edge
            self.assertAlmostEqual(float(co[:, 2].max()) - top, L["box_rim_mm"], places=3)

    def test_the_original_sits_in_the_base(self):
        self.make(plaque, "face")
        base, orig = self.obj("BOX_BASE"), self.obj("ORIGINAL")
        self.apart("ORIGINAL", "BOX_BASE")
        up = tree(base).ray_cast(Vector((0, 25, 30)), Vector((0, 0, -1)))[0].z
        self.assertAlmostEqual(up, 0.0, delta=0.02)  # it rests on the pocket's floor
        top = tree(base).ray_cast(Vector((0, 38, 30)), Vector((0, 0, -1)))[0].z
        self.assertAlmostEqual(top, L["box_seat_mm"], delta=0.02)
        # shifted sideways more than the room in the pocket, it hits
        self.assertGreater(shared(orig, base, (1.0, 0, 0)), 20)
        self.assertEqual(shared(orig, base, (0.1, 0, 0)), 0)

    def test_screws_go_through_into_the_original(self):
        P = self.make(plaque, "face")
        self.assertGreaterEqual(len(P["screws"]), 2)
        for s in P["screws"]:
            self.assertIsNone(tree(self.obj("BOX_BASE")).ray_cast(Vector((s[0], s[1], 60)), Vector((0, 0, -1)))[0])
            self.assertIsNotNone(tree(self.obj("ORIGINAL")).ray_cast(Vector((s[0], s[1], -60)), Vector((0, 0, 1)))[0])
        self.assertEqual(self.make(plaque, "face", hold="glue")["screws"], [])

    def test_joints_have_room_and_come_apart(self):
        self.make(plaque, "face")
        g = L["box_gap_mm"]
        for a in self.parts:
            for b in self.parts:
                if a < b:
                    self.apart(a, b)
        # the tongue against its groove, and the sides against the base
        for side in ("BOX_SIDE_1", "BOX_SIDE_2"):
            q = self.parts[side]
            pts, nrm = spread(q["obj"], 20000)
            along = np.abs(nrm @ np.cross(q["pull"], (0, 0, 1)))
            flank = (along > 0.5) & (along < 0.9)
            self.assertGreater(flank.sum(), 50)
            near = np.min([dist(tree(self.obj(e)), pts[flank]) for e in ("BOX_END_1", "BOX_END_2")], axis=0)
            self.assertGreater(np.median(near), 0.6 * g)
            self.assertLess(np.median(near), 1.5 * g)
            pts, nrm = spread(self.obj("BOX_BASE"), 8000)
            facing = (nrm @ np.array(q["pull"]) > 0.99) & (pts[:, 2] > L["box_seat_mm"] - L["box_rim_mm"])  # not the plate's own edge
            self.assertAlmostEqual(float(dist(tree(q["obj"]), pts[facing]).min()), g, delta=0.02)
        # and the order: the ends, the sides, then the base
        self.pulls_off("BOX_END_1", ["BOX_END_2", "BOX_SIDE_1", "BOX_SIDE_2", "BOX_BASE", "RUBBER_1"])
        self.pulls_off("BOX_END_2", ["BOX_SIDE_1", "BOX_SIDE_2", "BOX_BASE", "RUBBER_1"])
        self.pulls_off("BOX_SIDE_1", ["BOX_SIDE_2", "BOX_BASE", "RUBBER_1"])
        self.pulls_off("BOX_SIDE_2", ["BOX_BASE", "RUBBER_1"])
        self.pulls_off("BOX_BASE", ["RUBBER_1", "ORIGINAL"])
        self.pulls_off("RUBBER_1", ["ORIGINAL"])
        # clamped by the ends alone, a side can't slip out, and the walls can't lift
        self.assertGreater(shared(self.obj("BOX_SIDE_1"), self.obj("BOX_END_1"), tuple(np.array(self.parts["BOX_SIDE_1"]["pull"]) * 1.0)), 1)
        self.assertGreater(shared(self.obj("BOX_SIDE_1"), self.obj("BOX_BASE"), (0, 0, 1.0)), 1)

    def test_a_curved_relief(self):
        self.make(shapes.relief, "auto")
        self.assertEqual(self.P["kind"], "face")
        self.check_wall()


class Block(Box):
    def test_rubber_all_round_and_open_at_the_base(self):
        P = self.make(peg, "block")
        self.assertIsNone(P["guide"])
        self.check_wall()
        t, s = T, L["box_seat_mm"]
        want = (40 + 2 * t) ** 2 * (70 + t - s) - math.pi * 400 * (70 - s)
        self.assertAlmostEqual(self.rep["pours_mm3"][0] / want, 1, delta=0.002)
        r = tree(self.rubber())
        self.assertIsNotNone(r.ray_cast(Vector((0, 0, -5)), Vector((0, 0, 1)))[0])
        self.assertAlmostEqual(r.ray_cast(Vector((0, 0, -5)), Vector((0, 0, 1)))[0].z, 70, delta=0.01)  # in through the base, up to the top
        self.pulls_off("BOX_BASE", ["RUBBER_1", "ORIGINAL"])

    def test_the_cut_line(self):
        P = self.make(vase, "block")
        self.assertGreater(P["stretch"], L["block_whole"])
        self.assertLess(P["stretch"], L["block_slit"])
        self.assertIsNotNone(P["guide"])
        on = [n for n in self.walls() if self.parts[n]["obj"].data.polygons and
              any(abs(v.co.z - P["guide"]["top"]) < 1e-3 for v in self.obj(n).data.vertices)]
        self.assertEqual(len(on), 1)
        self.assertGreater(P["guide"]["top"], 59)   # past the widest part
        self.assertLess(P["guide"]["top"], 70 + T)  # and the block stays in one piece
        self.pulls_off(on[0], [n for n in self.parts if n != on[0] and (on[0].startswith("BOX_END") or not n.startswith("BOX_END"))])
        self.assertTrue(any("raised line" in t for t in mb.steps(P, self.rep)))
        self.assertIsNone(self.make(vase, "block", cut="none")["guide"])

    def test_a_pour_plug_when_the_base_is_too_small(self):
        P = self.make(egg, "block")
        self.assertEqual([r["kind"] for r in P["rods"]], ["pour"])
        self.check_wall()
        pts, nrm = spread(self.obj("BOX_BASE"), 20000)
        floor = (nrm[:, 2] > 0.99) & (np.hypot(pts[:, 0], pts[:, 1]) > 20) & (pts[:, 2] > -T - 1)
        self.assertGreater(floor.sum(), 100)
        self.assertGreater(dist(tree(self.obj("ORIGINAL")), pts[floor]).min(), T - 0.05)  # rubber under it too
        self.apart("ORIGINAL", "BOX_BASE")
        self.pulls_off("BOX_BASE", ["RUBBER_1", "ORIGINAL"])
        # the way in: wide enough at the original, wider outside
        r, z = tree(self.rubber()), -T + 0.5
        across = lambda z: sum(r.ray_cast(Vector((0, 0, z)), Vector((s, 0, 0)))[3] for s in (1, -1))  # noqa: E731
        self.assertGreater(across(-0.5), 20)
        self.assertGreater(across(z), across(-0.5) + 2)

    def test_vents_reach_the_trapped_air(self):
        P = self.make(lamp, "block")
        vents = [r for r in P["rods"] if r["kind"] == "vent"]
        self.assertGreaterEqual(len(vents), 1)
        for r in vents:
            up = tree(self.rubber()).ray_cast(Vector((*r["at"], -5)), Vector((0, 0, 1)))[0]
            self.assertGreater(up.z, 51.9)  # clear through the rubber and the model's own space to the top
        self.pulls_off("BOX_BASE", ["RUBBER_1", "ORIGINAL"])
        self.assertEqual([r for r in self.make(lamp, "block", vents=False)["rods"]], [])

    def test_long_vents_are_loose_rods(self):
        P = self.make(lambda: lamp(60), "block")
        rods = [n for n in self.parts if n.startswith("BOX_VENT")]
        self.assertEqual(len(rods), sum(r["kind"] == "vent" for r in P["rods"]))
        self.assertGreaterEqual(len(rods), 1)
        for n in rods:
            self.apart(n, "BOX_BASE")
            self.pulls_off(n, ["BOX_BASE", "RUBBER_1", "ORIGINAL"], far=80)
        lo = min(float(ms._world_tris(self.obj(n))[0][:, 2].min()) for n in rods)
        self.assertGreater(lo, float(ms._world_tris(self.obj("BOX_BASE"))[0][:, 2].min()))  # the base still stands flat


class Halves(Box):
    make_ = staticmethod(vase)

    def halves(self, make, **spec):
        P = self.make(make, "halves", **spec)
        self.n = np.array(self.parts["BOX_BASE_1"]["pull"])
        self.all_walls = self.walls()
        return P

    def check(self):
        # pour 1: the bed, the walls, the original and the rubber share the box without touching
        for a, b in (("BOX_BED", "ORIGINAL"), ("BOX_BED", "RUBBER_1"), ("RUBBER_1", "ORIGINAL"), ("RUBBER_2", "ORIGINAL"), ("RUBBER_1", "RUBBER_2"),
                     ("BOX_BASE_1", "RUBBER_1"), ("BOX_BASE_2", "RUBBER_2")):
            self.apart(a, b, most=30.0)
        for w in self.all_walls:
            for b in ("BOX_BED", "BOX_BASE_1", "BOX_BASE_2", "RUBBER_1", "RUBBER_2", "ORIGINAL"):
                self.apart(w, b)
        # the bed lifts off with the walls still on, and leaves the original where it is
        q = self.parts["BOX_BED"]
        for s in (0.5, 2.0, 8.0, 30.0, 80.0):
            for b in ["ORIGINAL"] + self.all_walls:
                self.apart("BOX_BED", b, tuple(np.array(q["pull"]) * s), most=3.0)
            self.apart("BOX_BED", "RUBBER_1", tuple(np.array(q["pull"]) * s), most=60.0)
        # then the walls, the ends first
        left = ["BOX_END_1", "BOX_END_2", "BOX_SIDE_1", "BOX_SIDE_2"]
        while left:
            w = left.pop(0)
            self.pulls_off(w, left + ["BOX_BASE_1", "BOX_BASE_2", "RUBBER_1", "RUBBER_2"])

    def test_two_pours_fill_the_box(self):
        self.halves(vase)
        self.check_wall()
        x0, y0, z0, x1, y1, z1 = self.P["cav"]
        inside = ms._volume(self.obj("ORIGINAL")) - math.pi * 25 ** 2 * L["box_seat_mm"]
        want = (x1 - x0) * (y1 - y0) * (z1 - z0) - inside
        self.assertAlmostEqual(sum(self.rep["pours_mm3"]) / want, 1, delta=0.003)
        self.assertAlmostEqual(self.rep["pours_mm3"][0] / self.rep["pours_mm3"][1], 1, delta=0.02)

    def test_it_all_comes_apart(self):
        self.halves(vase)
        self.assertEqual(self.P["overhang_pct"], 0)
        self.check()
        for r in ("RUBBER_1", "RUBBER_2"):
            self.pulls_off(r, ["ORIGINAL"])
        self.pulls_off("RUBBER_1", ["RUBBER_2"])

    def test_keys(self):
        P = self.halves(vase)
        self.assertGreaterEqual(self.rep["keys"], 3)
        F = P["frame"]
        for x, y in P["keys"]["at"]:
            for z, bed in ((0.8 * P["keys"]["r"] - 0.3, True), (0.8 * P["keys"]["r"] + 0.3, False)):
                at = F @ Vector((x, y, 60))
                h = tree(self.obj("BOX_BED")).ray_cast(at, -Vector(self.n))[0]
                self.assertAlmostEqual((h - F @ Vector((x, y, 0))).dot(Vector(self.n)), 0.8 * P["keys"]["r"], delta=0.02)
                # the bed's key, and later the second half's, sits in the same dent in the first half
                up = F @ Vector((x, y, z))
                into = tree(self.rubber("RUBBER_1")).find_nearest(F @ Vector((x, y, 0.0)))[3]
                self.assertGreater(into, 0.5 * P["keys"]["r"])
                key = tree(self.rubber("RUBBER_2")).ray_cast(at, -Vector(self.n))[0]
                self.assertAlmostEqual((key - F @ Vector((x, y, 0))).dot(Vector(self.n)), 0.8 * P["keys"]["r"], delta=0.02)
                self.assertIsNotNone(up)
            # rubber left round it: to the original and to the outside
            r = P["keys"]["r"]
            edge = min(x - P["cav"][0], P["cav"][3] - x, y - P["cav"][1], P["cav"][4] - y)
            self.assertGreater(edge - r, mb.KEY_ROOM - 1.0)
            self.assertGreater(tree(self.obj("ORIGINAL")).find_nearest(F @ Vector((x, y, 0)))[3] - r, mb.KEY_ROOM - 1.0)
        # pushed sideways, the halves lock
        side = np.cross(self.n, (0, 0, 1))
        self.assertGreater(shared(self.rubber("RUBBER_2"), self.rubber("RUBBER_1"), tuple(side * 1.0)), 5)

    def test_bed_clearance(self):
        self.halves(vase)
        pts, nrm = spread(self.obj("ORIGINAL"), 8000)
        s = (pts - np.array(self.P["frame"].translation)) @ self.n
        low = (s < -2) & (pts[:, 2] > 3) & (nrm @ self.n < -0.2)
        d = dist(tree(self.obj("BOX_BED")), pts[low])
        self.assertGreater(d.min(), 0.15)
        self.assertLess(np.median(d), 0.9)

    def test_a_pour_plug_on_the_parting_line(self):
        self.halves(egg)
        r = self.P["rods"][0]
        self.assertAlmostEqual(float((np.array([*r["at"], 0]) - np.array(self.P["frame"].translation)) @ self.n), 0, delta=0.05)
        self.assertTrue(any("End 2" == q["label"] for q in self.parts.values()))
        self.pulls_off("BOX_END_1", ["RUBBER_1", "RUBBER_2", "ORIGINAL", "BOX_SIDE_1", "BOX_SIDE_2"])
        for k in ("RUBBER_1", "RUBBER_2"):
            self.pulls_off(k, ["ORIGINAL"])


class Overhangs(Halves):
    """Parts that hang over the parting plane: the bed fills in under them."""

    test_two_pours_fill_the_box = test_it_all_comes_apart = test_keys = test_bed_clearance = test_a_pour_plug_on_the_parting_line = None
    CUT = {"parting": {"point": [0, 0, 30], "normal": [0, 1, 0]}}

    def full(self, P):
        """Both pours and the original fill the box, with nothing twice and nothing left out."""
        c = P["cav"]
        inside = ms._volume(self.obj("ORIGINAL"))
        got = sum(self.rep["pours_mm3"]) + inside
        self.assertAlmostEqual(got / ((c[3] - c[0]) * (c[4] - c[1]) * (c[5] - c[2])), 1, delta=0.004)

    def under(self, most):
        """The bed reaches the underside that hangs over it: how far short it stays, measured straight down from there."""
        F = self.P["frame"]
        co, t = ms._world_tris(self.obj("ORIGINAL"))
        cen, nrm, _ = ms._tri_data(co, t)
        pts, nr = spread(self.obj("ORIGINAL"), 6000)
        z = (pts - np.array(F.translation)) @ self.n
        orig, bed = tree(self.obj("ORIGINAL")), tree(self.obj("BOX_BED"))
        d = -Vector(self.n)
        look = [Vector(p) for p, q, h in zip(pts, nr, z) if q @ self.n < -0.9 and h > 2 and orig.ray_cast(Vector(p) + d * 0.05, d)[0] is None]
        self.assertGreater(len(look), 100)
        gaps = np.array([bed.ray_cast(p + d * 0.01, d)[3] for p in look])
        self.assertGreater(gaps.min(), 0.2)  # it never touches
        self.assertGreater(np.mean(gaps < most), 0.85)  # all but the very edge

    def test_the_bed_fills_in_and_lifts_off(self):
        for make in (ledges, roof):
            P = self.halves(make, **self.CUT)
            self.assertEqual(P["overhang_pct"], 0)
            self.check()
            self.full(P)
            for r in ("RUBBER_1", "RUBBER_2"):  # nothing under a ledge but a lip narrower than half a millimeter along its edge: the ledge itself is 910 mm²
                self.apart(r, "ORIGINAL", tuple(np.array(self.looks[r]["pull"]) * 1.0), most=45.0)
            self.pulls_off("RUBBER_1", ["RUBBER_2"])
        P = self.halves(ledges, **self.CUT)
        self.under(1.6)
        self.assertGreater(self.rep["filled_cm2"], 5)

    def test_round_parts(self):
        P = self.halves(twist, **self.CUT)
        self.assertGreater(P["catch_pct"], 3)
        self.assertLess(P["overhang_pct"], 0.5)
        self.check()
        self.full(P)
        self.assertGreater(self.rep["filled_cm2"], 3)
        for r in ("RUBBER_1", "RUBBER_2"):
            self.apart(r, "ORIGINAL", tuple(np.array(self.looks[r]["pull"]) * 3.0), most=60.0)

    def test_nothing_is_filled_that_could_not_come_out(self):
        P = self.halves(lambda: roof(True), **self.CUT)
        self.check()
        self.assertGreater(P["overhang_pct"], 5)  # the plate over the foot still catches, and the screen says so
        self.assertTrue(any("still catches" in t for t in self.rep["notes"]))

    def test_a_vent_rod_under_an_overhang(self):
        for shut in (False, True):
            P = self.halves(lambda: hook(shut), **self.CUT)
            rods = [r for r in P["rods"] if r["kind"] == "vent"]
            self.assertEqual([r["late"] for r in rods], [shut])  # all of it where the bed stands: it goes in for the second pour
            self.check()
            self.full(P)
            if not shut:
                self.apart("BOX_VENT_1", "BOX_BED")
            self.pulls_off("BOX_VENT_1", ["ORIGINAL", "BOX_END_1", "RUBBER_1", "RUBBER_2"], far=100)


class Hand(Box):
    """The pour opening placed by hand."""

    ACROSS = {"parting": {"point": [0, 0, 0], "normal": [0, 1, 0]}}

    def sprue(self):
        """The plug alone: what of the part it is printed on stands in the rubber's room."""
        c, host = self.P["cav"], self.obj("BOX_END_1" if self.P["kind"] == "halves" else "BOX_BASE")
        room = mb._cube([c[0] + 0.01, c[1] + 1, c[2] + 1], [c[3], c[4] - 1, c[5]])
        if self.P["kind"] == "block":
            room.data.transform(Matrix.Translation((0, 0, 0.01)))
        room.data.transform(self.P["frame"])
        ms._fast_bool(room, host, "INTERSECT")
        return room

    def no(self, make, at, words, **spec):
        shapes.clear()
        with self.assertRaises(mb.Unsuited) as e:
            mb.plan(make(), dict({"kind": "halves", "pour_at": at}, **spec), DATA, SET)
        self.assertIn(words, str(e.exception))
        self.assertTrue(e.exception.plan["pour"]["bad"])

    def test_it_goes_where_it_was_put(self):
        for make, kind, at in ((egg, "block", [8, -4, 2.0]), (tee, "halves", [33, 6, 40])):
            z = egg_z(at) if make is egg else at[2]
            P = self.make(make, kind, pour_at=[at[0], at[1], z], **(self.ACROSS if kind == "halves" else {}))
            self.assertEqual([[round(v, 2) for v in r["at"]] for r in P["rods"] if r["kind"] == "pour"], [at[:2]])
            self.assertEqual(P["pour"]["by"], "hand")
            up = np.array([0, 0, 1.0])
            holes = [n for n in self.looks if n.startswith("RUBBER")]
            for dx, dy in ((0, 0), (8, 0), (0, 8), (-8, 0), (0, -8)):  # open from outside, right up to the model
                for n in holes:
                    h = tree(self.rubber(n)).ray_cast(Vector((at[0] + dx, at[1] + dy, -T - 5)), Vector(up))[0]
                    self.assertTrue(h is None or h.z > z - 0.1, (n, h))
            self.assertEqual(len([s for s in P["screws"] if [round(v, 2) for v in s[:2]] == at[:2]]), 1)
            # rubber under all the rest of the base
            self.assertAlmostEqual(P["face"], -T)

    def test_the_sprue_comes_out_of_both_halves(self):
        for y in (0, 9, -9):
            P = self.make(tee, "halves", pour_at=[35, y, 40], **self.ACROSS)
            self.assertFalse(any("sprue" in t for t in P["notes"]))
            plug = self.sprue()
            for r in ("RUBBER_1", "RUBBER_2"):
                self.pulls_off(r, ["ORIGINAL"])
                for d in (0.0, 1.0):
                    self.assertLess(shared(self.obj(r), plug, tuple(np.array(self.looks[r]["pull"]) * d)), 260.0 if y else 40.0, (y, r, d))  # off the parting line, lips up to 1 mm thick: under the plug alone that would be 1000
            self.pulls_off("BOX_END_1", ["RUBBER_1", "RUBBER_2", "ORIGINAL", "BOX_SIDE_1", "BOX_SIDE_2"])
            self.apart("BOX_BED", "BOX_END_1")
            for d in (1.0, 5.0, 40.0):
                self.apart("BOX_BED", "BOX_END_1", tuple(np.array(self.parts["BOX_BED"]["pull"]) * d))
        # parted the other way, the post stands between the sprue and the way out
        P = self.make(tee, "halves", pour_at=[35, 0, 40], parting={"point": [0, 0, 0], "normal": [1, 0, 0]})
        self.assertTrue(any("sprue is caught" in t for t in P["notes"]))

    def test_a_closed_base_needs_a_cut(self):
        P = self.make(peg, "block", pour_at=[5, 2, 0])
        self.assertEqual(P["guide"]["top"], 70)
        self.assertIn("cut down one side", P["fit"]["block"]["why"])
        self.assertTrue(any("across the base to the pour opening" in t for t in mb.steps(P, self.rep)))
        self.pulls_off("BOX_BASE", ["RUBBER_1", "ORIGINAL"])
        with_hand = self.rep["pours_mm3"][0]
        P = self.make(peg, "block")
        self.assertEqual((P["pour"]["by"], P["guide"]), ("base", None))
        self.assertGreater(with_hand, self.rep["pours_mm3"][0] * 1.1)  # the rubber under the base
        P = mb.plan(self.o, {"kind": "block", "pour_at": [5, 2, 0], "cut": "none"}, DATA, SET)
        self.assertTrue(any("Without a cut" in t for t in P["notes"]))

    def test_trapped_air_is_told(self):
        P = self.make(legs, "block", pour_at=[-27, 0, 0], vents=False)
        note = next(t for t in P["notes"] if "traps air" in t)
        self.assertIn("39 cm³", note)  # the other leg, 26 x 30 x 50
        self.assertIn("leaves none", note)
        P = self.make(legs, "block", pour_at=[-27, 0, 0])  # a vent lets it out
        self.assertFalse(any("traps air" in t for t in P["notes"]))
        self.assertEqual([r["kind"] for r in P["rods"]], ["pour", "vent"])

    def test_places_that_will_not_do(self):
        self.no(tee, [0, 0, 60], "faces away from the base")
        self.no(tee, [15, 0, 30], "faces away from the base")
        self.no(lambda: tee(True), [35, 0, 40], "Another part of the model is between")
        self.no(legs, [0, 0, 50], "run into another part")
        self.no(lambda: lamp(60), [-33, 0, 78], "side of the box", kind="block")
        self.no(lambda: solid_of("pin", ("c", 0, 0, 0, 30, 4, 4), ("c", 0, 0, 29, 60, 30, 30)), [0, 0, 0], "too narrow")
        P = self.make(peg, "block", pour_at=[17, 0, 0])
        self.assertTrue(any("meets the model here" in t for t in P["notes"]))

    def test_the_choice_is_kept_only_when_there_is_one(self):
        self.assertNotIn("pour_at", mb.check({}, DATA))
        self.assertNotIn("pour_at", mb.check({"pour_at": None}, DATA))
        self.assertEqual(mb.check({"pour_at": [1.23456, 2, 3]}, DATA)["pour_at"], [1.23, 2.0, 3.0])
        for bad in ([1, 2], "here", [1, 2, float("nan")]):
            with self.assertRaises(RuntimeError):
                mb.check({"pour_at": bad}, DATA)

    def test_spouts_of_the_model_come_first(self):
        P = mb.plan(peg(), {"kind": "block", "pour_at": [0, 0, 0]}, DATA, SET, [{"kind": "pour", "top": [0, 0, 0], "dir": [0, 0, -1], "d": 20, "h": 0}])
        self.assertEqual(P["pour"]["by"], "spouts")
        self.assertTrue(any("own spouts" in t for t in P["notes"]))


class Limbs(Halves):
    """Arms, a hat brim and a hand well under the parting plane."""

    test_two_pours_fill_the_box = test_keys = test_bed_clearance = test_a_pour_plug_on_the_parting_line = None

    def test_it_all_comes_apart(self):
        P = self.halves(shapes.figure)
        self.check_wall()
        self.assertLess(P["overhang_pct"], 1.0)
        self.check()
        late = [k for k, r in enumerate([r for r in P["rods"] if r.get("loose")], 1) if r["late"]]
        self.assertEqual(late, [1])  # the hand's vent goes in for the second pour
        self.pulls_off("BOX_VENT_1", ["ORIGINAL", "BOX_END_1", "RUBBER_2"], far=200)
        cav = P["cav"]
        room = (cav[3] - cav[0]) * (cav[4] - cav[1]) * (cav[5] - cav[2])
        self.assertAlmostEqual((sum(self.rep["pours_mm3"]) + ms._volume(self.obj("ORIGINAL"))) / room, 1, delta=0.01)


def _bead(at, r=3.0):
    return solid_of("bead", ("o", *at, r))


class Printer(Box):
    def test_big_parts_are_cut_to_fit(self):
        self.make(shapes.relief, "face")
        was = {q["label"]: ms._volume(q["obj"]) for q in self.parts.values()}
        vol = (180.0, 180.0, 180.0)
        parts, told = mb.split_big(list(self.parts.values()), vol, SET)
        self.assertEqual({t["piece"] for t in told}, set(was))
        import split as sp
        got = {}
        for q in parts:
            co = ms._world_tris(q["obj"])[0] @ q["R"].T
            self.assertTrue(sp.fits((*sp._footprint(co, vol=vol), float(np.ptp(co[:, 2]))), vol)[0], q["name"])
            self.assertEqual(ms._open_edges(q["obj"].data), 0, q["name"])
            base = q["label"].rstrip("ABCDEFGH").rstrip().removesuffix(" strip")
            got[base] = got.get(base, 0) + ms._volume(q["obj"])
        for k, v in was.items():
            self.assertAlmostEqual(got[k] / v, 1, delta=0.02)  # only the pegs' clearance is gone

    def lapped(self, vol, walls=("BOX_END", "BOX_SIDE")):
        """Split the walls and check every joint. Returns the parts by the wall they come from."""
        was = {q["label"]: q for q in self.parts.values() if q["name"].startswith(walls)}
        parts, told = mb.split_big([dict(q, obj=mb._copy(q["obj"], q["name"])) for q in was.values()], vol, SET)
        told = {t["piece"]: t for t in told}
        import split as sp
        out = {}
        for q in parts:
            out.setdefault(next(k for k in was if q["label"].startswith(k)), []).append(q)
        for k, bits in out.items():
            if len(bits) == 1:
                continue
            self.assertEqual(told[k]["parts"], len(bits))
            lap = told[k]["lap_mm"]
            self.assertGreaterEqual(lap, 4 * L["box_wall_mm"])
            whole = was[k]["obj"]
            self.assertAlmostEqual(sum(ms._volume(q["obj"]) for q in bits) / ms._volume(whole), 1, delta=0.02)
            for i, q in enumerate(bits):
                co = ms._world_tris(q["obj"])[0] @ q["R"].T
                self.assertTrue(sp.fits((*sp._footprint(co, vol=vol), float(np.ptp(co[:, 2]))), vol)[0], q["label"])
                self.assertEqual(ms._welded_open_edges(q["obj"].data), 0, q["label"])
                self.assertEqual(len(ms._pieces_by_area(self.bm(q["obj"]))), 1, q["label"])
                self.assertLess(shared(whole, q["obj"]) / ms._volume(q["obj"]) - 1, 0.001)
                self.assertGreater(shared(whole, q["obj"]) / ms._volume(q["obj"]), 0.999)  # nothing outside the wall it was
                for r in bits[i + 1:]:
                    self.assertLess(shared(q["obj"], r["obj"]), 0.5, (q["label"], r["label"]))
        return was, out, told

    def test_the_parts_of_a_wall_overlap(self):
        import lap
        self.make(shapes.relief, "face")
        was, out, told = self.lapped((180.0, 180.0, 180.0))
        for k, bits in out.items():
            a, b = bits
            pull = Vector(was[k]["pull"])
            over = told[k]["lap_mm"]
            # through the wall in the middle of the overlap there are two layers, one from each part, with only room for glue between them
            ca, cb = (ms._world_tris(q["obj"])[0] for q in bits)
            axis = int(np.argmax(np.abs(cb.mean(0) - ca.mean(0))))
            lo, hi = max(ca[:, axis].min(), cb[:, axis].min()), min(ca[:, axis].max(), cb[:, axis].max())
            self.assertAlmostEqual(hi - lo, over - SET["peg_clear_mm"], delta=0.05)
            glued = shared(mb._copy(a["obj"], "t_a"), b["obj"], tuple(pull * (lap.ROOM + 0.05))) + shared(a["obj"], b["obj"], tuple(-pull * (lap.ROOM + 0.05)))
            tall = float(np.ptp(ca[:, 2]))
            self.assertGreater(glued / 0.05 / tall, 3.0 * L["box_wall_mm"])  # mm of glue across the joint, where a plain cut has the wall's thickness
            # one prints outside down and the other inside down, so neither overlap hangs in the air
            self.assertLess(Vector(a["down"]).dot(Vector(b["down"])), -0.99)
            for q in bits:
                self.assertLess(lap._hang(q["obj"], q["down"]), lap.AIR, q["label"])  # the groove for the base at most; an overlap is 900
            self.assertEqual(told[k]["supports"], [])

    def test_a_wall_too_big_both_ways(self):
        self.make(shapes.mushroom, "block")
        was, out, told = self.lapped((120.0, 120.0, 120.0))
        self.assertTrue(all(len(v) >= 4 for v in out.values()))
        self.assertTrue(all(not t["supports"] for t in told.values()))
        # no joint runs through a hole for a rod: each one is whole in one part
        for k in ("End 1", "End 2"):
            pull = Vector(was[k]["pull"])
            whole = tree(was[k]["obj"])
            co = ms._world_tris(was[k]["obj"])[0]
            self.assertGreater(len(out[k]), 4)
            self.assertIsNotNone(whole.find_nearest(Vector(co[0]))[0])
            self.assertGreater(abs(pull.x) + abs(pull.y), 0.9)

    def bases(self, vol):
        """Split the bases and check every part and strip. Returns [(the base, its parts, its strips, what was told)]."""
        import lap
        import split as sp
        out = []
        for name, q in [(n, q) for n, q in self.parts.items() if n.startswith("BOX_BASE")]:
            got, told = mb.split_big([dict(q, obj=mb._copy(q["obj"], name))], vol, SET, None, L["box_rim_mm"])
            self.assertEqual(len(told), 1)
            down, whole = np.array(q["down"]), q["obj"]
            level = lambda o: ms._world_tris(o)[0] @ down  # noqa: E731
            strips = [b for b in got if "_STRIP_" in b["name"]]
            cells = [b for b in got if b not in strips]
            self.assertEqual((told[0]["parts"], told[0].get("strips")), (len(cells), len(strips)))
            self.assertEqual(len({b["label"] for b in got}), len(got))
            for i, b in enumerate(got):
                co = ms._world_tris(b["obj"])[0] @ b["R"].T
                self.assertTrue(sp.fits((*sp._footprint(co, vol=vol), float(np.ptp(co[:, 2]))), vol)[0], b["label"])
                self.assertEqual(ms._welded_open_edges(b["obj"].data), 0, b["label"])
                self.assertEqual(len(ms._pieces_by_area(self.bm(b["obj"]))), 1, b["label"])
                self.assertLess(lap._hang(b["obj"], b["down"]), 5, b["label"])  # prints without supports
                self.assertGreater(shared(whole, b["obj"]) / ms._volume(b["obj"]), 0.999, b["label"])
                for r in got[i + 1:]:
                    self.assertLess(shared(b["obj"], r["obj"]), 0.5, (b["label"], r["label"]))
            for b in cells:  # all of them on the table, in one plane
                self.assertAlmostEqual(float(level(b["obj"]).max()), float(level(whole).max()), places=3)
            for b in strips:  # and no strip under it, or proud of the inner face
                self.assertAlmostEqual(float(level(whole).max() - level(b["obj"]).max()), mb.PLATE, places=3)
                self.assertGreaterEqual(float(level(b["obj"]).min()), float(level(whole).min()) - 1e-3)
                self.assertGreater(float(np.ptp(ms._world_tris(b["obj"])[0], axis=0).max()), 20)
            self.assertGreater(sum(ms._volume(b["obj"]) for b in got) / ms._volume(whole), 0.985)  # only room for glue is gone
            # tight: whatever is solid right through before has no straight way through after
            co, _ = ms._world_tris(whole)
            lo, hi, d = co.min(0), co.max(0), Vector(down)
            ax = [a for a in range(3) if abs(down[a]) < 0.5]
            trees, was = [tree(b["obj"]) for b in got], tree(whole)
            rng = np.random.default_rng(2)
            for a, o in (ax, ax[::-1]):
                lines = {round(float(v), 2) for b in got for v in (ms._world_tris(b["obj"])[0][:, a].min(), ms._world_tris(b["obj"])[0][:, a].max()) if lo[a] + 8 < v < hi[a] - 8}
                self.assertTrue(lines or len(cells) == 2)
                for v in lines:
                    for off in (-0.08, 0.0, 0.08):
                        for w in rng.uniform(lo[o] + 8, hi[o] - 8, 12):
                            p = Vector((0, 0, 0))
                            p[a], p[o] = v + off, w
                            p = p - d * (p.dot(d) - float(co.mean(0) @ down)) - d * 200
                            if was.ray_cast(p, d)[0] is not None:
                                self.assertTrue(any(t.ray_cast(p, d)[0] is not None for t in trees), (name, a, v + off, w))
            out.append((q, cells, strips, told[0]))
        return out

    def test_a_base_gets_strips_over_its_joints(self):
        for make, kind, side in ((shapes.relief, "face", 180.0), (shapes.relief, "face", 130.0), (shapes.mushroom, "block", 150.0), (vase, "halves", 60.0 + 60.0)):
            P = self.make(make, kind, wall_mm=40.0 if make is vase else T)
            for q, cells, strips, told in self.bases((side,) * 3):
                self.assertGreaterEqual(told["strip_mm"], 4 * mb.PLATE)
                self.assertGreaterEqual(len(strips), 1)
                # where the parts leave a choice, every screw goes down through one part, clear of the strips
                for s in P["screws"] if kind != "halves" and side > 130 else []:  # nine small parts leave no way round every screw
                    p = Vector(s)
                    near = [b["label"] for b in strips if tree(b["obj"]).find_nearest(p)[3] < L["box_screw_mm"] / 2 + 1]
                    self.assertEqual(near, [], (make.__name__, side))

    def test_a_joint_in_the_base_keeps_clear_of_the_pour_plug(self):
        self.make(lambda: solid_of("knob", ("o", 0, 0, 60, 60)), "block")
        (q, cells, strips, told), = self.bases((150.0,) * 3)
        tip = _bead((0, 0, -T / 2))
        self.assertEqual([sum(shared(b["obj"], tip) > 1 for b in some) for some in (cells, strips)], [1, 0])

    def test_a_base_too_small_for_strips_is_still_split(self):
        self.make(egg, "block")
        got, told = mb.split_big([dict(self.parts["BOX_BASE"], obj=mb._copy(self.obj("BOX_BASE"), "BOX_BASE"))], (80.0,) * 3, SET, None, L["box_rim_mm"])
        self.assertEqual(told[0]["parts"], len(got))
        self.assertNotIn("strips", told[0])

    def test_a_joint_keeps_clear_of_the_pour_plug(self):
        self.make(egg, "halves")
        was, out, told = self.lapped((100.0, 100.0, 100.0))
        c = Vector((0, 0, -T / 2))
        self.assertEqual(sum(tree(q["obj"]).ray_cast(Vector((9, 0, -5.0)), Vector((-1, 0, 0)))[0] is not None and
                             ms._volume(q["obj"]) > 0 and shared(q["obj"], _bead(c)) > 1 for q in out["Pour end"]), 1)

    def test_parts_that_fit_stay_whole_and_lie_flat(self):
        self.make(plaque, "face")
        parts, told = mb.split_big(list(self.parts.values()), (256.0, 256.0, 256.0), SET)
        self.assertEqual((len(parts), told), (5, []))
        for q in parts:
            co = ms._world_tris(q["obj"])[0] @ q["R"].T
            self.assertAlmostEqual(float(np.linalg.det(q["R"])), 1, places=6)
            self.assertLess(float(np.ptp(co[:, 2])), 15)


class Choices(unittest.TestCase):
    def test_prefilled_from_the_method(self):
        for m in mb.METHODS:
            c = mb.check({"method": m}, DATA)
            t = DATA["materials"][m]["facts"]["thickness_mm"]["value"][0]
            self.assertEqual((c["wall_mm"], c["depth_mm"]), (t, t))
        for bad in ({"wall_mm": 1}, {"depth_mm": "deep"}, {"wall_mm": float("nan")}, {"depth_mm": 400}):
            with self.assertRaises(RuntimeError):
                mb.check(bad, DATA)

    def fit(self, make):
        shapes.clear()
        o = make()
        f, start = mb.suits(mb.quick(o, L), L)
        return {k: v[0] for k, v in f.items()}, start

    def test_what_suits(self):
        self.assertEqual(self.fit(plaque), ({"face": "suited", "block": "possible", "halves": "no"}, "face"))
        self.assertEqual(self.fit(egg)[0]["face"], "no")
        self.assertEqual(self.fit(shapes.dome)[1], "block")
        self.assertEqual(self.fit(shapes.mushroom)[1], "halves")

        def upright():
            o = plaque()
            o.data.transform(Matrix.Rotation(math.pi / 2, 4, "X") @ Matrix.Translation((0, 30, 0)))
            bpy.context.view_layer.update()
            return o
        shapes.clear()
        f, _ = mb.suits(mb.quick(upright(), L), L)
        self.assertEqual(f["face"][0], "no")
        self.assertIn("Lay flat", f["face"][1])

    def test_why_not(self):
        m = {"stretch": 1.0, "gaps_cm2": [3.0], "lift_pct": 5.0}
        f, start = mb.suits(m, L)
        self.assertEqual((f["block"][0], start), ("no", "halves"))
        self.assertIn("gap", f["block"][1])
        f, _ = mb.suits(m, L, [{"dir": [0, 0, 1], "top": [0, 0, 9], "d": 9, "h": 9}])
        self.assertTrue(all(v[0] == "no" and "spout" in v[1] for v in f.values()))
        shapes.clear()
        with self.assertRaises(mb.Unsuited) as e:
            mb.plan(egg(), {"kind": "face"}, DATA, SET)
        self.assertIn("flat back", str(e.exception))
        self.assertEqual(e.exception.plan["suggest"], "halves")

    def test_only_an_upright_cut_will_do(self):
        shapes.clear()
        o = vase()
        for n in ((0, 0, 1), (0, math.cos(0.3), math.sin(0.3))):
            with self.assertRaises(RuntimeError):
                mb.plan(o, {"kind": "halves", "parting": {"point": [0, 0, 30], "normal": n}}, DATA, SET)
        with self.assertRaises(RuntimeError):
            mb.plan(o, {"kind": "halves", "parting": {"point": [0, 300, 30], "normal": [0, 1, 0]}}, DATA, SET)
        P = mb.plan(o, {"kind": "halves", "parting": {"point": [0, 0, 30], "normal": [1, 0, 0]}}, DATA, SET)
        self.assertAlmostEqual(abs(P["normal"].x), 1)

    def test_a_mesh_with_holes_is_refused(self):
        shapes.clear()
        o = peg()
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.faces[0]], context="FACES_ONLY")
        bm.to_mesh(o.data)
        bm.free()
        with self.assertRaises(RuntimeError) as e:
            mb.plan(o, {"kind": "block"}, DATA, SET)
        self.assertIn("Repair mesh", str(e.exception))


class Engine(unittest.TestCase):
    """The engine itself, with its own Documents folder."""

    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.home, "Documents"))
        os.environ["HOME"] = os.environ["USERPROFILE"] = cls.home
        import server
        cls.sv, cls.stl = server, {}
        for name, make in (("plaque", plaque), ("vase", vase)):
            shapes.clear()
            path = os.path.join(cls.home, name + ".stl")
            ms._write_stl(path, *ms._world_tris(make()))
            with open(path, "rb") as f:
                cls.stl[name] = f.read()

    def files(self):
        return set(os.listdir(self.sv.STATE["folder"]))

    def test_preview(self):
        sv = self.sv
        sv.job_load(self.stl["plaque"], "Look.stl")
        was, names = ms._world_tris(sv._latex())[0].copy(), {o.name for o in bpy.data.objects}
        r = sv.job_box_preview({})
        self.assertEqual((r["kind"], r["suggest"]), ("face", "face"))
        self.assertEqual({p["name"] for p in r["previews"]}, {"BOX_BASE", "BOX_END_1", "BOX_END_2", "BOX_SIDE_1", "BOX_SIDE_2", "RUBBER_1"})
        for p in r["previews"]:
            self.assertTrue(os.path.isfile(os.path.join(sv.PREVIEW_DIR, p["name"] + ".stl")))
        # the amount is the advisor's own sum, waste included, and close to its first estimate
        mat = DATA["materials"]["urethane_pour"]
        self.assertAlmostEqual(r["pours"][0]["kg"] / r["pours"][0]["l"], mat["facts"]["density_g_cc"]["value"], places=2)
        told = next(m for m in sv.job_advise({})["methods"] if m["id"] == "urethane_pour")
        self.assertIn("box", told["links"])
        self.assertAlmostEqual(r["pours"][0]["l"] / told["amount"]["l"], 1, delta=0.04)
        # the model is as it was, and nothing is left lying about
        self.assertTrue((ms._world_tris(sv._latex())[0] == was).all())
        self.assertEqual({o.name for o in bpy.data.objects} - names, set())
        no = sv.job_box_preview({"kind": "halves"})
        self.assertIn("flat relief", no["unsuited"])
        self.assertNotIn("previews", no)

    def test_the_pour_opening_goes_along_with_the_model(self):
        """The screen keeps the place on the scan as loaded and puts it through the engine's "frame"."""
        sv = self.sv
        info = sv.job_load(self.stl["vase"], "Spot.stl")
        at = Vector((6.0, 3.0, 0.0))
        spec = lambda i: {"kind": "halves", "pour_at": list(Matrix(i["frame"]) @ at)}  # noqa: E731
        near = lambda i, want: self.assertLess((Matrix(i["frame"]) @ at - Vector(want)).length, 0.02)  # noqa: E731
        near(info, (6, 3, 0))
        old = sv.job_box_preview(spec(info))
        self.assertEqual(old["pour"]["by"], "hand")
        turned = sv.job_prep("rotate", {"axis": "z", "deg": 90})
        near(turned, (-3, 6, 0))
        sized = sv.job_prep("scale", [1.5, 1.5, 1.5])
        near(sized, (-4.5, 9, 0))
        self.assertEqual([round(v, 1) for v in sv.job_box_preview(spec(sized))["pour"]["at"][:2]], [-4.5, 9.0])
        near(sv.job_prep("undo"), (-3, 6, 0))
        near(sv.job_prep("redo"), (-4.5, 9, 0))
        near(sv.job_load_recent("Spot"), (-4.5, 9, 0))  # opened again, as it was left
        over = sv.job_prep("rotate", {"axis": "x", "deg": 180})  # stood on its head: the place faces away from the base now, and that is said
        no = sv.job_box_preview(spec(over))
        self.assertIn("faces away", no["unsuited"])
        self.assertTrue(no["pour"]["bad"])
        near(sv.job_prep("reset"), (6, 3, 0))
        with self.assertRaises(RuntimeError):
            sv.job_box_build({"kind": "face", "pour_at": ["x", 1, 2]}, sv.load_settings())

    def test_a_planned_skin_is_not_used(self):
        sv = self.sv
        sv.job_load(self.stl["plaque"], "Skin.stl")
        a = sv.job_box_preview({})
        sv.job_prep("skin", {"model": "original", "material": "latex", "thickness_mm": 9.5, "clearance_mm": 0.5})
        self.assertEqual(sv.job_box_preview({})["pours"], a["pours"])

    def test_build_saves_plates_and_opens_again(self):
        sv = self.sv
        sv.job_load(self.stl["vase"], "Vase.stl")
        r = sv.job_box_build({"kind": "halves"}, sv.load_settings())
        self.assertEqual(r["open_pieces"], [])
        self.assertTrue(r["fits_plate"])
        self.assertEqual(len([f for f in r["files"] if f["name"].endswith(".stl")]), r["pieces"])
        self.assertIn("mold box.3mf", {f["name"] for f in r["files"]})
        on = [it["name"] for pl in r["plates"] for it in pl["items"]]
        self.assertEqual(sorted(on), sorted(p["name"] for p in r["previews"] if p["kind"] in ("box", "bed", "vent")))
        for pl in r["plates"]:
            for it in pl["items"]:
                self.assertAlmostEqual(np.linalg.det(np.array(it["matrix"]).reshape(4, 4)[:3, :3]), 1, places=5)
        self.assertEqual(len(r["box"]["pours"]), 2)
        self.assertGreater(len(r["box"]["steps"]), 5)
        labels = [p[1] for p in sv._print_parts(sv.STATE["folder"], sv.BOX_PARTS)]
        self.assertIn("Bed for the first pour", labels)
        sv.keep_build("Vase", sv.STATE["folder"], r, sv.PREVIEW_DIR)
        back = sv.job_load_recent("Vase")["last_build"]
        self.assertEqual((back["box"]["kind"], len(back["previews"])), ("halves", len(r["previews"])))

    def test_a_box_and_a_shell_keep_out_of_each_others_way(self):
        sv = self.sv
        sv.job_load(self.stl["vase"], "Both.stl")
        n = [0, 1, 0]
        cuts = [{"id": 1, "point": [0, 0.7, 0], "normal": n, "scope": []}]
        pcs = [{"id": "0.1p", "hs": [[[0, 0.7, 0], n]], "pull": n, "order": 1}, {"id": "0.1n", "hs": [[[0, 0.7, 0], [0, -1, 0]]], "pull": [0, -1, 0], "order": 1}]
        s = dict(sv.load_settings(), test_slice_whole=False)
        a = sv.job_build(cuts, s, pcs, [[1, 0, 0], [0, 1, 0]])
        self.assertIn("shell.3mf", self.files())
        shell = {f["name"] for f in a["files"]}
        sv.job_box_build({"kind": "block"}, s)
        self.assertLessEqual(shell, self.files())
        box = {f for f in self.files() if f.startswith("mold box")}
        b = sv.job_build(cuts, s, pcs, [[1, 0, 0], [0, 1, 0]])
        self.assertLessEqual(box, self.files())
        self.assertEqual([f["name"] for f in a["files"]], [f["name"] for f in b["files"]])

    def test_send_needs_a_box(self):
        self.sv.job_load(self.stl["vase"], "Send.stl")
        with self.assertRaises(RuntimeError) as e:
            self.sv.job_send_box(self.sv.load_settings())
        self.assertIn("Build the mold box first", str(e.exception))

    def test_send_puts_every_part_in_the_queue(self):
        """With stand-ins for GnomeWork and Bambu Studio."""
        from unittest import mock
        sv, queued = self.sv, []
        sv.job_load(self.stl["vase"], "Queue.stl")
        r = sv.job_box_build({"kind": "halves"}, sv.load_settings())
        rows = [{"id": 1, "name": "One", "model": "A2L", "state": "free", "queued": 0}]
        with mock.patch.object(sv.gw, "printers", lambda *a: rows), mock.patch.object(sv, "_slicer_for", lambda s: ("studio", mock.Mock())), \
                mock.patch.object(sv.bambu, "bed_of", lambda m: (330.0, 320.0, 325.0)), mock.patch.object(sv.bambu, "slice_plate", lambda *a, **k: None), \
                mock.patch.object(sv.gw, "queue_file", lambda u, t, i, f, title: queued.append(title) or {"id": 1, "ready": True}):
            out = sv.job_send_box(sv.load_settings())["send"]
        self.assertEqual(out["kind"], "mold box")
        self.assertEqual(sum(len(p["parts"]) for p in out["prints"]), r["pieces"])
        self.assertTrue(all("mold box" in t for t in queued) and queued)


GROUPS = ("Face", "Block", "Halves", "Overhangs", "Hand", "Limbs", "Printer", "Choices", "Engine")
if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if a.split(".")[0] in GROUPS] or None
    ok = unittest.main(argv=[sys.argv[0]] + (names or []), exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
