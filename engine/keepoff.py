"""Places on the model marked by hand that no seam should cross, such as a face.

The engine can tell fine detail from plain surface, but not what it shows, so the
person marks what matters. A place is one stroke on the model: discs along it,
each with its middle on the surface, the way the surface faces there, and its
radius. The surface within a disc that faces roughly the same way is marked, so
the back of an arm is not marked with its front.

Everything that looks for a cut or a seam asks now() for the marked places and
keeps CLEAR of them where it can. Where nothing is marked, now() is None and every
search is what it was. What was built or drawn by hand is never changed; it is
only said that it crosses."""
import contextlib
import math

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

CLEAR = 3.0         # mm a suggested seam stays away from a marked place. Judgment, as is what follows
CROSS_PCT = 10.0    # where none stays clear: crossing all of a place counts as this much of the surface catching, so a cut is not made much worse to cross a little less
FACING = 0.2        # the surface within a disc belongs to it when it faces its way at least this much (1: just the same way)
RINGS = 6           # how closely a disc is looked at: rings of points from its middle to its edge
MOST_PLACES, MOST_DISCS, MOST_R = 20, 400, 500.0


def clean(places):
    """The places as the screen sends them, checked: [{"id", "discs": [[x, y, z, nx, ny, nz, r], ...]}]."""
    out = []
    for q in list(places or [])[:MOST_PLACES]:
        discs = []
        for d in list(q.get("discs") or [])[:MOST_DISCS]:
            if not isinstance(d, (list, tuple)) or len(d) != 7 or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in d):
                raise RuntimeError("A marked place did not arrive whole. Remove it and mark it again.")
            if 0 < d[6] <= MOST_R and any(d[3:6]):
                discs.append([float(v) for v in d])
        if discs:
            out.append({"id": int(q.get("id") or len(out) + 1), "discs": discs})
    return out


def moved(places, M):
    """The places on a model that was turned or sized by M."""
    if not places:
        return []
    R, f, out = M.to_3x3(), M.median_scale, []
    for q in places:
        discs = []
        for d in q["discs"]:
            p, n = M @ Vector(d[:3]), (R @ Vector(d[3:6])).normalized()
            discs.append([*p, *n, d[6] * f])
        out.append(dict(q, discs=discs))
    return out


class KeepOff:
    """The marked surface of one model, as points all over it."""

    def __init__(self, co, tris, places):
        self.places, self.blocked = places, 0  # blocked: how often a cut that would have helped was left out for them
        tree = BVHTree.FromPolygons(np.asarray(co, float).tolist(), np.asarray(tris).tolist())
        self.ids, self.pts, self.gap = [], [], []
        for q in places:
            got, cell = [], max(0.5, min(d[6] for d in q["discs"]) / RINGS)
            for x, y, z, nx, ny, nz, r in q["discs"]:
                p, n = Vector((x, y, z)), Vector((nx, ny, nz)).normalized()
                u = n.orthogonal().normalized()
                v = n.cross(u)
                for k in range(RINGS + 1):
                    for a in range(max(1, 6 * k)):
                        t = 2 * math.pi * a / max(1, 6 * k)
                        hit = tree.find_nearest(p + (u * math.cos(t) + v * math.sin(t)) * (r * k / RINGS), 2 * r)
                        if hit[0] is not None and hit[1].dot(n) > FACING and (hit[0] - p).length <= r * 1.01:
                            got.append(hit[0][:])
            if got:
                got = np.array(got)
                _, first = np.unique(np.floor(got / cell).astype(int), axis=0, return_index=True)  # discs lie on top of one another along a stroke
                # the outermost ones stay in any case: they say where the place ends
                ways = np.array([(a, b, c) for a in (-1, 0, 1) for b in (-1, 0, 1) for c in (-1, 0, 1) if (a, b, c) != (0, 0, 0)], float)
                keep = np.unique(np.concatenate([first, np.argmax(got @ ways.T, 0)]))
                self.ids.append(q["id"])
                self.pts.append(got[keep])
                self.gap.append(max(d[6] for d in q["discs"]) / RINGS)

    def __bool__(self):
        return any(len(p) for p in self.pts)

    def __len__(self):
        return len(self.ids)

    def on(self, pts, nrm):
        """Which of these spots on the surface, facing nrm, are marked."""
        pts, nrm = np.asarray(pts, float), np.asarray(nrm, float)
        out = np.zeros(len(pts), bool)
        for q in self.places:
            for x, y, z, nx, ny, nz, r in q["discs"]:
                p, n = np.array((x, y, z)), np.array((nx, ny, nz))
                k = np.flatnonzero(np.abs(pts[:, 0] - x) < r)
                k = k[((pts[k] - p) ** 2).sum(1) < r * r]
                out[k[nrm[k] @ n > FACING * np.linalg.norm(n)]] = True
        return out

    def within(self, cells):
        """The same with only what lies in a piece made of these blocks of half-spaces."""
        import mold_shell as ms  # it uses this file too
        new = object.__new__(KeepOff)
        new.places, new.ids, new.gap, new.blocked = self.places, self.ids, self.gap, 0
        new.pts = [p[ms.cells_mask(p, cells)] for p in self.pts]
        return new

    def cut(self, n, ds, clear=CLEAR):
        """How badly the flat cuts at these distances along n cross the places:
        for each cut, 0 when it stays clear of all, else for each place the share
        of it on its smaller side, added up."""
        ds, out = np.atleast_1d(np.asarray(ds, float)), np.zeros(np.size(ds))
        for p in self.pts:
            if not len(p):
                continue
            s = np.sort(p @ np.asarray(n, float))
            below = np.searchsorted(s, ds) / len(s)
            near = (ds > s[0] - clear) & (ds < s[-1] + clear)
            out += np.where(near, np.maximum(np.minimum(below, 1 - below), 1e-3), 0.0)
        return out

    def beside(self, n):
        """Where flat cuts square to n run just clear of each place."""
        s = [p @ np.asarray(n, float) for p in self.pts if len(p)]
        return [float(x) for q in s for x in (q.min() - CLEAR - 0.01, q.max() + CLEAR + 0.01)]

    def share(self, side):
        """How much of the places a seam leaves on their smaller sides, in all, and which it crosses.
        side(points): how far each lies past the seam."""
        total, crossed = 0.0, []
        for i, p in zip(self.ids, self.pts):
            if len(p):
                s = side(p)
                past = float((s > 0).mean())
                if s.min() < -0.3 and s.max() > 0.3:  # less is the rounding of a seam that runs along the edge
                    total += min(past, 1 - past)
                    crossed.append(i)
        return total, crossed

    def crossed(self, point, normal, cells=None):
        """The places this cut crosses, within a piece made of these blocks (None: right through). It goes by the bend in use."""
        import mold_shell as ms
        return (self if cells is None else self.within(cells)).share(lambda p: ms.past_cut(p, point, normal))[1]

    def hit(self, line):
        """Whether a seam along these points on the surface runs over a marked place."""
        line = np.asarray(line, float).reshape(-1, 3)
        if len(line) < 1:
            return False
        a, b = line[:-1], line[1:]
        k = np.maximum(1, np.ceil(np.linalg.norm(b - a, axis=1) / 2.0).astype(int)) if len(a) else []
        fine = np.vstack([line] + [p + (q - p) * (np.arange(1, m)[:, None] / m) for p, q, m in zip(a, b, k) if m > 1])
        return any(len(p) and float(min(((fine[i:i + 500, None] - p[None]) ** 2).sum(2).min() for i in range(0, len(fine), 500))) < (CLEAR + 0.6 * g) ** 2 for p, g in zip(self.pts, self.gap))


def said(ids, all_):
    """ "the marked place", "marked place 2" or "marked places 1 and 3", for a sentence."""
    if all_ <= 1:
        return "the marked place"
    t = [str(i) for i in ids]
    return f"marked place {t[0]}" if len(t) == 1 else f"marked places {', '.join(t[:-1])} and {t[-1]}"


# ---- the places in use

provider = None  # the app's own: gives the places of the model that is loaded
_NOW = []


def now():
    """The marked places every search keeps clear of, or None where nothing is marked."""
    K = _NOW[-1] if _NOW else provider() if provider else None
    return K if K else None


@contextlib.contextmanager
def keeping(K):
    """Use these places (None: none at all), whatever the app has."""
    _NOW.append(K)
    try:
        yield K
    finally:
        _NOW.pop()
