"""How real molds turned out: the person's own record, kept in Documents, clear
of updates. Each result carries the model's measurements and the advice given
at the time, so it can be compared with a new model and held against the
limits behind the advice.

A limit is only ever changed when the person accepts a proposal. A proposal
says how many results support it, and how many point the other way."""
import json
import math
import os
import shutil
import threading
import time
import uuid

import advisor

FILE = "mold results.json"
BACKUP = "mold results (backup).json"
LOCK = threading.RLock()

SEAMS = {"glove": "One-piece glove", "slit": "Slit skin", "two_piece": "Two-piece skin", "multi_piece": "Multi-piece skin",
         "block": "One-piece block", "block_slit": "Block cut on one side", "block_two": "Two-piece block",
         "rigid_one": "One-piece mold", "rigid_two": "Two-piece mold", "rigid_multi": "Multi-piece mold"}
SEAMS_FOR = {"brushed": ["glove", "slit", "two_piece", "multi_piece"], "poured": ["block", "block_slit", "block_two"],
             "rigid": ["rigid_one", "rigid_two", "rigid_multi"]}
OUTCOMES = {"clean": "Came off clean", "hard": "Hard to remove", "torn": "Mold tore", "cast_broke": "Cast broke",
            "stuck": "Would not come off", "failed": "Failed before casting"}
FAILURES = {"seam": "Seam opened", "tear": "Rubber tore", "shell_hung": "Mother mold hung up", "shell_weak": "Mother mold bent or broke",
            "cure": "Did not cure", "stuck_original": "Stuck to the original", "detail": "Lost detail", "thin": "Thin part snapped",
            "heavy": "Too heavy to handle", "size": "Wrong size", "bubbles": "Air bubbles", "other": "Something else"}
UNITS = ("g", "kg", "oz", "lb", "ml", "l", "floz", "gal")
TEXTS = {"product": 120, "notes": 4000}


def kind(method):
    return "brushed" if method in advisor.BRUSHED else "poured" if method in advisor.RUBBERS else "rigid"


# ------------------------------------------------------------ the file

class Store:
    """The results file in `folder`. Written whole each time to a new file that
    then takes its place, with the one before kept as a backup."""

    def __init__(self, folder):
        self.path = os.path.join(folder, FILE)
        self.backup = os.path.join(folder, BACKUP)

    @staticmethod
    def _load(path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or not isinstance(d.get("results"), list):
            raise ValueError("not a results file")
        return d

    def read(self):
        for path in (self.path, self.backup):
            try:
                return self._load(path)
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                if path == self.backup or not os.path.isfile(self.backup):
                    raise RuntimeError(f"The mold results cannot be read, so nothing was changed. The file is {self.path}.")
        return {"version": 1, "results": []}

    def write(self, d):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        if os.path.isfile(self.path):
            try:
                self._load(self.path)
                shutil.copyfile(self.path, self.backup)
            except (OSError, ValueError):  # damaged: set it aside, never over the good backup
                os.replace(self.path, self.path[:-5] + time.strftime(" (damaged %Y-%m-%d %H%M%S).json"))
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def save(self, fields, data, context=None, rid=None):
        """A new result (context: the scan, its measurements and the advice), or
        with rid, new fields for one saved before; what was measured and
        advised then stays as it was."""
        with LOCK:
            d = self.read()
            now = time.strftime("%Y-%m-%dT%H:%M:%S")
            if rid:
                r = next((x for x in d["results"] if x["id"] == rid), None)
                if r is None:
                    raise RuntimeError("That result is not there any more.")
                r["result"] = dict(r["result"], **check(fields, data))
                r["updated"] = now
            else:
                r = dict(context or {}, id=uuid.uuid4().hex[:12], created=now, updated=now, result=check(fields, data))
                d["results"].append(r)
            self.write(d)
            return r

    def delete(self, rid):
        with LOCK:
            d = self.read()
            left = [x for x in d["results"] if x["id"] != rid]
            if len(left) == len(d["results"]):
                raise RuntimeError("That result is not there any more.")
            d["results"] = left
            self.write(d)

    def dismiss(self, p):
        """Not now: this proposal stays away until other results stand behind it."""
        with LOCK:
            d = self.read()
            d.setdefault("dismissed", {})[p["limit"]] = {"to": p["to"], "ids": sorted(x["id"] for x in p["support"])}
            self.write(d)

    def accepted(self, p):
        with LOCK:
            d = self.read()
            d.setdefault("changes", []).append({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "limit": p["limit"], "from": p["from"], "to": p["to"],
                                                "ids": [x["id"] for x in p["support"]]})
            self.write(d)


def _number(v, name, lo, hi, whole=False):
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise RuntimeError(f"{name} needs a number.")
    if not math.isfinite(x) or not lo <= x <= hi or (whole and x != int(x)):
        raise RuntimeError(f"{name} must be {'a whole number ' if whole else ''}from {lo:g} to {hi:g}.")
    return int(x) if whole else x


def check(v, data):
    """The fields of a result, cleaned, or an error that says what's missing.
    Only the mold material, the seam and how it came off have to be there."""
    method = v.get("method")
    if method not in data["materials"]:
        raise RuntimeError("Pick the mold material.")
    if v.get("seam") not in SEAMS_FOR[kind(method)]:
        raise RuntimeError("Pick the seam.")
    if v.get("outcome") not in OUTCOMES:
        raise RuntimeError("Pick how it came off.")
    mother = v.get("mother") or None
    if mother is not None and mother != "none" and mother not in data["mothers"]:
        raise RuntimeError("Pick the mother mold from the list.")
    casting = v.get("casting") or None
    if casting is not None and casting not in data["castings"]:
        raise RuntimeError("Pick a casting material from the list.")
    failed = [x for x in (v.get("failed") or []) if x in FAILURES]
    amount = _number(v.get("amount"), "Amount mixed", 0.001, 100000)
    unit = v.get("amount_unit")
    if amount is not None and unit not in UNITS:
        raise RuntimeError("Pick a unit for the amount mixed.")
    out = {"method": method, "seam": v["seam"], "mother": mother, "outcome": v["outcome"], "casting": casting,
           "coats": _number(v.get("coats"), "Coats", 1, 200, True), "thickness_mm": _number(v.get("thickness_mm"), "Thickness", 0.1, 500),
           "amount": amount, "amount_unit": unit if amount is not None else None,
           "casts": _number(v.get("casts"), "Casts so far", 0, 100000, True), "failed": failed}
    for k, most in TEXTS.items():
        t = str(v.get(k) or "").strip()
        if len(t) > most:
            raise RuntimeError(f"{k.capitalize()} can be at most {most} characters.")
        out[k] = t
    return out


def snapshot(advice, data):
    """The advice as given, without what can be looked up again."""
    keep = ("id", "name", "example", "verdict", "score", "seam", "mother", "amount")
    return {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "inputs": advice["inputs"], "limits": {k: v["value"] for k, v in data["limits"].items()},
            "methods": [dict({k: m[k] for k in keep}, mother_id=m["mothers"][0]["id"] if m["mothers"] else "none",
                             reasons=[{"good": r["good"], "text": r["text"]} for r in m["reasons"]]) for m in advice["methods"]]}


# ------------------------------------------------------------ similar models

def _near(a, b, times):
    """1 for the same, down to 0 at `times` bigger or smaller."""
    if a <= 0 or b <= 0:
        return 0.0
    return max(0.0, 1 - abs(math.log(a / b)) / math.log(times))


def similar(m, results, limits, scan=None, enough=0.62, most=5):
    """Results from models like this one, most alike first: [{"id", "score",
    "why": [...]}]. Size, stretch and overhang count most; a relief is only
    like a relief."""
    L = lambda k: float(limits[k]["value"])  # noqa: E731
    relief = advisor._is_relief(m, {k: float(v["value"]) for k, v in limits.items()})
    out = []
    for r in results:
        o = r.get("measures")
        if not o:
            continue
        o_relief = advisor._is_relief(o, {k: float(v["value"]) for k, v in limits.items()})
        same = bool(scan) and r.get("scan") == scan
        if not same and (o_relief != relief or _near(m["size"], o["size"], 2.2) < 0.3 or _near(m["stretch"], o["stretch"], 2.0) < 0.3):
            continue  # size and stretch decide a mold: nothing else makes up for them
        why, got, full = [], 0.0, 0.0

        def part(weight, match, text):
            nonlocal got, full
            full += weight
            got += weight * match
            if match >= 0.5 and text:
                why.append((weight * match, text))
        part(3, _near(m["size"], o["size"], 2.2), f"close in size, {o['size']:g} mm")
        if relief and o_relief:
            part(2, 1.0, "also a flat relief")
        s, t = m["stretch"], o["stretch"]
        part(3, _near(s, t, 2.0), "also lifts straight off" if s <= 1.01 and t <= 1.01 else f"needs a similar stretch, {t:.1f}×")
        a, b = m["cuts"][-1][1], o["cuts"][-1][1]
        part(2, max(0.0, 1 - abs(a - b) / max(2.0, 0.6 * max(a, b))), f"similar overhang after cuts, {advisor._pct(b)}")
        g, h = len(m["gaps_cm2"]), len(o["gaps_cm2"])
        part(1.5, float((g > 0) == (h > 0)), "also has closed gaps" if g and h else None)
        n, k = m["thin_pct"] >= L("thin_share"), o["thin_pct"] >= L("thin_share")
        part(1, float(n == k), "also has thin parts" if n and k else None)
        d, e = m["detail_pct"] >= L("detail_share"), o["detail_pct"] >= L("detail_share")
        part(1, float(d == e), "also has fine detail" if d and e else None)
        score = got / full
        if same:
            score, why = 1 + score, [(9, "the same scan" + (f", then {o['size']:g} mm" if abs(o["size"] - m["size"]) > 0.5 else ""))] + why
        if score >= enough and why:
            out.append({"id": r["id"], "score": round(score, 3), "why": [t for _, t in sorted(why, key=lambda x: -x[0])][:3]})
    out.sort(key=lambda x: -x["score"])
    # a few for each material, so one much-used material doesn't push the rest out
    seen, few, by = {}, [], {r["id"]: r for r in results}
    for x in out:
        k = by[x["id"]]["result"]["method"]
        seen[k] = seen.get(k, 0) + 1
        x["method"] = k
        if seen[k] <= most:
            few.append(x)
    return few


# ------------------------------------------------------------ limits against results

NOT_THE_SHAPE = {"cure", "stuck_original", "bubbles"}  # these fail a mold whatever its shape


def tested(r, data):
    """What one result says about the limits: [(limit, value tried, held)].
    Unclear results (it came off, but it was hard to remove) say nothing."""
    m, v = r.get("measures"), r["result"]
    if not m:
        return []
    out, F = [], set(v["failed"])
    clean = v["outcome"] == "clean"
    broke = v["outcome"] in ("torn", "stuck", "cast_broke") and not F & NOT_THE_SHAPE
    k, seam_, rub = v["method"], v["seam"], data["materials"][v["method"]]["rubber"]
    left = m["cuts"][-1][1]

    def add(limit, value, held):
        if value is not None and limit in data["limits"]:
            out.append((limit, float(value), bool(held)))
    adv = next((x for x in (r.get("advice") or {}).get("methods", []) if x["id"] == k), {})
    # how far it stretched: only where the shape, not the shell, was the trouble
    if (clean or (broke and "shell_hung" not in F)) and m["stretch"] > 1.01 and kind(k) != "rigid":
        limit = {"glove": "glove_" + str(rub), "slit": "slit_" + str(rub), "block": "block_whole", "block_slit": "block_slit"}.get(seam_)
        if limit and not (seam_ in ("glove", "block") and m["gaps_cm2"]):
            add(limit, m["stretch"], clean)
    hung = "shell_hung" in F and left >= 0.3  # with next to no overhang, something else held it
    if k == "latex" and v["mother"] not in (None, "none") and (clean or hung):
        add("thin_skin_overhang", left, not hung)
    if v["mother"] == "printed" and (clean or hung):
        add("print_overhang", left, not hung)
    if v["mother"] == "printed" and clean and not F & {"shell_weak"}:
        add("print_mm", m["size"], True)
    if v["mother"] == "bandage":
        kg = advisor.cast_kg(m["volume_mm3"], v["casting"], data) if m["closed"] and v["casting"] else None
        weak = "shell_weak" in F
        if weak:  # blame whichever it was nearer the limit of
            a = m["size"] / data["limits"]["bandage_mm"]["value"]
            b = (kg or 0) / data["limits"]["bandage_cast_kg"]["value"]
            add(*(("bandage_mm", m["size"]) if a >= b else ("bandage_cast_kg", kg)), False)
        elif clean:
            add("bandage_mm", m["size"], True)
            add("bandage_cast_kg", kg, True)
    if kind(k) == "rigid":
        rigid = m["lift_pct"] if seam_ == "rigid_one" else advisor._best_cut(m, data["limits"]["rigid_ok"]["value"])[1]
        if clean:
            add("rigid_max", rigid, True)
        elif broke:
            add("rigid_ok", rigid, False)
    w = (adv.get("amount") or {}).get("skin_kg")
    if k in ("urethane_brush", "silicone_brush") and w:
        if "heavy" in F:
            add("skin_kg", w, False)
        elif clean:
            add("skin_kg_max", w, True)
    if kind(k) == "poured" and clean and "heavy" not in F:
        add("block_l_max", (adv.get("amount") or {}).get("l"), True)
    return out


STEP = {"×": 0.01, "%": 0.1, "mm": 1.0, "kg": 0.1, "l": 0.1}


def _round(x, unit, up):
    s = STEP.get(unit, 0.01)
    return round((math.ceil if up else math.floor)(round(x / s, 6)) * s, 4)


def proposals(results, data, dismissed=None):
    """Changes to limits that the results call for. For each limit: raise it to
    what held above it, or lower it to just under what failed below it. With
    two or more results behind a change it goes only as far as two of them
    reach, and it takes more results for it than against it."""
    seen = {}
    for r in results:
        for limit, x, held in tested(r, data):
            seen.setdefault(limit, []).append({"id": r["id"], "value": round(x, 3), "held": held})
    out = []
    for limit, ev in seen.items():
        L = data["limits"][limit]
        now, held, fell = float(L["value"]), [e for e in ev if e["held"]], [e for e in ev if not e["held"]]
        best = None
        for e in held:
            if e["value"] > now + 1e-9:
                sup, con = [x for x in held if x["value"] >= e["value"]], [x for x in fell if x["value"] <= e["value"]]
                to = _round(e["value"], L["unit"], True)
                key = (min(len(sup), 2), e["value"])
                if len(sup) > len(con) and to <= L["max"] and (best is None or key > best[0]):
                    best = (key, to, sup, con)
        for e in fell:
            if e["value"] <= now + 1e-9:
                sup, con = [x for x in fell if x["value"] <= e["value"]], [x for x in held if x["value"] >= e["value"]]
                to = _round(e["value"] * 0.95, L["unit"], False)
                key = (min(len(sup), 2), e["value"])
                if len(sup) > len(con) and L["min"] <= to < now and (best is None or key > best[0]):
                    best = (key, to, sup, con)
        if best is None:
            continue
        _, to, sup, con = best
        ids = sorted(x["id"] for x in sup)
        no = (dismissed or {}).get(limit)
        if no and no["to"] == to and no["ids"] == ids:
            continue
        out.append({"limit": limit, "label": L["label"], "unit": L["unit"], "from": now, "to": to, "support": sup, "against": con,
                    "weak": len(sup) < 2})
    out.sort(key=lambda p: -len(p["support"]))
    return out
