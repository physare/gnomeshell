"""Tests for skins brushed in three and four pieces (seams.py), on a made-up
original with closed gaps that face different ways: the seams that stand square
on each other, flanges that meet cleanly and come off in the order they are
used, pieces that fit without overlapping, and a mother mold with room for all.

    python engine/tests/test_seams.py [Which|Three|Four|Curved|Laid|Order|App|Advice ...]
(the groups don't depend on each other, so they can run side by side)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import functools
import math
import os
import shutil
import sys
import tempfile
import unittest

import bmesh
import numpy as np
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import bend  # noqa: E402
import flange  # noqa: E402
import handlaid  # noqa: E402
import keepoff  # noqa: E402
import mold_shell as ms  # noqa: E402
import moldbox as mb  # noqa: E402
import seams  # noqa: E402
import shapes  # noqa: E402
import skin  # noqa: E402
import web  # noqa: E402
from solids import shared  # noqa: E402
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
def made(n, curved=False):
    """(the original, its plan, the printed parts, the pieces of the skin). curved: with a place marked on the first seam, which then goes around it."""
    o, two, B = crossed(n == 4), THREE if n == 3 else FOUR, None
    webs = web.find(o)
    if curved:
        h = tree(o).ray_cast(Vector((-300, 0, 110)), Vector((1, 0, 0)))
        with keepoff.keeping(keepoff.KeepOff(*ms._world_tris(o), [{"id": 1, "discs": [[*h[0], *h[1], 9.0]]}])):
            B = bend.find(*ms._world_tris(o), A["point"], A["normal"], webs, L, SET["flange_w_mm"], (12.0, 50.0), (), seams.ends(two, T, C, DATA))
        assert B.report["worth"] and not B.report["kept_off"]["bent"], B.report
    P = seams.made(o, two, T, C, DATA, SET, (), None, webs, None, B)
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

    def test_keys_fit_the_usual_flange_in_every_rubber(self):
        for t in (2.5, 3.2, 6.0, 9.5):
            self.assertLessEqual(flange.least_width(t, L, seams.KEY_FLAT), 30.0)
            self.assertGreaterEqual(flange.key_size(t, L, seams.KEY_FLAT)[2], 1.5)  # a tip that still finds its socket

    def test_only_a_seam_whose_flange_comes_off_is_suggested(self):
        o = crossed()
        webs, best = web.find(o), None
        asked = []
        def works(no):
            def f(two, quick):
                q = two["more"][-1]
                asked.append((q["side"], round(q["point"][0], 3), quick))
                if no(q, quick):
                    raise RuntimeError("The original reaches around.")
            return f
        best = seams.suggest(o, A, webs)
        self.assertEqual(seams.suggest(o, A, webs, works=works(lambda q, quick: False)), best)
        self.assertEqual([a[2] for a in asked], [True, False])  # one look at each is enough
        taken = lambda q: (q["side"], round(q["point"][0], 3)) == (best["side"], round(best["point"][0], 3))  # noqa: E731
        for how in (True, False):  # it fails by itself, or the first seam fails beside it
            got = seams.suggest(o, A, webs, works=works(lambda q, quick: quick == how and taken(q)))
            self.assertFalse(taken(got))
            self.assertNotIn("no_flange", got)
        asked.clear()
        got = seams.suggest(o, A, webs, works=works(lambda q, quick: not quick))
        self.assertEqual((got["no_flange"], got["point"]), ("The original reaches around.", best["point"]))
        self.assertEqual(sum(not a[2] for a in asked), 2 * seams.WHOLE_TRIES)  # the slow look is not taken at every one of them

    def test_the_catching_share_is_one_number_everywhere(self):
        o = crossed()
        webs = web.find(o)
        flat = bend.find(*ms._world_tris(o), A["point"], A["normal"], webs, L, SET["flange_w_mm"], (12.0, 50.0)).report["catch_pct"][0]
        P = flange.plan(o, A, T, C, DATA, SET)
        two = seams.suggest(o, A, webs)["catch_two"]
        self.assertGreater(two, 3)
        self.assertAlmostEqual(flat, two, delta=0.11)
        self.assertAlmostEqual(P["overhang_pct"], two, delta=0.11)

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
    def solids(self, n, curved=False):
        o, P, parts, skins = made(n, curved)
        t = tree(o)
        for q in parts + skins:
            self.assertEqual(ms._open_edges(q["obj"].data), 0, q["label"])
            self.assertGreater(ms._volume(q["obj"]), 100, q["label"])
            self.assertLess(sunk(q["obj"], o), 0.06, q["label"])
        for q in parts:
            if q["kind"] == "flange":
                gap = dist(t, spread(q["obj"], 20000)[0])  # a spot of a few square mm is 0.05 from it, and whether a point falls there is luck
                self.assertGreater(gap.min(), 0.04, q["label"])
                self.assertLess((gap < SET["flange_gap_mm"] - 0.13).mean(), 0.001, q["label"])
        self.assertEqual(len({q["name"] for q in parts}), len(parts))
        # the pieces of the skin fill the same room as one skin with its edges, and none lies in another
        for i, a in enumerate(skins):
            for b in skins[i + 1:]:
                self.assertLess(max(sunk(a["obj"], b["obj"]), sunk(b["obj"], a["obj"])), 0.08, (a["label"], b["label"]))
        # keys on every seam, in every piece that has to do with them
        self.assertTrue(all(S["keys"] for S in [P] + P["more"]))
        self.assertTrue(all(g["free"] for g in P["gaps"]), [(g["point"], g["free"]) for g in P["gaps"]])
        return o, P, parts, skins

    def used(self, n, curved=False):
        """Go through the order of work: each flange meets what stands there cleanly, and comes off past it."""
        o, P, parts, skins = made(n, curved)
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
                            self.assertLess(sunk(q["obj"], b["obj"], off, 1000), 0.7, (q["label"], b["label"], off.round(1)))  # 0.6 in the crease where the arm meets the body, flat or bent
        self.assertFalse(up)
        self.assertEqual(len(there), n)

    def mother(self, n, curved=False):
        o, P, _, skins = made(n, curved)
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
        with ms.bending(P["bend"]):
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


class Curved(_Solid):
    """Three pieces with a first seam that follows the shape: flat where the second one ends on it, bent elsewhere."""

    def test_solids(self):
        o, P, parts, skins = self.solids(3, True)
        B = P["bend"]
        self.assertGreater(B.most(), 8)
        # flat all the way up where the second flange, its rubber and its keys stand
        x, y = np.meshgrid(np.linspace(-9, 9, 9) + float(np.array(FRONT["point"]) @ B.R[0]), np.linspace(-5, 200, 80))
        self.assertLess(np.abs(B.at(x, y)).max(), 1e-6)
        # and the pieces lie along the bent surface, each on its own side
        for q, w in zip(skins, P["skin"]):
            way = 1 if np.array(w["hs"][0][1]) @ B.R[2] > 0 else -1
            self.assertGreater(float(np.percentile(B.side(spread(q["obj"], 5000)[0], way), 0.3)), -L["flange_key_mm"] - 1.0)
            self.assertGreater((np.abs(B.side(spread(q["obj"], 5000)[0])) < 0.05).mean(), 0.05)

    def test_each_flange_as_it_is_used(self):
        self.used(3, True)

    def test_the_mother_mold_has_room(self):
        self.mother(3, True)


class Laid(unittest.TestCase):
    """A mother mold laid up by hand round these skins, in the pieces the skin has."""

    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp(prefix="laid_")
        cls.was = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE")}
        os.environ.update(HOME=cls.home, USERPROFILE=cls.home)
        os.makedirs(os.path.join(cls.home, "Documents"), exist_ok=True)
        import server
        cls.sv = server

    @classmethod
    def tearDownClass(cls):
        made.cache_clear()
        for k, v in cls.was.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(cls.home, ignore_errors=True)

    def laid(self, n, line="flat", mark=None):
        sv = self.sv
        o = crossed(n == 4)
        was = ms._world_tris(o)[0].min(0)
        path = os.path.join(self.home, "crossed.stl")
        ms._write_stl(path, *ms._world_tris(o))
        with open(path, "rb") as f:
            sv.job_load(f.read(), "crossed.stl")
        sv.job_prep("skin", {"model": "original", "material": "latex", "thickness_mm": T, "clearance_mm": C})
        latex = sv._latex()
        by = ms._world_tris(latex)[0].min(0) - was  # the app stands it on the middle of the bench
        at = lambda q: dict(q, point=[float(a + b) for a, b in zip(q["point"], by)])  # noqa: E731
        two = THREE if n == 3 else FOUR
        two = dict(at(two), more=[at(q) for q in two["more"]], line=line)
        cuts = seams.pieces(two)
        self.addCleanup(sv.STATE.__setitem__, "keep_off", [])
        if mark:  # a place on the first seam, for it to go around
            h = tree(latex).ray_cast(Vector((*np.array(two["point"][:2]) + 300 * np.array(mark[:2]), 110)), -Vector(mark))
            sv.STATE["keep_off"] = keepoff.moved([{"id": 1, "discs": [[*h[0], *h[1], 9.0]]}], sv.STATE["frame"].inverted())
            B = sv._bend(latex, two, sv.load_settings())
            self.assertGreater(B.most(), 8)
            self.assertEqual(B.report["kept_off"]["bent"], [])
        hand = {"mother": "bandage", "two_piece": two, "pieces": [{"hs": [[[*p], [*m]] for p, m in q["hs"]], "pull": [*seams.way_off(q)], "order": 1} for q in cuts]}
        shims, looks, i = sv._hand_made(latex, hand, sv.load_settings())
        shells = [q for q in looks if q["kind"] == "hand"]
        self.assertTrue(i["ready"], i["stop"])
        self.assertEqual((i["pieces"], len(shells), i["open_parts"]), (n, n, []))
        R = sv._hand_round(latex, two, [], sv.load_settings())
        self.addCleanup(sv._hand_drop, R)
        skin_ = ms._world_tris(R["outer"])
        mesh = {q["name"]: ms._world_tris(q["obj"]) for q in shells + shims}
        for q in shells + shims:
            self.assertEqual(ms._open_edges(q["obj"].data), 0, q["label"])
            mm3, deep, where = shared(mesh[q["name"]], skin_, 500)
            self.assertLess(mm3, 400, (q["label"], deep, where))  # the skin with its edges, all of them: what stands on it never goes in
            self.assertLess(deep, 1.5, (q["label"], where))
        for k, a in enumerate(shells):
            for b in shells[k + 1:]:
                mm3, deep, where = shared(mesh[a["name"]], mesh[b["name"]], 500)
                self.assertLess(mm3, 60, (a["label"], b["label"], deep, where))
        # a shim stands against what is laid already and clear of it, in the place of what comes next
        for q in shims:
            for b in shells:
                if b["piece"] == q["earlier"]:
                    self.assertLess(shared(mesh[q["name"]], mesh[b["name"]], 500)[0], 60, (q["label"], b["label"]))
        # one side of the first seam is laid before the rest of the skin is brushed, and the words say so
        rest = i["steps"].index(handlaid.REST)
        self.assertNotIn(handlaid.SECOND, i["steps"])
        first = [t for t in i["steps"][:rest] if "Lay up piece" in t]
        self.assertEqual(len(first), sum(ms.past_cut([np.mean([p for p, _ in q["hs"]], 0) + 5 * np.array(seams.way_off(q))], two["point"], cuts[0]["hs"][0][1])[0] > 0 for q in cuts))
        self.assertEqual(len([t for t in i["steps"] if "Lay up piece" in t]), n)
        return i

    def test_three(self):
        self.laid(3)

    def test_three_with_a_curved_first_seam(self):
        self.laid(3, "shape", (-1, 0, 0))

    def test_four(self):
        self.laid(4)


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
            self.assertEqual(text.count("straight back off its keys"), n - 1)
            self.assertEqual([q["label"] for q in r["stages"] if q["label"].startswith("Piece")], [f"Piece {k + 1}" for k in range(n)])
            self.assertEqual(set(r["stages"][-1]["show"]) & {f"SKIN_HALF_{k + 1}" for k in range(n)}, {f"SKIN_HALF_{k + 1}" for k in range(n)})
            for q in parts:
                self.assertIn(q["label"].rsplit(" ", 1)[1], text)
            self.assertNotIn("—", text)


class App(unittest.TestCase):
    """The same three-piece skin in the panel, the build, the preview and on the build sheet."""

    @classmethod
    def setUpClass(cls):
        import tempfile
        cls.home = tempfile.mkdtemp(prefix="seams_")
        os.environ["HOME"] = os.environ["USERPROFILE"] = cls.home
        os.makedirs(os.path.join(cls.home, "Documents"))
        import server
        cls.sv = sv = server
        o = crossed()
        co = ms._world_tris(o)[0]
        path = os.path.join(cls.home, "a.stl")
        ms._write_stl(path, *ms._world_tris(o))
        with open(path, "rb") as f:
            sv.job_load(f.read(), "crossed.stl")
        sv.job_prep("skin", {"model": "original", "material": "latex", "thickness_mm": T})
        by = ms._world_tris(sv._latex())[0].min(0) - co.min(0)  # it is set down in the middle when it is loaded
        a, b = ([float(v) for v in np.array(q["point"]) + by * (1, 1, 0)] for q in (A, FRONT))
        cls.TWO = {"point": a, "normal": [0.0, 1.0, 0.0], "line": "shape", "more": [{"point": b, "normal": [1.0, 0.0, 0.0], "side": -1}]}
        cls.CUTS = [{"id": 1, "point": a, "normal": [0, 1, 0], "scope": []}, {"id": 2, "point": b, "normal": [1, 0, 0], "scope": [[a, [0, -1, 0]]]}]
        r = 0.5 ** 0.5
        cls.PCS = [{"id": "0.1p", "hs": [[a, [0, 1, 0]]], "pull": [0, 1, 0], "order": 1}] + \
            [{"id": f"0.1n.2{k}", "hs": [[a, [0, -1, 0]], [b, [s, 0, 0]]], "pull": [s * r, -r, 0], "order": 1} for k, s in (("p", 1), ("n", -1))]
        cls.S = dict(sv.load_settings(), test_slice_whole=False, split_big_pieces=False)

    def test_the_suggestion_frees_what_two_halves_leave(self):
        got = self.sv.job_second_seam({k: v for k, v in self.TWO.items() if k != "more"})
        self.assertEqual((got["held_two"], got["held"], got["side"], got["gaps"]), (1, 0, -1, 2))
        with self.assertRaises(RuntimeError):
            self.sv.job_second_seam(dict(self.TWO, more=[dict(self.TWO["more"][0], side=s) for s in (1, -1)]))

    def test_the_cuts_tab(self):
        sv = self.sv
        self.assertIsNone(sv.job_edges(self.TWO)["why"])
        self.assertIsNone(sv.job_edges(dict(self.TWO, line="flat"))["bend"])
        for h in sv.job_held(self.PCS, self.TWO)["held"]:
            self.assertFalse(h and h["behind"] == "edge", h)
        with self.assertRaises(RuntimeError) as e:
            sv.job_build(self.CUTS[:1], self.S, self.PCS, [[1, 0, 0], [0, 1, 0]], two_piece=self.TWO)
        self.assertIn("seams runs along a cut", str(e.exception))

    def test_a_hand_laid_mother_mold_on_panel_preview_and_sheet(self):
        import pieces as mp
        import sheet
        sv = self.sv
        sv.save_settings(self.S)
        r = sv.job_hand_preview({"mother": "bandage", "pieces": self.PCS, "two_piece": self.TWO, "seam_cards": []})
        self.assertTrue(r["ready"], r["stop"])
        self.assertEqual(r["pieces"], 3)
        q = next(q for q in sv.SHEETS[sv.job_sheet({"method": "latex", "seam_cards": [], "shell": {"cuts": self.CUTS, "pieces": self.PCS, "frame": [[1, 0, 0], [0, 1, 0]], "insert": None, "two_piece": self.TWO}})["id"]]["sheets"]
                 if q["mother"]["id"] == "bandage")
        self.assertIn(f"{sheet._n(len(r['shims']), 'printed shim')}, {r['keys']} keys, {r['bolts']} bolts", str(q["facts"]))
        text = [t["text"] for t in q["steps"]]
        where = lambda s: next(i for i, t in enumerate(text) if s in t)  # noqa: E731
        # one order: the first side of the skin, its mother mold, the first flange off, the rest of the skin, the rest of the mother mold
        order = [where("Brush piece 1"), where("Lay up piece 1"), next(i for i, t in enumerate(text) if "first flange" in t and "straight back off its keys" in t), where("Brush piece 2"), where("Brush piece 3"), min(where("Lay up piece 2"), where("Lay up piece 3")), where("Part the skin at its edges")]
        self.assertEqual(order, sorted(order), text)
        self.assertEqual(sum(t.startswith("Brush piece") for t in text), 3)
        self.assertEqual(sum("Lay up piece" in t for t in text), 3)
        self.assertFalse(any("Set the mother mold of piece" in t or "half" in t for t in text), text)
        J = sv._pieces_tools({"method": "latex", "mother": "bandage", "model": "original", "thickness_mm": T, "clearance_mm": 0.5, "seam": "two_piece", "cards": [], "two": self.TWO,
                              "skin_pieces": None, "cuts": self.CUTS, "pieces": self.PCS, "frame": [[1, 0, 0], [0, 1, 0]], "box": None, "insert": None, "back": None, "settings": self.S,
                              "data": DATA, "spouts": [], "printer": sv._printer(self.S), "measured": None})
        J["bend"] = sv._bend(sv._latex(), self.TWO, self.S)  # as _pieces_look has it, from the model itself
        got = mp.make(sv._latex(), J, 60000)
        self.assertEqual({k: got["hand"][k] for k in ("pieces", "keys", "bolts", "shims", "off")}, {k: r[k] for k in ("pieces", "keys", "bolts", "shims", "off")})
        self.assertEqual(sum(x["role"] == "shell" for x in got["pieces"]), 3)
        self.assertEqual(sum(x["role"] == "shim" for x in got["pieces"]), len(r["shims"]))
        self.assertEqual(sum(x["name"].startswith("SKIN_HALF") for x in got["pieces"]), 3)

    def test_build_preview_and_sheet_say_the_same(self):
        import json
        import pieces as mp
        sv = self.sv
        r = sv.job_build(self.CUTS, self.S, self.PCS, [[1, 0, 0], [0, 1, 0]], two_piece=self.TWO)
        two = r["two_piece"]
        self.assertEqual((r["pieces"], r["open_pieces"], two["pieces"]), (3, [], 3))
        json.dumps(r)
        shells = list(ms._pieces())
        for i, a in enumerate(shells):
            for b in shells[i + 1:]:
                self.assertLess(max(sunk(a, b), sunk(b, a)), 0.06, (a.name, b.name))
        kinds = [p["kind"] for p in r["previews"]]
        self.assertEqual((kinds.count("half"), kinds.count("flange"), kinds.count("foot"), kinds.count("clip")), (3, two["parts"], two["feet"], two["clips"]))
        # the build sheet: the pieces, the printed parts and the order of work
        args = {"cuts": self.CUTS, "pieces": self.PCS, "frame": [[1, 0, 0], [0, 1, 0]], "insert": None, "two_piece": self.TWO}
        sv.save_settings(self.S)
        sv.keep_build("crossed", sv.STATE["folder"], r, sv.PREVIEW_DIR)
        q = sv.SHEETS[sv.job_sheet({"method": "latex", "shell": args})["id"]]["sheets"][0]
        self.assertEqual(q["parts"]["standing"]["state"], "current", q["parts"]["standing"])
        self.assertEqual(sum(t.startswith("Flange part") for t in q["parts"]["list"]), two["parts"])
        self.assertIn("Three-piece skin, 2 printed flanges", str(q["facts"]))
        text = [t["text"] for t in q["steps"]]
        self.assertEqual([t[12] for t in text if t.startswith("Brush piece")], ["1", "2", "3"])
        self.assertEqual(sum("straight back off its keys" in t for t in text), 2)
        self.assertIn("all pieces", next(m for m in q["materials"] if m["what"] == "Liquid latex")["note"])
        self.assertFalse(any("half" in t for t in text), text)
        # the preview, from the same geometry
        o = sv._latex()
        J = sv._pieces_tools({"method": "latex", "mother": "printed", "model": "original", "thickness_mm": T, "clearance_mm": 0.5, "seam": "two_piece", "cards": [], "two": self.TWO,
                              "skin_pieces": None, "cuts": self.CUTS, "pieces": self.PCS, "frame": [[1, 0, 0], [0, 1, 0]], "box": None, "insert": None, "back": None, "settings": self.S,
                              "data": DATA, "spouts": [], "printer": sv._printer(self.S), "measured": None})
        J["bend"] = sv._bend(sv._latex(), self.TWO, self.S)  # as _pieces_look has it, from the model itself
        got = mp.make(o, J, 60000)
        names = [x["name"] for x in got["pieces"]]
        self.assertEqual({n for n in names if n.startswith("FLANGE")}, {p["name"] for p in r["previews"] if p["kind"] in ("flange", "foot", "clip")})
        self.assertEqual(sum(n.startswith("SKIN_HALF") for n in names), 3)
        self.assertEqual(sum(x["role"] == "shell" for x in got["pieces"]), 3)
        self.assertEqual(sum(len(S["keys"]) for S in [J["flange"]] + J["flange"]["more"]), two["keys"])
        vol = lambda k: next(ms._volume(x["obj"]) for x in got["pieces"] if x["name"] == k)  # noqa: E731
        _, parts, skins, _ = sv._two_made(o, self.TWO, self.S)
        for x in skins:
            self.assertAlmostEqual(vol(x["name"]) / ms._volume(x["obj"]), 1, delta=0.04)


class Advice(unittest.TestCase):
    def test_only_where_two_halves_do_not_do(self):
        import measure
        import shapes as sh
        lim = {k: v["value"] for k, v in DATA["limits"].items()}
        lim["gaps_many"] = 2
        data = dict(DATA, limits=dict(DATA["limits"], gaps_many=dict(DATA["limits"]["gaps_many"], value=2)))
        for name, want in (("crossed", "multi_piece"), ("two_gaps", "two_piece")):
            o = crossed() if name == "crossed" else sh.two_gaps()
            m = measure.measure(o, {}, lim)
            S = m["mother"]["seams"]
            x = next(q for q in advisor.advise(m, None, data)["methods"] if q["id"] == "silicone_brush")
            self.assertEqual(x["seam"]["id"], want, (name, S))
            self.assertEqual(S["held"], 0, name)
            text = " ".join(r["text"] for r in x["reasons"])
            self.assertNotIn("thin web first", text)
            self.assertIn("no web, but the flange", text)
            if want == "multi_piece":
                self.assertIn("two halves leave 1 of them locked, because it faces another way", x["seam"]["why"])
                self.assertEqual(x["seam"]["name"], "Three-piece skin")
                self.assertEqual(len(m["places"]["mother"]["seam_lines"]), 2)
            else:
                self.assertFalse(S["more"])


if __name__ == "__main__":
    ok = unittest.main(argv=[sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [] if bpy.app.binary_path else sys.argv[1:]), exit=False).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
