"""Tests for places marked by hand that no seam should cross (keepoff.py), on
made-up originals where it is known which cut crosses and which does not.

    python engine/tests/test_keepoff.py [Marked|Cuts|Line|Seams|Screen|App ...]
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
from mathutils import Matrix, Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import bend  # noqa: E402
import flange  # noqa: E402
import freecuts  # noqa: E402
import keepoff  # noqa: E402
import measure  # noqa: E402
import mold_shell as ms  # noqa: E402
import moldbox as mb  # noqa: E402
import seam  # noqa: E402
import seams  # noqa: E402
import shapes  # noqa: E402
import web  # noqa: E402
from test_bend import C, L, SET, T, sunk  # noqa: E402
from test_moldbox import tree  # noqa: E402
from test_seams import A, crossed  # noqa: E402

DATA = advisor.load_data()
LIM = {k: v["value"] for k, v in DATA["limits"].items()}


@functools.lru_cache(None)
def egg():
    """An egg on a stem, flatter front to back (y), so every search parts it at y = 0 or close by."""
    bm = bmesh.new()
    shapes.rod(bm, (0, 0, -10), (0, 0, 60), 31, 25, 64)
    shapes.ball(bm, (0, 0, 95), 45, (1, 0.8, 1.2))
    return shapes._finish("egg", bm, 1.2)


def disc(o, middle, way, r):
    """A click on the model from outside, looking at middle from the side way points to."""
    v = Vector(way).normalized()
    h = tree(o).ray_cast(Vector(middle) + v * 400, -v)
    return [*h[0], *h[1], float(r)]


def marks(o, *places):
    """Each place: its discs, or one disc."""
    return keepoff.KeepOff(*ms._world_tris(o), keepoff.clean([{"id": i, "discs": q if isinstance(q[0], list) else [q]} for i, q in enumerate(places, 1)]))


def ring(o, z, r):
    return [disc(o, (0, 0, z), (math.cos(a), math.sin(a), 0), r) for a in np.radians(range(0, 360, 15))]


def clear_of(K, point, normal, hs=None):
    """How far a flat cut stays from the nearest marked spot, less than 0 when it crosses."""
    K = K if hs is None else K.within([hs])
    d = [(p - np.array(point, float)) @ np.array(normal, float) for p in K.pts if len(p)]
    return min([max(float(s.min()), -float(s.max())) for s in d] or [1e9])


class Marked(unittest.TestCase):
    def test_a_disc_marks_what_it_covers_and_not_the_back(self):
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((100, 8, 100, 1)))
        o = shapes._finish("slab", bm, 2.0)
        K = marks(o, disc(o, (0, 0, 0), (0, -1, 0), 20))
        p = K.pts[0]
        self.assertLess(np.abs(p[:, 1] + 4).max(), 0.1)  # the front face only, though the back is within its reach
        self.assertAlmostEqual(float(np.linalg.norm(p[:, [0, 2]], axis=1).max()), 20, delta=0.3)
        front, back = np.array([[5.0, -4, 5]]), np.array([[5.0, 4, 5]])
        self.assertTrue(K.on(front, np.array([[0, -1.0, 0]]))[0])
        self.assertFalse(K.on(back, np.array([[0, 1.0, 0]]))[0])
        self.assertFalse(K.on(front + [30, 0, 0], np.array([[0, -1.0, 0]]))[0])

    def test_which_cuts_cross(self):
        o = egg()
        K = marks(o, disc(o, (0, 0, 95), (0, -1, 0), 15), disc(o, (0, 0, 95), (1, 0, 0), 10))
        self.assertEqual(K.crossed((0, 0, 0), (1, 0, 0)), [1])
        self.assertEqual(K.crossed((0, 0, 0), (0, 1, 0)), [2])
        self.assertEqual(K.crossed((0, 0, 140), (0, 0, 1)), [])
        self.assertEqual(K.crossed((0, 0, 95), (0, 0, 1)), [1, 2])
        # only through the back half, where the first place is not
        self.assertEqual(K.crossed((0, 0, 0), (1, 0, 0), [[((0, 0, 0), (0, 1, 0))]]), [])
        near = K.cut((1, 0, 0), [0.0, 16.0, 20.0])
        self.assertAlmostEqual(float(near[0]), 0.5, delta=0.06)
        self.assertGreater(near[1], 0)  # past it, but nearer than CLEAR
        self.assertEqual(K.cut((0, 0, 1), [120.0])[0], 0.0)

    def test_it_goes_along_when_the_model_is_turned_and_sized(self):
        o = egg()
        M = Matrix.Translation((7, -3, 12)) @ Matrix.Rotation(1.1, 4, "X") @ Matrix.Scale(1.7, 4)
        q = keepoff.clean([{"id": 4, "discs": [disc(o, (0, 0, 95), (0, -1, 0), 15)]}])
        was = keepoff.KeepOff(*ms._world_tris(o), q)
        co, tris = ms._world_tris(o)
        now = keepoff.KeepOff(np.array([(M @ Vector(p))[:] for p in co]), tris, keepoff.moved(q, M))
        self.assertEqual(now.ids, [4])
        self.assertLess(np.linalg.norm(now.pts[0].mean(0) - np.array(M @ Vector(was.pts[0].mean(0)))), 2)
        spread = lambda p: float(np.linalg.norm(p - p.mean(0), axis=1).max())  # noqa: E731
        self.assertAlmostEqual(spread(now.pts[0]) / spread(was.pts[0]), 1.7, delta=0.06)

    def test_what_arrives_broken_is_turned_away(self):
        self.assertEqual(keepoff.clean(None), [])
        self.assertEqual(keepoff.clean([{"id": 1, "discs": []}, {"id": 2, "discs": [[0, 0, 0, 0, 0, 1, 0]]}]), [])
        for bad in ([[0, 0, 0]], [[0, 0, 0, 0, 0, 1, "9"]], [[0, 0, 0, 0, 0, 1, float("nan")]]):
            with self.assertRaises(RuntimeError):
                keepoff.clean([{"id": 1, "discs": bad}])

    def test_nothing_marked_changes_nothing(self):
        self.assertIsNone(keepoff.now())
        o = egg()
        with keepoff.keeping(keepoff.KeepOff(*ms._world_tris(o), [])):
            self.assertIsNone(keepoff.now())
        self.assertNotIn("kept_off", ms.suggest_cut(o, verbose=False))


class Cuts(unittest.TestCase):
    def test_the_first_cut_turns_away_from_it(self):
        o = egg()
        free = ms.suggest_cut(o, max_tilt_deg=0, verbose=False)
        self.assertGreater(abs(free["normal"].y), 0.99)
        K = marks(o, disc(o, (0, 0, 95), (1, 0, 0), 18))
        self.assertLess(clear_of(K, free["point"], free["normal"]), 0)
        with keepoff.keeping(K):
            got = ms.suggest_cut(o, max_tilt_deg=0, verbose=False)
        self.assertGreater(clear_of(K, got["point"], got["normal"]), keepoff.CLEAR - 0.1)
        self.assertEqual(got["kept_off"]["crossed"], [])
        self.assertLess(got["kept_off"]["free_pct"], 0.1)
        self.assertLess(got["overhang_pct"], 1.0)  # square to the first the egg comes off as well

    def test_it_says_when_none_keeps_off(self):
        o = egg()
        with keepoff.keeping(marks(o, ring(o, 95, 14))):
            got = ms.suggest_cut(o, verbose=False)
        self.assertEqual(got["kept_off"]["crossed"], [1])
        self.assertLess(got["overhang_pct"], 1.0)  # and the cut is not made worse for crossing a little less

    def test_every_further_cut_keeps_off(self):
        o = crossed()
        Ca = ms.Catching(*ms._world_tris(o), 2.0)
        K = marks(o, disc(o, (0, 0, 150), (0, -1, 0), 14), disc(o, (0, 0, 120), (1, 0, 0), 14))
        over = lambda cuts: [min(clear_of(K, c["point"], c["normal"], measure._sides(c["parent"], cuts) if c["parent"] else None) for c in cuts)]  # noqa: E731
        _, free, _ = measure._cuts(o, 6, 2.0, Ca)
        self.assertLess(over(free[max(free)])[0], 0)
        with keepoff.keeping(K):
            curve, cuts, _ = measure._cuts(o, 6, 2.0, Ca)
        self.assertGreater(max(cuts), 2)
        self.assertGreater(over(cuts[max(cuts)])[0], keepoff.CLEAR - 0.1)
        self.assertGreater(K.blocked, 0)  # and it knows that one was left out

    def test_a_plaster_mold_is_not_cut_across_it(self):
        o = egg()
        co, tris = ms._world_tris(o)
        K = marks(o, disc(o, (0, 0, 95), (1, 0, 0), 18))
        with keepoff.keeping(K):
            m, places = freecuts.measured(co, tris, LIM)
        self.assertTrue(m["free"])
        k = str(m["pieces"])
        for q in places["overhang"][k]:
            for i, (p, n) in enumerate(q["hs"]):
                self.assertGreater(clear_of(K, p, n, q["hs"][:i]), keepoff.CLEAR - 0.1)

    def test_a_slit_goes_up_another_side(self):
        o = egg()
        free = seam.suggest(o, 1.05)
        self.assertTrue(free["needed"])
        p = free["line"][len(free["line"]) * 2 // 3]
        h = tree(o).find_nearest(Vector(p))
        K = marks(o, [*h[0], *h[1], 20.0])
        with keepoff.keeping(K):
            got = seam.suggest(o, 1.05)
        self.assertFalse(got["crosses"])
        self.assertGreater(min(np.linalg.norm(K.pts[0] - np.array(q), axis=1).min() for q in got["line"]), keepoff.CLEAR)
        with keepoff.keeping(marks(o, ring(o, 95, 14))):
            self.assertTrue(seam.suggest(o, 1.05)["crosses"])


class Line(unittest.TestCase):
    """The parting line that follows the shape, where the mark lies right on the flat cut."""

    @staticmethod
    def _found(o, K, webs=()):
        with keepoff.keeping(K):
            return bend.find(*ms._world_tris(o), A["point"], A["normal"], list(webs), L, SET["flange_w_mm"], (12.0, 60.0))

    def test_it_goes_around(self):
        o = egg()
        for r in (8, 16, 25):
            K = marks(o, disc(o, (0, 0, 95), (1, 0, 0), r))
            B = self._found(o, K)
            self.assertTrue(B.report["worth"], r)
            self.assertIn("kept", B.report["why"])
            self.assertEqual((B.report["kept_off"]["flat"], B.report["kept_off"]["bent"]), ([1], []))
            s = B.side(K.pts[0])
            self.assertTrue((s > 1.5).all() or (s < -1.5).all(), (r, s.min(), s.max()))
            self.assertLess(max(np.abs(np.diff(B.h, axis=a)).max() for a in (0, 1)) / B.step, bend.MOST_SLOPE + 0.01)
            self.assertIn("goes around the marked place", advisor.line_words(B.report))
        self.assertFalse(self._found(o, None).report["worth"])

    def test_it_says_when_it_cannot(self):
        o = egg()
        R = self._found(o, marks(o, ring(o, 95, 14))).report  # one half would have to take the whole belly
        self.assertFalse(R["worth"])
        self.assertIn("still crosses the marked place", advisor.line_words(R))

    def test_the_flange_and_the_skin_follow_it(self):
        o = egg()
        K = marks(o, disc(o, (0, 0, 95), (1, 0, 0), 20))
        B = self._found(o, K)
        P = flange.plan(o, A, T, C, DATA, SET, (), None, [], bend=B)
        parts = flange.build(o, P)
        self.assertTrue(any(q["kind"] == "foot" for q in parts))  # it still stands, on lower feet if need be
        for q in parts:
            self.assertEqual(ms._open_edges(q["obj"].data), 0, q["name"])
            if q["kind"] == "flange":
                self.assertLess(sunk(q["obj"], o), 0.05)
        halves, _ = flange.halves(o, P)
        for q in halves:
            self.assertEqual(ms._open_edges(q["obj"].data), 0)
        # where the two halves meet on the original, nothing of the marked place is
        on = [sum(tree(q["obj"]).find_nearest(Vector(p))[3] < 0.3 for p in K.pts[0]) / len(K.pts[0]) for q in halves]
        self.assertGreater(max(on), 0.99)
        self.assertLess(min(on), 0.01)


class Seams(unittest.TestCase):
    def test_a_second_seam_keeps_off_or_says_what_it_costs(self):
        o = crossed()
        webs = web.find(o)
        free = seams.suggest(o, A, webs)
        self.assertEqual(free["held"], 0)
        K = marks(o, disc(o, (0, 0, 60), (0, -1, 0), 12))  # below the arm at the chest, right where that seam runs down
        with keepoff.keeping(K):
            got = seams.suggest(o, A, webs)
        n0 = np.array(A["normal"], float) * got["side"]
        self.assertGreater(clear_of(K, got["point"], got["normal"], [((0, 0, 0), n0)]), keepoff.CLEAR - 0.1)
        self.assertEqual(got["kept_off"]["crossed"], [])
        self.assertLess(got["kept_off"]["held"], got["held"])

    def test_beside_it_nothing_changes(self):
        o = crossed()
        webs = web.find(o)
        free = seams.suggest(o, A, webs)
        with keepoff.keeping(marks(o, disc(o, (0, 0, 60), (0.7, -0.7, 0), 8))):
            got = seams.suggest(o, A, webs)
        self.assertEqual({k: v for k, v in got.items() if k != "kept_off"}, free)


@unittest.skipUnless(shutil.which("node"), "needs node")
class Screen(unittest.TestCase):
    """The screen works out for itself what a cut crosses (web/keepoff.js): it has to agree with the engine."""

    def test_both_say_the_same(self):
        o = egg()
        co, tris = ms._world_tris(o)
        M = Matrix.Translation((4, 9, -2)) @ Matrix.Rotation(0.7, 4, "Y") @ Matrix.Scale(1.3, 4)  # how the model stands now, against the scan as loaded
        now = [{"id": 1, "discs": [disc(o, (0, 0, 95), (0, -1, 0), 15)]}, {"id": 2, "discs": [disc(o, (0, 0, 95), (1, 0, 0), 10), disc(o, (0, 0, 105), (1, 0, 0), 10)]}, {"id": 5, "discs": [disc(o, (0, 0, 30), (-1, -1, 0), 8)]}]
        kept = keepoff.moved(now, M.inverted())
        K = keepoff.KeepOff(co, tris, now)
        rng, cuts = np.random.default_rng(4), []
        for _ in range(60):
            n = rng.normal(size=3)
            n /= np.linalg.norm(n)
            cuts.append((n.tolist(), float(n @ (0, 0, 80) + rng.uniform(-40, 40))))
        B = Line._found(o, marks(o, disc(o, (0, 0, 95), (1, 0, 0), 16)))
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "in.json"), "w") as f:
                json.dump({"pos": co[tris].reshape(-1).tolist(), "kept": kept, "M": [list(r) for r in M], "cuts": cuts, "bend": B.as_dict()}, f)
            url = pathlib.Path(HERE).parents[1].joinpath("web").as_uri() + "/"
            js = f"""import {{ readFileSync }} from "node:fs"; import {{ register }} from "node:module";
register("data:text/javascript," + encodeURIComponent(`export const resolve = (s, c, next) => (s === "three" ? {{ url: "{url}vendor/three.module.min.js", shortCircuit: true }} : next(s, c));`));
const {{ discPart, placesAt, crossing }} = await import("{url}keepoff.js"), {{ prepTriangles, bendSide }} = await import("{url}tree.js"), {{ Vector3 }} = await import("three");
const q = JSON.parse(readFileSync({json.dumps(os.path.join(d, "in.json"))})), tri = prepTriangles(Float32Array.from(q.pos)), places = placesAt(q.kept, q.M);
const marked = places.map((p) => ({{ id: p.id, pts: p.discs.flatMap((c) => [...discPart(tri, c).pts]) }})), area = places.map((p) => discPart(tri, p.discs[0]).area);
const b = bendSide(q.bend), flat = {{ n: new Vector3(...q.bend.normal), d: 0, scopeHs: [] }};
console.log(JSON.stringify({{ area, places, crossed: q.cuts.map(([n, d]) => crossing(marked, {{ n: new Vector3(...n), d, scopeHs: [] }}, null)[1]), bent: crossing(marked, flat, b)[1], flat: crossing(marked, flat, null)[1] }}));"""
            with open(os.path.join(d, "a.mjs"), "w") as f:
                f.write(js)
            r = subprocess.run(["node", os.path.join(d, "a.mjs")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        np.testing.assert_allclose([c for q in got["places"] for c in q["discs"]], [c for q in now for c in q["discs"]], atol=1e-3)
        self.assertAlmostEqual(got["area"][0], math.pi * 15 ** 2, delta=60)
        differ = 0
        for (n, d), said in zip(cuts, got["crossed"]):
            mine = K.crossed(np.array(n) * d, n)
            if said != mine:  # only where a cut just touches the edge of a place: each looks at its own spots
                differ += 1
                odd = set(said) ^ set(mine)
                for i, p in zip(K.ids, K.pts):
                    if i in odd:
                        s = p @ np.array(n) - d
                        self.assertLess(min(abs(s.min()), abs(s.max())), 1.0)
        self.assertLess(differ, 6)
        self.assertGreater(sum(bool(q) for q in got["crossed"]), 15)
        self.assertEqual((got["flat"], got["bent"]), ([2], []))


class App(unittest.TestCase):
    """In the app's own engine: what the screen sends, the keys of what is kept, and the words."""

    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        cls.was = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE")}
        os.environ.update(HOME=cls.home, USERPROFILE=cls.home)
        import server
        cls.sv = server
        o = egg()
        path = os.path.join(cls.home, "egg.stl")
        ms._write_stl(path, *ms._world_tris(o))
        with open(path, "rb") as f:
            server.job_load(f.read(), "egg.stl")

    @classmethod
    def tearDownClass(cls):
        cls.sv.STATE["keep_off"] = []
        keepoff.provider = None
        egg.cache_clear()
        for k, v in cls.was.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(cls.home, ignore_errors=True)

    def _mark(self, way, r):
        """A click on the model as it stands, kept as the screen keeps it: where it is on the scan as loaded."""
        sv = self.sv
        d, z = disc(sv._latex(), sv._latex().matrix_world @ Vector(np.mean(np.array(sv._latex().bound_box), 0)), way, r), sv.STATE["frame"].inverted()
        sv.STATE["keep_off"] = keepoff.moved([{"id": 1, "discs": [d]}], z)
        return sv.STATE["keep_off"]

    def test_the_same_place_after_a_turn_a_new_size_and_undo(self):
        sv = self.sv
        self._mark((1, 0, 0), 15)
        was = keepoff.now().pts[0]
        sv.job_prep("rotate", {"axis": "z", "deg": 90})
        now = keepoff.now().pts[0]
        self.assertAlmostEqual(float(was[:, 0].max() - was[:, 0].min()), float(now[:, 1].max() - now[:, 1].min()), delta=1.0)
        self.assertGreater(abs(now[:, 1].mean()), 5 * abs(now[:, 0].mean()))  # it faces along y now
        r = sv.STATE["keep_off"][0]["discs"][0][6]
        self.assertAlmostEqual(sv._keep_places()[0]["discs"][0][6], r * sv.STATE["frame"].median_scale, places=4)
        sv.job_prep("undo", None)
        self.assertLess(np.abs(keepoff.now().pts[0].mean(0) - was.mean(0)).max(), 0.5)

    def test_what_was_worked_out_without_it_is_not_reused(self):
        sv = self.sv
        s, two = sv.load_settings(), {"point": [0, 0, 0], "normal": [0, 1, 0], "line": "shape"}
        sv.STATE["keep_off"] = []
        a = sv._two_key(sv._latex(), two, s), sv._advice_key(sv._latex(), s, LIM), sv._two_key(sv._latex(), dict(two, line="flat"), s)
        self._mark((1, 0, 0), 15)
        b = sv._two_key(sv._latex(), two, s), sv._advice_key(sv._latex(), s, LIM), sv._two_key(sv._latex(), dict(two, line="flat"), s)
        self.assertNotEqual(a[0], b[0])
        self.assertNotEqual(a[1], b[1])
        self.assertEqual(a[2], b[2])  # a flat cut goes where the person put it
        line = sv._line(sv._latex(), two, s)
        self.assertEqual(line["kept_off"]["bent"], [])
        sv.STATE["keep_off"] = []
        self.assertNotIn("kept_off", sv._line(sv._latex(), two, s))

    def test_the_advice_and_the_mold_box_say_so(self):
        sv = self.sv
        self._mark((1, 0, 0), 15)
        r = sv.job_advise({"casting": "concrete"})
        self.assertEqual(r["measures"]["kept_off"]["upright"], [])
        words = {m["id"]: [q["text"] for q in m["reasons"] if "marked place" in q["text"]] for m in r["methods"]}
        self.assertTrue(any("keeps off the marked place" in t or "keep off the marked place" in t for v in words.values() for t in v), words)
        self.assertEqual(json.loads(json.dumps(r["measures"]["kept_off"])), r["measures"]["kept_off"])
        sv.STATE["keep_off"] = keepoff.moved([{"id": 1, "discs": ring(sv._latex(), 95, 14)}], sv.STATE["frame"].inverted())
        P = mb.plan(sv._latex(), {"kind": "halves", "method": "silicone_pour"}, DATA, sv.load_settings())
        self.assertTrue(any("part across the marked place" in t for t in P["notes"]), P["notes"])


if __name__ == "__main__":
    unittest.main()
