"""Tests for the two-piece brushed skin, on made-up originals: the flange's gap
to the model, keys that mate and part, the way off in the order it is meant to
come off, room for both rubber edges in the mother mold, and what is refused.

    python engine/tests/test_flange.py [Fit|Keys|Mother|Box|Contour|Bodies|Removal|Around|Printer|Refused|Engine|Built|Amounts ...]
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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import bend  # noqa: E402
import flange  # noqa: E402
import mold_shell as ms  # noqa: E402
import moldbox as mb  # noqa: E402
import shapes  # noqa: E402
import seams  # noqa: E402
import skin  # noqa: E402
import split as sp  # noqa: E402
from test_moldbox import dist, shared, solid_of, spread, tree  # noqa: E402
from test_overhang import made as in_bodies, slab  # noqa: E402

DATA = advisor.load_data()
L = mb.limits(DATA)
SET = {"flange_w_mm": 30.0, "flange_t_mm": 3.0, "flange_gap_mm": 0.2, "draft_deg": 2.0}
Y = {"point": (0, 0, 0), "normal": (0, 1, 0)}


def make(o, spec=Y, t=3.2, c=0.5, spouts=(), vol=None, webs=None, **kw):
    P = flange.plan(o, spec, t, c, DATA, dict(SET, **kw), spouts, vol, webs)
    return P, flange.build(o, P)


def into(P, o):
    """A copy of o in the flange's own frame: x along the bench, y up, z to the first half."""
    return mb._copy(o, "t_local", P["F"].inverted() @ o.matrix_world)


def doubled(o, n=3000):
    """The share of a solid's surface with another sheet of it lying right behind: a film, or a wall of no thickness."""
    p, nrm = spread(o, n)
    tr = tree(o)
    return float(np.mean([tr.ray_cast(Vector(a) - Vector(b) * 1e-4, -Vector(b), 0.02)[0] is not None for a, b in zip(p, nrm)]))


def pegs():
    """Two posts on a base, joined at the top: a gap you can see through."""
    return solid_of("posts", ("b", -50, -20, 0, 50, 20, 15), ("b", -45, -12, 14, -20, 12, 90), ("b", 20, -12, 14, 45, 12, 90), ("b", -45, -12, 88, 45, 12, 110))


class Case(unittest.TestCase):
    def solid(self, o, label=""):
        self.assertEqual(ms._open_edges(o.data), 0, f"{label or o.name} is open")
        self.assertGreater(ms._volume(o), 0)
        self.assertLess(doubled(o), 0.004, f"{label or o.name} has a film")


class Fit(Case):
    def check(self, o, spec=Y, gap=0.2, share=0.99, **kw):
        P, parts = make(o, spec, flange_gap_mm=gap, **kw)
        plates = [q for q in parts if q["kind"] == "flange"]
        for q in parts:
            self.solid(q["obj"], q["label"])
        tr = tree(o)
        # nothing of it nearer to the original than the gap
        for q in plates:
            p, _ = spread(q["obj"], 4000)
            self.assertGreater(dist(tr, p).min(), gap - 0.13, q["label"])  # a sharp edge is rounded on a 0.25 mm grid
        # and all along the parting line the face comes right up to it
        a, b = P["M"].segs[:, 0], P["M"].segs[:, 1]
        ln, rng = np.linalg.norm(b - a, axis=1), np.random.default_rng(0)
        i = rng.choice(len(a), 1500, p=ln / ln.sum())
        at = a[i] + (b[i] - a[i]) * rng.random(1500)[:, None]
        at = at[at[:, 1] > P["y0"] + 1]
        w = [P["F"] @ Vector((x, y, 0)) for x, y in at]
        far = np.min([dist(tree(q["obj"]), w) for q in plates], axis=0)
        self.assertGreater(np.mean(far < gap + 0.25), share, f"{np.percentile(far, [50, 99, 100]).round(2)}")
        self.assertAlmostEqual(float(np.median(far)), gap, delta=0.08)
        return P, parts

    def test_round_shape(self):
        P, parts = self.check(shapes.mushroom())
        self.assertEqual([q["kind"] for q in parts], ["flange", "foot", "foot"])
        # the plate itself: its thickness, and how far out it goes
        o = into(P, parts[0]["obj"])
        co, _ = ms._world_tris(o)
        self.assertAlmostEqual(float(co[:, 2].min()), -3.0, places=2)
        self.assertAlmostEqual(float(co[:, 2].max()), P["key"][0], places=2)
        self.assertAlmostEqual(float(co[:, 1].min()), P["y0"], places=2)
        d = [P["M"].at(P["M"].d, x, y, 0) for x, y, z in co if z > -0.01 and P["M"].y0 + 60 < y]
        self.assertAlmostEqual(max(d), 30.0, delta=0.9)

    def test_no_gap_and_a_wide_one(self):
        self.check(solid_of("block", ("b", -30, -20, 0, 30, 20, 70), ("c", 0, 0, 69, 90, 15, 15)), gap=0.0)
        self.check(solid_of("block", ("b", -30, -20, 0, 30, 20, 70), ("c", 0, 0, 69, 90, 15, 15)), gap=1.0)

    def test_a_figure_with_gaps(self):
        P, parts = self.check(shapes.figure(), share=0.97)
        self.assertGreater(sum(q["kind"] == "flange" for q in parts), 2)  # the gaps get parts of their own

    def test_a_gap_beside_a_foot_is_filled(self):
        """The seam misses one foot, so the plane isn't closed in there, but the rubber would run all round the gap."""
        o = shapes.beside_the_foot()
        P, parts = make(o, webs=[{"point": (0, 0, 70), "area": 50.0}])
        M = P["M"]
        lab, _ = sp._label(~M.inside)
        i, j = (int(round((v - g[0]) / M.cell)) for v, g in zip(flange._local(P["F"], (0, 0, 70)), (M.xs, M.ys)))
        self.assertEqual(lab[i, j], lab[0, -1], "the gap opens out beside the foot")
        self.assertLess(M.field(M.reach)[i, j], 0)
        self.assertTrue(P["gaps"][0]["free"])
        for q in parts:
            self.solid(q["obj"], q["label"])

    def test_a_turned_cut(self):
        a = math.radians(33)
        P, _ = self.check(shapes.mushroom(), {"point": (3, 2, 0), "normal": (math.cos(a), math.sin(a), 0)})
        self.assertAlmostEqual(abs(P["normal"].dot(Vector((math.cos(a), math.sin(a), 0)))), 1, places=5)

    def test_it_stands_by_itself(self):
        """The middle of its weight is over the feet, on both sides of the plane."""
        P, parts = make(shapes.mushroom())
        feet = [into(P, q["obj"]) for q in parts if q["kind"] == "foot"]
        self.assertEqual(len(feet), 2)
        f = np.vstack([ms._world_tris(o)[0] for o in feet])
        self.assertAlmostEqual(float(f[:, 1].min()), P["y0"], places=3)
        low = f[f[:, 1] < P["y0"] + 0.1]
        self.assertGreater(low[:, 2].max(), 25)
        self.assertLess(low[:, 2].min(), -25)
        self.assertLess(low[:, 0].min() * low[:, 0].max(), 0)  # one on each side of the model
        for q in feet:  # they hold the plate without cutting into it
            self.assertLess(shared(into(P, parts[0]["obj"]), q), 0.5)
            o = into(P, parts[0]["obj"])
            o.data.transform(Matrix.Translation((0, 0, 0.6)))
            self.assertGreater(shared(o, q), 20)  # it can't tip: 0.6 mm over and it meets the slot


class Keys(Case):
    def test_they_mate_and_part(self):
        for t in (2.0, 12.7):
            o = shapes.mushroom()
            P, parts = make(o, t=t)
            (a, b), extra = flange.halves(o, P)
            h, r, tip = P["key"]
            self.assertGreaterEqual(len(P["keys"]), 4)
            self.assertGreater(extra, 0)
            for q in (a, b):
                self.solid(q["obj"], q["label"])
            A, B = into(P, a["obj"]), into(P, b["obj"])
            ta = tree(A)
            for x, y in P["keys"]:
                # the socket in the first half is the key, and the second half fills it
                for ang in np.linspace(0, 6, 7):
                    p = Vector((x + (r + tip) / 2 * math.cos(ang), y + (r + tip) / 2 * math.sin(ang), h / 2))
                    self.assertLess(ta.find_nearest(p)[3], 0.05)
                    self.assertLess(tree(B).find_nearest(p)[3], 0.05)
                    break
                # rubber as thick over the key as everywhere else
                top = ta.ray_cast(Vector((x, y, h + 0.01)), Vector((0, 0, 1)))
                self.assertAlmostEqual(top[3], t, delta=0.1)
            self.assertLess(shared(B, A), 1.0)
            for step in (0.5, h / 2, h, h + 2):  # drawn apart, nothing catches
                self.assertLess(shared(B, A, (0, 0, -step)), 1.0)
            # a little sideways and they do: that's what lines them up
            self.assertGreater(shared(B, A, (0.6, 0, 0)), 5)

    def test_sized_for_the_skin(self):
        small, big = flange.key_size(1.6, L), flange.key_size(12.7, L)
        self.assertEqual(small[0], L["flange_key_mm"])
        self.assertEqual(big[0], flange.KEY_MOST)
        for h, r, tip in (small, big):
            self.assertGreaterEqual(math.degrees(math.atan2(r - tip, h)), flange.KEY_DRAFT - 0.01)
            self.assertGreater(tip, 1)
        self.assertLessEqual(flange.least_width(12.7, L), SET["flange_w_mm"])

    def test_they_keep_clear(self):
        P, _ = make(shapes.figure())
        t, (h, r, _) = P["t"], P["key"]
        tr = P["tree"]
        for i, (x, y) in enumerate(P["keys"]):
            d = P["M"].at(P["M"].d, x, y, 0)
            self.assertGreaterEqual(d, t + r + 0.5)
            self.assertLessEqual(d, P["W"] - r - flange.KEY_RIM + 0.5)
            self.assertGreater(tr.find_nearest((x, y, h))[3], r)
            for u, v in P["keys"][:i]:
                self.assertGreaterEqual(math.hypot(x - u, y - v), L["flange_key_gap_mm"] - 0.1)
            for ax, at, _, mask in P["lines"]:
                if P["M"].at(mask, x, y, False):
                    self.assertGreater(abs((x if ax == 0 else y) - at), r)


class Mother(Case):
    def test_room_for_both_halves(self):
        for t in (3.2, 9.5):
            o = shapes.mushroom()
            P, _ = make(o, t=t)
            outer, _ = skin.make(o, t + 0.5)
            both = flange.join(outer, P)
            self.solid(both)
            halves, _ = flange.halves(o, P)
            tr, q = tree(both), flange.room(P)

            def inside(v):  # by three rays, as one can slip through an edge
                odd = 0
                for way in ((0.13, 0.31, 0.94), (-0.52, 0.17, 0.84), (0.44, -0.63, 0.64)):
                    way, n, p = Vector(way).normalized(), 0, Vector(v)
                    while (h := tr.ray_cast(p, way))[0] is not None:
                        n, p = n + 1, h[0] + way * 1e-4
                    odd += n % 2
                return odd > 1
            for part in halves:
                p, n = spread(part["obj"], 6000)
                loc = np.array([P["F"].inverted() @ Vector(v) for v in p])
                # signed: how far each spot of the rubber is inside the room, below zero where it's squeezed
                got = np.array([tr.find_nearest(Vector(v))[3] * (1 if inside(v) else -1) for v in p])
                up = loc[:, 1] > P["y0"] + 0.5
                self.assertGreater(got[up].min(), -L["flange_squeeze_mm"] - 0.05)
                flat = up & (np.abs(np.abs(loc[:, 2]) - t) < 0.01)  # the flat of the edge is what gets clamped
                self.assertGreater(flat.sum(), 200)
                self.assertAlmostEqual(float(np.percentile(got[flat], 5)), -L["flange_squeeze_mm"], delta=0.08)
                rest = up & (np.abs(loc[:, 2]) > t + 0.6)  # the skin itself and the bumps over the keys have the clearance
                self.assertGreater(got[rest].min(), 0.2)
            self.assertAlmostEqual(q["half"], t - 0.3)

    def test_a_thin_skin_is_not_squeezed_away(self):
        P, _ = make(shapes.mushroom(), t=0.6)
        self.assertAlmostEqual(flange.room(P)["half"], 0.4)

    def test_the_way_in_stays_open(self):
        """The base, a pour spout across the seam and a vent beside it."""
        o = shapes.mushroom()
        sps = []
        for x, d, kind in ((0, 24, "pour"), (45, 8, "vent")):
            o2, rec = ms.add_spout(o, (x, 0, 158 if x == 0 else 150), (0, 0, 1), d, 25)
            o.data = o2.data
            rec["kind"] = kind
            sps.append(rec)
        P, parts = make(o, spouts=sps)
        outer, _ = skin.make(o, 3.7, sps)
        both = flange.join(outer, P)
        self.solid(both)
        halves, _ = flange.halves(o, P, sps)
        for s in sps:
            top, d = Vector(s["top"]), Vector(s["dir"])
            for q in [both] + [h["obj"] for h in halves] + [p["obj"] for p in parts]:
                tr = tree(q)
                for a in np.linspace(0, 2 * math.pi, 9):
                    p = top + Vector((math.cos(a), math.sin(a), 0)) * s["d"] * 0.45
                    self.assertIsNone(tr.ray_cast(p + d * 0.05, d)[0], f"{q.name} covers the {s['kind']}")
        z0 = float(ms._world_tris(o)[0][:, 2].min())
        self.assertAlmostEqual(float(ms._world_tris(both)[0][:, 2].min()), z0, places=2)
        for q in halves:
            self.assertGreater(float(ms._world_tris(q["obj"])[0][:, 2].min()), z0 - 0.1)
            for x, y in ((0, 5), (0, -5), (8, 3), (-8, -3)):
                h = tree(q["obj"]).ray_cast(Vector((x, y, z0 - 5)), Vector((0, 0, 1)))
                self.assertTrue(h[0] is None or h[0].z > z0 + 100)


class Box(Case):
    """The mother mold carved round a two-piece skin, box and contour."""

    def build(self, style, **kw):
        o = shapes.mushroom()
        P, parts = make(o)
        outer, _ = skin.make(o, 3.7)
        both = flange.join(outer, P)
        n = tuple(P["normal"])
        m = tuple(-v for v in n)
        cuts = [((0, 0, 0), n, [])]
        pieces = [{"id": "a", "hs": [((0, 0, 0), n)], "pull": n, "order": 1}, {"id": "b", "hs": [((0, 0, 0), m)], "pull": m, "order": 1}]
        got, rep = ms.build_shell(both, auto_cut=False, test_slices=False, units="MM", explode_mm=0, cuts=cuts, pieces=pieces, frame=((1, 0, 0), (0, 1, 0)), shell_style=style, **kw)
        return o, P, parts, got, rep

    def check(self, style):
        o, P, parts, got, rep = self.build(style)
        self.assertEqual(len(got), 2)
        for q in got:
            self.solid(q)
        halves, _ = flange.halves(o, P)
        n = P["normal"]
        first, second = sorted(got, key=lambda q: -Vector(ms._world_tris(q)[0].mean(0)).dot(n))
        for shell, half, s in ((first, halves[0], 1), (second, halves[1], -1)):
            # closed on the rubber: only the squeeze overlaps, and it slides on along the pull without catching
            tight = shared(half["obj"], shell)
            self.assertLess(tight, 0.32 * 0.5 * ms._surface(half["obj"].data))
            self.assertGreater(tight, 500)  # it does clamp
            for step in (0.4, 3, 10, 40, 90):
                self.assertLess(shared(shell, half["obj"], tuple(n * s * step)), 1.0, f"{style}, {step} mm off")
        self.assertLess(shared(first, second), 1.0)
        # the flange is still in place when the first half of the mother mold goes on
        for q in parts:
            if q["kind"] == "flange":
                self.assertLess(shared(first, q["obj"]), 1.0)
        # nothing in the pour opening
        for q in got:
            h = tree(q).ray_cast(Vector((0, 3 if q is first else -3, -20)), Vector((0, 0, 1)))
            self.assertTrue(h[0] is None or h[0].z > 100)
        if style == "BOX":
            self.assertGreaterEqual(rep["channel_clearance_mm"], ms.DEFAULTS["wall_mm"] - 0.1)
            self.assertEqual(rep["channels"], 16)

    def test_box(self):
        self.check("BOX")


class Contour(Box):
    def test_box(self):
        self.check("CONTOUR")


class Bodies(Case):
    """An original made of parts pushed into one another, as many scans are: only its outside counts."""

    def test_what_lies_inside_is_no_outline_and_catches_nothing(self):
        def build(bm):  # the upper block stands 14 mm deep in the lower one; long edges, so the surface is made finer for a bent line
            slab(bm, (-30, -25, 0), (30, 25, 50), 25)
            slab(bm, (-14, -14, 36.3), (14, 14, 90), 25)
        o = in_bodies(build)
        for bent in (False, True):
            B = None
            if bent:
                h = np.zeros((40, 40))
                h[24:, 12:20] = 3.0
                B = bend.Bend(Y["point"], Y["normal"], -120, -20, 6, h)
            with ms.bending(B):
                P = flange.plan(o, Y, 3.2, 0.5, DATA, SET, (), None, None, None, B)
            M = P["M"]
            both = (abs(M.X) < 13) & (M.Y > 37.5) & (M.Y < 49)
            self.assertTrue(both.any() and M.inside[both].all())  # where the two lie in one another is inside, not a gap for a flange
            self.assertLess(P["overhang_pct"], 0.8 if bent else 0.05)  # straight blocks: only what the bend itself makes catch

    def test_no_lump_of_skin_is_left_where_the_bodies_meet(self):
        o = in_bodies(lambda bm: (slab(bm, (-30, -25, 0), (30, 25, 50)), slab(bm, (-14, -14, 36.3), (14, 14, 90))))
        for more in ([], [{"point": [0.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0], "side": 1}]):
            P = seams.plan(o, dict(Y, more=more), 3.2, 0.5, DATA, SET) if more else flange.plan(o, Y, 3.2, 0.5, DATA, SET)
            skins, extra = seams.skins(o, P)
            self.assertEqual(len(skins), 2 + len(more))
            for q in skins:
                co = ms._world_tris(q["obj"])[0]
                self.assertFalse(((abs(co[:, :2]) < 14.5).all(1) & (co[:, 2] > 1) & (co[:, 2] < 49.5)).any(), q["label"])
            self.assertGreater(extra, 1000)


class Removal(Case):
    """In the order it is meant to go: feet and clips, then each part of the
    flange, with the original, the first half and its mother mold in place."""

    def check(self, o, spec=Y, **kw):
        P, parts = make(o, spec, **kw)
        halves, _ = flange.halves(o, P)
        stay = [o, halves[0]["obj"]]
        plates = [q for q in parts if q["kind"] == "flange"]
        for q in parts:
            if q["kind"] != "flange":  # slid off from outside, past everything that stands there
                for step in (0, 4, 8, 13, 30):
                    mv = tuple(Vector(q["pull"]) * step)
                    for s in stay + [p["obj"] for p in plates]:
                        self.assertLess(shared(q["obj"], s, mv), 0.6, f"{q['label']} at {step} mm")
        for i, q in enumerate(plates):
            off, d = Vector(q["way"][0]), Vector(q["way"][1]).normalized()
            far = float(max(o.dimensions)) + 60
            path = [off * k for k in (0.25, 0.5, 0.75, 1.0)] + [off + d * k for k in np.linspace(2, far, 14)]
            self.assertLess(off.dot(P["normal"]), -P["key"][0])  # clear of its keys before it goes anywhere else
            for mv in path:
                for s in stay:
                    self.assertLess(shared(q["obj"], s, tuple(mv)), 0.6, f"{q['label']} runs into {s.name} at {tuple(round(v, 1) for v in mv)}")
        return P, plates

    def test_a_round_shape_lets_it_straight_back(self):
        P, plates = self.check(shapes.mushroom())
        self.assertEqual(len(plates), 1)

    def test_the_smaller_side_is_the_one_it_leaves(self):
        """A cut off the middle: behind it the ball gets wider on one side only."""
        o = solid_of("ball", ("o", 0, 0, 40, 60))
        ms._fast_bool(o, mb._cube((-90, -90, 0), (90, 90, 200)), "INTERSECT")
        P, _ = self.check(o, {"point": (0, 22, 0), "normal": (0, 1, 0)})
        self.assertLess(P["normal"].y, 0)  # the big half is brushed first
        self.assertEqual(P["fill_mm"], 0)

    def test_no_rib_is_left_in_a_groove_behind_its_face(self):
        """A groove down both sides, narrower than the flange is thick: what would fill it could not be drawn straight back."""
        o = solid_of("body", ("b", -30, -30, 0, 30, 30, 90))
        for x in (-33, 28):
            ms._fast_bool(o, mb._cube((x, -2.2, 15), (x + 5, -0.8, 80)), "DIFFERENCE")
        P, plates = self.check(o, {"point": (0, 0, 0), "normal": (0, 1, 0)})
        self.assertGreater(P["normal"].y, 0)  # the grooves are on the side the flange stands on

    def test_a_widening_shape_goes_out_to_the_side(self):
        """Something wide stands behind the flange on both sides: it can't go straight back, so it leaves another way."""
        o = solid_of("step", ("b", -30, -30, 0, 30, 30, 90), ("b", -55, -45, 20, 55, -29, 60), ("b", -55, 29, 20, 55, 45, 60))
        P, plates = self.check(o)
        self.assertEqual(P["fill_mm"], 0)
        self.assertTrue(all(abs(Vector(q["way"][1]).dot(P["normal"])) < 0.8 for q in plates))


class Around(Removal):
    """The same on a figure with limbs and gaps."""

    def test_a_round_shape_lets_it_straight_back(self):
        P, plates = self.check(shapes.figure())
        self.assertGreater(len(plates), 3)

    def test_the_smaller_side_is_the_one_it_leaves(self):
        """A gap across the seam comes free; one that runs along it doesn't."""
        o = pegs()
        webs = [{"point": [0, 0, 50], "az": 90, "tilt": 0, "area": 30.0}]
        P, _ = make(o, webs=webs)
        self.assertTrue(P["gaps"][0]["free"])
        self.assertFalse(any("closed gap" in t for t in P["notes"]))
        P, _ = make(o, {"point": (30, 0, 0), "normal": (1, 0, 0)}, webs=webs)
        self.assertFalse(P["gaps"][0]["free"])
        self.assertTrue(any("gap web" in t for t in P["notes"]))

    def test_a_widening_shape_goes_out_to_the_side(self):
        """A web joined across the gap leaves nothing for the seam to free there."""
        import web as gapweb
        o = pegs()
        w = gapweb.find(o)
        self.assertEqual(len(w), 1)
        o2, _ = gapweb.add_web(o, w[0]["point"], w[0]["az"], w[0]["tilt"], 2.0)
        o.data = o2.data
        self.assertEqual(gapweb.find(o), [])
        P, parts = make(o, {"point": (0, 0, 0), "normal": (1, 0, 0)}, webs=[])
        for q in parts:
            self.solid(q["obj"], q["label"])


class Printer(Case):
    def test_every_part_fits(self):
        o, vol = shapes.mushroom(), (130.0, 130.0, 130.0)
        P, parts = make(o, vol=vol)
        plates = [q for q in parts if q["kind"] == "flange"]
        self.assertGreater(len(plates), 2)
        self.assertGreater(sum(q["kind"] == "clip" for q in parts), 1)
        whole, _ = make(o)
        for q in parts:
            self.solid(q["obj"], q["label"])
            co = ms._world_tris(q["obj"])[0] @ flange.lay_down(q).T
            self.assertTrue(sp.fits((*sp._footprint(co, vol=vol), float(np.ptp(co[:, 2]))), vol)[0], q["label"])
            z = co[:, 2] - co[:, 2].min()
            if q["kind"] == "flange":  # on its back, keys up
                self.assertAlmostEqual(z.max(), P["T"] + P["key"][0], delta=0.05)
        # side by side with a hair between them, and nothing missing
        for i, q in enumerate(plates):
            for r in plates[:i]:
                self.assertLess(shared(q["obj"], r["obj"]), 0.01)
        line = [P["F"] @ Vector((x, y, -1.5)) for x, y in zip(P["M"].X[P["region"]], P["M"].Y[P["region"]])][::7]
        inside = np.zeros(len(line), bool)
        for q in plates:
            tr = tree(q["obj"])
            inside |= np.array([(lambda c: (p - c[0]).dot(c[1]) < 0.3)(tr.find_nearest(p)) for p in line])
        self.assertGreater(inside.mean(), 0.99)

    def test_fits_the_printer_however_many_parts(self):
        """The most parts a flange is cut into for a way out never leaves one too big to print."""
        most, flange.MOST_PARTS = flange.MOST_PARTS, 2
        try:
            P = flange.plan(shapes.player(), Y, 3.2, 0.5, DATA, dict(SET), (), (110.0, 110.0, 110.0))
        finally:
            flange.MOST_PARTS = most
        self.assertGreater(len(P["parts"]), 4)
        for q in P["parts"]:
            self.assertTrue(q.fit)
            self.assertIsNotNone(q.way)

    def test_no_slivers(self):
        """A spot that catches either way doesn't have the flange cut into crumbs round it."""
        o = shapes.player()
        b = np.array([o.matrix_world @ Vector(c) for c in o.bound_box])
        for az in (90, 45, 0):
            a = math.radians(az)
            P = flange.plan(o, {"point": tuple((b.min(0) + b.max(0)) / 2), "normal": (math.cos(a), math.sin(a), 0)}, 3.2, 0.5, DATA, dict(SET))
            self.assertLessEqual(len(P["parts"]), 9, az)
            self.assertLess(sum(q.drop.sum() for q in P["parts"]), 0.1 * P["region"].sum(), az)
            for q in P["parts"]:
                self.assertGreater(q.mask.sum() * P["M"].cell ** 2, 1000, az)

    def test_a_clip_holds_a_joint(self):
        P, parts = make(shapes.mushroom(), vol=(130.0, 130.0, 130.0))
        plates = [q["obj"] for q in parts if q["kind"] == "flange"]
        for q in parts:
            if q["kind"] != "clip":
                continue
            grown = mb._copy(q["obj"], "t_clip", Matrix.Translation(P["normal"] * 0.5))
            self.assertEqual(sum(shared(o, grown) > 2 for o in plates), 2, "a clip has hold of two parts")
            self.assertLess(sum(shared(o, q["obj"]) for o in plates), 0.5)

    def test_thickness_and_width(self):
        P, parts = make(shapes.mushroom(), flange_t_mm=5.0, flange_w_mm=45.0, vol=(400.0, 400.0, 400.0))
        o = into(P, parts[0]["obj"])
        co, _ = ms._world_tris(o)
        self.assertAlmostEqual(float(co[:, 2].min()), -5, places=2)
        self.assertGreater(float(np.ptp(co[:, 0])), 139 + 2 * 45 - 3)


class Refused(Case):
    def no(self, words, o=None, spec=Y, **kw):
        with self.assertRaises(RuntimeError) as e:
            make(o or shapes.dome(), spec, **kw)
        self.assertIn(words, str(e.exception))

    def test_cuts_that_cannot_be_used(self):
        self.no("level", spec={"point": (0, 0, 40), "normal": (0, 0, 1)})
        self.no("leans 20", spec={"point": (0, 0, 40), "normal": (0, math.cos(math.radians(20)), math.sin(math.radians(20)))})
        self.no("misses", spec={"point": (0, 300, 0), "normal": (0, 1, 0)})
        self.no("reach the base", shapes.mushroom(), {"point": (0, 40, 0), "normal": (0, 1, 0)})

    def test_too_narrow_for_keys(self):
        self.no("too narrow for keys", t=12.7, flange_w_mm=20.0)

    def test_an_open_mesh(self):
        o = shapes.dome()
        import bmesh
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bmesh.ops.delete(bm, geom=bm.faces[:3], context="FACES")
        bm.to_mesh(o.data)
        bm.free()
        self.no("Repair mesh", o)

    def test_no_way_off(self):
        """A plate all round, close behind the seam on both sides, with the neck in between."""
        o = solid_of("trapped", ("b", -20, -20, 0, 20, 20, 60), ("b", -70, -20, 0, 70, -8, 60), ("b", -70, 8, 0, 70, 20, 60), ("b", -70, -20, 58, 70, 20, 75),
                     ("b", -70, -20, 0, -62, 20, 60), ("b", 62, -20, 0, 70, 20, 60))
        self.no("could not be taken off", o)


class Amounts(unittest.TestCase):
    """The rubber with both edges, and the concrete with a silicone insert in it."""

    def test_edges_add_their_own_rubber(self):
        m = {"skin_mm2": 1e5, "size": 200, "dims": [200, 200, 200]}
        for k in advisor.BRUSHED:
            a, b = advisor.planned_amount(k, m, DATA, 3.0), advisor.planned_amount(k, m, DATA, 3.0, 1.5e5)
            self.assertAlmostEqual(b["l"] / a["l"], 1.5, places=2)
            self.assertAlmostEqual(b["skin_kg"] / a["skin_kg"], 1.5, places=2)

    def test_the_extra_is_what_the_edges_measure(self):
        o = solid_of("post", ("b", -30, -30, 0, 30, 30, 100))
        P, _ = make(o, t=4.0)
        halves, extra = flange.halves(o, P)
        h, r, tip = P["key"]
        # both edges: 26 mm of the 30 stand clear of a 4 mm skin, up both sides and over the top with round corners
        flat = (2 * 100 * 26 + 60 * 26 + math.pi * (30 ** 2 - 4 ** 2) / 2) * 8
        self.assertAlmostEqual(extra / flat, 1, delta=0.12)
        self.assertGreater(extra, flat)  # the keys add a little

    def test_the_insert_is_not_concrete(self):
        import insert as ins
        s = ins.spec_from({"shape": "square", "w": 60, "h": 80, "wall": 3, "round": 0, "taper": 0})
        self.assertAlmostEqual(ins.displaced_mm3(s), 60 * 60 * 80, delta=1)
        o = ins.make_silicone(s, (0, 0, 0, 200, 200, 200))
        self.assertAlmostEqual(ms._volume(o) / 1000, ins.silicone_ml(s), delta=2)
        t = ins.spec_from({"shape": "round", "w": 60, "h": 80, "wall": 3, "taper": 5})
        r1, r2 = 30, 30 - 80 * math.tan(math.radians(5))
        self.assertAlmostEqual(ins.displaced_mm3(t) / (math.pi * 80 / 3 * (r1 * r1 + r1 * r2 + r2 * r2)), 1, delta=0.005)

    def test_advice_and_cast_weight(self):
        from test_results import shape
        m = shape(size=300)
        a, b = advisor.advise(m), advisor.advise(m, insert_mm3=1e6)
        self.assertAlmostEqual(a["cast_kg"] - b["cast_kg"], advisor.cast_kg(1e6, "concrete", DATA), delta=0.011)
        self.assertEqual(b["cast_full_kg"], a["cast_kg"])
        self.assertEqual([x["score"] for x in a["methods"]], [x["score"] for x in b["methods"]])

    def test_support(self):
        s = advisor._support("latex", "two_piece", "printed")
        self.assertEqual(s["builds"], "yes")
        self.assertNotIn("cannot", s["text"])
        self.assertIn("two", advisor._links("latex", "two_piece", {"gaps_cm2": [], "air_pockets": 0}, s))
        self.assertNotIn("two", advisor._links("latex", "glove", {"gaps_cm2": [], "air_pockets": 0}, s))
        for k, v in DATA["limits"].items():
            if k.startswith("flange_"):
                self.assertEqual(v["basis"], "judgment")


class _App(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp(prefix="flange_")
        os.environ["HOME"] = os.environ["USERPROFILE"] = cls.home
        os.makedirs(os.path.join(cls.home, "Documents"))
        import server
        cls.sv = server
        o = solid_of("post", ("c", 0, 0, 0, 60, 24, 20), ("c", 0, 0, 59, 90, 34, 34))
        cls.stl = os.path.join(cls.home, "post.stl")
        ms._write_stl(cls.stl, *ms._world_tris(o))

    N, TWO = [0, 1, 0], {"point": [0, 0.7, 0], "normal": [0, 1, 0]}
    CUTS = [{"id": 1, "point": [0, 0.7, 0], "normal": [0, 1, 0], "scope": []}]
    PCS = [{"id": "0.1p", "hs": [[[0, 0.7, 0], [0, 1, 0]]], "pull": [0, 1, 0], "order": 1}, {"id": "0.1n", "hs": [[[0, 0.7, 0], [0, -1, 0]]], "pull": [0, -1, 0], "order": 1}]
    FR = [[1, 0, 0], [0, 1, 0]]

    def load(self, name, original=True):
        with open(self.stl, "rb") as f:
            self.sv.job_load(f.read(), name + ".stl")
        if original:
            self.sv.job_prep("skin", {"model": "original", "material": "latex", "thickness_mm": 3.2})
        return self.sv

    def files(self):
        return set(os.listdir(self.sv.STATE["folder"]))


class Engine(_App):
    def test_preview(self):
        sv = self.load("Look")
        r = sv.job_two_preview(self.TWO)
        kinds = [p["kind"] for p in r["previews"]]
        self.assertEqual((kinds.count("flange"), kinds.count("half")), (r["parts"], 2))
        for p in r["previews"]:
            self.assertTrue(os.path.isfile(os.path.join(sv.PREVIEW_DIR, p["name"] + ".stl")))
        self.assertGreater(r["amount"]["l"], r["edges"]["l"])
        self.assertEqual(r["too_big"], [])
        self.assertEqual([o.name for o in bpy.data.objects if o.name.startswith(("FLANGE", "SKIN_HALF", "ms_tmp"))], [])
        # the box grows by the edges, and only with them
        a, b = sv._measure_box(sv._latex(), self.CUTS, sv.load_settings(), self.FR), sv._measure_box(sv._latex(), self.CUTS, sv.load_settings(), self.FR, two=self.TWO)
        wide = lambda x: x["box_frame"][3] - x["box_frame"][0]  # noqa: E731
        self.assertAlmostEqual(wide(b) - wide(a), 2 * (30 + 0.5 + 1 - 3.7), delta=0.8)

    def test_a_finished_skin_is_turned_away(self):
        sv = self.load("Finished", original=False)
        with self.assertRaises(RuntimeError) as e:
            sv.job_two_preview(self.TWO)
        self.assertIn("Original", str(e.exception))

    def test_save_and_send(self):
        from unittest import mock
        sv, queued = self.load("Send"), []
        with self.assertRaises(RuntimeError):
            sv.job_send_flange(sv.load_settings())
        r = sv.job_two_save(self.TWO)
        self.assertEqual(r["open_parts"], [])
        self.assertLessEqual(set(r["files"]), self.files())
        self.assertIn("Send - flange.3mf", r["files"])
        for f in r["files"]:
            if f.endswith(".stl"):
                bpy.ops.wm.stl_import(filepath=os.path.join(r["folder"], f))
                o = bpy.context.selected_objects[0]
                self.assertAlmostEqual(min(v.co.z for v in o.data.vertices), 0, places=3)
                self.assertEqual(ms._welded_open_edges(o.data), 0, f)
                ms._remove(o)
        rows = [{"id": 1, "name": "One", "model": "A2L", "state": "free", "queued": 0}]
        with mock.patch.object(sv.gw, "printers", lambda *a: rows), mock.patch.object(sv, "_slicer_for", lambda s: ("studio", mock.Mock())), \
                mock.patch.object(sv.bambu, "bed_of", lambda m: (330.0, 320.0, 325.0)), mock.patch.object(sv.bambu, "slice_plate", lambda *a, **k: None), \
                mock.patch.object(sv.gw, "queue_file", lambda u, t, i, f, title: queued.append(title) or {"id": 1, "ready": True}):
            out = sv.job_send_flange(sv.load_settings())["send"]
        self.assertEqual(sum(len(p["parts"]) for p in out["prints"]), len(r["files"]) - 1)
        self.assertTrue(queued and all("flange" in t for t in queued))

    def test_concrete_around_the_insert(self):
        import insert as ins
        sv = self.load("Insert")
        spec = {"shape": "round", "w": 30, "h": 50, "wall": 3, "least": 5}
        full, less = sv.job_advise(), sv.job_advise(insert=spec)
        self.assertAlmostEqual(full["cast_kg"] - less["cast_kg"], advisor.cast_kg(ins.displaced_mm3(ins.spec_from(spec)), "concrete", DATA), delta=0.011)
        args = {"cuts": self.CUTS, "pieces": self.PCS, "frame": self.FR, "insert": spec, "two_piece": None}
        s = sv.SHEETS[sv.job_sheet({"method": "latex", "shell": args})["id"]]["sheets"]
        for q in s:
            mat = next(m for m in q["materials"] if m["what"] == "Concrete")
            kg = float(mat["amount"][0]["v"].split("{kg:")[1].split("}")[0])
            self.assertAlmostEqual(kg, less["cast_kg"] if q["mother"]["id"] == "printed" else full["cast_kg"], delta=0.011)
            self.assertNotIn("takes up part", mat["note"])
            self.assertTrue(any(f"{{kg:{kg:.4f}}}" in t["text"] for t in q["steps"]))


class Built(_App):
    def test_build_reopen_and_out_of_date(self):
        sv = self.load("Whole")
        s = dict(sv.load_settings(), test_slice_whole=False)
        r = sv.job_build(self.CUTS, s, self.PCS, self.FR, two_piece=self.TWO)
        self.assertEqual((r["pieces"], r["open_pieces"]), (2, []))
        self.assertGreater(r["two_piece"]["keys"], 3)
        self.assertFalse(any("catch on the rubber edge" in t for t in r["two_piece"]["notes"]))
        kinds = {p["kind"] for p in r["previews"]}
        self.assertLessEqual({"flange", "foot", "half", "piece"}, kinds)
        on = {it["name"] for pl in r["plates"] for it in pl["items"]}
        self.assertEqual(on, {p["name"] for p in r["previews"] if p["kind"] in ("flange", "foot", "clip", "piece")})
        self.assertTrue(any("flange foot" in f["name"] for f in r["files"]))
        self.assertIn("Flange part 1", [p[1] for p in sv._print_parts(sv.STATE["folder"])])
        sv.keep_build("Whole", sv.STATE["folder"], r, sv.PREVIEW_DIR)
        args = {"cuts": self.CUTS, "pieces": self.PCS, "frame": self.FR, "insert": None, "two_piece": self.TWO}
        sv.save_settings(s)

        def shell(**kw):
            return sv.SHEETS[sv.job_sheet({"method": "latex", "shell": dict(args, **kw)})["id"]]["sheets"][0]
        q = shell()
        self.assertEqual(q["parts"]["standing"]["state"], "current", q["parts"]["standing"])
        self.assertIn("Flange foot 1", q["parts"]["list"])
        text = " ".join(t["text"] for t in q["steps"])
        self.assertIn("release agent on the bare rubber edge", text)
        self.assertNotIn("by hand", text)
        brush = [i for i, t in enumerate(q["steps"]) if t["text"].startswith("Brush")]
        flange_off = next(i for i, t in enumerate(q["steps"]) if t["text"].startswith("Draw the flange"))
        self.assertTrue(brush[0] < flange_off < brush[1])
        rub = next(m for m in q["materials"] if m["what"] == "Liquid latex")
        self.assertIn("The flanges take", rub["note"])
        self.assertIn("two-piece skin", shell(two_piece=None)["parts"]["standing"]["text"])
        self.assertIn("two-piece skin", shell(two_piece={"point": [0, 2, 0], "normal": [0, 1, 0]})["parts"]["standing"]["text"])
        # the scan opened again: the build, its flange and the parts to send are still there
        back = sv.job_load_recent("Whole")
        self.assertEqual(back["last_build"]["two_piece"]["parts"], r["two_piece"]["parts"])
        self.assertEqual(shell()["parts"]["standing"]["state"], "current")
        for k, v in (("flange_w_mm", 34.0), ("flange_t_mm", 4.0), ("flange_gap_mm", 0.5)):
            sv.save_settings(dict(s, **{k: v}))
            self.assertIn("settings", shell()["parts"]["standing"]["text"], k)
        sv.save_settings(s)
        sv.advisor_limits({"limits": {"flange_squeeze_mm": 0.5}})
        self.assertIn("two-piece skin", shell()["parts"]["standing"]["text"])
        sv.advisor_limits({"reset": True})
        # an ordinary shell afterwards leaves the flange's own files alone and doesn't list them
        plain = sv.job_build(self.CUTS, s, self.PCS, self.FR)
        self.assertFalse(any("flange" in f["name"] for f in plain["files"]))
        self.assertIsNone(plain["two_piece"])
        self.assertTrue(any("flange" in f for f in self.files()))

    def test_a_piece_that_catches_on_the_edge_is_named(self):
        sv = self.load("Catch")
        latex, s, q = sv._latex(), sv.load_settings(), [0, 0, 30]
        both, _, _ = sv._two_outer(latex, self.TWO, s)
        plain, _ = sv._outer(latex)
        n, top, low = [0, 1, 0], [q, [0, 0, 1]], [q, [0, 0, -1]]
        front = [self.TWO["point"], n]
        pieces = lambda a, b: [{"hs": [front, top], "pull": a}, {"hs": [front, low], "pull": b}, {"hs": [[self.TWO["point"], [0, -1, 0]]], "pull": [0, -1, 0]}]  # noqa: E731
        caught = lambda ps: [k for k, h in enumerate(ms.held_pieces(both, ps, None, plain), 1) if h and h["behind"] != "model"]  # noqa: E731
        self.assertEqual(caught(pieces(n, n)), [])
        self.assertEqual(caught(pieces([0, 1, 0], [0, 0.2, -1])), [2])  # down across its keys
        self.assertEqual(caught(pieces([0, -0.3, 1], n)), [1])  # up and back over its own edge
        # and the Cuts tab, which asks with the parting cut, hears the same
        self.assertEqual([h and h["behind"] for h in sv.job_held(pieces([0, -0.3, 1], n), self.TWO)["held"]], [h and h["behind"] for h in ms.held_pieces(both, pieces([0, -0.3, 1], n), None, plain)])
        self.assertTrue(os.path.isfile(os.path.join(sv.PREVIEW_DIR, os.path.basename(sv.job_edges(self.TWO)["url"]))))
        self.assertIn("leans", sv.job_edges({"point": self.TWO["point"], "normal": [0, 1, 0.2]})["why"])

    def test_layouts_keep_the_choice(self):
        sv = self.load("Layout")
        two = {"on": True, "cut": 1}
        sv.layouts_op({"op": "auto", "layout": {"cuts": self.CUTS, "two": two}})
        self.assertEqual(json.loads(json.dumps(sv.job_load_recent("Layout")["layouts"]["auto"]["two"])), two)

    def test_the_parting_cut_has_to_be_there(self):
        sv = self.load("Gone")
        s = sv.load_settings()
        for cuts in ([dict(self.CUTS[0], point=[0, 5, 0])], [dict(self.CUTS[0], scope=[[[0, 0, 0], [1, 0, 0]]])]):
            with self.assertRaises(RuntimeError) as e:
                sv.job_build(cuts, s, self.PCS, self.FR, two_piece=self.TWO)
            self.assertIn("parting cut", str(e.exception))


GROUPS = ("Fit", "Keys", "Mother", "Box", "Contour", "Removal", "Around", "Printer", "Refused", "Amounts", "Bodies", "Engine", "Built")
if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if a.split(".")[0] in GROUPS] or None
    ok = unittest.main(argv=[sys.argv[0]] + (names or []), exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
