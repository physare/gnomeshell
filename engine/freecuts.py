"""Cuts for a rigid mold: chosen so that no piece catches at all, instead of
with the least overhang.

For spots spread over the model it is worked out which ways each one can leave:
the plaster there, moved that way, never goes into the model deeper than a
rigid piece may catch (plaster.py's own limit and its own check). A piece comes
off when one way is free for all of its spots, and doesn't run into a cut. So a
set of cuts is good when every piece has such a way. Cuts are tried at every
turn of 15 degrees, level and leaning, at every place, and the best few sets
are carried on to one more piece until one has nothing left that catches.

What is found is then followed with all of plaster.py's points. A piece that
catches after all gives its worst spots to the search, which goes again."""
import math

import numpy as np
from mathutils import Vector

import keepoff
import mold_shell as ms
import plaster

FIRST = 700       # points over the surface the search starts with: enough to find the cuts of a simple shape
SPOTS = 2000      # and with how many it settles what is least when nothing frees every piece
BEAM = 8          # how many sets of cuts are carried on to one more piece
WIDE = 5          # how many cuts of one piece are carried on
ROUNDS = 10       # how often the search goes again with the spots that caught after all
THIN_MM = 14.0    # judgment: no piece of the block is thinner than this between two cuts
SHARE = 0.004     # judgment: a piece that touches less of the model than this isn't worth pouring
CLOSE = 0.0025    # judgment: when nothing frees every piece, fewer pieces do when they catch on no more of the surface than this over the least


def _ways(nrm, area):
    """The ways a piece may leave: all round, level every 5 degrees, straight up, and square to the model's own big faces."""
    k = 200
    i = np.arange(k) + 0.5
    z = 1 - 1.35 * i / k  # nothing leaves steeply downward: the original stands there
    r, a = np.sqrt(np.clip(1 - z * z, 0, 1)), i * math.pi * (3 - math.sqrt(5))
    out = [np.stack([r * np.cos(a), r * np.sin(a), z], -1)]
    out.append(np.array([[math.cos(x), math.sin(x), 0.0] for x in np.radians(np.arange(0, 360, 5))] + [[0.0, 0.0, 1.0]]))
    import measure
    big = [n for n in measure._faces_of_note(nrm, area, 6)]
    more = [s * n for n in big for s in (1, -1)] + [s * np.cross(a_, b_) for q, a_ in enumerate(big) for b_ in big[q + 1:] for s in (1, -1)]
    more = [plaster._unit(v) for v in more if np.linalg.norm(v) > 0.2]
    more = [v for v in more if v[2] > -0.35]
    return np.vstack(out + ([np.array(more)] if more else []))


def _turns():
    """The ways a cut may face: upright every 15 degrees, level, and leaning."""
    out = [(math.cos(a), math.sin(a), 0.0) for a in np.radians(np.arange(0, 180, 15))] + [(0.0, 0.0, 1.0)]
    for lean in (30, 60):
        for a in np.radians(np.arange(0, 360, 30)):
            out.append((math.cos(a) * math.cos(math.radians(lean)), math.sin(a) * math.cos(math.radians(lean)), math.sin(math.radians(lean))))
    return np.array([ms.canonical_normal(v) for v in out])  # so the pieces are named, and numbered, as on the Cuts tab


class Search:
    def __init__(self, pull, floor, t, seed=1):
        """pull: plaster._Pull of the model (what is inside it, how deep a piece may catch)."""
        self.pull, self.floor = pull, floor
        self.keep = keepoff.now()  # the places marked for seams to keep off: no cut is tried across one
        self.order = np.random.default_rng(seed).permutation(len(pull.pts))[:SPOTS]
        k = self.order[:FIRST]
        self.ways, self.turns = _ways(pull.nrm, np.ones(len(pull.nrm))), _turns()
        self.pts, self.nrm = np.zeros((0, 3)), np.zeros((0, 3))
        self.bad = np.zeros((0, len(self.ways)), bool)
        self.w = np.zeros(0)
        self.lo, self.hi = pull.pts.min(0) - t, pull.pts.max(0) + t
        self.add(pull.pts[k], pull.nrm[k], 1.0)

    def more(self):
        """The rest of the points. False when they are in already."""
        k, self.order = self.order[FIRST:], self.order[:FIRST]
        if len(k):
            self.add(self.pull.pts[k], self.pull.nrm[k], 1.0)
        return len(k) > 0

    def add(self, pts, nrm, each):
        blocked, new = self.pull.blocked, np.zeros((len(pts), len(self.ways)), bool)
        facing = nrm @ self.ways.T
        new[facing < -0.25] = True  # turned well against the pull: it catches, there is no need to ask how deep
        for i, j in zip(*np.nonzero(facing >= -0.25)):
            new[i, j] = blocked(pts[i] + nrm[i] * 0.01, self.ways[j])
        self.pts, self.nrm = np.vstack([self.pts, pts]), np.vstack([self.nrm, nrm])
        self.bad, self.w = np.vstack([self.bad, new]), np.concatenate([self.w, np.full(len(pts), each)])
        self.kept = {}

    # ---- one piece

    def open_(self, hs):
        """The ways that don't run into the cuts this piece lies on."""
        ok = np.ones(len(self.ways), bool)
        for _, n in hs:
            ok &= self.ways @ n > -1e-6
        return ok

    def best(self, mask, ok):
        """(what catches at the best way, mm2; which way)."""
        c = np.where(ok, self.w[mask] @ self.bad[mask], np.inf)
        least = c.min()
        # of the free ones, the way most spots look toward: it slides along the least
        tie = np.nonzero(c <= least + 1e-9)[0]
        return float(least), int(tie[np.argmax(self.nrm[mask].sum(0) @ self.ways[tie].T)]) if len(tie) else 0

    def cuts(self, mask, hs):
        """The best ways to part this piece in two: [(what catches then, point, normal)]."""
        key = mask.tobytes()
        if key in self.kept:
            return self.kept[key]
        ok, idx = self.open_(hs), np.nonzero(mask)[0]
        total, K = self.w.sum(), self.keep and self.keep.within([hs])
        corners = np.array([[(self.lo, self.hi)[b >> i & 1][i] for i in range(3)] for b in range(8)])

        def facing(n):
            """The best place for a cut that faces this way, or None."""
            s = self.pts[idx] @ n
            o = np.argsort(s, kind="stable")
            s, B = s[o], self.bad[idx[o]] * self.w[idx[o]][:, None]
            C = np.cumsum(B, 0)
            up, down = ok & (self.ways @ n > -1e-6), ok & (self.ways @ n < 1e-6)
            if not up.any() or not down.any():
                return None
            below = C[:, down].min(1)                    # up to and with spot i
            above = (C[-1] - C)[:, up].min(1)            # from spot i + 1 on
            cost = (below + above)[:-1]
            W = np.cumsum(self.w[idx[o]])[:-1]
            good = (W > SHARE * total) & (W < W[-1] + self.w[idx[o[-1]]] - SHARE * total) & (np.diff(s) > 1e-6)
            mid = (s[:-1] + s[1:]) / 2
            # not too near the edge of the block or a cut that runs along
            c = corners @ n
            good &= (mid > c.min() + THIN_MM) & (mid < c.max() - THIN_MM)
            for p, m in hs:
                if abs(float(m @ n)) > 0.9:
                    good &= np.abs(mid - float(p @ n)) > THIN_MM
            if K:
                good &= K.cut(n, mid) == 0
            if not good.any():
                return None
            cost = np.where(good, cost, np.inf)
            least = cost.min()
            # the middle of the widest stretch of places that are as good
            tie = cost <= least + 1e-9
            runs = np.split(np.arange(len(tie)), np.nonzero(np.diff(tie.astype(int)))[0] + 1)
            r = max((q for q in runs if tie[q[0]]), key=lambda q: s[q[-1] + 1] - s[q[0]])
            at = (s[r[0]] + s[r[-1] + 1]) / 2
            at = float(np.clip(at, c.min() + THIN_MM, c.max() - THIN_MM))
            return float(least), 0.0 if abs(n[2]) < 1e-9 or n[2] > 0.999 else 1.0, n * at, n
        out = [q for q in ms.side_by_side(facing, self.turns) if q]
        out.sort(key=lambda q: (q[0] + 0.002 * total * q[1], q[1]))
        self.kept[key] = out = [(a, p, n) for a, _, p, n in out[:WIDE]]
        return out

    # ---- all of them

    def run(self, most, say=lambda t: None):
        """{pieces: (what catches, [(mask, [half-spaces], way, what catches)], cuts)}, up to the first with nothing."""
        all_ = np.ones(len(self.pts), bool)
        c, d = self.best(all_, self.open_([]))
        # a leaf: (mask, half-spaces, way, what catches, its name)
        beam = [(c, [(all_, [], d, c, "")], [])]
        found = {1: beam[0]}
        for k in range(2, most + 1):
            if beam[0][0] <= 0:
                break
            say(f"Trying {k} pieces")
            nxt, seen = [], set()
            for cost, leaves, cuts in beam:
                worst = sorted((q for q in range(len(leaves)) if leaves[q][3] > 0), key=lambda q: -leaves[q][3])[:2]
                for w in worst:
                    mask, hs, _, was, name = leaves[w]
                    for _, p, n in self.cuts(mask, hs):
                        side = (self.pts - p) @ n >= 0
                        new = []
                        for m, s, tag in ((mask & side, n, "p"), (mask & ~side, -n, "n")):
                            h = hs + [(p, s)]
                            cc, dd = self.best(m, self.open_(h))
                            new.append((m, h, dd, cc, f"{name}.{len(cuts) + 1}{tag}" if name else f"{len(cuts) + 1}{tag}"))
                        ls = leaves[:w] + new + leaves[w + 1:]
                        total = sum(q[3] for q in ls)
                        key = tuple(sorted(hash(q[0].tobytes()) for q in ls))
                        if key not in seen:
                            seen.add(key)
                            nxt.append((total, ls, cuts + [{"id": len(cuts) + 1, "parent": name or None, "point": p, "normal": n}]))
            if not nxt:
                break
            nxt.sort(key=lambda q: q[0])
            beam = nxt[:BEAM]
            found[k] = beam[0]
        return found


def find(pull, floor, t, most, say=lambda t: None):
    """The cuts for a rigid mold of this model: {"free", "cuts": [{id, parent,
    point, normal}], "pieces": [{"hs", "pull"}], "left": what still catches, mm2}."""
    S, done = Search(pull, floor, t), []

    def followed(state):
        """One set of cuts with all the points: (as it is given back, the spots that catch though the search thought they were free)."""
        _, leaves, cuts = state
        missed, left, pieces = [], 0.0, []
        for _, hs, d, c, _ in leaves:
            mine = np.ones(len(pull.pts), bool)
            for p, n in hs:
                mine &= (pull.pts - p) @ n >= 0
            way, got = plaster._best_pull(pull, mine, S.ways[d], [n for _, n in hs])
            pieces.append({"hs": [([float(x) for x in p], [float(x) for x in n]) for p, n in hs], "pull": [float(x) for x in way], "mm": got["mm"], "bad": got["bad"]})
            if got["mm"] > pull.tol:
                left += 100 * got["cm2"]
                if c <= 0:
                    missed.append(got["bad"])
        return {"free": all(q["mm"] <= pull.tol for q in pieces), "left": left, "pieces": pieces, "names": [q[4] for q in leaves],
                "cuts": [dict(c, point=[float(x) for x in c["point"]], normal=[float(x) for x in c["normal"]]) for c in cuts]}, missed

    for _ in range(ROUNDS):
        found = S.run(most, say)
        k = max(found)
        if found[k][0] > 0:  # nothing frees every piece, as far as these points go
            if S.more():
                continue
            break
        out, missed = followed(found[k])
        done.append(out)
        if out["free"]:
            return out
        if not missed:
            break
        missed = np.unique(np.concatenate(missed))
        S.add(pull.pts[missed[:: len(missed) // 400 + 1]], pull.nrm[missed[:: len(missed) // 400 + 1]], 0.2)
    # none: the fewest pieces that leave about as little catching as the best
    say("Comparing what still catches")
    done += [followed(found[k])[0] for k in found if k > 1]
    free = [q for q in done if q["free"]]
    if free:
        return min(free, key=lambda q: len(q["pieces"]))
    least = min(q["left"] for q in done) + CLOSE * pull.each * len(pull.pts)
    return min((q for q in done if q["left"] <= least), key=lambda q: (len(q["pieces"]), q["left"]))


# ------------------------------------------------------------ for the advisor

def measured(co, tris, limits, back=None, lift_pct=100.0, say=lambda t: None):
    """The split a plaster mold of this model is suggested with: (numbers,
    places). back: which way a relief's flat back looks, when it is one. Numbers:
    pieces, whether nothing catches (free), and else how much does (cm2, and % of
    the surface) and how deep. Places: the cuts, the pieces and what catches,
    laid out as the advisor's others, for the marks on the model."""
    import measure  # it uses this file too
    lim = lambda k, d: float((limits or {}).get(k, d))  # noqa: E731
    co, tris = np.asarray(co, float), np.asarray(tris)
    floor, tol, most = lim("box_seat_mm", 1.0), lim("plaster_catch_mm", 0.1), int(lim("plaster_pieces", 8))
    out = {"pieces": 1, "free": True, "left_cm2": 0.0, "left_pct": 0.0, "deep_mm": 0.0, "most": most}
    laid = co
    if back is not None:
        R = np.array(Vector(back).rotation_difference(Vector((0, 0, -1))).to_matrix())
        laid = co @ R.T
        laid = laid - [0, 0, laid[:, 2].min()]
    if back is not None or lift_pct < 3.0:
        P = plaster._Pull(laid, tris, floor, tol)
        if P.check(np.ones(len(P.pts), bool), np.array([0.0, 0.0, 1.0]), stop=tol)["mm"] <= tol:
            return out, None
    say("Looking for cuts where no plaster piece catches")
    P = plaster._Pull(co, tris, floor, tol)
    r = find(P, floor, lim("plaster_wall_mm", 40.0), most, say)
    n, cuts = len(r["pieces"]), r["cuts"]
    names = measure._names(cuts)
    where = {name: q for name, q in zip(r["names"], r["pieces"])}
    pieces = [where[k] for k in names]
    deep = max(q["mm"] for q in pieces)
    area = P.each * len(P.pts)
    out.update(pieces=n, free=bool(r["free"]), left_cm2=round(r["left"] / 100, 1), left_pct=round(100 * r["left"] / area, 2), deep_mm=0.0 if r["free"] else round(deep, 1))
    hooks = []
    for k, q in enumerate(pieces, 1):
        if q["mm"] > tol:
            at = q["bad"][:: len(q["bad"]) // 400 + 1]
            hooks.append({"piece": k, "depth_mm": round(q["mm"], 1), "spots": [[round(float(x), 2) for x in (*P.pts[i], *P.nrm[i])] for i in at]})
    k = str(n)
    return out, {"cuts": {k: measure._cut_lines(co, tris, cuts)}, "overhang": {k: [{"hs": q["hs"], "pull": q["pull"]} for q in pieces]}, "hooks": {k: hooks}}
