"""Where the concrete goes in and where the air gets out.

The latex skin is brushed on the model, so the model's inside is the space
the concrete fills. A mold is poured upside down through the base (or right
way up through a spout on top), and air that rises into a pocket with no way
further up stays there as a bubble. This finds those pockets, suggests a
small vent spout at the top of each, suggests a pour spout when the base
can't take the pour, and checks every spout rises the right way.
"""
import math

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import mold_shell as ms


def _up(pour_from):
    """Up while pouring, in the model's coordinates (the model stands on its
    base at z = 0): upside down through the base, up is -z."""
    return np.array([0.0, 0.0, 1.0 if pour_from == "top" else -1.0])


def _grid(co, tris, cell):
    """The model's inside on a grid: inside[i, j, k] for the cell centred at
    lo + (i, j, k + 0.5) * cell. Each column is a ray straight up through the
    model; it goes in where it meets a face turned down, out where it meets
    one turned up."""
    tree = BVHTree.FromPolygons([tuple(x) for x in co], [tuple(t) for t in tris])
    lo = co.min(0) - cell * np.array([1.0173, 1.0219, 1.0137])  # off the grid a little: flat faces rarely sit on a cell centre
    hi = co.max(0) + cell
    n = np.maximum(1, np.ceil((hi - lo) / cell).astype(int))
    inside = np.zeros(n, bool)
    zc = lo[2] + (np.arange(n[2]) + 0.5) * cell
    up = Vector((0, 0, 1))
    for i in range(n[0]):
        x = lo[0] + (i + 0.5) * cell
        for j in range(n[1]):
            y = lo[1] + (j + 0.5) * cell
            o = Vector((x, y, lo[2] - 1.0))
            gone, ins, z_in = 0.0, False, None
            span = hi[2] - lo[2] + 2.0
            for _ in range(200):
                h = tree.ray_cast(o, up, span - gone)
                if h[0] is None:
                    break
                z = h[0].z
                entering = h[1].z < 0
                if entering and not ins:
                    ins, z_in = True, z
                elif not entering and ins:
                    inside[i, j] |= (zc > z_in) & (zc < z)
                    ins = False
                o = Vector((x, y, z + 1e-3))
                gone = o.z - (lo[2] - 1.0)
    return inside, lo


def _flood2d(mask, seed):
    """seed grown over mask (4-neighbour) until it stops."""
    got = seed & mask
    while True:
        g = got.copy()
        g[1:, :] |= got[:-1, :]
        g[:-1, :] |= got[1:, :]
        g[:, 1:] |= got[:, :-1]
        g[:, :-1] |= got[:, 1:]
        g &= mask
        if (g == got).all():
            return got
        got = g


def _pockets(trapped):
    """Connected bits of trapped (6-neighbour): a list of (i, j, k) arrays."""
    pts = np.argwhere(trapped)
    if not len(pts):
        return []
    index = np.full(np.array(trapped.shape) + 2, -1, np.int64)  # a rim of nothing all round
    at = tuple((pts + 1).T)
    index[at] = np.arange(len(pts))
    beside = np.stack([index[at[0] + a, at[1] + b, at[2] + c] for a, b, c in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))], 1).tolist()
    seen = [False] * len(pts)
    out = []
    for s in range(len(pts)):
        if seen[s]:
            continue
        seen[s] = True
        stack, comp = [s], [s]
        while stack:
            for b in beside[stack.pop()]:
                if b >= 0 and not seen[b]:
                    seen[b] = True
                    stack.append(b)
                    comp.append(b)
        out.append(pts[comp])
    return out


def air_traps(co, tris, spouts=(), pour_from="base", cell=None, shut=False):
    """Where air stays when the mold is filled. Returns a dict:
    pockets: [{"top": point at the top of the pocket (on the model's
    surface), "normal": the surface's outward normal there, "volume" mm³,
    "cells": the pocket's grid cells}], grid info, and the opening: how big
    the way in is (mm², the base's inside where it meets the floor when
    pouring through the base). Air escapes through the opening and through
    every spout's end. shut: the base is closed over, so only through those."""
    co = np.asarray(co, float)
    tris = np.asarray(tris)
    span = float(np.ptp(co, axis=0).max())
    cell = cell or max(1.0, span / 150.0)
    inside, lo = _grid(co, tris, cell)
    nx, ny, nz = inside.shape
    # in the pour: concrete falls toward the bench, air rises. Work in layers
    # from the top of the pour down: a cell's air gets out if it can go
    # sideways or up to an opening.
    flip = pour_from != "top"  # through the base: upside down, so the model's z=0 is the top of the pour
    layers = list(range(nz)) if flip else list(range(nz - 1, -1, -1))
    opening = np.zeros_like(inside)
    zs = [k for k in layers if inside[:, :, k].any()]
    open_area = 0.0
    if zs and pour_from != "top":
        k0 = zs[0]  # the base, where it meets the floor
        if not shut:
            opening[:, :, k0] = inside[:, :, k0]
        open_area = float(inside[:, :, k0].sum()) * cell * cell
    for s in spouts or ():
        top = np.array(s["top"], float)
        r = float(s.get("d", 6)) / 2
        d = np.array(s.get("dir") or (0, 0, 1), float)
        d /= np.linalg.norm(d) or 1.0
        # every cell inside the spout, down to where it's sunk into the model:
        # air there goes out through it
        ii = np.arange(nx)[:, None, None]
        jj = np.arange(ny)[None, :, None]
        kk = np.arange(nz)[None, None, :]
        px = lo[0] + (ii + 0.5) * cell - top[0]
        py = lo[1] + (jj + 0.5) * cell - top[1]
        pz = lo[2] + (kk + 0.5) * cell - top[2]
        along = px * d[0] + py * d[1] + pz * d[2]
        rad2 = px * px + py * py + pz * pz - along * along
        sink = max(2 * r, 5.0)
        near = (along <= 0.5 * cell) & (along >= -(float(s.get("h", 0)) + sink + cell)) & (rad2 <= (r + 0.5 * cell) ** 2)
        opening |= near & inside
    reached = np.zeros_like(inside)
    prev = None
    for k in layers:
        seed = opening[:, :, k].copy()
        if prev is not None:
            seed |= prev
        reached[:, :, k] = _flood2d(inside[:, :, k], seed)
        prev = reached[:, :, k]
    trapped = inside & ~reached
    tree = BVHTree.FromPolygons([tuple(x) for x in co], [tuple(t) for t in tris])
    pockets = []
    for cells in _pockets(trapped):
        # the top of the pocket: its highest layer in the pour
        k_top = cells[:, 2].min() if flip else cells[:, 2].max()
        top = cells[cells[:, 2] == k_top]
        # the top cell nearest the middle of the top (a ring's middle isn't in the pocket)
        mid = top.mean(0)
        c = lo + (top[int(np.argmin(((top - mid) ** 2).sum(1)))] + 0.5) * cell
        # straight up from there to the surface (the pocket's ceiling)
        up = Vector((0, 0, -1.0 if flip else 1.0))
        h = tree.ray_cast(Vector(c.tolist()), up, span)
        if h[0] is None:
            h = tree.find_nearest(Vector(c.tolist()))
        pockets.append({"top": [float(x) for x in h[0]], "normal": [float(x) for x in h[1].normalized()],
                        "volume": float(len(cells)) * cell ** 3, "cells": cells})
    pockets.sort(key=lambda p: -p["volume"])
    return {"pockets": pockets, "cell": cell, "lo": lo, "inside": inside, "trapped": trapped,
            "open_area": open_area, "layers": nz}


def trap_surface(co, tris, info, keep):
    """The model's triangles over the pockets kept (indices into info's
    pockets): a red patch to show on the model."""
    co = np.asarray(co, float)
    tris = np.asarray(tris)
    cell, lo = info["cell"], info["lo"]
    mark = np.zeros_like(info["trapped"])
    for k in keep:
        c = info["pockets"][k]["cells"]
        mark[c[:, 0], c[:, 1], c[:, 2]] = True
    if not mark.any():
        return co[:0], tris[:0]
    a, b, c3 = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
    nrm = np.cross(b - a, c3 - a)
    ln = np.linalg.norm(nrm, axis=1)
    ln[ln == 0] = 1
    nrm /= ln[:, None]
    cen = (a + b + c3) / 3
    hit = np.zeros(len(tris), bool)
    for depth in (0.5, 1.0, 1.5):  # just inside the surface
        q = np.floor((cen - nrm * depth * cell - lo) / cell).astype(int)
        ok = (q >= 0).all(1) & (q < np.array(mark.shape)).all(1)
        hit[ok] |= mark[q[ok, 0], q[ok, 1], q[ok, 2]]
    sel = tris[hit]
    used, inv = np.unique(sel, return_inverse=True)
    return co[used], inv.reshape(-1, 3)


def _in_spouts(co, spouts):
    """Which points belong to a spout already joined on (inside its cylinder)."""
    out = np.zeros(len(co), bool)
    for s in spouts or ():
        d = np.array(s["dir"], float)
        d /= np.linalg.norm(d) or 1.0
        r, h = float(s.get("d", 0)) / 2, float(s.get("h", 0))
        q = co - np.array(s["top"], float)
        along = q @ d
        rad2 = (q * q).sum(1) - along * along
        out |= (along <= 0.01) & (along >= -h - max(2 * r, 5.0)) & (rad2 <= (r + 0.01) ** 2)
    return out


def pour_level(co, spouts, pour_from="base"):
    """How high the concrete comes in the pour, as a height along up: the
    top of the model in the pour (its base, poured upside down) without its
    spouts, or the end of the highest pour spout if that's higher."""
    up = _up(pour_from)
    co = np.asarray(co, float)
    keep = ~_in_spouts(co, spouts)
    level = float((co[keep] @ up).max()) if keep.any() else float((co @ up).max())
    tops = [float(np.array(s["top"]) @ up) for s in spouts or ()
            if s.get("kind", "pour") == "pour" and np.array(s["dir"], float) @ up > 0.5]
    return max([level] + tops)


def spout_check(s, co, tris, spouts, pour_from="base", tree=None, margin=5.0):
    """Does this spout work? Its end against the pour line, whether it
    points up, and whether it runs into the model. Returns {"up": how far up
    it points (1 straight up, 0 sideways), "rises": its end is above the
    pour line, "need_h": the height that would take it margin mm above,
    "blocked": it runs into the model}."""
    up = _up(pour_from)
    d = np.array(s["dir"], float)
    d /= np.linalg.norm(d) or 1.0
    top = np.array(s["top"], float)
    h = float(s.get("h", 0))
    base = top - d * h
    level = pour_level(co, spouts, pour_from)
    upness = float(d @ up)
    # a pour spout is the way in: it sets the pour line rather than clearing it
    rises = s.get("kind", "pour") == "pour" and upness > 0.5 or float(top @ up) >= level + margin - 1e-6
    need = None if upness <= 0.05 else max(0.0, (level + margin - float(base @ up)) / upness)
    blocked = False
    if tree is not None and h > 0:
        # along its middle, stopping short of its end (a spout already on the model has a cap there)
        hit = tree.ray_cast(Vector((base + d * min(2.0, h / 2)).tolist()), Vector(d.tolist()), max(0.0, h - 4.0))
        blocked = hit[0] is not None
    return {"up": round(upness, 2), "rises": bool(rises), "need_h": None if need is None else round(need, 1),
            "blocked": bool(blocked)}


def _vent_dir(tree, p, normal, up, length):
    """The way a vent goes from p: as straight up (in the pour) as it can
    without running into the model, else out from the surface."""
    n = np.array(normal, float)
    cands = []
    for t in (0.0, 0.25, 0.5, 0.75, 1.0):
        v = up * (1 - t) + n * t
        if np.linalg.norm(v) > 1e-6:
            cands.append(v / np.linalg.norm(v))
    for d in cands:
        if d @ up < 0.2:
            continue
        hit = tree.ray_cast(Vector((p + d * 0.5).tolist()), Vector(d.tolist()), length)
        if hit[0] is None:
            return d, False
    return (n / (np.linalg.norm(n) or 1.0)), True


def suggest(co, tris, spouts=(), pour_from="base", vent_d=6.0, vent_h=20.0, vent_min_mm3=100.0,
            pour_d=20.0, pour_h=30.0, vent_rise=False, cell=None):
    """Suggested spouts: a vent at the top of each air pocket at least
    vent_min_mm3 big (pockets closer together than a few vents share one),
    and a pour spout when there's no good way in. Each suggestion is a spout
    as add_spout takes it (point on the surface, dir, d, h) with "kind"
    ("vent" or "pour"), "why", and its spout_check. Returns (suggestions,
    info from air_traps)."""
    co = np.asarray(co, float)
    tris = np.asarray(tris)
    up = _up(pour_from)
    tree = BVHTree.FromPolygons([tuple(x) for x in co], [tuple(t) for t in tris])
    out = []
    # a way in: the base when it's open wide enough, else a pour spout at the top of the pour
    have_pour = [s for s in spouts or () if s.get("kind", "pour") == "pour" and np.array(s["dir"]) @ up > 0.5]
    info = air_traps(co, tris, spouts, pour_from, cell)
    need_area = math.pi * (pour_d / 2) ** 2
    if not have_pour and (pour_from == "top" or info["open_area"] < need_area):
        hgt = co @ up
        # the middle of the very top of the pour, straight down onto the surface there
        top = co[hgt >= hgt.max() - 1.0]
        c = top.mean(0) + up * 2.0
        hit = tree.ray_cast(Vector(c.tolist()), Vector((-up).tolist()), float(np.ptp(hgt)) + 4.0)
        p = (np.array(hit[0]) if hit[0] is not None else co[int(np.argmax(hgt))]) - up * 0.3  # a hair inside, so it joins
        why = ("the base is only " + f"{info['open_area'] / 100:.1f} cm² where it meets the floor, too small to pour into"
               if pour_from != "top" else "there is no pour spout on top")
        s = {"kind": "pour", "point": p.tolist(), "dir": up.tolist(), "d": float(pour_d), "h": float(pour_h), "why": why,
             "top": (p + up * pour_h).tolist()}
        out.append(s)
        info = air_traps(co, tris, list(spouts or ()) + [s], pour_from, cell)
    level_spouts = list(spouts or ()) + [s for s in out if s["kind"] == "pour"]
    # one vent per pocket big enough, pockets near each other share it
    taken = []
    for k, pk in enumerate(info["pockets"]):
        if pk["volume"] < vent_min_mm3:
            continue
        p = np.array(pk["top"], float)
        if any(np.linalg.norm(p - q) < 3 * vent_d for q in taken):
            continue
        taken.append(p)
        d, stuck = _vent_dir(tree, p, pk["normal"], up, vent_h)
        s = {"kind": "vent", "point": (p - d * 0.3).tolist(), "dir": d.tolist(), "d": float(vent_d), "h": float(vent_h),
             "pocket": k, "volume": round(pk["volume"]),
             "why": f"about {pk['volume'] / 1000:.1f} cm³ of air gets stuck here" if pk["volume"] >= 1000
             else f"about {round(pk['volume'])} mm³ of air gets stuck here"}
        s["top"] = (np.array(s["point"]) + d * s["h"]).tolist()
        chk = spout_check(s, co, tris, level_spouts, pour_from, tree)
        if vent_rise and chk["need_h"] is not None and chk["need_h"] > s["h"]:
            s["h"] = float(min(200.0, math.ceil(chk["need_h"])))
            s["top"] = (np.array(s["point"]) + d * s["h"]).tolist()
            chk = spout_check(s, co, tris, level_spouts, pour_from, tree)
        if stuck:
            chk["blocked"] = True
        s["check"] = chk
        out.append(s)
    for s in out:
        if "check" not in s:
            s["check"] = spout_check(s, co, tris, level_spouts, pour_from, tree)
    return out, info


def cut_through_spouts(cuts, spouts, clear=3.0):
    """Shell cuts that run through a spout (the opening would be split
    between two pieces): [{"id", "spout" (index), "move_mm"}] with how far
    to move the cut along its normal to clear it."""
    out = []
    for c in cuts or ():
        n = np.array(c["normal"], float)
        n /= np.linalg.norm(n) or 1.0
        p = np.array(c["point"], float)
        for k, s in enumerate(spouts or ()):
            d = np.array(s["dir"], float)
            d /= np.linalg.norm(d) or 1.0
            top = np.array(s["top"], float)
            h, r = float(s.get("h", 0)), float(s.get("d", 0)) / 2
            mid = top - d * h / 2
            inside_scope = all((mid - np.array(sp_, float)) @ (np.array(sn, float) / np.linalg.norm(sn)) >= -r - clear
                               for sp_, sn in c.get("scope") or ())
            if not inside_scope:
                continue
            nd = float(abs(n @ d))
            reach = h / 2 * nd + r * math.sqrt(max(0.0, 1 - nd * nd)) + clear
            dist = float((mid - p) @ n)
            if abs(dist) < reach:
                # move it away on the side it's nearer to
                move = dist - reach if dist >= 0 else dist + reach
                out.append({"id": c.get("id"), "spout": k, "kind": s.get("kind", "pour"),
                            "move_mm": round(float(move), 1), "normal": n.tolist()})
    seen, uniq = set(), []
    for x in out:
        key = (x["id"], x["spout"])
        if key not in seen:
            seen.add(key)
            uniq.append(x)
    return uniq
