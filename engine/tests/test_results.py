"""Tests for the record of how real molds turned out.

    python engine/tests/test_results.py [Fields|Keeping|Photos|Format|Again|Products|Similar|Limits]    (plain Python is enough)
    python engine/tests/test_results.py Engine                             (needs Blender or the bpy package)
"""
import base64
import copy
import glob
import io
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import results as R  # noqa: E402

DATA = advisor.load_data()


def shape(size=300, stretch=1.0, left=0.5, gaps=(), thin=0.0, detail=0.0, relief=False, **kw):
    m = {"dims": [size * 0.6, size * 0.5, size], "size": size, "closed": True, "volume_mm3": size ** 3 * 0.12, "area_mm2": size ** 2 * 1.5,
         "skin_mm2": size ** 2 * 1.3, "base_mm2": size ** 2 * 0.1, "lift_pct": 0.0 if stretch <= 1.01 else 25.0, "cuts": [[2, left + 1], [3, left]],
         "stretch": stretch, "card": stretch > 1.5, "gaps_cm2": list(gaps), "thin_pct": thin, "thinnest": 20.0, "detail_pct": detail,
         "detail_seen": True, "air_pockets": 0}
    if relief:
        m["back"] = {"flat": 1.0, "depth_ratio": 0.1, "depth": size * 0.1, "width": size * 0.7, "length": size, "overhang_pct": 0.0, "down": True}
    return dict(m, **kw)


def fields(**kw):
    return dict({"method": "latex", "seam": "glove", "outcome": "clean"}, **kw)


def entry(rid, m=None, scan=None, **kw):
    m = m or shape()
    return {"id": rid, "scan": scan or rid, "created": "2026-12-26T10:00:00", "updated": "2026-12-26T10:00:00", "measures": m,
            "advice": R.snapshot(advisor.advise(m, None, DATA), DATA), "result": R.check(fields(**kw), DATA)}


def props(*es, dismissed=None, data=DATA):
    return {p["limit"]: p for p in R.proposals(list(es), data, dismissed)}


def jpeg(w=640, h=480, body=b"x" * 200):
    """The outside of a JPEG, which is all the engine reads: the screen makes the picture."""
    return b"\xff\xd8\xff\xe0\x00\x04\x00\x00" + b"\xff\xc0\x00\x0b\x08" + h.to_bytes(2, "big") + w.to_bytes(2, "big") + b"\x01\x01\x11\x00" + b"\xff\xda\x00\x02" + body + b"\xff\xd9"


def old_entry(rid, app="0.30.0", **kw):
    """A result as the versions before this one wrote it."""
    e = entry(rid, **kw)
    return dict(e, app=app)


class Fields(unittest.TestCase):
    def test_three_fields_are_enough(self):
        v = R.check(fields(), DATA)
        self.assertEqual((v["method"], v["seam"], v["outcome"], v["coats"], v["amount"], v["notes"]), ("latex", "glove", "clean", None, None, ""))
        for k in ("method", "seam", "outcome"):
            with self.assertRaises(RuntimeError):
                R.check(fields(**{k: ""}), DATA)

    def test_bad_values_are_refused_with_a_reason(self):
        for bad in ({"seam": "block"}, {"coats": "many"}, {"coats": 2.5}, {"casts": -1}, {"thickness_mm": 9999}, {"amount": 2, "amount_unit": "cups"},
                    {"mother": "lead"}, {"casting": "lava"}, {"notes": "x" * 5000}, {"amount": float("nan"), "amount_unit": "kg"}):
            with self.assertRaises(RuntimeError, msg=bad):
                R.check(fields(**bad), DATA)
        self.assertEqual(R.check(fields(failed=["seam", "nonsense"]), DATA)["failed"], ["seam"])


class Keeping(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.s = R.Store(self.dir.name)

    def test_save_edit_delete(self):
        e = entry("x")
        r = self.s.save(fields(product="HX-974", notes="Two “good” coats, 5 mm"), DATA, {k: e[k] for k in ("scan", "measures", "advice")})
        got = R.Store(self.dir.name).read()["results"]
        self.assertEqual((got[0]["result"]["product"], got[0]["result"]["notes"]), ("HX-974", "Two “good” coats, 5 mm"))
        self.s.save(fields(outcome="torn", casts=7), DATA, rid=r["id"])
        got = self.s.read()["results"]
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["result"]["outcome"], got[0]["result"]["casts"]), ("torn", 7))
        self.assertEqual((got[0]["measures"], got[0]["advice"], got[0]["created"]), (e["measures"], e["advice"], r["created"]))
        with self.assertRaises(RuntimeError):
            self.s.save(fields(outcome=""), DATA, rid=r["id"])
        self.assertEqual(self.s.read()["results"][0]["result"]["outcome"], "torn")
        self.s.delete(r["id"])
        self.assertEqual(self.s.read()["results"], [])
        with self.assertRaises(RuntimeError):
            self.s.delete(r["id"])

    def test_a_damaged_file_is_never_written_over(self):
        self.s.save(fields(product="one"), DATA)
        self.s.save(fields(product="two"), DATA)
        with open(self.s.path, "w") as f:
            f.write('{"results": [')
        self.assertEqual([r["result"]["product"] for r in self.s.read()["results"]], ["one"])  # the backup
        self.s.save(fields(product="three"), DATA)
        self.assertEqual([r["result"]["product"] for r in self.s.read()["results"]], ["one", "three"])
        self.assertEqual(len(glob.glob(os.path.join(self.dir.name, "*damaged*"))), 1)
        for p in (self.s.path, self.s.backup):
            with open(p, "w") as f:
                f.write("no")
        with self.assertRaises(RuntimeError):
            self.s.save(fields(), DATA)
        with open(self.s.path) as f:
            self.assertEqual(f.read(), "no")

    def test_hundreds(self):
        es = [entry(f"r{i}", shape(100 + i, 1 + (i % 40) / 10, i % 7)) for i in range(800)]
        self.s.write({"version": 1, "results": es})
        t = time.time()
        self.s.save(fields(), DATA, {"scan": "new", "measures": shape(), "advice": es[0]["advice"]})
        d = self.s.read()
        R.similar(shape(), d["results"], DATA["limits"])
        R.proposals(d["results"], DATA)
        self.assertEqual(len(d["results"]), 801)
        self.assertLess(time.time() - t, 3)


class Photos(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.s = R.Store(self.dir.name)

    def files(self):
        return sorted(os.path.relpath(p, self.s.photos) for p in glob.glob(os.path.join(self.s.photos, "*", "*")))

    def test_add_remove_and_delete(self):
        r = self.s.save(fields(), DATA, photos=[(jpeg(), jpeg(320, 240)), (jpeg(300, 900), jpeg(100, 300))])
        self.assertEqual([(p["w"], p["h"]) for p in r["photos"]], [(640, 480), (300, 900)])
        self.assertEqual(len(self.files()), 4)
        a, b = [p["id"] for p in r["photos"]]
        with open(self.s.photo(r["id"], a), "rb") as f:
            self.assertEqual(f.read(), jpeg())
        self.s.save(fields(outcome="hard"), DATA, rid=r["id"])  # an edit leaves them alone
        self.assertEqual(len(self.s.read()["results"][0]["photos"]), 2)
        self.s.save(fields(), DATA, rid=r["id"], photos=[(jpeg(), jpeg(8, 8))], drop=[a, "../../x"])
        got = [p["id"] for p in self.s.read()["results"][0]["photos"]]
        self.assertEqual((got[0], len(got), len(self.files())), (b, 2, 4))
        self.assertFalse(os.path.exists(self.s.photo(r["id"], a)))
        self.s.delete(r["id"])
        self.assertEqual(os.listdir(self.s.photos), [])

    def test_what_is_no_picture_is_refused_and_nothing_is_saved(self):
        for bad in (b"", b"hello", b"\x89PNG\r\n", jpeg()[:-60], b"\xff\xd8\xff" + b"\0" * 400 + b"\xff\xd9", jpeg(9000, 10), jpeg(body=b"x" * (9 << 20))):
            with self.assertRaises(RuntimeError):
                self.s.save(fields(), DATA, photos=[(jpeg(), jpeg(8, 8)), (bad, jpeg(8, 8))])
        with self.assertRaises(RuntimeError):
            self.s.save(fields(), DATA, photos=[(jpeg(), jpeg(8, 8))] * (R.MAX_PHOTOS + 1))
        self.assertEqual((self.s.read()["results"], self.files()), ([], []))

    def test_a_failed_save_leaves_no_stray_photo(self):
        self.s.write = lambda d: (_ for _ in ()).throw(OSError("disk full"))
        with self.assertRaises(OSError):
            self.s.save(fields(), DATA, photos=[(jpeg(), jpeg(8, 8))])
        self.assertEqual(self.files(), [])

    def test_only_photo_names_lead_to_a_file(self):
        for rid, pid in (("..", "0" * 12), ("a/b", "0" * 12), ("abc", "../settings"), ("abc", "0" * 11), ("abc", None)):
            self.assertIsNone(self.s.photo(rid, pid), (rid, pid))


class Format(unittest.TestCase):
    """Results written by the versions before photos, products and measurement versions."""

    def test_an_old_file_is_copied_before_its_first_change(self):
        with tempfile.TemporaryDirectory() as home:
            s = R.Store(home)
            old = [old_entry("aa", product="hx 974"), old_entry("bb")]
            del old[1]["result"]["product"]  # not even an empty one
            raw = json.dumps({"version": 1, "results": old, "changes": [{"limit": "x"}], "dismissed": {}})
            with open(s.path, "w") as f:
                f.write(raw)
            self.assertEqual(s.read()["results"], old)
            self.assertEqual(len(os.listdir(home)), 1)  # looking changes nothing
            s.save(fields(outcome="torn"), DATA, photos=[(jpeg(), jpeg(8, 8))])
            s.save(fields(notes="more"), DATA, rid="bb")
            s.save(fields(), DATA)
            copies = glob.glob(os.path.join(home, "*before format*"))
            self.assertEqual(len(copies), 1)
            with open(copies[0]) as f:
                self.assertEqual(f.read(), raw)
            d = s.read()
            self.assertEqual((d["version"], len(d["results"]), d["results"][0], d["changes"]), (R.FORMAT, 4, old[0], [{"limit": "x"}]))
            self.assertEqual({k: v for k, v in d["results"][1].items() if k not in ("result", "updated")}, {k: v for k, v in old[1].items() if k not in ("result", "updated")})

    def test_a_damaged_old_file_is_copied_from_its_backup(self):
        with tempfile.TemporaryDirectory() as home:
            s = R.Store(home)
            raw = json.dumps({"version": 1, "results": [old_entry("aa")]})
            for path, text in ((s.path, "{"), (s.backup, raw)):
                with open(path, "w") as f:
                    f.write(text)
            s.save(fields(), DATA)
            s.save(fields(), DATA)
            with open(glob.glob(os.path.join(home, "*before format*"))[0]) as f:
                self.assertEqual(f.read(), raw)

    def test_old_results_still_count(self):
        es = [old_entry("a", m=shape(stretch=1.83)), old_entry("b", m=shape(stretch=1.9))]
        for e in es:
            e["result"].pop("product")
        got = R.similar(shape(stretch=1.8), es, DATA["limits"], now=1)
        self.assertEqual([x["older"] for x in got], [True, True])
        self.assertEqual(R.by_product(got, es, DATA)["latex"], [{"key": "", "name": "", "total": 2, "worked": 2, "hard": 0, "older": 2}])


class Again(unittest.TestCase):
    def test_which_way_a_result_was_measured(self):
        for app, w in (("0.19.0", 0), ("0.34.0", 0), ("0.34.1", 1), ("0.40.0", 1), (None, 0), ("odd", 0)):
            self.assertEqual(R.way({"app": app}), w, app)
        self.assertEqual(R.way({"app": "0.40.0", "measure_version": 3}), 3)

    def test_new_numbers_stand_beside_the_old(self):
        with tempfile.TemporaryDirectory() as home:
            s = R.Store(home)
            old = [old_entry("aa", m=shape(stretch=1.83)), old_entry("bb"), old_entry("cc")]
            s.write({"version": 1, "results": copy.deepcopy(old)})
            s.measured(["aa"], 1, "0.40.0", shape(stretch=2.5))
            s.measured(["bb"], 1, "0.40.0", why="changed")
            a, b, c = s.read()["results"]
            self.assertEqual({k: v for k, v in a.items() if k != "again"}, old[0])
            self.assertEqual({k: v for k, v in b.items() if k != "again_failed"}, old[1])
            self.assertEqual(c, old[2])
            self.assertEqual((R.numbers(a, 1), R.numbers(b, 1)), ((shape(stretch=2.5), True), (old[1]["measures"], False)))
            self.assertEqual(R.numbers(a, 2), (shape(stretch=2.5), False))  # the newest there is, marked
            here = lambda name: name != "cc"  # noqa: E731
            self.assertEqual([R.standing(r, 1, here) for r in (a, b, c)], ["again", "changed", "missing"])
            self.assertEqual([R.standing(r, 2, here) for r in (a, b, c)], ["older", "older", "missing"])
            s.measured(["bb"], 1, "0.40.0", shape())
            self.assertNotIn("again_failed", s.read()["results"][1])

    def test_older_numbers_are_weak_evidence(self):
        es = [old_entry("a", m=shape(stretch=1.83)), old_entry("b", m=shape(stretch=2.1))]
        p = {p["limit"]: p for p in R.proposals(es, DATA, None, 1)}["glove_latex"]
        self.assertEqual((p["weak"], [x["older"] for x in p["support"]]), (True, [True, True]))
        for e in es:
            e["again"] = {"version": 1, "measures": e["measures"]}
        p = {p["limit"]: p for p in R.proposals(es, DATA, None, 1)}["glove_latex"]
        self.assertEqual((p["weak"], [x["older"] for x in p["support"]]), (False, [False, False]))

    def test_the_same_model(self):
        m = shape()
        is_ = lambda dims=m["dims"], v=m["volume_mm3"], a=m["area_mm2"]: R.same_model(m, dims, v, a)  # noqa: E731
        self.assertTrue(is_())
        self.assertTrue(is_([d + 0.05 for d in m["dims"]]))
        self.assertFalse(is_([d * 1.05 for d in m["dims"]]))
        self.assertFalse(is_([m["dims"][2], m["dims"][1], m["dims"][0]]))  # turned
        self.assertFalse(is_(v=m["volume_mm3"] * 1.02))
        self.assertFalse(is_(a=m["area_mm2"] * 1.02))


class Products(unittest.TestCase):
    def test_a_name_is_known_however_it_is_typed(self):
        key = lambda t, k="urethane_brush": R.product_key(t, DATA["materials"][k])[0]  # noqa: E731
        for t in ("Brush-On 50", "brush on 50", "BRUSHON50", "Smooth-On Brush-On 50", "Brush-On 50, slow"):
            self.assertEqual(key(t), "brushon50", t)
        self.assertEqual(key("HX-974 brushable latex", "latex"), "hx974")
        self.assertEqual(key("Rebound 25 (platinum cure)", "silicone_brush"), "rebound25")
        self.assertEqual(key("Mold Star 16", "silicone_pour"), "moldstar16")
        for t in ("Brush-On 5", "Brush-On 50 and Brush-On 35", "PMC-746", "HX-974B"):
            self.assertTrue(key(t).startswith("own "), t)
        self.assertEqual(key("PMC 746"), key("pmc-746"))
        self.assertEqual((key(""), key(None), key(" - ")), ("", "", ""))

    def test_counted_by_product_among_similar_models(self):
        es = [entry(f"a{i}", method="urethane_brush", seam="slit", product=p, outcome=o) for i, (p, o) in enumerate(
            [("Brush-On 50", "clean"), ("brush on 50", "clean"), ("Smooth-On Brush-On 50", "hard"), ("Brush-On 50", "clean"), ("PMC-746", "torn"), ("", "clean")] * 2)]
        es.append(entry("far", shape(2500, 1, 20), method="urethane_brush", seam="slit", product="Brush-On 50"))
        got = R.by_product(R.similar(shape(), es, DATA["limits"], most=None), es, DATA)
        self.assertEqual([(r["name"], r["worked"], r["total"], r["hard"]) for r in got["urethane_brush"]],
                         [("Brush-On 50", 6, 8, 2), ("PMC-746", 0, 2, 0), ("", 2, 2, 0)])


class Similar(unittest.TestCase):
    def test_like_finds_like_and_says_why(self):
        near, far = entry("near", shape(330, 3.6, 1.2, [5.0]), seam="slit"), entry("far", shape(1500, 1.0, 9.0))
        got = R.similar(shape(300, 4.0, 1.0, [3.0]), [far, near], DATA["limits"])
        self.assertEqual([x["id"] for x in got], ["near"])
        why = " ".join(got[0]["why"])
        self.assertIn("330 mm", why)
        self.assertIn("3.6×", why)
        self.assertEqual(R.similar(shape(300, 3.2), [entry("low", shape(300, 1.8))], DATA["limits"]), [])  # the rest matching is not enough

    def test_a_relief_is_only_like_a_relief(self):
        r = entry("relief", shape(300, relief=True), method="urethane_pour", seam="block")
        self.assertEqual(R.similar(shape(300), [r], DATA["limits"]), [])
        self.assertEqual(len(R.similar(shape(280, relief=True), [r], DATA["limits"])), 1)

    def test_the_same_scan_comes_first_and_few_are_shown(self):
        es = [entry(f"e{i}", shape(300)) for i in range(20)] + [entry("own", shape(150), scan="Owl")]
        got = R.similar(shape(300), es, DATA["limits"], scan="Owl")
        self.assertEqual(got[0]["id"], "own")
        self.assertIn("the same scan", got[0]["why"][0])
        self.assertLessEqual(len(got), 5)


class Limits(unittest.TestCase):
    def test_one_result_is_weak_and_two_are_not(self):
        a, b = entry("a", shape(stretch=1.83)), entry("b", shape(stretch=2.1))
        p = props(a)["glove_latex"]
        self.assertEqual((p["from"], p["to"], p["weak"], len(p["support"])), (1.5, 1.83, True, 1))
        p = props(a, b)["glove_latex"]  # only as far as two of them reach
        self.assertEqual((p["to"], p["weak"], len(p["support"])), (1.83, False, 2))

    def test_failures_lower_a_limit(self):
        a, b = entry("a", shape(stretch=1.4), outcome="torn"), entry("b", shape(stretch=1.3), outcome="stuck")
        p = props(a, b)["glove_latex"]
        self.assertLess(p["to"], 1.4)
        self.assertGreater(p["to"], 1.3)
        self.assertEqual(len(p["support"]), 2)

    def test_agreement_and_conflict_change_nothing(self):
        self.assertEqual(props(entry("a", shape(stretch=1.4))), {})
        self.assertNotIn("glove_latex", props(entry("a", shape(stretch=1.8)), entry("b", shape(stretch=1.7), outcome="torn")))
        p = props(entry("a", shape(stretch=1.8)), entry("b", shape(stretch=1.9)), entry("c", shape(stretch=1.7), outcome="torn"))["glove_latex"]
        self.assertEqual((len(p["support"]), len(p["against"])), (2, 1))

    def test_what_was_not_the_shapes_fault_does_not_count(self):
        for kw in ({"failed": ["cure"]}, {"failed": ["stuck_original"]}, {"failed": ["bubbles"]}, {"failed": ["shell_hung"], "mother": "plaster"}):
            self.assertNotIn("glove_latex", props(entry("a", shape(stretch=1.3), outcome="torn", **kw)), kw)
        self.assertEqual(props(entry("a", shape(stretch=1.9), outcome="hard")), {})

    def test_other_limits(self):
        self.assertIn("print_overhang", props(entry("a", shape(left=4.0), mother="printed", outcome="hard", failed=["shell_hung"])))
        self.assertEqual(props(entry("a", shape(left=0.0), mother="printed", outcome="hard", failed=["shell_hung"])), {})
        self.assertIn("bandage_mm", props(entry("a", shape(700), mother="bandage")))
        self.assertIn("rigid_max", props(entry("a", shape(stretch=2, left=5.0), method="plaster_piece", seam="rigid_multi")))
        self.assertIn("rigid_ok", props(entry("a", shape(stretch=2, left=0.3), method="plaster_piece", seam="rigid_multi", outcome="cast_broke")))
        self.assertIn("slit_silicone", props(entry("a", shape(stretch=6), method="silicone_brush", seam="slit")))
        self.assertIn("block_slit", props(entry("a", shape(100, stretch=2.4), method="silicone_pour", seam="block_slit")))

    def test_every_proposal_settles_once_accepted(self):
        es = [entry("a", shape(700, 1.9, 4.0), mother="bandage"), entry("b", shape(650, 2.2, 3.0), mother="bandage"), entry("c", shape(950, 7.5, 6.0), seam="slit", mother="printed"),
              entry("d", shape(300, 1.1), method="urethane_brush", outcome="torn"), entry("e", shape(500, 5, 0.4), method="plaster_piece", seam="rigid_multi", outcome="stuck")]
        data = copy.deepcopy(DATA)
        for _ in range(30):
            ps = R.proposals(es, data)
            if not ps:
                break
            for p in ps:
                self.assertIsNone(advisor.bad_limit(data, p["limit"], p["to"]))
                data["limits"][p["limit"]]["value"] = p["to"]
        self.assertEqual(R.proposals(es, data), [])

    def test_not_now_lasts_until_new_results(self):
        a, b = entry("a", shape(stretch=1.83)), entry("b", shape(stretch=1.9))
        p = props(a)["glove_latex"]
        no = {"glove_latex": {"to": p["to"], "ids": ["a"]}}
        self.assertEqual(props(a, dismissed=no), {})
        self.assertIn("glove_latex", props(a, b, dismissed=no))


class Engine(unittest.TestCase):
    """The engine itself, with its own Documents folder."""

    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.home, "Documents"))
        os.environ["HOME"] = os.environ["USERPROFILE"] = cls.home
        import bpy  # noqa: F401
        import mold_shell as ms
        import server
        import shapes
        cls.sv, cls.stl = server, []
        for name, kw in (("mushroom", {"stalk": 45.0}), ("dome", {})):
            shapes.clear()
            path = os.path.join(cls.home, name + ".stl")
            ms._write_stl(path, *ms._world_tris(shapes.ALL[name](**kw)))
            with open(path, "rb") as f:
                cls.stl.append((name, f.read()))
        cls.direct = staticmethod(lambda fn, *a: fn(*a))

    def test_save_reopen_accept_and_update(self):
        sv = self.sv
        info = sv.job_load(self.stl[0][1], "Toad.stl")
        m = sv.job_advise({"casts": 12})
        concrete = next(x for x in info["cast"]["materials"] if x["id"] == "concrete")
        self.assertAlmostEqual(concrete["kg"], m["cast_kg"], delta=0.02)  # one calculation, both places
        self.assertAlmostEqual(info["volume_mm3"], m["measures"]["volume_mm3"], delta=1)
        self.assertGreater(m["measures"]["stretch"], 1.5)
        got = sv.results_op({"op": "save", "scan": "Toad", "fields": fields(product="HX-974")}, self.direct)
        r = got["results"][0]
        self.assertEqual((r["scan"], r["measures"], r["advice"]["inputs"]["casts"]), ("Toad", {k: v for k, v in m["measures"].items() if k not in ("cast_mm3", "fill_mm3")}, 12))
        self.assertEqual(got["proposals"][0]["limit"], "glove_latex")
        self.assertEqual(sv._advisor_data()["limits"]["glove_latex"]["value"], 1.5)  # nothing changes by itself
        with self.assertRaises(RuntimeError):
            sv.results_op({"op": "save", "scan": "Someone else", "fields": fields()}, self.direct)

        # another scan open, and back: it's there, and named as the same scan
        sv.job_load(self.stl[1][1], "Dome.stl")
        self.assertEqual(len(sv.results_all()["results"]), 1)
        sv.job_load_recent("Toad")
        again = sv.job_advise(None, True)
        self.assertEqual(again["similar"][0]["id"], r["id"])
        self.assertIn("the same scan", again["similar"][0]["why"][0])

        # accepting changes that limit only, and says so in the file
        p = got["proposals"][0]
        with self.assertRaises(RuntimeError):
            sv.results_op({"op": "accept", "limit": p["limit"], "to": 99}, self.direct)
        after = sv.results_op({"op": "accept", "limit": p["limit"], "to": p["to"]}, self.direct)
        self.assertEqual(sv._advisor_data()["limits"]["glove_latex"]["value"], p["to"])
        self.assertEqual((after["changes"][0]["from"], after["changes"][0]["to"]), (1.5, p["to"]))
        self.assertNotIn("glove_latex", [x["limit"] for x in after["proposals"]])

        # an update replaces the app's files and leaves the results and limits alone
        app = os.path.join(self.home, "app")
        os.makedirs(os.path.join(app, "engine"))
        with open(os.path.join(app, "engine", "mold_materials.json"), "w") as f:
            f.write("{}")
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as f:
            for root in ("engine", "web"):
                for path in glob.glob(os.path.join(sv.APP_DIR, root, "*.*")):
                    f.write(path, "gnomeshell-main/" + root + "/" + os.path.basename(path))
        own = {}
        for n in (R.FILE, "mold limits.json"):
            with open(os.path.join(sv.OUT_ROOT, n), "rb") as f:
                own[n] = f.read()
        was = sv.APP_DIR, sv._fetch, sv.update_check
        os.environ["GNOMESHELL_NO_RESTART"] = "1"
        try:
            sv.APP_DIR, sv._fetch, sv.update_check = app, lambda *a, **k: z.getvalue(), lambda **k: {"newer": True, "latest": "9.9.9"}
            self.assertTrue(sv.update_install()["ok"])
            self.assertTrue(sv.apply_update())  # nothing is running: what the restart thread does next
        finally:
            sv.APP_DIR, sv._fetch, sv.update_check = was
        with open(os.path.join(app, "engine", "mold_materials.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["limits"]["glove_latex"]["value"], DATA["limits"]["glove_latex"]["value"])
        for n, b in own.items():
            with open(os.path.join(sv.OUT_ROOT, n), "rb") as f:
                self.assertEqual(f.read(), b, n)
        self.assertFalse(os.path.abspath(sv.OUT_ROOT).startswith(os.path.abspath(sv.APP_DIR)))
        self.assertEqual(sv.results_all()["results"][0]["id"], r["id"])


    def test_a_scan_made_of_bodies_is_known_again(self):
        from test_overhang import two_bodies
        sv = self.sv
        o = two_bodies()
        now = sv.measure.measure(o)
        inside = 2 * 20 * 20 + 4 * 20 * 10  # of the two blocks: the end of the one, its sides, and what it covers of the other
        twice = 20 * 20 * 10  # of the volume, what both blocks take up
        self.assertTrue(sv._alike(now, o))
        self.assertTrue(sv._alike(dict(now, volume_mm3=now["volume_mm3"] + twice), o))  # as each was counted before
        self.assertTrue(sv._alike(dict(now, volume_mm3=now["volume_mm3"] + twice, area_mm2=now["area_mm2"] + inside), o))
        self.assertFalse(sv._alike(dict(now, area_mm2=now["area_mm2"] + inside / 2), o))
        self.assertFalse(sv._alike(dict(now, volume_mm3=now["volume_mm3"] + twice / 2), o))
        self.assertFalse(sv._alike(dict(now, dims=[40, 40, 71]), o))

    def test_photos_product_plan_and_measuring_again(self):
        sv = self.sv
        os.makedirs(sv.OUT_ROOT, exist_ok=True)
        fresh = lambda: [os.remove(p) for p in glob.glob(os.path.join(sv.OUT_ROOT, "mold results*.json"))]  # noqa: E731  (this test's own Documents folder)
        fresh()
        self.addCleanup(fresh)
        sv.job_load(self.stl[0][1], "Plan.stl")
        sv._set_skin(sv._latex(), {"model": "original", "material": "urethane_brush", "thickness_mm": 6.0, "clearance_mm": 0.5})
        sv.job_advise({"casts": 12})
        sent = [{k: base64.b64encode(jpeg()).decode() for k in ("full", "small")}]
        save = {"op": "save", "scan": "Plan", "fields": fields(method="urethane_brush", seam="slit", product="My own rubber"), "photos": sent}
        with self.assertRaises(RuntimeError):
            sv.results_op(dict(save, photos=[{"full": "?"}]), self.direct)
        got = sv.results_op(save, self.direct)
        r = got["results"][0]
        self.assertEqual((r["planned"], r["measure_version"], r["standing"], len(r["photos"])),
                         ({"material": "urethane_brush", "thickness_mm": 6.0, "clearance_mm": 0.5}, sv.measure.VERSION, "current", 1))
        self.assertEqual(got["products"]["urethane_brush"]["own"], ["My own rubber"])
        self.assertIn("Brush-On 50", got["products"]["urethane_brush"]["listed"])
        adv = sv.job_advise(None, True)
        self.assertEqual([(p["name"], p["worked"], p["total"]) for p in adv["by_product"]["urethane_brush"]], [("My own rubber", 1, 1)])
        with self.assertRaises(RuntimeError):
            sv.remeasure_start()  # everything is up to date

        # the way of measuring changes: the same scan can be measured again, one that changed or is gone cannot
        d = sv._results().read()
        d["results"] = [dict(d["results"][0], id=k, scan=scan, measure_version=0, measures=dict(d["results"][0]["measures"], stretch=9.9, **m))
                        for k, scan, m in (("same", "Plan", {}), ("twin", "Plan", {}), ("sized", "Plan", {"dims": [1, 2, 3]}), ("gone", "No such scan", {}))]
        was = copy.deepcopy(d["results"])
        sv._results().write(d)
        self.assertEqual([x["standing"] for x in sv.results_all()["results"]], ["older", "older", "older", "missing"])
        folder = os.path.join(sv.OUT_ROOT, "Plan")
        before = {f: os.path.getmtime(os.path.join(folder, f)) for f in os.listdir(folder)}
        self.assertEqual(sv.remeasure_start()["total"], 2)
        self.assertIn("measuring", sv._work_waiting())
        end = time.time() + 240
        while sv.remeasure_state()["state"] == "running" and time.time() < end:
            time.sleep(0.2)
        st = sv.remeasure_state()
        self.assertEqual((st["state"], st["done"], st["failed"]), ("done", 2, 1), st)
        self.assertNotIn("measuring", sv._work_waiting())
        self.assertEqual({f: os.path.getmtime(os.path.join(folder, f)) for f in os.listdir(folder)}, before)  # only read
        now = sv.results_all()["results"]
        self.assertEqual([x["standing"] for x in now], ["again", "again", "changed", "missing"])
        self.assertEqual([{k: v for k, v in x.items() if k not in ("again", "again_failed", "standing")} for x in now], was)
        self.assertAlmostEqual(now[0]["again"]["measures"]["stretch"], adv["measures"]["stretch"], places=2)
        self.assertEqual(now[0]["again"]["measures"]["cuts"], adv["measures"]["cuts"])


if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if a in ("Fields", "Keeping", "Photos", "Format", "Again", "Products", "Similar", "Limits", "Engine")] or None
    ok = unittest.main(argv=[sys.argv[0]] + (names or []), exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
