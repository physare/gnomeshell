// What was placed on the model goes along when the model is turned or resized:
// gap webs still on the way and the printer's cuts. (Seam cards: cards.js.)
// M: rows of the 4 x 4 the engine moved the model by.
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const unit = (a) => { const l = Math.sqrt(dot(a, a)) || 1; return a.map((x) => x / l); };
const way = (M, v) => [0, 1, 2].map((r) => M[r][0] * v[0] + M[r][1] * v[1] + M[r][2] * v[2]);
const at = (M, p) => way(M, p).map((x, r) => x + M[r][3]);
const tidy = (x) => +x.toFixed(4) || 0;
export const still = (M) => M.every((r, i) => r.every((x, j) => Math.abs(x - (i === j ? 1 : 0)) < 1e-6));

// a gap web: the point in the gap and the way it is looked through, its Turn and Tilt counted in
export function moveWeb(w, M) {
  const a = (w.az + (w.dAz || 0)) * Math.PI / 180, t = (w.tilt + (w.dTilt || 0)) * Math.PI / 180;
  const d = unit(way(M, [Math.cos(t) * Math.cos(a), Math.cos(t) * Math.sin(a), Math.sin(t)]));
  return { ...w, point: at(M, w.point), az: Math.atan2(d[1], d[0]) * 180 / Math.PI, tilt: Math.asin(Math.max(-1, Math.min(1, d[2]))) * 180 / Math.PI, dAz: 0, dTilt: 0, err: null };
}

// The printer's cuts, all at once, since one can stop at another. A cut is level
// or runs across or front to back, so one turned to anything else is set square
// to the nearest of those. A level cut always runs right through. What had to
// give is in the cut's "note".
const KIND = ["x", "y", "level"];
export const splitAxis = (c) => (c.kind === "x" ? 0 : c.kind === "y" ? 1 : 2);
export function moveSplit(cuts, M) {
  const levels = cuts.map((c, k) => [c, k]).filter(([c]) => c.kind !== "shape" && splitAxis(c) === 2).sort((a, b) => a[0].point[2] - b[0].point[2]).map(([, k]) => k);
  const turned = cuts.map((c) => {
    if (c.kind === "shape") return { shape: true };
    const n0 = [0, 0, 0]; n0[splitAxis(c)] = 1;
    const n = unit(way(M, n0)), ax = [0, 1, 2].reduce((a, k) => (Math.abs(n[k]) > Math.abs(n[a]) + 1e-9 ? k : a), 0);
    return { ax, sign: Math.sign(n[ax]) || 1, off: Math.acos(Math.min(1, Math.abs(n[ax]))) * 180 / Math.PI };
  });
  // which sides of which cuts it keeps to, a band between two level cuts included
  const sides = cuts.map((c) => {
    if (c.kind === "shape") return [];
    const out = (c.within || []).map(([w, s]) => [w, s]);
    if (c.band != null && levels.length) {
      if (levels[c.band - 1] != null) out.push([levels[c.band - 1], 1]);
      if (levels[c.band] != null) out.push([levels[c.band], -1]);
    }
    return out;
  });
  const flat = turned.map((q) => !q.shape && q.ax === 2);
  const moved = cuts.map((c, k) => {
    const q = turned[k];
    if (q.shape) return { ...c, point: at(M, c.point), normal: unit(way(M, c.normal)), pts: c.pts.map((p) => at(M, p)), note: undefined };
    const p = at(M, c.point), point = [0, 0, 0], normal = [0, 0, 0], notes = [];
    point[q.ax] = tidy(p[q.ax]); normal[q.ax] = 1;
    if (q.off > 0.5) notes.push("It was set square again after the turn, so it runs a little differently through the model.");
    if (q.ax === 2 && sides[k].length) notes.push("A level cut runs through the whole model, so it now cuts more than it did.");
    return { kind: KIND[q.ax], point, normal, note: notes.join(" ") || undefined };
  });
  // the level cuts there are now, from the bottom up: a side of one is a band, a side of another stays a side
  const now = moved.map((c, k) => [c, k]).filter(([, k]) => flat[k]).sort((a, b) => a[0].point[2] - b[0].point[2]).map(([, k]) => k);
  moved.forEach((c, k) => {
    if (turned[k].shape || flat[k] || !sides[k].length) return;
    let lo = 0, hi = now.length;
    const within = [];
    for (const [w, s] of sides[k]) {
      if (turned[w].shape) continue;
      const side = s * turned[w].sign;
      if (flat[w]) { const j = now.indexOf(w); if (side > 0) lo = Math.max(lo, j + 1); else hi = Math.min(hi, j); } else if (turned[w].ax !== turned[k].ax) within.push([w, side]);
    }
    if (lo === hi) c.band = lo;
    else if (lo > 0 || hi < now.length) c.note = [c.note, "It now runs through every level, since it reached across more than one."].filter(Boolean).join(" ");
    if (within.length) c.within = within;
  });
  // a cut kept to one side of another has to come after it: the engine makes them in order
  const order = [];
  const put = (k) => { if (order.includes(k)) return; for (const [w] of moved[k].within || []) if (w < cuts.length) put(w); order.push(k); };
  moved.forEach((_, k) => put(k));
  return order.map((k) => (moved[k].within ? { ...moved[k], within: moved[k].within.map(([w, s]) => [order.indexOf(w), s]) } : moved[k]));
}
