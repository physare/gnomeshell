// The finished mold pieces of a method, drawn as they will really look: each
// piece from the engine's own geometry (engine/pieces.py), in its own material,
// together or moved apart. It has a canvas and a camera of its own over the 3D
// view, so turning it off leaves that view exactly as it was. It only draws; it
// never changes cuts, settings, results or a build.
import * as THREE from "three";
import { OrbitControls } from "./vendor/OrbitControls.js";

// ---- the colors, all in one place: one for each material, the same in every
// method, the piece list, a saved picture and the build sheet. Picked to stay
// apart from each other for color-blind eyes too (engine/tests/test_pieces.py
// checks that), and from the view's red for faces that catch and blue for gaps.
// They tell materials apart; they aren't a claim about a brand's own color.
// grain: the surface (see GRAIN), rough and bump: how it takes light, clear:
// how much light comes through.
export const MATERIALS = {
  latex: { name: "Latex", color: "#f2991f", grain: 0, rough: 0.36, bump: 0, clear: 0.42 },
  urethane: { name: "Urethane rubber", color: "#7a3cc0", grain: 0, rough: 0.3, bump: 0, clear: 0.08 },
  silicone: { name: "Silicone", color: "#ff9fce", grain: 0, rough: 0.44, bump: 0, clear: 0.22 },
  printed: { name: "Printed plastic", color: "#0e6468", grain: 1, rough: 0.62, bump: 0.5, clear: 0 },
  plaster: { name: "Plaster", color: "#fbfaf5", grain: 2, rough: 0.96, bump: 0.5, clear: 0 },
  bandage: { name: "Plaster bandage", color: "#dcc596", grain: 3, rough: 0.95, bump: 1, clear: 0 },
  paste: { name: "Troweled plastic", color: "#5f2c18", grain: 4, rough: 0.55, bump: 1, clear: 0 },
  fiberglass: { name: "Fiberglass", color: "#aef020", grain: 5, rough: 0.3, bump: 0.8, clear: 0 },
  cast: { name: "Cast", color: "#8a9199", grain: 6, rough: 0.92, bump: 0.7, clear: 0 },
  original: { name: "Original", color: "#2b3566", grain: 0, rough: 0.6, bump: 0, clear: 0 },
};
const SHADES = [0, -0.055, 0.05, -0.1, 0.09, -0.03, 0.025]; // pieces of one material side by side: the same color, a touch darker or lighter
export function shadeOf(material, k) {
  const c = new THREE.Color(MATERIALS[material].color), h = c.getHSL({}, THREE.SRGBColorSpace), d = SHADES[k % SHADES.length];
  return c.setHSL(h.h, h.s, Math.min(0.96, Math.max(0.05, h.l + (h.l > 0.9 ? -Math.abs(d) : d))), THREE.SRGBColorSpace);
}

const V3 = THREE.Vector3;
const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const smooth = (x) => { const t = Math.min(1, Math.max(0, x)); return t * t * (3 - 2 * t); };
// where a piece has moved to at share s of the slider (pieces.py shift is the same)
export function shift(q, s, out = new V3()) {
  out.set(0, 0, 0);
  for (const m of q.moves) out.addScaledVector(new V3(...m.pull), m.far * smooth((s - m.start) / (m.end - m.start)));
  return out;
}

// ------------------------------------------------------------ surfaces
const GRAIN = `
uniform float uSize; uniform float uBump;
varying vec3 vObj; varying vec3 vObjN;
float h31(vec3 p){ p = fract(p * 0.1031); p += dot(p, p.zyx + 31.32); return fract((p.x + p.y) * p.z); }
float n3(vec3 p){ vec3 i = floor(p), f = fract(p); f = f*f*(3.0-2.0*f);
  return mix(mix(mix(h31(i),h31(i+vec3(1,0,0)),f.x),mix(h31(i+vec3(0,1,0)),h31(i+vec3(1,1,0)),f.x),f.y),
             mix(mix(h31(i+vec3(0,0,1)),h31(i+vec3(1,0,1)),f.x),mix(h31(i+vec3(0,1,1)),h31(i+vec3(1,1,1)),f.x),f.y),f.z); }
float fbm(vec3 p){ return 0.5*n3(p) + 0.25*n3(p*2.03) + 0.125*n3(p*4.1) + 0.0625*n3(p*8.3); }
vec2 flatAt(vec3 p, vec3 n){ vec3 a = abs(n); return a.z > a.x && a.z > a.y ? p.xy : a.x > a.y ? p.yz : p.xz; }
float strands(vec2 p, float a){ float c = cos(a), s = sin(a); p = mat2(c,-s,s,c) * p; float k = floor(p.y); float w = h31(vec3(k, floor(p.x * 0.09 + h31(vec3(k, 7., 1.))), a));
  return smoothstep(0.5, 0.15, abs(fract(p.y) - 0.5)) * step(0.62, w); }
float fadeAt(float f){ return 1.0 - smoothstep(0.25, 0.7, f); } // a pattern finer than the screen fades out instead of shimmering
// how high the surface stands here, in mm, and in y how much darker it is
vec2 grainAt(){
  vec3 p = vObj * 200.0 / uSize; vec2 q = flatAt(p, vObjN);
  #if GRAIN == 1
    float z = p.z * 1.1, f = fwidth(z); return vec2(0.10 * sin(z * 6.2832) * fadeAt(f * 1.6), 0.0);
  #elif GRAIN == 2
    return vec2(0.32 * fbm(p * 0.55) + 0.08 * n3(p * 3.0), 0.10 * fbm(p * 0.12) + 0.12 * smoothstep(0.78, 0.9, n3(p * 1.3)));
  #elif GRAIN == 3
    vec2 g = q * 0.85 + 0.5 * vec2(fbm(p * 0.07), fbm(p.zxy * 0.07 + 5.0)); float f = fadeAt(max(fwidth(g.x), fwidth(g.y))); vec2 w = abs(fract(g) - 0.5);
    float weave = max(smoothstep(0.34, 0.12, w.x), smoothstep(0.34, 0.12, w.y));
    return vec2(0.16 * weave * f + 0.8 * fbm(p * 0.11), (0.16 * (1.0 - weave)) * f + 0.2 * fbm(p * 0.08));
  #elif GRAIN == 4
    return vec2(0.9 * fbm(vec3(q.x * 0.05, q.y * 0.32, p.z * 0.03)) + 0.12 * n3(p * 1.4), 0.22 * fbm(vec3(q.x * 0.06, q.y * 0.4, 1.0)));
  #elif GRAIN == 5
    vec2 g = q * 1.25; float f = fadeAt(max(fwidth(g.x), fwidth(g.y))), s = max(max(strands(g, 0.3), strands(g + 9.0, 1.4)), max(strands(g + 21.0, 2.3), strands(g + 5.0, 0.9)));
    return vec2(0.16 * s * f + 0.25 * fbm(p * 0.2), 0.30 * (1.0 - s) * f + 0.18 * fbm(p * 0.09));
  #elif GRAIN == 6
    float pit = smoothstep(0.80, 0.88, n3(p * 0.9)); return vec2(0.3 * fbm(p * 0.9) - 0.5 * pit, 0.16 * fbm(p * 0.22) + 0.10 * h31(floor(p * 3.2)) + 0.3 * pit);
  #else
    return vec2(0.0);
  #endif
}
vec3 bumped(vec3 pos, vec3 n, float h){ vec3 sx = dFdx(pos), sy = dFdy(pos), r1 = cross(sy, n), r2 = cross(n, sx); float det = dot(sx, r1);
  vec3 g = sign(det) * (dFdx(h) * r1 + dFdy(h) * r2); return normalize(abs(det) * n - g); }`;

function surface(material, color, size) {
  const M = MATERIALS[material];
  const mat = new THREE.MeshPhysicalMaterial({ color, roughness: M.rough, metalness: 0, clearcoat: ["fiberglass"].includes(material) ? 0.5 : 0, clearcoatRoughness: 0.25 });
  if (M.clear) Object.assign(mat, { thickness: size * 0.012, ior: 1.4, attenuationColor: color.clone(), attenuationDistance: size * 0.02, specularIntensity: 0.8 });
  mat.userData = { clear: M.clear, u: { uSize: { value: size }, uBump: { value: M.bump * size / 200 } } };
  mat.defines = { ...mat.defines, GRAIN: M.grain };
  mat.onBeforeCompile = (s) => {
    Object.assign(s.uniforms, mat.userData.u);
    s.vertexShader = s.vertexShader.replace("#include <common>", "#include <common>\nvarying vec3 vObj; varying vec3 vObjN;").replace("#include <begin_vertex>", "#include <begin_vertex>\nvObj = position; vObjN = normal;");
    s.fragmentShader = s.fragmentShader.replace("#include <common>", `#include <common>\n${GRAIN}`)
      .replace("#include <color_fragment>", "#include <color_fragment>\nvec2 gr = grainAt(); diffuseColor.rgb *= 1.0 - gr.y;")
      .replace("#include <normal_fragment_maps>", "#include <normal_fragment_maps>\nif (uBump > 0.0) normal = bumped(-vViewPosition, normal, gr.x * uBump);");
  };
  mat.customProgramCacheKey = () => `pieces${M.grain}`;
  return mat;
}

// a small photo studio to be lit by: a big soft light overhead, one at the side, a dim room
function studio(renderer) {
  const sc = new THREE.Scene(), box = (w, h, d, x, y, z, v) => { const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), new THREE.MeshBasicMaterial({ color: new THREE.Color(v, v, v * 1.02) })); m.position.set(x, y, z); sc.add(m); };
  const room = new THREE.Mesh(new THREE.BoxGeometry(20, 20, 20), new THREE.MeshBasicMaterial({ color: new THREE.Color(0.42, 0.43, 0.45), side: THREE.BackSide })); sc.add(room);
  box(9, 9, 0.2, 1, -1, 9.5, 5.5); box(0.2, 7, 8, -9.5, -2, 3, 3.2); box(6, 0.2, 6, 4, -9.6, 2.5, 2.2); box(20, 20, 0.2, 0, 0, -9.7, 0.3);
  const p = new THREE.PMREMGenerator(renderer), t = p.fromScene(sc, 0.03);
  p.dispose(); sc.traverse((m) => { m.geometry?.dispose(); m.material?.dispose(); });
  return t.texture;
}
function backdrop(top, low) {
  const c = document.createElement("canvas"); c.width = 4; c.height = 256;
  const g = c.getContext("2d"), f = g.createLinearGradient(0, 0, 0, 256); f.addColorStop(0, top); f.addColorStop(1, low); g.fillStyle = f; g.fillRect(0, 0, 4, 256);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
}

// ------------------------------------------------------------ the view
export class PiecesView {
  constructor(canvas) {
    this.canvas = canvas;
    const R = this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, stencil: true });
    R.setPixelRatio(Math.min(devicePixelRatio, 2));
    R.toneMapping = THREE.NeutralToneMapping; R.toneMappingExposure = 0.92;
    R.shadowMap.enabled = true; R.shadowMap.type = THREE.PCFShadowMap;
    R.localClippingEnabled = true;
    R.transmissionResolutionScale = 0.6;
    this.scene = new THREE.Scene(); this.scene.environment = studio(R); this.scene.environmentIntensity = 0.88;
    this.dark = backdrop("#4d5359", "#33383c"); this.light = backdrop("#ffffff", "#ffffff"); this.scene.background = this.dark;
    this.camera = new THREE.PerspectiveCamera(28, 1, 1, 20000); this.camera.up.set(0, 0, 1);
    this.orbit = new OrbitControls(this.camera, canvas); this.orbit.enableDamping = true; this.orbit.dampingFactor = 0.12;
    this.orbit.addEventListener("change", () => { this.dirty = 2; });
    const key = this.key = new THREE.DirectionalLight(0xffffff, 1.75); key.castShadow = true; key.shadow.mapSize.set(2048, 2048); key.shadow.radius = 7; key.shadow.normalBias = 0.6;
    this.scene.add(key, key.target);
    this.floor = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.ShadowMaterial({ opacity: 0.34 })); this.floor.receiveShadow = true; this.scene.add(this.floor);
    this.group = new THREE.Group(); this.scene.add(this.group);
    this.s = 0; this.cut = { way: "off", at: 0.5 }; this.items = []; this.picked = null; this.dirty = 2; this.box = new THREE.Box3(new V3(-1, -1, 0), new V3(1, 1, 1));
    this.lost = false; canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); this.lost = true; }); canvas.addEventListener("webglcontextrestored", () => { this.lost = false; this.scene.environment = studio(R); this.dirty = 2; });
  }
  resize() {
    const r = this.canvas.parentElement.getBoundingClientRect(); if (!r.width || !r.height) return;
    this.renderer.setSize(r.width, r.height, false);
    this.camera.aspect = r.width / r.height; this.camera.updateProjectionMatrix(); this.dirty = 2;
  }
  clear() { this.items.forEach((x) => { x.mesh.geometry.dispose(); x.mesh.material.dispose(); x.cap?.forEach((m) => m.material.dispose()); }); this.group.clear(); this.items = []; this.dirty = 2; }
  // pieces with their files read: [{...piece, geo}]
  put(list, size) {
    const had = new Map(this.items.map((x) => [x.q.name, x.on]));
    this.clear(); this.size = size;
    const count = {}, shared = new Map();
    this.items = list.map((q) => {
      const k = count[q.material] = (count[q.material] ?? -1) + 1, color = shadeOf(q.material, k);
      const mesh = new THREE.Mesh(q.geo, surface(q.material, color, size));
      mesh.castShadow = mesh.receiveShadow = true; mesh.userData.name = q.name;
      if (q.opens?.length) this.opening(mesh, q.opens);
      this.group.add(mesh);
      return { q, mesh, color, on: had.get(q.name) ?? q.shown };
    });
    this.apply();
  }
  // how the two sides of a slit spread as the skin opens: the lips part, the back stays
  opening(mesh, opens) {
    const p = mesh.geometry.attributes.position, d = new Float32Array(p.count * 3), v = new V3(), H = this.size;
    for (const o of opens) {
      const at = new V3(...o.point), out = new V3(...o.out), up = new V3(...o.along), n = up.clone().cross(out).normalize(), long = Math.max(1, o.to - o.from);
      const wide = 0.1 * Math.min(H, long * 1.4), reach = 0.2 * Math.min(H, long * 2);
      // how far in the front wall can move at each height: up to the wall behind it, or to where the cut ends
      const N = 60, bins = Array.from({ length: N }, () => []), bin = (h) => Math.min(N - 1, Math.max(0, Math.floor((h - o.from) / long * N)));
      for (let i = 0; i < p.count; i++) { v.fromBufferAttribute(p, i).sub(at); const h = v.dot(up); if (h <= o.to && h >= o.from - 1 && Math.abs(v.dot(n)) < Math.max(3, 2 * o.wide)) bins[bin(h)].push(v.dot(out)); }
      const wall = bins.map((q) => { q.sort((x, y) => y - x); if (!q.length) return null; let k = 1; while (k < q.length && q[k - 1] - q[k] < Math.max(4, o.skin * 1.6)) k++; return [o.flap ? (k < q.length ? q[k - 1] + o.skin : q[0] - o.flap) : q[0], Math.max(k < q.length ? q[k] : q.at(-1), o.deep)]; });
      const near = wall.map((w, i) => { let f = null; for (let j = Math.max(0, i - 2); j <= Math.min(N - 1, i + 2); j++) if (wall[j]) f = f ? [Math.min(f[0], wall[j][0]), Math.max(f[1], wall[j][1])] : [...wall[j]]; return f; });
      for (let i = 0; i < p.count; i++) {
        v.fromBufferAttribute(p, i).sub(at); const h = v.dot(up), c = v.dot(n), a = v.dot(out), w0 = h < o.to && h > o.from - 1 && near[bin(h)]; if (!w0) continue;
        const u = Math.min(1, Math.max(0, (o.to - h) / long)), open = o.own ? Math.sqrt(Math.sin(Math.PI * u)) : Math.pow(u, 0.6), from = w0[1] + 0.08 * Math.max(4, w0[0] - w0[1]);
        const w = wide * (o.own ? 0.6 : 1) * open * Math.exp(-((c / reach) ** 2)) * smooth((a - from) / Math.max(4, (w0[0] - from) * 0.8)) * Math.min(1, Math.max(-1, c / (o.wide * 0.5)));
        const fan = o.flap && a > w0[0] ? 1 + 0.7 * (a - w0[0]) / o.flap : 1; // the two leaves of a flap spread like a book
        d[i * 3] += n.x * w * fan; d[i * 3 + 1] += n.y * w * fan; d[i * 3 + 2] += n.z * w * fan;
      }
    }
    mesh.geometry.morphAttributes.position = [new THREE.BufferAttribute(d, 3)]; mesh.geometry.morphTargetsRelative = true; mesh.updateMorphTargets();
  }
  seen(x, s = this.s) { return x.on && !(x.q.only === "apart" && s < 0.55); }
  apply() { // everything that follows from the slider, the list and the cut
    const box = new THREE.Box3(), b = new THREE.Box3(), off = new V3();
    for (const x of this.items) {
      const m = x.mesh; shift(x.q, this.s, m.position); m.visible = this.seen(x);
      if (m.morphTargetInfluences) m.morphTargetInfluences[0] = 0.12 + 0.88 * smooth((this.s - 0.15) / 0.5);
      if (m.visible) box.union(b.set(new V3(...x.q.lo), new V3(...x.q.hi)).translate(off.copy(m.position)));
      const u = m.material, cut = this.cut.way !== "off";
      u.transmission = cut ? 0 : u.userData.clear;
      if (!!u.clippingPlanes !== cut) u.needsUpdate = true;
      u.clippingPlanes = cut ? [x.plane = this.plane(m.position)] : null; u.clipShadows = cut;
      this.capped(x, cut && m.visible);
      u.emissive.copy(x.color); u.emissiveIntensity = this.picked?.includes(x.q.name) ? 0.32 : 0;
    }
    if (box.isEmpty()) box.set(new V3(-1, -1, 0), new V3(1, 1, 1));
    this.box = box;
    const c = box.getCenter(new V3()), r = box.getSize(new V3()).length() / 2, k = this.key;
    k.target.position.copy(c); k.position.copy(c).add(new V3(-0.42, -0.55, 1.5).normalize().multiplyScalar(r * 3)); k.target.updateMatrixWorld();
    Object.assign(k.shadow.camera, { left: -r, right: r, top: r, bottom: -r, near: r * 0.5, far: r * 6 }); k.shadow.camera.updateProjectionMatrix();
    k.shadow.normalBias = r / 700; k.shadow.needsUpdate = true;
    this.floor.scale.setScalar(r * 14); this.floor.position.set(c.x, c.y, box.min.z - r * 0.002);
    this.dirty = 2;
  }
  // the face of the cut: the plane drawn where it is inside the solid, which is where
  // more of the solid's back sides than front sides lie behind it
  capped(x, on) {
    if (!x.cap) {
      if (!on) return;
      const count = (side, op) => { const m = new THREE.Mesh(x.mesh.geometry, new THREE.MeshBasicMaterial({ side, colorWrite: false, depthWrite: false, depthTest: false, stencilWrite: true, stencilFunc: THREE.AlwaysStencilFunc, stencilFail: op, stencilZFail: op, stencilZPass: op }));
        if (x.mesh.morphTargetInfluences) m.morphTargetInfluences = x.mesh.morphTargetInfluences; x.mesh.add(m); return m; };
      const k = this.items.indexOf(x), Z = THREE.ZeroStencilOp;
      const face = new THREE.Mesh(this.sheet ||= new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial({ color: x.color.clone().multiplyScalar(0.8), side: THREE.DoubleSide, stencilWrite: true, stencilRef: 0, stencilFunc: THREE.NotEqualStencilFunc, stencilFail: Z, stencilZFail: Z, stencilZPass: Z }));
      x.cap = [count(THREE.BackSide, THREE.IncrementWrapStencilOp), count(THREE.FrontSide, THREE.DecrementWrapStencilOp), face];
      x.cap[0].renderOrder = x.cap[1].renderOrder = 10 + 2 * k; face.renderOrder = 11 + 2 * k;
      face.onAfterRender = (R) => R.clearStencil();
      this.group.add(face);
    }
    x.cap.forEach((m) => { m.visible = on; });
    if (!on) return;
    x.cap[0].material.clippingPlanes = x.cap[1].material.clippingPlanes = [x.plane];
    const f = x.cap[2]; f.scale.setScalar(this.size * 8); x.plane.projectPoint(x.mesh.position, f.position); f.quaternion.setFromUnitVectors(new V3(0, 0, 1), x.plane.normal);
    f.material.color.copy(x.color).multiplyScalar(this.picked?.includes(x.q.name) ? 1.15 : 0.8);
  }
  plane(off) { // the cut goes through the same place in every piece, wherever the piece has moved to
    const w = this.cut.way, n = w === "front" ? new V3(0, 1, 0) : w === "side" ? new V3(-1, 0, 0) : new V3(0, 0, -1), lo = this.all().min, hi = this.all().max;
    const a = n.dot(lo), b = n.dot(hi), at = Math.min(a, b) + (Math.abs(b - a)) * (w === "front" ? this.cut.at : 1 - this.cut.at) + 0.013;
    return new THREE.Plane(n, -(n.dot(off) + at));
  }
  all() { if (this._all?.of !== this.items) { const b = new THREE.Box3(); this.items.filter((x) => x.q.role !== "cup").forEach((x) => b.expandByPoint(new V3(...x.q.lo)).expandByPoint(new V3(...x.q.hi))); this._all = b; b.of = this.items; } return this._all; }
  spread(s) { // keep everything in view, at the zoom the person chose
    if (!this.items.length) { this.s = s; return; }
    const was = this.box, r0 = was.getSize(new V3()).length(), c0 = was.getCenter(new V3());
    this.s = s; this.apply(); this.follow(c0, r0);
  }
  follow(c0, r0) {
    const k = this.box.getSize(new V3()).length() / r0, d = this.box.getCenter(new V3()).sub(c0), t = this.orbit.target, v = this.camera.position.clone().sub(t).multiplyScalar(k);
    t.add(d); this.camera.position.copy(t).add(v); this.orbit.update(); this.dirty = 2;
  }
  best() { // from where most can be seen once it's apart: not behind a piece that comes toward you, and on to the opening of a slit
    let best = null;
    for (let i = 0; i < 24; i++) {
      const a = (i + 0.5) * Math.PI / 12, d = new V3(Math.cos(a), Math.sin(a), 0); let bad = 0.12 * (1 + Math.sin(a - 0.5)); // rather from the front when it's all the same
      for (const { q } of this.items) {
        const m = q.moves[0]; if (m) bad += Math.max(0, d.x * m.pull[0] + d.y * m.pull[1]) ** 4 * (["shell", "wall", "base", "half", "rubber"].includes(q.role) ? 1 : 0.2) + 0.25 * Math.max(0, -(d.x * m.pull[0] + d.y * m.pull[1])) ** 4;
        for (const o of q.opens || []) bad -= 1.1 * Math.max(0, d.x * o.out[0] + d.y * o.out[1]);
      }
      if (!best || bad < best[0]) best = [bad, d];
    }
    return best[1].setZ(0.4);
  }
  frame(dir) { // look at everything that's out, from dir (or from where it's looked at now)
    const cam = this.camera, c = this.box.getCenter(new V3()), v = (dir ? dir.clone() : cam.position.clone().sub(this.orbit.target)).normalize(), rt = new V3(0, 0, 1).cross(v).normalize(), up = v.clone().cross(rt), t = Math.tan(cam.fov * Math.PI / 360), q = new V3();
    let far = 0;
    for (const x of this.items) if (x.mesh.visible) for (let i = 0; i < 8; i++) {
      q.set(i & 1 ? x.q.hi[0] : x.q.lo[0], i & 2 ? x.q.hi[1] : x.q.lo[1], i & 4 ? x.q.hi[2] : x.q.lo[2]).add(x.mesh.position).sub(c);
      far = Math.max(far, q.dot(v) + Math.max(Math.abs(q.dot(up)), Math.abs(q.dot(rt)) / cam.aspect) / t);
    }
    far = Math.max(far, 1) * 1.1;
    this.orbit.target.copy(c); cam.position.copy(c).addScaledVector(v, far); this.orbit.update(); this.dirty = 2;
  }
  render() {
    this.orbit.update();
    if (!this.dirty || this.lost) return;
    this.dirty--;
    this.draw(this.camera);
  }
  draw(cam) {
    const r = this.box.getSize(new V3()).length() * 0.55, d = cam.position.distanceTo(this.box.getCenter(new V3())); // only as deep as it has to be, so thin layers stay apart
    cam.near = Math.max(d - r, r * 0.02); cam.far = d + r * 8; cam.updateProjectionMatrix(); cam.updateMatrixWorld();
    this.renderer.render(this.scene, cam);
  }
  hit(e) {
    const r = this.canvas.getBoundingClientRect(), ray = new THREE.Raycaster();
    ray.setFromCamera(new THREE.Vector2((e.clientX - r.left) / r.width * 2 - 1, 1 - (e.clientY - r.top) / r.height * 2), this.camera);
    const h = ray.intersectObjects(this.items.filter((x) => x.mesh.visible).map((x) => x.mesh), false).find((q) => { const x = this.items.find((i) => i.mesh === q.object); return this.cut.way === "off" || x.plane.distanceToPoint(q.point) > 0; });
    return h ? h.object.userData.name : null;
  }
  // a clean picture on white, w by h, as it stands now (or at share s, from dir)
  shoot(w, h, { s, dir } = {}) {
    const R = this.renderer, was = { s: this.s, pos: this.camera.position.clone(), at: this.orbit.target.clone(), picked: this.picked, asp: this.camera.aspect, pr: R.getPixelRatio() };
    const c = document.createElement("canvas"); c.width = w; c.height = h;
    this.picked = null; if (s != null) this.s = s;
    this.apply(); this.scene.background = this.light; this.floor.material.opacity = 0.2;
    R.setPixelRatio(1); R.setSize(w, h, false); this.camera.aspect = w / h; this.camera.updateProjectionMatrix();
    this.frame(dir);
    this.draw(this.camera); c.getContext("2d").drawImage(this.canvas, 0, 0, w, h);
    this.scene.background = this.dark; this.floor.material.opacity = 0.34;
    Object.assign(this, { s: was.s, picked: was.picked }); R.setPixelRatio(was.pr);
    this.camera.position.copy(was.pos); this.orbit.target.copy(was.at); this.orbit.update(); this.apply(); this.resize();
    this.dirty = 0; this.draw(this.camera); this.dirty = 2; // nothing of the picture is left on the screen
    return c;
  }
}

async function readPiece(q) {
  const r = await fetch(q.url); if (!r.ok) throw new Error("The preview's files are gone. Show it again.");
  const b = await r.arrayBuffer(), n = new DataView(b).getUint32(0, true), g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(b, 4, n * 3), 3));
  g.setAttribute("normal", new THREE.InterleavedBufferAttribute(new THREE.InterleavedBuffer(new Int8Array(b, 4 + n * 12, n * 4), 4), 3, 0, true));
  return { ...q, geo: g };
}

// the picture with its key under it: each material's color and name
function withKey(shot, title, mats, big = 1) {
  const c = document.createElement("canvas"), g = c.getContext("2d"), k = shot.width / 1600 * big, pad = 48 * k, font = (w, s) => `${w} ${s * k}px Inter, "Segoe UI", sans-serif`;
  g.font = font(400, 24);
  const rows = [[]], head = title ? 84 * k : 0; let x = pad;
  for (const m of mats) { const w = 34 * k + g.measureText(m.name).width + 36 * k; if (x + w > shot.width - pad && rows.at(-1).length) { rows.push([]); x = pad; } rows.at(-1).push({ ...m, x }); x += w; }
  c.width = shot.width; c.height = shot.height + head + rows.length * 44 * k + pad * 0.6;
  g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height); g.drawImage(shot, 0, head);
  g.fillStyle = "#1b1d20"; g.font = font(500, 30); g.textBaseline = "middle"; g.fillText(title, pad, 50 * k, c.width - 2 * pad);
  g.font = font(400, 24);
  rows.forEach((r, i) => r.forEach((m) => {
    const y = head + shot.height + (i + 0.5) * 44 * k;
    g.fillStyle = m.color; g.strokeStyle = "#00000055"; g.lineWidth = 1.5 * k; g.beginPath(); g.roundRect(m.x, y - 11 * k, 22 * k, 22 * k, 5 * k); g.fill(); g.stroke();
    g.fillStyle = "#1b1d20"; g.fillText(m.name, m.x + 34 * k, y + k);
  }));
  return c;
}

// ------------------------------------------------------------ the panel over the view
// ctx: what app.js gives it: api, toast, icon(show), methods(), args(method, choice), scan(), measured(), again()
export function initPieces(root, ctx) {
  const $ = (s) => root.querySelector(s), P = { on: false, method: null, choice: {}, id: null, key: null, look: null, state: "", timer: 0, seq: 0, args: null, stale: false, shots: {} };
  root.innerHTML = `<div class="pv-in">
    <div class="pv-side" aria-label="Mold pieces">
      <div class="pv-block"><div class="row-label">Method</div><div class="pills" id="pvMethods" role="group" aria-label="Method"></div></div>
      <div class="pv-block"><div class="pv-head"><span class="row-label">Pieces</span><button type="button" class="btn sm" id="pvAll" title="Back to the pieces that were out at the start">Reset</button></div><div class="pv-list" id="pvList" role="list"></div></div>
      <div class="pv-block" id="pvOpts"></div>
      <ul class="adv-list" id="pvNotes"></ul>
    </div>
    <div class="pv-main"><div class="pv-stage">
      <canvas id="pvGl" role="img" aria-label="Preview of the mold pieces"></canvas>
      <div class="pv-top"><div class="pv-title"><span class="strong" id="pvTitle"></span><span class="chip warn" id="pvStale" hidden>Out of date</span><button type="button" class="btn sm" id="pvAgain" hidden>Update</button></div>
        <div class="pv-acts"><button type="button" class="btn sm" id="pvSave">Save picture</button><button type="button" class="btn sm" id="pvClose">Close preview</button></div></div>
      <div class="pv-wait" id="pvWait" role="status" hidden><div class="spinner sm" aria-hidden="true"></div><span id="pvSay"></span><button type="button" class="btn sm" id="pvStop">Cancel</button></div>
      <div class="pv-bad" id="pvBad" role="alert" hidden></div>
    </div>
      <div class="pv-bar" id="pvBar">
        <label class="slider" for="pvApart">Pull apart<input id="pvApart" type="range" min="0" max="100" step="1" value="0"><span class="mono" id="pvApartV">0%</span></label>
        <div class="pv-cut"><span class="row-label">Cutaway</span><div class="pills" id="pvCut" role="group" aria-label="Cutaway"><button type="button" data-v="off">Off</button><button type="button" data-v="front">Front</button><button type="button" data-v="side">Side</button><button type="button" data-v="top">Top</button></div>
          <input id="pvCutAt" type="range" min="2" max="98" step="1" value="50" aria-label="Where the cutaway goes" hidden></div>
      </div>
    </div></div>`;
  let view = null;
  const press = (sel, v) => root.querySelectorAll(`${sel} button`).forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === v)));
  const start = () => { if (!view) { view = new PiecesView($("#pvGl")); new ResizeObserver(() => { const r0 = view.camera.aspect; view.resize(); if (P.look && Math.abs(r0 - view.camera.aspect) > 0.01) view.frame(); }).observe($(".pv-stage")); hookView(); } view.resize(); return view; };

  function hookView() {
    let down = null;
    const cv = $("#pvGl");
    cv.addEventListener("pointerdown", (e) => { down = [e.clientX, e.clientY]; });
    cv.addEventListener("pointerup", (e) => { if (!down || e.button || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 4) return; pick(view.hit(e), true); });
    cv.addEventListener("dblclick", () => view.frame());
    cv.addEventListener("contextmenu", (e) => e.preventDefault());
  }
  function pick(name, scroll) {
    const row = name && setOf(view.items.find((x) => x.q.name === name)).map((x) => x.q.name);
    name = row ? row[0] : null;
    view.picked = !name || view.picked?.[0] === name ? null : row; view.apply(); list();
    if (scroll && name) root.querySelector(`[data-row="${name}"]`)?.scrollIntoView({ block: "nearest" });
  }
  // a picture of a method at its best, for its build sheet: the pieces a little apart
  const matsOf = (s = view.s) => [...new Set(view.items.filter((x) => view.seen(x, s)).map((x) => x.q.material))].map((m) => ({ name: name(m) + (view.items.some((x) => x.q.material === m && x.q.approx && view.seen(x, s)) ? " (approximate)" : ""), color: MATERIALS[m].color }));
  const name = (m) => (m === "cast" ? ctx.casting() : MATERIALS[m].name);

  // the flange's parts, feet and clips are one row: they are used together
  const setOf = (x) => (x.q.role === "flange" ? view.items.filter((q) => q.q.role === "flange") : [x]);
  function list() {
    const items = (view?.items || []).filter((x) => setOf(x)[0] === x);
    $("#pvList").innerHTML = items.map((x) => `<div class="pv-row${x.on ? "" : " off"}${view.picked?.includes(x.q.name) ? " sel" : ""}" role="listitem" data-row="${x.q.name}">
      <button type="button" class="pv-name" data-pick="${x.q.name}" aria-pressed="${!!view.picked?.includes(x.q.name)}"><i class="sw" style="background:#${x.color.getHexString()}" aria-hidden="true"></i><span><span>${esc(setOf(x).length > 1 ? "Printed flange" : x.q.label)}</span><span class="faint small">${x.q.material === "original" ? "As loaded" : esc(name(x.q.material))}${setOf(x).length > 1 ? `, ${setOf(x).length} parts` : ""}${x.q.approx ? '<span class="pv-approx">Approximate</span>' : ""}</span></span></button>
      ${x.q.approx || x.q.about ? `<span class="help" tabindex="0" role="img" aria-label="Help" data-tip="${esc(x.q.approx || x.q.about)}">?</span>` : "<span></span>"}
      <button type="button" class="pv-only" data-only="${x.q.name}">Only</button>
      <button type="button" class="ol-eye" data-eye="${x.q.name}" aria-pressed="${x.on}" title="${x.on ? "Hide" : "Show"} ${esc(x.q.label)}" aria-label="${x.on ? "Hide" : "Show"} ${esc(x.q.label)}">${ctx.icon(x.on)}</button></div>`).join("");
  }
  function options() {
    const o = P.args?.options || {}, row = (label, id, list, now, tip) => (list.length < 2 ? "" : `<div class="row-label">${label}${tip ? ` <span class="help" tabindex="0" role="img" aria-label="Help" data-tip="${esc(tip)}">?</span>` : ""}</div><div class="pills" role="group" aria-label="${label}" data-choice="${id}">${list.map((x) => `<button type="button" data-v="${x.id}" aria-pressed="${x.id === now}">${esc(x.name)}</button>`).join("")}</div>`);
    $("#pvOpts").innerHTML = row("Mother mold", "mother", o.mothers || [], P.args?.mother) +
      row("Cuts", "cuts", o.cuts || [], P.args?.cuts_from, "Yours: the cuts on the Cuts tab. Suggested: the ones the Mold advisor recommends for this method. Looking at them here changes nothing on the Cuts tab.") +
      row("Loaded model", "model", o.models || [], P.args?.model, "Original: the skin is drawn over the model as loaded. Finished skin: the model is a scan of the skin itself, and what is inside it is worked out from the material's thickness. This choice is for the preview only.");
    $("#pvMethods").innerHTML = ctx.methods().map((m) => `<button type="button" data-v="${m.id}" aria-pressed="${m.id === P.method}">${esc(m.name)}</button>`).join("");
  }
  function say() {
    const run = P.state === "running";
    $("#pvWait").hidden = !run; $("#pvWait").classList.toggle("mid", run && !P.look);
    $("#pvStale").hidden = $("#pvAgain").hidden = !P.stale || run;
    $("#pvBad").hidden = !P.bad; $("#pvBad").textContent = P.bad || "";
    $("#pvBar").hidden = $("#pvSave").hidden = $("#pvAll").hidden = !P.look;
    const m = ctx.methods().find((x) => x.id === P.method), mo = P.args?.options?.mothers?.find((x) => x.id === P.args.mother);
    $("#pvTitle").textContent = P.title = [m?.name, mo && `${mo.name} mother mold`].filter(Boolean).join(" · ");
    $("#pvNotes").innerHTML = (P.look?.notes || []).map((t) => `<li class="less"><span>${ctx.text(t)}</span></li>`).join("");
  }
  async function show(look, fresh) {
    const seq = P.seq, geo = await Promise.all(look.pieces.map(readPiece));
    if (seq !== P.seq || !P.on) { geo.forEach((q) => q.geo.dispose()); return false; }
    const first = !P.look || fresh; P.look = look;
    if (fresh) view.items = (view.clear(), []);
    view.put(geo, look.size); list(); say();
    if (first) view.frame(view.best());
    return true;
  }
  async function ask(fresh) { // show the method as things stand now: kept if nothing changed, else worked out in the background
    const seq = ++P.seq; clearTimeout(P.timer);
    P.bad = null; P.stale = false;
    if (fresh) { P.look = null; view.clear(); view.picked = null; }
    let args;
    try { args = ctx.args(P.method, P.choice[P.method] || {}); } catch (e) { P.state = "failed"; P.bad = e.message; options(); list(); say(); return; }
    P.args = args; P.key = JSON.stringify(args.body); P.state = "running"; $("#pvSay").textContent = "Starting";
    options(); list(); say();
    let shown = 0, first = true;
    try {
      let j = await ctx.api("/api/pieces", args.body);
      for (;;) {
        if (seq !== P.seq) return;
        P.id = j.id;
        if (j.look && j.look.rev !== shown) { shown = j.look.rev; if (!await show(j.look, first && fresh)) return; first = false; }
        if (j.state !== "running") break;
        $("#pvSay").textContent = j.progress || "Working";
        await new Promise((r) => { P.timer = setTimeout(r, 350); });
        if (seq !== P.seq) return;
        j = await ctx.api(`/api/pieces?id=${j.id}`);
      }
      P.state = j.state; if (j.state === "failed") P.bad = j.error; else if (j.state !== "done") P.stale = !!P.look;
      if (j.state === "done") P.took = j;
    } catch (e) { if (seq !== P.seq) return; P.state = "failed"; P.bad = e.message; }
    if (P.state === "done") keepShot();
    say();
  }
  function keepShot() { // for the build sheet
    try { P.shots[P.method] = { key: ctx.sheetKey(P.args), mother: P.args.mother, data: withKey(view.shoot(1300, 720, { s: 0.7, dir: view.best() }), "", matsOf(0.7), 1.7).toDataURL("image/jpeg", 0.9) }; } catch (e) { /* the sheet does without */ }
  }
  function stop() { P.seq++; clearTimeout(P.timer); if (P.state === "running") ctx.api("/api/pieces", { stop: true }).catch(() => {}); P.state = ""; }
  function close() {
    if (!P.on) return;
    stop(); P.on = false; root.hidden = true; document.body.classList.remove("pv-on");
    P.look = null; P.args = null; P.stale = false; P.bad = null; view?.clear(); if (view) view.picked = null;
    ctx.closed();
  }
  function open(method) {
    P.on = true; P.method = method; root.hidden = false; document.body.classList.add("pv-on"); start();
    view.s = 0; view.cut = { way: "off", at: 0.5 }; $("#pvApart").value = 0; $("#pvApartV").textContent = "0%"; $("#pvCutAt").value = 50; $("#pvCutAt").hidden = true; press("#pvCut", "off");
    if (P.scan !== ctx.scan()) { P.choice = {}; P.shots = {}; } // tried out on another scan
    P.scan = ctx.scan(); ask(true); ctx.opened();
  }
  // anything it was made from may change while it's open: made again by itself, or marked as out of date
  setInterval(() => {
    if (!P.on || !P.args || P.state === "running" || ctx.busy()) return;
    if (ctx.scan() !== P.scan) { close(); return; }
    if (!ctx.measured()) { if (!P.stale) { P.stale = true; say(); } return; }
    let now; try { now = JSON.stringify(ctx.args(P.method, P.choice[P.method] || {}).body); } catch (e) { return; }
    if (now === P.key) { if (P.stale && P.state === "done") { P.stale = false; say(); } P.seen = null; return; }
    if (!P.stale) { P.stale = true; say(); }
    if (P.seen === now) { P.seen = null; ask(false); } else P.seen = now; // once it has settled
  }, 700);

  root.addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    const d = b.dataset, x = (n) => view.items.find((q) => q.q.name === n);
    if (d.pick) pick(d.pick);
    else if (d.eye) { const q = x(d.eye), to = !q.on; setOf(q).forEach((i) => { i.on = to; }); if (q.on) { q.q.swap.forEach((n) => { if (x(n)) x(n).on = false; }); if (q.q.only === "apart" && view.s < 0.6) slide(0.7); } view.apply(); list(); }
    else if (d.only) { view.items.forEach((q) => { q.on = setOf(x(d.only)).includes(q); }); if (x(d.only).q.only === "apart" && view.s < 0.6) slide(0.7); view.apply(); view.frame(); list(); }
    else if (b.id === "pvAll") { view.items.forEach((q) => { q.on = q.q.shown; }); view.apply(); view.frame(); list(); }
    else if (b.closest("#pvMethods")) { if (d.v !== P.method) { stop(); P.method = d.v; ask(true); } }
    else if (b.closest("[data-choice]")) { const k = b.closest("[data-choice]").dataset.choice; stop(); P.choice[P.method] = { ...P.choice[P.method], [k]: d.v }; ask(true); }
    else if (b.closest("#pvCut")) {
      const n = { front: [0, 1], side: [1, 0] }[d.v], along = n && view.items.some((x) => x.q.moves.some((m) => Math.abs(m.pull[0] * n[0] + m.pull[1] * n[1]) > 0.9 && ["shell", "half", "rubber"].includes(x.q.role)));
      view.cut = { way: d.v, at: along ? 0.4 : 0.5 }; $("#pvCutAt").value = view.cut.at * 100; press("#pvCut", d.v); $("#pvCutAt").hidden = d.v === "off"; view.apply(); if (d.v !== "off") view.frame({ front: new V3(0.35, -1, 0.3), side: new V3(1, -0.35, 0.3), top: new V3(0.35, -0.6, 1) }[d.v]); }
    else if (b.id === "pvStop") { stop(); if (P.look) { P.stale = true; say(); } else close(); }
    else if (b.id === "pvClose") close();
    else if (b.id === "pvAgain") ctx.again().then(() => { if (P.on && ctx.measured()) ask(false); });
    else if (b.id === "pvSave") save();
  });
  function slide(s) { view.spread(s); $("#pvApart").value = Math.round(s * 100); $("#pvApartV").textContent = `${Math.round(s * 100)}%`; }
  $("#pvApart").addEventListener("input", (e) => { const s = +e.target.value / 100; $("#pvApartV").textContent = `${e.target.value}%`; view.spread(s); });
  $("#pvCutAt").addEventListener("input", (e) => { view.cut.at = +e.target.value / 100; view.apply(); });
  async function save() {
    const dir = view.camera.position.clone().sub(view.orbit.target);
    const c = withKey(view.shoot(2400, 1600, { dir }), `${P.scan} · ${P.title}`, matsOf());
    try { const r = await ctx.api("/api/pieces_picture", { scan: P.scan, title: P.title.replace(/ · /g, " - ").toLowerCase(), picture: c.toDataURL("image/png"), open: true }); ctx.toast(`Saved ${r.file}. The folder is opening with it picked out.`, true); } catch (e) { ctx.toast(e.message); }
  }
  // while it's open, the keys that work on cuts and tools underneath do nothing; Esc closes it
  addEventListener("keydown", (e) => {
    if (!P.on || !document.querySelector("#busy").hidden) return;
    if (e.key === "Escape") { const m = document.querySelector(".modal:not([hidden])"); if (m) return; e.preventDefault(); e.stopImmediatePropagation(); close(); return; }
    if (e.target.matches?.("input, select, textarea")) return;
    if (e.key.toLowerCase() === "f" && !e.ctrlKey && !e.metaKey) { e.stopImmediatePropagation(); view.frame(); return; }
    const mod = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
    if (["Tab", "Enter", " ", "Shift", "Control", "Alt", "Meta"].includes(e.key) || (mod && ["w", "t", "z", "y", "s", "o", "c", "r"].includes(k)) || k === "n" || /^[1-6]$/.test(k) || /^F\d/.test(e.key) || e.key.startsWith("Arrow") || e.key.startsWith("Page") || e.code.startsWith("Numpad")) return;
    e.stopImmediatePropagation();
  }, true);

  return { P, open, close, get on() { return P.on; }, get view() { return view; }, render() { view.render(); }, look(v) { view.frame(new V3(...v)); }, shot: (m, key) => (P.shots[m]?.key === key ? P.shots[m] : null), forget() { P.shots = {}; } };
}
