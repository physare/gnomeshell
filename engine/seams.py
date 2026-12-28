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
import math

import numpy as np
from mathutils import Vector

import flange as fl
import insert as ins
import mold_shell as ms
import moldbox as mb
import skin

SQUARE = 2.0            # degrees a second seam may stand off square on the first. Judgment: its flange has to slide along the rubber there
KEY_FLAT = 48.0         # degrees the sides of a key lean in where the piece it stands toward comes off between two seams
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


def plan(latex, two, thick, clear, data, settings, spouts=(), vol=None, webs=None, progress=None):
    """The plan of the first seam (flange.plan), with those of the others under "more" and the pieces under "skin"."""
    say = progress or (lambda t: None)
    p0, n0, extra = check(two)
    parts = pieces(two)
    first = Vector(parts[0]["hs"][0][1])
    split = {q["side"] for q in extra}
    whole = (1 if first.dot(n0) > 0 else -1) not in split
    ends = [(q["point"], q["normal"], (first.dot(n0) > 0) == (q["side"] > 0)) for q in extra]
    co = ms._world_tris(latex)[0]
    for q in extra:
        mine = co[(co - np.array(p0)) @ np.array(n0) * q["side"] > 0] @ np.array(q["normal"]) - q["point"].dot(q["normal"])
        if not len(mine) or mine.max() < END_LEAST or mine.min() > -END_LEAST:
            raise RuntimeError(f"The second seam comes within {END_LEAST:g} mm of the end of the original on its side. Move that cut nearer the middle.")
    say("Planning the first seam")
    P = fl.plan(latex, {"point": p0, "normal": n0}, thick, clear, data, settings, spouts, vol, webs, progress, None,
                {"first": first, "deg": fl.KEY_DRAFT if whole else KEY_FLAT, "off": ends})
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


# ------------------------------------------------------------ solids

def build(latex, P, progress=None):
    """The printed parts of every flange, numbered on, in the scan's own coordinates."""
    say, out, count = progress or (lambda t: None), [], {}
    notes = P["notes"]
    for k, S in enumerate([P] + P["more"]):
        if P["more"]:
            say(f"Shaping the {NAMES[k].lower()} flange")
        S["notes"] = []
        made = fl.build(latex, S, None if P["more"] else progress)
        notes += [f"{NAMES[k]} seam: {t[0].lower() + t[1:]}" if P["more"] else t for t in S["notes"]]
        for q in made:
            i = count[q["kind"]] = count.get(q["kind"], 0) + 1
            name, label = {"flange": ("FLANGE", "Flange part"), "foot": ("FLANGE_FOOT", "Flange foot"), "clip": ("FLANGE_CLIP", "Flange clip")}[q["kind"]]
            q.update(name=f"{name}_{i}", label=f"{label} {i}", seam=k)
            q["obj"].name = q["obj"].data.name = q["name"]
        out += made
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
    mine = [(x, y) for x, y in S["keys"] if ms.cells_mask(np.array([(F @ Vector((x, y, s)))[:] for s in (0.5, -0.5)]), [q["hs"]]).any()]
    return _placed(fl._keys(S, z0, grow, on=mine), F) if mine else None


def _do(o, tool, op):
    if tool is not None:
        ms._fast_bool(o, tool, op)
        ms._remove(tool)


def skins(latex, P, spouts=(), progress=None):
    """The pieces of the skin at the planned thickness. Returns (parts, rubber the edges and keys add in mm³), as flange.halves does."""
    say = progress or (lambda t: None)
    say("Working out the pieces of the skin")
    t, seams = P["t"], [P] + P["more"]
    body, _ = skin.make(latex, t, spouts, "ms_tmp_body", grid=min(1.2, t / 3))
    lone = ms._volume(body) - ms._volume(latex)
    for S in seams:
        _do(body, _placed(fl._edge(S, S["W"], -t, t), S["F"]), "UNION")
    orig = mb._copy(latex, "ms_tmp_orig")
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


def join(outer, P, name="SKIN_FLANGED"):
    """The outside of the skin with the room for every edge and its keys: what the mother mold is carved round."""
    if not P["more"]:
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
    if not P["more"]:
        return out
    each = [fl.info(S, [q for q in parts if q["seam"] == k], None) for k, S in enumerate([P] + P["more"])]
    out.update(pieces=len(P["skin"]), keys=sum(q["keys"] for q in each), key_mm=max(q["key_mm"] for q in each), fill_mm=max(q["fill_mm"] for q in each),
               bases=[dict(q["base"], point=q["point"], normal=q["normal"]) for q in each if q["base"]], bend=None, steps=steps(P, parts),
               seams=[{"point": q["point"], "normal": q["normal"], "keys": q["keys"], "side": S.get("side"), "parts": [w["label"] for w in parts if w["seam"] == k]}
                      for k, (q, S) in enumerate(zip(each, [P] + P["more"]))])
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


def steps(P, parts):
    """The order of the work with these flanges (judgment)."""
    of = {k: _named([q["label"] for q in parts if q["seam"] == k]) for k in range(1 + len(P["more"]))}
    slid = {k: any(q["seam"] == k and q["kind"] in ("foot", "clip") for q in parts) for k in of}
    out = []
    for what, k, *rest in order(P):
        if what == "stand":
            if k == 0:
                out.append(f"Stand the first flange against the original on the bench, keys toward piece 1: {of[0]}. Tape its joints on the back.")
            else:
                S = P["more"][k - 1]
                against = "the first flange" if S["beside"] else "the bare rubber edge of the side brushed before"
                first = next(i for i, q in enumerate(P["skin"], 1) if (k, True) in q["seams"])
                out.append(f"Stand the {NAMES[k].lower()} flange square on the first seam, its end tight against {against}, keys toward piece {first}: {of[k]}.")
            out.append("Fill any gap along the original with clay. Release the flange's face and keys" + (", and the rubber edge it stands against." if k and not P["more"][k - 1]["beside"] else "."))
        elif what == "brush":
            edges = [s for s, toward in P["skin"][k]["seams"] if s not in rest[0]]
            on = [f"the {NAMES[s].lower()} flange" for s in rest[0]] + (["the bare rubber edge" + ("s" if len(edges) > 1 else "")] if edges else [])
            if edges:
                out.append(f"Put release agent on the bare rubber edge{'s' if len(edges) > 1 else ''} and the sockets, or the pieces bond.")
            out.append(f"Brush piece {k + 1} over the original and out over {' and '.join(on)}. Let it cure.")
        else:
            mold = " Set the mother mold on what is brushed so far first, so nothing sags." if k == 0 else ""
            out.append(f"Take off the {NAMES[k].lower()} flange:{' slide off its feet and clips,' if slid[k] else ''} draw it straight back off its keys, then away from the original.{mold}")
    out += ["Set the rest of the mother mold and tie it shut, so every rubber edge is clamped.",
            "To take the original out, open the mother mold, part the skin at its edges, the last piece brushed first, and lift the original out."]
    return out
