// What the Cuts tab and the marks on the model say about the engine's cuts:
//   node engine/tests/overhang_on_screen.mjs FOLDER
// FOLDER/model.f32: the corners of the triangles as they go to the screen; FOLDER/places.json: measure.py's places.
// FOLDER/bare.f32, if there: the skin without its rubber edges, which the box and the share that catches go by.
// Prints {pieces: [the Cuts tab's %, the marks' %]}, how much surface each piece has in the Cuts tab's order, and the milliseconds the first and a later look take. test_overhang.py holds them against the engine.
import { existsSync, readFileSync } from "node:fs";
import { register } from "node:module";

const web = new URL("../../web/", import.meta.url);
register("data:text/javascript," + encodeURIComponent(`export const resolve = (s, c, next) => (s === "three" ? { url: ${JSON.stringify(new URL("vendor/three.module.min.js", web).href)}, shortCircuit: true } : next(s, c));`));
const { bendSide, evaluate, group, binFaces, bestPull, countCatching, prepTriangles, cutsFromEngine } = await import(new URL("tree.js", web));
const { Vector3 } = await import(new URL("vendor/three.module.min.js", web));
const { hanging } = await import(new URL("marks.js", web));

const read = (f) => readFileSync(`${process.argv[2]}/${f}`), b = read("model.f32"), pos = new Float32Array(b.buffer.slice(b.byteOffset, b.byteOffset + b.length));
const places = JSON.parse(read("places.json")), tri = prepTriangles(pos, new Set(places.buried)), bins = binFaces(tri), tol = Math.sin(places.draft_deg * Math.PI / 180);
let verts = pos;
if (existsSync(`${process.argv[2]}/bare.f32`)) { const q = read("bare.f32"); verts = new Float32Array(q.buffer.slice(q.byteOffset, q.byteOffset + q.length)); tri.whole = prepTriangles(verts).total; }
const sizes = {}, opts = { wall: 6.35, trim: 1, pour: 0, flare: 0, bend: places.bend ? bendSide(places.bend) : null }, out = {}, ms = [];
const look = (cuts, parts) => { // parts: the engine's pieces, for those that come off with their arrow turned
  const t = performance.now(), T = group(evaluate(cuts, tri, verts, opts), []);
  T.pull = T.pieces.map((P, i) => (parts?.[i]?.turned ? new Vector3(...parts[i].pull) : bestPull(tri, bins, P.faces, P.natural, T.adj[i].map((e) => e.dir), tol).dir));
  countCatching(T, tri, tol); ms.push(Math.round(performance.now() - t));
  return T;
};
for (const [n, list] of Object.entries(places.cuts)) {
  const cuts = cutsFromEngine(list, tri, verts, opts), T = look(cuts, places.overhang?.[n]);
  if (T.pieces.length !== +n) throw new Error(`${T.pieces.length} pieces, not ${n}`);
  sizes[n] = T.pieces.map((P) => P.faces.reduce((a, i) => a + tri.area[i], 0));
  out[n] = [100 * T.bad / tri.whole, 100 * hanging(places, { n }, tri, opts.bend).reduce((a, i) => a + tri.area[i], 0) / tri.whole];
}
const again = cutsFromEngine(Object.values(places.cuts).at(-1), tri, verts, opts); again[0].pos += 0.01; look(again);
console.log(JSON.stringify({ out, sizes, ms }));
