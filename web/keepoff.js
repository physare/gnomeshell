// Places marked by hand that no seam should cross, such as a face (engine/keepoff.py).
// A place is one stroke of the brush: {id, discs: [[x, y, z, nx, ny, nz, r], ...]}, each
// disc with its middle on the model, the way the surface faces there, and its
// radius. They are kept where they are on the scan as loaded, and moved to the
// model as it stands now by the frame the engine gives.
export const CLEAR = 3, FACING = 0.2; // as in engine/keepoff.py: change both

// the places on a model moved by M, the rows of a 4 x 4 (turned, moved, and sized evenly)
export function placesAt(places, M) {
  const way = (v) => [0, 1, 2].map((r) => M[r][0] * v[0] + M[r][1] * v[1] + M[r][2] * v[2]);
  const f = Math.cbrt(Math.abs(M[0][0] * (M[1][1] * M[2][2] - M[1][2] * M[2][1]) - M[0][1] * (M[1][0] * M[2][2] - M[1][2] * M[2][0]) + M[0][2] * (M[1][0] * M[2][1] - M[1][1] * M[2][0])));
  return places.map((q) => ({ ...q, discs: q.discs.map((d) => {
    const p = way(d).map((x, r) => x + M[r][3]), n = way(d.slice(3, 6)), l = Math.hypot(...n) || 1;
    return [...p, ...n.map((x) => x / l), d[6] * f];
  }) }));
}

// The surface one disc marks: {pos: its triangles, nine numbers each, pts: a point
// in each, area}. tri: {n, pos, nor}. Triangles much bigger than the disc are
// divided, so a mark is round on a coarse model too. off: how far the surface shown stands
// off the one that was marked.
export function discPart(tri, disc, off = 0) {
  const nx = disc[3], ny = disc[4], nz = disc[5], r = disc[6], r2 = r * r, P = tri.pos;
  const x = disc[0] + nx * off, y = disc[1] + ny * off, z = disc[2] + nz * off, most = Math.max(r / 5, 0.4), pos = [], pts = [];
  let area = 0;
  const put = (t, depth) => {
    const e = [0, 1, 2].map((k) => { const a = k * 3, b = ((k + 1) % 3) * 3; return Math.hypot(t[a] - t[b], t[a + 1] - t[b + 1], t[a + 2] - t[b + 2]); });
    const cx = (t[0] + t[3] + t[6]) / 3, cy = (t[1] + t[4] + t[7]) / 3, cz = (t[2] + t[5] + t[8]) / 3, d2 = (cx - x) ** 2 + (cy - y) ** 2 + (cz - z) ** 2, big = Math.max(...e);
    if (d2 > (r + big) ** 2) return;
    if (big > most && depth < 14) { // halve the longest side
      const k = e.indexOf(big), a = k * 3, b = ((k + 1) % 3) * 3, c = ((k + 2) % 3) * 3, m = [0, 1, 2].map((q) => (t[a + q] + t[b + q]) / 2);
      put([t[a], t[a + 1], t[a + 2], ...m, t[c], t[c + 1], t[c + 2]], depth + 1);
      put([...m, t[b], t[b + 1], t[b + 2], t[c], t[c + 1], t[c + 2]], depth + 1);
      return;
    }
    if (d2 > r2) return;
    pos.push(...t); pts.push(cx, cy, cz);
    const ux = t[3] - t[0], uy = t[4] - t[1], uz = t[5] - t[2], vx = t[6] - t[0], vy = t[7] - t[1], vz = t[8] - t[2];
    area += Math.hypot(uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx) / 2;
  };
  for (let i = 0; i < tri.n; i++) {
    const a = i * 9;
    if (P[a] < x - r && P[a + 3] < x - r && P[a + 6] < x - r || P[a] > x + r && P[a + 3] > x + r && P[a + 6] > x + r) continue;
    if (P[a + 1] < y - r && P[a + 4] < y - r && P[a + 7] < y - r || P[a + 1] > y + r && P[a + 4] > y + r && P[a + 7] > y + r) continue;
    if (P[a + 2] < z - r && P[a + 5] < z - r && P[a + 8] < z - r || P[a + 2] > z + r && P[a + 5] > z + r && P[a + 8] > z + r) continue;
    if (tri.nor[i * 3] * nx + tri.nor[i * 3 + 1] * ny + tri.nor[i * 3 + 2] * nz <= FACING) continue;
    put(Array.from(P.subarray ? P.subarray(a, a + 9) : P.slice(a, a + 9)), 0);
  }
  return { pos: Float32Array.from(pos), pts: Float32Array.from(pts), area };
}

const inside = (hs, x, y, z) => { for (const h of hs) if (h.n.x * x + h.n.y * y + h.n.z * z < h.d) return false; return true; };

// How much of the places one cut leaves on their smaller sides: [total share,
// the ids of those it crosses]. cut: {n, d, scopeHs} as evaluate() gives it. marked:
// [{id, pts}]. bend: the parting line that follows the shape, for the cut it belongs to
export function crossing(marked, cut, bend) {
  const { n, d } = cut, hs = cut.scopeHs || [], on = bend?.same(n, d) || 0, ids = [];
  let total = 0;
  for (const q of marked) {
    const p = q.pts; let k = 0, past = 0, lo = Infinity, hi = -Infinity;
    for (let i = 0; i < p.length; i += 3) {
      if (hs.length && !inside(hs, p[i], p[i + 1], p[i + 2])) continue;
      const s = on ? on * bend.side(p[i], p[i + 1], p[i + 2]) : n.x * p[i] + n.y * p[i + 1] + n.z * p[i + 2] - d;
      k++; if (s > 0) past++; if (s < lo) lo = s; if (s > hi) hi = s;
    }
    if (k && lo < -0.3 && hi > 0.3) { total += Math.min(past, k - past) / k; ids.push(q.id); }
  }
  return [total, ids];
}

// where cuts square to n would cross a place, or run too near one: [[from, to], ...] along n. inPiece(x, y, z): what lies in the piece they divide
export function closedTo(marked, n, inPiece) {
  const out = [];
  for (const q of marked) {
    const p = q.pts; let lo = Infinity, hi = -Infinity;
    for (let i = 0; i < p.length; i += 3) {
      if (inPiece && !inPiece(p[i], p[i + 1], p[i + 2])) continue;
      const s = n.x * p[i] + n.y * p[i + 1] + n.z * p[i + 2]; if (s < lo) lo = s; if (s > hi) hi = s;
    }
    if (lo <= hi) out.push([lo - CLEAR, hi + CLEAR]);
  }
  return out;
}

// "place 1", "places 1 and 3"
export const saidPlaces = (ids) => { const k = [...new Set(ids)].sort((a, b) => a - b); return k.length === 1 ? `place ${k[0]}` : `places ${k.slice(0, -1).join(", ")} and ${k.at(-1)}`; };
