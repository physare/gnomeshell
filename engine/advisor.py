"""Mold advisor: ranks complete ways to mold the loaded model, from its own
measurements (measure.py) and the material facts in mold_materials.json.

Each method is a mold material, a seam plan and a mother mold. It starts with
the same points, every rule adds or takes some and says why, and the total
decides the order. A rule can also rule a method out. The limits and points
are our own judgment and live in the data file; limits changed on the Mold
tab are kept in the person's own folder, so an update leaves them alone.

Text for the screen keeps lengths as "12 mm" (the screen shows them in the
person's units) and weights and volumes as {kg:1.2} and {l:3.4}."""
import json
import math
import os

DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mold_materials.json")
DEFAULTS = {"casting": "concrete", "casts": 10, "original": "unknown"}
RUBBERS = ("latex", "urethane_brush", "silicone_brush", "urethane_pour", "silicone_pour")
BRUSHED = ("latex", "urethane_brush", "silicone_brush")
SHEET_FACTS = ("recoat", "pot_life", "mix_ratio", "mold_life")  # for the build sheet and the estimate, which read the data themselves


def load_data(own=None):
    """The data file, with the person's own limits over it."""
    with open(DATA_FILE, encoding="utf-8") as f:
        d = json.load(f)
    for k, v in (own or {}).items():
        if k in d["limits"] and bad_limit(d, k, v) is None:
            d["limits"][k]["default"] = d["limits"][k]["value"]
            d["limits"][k]["value"] = float(v)
    return d


def bad_limit(data, k, v):
    """Why a limit can't be used, or None if it's fine."""
    L = data["limits"].get(k)
    if L is None:
        return "There is no limit by that name."
    try:
        x = float(v)
    except (TypeError, ValueError):
        return f"{L['label']} needs a number."
    if not math.isfinite(x) or not L["min"] <= x <= L["max"]:
        unit = f" {L['unit']}" if L["unit"] else ""
        return f"{L['label']} must be from {L['min']:g} to {L['max']:g}{unit}."
    return None


# ---- the products of one material: which latex, how firm a rubber

def product_of(mat, pid):
    return next((p for p in mat.get("products") or [] if p["id"] == pid), None)


def with_products(data, picks):
    """The data with these products' own facts ({material: product id}) over
    the material's. The first product of a material is the one its facts are for."""
    mats = dict(data["materials"])
    for k, pid in (picks or {}).items():
        base = mats.get(k)
        base = base and base.get("base", base)
        p = base and product_of(base, pid)
        if p:
            mats[k] = dict(base, base=base, example=p["name"], product=pid, facts=dict(base["facts"], **p["facts"]))
    return dict(data, materials=mats)


def _aim(rub, m, inp, L, H):
    """The hardness to look for, Shore A, and what moved it from the usual one."""
    aim, why = float(H["start"][rub]), []

    def move(key, text, source):
        nonlocal aim
        aim += H[key]
        why.append({"good": True, "text": text, "source": source})
    if inp["casting"] in ("concrete", "plaster"):
        move("abrasive", f"Firmer: {'concrete' if inp['casting'] == 'concrete' else 'plaster'} wears soft rubber.", "pourbrush")
    if inp["casts"] >= L["many_casts"]:
        move("many", f"Firmer: {inp['casts']} casts call for a rubber that is hard to tear.", "pourbrush")
    if m["size"] >= L["large_mm"]:
        move("large", f"Firmer: at {_num(m['size'])} mm, very soft rubber can sag.", "pourbrush")
    if m["stretch"] > L["glove_" + rub] or m["cuts"][-1][1] > L["thin_skin_overhang"]:
        move("undercut", "Softer: the undercuts need a rubber that gives.", "pt_hard")
    if m["thin_pct"] >= L["thin_share"]:
        move("thin", "Softer: thin parts can snap when firm rubber comes off.", "pt_hard")
    return aim, why


def pick_product(key, m, data, L, inp):
    """(the products of a material with the best match first, why). None for a
    material with one product."""
    mat = data["materials"][key]
    mat = mat.get("base", mat)
    given = mat.get("products")
    if not given:
        return [], []
    if key == "latex":  # no maker publishes a hardness, so there is nothing to rank them by
        return given, [{"good": True, "text": "HX-974 makes the thinnest skin of these, which weighs the least and is the easiest to remove. The others make a thicker skin for a mold that is used often.", "source": None}]
    H = data["hardness"]
    aim, why = _aim(mat["rubber"], m, inp, L, H)

    def off(p):
        f = dict(mat["facts"], **p["facts"])
        d = abs(f["hardness_shore_a"]["value"] - aim)
        if key.endswith("_pour") and p["id"] == "moldstar16":
            d += 5 if _amount(key, m, data, L, dict(mat, facts=f))["l"] <= H["short_pot_l"] else 40  # six minutes to mix and pour
        return d
    return sorted(given, key=off), why


def check_inputs(data, v):
    picks = (v or {}).get("products")
    v = dict(DEFAULTS, **{k: x for k, x in (v or {}).items() if k in DEFAULTS and x is not None})
    if v["casting"] not in data["castings"]:
        raise RuntimeError("Pick a casting material from the list.")
    if v["original"] not in data["originals"]:
        raise RuntimeError("Pick what the original is made of from the list.")
    try:
        n = float(v["casts"])
    except (TypeError, ValueError):
        n = 0
    if not (1 <= n <= 10000 and n == int(n)):
        raise RuntimeError("Casts planned must be a whole number from 1 to 10000.")
    v["casts"] = int(n)
    v["products"] = {k: p for k, p in (picks if isinstance(picks, dict) else {}).items() if k in data["materials"] and product_of(data["materials"][k], p)}
    return v


def _mid(v):
    # a figure the maker gives only in words (plaster bandage in layers) is no number to calculate with
    return None if v is None or isinstance(v, str) else sum(v) / 2 if isinstance(v, (list, tuple)) else float(v)


def _pct(x):
    return f"{x:.1f}".rstrip("0").rstrip(".") + "%"


def _num(x):
    return f"{x:g}"


def _x(r):
    return f"{r:.1f}×"


class _Score:
    """A method's running total and the reasons behind it."""

    def __init__(self, data):
        self.P = data["points"]
        self.total = float(self.P["start"])
        self.reasons = []
        self.out = self.held = False

    def add(self, key, text, source=None, times=1, show=None):
        """show: what of measure.py's places the reason is about, for the screen to mark on the model."""
        pts = float(self.P[key]) * times
        self.total += pts
        self.reasons.append({"good": pts > 0, "points": pts, "text": text, "source": source, "show": show})

    def note(self, text, good=True, show=None):
        self.reasons.append({"good": good, "points": 0, "text": text, "source": None, "show": show})

    def rule_out(self, text, source=None, show=None):
        self.out = True
        self.reasons.append({"good": False, "points": -100, "text": text, "source": source, "show": show})

    def hold_back(self, text, show=None):
        """Something has to be done about the shape first, so it is Possible at best, whatever its points."""
        self.held = True
        self.reasons.append({"good": False, "points": 0, "text": text, "source": None, "show": show, "first": True})

    def verdict(self):
        if self.out or self.total < self.P["possible_from"]:
            return "unsuitable"
        return "suited" if self.total >= self.P["suited_from"] and not self.held else "possible"


def _is_relief(m, L):
    b = m.get("back")
    return bool(b and b["flat"] >= L["relief_flat"] and b["depth_ratio"] <= L["relief_height"])


def _best_cut(m, enough):
    """The fewest pieces that leave little enough overhang, else the split
    that leaves the least."""
    for k, o in m["cuts"]:
        if o <= enough:
            return k, o
    return min(m["cuts"], key=lambda c: (c[1], c[0]))


KINDS = {"two_piece": "two", "multi_piece": "multi"}  # the seams a mother mold has to part along too, by the skin's


def _shell(m, L, kind=None):
    """The pieces the mother mold is judged by: how many, what still catches on
    them, which of them hook ([], or None when that was never looked at), and
    what of measure.py's places they are. It is measured on what the shell lies
    against (measure.mother). kind: "two" or "multi", parted where a skin in two
    halves or in more pieces parts."""
    M = m.get("mother") or {"cuts": m["cuts"]}
    if kind and M.get(kind):
        n, left = M[kind]["cuts"]
        return n, left, M[kind]["hooks"], {"of": "mother", "two": True, "n": n, **({"kind": kind, "more": M["seams"]["more"]} if kind == "multi" else {})}
    n, left = _best_cut(M, L["rigid_ok"])
    hooks = M.get("hooks")
    if hooks is None:
        return n, left, None, {"n": n}
    free = [c for c in M["cuts"] if not hooks[str(c[0])]]
    if hooks[str(n)] and free:  # rather pieces that all come off than a little less that catches
        n, left = free[-1]
    return n, left, hooks[str(n)], {"of": "mother", "n": n}


def _named(hooks, n=0):
    """ "Piece 2", "Pieces 2 and 3": numbered as on the Cuts tab. n: how many there are, to say when it is all of them."""
    k = [str(h["piece"]) for h in hooks]
    if 2 < len(k) == n:
        return f"All {n} pieces"
    return f"Piece {k[0]}" if len(k) == 1 else f"Pieces {', '.join(k[:-1])} and {k[-1]}"


def _deep(hooks):
    d = max(h["depth_mm"] for h in hooks)
    return f"{'up to ' if len(hooks) > 1 else ''}{_num(d)} mm"


def _behind(hooks):
    """What they hook behind. mold_shell.behind says the same for the build, and overNote in web/app.js on the Cuts tab."""
    at = {h.get("behind", "model") for h in hooks}
    return "the rubber edge" if at == {"edge"} else "the model" if at <= {"model"} else "the model and the rubber edge"


def _hook_words(hooks, n, thickens):
    """Which pieces of the mother mold hook, how deep, and what frees them.
    n: how many pieces there are. thickens: whether the skin's own rubber can fill the hollow."""
    cm3, stay = sum(h.get("fill_mm3") or 0 for h in hooks) / 1000, [h for h in hooks if h.get("left_mm") or ("fill_mm3" in h and h["fill_mm3"] is None)]
    hooks = [h for h in hooks if not h.get("by_filling")]
    freed, one = [h for h in hooks if h.get("freed")], len(hooks) == 1
    fill = f"illing the {'hollow' if one else 'hollows'} there over the skin"
    much = f"{'less than 1' if cm3 < 1 else 'about ' + _num(_rough(cm3))} cm³ of {'thickened rubber' if thickens else 'soft clay'}."
    said = f"With the suggested cuts, {_named(hooks, n).lower()} of the mother mold would hook {_deep(hooks)} behind {_behind(hooks)}, and a rigid shell cannot come past that. "
    if stay:  # never say that filling frees a piece it does not free
        cut = f"One more cut through {'it' if len(freed) == 1 else 'each'} frees {'it' if one else _named(freed).lower()}. " if freed else f"No single further cut that was tried frees {'it' if one else 'any of the deepest' if len(hooks) > 3 else 'any of them'}. "
        deep = max((h.get("left_mm") or h["depth_mm"]) for h in stay)
        if all(h.get("fill_mm3") is None for h in stay):
            return said + cut + f"The {'hollow' if one else 'hollows'} there could not be worked out, so it is not known whether filling {'it' if one else 'them'} helps."
        return said + cut + f"F{fill} is not enough: with {much[:-1]}, {_named(stay, n).lower()} still {'hooks' if len(stay) == 1 else 'hook'} {'up to ' if len(stay) > 1 else ''}{_num(deep)} mm. Split {'it' if len(stay) == 1 else 'them'} further on the Cuts tab."
    if not freed:
        return said + f"No single further cut that was tried frees {'it' if one else 'any of the deepest' if len(hooks) > 3 else 'any of them'}. F{fill} does: {much}"
    if len(freed) == len(hooks):
        return said + f"One more cut through {'it' if one else 'each'} frees {'it' if one else 'them'}, and so does f{fill}: {much}"
    return said + f"One more cut through {'it' if len(freed) == 1 else 'each'} frees {_named(freed).lower()}. F{fill} frees {'both' if len(hooks) == 2 else 'all of them'}: {much}"


def _rough(x):
    """An estimate without more figures than it has: 42.7 is about 45."""
    return round(x) if x < 10 else 5 * round(x / 5) if x < 100 else 10 * round(x / 10)


def _own_openings(m, reach, where):
    """The parts standing clear of the body that this rubber can't stretch over
    and that nothing opens yet. where: the opening there is (a key of a limb)."""
    return [k for k, o in enumerate(m.get("limbs") or []) if o["ratio"] > reach and not (where and o[where])]


def _own_words(m, own):
    """What to say about them, after the main seam."""
    if not own:
        return ""
    r = max(m["limbs"][k]["ratio"] for k in own)
    return f" A part standing clear of the body has to stretch {_x(r)} on its own, so it gets an opening of its own." if len(own) == 1 else \
        f" {len(own)} parts standing clear of the body have to stretch up to {_x(r)} on their own, so each gets an opening of its own."


def _seam_skin(m, L, rub):
    """How a brushed skin comes off: (seam, its name, why, where it goes)."""
    r, gaps, reach = m["stretch"], len(m["gaps_cm2"]), L["glove_" + rub]
    if gaps >= L["gaps_many"]:
        S = (m.get("mother") or {}).get("seams")
        if not S:
            return "multi_piece", "Multi-piece skin", f"{gaps} closed gaps hold a single skin in place, so it must come off in several pieces.", dict(_shell(m, L)[3], what="cuts")
        two, held, left = {"what": "upright", "limbs": [], "bent": True}, S["held_two"], S["held"]
        if not held:
            return "two_piece", "Two-piece skin", f"{gaps} closed gaps hold a single skin in place. One seam runs through all of them, so two halves do.", two
        locked = f"{gaps} closed gaps hold a single skin in place, and two halves leave {held} of them locked, because {'it faces' if held == 1 else 'they face'} another way."
        if not S["more"]:
            return "two_piece", "Two-piece skin", f"{locked} No further seam that was tried parts there either, so two halves and a gap web in {'that one' if held == 1 else 'each of those'} are less work than more pieces.", two
        n = len(S["more"]) + 2
        got = "frees it" if held == 1 else "frees them all" if not left else f"frees {held - left} of them, and {'the last one needs' if left == 1 else f'the other {left} need'} a gap web"
        return "multi_piece", f"{'Three' if n == 3 else 'Four'}-piece skin", f"{locked} {'A second seam on one side of the parting cut' if n == 3 else 'One more seam on each side of the parting cut'} {got}.", {"what": "seams"}
    if r <= reach:
        if gaps:
            return "slit", "Slit skin", "The closed gap goes through the skin, so it needs an opening seam and a web across the gap.", {"what": "slit", "main": True, "limbs": []}
        return "glove", "One-piece glove", ("It lifts straight off, so the skin peels off whole." if r <= 1.01 else
                                            f"The skin stretches {_x(r)} to clear the widest part, which a glove allows."), None
    if r <= L["slit_" + rub]:
        body = m.get("body_stretch", r)
        main = body > reach or bool(gaps)
        own = _own_openings(m, reach, "slit" if main else None)
        show = {"what": "slit", "main": main, "limbs": own}
        if body > reach:
            return "slit", "Slit skin", f"The skin would have to stretch {_x(body)} to come off whole, so it opens along one seam.{_own_words(m, own)}", show
        return "slit", "Slit skin", ("The closed gap needs an opening seam and a web across it." if gaps else "The skin over the body peels off whole.") + _own_words(m, own), show
    own = _own_openings(m, reach, "upright")
    return "two_piece", "Two-piece skin", f"The skin would have to stretch {_x(r)}, too far even with one slit. Two halves pull off to the sides.{_own_words(m, own)}", \
        {"what": "upright", "limbs": own, "bent": True}


def said_places(ids, all_):
    """ "the marked place", "marked place 2" or "marked places 1 and 3", for a sentence."""
    if all_ <= 1:
        return "the marked place"
    t = [str(i) for i in ids]
    return f"marked place {t[0]}" if len(t) == 1 else f"marked places {', '.join(t[:-1])} and {t[-1]}"


def _keeps_off(sc, m, seam_):
    """Whether this method's seam keeps off the places marked by hand, among the reasons. It takes no points: a crossed place is a choice, not a fault of the material."""
    k = m.get("kept_off")
    if not k or seam_ in ("glove", "one_piece"):
        return
    one = "the marked place" if k["places"] == 1 else "every marked place"
    ids = k["slit"] and [0] if seam_ == "slit" else sorted({*k["upright"], *(k["more"] if seam_ == "multi_piece" else [])}) if seam_ in KINDS else []
    if ids:
        what = "the marked place" if k["places"] == 1 else "a marked place" if ids == [0] else said_places(ids, k["places"])
        sc.note(f"No {'side for the slit' if seam_ == 'slit' else 'seam that was tried'} keeps off {one}, so the seam crosses {what}.", False)
    else:
        sc.note(f"The {'cuts keep' if seam_ == 'plaster' else 'seam keeps'} off {one}.")
    if k["blocked"] and seam_ != "plaster":
        sc.note(f"One more mother mold cut would catch less, but it would cross {'the' if k['places'] == 1 else 'a'} marked place, so it is left out.", False)


def line_words(R):
    """What the parting line does, for the screen. R: the report of a bend.Bend."""
    kept = R.get("kept_off") or {}
    still = kept.get("bent" if R["worth"] else "flat")
    less = R["worth"] and "kept" in R["why"] and still
    over = f" {'It crosses less of' if less else 'It still crosses'} {said_places(still, kept['places'])}{', but does not get past it' if less else ''}. Another parting cut may keep off." if still else ""
    if not R["worth"]:
        return "The flat cut stays: no line that follows the shape is clearly better." + over
    out = []
    if "kept" in R["why"] and not still:
        out.append(f"goes around {said_places([i for i in kept['flat'] if i not in kept['bent']], kept['places'])}")
    if "gap" in R["why"]:
        n = R["gaps"][1] - R["gaps"][0]
        out.append(f"runs through {n} closed gap{'s' if n > 1 else ''} the flat cut misses")
    if "detail" in R["why"]:
        out.append(f"crosses {R['detail_mm'][1]} mm of fine detail instead of {R['detail_mm'][0]} mm")
    if "thin" in R["why"]:
        out.append(f"crosses {R['thin_mm'][1]} mm of the flat side of thin parts instead of {R['thin_mm'][0]} mm")
    if "catch" in R["why"]:
        out.append(f"leaves {R['catch_pct'][1]:g}% of the surface catching instead of {R['catch_pct'][0]:g}%")
    said = " It " + (out[0] if len(out) == 1 else ", ".join(out[:-1]) + " and " + out[-1]) + "." if out else ""
    return f"The parting line leaves the flat cut by up to {R['off_mm']:.0f} mm.{said}" + over


def _seam_block(m, L):
    r, gaps = m["stretch"], len(m["gaps_cm2"])
    if _is_relief(m, L):
        lay = "" if m["back"].get("down", True) else " It does not lie on that back yet, so press Lay flat on the Scan tab first."
        return "glove", "Open-face block", "The back is flat, so the rubber is poured over the front and peels off in one piece." + lay, None
    if gaps or r > L["block_slit"]:
        why = f"{gaps} closed gap{'s' if gaps > 1 else ''} would lock one solid block." if gaps else \
            f"A solid block would have to stretch {_x(r)}, too far even when cut on one side."
        return "two_piece", "Two-piece block", why, {"what": "upright", "limbs": []}
    if r > L["block_whole"]:
        return "slit", "Block cut on one side", f"The block has to open {_x(r)}, so it is cut down one side after it cures.", {"what": "slit", "main": True, "limbs": []}
    return "glove", "One-piece block", "The model slides out of the base without a cut.", None


def cast_kg(volume_mm3, casting, data, wet=False):
    """What a cast this big weighs, kg (None when the material's density isn't
    known), or with wet what goes into the mold, water included. The one place
    a volume becomes a weight."""
    c = data["castings"][casting]
    rho = _mid(((c.get("wet_density_g_cc") if wet else None) or c["density_g_cc"])["value"])
    return None if rho is None or volume_mm3 is None else volume_mm3 / 1e6 * rho


def _weights(m, data, inp, insert_mm3=0.0):
    """What a cast weighs, kg (None when the density or the volume isn't known).
    insert_mm3: what a silicone insert takes up of it."""
    v = m.get("cast_mm3")  # without the rubber of a scanned skin, and the spouts
    return cast_kg(max(0.0, (m["volume_mm3"] if v is None else v) - insert_mm3), inp["casting"], data) if m["closed"] else None


def _common(sc, mat, inp, data):
    """Rules for the casting material, the original and the number of casts."""
    c = mat["casting"].get(inp["casting"]) or {"rating": "neutral"}
    if c["rating"] == "no":
        sc.rule_out(c["text"], c.get("source"))
    elif c["rating"] != "neutral":
        sc.add({"good": "casting_good", "care": "care", "avoid": "avoid"}[c["rating"]], c["text"], c.get("source"))
    o = mat["original"].get(inp["original"]) or {"rating": "neutral"}
    if o["rating"] == "no":
        sc.rule_out(o["text"], o.get("source"))
    elif o["rating"] in ("care", "avoid"):
        sc.add(o["rating"], o["text"], o.get("source"))


def _casts(sc, key, inp, L):
    n = inp["casts"]
    if n <= L["few_casts"] and key in ("latex", "plaster_piece"):
        sc.add("few_cheap", f"For {n} cast{'s' if n > 1 else ''}, an inexpensive mold is enough.")
    elif n <= L["few_casts"]:
        sc.add("few_costly", f"A thick rubber mold uses a large amount of material for {n} cast{'s' if n > 1 else ''}.")
    if n >= L["many_casts"]:
        if key.startswith("urethane"):
            sc.add("many_urethane", f"For {n} casts, urethane is durable: Polytek quotes 250 to over 1,000 concrete casts.", "pt_life")
        elif key.startswith("silicone") and inp["casting"] == "concrete":
            sc.add("many_silicone_concrete", f"Over {n} concrete casts, abrasion wears the detail from silicone.", "reboundtb")
        elif key == "latex":
            sc.add("many_latex", f"No maker's figure was found for how many casts latex takes, and you plan {n}.")
        elif key == "plaster_piece":
            sc.add("rigid_wear", f"Plaster edges chip and wear over {n} casts.")


def skin_thickness(key, size, data):
    """How thick a brushed skin of this material goes on a model this big, mm."""
    mat = data["materials"][key]
    t = mat["facts"]["thickness_mm"]["value"]
    plan = (product_of(mat, mat.get("product")) or {}).get("plan_mm")
    if plan:
        return float(plan)
    return float(t[0] if key == "latex" and size <= float(data["limits"]["small_mm"]["value"]) else t[1])


def skins(size, data):
    """The brushed skins to choose from, each with its thickness."""
    return [{"id": k, "name": data["materials"][k]["name"], "thickness_mm": skin_thickness(k, size, data)} for k in BRUSHED]


def pour_mix(volume_mm3, mat, waste_pct):
    """The rubber to mix for a pour this big, waste included: liters and kg."""
    l = volume_mm3 / 1e6 * (1 + waste_pct / 100)
    return {"l": l, "kg": l * _mid(mat["facts"]["density_g_cc"]["value"])}


def planned_amount(key, m, data, thick, extra_mm3=0.0):
    """The amount for a brushed skin planned at another thickness, or with
    extra_mm3 more finished rubber on it (the edges of a two-piece skin)."""
    L = {k: float(v["value"]) for k, v in data["limits"].items()}
    return _rounded(_amount(key, m, data, L, data["materials"][key], float(thick), extra_mm3))


def _rounded(amt):
    return {k: (round(v, 3) if isinstance(v, float) else v) for k, v in amt.items()}


def _amount(key, m, data, L, mat, thick=None, extra_mm3=0.0):
    """Thickness, coats and how much to mix, from the model's own surface or
    box and the sheet's thickness (or thick, for a brushed skin)."""
    F, waste = mat["facts"], 1 + L["waste_pct"] / 100
    w, d, h = m["dims"]
    if key in BRUSHED:
        thick = thick or skin_thickness(key, m["size"], data)
        coats = F["coats"]["value"]
        coats_s = f"{coats[0]} coats" if coats[0] == coats[1] or (key == "latex" and m["size"] <= L["small_mm"]) else f"{coats[0]} to {coats[1]} coats"
        dry_l = (m["skin_mm2"] * thick + extra_mm3) / 1e6
        rho = _mid(F["density_g_cc"]["value"])
        if key == "latex":
            sol = _mid(F["solids_pct"]["value"]) / 100
            dry_rho = sol / (1 / rho - (1 - sol))  # what the solids weigh, from the liquid's density and its water
            wet_kg = dry_l * dry_rho / sol
            return {"thickness_mm": thick, "coats": coats_s, "l": wet_kg / rho * waste, "kg": wet_kg * waste, "skin_kg": dry_l * dry_rho,
                    "how": "liquid latex, from the solids on the data sheet"}
        return {"thickness_mm": thick, "coats": coats_s, "l": dry_l * waste, "kg": dry_l * rho * waste, "skin_kg": dry_l * rho, "how": "mixed rubber"}
    if key.endswith("_pour"):
        t = F["thickness_mm"]["value"][0]
        b = m.get("back")
        if _is_relief(m, L):
            box = (b["width"] + 2 * t) * (b["length"] + 2 * t) * (b["depth"] + t)
        else:
            box = (w + 2 * t) * (d + 2 * t) * (h + t)
        return {"thickness_mm": t, "coats": "One pour", **pour_mix(max(0.0, box - m["volume_mm3"]), mat, L["waste_pct"]), "skin_kg": None,
                "how": "mixed rubber, for a square box around the model"}
    t = L["plaster_wall_mm"]
    vol = m["skin_mm2"] * t / 1e6
    b = m.get("back")
    if _is_relief(m, L):
        vol = max(0.0, (b["width"] + 2 * t) * (b["length"] + 2 * t) * (b["depth"] + t) - m["volume_mm3"]) / 1e6
    wet = vol * F["wet_density_g_cc"]["value"]
    return {"thickness_mm": t, "coats": "One pour per piece", "l": vol * waste, "kg": wet / (1 + F["water_per_100"]["value"] / 100) * waste,
            "skin_kg": vol * F["density_g_cc"]["value"], "how": "dry plaster powder"}


def _size_word(m, L):
    s = m["size"]
    return "very large" if s >= L["very_large_mm"] else "large" if s >= L["large_mm"] else "small" if s <= L["small_mm"] else "medium"


def _span(v, unit=" mm"):
    """A fact as text: "9.5 to 12.7 mm" (None when it wasn't found)."""
    if v is None or isinstance(v, str):
        return v
    v = v if isinstance(v, (list, tuple)) else [v]
    return " to ".join(dict.fromkeys(_num(x) for x in v)) + unit


def _mothers(m, data, L, inp, kind=None):
    """The rigid shells a thin skin can go in, best first. kind: round a skin in two halves ("two") or more pieces ("multi")."""
    kg, size = _weights(m, data, inp), m["size"]
    n, left, hooks, _ = _shell(m, L, kind)
    # much that catches counts only where a piece truly hooks, or where that was not looked at
    caught = left > L["print_overhang"] and hooks != []
    out = []
    for key, mm in data["mothers"].items():
        pts, why, w, thick = 70.0, [], None, _span(mm["facts"]["thickness_mm"]["value"])
        if key == "printed":
            if size > L["print_mm"]:
                pts -= 25
                why.append(f"At {_num(m['size'])} mm it prints as many parts that must be joined.")
            else:
                pts += 8
                why.append(f"GnomeShell builds it, and the best cuts found leave {_pct(left)} overhang.")
            if caught:
                pts -= 12
            if caught and not hooks:
                why.append(f"Flat cuts still leave {_pct(left)} overhang, so some pieces may catch.")
            elif left > L["print_overhang"] and not hooks:
                why.append("Every piece still comes off.")
        elif key == "bandage":
            if size > L["bandage_mm"]:
                pts -= 40
                why.append(f"Too flexible for a piece {_num(m['size'])} mm across.")
            elif kg is not None and kg > L["bandage_cast_kg"]:
                pts -= 30
                why.append(f"A {{kg:{kg:.1f}}} cast can push it out of shape.")
            else:
                pts -= 2
                why.append("Fast and inexpensive at this size.")
        elif key == "plaster":
            thick = f"{_num(L['plaster_shell_mm'])} mm"
            w = m["skin_mm2"] * L["plaster_shell_mm"] / 1e6 * _mid(mm["facts"]["density_g_cc"]["value"])
            if w > L["plaster_kg"]:
                pts -= 30
                why.append(f"A {_num(L['plaster_shell_mm'])} mm shell would weigh about {{kg:{w:.0f}}}.")
            else:
                pts -= 4
                why.append(f"Stiff and inexpensive. A {_num(L['plaster_shell_mm'])} mm shell weighs about {{kg:{w:.1f}}}.")
        elif key == "paste":
            w = m["skin_mm2"] * mm["facts"]["thickness_mm"]["value"][0] / 1e6 * mm["facts"]["density_g_cc"]["value"]
            pts += 2 if L["large_mm"] <= size < L["fiberglass_mm"] else -3
            why.append(f"Troweled on by hand, about {{kg:{w:.1f}}}. The parting lines can follow the shape.")
        else:
            layers = L["fiberglass_layers"]
            t = layers * mm["facts"]["layer_mm"]["value"]
            thick, w = f"{t:.1f} mm", m["skin_mm2"] * t / 1e6 * _mid(mm["facts"]["density_g_cc"]["value"])
            why.append(f"{layers:g} layers of mat, about {{kg:{w:.1f}}}.")
            if size >= L["fiberglass_mm"]:
                pts += 12
                why.append("Light and stiff on a piece this big.")
            else:
                pts -= 14
                why.append(f"Not worth the work under {_num(L['fiberglass_mm'])} mm.")
        if hooks:
            why.append(f"{_named(hooks, n)} would hook {_deep(hooks)} behind {_behind(hooks)}.")
        if caught and key in ("plaster", "paste", "fiberglass"):
            pts += 4
            why.append("Hand-laid parting lines can follow the undercuts.")
        out.append({"id": key, "name": mm["name"], "example": mm["example"], "points": pts, "why": " ".join(why),
                    "verdict": "suited" if pts >= 65 and not hooks else "possible" if pts >= 45 else "unsuitable",
                    "pieces": n, "risks": mm["risks"], "facts": mm["facts"] if key != "fiberglass" else dict(mm["facts"], thickness_mm={"value": round(t, 1), "source": None, "note": "the layers set under Limits"}), "thickness": thick, "weight_kg": w})
    return sorted(out, key=lambda o: -o["points"])


def _flexible(key, m, data, L, inp, amt):
    """Points for a rubber mold. Returns (score, seam plan)."""
    mat = data["materials"][key]
    sc, rub = _Score(data), mat["rubber"]
    brushed = key in BRUSHED
    _common(sc, mat, inp, data)
    relief, left, r = _is_relief(m, L), m["cuts"][-1][1], m["stretch"]
    seam_ = _seam_skin(m, L, rub) if brushed else _seam_block(m, L)
    sc.add(seam_[0], seam_[2], show=seam_[3])
    gaps, hooks = len(m["gaps_cm2"]), None
    line = brushed and seam_[0] == "two_piece" and ((m.get("mother") or {}).get("two") or {}).get("line")
    if line:
        sc.note(line_words(line), show=seam_[3])
    if seam_[0] == "two_piece" and brushed and (m.get("mother") or {}).get("no_flange"):
        sc.note(f"No flange fits along the suggested parting cut, so the rubber edges are not counted. {m['mother']['no_flange']}", good=False, show=seam_[3])
    if brushed:  # the mother mold, on what it lies against
        n, catches, hooks, at = _shell(m, L, KINDS.get(seam_[0]))
        hang, thin = dict(at, what="overhang"), L["thin_skin_overhang"]
        if hooks:
            sc.hold_back(_hook_words(hooks, n, key != "latex"), show=dict(at, what="hooks"))
        elif catches <= thin:
            sc.note(f"The best cuts leave {_pct(catches)} overhang, so a rigid shell comes off the skin cleanly.")
        elif hooks == []:
            sc.note(f"{_pct(catches)} of the surface still catches after the best cuts, but no piece of the mother mold hooks: each comes off when it is eased {_num(m['mother']['ease_mm'])} mm to the side.", show=hang)
    S = (m.get("mother") or {}).get("seams") if brushed and seam_[0] in KINDS else None
    if gaps and S:  # the seams part in them, which costs a flange fitted across each instead of a web: as much work, so it weighs the same
        left, several = S["held"] if seam_[0] == "multi_piece" else S["held_two"], seam_[0] == "multi_piece"
        free, other, seam_s = gaps - left, "", "seams part" if several else "seam parts"
        if left and S["more"] and not several:  # more pieces would do it too, but a web or two is less work
            what = "it" if left == 1 else "them" if not S["held"] else "some of them"
            other = f" Or brush the skin in {'three' if len(S['more']) == 1 else 'four'} pieces: {'a second seam frees' if len(S['more']) == 1 else 'two more seams free'} {what}."
        need = "needs no web, but the flange has to be fitted right across it" if free == 1 else "need no web, but the flange has to be fitted right across each"
        said = f"The {seam_s} in {'the closed gap' if gaps == 1 else 'both closed gaps' if gaps == 2 else f'all {gaps} closed gaps'}. {'It' if gaps == 1 else 'They'} {need}." if not left else \
            f"{gaps} closed gap{'s' if gaps > 1 else ''}, and the {seam_s} in {free} of them. Fill the other{'s' if left > 1 else ''} with a thin web first, or the rubber locks through.{other}" if free else \
            f"{gaps} closed gap{'s' if gaps > 1 else ''} that the {seam_s.split()[0]} {'do' if several else 'does'} not free: fill {'them' if gaps > 1 else 'it'} with a thin web first, or the rubber locks through.{other}"
        sc.add("gap", said, times=min(gaps, 3), show={"what": "gaps"})
    elif gaps:
        sc.add("gap", f"{gaps} closed gap{'s' if gaps > 1 else ''}: fill {'them' if gaps > 1 else 'it'} with a thin web first, or the rubber locks through.", times=min(gaps, 3), show={"what": "gaps"})
    if brushed:
        if relief:
            sc.add("relief_brushed", "The model is a flat relief, and pouring over it is quicker than building coats.", "pourbrush")
        elif m["size"] <= L["small_mm"]:
            sc.add("small_skin", f"At {_num(m['size'])} mm it is small enough to pour, which saves the coats and the mother mold.", "pourbrush")
        if key == "latex":
            if m["size"] >= L["large_mm"]:
                sc.add("large_latex", f"At {_num(m['size'])} mm, a thin latex skin stays light: about {{kg:{amt['skin_kg']:.1f}}}.")
            if hooks != [] and catches > thin:
                sc.add("overhang_thin_skin", f"{_pct(catches)} of the surface still catches after the best cuts, and a thin skin cannot fill those spots for the mother mold.", show=hang)
        else:
            w = amt["skin_kg"]
            if w > L["skin_kg_max"]:
                sc.add("too_heavy_skin", f"The skin alone weighs about {{kg:{w:.0f}}}, hard to peel and hold.")
            elif w > L["skin_kg"]:
                sc.add("heavy_skin", f"The skin weighs about {{kg:{w:.0f}}}.")
            if catches > thin:
                sc.add("overhang_fill", f"{_pct(catches)} of the surface still catches after the best cuts. This rubber can be thickened to fill those spots.", "urefil", show=hang)
    else:
        v = amt["l"]
        if v > L["block_l_max"]:
            sc.add("block_too_big", f"A block around it takes about {{l:{v:.0f}}} of rubber.", "pourbrush")
        elif v > L["block_l"]:
            sc.add("block_big", f"A block around it takes about {{l:{v:.1f}}} of rubber.", "pourbrush")
        else:
            sc.add("block_easy", f"A block around it takes only {{l:{v:.2f}}} of rubber and needs no mother mold.")
        if relief:
            sc.add("relief_poured", f"It is a flat relief, {_num(m['back']['depth'])} mm deep: one pour in a shallow box.", "pourbrush")
        elif r > L["block_slit"]:
            sc.add("block_undercut", f"Parts {_x(r)} wider than what is below them sit deep in a stiff block.")
    if rub == "silicone" and (left > L["thin_skin_overhang"] or m["detail_pct"] >= L["detail_share"]):
        sc.add("release_reach", "Silicone needs no release agent, which is hard to brush into undercuts and fine detail.", "pt_tin")
    if m["detail_pct"] >= L["detail_share"]:
        if brushed and key == "latex":
            sc.add("detail_latex", f"{_pct(m['detail_pct'])} of the surface is fine detail, and latex shrinks as it dries.", mat["facts"]["shrinkage_pct"]["source"])
        elif not brushed:
            sc.add("detail_poured", f"{_pct(m['detail_pct'])} of the surface is fine detail, which a poured rubber copies in a single pour.")
    if key == "latex":
        s = mat["facts"]["shrinkage_pct"]
        sc.add("shrink", (f"Its data sheet lists {s['value'][0]:g} to {s['value'][1]:g}% shrinkage while drying" if s["value"] else "Latex shrinks as it dries, and its maker gives no figure") +
               ", so it is the wrong choice when size has to be exact.", s["source"])
    if m["thin_pct"] >= L["thin_share"]:  # on a relief, only what stands free of its backing
        if (mat["facts"]["hardness_shore_a"]["value"] or 0) >= 40:
            sc.add("thin_stiff", f"{_pct(m['thin_pct'])} of the model is under {_num(L['thin_mm'])} mm thick, and firm rubber can snap thin parts coming off.", show={"what": "thin"})
        else:
            sc.add("thin_soft", f"{_pct(m['thin_pct'])} of the model is under {_num(L['thin_mm'])} mm thick, and soft rubber comes off them gently.", show={"what": "thin"})
    _casts(sc, key, inp, L)
    return sc, seam_


def _rigid(m, data, L, inp, amt):
    """Points for a plaster piece mold. Returns (score, seam plan)."""
    mat = data["materials"]["plaster_piece"]
    sc = _Score(data)
    _common(sc, mat, inp, data)
    lift, cut = m["back"]["overhang_pct"] if _is_relief(m, L) else m["lift_pct"], m.get("plaster")
    if cut and not (cut["free"] and cut["pieces"] == 1):  # looked for so that nothing catches at all (freecuts.py)
        n, show = cut["pieces"], {"what": "cuts", "n": cut["pieces"], "of": "plaster"}
        name = "Two-piece mold" if n == 2 else f"{n}-piece mold"
        if cut["free"]:
            seam_ = ("two_piece" if n == 2 else "multi_piece", name, f"With these cuts no piece catches, so all {n} come straight off." if n > 2 else "With this cut neither piece catches, so both come straight off.", show)
            sc.add("rigid_clean", seam_[2], show=show)
        else:
            left = f"{cut['left_cm2']:g} cm² still catches, up to {_num(cut['deep_mm'])} mm deep"
            seam_ = ("two_piece" if n == 2 else "multi_piece", name, f"No split into {cut['most']} pieces or fewer was found that comes off freely. With the best {n}, {left}.", show)
            why, hang = f"GnomeShell found no flat cuts into {cut['most']} pieces or fewer that let every plaster piece come off. With the best {n} pieces, {left}, and plaster cannot flex.", {"what": "hooks", "n": n, "of": "plaster"}
            if cut["left_pct"] > L["rigid_max"]:
                sc.rule_out(why, show=hang)
            else:
                sc.hold_back(why + " Fill those places on the original first, or choose a rubber mold.", show=hang)
            if m["gaps_cm2"]:
                sc.add("rigid_gap", f"{len(m['gaps_cm2'])} closed gap{'s' if len(m['gaps_cm2']) > 1 else ''} may need a loose core.", show={"what": "gaps"})
        if n > L["rigid_pieces"]:
            sc.add("rigid_piece", f"{n} fitted pieces take much work to cast and align.", times=int(n - L["rigid_pieces"]))
    elif cut or lift <= L["rigid_ok"] and not m["gaps_cm2"]:
        n, left = 1, lift
        sc.add("one_piece_rigid", "Nothing catches, so even a rigid mold lifts off in one piece.")
        seam_ = ("one_piece", "One-piece mold", "It lifts straight off.", None)
    else:
        n, left = _best_cut(m, L["rigid_ok"])
        seam_ = ("two_piece" if n == 2 else "multi_piece", "Two-piece mold" if n == 2 else f"{n}-piece mold",
                 f"The best {n}-piece split leaves {_pct(left)} overhang.", {"what": "cuts", "n": n})
        hang, hooks = {"what": "overhang", "n": n}, (m.get("hooks") or {}).get(str(n))
        if left > L["rigid_max"]:
            sc.rule_out(f"The best {n}-piece split still leaves {_pct(left)} of the surface catching, and plaster cannot flex.", show=hang)
        elif left > L["rigid_ok"]:
            sc.add("rigid_risky", f"The best {n}-piece split still leaves {_pct(left)} of the surface catching, and plaster cannot flex.", show=hang)
        elif not hooks:
            sc.add("rigid_clean", f"{n} pieces leave only {_pct(left)} overhang, so they can pull off clean.", show=seam_[3])
        if n > L["rigid_pieces"]:
            sc.add("rigid_piece", f"{n} fitted pieces take much work to cast and align.", times=int(n - L["rigid_pieces"]))
        if hooks and not sc.out:
            sc.hold_back(f"With the suggested cuts, {_named(hooks, n).lower()} would hook {_deep(hooks)} behind the model, and plaster cannot flex. Cut nearer that place on the Cuts tab.", show={"what": "hooks", "n": n})
        if m["gaps_cm2"]:
            sc.add("rigid_gap", f"{len(m['gaps_cm2'])} closed gap{'s' if len(m['gaps_cm2']) > 1 else ''} would need a loose core.", show={"what": "gaps"})
    if m["thin_pct"] >= L["thin_share"]:
        sc.add("rigid_thin", f"{_pct(m['thin_pct'])} of the model is under {_num(L['thin_mm'])} mm thick and can snap in a mold that does not give.", show={"what": "thin"})
    if amt["skin_kg"] > L["plaster_kg"]:
        sc.add("rigid_heavy", f"The mold would weigh about {{kg:{amt['skin_kg']:.0f}}}.")
    _casts(sc, "plaster_piece", inp, L)
    return sc, seam_


def _support(key, seam_id, mother):
    """What GnomeShell can build for a method today."""
    if key in BRUSHED and mother == "printed":
        if seam_id == "two_piece":
            return {"builds": "yes", "text": "GnomeShell builds the flange to brush both halves against, with keys, and the printed mother mold that clamps them shut. Set the loaded model to the original first."}
        if seam_id == "multi_piece":
            return {"builds": "yes", "text": "GnomeShell builds a flange with keys for each seam, and the printed mother mold with room for all rubber edges. Set the loaded model to the original first."}
        return {"builds": "yes", "text": "GnomeShell builds the printed mother mold from a scan of the finished skin, or from the original with the skin you plan."}
    if key in BRUSHED:
        two = " It does build the flange to brush a two-piece skin against." if seam_id == "two_piece" else ""
        return {"builds": "no", "text": "GnomeShell cannot design this mother mold yet. Its cuts still show where to part the shell." + two}
    if key == "plaster_piece":
        return {"builds": "yes", "text": "GnomeShell builds the printed box and the dams to pour each plaster piece against, with keys. It follows every piece along its pull first, and does not build a mold that would lock."}
    if seam_id == "two_piece":
        return {"builds": "yes", "text": "GnomeShell builds the mold box for both halves, with keys and a printed bed for the first pour."}
    return {"builds": "yes", "text": "GnomeShell builds the mold box and works out the rubber to mix."}


def _links(key, seam_id, m, supp):
    out = []
    if key in BRUSHED and supp["builds"] != "no":
        out.append("skin")
    if key.endswith("_pour") or key == "plaster_piece":
        out.append("box")
    if key in BRUSHED or key == "plaster_piece" or seam_id == "two_piece":
        out.append("cuts")
    if key in BRUSHED and seam_id == "slit":
        out.append("seam")
    if key in BRUSHED and seam_id in ("two_piece", "multi_piece"):
        out.append("two")
    if m["gaps_cm2"]:
        out.append("webs")
    if m["air_pockets"] and supp["builds"] != "no" and not key.endswith("_pour"):  # a mold box puts in its own
        out.append("vents")
    return out


def advise(m, inputs=None, data=None, original=False, insert_mm3=0.0):
    """The methods, best first, with everything the screen shows. original:
    the person said the model is the original, not a scan of a finished skin.
    insert_mm3: what a silicone insert takes up of the cast. It locks into a
    printed shell, so the rules for the other mother molds go by the full cast."""
    data = data or load_data()
    inp = check_inputs(data, inputs)
    L = {k: float(v["value"]) for k, v in data["limits"].items()}
    methods, mothers = [], {k: _mothers(m, data, L, inp, k) for k in (None, *KINDS.values())}
    ranked = {k: pick_product(k, m, data, L, inp) for k in data["materials"]}
    picks = {k: inp["products"].get(k) or ps[0]["id"] for k, (ps, _) in ranked.items() if ps}
    data = with_products(data, picks)
    for key, mat in data["materials"].items():
        amt = _amount(key, m, data, L, mat)
        sc, seam_ = _rigid(m, data, L, inp, amt) if key == "plaster_piece" else _flexible(key, m, data, L, inp, amt)
        _keeps_off(sc, m, "plaster" if key == "plaster_piece" and seam_[0] != "one_piece" else seam_[0])
        mo = mothers[KINDS.get(seam_[0])] if key in BRUSHED else []
        supp = _support(key, seam_[0], mo[0]["id"] if mo else None)
        methods.append({
            "id": key, "name": mat["name"], "example": mat["example"], "product": picks.get(key), "product_why": ranked[key][1],
            "products": [{"id": p["id"], "name": p["name"], "use": p["use"], "best": i == 0} for i, p in enumerate(ranked[key][0])], "verdict": sc.verdict(), "score": round(sc.total, 1), "out": sc.out,
            "seam": {"id": seam_[0], "name": seam_[1], "why": seam_[2]}, "seam_show": seam_[3],
            "mother": mo[0]["name"] + " mother mold" if mo else "No mother mold", "mothers": mo,
            "reasons": sorted(sc.reasons, key=lambda r: (not r.get("first"), r["good"] == (sc.verdict() == "unsuitable"), -abs(r["points"]))),  # what decided it first
            "amount": _rounded(amt),
            "risks": mat["risks"] + (mo[0]["risks"] if mo else []), "facts": {k: f for k, f in mat["facts"].items() if k not in SHEET_FACTS}, "support": supp, "links": _links(key, seam_[0], m, supp)})
    rank = {"suited": 0, "possible": 1, "unsuitable": 2}
    methods.sort(key=lambda x: (rank[x["verdict"]], x["out"], -x["score"]))
    kg, full = _weights(m, data, inp, insert_mm3), _weights(m, data, inp)
    return {"methods": methods, "inputs": inp, "picks": picks, "measures": m, "cast_kg": None if kg is None else round(kg, 2), "insert_mm3": insert_mm3,
            "cast_full_kg": None if full is None else round(full, 2),
            "size_word": _size_word(m, L), "relief": _is_relief(m, L), "unknown": not_judged(m, inp, data, original), "sources": data["sources"]}


def not_judged(m, inp, data, original=False):
    """What the mesh can't tell, said plainly."""
    out = []
    if not m["closed"]:
        out.append("The mesh has holes, so the volume and the cast's weight are not reliable. Repair it on the Scan tab.")
    if data["castings"][inp["casting"]]["density_g_cc"]["value"] is None:
        out.append("The cast's weight: no density was found for this casting material.")
    if not m["detail_seen"]:
        out.append("Fine detail: the mesh is too coarse to show it. If the original has fine texture, favor a poured rubber.")
    else:
        out.append("Whether fine detail is real or scan noise.")
    if m.get("limbs_seen") is False:
        out.append("Whether an arm or a leg needs an opening of its own: the mesh is too open to measure them one by one.")
    out += ["Pieces that come off by turning or tipping. Overhang is checked for one straight pull for each piece.",
            "How strong, porous or sticky the original's surface is."]
    if not original:
        out.append("Whether the scan is of the piece or of a skin already on it. Rubber amounts are for the shape as loaded. The cast's weight has the skin's thickness taken off.")
    if inp["original"] == "unknown":
        out.append("What the original is made of. Test the rubber on a hidden spot before coating it.")
    return out
