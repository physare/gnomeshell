"""What a mold costs to make and how long until it can be used, for the Mold
tab and the build sheet.

The amounts are the advisor's own, waste included. Prices come from
mold_prices.json (read from sellers' pages, with a date and a link) with the
person's own over them; times come from mold_materials.json. A price, amount
or time that isn't known stays None and marks the total incomplete: nothing
is filled in for it. None of this changes how the methods are ranked.

Printed parts: once a shell or mold box is built, its own volume counts.
Before that the size of the box, shell or flange is worked out from the
model's size. Either way the filament is the outer lines of every part solid
(PRINT_SKIN_MM, our judgment) and the infill from Settings inside."""
import heapq
import json
import math
import os
import re

import advisor

PRICE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mold_prices.json")
UNITS = {"kg": ("kg", 1.0), "g": ("kg", 0.001), "lb": ("kg", 0.45359237), "oz": ("kg", 0.028349523),
         "l": ("l", 1.0), "ml": ("l", 0.001), "gal": ("l", 3.785411784), "qt": ("l", 0.946352946), "floz": ("l", 0.0295735296)}
UNIT_WORD = {"l": "L", "floz": "fl oz"}
OTHER = {"filament": "Printer filament", "release_agent": "Release agent", "sealer": "Sealer",
         "fiber": "Glass fiber", "fiberglass_mat": "Fiberglass mat", "fiberglass_resin": "Fiberglass resin and hardener"}
PRINT_SKIN_MM = 0.9  # two printed lines
BOX_PLATE_MM, BOX_EAR_MM = 6.0, 18.0  # a mold box's base plate, and how far its ends stick out (PLATE and EAR in moldbox.py)
HOURS = {"min": 1 / 60, "h": 1.0, "d": 24.0, "w": 168.0}
LIFE_KEYS = ("mold_life", "castings", "casts")
# published for concrete in urethane molds; the advisor quotes the same figure
LIFE = {("urethane", "concrete"): ([250, 1000], "pt_life")}


# ------------------------------------------------------------ prices

def names(data):
    """Everything that can have a price: {key: name}."""
    out = {k: v["name"] for k, v in data["materials"].items()}
    out.update({k: v["name"] + " mother mold" for k, v in data["mothers"].items() if k not in ("printed", "fiberglass")})
    return dict(out, **OTHER)


def _positive(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0


def load_prices(own=None, path=None):
    """{key: [container]}: the built-in prices, or the person's own where there is one."""
    out = {}
    try:
        with open(path or PRICE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if d.get("currency") == "USD":
            for k, rows in d["prices"].items():
                good = [dict(r, own=False) for r in rows or [] if _positive(r.get("price")) and (_positive(r.get("net_kg")) or _positive(r.get("net_l")))]
                if good:
                    out[k] = good
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass  # no prices yet: they show as not available
    for k, r in (own if isinstance(own, dict) else {}).items():
        try:
            out[k] = [own_container(r)]
        except (RuntimeError, KeyError, TypeError, AttributeError):
            continue
    return out


def own_container(r):
    """A price typed in on the Mold tab as a container, or the reason it can't be used."""
    try:
        amount, price = float(r.get("amount")), float(r.get("price"))
    except (TypeError, ValueError):
        raise RuntimeError("The container size and the price need a number.") from None
    unit = r.get("unit")
    if unit not in UNITS:
        raise RuntimeError("Pick the container's unit from the list.")
    if not (math.isfinite(amount) and 0 < amount <= 10000):
        raise RuntimeError("The container size must be more than 0.")
    if not (math.isfinite(price) and 0 < price <= 100000):
        raise RuntimeError("The price must be more than 0 and at most 100000.")
    kind, f = UNITS[unit]
    return {"product": str(r.get("product") or "").strip()[:80] or "Your product", "size": f"{amount:g} {UNIT_WORD.get(unit, unit)}", "net_kg": amount * f if kind == "kg" else None,
            "net_l": amount * f if kind == "l" else None, "price": price, "seller": None, "url": None, "read": r.get("read"), "own": True}


def _cheapest(need, sizes):
    """How many of each container cover need for the least money: (cost, [count])."""
    good = min(range(len(sizes)), key=lambda j: sizes[j][1] / sizes[j][0])
    many = max(0, int(need / sizes[good][0]) - 20)  # a big order is mostly the best value; the mix is only at its end
    start = tuple(many if j == good else 0 for j in range(len(sizes)))
    heap, most = [(many * sizes[good][1], -many * sizes[good][0], start)], -1.0
    while True:  # cheapest first, so the first one that is enough is the answer
        cost, got, count = heapq.heappop(heap)
        if -got >= need - 1e-9 * max(1.0, need):
            return cost, list(count)
        if -got <= most:
            continue  # something no dearer already holds as much
        most = -got
        for j, (q, p) in enumerate(sizes):
            heapq.heappush(heap, (cost + p, got - q, count[:j] + (count[j] + 1,) + count[j + 1:]))


def buy(kg, l, rows):  # noqa: E741
    """The cheapest whole containers of one product that hold this much, or
    None. kg and l are the same amount, either may be unknown."""
    best = None
    for product in dict.fromkeys(r.get("product") for r in rows):
        for unit, need in (("net_kg", kg), ("net_l", l)):
            if not need:
                continue
            mine = [r for r in rows if r.get("product") == product and (_positive(r.get(unit)) or (unit == "net_l" and kg and _positive(r.get("net_kg"))) or (unit == "net_kg" and l and _positive(r.get("net_l"))))]
            if not mine:
                continue
            size = lambda r: r[unit] if _positive(r.get(unit)) else (r["net_l"] * kg / l if unit == "net_kg" else r["net_kg"] * l / kg)  # noqa: E731,B023
            sizes = [(float(size(r)), float(r["price"])) for r in mine]
            cost, count = _cheapest(need, sizes)
            got = sum(c * s[0] for c, s in zip(count, sizes))
            out = {"buy": round(cost, 2), "used": cost * min(1.0, need / got),
                   "containers": [dict({k: r.get(k) for k in ("product", "size", "price", "seller", "url", "read", "own")}, count=c) for r, c in zip(mine, count) if c]}
            if best is None or out["buy"] < best["buy"]:
                best = out
            break
    return best


# ------------------------------------------------------------ printed parts

def filament_kg(mm3, mm2, infill_pct, rho):
    """What a part this big takes to print."""
    skin = min(mm3, mm2 * PRINT_SKIN_MM)
    return (skin + (mm3 - skin) * infill_pct / 100) / 1e6 * rho


def _box_shape(dims, holds_mm3, holds_mm2):
    w, d, h = dims
    return max(0.0, w * d * h - holds_mm3), 2 * (w * d + w * h + d * h) + holds_mm2


def shell_shape(m, thick, s):
    """(mm3, mm2) of a printed shell round this model with a skin this thick on
    it, worked out from the model's size."""
    if not m["closed"]:
        return None
    w, d, h = [v + 2 * thick for v in m["dims"][:2]] + [m["dims"][2] + thick]
    skin = m["skin_mm2"]
    if str(s.get("shell_style")).upper() == "CONTOUR":
        t, sw, st = (float(s[k]) for k in ("contour_mm", "strip_w_mm", "strip_t_mm"))
        seam = 2 * h + max(w, d)
        return skin * t + seam * sw * 2 * st, 2 * skin + seam * 2 * sw * 2
    wall = float(s["wall_mm"])
    return _box_shape((w + 2 * wall, d + 2 * wall, h + wall), m["volume_mm3"] + skin * thick, skin)


def flange_shape(m, s):
    """(mm3, mm2) of the flange along an upright cut, up one side, over and down the other."""
    w, d, h = m["dims"]
    face = (2 * h + max(w, d)) * float(s["flange_w_mm"])
    return face * float(s["flange_t_mm"]), 2 * face


def mold_box_shape(m, x, L):
    """(mm3, mm2) of a mold box for this method, before one is planned."""
    if not m["closed"]:
        return None
    t, wall = float(x["amount"]["thickness_mm"]), L["box_wall_mm"]
    relief = x["seam"]["name"] == "Open-face block" and m.get("back")
    w, d, h = (relief["width"], relief["length"], relief["depth"]) if relief else m["dims"]
    iw, id_, ih = w + 2 * t, d + 2 * t, h + t + 2 * L["box_rim_mm"]
    walls, plate = 2 * (iw + id_ + 2 * wall + 2 * BOX_EAR_MM) * ih, (iw + 2 * wall) * (id_ + 2 * wall)
    base = plate * BOX_PLATE_MM + iw * id_ * L["box_rim_mm"]  # the plate, and the step the sides close round
    mm3, mm2 = walls * wall + base, 2 * (walls + plate)
    if x["seam"]["id"] == "two_piece":  # a base on both halves, and a bed that fills half the room round the model
        room = max(0.0, iw * id_ * (h + t) - m["volume_mm3"]) / 2
        mm3, mm2 = mm3 + base + room, mm2 + 2 * plate + m["skin_mm2"] / 2 + 2 * ih * max(iw, id_)
    return mm3, mm2


# ------------------------------------------------------------ cost

def _rows(prices, key, data):
    """The prices for a material, of the product in use only. The person's own price is for whatever they buy."""
    pid = (data["materials"].get(key) or {}).get("product")
    return [r for r in prices.get(key) or [] if r.get("own") or not pid or r.get("for") in (None, pid)]


def _life(x, mat, casting):
    """The published number of casts from one mold: ([least, most], source) or None."""
    for k in LIFE_KEYS:
        f = mat["facts"].get(k) or {}
        v = f.get("value")
        v = v.get(casting) if isinstance(v, dict) else v
        v = v if isinstance(v, (list, tuple)) else [v]
        if v and all(_positive(q) for q in v):
            return [min(v), max(v)], f.get("source")
    return LIFE.get((mat["rubber"], casting))


def _mother_kg(mo, m, waste, mm3=None):
    """What a shell laid up by hand takes, waste included. mm3: the shell itself, once it was worked out; without it the model's surface times the thickness."""
    w, F = mo["weight_kg"], mo["facts"]
    if mm3:
        rho = advisor._mid((F.get("density_g_cc") or {}).get("value"))
        w = None if rho is None else mm3 / 1e6 * rho
    elif w is None:
        t, rho = advisor._mid((F.get("thickness_mm") or {}).get("value")), advisor._mid((F.get("density_g_cc") or {}).get("value"))
        w = None if t is None or rho is None else m["skin_mm2"] * t / 1e6 * rho
    return None if w is None else w * waste


def laminate(mo, m, waste, mm3=None):
    """What a fiberglass shell takes: (mat kg, resin kg, resin L), waste included."""
    kg, F = _mother_kg(mo, m, waste, mm3), mo["facts"]
    glass, resin = (advisor._mid((F.get(k) or {}).get("value")) for k in ("glass_pct", "resin_g_cc"))
    if None in (kg, glass, resin):
        return None, None, None
    return kg * glass / 100, kg * (1 - glass / 100), kg * (1 - glass / 100) / resin


def cost(x, mo, m, inp, data, prices, settings, original=False, built=None, insert_l=None):
    """What one mold costs in materials. built: {"shell" | "box": {"mm3", "mm2"}} for printed parts that are still right.
    "hand": {mother mold: {"shell_mm3", "mm3", "mm2"}}: a shell laid up by hand and its printed shims, once they were shown or saved.
    insert_l: the silicone for the insert, when one is chosen (it goes in the printed mother mold only)."""
    mat, a, built = data["materials"][x["id"]], x["amount"], built or {}
    L = {k: float(v["value"]) for k, v in data["limits"].items()}
    waste, rho = 1 + L["waste_pct"] / 100, advisor._mid(data["mothers"]["printed"]["facts"]["density_g_cc"]["value"])
    real = built.get("plaster") if x["id"] == "plaster_piece" else None  # the pieces themselves, once they were shown or built
    lines = [{"what": "Mold material", "key": x["id"], "kg": real["kg"] if real else a["kg"], "l": None if x["id"] == "plaster_piece" else a["l"], "note": "From the plaster pieces" if real else None}]

    def printed(what, shape, made):
        kg = None if shape is None or not rho else filament_kg(shape[0], shape[1], float(settings["shell_infill_pct"]), rho) * waste
        lines.append({"what": what, "key": "filament", "kg": kg, "l": None, "note": "As built" if made else "Estimated from the size, before it is built"})
    laid = (built.get("hand") or {}).get(mo["id"]) if mo else None
    shell, by = laid and laid["shell_mm3"], "From the shell's pieces, flanges included" if laid else None
    if mo and mo["id"] == "printed":
        b = built.get("shell")
        two = x["seam"]["id"] in ("two_piece", "multi_piece")
        with_flange = bool(b and b.get("flange"))
        printed("Mother mold and flange" if with_flange else "Mother mold", (b["mm3"], b["mm2"]) if b else shell_shape(m, a["thickness_mm"] if original else 0.0, settings), b)
        if two and not with_flange:
            printed("Flange", flange_shape(m, settings), None)
        if insert_l:
            lines.append({"what": "Insert", "key": "insert_silicone", "name": "Silicone", "kg": None, "l": insert_l, "note": None})
    elif mo and mo["id"] == "fiberglass":
        mat_kg, res_kg, res_l = laminate(mo, m, waste, shell)
        lines.append({"what": "Mother mold", "key": "fiberglass_mat", "kg": mat_kg, "l": None, "note": by})
        lines.append({"what": "Mother mold", "key": "fiberglass_resin", "kg": res_kg, "l": res_l, "note": by})
        if x["seam"]["id"] in ("two_piece", "multi_piece"):
            printed("Flange", flange_shape(m, settings), None)
    elif mo:
        lines.append({"what": "Mother mold", "key": mo["id"], "kg": _mother_kg(mo, m, waste, shell), "l": None, "note": by})
        if mo["id"] == "plaster":  # plaster with fiber: how much fiber isn't known
            lines.append({"what": "Reinforcement", "key": "fiber", "kg": None, "l": None, "note": None})
        if x["seam"]["id"] in ("two_piece", "multi_piece"):
            printed("Flange", flange_shape(m, settings), None)
    elif x["id"].endswith("_pour"):
        b = built.get("box")
        printed("Mold box", (b["mm3"], b["mm2"]) if b else mold_box_shape(m, x, L), b)
    elif real:
        printed("Printed box and dams", (real["mm3"], real["mm2"]), built.get("box"))

    if laid and laid["mm3"]:
        kg = filament_kg(laid["mm3"], laid["mm2"], float(settings["shell_infill_pct"]), rho) * waste if rho else None
        lines.append({"what": "Printed shims", "key": "filament", "kg": kg, "l": None, "note": "From the shims themselves"})

    def total(molds=1):
        """Each material bought once for everything it's used in."""
        got, used, spent, whole = {}, 0.0, 0.0, True
        for k in dict.fromkeys(q["key"] for q in lines):
            mine = [q for q in lines if q["key"] == k]
            f = molds if k == x["id"] else 1
            kg = None if any(q["kg"] is None for q in mine) else sum(q["kg"] for q in mine) * f
            l = None if any(q["l"] is None for q in mine) else sum(q["l"] for q in mine) * f  # noqa: E741
            b = buy(kg, l, _rows(prices, k, data)) if kg or l else None
            got[k] = b
            if b is None:
                whole = False
            else:
                used, spent = used + b["used"], spent + b["buy"]
        return got, used, spent, whole
    got, used, spent, whole = total()
    word = names(data)
    for q in lines:
        b, sum_kg = got[q["key"]], sum(p["kg"] or 0 for p in lines if p["key"] == q["key"])
        q["name"] = word.get(q["key"], q.get("name"))
        share = 1.0 if q["kg"] is None else q["kg"] / sum_kg  # by volume alone: the line is all of its material
        q["used"] = None if b is None else round(b["used"] * share, 2)
        q["missing"] = None if b else "amount" if q["kg"] is None and q["l"] is None else "price"
    known = any(got.values())
    out = {"lines": lines, "buys": [dict(b, key=k, name=word.get(k, k)) for k, b in got.items() if b], "complete": whole,
           "used": round(used, 2) if known else None, "buy": round(spent, 2) if known else None, "casts": inp["casts"], "life": None, "molds": [1, 1], "per_cast": None,
           "extras": [dict({q: r.get(q) for q in ("product", "size", "price", "seller", "url", "read", "own")}, name=OTHER[k], key=k)
                      for k in ["release_agent", "sealer"] + ["fiber"] * any(q["key"] == "fiber" for q in lines) for r in (prices.get(k) or [])[:1]]}  # how much of these a mold takes isn't known
    life = _life(x, mat, inp["casting"])
    if life:
        (lo, hi), src = life
        out["life"] = {"casts": [lo, hi], "source": src}
        out["molds"] = [math.ceil(inp["casts"] / hi), math.ceil(inp["casts"] / lo)]
    if known:
        ends = [total(n) for n in out["molds"]]
        out["per_cast"] = {k: [round(e[i] / inp["casts"], 2) for e in ends] for k, i in (("used", 1), ("buy", 2))}
    return out


# ------------------------------------------------------------ time

_NUM = r"(\d+(?:\.\d+)?)"
_UNIT = r"(minutes?|mins?|hours?|hrs?|h|days?|weeks?)\b"
_SPAN = re.compile(rf"{_NUM}\s*(?:{_UNIT})?\s*(?:to|-|\u2013|or)\s*{_NUM}\s*{_UNIT}", re.I)
_ONE = re.compile(rf"{_NUM}\s*{_UNIT}", re.I)


def _per(word):
    w = word.lower()
    return HOURS["min" if w.startswith("min") else w[0]]


def hours(fact):
    """A published time as (least, most, open) in hours, open when the maker
    only gives the least; None when there's no figure in it."""
    v = (fact or {}).get("value")
    unit = (fact or {}).get("unit") or ""
    if isinstance(v, (list, tuple)):
        v = " to ".join(f"{q:g}" for q in v if _positive(q)) + f" {unit}" if v else None
    elif _positive(v):
        v = f"{v:g} {unit}"
    if not isinstance(v, str):
        return None
    s = _SPAN.search(v)
    if s:
        lo, hi = float(s[1]) * _per(s[2] or s[4]), float(s[3]) * _per(s[4])
        return (min(lo, hi), max(lo, hi), False)
    s = _ONE.search(v)
    if not s:
        return None
    t, before = float(s[1]) * _per(s[2]), v[:s.start()].lower()
    if re.search(r"(up to|within|under|less than|no more than|at most)\s*$", before):
        return (0.0, t, False)
    return (t, t, bool(re.search(r"(at least|minimum|min\.?|over|more than)\s*(of\s*)?$", before) or re.match(r"\s*(minimum|or more|or longer|\+)", v[s.end():].lower())))


def _pieces(x, mo, kind):
    if kind == "rigid":
        n = re.match(r"(\d+)", x["seam"]["name"])
        return 1 if x["seam"]["id"] == "one_piece" else int(n[1]) if n else 2
    return {"two_piece": 2, "multi_piece": max(2, mo["pieces"] if mo else 2)}.get(x["seam"]["id"], 1)


def ready(x, mo, data, coats=None, pieces=None):
    """How long until the mold can be used: {"lo", "hi", "open", "complete", "steps"}, in hours."""
    mat = data["materials"][x["id"]]
    kind = "rigid" if x["id"] == "plaster_piece" else "poured" if x["id"].endswith("_pour") else "brushed"
    n = pieces or _pieces(x, mo, kind)
    steps = []

    def add(what, fact, lo=1, hi=None):
        t, hi = hours(fact), lo if hi is None else hi
        steps.append({"what": what, "lo": t and t[0] * lo, "hi": t and t[1] * hi, "open": bool(t and t[2]), "source": (fact or {}).get("source")})
    each = "" if n == 1 else (", both halves" if n == 2 and kind != "rigid" else f", {n} pieces")
    F = mat["facts"]
    if kind == "brushed":
        c = [int(q) for q in re.findall(r"\d+", coats or x["amount"]["coats"])] or [1]
        gaps = [(c[0] - 1) * n, (c[-1] - 1) * n]  # the last coat is followed by the cure
        if gaps[1]:
            add(f"Between coats, {gaps[0]}" + (f" to {gaps[1]}" if gaps[1] != gaps[0] else "") + f" wait{'' if gaps[1] == 1 else 's'}{each}", F.get("recoat"), *gaps)
    add(("Set and dry" if kind == "rigid" else "Full cure" if x["id"] == "latex" else "Cure") + each, F.get("cure"), n)
    if mo and mo["id"] != "printed":
        add(f"{mo['name']} mother mold", mo["facts"].get("cure"))
    have = [s for s in steps if s["lo"] is not None]
    return {"steps": steps, "complete": len(have) == len(steps), "open": any(s["open"] for s in have),
            "lo": sum(s["lo"] for s in have) if have else None, "hi": sum(s["hi"] for s in have) if have else None}


def _t(v, unit):
    s = f"{v:.1f}".rstrip("0").rstrip(".") if v < 10 else f"{v:.0f}"
    return s, f"{unit}{'' if s == '1' else 's'}"


def span_text(lo, hi, more=False):
    """"16 hours", "8.5 to 12 days", "at least 7 days"."""
    unit, f = ("minute", 60) if hi < 1.5 else ("hour", 1) if hi < 48 else ("day", 1 / 24)
    if 0 < lo * f < 1:  # "9 hours to 3.2 days"
        return f"{span_text(lo, lo)} to {span_text(hi, hi)}"
    a, b = _t(lo * f, unit), _t(hi * f, unit)
    t = f"{b[0]} {b[1]}" if a[0] == b[0] else f"{a[0]} to {b[0]} {b[1]}"
    return f"at least {t}" if more else t


def ready_text(r):
    """The time for a method in one line (None when none of it is known)."""
    if r["lo"] is None:
        return None
    return span_text(r["lo"], r["lo"] if not r["complete"] else r["hi"], r["open"] or not r["complete"])


def add_to(advice, data, prices, settings, original=False, built=None, insert_l=None):
    """Put the cost and the time on every method and mother mold of an advice. The order stays as it is."""
    base = data
    L = {k: float(v["value"]) for k, v in data["limits"].items()}
    data = advisor.with_products(base, advice.get("picks"))
    for x in advice["methods"]:
        opts, by = [], {}  # by mother mold, kept here: the methods share their list of mother molds
        for mo in x["mothers"] or [None]:
            r = ready(x, mo, data)
            e = {"cost": cost(x, mo, advice["measures"], advice["inputs"], data, prices, settings, original, (built or {}).get(x["id"]), insert_l),
                 "ready": dict(r, text=ready_text(r), steps=[dict(s, text=None if s["lo"] is None else span_text(s["lo"], s["hi"], s["open"])) for s in r["steps"]])}
            opts.append(e)
            if mo is not None:
                by[mo["id"]] = {"used": e["cost"]["used"], "buy": e["cost"]["buy"], "complete": e["cost"]["complete"], "ready": e["ready"]["text"], "ready_complete": r["complete"]}
        x["estimate"] = dict(opts[0], mothers=by)
        for p in x.get("products") or []:  # what the same mold comes to in each product
            own = advisor.with_products(base, {x["id"]: p["id"]})
            mat, mo = own["materials"][x["id"]], (x["mothers"] or [None])[0]
            y = dict(x, amount=advisor._rounded(advisor._amount(x["id"], advice["measures"], own, L, mat)))
            c, r = cost(y, mo, advice["measures"], advice["inputs"], own, prices, settings, original, (built or {}).get(x["id"]), insert_l), ready(y, mo, own)
            p.update(cost={"used": c["used"], "buy": c["buy"], "complete": c["complete"], "rubber": c["lines"][0]["used"] is not None}, ready=ready_text(r), ready_complete=r["complete"],
                     facts={k: mat["facts"].get(k) for k in ("hardness_shore_a", "elongation_pct", "tear", "thickness_mm")})
    return advice
