"""Tests for the build sheet: its numbers are the advisor's and the built
box's, nothing unknown is made up, and parts that no longer match say so.

    python engine/tests/test_sheet.py [Plain]            (plain Python is enough)
    python engine/tests/test_sheet.py Shell|Box|Scan     (needs Blender or the bpy package)
(the groups don't depend on each other, so they can run side by side)
"""
try:
    import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
except ImportError:
    bpy = None
import copy
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

import advisor  # noqa: E402
import results  # noqa: E402
import sheet  # noqa: E402
from test_results import shape  # noqa: E402

DATA = advisor.load_data()
PLAIN = {"name": "Gnome", "plain_kind": "block", "plain_steps": ["Pour the rubber."]}


def sheets(method, m=None, data=DATA, inputs=None, **ctx):
    a = advisor.advise(m or shape(), inputs, data)
    return a, next(x for x in a["methods"] if x["id"] == method), sheet.make(a, method, data, dict(PLAIN, **ctx))


def item(s, what):
    return next(q for q in s["materials"] if q["what"] == what)


def row(s, part, k):
    return next(r for r in s[part] if r["k"] == k)


def numbers(q):
    """Every {l:..} and {kg:..} in a material's amount."""
    return [(u, float(v)) for a in q["amount"] if a["v"] for u, v in re.findall(r"\{(l|kg):([\d.]+)\}", a["v"])]


class Plain(unittest.TestCase):
    def test_amounts_are_the_advisors(self):
        for key in DATA["materials"]:
            a, x, d = sheets(key)
            q = d["sheets"][0]["materials"][0]
            got = dict(numbers(dict(q, amount=q["amount"][:1])))
            self.assertAlmostEqual(got["kg"], x["amount"]["kg"], places=3, msg=key)
            if key != "plaster_piece":
                self.assertAlmostEqual(got["l"], x["amount"]["l"], places=3, msg=key)
            self.assertAlmostEqual(dict(numbers(item(d["sheets"][0], "Concrete")))["kg"], a["cast_kg"], delta=0.0051)  # the advisor rounds to 0.01
        _, x, d = sheets("plaster_piece")
        dry, water = [v for _, v in numbers(d["sheets"][0]["materials"][0])]
        self.assertAlmostEqual(water / dry, 0.7, places=3)

    def test_a_skin_planned_thicker_takes_more(self):
        plan = {"model": "original", "material": "latex", "thickness_mm": 6.4, "clearance_mm": 0.5}
        _, x, d = sheets("latex", skin=plan)
        s = d["sheets"][0]
        self.assertAlmostEqual(dict(numbers(s["materials"][0]))["l"], 2 * x["amount"]["l"], delta=0.003)
        self.assertEqual(row(s, "times", "Skin thickness")["v"], "6.4 mm planned")
        _, x, d = sheets("urethane_brush", skin=plan)  # a plan for another rubber says nothing about this one
        self.assertAlmostEqual(dict(numbers(d["sheets"][0]["materials"][0]))["l"], x["amount"]["l"], places=3)

    def test_every_combination_makes_a_sheet(self):
        models = [shape(), shape(relief=True), shape(gaps=[4.0], stretch=2.0), shape(size=1200, stretch=7.0, left=9), shape(size=90), shape(closed=False)]
        n = 0
        for m in models:
            for key in DATA["materials"]:
                for casting in DATA["castings"]:
                    for original in DATA["originals"]:
                        a, x, d = sheets(key, m, inputs={"casting": casting, "original": original})
                        self.assertEqual(len(d["sheets"]), max(1, len(x["mothers"])))
                        for s in d["sheets"]:
                            n += 1
                            t = json.dumps(s, ensure_ascii=False)
                            for bad in ("None,", "None mm", "nan", "\u2014", "\u2013", "{kg:None"):
                                self.assertNotIn(bad, t)
                            if key == "plaster_piece":  # its pieces aren't counted here, so there is nothing to pour yet
                                self.assertIn("Show the plaster pieces under Mold box", s["steps"][-1]["text"])
                            else:
                                self.assertGreater(len(s["steps"]), 4)
                            if x["verdict"] == "unsuitable":
                                self.assertTrue(s["risks"][0]["text"].startswith("Unsuitable. "), t)
        self.assertGreater(n, 3000)

    def test_unknown_stays_unknown(self):
        bare = copy.deepcopy(DATA)  # the facts blanked, so this holds whatever the makers go on to publish
        for k in ("recoat", "mix_ratio"):
            for mat in bare["materials"].values():
                mat["facts"].pop(k, None)
        bare["castings"]["concrete"].pop("cure", None)
        bare["castings"]["wax"]["density_g_cc"] = {"value": None, "source": None}
        bare["materials"]["latex"]["original"].clear()
        bare["materials"]["latex"]["risks"] = []
        bare["materials"]["urethane_pour"]["original"].pop("print_fdm", None)
        _, _, d = sheets("latex", data=bare)
        s = d["sheets"][0]
        self.assertIsNone(row(s, "times", "Between coats")["v"])
        self.assertIsNone(row(s, "times", "Concrete set")["v"])
        self.assertIsNone(row(s, "release", "Release, original")["v"])
        _, _, d = sheets("plaster_piece", data=bare, inputs={"casting": "wax"})
        self.assertIsNone(row(d["sheets"][0], "times", "Wax set")["v"])  # no maker's figure for wax
        self.assertEqual(item(d["sheets"][0], "Wax")["amount"][1], {"v": None, "k": "Weight"})
        _, _, d = sheets("urethane_pour", data=bare, inputs={"original": "print_fdm"})
        self.assertIsNone(row(d["sheets"][0], "release", "3D print, filament")["v"])
        self.assertIsNone(item(d["sheets"][0], "Mix ratio")["amount"][0]["v"])
        m = shape(closed=False)
        self.assertIn("holes", item(sheets("latex", m)[2]["sheets"][0], "Concrete")["amount"][0]["v"])

    def test_the_makers_figures_print_and_only_data_sheets_go_unmarked(self):
        s = sheets("silicone_pour", inputs={"casting": "plaster"})[2]["sheets"][0]
        self.assertEqual((row(s, "times", "Working time")["v"], row(s, "times", "Working time")["mark"]), ("45 minutes", False))
        self.assertEqual(item(s, "Mix ratio")["amount"][0]["v"], "1A:1B by volume, 100A:96B by weight")
        set_ = row(s, "times", "Plaster set")
        self.assertEqual((set_["v"], set_["mark"]), ("45 to 75 minutes to set", False))
        s = sheets("silicone_pour")[2]["sheets"][0]
        self.assertTrue(row(s, "times", "Concrete set")["mark"])  # from a maker's guide, not a data sheet
        for key in DATA["materials"]:  # the screen has no label for these, so the advisor leaves them to the sheet
            self.assertFalse(set(sheets(key)[1]["facts"]) & set(advisor.SHEET_FACTS))

    def test_a_fact_added_to_the_data_shows(self):
        d = copy.deepcopy(DATA)
        d["materials"]["latex"]["facts"]["recoat"] = {"value": "4 hours", "source": "hx974"}
        d["sources"]["hx974"]["how"] = "search excerpt"
        r = row(sheets("latex", data=d)[2]["sheets"][0], "times", "Between coats")
        self.assertEqual((r["v"], r["mark"]), ("4 hours", True))
        d["sources"]["hx974"]["how"] = "data sheet"
        self.assertFalse(row(sheets("latex", data=d)[2]["sheets"][0], "times", "Between coats")["mark"])
        self.assertFalse(sheets("latex", data=d)[2]["sheets"][0]["materials"][0]["mark"])
        d["sources"]["hx974"]["how"] = "web page"
        self.assertTrue(sheets("latex", data=d)[2]["sheets"][0]["materials"][0]["mark"])

    def test_made_by_hand(self):
        for key, mother in (("latex", "plaster"), ("latex", "fiberglass")):
            s = next(s for s in sheets(key)[2]["sheets"] if mother is None or s["mother"]["id"] == mother)
            self.assertEqual(s["parts"]["title"], "Printed shims")
            self.assertIn("Not counted yet", s["parts"]["none"])  # nothing shown, so nothing is guessed
            self.assertTrue(any("Hand-laid mother mold" in q["text"] for q in s["steps"]))

    def test_choices_for_this_scan(self):
        cards = [{"point": [1, 2, 3], "out": [1, 0, 0], "top": 30}] * 2
        sp = [{"kind": "pour", "d": 20}, {"kind": "vent", "d": 6}, {"kind": "vent", "d": 6}]
        s = next(s for s in sheets("latex", seam_cards=cards, webs=1, spouts=sp, insert={"silicone_l": 0.25}, pieces=3, mother_pieces={"printed": 3})[2]["sheets"] if s["mother"]["id"] == "printed")
        self.assertEqual(row(s, "facts", "Added")["v"], "2 seam cards, 1 gap web, 1 pour spout, 20 mm across, 2 vents, 6 mm across, silicone insert")
        self.assertIn("3 pieces", row(s, "facts", "Mother mold")["v"])
        self.assertEqual(numbers(item(s, "Silicone for the insert")), [("l", 0.25)])
        self.assertTrue(any("insert mold" in q["text"] for q in s["steps"]))
        self.assertEqual(s["parts"]["extra"], ["Seam card 1", "Seam card 2"])

    def test_cord_for_either_shell(self):
        built = {"pieces": 2, "plates": 1, "parts": ["Shell 1", "Shell 2"], "file": "shell.3mf", "hole_d_mm": 6, "standing": {"state": "current", "text": None}}
        for more, want in (({"channels": 16, "notches": 0}, "16 channels, 6 mm"), ({"channels": 0, "notches": 9}, "9 cord notches")):
            d = sheets("latex", shell=dict(built, **more))[2]
            self.assertEqual(item(d["sheets"][d["start"]], "Bungee cord")["amount"][0]["v"], want)
        d = sheets("latex", shell=dict(built, channels=16, standing={"state": "old", "text": "Out of date."}))[2]
        self.assertFalse([q for q in d["sheets"][d["start"]]["materials"] if q["what"] == "Bungee cord"])

    def test_record_has_the_result_forms_fields(self):
        r = sheets("latex")[2]["sheets"][0]["record"]
        self.assertEqual((r["outcomes"], r["failures"]), (list(results.OUTCOMES.values()), list(results.FAILURES.values())))
        self.assertIn("Coats", r["fields"])

    def test_same(self):
        self.assertTrue(sheet.same({"a": [1, 2.01, "x"], "b": None}, {"a": [1.02, 2, "x"], "b": None}))
        for a, b in ((1, 2), ([1], [1, 2]), ({"a": 1}, {"b": 1}), (True, False), (None, 0), ("a", 1)):
            self.assertFalse(sheet.same(a, b))


def specs(y=0.7):
    p, n = [0, y, 0], [0, 1, 0]
    sl = {"point": [0, 0, 40], "normal": [1, 0, 0], "alt": None, "why": "top"}
    return {"cuts": [{"id": 1, "point": p, "normal": n, "scope": []}], "frame": [[1, 0, 0], [0, 1, 0]], "insert": None,
            "pieces": [{"id": "0.1p", "hs": [[p, n]], "pull": n, "order": 1, "slice": sl}, {"id": "0.1n", "hs": [[p, [0, -1, 0]]], "pull": [0, -1, 0], "order": 2}]}


class _Engine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.home, "Documents"))
        os.environ["HOME"] = os.environ["USERPROFILE"] = cls.home
        import mold_shell as ms
        import server
        import shapes
        cls.sv = server
        shapes.clear()
        path = os.path.join(cls.home, "m.stl")
        ms._write_stl(path, *ms._world_tris(shapes.mushroom(0.6)))
        with open(path, "rb") as f:
            cls.stl = f.read()

    def sheet(self, method, **v):
        d = self.sv.SHEETS[self.sv.job_sheet(dict(v, method=method))["id"]]
        return d["sheets"][d["start"]]


class Shell(_Engine):
    def test_built_then_changed(self):
        sv, a = self.sv, specs()
        sv.job_load(self.stl, "Long name with, commas & <tags> and a great many words so it has to wrap.stl")
        x = next(m for m in sv.job_advise({})["methods"] if m["id"] == "latex")
        s = self.sheet("latex", shell=a)
        self.assertEqual((s["mother"]["id"], s["parts"].get("none")), (x["mothers"][0]["id"], "Not built yet."))
        plan = {"model": "original", "material": "latex", "thickness_mm": x["amount"]["thickness_mm"], "clearance_mm": 0.5}
        sv.job_prep("skin", plan)
        r = sv.job_build(a["cuts"], sv.load_settings(), a["pieces"], a["frame"])

        def standing(**v):
            return self.sheet("latex", **dict({"shell": a}, **v))["parts"]["standing"]
        s = self.sheet("latex", shell=a)
        self.assertEqual(s["mother"]["id"], "printed")
        self.assertEqual(s["parts"]["standing"]["state"], "current", s["parts"])
        self.assertEqual(s["parts"]["list"], ["Shell 1", "Shell 2", "Test slice"])
        self.assertEqual((s["parts"]["plates"], s["parts"]["built_at"]), (len(r["plates"]), r["built_at"]))
        self.assertIn(f"{r['channels']} channels", item(s, "Bungee cord")["amount"][0]["v"])
        self.assertTrue(any("Pieces come off in this order: 1, then 2." in q["text"] for q in s["steps"]))
        self.assertAlmostEqual(dict(numbers(s["materials"][0]))["kg"], x["amount"]["kg"], places=3)
        other = self.sheet("urethane_brush", shell=a)["parts"]["standing"]  # three times as thick: that shell can't go round it
        self.assertEqual((other["state"], other["text"]), ("old", f"Built for another skin: brushed latex, {plan['thickness_mm']:g} mm."))
        self.assertEqual(standing(shell=specs(5))["text"], "Out of date: the cuts changed after these parts were built.")
        self.assertEqual(standing(shell=None)["state"], "current")  # no cuts on the screen to compare
        sv.save_settings(dict(sv.load_settings(), wall_mm=9))
        self.assertIn("the settings", standing()["text"])
        sv.save_settings(dict(sv.load_settings(), wall_mm=sv.DEFAULT_SETTINGS["wall_mm"], mask_t_mm=2))
        self.assertEqual(standing()["state"], "current")  # the paint mask has nothing to do with the shell
        sv.job_prep("skin", dict(plan, thickness_mm=5))
        self.assertIn("the planned skin", standing()["text"])
        sv.job_prep("undo")
        name = sv.STATE["name"]
        sv.job_load_recent(name)
        self.assertEqual(standing()["state"], "current")
        sv.job_prep("scale", 1.2)
        self.assertIn("the model", standing()["text"])
        self.assertFalse(any("order: 1" in q["text"] for q in self.sheet("latex", shell=a)["steps"]))
        sv.job_prep("undo")
        self.assertEqual(standing()["state"], "current")
        # a build from before build sheets
        os.remove(os.path.join(sv.STATE["folder"], sv.BUILT_FILE))
        sv.keep_build(name, sv.STATE["folder"], r, sv.PREVIEW_DIR)
        self.assertEqual(standing()["state"], "unknown")
        self.assertEqual(self.sheet("latex", shell=a)["parts"]["list"], ["Shell 1", "Shell 2", "Test slice"])
        sv.job_build(a["cuts"], sv.load_settings(), a["pieces"], a["frame"], slices_only=True)  # clears the shell away
        self.assertEqual(self.sheet("latex", shell=a)["parts"]["none"], "Not built yet.")


class Box(_Engine):
    def test_built_box(self):
        sv, spec = self.sv, {"method": "urethane_pour", "kind": "halves"}
        sv.job_load(self.stl, "Box.stl")
        x = next(m for m in sv.job_advise({})["methods"] if m["id"] == "urethane_pour")
        s = self.sheet("urethane_pour", box=spec)
        self.assertAlmostEqual(dict(numbers(s["materials"][0]))["l"], x["amount"]["l"], places=3)
        self.assertEqual(s["parts"]["none"], "Not built yet.")
        r = sv.job_box_preview(spec)
        s = self.sheet("urethane_pour", box=spec)
        self.assertEqual(numbers(s["materials"][0])[0], ("l", r["pours"][0]["l"]))
        self.assertIn("not built yet", s["materials"][0]["note"])
        b = sv.job_box_build(spec, sv.load_settings())
        s = self.sheet("urethane_pour", box=spec)
        self.assertEqual(s["parts"]["standing"]["state"], "current")
        got = numbers(s["materials"][0])
        self.assertEqual(got[:4], [(u, p[u]) for p in b["box"]["pours"] for u in ("l", "kg")])
        self.assertAlmostEqual(got[4][1], sum(p["l"] for p in b["box"]["pours"]), places=3)
        texts = [q["text"] for q in s["steps"]]
        self.assertEqual([t for t in texts if t in b["box"]["steps"]], b["box"]["steps"])
        self.assertEqual(len(s["parts"]["list"]), b["pieces"])
        # another rubber, a wider wall, more waste, a changed limit
        self.assertIn("poured urethane rubber", self.sheet("silicone_pour", box=spec)["parts"]["none"])
        self.assertIn("the box choices", self.sheet("urethane_pour", box=dict(spec, wall_mm=20))["parts"]["standing"]["text"])
        sv.advisor_limits({"limits": {"waste_pct": 30}})
        s = self.sheet("urethane_pour", box=spec)
        self.assertEqual(s["parts"]["standing"]["state"], "current")
        self.assertAlmostEqual(numbers(s["materials"][0])[0][1] / got[0][1], 1.30 / 1.15, delta=0.001)
        sv.advisor_limits({"limits": {"box_wall_mm": 8}})
        self.assertIn("the limits", self.sheet("urethane_pour", box=spec)["parts"]["standing"]["text"])
        sv.advisor_limits({"reset": True})
        sv.job_prep("scale", 1.1)
        s = self.sheet("urethane_pour", box=spec)
        self.assertIn("the model", s["parts"]["standing"]["text"])
        self.assertEqual(len(numbers(s["materials"][0])), 2)  # the advisor's estimate for the model as it is now


class Scan(_Engine):
    def test_page_and_webs(self):
        sv = self.sv
        sv.job_load(self.stl, "Web.stl")
        latex = sv._latex()
        self.assertEqual(int(latex["webs"]), 0)
        sv._scan_push(sv._scan_snap(latex))
        sv._set_webs(latex, 2)
        self.assertIn("2 gap webs", row(self.sheet("latex"), "facts", "Added")["v"])
        sv.job_prep("undo")
        self.assertEqual(int(sv._latex()["webs"]), 0)
        sid = sv.job_sheet({"method": "latex", "picture": "data:image/png;base64,AA=="})["id"]
        page = sv.sheet_page(sid)
        self.assertIn('"picture": "data:image/png', page)
        self.assertNotIn("/*SHEET*/", page)
        self.assertNotIn("home", page.split("window.SHEET = ")[1].split("</script>")[0].lower().replace("holden", ""))  # no folder paths
        sv.SHEETS[sid]["sheets"][0]["name"] = "</script><b>"
        self.assertNotIn("</script><b>", sv.sheet_page(sid))
        self.assertIn('"gone": true', sv.sheet_page("nope"))
        with self.assertRaises(RuntimeError):
            sv.sheet_pdf({"id": "nope", "port": 1})
        with self.assertRaises(RuntimeError):
            self.sheet("lead")
        with self.assertRaises(RuntimeError):
            sv.job_sheet({"method": "latex", "scan": "Another"})

    def test_pictures_come_after_the_words(self):
        sv = self.sv
        sv.job_load(self.stl, "Pics.stl")
        sid = sv.job_sheet({"method": "latex", "pending": True})["id"]
        self.assertEqual({k: sv.sheet_state(sid)[k] for k in ("rev", "pending")}, {"rev": 1, "pending": True})
        sv.sheet_progress({"id": sid, "text": "Working"})
        self.assertEqual(sv.sheet_state(sid)["progress"], "Working")
        jpg = "data:image/jpeg;base64,AA=="
        again = sv.job_sheet({"method": "latex", "id": sid, "pieces_picture": jpg, "compare": {"data": jpg, "extra": 1}})["id"]
        self.assertEqual(again, sid)  # the open window keeps its address
        sv.sheet_progress({"id": sid, "done": True})
        d = sv.sheet_data(sid)
        self.assertEqual((d["rev"], d["pending"], d["pieces_picture"], d["compare"], d["photo"]), (2, False, jpg, {"data": jpg}, None))
        self.assertNotIn("folder", d)
        self.assertEqual(sv.sheet_state("nope"), {"gone": True})

    def test_photo_of_the_newest_result_for_this_method(self):
        sv = self.sv
        rows = [{"id": k, "scan": scan, "created": when, "photos": [{"id": "p"}], "result": {"method": method}}
                for k, scan, when, method in (("old", "Pics", "2026-01-01", "latex"), ("new", "Pics", "2026-02-01", "latex"),
                                              ("other", "Elsewhere", "2026-03-01", "latex"), ("rubber", "Pics", "2026-04-01", "silicone_pour"))]
        path = os.path.join(tempfile.mkdtemp(), "p.jpg")
        with open(path, "wb") as f:
            f.write(b"x")
        store = mock.Mock(read=lambda: {"results": rows}, photo=lambda rid, pid: path if rid == "new" else None)
        with mock.patch.object(sv, "_results", lambda: store):
            self.assertEqual(sv._sheet_photo("Pics", "latex"), {"data": "data:image/jpeg;base64,eA==", "date": "2026-02-01"})
            self.assertIsNone(sv._sheet_photo("Pics", "urethane_brush"))

    def test_insert_silicone_is_the_inserts_own(self):
        import insert as ins
        sv = self.sv
        sv.job_load(self.stl, "Ins.stl")
        want = dict(shape="round", w=20, h=30, wall=3, peg_d=10)
        d = sv.SHEETS[sv.job_sheet({"method": "latex", "shell": dict(specs(), insert=want)})["id"]]
        s = next(s for s in d["sheets"] if s["mother"]["id"] == "printed")
        self.assertEqual(numbers(item(s, "Silicone for the insert")), [("l", round(ins.silicone_ml(ins.spec_from(want)) / 1000, 2))])


GROUPS = ("Plain", "Shell", "Box", "Scan")
if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if a.split(".")[0] in GROUPS] or (None if bpy else ["Plain"])
    ok = unittest.main(argv=[sys.argv[0]] + (names or []), exit=False, verbosity=1).result.wasSuccessful()
    sys.stdout.flush()
    os._exit(0 if ok else 1)
