"""Tests for plaster piece molds, on made-up originals: closed solids, pieces
that fill the block without going through each other, keys that fit and let
go along the pull, dams that stand where the next piece comes, a piece that
catches named, and the same counts everywhere.

    python engine/tests/test_plaster.py [Simple|Halves|Many|Level|Catches|Choices|Engine|Sheets ...]
(the groups don't depend on each other, so they can run side by side)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import itertools
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from mathutils import Matrix, Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import mold_shell as ms  # noqa: E402
import plaster as pl  # noqa: E402
import shapes  # noqa: E402
from test_moldbox import egg, peg, shared, spread, tree, vase  # noqa: E402

DATA = advisor.load_data()
SET = {"pour_d_mm": 20, "vent_d_mm": 6, "vent_min_mm3": 100, "peg_d_mm": 8, "peg_len_mm": 10, "peg_clear_mm": 0.2}
O = [0, 0, 0]


def halves(n=(1, 0, 0), at=O):
    n = list(n)
    m = [-x for x in n]
    return [{"hs": [(at, n)], "pull": n, "order": 1}, {"hs": [(at, m)], "pull": m, "order": 1}]


def quarters():
    r = math.sqrt(0.5)
    return [{"hs": [(O, [a, 0, 0]), (O, [0, b, 0])], "pull": [a * r, b * r, 0], "order": 1} for a in (1, -1) for b in (1, -1)]


def capped(z, first):
    """Two halves under a level cut and one piece over it, which comes off first or last."""
    at, low = [0, 0, z], 2 if first else 1
    return [{"hs": [(at, [0, 0, 1])], "pull": [0, 0, 1], "order": 1 if first else 2}] + \
        [{"hs": [(at, [0, 0, -1]), (O, [s, 0, 0])], "pull": [s, 0, 0], "order": low} for s in (1, -1)]


def inside(o, p):
    return pl._inside(tree(o), p)


class _Mold(unittest.TestCase):
    def make(self, make, pieces=(), **spec):
        shapes.clear()
        o = make()
        was = ms._world_tris(o)[0].copy()
        P = pl.plan(o, dict({"pieces": list(pieces)}, **spec), DATA, SET)
        parts, looks, rep = pl.build(o, P)
        self.assertTrue((ms._world_tris(o)[0] == was).all())
        self.P, self.rep = P, rep
        self.parts, self.looks = {q["name"]: q for q in parts}, {q["name"]: q for q in looks}
        self.plaster = [q for q in looks if q["kind"] == "plaster"]
        self.dams = [q for q in parts if q["kind"] == "dam"]
        self.original = self.looks["ORIGINAL"]
        for q in parts + self.plaster:
            self.assertEqual(ms._welded_open_edges(q["obj"].data), 0, q["name"])
            self.assertEqual(len(ms._split_loose(pl.moldbox._copy(q["obj"], "t_bits"))), 1, (q["name"], "is in bits"))
        self.assertEqual(rep["open_parts"], [])
        return P

    def clear(self, a, b, move=(0, 0, 0), most=2.0):
        v = shared(a["obj"], b["obj"], move)
        self.assertLess(v, most, (a["name"], b["name"], [round(float(x), 1) for x in move]))

    def comes_off(self, a, others, far=(0.5, 3, 12, 60), most=4.0):
        for s in far:
            for b in others:
                self.clear(a, b, np.array(a["pull"]) * s, most)

    def holds(self, pour, wet, round_):
        """What is round the wet plaster is closed: just outside its skin there is always something, but for the opening."""
        trees = [tree(o["obj"]) for o in round_ if o not in wet]
        model, F, c = tree(self.original["obj"]), np.array(self.P["frame"].to_3x3()), self.P["cav"]
        for q in wet:
            pts, nrm = spread(q["obj"], 1500)
            loc = (pts - np.array(self.P["frame"].translation)) @ F
            if pour["from"] == "top":
                open_ = loc[:, 2] > c[5] - 0.1
            else:
                ax, end = pour["from"] // 2, pour["from"] % 2
                open_ = loc[:, ax] > c[ax + 3] - 0.1 if end else loc[:, ax] < c[ax] + 0.1
            out = [p for p, n, o in zip(pts, nrm, open_) if not o and model.find_nearest(Vector(p))[3] > 1.5
                   and not any(pl._inside(t, p + n * far) for far in (1.0, pl.TAB + 1.2) for t in trees)]  # an open slot in a side is filled with clay
            self.assertLess(len(out), 0.012 * len(pts), (q["name"], "runs out near", np.round(out[:4], 0).tolist()))

    def check(self):
        """What every mold that is ready has to live up to."""
        self.assertTrue(pl.ready(self.P, self.rep), pl.faults(self.P, self.rep))
        for a, b in itertools.combinations(self.plaster + [self.original], 2):
            self.clear(a, b)
        self.assertEqual([q["air"] for q in self.P["pours"]], [[]] * len(self.P["pours"]))  # what comes off freely lets the air out too
        c = self.P["cav"]
        room = (c[3] - c[0]) * (c[4] - c[1]) * (c[5] - c[2])
        plug = [r for r in self.P["rods"] if not r.get("own")]
        pads = sum(1 for q in self.P["pours"] if q["from"] != "top")
        if not plug and not pads and not self.P["fillers"]:  # together they are the block, with nothing left out
            low = np.clip(self.P["cav"][2] - ms._world_tris(self.original["obj"])[0][:, 2].min(), 0, None)
            self.assertAlmostEqual(sum(ms._volume(q["obj"]) for q in self.plaster) / (room - ms._volume(self.original["obj"])), 1, delta=0.002 + 0.02 * low)
        # one after another off the original, and past the pieces still there
        place = {k: i for i, k in enumerate(self.P["pour"])}
        for q in self.plaster:
            self.comes_off(q, [self.original] + [o for o in self.plaster if o["piece"] != q["piece"] and place[o["piece"]] < place[q["piece"]]])
        # keys: a bump on the later piece in a hollow of the earlier one, and the dam has the same bump
        own = lambda k: [q for q in self.plaster if q["piece"] == k]  # noqa: E731
        for k in self.P["keys"]:
            tip = np.array(k["at"]) - np.array(k["n"]) * pl.KEY_DEEP * k["r"] * 0.7
            tip = tip - np.array(k["lean"]) * pl.KEY_DEEP * k["r"] * 0.7 if k["kind"] == "cone" else tip + np.array(k["along"]) * k["r"] * 1.5
            self.assertTrue(any(inside(q["obj"], tip) for q in own(k["male"])))
            self.assertFalse(any(inside(q["obj"], tip) for q in own(k["female"])))
            self.assertTrue(any(inside(q["obj"], tip) for q in self.dams if q["side"] == k["male"]))
        # at each pour: the dams stand clear of the original and what is poured, and come off their own way
        sides = [q for q in self.parts.values() if q["kind"] in ("box", "filler")]
        for i, q in enumerate(self.P["pours"]):
            up = [d for d in self.dams if d["dam"] in q["dams"]]
            there = [p for k in self.P["pour"][:i + 1] for p in own(k)] + [self.original]
            for a, b in itertools.combinations(up, 2):
                self.clear(a, b)
            for d in up:
                for p in there + sides:
                    self.clear(d, p)
            for d in up:
                self.comes_off(d, there, far=(1, 8, 40))
            self.holds(q, own(q["piece"]), up + there + sides)
        # the sides come off with the dams and the plaster in the box
        for s in sides:
            for d in self.dams + self.plaster:
                for far in (0, 1, 4, 20):
                    self.clear(s, d, np.array(s["pull"]) * far, 6.0)
        self.assertAlmostEqual(sum(self.rep["pours_mm3"]) / sum(ms._volume(q["obj"]) for q in self.plaster), 1, places=5)


class Simple(_Mold):
    def test_one_piece(self):
        self.make(peg)
        self.assertEqual((self.rep["pieces"], self.dams, self.P["keys"]), (1, [], []))
        self.check()
        co = ms._world_tris(self.plaster[0]["obj"])[0]
        self.assertAlmostEqual(co[:, 2].max(), 110, delta=0.01)  # 70 high, and the wall over it
        self.assertAlmostEqual(np.ptp(co[:, 0]), 120, delta=0.2)

    def test_a_relief_lies_on_its_back(self):
        def leaning():
            o = shapes.relief(0.5)
            o.data.transform(Matrix.Translation((0, 0, 120)) @ Matrix.Rotation(math.radians(70), 4, "X"))
            o.data.update()
            return o
        self.make(leaning, relief=True, wall_mm=20)
        self.assertIsNotNone(self.P["turn"])
        back = Matrix.Rotation(math.radians(70), 3, "X") @ Vector((0, 0, 1))
        self.assertGreater(Vector(self.plaster[0]["pull"]).dot(back), 0.9999)
        self.check_relief()

    def check_relief(self):
        self.assertTrue(pl.ready(self.P, self.rep))
        self.clear(self.plaster[0], self.original)
        self.comes_off(self.plaster[0], [self.original])

    def test_the_wall_is_the_one_asked_for(self):
        for wall in (20, 55):
            self.make(peg, wall_mm=wall)
            tr = tree(self.original["obj"])
            co = ms._world_tris(self.plaster[0]["obj"])[0]
            out = co[np.abs(co[:, 0] - co[:, 0].max()) < 0.01]
            self.assertGreaterEqual(min(tr.find_nearest(Vector(p))[3] for p in out), wall - 0.1)
            self.assertAlmostEqual(np.ptp(co[:, 0]), 40 + 2 * wall, delta=0.2)


class Halves(_Mold):
    def test_an_undercut_shape_in_two(self):
        self.make(lambda: shapes.mushroom(0.6), halves(), wall_mm=30)
        self.assertEqual((self.rep["pieces"], len(self.dams), len(self.P["keys"])), (2, 1, 4))
        self.check()

    def test_a_small_vase(self):
        self.make(vase, halves((0, 1, 0)), wall_mm=25)
        self.assertGreaterEqual(len(self.P["keys"]), 3)
        self.check()

    def test_nothing_to_stand_on_gets_a_plug(self):
        self.make(egg, halves(), wall_mm=25)
        self.assertEqual([r["kind"] for r in self.P["rods"]], ["pour"])
        self.check()

    def test_a_cut_not_square_to_the_scan(self):
        a = math.radians(33)
        self.make(vase, halves((math.cos(a), math.sin(a), 0)), wall_mm=25)
        self.check()


class Many(_Mold):
    def test_quarters(self):
        self.make(lambda: shapes.mushroom(0.6), quarters(), wall_mm=30)
        self.assertEqual((self.rep["pieces"], len(self.P["pour"])), (4, 4))
        # keys on both cuts can't let go both ways at once, so they come off one at a time
        self.assertEqual(sorted(q["order"] for q in self.P["pieces"]), [1, 2, 3, 4])
        self.check()

    def test_a_piece_of_two_blocks(self):
        one = {"cells": [[(O, [1, 0, 0]), (O, [0, 1, 0])], [(O, [1, 0, 0]), (O, [0, -1, 0])]], "pull": [1, 0, 0], "order": 1}
        self.make(vase, [one, halves()[1]], wall_mm=25)
        self.assertEqual(self.rep["pieces"], 2)
        self.check()


class Level(_Mold):
    def test_the_cap_comes_off_first(self):
        self.make(lambda: shapes.mushroom(0.6), capped(72, True), wall_mm=30)
        self.assertEqual(self.P["pour"][-1], 0)
        self.assertEqual([q["from"] == "top" for q in self.P["pours"]], [False, False, True])  # the lower ones through a window in a side
        self.check()

    def test_the_cap_comes_off_last(self):
        self.make(lambda: shapes.mushroom(0.6), capped(72, False), wall_mm=30)
        self.assertEqual(self.P["pour"][0], 0)
        self.assertIn("ridge", {k["kind"] for k in self.P["keys"]})  # they slide out from under it
        self.assertIn("Prop each level dam", " ".join(pl.steps(self.P, self.rep)))
        self.check()


class Catches(_Mold):
    def test_a_locked_mold_is_named(self):
        self.make(vase)  # wider at the top than its neck, 7 mm all round
        c = self.P["pieces"][0]["catch"]
        self.assertTrue(5.5 < c["mm"] < 7.5, c)
        self.assertTrue(20 < c["at"][2] < 60, c)
        self.assertFalse(pl.ready(self.P, self.rep))
        self.assertIn("The mold catches on the original by", pl.faults(self.P)[0])
        mark = ms._world_tris(self.looks["CATCH_1"]["obj"])[0]
        self.assertLess(mark[:, 2].max(), 61)
        self.assertGreater(mark[:, 2].min(), -1)

    def test_the_piece_and_the_place(self):
        def bumped():
            from test_moldbox import solid_of
            return solid_of("bumped", ("b", -20, -20, 0, 20, 20, 60), ("b", 10, -34, 35, 18, 34, 45))  # a bar right across, held by both halves of a cut at x = 14
        self.make(bumped, halves(at=[5, 0, 0]), wall_mm=25)
        got = [q["catch"] is not None for q in self.P["pieces"]]
        self.assertEqual(got, [True, False])
        self.assertTrue(30 < self.P["pieces"][0]["catch"]["at"][2] < 50)
        self.assertEqual([n for n in self.looks if n.startswith("CATCH")], ["CATCH_1"])
        self.assertTrue(pl.faults(self.P)[0].startswith("Piece 1 "))

    def test_a_better_way_off_is_found(self):
        def slanted():  # a post that leans over: its halves come off along the lean, not straight sideways
            from test_moldbox import solid_of
            o = solid_of("slanted", ("b", -20, -20, 0, 20, 20, 60))
            for v in o.data.vertices:
                v.co.y += 0.15 * v.co.x
            o.data.update()
            return o
        q = halves()
        q[0]["pull"], q[1]["pull"] = [0.9397, -0.342, 0], [-0.9397, 0.342, 0]
        self.make(slanted, q, wall_mm=25)
        self.assertGreater(min(p["turned"] for p in self.P["pieces"]), 5)
        self.assertIn("nearest way where nothing catches", self.P["notes"][0])
        self.check()

    def test_the_limit_is_the_persons(self):
        d = json.loads(json.dumps(DATA))
        d["limits"]["plaster_catch_mm"]["value"] = 8
        shapes.clear()
        self.assertIsNone(pl.plan(vase(), {}, d, SET)["pieces"][0]["catch"])

    def test_driving_into_a_neighbor_shows(self):
        shapes.clear()
        P = pl.plan(vase(), {"pieces": halves(), "wall_mm": 25}, DATA, SET)
        P["pieces"][P["pour"][-1]]["pull"] = -P["pieces"][P["pour"][-1]]["pull"]  # the first one off, straight through the other
        rep = pl.build(vase(), P)[2]
        self.assertFalse(pl.ready(P, rep))


def hood():
    """A post with a deep bell on it, hollow from below: 20 mm of post, then a ring-shaped hollow 30 deep."""
    from test_moldbox import solid_of
    o, void, post = solid_of("hood", ("c", 0, 0, 30, 75, 34, 34)), solid_of("void", ("c", 0, 0, 20, 60, 28, 28)), solid_of("post", ("c", 0, 0, 0, 70, 12, 12))
    ms._fast_bool(o, void, "DIFFERENCE")
    ms._fast_bool(o, post, "UNION")
    ms._remove(void), ms._remove(post)
    return o


class Air(_Mold):
    HOLLOW = math.pi * (28 ** 2 - 12 ** 2) * 30  # mm3

    def test_the_side_where_no_air_stays_is_taken(self):
        self.make(hood, halves(), wall_mm=30)
        for q in self.P["pours"]:
            self.assertNotEqual(q["from"], "top")
            self.assertEqual(q["air"], [])
            self.assertAlmostEqual(q["instead"] / (self.HOLLOW / 2), 1, delta=0.08)
        self.assertIn("The usual way would leave", self.rep["notes"][0])
        self.assertIn("Turn the box so the window in", " ".join(pl.steps(self.P, self.rep)))

    def test_air_that_stays_is_measured_and_shown(self):
        import plasterair
        shapes.clear()
        o = hood()
        P = pl.plan(o, {"pieces": halves(), "wall_mm": 30}, DATA, SET)
        co, tris = (np.asarray(x) for x in ms._world_tris(o))
        how, got = pl._poured_from(P, plasterair.Space(P, tree(o)), 0, ["top"], P["pieces"][0]["pull"])
        self.assertEqual((how["from"], len(how["air"])), ("top", 1))
        self.assertAlmostEqual(how["air"][0]["mm3"] / (self.HOLLOW / 2), 1, delta=0.08)
        self.assertAlmostEqual(how["air"][0]["at"][2], 60, delta=0.1)  # the ceiling of the hollow
        self.assertIsNone(how["tip"])  # a piece that locks isn't helped by tipping
        P["pours"][0].update(how)
        P["air"][0] = plasterair.Space(P, tree(o)).triangles(got, "top", co, tris)
        _, looks, rep = pl.build(o, P)
        mark = ms._world_tris(next(q["obj"] for q in looks if q["name"] == "AIR_1"))[0]
        self.assertTrue(59 < mark[:, 2].min() and mark[:, 2].max() < 61, mark[:, 2])
        self.assertTrue(any("air stays in 1 place while it is poured" in t and "Brush plaster" in t for t in rep["notes"]), rep["notes"])

    def test_tipping_the_box_when_a_little_is_missing(self):
        import plasterair

        def drooping():  # an arm that slopes down as it goes out, with a lip along both edges, so air can't get out sideways
            from test_moldbox import solid_of
            o = solid_of("drooping", ("b", -20, -20, 0, 20, 20, 70), ("b", 0, -14, 40, 60, 14, 56), ("b", 0, -14, 30, 60, -9, 41), ("b", 0, 9, 30, 60, 14, 41))
            for v in o.data.vertices:
                if v.co.x > 20.5:
                    v.co.z -= 13.0  # 18 degrees over the 40 mm that stand out
            o.data.update()
            return o
        shapes.clear()
        o = drooping()
        P = pl.plan(o, {"pieces": halves((1, 0, 0), [20.01, 0, 0]), "wall_mm": 30}, DATA, SET)
        self.assertIsNone(P["pieces"][0]["catch"])
        self.assertLess(P["pieces"][0]["pull"][2], -0.1)
        S = plasterair.Space(P, tree(o))
        co, tris = (np.asarray(x) for x in ms._world_tris(o))
        pull = pl._Pull(co, tris, 1.0, 0.1)
        mine = pl._in(P["cells"][0], pull.pts)
        how, got = pl._poured_from(P, S, 0, ["top"], P["pieces"][0]["pull"], lambda d: pull.check(mine, d, full=False)["mm"] <= 0.1)
        self.assertTrue(got)
        self.assertTrue(19 <= how["tip"][0] <= 22, how["tip"])
        F = np.array(P["frame"].to_3x3())
        self.assertGreater(float(F[:, how["tip"][1] // 2][0]) * (1 if how["tip"][1] % 2 else -1), 0.9)  # the side the arm points to
        self.assertEqual(P["pours"][P["pour"].index(0)]["air"], [])  # and the plan itself found a side where none stays


class Outside(_Mold):
    """An outside that follows the shape: less plaster, the same wall, flat ends to stand on and to strap."""

    def shaped(self, make, pieces, least=0.1, **spec):
        self.make(make, pieces, **spec)
        plain = sum(self.rep["pours_mm3"])
        self.make(make, pieces, outside="shape", **spec)
        self.assertTrue(self.P["fillers"])
        self.assertAlmostEqual((plain - sum(self.rep["pours_mm3"])) / self.rep["saved_mm3"], 1, delta=0.03)
        self.assertGreater(self.rep["saved_mm3"], least * plain)
        self.wall(spec["wall_mm"])
        self.ends()
        self.posts(spec["wall_mm"])
        self.check()

    def posts(self, t):
        """Between the fillers of two sides the corner stays a post, nowhere thinner than the wall."""
        F, o, c = np.array(self.P["frame"].to_3x3()), np.array(self.P["frame"].translation), self.P["cav"]
        for ex, ey in itertools.product((0, 1), (0, 1)):
            corner, a, b = np.array([c[3 * ex], c[1 + 3 * ey]]), np.array([1 - 2 * ex, 1 - 2 * ey]) / math.sqrt(2), np.array([1 - 2 * ex, 2 * ey - 1]) / math.sqrt(2)
            for z in np.linspace(c[2] + 40, c[5] - 40, 7):
                for off in np.linspace(-0.47, 0.47, 7) * t:
                    for on in np.linspace(abs(off) + 1, 0.7 * t, 5):
                        q = F @ np.array([*(corner + a * on + b * off), z]) + o
                        self.assertTrue(any(inside(p["obj"], q) for p in self.plaster), (ex, ey, round(z), round(off), round(on)))

    def wall(self, t):
        """No filler nearer to the original than the wall, measured from its surface and back."""
        import plasteroutside as po
        model = tree(self.original["obj"])
        for q in self.parts.values():
            if q["kind"] == "filler":
                near = min(model.find_nearest(Vector(p))[3] for p in spread(q["obj"], 4000)[0])
                self.assertGreaterEqual(near, t - 0.3, q["name"])
                self.assertEqual(ms._welded_open_edges(q["obj"].data), 0)
        # every screw has plastic round it and past its end, and its hole goes on through the side
        for f in self.P["fillers"]:
            o = next(q["obj"] for q in self.parts.values() if q["kind"] == "filler" and q["side"] == f.side)
            at, wall = tree(o), next(q["obj"] for q in self.parts.values() if q["label"] == pl.SIDE[f.side].capitalize())
            self.assertTrue(f.screws)
            for s in f.screws:
                for d in (2.0, po.SCREW_IN - 1):
                    p = Vector(np.array(s) + f.inward * d)
                    self.assertFalse(inside(o, p))
                    self.assertAlmostEqual(at.find_nearest(p)[3], min(po.PILOT / 2, po.SCREW_IN - d), delta=0.15)
                self.assertTrue(inside(o, np.array(s) + f.inward * (po.SCREW_IN + 1)))
                self.assertFalse(inside(wall, np.array(s) - f.inward * 2))

    def ends(self):
        """It stands on a whole rectangle at both ends, and a strap lies on plaster all the way round."""
        import plasteroutside as po
        F, c = np.array(self.P["frame"].to_3x3()), self.P["cav"]
        for z in (c[2] + 1, c[2] + po.FOOT - 1, c[5] - po.FOOT + 1, c[5] - 1):
            for u in np.linspace(0.021, 0.983, 24):
                for x, y in ((u, 0), (u, 1), (0, u), (1, u)):
                    p = np.array([c[0] + x * (c[3] - c[0]) + (0.5 - x) * 2, c[1] + y * (c[4] - c[1]) + (0.5 - y) * 2, z])
                    q = F @ p + np.array(self.P["frame"].translation)
                    self.assertTrue(any(inside(o["obj"], q) for o in self.plaster), (np.round(p), "is not plaster"))

    def test_a_strap_fits_on_the_band(self):
        import moldbox
        import plasteroutside
        self.assertGreaterEqual(plasteroutside.FOOT, moldbox.STRAP_W + 4)

    def test_every_part_of_the_engine_loads_first(self):
        """They import each other; whichever comes first must not find another half loaded."""
        engine = os.path.dirname(pl.__file__)
        blender = bpy.app.binary_path  # inside Blender, sys.executable is a Python without bpy
        run = [blender, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr"] if blender else [sys.executable, "-c"]
        for name in ("server", "advisor", "moldbox", "plaster", "plasteroutside", "plasterair", "freecuts", "measure", "pieces", "sheet"):
            r = subprocess.run(run + [f"import bpy, sys; sys.path.insert(0, {engine!r}); import {name}"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, (name, r.stderr[-400:]))

    def test_two_halves(self):
        self.shaped(lambda: shapes.mushroom(0.8), halves(), wall_mm=30)

    def test_quarters(self):
        self.shaped(lambda: shapes.mushroom(0.8), quarters(), wall_mm=30)

    def test_no_filler_where_a_piece_is_poured_through_a_side(self):
        self.shaped(lambda: shapes.mushroom(0.8), capped(96, True), 0.05, wall_mm=30)
        used = {q["from"] for q in self.P["pours"]} - {"top"}
        self.assertTrue(used and not used & {f.side for f in self.P["fillers"]})

    def test_nothing_to_save_stays_a_block(self):
        self.make(peg, wall_mm=20, outside="shape")
        self.assertEqual(self.P["fillers"], [])
        self.assertIn("stays a plain block", self.P["notes"][-1])
        self.check()


class Free(_Mold):
    """Cuts looked for so that nothing catches."""

    def cuts(self, name, **limits):
        import freecuts
        shapes.clear()
        o = {**shapes.ALL, **shapes.POSED}[name]()
        co, tris = ms._world_tris(o)
        m, places = freecuts.measured(co, tris, dict({k: v["value"] for k, v in DATA["limits"].items()}, **limits), None, 50.0)
        return m, places, [{"hs": q["hs"], "pull": q["pull"], "order": 1} for q in places["overhang"][str(m["pieces"])]]

    def test_two_pieces_where_two_do(self):
        m, places, _ = self.cuts("mushroom")
        self.assertEqual((m["pieces"], m["free"]), (2, True))
        self.assertEqual(places["hooks"]["2"], [])

    def test_an_arm_in_the_air_is_freed_by_more_cuts(self):
        m, places, pieces = self.cuts("level_arm")
        self.assertTrue(m["free"] and 2 < m["pieces"] <= 6, m)
        self.make(shapes.level_arm, pieces)  # and the mold made of them really comes apart
        self.check()

    def test_none_found_is_said_with_what_is_left(self):
        m, places, pieces = self.cuts("striding")
        self.assertFalse(m["free"])
        self.assertGreater(m["left_cm2"], 0)
        self.assertGreater(m["deep_mm"], DATA["limits"]["plaster_catch_mm"]["value"])
        hooks = places["hooks"][str(m["pieces"])]
        self.assertTrue(hooks and all(h["spots"] and 1 <= h["piece"] <= m["pieces"] for h in hooks))
        shapes.clear()
        P = pl.plan(shapes.striding(), {"pieces": pieces, "searched": m["most"]}, DATA, SET)
        self.assertFalse(pl.ready(P))
        self.assertEqual({h["piece"] for h in hooks}, {k + 1 for k, q in enumerate(P["pieces"]) if q["catch"]})
        self.assertIn("found no flat cuts into 8 pieces or fewer", pl.fix(P))

    def test_the_most_pieces_are_the_persons(self):
        m, _, _ = self.cuts("level_arm", plaster_pieces=3)
        self.assertFalse(m["free"])
        self.assertLessEqual(m["pieces"], 3)


class Choices(unittest.TestCase):
    def test_wall(self):
        self.assertEqual(pl.check({}, DATA)["wall_mm"], DATA["limits"]["plaster_wall_mm"]["value"])
        for bad in ("x", 5, 900, float("nan")):
            with self.assertRaises(RuntimeError):
                pl.check({"wall_mm": bad}, DATA)

    def test_judgment_is_named(self):
        for k in ("wall", "key", "catch", "dam", "dam_gap"):
            self.assertEqual(DATA["limits"][f"plaster_{k}_mm"]["basis"], "judgment")

    def test_mix_is_the_makers_ratio(self):
        F = DATA["materials"]["plaster_piece"]["facts"]
        m = pl.mix(1e6, DATA["materials"]["plaster_piece"], 0)
        self.assertAlmostEqual(m["kg"] + m["water_kg"], F["wet_density_g_cc"]["value"], places=3)
        self.assertAlmostEqual(m["water_kg"] / m["kg"], F["water_per_100"]["value"] / 100, places=3)

    def test_an_upward_spout_is_refused(self):
        shapes.clear()
        with self.assertRaises(RuntimeError) as e:
            pl.plan(peg(), {}, DATA, SET, [{"top": [0, 0, 70], "dir": [0, 0, 1], "d": 10, "h": 20}])
        self.assertIn("points away from the base", str(e.exception))


class _Engine(unittest.TestCase):
    """The engine itself, with its own Documents folder."""

    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.home, "Documents"))
        os.environ["HOME"] = os.environ["USERPROFILE"] = cls.home
        import server
        cls.sv, cls.stl = server, {}
        for name, make in (("mushroom", lambda: shapes.mushroom(0.7)), ("vase", vase)):
            shapes.clear()
            path = os.path.join(cls.home, name + ".stl")
            ms._write_stl(path, *ms._world_tris(make()))
            with open(path, "rb") as f:
                cls.stl[name] = f.read()

    spec = {"method": "plaster_piece", "wall_mm": 30, "pieces": halves()}


class Engine(_Engine):
    def test_preview_build_and_pieces_agree(self):
        import pieces
        sv = self.sv
        sv.job_load(self.stl["mushroom"], "Agree.stl")
        a = sv.job_box_preview(self.spec)
        self.assertTrue(a["ready"])
        s = dict(sv.load_settings(), bed_mm=150, bed_d_mm=150, bed_h_mm=150)
        b = sv.job_box_build(self.spec, s)
        for k in ("pieces", "dams", "keys", "pour_pieces", "off", "steps", "pours", "pour_dams"):
            self.assertEqual(a[k], b["box"][k], k)
        self.assertTrue(b["fits_plate"])
        self.assertEqual(b["open_pieces"], [])
        self.assertIn("Dam 1", [q["piece"] for q in b["split_pieces"]])  # too big for this printer
        base = next(q for q in b["split_pieces"] if q["piece"] == "Base")  # the same strips over its joints as in a rubber box
        self.assertEqual(len([p for p in b["previews"] if p["name"].startswith("BOX_BASE_STRIP_")]), base["strips"])
        self.assertEqual(len([f for f in b["files"] if f["name"].endswith(".stl")]), b["pieces"])
        on = [it["name"] for p in b["plates"] for it in p["items"]]
        self.assertEqual(sorted(on), sorted(p["name"] for p in b["previews"] if p["kind"] in ("box", "dam")))
        J = {"method": "plaster_piece", "seam": "two_piece", "box": {"wall_mm": 30}, "pieces": halves(), "settings": s, "data": DATA, "spouts": []}
        got = pieces.make(sv._latex(), J, 14000)
        self.assertEqual(got["stop"], [])
        by = lambda r: [q for q in got["pieces"] if q["role"] == r]  # noqa: E731
        self.assertEqual((len(by("shell")), [q["label"] for q in by("dam")]), (a["pieces"], a["dams"]))
        self.assertFalse(any(q["approx"] for q in got["pieces"]))
        for q, mm3 in zip(by("shell"), a["pours_mm3"]):
            self.assertAlmostEqual(ms._volume(q["obj"]) / mm3, 1, delta=0.01)
        sv.keep_build("Agree", sv.STATE["folder"], b, sv.PREVIEW_DIR)
        self.assertEqual(sv.job_load_recent("Agree")["last_build"]["box"]["kind"], "pieces")

    def test_fillers_are_built_counted_and_paid_for(self):
        sv = self.sv
        sv.job_load(self.stl["mushroom"], "Shaped.stl")
        spec = dict(self.spec, outside="shape")
        plain, a = sv.job_box_preview(self.spec), sv.job_box_preview(spec)
        self.assertEqual((plain["fillers"], plain["saved_kg"]), ([], 0))
        self.assertGreaterEqual(len(a["fillers"]), 2)
        self.assertAlmostEqual(sum(p["kg"] for p in plain["pours"]) - sum(p["kg"] for p in a["pours"]), a["saved_kg"], delta=0.03)
        import pieces
        small = dict(sv.load_settings(), bed_mm=100, bed_d_mm=100, bed_h_mm=100)  # fillers too are split for a printer this small
        b = sv.job_box_build(spec, small)
        sv._box_clear()  # the app starts every build in a Blender of its own
        self.assertEqual((b["box"]["fillers"], b["open_pieces"], b["fits_plate"]), (a["fillers"], [], True))
        self.assertTrue({q["piece"] for q in b["split_pieces"]} & set(a["fillers"]))
        got = pieces.make(sv._latex(), {"method": "plaster_piece", "seam": "two_piece", "box": {"wall_mm": 30, "outside": "shape"}, "pieces": halves(), "settings": sv.load_settings(), "data": DATA, "spouts": []}, 14000)
        sv._box_clear()
        self.assertEqual((got["stop"], [q["label"] for q in got["pieces"] if q["label"].startswith("Filler")]), ([], a["fillers"]))
        b = sv.job_box_build(spec, sv.load_settings())
        self.assertEqual((b["box"]["fillers"], b["box"]["pours"], b["open_pieces"], b["fits_plate"]), (a["fillers"], a["pours"], [], True))
        self.assertTrue(all(any(p["label"].startswith(f) for p in b["previews"]) for f in a["fillers"]))
        self.assertIn("Screw each filler", b["box"]["steps"][0])
        s = sv.SHEETS[sv.job_sheet({"method": "plaster_piece", "box": spec})["id"]]["sheets"][0]
        self.assertIn(f"{len(a['fillers'])} printed fillers", next(r["v"] for r in s["facts"] if r["k"] == "Pieces"))
        self.assertTrue(any("Filler 1" in t for t in s["parts"]["list"]))
        self.assertGreaterEqual(a["filler_screws"], len(a["fillers"]))
        self.assertIn(f"{a['filler_screws']} screws for the fillers", json.dumps(s["materials"]))
        self.assertIn("the box, the fillers, and the dam.", json.dumps(s["steps"]))
        cost = next(m for m in sv.job_advise({})["methods"] if m["id"] == "plaster_piece")["estimate"]["cost"]
        self.assertAlmostEqual(cost["lines"][0]["kg"], sum(p["kg"] for p in a["pours"]), places=3)

    def test_a_locked_mold_is_not_built(self):
        sv = self.sv
        sv.job_load(self.stl["vase"], "Locked.stl")
        r = sv.job_box_preview({"method": "plaster_piece"})
        self.assertFalse(r["ready"])
        self.assertIn("catches on the original", r["stop"][0])
        with self.assertRaises(RuntimeError) as e:
            sv.job_box_build({"method": "plaster_piece"}, sv.load_settings())
        self.assertIn("this mold would lock", str(e.exception))
        self.assertFalse([f for f in os.listdir(sv.STATE["folder"]) if f.startswith("mold box")])


class Sheets(_Engine):
    def sheet(self, **v):
        return self.sv.SHEETS[self.sv.job_sheet(dict(v, method="plaster_piece"))["id"]]["sheets"][0]

    def test_the_sheet_counts_the_same(self):
        sv = self.sv
        sv.job_load(self.stl["mushroom"], "Sheet.stl")
        row = lambda s, part, k: next(r["v"] for r in s[part] if r["k"] == k)  # noqa: E731
        s = self.sheet(box=self.spec)  # not looked at before: it works the pieces out itself
        self.assertEqual(row(s, "facts", "Pieces"), "2 plaster pieces, 1 printed dam, 4 keys")
        r = sv.job_box_build(self.spec, sv.load_settings())["box"]
        s = self.sheet(box=self.spec)
        self.assertEqual(s["parts"]["standing"]["state"], "current")
        self.assertIn("Dam 1", s["parts"]["list"])
        amounts = [a["v"] for a in s["materials"][0]["amount"]]
        self.assertEqual(amounts[:2], [f"{{kg:{p['kg']:.4f}}} plaster, {{kg:{p['water_kg']:.4f}}} water" for p in r["pours"]])
        texts = [q["text"] for q in s["steps"]]
        self.assertEqual([t for t in texts if t in r["steps"]], r["steps"])
        self.assertFalse(any("{mix:" in t for t in texts))
        sv.advisor_limits({"limits": {"waste_pct": 30}})  # more waste: the parts still fit, the amounts and the steps follow
        t = self.sheet(box=self.spec)
        sv.advisor_limits({"reset": True})
        self.assertEqual(t["parts"]["standing"]["state"], "current")
        self.assertNotEqual(t["materials"][0]["amount"][0]["v"], amounts[0])
        self.assertTrue(any(t["materials"][0]["amount"][0]["v"].split(" plaster")[0] in q["text"] for q in t["steps"]))
        self.assertIn("the box choices", self.sheet(box=dict(self.spec, wall_mm=35))["parts"]["standing"]["text"])

    def test_a_locked_mold_stops_the_sheet(self):
        self.sv.job_load(self.stl["vase"], "Stop.stl")
        s = self.sheet(box={"method": "plaster_piece"})
        self.assertTrue(s["steps"][-1]["text"].startswith("Stop: this mold is not ready"))
        self.assertTrue(s["risks"][0]["stop"] and s["risks"][0]["text"].startswith("Not ready. "))

    def test_the_cost_goes_by_the_pieces(self):
        """Until they are shown, by the model's surface; after that by their own plaster, with the printed parts."""
        sv = self.sv
        sv.job_load(self.stl["mushroom"], "Cost.stl")
        x = lambda: next(m for m in sv.job_advise({})["methods"] if m["id"] == "plaster_piece")  # noqa: E731
        a = x()["estimate"]["cost"]
        self.assertEqual([q["key"] for q in a["lines"]], ["plaster_piece"])
        r = sv.job_box_preview(self.spec)
        b = x()["estimate"]["cost"]
        self.assertEqual([q["key"] for q in b["lines"]], ["plaster_piece", "filament"])
        self.assertAlmostEqual(b["lines"][0]["kg"], sum(p["kg"] for p in r["pours"]), places=3)
        self.assertGreater(b["used"], a["used"])
        sv.job_box_build(self.spec, sv.load_settings())
        c = x()["estimate"]["cost"]
        self.assertAlmostEqual(c["lines"][0]["kg"], b["lines"][0]["kg"], places=3)
        self.assertEqual(c["lines"][1]["note"], "As built")
        sv.job_box_preview({"method": "plaster_piece"})  # one piece would lock: a mold that can't be made has no cost of its own
        print("COST", a["used"], a["buy"], "->", c["used"], c["buy"])


GROUPS = ("Simple", "Halves", "Many", "Level", "Catches", "Free", "Air", "Outside", "Choices", "Engine", "Sheets")
if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if a.split(".")[0] in GROUPS] or list(GROUPS)
    ok = unittest.main(argv=[sys.argv[0]] + names, exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
