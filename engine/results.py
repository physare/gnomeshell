"""How real molds turned out: the person's own record, kept in Documents, clear
of updates. Each result carries the model's measurements and the advice given
at the time, so it can be compared with a new model and held against the
limits behind the advice. Its photos are in a folder beside the file.

What was recorded is never rewritten: when the app's way of measuring changes
and the scan behind a result is measured again, the new numbers are kept
beside the old ones ("again"), and a result without them is marked as older
wherever it is compared.

A limit is only ever changed when the person accepts a proposal. A proposal
says how many results support it, and how many point the other way."""
import json
import math
import os
import re
import shutil
import threading
import time
import uuid

import advisor

FILE = "mold results.json"
BACKUP = "mold results (backup).json"
PHOTOS = "mold result photos"  # a folder for each result, by its id
FORMAT = 2  # 2: photos, the planned skin and the measurement version. Everything in 1 is still valid as it is
MAX_PHOTOS, MAX_PHOTO_BYTES, MAX_PHOTO_PX = 24, 8 << 20, 4096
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


# The way the app measured before measurements had a version: 0.34.1 already measured as version 1 does.
UNVERSIONED = (0, 34, 1)


def kind(method):
    return "brushed" if method in advisor.BRUSHED else "poured" if method in advisor.RUBBERS else "rigid"


# ------------------------------------------------------------ which measurement

def way(r):
    """The version of the measurement a result was recorded with (0: before they were counted)."""
    v = r.get("measure_version")
    if v is None:
        try:
            v = int(tuple(int(x) for x in str(r.get("app") or "0").split(".")) >= UNVERSIONED)
        except ValueError:
            v = 0
    return v


def numbers(r, now=None):
    """(the measurements to compare a result by, whether they were taken the way
    the app measures now). now: measure.VERSION, or None to take every result as it is."""
    a = r.get("again") or {}
    if now is None or not r.get("measures") or way(r) == now:
        return r.get("measures"), True
    if a.get("measures") and a.get("version") == now:
        return a["measures"], True
    return (a["measures"] if a.get("measures") and a.get("version", 0) > way(r) else r["measures"]), False


def standing(r, now, has_scan):
    """Where a result stands: "current", "again" (measured again since), or older and "older" (can be measured again),
    "missing" (its scan is gone) or "changed" (its scan is not the same model any more, or cannot be read)."""
    if numbers(r, now)[1]:
        return "current" if not r.get("measures") or way(r) == now else "again"
    if not has_scan(r["scan"]):
        return "missing"
    return "changed" if (r.get("again_failed") or {}).get("version") == now else "older"


def same_model(m, dims, volume, area):
    """Whether a scan is still the model these measurements were taken of."""
    near = lambda a, b, share, least: abs(a - b) <= max(least, share * abs(a))  # noqa: E731
    return all(near(a, b, 0.001, 0.15) for a, b in zip(m["dims"], dims)) and near(m["area_mm2"], area, 0.003, 1) and \
        (not m["closed"] or near(m["volume_mm3"], volume, 0.003, 1))


# ------------------------------------------------------------ photos

def jpeg_size(b):
    """(width, height) of a JPEG, or None for anything else or one that is cut short."""
    if b[:3] != b"\xff\xd8\xff" or b"\xff\xd9" not in b[-64:]:
        return None
    i, size = 2, None
    while i + 4 <= len(b):
        if b[i] != 0xFF:
            return None
        k = b[i + 1]
        if k == 0xFF:  # filler
            i += 1
            continue
        n = int.from_bytes(b[i + 2:i + 4], "big")
        if k in (0xC0, 0xC1, 0xC2) and i + 9 <= len(b):
            size = int.from_bytes(b[i + 7:i + 9], "big"), int.from_bytes(b[i + 5:i + 7], "big")
        if k == 0xDA:  # the picture itself starts
            return size if size and all(size) else None
        i += 2 + n
    return None


def check_photo(full, small):
    """The size of a photo as the screen prepared it: a JPEG, upright, no bigger than it needs to be, with a small copy."""
    size, thumb = jpeg_size(full), jpeg_size(small)
    if not size or not thumb:
        raise RuntimeError("That file is not a picture GnomeShell can read, so it was not added.")
    if len(full) > MAX_PHOTO_BYTES or len(small) > MAX_PHOTO_BYTES // 8 or max(size) > MAX_PHOTO_PX:
        raise RuntimeError("That photo is too large to keep.")
    return size


# ------------------------------------------------------------ the file

class Store:
    """The results file in `folder`. Written whole each time to a new file that
    then takes its place, with the one before kept as a backup."""

    def __init__(self, folder):
        self.path = os.path.join(folder, FILE)
        self.backup = os.path.join(folder, BACKUP)
        self.photos = os.path.join(folder, PHOTOS)

    @staticmethod
    def _load(path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or not isinstance(d.get("results"), list):
            raise ValueError("not a results file")
        return d

    def read(self):
        with LOCK:  # Windows will not replace a file while another request reads it
            return self._read()

    def _read(self):
        for path in (self.path, self.backup):
            try:
                return self._load(path)
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                if path == self.backup or not os.path.isfile(self.backup):
                    raise RuntimeError(f"The mold results cannot be read, so nothing was changed. The file is {self.path}.")
        return {"version": FORMAT, "results": []}

    def _keep_format(self, old):
        """A copy of the file as it was, before the first change in a newer format. It is never written over."""
        for path in (self.path, self.backup):
            try:
                if self._load(path).get("version", 1) != old:
                    continue
            except (OSError, ValueError):
                continue
            to = f"{self.path[:-5]} (before format {FORMAT}).json"
            if os.path.exists(to):
                to = to[:-5] + time.strftime(" %Y-%m-%d %H%M%S.json")
            shutil.copyfile(path, to)
            return

    def write(self, d):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        if d.get("version", 1) < FORMAT:
            self._keep_format(d.get("version", 1))
            d["version"] = FORMAT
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

    def photo(self, rid, pid, small=False):
        """Where a photo is, or None for a name that is not one."""
        if not re.fullmatch(r"[\w-]{1,40}", str(rid)) or not re.fullmatch(r"[0-9a-f]{12}", str(pid)):
            return None
        return os.path.join(self.photos, rid, pid + (".small.jpg" if small else ".jpg"))

    def _drop_photos(self, rid, pids):
        for path in [self.photo(rid, p, small) for p in pids for small in (False, True)]:
            try:
                os.remove(path)
            except (OSError, TypeError):  # gone already, or open in another program: the result no longer names it
                pass
        try:
            os.rmdir(os.path.join(self.photos, rid))  # only when it is empty
        except OSError:
            pass

    def save(self, fields, data, context=None, rid=None, photos=(), drop=()):
        """A new result (context: the scan, its measurements and the advice), or
        with rid, new fields for one saved before; what was measured and
        advised then stays as it was. photos: new ones as (JPEG, small JPEG).
        drop: the ids of photos to remove."""
        fields, sizes = check(fields, data), [check_photo(*p) for p in photos]
        with LOCK:
            d = self.read()
            now = time.strftime("%Y-%m-%dT%H:%M:%S")
            if rid:
                r = next((x for x in d["results"] if x["id"] == rid), None)
                if r is None:
                    raise RuntimeError("That result is not there any more.")
                r["result"] = dict(r["result"], **fields)
                r["updated"] = now
            else:
                r = dict(context or {}, id=uuid.uuid4().hex[:12], created=now, updated=now, result=fields)
                d["results"].append(r)
            had = r.get("photos") or []
            gone = [p["id"] for p in had if p["id"] in set(drop)]
            new = [{"id": uuid.uuid4().hex[:12], "w": w, "h": h, "added": now} for w, h in sizes]
            if len(had) - len(gone) + len(new) > MAX_PHOTOS:
                raise RuntimeError(f"A result can have at most {MAX_PHOTOS} photos.")
            if had or new:
                r["photos"] = [p for p in had if p["id"] not in gone] + new
            try:  # the pictures first: the file never names one that is not there
                for p, both in zip(new, photos):
                    os.makedirs(os.path.join(self.photos, r["id"]), exist_ok=True)
                    for small, b in enumerate(both):
                        path = self.photo(r["id"], p["id"], small)
                        with open(path + ".tmp", "wb") as f:
                            f.write(b)
                        os.replace(path + ".tmp", path)
                self.write(d)
            except Exception:
                self._drop_photos(r["id"], [p["id"] for p in new])
                raise
            if gone:
                self._drop_photos(r["id"], gone)
            return r

    def delete(self, rid):
        with LOCK:
            d = self.read()
            r = next((x for x in d["results"] if x["id"] == rid), None)
            if r is None:
                raise RuntimeError("That result is not there any more.")
            d["results"] = [x for x in d["results"] if x is not r]
            self.write(d)
            if r.get("photos"):
                self._drop_photos(rid, [p["id"] for p in r["photos"]])

    def measured(self, rids, version, app, measures=None, why=None):
        """The scan behind these results was measured again, or could not be (why).
        What was recorded at the time stays as it is."""
        with LOCK:
            d, at, hit = self.read(), time.strftime("%Y-%m-%dT%H:%M:%S"), False
            for r in d["results"]:
                if r["id"] in rids:
                    hit = True
                    if measures:
                        r["again"] = {"version": version, "app": app, "at": at, "measures": measures}
                        r.pop("again_failed", None)
                    else:
                        r["again_failed"] = {"version": version, "at": at, "why": why}
            if hit:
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


def similar(m, results, limits, scan=None, enough=0.62, most=5, now=None):
    """Results from models like this one, most alike first: [{"id", "score",
    "why": [...], "older"}]. Size, stretch and overhang count most; a relief is
    only like a relief. most: for each material, or None for all of them.
    older: compared by an older way of measuring, so the match is less sure."""
    L = lambda k: float(limits[k]["value"])  # noqa: E731
    relief = advisor._is_relief(m, {k: float(v["value"]) for k, v in limits.items()})
    out = []
    for r in results:
        o, current = numbers(r, now)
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
            out.append({"id": r["id"], "score": round(score, 3), "why": [t for _, t in sorted(why, key=lambda x: -x[0])][:3],
                        "older": not current})
    out.sort(key=lambda x: -x["score"])
    # a few for each material, so one much-used material doesn't push the rest out
    seen, few, by = {}, [], {r["id"]: r for r in results}
    for x in out:
        k = by[x["id"]]["result"]["method"]
        seen[k] = seen.get(k, 0) + 1
        x["method"] = k
        if most is None or seen[k] <= most:
            few.append(x)
    return few


# ------------------------------------------------------------ by product

def _words(t):
    return re.findall(r"[^\W_]+", str(t).casefold())


def product_key(text, mat):
    """(what a product's results are counted under, its name), whichever way
    it was typed: "brush on 50" and "Smooth-On Brush-On 50" are both the
    listed Brush-On 50. A product that is not listed goes by its own name."""
    got = _words(text or "")
    if not got:
        return "", ""
    listed = mat.get("base", mat).get("products") or []
    hit = [p for p in listed if "".join(got) in (p["id"], "".join(_words(p["name"])))]
    if not hit:
        runs = lambda w: any(got[i:i + len(w)] == w for i in range(len(got) - len(w) + 1))  # noqa: E731
        hit = [p for p in listed if runs(_words(p["name"]))]
    if len(hit) == 1:  # two listed names in one text is a mix of them, so its own thing
        return hit[0]["id"], hit[0]["name"]
    return "own " + "".join(got), " ".join(str(text).split())


def by_product(like, results, data):
    """How the similar results came out with each product: {method: [{"key",
    "name", "total", "worked", "hard", "older"}]}, the most used first and
    those without a product last. Worked: it came off clean."""
    by, out = {r["id"]: r for r in results}, {}
    for x in like:
        v = by[x["id"]]["result"]
        key, name = product_key(v.get("product"), data["materials"][v["method"]])
        row = out.setdefault(v["method"], {}).setdefault(key, {"key": key, "name": name, "total": 0, "worked": 0, "hard": 0, "older": 0})
        row["total"] += 1
        row["worked"] += v["outcome"] == "clean"
        row["hard"] += v["outcome"] == "hard"
        row["older"] += bool(x.get("older"))
    return {k: sorted(v.values(), key=lambda q: (not q["key"], -q["total"], q["name"].casefold())) for k, v in out.items()}


# ------------------------------------------------------------ limits against results

NOT_THE_SHAPE = {"cure", "stuck_original", "bubbles"}  # these fail a mold whatever its shape


def tested(r, data, now=None):
    """What one result says about the limits: [(limit, value tried, held)].
    Unclear results (it came off, but it was hard to remove) say nothing."""
    m, v = numbers(r, now)[0], r["result"]
    if not m:
        return []
    out, F = [], set(v["failed"])
    clean = v["outcome"] == "clean"
    broke = v["outcome"] in ("torn", "stuck", "cast_broke") and not F & NOT_THE_SHAPE
    k, seam_, rub = v["method"], v["seam"], data["materials"][v["method"]]["rubber"]
    left = (m.get("mother") or m)["cuts"][-1][1]  # both limits below are about the mother mold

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


def proposals(results, data, dismissed=None, now=None):
    """Changes to limits that the results call for. For each limit: raise it to
    what held above it, or lower it to just under what failed below it. With
    two or more results behind a change it goes only as far as two of them
    reach, and it takes more results for it than against it. A result measured
    in an older way is marked, and does not make the evidence strong."""
    seen = {}
    for r in results:
        for limit, x, held in tested(r, data, now):
            seen.setdefault(limit, []).append({"id": r["id"], "value": round(x, 3), "held": held, "older": not numbers(r, now)[1]})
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
                    "weak": sum(not x["older"] for x in sup) < 2})
    out.sort(key=lambda p: -len(p["support"]))
    return out
