// What of the model catches for a pull: surface that faces against it, and
// surface that faces the right way but has another part of the model in front
// of it (a base under a hat, a chest behind an arm). The engine counts the same
// way, step for step (Hidden and Catching in engine/mold_shell.py), so the
// advisor, the marks and the Cuts tab give one number for one set of pieces.
// Change both.
const FINE = 500000, QUICK = 100000; // points spread over the model: for a number that is shown, and to compare hundreds of pulls
const SPOTS = 8000; // triangles asked about when hundreds of pulls are compared
const PER_CELL = 3; // points for each cell of the map
const AHEAD = 2; // cells: nearer than this in front of a surface is the roughness of a scan, not another part

// the triangle each of n points falls on, going evenly through the surface: put(i, triangle)
function spread(upto, n, put) {
  const step = upto[upto.length - 1] / n;
  for (let i = 0, k = 0; i < n; i++) { while (k < upto.length - 1 && upto[k] < (i + 0.5) * step) k++; put(i, k); }
}

// A height map of the model as seen along the pull
class HeightMap {
  constructor(P, upto, points) {
    const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    for (let i = 0; i < P.length; i++) { const x = P[i], a = i % 3; if (x < lo[a]) lo[a] = x; if (x > hi[a]) hi[a] = x; }
    const mid = this.mid = lo.map((x, a) => (x + hi[a]) / 2), half = Math.hypot(...lo.map((x, a) => hi[a] - x)) / 2;
    this.cell = Math.max(Math.sqrt(PER_CELL * upto[upto.length - 1] / points), half / 1000);
    this.n = 2 * (Math.floor(half / this.cell) + 4);
    this.top = new Float32Array(this.n * this.n);
    const Q = this.points = new Float32Array(points * 3);
    spread(upto, points, (i, k) => {
      let r = ((i + 0.5) * 0.7548776662466927) % 1, s = ((i + 0.5) * 0.5698402909980532) % 1; // evenly over each triangle
      if (r + s > 1) { r = 1 - r; s = 1 - s; }
      for (let a = 0, o = k * 9; a < 3; a++, o++) Q[i * 3 + a] = P[o] + (P[o + 3] - P[o]) * r + (P[o + 6] - P[o]) * s - mid[a];
    });
  }

  // out[i] = 1 where the model is in front of triangle i (or of faces[i]) along d
  mark(d, tri, faces, out) {
    const { cell: g, n, top, points: Q, mid } = this, h = n / 2;
    let ux = 0, uy = 0, uz = 0;
    if (Math.abs(d.z) < 0.9) { ux = -d.y; uy = d.x; } else { uy = -d.z; uz = d.y; }
    const l = Math.hypot(ux, uy, uz); ux /= l; uy /= l; uz /= l;
    const vx = d.y * uz - d.z * uy, vy = d.z * ux - d.x * uz, vz = d.x * uy - d.y * ux;
    top.fill(-Infinity);
    for (let i = 0; i < Q.length; i += 3) {
      const x = Q[i], y = Q[i + 1], z = Q[i + 2], up = x * d.x + y * d.y + z * d.z;
      const at = (((x * ux + y * uy + z * uz) / g + h) | 0) + n * (((x * vx + y * vy + z * vz) / g + h) | 0);
      if (up > top[at]) top[at] = up;
    }
    const { cen, nor } = tri, count = faces ? faces.length : tri.n;
    for (let i = 0; i < count; i++) {
      const o = (faces ? faces[i] : i) * 3, x = cen[o] - mid[0], y = cen[o + 1] - mid[1], z = cen[o + 2] - mid[2], nx = nor[o], ny = nor[o + 1], nz = nor[o + 2];
      // looked up one cell off the surface, so a wall is not in its own way
      const a = ((x * ux + y * uy + z * uz) / g + nx * ux + ny * uy + nz * uz + h - 0.5) | 0, b = ((x * vx + y * vy + z * vz) / g + nx * vx + ny * vy + nz * vz + h - 0.5) | 0;
      const at = a + n * b, up = x * d.x + y * d.y + z * d.z + AHEAD * g;
      // all four cells round the spot: what only touches one of them is beside it, not in front
      out[i] = top[at] > up && top[at + 1] > up && top[at + n] > up && top[at + n + 1] > up ? 1 : 0;
    }
    return out;
  }
}

class Catching {
  constructor(tri, tol) {
    this.tri = tri; this.tol = tol; this.maps = {}; this.masks = new Map(); this.seen = new Map();
    const P = tri.pos, upto = this.upto = new Float64Array(tri.n);
    for (let i = 0, sum = 0; i < tri.n; i++) {
      const o = i * 9, ax = P[o + 3] - P[o], ay = P[o + 4] - P[o + 1], az = P[o + 5] - P[o + 2], bx = P[o + 6] - P[o], by = P[o + 7] - P[o + 1], bz = P[o + 8] - P[o + 2];
      const x = ay * bz - az * by, y = az * bx - ax * bz, z = ax * by - ay * bx;
      upto[i] = sum += tri.area[i] > 0 ? Math.sqrt(x * x + y * y + z * z) / 2 : 0;
    }
    const spots = this.spots = new Int32Array(SPOTS);
    spread(upto, SPOTS, (i, k) => { spots[i] = k; });
    this.spot = tri.total / SPOTS; // the surface each of them stands for
    // no shell touches the open base, so nothing "hides" it: a wide one that leans a hair would hide itself
    let z0 = Infinity, z1 = -Infinity;
    for (let i = 2; i < P.length; i += 3) { if (P[i] < z0) z0 = P[i]; if (P[i] > z1) z1 = P[i]; }
    this.base = new Uint8Array(tri.n);
    for (let i = 0; i < tri.n; i++) if (tri.nor[i * 3 + 2] < -0.98 && tri.cen[i * 3 + 2] < z0 + 0.01 * (z1 - z0) + 0.2) this.base[i] = 1;
    this.first = new Int32Array(tri.n).fill(-1);
    for (let i = SPOTS - 1; i >= 0; i--) this.first[spots[i]] = i;
  }

  map(points) { return this.maps[points] ||= new HeightMap(this.tri.pos, this.upto, points); }

  // every triangle that catches when pulled along d
  mask(d) {
    const key = `${d.x.toFixed(6)},${d.y.toFixed(6)},${d.z.toFixed(6)}`, had = this.masks.get(key);
    if (had) { this.masks.delete(key); this.masks.set(key, had); return had; } // the last used are kept
    const { n, nor } = this.tri, t = -this.tol, m = this.map(FINE).mark(d, this.tri, null, new Uint8Array(n));
    for (let i = 0, o = 0; i < n; i++, o += 3) if (nor[o] * d.x + nor[o + 1] * d.y + nor[o + 2] * d.z < t) m[i] = 1; else if (this.base[i]) m[i] = 0;
    this.masks.set(key, m);
    if (this.masks.size > Math.max(16, 6e7 / n)) this.masks.delete(this.masks.keys().next().value);
    return m;
  }

  // which of the given triangles have something in front of them, by the quick map
  ahead(d, faces) { return this.map(QUICK).mark(d, this.tri, faces, new Uint8Array(faces.length)); }

  // whether a place on the surface (at, facing n) can be seen from the direction d
  inView(at, n, d) { return !this.map(QUICK).mark(d, { cen: at.toArray(), nor: n.toArray(), n: 1 }, null, [0])[0]; }

  // which of the spots face the right way and still have something in front of them
  held(d) {
    const key = `${d.x.toFixed(6)},${d.y.toFixed(6)},${d.z.toFixed(6)}`;
    let m = this.seen.get(key);
    if (m) return m;
    m = this.ahead(d, this.spots);
    const { nor } = this.tri, t = -this.tol;
    for (let i = 0; i < SPOTS; i++) { const o = this.spots[i] * 3; if (m[i] && (this.base[this.spots[i]] || nor[o] * d.x + nor[o + 1] * d.y + nor[o + 2] * d.z < t)) m[i] = 0; }
    if (this.seen.size > 4000) this.seen.clear();
    this.seen.set(key, m);
    return m;
  }

  // the spots on a piece's triangles
  spotsIn(faces) {
    const out = [];
    for (const f of faces) for (let i = this.first[f]; i >= 0 && i < SPOTS && this.spots[i] === f; i++) out.push(i);
    return out;
  }
}

// one for each model on screen, made when it is first asked for
export function catchingOf(tri, tol) {
  if (tri.catching?.tol !== tol) tri.catching = new Catching(tri, tol);
  return tri.catching;
}
