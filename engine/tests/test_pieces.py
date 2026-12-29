"""Tests for the preview of a mold's finished pieces, on made-up shapes: every
method has its pieces, closed; they are the ones a build makes; they come apart
without going through each other; and nothing but the preview changes.

    python engine/tests/test_pieces.py [Dome|Figure|Mushroom|Striding|HipArm|Relief|Thickness|Build|Flaps|TwoPiece|Boxes|Apart|Insert|Engine|Colors ...]
(the groups don't depend on each other, so they can run side by side)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import itertools
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import time
import unittest

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import flange  # noqa: E402
import flap  # noqa: E402
import mold_shell as ms  # noqa: E402
import moldbox  # noqa: E402
import pieces  # noqa: E402
import preview_jobs as pj  # noqa: E402
import seam  # noqa: E402
import server  # noqa: E402
import shapes  # noqa: E402
import skin  # noqa: E402
from solids import shared  # noqa: E402
from test_overhang import made as shapes_of_two, slab  # noqa: E402

EVERY = {**shapes.ALL, **shapes.POSED}
METHODS = tuple(advisor.load_data()["materials"])
MOTHERS = tuple(advisor.load_data()["mothers"])


def model(name):
    shapes.clear()
    o = EVERY[name]()
    return o, pj.measured(o)


def tree(o):
    co, t = ms._world_tris(o)
    return BVHTree.FromPolygons(co.tolist(), t.tolist())


def points(o, n=1500):
    """Even points over the surface."""
    co, t = ms._world_tris(o)
    a, b, c = co[t[:, 0]], co[t[:, 1]], co[t[:, 2]]
    w = np.linalg.norm(np.cross(b - a, c - a), axis=1)
    rng = np.random.default_rng(0)
    k, r, s = rng.choice(len(t), n, p=w / w.sum()), np.sqrt(rng.random(n)), rng.random(n)
    return a[k] * (1 - r)[:, None] + b[k] * (r * (1 - s))[:, None] + c[k] * (r * s)[:, None]


def apart_mm(a, b):
    """How far two surfaces are from each other, both ways: (95 of 100 points, the most)."""
    d = [[t.find_nearest(Vector(p))[3] for p in points(o)] for o, t in ((a, tree(b)), (b, tree(a)))]
    return float(np.percentile(np.concatenate(d), 95)), float(max(map(max, d)))


def by(got, *roles):
    return [q for q in got["pieces"] if q["role"] in roles]


class Shown(unittest.TestCase):
    shape = None

    def every(self, name, jobs):
        o, seen = model(name)
        before = ms._world_tris(o)[0].copy()
        for method, mother in jobs:
            with self.subTest(shape=name, method=method, mother=mother):
                got = pieces.make(o, pj.job(o, method, seen, mother), pieces.ROUGH)
                out = got["pieces"]
                for q in out:
                    self.assertEqual(ms._open_edges(q["obj"].data), 0, q["name"])
                    self.assertGreater(ms._volume(q["obj"]), 1.0, q["name"])
                mats = {q["material"] for q in out}
                self.assertIn("cast", mats)
                self.assertIn(method.split("_")[0], mats)
                if method in advisor.BRUSHED:
                    self.assertGreaterEqual(len(by(got, "shell")), 2)
                    self.assertEqual({q["material"] for q in by(got, "shell")}, {mother})
                    for q in by(got, "shell"):  # what the app can't build says so, and what it can doesn't
                        self.assertFalse(q["approx"])
                elif method == "plaster_piece":
                    self.assertTrue(by(got, "shell", "block"))
                    self.assertFalse(any(q["approx"] for q in out))
                    self.assertEqual(bool(got["stop"]), any(q["material"] == "catch" for q in out), got["stop"])
                else:
                    self.assertTrue(by(got, "rubber") and by(got, "wall") and by(got, "base"))
                self.assertLess(np.abs(ms._world_tris(o)[0] - before).max(), 1e-9)  # the model itself is left alone
                for q in out:
                    ms._remove(q["obj"])


class Dome(Shown):
    def test_every_method(self):
        self.every("dome", [(m, "printed") for m in METHODS])

    def test_every_mother_mold(self):
        self.every("dome", [("latex", m) for m in MOTHERS if m != "printed"])


class Figure(Shown):
    def test_every_method(self):
        self.every("figure", [(m, "printed") for m in METHODS])

    def test_every_mother_mold(self):
        self.every("figure", [("latex", m) for m in MOTHERS if m != "printed"])


class Mushroom(Shown):
    def test_every_method(self):
        self.every("mushroom", [(m, "printed") for m in METHODS])


class Striding(Shown):
    def test_every_method(self):
        self.every("striding", [(m, "printed") for m in METHODS])


class HipArm(Shown):
    def test_every_method(self):
        self.every("hip_arm", [(m, "printed") for m in METHODS])


class Base(unittest.TestCase):
    """A scanned base has dents with steep sides: all of it goes, or a film of rubber stays across the opening."""

    def dented(self):
        o = shapes.figure()
        z0 = float(ms._world_tris(o)[0][:, 2].min())
        n = 0
        for v in o.data.vertices:
            if v.co.z < z0 + 0.02 and v.index % 5 == 0:
                v.co.z += 0.4 if v.index % 2 else 0.25
                n += 1
        self.assertGreater(n, 5)
        o.data.update()
        return o, z0

    def test_a_dented_base_is_all_lowered(self):
        o, z0 = self.dented()
        c = pieces._sunk(o, z0)
        co, t = ms._world_tris(c)
        a, b, d = co[t[:, 0]], co[t[:, 1]], co[t[:, 2]]
        k = np.cross(b - a, d - a)
        down = (k[:, 2] < -0.2 * np.linalg.norm(k, axis=1)) & (co[t][:, :, 2].max(1) < z0 + 0.5)
        self.assertTrue(down.any())
        self.assertLess(co[t[down]][:, :, 2].max(), z0)

    def test_nothing_across_the_opening_of_either_skin(self):
        """Looked at from below, whole and in two halves: the first thing met inside the base is well up in it."""
        o, z0 = self.dented()
        base = BVHTree.FromPolygons(*[x.tolist() for x in ms._world_tris(o)])
        P = flange.plan(o, {"point": (0, 0, 0), "normal": (0, 1, 0)}, 3.2, 0.5, advisor.load_data(), {"flange_w_mm": 30.0, "flange_t_mm": 3.0, "flange_gap_mm": 0.2, "draft_deg": 2.0})
        one, _ = skin.make(o, 3.2)
        pieces._less(one, pieces._sunk(o, z0))
        for what, skins in (("whole", [one]), ("two halves", [q["obj"] for q in flange.halves(o, P)[0]])):
            trees = [BVHTree.FromPolygons(*[x.tolist() for x in ms._world_tris(q)]) for q in skins]
            seen = low = 0
            lo, hi = np.array(o.bound_box).min(0), np.array(o.bound_box).max(0)
            for x in np.arange(lo[0], hi[0], 1.5) + 0.013:
                for y in np.arange(lo[1], hi[1], 1.5) + 0.017:
                    at = [Vector((x + a, y + b, z0 - 5)) for a, b in ((0, 0), (4, 0), (-4, 0), (0, 4), (0, -4))]
                    if abs(y) < 1 or any((base.ray_cast(p, Vector((0, 0, 1)))[0] or Vector((0, 0, 99))).z > z0 + 1 for p in at):
                        continue  # not well inside the base
                    seen += 1
                    low += any((q.ray_cast(at[0], Vector((0, 0, 1)))[0] or Vector((0, 0, z0 + 99))).z < z0 + 1 for q in trees)
            self.assertGreater(seen, 100)
            self.assertEqual(low, 0, what)

    def test_bodies_in_one_another_are_shown_as_one(self):
        """A scan made of a figure pushed into its base: no lump stays inside the skin where the two meet."""
        o = shapes_of_two(lambda bm: (slab(bm, (-30, -25, 0), (30, 25, 50)), slab(bm, (-14, -14, 36.3), (14, 14, 90))))
        for most in (pieces.FINE, 200):
            light = pieces.lighter(o, most)
            self.assertFalse(ms.buried(*ms._world_tris(light)).any())
            skin_, _ = skin.make(light, 3.2)
            pieces._less(skin_, pieces._sunk(light, 0.0))
            co = ms._world_tris(skin_)[0]
            self.assertFalse(((abs(co[:, :2]) < 14.5).all(1) & (co[:, 2] > 1) & (co[:, 2] < 49.5)).any())

    def test_a_sliver_is_not_a_piece(self):
        """A bit smaller than a cube of the wall that would not join is left out; a bigger one is a piece of its own."""
        def cube(size, x, y=0):
            bpy.ops.mesh.primitive_cube_add(size=size, location=(x, y, y))
            return bpy.context.object
        was, ms._union_ok = ms._union_ok, lambda *a: False
        try:
            for size, count in ((2, 1), (6, 2)):
                shapes.clear()
                rep, o = {}, cube(40, 0)
                ms._join_all(o, [cube(size, 20 + size / 2 + 0.001, 20 - size / 2)])
                got = ms._settle_bits([(o, Vector((1, 0, 0)))], 4.0, rep)
                self.assertEqual(len(got), count, size)
                self.assertEqual(rep["loose_bits_removed"], 2 - count)
        finally:
            ms._union_ok = was


class Relief(Shown):
    def test_every_method(self):
        self.every("relief", [(m, "printed") for m in METHODS])

    def test_a_standing_relief_opens_at_its_back(self):
        o, _ = model("relief")
        from mathutils import Matrix
        o.data.transform(Matrix.Translation((0, 0, 110)) @ Matrix.Rotation(np.pi / 2, 4, "X"))  # its back looks at +y
        o.data.update()
        J = pj.job(o, "plaster_piece", pj.measured(o), seam="one_piece", back=[0.0, 1.0, 0.0])
        q = by(pieces.make(o, J, pieces.ROUGH), "block")[0]
        self.assertLess(np.abs(np.array(q["pull"]) - (0, -1, 0)).max(), 1e-5)
        co, model_co = ms._world_tris(q["obj"])[0], ms._world_tris(o)[0]
        self.assertAlmostEqual(co[:, 1].max(), model_co[:, 1].max() - 1, delta=0.1)  # its back sits 1 mm in the box's base
        self.assertAlmostEqual(co[:, 1].min(), model_co[:, 1].min() - 40, delta=0.5)

    def test_a_leaning_relief_opens_at_its_back_too(self):
        o, _ = model("relief")
        from mathutils import Matrix
        turn = Matrix.Rotation(np.radians(30), 4, "Z") @ Matrix.Rotation(np.radians(62), 4, "X")
        o.data.transform(Matrix.Translation((0, 0, 140)) @ turn)
        o.data.update()
        out = turn.to_3x3() @ Vector((0, 0, -1))
        before = ms._world_tris(o)[0].copy()
        J = pj.job(o, "plaster_piece", pj.measured(o), seam="one_piece", back=list(out))
        q = by(pieces.make(o, J, pieces.ROUGH), "block")[0]
        self.assertEqual(ms._open_edges(q["obj"].data), 0)
        self.assertLess(float(Vector(q["pull"]).dot(out)), -0.999)
        n = np.array(out)
        self.assertAlmostEqual(float((ms._world_tris(q["obj"])[0] @ n).max()), float((before @ n).max()) - 1, delta=0.3)
        self.assertLess(np.abs(ms._world_tris(o)[0] - before).max(), 1e-9)


class Thickness(unittest.TestCase):
    def test_skin_is_as_thick_as_planned_and_slit_right_through(self):
        o, seen = model("mushroom")
        J = pj.job(o, "latex", seen)
        self.assertEqual(J["seam"], "slit")
        got = pieces.make(o, J, pieces.ROUGH)
        q = by(got, "skin")[0]
        t, co = tree(o), ms._world_tris(q["obj"])[0]
        far = np.array([t.find_nearest(Vector(p))[3] for p in co])
        self.assertAlmostEqual(np.percentile(far, 98), J["thickness_mm"], delta=0.35)
        op = q["opens"][0]
        P, out = np.array(op["point"]), np.array(op["out"])
        skin = tree(q["obj"])
        for z in np.linspace(op["from"] + 8, op["to"] - 8, 12):  # looking in through the slit, nothing of the front wall is in the way
            p = P + np.array(op["along"]) * z
            hit = skin.ray_cast(Vector(p + out * 200), Vector(-out))
            self.assertTrue(hit[0] is None or (np.array(hit[0]) - P) @ out < 0, (z, hit[0]))

    def test_finished_skin_keeps_its_outside(self):
        o, seen = model("dome")
        got = pieces.make(o, pj.job(o, "latex", seen, model="finished"), pieces.ROUGH)
        skin, cast = by(got, "skin")[0]["obj"], next(q for q in got["pieces"] if q["name"] == "CAST")["obj"]
        self.assertAlmostEqual(ms._world_tris(skin)[0][:, 2].max(), ms._world_tris(o)[0][:, 2].max(), delta=0.3)
        self.assertAlmostEqual(ms._world_tris(o)[0][:, 2].max() - ms._world_tris(cast)[0][:, 2].max(), 3.2, delta=0.6)


# ------------------------------------------------------------ against real builds

class _Built(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        server.OUT_ROOT = server.STATE["folder"] = self.dir

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def load(self, name, choice):
        o, seen = model(name)
        o.name = "LATEX"
        server.STATE.update(latex=o.name, name=name, skin_made=None, two_outer=None, gaps_found=None)
        o["skin"] = json.dumps(choice)
        return o, seen

    def same(self, mine, real, mm=1.2, label=""):
        d95, most = apart_mm(mine, real)
        v = ms._volume(mine) / ms._volume(real)
        self.assertLess(d95, mm, label)
        self.assertLess(abs(v - 1), 0.02, label)


class Build(_Built):
    def test_shell_is_the_built_one(self):
        o, seen = self.load("mushroom", {"model": "original", "material": "latex", "thickness_mm": 3.2, "clearance_mm": 0.5})
        for style in ("BOX", "CONTOUR"):
            J = pj.job(o, "latex", seen, settings={"shell_style": style, "split_big_pieces": False, "bed_mm": 600, "bed_d_mm": 600, "bed_h_mm": 600})
            J["thickness_mm"] = 3.2
            got = pieces.make(o, J, 40000)
            mine = {q["name"]: q["obj"] for q in by(got, "shell")}
            for n, q in mine.items():
                q.name = "MINE_" + n
            server.job_build(J["cuts"], J["settings"], J["pieces"])
            real = {q.name: q for q in ms._pieces()}
            self.assertEqual(set(mine), set(real))
            for n in mine:
                self.same(mine[n], real[n], label=(style, n))
                self.assertGreater(np.dot(next(q for q in got["pieces"] if q["name"] == n)["pull"], list(real[n]["pull_direction"])), 0.999)
            for q in got["pieces"]:
                ms._remove(q["obj"])


class Printed(_Built):
    """A piece too big for the printer, in the parts it is printed in, with their pegs."""
    BED = {"bed_mm": 120, "bed_d_mm": 120, "bed_h_mm": 120}

    def check(self, got, parts, told):
        whole = {q["name"]: q for q in got["pieces"]}
        self.assertEqual({q["of"] for q in parts}, {q["name"] for q in got["pieces"] if q["label"] in {t["piece"] for t in told}})
        for q in parts:
            self.assertEqual(ms._open_edges(q["obj"].data), 0, q["name"])
            self.assertFalse(q["shown"])  # the whole piece is what shows first, and gives way to these
            self.assertEqual(q["swap"], [q["of"]])
            self.assertEqual(q["role"], "print")  # never counted as a piece of the mold
            self.assertEqual((q["pull"], q["order"]), (whole[q["of"]]["pull"], whole[q["of"]]["order"]))
            self.assertEqual(q["moves"][: len(whole[q["of"]]["moves"])], whole[q["of"]]["moves"])
        for t in told:
            mine = [q for q in parts if whole[q["of"]]["label"] == t["piece"]]
            self.assertEqual(len(mine), t["parts"])
            self.assertAlmostEqual(sum(ms._volume(q["obj"]) for q in mine) / ms._volume(whole[mine[0]["of"]]["obj"]), 1, delta=0.03)
            for i, a in enumerate(mine):  # a peg sits in its hole with room round it
                for b in mine[i + 1:]:
                    self.assertLess(shared(ms._world_tris(a["obj"]), ms._world_tris(b["obj"]), 300)[0], 20, (a["name"], b["name"]))

    def test_the_shell_is_split_as_the_build_splits_it(self):
        o, seen = self.load("mushroom", {"model": "original", "material": "latex", "thickness_mm": 3.2, "clearance_mm": 0.5})
        J = pj.job(o, "latex", seen, settings=dict(self.BED, split_big_pieces=True))
        J["thickness_mm"] = 3.2
        got = pieces.make(o, J, 60000)
        parts, told = pieces.printed(got["pieces"], J, lambda t: None)
        self.assertTrue(told)
        self.assertGreater(sum(t["pegs"] for t in told), 0)
        self.check(got, parts, told)
        vol = J["printer"]
        for q in parts:
            co = ms._world_tris(q["obj"])[0]
            self.assertTrue(server.sp.fits((*server.sp._footprint(co, vol=vol), float(np.ptp(co[:, 2]))), vol)[0], q["name"])
        for q in got["pieces"] + parts:
            q["obj"].name = "MINE_" + q["name"]
        r = server.job_build(J["cuts"], J["settings"], J["pieces"])
        self.assertEqual({(t["piece"].replace("Mother mold ", "SHELL_"), t["parts"]) for t in told}, {(t["piece"], t["parts"]) for t in r["split_pieces"]})
        for a, b in zip(told, r["split_pieces"]):
            self.assertLessEqual(abs(a["pegs"] - b["pegs"]), 1)  # on the lighter piece one can find its place, or not, where there is just room for it
        real = {q.name: q for q in ms._pieces()}
        self.assertEqual({q["name"] for q in parts}, {n for n in real if n[-1].isalpha()})
        for a, b in itertools.combinations([n for n in real if n[-1].isalpha()], 2):  # nor does a peg of the build run into a part without a hole for it, where two cuts meet
            if a[:-1] == b[:-1]:
                self.assertLess(shared(ms._world_tris(real[a]), ms._world_tris(real[b]), 300)[0], 20, (a, b))
        for of in {q["of"] for q in parts}:  # part for part they can differ: a small bit may be joined to the part on its other side
            self.assertAlmostEqual(sum(ms._volume(q["obj"]) for q in parts if q["of"] == of) / sum(ms._volume(v) for n, v in real.items() if n[:-1] == of), 1, delta=0.02, msg=of)
        # nothing is split where the choice is off, or where it all fits
        self.assertEqual(pieces.printed(got["pieces"], dict(J, settings=dict(J["settings"], split_big_pieces=False)), None), ([], []))
        self.assertEqual(pieces.printed(got["pieces"], dict(J, printer=(900.0, 900.0, 900.0)), None), ([], []))

    def test_a_mold_box_is_split_as_its_build_splits_it(self):
        o, seen = self.load("mushroom", {"model": "original", "material": "latex", "thickness_mm": 3.2, "clearance_mm": 0.5})
        J = pj.job(o, "urethane_pour", seen, settings=dict(self.BED, split_big_pieces=True))
        got = pieces.make(o, J, 40000)
        parts, told = pieces.printed(got["pieces"], J, lambda t: None)
        self.assertTrue(told)
        for q in parts:
            self.assertEqual(ms._open_edges(q["obj"].data), 0, q["name"])
            self.assertEqual(q["role"], "print")
        for q in got["pieces"] + parts:
            q["obj"].name = "MINE_" + q["name"]
        r = server.job_box_build(J["box"], J["settings"])
        self.assertEqual({(t["piece"], t["parts"], t.get("strips", 0)) for t in told}, {(t["piece"], t["parts"], t.get("strips", 0)) for t in r["split_pieces"]})


class Flaps(_Built):
    """Seam cards on the model: their flaps, and the room for them, as a build has it."""
    BIG = {"split_big_pieces": False, "bed_mm": 600, "bed_d_mm": 600, "bed_h_mm": 600}

    def cards(self, o):
        """One upright, down the side the parting cut runs, and one that leans along the arm."""
        lean = [dict(q["card"]) for q in seam.suggest(o)["openings"] if q["card"]]
        self.assertTrue(lean and lean[0]["along"])
        return [{"point": [-75, 0, 60], "out": [-1, 0, 0], "top": 185.0}, lean[0]]

    def common(self, a, b):
        q = moldbox._copy(a, "KEEP_both")
        ms._fast_bool(q, b, "INTERSECT")
        v = ms._volume(q) if len(q.data.polygons) else 0.0
        ms._remove(q)
        return v

    def look(self, o, seen, cards, **more):
        J = pj.job(o, "latex", seen, placed=cards, seam="slit", cards=cards, thickness_mm=3.2, settings=self.BIG, **more)
        got = pieces.make(o, J, 40000)
        for q in got["pieces"]:
            q["obj"].name = "MINE_" + q["name"]
        return J, got, {q["name"]: q for q in got["pieces"]}

    def test_mother_mold_is_the_built_one_and_clear_of_the_flaps(self):
        o, seen = self.load("raised_arm", {"model": "original", "material": "latex", "thickness_mm": 3.2, "clearance_mm": 0.5})
        cards = self.cards(o)
        J, got, mine = self.look(o, seen, cards)
        self.assertEqual(len(by(got, "card")), 2)
        r = server.job_build(J["cuts"], J["settings"], J["pieces"], seam_cards=cards)
        self.assertEqual(r["flap_room"]["cards"], 2)
        real = {q.name: q for q in ms._pieces()}
        shells = [q["name"] for q in by(got, "shell")]
        self.assertEqual(set(shells), set(real))
        flaps = []
        for c in cards:
            card, _ = seam.solid(o, c)
            flaps.append(flap.room(o, card, 3.2)[0])
            flaps[-1].name = "KEEP_flap"
        skin_co = ms._world_tris(mine["SKIN_1"]["obj"])[0]
        for n in shells:
            self.same(mine[n]["obj"], real[n], label=n)
            self.assertLess(self.common(mine[n]["obj"], mine["SKIN_1"]["obj"]), 1.0, n)
            for f in flaps:
                self.assertLess(self.common(mine[n]["obj"], f), 1.0, n)
        for f in flaps:  # and the skin drawn has them: rubber all the way out to each flap's edge
            t = tree(mine["SKIN_1"]["obj"])
            out = points(f, 400)
            near = [t.find_nearest(Vector(p))[3] for p in out]
            self.assertLess(np.percentile(near, 90), 1.0)
        self.assertGreater(-skin_co[:, 0].min(), 40 + 50)
        self.assertEqual(bool(r["flap_room"]["caught"]), any("catch on a seam card" in n for n in got["notes"]))

    def test_no_flap_on_a_finished_skin(self):
        o, seen = self.load("raised_arm", {"model": "finished"})
        cards = self.cards(o)
        _, got, mine = self.look(o, seen, cards, model="finished")
        _, _, bare = self.look(o, seen, [], model="finished")
        self.assertAlmostEqual(np.ptp(ms._world_tris(mine["SKIN_1"]["obj"])[0][:, 0]), np.ptp(ms._world_tris(o)[0][:, 0]), delta=0.5)
        for q in by(got, "shell"):
            self.assertAlmostEqual(ms._volume(q["obj"]), ms._volume(bare[q["name"]]["obj"]), delta=1.0)
        self.assertEqual(len(by(got, "card")), 2)
        self.assertIn("no flap", mine["SEAM_CARD_1"]["about"])

    def test_flaps_on_two_halves(self):
        o, seen = self.load("mushroom", {"model": "original", "material": "urethane_brush", "thickness_mm": 9.5, "clearance_mm": 0.5})
        s = seam.suggest(o)
        u = seen[1]["upright"][0]
        neg = [-v for v in u["normal"]]
        cuts, parts = pj.cut_args([u], [{"hs": [(u["point"], u["normal"])], "pull": u["normal"]}, {"hs": [(u["point"], neg)], "pull": neg}])
        more = dict(seam="two_piece", two={"point": u["point"], "normal": u["normal"]}, cuts=cuts, pieces=parts)
        bare = pieces.make(o, pj.job(o, "urethane_brush", seen, **more), pieces.ROUGH)
        v0 = sum(ms._volume(q["obj"]) for q in by(bare, "half"))
        for q in bare["pieces"]:
            ms._remove(q["obj"])
        got = pieces.make(o, pj.job(o, "urethane_brush", seen, placed=[{k: s[k] for k in ("point", "out", "top")}], **more), pieces.ROUGH)
        self.assertGreater(sum(ms._volume(q["obj"]) for q in by(got, "half")), v0 + 50000)
        for q in got["pieces"]:
            self.assertEqual(ms._open_edges(q["obj"].data), 0, q["name"])


class Filled(_Built):
    """What the preview says about the hollows is what the build does there, however light its copy."""

    def test_the_words_are_the_builds(self):
        o, seen = self.load("player", {"model": "original", "material": "latex", "thickness_mm": 3.2, "clearance_mm": 0.5})
        half = lambda x: {"hs": [([0.0, 0.0, 0.0], [x, 0.0, 0.0])], "pull": [x, 0.0, 0.0]}  # noqa: E731
        cuts, parts = pj.cut_args([{"point": [0.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0], "parent": None}], [half(1.0), half(-1.0)])
        J = pj.job(o, "latex", seen, seam="slit", two=None, cuts=cuts, pieces=parts, thickness_mm=3.2, settings={"split_big_pieces": False, "bed_mm": 600, "bed_d_mm": 600, "bed_h_mm": 600})
        rough = pieces.make(o, dict(J, room_done=None), pieces.ROUGH)
        self.assertTrue(any("How much follows" in n for n in rough["notes"]))
        self.assertFalse(any("cm³ over the skin" in n for n in rough["notes"]))
        for q in rough["pieces"]:
            ms._remove(q["obj"])
        got = pieces.make(o, dict(J, room_done=lambda: J["whole_room"](o)), pieces.ROUGH)
        for q in got["pieces"]:
            ms._remove(q["obj"])
        words = server.job_build(J["cuts"], J["settings"], J["pieces"])["room_words"]
        self.assertTrue(words)
        self.assertEqual([n for n in got["notes"] if n.startswith("Mother mold 1") or n.startswith("Mother mold 2")], words)


class TwoPiece(_Built):
    def test_halves_flange_and_shell_are_the_built_ones(self):
        t = 9.5
        o, seen = self.load("mushroom", {"model": "original", "material": "urethane_brush", "thickness_mm": t, "clearance_mm": 0.5})
        J = pj.job(o, "urethane_brush", seen, thickness_mm=t, settings={"split_big_pieces": False, "bed_mm": 600, "bed_d_mm": 600, "bed_h_mm": 600})
        if J["two"] is None:
            u = seen[1]["upright"][0]
            neg = [-v for v in u["normal"]]
            J["two"], J["seam"] = {"point": u["point"], "normal": u["normal"]}, "two_piece"
            J["cuts"], J["pieces"] = pj.cut_args([u], [{"hs": [(u["point"], u["normal"])], "pull": u["normal"]}, {"hs": [(u["point"], neg)], "pull": neg}])
        got = pieces.make(o, J, 40000)
        mine = {q["name"]: q for q in got["pieces"]}
        for n, q in mine.items():
            q["obj"].name = "MINE_" + n
        _, parts, halves, _ = server._two_made(o, J["two"], J["settings"])
        real = {q["name"]: q["obj"] for q in parts + halves}
        flange = {n for n in mine if n.startswith("FLANGE")}
        self.assertEqual(len(flange), len(parts))
        for n in ("SKIN_HALF_1", "SKIN_HALF_2"):
            self.same(mine[n]["obj"], real[n], label=n)
        self.assertAlmostEqual(sum(ms._volume(mine[n]["obj"]) for n in flange) / sum(ms._volume(q["obj"]) for q in parts), 1, delta=0.03)


class Boxes(_Built):
    def test_boxes_are_the_built_ones(self):
        for name, method in (("dome", "urethane_pour"), ("mushroom", "silicone_pour")):
            o, seen = self.load(name, {"model": "finished"})
            J = pj.job(o, method, seen)
            got = pieces.make(o, J, 40000)
            mine = {q["name"]: q["obj"] for q in got["pieces"]}
            for n, q in mine.items():
                q.name = "MINE_" + n
            P = moldbox.plan(o, J["box"], J["data"], J["settings"], [], seen[0])
            parts, looks, _ = moldbox.build(o, P)
            for q in parts + [q for q in looks if q["kind"] == "rubber"]:
                self.same(mine[q["name"]], q["obj"], label=(name, q["name"]))
            self.assertEqual(set(mine) - {"CAST", "ORIGINAL"}, {q["name"] for q in parts + looks} - {"ORIGINAL"})


# ------------------------------------------------------------ coming apart

class Apart(unittest.TestCase):
    """Rigid pieces that come off cleanly never go through each other or the cast."""

    def overlap(self, a, b, da, db):
        co = [ms._world_tris(q["obj"])[0] + d for q, d in ((a, da), (b, db))]
        if (co[0].max(0) < co[1].min(0) + 0.01).any() or (co[1].max(0) < co[0].min(0) + 0.01).any():
            return 0.0
        x, y = moldbox._copy(a["obj"], "ms_tmp_x"), moldbox._copy(b["obj"], "ms_tmp_y")
        for o, d in ((x, da), (y, db)):
            for v in o.data.vertices:
                v.co += Vector(d)
            o.data.update()
        ms._fast_bool(x, y, "INTERSECT")
        v = ms._volume(x) if len(x.data.polygons) else 0.0
        ms._remove(x)
        ms._remove(y)
        return v

    def check(self, name, method, mother="printed", share=0.0015):
        o, seen = model(name)
        J = pj.job(o, method, seen, mother)
        got = pieces.make(o, J, 8000)
        rigid = [q for q in got["pieces"] if q["name"] != "ORIGINAL" and q["shown"] and q.get("only") != "apart"]
        soft = {"skin", "half", "rubber"}
        for s in (0.05, 0.15, 0.3, 0.45, 0.6, 0.8, 1.0):
            for a, b in itertools.combinations(rigid, 2):
                if (a["role"] in soft or b["role"] in soft) and "cast" in (a["role"], b["role"]):
                    continue  # rubber stretches over what it is peeled from
                da, db = pieces.shift(a, s), pieces.shift(b, s)
                if np.allclose(da, db):
                    continue
                v = self.overlap(a, b, da, db)
                least = min(ms._volume(a["obj"]), ms._volume(b["obj"]))
                self.assertLess(v, share * least + 30, (name, method, s, a["name"], b["name"], round(v)))

    def test_dome_brushed(self):
        self.check("dome", "latex")

    def test_dome_poured_and_plaster(self):
        for m in ("urethane_pour", "plaster_piece"):
            self.check("dome", m)

    def test_hand_laid(self):
        self.check("dome", "latex", "fiberglass")

    def test_mushroom_brushed(self):
        self.check("mushroom", "latex")

    def test_mushroom_poured(self):
        self.check("mushroom", "urethane_pour")

    def test_mushroom_plaster(self):
        self.check("mushroom", "plaster_piece")

    def test_figure(self):
        self.check("figure", "latex")

    def test_striding(self):
        self.check("striding", "latex")

    def test_striding_poured(self):
        self.check("striding", "silicone_pour")

    def test_everything_ends_clear(self):
        for name in ("dome", "figure"):
            o, seen = model(name)
            for m in ("latex", "urethane_pour"):
                got = pieces.make(o, pj.job(o, m, seen), 8000)
                for q in got["pieces"]:
                    if q["role"] in ("skin", "rubber", "shell"):
                        self.assertGreater(np.linalg.norm(pieces.shift(q, 1.0)), 0.2 * got["size"], q["name"])
                    self.assertLess(np.linalg.norm(pieces.shift(q, 0.0)), 1e-9)


class Insert(unittest.TestCase):
    def test_insert_hangs_in_a_hollow_cast(self):
        o, seen = model("dome")
        spec = {"shape": "round", "w": 60, "d": 60, "h": 45}
        import insert as ins
        spec = {**ins.DEFAULTS, **spec}
        got = pieces.make(o, pj.job(o, "latex", seen, insert=spec), pieces.ROUGH)
        q = {x["name"]: x for x in got["pieces"]}
        for n in ("INSERT", "HOLDER", "CUP"):
            self.assertIn(n, q)
        self.assertEqual((q["INSERT"]["material"], q["HOLDER"]["material"], q["CUP"]["shown"]), ("silicone", "printed", False))
        gone = ms._volume(q["ORIGINAL"]["obj"]) - ms._volume(q["CAST"]["obj"])
        self.assertAlmostEqual(gone / ins.displaced_mm3(ins.spec_from(spec)), 1, delta=0.06)
        hand = pieces.make(o, pj.job(o, "latex", seen, "bandage", insert=spec), pieces.ROUGH)
        self.assertNotIn("INSERT", {x["name"] for x in hand["pieces"]})
        self.assertTrue(any("insert" in n for n in hand["notes"]))


# ------------------------------------------------------------ in the engine

class Engine(_Built):
    """Through the engine's own requests, in a Blender of its own."""

    def setUp(self):
        super().setUp()
        server.SETTINGS_FILE = os.path.join(self.dir, "settings.json")
        server.PIECES.update(jobs=[], scan=None)
        self.run_job, server.run_job = server.run_job, lambda fn, *a: fn(*a)  # this is the main thread

    def tearDown(self):
        server.pieces_stop()
        server.run_job = self.run_job
        super().tearDown()

    def ask(self, o, seen, **more):
        J = pj.job(o, "latex", seen, **{"placed": [], **more})
        body = {k: J[k] for k in ("method", "mother", "model", "thickness_mm", "clearance_mm", "seam", "cards", "two", "skin_pieces", "cuts", "pieces", "box", "insert", "settings", "measured", "placed")}
        return json.loads(json.dumps(dict(body, frame=None, relief=False, scan=server.STATE["name"])))

    def wait(self, pid, t=300):  # a computer that is hot or busy can take several times as long as usual
        end = time.time() + t
        while time.time() < end and server.pieces_state(pid)["state"] == "running":
            time.sleep(0.1)
        return server.pieces_state(pid)

    def files(self):
        return {f: os.path.getmtime(os.path.join(r, f)) for r, _, fs in os.walk(self.dir) for f in fs}

    def test_runs_keeps_and_changes_nothing(self):
        o, seen = self.load("dome", {"model": "finished"})
        with open(os.path.join(self.dir, "shell.3mf"), "w") as f:
            f.write("a build")
        before, body = self.files(), self.ask(o, seen)
        j = server.pieces_start(body)
        self.assertIn("piece preview", server._work_waiting())
        j = self.wait(j["id"])
        self.assertEqual(j["state"], "done", j)
        self.assertNotIn("piece preview", server._work_waiting())
        self.assertFalse(j["look"]["rough"])
        self.assertEqual(self.files(), before)  # no settings saved, no build file touched
        q = j["look"]["pieces"][0]
        self.assertRegex(q["url"], r"^/api/preview/pieces-\d+/")
        with open(os.path.join(server.PREVIEW_DIR, *q["url"].split("/")[3:]), "rb") as f:
            raw = f.read()
        self.assertEqual(len(raw), 4 + struct.unpack("<I", raw[:4])[0] * 16)
        self.assertEqual(server.pieces_start(body)["id"], j["id"])  # nothing changed: the one kept
        self.assertEqual(server.pieces_start(dict(body, settings=dict(body["settings"], bambu_path="x")))["id"], j["id"])  # not something it depends on
        k = server.pieces_start(dict(body, settings=dict(body["settings"], wall_mm=9)))
        self.assertNotEqual(k["id"], j["id"])
        # a seam card added, moved or taken off, or how far it sticks out
        card = {"point": [0, -90, 40], "out": [0, -1, 0], "top": 70}
        ids = [server.pieces_start(dict(body, placed=p, settings=dict(body["settings"], **s)))["id"] for p, s in (
            ([card], {}), ([dict(card, top=60)], {}), ([dict(card, top=60)], {"seam_w_mm": 30}))]
        self.assertEqual(len({j["id"], k["id"], *ids}), 5)
        self.assertEqual(server.pieces_start(body)["id"], j["id"])
        k = server.pieces_start(dict(body, settings=dict(body["settings"], wall_mm=10)))
        server.pieces_stop()
        self.assertEqual(server.pieces_state(k["id"])["state"], "cancelled")
        self.assertNotIn("piece preview", server._work_waiting())
        # another shape is another preview
        for v in o.data.vertices:
            v.co *= 1.1
        o.data.update()
        n = server.pieces_start(body)
        self.assertNotIn(n["id"], (j["id"], k["id"]))
        self.assertEqual(self.wait(n["id"])["state"], "done")

    def test_the_parts_for_the_printer_come_after_the_rest(self):
        o, seen = self.load("mushroom", {"model": "finished"})
        body = self.ask(o, seen, settings=dict(Printed.BED, split_big_pieces=True))
        j, looks = server.pieces_start(body), {}
        end = time.time() + 150
        while time.time() < end and j["state"] == "running":
            if j["look"]:
                looks[j["look"]["rev"]] = j["look"]
            time.sleep(0.05)
            j = server.pieces_state(j["id"])
        self.assertEqual(j["state"], "done", j)
        looks[j["look"]["rev"]] = j["look"]
        last, before = looks[max(looks)], looks[max(k for k in looks if not looks[k].get("split"))]
        self.assertTrue(last["split"])
        self.assertFalse(before["rough"])
        self.assertEqual([q["url"] for q in last["pieces"] if q["role"] != "print"], [q["url"] for q in before["pieces"]])  # what was there stays as it was
        self.assertEqual(sum(q["role"] == "print" for q in last["pieces"]), sum(t["parts"] for t in last["split"]))
        self.assertEqual(sum(q["role"] == "shell" for q in last["pieces"]), sum(q["role"] == "shell" for q in before["pieces"]))
        n = server.pieces_start(dict(body, settings=dict(body["settings"], bed_mm=600, bed_d_mm=600, bed_h_mm=600)))
        self.assertNotEqual(n["id"], j["id"])  # another printer, other parts

    def test_says_what_is_wrong(self):
        o, seen = self.load("dome", {"model": "finished"})
        body = self.ask(o, seen)
        with self.assertRaisesRegex(RuntimeError, "Another scan"):
            server.pieces_start(dict(body, scan="other"))
        with self.assertRaisesRegex(RuntimeError, "Wall"):
            server.pieces_start(dict(body, settings=dict(body["settings"], wall_mm=-1)))
        j = self.wait(server.pieces_start(dict(body, method="urethane_pour", box={"method": "urethane_pour", "kind": "face"}))["id"])
        self.assertEqual(j["state"], "failed")
        self.assertIn("An open face suits reliefs", j["error"])
        import bmesh
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bmesh.ops.delete(bm, geom=bm.faces[:3], context="FACES")
        bm.to_mesh(o.data)
        bm.free()
        with self.assertRaisesRegex(RuntimeError, "holes"):
            server.pieces_start(body)

    def test_picture_never_goes_over_another(self):
        o, _ = self.load("dome", {"model": "finished"})
        v = {"scan": "dome", "title": "brushed latex", "picture": "data:image/png;base64,iVBORw0KGgo="}
        a, b = server.pieces_picture(v)["file"], server.pieces_picture(v)["file"]
        self.assertEqual((a, b), ("dome - brushed latex.png", "dome - brushed latex 2.png"))
        with self.assertRaises(RuntimeError):
            server.pieces_picture(dict(v, scan="other"))


# ------------------------------------------------------------ the colors

class Colors(unittest.TestCase):
    """Materials seen together stay apart, also for color-blind eyes, and clear
    of the red and the blue that mean something in the view."""
    SEES = {"everyone": np.eye(3),
            "protan": np.array([[.152286, 1.052583, -.204868], [.114503, .786281, .099216], [-.003882, -.048116, 1.051998]]),
            "deutan": np.array([[.367322, .860646, -.227968], [.280085, .672501, .047413], [-.011820, .042940, .968881]])}

    def lab(self, h, m):
        c = np.array([int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)])
        c = np.clip(m @ np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4), 0, 1)
        lms = np.cbrt(np.array([[.4122214708, .5363325363, .0514459929], [.2119034982, .6806995451, .1073969566], [.0883024619, .2817188376, .6299787005]]) @ c)
        return 100 * np.array([[.2104542553, .7936177850, -.0040720468], [1.9779984951, -2.4285922050, .4505937099], [.0259040371, .7827717662, -.8086757660]]) @ lms

    def test_told_apart(self):
        with open(os.path.join(os.path.dirname(os.path.dirname(HERE)), "web", "pieces.js"), encoding="utf-8") as f:
            block = f.read().split("export const MATERIALS = {")[1].split("\n};")[0]
        col = dict(re.findall(r"(\w+): \{ name: \"[^\"]+\", color: \"(#[0-9a-f]{6})\"", block))
        self.assertEqual(set(col), {"latex", "urethane", "silicone", "printed", "plaster", "bandage", "paste", "fiberglass", "cast", "original"})
        for who, m in self.SEES.items():
            L = {k: self.lab(v, m) for k, v in {**col, "catches": "#e5674a", "gap": "#5fc7d9"}.items()}
            for a, b in itertools.combinations(L, 2):
                d = float(np.linalg.norm(L[a] - L[b]))
                self.assertGreater(d, 4 if "gap" in (a, b) else 7.5, (who, a, b, round(d, 1)))


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [a for a in sys.argv[1:] if not a.endswith(".py")]))
