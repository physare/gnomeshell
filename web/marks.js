// Where the Mold advisor's findings are, drawn on the model: closed gaps,
// suggested seams, thin parts and overhang that remains. Everything comes from
// the engine's "places" (measure.py). This only draws; it never changes cuts,
// settings or results.
import * as THREE from "three";
import { catchingOf } from "./hidden.js";

const V3 = THREE.Vector3;
const v3 = (p) => new V3(p[0], p[1], p[2]);
export const MARK = { gap: "#5fc7d9", seam: "#fff1d6", bad: "#e5674a" }; // the gap webs' blue, the app's color for what's picked, the overhang red
const MOST_SPOTS = 6;

// looking direction from the engine's degrees (web.py direction)
const looking = (az, tilt) => { const a = az * Math.PI / 180, t = tilt * Math.PI / 180; return new V3(Math.cos(t) * Math.cos(a), Math.cos(t) * Math.sin(a), Math.sin(t)); };

function tube(points, r, color, closed) {
  const p = points.filter((q, i) => !i || q.distanceToSquared(points[i - 1]) > 1e-4);
  if (closed && p.length > 2 && p[0].distanceTo(p.at(-1)) < 1e-2) p.pop();
  if (p.length < 2) return [];
  const g = new THREE.TubeGeometry(new THREE.CatmullRomCurve3(p, closed && p.length > 2), Math.min(1200, p.length * 2), r, 8, closed && p.length > 2);
  const solid = new THREE.Mesh(g, new THREE.MeshBasicMaterial({ color }));
  const behind = new THREE.Mesh(g, new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.28, depthTest: false, depthWrite: false })); // the far side, faintly
  solid.renderOrder = 5; behind.renderOrder = 4;
  return [solid, behind];
}

// each item: {label, note, tag, at, pts, dirs, side, objs}. tag: the text at "at"; pts: what has to be in view;
// dirs: directions to look from, the first unless another is nearer the present view
function gapItems(places, size) {
  return places.gaps.map((g, i) => {
    const loops = (g.loops || []).map((q) => q.map(v3)), d = looking(g.az, g.tilt), at = v3(g.point), objs = [];
    if (loops.length) {
      const u = new V3(0, 0, 1).cross(d); if (u.lengthSq() < 1e-9) u.set(1, 0, 0); u.normalize();
      const v = d.clone().cross(u), flat = (q) => q.map((p) => new THREE.Vector2(p.dot(u), p.dot(v))), deep = loops[0][0].dot(d);
      const s = new THREE.Shape(flat(loops[0])); s.holes = loops.slice(1).map((q) => new THREE.Path(flat(q)));
      const fill = new THREE.Mesh(new THREE.ShapeGeometry(s), new THREE.MeshBasicMaterial({ color: MARK.gap, transparent: true, opacity: 0.4, side: THREE.DoubleSide, depthWrite: false }));
      fill.applyMatrix4(new THREE.Matrix4().makeBasis(u, v, d).setPosition(d.clone().multiplyScalar(deep)));
      fill.renderOrder = 3;
      objs.push(fill, ...loops.flatMap((q) => tube(q, size * 0.004, MARK.gap, true)));
    }
    // from above rather than below, when it slants
    const dirs = Math.abs(g.tilt) > 5 ? [d.z < 0 ? d.clone().negate() : d] : [d, d.clone().negate()];
    return { label: `Gap ${i + 1}, ${g.area} cm²`, note: at.z, tag: `Gap ${i + 1}`, tone: MARK.gap, at, pts: loops.length ? loops[0] : [at], dirs, room: 2.1, objs };
  });
}

function lineItem(lines, tag, label, dirs, size, closed, top) {
  const pts = lines.flat(), at = pts.reduce((a, p) => (p.z > a.z ? p : a), pts[0]);
  return { label, note: top ? at.z : null, tag, tone: MARK.seam, at, pts, dirs, room: 1.35, wide: true,
    objs: lines.flatMap((q) => tube(q, size * 0.0045, MARK.seam, closed && q[0].distanceTo(q.at(-1)) < size * 0.02)) };
}
const sideways = (n) => { // a little round from square on, so a parting line shows as a line and not as the edge of the model
  const s = new V3(-n.y, n.x, 0); if (s.lengthSq() < 0.1) return [new V3(0.5, -1, 0.35)];
  return [1, -1].flatMap((a) => [1, -1].map((b) => n.clone().multiplyScalar(0.75 * a).addScaledVector(s, 0.65 * b).setZ(0.3)));
};
function openingItems(places, show, size) {
  return show.limbs.map((k) => places.limbs[k]).filter(Boolean).map((o) => lineItem([o.line.map(v3)], "Suggested opening", `Opening for a separate part, ${o.ratio.toFixed(1)}×`, [v3(o.out).setZ(0.25)], size, false, true));
}
// the pieces a reason is about: the mother mold's, on what it lies against, or those of a mold on the model itself
function piecesOf(places, show) {
  const M = show.of ? places[show.of] || {} : places, n = show.n; // of: "mother" or "plaster"
  const k = show.kind || "two"; // a skin in two halves, or in more pieces ("multi")
  return show.two ? { cuts: M[k], overhang: M[`${k}_overhang`], freed: M[`${k}_freed`], freedParts: M[`${k}_freed_parts`], hooks: M[`${k}_hooks`] } :
    { cuts: M.cuts?.[n], overhang: M.overhang?.[n], freed: M.freed?.[n], freedParts: M.freed_parts?.[n], hooks: M.hooks?.[n] };
}
// the cuts a reason goes on to the Cuts tab with: those that free what hooks too, where there are any
export const cutsOf = (places, show) => { const p = piecesOf(places, show); return (show.what === "hooks" && p.freed) || p.cuts; };
// their pieces, where one of them only comes off with its arrow turned (else null)
export const turnedOf = (places, show) => { const p = piecesOf(places, show), parts = show.what === "hooks" && p.freed ? p.freedParts : p.overhang; return parts?.some((q) => q.turned) ? parts : null; };
function seamItems(places, show, size) {
  if (show.what === "slit") {
    const s = places.slit, out = [];
    if (show.main && s?.line) out.push(lineItem([s.line.map(v3)], "Suggested seam", "Main opening", [v3(s.out).setZ(0.25)], size, false, true));
    return [...out, ...openingItems(places, show, size)];
  }
  const cuts = show.what === "upright" ? (show.bent && places.mother?.upright_bent) || places.upright : show.what === "seams" ? places.mother?.seam_lines || [] : cutsOf(places, show) || [];
  const out = cuts.filter((c) => c.lines.length).map((c, i) => lineItem(c.lines.map((q) => q.map(v3)), show.what === "upright" || cuts.length < 2 ? "Suggested parting line" : show.what === "seams" ? `Suggested ${["first", "second", "third"][i]} seam` : `Suggested cut ${i + 1}`,
    cuts.length < 2 ? "Parting line" : show.what === "seams" ? `Seam ${i + 1}` : `Cut ${i + 1}`, sideways(v3(c.normal)), size, true));
  // seams that meet at the top would have their names on top of each other: the later ones stand where their line is farthest from that
  if (show.what === "seams") for (const x of out.slice(1)) x.at = x.pts.reduce((a, p) => (p.distanceTo(out[0].at) - Math.abs(p.z - out[0].at.z) * 0.5 > a.distanceTo(out[0].at) - Math.abs(a.z - out[0].at.z) * 0.5 ? p : a), x.pts[0]).clone();
  return show.what === "upright" ? [...out, ...openingItems(places, show, size)] : out;
}

// points gathered into the separate places they make up, the biggest first: [[index, ...], ...]
function gather(pts, weight, near) {
  const left = new Set(pts.keys()), out = [], near2 = near * near;
  while (left.size) {
    const q = [left.values().next().value]; left.delete(q[0]);
    for (let k = 0; k < q.length; k++) for (const i of left) if (pts[q[k]].distanceToSquared(pts[i]) < near2) { left.delete(i); q.push(i); }
    out.push([q.reduce((a, i) => a + weight(i), 0), q]);
  }
  return out.sort((a, b) => b[0] - a[0]).map((q) => q[1]);
}
function spotItems(pts, nor, weight, size, name, C) {
  const all = gather(pts, weight, size * 0.06);
  return all.slice(0, MOST_SPOTS).map((q, k) => {
    // look at the thick of it, and rather at a side that faces up than at one underneath
    const some = q.length > 300 ? q.filter((_, a) => a % Math.ceil(q.length / 300) === 0) : q, near2 = (size * 0.1) ** 2;
    const heavy = (i) => q.reduce((a, o) => a + (pts[o].distanceToSquared(pts[i]) < near2 ? weight(o) : 0), 0) * (nor[i].z < -0.3 ? 0.5 : 1);
    const c = some.map((i) => [heavy(i), i]).reduce((a, b) => (b[0] > a[0] ? b : a))[1], at = pts[c], by = q.filter((o) => pts[o].distanceToSquared(at) < near2);
    const d = by.reduce((a, o) => (nor[o].dot(nor[c]) > 0 ? a.addScaledVector(nor[o], weight(o)) : a), new V3()).normalize();
    if (d.z < -0.35) d.setZ(-0.35);
    if (d.lengthSq() < 0.2) d.set(0.5, -1, -0.35);
    // another part in the way: from higher up, or else a little to the side
    const round = (a, up) => { const az = Math.atan2(d.y, d.x) + a * Math.PI / 180, el = up * Math.PI / 180; return new V3(Math.cos(el) * Math.cos(az), Math.cos(el) * Math.sin(az), Math.sin(el)); };
    const ways = [d.clone().normalize(), ...[0, 50, -50].flatMap((a) => [25, 45, 65].map((up) => round(a, up)))], see = ways.find((w) => w.dot(nor[c]) > 0.1 && C.inView(at, nor[c], w));
    return { label: `${name} ${k + 1}`, note: at.z, tag: String(k + 1), tone: MARK.bad, at, pts: by.map((o) => pts[o]), dirs: [see || d], room: 1.8, objs: [] };
  });
}
function thinItems(places, size, tri) {
  const pts = places.thin.map(v3), nor = places.thin.map((p) => new V3(p[3], p[4], p[5])); if (!pts.length) return [];
  const items = spotItems(pts, nor, () => 1, size, "Thin part", seenBy(places, tri));
  items[0].objs.push(redDots(pts, nor, size));
  return items;
}
function redDots(pts, nor, size) {
  const dots = new THREE.InstancedMesh(new THREE.CircleGeometry(size * 0.009, 14),
    new THREE.MeshBasicMaterial({ color: MARK.bad, side: THREE.DoubleSide, transparent: true, opacity: 0.8, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -4 }), pts.length);
  const m = new THREE.Matrix4(), q = new THREE.Quaternion(), one = new V3(1, 1, 1), z = new V3(0, 0, 1);
  pts.forEach((p, i) => dots.setMatrixAt(i, m.compose(p.clone().addScaledVector(nor[i], size * 0.002), q.setFromUnitVectors(z, nor[i]), one)));
  dots.renderOrder = 3; dots.frustumCulled = false;
  return dots;
}
// where each piece that hooks is held, one item for a piece
function hookItems(places, show, size, tri) {
  const C = seenBy(places, tri);
  return (piecesOf(places, show).hooks || []).filter((h) => h.spots.length).map((h) => {
    const pts = h.spots.map(v3), nor = h.spots.map((p) => new V3(p[3], p[4], p[5])), x = spotItems(pts, nor, () => 1, size, "", C)[0];
    return { ...x, label: `Piece ${h.piece}, hooks ${h.depth_mm} mm`, tag: `Piece ${h.piece}`, objs: [redDots(pts, nor, size)] };
  });
}
const seenBy = (places, tri) => catchingOf(tri, Math.sin((places.draft_deg || 2) * Math.PI / 180));
// the triangles that still catch with the engine's pieces for n pieces, each pulled the way it comes off
export function hanging(places, show, tri, bend) { // bend: bendSide of a parting line that follows the shape
  const C = seenBy(places, tri), c = new V3(), hit = [];
  const parts = (piecesOf(places, show).overhang || []).map((p) => ({ caught: C.mask(v3(p.pull).normalize()), hs: p.hs.map(([a, m]) => { const n = v3(m), d = n.dot(v3(a)), w = bend?.same(n, d); return w ? (c) => w * bend.side(c.x, c.y, c.z) >= 0 : (c) => n.dot(c) >= d; }) }));
  for (let i = 0; i < tri.n; i++) {
    c.fromArray(tri.cen, i * 3);
    if (parts.some((p) => p.caught[i] && p.hs.every((on) => on(c)))) hit.push(i);
  }
  return hit;
}
function hangItems(places, show, size, tri, bend) {
  const pos = tri.pos, hit = hanging(places, show, tri, bend);
  if (!hit.length) return [];
  const xyz = new Float32Array(hit.length * 9); hit.forEach((i, k) => xyz.set(pos.subarray(i * 9, i * 9 + 9), k * 9));
  const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.BufferAttribute(xyz, 3));
  const red = new THREE.Mesh(g, new THREE.MeshBasicMaterial({ color: MARK.bad, side: THREE.DoubleSide, transparent: true, opacity: 0.75, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -4 }));
  red.renderOrder = 3;
  // the places from the biggest triangles, few enough to sort through quickly
  const big = hit.length > 3000 ? [...hit].sort((a, b) => tri.area[b] - tri.area[a]).slice(0, 3000) : hit;
  const items = spotItems(big.map((i) => new V3().fromArray(tri.cen, i * 3)), big.map((i) => new V3().fromArray(tri.nor, i * 3)), (k) => tri.area[big[k]], size, "Overhang", seenBy(places, tri));
  items[0].objs.push(red);
  return items;
}

// what a reason's "show" stands for on this model, or an empty list when there is nothing to point at
export function markItems(places, show, size, tri, bend) {
  if (!places || !show) return [];
  if (show.what === "gaps") return gapItems(places, size);
  if (show.what === "thin") return thinItems(places, size, tri);
  if (show.what === "hooks") return hookItems(places, show, size, tri);
  if (show.what === "overhang") return hangItems(places, show, size, tri, bend);
  return seamItems(places, show, size);
}
// the same question without drawing: decides which reasons can be pressed
export function canShow(places, show) {
  if (!places || !show) return false;
  if (show.what === "gaps") return !!places.gaps?.length;
  if (show.what === "thin") return !!places.thin?.length;
  if (show.what === "overhang") return !!piecesOf(places, show).overhang?.length;
  if (show.what === "hooks") return !!piecesOf(places, show).hooks?.length;
  if (show.what === "slit") return !!((show.main && places.slit?.line) || show.limbs.length);
  return !!(show.what === "upright" ? places.upright : show.what === "seams" ? places.mother?.seam_lines : cutsOf(places, show))?.some((c) => c.lines.length);
}

// turn the view to look at items from the first one's own side, with all of them in it
export function frameItems(items, camera, orbit, size) {
  const box = new THREE.Box3(), now = camera.position.clone().sub(orbit.target).normalize();
  items.forEach((x) => x.pts.forEach((p) => box.expandByPoint(p)));
  const dirs = items[0].dirs.map((d) => d.clone().normalize()), d = dirs.reduce((a, b) => (b.dot(now) > a.dot(now) + 0.05 ? b : a));
  if (Math.abs(d.z) > 0.985) d.add(new V3(0, -0.18, 0)).normalize(); // straight up or down has no upright
  const c = box.getCenter(new V3()), r = new V3(0, 0, 1).cross(d).normalize(), u = d.clone().cross(r), q = new V3();
  let w = 0, h = 0, near = 0;
  items.forEach((x) => x.pts.forEach((p) => { q.copy(p).sub(c); w = Math.max(w, Math.abs(q.dot(r))); h = Math.max(h, Math.abs(q.dot(u))); near = Math.max(near, q.dot(d)); }));
  const t = Math.tan(camera.fov * Math.PI / 360), room = items[0].room;
  const far = Math.max(h, w / camera.aspect, size * 0.11 / Math.min(1, camera.aspect)) * room / t + near;
  orbit.target.copy(c); camera.position.copy(c).addScaledVector(d, far); orbit.update();
}
