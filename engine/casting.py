"""What comes out of the mold: the volume of the finished cast, without the
rubber, the mother mold, the spouts and vents, or a silicone insert.

An original has the shape of the cast itself. A scan of a finished skin is the
outside of the rubber, so the rubber's thickness comes off all round first,
except underneath, where the mold is open. That is done by looking at points
spread evenly through the model and counting the ones deeper than the rubber,
which stays right where a part is thinner than the rubber on both sides of it
(an offset from the surface area alone would take too much there)."""
import math

import numpy as np
from mathutils.bvhtree import BVHTree

import mold_shell as ms

COLUMNS = 90   # upright lines through the model, along its longer side
SAMPLES = 50000
RUBBER_MAX_MM = 30.0


def check_rubber(v):
    """The thickness typed in for a finished skin, or None for the usual one."""
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise RuntimeError("Skin thickness needs a number.") from None
    if not math.isfinite(x) or not 0 <= x <= RUBBER_MAX_MM:
        raise RuntimeError(f"Skin thickness must be from 0 to {RUBBER_MAX_MM:g} mm.")
    return round(x, 3)


def inside(spouts, rubber):
    """The spouts as the cast fills them: a scan has the rubber round them too."""
    return [dict(s, d=max(0.0, float(s["d"]) - 2 * rubber)) for s in spouts or []]


def spouts_mm3(spouts):
    """What the pour spouts and vents stand out of the model: cut off the cast."""
    return sum(math.pi / 4 * float(s["d"]) ** 2 * float(s.get("h") or 0) for s in spouts or [])


def opening(cen, nrm, z0, height):
    """The faces the model stands on: the mold's opening, where there is no rubber."""
    return (nrm[:, 2] < -0.98) & (cen[:, 2] < z0 + 0.01 * height + 0.2)


def share_inside(co, tris, rubber):
    """How much of the model lies deeper than the rubber, 0 to 1."""
    cen, nrm, _ = ms._tri_data(co, tris)
    lo, hi = co.min(0).astype(float), co.max(0).astype(float)
    kept = np.asarray(tris)[~opening(cen, nrm, lo[2], hi[2] - lo[2])]
    if not len(kept):
        return 1.0
    tree = BVHTree.FromPolygons(co.tolist(), kept.tolist())
    rng = np.random.default_rng(1)  # the same model always gives the same answer
    step = float(max(hi[0] - lo[0], hi[1] - lo[1])) / COLUMNS or 1.0
    nx, ny = (max(1, math.ceil((hi[k] - lo[k]) / step)) for k in (0, 1))
    spans = []
    for i in range(nx):
        for j in range(ny):
            x, y = lo[0] + (i + rng.random()) * step, lo[1] + (j + rng.random()) * step
            z, hits = hi[2] + 1.0, []
            while len(hits) < 200:
                at, n, _, _ = tree.ray_cast((x, y, z), (0.0, 0.0, -1.0))
                if at is None:
                    break
                if not hits or hits[-1][0] - at.z > 1e-4:
                    hits.append((at.z, n.z))
                z = at.z - 1e-3
            inside = None
            for h, up in hits:  # going down: in through a face that looks up, out through one that looks down
                if up > 0 and inside is None:
                    inside = h
                elif up < 0 and inside is not None:
                    spans.append((x, y, h, inside))
                    inside = None
            if inside is not None:  # out through the opening
                spans.append((x, y, lo[2], inside))
    length = sum(b - a for _, _, a, b in spans)
    if length <= 0:
        return 1.0
    gap, seen, deep = length / SAMPLES, 0, 0
    at = rng.random() * gap
    for x, y, a, b in spans:
        while at < b - a:
            seen += 1
            deep += tree.find_nearest((x, y, a + at), rubber)[0] is None  # nothing of the surface within the rubber
            at += gap
        at -= b - a
    return deep / seen if seen else 1.0


def volume_mm3(co, tris, spouts=(), rubber=0.0):
    """The finished cast's volume, for a closed model."""
    whole = ms._tri_volume(co, tris)
    inner = whole * share_inside(co, tris, float(rubber)) if rubber > 0 else whole
    return max(0.0, inner - spouts_mm3(inside(spouts, rubber)))
