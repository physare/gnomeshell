// Seam cards that lean, in plain numbers: where a card stands once its lean and
// turn are counted in, how it goes along when the model is sized or turned, and
// whether the mother mold would catch on it. No drawing here.
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const len = (a) => Math.sqrt(dot(a, a));
const unit = (a) => { const l = len(a) || 1; return a.map((x) => x / l); };
function spin(v, k, deg) { // v turned round the unit direction k
  const a = deg * Math.PI / 180, c = Math.cos(a), s = Math.sin(a), x = cross(k, v), d = dot(k, v) * (1 - c);
  return v.map((q, i) => q * c + x[i] * s + k[i] * d);
}
export const leans = (c) => !!(c.along || c.lean);

// a card as the engine takes it. An upright one goes exactly as it always has.
// back, ahead: how far it runs on either side of the point
export function cardSpec(c) {
  if (!leans(c)) return c.bottom == null ? { point: c.point, out: c.out, top: c.top } : { point: c.point, out: c.out, top: c.top, bottom: c.bottom };
  let out = unit(c.out), along = c.along || [0, 0, 1];
  out = unit(out.map((x, i) => x - along[i] * dot(out, along)));
  along = unit(spin(along, out, c.lean || 0));
  out = unit(spin(out, along, c.turn || 0));
  return { point: c.point, out, along, back: c.back ?? 0, ahead: c.ahead ?? 0 };
}

// the card after the model was sized or turned. M: rows of the 4 x 4 the engine
// moved the model by; z0: the floor before that
export function moveCard(c, M, z0 = 0) {
  const way = (v) => [0, 1, 2].map((r) => M[r][0] * v[0] + M[r][1] * v[1] + M[r][2] * v[2]);
  const at = (p) => way(p).map((x, r) => x + M[r][3]);
  const up = way([0, 0, 1]);
  if (!leans(c) && len([up[0], up[1], 0]) < 1e-6 * len(up) && up[2] > 0) { // still upright
    const high = (z) => at([c.point[0], c.point[1], z])[2];
    const o = way(c.out), q = { ...c, point: at(c.point), out: unit([o[0], o[1], 0]), top: high(c.top) };
    if (c.bottom != null) q.bottom = high(c.bottom);
    return q;
  }
  // its plane goes along whatever the sizing does, so the line it meets the model along stays the same line
  const s = leans(c) ? cardSpec(c) : { point: c.point, out: c.out, along: [0, 0, 1], back: c.point[2] - (c.bottom ?? z0), ahead: c.top - c.point[2] };
  const a = way(s.along), k = len(a), along = unit(a), o = way(s.out);
  const q = { point: at(s.point), out: unit(o.map((x, i) => x - along[i] * dot(o, along))), along, back: s.back * k, ahead: s.ahead * k };
  if (c.stood || !leans(c)) { // it stood upright once: turned back, it does again
    const floor = c.stood ? c.stood.floor : c.bottom == null;
    if (along[2] > 1 - 1e-9) return { point: q.point, out: unit([q.out[0], q.out[1], 0]), top: q.point[2] + q.ahead, ...(floor ? {} : { bottom: q.point[2] - q.back }) };
    q.stood = { floor };
  }
  return q;
}
export function undoMove(M) { // the way back
  const [a, b, c] = [0, 1, 2].map((r) => M[r].slice(0, 3)), d = dot(a, cross(b, c)), q = [cross(b, c), cross(c, a), cross(a, b)];
  const I = [0, 1, 2].map((r) => [0, 1, 2].map((k) => q[k][r] / d)), t = [M[0][3], M[1][3], M[2][3]];
  return [...I.map((r) => [...r, -dot(r, t)]), [0, 0, 0, 1]];
}

const RIM_TOL = 0.2; // judgment: the flap's edge gives a little, so a pull up to about 12 degrees past it is fine
const LEAST_MM2 = 60; // judgment: less than this in a piece's way isn't worth a word, as for the edges of a two-piece skin
// The pieces of the mother mold that would catch on the card, counted from 0.
// info: the engine's points over the card and along its rim. pieces: [{cells:
// [[{n, d}, ...], ...], pull}]. side: half of what stands in the shell, the
// rubber on the card. Whatever is right beside the card must not be pulled into it.
export function cardCatches(info, pieces, tol, side) {
  const bad = pieces.map(() => 0);
  const see = (p, w, mm2, least) => {
    const q = p.map((x, i) => x + w[i] * side);
    const k = pieces.findIndex((P) => P.cells.some((hs) => hs.every((h) => dot(h.n, q) >= h.d)));
    if (k >= 0 && dot(pieces[k].pull, w) < -least) bad[k] += mm2;
  };
  const n = info.normal, back = n.map((x) => -x);
  for (const p of info.face || []) { see(p, n, info.cell_mm2, tol); see(p, back, info.cell_mm2, tol); }
  for (const [p, w, mm] of info.rim || []) see(p, w, mm * 2 * side, RIM_TOL);
  return bad.map((a, k) => [a, k]).filter(([a]) => a > LEAST_MM2).map(([, k]) => k);
}
