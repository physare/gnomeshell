"""The build sheet: one method for the loaded model, as a page for the bench.

It gathers what was already worked out (the advisor's amounts, the mold box's
own steps, the planned skin, the parts as built) and puts it in order. A fact
that wasn't found stays None, which the page prints as "Not published" with a
line to write on. mark is True for a fact not yet confirmed against the maker's
data sheet. The order of the work is our judgment.

Text keeps lengths as "12 mm", and weights and volumes as {kg:1.2} and {l:3.4},
like the advisor's; the page shows them in the person's units."""
import re

import advisor
import estimate
import handlaid
import results

CONFIRMED = "data sheet"  # what a source's `how` says once its full data sheet was read
AGENT = re.compile(r"release agent|castor oil|separator|\bseal|\bsoak", re.I)
OLD_BUILD = "Built before build sheets kept track of changes. Check the parts against this model."
CHANGED = {"model": "the model", "skin": "the planned skin", "spouts": "the spouts", "cuts": "the cuts", "insert": "the insert",
           "seam_cards": "the seam cards", "flap_room": "the room for the seam cards' flaps", "two_piece": "the two-piece skin", "settings": "the settings", "spec": "the box choices", "mother": "the mother mold's material", "limits": "the limits"}
SEAM_WHAT = {"glove": "in one piece", "slit": "along one seam"}


def _n(k, w):
    return f"{k} {w}{'' if k == 1 else 's'}"


def _kg(v):
    return None if v is None else f"{{kg:{v:.4f}}}"


def _l(v):
    return None if v is None else f"{{l:{v:.4f}}}"


def _and(a):
    return a[0] if len(a) == 1 else ", ".join(a[:-1]) + " and " + a[-1]


# ------------------------------------------------------------ built, and still right?

def same(a, b, tol=0.05):
    """The same choices, give or take the rounding of a file."""
    if isinstance(a, bool) or isinstance(b, bool) or isinstance(a, str) or a is None or b is None:
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= tol
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k], tol) for k in a)
    return False


def same_shape(a, b):
    """Two measurements of a shape (see server._shape_key): the same model."""
    return bool(a and b) and a[0] == b[0] and same(a[1:-1], b[1:-1], 0.05) and abs(a[-1] - b[-1]) <= 1 + 1e-4 * abs(a[-1])


def changes(built, now):
    """What is different now from when the parts were built. now may leave a
    choice out when the screen no longer has it."""
    out = []
    for k, v in now.items():
        if not (same_shape(built.get(k), v) if k == "model" else same(built.get(k), v)):
            out.append(k)
    return out


def standing(built, now):
    """{"state": "current" | "old" | "unknown", "text"} for parts built before."""
    if not built.get("inputs"):  # built by a version that didn't keep them
        d, e = built.get("scan_dims"), now.get("dims")
        if d and e and not same(sorted(d), sorted(e), 0.3):
            return {"state": "old", "text": "Out of date: the model changed after these parts were built."}
        return {"state": "unknown", "text": OLD_BUILD}
    diff = changes(built["inputs"], {k: v for k, v in now.items() if k != "dims"})
    if not diff:
        return {"state": "current", "text": None}
    return {"state": "old", "text": f"Out of date: {_and([CHANGED[k] for k in diff])} changed after these parts were built."}


def other_skin(plan, method, data):
    """Why a shell built round a skin planned in another material doesn't fit
    this method, or None. A shell round a finished skin fits what was scanned."""
    if not plan or plan.get("model") != "original" or plan.get("material") == method or plan.get("material") not in data["materials"]:
        return None
    return {"state": "old", "text": f"Built for another skin: {data['materials'][plan['material']]['name'].lower()}, {plan['thickness_mm']:g} mm."}


# ------------------------------------------------------------ the sheet

class _Sheet:
    def __init__(self, advice, x, data, ctx):
        self.a, self.x, self.data, self.c = advice, x, data, ctx
        self.m, self.inp = advice["measures"], advice["inputs"]
        self.mat = data["materials"][x["id"]]
        self.kind = results.kind(x["id"])
        self.casting = data["castings"][self.inp["casting"]]
        self.gaps = len(self.m["gaps_cm2"])

    def mark(self, source):
        s = self.data["sources"].get(source) if source else None
        return not s or s.get("how") != CONFIRMED

    def fact(self, key, unit="", facts=None):
        """(text, not confirmed) for a fact, or (None, False) if it wasn't found."""
        f = (facts or self.mat["facts"]).get(key) or {}
        t = advisor._span(f.get("value"), unit)
        return (None, False) if t is None else (t, self.mark(f.get("source")))

    def row(self, k, v, mark=False, **kw):
        return dict({"k": k, "v": v, "mark": bool(mark and v is not None)}, **kw)

    # what the amounts are

    def amount(self):
        """(the advisor's amount for this method, the skin thickness planned if it's not the usual one)"""
        p, two = self.c.get("skin") or {}, self.two()
        if two and two.get("amount"):  # both rubber edges included
            return two["amount"], None if same(p["thickness_mm"], self.x["amount"]["thickness_mm"], 1e-6) else p["thickness_mm"]
        if self.kind == "brushed" and p.get("model") == "original" and p.get("material") == self.x["id"] and \
                not same(p["thickness_mm"], self.x["amount"]["thickness_mm"], 1e-6):
            return advisor.planned_amount(self.x["id"], self.m, self.data, p["thickness_mm"]), p["thickness_mm"]
        return self.x["amount"], None

    def mother_pieces(self):
        """How many pieces this sheet's mother mold comes in, as the engine made it: counted on the
        preview (mother_pieces: {"printed": n}), on the printed shell as built, or on the hand-laid
        one with its shims. Never the number of cuts, since one cut piece can take the shell in two
        places. None: not counted."""
        if self.mother["id"] != "printed":
            return self.hand["pieces"] if self.hand else None
        n = (self.c.get("mother_pieces") or {}).get("printed")
        s = self.c.get("shell")
        if not n and s and s["standing"]["state"] == "current":
            n = s.get("pieces")
        return n

    def two(self):
        """The flange and the two halves planned for this method, if there are any."""
        return self.c.get("two") if self.kind == "brushed" else None

    def cast(self):
        """What one cast takes: (mm³ or None, kg or None). The silicone insert takes up part of the mold."""
        m = self.m
        if not m["closed"]:
            return None, None
        v = m["volume_mm3"] if m.get("fill_mm3") is None else m["fill_mm3"]  # with what stands in the spouts
        if self.insert_on():
            v = max(0.0, v - self.c["insert"].get("displaced_mm3", 0.0))
        return v, advisor.cast_kg(v, self.inp["casting"], self.data, wet=True)

    def make(self, mother=None):
        self.mother = mother
        self.amt, self.own_thick = self.amount()
        self.box = self.c.get("box") if self.kind in ("poured", "rigid") else None
        self.shell = self.c.get("shell") if mother and mother["id"] == "printed" else None
        self.hand = (self.c.get("hand") or {}).get(mother["id"]) if mother and self.kind == "brushed" else None
        self.listed = self.release()
        return {"method": {"id": self.x["id"], "name": self.x["name"], "verdict": self.x["verdict"]}, "name": self.c["name"],
                "mother": mother and {"id": mother["id"], "name": mother["name"]},
                "facts": self.facts(), "materials": self.materials(), "times": self.times(), "release": self.listed,
                "steps": self.steps(), "risks": self.risks(), "parts": self.parts(), "record": self.record()}

    # ---- the head

    def _seams(self):
        """How the skin is parted, as it is set up for this method. None: as the advice has it."""
        two = self.two()
        n = two and (two.get("pieces") or 2)
        return None if not two else "Two-piece skin, printed flange" if n == 2 else f"{'Three' if n == 3 else 'Four'}-piece skin, {_n(n - 1, 'printed flange')}"

    def facts(self):
        m, x, c = self.m, self.x, self.c
        out = [self.row("Size", " × ".join(f"{v:g}" for v in m["dims"]) + " mm", dims=[float(v) for v in m["dims"]]), self.row("Method", x["name"]),
               self.row("Seam plan", self._seams() or x["seam"]["name"])]
        if self.mother:
            n, h = self.mother_pieces(), self.hand
            out.append(self.row("Mother mold", self.mother["name"] + (f", {_n(n, 'piece')}" if n else ", preview the pieces to count them") + (", not ready" if h and not h["ready"] else "")))
            if h:
                out.append(self.row("Shims", ", ".join([_n(len(h["shims"]), "printed shim")] + ([_n(h["keys"], "key")] if h["keys"] else []) + ([_n(h["bolts"], "bolt")] if h["bolts"] else [])) if h["shims"] else "None needed"))
        else:
            out.append(self.row("Mother mold", "None needed"))
        spot = (self.box or {}).get("pour") if self.kind == "poured" and (self.box or {}).get("kind") != "face" else None
        if spot:
            own = f", {spot['d']:g} mm across" if spot.get("d") else ""
            out.append(self.row("Pour opening", {"hand": "Placed by hand", "suggested": "Suggested place", "spouts": "The model's own spouts"}.get(spot["by"], "Through the base") + own))
        if self.kind == "rigid":
            b = self.box
            out.append(self.row("Pieces", ", ".join([_n(b["pieces"], "plaster piece")] + ([_n(len(b["dams"]), "printed dam")] if b["dams"] else []) + ([_n(len(b["fillers"]), "printed filler")] if b.get("fillers") else []) + ([_n(b["keys"], "key")] if b["keys"] else [])) if b else
                                "Not counted. " + (c.get("box_trouble") or "Show the plaster pieces under Mold box first.")))
        if self.kind == "brushed":
            p = c.get("skin") or {}
            out.append(self.row("Model loaded", "Original" if p.get("model") == "original" else "Finished skin"))
            if self.shell_from_plan():
                out.append(self.row("Planned skin", f"{p['thickness_mm']:g} mm + {p['clearance_mm']:g} mm clearance"))
        out += [self.row("Original", self.data["originals"][self.inp["original"]]), self.row("Casting", f"{self.casting['name']}, {_n(self.inp['casts'], 'cast')}")]
        v = self.extras()
        if v:
            out.append(self.row("Added", ", ".join(v)))
        return out

    def shell_from_plan(self):
        p = self.c.get("skin") or {}
        return p.get("model") == "original" and p.get("material") == self.x["id"]

    def extras(self):
        """The insert, seam cards, webs, spouts and vents chosen for this scan."""
        c, out = self.c, []
        cards = c.get("seam_cards") or []
        if cards and self.kind == "brushed":
            out.append(_n(len(cards), "seam card"))
        if c.get("webs"):
            out.append(_n(c["webs"], "gap web"))
        if c.get("webs_placed"):
            out.append(f"{_n(c['webs_placed'], 'gap web')} placed but not added")
        for kind, w in (("pour", "pour spout"), ("vent", "vent")):
            s = [q for q in c.get("spouts") or [] if q.get("kind", "pour") == kind]
            if s:
                out.append(f"{_n(len(s), w)}, {_and(sorted({format(float(q['d']), 'g') for q in s}, key=float))} mm across")
        if self.insert_on():
            out.append("silicone insert")
        return out

    def insert_on(self):
        return bool(self.mother and self.mother["id"] == "printed" and self.c.get("insert"))

    # ---- what to get and mix

    def materials(self):
        out, a, F = [], self.amt, self.mat["facts"]
        waste = f"{self.data['limits']['waste_pct']['value']:g}% waste included"
        rho = self.mark((F.get("density_g_cc") or {}).get("source"))

        def add(what, product, amount, note=None, mark=False, product_mark=False):
            amount = amount if isinstance(amount, list) else [amount]
            out.append({"what": what, "product": product, "amount": [{"v": v, "k": k} for v, k in (q if isinstance(q, tuple) else (q, None) for q in amount)],
                        "note": note, "mark": bool(mark and amount[0] is not None)})
        both = lambda l, kg: f"{_l(l)}, {_kg(kg)}"  # noqa: E731
        if self.kind == "poured" and self.box:
            pours = self.box["pours"]
            rows = [(both(p["l"], p["kg"]), None) for p in pours]
            if len(pours) > 1:
                rows = [(rows[0][0], "First half"), (rows[1][0], "Second half"), (both(sum(p["l"] for p in pours), sum(p["kg"] for p in pours)), "Both")]
            add("Rubber", self.mat["example"], rows, f"For the {'mold box as built' if self.box['built'] else 'mold box as shown, not built yet'}. {waste}.", rho)
        elif self.kind == "poured":
            add("Rubber", self.mat["example"], both(a["l"], a["kg"]), f"Estimate for a square box around the model. {waste}.", rho)
        elif self.kind == "rigid":
            wp, b = F["water_per_100"], self.box
            each = lambda kg, water: f"{_kg(kg)} plaster, {_kg(water)} water"  # noqa: E731
            if b:  # from the pieces themselves
                rows = [(each(p["kg"], p["water_kg"]), f"Piece{'s' if len(k) > 1 else ''} {_and([str(q) for q in k])}") for p, k in zip(b["pours"], b["pour_pieces"])]
                rows = rows + [(each(sum(p["kg"] for p in b["pours"]), sum(p["water_kg"] for p in b["pours"])), "Total")] if len(rows) > 1 else [(rows[0][0], None)]
                note = f"For the plaster pieces as {'built' if b['built'] else 'shown, not built yet' if b['ready'] else 'shown, which are not ready to use'}. {waste}."
            else:
                rows, note = [(_kg(a["kg"]), "Dry plaster"), (_kg(a["kg"] * wp["value"] / 100), "Water")], f"Estimate from the model's surface. {waste}."
            add("Plaster", self.mat["example"], rows, f"{note} {wp['value']:g} parts water to 100 plaster by weight.", rho)
        else:
            two = self.two()
            edges = f"All coats, {'both halves' if self.halves() == 2 else 'all pieces'}. The flanges take {both(two['edges']['l'], two['edges']['kg'])} of it. " if two and two.get("edges") else "All coats. "
            add("Liquid latex" if self.x["id"] == "latex" else "Rubber", self.mat["example"], both(a["l"], a["kg"]), f"{edges}{waste}.", rho)
        if self.mat["rubber"] in ("urethane", "silicone"):
            t, mk = self.fact("mix_ratio")
            add("Mix ratio", self.mat["example"], t, None, mk)
        mo = self.mother
        if mo and mo["id"] == "printed":
            s = self.shell
            add("Mother mold", mo["example"], "Set by the slicer", f"{_n(s['pieces'], 'shell part')} on {_n(s['plates'], 'plate')}." if s and s["standing"]["state"] != "old" else None)
            if s and s["standing"]["state"] != "old" and (s.get("channels") or s.get("notches")):
                add("Bungee cord", None, f"{_n(s['channels'], 'channel')}, {s['hole_d_mm']:g} mm" if s.get("channels") else f"{s['notches']} cord notch{'' if s['notches'] == 1 else 'es'}")
        elif mo:
            w, rm = mo["weight_kg"], self.mark((mo["facts"].get("density_g_cc") or {}).get("source"))
            if mo["id"] == "fiberglass":
                mat, resin, l = estimate.laminate(mo, self.m, 1 + self.data["limits"]["waste_pct"]["value"] / 100)  # noqa: E741
                add("Fiberglass mat", "1.5 oz chopped strand mat", _kg(mat), f"{self.data['limits']['fiberglass_layers']['value']:g} layers. {waste}.", rm)
                add("Fiberglass resin", "Polyester resin and MEKP hardener", both(l, resin), f"{waste}. Hardener as the resin's label says.", rm)
            elif mo["id"] == "paste":  # a plastic: what is mixed is what is left
                add("Mother mold", mo["example"], _kg(w * (1 + self.data["limits"]["waste_pct"]["value"] / 100)), f"{waste}.", rm)
            else:
                add("Mother mold", mo["example"], None, f"The finished shell weighs about {_kg(w)}." if w else None)
            if mo["id"] == "plaster":
                add("Glass fiber", None, None)
        h = self.hand
        if h and h["shims"]:
            add("Mother mold hardware", None, [f"{_n(h['bolts'], 'bolt')} with nuts and washers for {h['hole_mm']:g} mm holes, longer than {h['bolt_mm']:g} mm" if h["bolts"] else "Clamps for the flanges", "Clay to hold the shims and fill the gaps"])
        if self.insert_on():
            add("Silicone for the insert", None, _l(self.c["insert"]["silicone_l"]), "No waste added.")
        b = self.box
        if b:
            h = []
            if b.get("screws"):
                h.append(f"{_n(b['screws'], 'screw')} for {b['screw_mm']:g} mm holes")
            if b.get("fillers"):
                h.append(f"{_n(b['filler_screws'], 'screw')} for the fillers, {b['screw_mm']:g} mm holes, longer than {b['filler_screw_mm'][0]:g} mm and no longer than {b['filler_screw_mm'][1]:g} mm")
            h.append(f"{_n(b['straps'], 'strap')}, {b['strap_mm']:g} mm round, or {b['rods']} threaded rods, 1/4 in or M6, longer than {b['rod_mm']:g} mm")
            add("Box hardware", None, h)
        vol, kg = self.cast()
        vol, src = None if vol is None else vol / 1e6, (self.casting.get("wet_density_g_cc") or self.casting["density_g_cc"]).get("source")
        note = "Each cast, around the insert. No waste added." if self.insert_on() else "Each cast. No waste added."
        if vol is None:
            add(self.casting["name"], self.casting["density_g_cc"].get("note"), "Unknown, the mesh has holes")
        elif kg is None:
            add(self.casting["name"], None, [(_l(vol), None), (None, "Weight")], note)
        else:
            add(self.casting["name"], None, both(vol, kg), note, self.mark(src))
        return out

    # ---- thickness and times

    def times(self):
        a, F, out = self.amt, self.mat["facts"], []
        t = f"{a['thickness_mm']:g} mm"
        if self.kind == "brushed":
            src = F["thickness_mm"].get("source")
            out.append(self.row("Skin thickness", t + (" planned" if self.own_thick else ""), not self.own_thick and self.mark(src)))
            out.append(self.row("Coats", a["coats"] + (", each half" if self.halves() == 2 and self.two() else ", each piece" if self.two() else ""), self.mark(F["coats"].get("source"))))
            out.append(self.row("Between coats", *self.fact("recoat")))
        elif self.kind == "poured":
            b = self.box
            if b:
                out.append(self.row("Rubber", f"{b['spec']['wall_mm']:g} mm wall, {b['spec']['depth_mm']:g} mm deep"))
            else:
                out.append(self.row("Rubber wall", t, self.mark(F["thickness_mm"].get("source"))))
        else:
            out.append(self.row("Wall", f"{self.box['spec']['wall_mm']:g} mm, at its thinnest" if self.box else t + ", set under Limits"))
        if self.mat["rubber"] in ("urethane", "silicone"):
            out.append(self.row("Working time", *self.fact("pot_life")))
        cure = self.fact("cure")
        setting = (self.mat["facts"].get("cure") or {}).get("set")  # kept apart, so it isn't taken for the drying time
        if setting and cure[0]:
            cure = (f"Sets in {setting}, then {cure[0]}", cure[1])
        out.append(self.row("Set and dry" if self.kind == "rigid" else "Full cure" if self.x["id"] == "latex" else "Cure", *cure))
        mo = self.mother
        if mo and mo["id"] != "printed":
            limit, h = mo["id"] == "plaster", self.hand
            if h and mo["id"] == "bandage":  # its figure is in layers; the shell is worked out in mm
                out.append(self.row("Mother mold wall", h["why"]))
            out.append(self.row("Mother mold thickness", mo["thickness"] and mo["thickness"] + (", set under Limits" if limit else ""),
                                not limit and self.mark(mo["facts"]["thickness_mm"].get("source"))))
            out.append(self.row("Mother mold set", *self.fact("cure", facts=mo["facts"])))
        r = estimate.ready(self.x, mo, self.data, a["coats"], self.halves())
        t = estimate.ready_text(r)
        out.append(self.row("Mold ready to use", t and t[0].upper() + t[1:] + ("" if r["complete"] else ", incomplete"), any(self.mark(s["source"]) for s in r["steps"] if s["lo"] is not None),
                            sub="Varies with temperature and humidity"))
        out.append(self.row(f"{self.casting['name']} set", *((None, False) if "cure" not in self.casting else (self.casting["cure"].get("value"), self.mark(self.casting["cure"].get("source"))))))
        return out

    def halves(self):
        """How many times the rubber is built up or poured, as planned here (None: as the seam plan has it)."""
        if self.two():
            return self.two().get("pieces") or 2
        return {"halves": 2}.get(self.box["kind"], 1) if self.box else None

    # ---- sealing and release

    def rule(self, group, key):
        r = self.mat[group].get(self.inp[key]) or {}
        return (r.get("text"), self.mark(r.get("source"))) if r.get("text") else (None, False)

    def release(self):
        out = []
        self.used = set()
        o = self.rule("original", "original")
        name = self.data["originals"][self.inp["original"]]
        if self.inp["original"] == "unknown":
            out.append(self.row("Original", "Not noted. Test the rubber on a hidden spot first." if self.mat["rubber"] else "Not noted."))
        else:
            out.append(self.row(name, *o))
        r = next((q for q in self.mat["risks"] if re.search(r"release agent", q["text"], re.I) and "original" in q["text"].lower()), None)
        if r:
            self.used.add(r["text"])
            out.append(self.row("Release, original", r["text"], self.mark(r["source"])))
        elif not (o[0] and re.search(r"release agent|separator", o[0], re.I)):
            out.append(self.row("Release, original", None))
        c = self.rule("casting", "casting")
        out.append(self.row(f"{self.casting['name']}, each cast", *c))
        if not (c[0] and AGENT.search(c[0])):
            out.append(self.row("Release, each cast", None))
        mo = self.mother
        if mo and mo["id"] != "printed":
            q = next((q for q in mo["risks"] if AGENT.search(q["text"])), None)
            if q:
                self.used.add(q["text"])
            out.append(self.row("Release, mother mold", q and q["text"], q and self.mark(q["source"])))
        return out

    # ---- the order of work (judgment, except the mold box's own list)

    def steps(self):
        out = []

        def add(text, boxes=None, names=None):
            out.append({"text": text, "boxes": boxes, "names": names})
        add("Seal and release the original as listed.")
        {"brushed": self._brushed, "poured": self._poured, "rigid": self._rigid}[self.kind](add)
        if self.kind == "rigid" and not (self.box and self.box["ready"]):
            return out  # nothing to pour in it
        if self.hand and not self.hand["ready"]:
            return out
        kg = self.cast()[1]
        add(f"Prepare the mold as listed for each cast, then pour the {self.casting['name'].lower()}" + (f": {_kg(kg)}." if kg is not None else "."))
        add("Let the cast set, take it out, and fill in the mold result.")
        return out

    def _gaps(self, add, what="rubber"):
        if self.gaps:
            add(f"Fill the {_n(self.gaps, 'closed gap')} in the original with a thin web, so the {what} cannot lock through.")

    def _brushed(self, add):
        x, mo, s, c = self.x, self.mother, self.shell, self.c
        if self.two():
            return self._several(add) if self.two().get("work") else self._two(add)
        self._gaps(add)
        cards, sid = c.get("seam_cards") or [], x["seam"]["id"]
        if cards:
            add(f"Stand the {_n(len(cards), 'printed seam card')} against the original where {'it was' if len(cards) == 1 else 'they were'} placed.")
        elif sid == "slit":
            add("Mark where the skin will open. No seam card is placed.")
        if sid in ("two_piece", "multi_piece"):
            add(f"Set up the {x['seam']['name'].lower()} under Skin in pieces on the Mold tab for {'a printed flange, or lay out its seam' if sid == 'two_piece' else 'its printed flanges, or lay out its seams'} by hand.")
        a = self.amt
        coats = [int(q) for q in re.findall(r"\d+", a["coats"])]
        add(f"Brush on {a['coats']}, to {a['thickness_mm']:g} mm.", max(coats) if coats and max(coats) <= 40 else None)
        cure = self.fact("cure")[0]
        add(("Let the skin dry: " if x["id"] == "latex" else "Let the skin cure: ") + (cure + "." if cure else "time not published."))
        if mo["id"] == "printed":
            add("Print the test slice, try it on the skin, then print the shell.")
            add("With the original still inside, close the shell pieces around the skin and hold them with bungee cord.")
        else:
            add("Leave the skin on the original.")
            if not self._laid(add):
                return
        order = mo["id"] == "printed" and s and s["standing"]["state"] != "old" and s.get("order")
        off = f" Pieces come off in this order: {order}." if order else ""
        if sid in ("two_piece", "multi_piece"):
            how = "part the skin at its seams"
        else:
            how = "open the skin at its seam and take out the original" if sid == "slit" else "peel the skin off the original"
        add(f"Take off the mother mold, then {how}.{off}" if mo["id"] == "printed" else f"{how[0].upper()}{how[1:]}.")
        add("Put the skin back in, close the mother mold, and turn its opening up.")
        self._insert(add)

    def _laid(self, add, second=None):
        """A mother mold laid up by hand, up to where it is off again: whether it can be used. second: the steps for the second half of a skin."""
        mo, h = self.mother, self.hand
        if not h:
            add(f"Lay up the {mo['name'].lower()} mother mold in pieces parted along the cuts. Show it under Hand-laid mother mold first, so GnomeShell can count its pieces and shims and list the work.")
            if second:
                add("Let the first half set.")
                second()
                add("Lay up the other half against it, with a release agent between the two.")
            add("Let the mother mold set, then take it off.")
            return True
        if not h["ready"]:
            add("Stop: this mother mold is not ready, for the reasons under Risks. Change the cuts, then make this sheet again.")
            return False
        if h["shims"]:
            add(f"Print the {_n(len(h['shims']), 'shim')}.")
        for t in h["steps"]:
            if t in (handlaid.SECOND, handlaid.REST) and second:
                second()
            else:
                add(t)
        return True

    def _coats(self, add, what):
        a = self.amt
        coats = [int(q) for q in re.findall(r"\d+", a["coats"])]
        add(f"Brush {what} in {a['coats']}, to {a['thickness_mm']:g} mm.", max(coats) if coats and max(coats) <= 40 else None)
        cure = self.fact("cure")[0]
        add(("Let it dry: " if self.x["id"] == "latex" else "Let it cure: ") + (cure + "." if cure else "time not published."))

    def _two(self, add):
        """A skin brushed in two halves against the printed flange."""
        two, mo, s = self.two(), self.mother, self.shell
        slid = [w for w, k in (("feet", two["feet"]), ("clips", two["clips"])) if k]
        n, printed = two["parts"], mo["id"] == "printed"
        held = sum(1 for w in two.get("gaps") or [] if not w["free"])
        if held:
            add(f"Fill the {_n(held, 'closed gap')} the seam does not free with a thin web, so the rubber cannot lock through.")
        add(("Print the flange, its curved parts with supports. Stand it" if any("with supports" in t for t in two["notes"]) else "Print the flange. Stand it") + " against the original on the bench, keys toward the first half." + (f" Slide on the {_and(slid)}." if slid else "") + (" Tape its joints on the back." if n > 1 else ""))
        add("Fill any gap along the original with clay. Release the flange's face and keys.")
        self._coats(add, "the first half, over the original and out to the edge of the flange,")
        if printed:
            add("Print the test slice and the shell.")
            add((f"Slide off the {_and(slid)}. " if slid else "") + "Set the first half of the shell on the first half of the skin, and lay both down on it.")
        elif slid:
            add(f"Slide off the {_and(slid)}. Leave the flange in place.")

        def second():
            add(f"Draw the flange back off its keys and away{', one part at a time' if n > 1 else ''}. Leave the first half in place.")
            add("Put release agent on the bare rubber edge and its sockets, or the halves bond.")
            self._coats(add, "the second half, over the original and the rubber edge,")
        if printed:
            second()
            add("Set the second half of the shell and tie it shut with bungee cord, so both rubber edges are clamped.")
        elif not self._laid(add, second):
            return
        order = printed and s and s["standing"]["state"] != "old" and s.get("order")
        add(("Open the mother mold, part" if printed else "Part") + " the skin at its edge and take out the original." + (f" Pieces come off in this order: {order}." if order else ""))
        add("Put both halves of the skin back in the mother mold, keys into sockets, close it, and turn its opening up.")
        self._insert(add)

    def _several(self, add):
        """A skin brushed in three or four pieces against printed flanges, in the order seams.work gives."""
        two, s, printed = self.two(), self.shell, self.mother["id"] == "printed"
        held = sum(1 for w in two.get("gaps") or [] if not w["free"])
        if held:
            add(f"Fill the {_n(held, 'closed gap')} the seams do not free with a thin web, so the rubber cannot lock through.")
        add("Print the flanges" + (", the test slice and the shell." if printed else "."))

        def put(items):
            for q in items:
                if q["brush"]:
                    k, over = q["brush"]
                    self._coats(add, f"piece {k}, over the original and out over {over},")
                else:
                    add(q["text"].replace("mother mold", "shell").replace("tie it shut", "tie it shut with bungee cord") if printed else q["text"])
        if printed:
            put(two["work"])
        else:  # what is brushed first gets its mother mold while the first flange stands, the rest once all is brushed
            at = [i for i, q in enumerate(two["work"]) if q["mold"]]
            put(two["work"][:at[0]])
            if not self._laid(add, lambda: put(two["work"][at[0] + 1:at[-1]])):
                return
        order = printed and s and s["standing"]["state"] != "old" and s.get("order")
        add(("Open the mother mold, part" if printed else "Part") + " the skin at its edges, the last piece brushed first, and take out the original." + (f" Pieces come off in this order: {order}." if order else ""))
        add("Put all pieces of the skin back in the mother mold, keys into sockets, close it, and turn its opening up.")
        self._insert(add)

    def _insert(self, add):
        if self.insert_on():
            add("Pour silicone into the insert mold, to the brim. Once it sets, tear off the thin wall and slide the insert onto the holder.")
            add("Drop the holder's pegs into the slots, turn it clockwise until it clicks, and run a bungee over each corner tab.")

    def _poured(self, add):
        if not (self.box and self.box["built"]):
            add("Build and print the mold box. GnomeShell sets its screws and vents then.")
        else:
            add("Print the mold box.")
        if (self.box["kind"] if self.box else self.c["plain_kind"]) != "halves":  # two halves part at a gap
            self._gaps(add)
        for t in self.box["steps"] if self.box else self.c["plain_steps"]:
            add(t)

    def _rigid(self, add):
        b = self.box
        if not b:
            self._gaps(add, "plaster")
            add("Show the plaster pieces under Mold box, so GnomeShell can count them and list the pours.")
            return
        if not b["ready"]:
            add("Stop: this mold is not ready, for the reasons under Risks. Change the cuts, then make this sheet again.")
            return
        add(("Print the box" if b["built"] else "Build and print the box") + (", the fillers" if b.get("fillers") and b["dams"] else " and the fillers" if b.get("fillers") else "") + (f"{',' if b.get('fillers') else ''} and the dam{'s' if len(b['dams']) > 1 else ''}." if b["dams"] else "."))
        for t in b["steps"]:
            add(t)

    # ---- risks

    def risks(self):
        stop = lambda r: {"text": "Unsuitable. " + r["text"], "mark": False, "stop": True}  # noqa: E731
        out = [stop(r) for r in self.x["reasons"] if r["points"] <= -100]
        if self.x["verdict"] == "unsuitable" and not out:
            bad = next((r for r in self.x["reasons"] if r["points"] < 0), None)
            if bad:
                out.append(stop(bad))
        if not self.m["closed"]:
            out.append({"text": self.a["unknown"][0], "mark": False})
        if self.kind == "rigid" and self.box:
            out = [{"text": "Not ready. " + t if i == 0 else t, "mark": False, "stop": True} for i, t in enumerate(self.box["stop"])] + out
        if self.hand:
            out = [{"text": "Not ready. " + t if i == 0 else t, "mark": False, "stop": True} for i, t in enumerate(self.hand["stop"])] + out
        given = [r.get("v") for r in self.listed]
        for r in self.mat["risks"] + (self.mother["risks"] if self.mother else []):
            if r["text"] not in self.used:
                out.append({"text": r["text"], "mark": self.mark(r["source"])})
        two = self.two()
        if two:
            out += [{"text": t, "mark": False} for t in two["notes"]]
        if self.box:
            if self.box.get("lift_kg"):
                out.append({"text": f"The {'wet plaster' if self.kind == 'rigid' else 'rubber'} can lift the original with up to {_kg(self.box['lift_kg'])}. Hold it down.", "mark": False})
            out += [{"text": t, "mark": False} for t in self.box["notes"]]
        if self.hand:
            out += [{"text": t, "mark": False} for t in self.hand["notes"]]
        seen, few = set(given), []
        for r in out:
            if r["text"] not in seen:
                seen.add(r["text"])
                few.append(r)
        return few

    # ---- printed parts

    def parts(self):
        boxed = self.kind in ("poured", "rigid")
        if not boxed and not (self.mother and self.mother["id"] == "printed"):
            return self._shims()
        b = self.c.get("box_built") if boxed else self.shell
        title = "Printed box and dams" if self.kind == "rigid" and (not self.box or self.box["dams"]) else "Printed mold box" if boxed else "Printed mother mold"
        if not b:
            other = self.c.get("box_other") if boxed else None
            t = f"Not built yet. The last mold box was for {other.lower()}." if other else "Not built yet."
            return {"title": title, "by_hand": None, "none": t, "list": [], "standing": None, "file": None, "extra": self._loose_cards()}
        cut = [f"{q['piece'].replace('SHELL_', 'Shell ')} into {q['parts']}" for q in b.get("split") or []]
        notes = [f"Split to fit the printer: {_and(cut)}. Glue the joints" + (" so they do not leak." if boxed else ".")] if cut else []
        laps = [q for q in b.get("split") or [] if q.get("lap_mm")]
        if laps:
            notes.append(f"The parts of a wall overlap by {max(q['lap_mm'] for q in laps):g} mm. Lay the ones with the overlap on the outside down first, spread glue over the whole overlap, and clamp it until it sets.")
        strips = [q for q in b.get("split") or [] if q.get("strips")]
        if strips:
            notes.append(f"A base in parts: glue the parts edge to edge on a flat table, inner face up. Then glue {_and([_n(q['strips'], 'strip') + ' into ' + q['piece'].lower() for q in strips])}, "
                         "in the channels over the joints, and weigh them down until the glue sets. Fill every gap with glue.")
        air = [t for q in laps for t in q.get("supports") or []]
        if air:
            notes.append(f"Print with supports: {_and(air)}.")
        return {"title": title, "by_hand": None, "list": b["parts"], "standing": b["standing"], "built_at": b.get("built_at"), "file": b["file"],
                "plates": b["plates"], "notes": notes, "extra": []}

    def _shims(self):
        """What is printed for a mother mold laid up by hand: only the shims, as saved or still to save."""
        h, b = self.hand, self.c.get("hand_built")
        b = b if b and b["hand"]["mother"] == self.mother["id"] else None
        out = {"title": "Printed shims", "by_hand": None, "list": [], "standing": None, "file": None, "extra": self._loose_cards()}
        if b:
            return dict(out, list=b["parts"], standing=b["standing"], built_at=b.get("built_at"), file=b["file"], plates=b["plates"], notes=[])
        if h and not h["ready"]:
            return dict(out, none="Not saved: this mother mold is not ready.")
        if h and not h["shims"]:
            return dict(out, none="None needed. The mother mold is in one piece.")
        return dict(out, none=f"Not saved yet: {_n(len(h['shims']), 'shim')}." if h else "Not counted yet. Show the mother mold under Hand-laid mother mold first.")

    def _loose_cards(self):
        cards = (self.c.get("seam_cards") or []) if self.kind == "brushed" else []
        two = self.two()
        own = [_n(two["parts"], "flange part")] + [_n(two[k], w) for k, w in (("feet", "flange foot"), ("clips", "flange clip")) if two[k]] if two else []
        own = [t.replace("foots", "feet") for t in own]
        return [f"Seam card {k}" if len(cards) > 1 else "Seam card" for k in range(1, len(cards) + 1)] + own

    # ---- to fill in by hand, the fields of a mold result

    def record(self):
        brushed = self.kind == "brushed"
        return {"fields": ["Product", "Seam", "Mother mold", "Casting material"] + (["Coats"] if brushed else []) + ["Thickness", "Amount mixed", "Casts so far"],
                "outcomes": list(results.OUTCOMES.values()), "failures": list(results.FAILURES.values())}


def make(advice, method, data, ctx):
    """The sheet for one method: {"sheets": [...], "start": n}, one for each
    mother mold it can have (just one when it needs none)."""
    x = next((q for q in advice["methods"] if q["id"] == method), None)
    if x is None:
        raise RuntimeError("Pick a method from the list.")
    S = _Sheet(advice, x, data, ctx)
    ids = [q["id"] for q in x["mothers"]]
    laid = next((k for k in ids if k in (ctx.get("hand") or {})), None)  # the one shown or saved, when there is no printed shell
    start = ids.index("printed") if ctx.get("shell") and "printed" in ids else ids.index(laid) if laid else 0
    return {"sheets": [S.make(q) for q in x["mothers"]] or [S.make()], "start": start}
