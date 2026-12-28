"""Tests for a parting line that follows the shape (bend.py), on made-up
originals with a place a flat cut should not cross: fine detail, the flat side
of a thin part, and a closed gap beside the cut.

    python engine/tests/test_bend.py [Found|Surface|Parts|Shell|Hand ...]
(the groups don't depend on each other, so they can run side by side)
"""
import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import functools
import json
import math
import os
import pathlib
import shutil
import subprocess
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
import keepoff  # noqa: E402
import mold_shell as ms  # noqa: E402
import moldbox as mb  # noqa: E402
import plaster  # noqa: E402
import shapes  # noqa: E402
import skin  # noqa: E402
import web  # noqa: E402
from test_moldbox import dist, spread, tree  # noqa: E402

DATA = advisor.load_data()
L = mb.limits(DATA)
SET = {"flange_w_mm": 30.0, "flange_t_mm": 3.0, "flange_gap_mm": 0.2, "draft_deg": 2.0}
FLAT = {"point": (0.0, 0.0, 0.0), "normal": (0.0, 1.0, 0.0)}
T, C = 3.2, 0.5


def _egg(bm):
    shapes.rod(bm, (0, 0, -10), (0, 0, 60), 31, 26, 64)
    shapes.ball(bm, (0, 0, 95), 45, (1, 1, 1.2))


def rough():
    """An egg on a stem, with fine bumps right where the flat cut comes up one side."""
    bm = bmesh.new()
    _egg(bm)
    for k in range(9):
        for j in range(-2, 3):
            a, b = math.radians(-32 + 8 * k), math.radians(8 * j + 4 * (k % 2))
            shapes.ball(bm, (45 * math.cos(a) * math.cos(b), 45 * math.cos(a) * math.sin(b), 95 + 54 * math.sin(a)), 2.2, sub=2)
    return shapes._finish("rough", bm, 1.0)


def fin():
    """A thin disk on the egg's side, leaning so the flat cut runs across its flat side."""
    bm = bmesh.new()
    _egg(bm)
    q = Vector((0.35, 1, 0)).normalized()
    shapes.rod(bm, Vector((62, 0, 95)) - 3 * q, Vector((62, 0, 95)) + 3 * q, 30, 30, 64)
    return shapes._finish("fin", bm, 1.2)


def handle():
    """A loop on the egg's side, clear of the flat cut and open upward: the flat cut goes past its gap."""
    bm = bmesh.new()
    _egg(bm)
    a, b, x = 7, 45, 88
    for p, q in (((20, a, 95), (x, a, 95)), ((x, a, 95), (x, b, 95)), ((x, b, 95), (0, b, 95))):
        shapes.rod(bm, p, q, 5.5, 5.5, 24)
    for y in (a, b):
        shapes.ball(bm, (x, y, 95), 5.5, sub=3)
    shapes.ball(bm, (0, 42, 95), 10, sub=3)
    return shapes._finish("handle", bm, 1.3)


@functools.lru_cache(None)
def found(name):
    """(the original, its parting surface)"""
    o = {"rough": rough, "fin": fin, "handle": handle, "mushroom": shapes.mushroom, "figure": shapes.figure}[name]()
    B = bend.find(*ms._world_tris(o), FLAT["point"], FLAT["normal"], web.find(o), L, SET["flange_w_mm"], (12.0, 60.0))
    return o, B


@functools.lru_cache(None)
def made(name):
    """(the plan, the printed parts, both halves of the skin)"""
    o, B = found(name)
    P = flange.plan(o, FLAT, T, C, DATA, SET, (), None, None, None, B)
    return P, flange.build(o, P), flange.halves(o, P)[0]


def sunk(a, b, off=(0, 0, 0), n=2500):
    """How deep the surface of solid a, moved by off, reaches into solid b, mm."""
    t, worst = tree(b), 0.0
    for x in spread(a, n)[0] + np.array(off):
        v = Vector(x)
        h = t.find_nearest(v)
        if h[3] <= worst or h[1].dot(v - h[0]) >= 0:
            continue
        odd = 0
        for d in ((.31, .57, .76), (-.4, .2, .9), (.7, -.6, .35)):
            d, y, k = Vector(d).normalized(), v, 0
            while (g := t.ray_cast(y, d))[0] is not None:
                k, y = k + 1, g[0] + d * 1e-4
            odd += k % 2
        if odd >= 2:
            worst = h[3]
    return worst


class Found(unittest.TestCase):
    def test_it_goes_round_fine_detail(self):
        R = found("rough")[1].report
        self.assertTrue(R["worth"], R)
        self.assertIn("detail", R["why"])
        self.assertLess(R["detail_mm"][1], 0.6 * R["detail_mm"][0])
        self.assertIn("fine detail instead of", advisor.line_words(R))

    def test_it_goes_round_the_side_of_a_thin_part(self):
        R = found("fin")[1].report
        self.assertTrue(R["worth"], R)
        self.assertIn("thin", R["why"])
        self.assertLess(R["thin_mm"][1], 0.4 * R["thin_mm"][0])

    def test_it_runs_through_a_gap_beside_the_cut(self):
        o, B = found("handle")
        self.assertEqual(B.report["gaps"], [0, 1])
        self.assertTrue(B.report["worth"])
        self.assertIn("1 closed gap the flat cut misses", advisor.line_words(B.report))

    def test_a_shape_with_nothing_to_avoid_keeps_the_flat_cut(self):
        B = found("mushroom")[1]
        self.assertFalse(B.report["worth"])
        self.assertLess(B.most(), 0.5)
        self.assertIn("flat cut stays", advisor.line_words(B.report))


class Surface(unittest.TestCase):
    def test_no_steeper_than_allowed_and_flat_at_the_bench(self):
        for name in ("rough", "fin", "handle", "figure"):
            B = found(name)[1]
            for ax in (0, 1):
                self.assertLessEqual(float(np.abs(np.diff(B.h, axis=ax)).max()) / B.step, bend.MOST_SLOPE + 1e-6, name)
            self.assertLessEqual(B.most(), bend.MOST_OFF)
            self.assertLess(float(np.abs(B.at(np.linspace(-90, 90, 50), np.full(50, 2.0))).max()), 1e-9, name)

    def test_its_two_sides_share_one_surface(self):
        B = found("handle")[1]
        lo, hi = np.array([-120.0, -80, 0]), np.array([120.0, 80, 180])
        a, b = (B.half(lo, hi, s) for s in (1, -1))
        for o in (a, b):
            self.assertEqual(ms._open_edges(o.data), 0)
            self.assertGreater(ms._volume(o), 0)
        self.assertLess(float(np.abs(B.side(np.array([v.co[:] for v in a.data.vertices]))).min()), 1e-4)
        with ms.bending(B):
            q = [ms._region([(FLAT["point"], n)], lo, hi) for n in ((0, 1, 0), (0, -1, 0))]
            self.assertAlmostEqual(sum(ms._volume(o) for o in q) / float(np.prod(hi - lo)), 1.0, places=4)
            pts = spread(q[0], 2000)[0]
            self.assertGreater(float(ms.past_cut(pts, *map(np.array, FLAT.values())).min()), -0.02)
        self.assertIsNone(ms.bent(*FLAT.values()))  # only while it is in use


class Parts(unittest.TestCase):
    def check(self, name):
        o, B = found(name)
        P, parts, both = made(name)
        t = tree(o)
        plates = [q for q in parts if q["kind"] == "flange"]
        self.assertTrue(plates and P["keys"])
        self.assertTrue(any(q["kind"] == "foot" for q in parts))  # it stays flat where they hold it
        for q in parts + both:
            self.assertEqual(ms._open_edges(q["obj"].data), 0, q["label"])
            self.assertLess(sunk(q["obj"], o), 0.06, q["label"])
        for q in plates:
            self.assertGreater(dist(t, spread(q["obj"], 3000)[0]).min(), SET["flange_gap_mm"] - 0.13)
        # the flange's face comes right up to the original all along the bent line
        seam = np.array([p for c in ms_lines(o, B) for p in c])
        seam = seam[seam[:, 2] > 3]
        far = np.min([dist(tree(q["obj"]), seam) for q in plates], axis=0)
        self.assertGreater(np.mean(far < SET["flange_gap_mm"] + 0.35), 0.88, np.percentile(far, [50, 90, 99]).round(2))
        self.assertLess(far.max(), max(SET["flange_gap_mm"] + 0.8, P["fill_mm"] + 0.8))  # the rest is what the note says to fill with clay
        # nothing lies in anything else
        for i, a in enumerate(parts):
            for b in parts[i + 1:]:
                self.assertLess(max(sunk(a["obj"], b["obj"], n=900), sunk(b["obj"], a["obj"], n=900)), 0.06, (a["label"], b["label"]))
        self.assertLess(max(sunk(both[0]["obj"], both[1]["obj"]), sunk(both[1]["obj"], both[0]["obj"])), 0.08)
        for q in plates:
            self.assertLess(max(sunk(q["obj"], both[0]["obj"]), sunk(both[0]["obj"], q["obj"])), 0.08)
        # and the flange comes off the first half, straight back and away
        for q in plates:
            a, d = (np.array(v) for v in q["way"])
            for off in [a * f for f in (0.05, 0.3, 1)] + [a + d / np.linalg.norm(d) * s for s in (10, 40, 120)]:
                self.assertLess(max(sunk(q["obj"], both[0]["obj"], off, 1200), sunk(q["obj"], o, off, 1200)), 0.2, (q["label"], off.round(1)))
        return P, parts, both

    def test_round_detail(self):
        self.check("rough")

    def test_round_a_thin_part(self):
        self.check("fin")

    def test_through_a_gap(self):
        P, _, both = self.check("handle")
        self.assertTrue(all(g["free"] for g in P["gaps"] or []))
        n = np.array(P["normal"])
        for q, s in zip(both, (1, -1)):  # each half of the rubber comes off its own way without passing through the handle
            for d in (4, 12):
                self.assertLess(sunk(q["obj"], both[1 if s > 0 else 0]["obj"], n * s * d), 0.1)

    def test_the_mother_mold_goes_round_both_edges(self):
        o, B = found("handle")
        P = made("handle")[0]
        outer = skin.make(o, T + C)[0]
        j = flange.join(outer, P)
        self.assertEqual(ms._open_edges(j.data), 0)
        for q in made("handle")[2]:
            t, out = tree(j), []
            for x in spread(q["obj"], 2000)[0]:
                h = t.find_nearest(Vector(x))
                out.append((Vector(x) - h[0]).dot(h[1]))
            self.assertLess(np.percentile(out, 99.8), L["flange_squeeze_mm"] + 0.2)  # nothing sticks out but the squeeze on the edges (and a hair in a crease, as with a flat cut)


def ms_lines(o, B):
    """The bent parting line on the original."""
    import measure
    with ms.bending(B):
        return [np.array(q) for q in measure._cut_lines(*ms._world_tris(o), [{"id": 1, "parent": None, **{k: list(v) for k, v in FLAT.items()}}])[0]["lines"]]


class Shell(unittest.TestCase):
    """A whole build with the parting line following the shape, through the server."""

    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp(prefix="bend_")
        os.environ["HOME"] = os.environ["USERPROFILE"] = cls.home
        os.makedirs(os.path.join(cls.home, "Documents"))
        import server
        cls.sv = server
        path = os.path.join(cls.home, "a.stl")
        ms._write_stl(path, *ms._world_tris(handle()))
        with open(path, "rb") as f:
            server.job_load(f.read(), "handle.stl")
        server.job_prep("skin", {"model": "original", "material": "latex", "thickness_mm": T})

    TWO = {"point": [0.0, 0.0, 0.0], "normal": [0.0, 1.0, 0.0], "line": "shape"}
    PCS = [{"id": "0.1p", "hs": [[[0, 0, 0], [0, 1, 0]]], "pull": [0, 1, 0], "order": 1}, {"id": "0.1n", "hs": [[[0, 0, 0], [0, -1, 0]]], "pull": [0, -1, 0], "order": 1}]

    def test_the_shell_parts_along_the_same_line_and_comes_off(self):
        sv = self.sv
        s = dict(sv.load_settings(), test_slice_whole=False, split_big_pieces=False)
        r = sv.job_build([{"id": 1, "point": [0, 0, 0], "normal": [0, 1, 0], "scope": []}], s, self.PCS, [[1, 0, 0], [0, 1, 0]], two_piece=self.TWO)
        self.assertEqual((r["pieces"], r["open_pieces"]), (2, []))
        self.assertTrue(r["two_piece"]["line"]["worth"])
        json.dumps(r)  # it goes to the screen
        self.assertEqual(ms._BENDS, [])
        shells = {round(o["pull_direction"][1]): o for o in ms._pieces()}
        B = sv._bend(sv._latex(), self.TWO, s)
        for way, o in shells.items():
            self.assertGreater(float(B.side(spread(o, 4000)[0], way).min()), -0.05)
        self.assertLess(max(sunk(shells[1], shells[-1]), sunk(shells[-1], shells[1])), 0.06)
        with ms.bending(B):
            held = sv.job_held(self.PCS, self.TWO)["held"]
        roomy = {q["piece"] for q in r["room"]}
        outer = sv._two_outer(sv._latex(), self.TWO, s)[0]
        for k, way in ((1, 1), (2, -1)):
            self.assertEqual(held[k - 1] is not None, k in roomy)
            if k not in roomy:
                for d in (2, 8, 30):
                    self.assertLess(sunk(shells[way], outer, (0, way * d, 0)), ms.FLEX_MM + 0.3)

    def test_the_strips_of_a_contour_shell_follow_it(self):
        sv = self.sv
        s = dict(sv.load_settings(), test_slice_whole=False, split_big_pieces=False, shell_style="CONTOUR", flange_w_mm=15.0)
        # a place marked on the side where the flat cut comes down, so the line bends right out through the strips
        h = tree(sv._latex()).ray_cast(Vector((-300, 0, 95)), Vector((1, 0, 0)))
        sv.STATE["keep_off"] = keepoff.moved([{"id": 1, "discs": [[*h[0], *h[1], 22.0]]}], sv.STATE["frame"].inverted())
        self.addCleanup(sv.STATE.__setitem__, "keep_off", [])
        r = sv.job_build([{"id": 1, "point": [0, 0, 0], "normal": [0, 1, 0], "scope": []}], s, self.PCS, [[1, 0, 0], [0, 1, 0]], two_piece=self.TWO)
        self.assertEqual((r["pieces"], r["open_pieces"]), (2, []))
        shells = {round(o["pull_direction"][1]): o for o in ms._pieces()}
        B = sv._bend(sv._latex(), self.TWO, s)
        self.assertGreater(r["notches"], 0)
        W = s["strip_w_mm"]
        outer = tree(sv._two_outer(sv._latex(), self.TWO, s)[0])
        for way, o in shells.items():
            self.assertGreater(float(B.side(spread(o, 12000)[0], way).min()), -0.05)
        # all along the bent surface, past the shell's own wall, there is a strip on both sides of it, and nothing past its width
        X, Y = np.meshgrid(np.arange(-110, 110, 3.0), np.arange(40, 150, 3.0))
        n, on = B.R[2], np.stack([X.ravel(), Y.ravel(), B.at(X.ravel(), Y.ravel())], 1) @ B.R + B.R[2] * B.d
        far = np.array([outer.find_nearest(Vector(q))[3] for q in on])
        out = np.array([plaster._inside(outer, q) for q in on])
        strip, past = on[~out & (far > s["contour_mm"] + 1.5) & (far < s["contour_mm"] + W - 1.5)], on[~out & (far > s["contour_mm"] + W + 1.5)]
        self.assertGreater(len(strip), 50)
        self.assertGreater(np.abs(strip @ n - B.d).max(), 3)  # it does leave the flat cut
        trees = {w: tree(o) for w, o in shells.items()}
        there = lambda pts, w: np.mean([plaster._inside(trees[w], q + n * w * 1.5) for q in pts])  # noqa: E731
        for w in (1, -1):
            self.assertGreater(there(strip, w), 0.93)  # all but the notches for the cords
            self.assertLess(there(past, w), 0.02)
        self.assertLess(max(sunk(shells[1], shells[-1]), sunk(shells[-1], shells[1])), 0.06)

    def test_curved_parts_go_on_plates_of_their_own_with_supports(self):
        from unittest import mock
        sv, sliced = self.sv, []
        r = sv.job_two_save(self.TWO)
        self.assertTrue(any("with supports" in t for t in r["info"]["notes"]), r["info"]["notes"])
        self.assertFalse(any("with supports" in t for t in sv.job_two_save(dict(self.TWO, line="flat"))["info"]["notes"]))
        sv.job_two_save(self.TWO)
        rows = [{"id": 1, "name": "One", "model": "A2L", "state": "free", "queued": 0}]
        s = dict(sv.load_settings(), gnomework_token="x")
        prof = mock.Mock(machine=lambda *a: {"name": "A2L"})
        with mock.patch.object(sv.gw, "printers", lambda u, t: rows), mock.patch.object(sv, "_slicer_for", lambda s: ("studio", prof)), \
                mock.patch.object(sv.bambu, "bed_of", lambda m: (330.0, 320.0, 325.0)), mock.patch.object(sv.bambu, "slice_plate", lambda *a, **k: sliced.append(k["process_extra"])), \
                mock.patch.object(sv.gw, "queue_file", lambda *a: {"id": 1, "ready": True}):
            sent = sv.job_send_flange(s)["send"]["prints"]
        for p, extra in zip(sent, sliced):
            self.assertEqual(any(q == "Flange" or q.startswith("Flange part") for q in p["parts"]), extra.get("enable_support") == "1", p)
        self.assertEqual(sum("enable_support" in x for x in sliced), 1)

    def test_the_flat_cut_can_be_chosen_and_is_told_apart(self):
        sv, flat = self.sv, dict(self.TWO, line="flat")
        s = sv.load_settings()
        a, b = sv.job_edges(self.TWO), sv.job_edges(flat)
        self.assertIsNotNone(a["bend"])
        self.assertIsNone(b["bend"])
        self.assertIsNone(b["line"])
        self.assertNotEqual(sv._two_key(sv._latex(), self.TWO, s), sv._two_key(sv._latex(), flat, s))
        self.assertIsNone(sv._bend(sv._latex(), {k: v for k, v in self.TWO.items() if k != "line"}, s))  # a layout from before there was a choice
        self.assertNotIn("line", sv._shell_inputs(sv._latex(), {"two_piece": flat}, s)["two_piece"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_screen_puts_every_spot_on_the_same_side(self):
        sv = self.sv
        got = sv.job_edges(self.TWO)
        B = sv._bend(sv._latex(), self.TWO, sv.load_settings())
        pts = np.random.default_rng(1).uniform((-90, -60, -5), (110, 60, 170), (4000, 3))
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "in.json"), "w") as f:
                json.dump({"bend": got["bend"], "pts": pts.tolist()}, f)
            web_ = pathlib.Path(HERE).parents[1].joinpath("web").as_uri() + "/"
            js = f"""import {{ readFileSync }} from "node:fs"; import {{ register }} from "node:module";
register("data:text/javascript," + encodeURIComponent(`export const resolve = (s, c, next) => (s === "three" ? {{ url: "{web_}vendor/three.module.min.js", shortCircuit: true }} : next(s, c));`));
const {{ bendSide }} = await import("{web_}tree.js"), q = JSON.parse(readFileSync({json.dumps(os.path.join(d, "in.json"))})), b = bendSide(q.bend);
console.log(JSON.stringify(q.pts.map((p) => b.side(...p))));"""
            with open(os.path.join(d, "a.mjs"), "w") as f:
                f.write(js)
            r = subprocess.run(["node", os.path.join(d, "a.mjs")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        np.testing.assert_allclose(json.loads(r.stdout), B.side(pts), atol=0.003)


class Hand(unittest.TestCase):
    """A mother mold laid up by hand over a skin that parts along the shape: its shims stand along the same surface."""

    @classmethod
    def tearDownClass(cls):
        found.cache_clear()  # loading a scan emptied the scene, and Parts comes after this
        made.cache_clear()

    def _made(self, line):
        sv = Shell.sv
        shims, looks, i = sv._hand_made(sv._latex(), {"mother": "bandage", "pieces": Shell.PCS, "two_piece": dict(Shell.TWO, line=line)}, sv.load_settings())
        return shims, [q for q in looks if q["kind"] == "hand"], i

    def test_the_shims_follow_the_line_and_every_piece_comes_off(self):
        if not hasattr(Shell, "sv"):
            Shell.setUpClass()
        sv = Shell.sv
        shims, shells, i = self._made("shape")
        self.assertTrue(i["ready"], i["stop"])
        self.assertEqual((i["pieces"], i["open_parts"]), (2, []))
        self.assertEqual(ms._BENDS, [])
        self.assertGreaterEqual(i["keys"], 2)
        self.assertGreaterEqual(i["bolts"], 2)
        B = sv._bend(sv._latex(), Shell.TWO, sv.load_settings())
        self.assertGreater(B.most(), 5)
        R = sv._hand_round(sv._latex(), Shell.TWO, [], sv.load_settings())
        for q in shims + shells:
            self.assertEqual(ms._open_edges(q["obj"].data), 0, q["label"])
            self.assertLess(sunk(q["obj"], R["outer"]), 0.05, q["label"])
        a, b = shells
        self.assertLess(max(sunk(a["obj"], b["obj"]), sunk(b["obj"], a["obj"])), 0.05)
        T_ = DATA["limits"]["hand_shim_mm"]["value"]
        for q in shims:  # no film is left where the printed flange stands: under every spot of the back there is the whole shim
            p, n = spread(q["obj"], 5000)
            d = B.side(p) / B.stretch(p @ B.R[0], p @ B.R[1])
            t, back = tree(q["obj"]), np.abs(np.abs(d) - T_) < 0.05
            deep = np.array([t.ray_cast(Vector(x - m * 0.01), Vector(-m))[3] or 0.0 for x, m in zip(p[back], n[back])])
            self.assertLess((deep < 0.5 * T_).mean(), 0.01, (q["label"], np.percentile(deep, (0, 1, 5))))
        for q in shims:  # flat on the surface the pieces part along on one side, its own thickness off it on the other
            p = spread(q["obj"], 6000)[0]
            d = B.side(p) / B.stretch(p @ B.R[0], p @ B.R[1])
            on, off = (np.abs(d) < 0.05).mean(), (np.abs(np.abs(d) - T_) < 0.1).mean()
            self.assertGreater(on, 0.25, q["label"])
            self.assertGreater(off, 0.25, q["label"])
            self.assertLess(min(-d.min(), d.max()), 7.0)  # no more than its keys stand out
            first = next(s for s in shells if s["piece"] == q["earlier"])
            self.assertLess(sunk(q["obj"], first["obj"], (0, 0, 0)), 0.1)  # it stands against the piece laid first, not in it
        sv._hand_drop(R)

    def test_the_flat_cut_still_gives_flat_shims(self):
        if not hasattr(Shell, "sv"):
            Shell.setUpClass()
        shims, shells, i = self._made("flat")
        self.assertEqual(i["pieces"], 2)
        T_ = DATA["limits"]["hand_shim_mm"]["value"]
        for q in shims:
            y = spread(q["obj"], 4000)[0][:, 1]
            self.assertGreater(((np.abs(y) < 0.02) | (np.abs(np.abs(y) - T_) < 0.02)).mean(), 0.6)


if __name__ == "__main__":
    ok = unittest.main(argv=[sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [] if bpy.app.binary_path else sys.argv[1:]), exit=False).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
