"""What the model itself says about how to mold it: size, volume, overhang
left after good cuts, how far a skin has to stretch, closed gaps, thin parts
and fine detail. The overhang, stretch, gap and air trap numbers come from the
tools that already measure them (mold_shell, seam, web, pour)."""
import math

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import freecuts
import keepoff
import limbs
import mold_shell as ms
import pour
import room
import seam
import seams
import web as gapweb

# The way the numbers are worked out. Add one whenever a change here gives the same model other numbers: scans are then
# measured afresh, and recorded mold results say which way they were measured (results.py). 1 is 0.34.1's.
# 2 (0.38.0): overhang also counts surface hidden behind another part along the pull, the best pull is the Cuts tab's, and
# a relief's thin parts leave out its backing.
# 3 (0.41.1): surface buried where one body of a model is pushed into another no longer counts, and the open base is
# never counted as hidden.
# 4 (0.53.0): stretch, detail, thin parts, air and the plaster search go by the outside of a model made of several bodies;
# a piece that hooks is first tried with its arrow turned; the filling is what the build does, as often as it does it.
# 5: the volume counts what bodies pushed into one another share once.
VERSION = 5
THIN_RAYS = 4000
# A cut is worth a piece more when it frees this share of the worst piece's catching surface. Judgment until real
# molds confirm it: at 0.15 a real figure stayed at 2 pieces (17.7% catching) where 0.10 finds 6 (13.2%).
CUT_GAIN = 0.10
FREE_TRIES = 8     # of the cuts that could free a piece that hooks, how many are looked at closely
FREE_GLANCE = 300  # spots of a piece for the first look at one of them
FREE_PIECES = 3    # the deepest hooks a cut is looked for
FREE_SHARE = 0.06  # judgment, as in the cut search: a cut that takes off less of a piece than this is no use


def signature(latex_obj):
    """Tells one shape from another, so a model isn't measured twice."""
    co, tris = ms._world_tris(latex_obj)
    return [len(co), len(tris)] + [round(float(x), 2) for x in np.concatenate([np.ptp(co, axis=0), co.std(0)])] + \
        [round(ms._tri_volume(co, tris), 0)]


def _cuts(latex_obj, pieces, draft_deg, catching, box=None):
    """The overhang left (% of the surface) with one flat cut, and with up to
    `pieces` pieces, and where: (that, {pieces: the cuts}, {pieces: the pieces
    and the way each comes off}). Both numbers are counted as the Cuts tab
    counts them. box: the shell's settings, which say how far a cut reaches.
    The scene's own CUT_auto plane is left as it was."""
    import bpy
    had = bpy.data.objects.get("CUT_auto")
    if had is not None:
        had.name = "KEPT_auto"
    try:
        two = ms.suggest_cut(latex_obj, verbose=False, catching=catching)
        p, n = [float(x) for x in two["point"]], [float(x) for x in two["normal"]]
    finally:
        ms._remove("CUT_auto")
        if had is not None:
            had.name = "CUT_auto"
    halves = [{"id": "1p", "hs": [(p, n)]}, {"id": "1n", "hs": [(p, [-x for x in n])]}]
    first = {"id": 1, "parent": None, "point": p, "normal": n}
    left, parts = _left(catching, [q["hs"] for q in halves], box)
    curve, cuts, parts = [[2, left]], {2: [first]}, {2: parts}
    if pieces > 2 and left > 0.2:
        more = ms.suggest_more_cuts(latex_obj, halves, 2, max_pieces=pieces, draft_deg=draft_deg, target_pct=0.2, gain=CUT_GAIN, catching=catching)
        k = 2 + len(more["cuts"])
        if k > 2:
            all_cuts = [first] + more["cuts"]
            less, q = _left(catching, [_sides(pid, all_cuts) for pid in _names(all_cuts)], box)
            if less < left:
                curve.append([k, less])
                cuts[k], parts[k] = all_cuts, q
    return curve, cuts, parts


def _two_cuts(latex_obj, firsts, pieces, draft_deg, had, catching):
    """The mother mold's cuts round a skin in halves or more pieces: the cuts
    the skin parts along, then more where a piece catches. had: the cuts
    already found on this surface (_cuts), which often start from the same one."""
    most = had and had[max(had)]
    if most and len(firsts) == 1 and all(abs(a - b) < 1e-6 for k in ("point", "normal") for a, b in zip(most[0][k], firsts[0][k])):
        return most
    cuts = [dict(c, point=list(c["point"]), normal=list(c["normal"])) for c in firsts]
    if pieces > len(cuts) + 1:
        halves = [{"id": k, "hs": _sides(k, cuts)} for k in _names(cuts)]
        cuts += ms.suggest_more_cuts(latex_obj, halves, len(cuts) + 1, max_pieces=pieces, draft_deg=draft_deg, target_pct=0.2, gain=CUT_GAIN, catching=catching)["cuts"]
    return cuts


def _left(catching, pieces, box=None):
    """What still catches (% of the surface) with each piece pulled its best way, and
    [{"hs", "pull"}]. pieces: the sides of the cuts each one lies on, the first cut's first."""
    over, out = 0.0, []
    for hs in pieces:
        faces, d = _pull(catching, hs, pieces[0][0][1], box)
        over += catching.over(faces, d)
        out.append({"hs": hs, "pull": [float(x) for x in d]})
    return round(100 * over / catching.whole, 2), out


def _pull(catching, hs, first, box=None):
    """(the faces of a piece, a mask; the way it comes off best). first: the first cut's normal."""
    faces = np.all([ms.past_cut(catching.cen, p, n) >= 0 for p, n in hs], axis=0)
    near = [np.array(n) for n in _reached(catching.around, hs, first, box or {})]
    return faces, catching.best_pull(faces, sum(near, np.zeros(3)), [-n for n in near])


def _held(surface, C, parts, left, box, kept, bare=None):
    """What holds each of these pieces (mold_shell.held_pieces), once a piece
    that hooks has been tried with its arrow turned: (held, parts, left). A
    piece that comes off another way gets that one as its pull, "turned" with
    it, and then what catches (left) is counted on that."""
    held = ms.held_pieces(surface, parts, kept, bare)
    if not any(held):
        return held, parts, left
    H, parts, first = next(iter(kept.values())), list(parts), parts[0]["hs"][0][1]
    for k, h in enumerate(held):
        d = ms.turned(C, H, parts[k], [-np.array(n) for n in _reached(C.around, parts[k]["hs"], first, box or {})]) if h else None
        if d is not None:
            held[k], parts[k] = None, dict(parts[k], pull=[float(x) for x in d], turned=True)
    if any(q.get("turned") for q in parts):
        left = round(100 * sum(C.over(ms.cells_mask(C.cen, [q["hs"]]), q["pull"]) for q in parts) / C.whole, 2)
    return held, parts, left


def _reached(pts, hs, first, box):
    """The sides (their normals) that a piece still has a face on: a cut made
    later can take the whole face an earlier one made. As on the Cuts tab, the
    piece ends at the shell's box, square to the first cut."""
    ey = np.array([first[0], first[1], 0.0])
    ey = ey / np.linalg.norm(ey) if np.linalg.norm(ey) > 1e-3 else np.array([0.0, 1.0, 0.0])
    at = pts @ np.array([np.cross(ey, (0.0, 0.0, 1.0)), ey, (0.0, 0.0, 1.0)]).T
    lo, hi = at.min(0), at.max(0)
    wall, pour = float(box.get("wall_mm") or 6.35), float(box.get("pour_extend_mm") or 0)
    side = wall + pour * math.tan(math.radians(float(box.get("pour_flare_deg") or 0)))
    lo, hi = lo - [side, side, pour - float(box.get("bottom_trim_mm") or 0)], hi + [side, side, wall]
    axes = [np.cross(ey, (0.0, 0.0, 1.0)), ey, np.array([0.0, 0.0, 1.0])]
    walls = [(a * l, a) for a, l in zip(axes, lo)] + [(a * h, -a) for a, h in zip(axes, hi)]
    sides, out = [(np.array(p, float), np.array(n, float)) for p, n in hs], []
    far = 2 * float(np.linalg.norm(hi - lo)) + float(np.abs([lo, hi]).max())
    for k, (p, n) in enumerate(sides):
        u = np.cross(n, (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0))
        u /= np.linalg.norm(u)
        v = np.cross(n, u)
        q = [p + far * (a * u + b * v) for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        for p2, n2 in walls + sides[:k] + sides[k + 1:]:
            h, cut = [float((x - p2) @ n2) for x in q], []
            for i, x in enumerate(q):
                j = (i + 1) % len(q)
                if h[i] >= 0:
                    cut.append(x)
                if (h[i] >= 0) != (h[j] >= 0):
                    cut.append(x + (q[j] - x) * (h[i] / (h[i] - h[j])))
            q = cut
            if len(q) < 3:
                break
        if len(q) >= 3 and np.linalg.norm(sum(np.cross(q[i] - q[0], q[i + 1] - q[0]) for i in range(1, len(q) - 1))) / 2 > 1:
            out.append(n)
    return out


def _sides(piece, cuts):
    """The sides of the cuts a piece lies on, from its name ("1p.3n")."""
    by = {c["id"]: c for c in cuts}
    return [(by[int(k[:-1])]["point"], [x if k[-1] == "p" else -x for x in by[int(k[:-1])]["normal"]]) for k in piece.split(".")]


def _names(cuts):
    """The pieces these cuts make ("1p.3n"), in the order the Cuts tab numbers them."""
    out = [""]
    for c in cuts:
        at = out.index(c["parent"] or "")
        sides = ("p", "n") if ms.canonical_normal(c["normal"]) @ np.array(c["normal"], float) > 0 else ("n", "p")
        out[at:at + 1] = [f"{c['parent']}.{c['id']}{x}" if c["parent"] else f"{c['id']}{x}" for x in sides]
    return out


# ---- the mother mold, on what it lies against

def mother(surface, settings, limits, upright, stretch, catching=None, found=None, others=None, progress=None, edged=None, fill=None, original=None, gaps=()):
    """The rigid shell round a brushed skin, judged on the surface it touches:
    the outside of the skin planned on an original, or the scan of a finished
    skin itself. (numbers, places). cuts: what catches, as the Cuts tab counts
    it on that surface. hooks: for each split, the pieces that truly cannot
    come off (mold_shell.Hold), how deep they hook, and for the split that is
    used what would free them. two: the same for a shell that parts where a
    two-piece skin does, when the stretch calls for one (else None).
    upright: that parting. found: what _cuts gave for this surface already.
    others: {pieces: cuts} found on another surface (the original), tried here
    when the best split has a piece that hooks. edged: gives the surface with
    the rubber edges of a skin parted along a cut on it, as the shell is carved
    round (server._edged), and the bend of that cut where the parting line
    follows the shape (None: flat). It raises RuntimeError where no flange can be made.
    fill: what the build does about a piece that hooks, for these pieces of this
    surface: (surface, pieces, the skin without its edges) to what room.clear
    did (server._room_done, which keeps it for the build).
    original, gaps: the model and its closed gaps, to say whether two halves
    part in all of them, and which second seam does where they do not ("seams",
    and "multi": the shell of a skin in that many pieces, as "two" is)."""
    say, s = progress or (lambda t: None), settings or {}
    fill = fill or (lambda o, q, skin: _filled(o, q, skin, say))
    draft, most = float(s.get("draft_deg", 2.0)), int(s.get("auto_max_pieces", 6))
    lim = lambda k, d: float((limits or {}).get(k, d))  # noqa: E731
    co, tris = ms._world_tris(surface)
    C = catching or ms.Catching(co, tris, draft)
    if found is None:
        say("Trying cuts for the mother mold on the outside of the skin")
    curve, cuts, parts = found or _cuts(surface, most, draft, C, s)
    say("Checking that every mother mold piece can pull off")
    kept, skin = {}, ms.outside(surface)
    lines = lambda v: _cut_lines(*skin, v)  # noqa: E731
    held, left, parts = {}, dict(curve), dict(parts)
    for k in cuts:
        held[k], parts[k], left[k] = _held(surface, C, parts[k], left[k], s, kept)
    used = next((k for k in cuts if left[k] <= lim("rigid_ok", 0.5)), min(cuts, key=lambda k: (left[k], k)))
    if others and all(any(h) for h in held.values()):
        for k in sorted(map(int, others)):
            v = others.get(k) or others[str(k)]
            part, q = _left(C, [_sides(pid, v) for pid in _names(v)], s)
            h, q, part = _held(surface, C, q, part, s, kept)
            if not any(h):  # every piece comes off, so more pieces that do not are no use
                fewer = {n: x for n, x in cuts.items() if n < k}
                cuts, used, parts[k], held[k], left[k] = {**fewer, k: v}, k, q, h, part
                break
    out, places = {"cuts": [[k, left[k]] for k in cuts], "hooks": {}, "two": None, "ease_mm": ms.FLEX_MM}, {"cuts": {}, "overhang": {}, "freed": {}, "freed_parts": {}, "hooks": {}}
    best = used if all(any(held[k]) for k in cuts) else None  # what frees a piece is only asked where the split with it is used
    for k, v in cuts.items():
        out["hooks"][str(k)], more, places["hooks"][str(k)] = _hooks(surface, C, v, parts[k], held[k], s, kept, fill if k == best else None)
        places["cuts"][str(k)], places["overhang"][str(k)] = lines(v), parts[k]
        if more:
            places["freed"][str(k)], places["freed_parts"][str(k)] = lines(v + more), _freed_parts(C, v, more, parts[k], s)
    if stretch <= min(lim("slit_latex", 6), lim("slit_urethane", 3), lim("slit_silicone", 4)) and len(gaps) < lim("gaps_many", 3):
        return out, places  # no rubber needs two halves
    rim, bend = None, None
    if edged is not None:
        say("Counting the rubber edges of a two-piece skin")
        try:
            rim, bend = edged(upright)
        except RuntimeError as e:  # no flange can stand along that cut, so there are no edges to count
            out["no_flange"] = str(e)
    with ms.bending(bend):
        _halved(surface, rim, C, s, draft, most, [dict(upright, id=1, parent=None)], cuts, parts, held, left, used, best, kept, lines, fill, out, places)
        if bend is not None:
            out["two"]["line"], places["upright_bent"] = bend.report, lines([dict(upright, id=1, parent=None)])
    if original is not None and len(gaps):
        _several(surface, original, gaps, edged, rim, bend, C, s, draft, most, upright, kept, lines, out, places, say, fill)
    return out, places


def _several(surface, original, gaps, edged, rim, bend, C, s, draft, most, upright, kept, lines, out, places, say, fill):
    """Whether two halves of a skin part in every closed gap, and the seams that do where they leave one locked."""
    say("Looking for a second seam where two halves leave a gap locked")
    two = {"point": upright["point"], "normal": upright["normal"]}
    got = seams.suggest(original, two, gaps, draft, bend)
    held = got["held_two"] if got else sum(1 for w in gaps if not seams.freed(BVHTree.FromPolygons(*[x.tolist() for x in ms._world_tris(original)]), two["point"], two["normal"], w, bend))
    out["seams"] = {"gaps": len(gaps), "held_two": held, "held": held, "more": []}
    if not got or got["held"] >= held:
        return
    works = getattr(edged, "works", None)
    if works:  # it is worth having: then one whose flange comes off
        got = seams.suggest(original, two, gaps, draft, bend, works=works)
        if got.get("no_flange"):
            out["seams"]["no_flange"] = got["no_flange"]
            return
        if got["held"] >= held:
            return
    more, left = [got], got["held"]
    if left:  # and one on the other side
        other = seams.suggest(original, dict(two, more=more), gaps, draft, None, (-got["side"],), works=works)
        if other and not other.get("no_flange") and other["held"] < other["held_flat"]:
            more.append(other)
            left -= other["held_flat"] - other["held"]
    more = [{k: q[k] for k in ("point", "normal", "side")} for q in more]
    firsts = [dict(upright, id=1, parent=None)] + [{"id": k, "parent": "1p" if q["side"] > 0 else "1n", "point": q["point"], "normal": q["normal"]} for k, q in enumerate(more, 2)]
    try:
        rim, bend = edged(dict(upright, more=more)) if edged is not None and rim is not None else (None, None)
    except RuntimeError as e:  # its flanges can't be made, so it is no use to recommend it
        out["seams"]["no_flange"] = str(e)
        return
    out["seams"].update(held=left, more=more)
    if bend is not None:
        out["seams"]["line"] = bend.report
    with ms.bending(bend):  # the parting line follows the shape here too, but where the other seams end on it
        places["seam_lines"] = _cut_lines(*ms._world_tris(original), firsts)
        _halved(surface, rim, C, s, draft, max(most, len(firsts) + 1), firsts, None, None, None, None, None, None, kept, lines, fill, out, places, "multi")


def _halved(surface, rim, C, s, draft, most, firsts, cuts, parts, held, left, used, best, kept, lines, fill, out, places, name="two"):
    """mother() for a shell that parts where a skin in two halves (or more
    pieces, name: "multi") does. firsts: the skin's own seams as cuts. rim:
    surface with the rubber edges on. cuts, parts, held, left,
    used, best: what mother found for surface already."""
    bare, co_tris = None, ms._world_tris(surface)
    if rim is not None:
        bare, surface, kept = surface, rim, {}
        base, C = C, ms.Catching(*ms._world_tris(surface), draft, co_tris)
    two = _two_cuts(surface, firsts, most, draft, cuts if rim is None else None, C)  # none of those found without the edges will do
    if rim is None and cuts and two is cuts.get(used):
        k = str(used)
        if best is None:
            out["hooks"][k], more, places["hooks"][k] = _hooks(surface, C, two, parts[used], held[used], s, kept, fill)
            if more:
                places["freed"][k], places["freed_parts"][k] = lines(two + more), _freed_parts(C, two, more, parts[used], s)
        out["two"] = {"cuts": [used, left[used]], "hooks": out["hooks"][k]}
        places.update(two=places["cuts"][k], two_overhang=parts[used], two_freed=places["freed"].get(k), two_freed_parts=places["freed_parts"].get(k), two_hooks=places["hooks"][k])
        return
    part, q = _left(C, [_sides(pid, two) for pid in _names(two)], s)
    h, q, part = _held(surface, C, q, part, s, kept, bare)
    if rim is not None and any(h):
        # rather pieces that all come off: the parting cut alone, or the cuts for the skin without its edges
        for v in (firsts, _two_cuts(bare, firsts, most, draft, cuts, base)):
            l2, q2 = _left(C, [_sides(pid, v) for pid in _names(v)], s)
            h2, q2, l2 = _held(surface, C, q2, l2, s, kept, bare)
            if not any(h2):
                two, part, q, h = v, l2, q2, h2
                break
    hooks, more, marks = _hooks(surface, C, two, q, h, s, kept, fill, bare)
    out[name] = {"cuts": [len(q), part], "hooks": hooks, "edges": rim is not None}
    places.update({name: lines(two), f"{name}_overhang": q, f"{name}_freed": lines(two + more) if more else None, f"{name}_freed_parts": _freed_parts(C, two, more, q, s), f"{name}_hooks": marks})


def _hooks(surface, C, cuts, parts, held, box, kept, fill=None, bare=None):
    """The pieces that would hook behind the model: ([{"piece": its number on
    the Cuts tab, "depth_mm", "area_mm2", "at", "fill_mm3": the hollow behind
    it, "left_mm": how deep it still hooks once that is filled, "freed": whether
    one more cut lets it go}], those cuts, [{"piece", "depth_mm", "spots":
    [[place, the way it faces], ...]}] to mark on the model). held: what holds
    each piece (_held). fill: as in mother; left out where only what hooks, and
    how deep, is asked. bare: the skin without its rubber edges, when surface
    has them on."""
    out, more, marks, names = [], [], [], _names(cuts)
    if not any(held):
        return out, more, marks
    H = next(iter(kept.values()))
    for k, (q, h) in enumerate(zip(parts, held), 1):
        if h:
            out.append(dict(h, piece=k))
            at, on, _ = H.spots(ms.cells_mask(H.cen + H.nrm * 0.1, [q["hs"]]), q["pull"])
            marks.append({"piece": k, "depth_mm": h["depth_mm"], "spots": [[round(float(x), 2) for x in (*H.cen[i], *H.nrm[i])] for i in at[on]]})
    if fill is None:
        return out, more, marks
    done = {r["piece"]: r for r in fill(surface, parts, bare)}
    for h in out:
        r = done.pop(h["piece"])
        h.update(freed=False, fill_mm3=r["fill_mm3"], left_mm=r["left"]["depth_mm"] if r["left"] else 0)
    for r in done.values():  # a filling can stand in the way of a piece that came off before
        out.append(dict({k: v for k, v in r.items() if k != "left"}, freed=False, by_filling=True, left_mm=r["left"]["depth_mm"] if r["left"] else 0))
    for h in sorted((h for h in out if not h.get("by_filling")), key=lambda h: -h["depth_mm"])[:FREE_PIECES]:
        cut = _freeing(C, H, parts[h["piece"] - 1]["hs"], parts[h["piece"] - 1]["pull"], cuts[0]["normal"], box)
        if cut:
            h["freed"] = True
            more.append(dict(cut, id=len(cuts) + len(more) + 1, parent=names[h["piece"] - 1]))
    return out, more, marks


def _filled(surface, parts, bare, say):
    """What filling the hollows behind these pieces does, without keeping the filled surface."""
    o, done = room.clear(surface, parts, progress=say, name="ms_tmp_filled", bare=bare)
    if o is not surface:
        ms._remove(o)
    return done


def _freed_parts(C, cuts, more, parts, box):
    """The pieces with those cuts too, each with its pull, when one of the first ones needs its arrow turned (else None)."""
    kept = {name: q for name, q in zip(_names(cuts), parts) if q.get("turned")}
    if not more or not kept:
        return None
    names = _names(cuts + more)
    return [kept.get(name, q) for name, q in zip(names, _left(C, [_sides(name, cuts + more) for name in names], box)[1])]


def _freeing(C, H, hs, pull, first, box):
    """One more cut through a piece that hooks, after which both halves come
    off: {"point", "normal"}, or None when none of those tried does it. The
    same turns as the cut search, through the place that is held."""
    just_off = H.cen + H.nrm * 0.1  # as in mold_shell.held_pieces
    mine = ms.cells_mask(just_off, [hs])
    pick, held, _ = H.spots(mine, pull)
    if not held.any():
        return None
    at, faces = H.cen[pick[held]], np.all([ms.past_cut(C.cen, p, n) >= 0 for p, n in hs], axis=0)
    P, whole, natural = C.search(), float(C.area[faces].sum()), sum((np.array(n, float) for _, n in hs), np.zeros(3))
    tries, K = [], keepoff.now()
    K = K and K.within([hs])
    for n in [np.array([math.cos(a), math.sin(a), 0.0]) for a in np.radians(np.arange(0, 180, 15))] + [np.array([0.0, 0.0, 1.0])]:
        for d in np.percentile(at @ n, (5, 50, 95)):
            if K and K.cut(n, d)[0]:
                continue
            side, got = C.cen @ n >= d, []
            for m, w in ((faces & side, n), (faces & ~side, -n)):
                if C.area[m].sum() < FREE_SHARE * whole:
                    break
                got.append(P.best(m, natural + w, [-w], P.held(m[C.spots])))
            if len(got) == 2:
                tries.append((got[0][0] + got[1][0], len(tries), n, float(d), [g[1] for g in got]))
    mid = at.mean(0)
    for _, _, n, d, pulls in sorted(tries, key=lambda t: t[:2])[:FREE_TRIES]:
        point = [float(x) for x in mid - n * (float(mid @ n) - d)]
        halves = [hs + [(point, [float(x) for x in w])] for w in (n, -n)]
        masks = [mine & (side if k == 0 else ~side) for side in [just_off @ n >= d] for k in (0, 1)]
        # a glance at a few spots first, then the piece as the Cuts tab would pull it
        if any(H.holds(m, w, FREE_GLANCE) for m, w in zip(masks, pulls)) or any(H.holds(m, _pull(C, h, first, box)[1]) for m, h in zip(masks, halves)):
            continue
        return {"point": point, "normal": [float(x) for x in n]}
    return None


def _kept_off(K, upright, cuts, out, slit):
    """How the suggestions get on with the places marked for seams to keep off:
    how many there are, and which of them each still crosses."""
    line = ((out["mother"].get("two") or {}).get("line") or {})
    over = {str(k): sorted({i for c in v for i in K.crossed(c["point"], c["normal"], None if not c["parent"] else [_sides(c["parent"], v)])}) for k, v in cuts.items()}
    p, n = np.array(upright["point"], float), np.array(upright["normal"], float)
    more = sorted({i for q in (out["mother"].get("seams") or {}).get("more") or [] for i in K.crossed(q["point"], q["normal"], [[(p, n * q["side"])]])})
    first = lambda R: R["kept_off"]["bent"] if (R or {}).get("worth") and "kept_off" in R else K.crossed(p, n)  # noqa: E731
    more = sorted({*more, *first((out["mother"].get("seams") or {}).get("line"))})
    return {"places": len(K), "upright": first(line), "more": more,
            "cuts": over, "slit": bool(slit and slit.get("crosses")), "blocked": K.blocked > 0}


def _cut_lines(co, tris, cuts):
    """Each cut as the lines it makes on the surface, inside the piece it splits."""
    z0, span = float(co[:, 2].min()), float(np.ptp(co, axis=0).max())
    out = []
    for c in cuts:
        lines, bent = [], ms.bent(c["point"], c["normal"])
        off = (lambda q: bent[0].of(q)[:, None] * bent[0].R[2]) if bent else (lambda q: 0.0)  # noqa: B023
        for q in seam.outlines(co - off(co), tris, c["point"], c["normal"]):  # a bent cut is flat once the model is moved by its bend, spot for spot
            q = q + off(q)
            if np.linalg.norm(np.ptp(q, axis=0)) < 0.02 * span:
                continue
            q = seam.thin_line(np.vstack([q, q[:1]]), span / 150)
            on = q[:, 2] > z0 + 0.003 * span + 0.05  # not across the bottom
            for p, n in _sides(c["parent"], cuts) if c["parent"] else ():
                on &= ms.past_cut(q, p, n) >= -0.05
            if on.all():
                lines.append(q)
                continue
            q, on = q[:-1], on[:-1]
            k = int(np.argmin(on))
            q, on = np.roll(q, -k, 0), np.roll(on, -k)  # start where it's left out, so no line is split at the seam
            for run in np.split(np.arange(len(q)), np.nonzero(np.diff(on.astype(int)))[0] + 1):
                if on[run[0]] and len(run) > 2:
                    lines.append(q[run])
        out.append({"point": [float(x) for x in c["point"]], "normal": [float(x) for x in c["normal"]], "parent": c["parent"], "id": c["id"],
                    "lines": [seam.as_list(q) for q in lines]})
    return out


def _upright(latex_obj, catching=None):
    """The best cut that stands upright, which is what two halves of a skin or
    of a mold box part along."""
    import moldbox  # it uses this file too
    p, n = moldbox._parting(latex_obj, {}, catching)
    return {"id": 1, "parent": None, "point": list(p), "normal": list(n)}


def _passes(o, line, near):
    """Whether the main opening goes over both the tight and the wide ring of a limb."""
    return bool(line) and all(np.linalg.norm(np.array(line)[:, None] - np.array(o[k])[None], axis=2).min() < near for k in ("tight", "wide"))


def _opened(o, cuts):
    """Whether one of the cuts goes through both the tight and the wide ring of a limb, which opens it."""
    for c in cuts:
        s = [(np.array(o[k]) - np.array(c["point"])) @ np.array(c["normal"]) for k in ("tight", "wide")]
        if all(x.min() < 0 < x.max() for x in s):
            return True
    return False


def _faces_of_note(nrm, area, most=12):
    """The directions most of the surface faces, biggest first: where a flat back that stands or leans would be."""
    key = np.round(nrm * 6).astype(int) + 6
    key = key[:, 0] * 169 + key[:, 1] * 13 + key[:, 2]
    keys, at = np.unique(key, return_inverse=True)
    out = []
    for k in np.argsort(-np.bincount(at, area))[:3 * most]:
        n = (nrm[at == k] * area[at == k, None]).sum(0)
        for _ in range(2):  # settle on the middle of what faces nearly this way
            n /= max(1e-12, float(np.linalg.norm(n)))
            near = nrm @ n > 0.98
            n = (nrm[near] * area[near, None]).sum(0) if near.any() else n
        n /= max(1e-12, float(np.linalg.norm(n)))
        if all(float(n @ m) < 0.98 for m in out):
            out.append(n)
        if len(out) == most:
            break
    return out


def _widths(pts, n):
    """(narrow, long) sides of the smallest rectangle round the model as seen along n."""
    u = np.cross(n, (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0))
    u /= np.linalg.norm(u)
    p = pts @ np.array([u, np.cross(n, u)]).T
    best = None
    for a in np.radians(np.arange(0, 90, 2)):
        c, s = math.cos(a), math.sin(a)
        w, h = float(np.ptp(p @ (c, s))), float(np.ptp(p @ (-s, c)))
        if best is None or w * h < best[0]:
            best = (w * h, min(w, h), max(w, h))
    return best[1], best[2]


def _flat_back(co, cen, nrm, area, flat=0.6):
    """The flattest side of the model, whichever way it faces: (share of its
    outline that is flat, depth against width, direction pointing out of the
    back, depth in front of it, width, length). A side that is square to the
    bench counts from 35% flat. One that leans has to be `flat` of the outline,
    so a small flat spot on a full figure is never taken for a back."""
    best = None
    square = [np.eye(3)[ax] * sg for ax in range(3) for sg in (-1.0, 1.0)]
    leaning = [n for n in _faces_of_note(nrm, area) if np.abs(n).max() < 0.9995]
    pts = co[:: max(1, len(co) // 20000)]
    for k, n in enumerate(square + leaning):
        far = co @ n
        edge, depth = float(far.max()), float(np.ptp(far))
        facing = nrm @ n
        on = (facing > 0.98) & (np.abs(cen @ n - edge) < 0.02 * depth + 0.2)
        outline = float((area * np.clip(facing, 0, None)).sum())  # at least the outline seen from behind
        share = float(area[on].sum()) / outline if outline > 0 else 0.0
        if share <= 0.35 or (k >= len(square) and share < flat):
            continue
        if k < len(square):
            a, b = [float(np.ptp(co[:, i])) for i in range(3) if i != k // 2]
            a, b = min(a, b), max(a, b)
        else:
            a, b = _widths(pts, n)
        r = (share, depth / max(1e-6, a), n, depth, a, b)
        # the flat side with the least depth in front of it; a leaning one has to be clearly better than a square one
        if best is None or r[1] < best[1] * (1.0 if k < len(square) else 0.98):
            best = r
    return best


def _thickness(co, tris, cen, nrm, area, base, back=None):
    """How thick the model is under points spread over its surface: straight in
    to the other side, and which triangles those are. Rays that leave through a
    side at an angle (near an edge) are left out. back: (direction, how far out)
    of a relief's flat back. Going in through the front and out there measures
    the figure with its backing, which holds it all over, so it says nothing
    about a thin part: those come back as infinitely thick."""
    tree = BVHTree.FromPolygons([tuple(v) for v in co], [tuple(t) for t in tris])
    ok = np.nonzero(~base)[0]
    if not len(ok):
        return np.zeros(0), np.zeros(0, int)
    rng = np.random.default_rng(0)
    pick = rng.choice(ok, THIN_RAYS, p=area[ok] / area[ok].sum())
    # a random point on each picked triangle needs its corners; the middle is near enough on a scan
    out, at = [], []
    for i in pick:
        d = Vector((-nrm[i]).tolist())
        h = tree.ray_cast(Vector(cen[i].tolist()) + d * 1e-3, d)
        if h[0] is not None and abs(h[1].normalized().dot(d)) > 0.7:
            held = back is not None and h[1].dot(Vector(back[0])) > 0.98 and h[0].dot(Vector(back[0])) > back[1]
            out.append(math.inf if held else h[3])
            at.append(i)
    return np.array(out), np.array(at, int)


def _detail(co, tris, radius, skip_below):
    """(share of the surface curving tighter than radius, share of it whose
    mesh is fine enough to tell). Works on the angle between neighboring
    triangles over the distance between their middles."""
    a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
    cr = np.cross(b - a, c - a)
    ar2 = np.linalg.norm(cr, axis=1)
    keep = ar2 > 1e-9
    keep &= ~((cr[:, 2] < -0.98 * ar2) & ((a + b + c)[:, 2] / 3 < skip_below))  # not the flat base
    tris, cr, ar2 = tris[keep], cr[keep], ar2[keep]
    nrm, area, cen = cr / ar2[:, None], ar2 / 2, ((a + b + c) / 3)[keep]
    T = len(tris)
    e = np.sort(np.vstack([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]), axis=1)
    f = np.tile(np.arange(T), 3)
    key = e[:, 0] * (int(tris.max()) + 1) + e[:, 1]
    o = np.argsort(key, kind="stable")
    key, f = key[o], f[o]
    same = np.nonzero(key[1:] == key[:-1])[0]
    f1, f2 = f[same], f[same + 1]
    ang = np.arccos(np.clip(np.einsum("ij,ij->i", nrm[f1], nrm[f2]), -1, 1))
    gap = np.linalg.norm(cen[f1] - cen[f2], axis=1)
    w = (area[f1] + area[f2]) / 3
    total = float(w.sum()) or 1.0
    tight = (ang / np.maximum(gap, 1e-6) > 1 / radius) & (ang > math.radians(4))
    fine = gap <= radius
    return 100 * float(w[tight].sum()) / total, 100 * float(w[fine].sum()) / total


def measure(latex_obj, settings=None, limits=None, progress=None, gaps=None, outer=None, edged=None, fill=None):
    """Everything the advisor needs, in mm, mm², mm³ and % of the surface.
    gaps: the closed gaps (web.find), when they were looked for already. outer:
    the outside of the skin planned on an original; what is said about its
    mother mold (mother) goes by that, and all the rest by the original. edged:
    that outside with the rubber edges of two halves on it, and fill: what the
    build does about a piece that hooks (see mother). Where each finding is on the model comes under "places"."""
    say = progress or (lambda t: None)
    s = settings or {}
    lim = lambda k, d: float((limits or {}).get(k, d))  # noqa: E731
    say("Measuring the model")
    co, tris = ms._world_tris(latex_obj)
    cen, nrm, area = ms._tri_data(co, tris)
    skin_co, skin_tris = ms.outside(latex_obj)  # for lines, rays and rings: none may meet what lies inside the model
    dims = np.ptp(co, axis=0)
    z0, H = float(co[:, 2].min()), float(dims[2])
    draft = float(s.get("draft_deg", 2.0))
    base = (nrm[:, 2] < -0.98) & (cen[:, 2] < z0 + 0.01 * H + 0.2)
    catching = ms.Catching(co, tris, draft)
    total = float(area.sum())
    lift = catching.over(~base, (0.0, 0.0, 1.0))
    out = {
        "dims": [round(float(x), 1) for x in dims], "size": round(float(dims.max()), 1),
        "closed": not ms._open_edges(latex_obj.data),
        "volume_mm3": ms._tri_volume(*ms.solid(latex_obj)), "area_mm2": total, "skin_mm2": float(area[~base].sum()),
        "base_mm2": float(area[base].sum()), "lift_pct": round(100 * lift / total, 2),
    }
    back = _flat_back(co, cen, nrm, area, lim("relief_flat", 0.6))
    if back is not None:
        share, ratio, n, depth, wid, length = back
        flush = float((co @ n).max()) - (0.02 * depth + 0.2)
        on = (nrm @ n > 0.98) & (cen @ n > flush)
        under = catching.over(~on, -n)
        out["back"] = {"flat": round(min(1.0, share), 2), "depth_ratio": round(float(ratio), 3), "depth": round(depth, 1), "width": round(wid, 1),
                       "length": round(length, 1), "overhang_pct": round(100 * under / total, 2), "down": bool(n[2] < -0.5)}
    # a relief is judged by its figure, not by the slab it lies on
    relief = back is not None and out["back"]["flat"] >= lim("relief_flat", 0.6) and out["back"]["depth_ratio"] <= lim("relief_height", 0.35)
    say("Looking for closed gaps")
    gaps = gapweb.find(latex_obj, progress) if gaps is None else gaps
    say("Trying cuts for the least overhang")
    out["cuts"], cuts, parts = _cuts(latex_obj, int(s.get("auto_max_pieces", 6)), draft, catching, s)
    upright = _upright(latex_obj, catching)
    places = {"cuts": {str(k): _cut_lines(skin_co, skin_tris, v) for k, v in cuts.items()}, "upright": _cut_lines(skin_co, skin_tris, [upright]), "overhang": {str(k): v for k, v in parts.items()}, "draft_deg": draft}
    say("Checking how far a skin has to stretch")
    rings = limbs.Rings(latex_obj)
    sm = seam.suggest(latex_obj, rings=rings)
    # a shape that lifts straight off needs no stretch, whatever its outlines do (a relief's separate bumps)
    lifts = out["lift_pct"] < 1.0
    out["stretch"] = 1.0 if lifts else float(sm["ratio"])
    out["body_stretch"] = 1.0 if lifts else float(sm["body"])
    out["card"] = bool(sm["needed"]) and not lifts
    # where an opening would go even on a body that hardly needs one: a stiffer rubber, or a gap, can still call for it
    main = sm if sm["needed"] or lifts else seam.suggest(latex_obj, 1.0001, rings)
    # the parts that need an opening of their own, and which cuts would give them one
    apart = [] if lifts else sm["openings"]
    out["limbs"] = [{"ratio": o["ratio"], "slit": _passes(o, main.get("line"), 0.03 * float(dims.max())), "upright": _opened(o, [upright]), "cuts": {str(k): _opened(o, v) for k, v in cuts.items()}} for o in apart]
    if outer is None:
        out["mother"], places["mother"] = mother(latex_obj, s, limits, upright, out["stretch"], catching, (out["cuts"], cuts, parts), progress=say, fill=fill, original=latex_obj, gaps=gaps)
        out["hooks"], places["hooks"] = out["mother"]["hooks"], places["mother"]["hooks"]
    else:  # a plaster piece lies on the original itself
        kept, out["hooks"], places["hooks"] = {}, {}, {}
        for k, v in cuts.items():
            out["hooks"][str(k)], _, places["hooks"][str(k)] = _hooks(latex_obj, catching, v, parts[k], ms.held_pieces(latex_obj, parts[k], kept), s, kept)
        out["mother"], places["mother"] = mother(outer, s, limits, upright, out["stretch"], others=cuts, progress=say, fill=fill, edged=edged, original=latex_obj, gaps=gaps)
    out["mother"]["on_skin"] = outer is not None
    if keepoff.now():
        out["kept_off"] = _kept_off(keepoff.now(), upright, cuts, out, main if main["needed"] and not lifts else None)
    if out["closed"]:
        out["plaster"], places["plaster"] = freecuts.measured(skin_co, skin_tris, limits, back[2] if relief else None, out["lift_pct"], say)
    out["limbs_seen"] = sm["limbs_seen"]
    places["slit"] = {k: main[k] for k in ("line", "point", "out", "top")} if main["needed"] and not lifts else None
    places["limbs"] = [{k: v for k, v in o.items() if k not in ("tight", "wide")} for o in apart]
    if out["card"]:
        out["wide_at"], out["narrow_at"] = round(sm["top"] - z0, 1), round(sm["narrow_at"] - z0, 1)
    out["gaps_cm2"] = [w["area"] for w in gaps]
    places["gaps"] = [dict(w, loops=q) for w, q in zip(gaps, gapweb.outline(latex_obj, gaps))]
    say("Looking for thin parts")
    if len(skin_tris) != len(tris):
        cen, nrm, area = ms._tri_data(skin_co, skin_tris)
        base = (nrm[:, 2] < -0.98) & (cen[:, 2] < z0 + 0.01 * H + 0.2)
        on = (nrm @ n > 0.98) & (cen @ n > flush) if relief else None
    t, under = _thickness(skin_co, skin_tris, cen, nrm, area, on if relief else base, (n, flush) if relief else None)
    thin = lim("thin_mm", 10)
    out["thin_pct"] = round(100 * float((t < thin).mean()), 1) if len(t) else 0.0
    # what is thicker than a relief is deep is its body, not a part that stands on it
    free = t[t <= out["back"]["depth"]] if relief else t
    out["thinnest"] = round(float(np.percentile(free, 1)), 1) if len(free) else None
    places["thin"] = [[round(float(x), 2) for x in (*cen[i], *nrm[i])] for i in under[t < thin][:1500]]
    r = lim("detail_mm", 2)
    tight, fine = _detail(skin_co, skin_tris, r, z0 + 0.01 * H + 0.2)
    out["detail_pct"] = round(tight, 1)
    out["detail_seen"] = bool(fine >= 50 or tight >= lim("detail_share", 10))
    say("Finding where air gets stuck")
    _, info = pour.suggest(skin_co, skin_tris, (), str(s.get("pour_from", "base")), float(s.get("vent_d_mm", 6)), float(s.get("vent_h_mm", 20)),
                           float(s.get("vent_min_mm3", 100)), float(s.get("pour_d_mm", 20)), float(s.get("pour_h_mm", 30)))
    out["air_pockets"] = sum(1 for p in info["pockets"] if p["volume"] >= float(s.get("vent_min_mm3", 100)))
    out["places"] = places
    return out
