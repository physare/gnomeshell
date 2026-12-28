"""Split a model that's too big for the printer into parts that fit, with a peg
on one side of each cut and a matching hole on the other."""
import math
import os

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

import mold_shell as ms


def _basis(n):
    n = Vector(n).normalized()
    a = Vector((1, 0, 0)) if abs(n.x) < 0.9 else Vector((0, 1, 0))
    u = n.cross(a).normalized()
    return n, u, n.cross(u)


def _section_segs(co, tris, p, n, u, v):
    """The cross-section where the plane (p, n) cuts the mesh, as 2D segments in (u, v)."""
    d = (co - np.array(p)) @ np.array(n)
    dt = d[tris]
    s = np.sign(dt)
    s[s == 0] = 1
    cross = ~((s[:, 0] == s[:, 1]) & (s[:, 1] == s[:, 2]))
    if not cross.any():
        return np.zeros((0, 2, 2))
    T, D = tris[cross], dt[cross]
    S = np.sign(D)
    S[S == 0] = 1
    # the odd one out: the vertex whose side differs from the other two
    odd = np.where(S[:, 0] == S[:, 1], 2, np.where(S[:, 0] == S[:, 2], 1, 0))
    i0 = odd
    i1, i2 = (odd + 1) % 3, (odd + 2) % 3
    r = np.arange(len(T))
    A, B, C = co[T[r, i0]], co[T[r, i1]], co[T[r, i2]]
    dA, dB, dC = D[r, i0], D[r, i1], D[r, i2]
    P1 = A + (B - A) * (dA / (dA - dB))[:, None]
    P2 = A + (C - A) * (dA / (dA - dC))[:, None]
    U, V = np.array(u), np.array(v)
    q1 = np.stack([(P1 - p) @ U, (P1 - p) @ V], 1)
    q2 = np.stack([(P2 - p) @ U, (P2 - p) @ V], 1)
    return np.stack([q1, q2], 1)


def _raster(segs, cell):
    """Inside of the section on a grid (even-odd rule). Returns grid, origin."""
    pts = segs.reshape(-1, 2)
    lo = pts.min(0) - 2 * cell
    hi = pts.max(0) + 2 * cell
    nx, ny = int((hi[0] - lo[0]) / cell) + 1, int((hi[1] - lo[1]) / cell) + 1
    g = np.zeros((ny, nx), bool)
    x1, y1, x2, y2 = segs[:, 0, 0], segs[:, 0, 1], segs[:, 1, 0], segs[:, 1, 1]
    xc = lo[0] + (np.arange(nx) + 0.5) * cell
    for j in range(ny):
        y = lo[1] + (j + 0.5) * cell
        m = (y1 > y) != (y2 > y)
        if not m.any():
            continue
        xi = np.sort(x1[m] + (y - y1[m]) * (x2[m] - x1[m]) / (y2[m] - y1[m]))
        row = np.zeros(nx, int)
        idx = np.searchsorted(xc, xi)
        np.add.at(row, np.clip(idx, 0, nx - 1), 1)
        g[j] = (np.cumsum(row) % 2) == 1
    return g, lo


def _label(g):
    """Connected parts of the grid (4-neighbour): labels (0 = outside), count."""
    edged = np.pad(np.asarray(g, bool), 1)  # an empty rim, so no neighbor is past the end
    lab, w, n = np.zeros(edged.size, int), edged.shape[1], 0
    free = bytearray(edged.tobytes())
    for first in np.flatnonzero(edged).tolist():
        if not free[first]:
            continue
        n += 1
        free[first], part = 0, [first]
        for k in part:  # grows while it is gone through
            for q in (k + 1, k - 1, k + w, k - w):
                if free[q]:
                    free[q] = 0
                    part.append(q)
        lab[part] = n
    return lab.reshape(edged.shape)[1:-1, 1:-1], n


def _depth(g, cell):
    """Distance from each inside cell to the nearest outside one (mm), chamfer 3-4."""
    INF = 10 ** 9
    H, W = g.shape
    d = np.where(g, INF, 0).astype(np.int64)
    for j in range(H):  # forward
        row = d[j]
        if j:
            up = d[j - 1]
            row = np.minimum(row, up + 3)
            row[1:] = np.minimum(row[1:], up[:-1] + 4)
            row[:-1] = np.minimum(row[:-1], up[1:] + 4)
        for i in range(1, W):
            if row[i] > row[i - 1] + 3:
                row[i] = row[i - 1] + 3
        d[j] = row
    for j in range(H - 1, -1, -1):  # backward
        row = d[j]
        if j < H - 1:
            dn = d[j + 1]
            row = np.minimum(row, dn + 3)
            row[1:] = np.minimum(row[1:], dn[:-1] + 4)
            row[:-1] = np.minimum(row[:-1], dn[1:] + 4)
        for i in range(W - 2, -1, -1):
            if row[i] > row[i + 1] + 3:
                row[i] = row[i + 1] + 3
        d[j] = row
    return d / 3.0 * cell


def section_info(co, tris, p, n, cell=None):
    """What the cut would leave: area, the separate islands, and each island's
    deepest point (room for a peg)."""
    n, u, v = _basis(n)
    p = np.array(p, float)
    segs = _section_segs(co, tris, p, n, u, v)
    if not len(segs):
        return {"area": 0.0, "islands": []}
    span = float(np.ptp(segs.reshape(-1, 2), axis=0).max())
    cell = cell or max(0.5, span / 160.0)
    g, lo = _raster(segs, cell)
    lab, k = _label(g)
    dep = _depth(g, cell)
    isl = []
    for c in range(1, k + 1):
        m = lab == c
        area = float(m.sum()) * cell * cell
        if area < 4 * cell * cell:
            continue
        dd = np.where(m, dep, 0)
        j, i = np.unravel_index(int(np.argmax(dd)), dd.shape)
        isl.append({"area": area, "depth": float(dd[j, i]), "mask": m, "dep": dd,
                    "at": (j, i)})
    return {"area": float(g.sum()) * cell * cell, "islands": isl, "cell": cell, "lo": lo,
            "u": u, "v": v, "n": n, "p": p}


def _to_world(info, j, i):
    lo, cell = info["lo"], info["cell"]
    x, y = lo[0] + (i + 0.5) * cell, lo[1] + (j + 0.5) * cell
    return Vector(info["p"]) + info["u"] * x + info["v"] * y


def peg_spots(info, peg_d, most=3):
    """Where to put pegs on a cut: the deepest point of each island big enough
    for one, and a second (or third) on a big island, well apart."""
    need = peg_d / 2 + 2.0  # at least 2 mm of wall round the hole
    spots = []
    cell = info.get("cell", 1.0)
    for isl in info["islands"]:
        if isl["depth"] < need:
            continue
        dd = isl["dep"].copy()
        got = []
        for _ in range(most):
            j, i = np.unravel_index(int(np.argmax(dd)), dd.shape)
            if dd[j, i] < need:
                break
            got.append((j, i))
            # keep the next one well apart: 3 peg widths, or more on a big cut
            R = max(3 * peg_d, 0.3 * math.sqrt(isl["area"])) / cell
            jj, ii = np.ogrid[:dd.shape[0], :dd.shape[1]]
            dd[(jj - j) ** 2 + (ii - i) ** 2 < R * R] = 0
            if isl["area"] < (6 * peg_d) ** 2:
                break  # a small island needs just one
        spots += [_to_world(info, j, i) for j, i in got]
    return spots


def fits(dims, vol):
    """Does a part this size (x, y, z) fit the printer (W, D, H), turned about
    the vertical if that helps? Returns (fits, how many mm too big at worst)."""
    W, D, H = vol
    x, y, z = dims
    over = max(0.0, z - H)
    flat = min(max(0.0, x - W) + max(0.0, y - D), max(0.0, y - W) + max(0.0, x - D))
    return over == 0 and flat == 0, round(over + flat, 1)


def _footprint(co, angle_steps=18, vol=None):
    """Smallest x, y extent of the points turned about the vertical (0-90°).
    Given the printer, a turn that fits its bed wins over a smaller one that
    doesn't (a long thin part fits along the bed, not across its corner)."""
    best = fit = None
    for k in range(angle_steps + 1):
        a = math.radians(90.0 * k / angle_steps)
        c, s = math.cos(a), math.sin(a)
        x = co[:, 0] * c - co[:, 1] * s
        y = co[:, 0] * s + co[:, 1] * c
        e = (float(np.ptp(x)), float(np.ptp(y)))
        if best is None or e[0] * e[1] < best[0] * best[1]:
            best = e
        if vol is not None and fits(e + (0.0,), (vol[0], vol[1], 1e9))[0] and (fit is None or e[0] * e[1] < fit[0] * fit[1]):
            fit = e
    return fit or best


def edge_points(co, tris):
    """The mesh's points and more along its long edges, so what lies between two
    cuts has a size even where the model has no points of its own (a plain post
    has them only at its two ends)."""
    co, tris = np.asarray(co, float), np.asarray(tris)
    if not len(tris):
        return co
    step = max(1.5, float(np.ptp(co, axis=0).max()) / 300.0)
    e = np.unique(np.sort(np.vstack([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]), axis=1), axis=0)
    n = np.ceil(np.linalg.norm(co[e[:, 0]] - co[e[:, 1]], axis=1) / step).astype(int)
    e, n = e[n > 1], n[n > 1]
    if not len(e):
        return co
    k = np.repeat(np.arange(len(e)), n - 1)
    t = (np.arange(len(k)) - np.repeat(np.cumsum(n - 1) - (n - 1), n - 1) + 1) / n[k]
    a, b = co[e[k, 0]], co[e[k, 1]]
    return np.vstack([co, a + (b - a) * t[:, None]])


def _is_shape(c):
    """A cut drawn on the view (free line, box or ellipse): everything inside
    the outline, straight through the model the way the view looked, is cut out."""
    return c.get("kind") == "shape"


def _is_level(c):
    return not _is_shape(c) and abs(float(c["normal"][2])) > 0.9


def _shape2d(c):
    """A drawn cut's outline in its own plane: (look direction, u, v, origin, 2D points)."""
    n, u, v = _basis(c["normal"])
    p0 = np.array(c["point"], float)
    P = np.array(c["pts"], float) - p0
    return n, u, v, p0, np.stack([P @ np.array(u), P @ np.array(v)], 1)


def _pip(xy, poly):
    """Which 2D points are inside the polygon (even-odd rule)."""
    x, y = xy[:, 0], xy[:, 1]
    inside = np.zeros(len(xy), bool)
    j = len(poly) - 1
    with np.errstate(divide="ignore", invalid="ignore"):
        for i in range(len(poly)):
            (xi, yi), (xj, yj) = poly[i], poly[j]
            inside ^= ((yi > y) != (yj > y)) & (x < (xj - xi) * (y - yi) / (yj - yi) + xi)
            j = i
    return inside


def in_shape(c, pts):
    """Which points are inside a drawn cut (looking along its direction)."""
    n, u, v, p0, poly = _shape2d(c)
    d = np.asarray(pts, float) - p0
    return _pip(np.stack([d @ np.array(u), d @ np.array(v)], 1), poly)


def _prism(c, size):
    """The drawn outline pushed straight through, both ways, as a closed solid."""
    n, u, v, p0, poly = _shape2d(c)
    bm = bmesh.new()
    lo = [bm.verts.new(Vector(p0) + u * float(x) + v * float(y) - n * size) for x, y in poly]
    hi = [bm.verts.new(Vector(p0) + u * float(x) + v * float(y) + n * size) for x, y in poly]
    k = len(poly)
    bm.faces.new(lo)
    bm.faces.new(list(reversed(hi)))
    for i in range(k):
        j = (i + 1) % k
        bm.faces.new((lo[i], lo[j], hi[j], hi[i]))
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return ms._new_obj("ms_tmp_prism", bm)


def _shape_spots(co, tris, c, peg_d, most=3, step=1.5):
    """Where pegs go on a drawn cut's wall, each with the way it points (out of
    the outline). A spot needs solid model round it: peg_d/2 + 2 mm each way
    along the look direction and along the outline."""
    n, u, v, p0, poly = _shape2d(c)
    r = peg_d / 2
    need = r + 2.0
    tree = BVHTree.FromPolygons([tuple(x) for x in co], [tuple(t) for t in tris])
    R = float(np.ptp(co, axis=0).max()) * 2 + 10
    # outward side: the outline's turn (anticlockwise or not)
    area = 0.5 * float(np.sum(poly[:, 0] * np.roll(poly[:, 1], -1) - np.roll(poly[:, 0], -1) * poly[:, 1]))
    ccw = area > 0
    edges = np.roll(poly, -1, axis=0) - poly
    L = np.linalg.norm(edges, axis=1)
    total = float(L.sum())
    if total < 1:
        return []
    cum = np.concatenate([[0.0], np.cumsum(L)])
    samples = []
    for k in range(int(total / step)):
        sdist = k * step
        e = min(int(np.searchsorted(cum, sdist, side="right")) - 1, len(L) - 1)
        if L[e] < 1e-9:
            continue
        t = edges[e] / L[e]
        q = poly[e] + t * (sdist - cum[e])
        m2 = np.array([t[1], -t[0]]) if ccw else np.array([-t[1], t[0]])
        Q = Vector(p0) + u * float(q[0]) + v * float(q[1])
        # solid stretches along the look direction through this point of the outline
        hits, o, gone = [], Q - n * R, 0.0
        for _ in range(64):
            h = tree.ray_cast(o, n, 2 * R - gone + 1)
            if h[0] is None:
                break
            gone += (h[0] - o).length
            hits.append(gone - R)
            o = h[0] + n * 0.01
            gone += 0.01
        segs = [(hits[i], hits[i + 1]) for i in range(0, len(hits) - 1, 2)]
        samples.append((sdist, Q, Vector((u * float(m2[0]) + v * float(m2[1])).normalized()), segs))
    if not samples:
        return []
    N = len(samples)
    reach = int(math.ceil(need / step))
    cands = []
    for i, (sd, Q, m, segs) in enumerate(samples):
        for a, b in segs:
            if b - a < 2 * need:
                continue
            mid = (a + b) / 2
            ok = True
            for d in range(1, reach + 1):
                for j in ((i + d) % N, (i - d) % N):
                    if not any(a2 <= mid - need and b2 >= mid + need for a2, b2 in samples[j][3]):
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                cands.append((min(mid - a, b - mid), Q + n * mid, m))
    cands.sort(key=lambda x: -x[0])
    apart = max(3 * peg_d, total / 6)
    got = []
    for sc, P, m in cands:
        if all((P - g[0]).length >= apart for g in got):
            got.append((P, m))
            if len(got) >= most:
                break
    return got


def _levels(cuts):
    """Heights of the level cuts, lowest first. They split the model into
    bands: band 0 below the lowest, then up."""
    return np.array(sorted(float(c["point"][2]) for c in cuts if _is_level(c)))


def _band(z, levels):
    """Which band points at these heights are in (most of them)."""
    if not len(levels) or not len(z):
        return 0
    return int(np.median(np.searchsorted(levels, z, side="right")))


def _order(cuts):
    """Level cuts first (they go right through), then the upright ones, which
    may only cut one band."""
    return sorted(range(len(cuts)), key=lambda k: 2 if _is_shape(cuts[k]) else 0 if _is_level(cuts[k]) else 1)


def _applies(c, pts, levels, cuts):
    """Does this cut go through the part with these points? A level cut goes
    through everything. An upright one can be kept to one band ("band") and
    to one side of other upright cuts ("within": [[cut index, +1 or -1]])."""
    if _is_shape(c) or _is_level(c) or not len(pts):
        return True
    b = c.get("band")
    if b is not None and len(levels) and _band(pts[:, 2], levels) != int(b):
        return False
    for k, s in c.get("within") or []:
        k = int(k)
        if not 0 <= k < len(cuts):
            continue
        o = cuts[k]
        side = float(np.median((pts - np.array(o["point"], float)) @ np.array(o["normal"], float))) >= 0
        if side != (float(s) > 0):
            return False
    return True


def part_sizes(co, cuts, vol=None, peg_out=0.0):
    """Rough size of each part the cuts make (by sorting points into them).
    peg_out: how far the pegs stand out of a cut; they count, since the part
    prints with them on."""
    groups = [(np.ones(len(co), bool), [])]  # the part's points, and the ends of its pegs
    levels = _levels(cuts)
    for k in _order(cuts):
        c = cuts[k]
        p, n = np.array(c["point"], float), np.array(c["normal"], float)
        n = n / (np.linalg.norm(n) or 1.0)
        d = (co - p) @ n
        side = in_shape(c, co) if _is_shape(c) else d >= 0
        new = []
        for g, pegs in groups:
            if not _applies(c, co[g], levels, cuts):
                new.append((g, pegs))  # an upright cut kept to another part
                continue
            two = [g & s for s in (side, ~side)]
            for m, up in zip(two, (True, False)):
                if m.sum() <= 10:
                    continue
                if _is_shape(c):
                    new.append((m, pegs))
                    continue
                got = [q for q in pegs if ((q - p) @ n >= 0) == up]
                if not up and peg_out > 0 and two[0].sum() > 10:  # the peg is on the - side, in the middle of the cut
                    dm = d[m]
                    mid = co[m][dm >= dm.max() - 1.0].mean(0)
                    got.append(mid + n * (peg_out - (mid - p) @ n))
                new.append((m, got))
        groups = new
    out = []
    for m, pegs in groups:
        pts = co[m]
        flat = pts[::max(1, len(pts) // 20000)]
        if pegs:
            pts, flat = np.vstack([pts, pegs]), np.vstack([flat, pegs])
        fx, fy = _footprint(flat, vol=vol)
        out.append({"dims": [round(fx, 1), round(fy, 1), round(float(np.ptp(pts[:, 2])), 1)],
                    "z": [round(float(pts[:, 2].min()), 1), round(float(pts[:, 2].max()), 1)],
                    "x0": float(pts[:, 0].min())})
    out.sort(key=lambda o: (round(o["z"][0] / 5), o.pop("x0")))  # bottom part first, like the saved files
    return out


def suggest(obj, vol, peg_d=8.0, margin=4.0, peg_out=0.0):
    """Cuts so every part fits the printer, the pegs that stand peg_out proud
    of a cut included: level cuts for height (each placed,
    within what still fits, where the cut is one solid island with room for a
    peg), then upright cuts if a part is still too wide."""
    W, D, H = [float(x) for x in vol]
    co, tris = ms.outside(obj)
    tris = np.asarray(tris)
    z0, z1 = float(co[:, 2].min()), float(co[:, 2].max())
    tall = z1 - z0
    margin = min(max(margin, peg_out + 1.0), 0.5 * min(W, D, H))
    room = H - margin
    cuts = []
    if tall > H:
        k = int(math.ceil(tall / room))
        prev = z0
        for c in range(1, k):
            lo = max(prev + 10.0, z1 - (k - c) * room)
            hi = min(prev + room, z1 - 10.0)
            if hi < lo:
                lo = hi = (lo + hi) / 2
            mid = z0 + tall * c / k
            best, bz = None, (lo + hi) / 2
            steps = max(1, int((hi - lo) / 2.0))
            for t in range(steps + 1):
                z = lo + (hi - lo) * t / steps
                info = section_info(co, tris, (0, 0, z), (0, 0, 1))
                isl = info["islands"]
                if not isl:
                    continue
                pegs_ok = all(i["depth"] >= peg_d / 2 + 2 for i in isl)
                score = (-len(isl) * 10 + (5 if pegs_ok else 0) + min(i["depth"] for i in isl) / max(peg_d, 1)
                         - abs(z - mid) / max(room, 1) * 2)
                if best is None or score > best:
                    best, bz = score, z
            cuts.append({"point": [0.0, 0.0, round(bz, 1)], "normal": [0.0, 0.0, 1.0], "kind": "level"})
            prev = bz
    # a band still too wide: upright cuts through that band only, so a part
    # that already fits isn't cut up for nothing
    levels = [c["point"][2] for c in cuts]
    edges = [-1e9] + levels + [1e9]
    pts = edge_points(co, tris)
    cz = pts[:, 2]
    tz = co[tris][:, :, 2].mean(1)
    for b in range(len(edges) - 1):
        m = (cz >= edges[b]) & (cz < edges[b + 1])
        if m.sum() < 10:
            continue
        sel = (tz >= edges[b]) & (tz < edges[b + 1])
        band = b if levels else None
        first = _axis_cuts(pts[m], co, tris[sel], W, D, margin, peg_d, band, None, len(cuts), max(W, D))
        cuts += first
        # a part along the first cuts still too big: cut that part only, the other way
        if first:
            axis = 0 if first[0]["kind"] == "x" else 1
            at = [-1e9] + [c["point"][axis] for c in first] + [1e9]
            idx = list(range(len(cuts) - len(first), len(cuts)))
            for j in range(len(at) - 1):
                inp = m & (pts[:, axis] >= at[j]) & (pts[:, axis] < at[j + 1])
                tc = co[tris][:, :, axis].mean(1)
                within = ([[idx[j - 1], 1]] if j > 0 else []) + ([[idx[j], -1]] if j < len(idx) else [])
                cuts += _axis_cuts(pts[inp], co, tris[sel & (tc >= at[j]) & (tc < at[j + 1])], W, D, margin, peg_d, band,
                                   within, len(cuts), min(W, D), axis=1 - axis)
        else:
            cuts += _axis_cuts(pts[m], co, tris[sel], W, D, margin, peg_d, band, None, len(cuts), min(W, D), short=True)
    return cuts


def _axis_cuts(pts, co, tris, W, D, margin, peg_d, band, within, base, lim, axis=None, short=False):
    """Upright cuts along one axis so these points fit: each placed (within
    what still fits) where the cut is solid with room for pegs, and never so
    near the edge or another cut that it leaves a thin sliver."""
    out = []
    if len(pts) < 10:
        return out
    fx, fy = _footprint(pts[::max(1, len(pts) // 20000)], vol=(W, D))
    if fits((fx, fy, 0), (W, D, 1e9))[0]:
        return out
    ext = np.ptp(pts[:, :2], axis=0)
    if axis is None:
        axis = 0 if ext[0] >= ext[1] else 1
        if short:  # the long side fits: cut across the short one
            axis = 1 - axis
    for _ in (0,):
        e = float(ext[axis])
        if e <= lim:
            return out
        room = lim - margin
        k = int(math.ceil(e / room))
        a0, a1 = float(pts[:, axis].min()), float(pts[:, axis].max())
        least = max(15.0, 0.4 * e / k)  # no part thinner than this
        prev, at = a0, []
        for c in range(1, k):
            lo = max(prev + least, a1 - (k - c) * room)
            hi = min(prev + room, a1 - (k - c) * least)
            if hi < lo:
                lo = hi = (lo + hi) / 2
            mid = a0 + e * c / k
            nn = [0.0, 0.0, 0.0]
            nn[axis] = 1.0
            best, bx = None, mid if lo <= mid <= hi else (lo + hi) / 2
            steps = min(60, max(1, int((hi - lo) / 2.0)))
            for t in range(steps + 1):
                x = lo + (hi - lo) * t / steps
                pt = [0.0, 0.0, 0.0]
                pt[axis] = x
                isl = section_info(co, tris, pt, nn)["islands"] if len(tris) else []
                if not isl:
                    continue
                pegs_ok = all(i["depth"] >= peg_d / 2 + 2 for i in isl)
                score = (-len(isl) * 10 + (5 if pegs_ok else 0) + min(i["depth"] for i in isl) / max(peg_d, 1)
                         - abs(x - mid) / max(room, 1) * 2)
                if best is None or score > best:
                    best, bx = score, x
            pt = [0.0, 0.0, 0.0]
            pt[axis] = round(bx, 1)
            cut = {"point": pt, "normal": nn, "kind": "x" if axis == 0 else "y"}
            if band is not None:
                cut["band"] = band
            if within:
                cut["within"] = within
            out.append(cut)
            at.append(bx)
            prev = bx
    return out


PEG_STYLES = ("round", "square", "dowel")


def _peg_tool(spots, n, r, length, name, style="round"):
    """Cylinders (or, style "square", square keys r either side of the
    middle) along n, one centred on each spot."""
    bm = bmesh.new()
    for q in spots:
        if style == "square":
            rot = Vector((0, 0, 1)).rotation_difference(Vector(n)).to_matrix().to_4x4()
            mat = Matrix.Translation(Vector(q)) @ rot @ Matrix.Diagonal((2 * r, 2 * r, length, 1.0))
            bmesh.ops.create_cube(bm, size=1.0, matrix=mat)
        else:
            ms._cylinder(bm, q, n, r, length)
    return ms._new_obj(name, bm)


def _add_pegs(part, up, spots, n, peg_len, r, clear, style="round", pins=None):
    """Pegs on part (the - side of the cut) at these spots, holes to match in up
    (the + side). How many went on, or None when the walls are too thin.
    style "square" puts on square keys, which can't turn in their holes.
    style "dowel" drills a hole into both sides instead, for a separate
    dowel pin; each pin (spot, direction, length) is added to pins."""
    L = peg_len
    for side, sgn in ((up, 1), (part, -1)):
        sco, stris = ms._world_tris(side)
        tree = BVHTree.FromPolygons([tuple(x) for x in sco], [tuple(t) for t in stris])
        for q in spots:
            h = tree.ray_cast(q + n * sgn * 0.05, n * sgn, 1e5)
            if h[0] is not None:
                L = min(L, (h[0] - q).length - 2.0)  # not out through the far side
    L = max(0.0, L)
    if L < 3.0:
        return None
    if style == "dowel":
        # half the pin in each side: a hole L + 0.25 deep either way of the cut
        hole = _peg_tool(spots, n, r + clear, 2 * L + 0.5, "ms_tmp_holes")
        ms._fast_bool(up, hole, "DIFFERENCE")
        ms._fast_bool(part, hole, "DIFFERENCE")
        ms._remove(hole)
        if pins is not None:
            pins += [([float(x) for x in q], [float(x) for x in n], 2 * L) for q in spots]
        return len(spots)
    peg = _peg_tool([q + n * (L / 2 - 1.0) for q in spots], n, r, L + 2.0, "ms_tmp_pegs", style)
    ms._fast_union(part, peg)
    ms._remove(peg)
    hole = _peg_tool([q + n * (L / 2 + 0.25) for q in spots], n, r + clear, L + 0.5 + 0.01, "ms_tmp_holes", style)
    ms._fast_bool(up, hole, "DIFFERENCE")
    ms._remove(hole)
    return len(spots)


def pin_meshes(pins, r, laid_out=False, gap=4.0):
    """The dowel pins as one mesh (points, triangles): where they go in the
    model, or (laid_out) standing up in a row, ready to print."""
    if not pins:
        return None
    bm = bmesh.new()
    for k, (q, n, length) in enumerate(pins):
        if laid_out:
            ms._cylinder(bm, Vector((k * (2 * r + gap), 0.0, length / 2)), Vector((0, 0, 1)), r, length)
        else:
            ms._cylinder(bm, Vector(q), Vector(n).normalized(), r, length)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    co = np.array([v.co[:] for v in bm.verts], float)
    tris = np.array([[v.index for v in f.verts] for f in bm.faces], np.int64)
    bm.free()
    return co, tris


def split(obj, cuts, peg_d=8.0, peg_len=10.0, clear=0.2, report=None, progress=None, pegs_on=True,
          peg_count=1, peg_style="round"):
    """The parts, each a new object. Each cut: the piece on the + side of the
    plane gets the holes, the - side keeps a peg sticking out into them.
    peg_count: up to this many pegs on each separate bit of a cut (well
    apart, on a bit big enough). peg_style: see _add_pegs; dowel pins go in
    report["pins"]."""
    report = report if report is not None else {}
    peg_count = max(1, min(3, int(peg_count)))
    pins = report.setdefault("pins", [])
    me = obj.data.copy()
    me.transform(obj.matrix_world)
    parts = [ms._new_obj("ms_part", me)]
    co_all, _ = ms._world_tris(parts[0])
    size = float(np.ptp(co_all, axis=0).max()) * 4 + 100
    pegs = 0
    r = peg_d / 2
    levels = _levels(cuts)
    for step, k in enumerate(_order(cuts)):
        c = cuts[k]
        if progress:
            progress(f"Cutting {step + 1} of {len(cuts)}")
        p, n = Vector(c["point"]), Vector(c["normal"]).normalized()
        nxt = []
        if _is_shape(c):
            for part in parts:
                co, tris = ms._world_tris(part)
                inn = in_shape(c, co)
                if inn.all() or not inn.any():
                    nxt.append(part)  # this drawn cut misses this part
                    continue
                spots = _shape_spots(co, tris, c, peg_d, most=peg_count) if pegs_on else []
                pr = _prism(c, size)
                inside = part.copy()
                inside.data = part.data.copy()
                ms._collection().objects.link(inside)
                ms._fast_bool(inside, pr, "INTERSECT")
                ms._fast_bool(part, pr, "DIFFERENCE")
                ms._remove(pr)
                if pegs_on:
                    # a peg on the part inside the outline, pointing out into a hole in the part round it
                    done = [_add_pegs(inside, part, [q], m, peg_len, r, clear, peg_style, pins) for q, m in spots]
                    if not spots:
                        report.setdefault("no_room", []).append(k + 1)
                    elif not any(done):
                        report.setdefault("too_thin", []).append(k + 1)
                    pegs += sum(x or 0 for x in done)
                for o in (inside, part):
                    if len(o.data.polygons) and ms._volume(o) > 1.0:
                        nxt.append(o)
                    else:
                        ms._remove(o)
            parts = nxt
            continue
        for part in parts:
            co, tris = ms._world_tris(part)
            d = (co - np.array(p)) @ np.array(n)
            if d.min() >= -1e-6 or d.max() <= 1e-6 or not _applies(c, co, levels, cuts):
                nxt.append(part)  # this cut misses this part
                continue
            spots = peg_spots(section_info(*ms.outside(part), p, n), peg_d, most=peg_count) if pegs_on else []
            hs = ms._halfspace(p, n, size)
            up = part.copy()
            up.data = part.data.copy()
            ms._collection().objects.link(up)
            ms._fast_bool(up, hs, "INTERSECT")
            ms._fast_bool(part, hs, "DIFFERENCE")
            ms._remove(hs)
            if not pegs_on:
                pass
            elif spots:
                got = _add_pegs(part, up, spots, n, peg_len, r, clear, peg_style, pins)
                if got is None:
                    report.setdefault("too_thin", []).append(k + 1)
                else:
                    pegs += got
            else:
                report.setdefault("no_room", []).append(k + 1)
            for o in (part, up):
                if len(o.data.polygons) and ms._volume(o) > 1.0:
                    nxt.append(o)
                else:
                    ms._remove(o)
        parts = nxt
    report["pegs"] = pegs
    return parts


# ---- shell pieces: as few parts as fit, no loose scraps ---------------------

def _signed_volume(co, tris):
    a, b, c = co[tris[:, 0]], co[tris[:, 1]], co[tris[:, 2]]
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6.0


def _caps(co, tris, planes, eps=1e-3):
    """For each plane, the triangles lying flat on it (where a cut left a face)."""
    out = []
    for p, n in planes:
        on = np.abs((co - p) @ n) < eps
        out.append(np.where(on[tris].all(1))[0])
    return out


def split_regrouped(obj, cuts, vol, peg_d=8.0, peg_len=10.0, clear=0.2, report=None, progress=None):
    """Like split, for a shell piece: a flat cut through a curved wall can leave
    several separate bits on each side, so cut into all the bits first, then
    join bits back together across the cuts wherever the joined part still
    fits the printer. That leaves as few parts as fit, each in one piece, and
    no loose scraps. Pegs go where two parts still meet, if the wall has room."""
    report = report if report is not None else {}
    W, D, H = [float(x) for x in vol]
    orig_co, orig_tris = ms.outside(obj)
    orig_tris = np.asarray(orig_tris)
    if os.environ.get("GS_DEBUG_SPLIT"):
        ms._write_stl(os.path.join(os.environ["GS_DEBUG_SPLIT"], obj.name + ".stl"), orig_co, orig_tris)
    planes = [(np.array(c["point"], float), np.array(c["normal"], float) / np.linalg.norm(c["normal"])) for c in cuts]
    cells = split(obj, cuts, peg_d, peg_len, clear, report={}, progress=progress, pegs_on=False)
    # every separate bit, each its own object, the mesh kept as the cut left it
    frags = []  # (points, triangles, object)
    for o in cells:
        for q in ms._split_loose(o):
            co, tris = ms._world_tris(q)
            tris = np.asarray(tris)
            if abs(_signed_volume(co, tris)) < 1.0:
                ms._remove(q)  # a paper-thin fin, nothing to print
                continue
            frags.append((co, tris, q))
    if progress:
        progress("Joining the bits that fit together")
    # which bits touch across a cut, and by how much
    from mathutils.kdtree import KDTree
    capv = []
    for i, (co, tris, _) in enumerate(frags):
        on = np.zeros(len(co), bool)
        for p, n in planes:
            on |= np.abs((co - p) @ n) < 1e-3
        capv += [(i, v) for v in co[on]]
    touch = {}
    if capv:
        kd = KDTree(len(capv))
        for j, (_, v) in enumerate(capv):
            kd.insert(Vector(v), j)
        kd.balance()
        for i, v in capv:
            for _, j, _ in kd.find_range(Vector(v), 2e-3):
                g = capv[j][0]
                if g != i:
                    key = (min(i, g), max(i, g))
                    touch[key] = touch.get(key, 0) + 1
    touch = {k: v for k, v in touch.items() if v >= 6}  # both ways round: 3 points or more
    # join the smallest bits into a neighbour first, as long as the join still fits
    groups = {i: [i] for i in range(len(frags))}
    pts = {i: f[0][::max(1, len(f[0]) // 3000)] for i, f in enumerate(frags)}
    fvol = [abs(_signed_volume(f[0], f[1])) for f in frags]
    size = dict(enumerate(fvol))
    adj = dict(touch)
    while True:
        best = None
        for (a, b), cnt in adj.items():
            q = np.vstack([pts[a], pts[b]])
            if float(np.ptp(q[:, 2])) > H:
                continue
            if not fits(_footprint(q, vol=(W, D)) + (0.0,), (W, D, 1e9))[0]:
                continue
            key = (min(size[a], size[b]), -cnt)
            if best is None or key < best[0]:
                best = (key, a, b)
        if best is None:
            break
        _, a, b = best
        groups[a] += groups.pop(b)
        q = np.vstack([pts[a], pts.pop(b)])
        pts[a] = q[::max(1, len(q) // 3000)]
        size[a] += size.pop(b)
        nadj = {}
        for (x, y), cnt in adj.items():
            x, y = (a if x == b else x), (a if y == b else y)
            if x != y:
                key = (min(x, y), max(x, y))
                nadj[key] = nadj.get(key, 0) + cnt
        adj = nadj
    if os.environ.get("GS_DEBUG_SPLIT"):
        print("[split] cuts", cuts)
        for i, (co, tris, _) in enumerate(frags):
            print("[split] bit", i, np.ptp(co, 0).round(1).tolist(), round(abs(_signed_volume(co, tris))))
        print("[split] touch", touch)
        print("[split] groups", groups)
    # build each part: its bits joined into one solid (a bit that won't join
    # cleanly is printed on its own rather than risk a broken part)
    parts = []
    for gi, members in groups.items():
        members = sorted(members, key=lambda m: -fvol[m])
        target = frags[members[0]][2]
        for m in members[1:]:
            if ms._union_ok(target, frags[m][2]):
                ms._remove(frags[m][2])
            else:
                parts.append(frags[m][2])
        parts.append(target)
    # pegs where two parts still meet across a cut
    pegs, r = 0, peg_d / 2
    for k, (p, n) in enumerate(planes):
        spots = peg_spots(section_info(orig_co, orig_tris, p, n), peg_d)
        if not spots:
            continue
        info = []
        for o in parts:
            co, tris = ms._world_tris(o)
            tris = np.asarray(tris)
            cap = _caps(co, tris, [(p, n)])[0]
            side = float(np.median((co - p) @ n)) >= 0
            info.append((BVHTree.FromPolygons([tuple(x) for x in co], [tuple(t) for t in tris[cap]]) if len(cap) else None, side))
        pairs = {}
        u = Vector(n).orthogonal().normalized()
        v = Vector(n).cross(u)
        round_ = [(u * math.cos(a) + v * math.sin(a)) * (r + clear + PEG_WALL) for a in np.arange(12) * math.pi / 6]

        def meet(q):
            """The two parts whose faces the whole peg would stand on, with a little wall round it."""
            on = lambda j: info[j][0] is not None and all(info[j][0].find_nearest(q + d, 0.1)[0] is not None for d in [Vector((0, 0, 0))] + round_)  # noqa: B023, E731
            got = [next((j for j in range(len(info)) if info[j][1] == side and on(j)), None) for side in (False, True)]  # noqa: B023
            return None if None in got else tuple(got)
        for q in spots:
            at = q
            for m, (p2, n2) in enumerate(planes):  # not across another cut: there it would run into a part that has no hole for it
                off, need = float((np.array(at) - p2) @ n2), r + clear + PEG_WALL + 0.05
                if m != k and abs(float(n @ n2)) < 0.5 and abs(off) < need:
                    way = Vector(n2) - Vector(n) * float(n @ n2)
                    at = at + way * ((need if off >= 0 else -need) - off) / way.length_squared
            for x in (at, q) if at is not q else (q,):  # moved, or where it was: another cut may not reach here
                both = meet(x)
                if both:
                    pairs.setdefault(both, []).append(x)
                    break
        for (lo, hi), qs in pairs.items():
            got = _add_pegs(parts[lo], parts[hi], qs, Vector(n), peg_len, r, clear)
            if got is None:
                report.setdefault("too_thin", []).append(k + 1)
            else:
                pegs += got
    report["pegs"] = pegs
    report["bits"] = len(frags)
    return parts


# ---- every part closed: mend it, or move the cut a little and cut again ----

PEG_WALL = 0.8  # mm of wall that has to stay round a peg's hole
NUDGES_MM = (2.0, -2.0, 4.0, -4.0, 6.0, -6.0)


def _nudged(cuts, mm):
    """The cuts, each moved mm along its own normal."""
    out = []
    for c in cuts:
        c = dict(c)
        n = np.array(c["normal"], float)
        n /= np.linalg.norm(n)
        c["point"] = [round(float(x), 2) for x in np.array(c["point"], float) + n * mm]
        if c.get("pts") is not None:
            c["pts"] = [[float(x) for x in np.array(q, float) + n * mm] for q in c["pts"]]
        out.append(c)
    return out


def split_closed(obj, cuts, vol, peg_d=8.0, peg_len=10.0, clear=0.2, report=None, progress=None, nudges=NUDGES_MM):
    """split_regrouped, checked: every part has to come out a closed solid.
    A part with small flaws is mended; if one still isn't closed (the cut
    grazed a thin bit of wall), the cuts are moved a little and the piece is
    cut again, as long as the parts still fit the printer. Keeps the first
    try where every part is closed, or else the one with the fewest open
    parts. report gets "nudged_mm" (how far the cuts moved, 0 if not) and
    "open_parts" (how many parts still aren't closed)."""
    report = report if report is not None else {}
    co = edge_points(*ms._world_tris(obj))
    co = co[::max(1, len(co) // 20000)]
    best = None
    for off in (0.0,) + tuple(nudges):
        moved = _nudged(cuts, off) if off else cuts
        if off and not all(fits(p["dims"], vol)[0] for p in part_sizes(co, moved, vol, peg_len)):
            continue  # moved this far, a part wouldn't fit the printer any more
        if off and progress:
            progress(f"A part did not come out closed; moving the cut {abs(off):g} mm and cutting again")
        rep = {}
        parts = split_regrouped(obj, moved, vol, peg_d, peg_len, clear, report=rep, progress=progress)
        bad = sum(1 for q in parts if ms.mend_closed(q))
        if best is None or bad < best[0]:
            if best is not None:
                for q in best[1]:
                    ms._remove(q)
            best = (bad, parts, rep, off)
        else:
            for q in parts:
                ms._remove(q)
        if not bad:
            break
    bad, parts, rep, off = best
    report.update(rep)
    report["nudged_mm"] = off
    report["open_parts"] = bad
    return parts


def for_printer(obj, vol, settings, progress=None, say=None):
    """A shell piece too big for the printer, cut into parts that fit and are
    pegged together: (the parts from the bottom up, split_closed's report). None:
    it fits, or no cut makes it fit. The build and the preview both go by this. The
    piece itself stays; say is told when it really has to be split."""
    co, _ = ms._world_tris(obj)
    fx, fy = _footprint(co[::max(1, len(co) // 20000)], vol=vol)
    if fits((fx, fy, float(np.ptp(co[:, 2]))), vol)[0]:
        return None
    if say:
        say()
    cuts = suggest(obj, vol, float(settings["peg_d_mm"]), peg_out=float(settings["peg_len_mm"]))
    if not cuts:
        return None
    ms.mend_closed(obj)  # a flaw in the piece would carry into every part
    rep = {}
    parts = split_closed(obj, cuts, vol, float(settings["peg_d_mm"]), float(settings["peg_len_mm"]), float(settings["peg_clear_mm"]), report=rep, progress=progress)
    size = float(np.ptp(co, axis=0).max())

    def place(q):  # their letters: from the bottom up, and at one height across and back, the same whenever it is split again
        c = ms._world_tris(q)[0]
        low, mid = float(c[:, 2].min()), (c.min(0) + c.max(0)) / 2
        return [round(float(x) / (0.05 * size)) for x in (low, mid[0], mid[1])] + [low]
    parts.sort(key=place)
    return parts, rep


# ---- a whole model (not a shell piece): keep the cuts, tidy what they leave

def _merge(objs, name="ms_part"):
    """Several objects as one (their meshes side by side, nothing joined)."""
    if len(objs) == 1:
        return objs[0]
    bm = bmesh.new()
    for o in objs:
        me = o.data.copy()
        me.transform(o.matrix_world)
        bm.from_mesh(me)
        bpy.data.meshes.remove(me)
        ms._remove(o)
    return ms._new_obj(name, bm)


def _tidy_bits(parts, cuts, vol, report, small=0.05, thin_mm=5.0):
    """A cut that only just catches a bump or the edge of a thin bit leaves a
    sliver on its own across the cut from the part it belongs with. Each such
    sliver (a separate bit that lies on a cut and is small next to the rest
    of its part, or under thin_mm thick, and small next to what it touches) is joined onto the part it touches across the cut, as long
    as that part still fits the printer. Bits that don't touch a cut are
    left alone: a model made of several overlapping shells stays as it is.
    report gets "joined" (how many slivers went back on)."""
    from mathutils.kdtree import KDTree
    planes = [(np.array(c["point"], float), np.array(c["normal"], float) / np.linalg.norm(c["normal"]))
              for c in cuts if not _is_shape(c)]
    W, D, H = [float(x) for x in vol]
    bits = []  # [part index, object, points, volume, points on a cut]
    for i, o in enumerate(parts):
        for q in ms._split_loose(o):
            co, tris = ms._world_tris(q)
            v = abs(_signed_volume(co, np.asarray(tris)))
            if v < 1.0:
                ms._remove(q)  # a paper-thin fin, nothing to print
                continue
            on = np.zeros(len(co), bool)
            for p, n in planes:
                on |= np.abs((co - p) @ n) < 1e-3
            bits.append([i, q, co, v, co[on]])
    joined = 0
    if planes and bits:
        biggest = {}
        for b in bits:
            biggest[b[0]] = max(biggest.get(b[0], 0.0), b[3])
        for b in sorted(bits, key=lambda b: b[3]):
            i, q, co, v, cap = b
            # small next to the rest of its part, or a thin scrap that is a whole part by itself
            thin = float(np.ptp(co, axis=0).min()) < thin_mm
            if b[1] is None or len(cap) < 3 or not (v < small * biggest[i] or thin):
                continue
            # the bits it touches across a cut, most touching first
            best = {}
            for j, o in enumerate(bits):
                if o is b or o[1] is None or o[0] == i or not len(o[4]):
                    continue
                kd = KDTree(len(o[4]))
                for k, x in enumerate(o[4]):
                    kd.insert(Vector(x), k)
                kd.balance()
                cnt = sum(1 for x in cap if kd.find(Vector(x))[2] < 2e-3)
                if cnt >= 3:
                    best[j] = cnt
            for j in sorted(best, key=lambda j: -best[j]):
                o = bits[j]
                if o[3] * small < v:
                    continue  # not a sliver next to this one
                allp = np.vstack([o[2], co])
                allp = allp[::max(1, len(allp) // 20000)]
                if float(np.ptp(allp[:, 2])) > H or not fits(_footprint(allp, vol=(W, D)) + (0.0,), (W, D, 1e9))[0]:
                    continue
                if ms._union_ok(o[1], q):
                    ms._remove(q)
                    o[2], o[3], o[4] = np.vstack([o[2], co]), o[3] + v, np.vstack([o[4], cap])
                    b[1] = None
                    joined += 1
                    break
    out = []
    for i in range(len(parts)):
        objs = [b[1] for b in bits if b[0] == i and b[1] is not None]
        if objs:
            out.append(_merge(objs))
    report["joined"] = report.get("joined", 0) + joined
    return out


def split_model(obj, cuts, vol, peg_d=8.0, peg_len=10.0, clear=0.2, report=None, progress=None, pegs_on=True,
                peg_count=1, peg_style="round", nudges=NUDGES_MM):
    """Split a whole model into the parts these cuts make, checked the way a
    shell piece is: slivers a cut leaves go back onto the part beside them
    (see _tidy_bits), small flaws are mended, and if a part still isn't a
    closed solid (the cut grazed a thin bit), the flat cuts are moved a
    little and the model is cut again, as long as every part still fits.
    Unlike a shell piece, parts are never joined back across a cut: the
    cuts are kept where they were put. report gets "pegs", "pins" (dowel
    pins, see _add_pegs), "no_room", "too_thin", "joined", "nudged_mm" and
    "open_parts"."""
    report = report if report is not None else {}
    co = edge_points(*ms._world_tris(obj))
    co = co[::max(1, len(co) // 20000)]
    flat = all(not _is_shape(c) for c in cuts)
    best = None
    for off in (0.0,) + (tuple(nudges) if flat else ()):
        moved = _nudged(cuts, off) if off else cuts
        if off and not all(fits(p["dims"], vol)[0] for p in part_sizes(co, moved, vol, peg_len if pegs_on and peg_style != "dowel" else 0.0)):
            continue  # moved this far, a part wouldn't fit the printer any more
        if off and progress:
            progress(f"A part did not come out closed; moving the cuts {abs(off):g} mm and cutting again")
        rep = {}
        parts = split(obj, moved, peg_d, peg_len, clear, report=rep, progress=progress, pegs_on=pegs_on,
                      peg_count=peg_count, peg_style=peg_style)
        parts = _tidy_bits(parts, moved, vol, rep)
        bad = sum(1 for q in parts if ms.mend_closed(q))
        if best is None or bad < best[0]:
            if best is not None:
                for q in best[1]:
                    ms._remove(q)
            best = (bad, parts, rep, off)
        else:
            for q in parts:
                ms._remove(q)
        if not bad:
            break
    bad, parts, rep, off = best
    report.update(rep)
    report["nudged_mm"] = off
    report["open_parts"] = bad
    return parts


# ---- before a build: cuts that only just touch a bit of the model ----------

def section_loops(co, tris, p, n):
    """The outlines where the plane (p, n) cuts the mesh: (area each one
    encloses in mm², whether it closes on itself). Quick: the triangles the plane crosses are chained by the
    mesh edges they share, so no grid is needed."""
    n = np.array(n, float)
    n /= np.linalg.norm(n)
    _, u, v = _basis(n)
    U, V = np.array(u), np.array(v)
    d = (co - p) @ n
    s = np.where(d[tris] >= 0, 1, -1)
    cross = ~((s[:, 0] == s[:, 1]) & (s[:, 1] == s[:, 2]))
    T, S = tris[cross], s[cross]
    if not len(T):
        return []
    odd = np.where(S[:, 0] == S[:, 1], 2, np.where(S[:, 0] == S[:, 2], 1, 0))
    r = np.arange(len(T))
    a, b, c = T[r, odd], T[r, (odd + 1) % 3], T[r, (odd + 2) % 3]

    def cut_at(i, j):
        t = (d[i] / (d[i] - d[j]))[:, None]
        q = co[i] + (co[j] - co[i]) * t - p
        return np.stack([q @ U, q @ V], 1)

    q1, q2 = cut_at(a, b), cut_at(a, c)
    flip = S[r, odd] < 0  # keep every segment going the same way round
    q1[flip], q2[flip] = q2[flip].copy(), q1[flip].copy()
    twice = q1[:, 0] * q2[:, 1] - q2[:, 0] * q1[:, 1]
    # chain: each segment joins the two mesh edges it crosses
    e1 = np.minimum(a, b) * len(co) + np.maximum(a, b)
    e2 = np.minimum(a, c) * len(co) + np.maximum(a, c)
    keys, inv = np.unique(np.concatenate([e1, e2]), return_inverse=True)
    parent = list(range(len(keys)))

    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    m = len(T)
    for i in range(m):
        ra, rb = root(int(inv[i])), root(int(inv[m + i]))
        if ra != rb:
            parent[ra] = rb
    lab = np.array([root(int(inv[i])) for i in range(m)])
    # an outline is closed when every mesh edge on it is crossed twice (it
    # isn't where the mesh was cut short, e.g. by a piece's other cuts)
    seen = np.bincount(inv, minlength=len(keys))
    ends = {root(k) for k in np.nonzero(seen == 1)[0]}
    out = {}
    for k, t in zip(lab, twice):
        out[k] = out.get(k, 0.0) + t
    return [(abs(x) / 2, k not in ends) for k, x in out.items()]


def graze_check(co, tris, point, normal, scope=(), near_mm=0.25, tiny_mm2=2.0, flat_mm2=25.0, room=1.0, step=0.5, look=15.0):
    """Is this cut risky? Two things make a cut come out open: running along
    a flat bit of the model (the cut and the surface nearly the same plane),
    or only just catching the tip of a bump, so the cut leaves a sliver of
    wall a hair thick. Returns None when the cut is fine, else {"why":
    "flat" or "tip", "move_mm"}: how far to move it along its normal to a
    spot clear of both, with room mm to spare (None if there's none within
    look mm). scope: the (point, normal) half-spaces of the piece the cut
    splits; only the model inside them counts."""
    n = np.array(normal, float)
    n /= np.linalg.norm(n)
    p = np.array(point, float)
    d = (co - p) @ n
    if d.min() >= 0 or d.max() <= 0:
        return None  # misses the model
    dt = d[tris]
    keep = np.abs(dt).min(1) < look + room + 1  # just the part of the model the check looks at
    cen = co[tris].mean(1)
    for sp_, sn in scope or ():
        sn = np.array(sn, float)
        keep &= (cen - np.array(sp_, float)) @ (sn / np.linalg.norm(sn)) >= -1.0
    T, dt = tris[keep], dt[keep]
    if not len(T):
        return None
    A, B, C = co[T[:, 0]], co[T[:, 1]], co[T[:, 2]]
    cr = np.cross(B - A, C - A)
    area = np.linalg.norm(cr, axis=1) / 2
    level = np.abs(cr @ n) >= 0.9986 * np.linalg.norm(cr, axis=1)  # faces within 3° of the cut
    cache = {}

    def why(off):
        k = round(off / step)
        if k not in cache:
            on = (np.abs(dt - k * step) < near_mm).all(1) & level
            if float(area[on].sum()) > flat_mm2:
                cache[k] = "flat"
            else:
                loops = section_loops(co, T, p + n * (k * step), n)
                cache[k] = "tip" if any(shut and a < tiny_mm2 for a, shut in loops) else None
        return cache[k]

    def clear(off, r):
        return all(why(off + s) is None for s in np.arange(-r, r + 1e-6, step))

    w = why(0.0)
    if w is None:
        return None
    move = None
    for k in range(1, int(look / step) + 1):
        for sgn in (1, -1):
            off = sgn * k * step
            if (d - off).min() >= 0 or (d - off).max() <= 0:
                continue
            if clear(off, room):
                move = off
                break
        if move is not None:
            break
    return {"why": w, "move_mm": move}
