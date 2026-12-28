"""How much room two solids share, for the tests. It counts along many lines
through both, so faces that lie exactly on each other (a key in its hollow, a
shell on its skin) do not mislead it, as they do a boolean or the nearest face."""
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def _crossings(tree, o, d, far):
    out, p = [], o.copy()
    while True:
        h = tree.ray_cast(p, d, far)
        if h[0] is None:
            return out
        s = (h[0] - o).dot(d)
        if not out or s - out[-1] > 1e-3:
            out.append(s)
        p = h[0] + d * 2e-3


def shared(a, b, lines=800, least=0.05, seed=1):
    """(mm3 both fill, how thick that gets at most, and where). a, b: (points, triangles)."""
    (ca, ta), (cb, tb) = a, b
    lo, hi = np.maximum(ca.min(0), cb.min(0)) - 1, np.minimum(ca.max(0), cb.max(0)) + 1
    if (hi <= lo).any():
        return 0.0, 0.0, None
    A, B = (BVHTree.FromPolygons(np.asarray(c).tolist(), np.asarray(t).tolist()) for c, t in ((ca, ta), (cb, tb)))
    far, rng = 3 * float(np.ptp(np.vstack([ca, cb]), axis=0).max()), np.random.default_rng(seed)
    vol, most, at = [], 0.0, None
    for ax in range(3):
        d = np.full(3, 0.0137)
        d[ax], d[(ax + 1) % 3] = 1.0, -0.0211
        d, total = Vector(d).normalized(), 0.0
        for _ in range(lines):
            o = Vector(rng.uniform(lo, hi)) - d * far / 2
            x, y = _crossings(A, o, d, far), _crossings(B, o, d, far)
            if len(x) % 2 or len(y) % 2:  # it grazed an edge
                continue
            for i in range(0, len(x), 2):
                for j in range(0, len(y), 2):
                    s, e = max(x[i], y[j]), min(x[i + 1], y[j + 1])
                    if e - s > least:
                        total += e - s
                        if e - s > most:
                            most, at = e - s, [round(float(v), 1) for v in o + d * (s + e) / 2]
        size = hi - lo
        vol.append(total / lines * size[(ax + 1) % 3] * size[(ax + 2) % 3])
    return float(np.median(vol)), most, at
