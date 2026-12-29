"""Skins brushed in three or four pieces: more than one seam.

The parting plane of a two-piece skin (flange.py) stays the first seam, right
through the original. A second one parts one side of it, and a third may part
the other. Each stands upright and square on the first and ends at it, so seams
only ever meet in a T: at the first seam the edge of the one side runs on
unbroken, and the pieces of the other side end against it.

The order this is built for, with the side that stays whole brushed first:

  1. stand the first flange against the original, keys toward the whole side,
     and brush that side. Set its half of the mother mold on it, take the flange off
  2. stand the second flange on the other side, its end against the bare rubber
     edge of the first piece. Brush the piece its keys point to, against both
  3. take it off, and brush the last piece against the two rubber edges there

With a seam on both sides the first flange stays until both pieces of its first
side are brushed, each against it.

A piece between two seams comes off between them, so the keys that stand toward
such a piece have flatter sides than those of a single seam (KEY_FLAT): they let
go along a pull 45 degrees off their own.

Everything is made by flange.py, one seam at a time. What is here says which
seams there are, which piece lies where, and what joins which."""
import functools
import math

import numpy as np
from mathutils import Vector

import flange as fl
import insert as ins
import keepoff
import mold_shell as ms
import moldbox as mb
import skin

SQUARE = 2.0            # degrees a second seam may stand off square on the first. Judgment: its flange has to slide along the rubber there
KEY_FLAT = 48.0         # degrees the sides of a key lean in where the piece it stands toward comes off between two seams
FLAT_BESIDE = 6.0       # mm: the first seam, where it follows the shape, stays flat this far past the rubber of a seam that ends on it
END_LEAST = 25.0        # mm a second seam has to stay from either end of the original


def more(two):
    """The seams besides the first: [{"point", "normal", "side"}]. side: 1 or -1, the side of the first seam it parts."""
    return list((two or {}).get("more") or [])


def check(two):
    """The seams besides the first as they are used, or why one can't be."""
    p0, n0 = fl.plane(two)
    out = []
    for q in more(two):
        p, n = fl.plane(q)
        off = abs(math.degrees(math.asin(min(1.0, abs(n.dot(n0))))))
        if off > SQUARE:
            raise RuntimeError(f"The second seam stands {90 - off:.0f}° to the first. It has to stand square on it, or its flange could not be drawn off along the rubber there. "
                               "Press Suggest a second seam, or set that cut's turn 90° from the parting cut's.")
        side = 1 if float(q.get("side") or 1) > 0 else -1
        if any(x["side"] == side for x in out):
            raise RuntimeError("Each side of the parting cut takes one more seam. Take one of them out.")
        n = (n - n0 * n.dot(n0)).normalized()  # exactly square
        out.append({"point": p, "normal": n, "side": side})
    return p0, n0, out


def pieces(two):
    """The pieces of the skin in the order they are brushed: [{"hs": [(point, normal)], "seams": [(which seam, True where its keys
    stand toward this piece)]}]. The side that stays whole comes first."""
    p0, n0, extra = check(two)
    by = {q["side"]: (k, q) for k, q in enumerate(extra, 1)}
    first = 1 if 1 not in by or -1 in by else -1
    out = []
    for side in (first, -first):
        n = n0 * side
        if side not in by:
            out.append({"hs": [(p0, n)], "seams": [(0, side == first)]})
            continue
        k, q = by[side]
        for s in (1, -1):
            out.append({"hs": [(p0, n), (q["point"], q["normal"] * s)], "seams": [(0, side == first), (k, s == 1)]})
    return out


def ends(two, thick, clear, data):
    """Where the other seams end on the first, for bend.find: there it stays flat, so they meet as two flat ones do."""
    wide = float(thick) + float(clear) + float(data["limits"]["flange_relief_mm"]["value"]) + FLAT_BESIDE
    return [(q["point"], wide) for q in more(two)]


def plan(latex, two, thick, clear, data, settings, spouts=(), vol=None, webs=None, progress=None, bend=None):
    """The plan of the first seam (flange.plan), with those of the others under
    "more" and the pieces under "skin". bend: the first seam's, where it follows the shape (flat at every other seam: ends)."""
    with ms.bending(bend):
        return _plan(latex, two, thick, clear, data, settings, spouts, vol, webs, progress, bend)


def _plan(latex, two, thick, clear, data, settings, spouts, vol, webs, progress, bend):
    say = progress or (lambda t: None)
    p0, n0, extra = check(two)
    parts = pieces(two)
    first = Vector(parts[0]["hs"][0][1])
    split = {q["side"] for q in extra}
    whole = (1 if first.dot(n0) > 0 else -1) not in split
    off = [(q["point"], q["normal"], (first.dot(n0) > 0) == (q["side"] > 0)) for q in extra]
    co = ms._world_tris(latex)[0]
    for q in extra:
        mine = co[(co - np.array(p0)) @ np.array(n0) * q["side"] > 0] @ np.array(q["normal"]) - q["point"].dot(q["normal"])
        if not len(mine) or mine.max() < END_LEAST or mine.min() > -END_LEAST:
            raise RuntimeError(f"The second seam comes within {END_LEAST:g} mm of the end of the original on its side. Move that cut nearer the middle.")
    say("Planning the first seam")
    P = fl.plan(latex, {"point": p0, "normal": n0}, thick, clear, data, settings, spouts, vol, webs, progress, bend,
                {"first": first, "deg": fl.KEY_DRAFT if whole else KEY_FLAT, "off": off})
    P["more"], P["skin"] = [], parts
    for k, q in enumerate(extra):
        say(f"Planning {'the second' if k == 0 else 'the third'} seam")
        beside = (q["side"] > 0) == (first.dot(n0) > 0)
        S = fl.plan(latex, {"point": q["point"], "normal": q["normal"]}, thick, clear, data, settings, spouts, vol, webs, progress, None,
                    {"first": q["normal"], "within": (p0, n0 * q["side"]), "away": beside, "deg": KEY_FLAT})
        S["side"], S["beside"] = q["side"], beside
        P["more"].append(S)
    if webs is not None:
        P["gaps"] = [dict(w, free=any(_frees(S, p0, n0, w) for S in [P] + P["more"])) for w in webs]
    P["overhang_pct"] = _overhang(latex, P, float(settings.get("draft_deg", 2.0)))
    P["notes"] = _notes(P)
    return P


def made(latex, two, thick, clear, data, settings, spouts=(), vol=None, webs=None, progress=None, bend=None):
    """The plan for a skin in as many pieces as it has seams for: flange.plan's for two halves."""
    if more(two):
        return plan(latex, two, thick, clear, data, settings, spouts, vol, webs, progress, bend)
    return fl.plan(latex, two, thick, clear, data, settings, spouts, vol, webs, progress, bend)


def _frees(S, p0, n0, w):
    """Whether a seam parts the rubber in a closed gap. One that ends at the first seam does so on its own side only."""
    if S.get("side") and (Vector(w["point"]) - p0).dot(n0) * S["side"] < 0:
        return False
    return fl._freed(S["M"], S["F"], w)


def way_off(q):
    """The way a piece of the skin comes off: straight from its seams."""
    return sum((Vector(n) for _, n in q["hs"]), Vector()).normalized()


def _overhang(latex, P, draft_deg):
    co, tris = ms._world_tris(latex)
    C = ms.Catching(np.asarray(co, float), np.asarray(tris), draft_deg)
    base = (C.nrm[:, 2] < -0.98) & (C.cen[:, 2] < float(co[:, 2].min()) + 0.5)
    return round(100 * sum(C.over(ms.cells_mask(C.cen, [q["hs"]]) & ~base, way_off(q)) for q in P["skin"]) / C.total, 1)


def _notes(P):
    """The notes of all seams together: each its own, then what holds for the whole skin once."""
    out, all_ = [], [P] + P["more"]
    for k, S in enumerate(all_):
        S["notes"] = []
        fl._say_notes(dict(S, gaps=P["gaps"] if k == 0 else None, overhang_pct=P["overhang_pct"] if k == 0 else 0.0), bool(S["thin"].any()))
        got = list(S["notes"])
        out += [t if len(all_) == 1 or t.startswith("The seam") or t[0].isdigit() else f"{NAMES[k]} seam: {t[0].lower() + t[1:]}" for t in got]
    return [t.replace("The seam does not free", "The seams do not free").replace("when the halves part", "when the pieces part").replace("or the halves join", "or the pieces join") for t in out]


NAMES = ("First", "Second", "Third")


# ------------------------------------------------------------ where a second seam goes

def _parts(tree, n, q):
    """Whether a flat seam square to n, through q, parts the rubber in the gap q lies in: all round q the original stands in the way along the seam."""
    u = n.orthogonal().normalized()
    v = n.cross(u)
    hit = [tree.ray_cast(q, u * math.cos(a) + v * math.sin(a)) for a in np.arange(16) * math.pi / 8]
    return all(h[0] is not None for h in hit) and hit[0][1].dot(u) < 0  # and q itself is in the open


def _reach(tree, n, p):
    """The open stretch along n at a spot in a gap, less a little at either end, as (from, to) from that spot."""
    a, b = tree.ray_cast(p, n), tree.ray_cast(p, -n)
    far = 1e4
    return -(b[3] if b[0] is not None else far) + 2.0, (a[3] if a[0] is not None else far) - 2.0


def freed(tree, p, n, w, bend=None):
    """Whether a seam (flat, or with its bend) parts the rubber in a closed gap."""
    p, n, at = Vector(p), Vector(n).normalized(), Vector(w["point"])
    off = (at - p).dot(n) - (float(bend.of(np.array([at[:]]))[0]) if bend is not None else 0.0)
    lo, hi = _reach(tree, n, at)
    return lo < -off < hi and _parts(tree, n, at - n * off)


TRIES = (25, 37.5, 50, 62.5, 75)  # where along a side a second seam is tried, % of its surface, besides right through each gap
WHOLE_TRIES = 2     # how often on each side the first seam's flange is worked out again for a second seam: it hardly depends on where that one stands


def second_off(latex, two, thick, clear, data, settings, spouts=(), vol=None):
    """Whether a flange can be made along the last of two's further seams and come off again: raises what is in the way.
    Far quicker than the whole plan."""
    p0, n0, extra = check(two)
    q, first = extra[-1], Vector(pieces(two)[0]["hs"][0][1])
    fl.plan(latex, {"point": q["point"], "normal": q["normal"]}, thick, clear, data, settings, spouts, vol, None, None, None,
            {"first": q["normal"], "within": (p0, n0 * q["side"]), "away": (q["side"] > 0) == (first.dot(n0) > 0), "deg": KEY_FLAT})


def _that_works(tries, two, works):
    """The best of these seams whose flanges can be made and come off, the first seam's with it: (it, None), or (None, why the best one can't be)."""
    why, whole = None, {}
    for t in sorted(tries, key=lambda t: t[0]):
        w = dict(two, more=more(two) + [{"point": list(t[1]), "normal": list(t[2]), "side": t[3]}])
        try:
            works(w, True)
            if whole.get(t[3], 0) >= WHOLE_TRIES:
                continue
            whole[t[3]] = whole.get(t[3], 0) + 1
            works(w, False)
            return t, None
        except RuntimeError as e:
            why = why or str(e)
    return None, why


def suggest(latex, two, webs, draft_deg=2.0, bend=None, sides=(1, -1), C=None, works=None):
    """The best second seam for a skin that parts at two's own cut:
    {"point", "normal", "side", "held": how many gaps stay locked with it,
    "held_two": and with two halves ("held_flat": with their parting line flat), "catch_pct": what still catches with each
    piece taken straight from its seams, "catch_two"}, or None when no place
    for one was found. With places marked for seams to keep off (keepoff.now) also
    "kept_off": {"crossed": those it could not keep off, "held": the least gaps
    that stay locked when it need not}. bend: the parting line of the two halves it is held
    against. The first seam counts as flat here, because where it can bend depends on where the others end on it.
    works(two with the seam, quick) raises when no flange can be made along the seams (quick: looks at the new one only). The best
    seam that passes is given, or the best of all with "no_flange": why it doesn't. None: not looked at."""
    from mathutils.bvhtree import BVHTree
    p0, n0 = fl.plane(two)
    m = Vector((0, 0, 1)).cross(n0).normalized()
    m = m if (m.x, m.y) > (0, 0) or m.y > 0.999 else -m
    co, tris = ms._world_tris(latex)
    co, tris = np.asarray(co, float), np.asarray(tris)
    tree = BVHTree.FromPolygons(co.tolist(), tris.tolist())
    C = C or ms.Catching(co, tris, draft_deg)
    base = (C.nrm[:, 2] < -0.98) & (C.cen[:, 2] < float(co[:, 2].min()) + 0.5)
    locked = [w for w in webs if not freed(tree, p0, n0, w, bend)]
    flat = [w for w in webs if not freed(tree, p0, n0, w)] if bend is not None else locked
    at, along, over = (C.cen - np.array(p0)) @ np.array(n0), C.cen @ np.array(m), lambda f, d: C.over(f & ~base, np.array(d))
    halves = {s: over(at * s > 0, n0 * s) for s in (1, -1)}
    found, K = [], keepoff.now()
    for s in sides:
        mine, K_ = at * s > 0, K and K.within([[(p0[:], (n0 * s)[:])]])
        if not mine.any() or not C.area[mine].sum():
            continue
        pts = co[(co - np.array(p0)) @ np.array(n0) * s > 0] @ np.array(m)
        order = np.argsort(along[mine])
        share = np.cumsum(C.area[mine][order])
        tries = [float(along[mine][order][min(np.searchsorted(share, t / 100 * share[-1]), len(order) - 1)]) for t in TRIES]
        here = [w for w in flat if (Vector(w["point"]) - p0).dot(n0) * s > 0]
        tries += [Vector(w["point"]).dot(m) for w in here] + (K_.beside(m) if K_ else [])
        for b in tries:
            if not pts.min() + END_LEAST < b < pts.max() - END_LEAST:
                continue
            q = p0 + m * (b - p0.dot(m))
            held = len(flat) - sum(freed(tree, q, m, w) for w in here)
            left = halves[-s] + sum(over(mine & ((along - b) * t > 0), (n0 * s + m * t).normalized()) for t in (1, -1))
            bad = float(K_.cut(m, b)[0]) if K_ else 0.0
            score = (bad > 0, held, left + bad * keepoff.CROSS_PCT / 100 * C.whole if bad else left, left)
            found.append((score, q, m, s))
    if not found:
        return None
    best, why = _that_works(found, two, works) if works else (None, None)
    (_, held, _, left), q, _, s = best or min(found, key=lambda t: t[0])
    kept = {"kept_off": {"crossed": K.crossed(q, m, [[(p0[:], (n0 * s)[:])]]), "held": min([held] + [t[0][1] for t in found if t[0][0]])}} if K else {}
    if why:
        kept["no_flange"] = why
    pct = lambda x: round(100 * x / C.whole, 1)  # noqa: E731
    return {"point": [float(x) for x in q], "normal": [float(x) for x in m], "side": s, "held": held, "held_flat": len(flat), "held_two": len(locked), "catch_pct": pct(left), "catch_two": pct(sum(halves.values())), **kept}


# ------------------------------------------------------------ solids

def _bent(fn):
    """Work on a plan goes by the bend of its first seam."""
    @functools.wraps(fn)
    def run(latex, P, *a, **k):
        with ms.bending(P.get("bend") if P.get("more") else None):
            return fn(latex, P, *a, **k)
    return run


@_bent
def build(latex, P, progress=None):
    """The printed parts of every flange, numbered on, in the scan's own coordinates."""
    if not P.get("more"):
        return fl.build(latex, P, progress)
    say, out, count = progress or (lambda t: None), [], {}
    notes = P["notes"]
    for k, S in enumerate([P] + P["more"]):
        say(f"Shaping the {NAMES[k].lower()} flange")
        S["notes"] = []
        got = fl.build(latex, S)
        notes += [f"{NAMES[k]} seam: {t[0].lower() + t[1:]}" for t in S["notes"]]
        for q in got:
            i = count[q["kind"]] = count.get(q["kind"], 0) + 1
            name, label = {"flange": ("FLANGE", "Flange part"), "foot": ("FLANGE_FOOT", "Flange foot"), "clip": ("FLANGE_CLIP", "Flange clip")}[q["kind"]]
            q.update(name=f"{name}_{i}", label=f"{label} {i}", seam=k)
            q["obj"].name = q["obj"].data.name = q["name"]
        out += got
    P["notes"] = notes
    order = {"flange": 0, "foot": 1, "clip": 2}
    return sorted(out, key=lambda q: order[q["kind"]])  # as the others: flanges, feet, clips


def _region(hs, o, name="ms_tmp_piece", past=0.0):
    b = np.array([(o.matrix_world @ Vector(c))[:] for c in o.bound_box])
    return ms._region([(Vector(p) - Vector(n) * past, n) for p, n in hs], b.min(0) - 50, b.max(0) + 50, name)


def _placed(o, F):
    """A solid made in a flange's frame, in the scan's coordinates."""
    if o is not None:
        o.data.transform(F)
        o.data.update()
    return o


def _keys_of(S, q, z0, grow=0.0):
    """The keys of one seam that this piece of the skin has to do with, as one solid. None: there are none."""
    F = S["F"]
    up = S["M"].curve
    mine = [(x, y) for x, y in S["keys"] if ms.cells_mask(np.array([(F @ Vector((x, y, float(up.z(x, y, s)))))[:] for s in (0.5, -0.5)]), [q["hs"]]).any()]
    return _placed(fl._keys(S, z0, grow, on=mine), F) if mine else None


def _do(o, tool, op):
    if tool is not None:
        ms._fast_bool(o, tool, op)
        ms._remove(tool)


@_bent
def skins(latex, P, spouts=(), progress=None):
    """The pieces of the skin at the planned thickness. Returns (parts, rubber the edges and keys add in mm³), as flange.halves does."""
    if not P.get("more"):
        return fl.halves(latex, P, spouts, progress)
    say = progress or (lambda t: None)
    say("Working out the pieces of the skin")
    t, seams = P["t"], [P] + P["more"]
    body, _ = skin.make(latex, t, spouts, "ms_tmp_body", grid=min(1.2, t / 3))
    lone = ms._volume(body) - ms._tri_volume(*ms.solid(latex))
    for S in seams:
        _do(body, _placed(fl._edge(S, S["W"], -t, t), S["F"]), "UNION")
    orig = ms.solid_copy(latex, "ms_tmp_orig")
    ms.sink_base(orig, float(ms._world_tris(latex)[0][:, 2].min()))
    out, v = [], 0.0
    for k, q in enumerate(P["skin"], 1):
        o = mb._copy(body, f"SKIN_HALF_{k}")
        for i, toward in q["seams"]:
            if toward:  # the rubber over the keys, sunk in and cut off along the seam with the rest
                _do(o, _keys_of(seams[i], q, -1.0, t), "UNION")
        _do(o, _region(q["hs"], body), "INTERSECT")
        ms._fast_bool(o, orig, "DIFFERENCE")
        for i, toward in q["seams"]:
            if toward:
                _do(o, _keys_of(seams[i], q, -1.0), "DIFFERENCE")
            else:
                _do(o, _keys_of(seams[i], q, -min(1.0, t / 2)), "UNION")
        o = mb._main(o)
        v += ms._volume(o)
        d = way_off(q)
        out.append(fl._part(o, f"SKIN_HALF_{k}", f"Skin, piece {k}", "half", tuple(d), None))
    ms._remove(body)
    ms._remove(orig)
    for q in out:
        ins._tidy(q["obj"])
        ms.mend_closed(q["obj"])
        q["obj"].name = q["obj"].data.name = q["name"]
        q["pull"] = [float(x) for x in q["pull"]]
    return out, max(0.0, v - lone)


@_bent
def join(outer, P, name="SKIN_FLANGED"):
    """The outside of the skin with the room for every edge and its keys: what the mother mold is carved round."""
    if not P.get("more"):
        return fl.join(outer, P, name)
    o = outer
    for S in [P] + P["more"]:
        was, o = o, fl.join(o, S, name)
        if was is not outer:
            ms._remove(was)
            o.name = o.data.name = name
    return o


# ------------------------------------------------------------ in words

def info(P, parts, extra_mm3=None):
    """All flanges in numbers, for the screen: flange.info of the first seam, with the others counted in."""
    out = fl.info(P, parts, extra_mm3)
    if not P.get("more"):
        return out
    each = [fl.info(S, [q for q in parts if q["seam"] == k], None) for k, S in enumerate([P] + P["more"])]
    out.update(pieces=len(P["skin"]), keys=sum(q["keys"] for q in each), key_mm=max(q["key_mm"] for q in each), fill_mm=max(q["fill_mm"] for q in each),
               bases=[dict(q["base"], point=q["point"], normal=q["normal"]) for q in each if q["base"]], steps=steps(P, parts), work=work(P, parts), stages=stages(P, parts),
               seams=[{"point": q["point"], "normal": q["normal"], "keys": q["keys"], "side": S.get("side"), "parts": [w["label"] for w in parts if w["seam"] == k]}
                      for k, (q, S) in enumerate(zip(each, [P] + P["more"]))])
    return out


def stages(P, parts):
    """What stands there at each step of the work, to look at: [{"label", "show": names of parts and pieces}]."""
    out, there, up = [], [], {}
    for what, k, *_ in order(P):
        if what == "stand":
            up[k] = [q["name"] for q in parts if q["seam"] == k]
            label = f"{NAMES[k]} flange"
        elif what == "brush":
            there.append(f"SKIN_HALF_{k + 1}")
            label = f"Piece {k + 1}"
        else:
            del up[k]
            continue
        out.append({"label": label, "show": there + [n for v in up.values() for n in v]})
    return out


def _named(labels):
    """ "flange parts 1 and 2, flange foot 1": what to pick up."""
    by = {}
    for t in labels:
        kind, n = t.rsplit(" ", 1)
        by.setdefault(kind.lower(), []).append(n)
    said = [f"{k if len(v) == 1 else {'flange foot': 'flange feet'}.get(k, k + 's')} {v[0] if len(v) == 1 else ', '.join(v[:-1]) + ' and ' + v[-1]}" for k, v in by.items()]
    return said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]


def order(P):
    """The order of the work: [("stand", which flange) | ("brush", which piece, against what) | ("off", which flange)]."""
    parts, out, up = P["skin"], [("stand", 0)], [0]
    side0 = [k for k, q in enumerate(parts) if q["seams"][0][1]]
    for k, q in enumerate(parts):
        i = q["seams"][1][0] if len(q["seams"]) > 1 else None
        if 0 in up and k not in side0:
            out.append(("off", 0))
            up.remove(0)
        if i is not None and q["seams"][1][1]:
            out.append(("stand", i))
            up.append(i)
        out.append(("brush", k, [j for j in up if j in [s for s, _ in q["seams"]]]))
        if i is not None and i in up:
            out.append(("off", i))
            up.remove(i)
    return out


def work(P, parts):
    """The order of the work with these flanges (judgment): [{"text", "brush":
    None or (which piece, over what), "mold": True where the mother mold goes on
    what is brushed so far}]. The build sheet puts coats and times to it."""
    of = {k: [q for q in parts if q["seam"] == k] for k in range(1 + len(P["more"]))}
    named = {k: _named([q["label"] for q in v]) for k, v in of.items()}
    out, there = [], []
    say = lambda text, brush=None, mold=False: out.append({"text": text, "brush": brush, "mold": mold})  # noqa: E731
    for what, k, *rest in order(P):
        flange_ = f"the {NAMES[k].lower()} flange" if what != "brush" else None
        if what == "stand":
            tape = " Tape its joints on the back." if sum(q["kind"] == "flange" for q in of[k]) > 1 else ""
            if k == 0:
                say(f"Stand {flange_} against the original on the bench, keys toward {'piece 1' if len(P['skin'][0]['hs']) == 1 else 'pieces 1 and 2'}: {named[0]}.{tape}")
            else:
                first = next(i for i, q in enumerate(P["skin"], 1) if (k, True) in q["seams"])
                against = "the first flange" if P["more"][k - 1]["beside"] else "the bare rubber edge of what is brushed already"
                say(f"Stand {flange_} square on the first seam, its end tight against {against}, keys toward piece {first}: {named[k]}.{tape}")
            say("Fill any gap along the original with clay. Release the flange's face and keys.")
        elif what == "brush":
            edges = [s for s, _ in P["skin"][k]["seams"] if s not in rest[0]]
            if edges:
                say(f"Put release agent on the bare rubber edge{'s' if len(edges) > 1 else ''} and the sockets, or the pieces bond.")
            on = [f"the {NAMES[s].lower()} flange" for s in rest[0]] + ([f"the bare rubber edge{'s' if len(edges) > 1 else ''}"] if edges else [])
            say(f"Brush piece {k + 1} over the original and out over {' and '.join(on)}. Let it cure.", (k + 1, " and ".join(on)))
            there.append(str(k + 1))
        else:
            if k == 0:
                say(f"Set the mother mold of piece{'s' if len(there) > 1 else ''} {' and '.join(there)} on {'them' if len(there) > 1 else 'it'}, and leave everything standing: the next flange stands on the bench too.", mold=True)
            slid = [w for w, kind in (("feet", "foot"), ("clips", "clip")) if any(q["kind"] == kind for q in of[k])]
            say((f"Slide off the {' and '.join(slid)} of {flange_}. Draw it" if slid else f"Draw {flange_}") + " straight back off its keys, then away from the original" +
                (", one part at a time." if sum(q["kind"] == "flange" for q in of[k]) > 1 else "."))
    say("Set the rest of the mother mold and tie it shut, so every rubber edge is clamped.", mold=True)
    return out


def steps(P, parts):
    """The order of the work in words, for the panel."""
    return [q["text"] for q in work(P, parts)] + \
        ["To take the original out, open the mother mold, part the skin at its edges, the last piece brushed first, and lift the original out."]
