"""Tests for skins brushed in three and four pieces (seams.py), on a made-up
original with closed gaps that face different ways: the seams that stand square
on each other, flanges that meet cleanly and come off in the order they are
used, pieces that fit without overlapping, and a mother mold with room for all.

    python engine/tests/test_seams.py [Which|Three|Four|Order ...]
(the groups don't depend on each other, so they can run side by side)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import functools
import math
import os
import sys
import unittest

import bmesh
import numpy as np
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import flange  # noqa: E402
import mold_shell as ms  # noqa: E402
import moldbox as mb  # noqa: E402
import seams  # noqa: E402
import shapes  # noqa: E402
import skin  # noqa: E402
import web  # noqa: E402
from test_bend import sunk  # noqa: E402
from test_moldbox import dist, spread, tree  # noqa: E402

DATA = advisor.load_data()
L = mb.limits(DATA)
SET = {"flange_w_mm": 30.0, "flange_t_mm": 3.0, "flange_gap_mm": 0.2, "draft_deg": 2.0}
T, C = 3.2, 0.5
A = {"point": (0.0, 0.0, 0.0), "normal": (0.0, 1.0, 0.0)}
FRONT, BACK = ({"point": (x, 0.0, 0.0), "normal": (1.0, 0.0, 0.0), "side": s} for x, s in ((0.0, -1), (4.0, 1)))
THREE, FOUR = dict(A, more=[FRONT]), dict(A, more=[FRONT, BACK])


def _loop(bm, a, b):
    """A bent arm: out from the body and back, in the plane its two ends and its elbow lie in."""
    for p, q in ((a[0], a[1]), (a[1], a[2])):
        shapes.rod(bm, p, q, 8, 8, 24)
    shapes.ball(bm, a[1], 9, sub=3)


def crossed(back=False):
    """A figure with one arm on its hip, its gap facing front, and one held to its chest, its gap facing sideways. back: one behind it too."""
    bm = bmesh.new()
    shapes.rod(bm, (0, 0, -10), (0, 0, 60), 38, 32, 64)
    shapes.ball(bm, (0, 0, 110), 40, (1, 0.9, 1.6))
    _loop(bm, ((25, 0, 150), (88, 0, 112), (25, 0, 72)), None)
    _loop(bm, ((0, -20, 150), (0, -84, 112), (0, -20, 72)), None)
    if back:
        _loop(bm, ((4, 20, 150), (4, 84, 112), (4, 20, 72)), None)
    return shapes._finish("crossed", bm, 1.6)


@functools.lru_cache(None)
def made(n):
    """(the original, its plan, the printed parts, the pieces of the skin)"""
    o = crossed(n == 4)
    P = seams.plan(o, THREE if n == 3 else FOUR, T, C, DATA, SET, (), None, web.find(o))
    return o, P, seams.build(o, P), seams.skins(o, P)[0]


class Which(unittest.TestCase):
    def test_the_whole_side_is_brushed_first(self):
        q = seams.pieces(THREE)
        self.assertEqual(len(q), 3)
        self.assertEqual([len(x["hs"]) for x in q], [1, 2, 2])
        self.assertGreater(q[0]["hs"][0][1].y, 0.99)  # the back, which has no second seam
        self.assertEqual([x["seams"] for x in q], [[(0, True)], [(0, False), (1, True)], [(0, False), (1, False)]])
        self.assertEqual(len(seams.pieces(FOUR)), 4)
        # they share out all there is, once
        pts = np.random.default_rng(0).uniform(-90, 90, (3000, 3))
        for two in (THREE, FOUR):
            self.assertEqual(set(np.sum([ms.cells_mask(pts, [x["hs"]]) for x in seams.pieces(two)], axis=0).tolist()), {1})

    def test_what_cannot_be(self):
        lean = dict(FRONT, normal=(math.cos(math.radians(20)), math.sin(math.radians(20)), 0))
        for more, word in (([lean], "square"), ([FRONT, dict(FRONT, point=(9, 0, 0))], "one more seam"), ([dict(FRONT, normal=(0, 0, 1))], "level")):
            with self.assertRaises(RuntimeError) as e:
                seams.check(dict(A, more=more))
            self.assertIn(word, str(e.exception))
        with self.assertRaises(RuntimeError) as e:
            seams.plan(crossed(), dict(A, more=[dict(FRONT, point=(85, 0, 0))]), T, C, DATA, SET)
        self.assertIn("nearer the middle", str(e.exception))


class _Solid(unittest.TestCase):
    def solids(self, n):
        o, P, parts, skins = made(n)
        t = tree(o)
        for q in parts + skins:
            self.assertEqual(ms._open_edges(q["obj"].data), 0, q["label"])
            self.assertGreater(ms._volume(q["obj"]), 100, q["label"])
            self.assertLess(sunk(q["obj"], o), 0.06, q["label"])
        for q in parts:
            if q["kind"] == "flange":
                self.assertGreater(dist(t, spread(q["obj"], 2500)[0]).min(), SET["flange_gap_mm"] - 0.13, q["label"])
        self.assertEqual(len({q["name"] for q in parts}), len(parts))
        # the pieces of the skin fill the same room as one skin with its edges, and none lies in another
        for i, a in enumerate(skins):
            for b in skins[i + 1:]:
                self.assertLess(max(sunk(a["obj"], b["obj"]), sunk(b["obj"], a["obj"])), 0.08, (a["label"], b["label"]))
        # keys on every seam, in every piece that has to do with them
        self.assertTrue(all(S["keys"] for S in [P] + P["more"]))
        self.assertTrue(all(g["free"] for g in P["gaps"]), [(g["point"], g["free"]) for g in P["gaps"]])
        return o, P, parts, skins

    def used(self, n):
        """Go through the order of work: each flange meets what stands there cleanly, and comes off past it."""
        o, P, parts, skins = made(n)
        there, up = [], {}
        for what, k, *rest in seams.order(P):
            mine = [q for q in parts if q["seam"] == k] if what != "brush" else []
            if what == "stand":
                for q in mine:
                    for b in there + [w for x in up.values() for w in x]:
                        self.assertLess(max(sunk(q["obj"], b["obj"], n=1200), sunk(b["obj"], q["obj"], n=1200)), 0.06, (q["label"], b["label"]))
                up[k] = mine
            elif what == "brush":
                got = skins[k]
                for b in there + [w for x in up.values() for w in x if w["kind"] == "flange"]:
                    self.assertLess(max(sunk(got["obj"], b["obj"], n=1500), sunk(b["obj"], got["obj"], n=1500)), 0.08, (got["label"], b["label"]))
                there.append(got)
            else:
                del up[k]
                for q in mine:
                    if q["kind"] != "flange":
                        continue
                    a, d = (np.array(v) for v in q["way"])
                    for off in [a * f for f in (0.1, 0.5, 1)] + [a + d / np.linalg.norm(d) * s for s in (8, 30, 90, 160)]:
                        for b in there + [{"obj": o, "label": "the original"}] + [w for x in up.values() for w in x if w["kind"] == "flange"]:
                            self.assertLess(sunk(q["obj"], b["obj"], off, 1000), 0.35, (q["label"], b["label"], off.round(1)))
        self.assertFalse(up)
        self.assertEqual(len(there), n)

    def mother(self, n):
        o, P, _, skins = made(n)
        outer = skin.make(o, T + C)[0]
        j = seams.join(outer, P, "t_joined")
        self.assertEqual(ms._open_edges(j.data), 0)
        t = tree(j)
        for q in skins:
            out = []
            for x in spread(q["obj"], 2000)[0]:
                h = t.find_nearest(Vector(x))
                out.append((Vector(x) - h[0]).dot(h[1]))
            self.assertLess(np.percentile(out, 99.8), L["flange_squeeze_mm"] + 0.2, q["label"])
        # and each piece of the mother mold comes off its own edges and keys, straight from its seams
        bare = ms.held_pieces(outer, [{"hs": [([*p], [*v]) for p, v in q["hs"]], "pull": [*seams.way_off(q)]} for q in P["skin"]])
        held = ms.held_pieces(j, [{"hs": [([*p], [*v]) for p, v in q["hs"]], "pull": [*seams.way_off(q)]} for q in P["skin"]], None, outer)
        for a, b in zip(bare, held):
            self.assertFalse(b and b["behind"] == "edge", b)
            self.assertLessEqual(b["depth_mm"] if b else 0, (a["depth_mm"] if a else 0) + 5)


class Three(_Solid):
    def test_solids(self):
        _, P, _, skins = self.solids(3)
        self.assertEqual(len(skins), 3)

    def test_each_flange_as_it_is_used(self):
        self.used(3)

    def test_the_mother_mold_has_room(self):
        self.mother(3)

    def test_two_halves_leave_a_gap_locked(self):
        o = made(3)[0]
        P = flange.plan(o, A, T, C, DATA, SET, (), None, web.find(o))
        self.assertEqual(sorted(g["free"] for g in P["gaps"]), [False, True])


class Four(_Solid):
    def test_solids(self):
        _, P, _, skins = self.solids(4)
        self.assertEqual(len(skins), 4)

    def test_each_flange_as_it_is_used(self):
        self.used(4)

    def test_the_mother_mold_has_room(self):
        self.mother(4)


class Order(unittest.TestCase):
    def test_in_words_and_numbers(self):
        for n in (3, 4):
            _, P, parts, _ = made(n)
            r = seams.info(P, parts)
            self.assertEqual(r["pieces"], n)
            self.assertEqual(len(r["seams"]), n - 1)
            self.assertEqual(r["keys"], sum(len(S["keys"]) for S in [P] + P["more"]))
            self.assertEqual(r["parts"], sum(q["kind"] == "flange" for q in parts))
            brush = [t for t in r["steps"] if t.startswith("Brush piece")]
            self.assertEqual([t[12] for t in brush], [str(k + 1) for k in range(n)])
            text = " ".join(r["steps"])
            self.assertEqual(text.count("Take off the"), n - 1)
            for q in parts:
                self.assertIn(q["label"].rsplit(" ", 1)[1], text)
            self.assertNotIn("—", text)


if __name__ == "__main__":
    ok = unittest.main(argv=[sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [] if bpy.app.binary_path else sys.argv[1:]), exit=False).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
