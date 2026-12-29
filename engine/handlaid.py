"""Mother molds laid up by hand over a rubber skin: plaster with fiber, plaster
bandage, troweled plastic and fiberglass, and the printed shims to lay them
against.

The skin stays on the original on the bench. The pieces come from the same cuts
as the printed shell's. They are laid one after another, the last one off first,
as a plaster mold is poured (plaster.py): where the next piece isn't there yet,
a printed shim stands on the skin along the parting line, on that piece's side
of the cut. The side is laid over the skin and out over the shim, which gives it
a flange. Keys and small points stand on the shim: the keys leave hollows that
the next side fills, and the points leave a dimple where each bolt hole is
drilled. The shims come off before the next side is laid against that flange.

The shell is rigid. Every piece is followed along its pull against the skin and
against the pieces still there, and one that catches is named, with how deep and
where. A mother mold with such a piece is never called ready, and its shims are
not saved.

plan() settles everything that can be counted, on the skin as it is; build()
makes the solids round the same skin or a lighter copy of it, so the preview,
the shims to print and the build sheet can't differ. The shims are split, and
their way off found, by the tools that do it for the flange of a two-piece skin
(flange.py). Lengths are mm, in the scan's own coordinates.

No mother mold has been made this way yet: the sizes are judgment, apart from
the thickness where a maker gives one (thickness below)."""
import math

import bpy  # noqa: F401  (first: outside Blender it brings bmesh with it)
import bmesh
import numpy as np
from mathutils import Matrix, Vector

import flange
import insert as ins
import mold_shell as ms
import moldbox
import plaster as pl
import skin

MOTHERS = ("bandage", "plaster", "paste", "fiberglass")
LIMITS = ("hand_", "bandage_shell", "plaster_shell", "fiberglass_layers", "flange_fill", "flange_relief")  # the limits that change it, by how they start
# Fixed proportions, all judgment. The sizes someone may want to change are with
# the other limits in mold_materials.json ("Hand-laid mother mold: ...").
POINT_R, POINT_H = 2.5, 2.0   # the point on a shim that marks a bolt hole: its radius and height
NUT = 8.0                     # clear round a bolt hole, for a nut and washer
SECOND = "Draw the printed flange off its keys and away, then brush the second half of the skin against the edge of the first and let it cure."  # the build sheet has this in full
REST = "Draw the first flange off its keys and away, then brush the rest of the skin in the order under Skin in pieces and let it cure."  # and for more than two pieces
CRUMB_MM3 = 500.0             # a loose bit of shell smaller than this is left out
SHIM_LEAST = 1.0              # a bit of shim smaller than this, cm², is filled with clay instead
STEEP = 1.02                  # where the parting line follows the shape, keys and bolts go where the surface is this near to square to them: it rises at most 1 mm in 5
SAMPLES = 2500                # points over a finished piece for the last check


class Trouble(RuntimeError):
    """The mother mold can't be worked out, in words for the screen."""


# ------------------------------------------------------------ how thick

def _known(facts):
    v = (facts.get("thickness_mm") or {}).get("value")
    # a figure given only in words (plaster bandage in layers) is no thickness in mm
    return None if v is None or isinstance(v, str) else float(v[0] if isinstance(v, (list, tuple)) else v)


def thickness(mother, data):
    """(mm, where the figure comes from) for a shell of this material."""
    m, lim = data["mothers"][mother], data["limits"]
    t = _known(m["facts"])
    if t is not None:
        return t, f"{t:g} mm thick, the least its data sheet gives."
    if mother == "fiberglass":
        n = float(lim["fiberglass_layers"]["value"])
        t = n * float(m["facts"]["layer_mm"]["value"])
        return t, f"{t:.1f} mm thick, for the {n:g} layers of mat set under Limits."
    t = float(lim["plaster_shell_mm" if mother == "plaster" else "bandage_shell_mm"]["value"])
    return t, f"{t:g} mm thick, as set under Limits. No maker publishes a thickness in mm for {m['name'].lower()}, so the default is our judgment."


def check(v, data):
    """The choices as they are saved, or why they can't be used."""
    v = v or {}
    if v.get("mother") not in MOTHERS:
        raise Trouble("Pick what the mother mold is laid up in.")
    out = [{k: p[k] for k in ("hs", "cells", "hull", "notches", "pull", "order") if p.get(k) is not None} for p in v.get("pieces") or []]
    return {"mother": v["mother"], "pieces": out or [{"hs": [], "pull": [0.0, 0.0, 1.0], "order": 1}]}


# ------------------------------------------------------------ a parting plane as a map

class _Map:
    """A cut on a grid, in the frame flange.py works in: x along it, y up, z out
    of it toward the side laid first. d: how far each spot is from the skin and
    what else stands there (below zero inside it); skin: from the skin alone."""

    def turned(self):
        """The same map with z the other way."""
        m = _Map()
        m.__dict__.update(self.__dict__)
        m.xs = -self.xs[::-1]
        for k in ("up", "down", "skin", "pts", "off"):
            setattr(m, k, getattr(self, k)[::-1])
        m.up, m.down = m.down, m.up
        F = self.F
        m.F = Matrix((-F.col[0].xyz, F.col[1].xyz, -F.col[2].xyz)).transposed().to_4x4()
        m.F.translation = F.translation
        m.X, m.Y = np.meshgrid(m.xs, m.ys, indexing="ij")
        m.curve = flange._Lift(m.F, self.curve.bend) if self.curve else self.curve
        return m

    def field(self, reach):
        return self.skin - reach

    def at(self, g, x, y, out):
        i, j = int(round((x - self.xs[0]) / self.cell)), int(round((y - self.ys[0]) / self.cell))
        return g[i, j] if 0 <= i < len(self.xs) and 0 <= j < len(self.ys) else out


def _signed(tree, pts, n, most):
    """How far points in a plane with this normal are from a closed surface, below zero inside it; most: no further than this."""
    d = np.full(len(pts), most)
    N = Vector(n)
    near, ray = tree.find_nearest, tree.ray_cast
    for i, p in enumerate(pts):
        q = Vector(p)
        r = near(q, most)[3]
        if r is None:
            continue
        d[i] = r
        a = ray(q, N)
        if a[0] is not None and a[1].dot(N) > 0:
            b = ray(q, -N)
            if b[0] is not None and b[1].dot(N) < 0:
                d[i] = -r
    return d


def _map(P, tree, p, n):
    """Everything about one cut: which piece is on each side of every spot, and how far the skin is."""
    m, n = _Map(), Vector(n).normalized()
    m.upright = abs(n.z) < 0.02
    y = Vector((0, 0, 1)) if m.upright else Vector((0, 0, 1)) - n * n.z
    if y.length < 0.05:
        y = Vector((0, 1, 0)) - n * n.y
    y.normalize()
    m.F = Matrix((y.cross(n), y, n)).transposed().to_4x4()
    m.F.translation = n * Vector(p).dot(n)
    b = ms.bent(p, n)
    m.curve = flange._Lift(m.F, b and b[0])  # a skin in two halves can part along a line that follows the shape (bend.py)
    m.high, m.rise = (b[0].most(), float(np.ptp(b[0].h))) if b else (0.0, 0.0)
    lo, hi = P["lo"], P["hi"]
    box = np.array([[(lo, hi)[i][0], (lo, hi)[j][1], (lo, hi)[k][2]] for i in (0, 1) for j in (0, 1) for k in (0, 1)])
    F, o = np.array(m.F.to_3x3()), np.array(m.F.translation)
    q = (box - o) @ F
    m.cell = c = max(1.0, float(np.ptp(q[:, :2], axis=0).max()) / 300.0)
    m.xs, m.ys = np.arange(q[:, 0].min() - 2 * c, q[:, 0].max() + 3 * c, c), np.arange((P["z0"] if m.upright else q[:, 1].min()) - 4 * c, q[:, 1].max() + 3 * c, c)
    m.X, m.Y = np.meshgrid(m.xs, m.ys, indexing="ij")
    pts = np.stack([m.X.ravel(), m.Y.ravel(), m.curve.at(m.X.ravel(), m.Y.ravel())], 1) @ F.T + o
    ok = ((pts > lo) & (pts < hi)).all(1)
    sides = []
    for s in (0.05, -0.05):
        who = np.full(len(pts), -1)
        for k, cs in enumerate(P["cells"]):
            who[ok & pl._in(cs, pts + np.array(n) * s)] = k
        sides.append(who.reshape(m.X.shape))
    m.up, m.down = sides
    d = np.full(len(pts), P["reach"] + 20.0)
    d[ok] = _signed(tree, pts[ok], n, P["reach"] + 20.0)
    m.skin = d.reshape(m.X.shape)
    m.pts = pts.reshape(*m.X.shape, 3)
    m.off = np.zeros(m.X.shape, bool)
    for s in P["spouts"]:  # past the end of a spout nothing may cover its opening
        v = m.pts - np.array(s["top"], float)
        a = pl._unit(s["dir"])
        past = v @ a
        m.off |= (past > -0.01) & (np.linalg.norm(v - past[..., None] * a, axis=2) < s["d"] / 2 + 2.0)
    m.y0 = P["z0"] if m.upright else -1e5
    m.down_too = not m.upright
    return m


# ------------------------------------------------------------ planning

def _bore(P, tree, q, n):
    """Whether a bolt goes straight through both flanges at q with room for its nuts."""
    return all(tree.find_nearest(Vector(q + n * s * P["t"]))[3] > P["t"] + NUT * 0.6 for s in (1, -1))


def _marks_on(P, M, ok, keys, tree, n):
    """Where the bolts go: along the middle of the flange, evenly, clear of the keys, the joints and the edges."""
    t, reach = P["t"], P["reach"]
    room = int(math.ceil(max(POINT_R + 2.0, NUT / 2) / M.cell))
    ok = flange._shrink(ok, room) & (M.skin >= t + NUT) & (M.skin <= reach - NUT)
    if not ok.any():
        return []
    ij, pts = np.argwhere(ok), M.pts[ok]
    off = np.abs(M.skin[ok] - (t + reach) / 2)
    free = np.array([_bore(P, tree, q, n) for q in pts])
    for k in keys:
        free &= np.linalg.norm(pts - np.array(k["at"]), axis=1) > k["r"] + t + NUT
        if k["kind"] == "ridge":
            far = pts - np.array(k["at"])
            along = np.clip(far @ np.array(k["along"]), 0, k["long"])
            free &= np.linalg.norm(far - along[:, None] * np.array(k["along"]), axis=1) > k["r"] + t + NUT
    pts, off, low = pts[free], off[free], M.Y[ij[:, 0], ij[:, 1]][free]
    if not len(pts):
        return []
    rank = off > off.min() + 1.5 * M.cell
    out, left = [], np.ones(len(pts), bool)
    while left.any():  # from the lowest spot, always the nearest one far enough away
        c = np.nonzero(left)[0]
        near = low[c] if not out else np.min([np.linalg.norm(pts[c] - q, axis=1) for q in out], axis=0)
        out.append(pts[c[np.lexsort((near, rank[c]))[0]]])
        left &= np.linalg.norm(pts - out[-1], axis=1) >= P["L"]["hand_bolt_gap_mm"]
    return [[float(x) for x in q] for q in out]


def plan(outer, spec, data, spouts=(), vol=None, clear=0.0, two=None, progress=None, only_off=False):
    """Everything about the mother mold but its solids. outer: the outside of
    the rubber skin, with any flaps and rubber edges on it. clear: how much
    thicker than planned the skin may come out, which the shims stand off for.
    two: {"point", "normal", "plates", "pieces"} for a skin in halves or more
    pieces: its first parting plane, the way to the side brushed first, the plates of
    the printed flange along it, and how many pieces there are. The flanges of its
    other seams are off again by the time this is laid up. only_off: no more than
    whether every piece comes off, which takes about half the time."""
    say = progress or (lambda t: None)
    L, spec = moldbox.limits(data), check(spec, data)
    t, why = thickness(spec["mother"], data)
    reach, shim = L["hand_flange_mm"], L["hand_shim_mm"]
    if reach < t + 2 * (POINT_R + 2) + NUT:
        raise Trouble(f"The flange is too narrow for a shell {t:g} mm thick. Set its width under Limits to {math.ceil(t + 2 * (POINT_R + 2) + NUT):g} mm or more.")
    vol = vol or (256.0, 256.0, 256.0)
    co, tris = ms.outside(outer)
    co, tris = np.asarray(co, float), np.asarray(tris)
    tree, z0 = moldbox._tree(co, tris), float(co[:, 2].min())
    specs = spec["pieces"]
    cells = [pl._cells(q) for q in specs]
    P = {"spec": spec, "mother": spec["mother"], "name": data["mothers"][spec["mother"]]["name"], "t": t, "why": why, "L": L, "reach": reach, "shim": shim,
         "gap": L["hand_gap_mm"] + float(clear), "z0": z0, "cells": cells, "specs": specs, "spouts": list(spouts), "notes": [], "two": two,
         "lo": np.append(co.min(0)[:2] - reach - 3, z0), "hi": co.max(0) + reach + 3}
    # --- the order: off as the cuts have it, laid the other way round. A skin in two halves is laid one half at a time.
    mid = co[tris].mean(1)
    height = [float(np.mean([p[2] for p in mid[pl._in(c, mid)]] or [0.0])) for c in cells]
    order = [int(q.get("order", 1)) for q in specs]
    second = [0] * len(specs)
    if two:
        p, n = np.array(two["point"], float), pl._unit(two["normal"])
        for k, c in enumerate(cells):
            m = mid[pl._in(c, mid)]
            second[k] = int(len(m) > 0 and float(((m - p) @ n).mean()) < 0)
    tall = max(1.0, 0.1 * float(np.ptp(co[:, 2])))
    lay = sorted(range(len(specs)), key=lambda k: (second[k], -order[k], round(height[k] / tall), k))
    place = {k: i for i, k in enumerate(lay)}
    off = sorted(range(len(specs)), key=lambda k: (order[k], -place[k]))
    # --- what touches what
    say("Finding where the pieces meet")
    meet = []  # (the later one, the earlier one, the way from the earlier into the later, map with z toward the earlier)
    for p, n in pl._planes(cells):
        M = _map(P, tree, p, n)
        T = M.turned()
        for a, b in sorted({(int(a), int(b)) for a, b in zip(M.up.ravel(), M.down.ravel()) if a >= 0 and b >= 0 and a != b}):
            who = (M.up == a) & (M.down == b) & (M.skin > 0) & (M.skin <= reach)
            if float(who.sum()) * M.cell ** 2 < 100:
                continue
            meet.append((b, a, -np.array(n, float), M) if place[b] > place[a] else (a, b, np.array(n, float), T))
    # --- does every piece come off
    say("Following every piece along its pull")
    pull = pl._Pull(co, tris, z0, L["hand_catch_mm"])
    leaves = {k: i for i, k in enumerate(off)}
    pieces, P["marks"] = [], {}
    for k, q in enumerate(specs):
        mine = pl._in(cells[k], pull.pts, 0.02)
        given = pl._unit(q.get("pull") or (0, 0, 1))
        walls = [n if b == k else -n for b, a, n, _ in meet if k in (a, b) and leaves[a if b == k else b] > leaves[k]]  # those still there when it goes
        d, got = pl._best_pull(pull, mine, given, walls)
        edge = np.vstack([M.pts[(M.up == a) & (M.down == b) & (M.skin > 0.3) & (M.skin <= reach)][::7] for b, a, _, M in meet if k in (a, b)] or [np.zeros((0, 3))])
        more = pull.check(np.zeros(len(pull.pts), bool), d, edge) if len(edge) else None
        if more and more["mm"] > max(got["mm"], pull.tol):
            got = dict(got, mm=more["mm"], at=more["at"])
        turned = math.degrees(math.acos(min(1.0, max(-1.0, float(d @ given)))))
        if turned > 1.0 and got["mm"] <= pull.tol:
            P["notes"].append(f"Piece {k + 1} comes off {turned:.0f}° from its arrow on the Cuts tab, a way where nothing catches.")
        pieces.append({"pull": d, "order": order[k], "catch": None})
        if got["mm"] > pull.tol:
            pieces[-1]["catch"] = {"mm": round(got["mm"], 2), "cm2": round(got["cm2"], 1), "at": got["at"]}
            P["marks"][k] = pull.patch(cells[k], d, z0)
            if not len(P["marks"][k]):
                P["marks"][k] = pull.co[pull.tris[[pull.tree.find_nearest(Vector(got["at"]))[2]]]]
    if only_off:
        return dict(P, pieces=pieces)
    # --- the shims, their keys and the marks for the bolts
    say("Working out the shims")
    P["shims"], P["keys"], P["bolts"], P["faces"], loose, fill, thin = [], [], [], [], [], 0.0, False
    for b, a, n, M in meet:
        first_side = two and abs(float(n @ pl._unit(two["normal"]))) > 0.99999 and abs(float((np.array(M.F.translation) - np.array(two["point"], float)) @ n)) < 0.05
        M.gap, M.reach, M.d, stand = P["gap"], reach, M.skin, (co, tris)
        plates = two["plates"] if first_side and float(n @ pl._unit(two["normal"])) < 0 else []
        if plates:  # the printed flange still stands there while this side is laid: the shim goes round it
            stand = _with(co, tris, plates)
            M.d = np.minimum(M.skin, _beside(M, plates, reach + 20.0))
        who = (M.up == a) & (M.down == b)
        air = who & (M.d > M.gap) & (M.skin <= reach) & ~M.off & (M.Y >= M.y0)
        k = max(1, int(round(flange.NARROW / 2 / M.cell)))
        region = flange._grow(flange._shrink(air, k), k) & air
        thin |= any(True for _ in flange._bits(air & ~flange._grow(region, 1), M.cell, 15.0))
        F, o = np.array(M.F.to_3x3()), np.array(M.F.translation)
        local = moldbox._tree((stand[0] - o) @ F, stand[1])
        # which way a key lets go: with the piece that leaves first
        if leaves[b] < leaves[a]:
            d1, d2 = pieces[b]["pull"], pieces[a]["pull"]
        else:
            d1, d2 = -pieces[a]["pull"], -pieces[b]["pull"]
        s = pl._lat(d1, n)
        slide = s is None or np.linalg.norm(s) > pl.KEY_LEAN
        if not slide and order[a] == order[b] and (s2 := pl._lat(-d2, n)) is not None and np.linalg.norm(s - s2) / 2 <= pl.KEY_TAPER * 0.98:
            s = (s + s2) / 2
        M.lean = (0.0, 0.0) if slide else tuple(float(x) for x in (np.asarray(s) @ F)[:2])
        far = 2.5 * float(np.ptp(co, axis=0).max()) + 4 * reach
        high = pl.KEY_DEEP * L["hand_key_mm"] / 2
        try:
            parts, lines = flange._divide(M, local, L, high, shim, vol, far, region)
        except RuntimeError:
            P["notes"].append(f"There is no room for a shim between pieces {min(a, b) + 1} and {max(a, b) + 1}. Form that edge with clay.")
            continue
        drop = np.zeros_like(region)
        for q in parts:
            drop |= q.drop
        if drop.any():
            drop = flange._grow(drop, 1)
        for q in parts:
            if q.under is not None:
                drop |= q.under
        worst = max(q.extra for q in parts)
        fill = max(fill, worst + M.gap + M.cell if worst > 0 else 0.0)
        mask = np.zeros_like(region)
        for q in parts:
            mask |= q.mask
        mask &= ~drop
        for ax, at, _, m in lines:
            mask &= ~((np.abs((M.X if ax == 0 else M.Y) - at) < 0.8 * M.cell) & flange._grow(m, 3))
        # keys: plaster.py's own, in the flange beyond the shell's wall
        room = {"cell": M.cell, "near": np.maximum(0.0, M.skin - t), "room": reach - M.skin, "pts": M.pts, "p": o, "u": F[:, 0], "v": F[:, 1], "gu": M.xs, "gv": M.ys}
        fake = {"fillers": [], "L": {"plaster_dam_mm": shim}, "frame": Matrix.Identity(4), "cav": [*(P["lo"] - 50), *(P["hi"] + 50)]}
        near_square = M.curve.bend.stretch(*M.curve._xy(M.X, M.Y)) <= STEEP if M.curve else np.ones_like(mask)
        if M.curve and slide:  # a ridge runs straight, so only where the surface is flat
            near_square = np.abs(M.curve.at(M.X, M.Y)) < 0.3
        ks, both = pl._keys_on(fake, room, mask & near_square, tree, cells, b, a, n, d1, d2, order[a] == order[b], L["hand_key_mm"], P["keys"])
        if not both:
            loose.append((a, b))
        ks = [dict(q, male=b, female=a) if q["kind"] == "cone" else dict(q, male=b, female=a, long=_way_out(M, q, n)) for q in ks]
        P["keys"] += ks
        marks = _marks_on(P, M, mask & near_square if M.curve and not slide else mask, ks, tree, n)
        P["bolts"] += [{"at": q, "n": [float(x) for x in n], "male": b, "female": a} for q in marks]
        pair = f"Pieces {min(a, b) + 1} and {max(a, b) + 1}"
        if not ks or (len(ks) < 2 and ks[0]["kind"] == "cone"):
            P["notes"].append(f"{pair} have room for {'one key' if ks else 'no key'} where they meet. Make the flange wider under Limits, or line them up by their edges.")
        if len(marks) < 2:
            P["notes"].append(f"{pair} have room for {'one bolt' if marks else 'no bolt'} where they meet. Hold that flange with clamps.")
        face = len(P["faces"])
        P["faces"].append({"later": b, "earlier": a, "n": n, "M": M, "drop": drop, "plates": bool(plates)})
        P["shims"] += [{"face": face, "part": q, "later": b, "earlier": a} for q in sorted(parts, key=lambda q: (round(float(M.Y[q.mask].min()) / 10), float(M.X[q.mask].mean())))]
    P["shims"].sort(key=lambda q: (place[q["earlier"]], place[q["later"]]))
    if fill > 0:
        P["notes"].append(f"The skin curves back behind a shim in places, so the shim stands up to {fill:.1f} mm off it there. Fill that with clay.")
    if thin:
        P["notes"].append(f"A parting line crosses gaps under {flange.NARROW:g} mm wide, where no shim fits. Fill them with clay, or the pieces join there.")
    if loose:  # a key lets go one way only, so those pieces come off one after the other
        for i, k in enumerate(off, 1):
            pieces[k]["order"] = i
    P.update(pieces=pieces, lay=lay, off=off, second=next((i for i, k in enumerate(lay) if second[k]), None), fill_mm=round(fill, 1))
    return P


def _way_out(M, q, n):
    """How long a ridge has to be to leave the flange over its whole width: the flange's edge is round, so one side of it gets there later."""
    at, u = np.array(q["at"]), np.array(q["along"])
    w, F, o = np.cross(n, u), np.array(M.F.to_3x3()), np.array(M.F.translation)
    far = 0.0
    for y in np.linspace(-q["r"], q["r"], 5):
        go = np.arange(0.0, q["long"] + 2 * M.reach, M.cell / 2)
        pts = (at + w * y + u * go[:, None] - o) @ F
        out = [M.at(M.skin, x, z, 1e9) > M.reach for x, z, _ in pts]
        far = max(far, float(go[out.index(True)]) if True in out else q["long"])
    return far + 6.0


def _with(co, tris, objs):
    """A surface with these solids beside it, as one list of triangles."""
    for q in objs:
        c, t = ms._world_tris(q)
        tris = np.vstack([tris, np.asarray(t) + len(co)])
        co = np.vstack([co, c])
    return co, tris


def _beside(M, plates, most):
    """How far each spot is from the printed flange's plates, just behind the face they share with the map."""
    n = np.array(M.F.col[2].xyz)
    out = np.full(M.X.size, most)
    for q in plates:
        out = np.minimum(out, _signed(moldbox._tree(*ms._world_tris(q)), M.pts.reshape(-1, 3) - n * 1.0, n, most))
    return out.reshape(M.X.shape)


def ready(P, rep=None):
    """Whether this mother mold can be made as it is: every piece comes off."""
    return not any(q["catch"] for q in P["pieces"]) and not (rep or {}).get("stuck")


# ------------------------------------------------------------ solids

def _sunk(outer, z0):
    """The skin with its base a hair lower, so cutting it out leaves no film there."""
    return ms.sink_base(moldbox._copy(outer, "ms_look_sunk"), z0)


def _near(outer, tree, o):
    """The part of the skin round a small solid: cutting with the whole of it
    can take minutes. The nearest of its surface is always in it, so it is never empty."""
    co = ms._world_tris(o)[0]
    lo, hi = co.min(0), co.max(0)
    p = np.array(tree.find_nearest(Vector((lo + hi) / 2))[0])
    lo, hi = np.minimum(lo, p) - 3.0, np.maximum(hi, p) + 3.0
    near, box = moldbox._copy(outer, "ms_look_near"), moldbox._cube(tuple(lo), tuple(hi))
    ms._fast_bool(near, box, "INTERSECT")
    ms._remove(box)
    return near


def _boss(q, t):
    """The shell laid over a key at its full thickness, so it stands out behind the flange there. None when the flange is thick enough."""
    h = pl.KEY_DEEP * q["r"]
    if h <= 0.5 * t:
        return None
    more = dict(q, r=(h + t) / pl.KEY_DEEP)
    if q["kind"] == "ridge":
        more["at"] = [a - b * t for a, b in zip(q["at"], q["along"])]
        more["long"] = q["long"] + t
    return pl.key_solid(more, sink=-0.5 * t)


def _edge(outer, P, short=0.0):
    """The skin grown to the outer edge of the flanges. That far out it is smooth, so a coarser grid gives the same edge and takes a tenth of the time."""
    return ms._offset_solid(outer, P["reach"] - short, max(1.5, float(np.max(P["hi"] - P["lo"])) / 300.0), "ms_look_wide")


def _shell(outer, P, say):
    """The shell's pieces, before the keys and holes: {piece: [solids, biggest first]}."""
    t, reach, z0 = P["t"], P["reach"], P["z0"]
    lo, hi = P["lo"] - (20, 20, 20), P["hi"] + 20
    span = float(np.max(P["hi"] - P["lo"]))
    voxel = max(0.4, span / 450.0)
    say("Shaping the shell around the skin")
    wall, wide = ms._offset_solid(outer, t, voxel, "ms_look_wall"), _edge(outer, P) if P["faces"] else None
    low = _sunk(outer, z0)
    ends = None
    if P["spouts"]:
        ends = pl._join([moldbox._cone(Vector(s["top"]) - Vector(s["dir"]).normalized(), s["dir"], s["d"] / 2, s["d"] / 2, span * 2) for s in P["spouts"]], "ms_look_ends")
    out = {}
    for k, q in enumerate(P["specs"]):
        say(f"Shaping piece {k + 1} of {len(P['specs'])}")
        body = moldbox._copy(wall, "ms_look_piece")
        for face in P["faces"]:  # a flange along every parting line it has
            if k not in (face["later"], face["earlier"]):
                continue
            n, p = face["n"], np.array(face["M"].F.translation)
            for c in P["cells"][k]:
                if not any(abs(float(m @ n)) > 0.99999 and abs(float((a - p) @ n)) < 0.02 for a, m in c):
                    continue
                rest = [(a - m * 5.0, m) for a, m in c if not (abs(float(m @ n)) > 0.99999 and abs(float((a - p) @ n)) < 0.02)]
                up = face["M"].curve
                if up:
                    q3 = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]) @ up.bend.R.T
                    slab = up.bend.layer(q3.min(0)[:2], q3.max(0)[:2], -t, t, "ms_look_slab")
                    if rest:
                        cut = ms._region(pl._hs(rest), lo, hi, "ms_look_rest")
                        ms._fast_bool(slab, cut, "INTERSECT")
                        ms._remove(cut)
                else:
                    slab = ms._region(pl._hs(rest + [(p - n * t, n), (p + n * t, -n)]), lo, hi, "ms_look_slab")
                if len(slab.data.polygons):
                    ms._fast_bool(slab, wide, "INTERSECT")
                    if len(slab.data.polygons):
                        ms._fast_bool(body, slab, "UNION")
                ms._remove(slab)
        floor = ms._halfspace(Vector((0, 0, z0)), Vector((0, 0, 1)), span * 4)
        ms._fast_bool(body, floor, "INTERSECT")
        ms._remove(floor)
        if len(P["specs"]) > 1:
            got = ms._cut_piece(body, q, lo, hi, 1.0, quick=True)
            ms._remove(body)
            if got is None:
                raise Trouble(f"The cuts leave no shell for piece {k + 1}. Check them on the Cuts tab.")
            body = got[0]
        ms._fast_bool(body, low, "DIFFERENCE")
        if ends is not None:
            ms._fast_bool(body, ends, "DIFFERENCE")
        out[k] = pl._bits(body, CRUMB_MM3)
        if not out[k]:
            raise Trouble(f"The cuts leave no shell for piece {k + 1}. Check them on the Cuts tab.")
    for o in (wall, wide, low, ends):
        if o is not None:
            ms._remove(o)
    return out


def _shims(outer, P, plates, edge, say):
    """The printed shims, in the scan's own coordinates: [(solid, its shim in the plan)]."""
    T, gap, reach, z0, g = P["shim"], P["gap"], P["reach"], P["z0"], P["L"]["box_gap_mm"]
    lo, hi = P["lo"] - (20, 20, 20), P["hi"] + 20
    out = []
    for i, face in enumerate(P["faces"]):
        mine = [q for q in P["shims"] if q["face"] == i]
        M, n, back = face["M"], face["n"], face["M"].F.inverted()
        k = 2.0 * T + 4 * M.cell
        f = np.maximum(M.field(reach), -M.skin - k)
        f = np.where(face["drop"] | M.off, np.maximum(f, 0.5 * M.cell), f)
        far = M.high + T + 5  # along a bent surface it is cut from a thick block, so all that is made along it meets exactly
        plate = flange._slab(f, M.xs, M.ys, *((-far, far) if M.curve else (-T, 0.0)), "ms_look_plate")
        if plate is None:
            continue
        if M.curve:
            M.curve.layer(plate, -T, 0.0)
        # what it stands round, the gap away from it
        for o in [outer] + (plates if face["plates"] else []):
            c = moldbox._copy(o, "ms_look_round", back @ o.matrix_world)
            if o is outer and M.upright:
                for v in c.data.vertices:
                    if v.co.y < z0 + 0.02:
                        v.co.y -= 2 * gap + 1
                c.data.update()
            near = ms._band(c, (0, 0, 1), 0.0, T + gap + 3 + (1.3 * T + M.high if M.curve else 0.0), "ms_look_near") or c
            co, tris = ms._world_tris(near)
            vox = max(0.25, float(np.ptp(co, axis=0).max()) / 1400.0)
            grown = ms._offset_solid(near, gap, vox, "ms_look_grown", merge=0.02)
            skin._snap(grown, moldbox._tree(co, tris), gap, vox)
            ms._fast_bool(plate, grown, "DIFFERENCE")
            if o is not outer:  # right through: the flange's plates with the gap can end just where the shim does, which would leave a film
                for v in grown.data.vertices:
                    v.co.z -= T / 2
                grown.data.update()
                ms._fast_bool(plate, grown, "DIFFERENCE")
            ms._remove(grown)
            if near is not c:
                ms._remove(near)
            ms._remove(c)
        later = [[(a, m) for a, m in c if not (abs(float(m @ n)) > 0.99999 and abs(float((a - np.array(M.F.translation)) @ n)) < 0.02)] for c in P["cells"][face["later"]]
                 if any(abs(float(m @ n)) > 0.99999 and abs(float((a - np.array(M.F.translation)) @ n)) < 0.02 for a, m in c)]
        for q in mine:
            part = q["part"]
            x0, y0, x1, y1 = part.box
            j = flange.JOINT / 2
            x0, x1 = max(x0 + j, M.xs[0] - 9), min(x1 - j, M.xs[-1] + 9)
            y0, y1 = (y0 + j if y0 > M.y0 else M.ys[0] - 9), min(y1 - j, M.ys[-1] + 9)
            own = flange._grow(part.mask, 2) | (flange._grow(part.mask, int(math.ceil(k / M.cell)) + 1) & (M.d <= gap))
            o = flange._slab(np.where(own, -1.0, 1.0), M.xs, M.ys, -T - 5 - M.high, 5.0 + M.high, "ms_look_shim")
            cut = moldbox._cube((x0, y0, -T - 9 - M.high), (x1, y1, 9 + M.high), "ms_look_cut")
            ms._fast_bool(o, cut, "INTERSECT")
            ms._remove(cut)
            ms._fast_bool(o, plate, "INTERSECT")
            if len(o.data.polygons):
                o.data.transform(M.F)
                o.data.update()
                room = [ms._region(pl._hs([(a + m * g, m) for a, m in c] + [(np.array((0, 0, z0)), np.array((0, 0, 1.0)))]), lo, hi, "ms_look_room") for c in later]
                room = pl._join(room, "ms_look_room")
                ms._fast_bool(o, room, "INTERSECT")
                ms._remove(room)
            bits = pl._bits(o, 100 * SHIM_LEAST * T) if len(o.data.polygons) else (ms._remove(o) or [])
            for b in bits[1:]:
                ms._remove(b)
            if not bits:
                continue
            o = bits[0]
            tree = moldbox._tree(*ms._world_tris(o))
            on = lambda at: tree.find_nearest(Vector(np.array(at) + n * min(1.0, T / 2)))[3] is not None and pl._inside(tree, np.array(at) + n * min(1.0, T / 2))  # noqa: B023, E731
            for r in P["keys"]:
                if (r["male"], r["female"]) == (face["later"], face["earlier"]) and _on(r, face) and on(r["at"]):
                    s = pl.key_solid(r, sink=min(1.5, T / 2))
                    if r["kind"] == "ridge":
                        ms._fast_bool(s, edge, "INTERSECT")
                    pl._bool(o, s, "UNION")
                    ms._remove(s)
            for r in P["bolts"]:
                if (r["male"], r["female"]) == (face["later"], face["earlier"]) and _on(r, face) and on(r["at"]):
                    s = moldbox._cone(np.array(r["at"]) + n * 1.0, -n, POINT_R + 1.0, 0.4, POINT_H + 1.0, 24, "ms_look_point")
                    pl._bool(o, s, "UNION")
                    ms._remove(s)
            out.append((o, q))
        ms._remove(plate)
    return out


def _sound(obj):
    """One clean closed solid for a slicer. Where two cuts meet in a point, a hair of an edge can be left that four faces share: it is closed up."""
    ins._tidy(obj)
    for near in (0.02, 0.06):
        if not ms._welded_open_edges(obj.data):
            return
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=near)
        bmesh.ops.dissolve_degenerate(bm, edges=bm.edges[:], dist=1e-3)
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        if all(e.is_manifold for e in bm.edges):
            bm.to_mesh(obj.data)
        bm.free()
    if not ms._welded_open_edges(obj.data):
        return
    # still two walls touching along an edge: the few faces round it are taken out, and the holes closed over
    v0, bm = ms._volume(obj), bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-4)
    for _ in range(4):
        bad = {v for e in bm.edges if not e.is_manifold for v in e.verts}
        if not bad:
            break
        bmesh.ops.delete(bm, geom=list(bad), context="VERTS")
        ms._loose_geometry(bm)
        ms.fill_holes(bm)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
    if all(e.is_manifold for e in bm.edges):
        bm.normal_update()
        was = obj.data.copy()
        bm.to_mesh(obj.data)
        if ms._welded_open_edges(obj.data) or abs(ms._volume(obj) - v0) > 0.001 * v0:
            obj.data = was
    bm.free()


def _on(r, face):
    """Whether a key or a bolt is on this face."""
    n = face["n"]
    return abs(float(np.array(r["n"]) @ n)) > 0.99999 and abs(float(ms.past_cut([r["at"]], np.array(face["M"].F.translation), n)[0])) < 0.02


def build(outer, P, plates=(), progress=None):
    """The solids, in the scan's own coordinates. outer: the skin the plan was
    made for, or a lighter copy of it. plates: the printed flange's plates as
    solids, for a skin in two halves. Returns (shims, shells, report): what to
    print, and the shell's pieces with what shows where one catches."""
    say = progress or (lambda t: None)
    t = P["t"]
    mine = _shell(outer, P, say)
    lo, hi = P["lo"] - (20, 20, 20), P["hi"] + 20
    rep = {"notes": fill_note(P) + list(P["notes"])}
    say("Setting the keys and the bolt holes")
    edge = None
    if any(q["kind"] == "ridge" for q in P["keys"]):
        edge = _edge(outer, P, 0.1)  # a hair short of the flange, so no two faces lie in one another
    held = []
    for q in P["keys"]:
        at, n = np.array(q["at"]), np.array(q["n"])
        a, b = pl._holds(mine[q["female"]], at - n * min(1.0, t / 3)), pl._holds(mine[q["male"]], at + n * min(1.0, t / 3))
        if a is not None and b is not None:
            held.append((q, a, b))
    tree = moldbox._tree(*ms._world_tris(outer))
    for q, a, _ in held:  # first what stands out behind the keys, all of it, or it would fill the next key's hollow again
        over = _boss(q, t)
        if over is None:
            continue
        room = pl._join([ms._region(pl._hs(c + [(np.array((0, 0, P["z0"])), np.array((0, 0, 1.0)))]), lo, hi, "ms_look_room") for c in P["cells"][q["female"]]], "ms_look_room")
        ms._fast_bool(over, room, "INTERSECT")
        ms._remove(room)
        if edge is not None and q["kind"] == "ridge":
            ms._fast_bool(over, edge, "INTERSECT")
        skin_near = _near(outer, tree, over)
        ms._fast_bool(over, skin_near, "DIFFERENCE")
        ms._remove(skin_near)
        for o in pl._bits(over, 1.0):
            pl._bool(a, o, "UNION")
            ms._remove(o)
    for q, a, b in held:
        s = pl.key_solid(q)
        pl._bool(a, s, "DIFFERENCE")
        if edge is not None and q["kind"] == "ridge":  # the hollow is open to the outside, the ridge ends with the flange
            ms._fast_bool(s, edge, "INTERSECT")
        pl._bool(b, s, "UNION")
        ms._remove(s)
    keys, bolts, holes = len(held), 0, {}
    for q in P["bolts"]:  # drilled at the points, once both sides are laid
        at, n = np.array(q["at"]), np.array(q["n"])
        a, b = pl._holds(mine[q["female"]], at - n * min(1.0, t / 3)), pl._holds(mine[q["male"]], at + n * min(1.0, t / 3))
        if a is None or b is None:
            continue
        r = P["L"]["hand_hole_mm"] / 2
        for o in (a, b):
            holes.setdefault(o.name, (o, []))[1].append(moldbox._cone(at - n * (t + 2), n, r, r, 2 * t + 4, 32, "ms_look_hole"))
        bolts += 1
    for o, made in holes.values():  # a piece's holes in one go: each cut goes over the whole of it
        s = pl._join(made, "ms_look_hole")
        pl._bool(o, s, "DIFFERENCE")
        ms._remove(s)
    say("Shaping the shims")
    made = _shims(outer, P, list(plates), edge, say)
    if edge is not None:
        ms._remove(edge)
    # --- what it all comes to
    shells, label, more = [], {}, len(P["specs"])
    for k in range(len(P["specs"])):
        for i, o in enumerate(mine[k]):
            no = k + 1 if i == 0 else more + 1
            more += i > 0
            label.setdefault(k, []).append(no)
            shells.append(pl._part(o, f"HAND_{no}", f"Mother mold {no}", "hand", P["pieces"][k]["pull"], P["pieces"][k]["order"], None, piece=k, number=no))
    shells.sort(key=lambda q: q["number"])
    shims = []
    for o, q in made:
        i, n = len(shims) + 1, P["faces"][q["face"]]["n"]
        R = P["faces"][q["face"]]["M"].F.to_3x3()
        shims.append(pl._part(o, f"SHIM_{i}", f"Shim {i}", "shim", n, 0, n, later=q["later"], earlier=q["earlier"], way=[[float(x) for x in R @ Vector(w)] for w in q["part"].way]))
    for q in shims + shells:
        _sound(q["obj"])
        q["obj"].name = q["obj"].data.name = q["name"]
    rep["open_parts"] = [q["label"] for q in shims + shells if ms.mend_closed(q["obj"])]
    curved = [q["label"] for q in shims if any(f["M"].curve and {f["earlier"], f["later"]} == {q["earlier"], q["later"]} for f in P["faces"]) and flange.hangs(*ms._world_tris(q["obj"]), moldbox.lay_down(q))]
    if curved:
        rep["notes"].append(f"{_list(curved, 'Shim')} {'follow' if len(curved) > 1 else 'follows'} the shape in a curve, so print {'them' if len(curved) > 1 else 'it'} with supports.")
    say("Checking the pieces against each other")
    trees = {q["name"]: moldbox._tree(*ms._world_tris(q["obj"])) for q in shells}
    trees["skin"] = moldbox._tree(*ms._world_tris(outer))
    leaves, place = {k: i for i, k in enumerate(P["off"])}, {k: i for i, k in enumerate(P["lay"])}
    tol = P["L"]["hand_catch_mm"]
    rep["stuck"], rep["held"] = [], []
    for q in shells:
        for o in ["skin"] + [o for o in shells if o["piece"] != q["piece"] and leaves[o["piece"]] > leaves[q["piece"]]]:
            if o == "skin" and P["pieces"][q["piece"]]["catch"]:
                continue  # said already, with where
            mm = _catches(q["obj"], trees[o if o == "skin" else o["name"]], [q["pull"]])
            if mm > tol:
                rep["stuck"].append({"piece": q["number"], "on": None if o == "skin" else o["number"], "mm": round(mm, 2)})
    for q in shims:
        there = ["skin"] + [o["name"] for o in shells if place[o["piece"]] <= place[q["earlier"]]]
        mm = max(_catches(q["obj"], trees[o], q["way"], 700) for o in there)
        if mm > max(tol, P["fill_mm"]):
            rep["held"].append(q["label"])
    if rep["held"]:
        rep["notes"].append(f"{_list(rep['held'], 'Shim')} {'have' if len(rep['held']) > 1 else 'has'} to be cut or broken to come off before the next piece is laid.")
    rep.update(numbers=label, pieces=len(shells), shims=[q["label"] for q in shims], shim_of={q["label"]: [q["earlier"], q["later"]] for q in shims}, keys=keys, bolts=bolts,
               key_mm=sorted({round(2 * q["r"], 1) for q in P["keys"]}), shell_mm3=round(sum(ms._volume(q["obj"]) for q in shells)))
    marks = [pl._part(pl._patch(tri), f"CATCH_{k + 1}", f"Where piece {k + 1} catches", "catch", (0, 0, 0), 0, None, piece=k) for k, tri in P["marks"].items()]
    for q in marks:
        q["obj"].name = q["obj"].data.name = q["name"]
    bpy.context.view_layer.update()
    return shims, shells + marks, rep


def _catches(obj, tree, way, most=SAMPLES):
    """How deep a solid gets into a surface on its way off: way is one direction to go on in, or a first move and then a direction."""
    co, tris = ms._world_tris(obj)
    a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
    cr = np.cross(b - a, c - a)
    ar = np.linalg.norm(cr, axis=1)
    rng = np.random.default_rng(2)
    k = rng.choice(len(tris), most, p=ar / ar.sum())
    r1, r2 = np.sqrt(rng.random(most)), rng.random(most)
    pts = a[k] * (1 - r1)[:, None] + b[k] * (r1 * (1 - r2))[:, None] + c[k] * (r1 * r2)[:, None] - cr[k] / np.maximum(ar[k], 1e-12)[:, None] * 0.05
    worst, size = 0.0, 3 * float(np.ptp(co, axis=0).max()) + 500
    legs = [(Vector((0, 0, 0)), Vector(way[-1]).normalized(), size)]
    if len(way) > 1 and Vector(way[0]).length > 1e-6:
        legs = [(Vector((0, 0, 0)), Vector(way[0]).normalized(), Vector(way[0]).length), (Vector(way[0]), legs[0][1], size)]
    for move, d, long in legs:
        for p in pts:
            q, left = Vector(p) + move, long
            for _ in range(8):
                h = tree.ray_cast(q, d, left)
                if h[0] is None:
                    break
                if h[1].dot(d) < 0:  # into it: how deep, on the way to where it comes out again or stops
                    e = tree.ray_cast(h[0] + d * 1e-3, d, left)
                    go = min(e[3] if e[0] is not None else 0.0, left - h[3])
                    worst = max(worst, max(tree.find_nearest(h[0] + d * (go * s))[3] for s in (0.2, 0.5, 0.8, 1.0)))
                left -= h[3] + 1e-3
                q = h[0] + d * 1e-3
                if left <= 0:
                    break
    return worst


# ------------------------------------------------------------ in words

def faults(P, rep=None):
    """Why this mother mold can't be used as it is, one sentence each; empty when it can."""
    out = []
    for k, q in enumerate(P["pieces"]):
        c = q["catch"]
        if c:
            area = f" over {c['cm2']:.1f} cm²" if c["cm2"] >= 0.1 else ""
            out.append(f"{'The mother mold' if len(P['pieces']) == 1 else f'Piece {k + 1}'} catches on the skin by {c['mm']:.1f} mm{area}, deepest {max(0.0, c['at'][2] - P['z0']):.0f} mm above the base.")
    for q in (rep or {}).get("stuck") or []:
        on = "the skin" if q["on"] is None else f"piece {q['on']}"
        out.append(f"Piece {q['piece']} catches on {on} by {q['mm']:.1f} mm on its way off.")
    return out


def fix(P):
    """What to do about a piece that catches."""
    return "The shell is rigid, so it would lock there. Add or move a cut, turn the piece's arrow, or fill the undercut on the original."


def off_order(P, rep):
    """The numbers of the pieces in the order they come off, those that come off together in one list."""
    by = {}
    for k, q in enumerate(P["pieces"]):
        by.setdefault(q["order"], []).extend(rep["numbers"][k])
    return [sorted(v) for _, v in sorted(by.items())]


def _which(rep, i, P):
    """The shims that stand while the i-th piece is laid."""
    return [s for s in rep["shims"] if rep["shim_of"][s][0] == P["lay"][i]]


def stages(P, rep):
    """Each piece as it is laid: [{"pieces", "shims", "bolts"}], in order. bolts: the holes marked on it."""
    return [{"pieces": rep["numbers"][k], "shims": _which(rep, i, P), "bolts": sum(1 for q in P["bolts"] if q["female"] == k)} for i, k in enumerate(P["lay"])]


def _list(a, word):
    """"shims 1 and 2", "shims 3 to 9"."""
    k = [int(x.split()[-1]) if isinstance(x, str) else x for x in a]
    row = len(k) > 2 and k == list(range(k[0], k[0] + len(k)))
    return f"{word}{'s' if len(k) > 1 else ''} {f'{k[0]} to {k[-1]}' if row else pl._names(k)}"


def fill_cm3(P):
    return max(1, round(sum(q["fill_mm3"] or 0 for q in P.get("filled") or []) / 1000))


def fill_note(P):
    """What the clay is for, or nothing."""
    q = P.get("filled")
    if not q:
        return []
    who = _list([w["piece"] for w in q], "piece")
    return [f"{who[0].upper() + who[1:]} would lock up to {max(w['depth_mm'] for w in q)} mm behind the model. Fill the undercuts there on the skin with about {fill_cm3(P)} cm³ of soft clay before the shell is laid up, "
            "and put the clay back between skin and shell for the cast. A cut nearer the undercut makes it smaller."]


def steps(P, rep):
    """The order of the work, from the cured skin to the open mother mold (judgment)."""
    st, name, out = stages(P, rep), P["name"].lower(), []
    many, two = len(P["pieces"]) > 1, bool(P["two"])
    if P.get("filled"):
        out.append(f"Fill the undercuts on the skin with soft clay, about {fill_cm3(P)} cm³, until each piece can pull straight off. Lay the {name} over the clay.")
    size = f"{P['t']:.1f}".rstrip("0").rstrip(".")
    if not many:
        return out + [f"Release the skin, and lay up the {name} over it, {size} mm thick, down to the bench. Let it set.", "Lift the mother mold straight off the skin."]
    for i, q in enumerate(st):
        who = _list(q["pieces"], "piece")
        if q["shims"]:
            out.append(f"Stand {_list(q['shims'], 'shim')} on the skin along the parting line, keys toward {who}." + (" Set them around the printed flange." if two and i == 0 else "") +
                       " Hold them with clay on the back, tape the joints, and fill the gap along the skin with clay.")
        out.append(f"Release {pl._names(['the skin'] + ['the shims with their keys'] * bool(q['shims']) + ['the flanges already laid'] * (i > 0))}. Lay up {who} over the skin and out to the edge of the flange, "
                   f"{size} mm thick. Let it set.")
        if q["shims"]:
            out.append(f"Take off {_list(q['shims'], 'shim')}." + (f" Drill {P['L']['hand_hole_mm']:g} mm through the flange at each of the {q['bolts']} dimples and plug the holes with clay." if q["bolts"] > 1 else
                       f" Drill {P['L']['hand_hole_mm']:g} mm through the flange at the dimple and plug the hole with clay." if q["bolts"] else ""))
        if i + 1 == P["second"]:
            out.append(REST if P["two"].get("pieces", 2) > 2 else SECOND)
    n = rep["bolts"]
    out.append((f"Clear the holes and drill on through the flanges behind them. Trim the edges, and bolt the pieces together with {moldbox._count(n, 'bolt')}." if n else "Trim the edges and clamp the flanges together."))
    order = off_order(P, rep)
    out.append("Take the bolts out, and " + (f"take the pieces off in this order: {', then '.join(pl._names(v) for v in order)}. Pull each one straight." if len(order) > 1 else "pull the pieces straight off the skin."))
    return out


def info(P, rep):
    """The mother mold in numbers, for the screen and the build sheet."""
    bad = faults(P, rep)
    return {"mother": P["mother"], "name": P["name"], "thickness_mm": round(P["t"], 2), "why": P["why"], "pieces": rep["pieces"], "shims": rep["shims"], "keys": rep["keys"],
            "key_mm": rep["key_mm"][-1] if rep["key_mm"] else None, "bolts": rep["bolts"], "hole_mm": P["L"]["hand_hole_mm"], "bolt_mm": round(2 * P["t"], 1), "flange_mm": P["reach"], "gap_mm": round(P["gap"], 2),
            "fill_mm": P["fill_mm"], "stages": stages(P, rep), "off": off_order(P, rep), "ready": ready(P, rep), "stop": bad + [fix(P)] * bool(bad), "notes": rep["notes"], "steps": steps(P, rep),
            "shell_mm3": rep["shell_mm3"]}
