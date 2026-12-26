"""What the model itself says about how to mold it: size, volume, overhang
left after good cuts, how far a skin has to stretch, closed gaps, thin parts
and fine detail. The overhang, stretch, gap and air trap numbers come from the
tools that already measure them (mold_shell, seam, web, pour)."""
import math

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import mold_shell as ms
import pour
import seam
import web as gapweb

THIN_RAYS = 4000


def signature(latex_obj):
    """Tells one shape from another, so a model isn't measured twice."""
    co, tris = ms._world_tris(latex_obj)
    return [len(co), len(tris)] + [round(float(x), 2) for x in np.concatenate([np.ptp(co, axis=0), co.std(0)])] + \
        [round(ms._tri_volume(co, tris), 0)]


def _cuts(latex_obj, pieces, draft_deg):
    """The overhang left (% of the surface) with one flat cut, and with up to
    `pieces` pieces. The scene's own CUT_auto plane is left as it was."""
    import bpy
    had = bpy.data.objects.get("CUT_auto")
    if had is not None:
        had.name = "KEPT_auto"
    try:
        two = ms.suggest_cut(latex_obj, verbose=False)
        p, n = list(two["point"]), list(two["normal"])
    finally:
        ms._remove("CUT_auto")
        if had is not None:
            had.name = "CUT_auto"
    halves = [{"id": "1p", "hs": [(p, n)]}, {"id": "1n", "hs": [(p, [-x for x in n])]}]
    curve = [[2, round(float(two["overhang_pct"]), 2)]]
    if pieces > 2 and curve[0][1] > 0.2:
        more = ms.suggest_more_cuts(latex_obj, halves, 2, max_pieces=pieces, draft_deg=draft_deg, target_pct=0.2)
        k = 2 + len(more["cuts"])
        if k > 2:
            curve.append([k, min(curve[0][1], more["after_pct"])])
    return curve


def _flat_back(co, cen, nrm, area):
    """The flattest side of the model: (share of its outline that is flat,
    direction pointing out of the back, depth in front of it, width, length)."""
    best = None
    lo, hi = co.min(0), co.max(0)
    dims = hi - lo
    for ax in range(3):
        for sg in (-1.0, 1.0):
            n = np.zeros(3)
            n[ax] = sg
            edge = lo[ax] if sg < 0 else hi[ax]
            on = (nrm @ n > 0.98) & (np.abs(cen[:, ax] - edge) < 0.02 * dims[ax] + 0.2)
            facing = nrm @ n
            outline = float((area * np.clip(facing, 0, None)).sum())  # at least the outline seen from behind
            share = float(area[on].sum()) / outline if outline > 0 else 0.0
            a, b = [dims[i] for i in range(3) if i != ax]
            r = (share, dims[ax] / max(1e-6, min(a, b)), n, float(dims[ax]), float(min(a, b)), float(max(a, b)))
            # the flat side with the least depth in front of it
            if share > 0.35 and (best is None or r[1] < best[1]):
                best = r
    return best


def _thickness(co, tris, cen, nrm, area, base):
    """How thick the model is under points spread over its surface: straight in
    to the other side. Rays that leave through a side at an angle (near an
    edge) are left out."""
    tree = BVHTree.FromPolygons([tuple(v) for v in co], [tuple(t) for t in tris])
    ok = np.nonzero(~base)[0]
    if not len(ok):
        return np.zeros(0)
    rng = np.random.default_rng(0)
    pick = rng.choice(ok, THIN_RAYS, p=area[ok] / area[ok].sum())
    # a random point on each picked triangle needs its corners; the middle is near enough on a scan
    out = []
    for i in pick:
        d = Vector((-nrm[i]).tolist())
        h = tree.ray_cast(Vector(cen[i].tolist()) + d * 1e-3, d)
        if h[0] is not None and abs(h[1].normalized().dot(d)) > 0.7:
            out.append(h[3])
    return np.array(out)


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


def measure(latex_obj, settings=None, limits=None, progress=None):
    """Everything the advisor needs, in mm, mm², mm³ and % of the surface."""
    say = progress or (lambda t: None)
    s = settings or {}
    lim = lambda k, d: float((limits or {}).get(k, d))  # noqa: E731
    say("Measuring the model")
    co, tris = ms._world_tris(latex_obj)
    cen, nrm, area = ms._tri_data(co, tris)
    dims = np.ptp(co, axis=0)
    z0, H = float(co[:, 2].min()), float(dims[2])
    draft = float(s.get("draft_deg", 2.0))
    base = (nrm[:, 2] < -0.98) & (cen[:, 2] < z0 + 0.01 * H + 0.2)
    total = float(area.sum())
    lift = ms._overhang_score(cen[~base], nrm[~base], area[~base], np.array([0.0, 0.0, 1.0]), -1e9, math.sin(math.radians(draft)))
    out = {
        "dims": [round(float(x), 1) for x in dims], "size": round(float(dims.max()), 1),
        "closed": not ms._open_edges(latex_obj.data),
        "volume_mm3": ms._tri_volume(co, tris), "area_mm2": total, "skin_mm2": float(area[~base].sum()),
        "base_mm2": float(area[base].sum()), "lift_pct": round(100 * lift / total, 2),
    }
    back = _flat_back(co, cen, nrm, area)
    if back is not None:
        share, ratio, n, depth, wid, length = back
        on = (nrm @ n > 0.98) & (np.abs(cen @ n - float((co @ n).max())) < 0.02 * depth + 0.2)
        under = ms._overhang_score(cen[~on], nrm[~on], area[~on], -n, -1e9, math.sin(math.radians(draft)))
        out["back"] = {"flat": round(min(1.0, share), 2), "depth_ratio": round(float(ratio), 3), "depth": round(depth, 1), "width": round(wid, 1),
                       "length": round(length, 1), "overhang_pct": round(100 * under / total, 2), "down": bool(n[2] < -0.5)}
    say("Trying cuts for the least overhang")
    out["cuts"] = _cuts(latex_obj, int(s.get("auto_max_pieces", 6)), draft)
    say("Checking how far a skin has to stretch")
    sm = seam.suggest(latex_obj)
    # a shape that lifts straight off needs no stretch, whatever its outlines do (a relief's separate bumps)
    lifts = out["lift_pct"] < 1.0
    out["stretch"] = 1.0 if lifts else float(sm["ratio"])
    out["card"] = bool(sm["needed"]) and not lifts
    if out["card"]:
        out["wide_at"], out["narrow_at"] = round(sm["top"] - z0, 1), round(sm["narrow_at"] - z0, 1)
    say("Looking for closed gaps")
    out["gaps_cm2"] = [w["area"] for w in gapweb.find(latex_obj, progress)]
    say("Looking for thin parts")
    t = _thickness(co, tris, cen, nrm, area, base)
    thin = lim("thin_mm", 10)
    out["thin_pct"] = round(100 * float((t < thin).mean()), 1) if len(t) else 0.0
    out["thinnest"] = round(float(np.percentile(t, 1)), 1) if len(t) else None
    r = lim("detail_mm", 2)
    tight, fine = _detail(co, tris, r, z0 + 0.01 * H + 0.2)
    out["detail_pct"] = round(tight, 1)
    out["detail_seen"] = bool(fine >= 50 or tight >= lim("detail_share", 10))
    say("Finding where air gets stuck")
    _, info = pour.suggest(co, tris, (), str(s.get("pour_from", "base")), float(s.get("vent_d_mm", 6)), float(s.get("vent_h_mm", 20)),
                           float(s.get("vent_min_mm3", 100)), float(s.get("pour_d_mm", 20)), float(s.get("pour_h_mm", 30)))
    out["air_pockets"] = sum(1 for p in info["pockets"] if p["volume"] >= float(s.get("vent_min_mm3", 100)))
    return out
