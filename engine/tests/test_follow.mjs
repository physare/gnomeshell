// Tests for what goes along with the model when it's turned or resized:  node engine/tests/test_follow.mjs
import assert from "node:assert/strict";
import { moveWeb, moveSplit, still } from "../../web/follow.js";
import { undoMove } from "../../web/cards.js";

const at = (M, p) => [0, 1, 2].map((r) => M[r][0] * p[0] + M[r][1] * p[1] + M[r][2] * p[2] + M[r][3]);
const near = (a, b, e = 1e-6) => a.forEach((x, i) => assert.ok(Math.abs(x - b[i]) < e, `${a} is not ${b}`));
const X90 = [[1, 0, 0, 4], [0, 0, -1, 9], [0, 1, 0, 60], [0, 0, 0, 1]], Y90 = [[0, 0, 1, -30], [0, 1, 0, 2], [-1, 0, 0, 50], [0, 0, 0, 1]], Z90 = [[0, -1, 0, 3], [1, 0, 0, -5], [0, 0, 1, 0], [0, 0, 0, 1]];
const size = [[1.5, 0, 0, 2], [0, 0.8, 0, 0], [0, 0, 2, 0], [0, 0, 0, 1]], c15 = Math.cos(Math.PI / 12), s15 = Math.sin(Math.PI / 12), Z15 = [[c15, -s15, 0, 0], [s15, c15, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]];
assert.ok(still([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])); assert.ok(!still(Z15));

// a web: its point and the line it is looked along go with the model, its Turn and Tilt counted in
const look = (w) => { const a = (w.az + w.dAz) * Math.PI / 180, t = (w.tilt + w.dTilt) * Math.PI / 180; return [Math.cos(t) * Math.cos(a), Math.cos(t) * Math.sin(a), Math.sin(t)]; };
const web = { point: [10, 0, 40], az: 90, tilt: 5, area: 12, dAz: 10, dTilt: -3, err: null };
for (const M of [X90, Y90, Z90, Z15, size]) {
  const w = moveWeb(web, M), far = web.point.map((x, i) => x + 50 * look(web)[i]), d = at(M, far).map((x, i) => x - at(M, web.point)[i]), l = Math.hypot(...d);
  near(w.point, at(M, web.point)); near(look(w), d.map((x) => x / l));
}
near(moveWeb({ ...web, tilt: 0, dTilt: 0, dAz: 0 }, X90).point, at(X90, web.point)); // turned face up: looked at from straight above
assert.ok(Math.abs(Math.abs(moveWeb({ ...web, tilt: 0, dTilt: 0, dAz: 0 }, X90).tilt) - 90) < 1e-6);

// the printer's cuts: two points in one part are in one part after it, and two apart are apart
const ax = { x: 0, y: 1, level: 2 };
function part(cuts, p) { // which part of the model a point is in
  const lv = cuts.filter((c) => c.kind === "level").map((c) => c.point[2]).sort((a, b) => a - b), band = lv.filter((z) => p[2] > z).length;
  const side = (c) => (p[ax[c.kind]] > c.point[ax[c.kind]] ? 1 : -1);
  return cuts.map((c) => (c.kind !== "level" && ((c.band != null && lv.length && c.band !== band) || (c.within || []).some(([w, s]) => side(cuts[w]) !== s)) ? 0 : side(c)));
}
const pts = []; for (let x = -38; x < 40; x += 11) for (let y = -29; y < 30; y += 9) for (let z = 3; z < 100; z += 13) pts.push([x, y, z]);
function same(cuts, M) {
  const now = moveSplit(cuts, M), a = pts.map((p) => part(cuts, p).join()), b = pts.map((p) => part(now, at(M, p)).join()), to = new Map(), from = new Map();
  a.forEach((k, i) => { if (!to.has(k)) to.set(k, b[i]); if (!from.has(b[i])) from.set(b[i], k); assert.equal(to.get(k), b[i]); assert.equal(from.get(b[i]), k); });
  now.forEach((c, k) => (c.within || []).forEach(([w]) => assert.ok(w < k)));
  return now;
}
const cut = (kind, v, more = {}) => ({ kind, point: [0, 1, 2].map((k) => (k === ax[kind] ? v : 0)), normal: [0, 1, 2].map((k) => (k === ax[kind] ? 1 : 0)), ...more });
const plain = [cut("level", 40), cut("x", 5, { band: 0 }), cut("y", -4, { band: 0, within: [[1, 1]] }), cut("x", -10, { band: 1 })];
for (const M of [Z90, size]) assert.ok(same(plain, M).every((c) => !c.note));
const z = same(plain, Z90); assert.equal(z[1].kind, "y"); assert.equal(z[2].kind, "x"); assert.deepEqual(z[2].within, [[1, 1]]);
near(moveSplit(moveSplit(plain, size), undoMove(size))[1].point, plain[1].point, 1e-3);
// tipped over, a level cut stands up, and the ones it kept apart stay apart
const tip = [cut("level", 40), cut("x", 5, { band: 0 })], t = same(tip, X90);
assert.deepEqual(t.map((c) => c.kind), ["y", "x"]); assert.ok(t.every((c) => !c.note)); assert.equal(t[1].within.length, 1);
same([cut("y", 3), cut("x", 5, { within: [[0, -1]] })], X90); // and one that comes to lie level makes two bands
// one that can't stay as it was says so
const y = moveSplit([cut("level", 40), cut("y", 5, { band: 0 })], X90).find((c) => c.kind === "level");
assert.match(y.note, /whole model/); assert.equal(y.band, undefined);
assert.match(moveSplit([cut("x", 5)], Z15)[0].note, /square again/);
// one drawn on the view goes along as it is
const drawn = { kind: "shape", shape: "box", point: [0, 0, 50], normal: [0, 1, 0], pts: [[-5, 0, 40], [5, 0, 40], [5, 0, 60]] }, d = moveSplit([drawn], Z90)[0];
d.pts.forEach((p, i) => near(p, at(Z90, drawn.pts[i]))); near(d.normal, [-1, 0, 0]); assert.equal(d.note, undefined);
console.log("follow: all passed");
