import * as THREE from "three";
import { STLLoader } from "./vendor/STLLoader.js";
import { OrbitControls } from "./vendor/OrbitControls.js";
import { sliceShell, suggestMore, placeAt as slicePlace } from "./slicer.js";
import { TransformControls } from "./vendor/TransformControls.js";
import { bendSide, cutNormal, canonical, angles, evaluate, group, removalOrder, binFaces, bestPull, countCatching, prepTriangles, cutsFromEngine, rad, deg, outline, polyNormal, pieceSpec, tokens, clipPolytope, polyVerts } from "./tree.js";
import { MARK, markItems, canShow, cutsOf, turnedOf, frameItems } from "./marks.js";
import { initPieces } from "./pieces.js";
import { cardSpec, cardCatches, clearSpots, leans, moveCard, undoMove } from "./cards.js";
import { moveWeb, moveSplit, still } from "./follow.js";
import { crossing, discPart, placesAt, saidPlaces } from "./keepoff.js";
import { askFirst, longList, dayText } from "./ui.js";
import { readPhoto, viewPhotos, PHOTO_TYPES } from "./photos.js";
import { LEN, convText, kgText, lText, sizeText } from "./units.js";

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const APP_VERSION = "0.49.0"; // must match the engine's; an older engine left running is the usual reason it doesn't
const OLD_ENGINE = "This window is talking to an older copy of GnomeShell that is still running in the background, so some buttons will not work. " +
  "Close this window and start GnomeShell again. If this message comes back, open Task Manager, end blender.exe, then start GnomeShell.";
const api = async (path, body, raw) => {
  if (body && !raw && S.scan) body = { ...body, keep_off: S.spare || [] }; // the places marked for seams to keep off go with everything that is asked
  const opts = body === undefined ? {} : {
    method: "POST",
    body: raw ? body : JSON.stringify(body),
    headers: raw ? { "X-Filename": encodeURIComponent(raw) } : { "Content-Type": "application/json" },
  };
  // a change to the scan itself goes on the Ctrl+Z list (with the layout as it was), once it's shown
  if (path === "/api/prep" && body && !["undo", "redo", "save"].includes(body.op)) H.scanMark = "SCAN" + snapshot();
  let r;
  try { r = await fetch(path, opts); } catch (e) {
    throw new Error("Cannot reach GnomeShell's engine, so nothing was done. Close this window and start GnomeShell again.");
  }
  let j = await r.json().catch(() => ({ error: "No answer from the engine." }));
  // a change to the scan waits its turn when a preview (a seam card, say) is still being worked out
  for (let k = 0; path === "/api/prep" && k < 40 && /^Still working/.test(j.error || ""); k++) {
    await new Promise((ok) => setTimeout(ok, 400));
    r = await fetch(path, opts); j = await r.json().catch(() => ({ error: "No answer from the engine." }));
  }
  if (r.status === 404 && (j.error === "unknown" || j.error === "old_engine")) { engineWarn("old", OLD_ENGINE); throw new Error(OLD_ENGINE); }
  if (!r.ok || j.error) { if (path === "/api/prep") H.scanMark = null; throw new Error(j.error || r.statusText); }
  return j;
};
const V3 = THREE.Vector3;
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const f1 = (v) => String(Math.round(v * 10) / 10);
const wrap180 = (v) => ((v % 180) + 180) % 180;
const nextFrame = () => new Promise((r) => requestAnimationFrame(() => r()));

// ------------------------------------------------------------ state
const S = {
  step: "load",
  scan: null,          // info from the engine
  cuts: [],            // {id, parent, kind, az, tilt, pos, auto}; parent: null, a piece id, or a list of them
  nextId: 1,
  joins: [],           // [[blockA, blockB]]: lines you deleted
  pulls: {},           // piece id -> [x, y, z] you set by dragging its arrow
  settings: {},
  build: null,
  show: "shell",
  T: null,             // the evaluated cuts and pieces
  splitN: 2,           // how many parts the split buttons make
  active: null,        // cut id being edited (its card is open, the view handle sits on it)
  selCuts: new Set(),  // cut ids
  selSegs: new Set(),  // line keys
  selPieces: new Set(),// piece ids
  mode: "pieces",      // what a click picks in the view
  hover: null,
};
const COL = {
  latex: new THREE.Color("#d9a35a"), bad: new THREE.Color("#e5674a"), ghost: new THREE.Color("#8a9096"),
  slice: new THREE.Color("#e3a33c"), plane: new THREE.Color("#e3a33c"), pick: new THREE.Color("#fff1d6"),
  plan: new THREE.Color("#ff4fd8"),
};
const PIECE_COLORS = ["#5fa497", "#5a8cc4", "#957dcb", "#c9b45a", "#84ab58", "#4fb3c9", "#8592a1", "#6e78d6", "#a3a04e", "#b072b5"];
const pieceColor = (i) => PIECE_COLORS[i % PIECE_COLORS.length];
const ordinal = (n) => n + (["th", "st", "nd", "rd"][(n % 100 - 20) % 10] || ["th", "st", "nd", "rd"][n % 100] || "th");
let shiftDown = false;
addEventListener("keydown", (e) => { if (e.key === "Shift") shiftDown = true; });
addEventListener("keyup", (e) => { if (e.key === "Shift") shiftDown = false; });
addEventListener("blur", () => { shiftDown = false; });

// ------------------------------------------------------------ 3D view
const canvas = $("#gl");
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(35, 1, 1, 20000);
camera.up.set(0, 0, 1);
const orbit = new OrbitControls(camera, canvas);
orbit.enableDamping = true;
scene.add(new THREE.HemisphereLight(0xffffff, 0x3a3f44, 1.6));
const sun = new THREE.DirectionalLight(0xffffff, 1.6); sun.position.set(300, -400, 600); scene.add(sun);
const fill = new THREE.DirectionalLight(0xffffff, 0.6); fill.position.set(-400, 300, 200); scene.add(fill);
const grid = new THREE.GridHelper(400, 40, 0x3a4045, 0x2a2f33); grid.rotation.x = Math.PI / 2; scene.add(grid);

const groups = { latex: new THREE.Group(), planes: new THREE.Group(), regions: new THREE.Group(), arrows: new THREE.Group(), pour: new THREE.Group(), pieces: new THREE.Group(), slices: new THREE.Group(), plates: new THREE.Group(), slicePlan: new THREE.Group(), insert: new THREE.Group(), sizer: new THREE.Group(), base: new THREE.Group(), printer: new THREE.Group(), spout: new THREE.Group(), air: new THREE.Group(), seam: new THREE.Group(), web: new THREE.Group(), mask: new THREE.Group(), skin: new THREE.Group(), box: new THREE.Group(), boxSpot: new THREE.Group(), two: new THREE.Group(), hand: new THREE.Group(), marks: new THREE.Group(), spare: new THREE.Group() };
Object.values(groups).forEach((g) => scene.add(g));
const handle = new THREE.Object3D(); scene.add(handle);
// The open cut gets both at once: an arrow along its normal slides it, two
// rings turn and tilt it. The arrow reaches past the rings so they don't overlap.
const gizmoT = new TransformControls(camera, canvas), gizmoR = new TransformControls(camera, canvas);
const gizmos = [gizmoT, gizmoR];
gizmoT.setMode("translate"); gizmoT.showX = gizmoT.showY = false; gizmoT.setSize(1.2);
gizmoR.setMode("rotate"); gizmoR.showZ = false; gizmoR.setSize(0.75);
for (const g of gizmos) {
  g.setSpace("local");
  scene.add(g.getHelper ? g.getHelper() : g);
  g.addEventListener("mouseDown", () => mark(null));
  g.addEventListener("dragging-changed", (e) => { orbit.enabled = !e.value; if (!e.value) { renderCuts(); refresh(); } });
  g.addEventListener("objectChange", () => onHandleMove(g.mode));
}
const gizmoHot = () => gizmos.some((g) => g.dragging || g.axis) || !!(KEEP?.on && (keepRot.dragging || keepRot.axis)); // var KEEP, keepRot: set further down
const attachHandle = () => gizmos.forEach((g) => { if (g.object !== handle) g.attach(handle); });
const detachHandle = () => gizmos.forEach((g) => g.detach());
// where the arrow and a ring cross, only the arrow takes the drag
canvas.addEventListener("pointerdown", (e) => {
  if (!gizmoT.object) return;
  if (e.button === 0 && (keepAt(e) || insHandleAt(e) || sizerAt(e) || sliceHandleAt(e))) { gizmos.forEach((g) => (g.enabled = false)); return; } // the keep box's, the insert's and the sizer's handles win
  gizmos.forEach((g) => { g.enabled = true; g.pointerHover(g._getPointer(e)); });
  if (gizmoT.axis) gizmoR.enabled = false; else if (gizmoR.axis) gizmoT.enabled = false;
}, true);
addEventListener("pointerup", () => setTimeout(() => gizmos.forEach((g) => (g.enabled = true))), true);

let latexMesh = null, latexTri = null, latexBins = null;
// what the shell is worked out from: the scan itself, or for an original the outside of the skin planned over it.
// The inside (concrete, air, insert, seam cards, webs, paint mask, printer parts) stays on latexMesh.
let outMesh = null, outTri = null, outBins = null;
const outPos = () => (EDGES?.skin || outMesh).geometry.attributes.position.array; // the skin without rubber edges: the shell's box and the places of the cuts go by it
const latexPos = () => latexMesh.geometry.attributes.position.array;
const loader = new STLLoader();

function resize() {
  const r = canvas.parentElement.getBoundingClientRect();
  renderer.setSize(r.width, r.height, false);
  camera.aspect = r.width / Math.max(r.height, 1); camera.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(canvas.parentElement);
// piece numbers in the view, kept over the middle of each piece
const labelBox = $("#labels");
let labels = [];
function drawLabels(T) {
  labelBox.innerHTML = ""; labels = [];
  if (S.step !== "cut" || !$("#tPieces").checked || !S.cuts.length) return;
  T.pieces.forEach((P, i) => {
    const el = document.createElement("button");
    el.type = "button"; el.className = "plabel" + (S.selPieces.has(P.id) ? " sel" : "");
    el.style.setProperty("--c", pieceColor(i)); el.textContent = i + 1;
    el.title = `Piece ${i + 1}: click to pick it, Shift-click to add it, right-click for options`;
    el.onclick = (e) => selectPiece(P.id, e.shiftKey);
    el.oncontextmenu = (e) => { e.preventDefault(); if (!S.selPieces.has(P.id)) selectPiece(P.id, false); pieceMenu(e.clientX, e.clientY, P.id); };
    labelBox.appendChild(el); labels.push({ el, at: P.centroid.clone() });
  });
  placeLabels();
}
const _lp = new V3();
function placeLabels() {
  if (!labels.length && !markLabels?.length) return;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  for (const L of markLabels?.length ? [...labels, ...markLabels] : labels) {
    _lp.copy(L.at); if (L.live) _lp.applyMatrix4(groups.marks.matrixWorld); _lp.project(camera);
    const off = _lp.z > 1 || Math.abs(_lp.x) > 1.05 || Math.abs(_lp.y) > 1.05;
    L.el.style.display = off ? "none" : "";
    if (!off) L.el.style.transform = `translate(${((_lp.x + 1) / 2 * w).toFixed(1)}px, ${((1 - _lp.y) / 2 * h).toFixed(1)}px) translate(-50%, -50%)`;
  }
}
(function loop() { orbit.update(); applyHidden(); if (PIECES?.on) PIECES.render(); else renderer.render(scene, camera); placeLabels(); drawAxes(); requestAnimationFrame(loop); })();

const center = () => new V3(...(S.scan?.center || [0, 0, 0]));
const size = () => Math.max(...(S.scan?.dims || [200, 200, 200]));
function viewFrom(dir) {
  const c = center(); const d = size() * 2.6;
  const v = { front: [0, -1, 0.12], side: [1, 0, 0.12], top: [0, -0.02, 1], bottom: [0, -0.02, -1], fit: [0.8, -1, 0.55] }[dir];
  if (PIECES?.on) { PIECES.look(v); return; } // the preview has a camera of its own
  camera.position.copy(c).add(new V3(...v).normalize().multiplyScalar(d));
  orbit.target.copy(c); orbit.update();
}
$$("#viewTools [data-view]").forEach((b) => b.onclick = () => viewFrom(b.dataset.view));

async function loadSTL(url) {
  const buf = await (await fetch(url)).arrayBuffer();
  return loader.parse(buf);
}

// ------------------------------------------------------------ latex triangles

// ------------------------------------------------------------ undo / redo
const H = { undo: [], redo: [], key: null, t: 0 };
let sliceApplying = false; // putting a sliced layout in place keeps its alternatives showing
const snapshot = () => JSON.stringify({ cuts: S.cuts, nextId: S.nextId, joins: S.joins, pulls: S.pulls, active: S.active, insert: S.insert, box: S.box, two: S.two, hand: S.hand, spare: S.spare, slice_at: S.sliceAt ?? null, slice_turn: sliceDeg() });
// call before changing the layout; a run of changes with the same key (one
// slider drag) is one step back
// the overhang right now, so the readout in the view can show what a change did
const curPct = () => (S.T && outTri && S.cuts.length ? 100 * S.T.bad / outTri.whole : null);
function mark(key) {
  if (!sliceApplying) $("#sliceAlts").hidden = true;
  const now = performance.now();
  if (key && key === H.key && now - H.t < 1200) { H.t = now; return; }
  H.basePct = curPct();
  H.undo.push(snapshot()); if (H.undo.length > 200) H.undo.shift();
  H.redo = []; H.key = key; H.t = now; undoButtons();
}
function restore(str) {
  const o = JSON.parse(str);
  S.cuts = o.cuts; S.nextId = o.nextId; S.joins = o.joins; S.pulls = o.pulls; S.active = o.active;
  if (o.insert) { S.insert = { ...insDefaults(), ...o.insert }; insFill(); }
  spareTake(o.spare); boxTake(o.box); twoTake(o.two); handTake(o.hand);
  S.sliceAt = o.slice_at ?? null;
  S.sliceTurn = sliceDeg(o.slice_turn);
  S.selCuts.clear(); S.selSegs.clear(); S.selPieces.clear();
  if (S.active != null) S.selCuts.add(S.active);
  renderCuts(); refresh(); undoButtons();
}
function undo() { if (!H.undo.length) return; if (H.undo.at(-1).startsWith("SCAN")) return scanStep("undo"); H.basePct = curPct(); H.redo.push(snapshot()); restore(H.undo.pop()); H.key = null; }
function redo() { if (!H.redo.length) return; if (H.redo.at(-1).startsWith("SCAN")) return scanStep("redo"); H.basePct = curPct(); H.undo.push(snapshot()); restore(H.redo.pop()); H.key = null; }
// size, turn, base, spout, trim and the rest change the scan in the engine, which keeps the old ones
function scanStep(dir) {
  const from = dir === "undo" ? H.undo : H.redo, to = dir === "undo" ? H.redo : H.undo;
  const entry = from.pop();
  withBusy(dir === "undo" ? "Undoing the scan change" : "Redoing the scan change", async () => {
    let info;
    try { info = await api("/api/prep", { op: dir }); } catch (e) { from.push(entry); undoButtons(); throw e; }
    const { moved, before, after } = JSON.parse(entry.slice(4)), back = dir === "undo", now = placedNow();
    if (moved) placedMove(back ? undoMove(moved) : moved, back ? after : before, back ? before : after);
    to.push("SCAN" + JSON.stringify({ ...JSON.parse(snapshot()), moved, before: back ? placedNow() : now, after: back ? now : placedNow() }));
    await showScan(info, true);
    restore(entry.slice(4)); H.key = null; H.scanMark = null; undoButtons(); drawSizer();
  });
}
// called once the changed scan is on screen
function scanMarked() {
  if (!H.scanMark) return;
  H.undo.push(H.scanMark); H.scanMark = null; if (H.undo.length > 200) H.undo.shift();
  H.redo = H.redo.filter((x) => !x.startsWith("SCAN")); H.key = null; undoButtons();
}
function resetHistory() { H.undo = []; H.redo = []; H.key = null; H.basePct = null; undoButtons(); $("#sliceAlts").hidden = true; }
function undoButtons() { $("#undo").disabled = !H.undo.length; $("#redo").disabled = !H.redo.length; }
$("#undo").onclick = undo; $("#redo").onclick = redo;

// ------------------------------------------------------------ cuts
const tol = () => Math.sin(rad(+S.settings.draft_deg || 2));
const opts = () => ({ wall: +S.settings.wall_mm || 6.35, trim: +S.settings.bottom_trim_mm || 0, pour: +S.settings.pour_extend_mm || 0, flare: +S.settings.pour_flare_deg || 0, bend: edgesOn() ? EDGES.bend : null });
const cutIndex = (id) => S.cuts.findIndex((c) => c.id === id);
const cutById = (id) => S.cuts.find((c) => c.id === id);
const infoOf = (id) => { const i = cutIndex(id); return i >= 0 && S.T ? S.T.info[i] : null; };
const tiltMax = (c) => (c.kind === "level" ? 30 : 45);
function newCut(parent, n, pos) {
  const c = { id: S.nextId++, parent, ...angles(n), pos, auto: false };
  S.cuts.push(c); return c;
}
// where a suggested plane sits, as a fraction across the part it splits
function placeFromPoint(c, point) {
  const i = cutIndex(c.id);
  const T = evaluate(S.cuts, outTri, outPos(), opts(), i + 1);
  const inf = T.info[i];
  if (!inf || !inf.valid) return;
  const t = cutNormal(c).dot(point);
  c.pos = clamp((t - inf.range[0]) / (inf.range[1] - inf.range[0] || 1), 0.01, 0.99);
}
function cutFromSuggestion(sg, keepId) {
  const n = canonical(new V3(...sg.normal));
  const c = { id: keepId ?? S.nextId++, parent: null, ...angles(n), pos: 0.5, auto: true };
  return { c, point: new V3(...sg.point) };
}
const parentIds = (c) => (c.parent == null ? [] : Array.isArray(c.parent) ? c.parent : [c.parent]);
// keep every cut where it is (same plane) after cuts before it changed
function refit(planeOf) {
  for (let j = 0; j < S.cuts.length; j++) {
    const d = planeOf.get(S.cuts[j].id); if (d == null) continue;
    const inf = evaluate(S.cuts, outTri, outPos(), opts(), j + 1).info[j];
    if (inf && inf.valid) S.cuts[j].pos = clamp((d - inf.range[0]) / (inf.range[1] - inf.range[0] || 1), 0.01, 0.99);
  }
}
// cascade: also remove cuts that only split pieces this cut made.
// Without it, those cuts stay put and spread into the joined space.
function removeCut(i, { cascade = true } = {}) {
  const planeOf = new Map(S.cuts.map((c, k) => [c.id, S.T && S.T.info[k] && S.T.info[k].valid ? S.T.info[k].d : null]));
  const drop = new Set([S.cuts[i].id]);
  let grew = cascade;
  while (grew) {
    grew = false;
    for (const c of S.cuts) {
      if (drop.has(c.id)) continue;
      if (parentIds(c).some((p) => [...tokens(p).keys()].some((t) => drop.has(t)))) { drop.add(c.id); grew = true; }
    }
  }
  S.cuts = S.cuts.filter((c) => !drop.has(c.id));
  const strip = (pid) => String(pid).split(".").filter((t, k) => k === 0 || !drop.has(+t.slice(0, -1))).join(".");
  for (const c of S.cuts) if (c.parent != null) c.parent = Array.isArray(c.parent) ? [...new Set(c.parent.map(strip))] : strip(c.parent);
  const seen = new Set();
  S.joins = S.joins.map(([a, b]) => [strip(a), strip(b)]).filter(([a, b]) => {
    const k = [a, b].sort().join("|");
    if (a === b || a.startsWith(b + ".") || b.startsWith(a + ".") || seen.has(k)) return false;
    seen.add(k); return true;
  });
  refit(planeOf);
  drop.forEach((id) => S.selCuts.delete(id));
  if (drop.has(S.active)) S.active = null;
  return drop.size - 1;
}
function deleteCuts(ids) {
  ids = ids.filter((id) => cutIndex(id) >= 0);
  if (!ids.length) return;
  mark(null);
  let extra = 0;
  for (const id of ids) { const i = cutIndex(id); if (i >= 0) extra += removeCut(i); }
  S.selSegs.clear();
  renderCuts(); refresh();
  toast(`Removed ${ids.length > 1 ? ids.length + " cuts" : "the cut"}${extra ? `, and ${extra} cut${extra > 1 ? "s" : ""} inside ${ids.length > 1 ? "them" : "it"}` : ""}. Ctrl+Z brings ${ids.length + extra > 1 ? "them" : "it"} back.`, true);
}

// ------------------------------------------------------------ evaluate + score
let pullCache = {};
const digest = (v) => v.x.toFixed(2) + v.y.toFixed(2) + v.z.toFixed(2);
// the cuts, pieces, pulls and overhang, without drawing anything
function compute(cuts = S.cuts, joins = S.joins, pulls = S.pulls) {
  const T = evaluate(cuts, outTri, outPos(), opts());
  group(T, joins);
  T.pull = T.pieces.map((P, i) => {
    if (pulls[P.id]) return new V3(...pulls[P.id]).normalize();
    const key = P.cells.map((ci) => { const L = T.cells[ci]; return `${L.id}:${L.faces.length}:${L.hs.map((h) => h.d.toFixed(2) + h.n.x.toFixed(3) + h.n.y.toFixed(3)).join()}`; }).join("/") +
      `|${T.adj[i].map((e) => digest(e.dir)).join()}|${tol()}`;
    if (!pullCache[key]) pullCache[key] = bestPull(outTri, outBins, P.faces, P.natural, T.adj[i].map((e) => e.dir), tol()).dir;
    return pullCache[key].clone();
  });
  if (Object.keys(pullCache).length > 600) pullCache = {};
  countCatching(T, outTri, tol());
  const { order, locked } = removalOrder(T, T.adj, T.pull);
  T.order = order; T.locked = locked;
  T.crossed = S.spare?.length ? T.info.map((inf) => (inf.valid ? crossing(spareMarks(), inf, opts().bend) : [0, []])) : [];
  T.miss = T.crossed.reduce((a, [v]) => a + v, 0); // how much of the marked places the cuts run across
  T.cost = T.bad + locked.length * 0.05 * outTri.whole + (T.miss ? (1 + T.miss) * outTri.whole : 0);
  return T;
}
function refresh(o = {}) {
  if (!latexMesh || !latexTri) return;
  edgesUse();
  const T = compute();
  S.T = T;
  measureRoom(T);
  // forget picks that no longer exist
  const segKeys = new Set(T.segs.map((s) => s.key)), pieceIds = new Set(T.pieces.map((P) => P.id)), cutIds = new Set(S.cuts.map((c) => c.id));
  [...S.selSegs].forEach((k) => { if (!segKeys.has(k)) S.selSegs.delete(k); });
  [...S.selPieces].forEach((k) => { if (!pieceIds.has(k)) S.selPieces.delete(k); });
  [...S.selCuts].forEach((k) => { if (!cutIds.has(k)) S.selCuts.delete(k); });
  if (S.active != null && !cutIds.has(S.active)) S.active = null;
  paint(T);
  askHeld(T);
  meter(T);
  drawScene(T, o.keepHandle);
  drawSlicePlan(T);
  drawInsert(T);
  renderPieces(T);
  cutTags(T);
  estimate();
  applyInsView();
  scanTabQuiet();
  if (SEAM.cards.length) seamNotes(); // the cuts and arrows decide what catches
  if (curTab() === "mold") { twoRender(); handRender(); }
}
// the Scan tab is about the model itself: the shell's cuts, pieces, arrows and slice line wait on the Cuts tab
function scanTabQuiet() {
  const quiet = (curTab() === "scan" || curTab() === "mask" || boxOn() || twoOn() || handOn() || ADV?.sel || SPARE?.picking) && S.step === "cut"; // nor while a mold finding is picked, or a place is being marked
  labelBox.hidden = quiet;
  if (!quiet) return;
  groups.planes.visible = groups.regions.visible = groups.arrows.visible = groups.slicePlan.visible = false;
  detachHandle();
}
let rafT = null;
function refreshSoon(o) { if (rafT) return; rafT = requestAnimationFrame(() => { rafT = null; refresh(o); }); }

function paint(T) {
  const colors = latexMesh.geometry.attributes.color.array;
  if (S.step === "cut" && curTab() === "mask" && !insViewOn()) { maskPaintAll(); return; }
  const parts = S.step === "cut" && curTab() === "scan" && !insViewOn() ? splitPartOf() : null;
  if (parts) {
    const pc = PIECE_COLORS.map((h) => new THREE.Color(h).lerp(COL.latex, 0.2));
    for (let i = 0; i < latexTri.n; i++) {
      const col = pc[parts[i] % pc.length];
      colors[i * 9] = colors[i * 9 + 3] = colors[i * 9 + 6] = col.r;
      colors[i * 9 + 1] = colors[i * 9 + 4] = colors[i * 9 + 7] = col.g;
      colors[i * 9 + 2] = colors[i * 9 + 5] = colors[i * 9 + 8] = col.b;
    }
    latexMesh.geometry.attributes.color.needsUpdate = true;
    return;
  }
  const show = $("#tOver").checked && S.cuts.length && !insViewOn() && !boxOn() && !ADV?.sel;
  const base = insViewOn() ? COL.ghost : COL.latex;
  // each piece in its own colour on the model; with some picked, the rest fade
  const byPiece = S.step === "cut" && curTab() !== "scan" && $("#tPieces").checked && S.cuts.length && !insViewOn() && !boxOn() && !ADV?.sel && T.pieces.length > 1;
  const anySel = S.selPieces.size > 0;
  const pc = byPiece ? T.pieces.map((P, k) => {
    const c = new THREE.Color(pieceColor(k)).lerp(COL.latex, 0.2);
    return anySel && !S.selPieces.has(P.id) ? c.lerp(COL.ghost, 0.65) : c;
  }) : null;
  const badDim = COL.bad.clone().lerp(COL.ghost, 0.65), out = outMesh.geometry.attributes.color.array;
  for (let i = 0; i < outTri.n; i++) {
    const k = T.pieceOf ? T.pieceOf[i] : -1;
    const faded = pc && anySel && k >= 0 && !S.selPieces.has(T.pieces[k].id);
    const col = show && T.badTri[i] ? (faded ? badDim : COL.bad) : pc && k >= 0 ? pc[k] : base;
    out[i * 9] = out[i * 9 + 3] = out[i * 9 + 6] = col.r;
    out[i * 9 + 1] = out[i * 9 + 4] = out[i * 9 + 7] = col.g;
    out[i * 9 + 2] = out[i * 9 + 5] = out[i * 9 + 8] = col.b;
  }
  outMesh.geometry.attributes.color.needsUpdate = true;
  if (outMesh !== latexMesh) paintPlain(latexMesh, base); // the original, under its skin
}
function paintPlain(m, col) {
  const c = m.geometry.attributes.color.array;
  for (let i = 0; i < c.length; i += 3) { c[i] = col.r; c[i + 1] = col.g; c[i + 2] = col.b; }
  m.geometry.attributes.color.needsUpdate = true;
}
// Which pieces of a rigid shell would hook behind the model: how much faces the
// wrong way does not say it, so the engine looks, a moment after the last change.
let heldKey = "", heldT = 0, heldNow = null, heldTurn = null, heldFill = null; // heldTurn: another arrow that frees a piece. heldFill: what filling the hollows does, once that is known
function askHeld(T) {
  const pieces = S.cuts.length ? T.pieces.map((P, i) => ({ ...pieceSpec(T, P), pull: T.pull[i].toArray(), near: T.adj[i].map((e) => e.dir.toArray()) })) : [], key = pieces.length ? JSON.stringify([S.scan?.name, S.scan?.skin, outMesh.uuid, pieces]) : "";
  if (key === heldKey) return;
  heldKey = key; heldNow = heldTurn = heldFill = null; clearTimeout(heldT);
  if (!key) return;
  overNote(T);
  const ask = async (tries) => {
    const r = busyNow() ? { busy: true } : await api("/api/held", { pieces, two_piece: edgesOn() ? EDGES.spec : null }).catch(() => null);
    if (heldKey !== key || !r) return;
    if (r.busy) { if (tries) heldT = setTimeout(ask, 3000, tries - 1); return; }
    heldNow = r.held; heldTurn = r.turn || null; if (S.T) overNote(S.T);
    if (S.settings.piece_room !== false && heldNow.some(Boolean) && !heldTurn?.some(Boolean)) heldT = setTimeout(askFill, 2500, 40);
  };
  // the build fills the hollow behind what hooks: whether that frees it is worked out the same way, when nothing else is asked of the engine
  const askFill = async (tries) => {
    const r = busyNow() ? { busy: true } : await api("/api/held_filled", { pieces, two_piece: edgesOn() ? EDGES.spec : null }).catch(() => ({ filled: null }));
    if (heldKey !== key) return;
    if (r.busy || r.later) { if (tries) heldT = setTimeout(askFill, 5000, tries - 1); return; }
    heldFill = r.filled || []; if (S.T) overNote(S.T);
  };
  heldT = setTimeout(ask, 900, 20);
}
function overNote(T) {
  const pct = S.cuts.length ? (100 * T.bad / outTri.whole) : null, badBy = T.badBy;
  let worst = -1; badBy.forEach((b, i) => { if (worst < 0 || b > badBy[worst]) worst = i; });
  const where = worst >= 0 && badBy[worst] > 0.25 * T.bad && T.pieces.length > 1 ? ` Most of it is on piece ${worst + 1}.` : "";
  const held = (heldNow || []).map((h, i) => h && { n: i + 1, d: h.depth_mm, at: h.behind || "model" }).filter(Boolean), one = held.length === 1;
  const at = held.every((h) => h.at === "edge") ? "the rubber edge" : held.every((h) => h.at === "model") ? "the model" : "the model and the rubber edge"; // as mold_shell.behind says it
  const edge = pct === null || !S.two?.on ? "" : edgesOn() ? " The rubber edges of the skin are counted." : EDGES.wait ? " The rubber edges of the skin are still being worked out, so they are not counted yet." :
    EDGES.why ? ` The rubber edges are not counted, because no flange can be made along the parting cut. ${EDGES.why}` : "";
  const nums = (list) => list.join(", ").replace(/, (\d+)$/, " and $1"), turn = held.filter((h) => heldTurn?.[h.n - 1]), rest = held.length - turn.length;
  const left = (heldFill || []).filter((q) => q.left), cm3 = Math.max(1, Math.round((heldFill || []).reduce((a, q) => a + (q.fill_mm3 || 0), 0) / 1000));
  const fix = turn.length ? `Turning the arrow${turn.length > 1 ? "s" : ""} of piece${turn.length > 1 ? "s" : ""} ${nums(turn.map((h) => h.n))} frees ${turn.length > 1 ? "them" : "it"}, without a further cut or a filling.${rest ? ` The other${rest > 1 ? "s are" : " is"} checked again after that.` : ""}` :
    S.settings.piece_room === false ? `A rigid shell will not come off. Split ${one ? "that piece" : "those pieces"} or change ${one ? "its arrow" : "their arrows"}.` :
    !heldFill ? "The build fills the hollow there. Still checking whether that is enough." :
    !heldFill.length ? "The build fills the hollow there. Its report says whether that is enough. A cut nearer the hook makes it smaller." :
    left.length ? `The build fills the hollow there with about ${cm3} cm³, but piece${left.length > 1 ? "s" : ""} ${nums(left.map((q) => q.piece))} still hook${left.length > 1 ? "" : "s"} up to ${Math.max(...left.map((q) => q.left.depth_mm))} mm. Split ${left.length > 1 ? "those pieces" : "that piece"} further.` :
    `The build fills the hollow there with about ${cm3} cm³, and then ${one ? "it pulls" : "they pull"} off. A cut nearer the hook makes it smaller.`;
  const tb = $("#overTurn");
  tb.hidden = !turn.length; tb.textContent = turn.length > 1 ? "Turn the arrows" : "Turn the arrow";
  tb.onclick = () => { mark(null); turn.forEach((h) => { S.pulls[T.pieces[h.n - 1].id] = heldTurn[h.n - 1]; }); refresh(); autosaveSoon(); };
  $("#overNote").textContent = (pct === null ? "Add a cut to see what would catch." :
    held.length ? `${one ? "Piece" : "Pieces"} ${nums(held.map((h) => h.n))} would hook up to ${Math.max(...held.map((h) => h.d))} mm behind ${at}. ${fix}` :
    pct < 0.5 ? "Every piece pulls straight off." :
    heldNow && pct >= 2 ? "Red areas catch, but no piece hooks: each comes off when it is eased 2 mm to the side." + where :
    pct < 2 ? "A few small spots. Latex will flex past these." + where :
    pct < 10 ? "Red areas would catch: they face the wrong way for their piece, or another part is in front of them." + where + " Split that piece, drag its arrow, or optimize a cut." :
    "A lot would catch." + where + " Try Suggest cuts, or split the worst piece.") + (heldKey && !heldNow && !held.length ? " Still checking whether a piece hooks." : "") + edge;
}
function meter(T) {
  drawLabels(T); autosaveSoon(); spareSay();
  const bad = T.bad, badBy = T.badBy;
  const pct = S.cuts.length ? (100 * bad / outTri.whole) : null;
  const m = $("#meter");
  $("#overPct").textContent = pct === null ? "–" : pct.toFixed(1) + "%";
  $("#overBar").style.width = pct === null ? "0" : Math.min(100, pct * 4) + "%";
  m.classList.toggle("warn", pct !== null && pct >= 2);
  // the same number in the corner of the view, with what the last change did to it
  $("#hudPct").textContent = pct === null ? "–" : pct.toFixed(1) + "%";
  $("#hud").classList.toggle("warn", pct !== null && pct >= 2);
  $("#hudArc").setAttribute("stroke-dasharray", `${pct === null ? 0 : Math.min(100, pct * 20).toFixed(1)} 100`); // the arc is full at 5%
  $("#hudArc").style.opacity = pct ? 1 : 0;
  { const n = T.pieces.length, catching = S.cuts.length ? [...badBy].filter((b, i) => b > 0.001 * (T.areaBy[i] || 1)).length : 0;
    $("#legBad").textContent = S.cuts.length ? `${catching} ${catching === 1 ? "piece" : "pieces"}` : "";
    $("#legOk").textContent = S.cuts.length ? `${n - catching} of ${n}` : ""; }
  const base = H.basePct, dEl = $("#hudDelta");
  if (pct !== null && base != null && Math.abs(pct - base) >= 0.05) {
    const down = pct < base;
    dEl.textContent = `${down ? "▼" : "▲"} ${Math.abs(pct - base).toFixed(1)} from ${base.toFixed(1)}%`;
    dEl.className = "hud-d mono " + (down ? "better" : "worse");
  } else { dEl.textContent = ""; dEl.className = "hud-d mono"; }
  $("#gl").setAttribute("aria-label", `3D view of ${S.scan?.name || "the scan"}${S.cuts.length ? `, ${T.pieces.length} pieces, ${pct.toFixed(1)}% overhang` : ""}`);
  $("#hudSub").textContent = !S.cuts.length ? "Add a cut to see it" :
    `${T.pieces.length} pieces${T.locked.length ? ` · ${T.locked.length} stuck` : ""}`;
  overNote(T);
  const w = $("#lockWarn");
  if (T.locked.length) {
    w.hidden = false;
    w.textContent = `Pieces ${T.locked.map((i) => i + 1).join(", ")} hold each other in: each would push into another as it comes off. Drag one of their arrows so it pulls away from its neighbors.`;
  } else w.hidden = true;
}

// ------------------------------------------------------------ drawing
function fanGeometry(polys) {
  const pos = [];
  for (const pts of polys) for (let i = 1; i < pts.length - 1; i++) pos.push(...pts[0].toArray(), ...pts[i].toArray(), ...pts[i + 1].toArray());
  const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); return g;
}
function lineGeometry(pts) {
  const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pts.flatMap((p) => p.toArray()), 3)); return g;
}
const dispose = (g) => g.traverse((o) => { o.geometry?.dispose?.(); o.material?.dispose?.(); });
const meshes = { segs: new Map(), pieces: new Map() };
// the outside faces of a piece, each wound to face out
function pieceFaces(T, pi) {
  const out = [];
  for (const ci of T.pieces[pi].cells) {
    const L = T.cells[ci];
    for (const f of L.poly.faces) {
      if (f.tag || f.pts.length < 3) continue;
      const n = polyNormal(f.pts); if (!n) continue;
      const c = f.pts.reduce((s, p) => s.add(p), new V3()).multiplyScalar(1 / f.pts.length);
      out.push(n.dot(c.sub(L.centroid)) >= 0 ? f.pts : [...f.pts].reverse());
    }
  }
  for (const s of T.segs) {
    if (s.pa !== pi && s.pb !== pi) continue;
    const away = s.pa === pi ? s.dir : s.dir.clone().negate();
    for (const pts of s.polys) { const n = polyNormal(pts); if (n) out.push(n.dot(away) >= 0 ? pts : [...pts].reverse()); }
  }
  return out;
}
function drawScene(T, keepHandle) {
  // lines between pieces (the cut planes, only where they still cut)
  dispose(groups.planes); groups.planes.clear(); meshes.segs.clear();
  T.segs.forEach((s) => {
    const m = new THREE.Mesh(fanGeometry(s.polys), new THREE.MeshBasicMaterial({ color: COL.plane, transparent: true, opacity: 0.13, side: THREE.DoubleSide, depthWrite: false }));
    const e = new THREE.LineSegments(lineGeometry(outline(s.polys)), new THREE.LineBasicMaterial({ color: COL.plane, transparent: true, opacity: 0.55 }));
    m.userData.seg = s.key; groups.planes.add(m, e);
    meshes.segs.set(s.key, { m, e, cut: s.cut });
  });
  groups.planes.visible = S.step === "cut" && $("#tPlanes").checked;
  const inf = infoOf(S.active), c = cutById(S.active);
  if (inf && inf.valid && c && S.step === "cut" && $("#tPlanes").checked && (T.segCount.get(c.id) || !T.innerCount.get(c.id)) && !KEEP?.on) {
    if (!keepHandle) placeHandle(inf, c);
    attachHandle();
  } else detachHandle();

  // pieces: their blocks and pull arrows
  dispose(groups.regions); groups.regions.clear(); meshes.pieces.clear();
  dispose(groups.arrows); groups.arrows.clear();
  const L = size() * 0.2;
  T.pieces.forEach((P, i) => {
    const col = new THREE.Color(pieceColor(i));
    const faces = pieceFaces(T, i);
    const m = new THREE.Mesh(fanGeometry(faces), new THREE.MeshBasicMaterial({ color: col, transparent: true, opacity: 0.04, side: THREE.DoubleSide, depthWrite: false }));
    const pick = new THREE.Mesh(m.geometry, new THREE.MeshBasicMaterial({ side: THREE.FrontSide, visible: false }));
    pick.userData.piece = P.id;
    const e = new THREE.LineSegments(lineGeometry(outline(faces)), new THREE.LineBasicMaterial({ color: col, transparent: true, opacity: 0.4 }));
    groups.regions.add(m, pick, e);
    meshes.pieces.set(P.id, { m, e, pick });
    if (!S.cuts.length) return;
    // drawn on top of everything so an arrow inside the latex still shows
    const dir = T.pull[i], sel = S.selPieces.has(P.id);
    const mat = new THREE.MeshBasicMaterial({ color: col, depthTest: false, transparent: true, opacity: sel ? 1 : 0.85 });
    const a = new THREE.Group();
    const r = L * (sel ? 0.035 : 0.025);
    const shaft = new THREE.Mesh(new THREE.CylinderGeometry(r, r, L * 0.8, 10), mat); shaft.position.y = L * 0.4;
    const head = new THREE.Mesh(new THREE.ConeGeometry(r * 3, L * 0.22, 16), mat); head.position.y = L * 0.86;
    a.add(shaft, head);
    a.position.copy(P.centroid); a.quaternion.setFromUnitVectors(new V3(0, 1, 0), dir);
    const tip = new THREE.Mesh(new THREE.SphereGeometry(L * (sel ? 0.1 : 0.08), 16, 12), mat);
    tip.position.copy(P.centroid).addScaledVector(dir, L);
    tip.userData = { tip: true, piece: P.id, origin: P.centroid.clone(), len: L };
    const base = new THREE.Mesh(new THREE.SphereGeometry(r * 1.6, 10, 8), mat); base.position.copy(P.centroid);
    [a, tip, base].forEach((o) => o.traverse((k) => { k.renderOrder = 10; }));
    groups.arrows.add(a, tip, base);
  });
  const on = S.step === "cut" && $("#tPieces").checked;
  groups.regions.visible = on; groups.arrows.visible = on;
  highlight();
}
// ------------------------------------------------------------ test slices
// Where each piece's test slice is cut. The engine cuts it exactly here, for
// a full build and for test slices on their own, so what the view shows is
// what prints. Upright: across the main seam through the top of the latex,
// or through the middle of a piece that line misses. Level: partway up each
// piece, stepped clear of the bungee channels.
function contourStyle() { return S.settings?.shell_style === "CONTOUR"; }
// One test slice plane for the whole mold. Upright, it runs across the main
// seam through the tallest point of the latex; level, it sits Level slice
// height up the shell. Either way it can be dragged along its normal
// (S.sliceAt, mm along it; null = where it starts). Every piece it crosses
// gets its slice there, so together they go all the way round the model.
// Returns one entry per piece, null for a piece the plane misses.
function slicePlans(T) {
  if (!T || !S.cuts.length || !T.pieces.length || !latexMesh) return [];
  const t = +S.settings.test_slice_mm || 0.4;
  const level = S.settings.test_slice_style === "HORIZONTAL";
  // upright: square to the main seam, or along it when turned 90°
  const a = sliceDeg() * Math.PI / 180;
  const n = level ? new V3(0, 0, 1) : T.frame.ex.clone().multiplyScalar(Math.cos(a)).addScaledVector(T.frame.ey, Math.sin(a)).normalize();
  const pos = outPos(); let zi = 2;
  for (let i = 5; i < pos.length; i += 3) if (pos[i] > pos[zi]) zi = i;
  const top = new V3(pos[zi - 2], pos[zi - 1], pos[zi]);
  // channel heights, placed as the engine places them
  const nh = Math.max(0, Math.round(+S.settings.holes_per_corner || 0)), r = (+S.settings.hole_d_mm || 0) / 2;
  const z0 = T.boxLo[2], z1 = T.boxHi[2], g = (+S.settings.pair_gap_mm || 10) / 2;
  let chz = contourStyle() ? [] : [...Array(nh)].map((_, i) => z0 + (z1 - z0) * (i + 0.5) / nh);
  if (S.settings.channel_pairs) chz = chz.flatMap((z) => [z - g, z + g]);
  const span = T.pieces.map((P) => {
    const vs = P.cells.flatMap((ci) => polyVerts(T.cells[ci].poly));
    let mn = Infinity, mx = -Infinity; const c = new V3();
    for (const v of vs) { const d = n.dot(v); mn = Math.min(mn, d); mx = Math.max(mx, d); c.add(v); }
    return { mn, mx, c: c.multiplyScalar(1 / Math.max(1, vs.length)) };
  });
  const mnAll = Math.min(...span.map((p) => p.mn)), mxAll = Math.max(...span.map((p) => p.mx));
  let d0;
  if (level) {
    let z = mnAll + (mxAll - mnAll) * (+S.settings.test_slice_at || 0.5) - t / 2;
    for (let k = 0; k < 20; k++) { if (chz.every((cz) => Math.abs(z + t / 2 - cz) > r + 2)) break; z += 2 * r + 2; }
    d0 = z + t / 2;
  } else d0 = n.dot(top);
  const d = S.sliceAt == null ? d0 : clamp(d0 + S.sliceAt, mnAll + t, mxAll - t);
  const at = top.clone().addScaledVector(n, d - n.dot(top)); // the pink dot: over the tallest point, on the slice
  // every piece the plane goes through (a sliver under 1 mm across doesn't count)
  const crosses = (P) => P.cells.some((ci) => {
    const cap = clipPolytope(T.cells[ci].poly, n, d, null).cap;
    if (!cap) return false;
    let w = 0; for (const a of cap) for (const b of cap) w = Math.max(w, a.distanceTo(b));
    return w > 1;
  });
  const moved = S.sliceAt != null && Math.abs(d - d0) > 0.5;
  const why = level ? `${Math.round(d - z0)} mm up` : moved ? `${Math.round(Math.abs(d - d0))} mm from the top of the latex` : "top of the latex";
  const plans = T.pieces.map((P, i) => (crosses(P) ? { normal: n, d, d0, point: at, alt: span[i].c.clone().addScaledVector(n, d - n.dot(span[i].c)), why, at, piece: i } : null));
  if (!plans.some(Boolean)) { // shouldn't happen: then the piece nearest the dot
    let k = 0, best = Infinity;
    span.forEach((p, i) => { const dd = p.c.distanceTo(at); if (dd < best) { best = dd; k = i; } });
    plans[k] = { normal: n, d, d0, point: at, alt: span[k].c.clone().addScaledVector(n, d - n.dot(span[k].c)), why, at, piece: k };
  }
  return plans;
}
const planJSON = (pl) => pl && { point: pl.point.toArray(), normal: pl.normal.toArray(), alt: pl.alt ? pl.alt.toArray() : null, why: pl.why };
// the line a plane draws across the latex, as flat segment pairs
const sectionCache = new Map();
function latexSection(n, d, mesh = outMesh) {
  const key = `${mesh.uuid}|${d.toFixed(3)}|${n.x.toFixed(5)},${n.y.toFixed(5)},${n.z.toFixed(5)}`;
  if (sectionCache.has(key)) return sectionCache.get(key);
  const pos = mesh.geometry.attributes.position.array, out = [];
  const sd = (i) => n.x * pos[i] + n.y * pos[i + 1] + n.z * pos[i + 2] - d;
  for (let i = 0; i < pos.length; i += 9) {
    const s = [sd(i), sd(i + 3), sd(i + 6)];
    if ((s[0] > 0) === (s[1] > 0) && (s[1] > 0) === (s[2] > 0)) continue;
    const pts = [];
    for (let e = 0; e < 3; e++) {
      const a = e, b = (e + 1) % 3;
      if ((s[a] > 0) === (s[b] > 0)) continue;
      const f = s[a] / (s[a] - s[b]), ia = i + a * 3, ib = i + b * 3;
      pts.push(pos[ia] + (pos[ib] - pos[ia]) * f, pos[ia + 1] + (pos[ib + 1] - pos[ia + 1]) * f, pos[ia + 2] + (pos[ib + 2] - pos[ia + 2]) * f);
    }
    if (pts.length === 6) out.push(...pts);
  }
  if (sectionCache.size > 12) sectionCache.clear();
  sectionCache.set(key, out);
  return out;
}
function drawSlicePlan(T) {
  dispose(groups.slicePlan); groups.slicePlan.clear();
  const plans = slicePlans(T);
  T.slicePlans = plans;
  groups.slicePlan.visible = S.step === "cut" && $("#tSlices").checked;
  $("#legSlice").hidden = !plans.length || !$("#tSlices").checked;
  $("#legSliceN").textContent = plans.length ? String(plans.filter(Boolean).length) : "";
  sliceNote(plans);
  if (!plans.length) return;
  const w = Math.max(1.2, size() * 0.01);
  // pieces sliced in the same plane share one sheet and one line
  const byPlane = new Map();
  plans.forEach((pl, i) => {
    if (!pl) return;
    const k = `${pl.d.toFixed(3)}|${pl.normal.toArray().map((x) => x.toFixed(4)).join()}`;
    if (!byPlane.has(k)) byPlane.set(k, []);
    byPlane.get(k).push(i);
  });
  for (const idx of byPlane.values()) {
    const { normal: n, d } = plans[idx[0]];
    const cells = idx.flatMap((i) => T.pieces[i].cells.map((ci) => T.cells[ci]));
    // the sheet: each block cut through where the slice goes
    const polys = cells.map((L) => clipPolytope(L.poly, n, d, null).cap).filter(Boolean);
    const sheet = new THREE.Mesh(fanGeometry(polys), new THREE.MeshBasicMaterial({ color: COL.plan, transparent: true, opacity: 0.22, side: THREE.DoubleSide, depthWrite: false }));
    const edge = new THREE.LineSegments(lineGeometry(outline(polys)), new THREE.LineBasicMaterial({ color: COL.plan, transparent: true, opacity: 0.8 }));
    // where it meets the latex: a narrow band, so it reads from any side
    const seg = latexSection(n, d), pos = [];
    const inside = (x, y, z) => cells.some((L) => L.hs.every((h) => h.n.x * x + h.n.y * y + h.n.z * z - h.d >= -0.01));
    const a = new V3(), b = new V3(), s = new V3(), u = new V3(), v = new V3();
    const quad = (p, q, o) => pos.push(
      p.x - o.x, p.y - o.y, p.z - o.z, q.x - o.x, q.y - o.y, q.z - o.z, q.x + o.x, q.y + o.y, q.z + o.z,
      p.x - o.x, p.y - o.y, p.z - o.z, q.x + o.x, q.y + o.y, q.z + o.z, p.x + o.x, p.y + o.y, p.z + o.z);
    for (let i = 0; i < seg.length; i += 6) {
      a.set(seg[i], seg[i + 1], seg[i + 2]); b.set(seg[i + 3], seg[i + 4], seg[i + 5]);
      if (!inside((a.x + b.x) / 2, (a.y + b.y) / 2, (a.z + b.z) / 2)) continue;
      s.subVectors(b, a); if (s.lengthSq() < 1e-12) continue;
      u.copy(n).multiplyScalar(w / 2);
      v.crossVectors(n, s).normalize().multiplyScalar(w / 2);
      quad(a, b, u); quad(a, b, v);
    }
    const gl = new THREE.BufferGeometry(); gl.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
    // pulled toward the camera a little so it wins over the latex it lies on
    const line = new THREE.Mesh(gl, new THREE.MeshBasicMaterial({ color: COL.plan, side: THREE.DoubleSide, transparent: true, polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -8 }));
    const ids = idx.map((i) => T.pieces[i].id);
    sheet.userData = { pieces: ids, part: "sheet" }; edge.userData = { pieces: ids, part: "edge" }; line.userData = { pieces: ids, part: "line" };
    groups.slicePlan.add(line); // only the line on the model: a sheet out past it is one plane too many
    sheet.geometry.dispose(); edge.geometry.dispose();
  }
  // the dot to drag it by, and a short arrow each way along its normal
  const pl = plans.find(Boolean);
  if (pl) {
    const hs = Math.max(2.5, size() * 0.013);
    const dot = new THREE.Mesh(new THREE.SphereGeometry(hs * (sliceDrag ? 1.25 : 1), 16, 12), new THREE.MeshBasicMaterial({ color: COL.plan, depthTest: false, transparent: true, opacity: 0.95 }));
    dot.position.copy(pl.at); dot.renderOrder = 6; dot.userData = { sliceHandle: true, part: "handle" };
    const a = pl.at.clone().addScaledVector(pl.normal, -hs * 4), b = pl.at.clone().addScaledVector(pl.normal, hs * 4);
    const ax = new THREE.Line(new THREE.BufferGeometry().setFromPoints([a, b]), new THREE.LineBasicMaterial({ color: COL.plan, depthTest: false, transparent: true }));
    ax.renderOrder = 6; ax.userData = { part: "handle" };
    groups.slicePlan.add(dot, ax);
  }
  highlight();
}
function sliceNote(plans) {
  const el = $("#sliceNote");
  $("#sliceReset").hidden = S.sliceAt == null;
  if (!plans.length) { el.textContent = "Add a cut to see where the test slice goes."; return; }
  const t = +S.settings.test_slice_mm || 0.4, got = plans.filter(Boolean), pl = got[0];
  const where = S.settings.test_slice_style === "HORIZONTAL" ? `a level ${t} mm slice, ${pl.why}` : `an upright ${t} mm slice ${sliceDeg() === 0 ? "across the main seam" : sliceDeg() === 90 ? "along the main seam" : `turned ${sliceDeg()}° from across the main seam`}, through the ${pl.why === "top of the latex" ? "tallest point of the latex" : pl.why}`;
  const nums = got.map((p) => p.piece + 1), list = nums.length > 1 ? `${nums.slice(0, -1).join(", ")} and ${nums.at(-1)}` : String(nums[0]);
  el.textContent = `Shown in pink in the view: ${where}, through ${nums.length > 1 ? `pieces ${list}` : `piece ${list}`}. Drag the pink dot to move it${S.settings.test_slice_style === "HORIZONTAL" ? "" : ", or turn it with Slice angle"}.`;
  $("#sliceAngleRow").hidden = S.settings.test_slice_style === "HORIZONTAL";
  if (document.activeElement !== $("#sliceAngle")) $("#sliceAngle").value = sliceDeg();
  $("#sliceAngleV").textContent = `${sliceDeg()}°`;
}
// selection and hover colours, without rebuilding anything
function highlight() {
  const activeCut = S.active;
  for (const [key, o] of meshes.segs) {
    const picked = S.selSegs.has(key), hov = S.hover && S.hover.kind === "seg" && S.hover.key === key;
    const ofCut = o.cut === activeCut || S.selCuts.has(o.cut);
    const all = S.mode === "lines"; // picking lines: show every plane
    o.m.material.color.copy(picked ? COL.pick : COL.plane);
    o.m.material.opacity = picked ? 0.42 : hov ? 0.34 : ofCut ? 0.22 : all ? 0.13 : 0;
    o.e.material.color.copy(picked ? COL.pick : COL.plane);
    o.e.material.opacity = picked || hov ? 1 : ofCut ? 0.8 : all ? 0.55 : 0;
  }
  const anyPiece = S.selPieces.size > 0;
  for (const [id, o] of meshes.pieces) {
    const sel = S.selPieces.has(id), hov = S.hover && S.hover.kind === "piece" && S.hover.key === id;
    o.m.material.opacity = sel ? 0.1 : hov ? 0.06 : 0;
    o.e.material.opacity = sel ? 0.85 : hov ? 0.6 : anyPiece ? 0.15 : 0.35;
  }
  if (anyPiece) for (const [key, o] of meshes.segs) {
    if (S.selSegs.has(key) || o.cut === activeCut || S.selCuts.has(o.cut)) continue;
    o.m.material.opacity = S.mode === "lines" ? 0.05 : 0; o.e.material.opacity = S.mode === "lines" ? 0.2 : 0;
  }
  for (const o of groups.slicePlan.children) {
    const on = !anyPiece || (o.userData.pieces || []).some((id) => S.selPieces.has(id));
    o.material.opacity = { sheet: on ? 0.2 : 0.04, edge: on ? 0.8 : 0.15, line: on ? 1 : 0.25, handle: 0.95 }[o.userData.part] ?? o.material.opacity;
  }
}
// the view handle sits on the cut, in the middle of the lines it still has:
// Z along its normal, X level in its plane
function placeHandle(inf, c) {
  const at = new V3(); let w = 0;
  for (const s of S.T.segs) if (s.cut === c.id) for (const pts of s.polys) {
    const a = pts.length >= 3 ? Math.max(1e-6, pts.slice(1, -1).reduce((sum, p, i) => sum + p.clone().sub(pts[0]).cross(pts[i + 2].clone().sub(pts[0])).length() / 2, 0)) : 0;
    const m = pts.reduce((q, p) => q.add(p), new V3()).multiplyScalar(1 / pts.length);
    at.addScaledVector(m, a); w += a;
  }
  const n = inf.n.clone();
  let x = c.kind === "level" ? new V3(-Math.sin(rad(c.az)), Math.cos(rad(c.az)), 0) : new V3(0, 0, 1).cross(n);
  x.sub(n.clone().multiplyScalar(x.dot(n)));
  if (x.lengthSq() < 1e-9) x = new V3(1, 0, 0).sub(n.clone().multiplyScalar(n.x));
  x.normalize();
  const y = n.clone().cross(x);
  handle.quaternion.setFromRotationMatrix(new THREE.Matrix4().makeBasis(x, y, n));
  handle.position.copy(w > 0 ? at.multiplyScalar(1 / w) : inf.point);
}
// turn and tilt for a normal, keeping the cut's kind
function anglesFor(kind, nIn, tmax) {
  const n = nIn.clone().normalize();
  let az, t;
  if (kind === "level") {
    if (n.z < 0) n.negate();
    t = deg(Math.acos(Math.min(1, n.z))); az = Math.hypot(n.x, n.y) < 1e-6 ? 0 : deg(Math.atan2(n.y, n.x));
  } else {
    az = deg(Math.atan2(n.y, n.x)); t = deg(Math.asin(clamp(n.z, -1, 1)));
  }
  if (az < 0) { az += 180; t = -t; }
  if (az >= 180) { az -= 180; t = -t; }
  return { az: Math.round(az * 10) / 10, tilt: Math.round(clamp(t, -tmax, tmax) * 10) / 10 };
}
function onHandleMove(mode) {
  const c = cutById(S.active), inf = infoOf(S.active);
  if (!c || !inf || !inf.valid) return;
  if (mode === "translate") {
    const t = handle.position.dot(inf.n);
    let pos = clamp((t - inf.range[0]) / (inf.range[1] - inf.range[0] || 1), 0.01, 0.99);
    if (shiftDown) pos = clamp(Math.round(pos * 20) / 20, 0.01, 0.99);
    c.pos = pos;
  } else {
    const a = anglesFor(c.kind, new V3(0, 0, 1).applyQuaternion(handle.quaternion), tiltMax(c));
    if (shiftDown) { a.az = wrap180(Math.round(a.az / 5) * 5); a.tilt = clamp(Math.round(a.tilt / 5) * 5, -tiltMax(c), tiltMax(c)); }
    c.az = a.az; c.tilt = a.tilt;
    // turn about the handle, so the cut stays where you grabbed it
    const n = cutNormal(c); let lo = Infinity, hi = -Infinity;
    for (const v of inf.scopeVerts) { const t = n.dot(v); lo = Math.min(lo, t); hi = Math.max(hi, t); }
    c.pos = clamp((n.dot(handle.position) - lo) / (hi - lo || 1), 0.01, 0.99);
  }
  c.auto = false; syncCard(c); refresh({ keepHandle: true });
}

// ------------------------------------------------------------ cut cards
function scopeLabel(c) {
  if (c.parent == null) return "whole shell";
  const ids = parentIds(c);
  const last = String(ids[0]).split(".").pop();
  const k = last === "0" ? -1 : cutIndex(+last.slice(0, -1));
  return ids.length > 1 ? "inside a joined piece" : k >= 0 ? `inside cut ${k + 1}` : "one piece";
}
const fieldVal = (c, f) => (f === "pos" ? Math.round(c.pos * 1000) / 10 : c[f]);
const OPT_ICON = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2.5"/><path d="M12 1v4M12 19v4M1 12h4M19 12h4"/></svg>';
function renderCuts() {
  const box = $("#cuts");
  box.innerHTML = "";
  S.cuts.forEach((c, i) => {
    const depth = c.parent == null ? 0 : Math.max(...parentIds(c).map((p) => String(p).split(".").length - 1));
    const open = c.id === S.active;
    const el = document.createElement("section");
    el.className = "cut" + (open ? " open" : "") + (open || S.selCuts.has(c.id) ? " sel" : "");
    el.dataset.cut = c.id;
    el.style.marginLeft = Math.min(depth, 4) * 14 + "px";
    el.setAttribute("aria-label", `Cut ${i + 1}`);
    const tm = tiltMax(c);
    const kindWord = c.kind === "level" ? "Level" : "Upright";
    const row = (f, label, min, max, unit, title) => `
      <div class="slider" data-f="${f}"><label for="${f}${c.id}">${label}</label>
        <input id="${f}${c.id}" type="range" min="${min}" max="${max}" step="0.1" value="${fieldVal(c, f)}">
        <span class="val"><input type="number" step="any" value="${f1(fieldVal(c, f))}" aria-label="${label} (${unit === "°" ? "degrees" : "percent"})"><span>${unit}</span></span>
        <button type="button" class="opt" data-opt="${f}" title="${title}" aria-label="${title}">${OPT_ICON}</button></div>`;
    el.innerHTML = `
      <div class="cut-head"><span class="strong">Cut ${i + 1}</span><span class="scope">${scopeLabel(c)}</span>${c.auto ? '<span class="tag">auto</span>' : ""}${c.mirrorOf != null && cutById(c.mirrorOf) ? `<span class="tag">mirror of ${cutIndex(c.mirrorOf) + 1}</span>` : ""}<span class="tag part" hidden>part removed</span>
        <button type="button" class="x" aria-label="Remove cut ${i + 1}" title="Remove this cut (Delete)">✕</button></div>
      ${open ? `
      <div class="seg" role="group" aria-label="Cut direction">
        <button type="button" data-kind="upright" class="${c.kind !== "level" ? "on" : ""}">Upright</button>
        <button type="button" data-kind="level" class="${c.kind === "level" ? "on" : ""}">Level</button>
      </div>
      ${row("az", "Turn", 0, 179.9, "°", "Find the turn with the least overhang")}
      ${row("tilt", "Tilt", -tm, tm, "°", "Find the tilt with the least overhang")}
      ${row("pos", "Position", 1, 99, "%", "Find the position with the least overhang")}
      <div class="card-acts"><button type="button" class="btn sm optAll" title="Try turn, tilt and position together (O)">Optimize cut</button>
        <button type="button" class="btn sm mirror" title="Copy this cut to the other side, reflected">Mirror…</button></div>` :
      `<div class="summary mono">${kindWord} · turn ${f1(c.az)}° · tilt ${f1(c.tilt)}° · ${f1(fieldVal(c, "pos"))}%</div>`}`;
    el.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || e.target.closest("input, button")) return;
      selectCut(c.id, e.shiftKey);
    });
    el.addEventListener("contextmenu", (e) => { e.preventDefault(); if (!S.selCuts.has(c.id)) selectCut(c.id, false); cutMenu(e.clientX, e.clientY); });
    el.querySelector(".x").onclick = (e) => { e.stopPropagation(); deleteCuts([c.id]); };
    if (open) {
      el.querySelectorAll("[data-kind]").forEach((b) => b.onclick = () => {
        if (c.kind === b.dataset.kind) return;
        mark(null); c.kind = b.dataset.kind; c.tilt = 0; c.auto = false; renderCuts(); refresh();
      });
      el.querySelectorAll(".slider").forEach((s) => {
        const f = s.dataset.f, range = s.querySelector("input[type=range]"), num = s.querySelector("input[type=number]");
        // one drag of a slider is one step back, however long it takes
        let sliding = false;
        range.addEventListener("pointerdown", () => { mark(null); sliding = true; });
        range.addEventListener("change", () => { sliding = false; });
        range.addEventListener("input", () => {
          let v = +range.value;
          v = shiftDown ? Math.round(v / 5) * 5 : f === "pos" ? Math.round(v * 2) / 2 : Math.round(v);
          setField(c, f, v, sliding ? false : `slide:${c.id}:${f}`);
        });
        range.addEventListener("keydown", (e) => {
          const k = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[e.key];
          if (!k) return;
          e.preventDefault();
          setField(c, f, fieldVal(c, f) + k * (e.shiftKey ? 5 : 1), `key:${c.id}:${f}`);
        });
        num.addEventListener("change", () => {
          const v = parseFloat(num.value);
          if (!Number.isFinite(v)) { num.value = f1(fieldVal(c, f)); return; }
          setField(c, f, v, null);
        });
        num.addEventListener("keydown", (e) => { if (e.key === "Enter") num.blur(); if (e.key === "Escape") { num.value = f1(fieldVal(c, f)); num.blur(); } });
      });
      el.querySelectorAll("[data-opt]").forEach((b) => b.onclick = () => optimize(c.id, [b.dataset.opt]));
      el.querySelector(".optAll").onclick = () => optimize(c.id, ["az", "tilt", "pos"]);
      el.querySelector(".mirror").onclick = (e) => {
        const r = e.currentTarget.getBoundingClientRect();
        openMenu(r.left, r.bottom + 4, [
          { label: "Mirror left ↔ right", act: () => mirrorCuts([c.id], "lr") },
          { label: "Mirror front ↔ back", act: () => mirrorCuts([c.id], "fb") },
        ]);
      };
    }
    box.appendChild(el);
  });
  if (S.T) cutTags(S.T);
}
function setField(c, f, v, key) {
  if (key !== false) mark(key);
  if (f === "pos") c.pos = clamp(v / 100, 0.01, 0.99);
  else if (f === "az") c.az = wrap180(v);
  else c.tilt = clamp(v, -tiltMax(c), tiltMax(c));
  c.auto = false; syncCard(c); refreshSoon();
}
// put a cut's numbers back on its card without rebuilding it
function syncCard(c) {
  const el = $(`#cuts [data-cut="${c.id}"]`); if (!el) return;
  el.querySelectorAll(".slider").forEach((s) => {
    const f = s.dataset.f, v = fieldVal(c, f);
    const range = s.querySelector("input[type=range]"), num = s.querySelector("input[type=number]");
    if (document.activeElement !== range) range.value = v;
    if (document.activeElement !== num) num.value = f1(v);
  });
  el.querySelector(".cut-head .tag:not(.part)")?.remove();
}
function cutTags(T) {
  S.cuts.forEach((c) => {
    const el = $(`#cuts [data-cut="${c.id}"] .tag.part`);
    if (!el) return;
    const inner = T.innerCount.get(c.id), live = T.segCount.get(c.id);
    el.hidden = !inner;
    el.textContent = live ? "part removed" : "no lines left";
    el.closest(".cut").classList.toggle("empty", !!inner && !live);
  });
}
function selectCut(id, add) {
  showTab("cuts");
  if (add) {
    if (S.selCuts.has(id)) { S.selCuts.delete(id); if (S.active === id) S.active = [...S.selCuts].pop() ?? null; }
    else { S.selCuts.add(id); S.active = id; }
  } else {
    if (S.active === id && S.selCuts.size === 1 && !S.selSegs.size) return;
    S.selCuts = new Set([id]); S.active = id;
  }
  S.selSegs.clear(); S.selPieces.clear();
  renderCuts(); refresh();
}

$("#addCut").onclick = () => {
  mark(null);
  const first = S.cuts[0];
  const n = first ? cutNormal({ kind: "upright", az: (first.az + 90) % 180, tilt: 0 }) : new V3(0, 1, 0);
  const c = newCut(null, n, 0.5);
  S.active = c.id; S.selCuts = new Set([c.id]); renderCuts(); refresh();
};
$("#bestCut").onclick = () => withBusy("Finding the best first cut", async () => {
  const sg = await api("/api/suggest", { max_tilt: S.settings.max_tilt_deg });
  mark(null);
  const keep = S.cuts[0]?.id;
  const { c, point } = cutFromSuggestion(sg, keep);
  const was = S.cuts[0] && JSON.stringify([S.cuts[0].kind, S.cuts[0].az, S.cuts[0].tilt, +S.cuts[0].pos.toFixed(3)]);
  if (S.cuts.length) { c.parent = S.cuts[0].parent; S.cuts[0] = c; } else S.cuts.push(c);
  placeFromPoint(c, point); c.auto = true;
  S.active = c.id; S.selCuts = new Set([c.id]); renderCuts(); refresh();
  if (was === JSON.stringify([c.kind, c.az, c.tilt, +c.pos.toFixed(3)])) toast(`Cut 1 is already the best first cut (${slicePct(100 * compute([{ ...c, parent: null }], [], {}).bad / outTri.whole)} overhang on its own).`, true);
  spareSuggested(sg, "cut");
});
// ------------------------------------------------------------ slice it for me
// Overhang (as a % of the latex) one more piece has to save to be worth it.
const SLICE_PENALTY = 0.4, SUGGEST_PENALTY = 0.2;
function sliceCtx(first) {
  const num = (v, d) => (Number.isFinite(+v) && v !== "" ? +v : d);
  return {
    saved: { cuts: S.cuts, joins: S.joins, pulls: S.pulls },
    tri: outTri, verts: outPos(), opts: opts(), tol: tol(), first,
    centre: new V3(...S.scan.center),
    minFrac: clamp(num(S.settings.min_piece_pct, 7), 1, 45) / 100,
    maxPieces: Math.round(clamp(num(S.settings.auto_max_pieces, 6), 2, 16)),
    maxTilt: num(S.settings.max_tilt_deg, 30),
    penalty: SLICE_PENALTY, marked: spareMarks(),
    compute: (cuts, joins) => { S.cuts = cuts; S.joins = joins; S.pulls = {}; return compute(); },
    nextId: () => S.nextId++,
    say: async (t) => { $("#busySub").textContent = t; await nextFrame(); },
  };
}
const SLICE_HOW = {
  worst: "cut 1, then the piece with the most overhang split again and again",
  "layers across": "layers side to side, each split its own way",
  "layers front to back": "layers front to back, each split its own way",
  "layers level": "level layers, each split its own way",
  "layers along the first cut": "layers along cut 1, each split its own way",
  "first cut, then each half in layers": "cut 1, then each half in layers",
};
const sliceHow = (r) => (r.cuts.length === 1 ? "one cut is all it needs" : SLICE_HOW[r.how] || r.how);
const slicePct = (v) => (v < 0.005 ? "0%" : v.toFixed(v < 1 ? 2 : 1) + "%");
function applySlice(r, beforePct) {
  sliceApplying = true;
  try { mark(null); } finally { sliceApplying = false; }
  S.cuts = r.cuts.map((c) => ({ ...c })); S.joins = []; S.pulls = {};
  S.active = null; S.selCuts.clear(); S.selSegs.clear(); S.selPieces.clear();
  renderCuts(); refresh();
  $$("#sliceAlts button").forEach((b) => b.classList.toggle("on", b._r === r));
  toast(`${r.pieces} pieces: ${sliceHow(r)}. Overhang ${beforePct != null ? slicePct(beforePct) + " → " : ""}${slicePct(100 * S.T.bad / outTri.whole)}, smallest piece ${Math.round(100 * r.minShare)}% of the shell.${r.miss ? ` No layout that was tried keeps off every marked place: ${spareCrossed()}` : ""}`, !r.miss);
}
$("#sliceAuto").onclick = () => withBusy("Slicing the shell", async () => {
  if (!S.T || !latexTri) throw new Error("Load a scan first.");
  const beforePct = S.cuts.length ? 100 * S.T.bad / outTri.whole : null;
  if (twoMore().length && skinIs()) throw new Error("Slice automatically works from one parting cut. Set Skin to Two halves on the Mold tab first, or use Suggest cuts, which keeps every seam.");
  const parting = S.two?.on && skinIs() ? twoPick()?.c : null; // a two-piece skin parts there, so every layout has to
  let first = parting || S.cuts[0] ? { ...(parting || S.cuts[0]), parent: null } : null;
  if (!first) {
    const sg = await api("/api/suggest", { max_tilt: S.settings.max_tilt_deg });
    const { c, point } = cutFromSuggestion(sg);
    const tmp = sliceCtx(null);
    if (!slicePlace(tmp, [], c, point)) throw new Error("Could not place a first cut. Add one by hand, then try again.");
    first = c;
  }
  const ctx = sliceCtx(first);
  let res;
  try { res = await sliceShell(ctx); } finally { S.cuts = ctx.saved.cuts; S.joins = ctx.saved.joins; S.pulls = ctx.saved.pulls; }
  const ok = res.filter((r) => r.ok && (!parting || r.cuts.some((c) => c.parent == null && c.kind === first.kind && c.az === first.az && c.tilt === first.tilt && c.pos === first.pos)));
  if (!ok.length) { refresh(); throw new Error(`Every layout had a piece smaller than ${Math.round(ctx.minFrac * 100)}% of the shell. Lower Minimum piece in Settings and try again.`); }
  // the best layout for each number of pieces, to switch between
  const byCount = new Map();
  for (const r of ok) if (!byCount.has(r.pieces)) byCount.set(r.pieces, r);
  const alts = [...byCount.values()].sort((a, b) => a.pieces - b.pieces).slice(0, 6);
  const box = $("#sliceAlts");
  box.innerHTML = "<span>Other layouts:</span>";
  for (const r of alts) {
    const b = document.createElement("button");
    b.type = "button"; b._r = r;
    b.textContent = `${r.pieces} pieces · ${slicePct(r.over)}`;
    b.title = `${sliceHow(r)[0].toUpperCase() + sliceHow(r).slice(1)}. Minimum piece ${Math.round(100 * r.minShare)}% of the shell.`;
    b.onclick = () => applySlice(r, null);
    box.appendChild(b);
  }
  box.hidden = alts.length < 2;
  applySlice(ok[0], beforePct);
});
$("#autoCuts").onclick = () => withBusy("Looking for more cuts", async () => {
  if (!S.cuts.length) throw new Error("Add a first cut, or use Find best first cut.");
  const ctx = sliceCtx({ ...S.cuts[0], parent: null });
  ctx.compute = (cuts, joins) => { S.cuts = cuts; S.joins = joins; S.pulls = ctx.saved.pulls; return compute(); };
  let steps;
  try { steps = await suggestMore(ctx, { cuts: S.cuts, joins: S.joins }); } finally { S.cuts = ctx.saved.cuts; S.joins = ctx.saved.joins; S.pulls = ctx.saved.pulls; }
  const now = steps[0], score = (r) => r.over + SUGGEST_PENALTY * r.pieces + (r.locked > now.locked ? 1000 : 0);
  const best = steps.reduce((a, r) => (score(r) < score(a) ? r : a), now);
  if (best === now) { refresh(); toast(`No cut that helps enough${now.pieces >= ctx.maxPieces ? ` (already ${now.pieces} pieces, the most Maximum pieces allows)` : ""}. Overhang is ${now.over.toFixed(1)}%.${steps.blocked ? " A cut that helps would cross a marked place." : ""}`, !steps.blocked); return; }
  mark(null);
  const added = best.cuts.length - now.cuts.length;
  S.cuts = best.cuts.map((c) => ({ ...c }));
  S.active = S.cuts[S.cuts.length - 1].id; S.selCuts = new Set([S.active]);
  renderCuts(); refresh();
  toast(`Added ${added} cut${added > 1 ? "s" : ""}. Overhang ${now.over.toFixed(1)}% → ${best.over.toFixed(1)}%.${steps.blocked ? " One more would help, but it would cross a marked place." : ""}`, true);
});
["tOver", "tPlanes", "tPieces"].forEach((id) => $("#" + id).onchange = () => refresh());
$("#tPour").onchange = () => { groups.pour.visible = $("#tPour").checked; };
$("#tSlices").onchange = () => { groups.slicePlan.visible = S.step === "cut" && $("#tSlices").checked; $("#legSlice").hidden = !$("#tSlices").checked || !S.cuts.length; };

// ------------------------------------------------------------ optimize
// Try one setting of a cut across its range, keep the one with the least
// overhang (pieces that would lock each other in count as a lot), then home in.
let optRun = null;
async function optimize(id, fields) {
  if (optRun) return;
  const c = cutById(id); if (!c) return;
  if (edgesOn() && [twoPick()?.c.id, ...(S.two.more || [])].includes(id)) { EDGES.key = ""; edgesOut(null); } // the rubber edges stand along this very cut: they are worked out again once it has its place
  const i = cutIndex(id);
  mark(null);
  const total = outTri.whole;
  const before = compute();
  const was = { az: c.az, tilt: c.tilt, pos: c.pos };
  optRun = { cancel: false };
  const names = { az: "turn", tilt: "tilt", pos: "position" };
  $("#busyTitle").textContent = `Optimizing cut ${i + 1}…`; $("#busySub").textContent = ""; $("#busyCancel").hidden = false; $("#busy").hidden = false;
  try {
    const passes = fields.length > 1 ? 2 : 1;
    for (let p = 0; p < passes && !optRun.cancel; p++) for (const f of fields) {
      if (optRun.cancel) break;
      await lineSearch(c, f, (v, cost) => {
        $("#busySub").textContent = `Trying ${names[f]} ${f === "pos" ? f1(v * 100) + "%" : f1(v) + "°"} · overhang ${(100 * cost / total).toFixed(1)}%`;
      });
    }
  } finally {
    $("#busy").hidden = true; $("#busyCancel").hidden = true;
  }
  const cancelled = optRun.cancel; optRun = null;
  if (cancelled) { Object.assign(c, was); renderCuts(); refresh(); toast("Stopped. The cut is back where it was."); return; }
  c.auto = false;
  renderCuts(); refresh();
  const a = 100 * before.bad / total, b = 100 * S.T.bad / total;
  const dp = Math.abs(a - b) < 0.1 ? 2 : 1;
  const what = fields.length > 1 ? "turn, tilt and position" : names[fields[0]];
  toast(b < a - 0.01 || S.T.locked.length < before.locked.length ? `Cut ${i + 1}: overhang ${a.toFixed(dp)}% → ${b.toFixed(dp)}% (${what}).` :
    `Cut ${i + 1} already had its best ${what}.`, true);
}
async function lineSearch(c, f, say) {
  const total = outTri.whole;
  const tm = Math.min(tiltMax(c), +S.settings.max_tilt_deg || 45);
  const spec = f === "az" ? { lo: 0, hi: 180 - 7.5, step: 7.5, min: 0.5, span: 90, wrap: true } :
    f === "tilt" ? { lo: -tm, hi: tm, step: 5, min: 0.5, span: 2 * tm } : { lo: 0.04, hi: 0.96, step: 0.04, min: 0.004, span: 1 };
  const start = c[f];
  const norm = (v) => (spec.wrap ? wrap180(v) : clamp(v, spec.lo, spec.hi));
  const dist = (v) => (spec.wrap ? Math.min(Math.abs(v - start), 180 - Math.abs(v - start)) : Math.abs(v - start));
  // a small nudge toward where it started, so a flat stretch doesn't move it
  const costAt = (v) => { c[f] = v; const T = compute(); return [T.cost + 0.002 * total * dist(v) / spec.span, T.cost]; };
  // let the screen update now and then, not after every try
  let last = performance.now();
  const breathe = async (v, raw) => {
    if (performance.now() - last < 80) return;
    say(v, raw); await nextFrame(); last = performance.now();
  };
  let best = { v: start, s: costAt(start)[0] };
  for (let v = spec.lo; v <= spec.hi + 1e-9; v += spec.step) {
    const [s, raw] = costAt(norm(v));
    if (s < best.s) best = { v: norm(v), s };
    await breathe(v, raw); if (optRun.cancel) return;
  }
  for (let st = spec.step / 2; st >= spec.min; st /= 2) {
    for (const v of [norm(best.v - st), norm(best.v + st)]) {
      const [s, raw] = costAt(v);
      if (s < best.s) best = { v, s };
      await breathe(v, raw); if (optRun.cancel) return;
    }
  }
  c[f] = f === "pos" ? Math.round(best.v * 1000) / 1000 : Math.round(best.v * 10) / 10;
}
$("#busyCancel").onclick = () => { if (optRun) optRun.cancel = true; };

// ------------------------------------------------------------ pieces
function pullWords(d) {
  const az = (deg(Math.atan2(d.y, d.x)) + 360) % 360, up = deg(Math.asin(clamp(d.z, -1, 1)));
  return up > 80 ? "straight up" : `turn ${Math.round(az)}°, up ${Math.round(up)}°`;
}
// a cut that splits just this piece names its block, or all its blocks if it was joined
const pieceParent = (T, P) => (P.cells.length === 1 ? T.cells[P.cells[0]].id : P.cells.map((ci) => T.cells[ci].id));
const child = (pid, cutId, side) => (Array.isArray(pid) ? pid.map((x) => `${x}.${cutId}${side}`) : `${pid}.${cutId}${side}`);
// Which way a split runs comes from where you're looking: left | right and
// front | back are as seen on screen, snapped to the nearest square direction
// (along or across the first cut, or along or across any upright cut).
const WAYS = { lr: "left | right", fb: "front | back", tb: "top | bottom" };
function splitNormal(way) {
  if (way === "tb") return new V3(0, 0, 1);
  const f = camera.getWorldDirection(new V3()); f.z = 0;
  if (f.lengthSq() < 1e-4) { f.set(0, 1, 0).applyQuaternion(camera.quaternion); f.z = 0; } // looking straight down
  f.normalize();
  const want = way === "fb" ? f : new V3(f.y, -f.x, 0);
  const T = S.T, cands = [T.frame.ex.clone(), T.frame.ey.clone()];
  for (const c of S.cuts) if (c.kind !== "level") {
    const n = cutNormal(c); n.z = 0;
    if (n.lengthSq() > 1e-4) { n.normalize(); cands.push(n, new V3(-n.y, n.x, 0)); }
  }
  let best = cands[0], bd = -1;
  for (const n of cands) { const d = Math.abs(n.dot(want)); if (d > bd + 1e-6) { bd = d; best = n; } }
  return canonical(best);
}
// Split the picked pieces with one shared plane (or a few, for more parts).
// Picking every piece makes it a whole-shell cut.
function splitPieces(ids, way, parts = 2) {
  const T = S.T;
  const Ps = [...new Set(ids)].map((id) => T.pieces.find((l) => l.id === id)).filter(Boolean);
  if (!Ps.length) return;
  mark(null);
  const n = splitNormal(way), k = clamp(Math.round(parts) || 2, 2, 6);
  // Pieces that sit across this direction from each other (the two halves of a
  // left | right cut, split left | right again) each get their own cut through
  // their own middle. Pieces that overlap along it share one plane.
  const span = (P) => {
    let lo = Infinity, hi = -Infinity;
    for (const ci of P.cells) for (const f of T.cells[ci].poly.faces) for (const v of f.pts) { const t = n.dot(v); lo = Math.min(lo, t); hi = Math.max(hi, t); }
    return [lo, hi];
  };
  const bunches = [];
  for (const it of Ps.map((P) => ({ P, r: span(P) })).sort((a, b) => a.r[0] - b.r[0])) {
    const g = bunches.find((g) => Math.min(g.r[1], it.r[1]) - Math.max(g.r[0], it.r[0]) > 0.5 * Math.min(g.r[1] - g.r[0], it.r[1] - it.r[0]));
    if (g) { g.Ps.push(it.P); g.r = [Math.min(g.r[0], it.r[0]), Math.max(g.r[1], it.r[1])]; } else bunches.push({ Ps: [it.P], r: it.r.slice() });
  }
  const all = bunches.length === 1 && Ps.length === T.pieces.length;
  // more than two: take off the two outside parts first, then the middle,
  // so the middle stays one piece you can split differently later
  const go = (pid, k, first) => {
    if (k <= 1) return;
    const c1 = newCut(first && all ? null : pid, n, 1 / k);
    const rest = child(pid, c1.id, "p");
    if (k === 2) return;
    const c2 = newCut(rest, n, (k - 2) / (k - 1));
    go(child(rest, c2.id, "n"), k - 2, false);
  };
  for (const g of bunches) {
    const cells = g.Ps.flatMap((P) => P.cells.map((ci) => T.cells[ci].id));
    go(all ? "0" : cells.length === 1 ? cells[0] : cells, k, true);
  }
  S.active = S.cuts[S.cuts.length - 1].id; S.selCuts = new Set([S.active]); S.selPieces.clear();
  renderCuts(); refresh();
  const what = Ps.length === 1 ? "the piece" : Ps.length === T.pieces.length ? "every piece" : `${Ps.length} pieces`;
  toast(`Split ${what} ${WAYS[way]}${k > 2 ? ` into ${k}` : ""}. Drag the arrow to slide it or a ring to turn it.`, true);
}
const pickedOr = (id) => (S.selPieces.has(id) ? [...S.selPieces] : [id]);

// ------------------------------------------------------------ mirror
// A mirrored cut is the same cut reflected across the middle of the scan,
// left <-> right or front <-> back as you're looking at it. It goes right
// after the cut it mirrors, inside the matching piece on the other side.
function mirrorPlane(way) {
  const f = camera.getWorldDirection(new V3()); f.z = 0;
  if (f.lengthSq() < 1e-4) { f.set(0, 1, 0).applyQuaternion(camera.quaternion); f.z = 0; }
  f.normalize();
  const want = way === "fb" ? f : new V3(f.y, -f.x, 0);
  const cands = [new V3(1, 0, 0), new V3(0, 1, 0), S.T.frame.ex.clone(), S.T.frame.ey.clone()];
  let m = cands[0], bd = -1;
  for (const n of cands) { const d = Math.abs(n.dot(want)); if (d > bd + 1e-6) { bd = d; m = n; } }
  const pos = outPos(); let lo = Infinity, hi = -Infinity;
  for (let i = 0; i < pos.length; i += 3) { const t = pos[i] * m.x + pos[i + 1] * m.y + pos[i + 2] * m.z; lo = Math.min(lo, t); hi = Math.max(hi, t); }
  return { m: m.normalize(), mid: (lo + hi) / 2 };
}
const inside = (cell, q) => cell.hs.every((h) => h.n.dot(q) - h.d >= -1e-6);
function mirrorCuts(ids, way) {
  if (!S.T) return;
  const { m, mid } = mirrorPlane(way);
  const reflN = (v) => v.clone().sub(m.clone().multiplyScalar(2 * v.dot(m)));
  const reflP = (p) => p.clone().sub(m.clone().multiplyScalar(2 * (p.dot(m) - mid)));
  mark(null);
  const order = [...ids].sort((a, b) => cutIndex(a) - cutIndex(b));
  const made = []; let same = 0;
  for (const id of order) {
    const c = cutById(id); if (!c) continue;
    const i = cutIndex(id);
    const Ti = evaluate(S.cuts, outTri, outPos(), opts(), i + 1);
    const inf = Ti.info[i]; if (!inf || !inf.valid) continue;
    const n2 = canonical(reflN(inf.n)), p2 = reflP(inf.point), d2 = n2.dot(p2);
    let parent = null;
    if (c.parent != null) {
      // the pieces it splits, at the time it splits them, mirrored
      const before = evaluate(S.cuts, outTri, outPos(), opts(), i);
      const got = new Set();
      for (const tid of inf.targets) {
        const L = before.cells.find((x) => x.id === tid); if (!L) continue;
        const q = reflP(L.centroid);
        const M = before.cells.find((x) => inside(x, q)); if (M) got.add(M.id);
      }
      if (!got.size) continue;
      parent = got.size === 1 ? [...got][0] : [...got];
    }
    // already symmetric: the mirror lands on itself
    const sameParent = JSON.stringify(parent) === JSON.stringify(c.parent ?? null);
    if (sameParent && Math.abs(Math.abs(n2.dot(inf.n)) - 1) < 1e-4 && Math.abs(d2 - Math.sign(n2.dot(inf.n)) * inf.d) < 0.5) { same++; continue; }
    const nc = { id: S.nextId++, parent, ...angles(n2), pos: 0.5, auto: false, mirrorOf: c.id };
    S.cuts.splice(i + 1, 0, nc);
    placeFromPoint(nc, p2);
    made.push(nc.id);
  }
  if (!made.length) { H.undo.pop(); undoButtons(); toast(same ? "That cut is already the same on both sides." : "Could not find the matching piece on the other side."); return; }
  S.active = made[made.length - 1]; S.selCuts = new Set(made);
  renderCuts(); refresh();
  toast(`Mirrored ${made.length > 1 ? made.length + " cuts" : "the cut"} ${way === "fb" ? "front ↔ back" : "left ↔ right"}${same ? ` (${same} already matched)` : ""}. Ctrl+Z undoes it.`, true);
}
// the split buttons for the picked pieces (in a piece's card, or under "N pieces picked")
function splitControls(ids) {
  const box = document.createElement("div"); box.className = "split-box";
  const many = ids.length > 1, all = ids.length === S.T.pieces.length;
  box.innerHTML = `
    <div class="row-label">Split ${many ? (all ? "every piece" : `these ${ids.length} pieces`) : "this piece"} <span class="faint">· from this view</span></div>
    <div class="btn-grid3">
      <button type="button" class="btn" data-way="lr" title="A standing cut seen edge-on, splitting left from right">Left | right</button>
      <button type="button" class="btn" data-way="fb" title="A standing cut facing you, splitting front from back">Front | back</button>
      <button type="button" class="btn" data-way="tb" title="A level cut, splitting top from bottom">Top | bottom</button>
    </div>
    <label class="split-n">Into <input id="splitN" type="number" min="2" max="6" value="${S.splitN}" aria-label="How many parts"> parts${many ? " each" : ""}</label>`;
  const nIn = box.querySelector("#splitN");
  nIn.onchange = nIn.oninput = () => { S.splitN = clamp(+nIn.value || 2, 2, 6); };
  box.querySelectorAll("[data-way]").forEach((b) => b.onclick = () => splitPieces(ids, b.dataset.way, S.splitN));
  return box;
}
// join pieces by removing the lines between them
function mergePieces(ids) {
  const T = S.T;
  const set = new Set(ids.map((id) => T.pieces.findIndex((P) => P.id === id)).filter((i) => i >= 0));
  if (set.size < 2) { toast("Shift-click two or more pieces that touch, then press M or Delete to join them."); return; }
  const segs = T.segs.filter((s) => set.has(s.pa) && set.has(s.pb));
  if (!segs.length) { toast("Those pieces do not touch, so they cannot be joined."); return; }
  removeLines(segs, `Joined ${set.size} pieces`);
  const after = new Set(ids.map((id) => S.T.pieces.findIndex((P) => P.cells.some((ci) => S.T.cells[ci].id === id || S.T.cells[ci].id.startsWith(id + ".")))));
  after.delete(-1);
  // keep the joined piece picked
  S.selPieces = new Set([...after].map((i) => S.T.pieces[i].id));
  refresh();
  if (after.size > 1) toast("Some of those pieces do not touch, so they stayed separate.");
}
function deleteSegs(keys) {
  const segs = S.T.segs.filter((s) => keys.has(s.key));
  if (segs.length) removeLines(segs, segs.length > 1 ? `Removed ${segs.length} lines` : "Removed the line");
}
// A cut whose lines are all gone stays in the list (marked "no lines left")
// so the cuts inside it keep their place; remove it with its ✕ if you like.
function removeLines(segs, msg) {
  mark(null);
  const had = new Set(S.cuts.filter((c) => S.T.segCount.get(c.id)).map((c) => c.id));
  for (const s of segs) S.joins.push(s.pairs[0].slice());
  S.selSegs.clear(); S.selPieces.clear();
  renderCuts(); refresh();
  const empty = S.cuts.filter((c) => had.has(c.id) && !S.T.segCount.get(c.id)).length;
  toast(`${msg}${empty ? `. ${empty > 1 ? empty + " cuts have" : "A cut has"} no lines left` : ""}. Ctrl+Z undoes it.`, true);
}
function renderPieces(T) {
  const box = $("#pieces");
  if (!S.cuts.length) { box.innerHTML = '<p class="muted small">Pieces show up once there\'s a cut.</p>'; $("#multiBar").hidden = true; return; }
  const focusId = document.activeElement?.id;
  box.innerHTML = "";
  const many = S.selPieces.size > 1;
  T.pieces.forEach((P, i) => {
    const pct = T.areaBy[i] ? 100 * T.badBy[i] / T.areaBy[i] : 0;
    const sel = S.selPieces.has(P.id);
    const el = document.createElement("div");
    el.className = "piece" + (sel ? " sel" : "");
    const ord = T.order[i];
    el.innerHTML = `
      <button type="button" class="piece-row" aria-expanded="${sel && !many}"><i class="sw" style="background:${pieceColor(i)}"></i>
        <span><span class="strong">Piece ${i + 1}</span> <span class="muted small">${P.cells.length > 1 ? "· joined" : ""}${S.pulls[P.id] ? " · custom pull" : ""}</span></span>
        <span class="mono pct ${pct >= 2 ? "bad" : ""}" title="Overhang on this piece">${pct.toFixed(1)}%</span>
        ${ord ? `<span class="chip">Remove ${ordinal(ord)}</span>` : '<span class="chip lock">Locked</span>'}</button>`;
    const rowBtn = el.querySelector(".piece-row");
    rowBtn.onclick = (e) => selectPiece(P.id, e.shiftKey);
    rowBtn.oncontextmenu = (e) => { e.preventDefault(); if (!S.selPieces.has(P.id)) selectPiece(P.id, false); pieceMenu(e.clientX, e.clientY, P.id); };
    if (sel && !many) {
      const body = document.createElement("div"); body.className = "piece-body";
      body.innerHTML = `
        <div class="pull-line"><span>Pulls off</span><span class="help" tabindex="0" role="button" aria-label="Help" data-tip="Drag the tip of this piece's arrow in the view to change how it pulls off. Shift-click more pieces to split them together or join them.">?</span><span class="mono">${pullWords(T.pull[i])}</span>
          ${S.pulls[P.id] ? '<button type="button" class="btn sm" data-autopull>Reset</button>' : '<span class="muted">auto</span>'}</div>`;
      body.prepend(splitControls([P.id]));
      const ap = body.querySelector("[data-autopull]");
      if (ap) ap.onclick = () => { mark(null); delete S.pulls[P.id]; refresh(); };
      el.appendChild(body);
    }
    box.appendChild(el);
  });
  if (focusId === "splitN") $("#splitN")?.focus();
  const mb = $("#multiBar");
  mb.hidden = !many;
  if (many) mb.querySelector("span").textContent = `${S.selPieces.size} pieces selected`;
  const ms = $("#multiSplit"); ms.innerHTML = ""; ms.hidden = !many;
  if (many) { ms.appendChild(splitControls([...S.selPieces])); if (focusId === "splitN") $("#splitN")?.focus(); }
}
$("#mergeBtn").onclick = () => mergePieces([...S.selPieces]);
function selectPiece(id, add) {
  showTab("cuts");
  if (add) { if (S.selPieces.has(id)) S.selPieces.delete(id); else S.selPieces.add(id); }
  else S.selPieces = S.selPieces.has(id) && S.selPieces.size === 1 ? new Set() : new Set([id]);
  S.selSegs.clear();
  refresh();
}
function selectSeg(key, add) {
  showTab("cuts");
  if (add) { if (S.selSegs.has(key)) S.selSegs.delete(key); else S.selSegs.add(key); }
  else S.selSegs = new Set([key]);
  const s = S.T.segs.find((x) => x.key === key);
  if (s && S.selSegs.has(key) && S.active !== s.cut) { S.active = s.cut; S.selCuts = new Set([s.cut]); renderCuts(); }
  S.selPieces.clear();
  refresh();
}
function clearPicks() {
  S.selSegs.clear(); S.selPieces.clear(); S.selCuts.clear(); S.active = null;
  renderCuts(); refresh();
}

// ------------------------------------------------------------ picking in the view
const ray = new THREE.Raycaster();
function setRay(e) {
  const r = canvas.getBoundingClientRect();
  ray.setFromCamera(new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), camera);
}
function pickAt(e, kind) {
  if (insViewOn()) return null;
  setRay(e);
  if (kind === "seg") {
    if (!$("#tPlanes").checked) return null;
    const hit = ray.intersectObjects([...meshes.segs.values()].map((o) => o.m), false)[0];
    return hit ? { kind: "seg", key: hit.object.userData.seg } : null;
  }
  if (!$("#tPieces").checked) return null;
  const onModel = outMesh && S.T && S.T.pieceOf ? ray.intersectObject(outMesh, false)[0] : null;
  if (onModel && onModel.faceIndex != null) {
    const k = S.T.pieceOf[onModel.faceIndex];
    if (k >= 0 && S.T.pieces[k]) return { kind: "piece", key: S.T.pieces[k].id };
  }
  const hit = ray.intersectObjects([...meshes.pieces.values()].map((o) => o.pick), false)[0];
  return hit ? { kind: "piece", key: hit.object.userData.piece } : null;
}
const modeKind = () => (S.mode === "lines" ? "seg" : "piece");
function setMode(m) {
  S.mode = m;
  $$("#rail [data-mode]").forEach((b) => { b.classList.toggle("on", b.dataset.mode === m); b.setAttribute("aria-pressed", String(b.dataset.mode === m)); });
  canvas.style.cursor = m === "draw" ? "crosshair" : "";
  $("#hint").textContent = m === "draw" ?
    "Draw a cut: drag a line across the model · the cut goes through the line straight away from you, through the pieces it crosses · P goes back to picking" :
    m === "lines" ?
    "Lines: click a line between pieces · Shift-click for more · Delete removes it · double-click picks the whole cut · right-click for options" :
    "Pieces: click the model to pick a piece · Shift-click for more · right-click for options · drag an arrow tip to change how it pulls off";
  S.hover = null; highlight();
}
let drag = null, down = null, hoverT = null;
canvas.addEventListener("pointerdown", (e) => {
  down = null; closeMenu();
  if (SEAM.picking || WEB.picking || SPOUT.picking || BOX.picking || SPARE.picking || splitHandleAt(e) || maskTab()) return; // their own click handlers deal with it
  const kh = e.button === 0 && !e.shiftKey ? keepAt(e) : null;
  if (kh) { keepStart(e, kh); e.stopImmediatePropagation(); return; }
  if (KEEP?.on && (keepRot.axis || keepRot.dragging)) return; // the keep box's rings take it
  const sh = e.button === 0 && S.step === "cut" ? sizerAt(e) : null;
  if (sh) { sizerStart(e, sh); e.stopImmediatePropagation(); return; }
  const ih = e.button === 0 && S.step === "cut" ? insHandleAt(e) : null;
  if (ih) { insDragStart(e, ih); e.stopImmediatePropagation(); return; }
  if (e.button === 0 && S.step === "cut" && sliceHandleAt(e)) { sliceDragStart(e); e.stopImmediatePropagation(); return; }
  if (S.step !== "cut" || gizmoHot()) return;
  if (e.button === 2) { down = { x: e.clientX, y: e.clientY, button: 2 }; return; }
  if (e.button !== 0) return;
  if (S.mode === "draw" && !insViewOn()) { cutLineStart(e); e.stopImmediatePropagation(); return; }
  setRay(e);
  if ($("#tPieces").checked && !insViewOn()) {
    const hit = ray.intersectObjects(groups.arrows.children.filter((o) => o.userData.tip), false)[0];
    if (hit) {
      mark(null);
      drag = hit.object.userData; orbit.enabled = false; canvas.setPointerCapture(e.pointerId);
      S.selPieces = new Set([drag.piece]); return;
    }
  }
  down = { x: e.clientX, y: e.clientY, button: 0 };
}, true);
canvas.addEventListener("pointermove", (e) => {
  if (maskTab() || SPARE.picking) return; // the paint mask brush has its own, and so has the one that marks places
  if (cutLine) { cutLineMove(e); return; }
  if (KEEP.drag) { keepMove(e); return; }
  if (sizeDrag) { sizerMove(e); return; }
  if (insDrag) { insDragMove(e); return; }
  if (sliceDrag) { sliceDragMove(e); return; }
  if (drag) {
    setRay(e);
    const p = new V3();
    if (!ray.ray.intersectSphere(new THREE.Sphere(drag.origin, drag.len), p)) ray.ray.closestPointToPoint(drag.origin, p);
    const d = p.sub(drag.origin);
    if (d.z < 0) d.z = 0;
    if (d.length() < 1e-6) return;
    S.pulls[drag.piece] = d.normalize().toArray();
    refreshSoon();
    return;
  }
  if (e.buttons || S.step !== "cut" || hoverT) return;
  hoverT = requestAnimationFrame(() => {
    hoverT = null;
    if (S.mode === "draw") return;
    if (keepAt(e) || insHandleAt(e) || sizerAt(e) || sliceHandleAt(e)) { canvas.style.cursor = "grab"; return; }
    const h = gizmoHot() ? null : pickAt(e, modeKind());
    if ((h && h.key) !== (S.hover && S.hover.key)) { S.hover = h; highlight(); canvas.style.cursor = h ? "pointer" : ""; }
  });
});
canvas.addEventListener("pointerleave", () => { if (S.hover) { S.hover = null; highlight(); canvas.style.cursor = ""; } });
canvas.addEventListener("pointerup", (e) => {
  if (maskTab() || MASK.stroke) return;
  if (cutLine) { cutLineEnd(e); return; }
  if (KEEP.drag) { keepEnd(e); return; }
  if (sizeDrag) { sizerEnd(e); return; }
  if (insDrag) { insDragEnd(e); return; }
  if (sliceDrag) { sliceDragEnd(e); return; }
  if (drag) { drag = null; orbit.enabled = true; canvas.releasePointerCapture?.(e.pointerId); refresh(); return; }
  if (!down || Math.hypot(e.clientX - down.x, e.clientY - down.y) > 5) { down = null; return; }
  const button = down.button; down = null;
  if (button === 2) {
    const h = pickAt(e, modeKind()) || pickAt(e, modeKind() === "seg" ? "piece" : "seg");
    if (!h) return;
    if (h.kind === "seg") { if (!S.selSegs.has(h.key)) selectSeg(h.key, false); lineMenu(e.clientX, e.clientY); }
    else { if (!S.selPieces.has(h.key)) selectPiece(h.key, false); pieceMenu(e.clientX, e.clientY, h.key); }
    return;
  }
  const h = pickAt(e, modeKind());
  if (!h) { if (!e.shiftKey) clearPicks(); return; }
  if (h.kind === "seg") selectSeg(h.key, e.shiftKey); else selectPiece(h.key, e.shiftKey);
});
canvas.addEventListener("dblclick", (e) => {
  if (S.step !== "cut" || S.mode !== "lines") return;
  const h = pickAt(e, "seg"); if (!h) return;
  const s = S.T.segs.find((x) => x.key === h.key); if (!s) return;
  S.selSegs = new Set(S.T.segs.filter((x) => x.cut === s.cut).map((x) => x.key));
  S.active = s.cut; S.selCuts = new Set([s.cut]); renderCuts(); refresh();
});
$$("#rail [data-mode]").forEach((b) => b.onclick = () => setMode(b.dataset.mode));
// ---- draw a cut: drag a line across the view. The cut is the plane through
// that line straight along the view, so you see it edge-on where you drew it,
// and it goes only through the pieces the line crosses (at any depth).
let cutLine = null;
function screenXY(e) { const r = canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }
function lineOverlay(a, b) {
  let svg = $("#drawLayer");
  if (!svg) { svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.id = "drawLayer"; canvas.parentElement.appendChild(svg); }
  svg.innerHTML = a ? `<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}"/><circle cx="${a[0]}" cy="${a[1]}" r="4"/><circle cx="${b[0]}" cy="${b[1]}" r="4"/>` : "";
}
function cutLineStart(e) {
  cutLine = { a: screenXY(e), b: screenXY(e) };
  orbit.enabled = false; canvas.setPointerCapture(e.pointerId);
  lineOverlay(cutLine.a, cutLine.b);
}
function cutLineMove(e) {
  cutLine.b = screenXY(e);
  if (e.shiftKey) { // Shift: level, upright or 45 degrees on screen
    const dx = cutLine.b[0] - cutLine.a[0], dy = cutLine.b[1] - cutLine.a[1], L = Math.hypot(dx, dy), q = Math.round(Math.atan2(dy, dx) / (Math.PI / 4)) * Math.PI / 4;
    cutLine.b = [cutLine.a[0] + L * Math.cos(q), cutLine.a[1] + L * Math.sin(q)];
  }
  lineOverlay(cutLine.a, cutLine.b);
}
function rayAt(xy) {
  const r = canvas.getBoundingClientRect();
  ray.setFromCamera(new THREE.Vector2(xy[0] / r.width * 2 - 1, -(xy[1] / r.height) * 2 + 1), camera);
  return { o: ray.ray.origin.clone(), d: ray.ray.direction.clone() };
}
// the cut a line drawn from screen point a to b makes: {n, point, parent, under} or a reason it can't
function cutFromLine(a, b) {
  if (!S.T) return { why: "Load a scan first." };
  const A = rayAt(a), B = rayAt(b), mid = new V3(...S.scan.center), view = camera.getWorldDirection(new V3());
  const pl = new THREE.Plane().setFromNormalAndCoplanarPoint(view, mid), pa = new V3(), pb = new V3();
  if (!new THREE.Ray(A.o, A.d).intersectPlane(pl, pa) || !new THREE.Ray(B.o, B.d).intersectPlane(pl, pb)) return { why: "Turn the view to face the model, then draw the line again." };
  // the plane through the line, straight along the view: level with the view
  // when you look from the side (so a flat line makes a level cut), straight
  // down when you look from above, and one within 3° of level or square to the
  // box snaps to it
  const ext = view.clone();
  if (Math.abs(view.z) < 0.5) ext.z = 0; else if (Math.abs(view.z) > 0.87) ext.set(0, 0, Math.sign(view.z));
  ext.normalize();
  const n = pb.clone().sub(pa).cross(ext).normalize();
  if (!(n.length() > 0.5)) return { why: "Draw a longer line." };
  for (const ax of [new V3(0, 0, 1), S.T.frame.ex, S.T.frame.ey]) if (Math.abs(n.dot(ax)) > Math.cos(3 * Math.PI / 180)) { n.copy(ax).multiplyScalar(Math.sign(n.dot(ax))); break; }
  const point = pa.clone().add(pb).multiplyScalar(0.5), d = n.dot(point);
  // which blocks the plane goes through, and which of those lie under the line
  const r = canvas.getBoundingClientRect();
  const proj = (v) => { const q = v.clone().project(camera); return [(q.x + 1) / 2 * r.width, (1 - q.y) / 2 * r.height]; };
  const ux = b[0] - a[0], uy = b[1] - a[1], uu = ux * ux + uy * uy;
  const crossing = [], under = [];
  for (const L of S.T.cells) {
    const cap = clipPolytope(L.poly, n, d, null).cap;
    if (!cap) continue;
    crossing.push(L.id);
    let lo = Infinity, hi = -Infinity;
    for (const v of cap) { const [x, y] = proj(v), t = ((x - a[0]) * ux + (y - a[1]) * uy) / uu; lo = Math.min(lo, t); hi = Math.max(hi, t); }
    if (hi > 0.02 && lo < 0.98) under.push(L.id);
  }
  if (!under.length) return { why: "That line does not cross the shell. Draw it across the model." };
  const parent = under.length === crossing.length ? null : under.length === 1 ? under[0] : under;
  return { n, point, parent, under };
}
function cutLineEnd(e) {
  const { a, b } = cutLine; cutLine = null;
  orbit.enabled = true; canvas.releasePointerCapture?.(e.pointerId); lineOverlay(null);
  if (Math.hypot(b[0] - a[0], b[1] - a[1]) < 12) return;
  const f = cutFromLine(a, b);
  if (f.why) return toast(f.why);
  mark(null);
  const c = { id: S.nextId++, parent: f.parent, ...angles(canonical(f.n)), pos: 0.5, auto: false };
  S.cuts.push(c); placeFromPoint(c, f.point);
  S.active = c.id; S.selCuts = new Set([c.id]); S.selSegs.clear(); S.selPieces.clear();
  renderCuts(); refresh();
  const k = cutIndex(c.id) + 1;
  toast(`Cut ${k} goes through ${f.parent == null ? "the whole shell" : f.under.length === 1 ? "one piece" : `${f.under.length} pieces`}. Drag its arrow to slide it or a ring to turn it, draw another, or press P to pick pieces.`, true);
}

// ------------------------------------------------------------ right-click menus
function openMenu(x, y, items) {
  const m = $("#ctx");
  m.innerHTML = "";
  for (const it of items) {
    if (it === "-") { m.appendChild(document.createElement("hr")); continue; }
    const b = document.createElement("button"); b.type = "button"; b.disabled = !!it.disabled;
    b.innerHTML = `<span></span>${it.key ? `<span class="k">${it.key}</span>` : ""}`;
    b.firstChild.textContent = it.label;
    b.onclick = () => { closeMenu(); it.act(); };
    m.appendChild(b);
  }
  m.querySelectorAll("button").forEach((b) => b.setAttribute("role", "menuitem"));
  m.hidden = false;
  const r = m.getBoundingClientRect();
  m.style.left = Math.max(8, Math.min(x + 2, innerWidth - r.width - 8)) + "px";
  m.style.top = Math.max(8, Math.min(y + 2, innerHeight - r.height - 8)) + "px";
  m.querySelector("button:not(:disabled)")?.focus();
}
function closeMenu() { $("#ctx").hidden = true; $("#ctx").classList.remove("file-menu"); delete $("#ctx").dataset.menu; }
// one lit row: the mouse takes the focus with it, and the arrow keys carry on from there
$("#ctx").addEventListener("pointermove", (e) => { const b = e.target.closest("button:not(:disabled)"); if (b && document.activeElement !== b) b.focus({ preventScroll: true }); });
$("#ctx").addEventListener("keydown", (e) => {
  const bs = [...$("#ctx").querySelectorAll("button:not(:disabled)")], i = bs.indexOf(document.activeElement);
  const to = { ArrowDown: (i + 1) % bs.length, ArrowUp: (i - 1 + bs.length) % bs.length, Home: 0, End: bs.length - 1 }[e.key];
  if (to == null) return;
  e.preventDefault(); e.stopPropagation(); bs[to]?.focus();
});
addEventListener("pointerdown", (e) => { if (!e.target.closest("#ctx") && !e.target.closest(".menu-btn")) closeMenu(); }, true);
addEventListener("resize", closeMenu);
// the browser's own menu never shows over ours (on Windows it fires after the
// button comes up, over whatever is under the mouse by then, often our menu);
// text boxes keep it for copy and paste
document.addEventListener("contextmenu", (e) => { if (!e.target.closest("input[type=text], input[type=number], textarea")) e.preventDefault(); });
function cutMenu(x, y) {
  const ids = [...S.selCuts];
  const one = ids.length === 1 ? cutIndex(ids[0]) : -1;
  openMenu(x, y, [
    ...(one >= 0 ? [
      { label: "Optimize turn", act: () => optimize(ids[0], ["az"]) },
      { label: "Optimize tilt", act: () => optimize(ids[0], ["tilt"]) },
      { label: "Optimize position", act: () => optimize(ids[0], ["pos"]) },
      { label: "Optimize cut", key: "O", act: () => optimize(ids[0], ["az", "tilt", "pos"]) },
      "-",
      { label: "Select its lines", act: () => { S.selSegs = new Set(S.T.segs.filter((s) => s.cut === ids[0]).map((s) => s.key)); setMode("lines"); refresh(); } },
    ] : []),
    { label: `Mirror ${ids.length > 1 ? "them" : "it"} left ↔ right`, act: () => mirrorCuts(ids, "lr") },
    { label: `Mirror ${ids.length > 1 ? "them" : "it"} front ↔ back`, act: () => mirrorCuts(ids, "fb") },
    "-",
    { label: ids.length > 1 ? `Delete ${ids.length} cuts` : "Delete cut", key: "Del", act: () => deleteCuts(ids) },
  ]);
}
function lineMenu(x, y) {
  const keys = new Set(S.selSegs), segs = S.T.segs.filter((s) => keys.has(s.key));
  if (!segs.length) return;
  const cuts = [...new Set(segs.map((s) => s.cut))];
  const n = segs.length;
  openMenu(x, y, [
    { label: n > 1 ? `Delete these ${n} lines` : "Delete this line", key: "Del", act: () => deleteSegs(keys) },
    { label: cuts.length > 1 ? `Delete the ${cuts.length} whole cuts` : "Delete the whole cut", act: () => deleteCuts(cuts) },
    "-",
    { label: "Select the whole cut", disabled: cuts.length > 1, act: () => { S.selSegs = new Set(S.T.segs.filter((s) => s.cut === cuts[0]).map((s) => s.key)); refresh(); } },
    { label: "Optimize this cut", key: "O", disabled: cuts.length > 1, act: () => optimize(cuts[0], ["az", "tilt", "pos"]) },
    { label: "Mirror the cut left ↔ right", act: () => mirrorCuts(cuts, "lr") },
    { label: "Mirror the cut front ↔ back", act: () => mirrorCuts(cuts, "fb") },
  ]);
}
function pickAllPieces() {
  S.selPieces = new Set(S.T.pieces.map((P) => P.id)); S.selSegs.clear(); setMode("pieces"); refresh();
}
function pieceMenu(x, y, id) {
  const many = S.selPieces.size > 1;
  const P = S.T.pieces.find((p) => p.id === id);
  const ids = pickedOr(id), what = ids.length === 1 ? "this piece" : ids.length === S.T.pieces.length ? "every piece" : `these ${ids.length}`;
  openMenu(x, y, [
    ...(many ? [{ label: `Join these ${S.selPieces.size} pieces`, key: "M", act: () => mergePieces([...S.selPieces]) }, "-"] : []),
    ...Object.entries(WAYS).map(([w, words]) => ({ label: `Split ${what} ${words}`, act: () => splitPieces(ids, w, 2) })),
    { label: `Split ${what} into 3, ${WAYS.lr}`, act: () => splitPieces(ids, "lr", 3) },
    { label: `Split ${what} into 3, ${WAYS.fb}`, act: () => splitPieces(ids, "fb", 3) },
    "-",
    { label: "Select all pieces", key: "Ctrl+A", act: () => pickAllPieces() },
    { label: "Reset pull direction", disabled: !(P && S.pulls[P.id]), act: () => { mark(null); delete S.pulls[id]; refresh(); } },
  ]);
}

// ------------------------------------------------------------ keys
const KEYS = [
  ["Ctrl+Z", "Undo"], ["Ctrl+Y or Ctrl+Shift+Z", "Redo"],
  ["Delete", "Remove the selected lines or cuts, or join the selected pieces"], ["Esc", "Clear selection, close a menu, stop optimizing"],
  ["P / L", "Select pieces / pick lines in the view"], ["D", "Draw a cut: drag a line across the model (Shift keeps it level, upright or at 45°)"], ["Shift+click", "Pick more than one"], ["Ctrl+A", "Select all pieces"],
  ["C", "Add a cut through the whole shell"], ["S", "Scale box: drag a gold corner to size the scan"], ["R / Shift+R", "Turn the scan 90° / 15° around Z"],
  ["Drag the arrow", "Slide the open cut"], ["Drag a ring", "Turn or tilt the open cut"], ["Shift while dragging", "Snap to 5° or 5%"],
  ["← →", "On a slider: 1° or 1% (Shift: 5)"], ["O", "Optimize the open cut"], ["M", "Join selected pieces"],
  ["H / Alt+H", "Hide the row selected in the Scene list / show everything"], ["X", "Overhangs in red on or off"], ["T", "Test slices on or off"],
  ["N", "Hide or show the side panel"], ["Ctrl+S", "Save this cut layout"], ["Ctrl+B", "Build shell"],
  ["Ctrl+T", "New tab, to open another scan"], ["Ctrl+W", "Close this tab (it asks first)"], ["Ctrl+Tab / Ctrl+Shift+Tab", "Next tab / the one before"],
  ["F", "Fit the view"], ["Numpad 1 / 3 / 7", "Front / side / top view"], ["Ctrl+Numpad 7", "From underneath"], ["K", "Keep box: cut away a bench or table around the scan"], ["1 / 2 / 3 / 4 / 5 / 6", "Scan / Cuts / Insert / Settings / Mask / Mold tab"], ["B / E", "Paint mask: add / subtract"], ["O / X / F / U", "Paint mask: draw an ellipse / box / free line, or brush"], ["[ / ]", "Paint mask: smaller / bigger brush"], ["I", "Insert view, when the insert is on"], ["?", "Show these keys"],
];
$("#keysList").innerHTML = KEYS.map(([k, v]) => `<dt class="mono">${k}</dt><dd>${v}</dd>`).join("");
$("#keysBtn").onclick = () => { $("#keys").hidden = !$("#keys").hidden; };
$("#keysClose").onclick = () => { $("#keys").hidden = true; };
// the views, before a build and after it: Numpad 1 / 3 / 7, Ctrl+Numpad 7 from underneath
addEventListener("keydown", (e) => {
  if ((S.step !== "cut" && S.step !== "done") || e.target.matches("input, select, textarea")) return;
  const v = { Numpad1: "front", Numpad3: "side", Numpad7: e.ctrlKey || e.metaKey ? "bottom" : "top" }[e.code];
  if (v && !e.altKey) { e.preventDefault(); viewFrom(v); }
});
addEventListener("keydown", (e) => {
  if (S.step !== "cut") return;
  const typing = e.target.matches("input[type=number], input[type=text], select, textarea");
  const k = e.key.toLowerCase(), mod = e.ctrlKey || e.metaKey;
  if (mod && k === "a" && !typing) { e.preventDefault(); pickAllPieces(); return; }
  if (mod && (k === "z" || k === "y")) {
    if (typing) return;
    e.preventDefault();
    if (curTab() === "mask") { if (k === "y" || e.shiftKey) maskRedo(); else maskUndo(); return; }
    if (k === "y" || e.shiftKey) redo(); else undo();
    return;
  }
  if (e.key === "Escape") {
    if (KEEP.drag) { keepDragCancel(); return; }
    if (KEEP.on) { keepOff(); return; }
    if (sizeDrag) { sizerCancel(); return; }
    if (optRun) { optRun.cancel = true; return; }
    if (insViewOn() && !typing) { setInsView(false); return; }
    if (!$("#ctx").hidden) { closeMenu(); return; }
    if (!$("#keys").hidden) { $("#keys").hidden = true; return; }
    if (!typing) clearPicks();
    return;
  }
  if (typing || mod || e.altKey || optRun || !$("#busy").hidden) return;
  if ((e.key === "i" || e.key === "I") && S.step === "cut" && S.insert?.on) { setInsView(!insViewOn()); return; }
  if (e.key === "Delete" || e.key === "Backspace") {
    e.preventDefault();
    if (S.selSegs.size) deleteSegs(new Set(S.selSegs));
    else if (S.selPieces.size > 1) mergePieces([...S.selPieces]);
    else if (S.selPieces.size === 1) toast("To join this piece to a neighbor, Shift-click both and press Delete, or pick Lines and delete the line between them.");
    else if (S.selCuts.size) deleteCuts([...S.selCuts]);
    else if (S.active != null) deleteCuts([S.active]);
    return;
  }
  const tabKey = { Digit1: "scan", Digit2: "cuts", Digit3: "insert", Digit4: "settings", Digit5: "mask", Digit6: "mold" }[e.code];
  if (curTab() === "mask" && maskKey(e)) { e.preventDefault(); return; }
  if (tabKey) { e.preventDefault(); showTab(tabKey); return; }
  const act = {
    p: () => setMode("pieces"), l: () => setMode("lines"), d: () => setMode("draw"),
    o: () => S.active != null && optimize(S.active, ["az", "tilt", "pos"]),
    m: () => mergePieces([...S.selPieces]), f: () => viewFrom("fit"),
    c: () => { showTab("cuts"); $("#addCut").click(); },
    s: () => showTab("scan"),
    r: () => $(e.shiftKey ? '[data-rot="z,15"]' : '[data-rot="z,90"]').click(),
    "?": () => { $("#keys").hidden = !$("#keys").hidden; },
  }[e.key === "?" ? "?" : k];
  if (act) { e.preventDefault(); act(); }
});

// ------------------------------------------------------------ settings
const SET_FIELDS = $$("[data-set]");
let saveT = null;
function saveSettings() {
  clearTimeout(saveT);
  saveT = setTimeout(() => api("/api/settings", S.settings).catch((e) => toast(e.message)), 400);
}
// a number field's own label, min and max say what it may be
function badNumber(el) {
  if (el.type !== "number") return null;
  // el.value is in mm whatever unit is shown, and so are the limits kept in _mm; el.min and el.max are as shown
  const end = (k, d) => { const x = el._mm ? el._mm[k] : el[k]; return x == null || x === "" ? d : +x; };
  const v = el.value.trim() === "" ? NaN : +el.value, lo = end("min", -Infinity), hi = end("max", Infinity);
  const whole = el.step === "1";
  if (Number.isFinite(v) && v >= lo && v <= hi && (!whole || Number.isInteger(v))) return null;
  const name = (el.closest("label")?.childNodes[0]?.textContent || el.id).trim();
  return `${name} must be ${whole ? "a whole number " : ""}from ${el.min === "" ? lo : el.min} to ${el.max === "" ? hi : el.max}.`;
}
function fillSettings() {
  SET_FIELDS.forEach((el) => {
    if (S.settings[el.id] === undefined) return;
    if (el.type === "checkbox") el.checked = !!S.settings[el.id]; else el.value = "pct" in el.dataset ? Math.round(S.settings[el.id] * 100) : S.settings[el.id];
  });
  $("#pair_gap_mm").disabled = !S.settings.channel_pairs;
  // one pour spout size: the spout you place by hand is the one Find air traps suggests
  if (S.settings.pour_d_mm != null) $("#spoutD").value = S.settings.pour_d_mm;
  if (S.settings.pour_h_mm != null) $("#spoutH").value = S.settings.pour_h_mm;
  if (SPOUT) drawSpout();
  $("#maskLipFields").hidden = !S.settings.mask_lip;
  pegFields();
  $$("#sliceStyle button").forEach((b) => b.classList.toggle("on", b.dataset.style === S.settings.test_slice_style));
  const hug = contourStyle();
  $$("#shellStyle button").forEach((b) => b.classList.toggle("on", b.dataset.style === (hug ? "CONTOUR" : "BOX")));
  $$("[data-box]").forEach((el) => el.hidden = hug);
  $$("[data-contour]").forEach((el) => el.hidden = !hug);
  $("#chanTitle").textContent = hug ? "Bungee cord" : "Bungee channels";
  $("#shellNote").textContent = hug ? "Follows the latex, with a raised strip on each seam and notches for the cord. Uses far less filament. The silicone insert needs Box." : "";
  const ss = S.settings, set = (id, t) => { const el = $(id); if (el) el.textContent = t; };
  set("#sumPour", +ss.pour_extend_mm ? `${ss.pour_extend_mm} mm` : "off");
  set("#sumShell", hug ? `contour shell · ${+ss.contour_mm} mm` : `box · ${+ss.wall_mm} mm wall`);
  set("#sumChan", hug ? `Ø${ss.hole_d_mm} mm cord · notches every ${+ss.notch_gap_mm} mm` : +ss.holes_per_corner ? `Ø${ss.hole_d_mm} mm · ${ss.holes_per_corner}/corner${ss.channel_pairs ? " · pairs" : ""}` : "none");
  set("#sumSlice", `${ss.test_slice_style === "VERTICAL" ? "upright" : "level"} · ${ss.test_slice_mm} mm${ss.test_slice_whole ? " · one piece" : ""}`);
  set("#sumPrint", String(ss.gnomework_token || "").trim() ? "GnomeWork linked" : "not linked");
  set("#sumPrinter", `${ss.bed_mm} × ${ss.bed_d_mm ?? ss.bed_mm} × ${ss.bed_h_mm} mm`);
  const p = `${S.settings.bed_mm},${S.settings.bed_d_mm ?? S.settings.bed_mm},${S.settings.bed_h_mm}`;
  $("#plate").value = [...$("#plate").options].some((o) => o.value === p) ? p : "custom";
  $("#pourH").value = S.settings.pour_extend_mm || 0; $("#pourF").value = S.settings.pour_flare_deg || 0;
  pourLabels();
  const d = $("#defaults");
  const inch = (mm) => (Math.abs(mm - 6.35) < 0.01 ? "¼ in (6.35 mm)" : `${mm} mm`);
  d.innerHTML = `
    <dt>Shell style</dt><dd>${hug ? "contour shell" : "box"}</dd>` + (hug ? `
    <dt>Thickness</dt><dd>${+ss.contour_mm} mm</dd>
    <dt>Seam strips</dt><dd>${+ss.strip_w_mm} mm out · ${+ss.strip_t_mm} mm thick</dd>
    <dt>Cord notches</dt><dd>Ø${ss.hole_d_mm} mm cord · every ${+ss.notch_gap_mm} mm</dd>
    <dt>Foot</dt><dd>${+ss.foot_mm ? ss.foot_mm + " mm" : "none"}</dd>
    <dt>Alignment bumps</dt><dd>${+ss.bump_r_mm ? ss.bump_r_mm + " mm" : "none"}</dd>
    <dt>Pour stand</dt><dd>${+ss.stand_h_mm ? `${ss.stand_h_mm} mm tall · ${ss.stand_wall_mm} mm wall · tip ${ss.stand_lift_mm} mm off the bench` : "none"}</dd>` : `
    <dt>Wall</dt><dd>${inch(+S.settings.wall_mm)}</dd>
    <dt>Bungee channels</dt><dd>Ø${S.settings.hole_d_mm} mm · ${S.settings.holes_per_corner} per corner${S.settings.channel_pairs ? ", in pairs" : ""}</dd>
    <dt>Channel from edge</dt><dd>${inch(+S.settings.hole_edge_mm)}</dd>`) + `
    <dt>Pour collar</dt><dd>${+S.settings.pour_extend_mm ? S.settings.pour_extend_mm + " mm" : "off"}</dd>
    <dt>Test slice</dt><dd>${S.settings.test_slice_style === "VERTICAL" ? "upright" : "level"} · ${S.settings.test_slice_mm} mm</dd>
    <dt>Printer</dt><dd>${printerName()} · ${S.settings.bed_mm} × ${S.settings.bed_d_mm ?? S.settings.bed_mm} × ${S.settings.bed_h_mm} mm</dd>`;
  if (SPLIT && S.scan) { renderSplit(); drawPrinter(); }
}
SET_FIELDS.forEach((el) => el.addEventListener("change", () => {
  const bad = badNumber(el);
  if (bad) {
    const was = "pct" in el.dataset ? Math.round(S.settings[el.id] * 100) : S.settings[el.id];
    toast(`${bad} Kept ${was}.`);
    el.value = was; el.classList.add("bad"); setTimeout(() => el.classList.remove("bad"), 2500);
    return;
  }
  S.settings[el.id] = el.type === "checkbox" ? el.checked : el.type === "number" ? +el.value / ("pct" in el.dataset ? 100 : 1) : el.value;
  saveSettings(); estimate(); fillSettings();
  if (["draft_deg", "wall_mm", "bottom_trim_mm", "test_slice_mm", "test_slice_at", "hole_d_mm", "holes_per_corner", "channel_pairs", "pair_gap_mm"].includes(el.id)) refresh();
}));
$$("#sliceStyle button").forEach((b) => b.onclick = () => { S.settings.test_slice_style = b.dataset.style; S.sliceAt = null; saveSettings(); fillSettings(); refresh(); });
$("#sliceReset").onclick = () => { mark(null); S.sliceAt = null; if (S.T) drawSlicePlan(S.T); autosaveSoon(); };
// an upright slice turned a quarter turn: along the main seam instead of across it
// the upright slice's angle, in degrees from square to the main seam (0) round to along it (90) and on to 179;
// older saves kept just a quarter turn on or off
function sliceDeg(v = S.sliceTurn) {
  const d = typeof v === "number" ? v : v ? 90 : 0;
  return ((Math.round(d) % 180) + 180) % 180;
}
function setSliceDeg(d, save) {
  S.sliceTurn = sliceDeg(+d || 0); S.sliceAt = null;
  if (S.T && !sliceFrame) sliceFrame = requestAnimationFrame(() => { sliceFrame = null; drawSlicePlan(S.T); });
  if (save) autosaveSoon();
}
// one undo step for each drag of the slider (mark before the angle changes)
$("#sliceAngle").oninput = (e) => { mark("sliceAngle"); $("#sliceAngleV").textContent = `${sliceDeg(+e.target.value)}°`; setSliceDeg(e.target.value, false); };
$("#sliceAngle").onchange = (e) => { setSliceDeg(e.target.value, true); };
$("#sliceTurn").onclick = () => { mark(null); setSliceDeg(sliceDeg() + 90, true); };
$$("#shellStyle button").forEach((b) => b.onclick = () => { S.settings.shell_style = b.dataset.style; saveSettings(); fillSettings(); estimate(); refresh(); });
$("#plate").onchange = (e) => {
  if (e.target.value !== "custom") { const [w, d, h] = e.target.value.split(",").map(Number); S.settings.bed_mm = w; S.settings.bed_d_mm = d; S.settings.bed_h_mm = h; saveSettings(); fillSettings(); estimate(); }
};
$$(".resetDefaults").forEach((b) => b.onclick = async () => {
  try {
    S.settings = await api("/api/settings/reset", {});
    fillSettings(); estimate(); refresh(); updatePour();
    toast("Settings are back to the defaults.", true);
  } catch (e) { toast(e.message); }
});

function estimate() {
  const el = $("#estimate");
  if (!S.scan) { el.textContent = ""; return; }
  let bx, by, bz, grown = 0;
  const hug = contourStyle();
  if (hug) {
    const t = (+S.settings.contour_mm || 4) + (+S.settings.strip_w_mm || 0), [x, y, z] = S.scan.skin?.dims || S.scan.dims;
    bx = x + 2 * t; by = y + 2 * t; bz = z + (+S.settings.contour_mm || 4) + (+S.settings.pour_extend_mm || 0);
  } else if (S.T) { const { lo, hi } = shellBox(S.T); bx = hi[0] - lo[0]; by = hi[1] - lo[1]; bz = hi[2] - lo[2]; grown = ROOM.grown; }
  else {
    const w = +S.settings.wall_mm || 6.35, pour = +S.settings.pour_extend_mm || 0;
    const [x, y, z] = S.scan.skin?.dims || S.scan.dims; bx = x + 2 * w; by = y + 2 * w; bz = z + w + pour;
  }
  const fits = fitsVol([bx, by, bz], printerVol());
  const n = S.T ? S.T.pieces.length : 2;
  el.className = "estimate" + (fits ? "" : " bad");
  el.textContent = `${n} pieces · ${hug ? "shell at most" : "box about"} ${Math.round(bx)} × ${Math.round(by)} × ${Math.round(bz)} mm · ${fits ? "fits your printer" : S.settings.split_big_pieces !== false ? "pieces get split to fit your printer" : "bigger than your printer"} · roughly ${Math.max(1, Math.round(S.scan.triangles / 60000 * (1 + n / 4)))} min to build` + (grown ? `. The box is ${grown} mm bigger on each side than the wall alone needs, so the bungee channels stay clear of the latex at its corners.` : "");
}

// pour collar preview
function pourLabels() {
  const h = +$("#pourH").value, f = +$("#pourF").value;
  $("#pourHv").textContent = h ? `${h} mm` : "off"; $("#pourFv").textContent = `${f}°`;
}
let pourT = null;
async function updatePour() {
  if (!S.scan) return;
  const h = +$("#pourH").value, f = +$("#pourF").value;
  groups.pour.clear();
  if (!h) return;
  try {
    const r = await api("/api/pour", { extend: h, flare: f });
    if (!r.url) return;
    const g = await loadSTL(r.url);
    const m = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: COL.latex, transparent: true, opacity: 0.45, roughness: 0.8 }));
    groups.pour.add(m);
  } catch (e) { toast(e.message); }
}
["pourH", "pourF"].forEach((id) => $("#" + id).addEventListener("input", () => {
  pourLabels();
  S.settings.pour_extend_mm = +$("#pourH").value; S.settings.pour_flare_deg = +$("#pourF").value;
  saveSettings(); refreshSoon();
  clearTimeout(pourT); pourT = setTimeout(updatePour, 350);
}));

// ------------------------------------------------------------ scan prep
// ------------------------------------------------------------ layouts
// The cuts you're working on are kept for each scan as you go, and come back
// when you open the scan again. You can also save layouts by name.
const layoutNow = () => ({ cuts: S.cuts, nextId: S.nextId, joins: S.joins, pulls: S.pulls, insert: S.insert, box: S.box, two: S.two, hand: S.hand, spare: S.spare, slice_at: S.sliceAt ?? null, slice_turn: sliceDeg(), pieces: S.T ? S.T.pieces.length : 0, dims: S.scan && S.scan.size });
let autoT = null, autoLast = "";
function autosaveSoon() {
  if (!S.scan || S.step !== "cut") return;
  clearTimeout(autoT);
  autoT = setTimeout(() => {
    const L = layoutNow(), key = JSON.stringify([L.cuts, L.joins, L.pulls, L.insert, L.slice_at, L.box, L.two, L.spare]);
    if (key === autoLast) return;
    autoLast = key;
    api("/api/layouts", { op: "auto", layout: L }).catch(() => {});
  }, 1500);
}
function applyLayout(L) {
  S.cuts = JSON.parse(JSON.stringify(L.cuts || [])); S.joins = JSON.parse(JSON.stringify(L.joins || [])); S.pulls = JSON.parse(JSON.stringify(L.pulls || {}));
  S.nextId = Math.max(L.nextId || 1, ...S.cuts.map((c) => c.id + 1));
  S.active = S.cuts.length ? S.cuts[S.cuts.length - 1].id : null;
  S.selCuts = new Set(S.active != null ? [S.active] : []); S.selSegs.clear(); S.selPieces.clear();
  if (L.insert) { S.insert = { ...insDefaults(), ...L.insert }; insFill(); }
  if (L.spare) spareTake(L.spare); // a layout saved before there were any leaves the ones there are
  boxTake(L.box); twoTake(L.two); handTake(L.hand);
  S.sliceAt = L.slice_at ?? null;
  S.sliceTurn = sliceDeg(L.slice_turn);
  renderCuts(); refresh();
}
function renderLayouts() {
  const list = (S.layouts && S.layouts.saved) || [];
  $("#layoutsSum").textContent = list.length ? `${list.length} saved` : "";
  const box = $("#layoutList"), rows = [];
  if (!list.length) { box.innerHTML = '<p class="muted small">No saved layouts.</p>'; return; }
  for (const it of list) {
    const row = document.createElement("div"); row.className = "layout-row";
    row.innerHTML = `<button type="button" class="layout-load" title="Load this layout (Ctrl+Z goes back)"><span class="strong"></span><span class="mono small muted"></span></button><button type="button" class="x" title="Delete this saved layout">✕</button>`;
    row.querySelector(".strong").textContent = it.name;
    row.querySelector(".mono").textContent = `${it.layout.pieces || "?"} pieces · ${dayText(it.at, true)}`;
    row.querySelector(".layout-load").onclick = () => { mark(null); applyLayout(it.layout); toast(`Loaded "${it.name}". Ctrl+Z goes back.`, true); };
    row.querySelector(".x").onclick = async () => {
      if (!(await askFirst({ title: "Delete this layout?", text: `"${it.name}" is removed from this scan. This cannot be undone.`, yes: "Delete layout", danger: true }))) return;
      try { S.layouts = await api("/api/layouts", { op: "delete", name: it.name }); renderLayouts(); } catch (e) { toast(e.message); }
    };
    rows.push({ text: it.name, el: row });
  }
  longList(box, rows, { few: 6, search: "Search layouts", noun: "layouts" });
}
async function saveLayout() {
  const name = $("#layoutName").value.trim() || `${S.T ? S.T.pieces.length : 0} pieces, ${new Date().toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}`;
  try {
    S.layouts = await api("/api/layouts", { op: "save", name, layout: layoutNow() });
    $("#layoutName").value = ""; renderLayouts(); toast(`Saved "${name}".`, true);
  } catch (e) { toast(e.message); }
}
$("#layoutSave").onclick = saveLayout;
$("#layoutName").addEventListener("keydown", (e) => { if (e.key === "Enter") saveLayout(); });

// what the finished cast weighs, in the material picked for it. The engine gives
// the volume without rubber, spouts and vents, and the weight in every material;
// a silicone insert is taken off here, as it changes while it is dragged.
const VOL = { // mm³ in one of each
  l: { per: 1e6, name: "L" },
  cm3: { per: 1e3, name: "cm³" },
  usgal: { per: 3785411.784, name: "gal", us: true },
  qt: { per: 946352.946, name: "qt", us: true },
  in3: { per: 16387.064, name: "in³", us: true },
  ft3: { per: 28316846.592, name: "ft³", us: true },
};
function volText(mm3, unit) {
  const u = VOL[unit];
  const v = mm3 / u.per;
  return `${v.toLocaleString("en-US", { maximumFractionDigits: v >= 100 ? 0 : v >= 10 ? 1 : v >= 0.1 ? 2 : 4 })} ${u.name}`;
}
var CAST = null, castSeq = 0; // var: showScan may run before this line
const CAST_SHORT = { concrete: "Concrete", plaster: "Plaster", resin: "Resin", wax: "Wax" };
function volUnit() {
  let u = null;
  try { u = localStorage.getItem("gs.volUnit"); } catch (e) { /* default */ }
  return VOL[u] ? u : advUS() ? "usgal" : "l";
}
function showCast() {
  $("#castCard").hidden = !S.scan || !CAST;
  if (!S.scan || !CAST) return;
  const m = CAST.materials.find((x) => x.id === CAST.casting), all = CAST.cast_mm3, took = Math.min(all || 0, insTakes()), v = all && all - took, unit = volUnit();
  $("#castMats").innerHTML = Object.entries(CAST_SHORT).map(([id, n]) => `<button type="button" data-cast="${id}" aria-pressed="${id === CAST.casting}">${n}</button>`).join("");
  const kg = m.kg != null && all ? m.kg * v / all : null, us = advUS() || !!VOL[unit].us;
  $("#castKg").innerHTML = kg == null ? "<small>Not available</small>" : `${advKg(kg, us)} <small>(${advKg(kg, !us)})</small>`;
  $("#castVolRow").hidden = !all;
  if (all) $("#castVol").textContent = volText(v, unit);
  $("#volUnit").value = unit;
  $("#castSkinRow").hidden = !CAST.finished;
  $("#castSkin_mm").value = CAST.rubber_mm;
  const note = !all ? "The mesh has holes, so its volume is unknown. Press Repair mesh on the Scan tab." : m.hollow ? "A slip cast is hollow, so its weight depends on how long the slip stands in the mold." : took ? "The silicone insert is taken off." : "";
  $("#castNote").textContent = note; $("#castNote").hidden = !note;
}
function castShown() { // one choice of material, here and with the advice
  if (CAST && $("#advCasting").options.length) $("#advCasting").value = CAST.casting;
  showCast();
}
async function castAsk(change) { // a choice made here
  const scan = S.scan, seq = ++castSeq; if (!scan) return;
  try {
    const r = await api("/api/cast", change);
    if (seq !== castSeq || S.scan !== scan) return;
    CAST = r; showCast();
  } catch (e) {
    if (seq !== castSeq || S.scan !== scan) return;
    if (/Still working/.test(e.message)) setTimeout(() => { if (seq === castSeq) castAsk(change); }, 400);
    else { toast(e.message); showCast(); }
  }
}
$("#castMats").addEventListener("click", async (e) => {
  const id = e.target.closest("[data-cast]")?.dataset.cast; if (!id || id === CAST.casting) return;
  CAST.casting = id; showCast(); $(`#castMats [data-cast="${id}"]`).focus();
  castShown();
  await castAsk({ casting: id });
  if (ADV.r) advAsk(); // the advice depends on it
});
$("#castSkin_mm").addEventListener("change", async (e) => { await castAsk({ rubber_mm: e.target.value === "" ? null : +e.target.value }); if (ADV.r) advAsk(); });
$("#volUnit").addEventListener("change", () => {
  try { localStorage.setItem("gs.volUnit", $("#volUnit").value); } catch (e) { /* not kept */ }
  showCast();
});

// the "still has the floor" tip can be dismissed for a scan that doesn't need cleaning up; remembered per scan
function cleanTipOff() {
  try { const v = JSON.parse(localStorage.getItem("gs.cleanTipOff") || "[]"); return Array.isArray(v) ? v : []; } catch (e) { return []; }
}
$("#cleanWarnOff").onclick = () => {
  const name = S.scan?.name;
  if (name) {
    const off = cleanTipOff().filter((n) => n !== name); off.push(name);
    try { localStorage.setItem("gs.cleanTipOff", JSON.stringify(off.slice(-200))); } catch (e) { /* not kept */ }
  }
  $("#cleanWarn").hidden = true;
  $("#scanWarn").hidden = !!S.scan?.watertight; // a holes warning was waiting behind the tip
  $$('[data-prep=repair]:not(#scanWarnFix)').forEach((b) => b.hidden = !$("#scanWarn").hidden);
  $("#cleanBtn").hidden = false;
};
async function showScan(info, keepCuts, restore, quiet) {
  if (info.moved && H.scanMark) { // what was placed on the model goes along, and back again with Ctrl+Z
    const before = placedNow();
    placedMove(info.moved);
    H.scanMark = "SCAN" + JSON.stringify({ ...JSON.parse(H.scanMark.slice(4)), moved: info.moved, before, after: placedNow() });
  }
  S.scan = info;
  if (AIR && AIR.r) airReset(); // the red map was for the scan as it was
  advReset(); // so was the mold advice
  spareReset(keepCuts); boxReset(keepCuts); twoReset(keepCuts); handReset(keepCuts);
  resScan();
  CAST = info.cast; castSeq++; castShown();
  $("#fileName").textContent = info.file || info.name;
  renderOutliner(); // it shows the name too
  $("#fileMeta").innerHTML = `${sizeHTML(info.dims)} · ${info.triangles.toLocaleString()} triangles · ${info.watertight ? "watertight" : info.open_edges + " open edges"}`;
  $("#fileMeta").classList.toggle("bad", !info.watertight);
  const tried = S.repairTried === info.name;
  $("#scanHealth").textContent = info.watertight ? "Mesh is closed and ready." : tried ?
    `Still ${info.open_edges} open edges after repair.` : `${info.open_edges} open edges.`;
  $("#cleanWarn").hidden = !info.floor_share || cleanTipOff().includes(info.name);
  $("#scanWarn").hidden = info.watertight || !$("#cleanWarn").hidden; // cleaning up closes it too
  $("#scanWarnText").textContent = tried ?
    `Repair could not close every hole in this scan (${info.open_edges} open edges left). Fix it in your scan software, then load it again. The shell cannot be built until then.` :
    `This scan has holes in its surface (${info.open_edges} open edges). The shell cannot be carved around it properly until they are closed.`;
  $("#scanWarnFix").hidden = tried;
  $$('[data-prep=repair]:not(#scanWarnFix)').forEach((b) => b.hidden = !$("#scanWarn").hidden); // the warning has its own
  $("#cleanBtn").hidden = !$("#cleanWarn").hidden;
  fillSize();
  const g = await loadSTL(info.stl_url);
  g.setAttribute("color", new THREE.BufferAttribute(new Float32Array(g.attributes.position.count * 3), 3));
  if (KEEP?.on) keepOff();
  groups.latex.clear(); sizerReset(); if (!keepCuts) baseReset(); else if (baseH()) updateBase();
  latexMesh = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.75, metalness: 0 }));
  groups.latex.add(latexMesh);
  latexTri = prepTriangles(g.attributes.position.array, new Set(info.buried));
  latexBins = binFaces(latexTri);
  await skinLoad();
  SPARE.parts.clear(); SPARE.key = ""; // what was worked out before was for the model as it stood
  spareDraw(); spareRender();
  maskNewMesh(info);
  pullCache = {};
  grid.position.set(0, 0, 0);
  if (!keepCuts) {
    S.cuts = []; S.pulls = {}; S.joins = []; S.nextId = 1; S.active = null;
    S.selCuts.clear(); S.selSegs.clear(); S.selPieces.clear();
    S.insert = insDefaults(); insFill(); showCast(); S.sliceAt = null; S.sliceTurn = 0;
    if (info.suggested) { const { c, point } = cutFromSuggestion(info.suggested); S.cuts.push(c); placeFromPoint(c, point); c.auto = true; S.active = c.id; S.selCuts.add(c.id); }
    resetHistory();
  }
  if (info.layouts) S.layouts = info.layouts;
  renderLayouts();
  renderCuts();
  refresh();
  const back = restore && !info.grown && info.layouts && info.layouts.auto; // a layout made at the tiny size would be wrong now
  if (back && back.cuts && back.cuts.length) {
    mark(null); applyLayout(back); autoLast = JSON.stringify([S.cuts, S.joins, S.pulls]);
    if (!quiet) toast(`Brought back your last layout for this scan${info.prepared ? ", at the size you set" : ""}. Ctrl+Z gives the suggested first cut instead.`, true);
  } else if (restore && info.prepared && !quiet) toast("Opened at the size you set last time.", true);
  updatePour();
  scanMarked();
}
$$("[data-prep]").forEach((b) => b.onclick = () => {
  const op = b.dataset.prep;
  const value = op === "trim_base" ? +$("#trimMm").value : op === "simplify" ? (+$("#simpPct").value) / 100 : undefined;
  const label = { cleanup: "Cleaning up the scan", lay_flat: "Laying it flat", reset: "Reloading the scan", trim_base: "Trimming the base", repair: "Repairing the mesh", simplify: "Simplifying" }[op];
  withBusy(label, async () => {
    if (op === "repair") S.repairTried = S.scan?.name; else if (op === "reset") S.repairTried = null;
    const info = await api("/api/prep", { op, value }); await showScan(info, op !== "reset" && op !== "lay_flat" && op !== "cleanup"); if (op === "lay_flat" || op === "cleanup") viewFrom("fit");
    if (op === "cleanup") {
      toast(`${info.clean_note || "Cleaned up."}${info.watertight ? "" : " It still has a few holes: press Repair mesh."} Ctrl+Z puts it back.`, true);
    }
    if (op === "repair" && info.watertight) toast(`${info.repair_note && info.repair_note !== "Nothing needed fixing." ? info.repair_note + " " : ""}The scan is closed and ready to build.`, true);
  });
});
$$("[data-rot]").forEach((b) => b.onclick = () => {
  const [axis, d] = b.dataset.rot.split(",");
  withBusy("Rotating", async () => { await showScan(await api("/api/prep", { op: "rotate", value: { axis, deg: +d } }), true); });
});
// Type the size you measured (or a %), then Apply. With proportions kept,
// one number sets the other two. The cuts stay put on the model.
const sizeIds = ["sizeX", "sizeY", "sizeZ"];
let sizeF = null; // the one factor when proportions are kept
const unitNow = () => window.__units?.get() || "mm";
// a whole size in both units; it follows the unit switch by itself (see apply() under "Units shown")
const sizeHTML = (d) => `<span data-raw data-size="${d.map(Number).join(",")}">${sizeText(d.map(Number), unitNow())}</span>`;
const fmtDims = (d) => d.map((v) => (+v).toFixed(1)).join(" × ");
function fillSize() {
  const sz = S.scan && (S.scan.size || S.scan.dims); if (!sz) return;
  sizeIds.forEach((id, i) => { $("#" + id).value = (+sz[i]).toFixed(1); });
  $("#sizePct").value = "100"; sizeF = null;
  $("#modelSize").innerHTML = sizeHTML(sz);
  const L = S.scan.loaded_dims;
  $("#sizeLoaded").innerHTML = L && L.some((v, i) => Math.abs(v - sz[i]) > 0.05) ? `As loaded ${sizeHTML(L)}` : "";
  sizeDirty(false);
}
function sizeDirty(on) { $("#sizeApply").disabled = $("#sizeCancel").disabled = !on; }
sizeIds.forEach((id, i) => {
  const el = $("#" + id);
  el.addEventListener("input", () => {
    const sz = S.scan && S.scan.size; const v = parseFloat(el.value); if (!sz || !(v > 0)) return;
    if ($("#sizeLock").checked) {
      sizeF = v / sz[i];
      sizeIds.forEach((o, j) => { if (j !== i) $("#" + o).value = (sz[j] * sizeF).toFixed(1); });
      $("#sizePct").value = +(sizeF * 100).toFixed(2);
    } else { sizeF = null; $("#sizePct").value = ""; }
    sizeDirty(true);
  });
});
$("#sizePct").addEventListener("input", () => {
  const sz = S.scan && S.scan.size, f = parseFloat($("#sizePct").value) / 100; if (!sz || !(f > 0)) return;
  sizeF = f; sizeIds.forEach((o, j) => { $("#" + o).value = (sz[j] * f).toFixed(1); });
  $("#sizeLock").checked = true; sizeDirty(true);
});
$("#sizeLock").onchange = () => { fillSize(); drawSizer(); };
$("#sizeCancel").onclick = () => { sizerReset(); fillSize(); };
[...sizeIds, "sizePct"].forEach((id) => $("#" + id).addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !$("#sizeApply").disabled) $("#sizeApply").click();
  if (e.key === "Escape") fillSize();
}));
$("#sizeApply").onclick = () => {
  const sz = S.scan.size;
  const f = $("#sizeLock").checked && sizeF ? [sizeF, sizeF, sizeF] : sizeIds.map((id, j) => parseFloat($("#" + id).value) / sz[j]);
  if (f.some((x) => !(x > 0.05 && x < 50))) { toast(`Those sizes do not look right, so the scan was not changed. Type the size in ${({ mm: "mm", cm: "cm", in: "inches" })[window.__units?.get() || "mm"]}.`); sizerReset(); fillSize(); return; }
  if (f.every((x) => Math.abs(x - 1) < 1e-6)) { sizerReset(); fillSize(); return; }
  withBusy("Resizing the scan", async () => {
    await showScan(await api("/api/prep", { op: "scale", value: f }), true);
    toast(`The scan is now ${fmtDims(S.scan.size)} mm. The cuts moved with it. Build again for new test slices.`, true);
  });
};
let unitScale = 1;
$$("[data-scale]").forEach((b) => b.onclick = () => {
  const want = +b.dataset.scale; const f = want / unitScale; if (f === 1) return;
  withBusy("Changing units", async () => {
    await showScan(await api("/api/prep", { op: "scale", value: f }), true);
    unitScale = want; $$("[data-scale]").forEach((x) => x.classList.toggle("on", x === b)); viewFrom("fit");
  });
});

// ------------------------------------------------------------ sizing by dragging
// On the Scan tab the latex gets a box with a dot at each corner. Drag a corner
// to scale the whole scan (proportions kept). With "Keep proportions" off there
// are also dots on the sides and the top, to stretch one way only. It lets go
// into the same resize as Apply, so the cuts move with it.
var sizeDrag = null; // var: drawSizer can run before this line does
function sizerOn() { return !!(S.step === "cut" && S.scan && latexMesh && curTab() === "scan" && !insViewOn() && !busyNow() && !KEEP?.on); }
function busyNow() { return !$("#busy").hidden; }
function sizerBase() { // the scan is scaled about the middle of its base
  const c = S.scan.center, sz = S.scan.size || S.scan.dims;
  return { o: new V3(c[0], c[1], c[2] - sz[2] / 2), sz: sz.map(Number) };
}
// ---- the printer's space, and splitting the model to fit it
var SPLIT = { cuts: [], parts: [], for: null }; // var: fillSettings may run before this line
function printerVol() { const s = S.settings || {}; return [+s.bed_mm || 256, +(s.bed_d_mm ?? s.bed_mm) || 256, +s.bed_h_mm || 256]; }
function printerName() {
  const o = $("#plate")?.selectedOptions?.[0];
  return o && o.value !== "custom" ? o.textContent.replace(/\s*\(.*\)$/, "") : "Your printer";
}
function overBy(d, v) {
  const flat = Math.min(Math.max(0, d[0] - v[0]) + Math.max(0, d[1] - v[1]), Math.max(0, d[1] - v[0]) + Math.max(0, d[0] - v[1]));
  return Math.round((Math.max(0, d[2] - v[2]) + flat) * 10) / 10;
}
function fitsVol(d, v) { return overBy(d, v) === 0; }
function modelDims() { const sz = (S.scan.size || S.scan.dims).map(Number); return [sz[0], sz[1], sz[2] + baseH()]; }
function drawPrinter() {
  const g = groups.printer;
  g.clear();
  if (latexMesh && latexTri) paint(S.T || { pieces: [] }); // split parts in colour on the Scan tab, pieces elsewhere
  drawSplitApart();
  if (SPLIT.draw && (S.step !== "cut" || curTab() !== "scan")) setDrawMode(SPLIT.draw); // drawing is for the Scan tab
  g.visible = !!(S.step === "cut" && S.scan && curTab() === "scan" && !insViewOn() && $("#showPrinter").checked);
  if (!g.visible) return;
  const [W, D, H] = printerVol(), c = S.scan.center, sz = (S.scan.size || S.scan.dims).map(Number);
  const z0 = c[2] - sz[2] / 2 - baseH();
  const ok = fitsVol(modelDims(), [W, D, H]);
  const box = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(W, D, H)), new THREE.LineBasicMaterial({ color: ok ? "#7fc89a" : "#f08a70", transparent: true, opacity: 0.75 }));
  box.position.set(c[0], c[1], z0 + H / 2); g.add(box);
  SPLIT.cuts.forEach((cut, k) => {
    if (cut.kind === "shape") { drawShapeCut(g, cut, k); return; }
    const p = splitHandlePos(cut), r = Math.max(2.5, size() * 0.022), a = cutAxis(cut);
    const ball = new THREE.Mesh(new THREE.SphereGeometry(r, 20, 14), new THREE.MeshBasicMaterial({ color: "#f0a040", depthTest: false }));
    ball.position.copy(p); ball.renderOrder = 12; ball.userData.splitCut = k;
    // a short line along the way it moves
    const d = new V3(a === 0 ? 1 : 0, a === 1 ? 1 : 0, a === 2 ? 1 : 0).multiplyScalar(r * 3);
    const line = new THREE.LineSegments(lineGeometry([p.clone().sub(d), p.clone().add(d)]), new THREE.LineBasicMaterial({ color: "#f0a040", depthTest: false, transparent: true, opacity: 0.8 }));
    line.renderOrder = 12;
    const tag = textSprite(String(k + 1), r * 1.6); tag.position.copy(p).add(new V3(0, 0, r * 2.2));
    g.add(ball, line, tag);
  });
  $("#splitHint").hidden = !SPLIT.cuts.length;
}
function cutAxis(cut) { return cut.kind === "shape" ? -1 : cut.kind === "x" ? 0 : cut.kind === "y" ? 1 : 2; }
// ---- cuts drawn on the view: a free line, a box or an ellipse. The outline goes
// straight through the model the way the view looked; what's inside is a part of its own.
function shapeBasis(cut) {
  const n = new V3(...cut.normal).normalize(), a = Math.abs(n.x) < 0.9 ? new V3(1, 0, 0) : new V3(0, 1, 0);
  const u = n.clone().cross(a).normalize(), v = n.clone().cross(u);
  const o = new V3(...cut.point);
  const poly = cut.pts.map((q) => { const d = new V3(...q).sub(o); return [d.dot(u), d.dot(v)]; });
  return { n, u, v, o, poly };
}
function pointInPoly(x, y, poly) {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}
// which triangles of the model are inside a drawn cut
function shapeInside(cut) {
  const C = splitCentroids(), n = latexTri.n, B = shapeBasis(cut), out = new Uint8Array(n);
  const { u, v, o, poly } = B;
  for (let i = 0; i < n; i++) {
    const dx = C[i * 3] - o.x, dy = C[i * 3 + 1] - o.y, dz = C[i * 3 + 2] - o.z;
    out[i] = pointInPoly(dx * u.x + dy * u.y + dz * u.z, dx * v.x + dy * v.y + dz * v.z, poly) ? 1 : 0;
  }
  return out;
}
// the outline in front of and behind the model, joined at a few corners
function drawShapeCut(g, cut, k) {
  const { n } = shapeBasis(cut), sz = (S.scan.size || S.scan.dims).map(Number);
  const R = (Math.abs(n.x) * sz[0] + Math.abs(n.y) * sz[1] + Math.abs(n.z) * sz[2]) / 2 + 4; // just past the model, front and back
  const ring = (t) => cut.pts.map((q) => new V3(...q).addScaledVector(n, t));
  const a = ring(-R), b = ring(R), segs = [];
  for (let i = 0; i < a.length; i++) { const j = (i + 1) % a.length; segs.push(a[i], a[j], b[i], b[j]); }
  const step = Math.max(1, Math.floor(a.length / 4));
  for (let i = 0; i < a.length; i += step) segs.push(a[i], b[i]);
  const line = new THREE.LineSegments(lineGeometry(segs), new THREE.LineBasicMaterial({ color: "#f0a040", transparent: true, opacity: 0.85 }));
  line.renderOrder = 12;
  const r = Math.max(2.5, size() * 0.022), tag = textSprite(String(k + 1), r * 1.6);
  tag.position.copy(a[0]);
  g.add(line, tag);
}
const SHAPE_NAMES = { free: "free line", box: "box", ellipse: "ellipse" };
var shapeDraw = null; // { kind, pts: [[x, y] on screen], start }
function setDrawMode(kind) {
  SPLIT.draw = SPLIT.draw === kind ? null : kind;
  $$("[data-draw]").forEach((b) => { b.classList.toggle("on", b.dataset.draw === SPLIT.draw); b.setAttribute("aria-pressed", b.dataset.draw === SPLIT.draw); });
  canvas.style.cursor = SPLIT.draw ? "crosshair" : "";
  $("#drawHint").hidden = !SPLIT.draw;
  if (!SPLIT.draw) { shapeDraw = null; drawOverlay(); }
}
function drawOverlay() {
  let svg = $("#drawLayer");
  if (!svg) {
    svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.id = "drawLayer";
    canvas.parentElement.appendChild(svg);
  }
  const pts = shapeOutline();
  svg.innerHTML = pts && pts.length > 1 ? `<polygon points="${pts.map((q) => q.join(",")).join(" ")}"/>` : "";
}
// the outline being drawn, in screen pixels relative to the canvas
function shapeOutline() {
  if (!shapeDraw) return null;
  const P = shapeDraw.pts;
  if (shapeDraw.kind === "free") return P;
  const [a, b] = [P[0], P[P.length - 1]];
  if (shapeDraw.kind === "box") return [[a[0], a[1]], [b[0], a[1]], [b[0], b[1]], [a[0], b[1]]];
  const cx = (a[0] + b[0]) / 2, cy = (a[1] + b[1]) / 2, rx = Math.abs(b[0] - a[0]) / 2, ry = Math.abs(b[1] - a[1]) / 2;
  return [...Array(48)].map((_, i) => [cx + rx * Math.cos(i / 48 * 2 * Math.PI), cy + ry * Math.sin(i / 48 * 2 * Math.PI)]);
}
function segsCross(p, q, r, s) {
  const d = (a, b, c) => (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
  return d(p, q, r) * d(p, q, s) < 0 && d(r, s, p) * d(r, s, q) < 0;
}
function finishShape() {
  let P = shapeOutline(); const kind = shapeDraw.kind;
  shapeDraw = null; drawOverlay();
  if (!P || P.length < 3) return;
  const xs = P.map((q) => q[0]), ys = P.map((q) => q[1]);
  if (Math.max(...xs) - Math.min(...xs) < 8 || Math.max(...ys) - Math.min(...ys) < 8) return toast("That shape is too small. Drag a bigger one.");
  if (kind === "free") {
    // fewer points, and the line must not cross itself
    const keep = [P[0]];
    for (const q of P) { const l = keep[keep.length - 1]; if (Math.hypot(q[0] - l[0], q[1] - l[1]) >= 5) keep.push(q); }
    while (keep.length > 160) for (let i = keep.length - 2; i > 0; i -= 2) keep.splice(i, 1);
    P = keep;
    if (P.length < 3) return;
    for (let i = 0; i < P.length; i++) for (let j = i + 2; j < P.length; j++) {
      if (i === 0 && j === P.length - 1) continue;
      if (segsCross(P[i], P[(i + 1) % P.length], P[j], P[(j + 1) % P.length])) return toast("The line crosses itself. Draw it again as one loop that does not cross.");
    }
  }
  // onto a plane through the middle of the model, square to the view
  const n = camera.getWorldDirection(new V3()), mid = new V3(...S.scan.center);
  const plane = new THREE.Plane().setFromNormalAndCoplanarPoint(n, mid), r = canvas.getBoundingClientRect(), hit = new V3(), pts = [];
  for (const [x, y] of P) {
    ray.setFromCamera(new THREE.Vector2(x / r.width * 2 - 1, -(y / r.height) * 2 + 1), camera);
    if (!ray.ray.intersectPlane(plane, hit)) return toast("Turn the view to face the model, then draw again.");
    pts.push(hit.toArray().map((v) => Math.round(v * 10) / 10));
  }
  const cut = { kind: "shape", shape: kind, point: mid.toArray().map((v) => Math.round(v * 10) / 10), normal: n.toArray().map((v) => Math.round(v * 1e4) / 1e4), pts };
  const inn = shapeInside(cut); let k = 0; for (let i = 0; i < inn.length; i++) k += inn[i];
  if (!k || k === inn.length) return toast(k ? "That shape goes around the whole model, so it would not cut anything." : "That shape misses the model. Draw it over the part you want to cut out.");
  SPLIT.cuts.push(cut);
  setDrawMode(null);
  renderSplit(); splitChanged();
}
canvas.addEventListener("pointerdown", (e) => {
  if (!SPLIT.draw || e.button !== 0 || S.step !== "cut" || curTab() !== "scan" || !S.scan) return;
  e.stopImmediatePropagation(); e.preventDefault();
  const r = canvas.getBoundingClientRect();
  shapeDraw = { kind: SPLIT.draw, pts: [[e.clientX - r.left, e.clientY - r.top]] };
  orbit.enabled = false; canvas.setPointerCapture(e.pointerId);
}, true);
canvas.addEventListener("pointermove", (e) => {
  if (!shapeDraw || shapeDraw.mask) return;
  e.stopImmediatePropagation();
  const r = canvas.getBoundingClientRect();
  shapeDraw.pts.push([e.clientX - r.left, e.clientY - r.top]);
  drawOverlay();
}, true);
canvas.addEventListener("pointerup", (e) => {
  if (!shapeDraw || shapeDraw.mask) return;
  e.stopImmediatePropagation();
  orbit.enabled = true;
  finishShape();
}, true);
addEventListener("keydown", (e) => { if (e.key === "Escape" && SPLIT.draw) { setDrawMode(null); e.stopImmediatePropagation(); } }, true);
// Pull the model's own parts apart (not the shell) to see how they go together.
// It shows the real parts, solid and with their pegs and holes: the engine cuts
// them (without saving) the first time the slider leaves 0 for these cuts, and
// Split and save parts makes them too. When a cut moves, the slider goes back to 0.
// var: go() can run before these lines
var splitApart = new THREE.Group(); scene.add(splitApart);
var splitApartKey = null, splitApartTok = 0;
function splitSpreadMM() { return +$("#splitSpread").value || 0; }
function splitHaveParts() { return SPLIT.parts.length > 0 && SPLIT.parts.every((p) => p.url); }
function drawSplitApart() {
  if (!splitApart) return;
  const mm = splitSpreadMM();
  $("#splitSpreadVal").textContent = `${mm} mm`;
  $("#splitSpreadBox").hidden = !SPLIT.cuts.length;
  const on = !!(mm > 0 && SPLIT.cuts.length && splitHaveParts() && latexMesh && latexTri && S.step === "cut" && S.scan && curTab() === "scan" && !insViewOn() && groups.latex.visible);
  if (latexMesh) latexMesh.visible = !on;
  splitApart.visible = on;
  if (!on) return;
  const parts = splitPartOf(); if (!parts) return;
  const { dirs, mids } = splitPartCache;
  const key = SPLIT.parts.map((p) => p.url).join() + (SPLIT.pins || "");
  if (splitApartKey !== key) {
    splitApartKey = key;
    splitApart.children.forEach((m) => { m.geometry.dispose(); m.material.dispose(); });
    splitApart.clear();
    const tok = ++splitApartTok;
    latexMesh.visible = true; // the whole model until the parts are in
    Promise.all(SPLIT.parts.map((p) => loadSTL(p.url))).then((gs) => {
      if (tok !== splitApartTok) { gs.forEach((g) => g.dispose()); return; }
      gs.forEach((g, k) => {
        // which way each part moves: matched to the part it came from by where its middle is
        g.computeBoundingBox(); const c = g.boundingBox.getCenter(new V3());
        let best = 0, bd = Infinity;
        mids.forEach((m, j) => { const d = (m[0] - c.x) ** 2 + (m[1] - c.y) ** 2 + (m[2] - c.z) ** 2; if (d < bd) { bd = d; best = j; } });
        const mesh = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: new THREE.Color(pieceColor(k)).lerp(COL.latex, 0.2), roughness: 0.75, metalness: 0 }));
        mesh.userData.dir = dirs[best] || [0, 0, 0];
        splitApart.add(mesh);
      });
      if (SPLIT.pins) loadSTL(SPLIT.pins).then((g) => {  // dowel pins stay where they go, between the parts
        if (tok !== splitApartTok) { g.dispose(); return; }
        const m = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: "#d8c8a8", roughness: 0.6, metalness: 0 }));
        m.userData.dir = [0, 0, 0]; splitApart.add(m); drawSplitApart();
      });
      drawSplitApart();
    });
    return;
  }
  if (!splitApart.children.length) { latexMesh.visible = true; return; }
  splitApart.children.forEach((m) => { const d = m.userData.dir; m.position.set(d[0] * mm, d[1] * mm, d[2] * mm); });
}
async function splitMakeParts() {
  if (!SPLIT.cuts.length || splitHaveParts()) return;
  const cuts = JSON.stringify(SPLIT.cuts);
  await withBusy("Cutting the parts with their pegs", async () => {
    const r = await api("/api/split", { cuts: SPLIT.cuts, preview: true });
    if (JSON.stringify(SPLIT.cuts) !== cuts) return;
    SPLIT.parts = r.parts; SPLIT.pins = r.pins_url; renderSplitParts();
  }, true);
  drawSplitApart();
}
$("#splitSpread").addEventListener("input", () => { drawSplitApart(); if (splitSpreadMM() > 0 && !splitHaveParts()) $("#splitSpreadVal").textContent = "…"; });
$("#splitSpread").addEventListener("change", () => { if (splitSpreadMM() > 0) splitMakeParts(); });
// which split part each triangle of the model is in, numbered like the parts list (bottom first, then left to right)
let splitPartCache = { key: null, parts: null };
// the middle of each triangle of the model, kept while the model stays the same
let splitCentCache = { key: null, c: null };
function splitCentroids() {
  if (splitCentCache.key === latexMesh.uuid + latexTri.n) return splitCentCache.c;
  const pos = latexPos(), n = latexTri.n, C = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) for (let a = 0; a < 3; a++) C[i * 3 + a] = (pos[i * 9 + a] + pos[i * 9 + 3 + a] + pos[i * 9 + 6 + a]) / 3;
  splitCentCache = { key: latexMesh.uuid + latexTri.n, c: C };
  return C;
}
// level cuts, lowest first: they split the model into levels (0 = bottom)
function splitLevels() { return SPLIT.cuts.filter((c) => cutAxis(c) === 2).map((c) => c.point[2]).sort((a, b) => a - b); }
function bandOf(z, lv) { let b = 0; for (const h of lv) if (z >= h) b++; return b; }
function bandName(b, lv) { return b === 0 ? "bottom level" : b === lv.length ? "top level" : `level ${b + 1}`; }
function sideName(w, s) { const o = SPLIT.cuts[w]; if (!o) return ""; return `${cutAxis(o) === 0 ? (s > 0 ? "right" : "left") : (s > 0 ? "back" : "front")} of cut ${w + 1}`; }
function splitPartOf() {
  if (!SPLIT.cuts.length || !latexMesh || !latexTri) return null;
  const key = latexMesh.uuid + JSON.stringify(SPLIT.cuts.map((c) => c.kind === "shape" ? [c.kind, c.pts] : [c.kind, c.point[cutAxis(c)], c.band, c.within]));
  if (splitPartCache.key === key) return splitPartCache.parts;
  const C = splitCentroids(), n = latexTri.n, keys = new Uint32Array(n), app = new Uint32Array(n), info = new Map(), lv = splitLevels();
  // level cuts first, right through; an upright cut can be kept to one level, or one side of another cut
  const rank = (c) => c.kind === "shape" ? 2 : cutAxis(c) === 2 ? 0 : 1;
  const seq = SPLIT.cuts.map((_, j) => j).sort((a, b) => rank(SPLIT.cuts[a]) - rank(SPLIT.cuts[b]));
  for (const j of seq) {
    const cut = SPLIT.cuts[j], ax = cutAxis(cut), at = cut.point[ax], bit = 1 << j;
    if (cut.kind === "shape") { const inn = shapeInside(cut); for (let i = 0; i < n; i++) { app[i] |= bit; if (inn[i]) keys[i] |= bit; } continue; }
    let ok = null;
    if (ax !== 2 && ((cut.band != null && lv.length) || (cut.within || []).length)) {
      const sum = new Map();
      for (let i = 0; i < n; i++) { let r = sum.get(keys[i]); if (!r) sum.set(keys[i], (r = [0, 0, 0, 0])); r[0] += C[i * 3]; r[1] += C[i * 3 + 1]; r[2] += C[i * 3 + 2]; r[3]++; }
      ok = new Map();
      for (const [k, r] of sum) {
        const m = [r[0] / r[3], r[1] / r[3], r[2] / r[3]];
        let yes = !(cut.band != null && lv.length && bandOf(m[2], lv) !== +cut.band);
        for (const [w, s] of cut.within || []) { const o = SPLIT.cuts[w]; if (o && (m[cutAxis(o)] >= o.point[cutAxis(o)]) !== (s > 0)) yes = false; }
        ok.set(k, yes);
      }
    }
    for (let i = 0; i < n; i++) if (!ok || ok.get(keys[i])) { app[i] |= bit; if (C[i * 3 + ax] < at) keys[i] |= bit; }
  }
  for (let i = 0; i < n; i++) {
    const k = keys[i], r = info.get(k), x = C[i * 3], z = C[i * 3 + 2];
    if (!r) info.set(k, { z, x }); else { if (z < r.z) r.z = z; if (x < r.x) r.x = x; }
  }
  const order = [...info.entries()].sort((a, b) => (Math.round(a[1].z / 5) - Math.round(b[1].z / 5)) || (a[1].x - b[1].x)).map((e) => e[0]);
  const idx = new Map(order.map((k, i) => [k, i])), parts = new Uint16Array(n);
  for (let i = 0; i < n; i++) parts[i] = idx.get(keys[i]);
  // which way each part moves when they're pulled apart: half a step away from each cut it touches,
  // so every cut opens up by the slider's amount and the parts stay in line
  const dirs = order.map(() => [0, 0, 0]), mid = order.map(() => [0, 0, 0, 0]), seen = new Set();
  for (let i = 0; i < n; i++) {
    const k = parts[i], m = mid[k];
    m[0] += C[i * 3]; m[1] += C[i * 3 + 1]; m[2] += C[i * 3 + 2]; m[3]++;
    if (seen.has(k)) continue;
    seen.add(k);
    SPLIT.cuts.forEach((cut, j) => {
      if (!(app[i] & (1 << j))) return;
      if (cut.kind !== "shape") { dirs[k][cutAxis(cut)] += keys[i] & (1 << j) ? -0.5 : 0.5; return; }
      // a drawn cut: the part inside comes out toward the side it's on, or toward you if it's in the middle
      if (!(keys[i] & (1 << j))) return;
      const B = shapeBasis(cut), { n: nn, o, poly } = B;
      const cx = poly.reduce((t, q) => t + q[0], 0) / poly.length, cy = poly.reduce((t, q) => t + q[1], 0) / poly.length;
      const mc = new V3(...S.scan.center).sub(o), w = B.u.clone().multiplyScalar(cx - mc.dot(B.u)).addScaledVector(B.v, cy - mc.dot(B.v));
      const d = w.length() > size() * 0.08 ? w.normalize() : nn.clone().negate();
      dirs[k][0] += d.x; dirs[k][1] += d.y; dirs[k][2] += d.z;
    });
  }
  splitPartCache = { key, parts, dirs, mids: mid.map((m) => [m[0] / m[3], m[1] / m[3], m[2] / m[3]]) };
  return parts;
}
// a handle per split cut, beside the model, to drag the cut along its axis
function splitHandlePos(cut) {
  const c = S.scan.center, sz = (S.scan.size || S.scan.dims).map(Number), m = size() * 0.12, a = cutAxis(cut), lv = splitLevels();
  const top = cut.band != null && +cut.band < lv.length ? lv[+cut.band] : c[2] + sz[2] / 2;
  return a === 0 ? new V3(cut.point[0], c[1] - sz[1] / 2 - m, top) :
    a === 1 ? new V3(c[0] + sz[0] / 2 + m, cut.point[1], top) :
    new V3(c[0] + sz[0] / 2 + m, c[1] - sz[1] / 2 - m, cut.point[2]);
}
function splitHandleAt(e) {
  if (SPLIT.draw || S.step !== "cut" || curTab() !== "scan" || !groups.printer.visible || !SPLIT.cuts.length || e.button !== 0) return null;
  setRay(e);
  const hit = ray.intersectObjects(groups.printer.children.filter((o) => o.userData.splitCut != null), false)[0];
  return hit ? hit.object.userData.splitCut : null;
}
let splitDrag = null;
canvas.addEventListener("pointerdown", (e) => {
  const k = splitHandleAt(e); if (k == null) return;
  e.stopImmediatePropagation(); e.preventDefault();
  const cut = SPLIT.cuts[k], a = cutAxis(cut), p = splitHandlePos(cut);
  $("#splitSpread").value = 0; // the parts no longer match the cuts
  splitDrag = { k, a, origin: p.clone(), dir: new V3(a === 0 ? 1 : 0, a === 1 ? 1 : 0, a === 2 ? 1 : 0) };
  orbit.enabled = false; canvas.setPointerCapture(e.pointerId);
}, true);
canvas.addEventListener("pointermove", (e) => {
  if (!splitDrag) return;
  e.stopImmediatePropagation();
  setRay(e);
  // the point on the cut's axis nearest the mouse ray
  const { origin: o, dir: d } = splitDrag, r = ray.ray, w = o.clone().sub(r.origin);
  const b = d.dot(r.direction), den = 1 - b * b; if (den < 1e-6) return;
  const t = (b * r.direction.dot(w) - d.dot(w)) / den;
  const c = S.scan.center, sz = (S.scan.size || S.scan.dims).map(Number), a = splitDrag.a;
  const lo = c[a] - sz[a] / 2 - (a === 2 ? baseH() : 0) + 1, hi = c[a] + sz[a] / 2 - 1;
  const v = Math.round(Math.max(lo, Math.min(hi, o.getComponent(a) + t)));
  if (SPLIT.cuts[splitDrag.k].point[a] === v) return;
  SPLIT.cuts[splitDrag.k].point[a] = v;
  const row = $$("#splitCuts .split-cut")[splitDrag.k];
  if (row) row.querySelectorAll("input").forEach((el) => { el.value = v; });
  if (!splitDrag.raf) splitDrag.raf = requestAnimationFrame(() => { if (splitDrag) splitDrag.raf = null; drawPrinter(); if (S.T) paint(S.T); });
}, true);
canvas.addEventListener("pointerup", (e) => {
  if (!splitDrag) return;
  e.stopImmediatePropagation();
  splitDrag = null; orbit.enabled = true;
  splitChanged();
}, true);
function renderSplit() {
  if (!S.scan) return;
  const v = printerVol(), d = modelDims(), over = overBy(d, v);
  $("#fitSum").textContent = over ? `${over} mm too big` : "fits";
  $("#fitLine").innerHTML = `${printerName()}: ${v.join(" × ")} mm. ` + (over
    ? `<span class="bad">The model (${d.map((x) => Math.round(x)).join(" × ")} mm) is ${over} mm too big for one print.</span> Press Suggest cuts.`
    : `<span class="ok">The model fits in one piece.</span>`);
  const c = S.scan.center, sz = (S.scan.size || S.scan.dims).map(Number), lv = splitLevels();
  $("#splitCuts").innerHTML = SPLIT.cuts.map((cut, k) => {
    if (cut.kind === "shape") return `<div class="split-cut shape" data-k="${k}"><span>Cut ${k + 1} · drawn ${SHAPE_NAMES[cut.shape] || "shape"}</span><button type="button" class="btn sm" title="Remove this cut">×</button></div>`;
    const a = cutAxis(cut), lo = Math.floor(c[a] - sz[a] / 2 - (a === 2 ? baseH() : 0)), hi = Math.ceil(c[a] + sz[a] / 2);
    const lab = cut.kind === "x" ? "upright, across" : cut.kind === "y" ? "upright, front-back" : "level";
    let scope = "";
    if (a !== 2 && (lv.length || (cut.within || []).length)) {
      const w = (cut.within || []).length, b = cut.band != null && lv.length ? +cut.band : null;
      const opts = [`<option value="all"${b == null && !w ? " selected" : ""}>Through the whole model</option>`,
        ...lv.concat([0]).map((_, j) => `<option value="${j}"${b === j && !w ? " selected" : ""}>Through the ${bandName(j, lv)} only</option>`)];
      if (w) opts.push(`<option value="w" selected>Through the ${b != null ? bandName(b, lv) : "model"}, ${cut.within.map(([q, s]) => sideName(q, s)).join(" and ")}</option>`);
      scope = `<select class="split-scope" title="Which part of the model this cut goes through">${opts.join("")}</select>`;
    }
    return `<div class="split-cut" data-k="${k}"><span>Cut ${k + 1} · ${lab}</span><input type="range" min="${lo}" max="${hi}" step="1" value="${cut.point[a]}"><input type="number" class="mono" step="1" value="${cut.point[a]}"><button type="button" class="btn sm" title="Remove this cut">×</button>${scope}</div>${cut.note ? `<ul class="adv-list split-note"><li class="less"><span>${maskEsc(cut.note)}</span></li></ul>` : ""}`;
  }).join("");
  renderSplitParts();
}
let splitT = null;
function splitChanged() {
  $("#splitSpread").value = 0; // the parts no longer match the cuts
  drawPrinter();
  SPLIT.parts = []; SPLIT.pins = null; renderSplitParts();
  clearTimeout(splitT);
  splitT = setTimeout(async () => {
    if (!SPLIT.cuts.length) return;
    try { const r = await api("/api/split_plan", { cuts: SPLIT.cuts }); SPLIT.parts = r.parts; renderSplitParts(); }
    catch (e) { if (/Still working/.test(e.message)) splitT = setTimeout(splitChanged, 800); }
  }, 350);
}
function renderSplitParts() {
  $("#splitParts").innerHTML = SPLIT.parts.map((p, k) => `<div><i class="sw" style="background:${pieceColor(k)}"></i> Part ${k + 1}: <span class="mono">${p.dims.map((x) => Math.round(x)).join(" × ")} mm</span> · <span class="${p.fits ? "ok" : "bad"}">${p.fits ? "fits" : `${p.over} mm too big`}</span>${Math.min(...p.dims) < 20 ? ` · <span class="bad">a thin sliver: move or remove a cut</span>` : ""}${p.file ? ` · ${p.file}` : ""}</div>`).join("");
  const big = SPLIT.moved ? SPLIT.parts.map((p, k) => [p, k + 1]).filter(([p]) => !p.fits).map(([, k]) => k) : [];
  if (big.length) $("#splitParts").innerHTML += `<ul class="adv-list"><li class="less"><span>The cuts went along with the model, but ${big.length > 1 ? `parts ${big.slice(0, -1).join(", ")} and ${big.at(-1)} do not` : `part ${big[0]} does not`} fit your printer now. Move a cut, or press Suggest cuts.</span></li></ul>`;
  $("#splitGo").disabled = !SPLIT.cuts.length;
  $("#splitSend").hidden = SPLIT.saved !== SPLIT.for || !SPLIT.parts.some((p) => p.file);
  pegFields();
}
$("#splitCuts").addEventListener("input", (e) => {
  const row = e.target.closest(".split-cut"); if (!row) return;
  if (e.target.matches("select")) {
    const cut = SPLIT.cuts[+row.dataset.k], v = e.target.value;
    if (v === "w") return;
    delete cut.within;
    if (v === "all") delete cut.band; else cut.band = +v;
    delete cut.note;
    renderSplit(); splitChanged();
    return;
  }
  const cut = SPLIT.cuts[+row.dataset.k], a = cutAxis(cut), val = +e.target.value;
  if (!Number.isFinite(val)) return;
  if (cut.note) { delete cut.note; row.nextElementSibling?.classList.contains("split-note") && row.nextElementSibling.remove(); } // it was looked at
  cut.point[a] = val;
  row.querySelectorAll("input").forEach((el) => { if (el !== e.target) el.value = val; });
  splitChanged();
});
$("#splitCuts").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  const k = +b.closest(".split-cut").dataset.k;
  SPLIT.cuts.splice(k, 1);
  const nb = splitLevels().length;
  for (const c of SPLIT.cuts) {
    if (c.within) { c.within = c.within.filter(([w]) => w !== k).map(([w, s]) => [w > k ? w - 1 : w, s]); if (!c.within.length) delete c.within; }
    if (c.band != null) { if (!nb) delete c.band; else if (c.band > nb) c.band = nb; }
  }
  renderSplit(); splitChanged();
});
function addSplitCut(kind) {
  if (!S.scan) return;
  const c = S.scan.center.map((v) => Math.round(v));
  const normal = kind === "x" ? [1, 0, 0] : kind === "y" ? [0, 1, 0] : [0, 0, 1];
  const cut = { point: [kind === "x" ? c[0] : 0, kind === "y" ? c[1] : 0, kind === "level" ? c[2] : 0], normal, kind };
  const lv = splitLevels(), a = cutAxis(cut);
  if (a !== 2 && lv.length && latexMesh && latexTri) {
    // an upright cut goes through the widest level only, across its middle
    const C = splitCentroids(), ext = lv.concat([0]).map(() => [Infinity, -Infinity]);
    for (let i = 0; i < latexTri.n; i += 3) { const e = ext[bandOf(C[i * 3 + 2], lv)], v = C[i * 3 + a]; if (v < e[0]) e[0] = v; if (v > e[1]) e[1] = v; }
    let best = 0;
    ext.forEach((e, j) => { if (e[1] - e[0] > ext[best][1] - ext[best][0]) best = j; });
    cut.band = best;
  }
  if (a !== 2 && latexMesh && latexTri) {
    // in the middle of the widest gap between the cuts already there, so it doesn't leave a sliver
    const C = splitCentroids(), lv2 = splitLevels();
    let e0 = Infinity, e1 = -Infinity;
    for (let i = 0; i < latexTri.n; i += 3) { if (cut.band != null && bandOf(C[i * 3 + 2], lv2) !== cut.band) continue; const v = C[i * 3 + a]; if (v < e0) e0 = v; if (v > e1) e1 = v; }
    const at = SPLIT.cuts.filter((o) => cutAxis(o) === a && (o.band == null || cut.band == null || +o.band === cut.band)).map((o) => o.point[a]).filter((v) => v > e0 && v < e1);
    const edges = [e0, ...at.sort((x, y) => x - y), e1];
    let g = 0;
    for (let j = 1; j < edges.length - 1; j++) if (edges[j + 1] - edges[j] > edges[g + 1] - edges[g]) g = j;
    if (Number.isFinite(e0)) cut.point[a] = Math.round((edges[g] + edges[g + 1]) / 2);
  }
  SPLIT.cuts.push(cut);
  renderSplit(); splitChanged();
}
$("#splitAdd").onclick = () => addSplitCut("level");
$$("[data-draw]").forEach((b) => b.onclick = () => setDrawMode(b.dataset.draw));
$("#splitAddX").onclick = () => addSplitCut("x");
$("#splitAddY").onclick = () => addSplitCut("y");
$("#splitSuggest").onclick = () => withBusy("Finding cuts that fit your printer", async () => {
  const r = await api("/api/split_plan", { suggest: true });
  SPLIT.cuts = r.cuts; SPLIT.parts = r.parts; SPLIT.moved = false; $("#splitSpread").value = 0; renderSplit(); drawPrinter();
  toast(r.cuts.length ? `${r.cuts.length} ${r.cuts.length === 1 ? "cut makes" : "cuts make"} ${r.parts.length} parts that ${r.parts.every((p) => p.fits) ? "all fit" : "mostly fit"} your printer. Move them if you like, then press Split and save parts.` : "The model fits your printer in one piece, so it does not need splitting.", true);
});
$("#splitGo").onclick = () => withBusy("Splitting the model", async () => {
  const r = await api("/api/split", { cuts: SPLIT.cuts, open: true });
  SPLIT.parts = r.parts; SPLIT.pins = r.pins_url; SPLIT.saved = SPLIT.for; renderSplitParts(); drawSplitApart();
  const st = S.settings.peg_style, on = S.settings.pegs_on !== false;
  const what = !on ? "" : st === "dowel" ? `, ${r.pins} dowel ${r.pins === 1 ? "pin" : "pins"} to print with them (${r.pins_file})`
    : ` with ${r.pegs} ${st === "square" ? (r.pegs === 1 ? "square key" : "square keys") : (r.pegs === 1 ? "peg" : "pegs")}`;
  const warn = on ? [...r.no_room.map((k) => `cut ${k} has no room for a peg`), ...r.too_thin.map((k) => `cut ${k} is too thin for a peg`)] : [];
  if (r.joined) warn.push(`${r.joined} ${r.joined === 1 ? "sliver was" : "slivers were"} joined back onto the part beside ${r.joined === 1 ? "it" : "them"}`);
  if (r.nudged_mm) warn.push(`the cuts moved ${Math.abs(r.nudged_mm)} mm so every part comes out closed`);
  if (r.open_parts) warn.push(`${r.open_parts} ${r.open_parts === 1 ? "part is not" : "parts are not"} a closed solid: move that cut a little and split again`);
  const pl = r.plates.length ? ` Laid out on ${r.plates.length} ${r.plates.length === 1 ? "plate" : "plates"} too (${r.plates.join(", ")}).` : "";
  toast(`Saved ${r.parts.length} parts${what} in the scan's folder${warn.length ? ` (${warn.join("; ")})` : ""}.${pl} The folder is opening.`, !r.open_parts && !warn.some((w) => w.includes("peg")));
});
$("#splitSend").onclick = () => {
  if (SPLIT.saved !== SPLIT.for) { toast("Press Split and save parts first, then send them."); return; }
  if (!String(S.settings.gnomework_token || "").trim()) {
    toast("Paste the GnomeWork token under Settings, Printing first. GnomeWork makes it with php artisan gnomeshell:token.");
    showTab("settings"); return;
  }
  const tab = tabNow();
  api("/api/build", { cuts: [], settings: S.settings, send: "parts" })
    .then((j) => {
      if (tab) { tab.job = j; tab.unseen = false; }
      renderTabs(); pollBuilds();
      toast(`Slicing the parts for the ${S.settings.shell_printer} in Bambu Studio. It says where each plate went when it is done; you can keep working.`, true);
    })
    .catch((e) => toast(e.message));
};
// peg settings greyed out while pegs are off
function pegFields() {
  const on = S.settings.pegs_on !== false;
  $$("#pegFields input, #pegFields select").forEach((el) => { if (el.id !== "pegs_on") el.disabled = !on; });
}
$("#showPrinter").onchange = () => drawPrinter();

function drawSizer() {
  const g = groups.sizer;
  if (S.scan) { if (SPLIT.for !== S.scan.name) { SPLIT.for = S.scan.name; SPLIT.cuts = []; SPLIT.parts = []; SPLIT.pins = null; SPLIT.saved = null; SPLIT.moved = false; $("#splitSpread").value = 0; spoutReset(); airReset(); seamReset(); webReset(); } renderSplit(); drawPrinter(); drawSpout(); drawSeamVis(); drawWebVis(); }
  groups.base.visible = !!(S.step === "cut" && S.scan && curTab() === "scan" && !insViewOn());
  g.clear();
  g.visible = sizerOn();
  if (!g.visible) return;
  const { o, sz } = sizerBase(), f = sizeDrag ? sizeDrag.f : [1, 1, 1];
  const hx = sz[0] * f[0] / 2, hy = sz[1] * f[1] / 2, hz = sz[2] * f[2];
  const P = (x, y, z) => new V3(o.x + x, o.y + y, o.z + z);
  const box = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(2 * hx, 2 * hy, hz)), new THREE.LineBasicMaterial({ color: "#f0c060", transparent: true, opacity: 0.7, depthTest: false }));
  box.position.copy(P(0, 0, hz / 2)); box.renderOrder = 5; g.add(box);
  const hs = Math.max(2.5, size() * 0.012);
  const knob = (p, kind, dir, col) => {
    const m = new THREE.Mesh(new THREE.SphereGeometry(hs * (sizeDrag?.kind === kind && sizeDrag.dir.equals(dir) ? 1.25 : 1), 16, 12), new THREE.MeshBasicMaterial({ color: col, depthTest: false, transparent: true, opacity: 0.95 }));
    m.position.copy(p); m.renderOrder = 6; m.userData.sizer = { kind, dir }; g.add(m);
  };
  for (const sx of [-1, 1]) for (const sy of [-1, 1]) for (const sz_ of [0, 1]) knob(P(sx * hx, sy * hy, sz_ * hz), "c", new V3(sx, sy, sz_), "#f0c060");
  knob(P(0, -hy, -baseH()), "b", new V3(0, -1, -1), "#8cc8ff");
  if (!$("#sizeLock").checked) {
    knob(P(hx, 0, hz / 2), "x", new V3(1, 0, 0), "#ffffff");
    knob(P(0, hy, hz / 2), "y", new V3(0, 1, 0), "#ffffff");
    knob(P(0, 0, hz), "z", new V3(0, 0, 1), "#ffffff");
  }
}
function sizerAt(e) {
  if (!groups.sizer.visible) return null;
  setRay(e);
  const hit = ray.intersectObjects(groups.sizer.children.filter((o) => o.userData.sizer), false)[0];
  return hit ? hit.object.userData.sizer : null;
}
function sizerStart(e, h) {
  const { o, sz } = sizerBase();
  if (h.kind === "b") { // the base dot: straight down from the front of the base
    sizeDrag = { ...h, from: o.clone().add(new V3(0, -sz[1] / 2, 0)), u: new V3(0, 0, -1), h0: baseH(), f: [1, 1, 1], sz };
    orbit.enabled = false; canvas.setPointerCapture(e.pointerId); canvas.style.cursor = "grabbing"; mark(null);
    return;
  }
  // drag along the line from the anchor through the dot
  const at = h.kind === "c" ? new V3(h.dir.x * sz[0] / 2, h.dir.y * sz[1] / 2, h.dir.z * sz[2])
    : h.kind === "z" ? new V3(0, 0, sz[2]) : new V3(h.dir.x * sz[0] / 2, h.dir.y * sz[1] / 2, 0);
  const from = h.kind === "c" ? o.clone() : o.clone().add(new V3(0, 0, h.kind === "z" ? 0 : sz[2] / 2));
  sizeDrag = { ...h, from, u: at.clone().normalize(), len: at.length(), sz, f: [1, 1, 1] };
  orbit.enabled = false; canvas.setPointerCapture(e.pointerId); canvas.style.cursor = "grabbing";
  mark(null);
}
function sizerMove(e) {
  const D = sizeDrag; setRay(e);
  if (D.kind === "b") {
    const t = lineParam(D.from, D.u); if (t == null) return;
    setBaseH(clamp(Math.round(t), 0, 80), true);
    drawSizer();
    return;
  }
  const t = lineParam(D.from, D.u); if (t == null || !(t > 0)) return;
  let k = t / D.len;
  if (shiftDown) k = Math.round(k * 20) / 20; // 5% steps
  k = clamp(k, 0.2, 5);
  if (D.kind === "c") {
    // round so the biggest side lands on a half millimetre
    const big = Math.max(...D.sz); k = Math.round(k * big * 2) / (big * 2);
    D.f = [k, k, k];
  } else {
    const i = { x: 0, y: 1, z: 2 }[D.kind]; k = Math.round(k * D.sz[i] * 2) / (D.sz[i] * 2);
    D.f = [1, 1, 1]; D.f[i] = k;
  }
  const { o } = sizerBase();
  groups.latex.scale.set(...D.f);
  groups.latex.position.set(o.x * (1 - D.f[0]), o.y * (1 - D.f[1]), o.z * (1 - D.f[2]));
  sizeIds.forEach((id, j) => { $("#" + id).value = (D.sz[j] * D.f[j]).toFixed(1); });
  $("#sizePct").value = D.kind === "c" ? +(D.f[0] * 100).toFixed(2) : "";
  sizeF = D.kind === "c" ? D.f[0] : null;
  sizeDirty(true);
  drawSizer();
}
function sizerReset() { groups.latex.scale.set(1, 1, 1); groups.latex.position.set(0, 0, 0); }
function sizerCancel() {
  if (sizeDrag && sizeDrag.kind === "b") { const h0 = sizeDrag.h0; sizeDrag = null; orbit.enabled = true; canvas.style.cursor = ""; setBaseH(h0); drawSizer(); return; }
  sizeDrag = null; sizerReset(); orbit.enabled = true; canvas.style.cursor = ""; fillSize(); drawSizer();
}
function sizerEnd(e) {
  const D = sizeDrag; sizeDrag = null;
  orbit.enabled = true; canvas.releasePointerCapture?.(e.pointerId); canvas.style.cursor = "";
  if (D.kind === "b") { setBaseH(baseH()); drawSizer(); return; }
  if (D.f.every((x) => Math.abs(x - 1) < 1e-4)) { sizerReset(); fillSize(); drawSizer(); return; }
  // the same resize as typing the size and pressing Apply
  if (D.kind !== "c") $("#sizeLock").checked = false;
  $("#sizeApply").click();
}

// ------------------------------------------------------------ keep box
// A box round the scan with a green dot on each side, and rings to turn it.
// Drag the dots so it holds just the latex mold (the bottom just above the
// bench or table it was scanned on); drag a ring to turn or tilt the box to
// match the bench. What's outside shows in red. Keep what's in the box cuts
// the rest away in the engine and closes the cut flat; a tilted box's bottom
// ends up level. Ctrl+Z puts it back.
var KEEP = { on: false, c: null, h: null, q: null, drag: null, ghost: null }; // var: handlers can run before this line
groups.keep = new THREE.Group(); scene.add(groups.keep);
renderer.localClippingEnabled = true;
var keepPivot = new THREE.Object3D(); scene.add(keepPivot);
var keepRot = new TransformControls(camera, canvas);
keepRot.setMode("rotate"); keepRot.setSpace("local"); keepRot.setSize(0.9);
scene.add(keepRot.getHelper ? keepRot.getHelper() : keepRot);
keepRot.addEventListener("dragging-changed", (e) => { orbit.enabled = !e.value; if (!e.value) keepDraw(); });
keepRot.addEventListener("mouseDown", () => keepRot.setRotationSnap(shiftDown ? THREE.MathUtils.degToRad(15) : null));
keepRot.addEventListener("objectChange", () => { if (KEEP.on) { KEEP.q.copy(keepPivot.quaternion); keepDraw(); } });
function keepAxis(i) { return new V3(i === 0 ? 1 : 0, i === 1 ? 1 : 0, i === 2 ? 1 : 0).applyQuaternion(KEEP.q); }
function keepToggle() { if (KEEP.on) keepOff(); else keepOnNow(); }
function keepOnNow() {
  if (!S.scan || !latexMesh || S.step !== "cut") return toast("Load a scan first.");
  if (busyNow()) return;
  if (curTab() !== "scan") showTab("scan");
  if (insViewOn()) setInsView(false);
  const box = new THREE.Box3().setFromBufferAttribute(latexMesh.geometry.attributes.position);
  const pad = Math.max(1, size() * 0.01);
  box.expandByScalar(pad);
  KEEP.c = box.getCenter(new V3()); KEEP.h = box.getSize(new V3()).multiplyScalar(0.5); KEEP.q = new THREE.Quaternion();
  KEEP.on = true; KEEP.drag = null;
  detachHandle();
  $("#keepBox").hidden = false;
  $("#keepBox").scrollIntoView({ block: "nearest" });
  $$("[data-keepbox]").forEach((b) => { b.classList.add("on"); b.setAttribute("aria-pressed", "true"); });
  KEEP.ghost = new THREE.Mesh(latexMesh.geometry, new THREE.MeshBasicMaterial({ color: "#e05a4a", transparent: true, opacity: 0.28, depthWrite: false, side: THREE.DoubleSide }));
  KEEP.ghost.renderOrder = 3;
  groups.keep.add(KEEP.ghost);
  keepRot.attach(keepPivot);
  drawSizer(); keepDraw();
  viewFrom("front");
}
function keepOff() {
  if (!KEEP?.on) return;
  KEEP.on = false; KEEP.drag = null; KEEP.ghost = null;
  keepRot.detach();
  groups.keep.clear();
  if (latexMesh) { latexMesh.material.clippingPlanes = null; latexMesh.material.needsUpdate = true; }
  $("#keepBox").hidden = true;
  $$("[data-keepbox]").forEach((b) => { b.classList.remove("on"); b.setAttribute("aria-pressed", "false"); });
  orbit.enabled = true; canvas.style.cursor = "";
  drawSizer();
  if (S.T) refresh({ keepHandle: true }); // the open cut's handle comes back
}
const KEEP_SIDES = [[0, -1], [0, 1], [1, -1], [1, 1], [2, -1], [2, 1]];
function keepFace(i, sgn) { return KEEP.c.clone().addScaledVector(keepAxis(i), sgn * KEEP.h.getComponent(i)); }
function keepDraw() {
  const g = groups.keep;
  for (const o of g.children.filter((x) => x !== KEEP.ghost)) { g.remove(o); o.geometry?.dispose(); }
  if (!KEEP?.on) return;
  const { c, h, q } = KEEP;
  keepPivot.position.copy(c); if (!keepRot.dragging) keepPivot.quaternion.copy(q);
  const box = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(2 * h.x, 2 * h.y, 2 * h.z)), new THREE.LineBasicMaterial({ color: "#6fe08a", transparent: true, opacity: 0.9, depthTest: false }));
  box.position.copy(c); box.quaternion.copy(q); box.renderOrder = 7; g.add(box);
  // a faint sheet where the bottom cuts, to line up with the bench top
  const sheet = new THREE.Mesh(new THREE.PlaneGeometry(2 * h.x, 2 * h.y), new THREE.MeshBasicMaterial({ color: "#6fe08a", transparent: true, opacity: 0.14, depthWrite: false, side: THREE.DoubleSide }));
  sheet.position.copy(keepFace(2, -1)); sheet.quaternion.copy(q); sheet.renderOrder = 4; g.add(sheet);
  const hs = Math.max(2.5, size() * 0.014);
  for (const [i, sgn] of KEEP_SIDES) {
    const hot = KEEP.drag && KEEP.drag.i === i && KEEP.drag.sgn === sgn;
    const m = new THREE.Mesh(new THREE.SphereGeometry(hs * (hot ? 1.3 : 1), 16, 12), new THREE.MeshBasicMaterial({ color: i === 2 && sgn < 0 ? "#b6ffc6" : "#6fe08a", depthTest: false, transparent: true, opacity: 0.95 }));
    m.position.copy(keepFace(i, sgn)); m.renderOrder = 8; m.userData.keep = { i, sgn }; g.add(m);
  }
  // the model shows only inside the box; the red copy shows what goes
  const pl = [];
  for (const [i, sgn] of KEEP_SIDES) { const n = keepAxis(i).multiplyScalar(-sgn); pl.push(new THREE.Plane().setFromNormalAndCoplanarPoint(n, keepFace(i, sgn))); }
  if (latexMesh) { latexMesh.material.clippingPlanes = pl; latexMesh.material.needsUpdate = true; }
  const bi = $("#keepBottom");
  if (document.activeElement !== bi) bi.value = keepFace(2, -1).z.toFixed(1);
  $("#keepSquare").disabled = q.angleTo(new THREE.Quaternion()) < 1e-4;
}
function keepAt(e) {
  if (!KEEP?.on || !groups.keep.children.length || keepRot.dragging) return null;
  setRay(e);
  const hit = ray.intersectObjects(groups.keep.children.filter((o) => o.userData.keep), false)[0];
  return hit ? hit.object.userData.keep : null;
}
function keepStart(e, h) {
  // the dot slides along its side's axis; the side across from it stays put
  const u = keepAxis(h.i).multiplyScalar(h.sgn), other = keepFace(h.i, -h.sgn);
  KEEP.drag = { ...h, u, other, len0: 2 * KEEP.h.getComponent(h.i), was: [KEEP.c.clone(), KEEP.h.clone()] };
  orbit.enabled = false; canvas.setPointerCapture(e.pointerId); canvas.style.cursor = "grabbing";
  keepDraw();
}
function keepSetLen(D, len) {
  len = Math.max(Math.max(1, size() * 0.02), Math.round(len * 2) / 2);
  KEEP.h.setComponent(D.i, len / 2);
  KEEP.c.copy(D.other).addScaledVector(D.u, len / 2);
}
function keepMove(e) {
  const D = KEEP.drag; setRay(e);
  const t = lineParam(D.other, D.u); if (t == null) return;
  keepSetLen(D, t);
  keepDraw();
}
function keepEnd(e) {
  KEEP.drag = null; orbit.enabled = true; canvas.releasePointerCapture?.(e.pointerId); canvas.style.cursor = "";
  keepDraw();
}
function keepDragCancel() {
  const D = KEEP.drag; if (!D) return;
  [KEEP.c, KEEP.h] = D.was; KEEP.drag = null; orbit.enabled = true; canvas.style.cursor = "";
  keepDraw();
}
$$("[data-keepbox]").forEach((b) => b.onclick = keepToggle);
$("#keepCancel").onclick = keepOff;
$("#keepSquare").onclick = () => {
  if (!KEEP.on) return;
  // square to the axes again, round the same middle, big enough to hold the turned box
  const corners = [];
  for (const x of [-1, 1]) for (const y of [-1, 1]) for (const z of [-1, 1]) corners.push(new V3(x * KEEP.h.x, y * KEEP.h.y, z * KEEP.h.z).applyQuaternion(KEEP.q).add(KEEP.c));
  const b = new THREE.Box3().setFromPoints(corners);
  KEEP.c = b.getCenter(new V3()); KEEP.h = b.getSize(new V3()).multiplyScalar(0.5); KEEP.q = new THREE.Quaternion();
  keepDraw();
};
$("#keepBottom").addEventListener("change", () => {
  const v = parseFloat($("#keepBottom").value); if (!KEEP.on || !isFinite(v)) return;
  // move the bottom along the box's own up, by how far its middle is from the height typed
  const D = { i: 2, u: keepAxis(2).multiplyScalar(-1), other: keepFace(2, 1) };
  const up = keepAxis(2).z || 1;
  keepSetLen(D, 2 * KEEP.h.z - (v - keepFace(2, -1).z) / up);
  keepDraw();
});
$("#keepGo").onclick = () => {
  if (!KEEP.on) return;
  const r2 = (x) => Math.round(x * 1000) / 1000;
  const F = new THREE.Matrix4().compose(KEEP.c, KEEP.q, new V3(1, 1, 1)).transpose().toArray(); // transposed: rows, for the engine
  const frame = [0, 1, 2, 3].map((r) => F.slice(r * 4, r * 4 + 4).map((x) => Math.round(x * 1e6) / 1e6));
  const value = { min: KEEP.h.toArray().map((x) => r2(-x)), max: KEEP.h.toArray().map(r2), frame };
  withBusy("Keeping the box contents", async () => {
    const info = await api("/api/prep", { op: "keep_box", value });
    keepOff();
    await showScan(info, false); viewFrom("fit");
    toast(`${info.clean_note || "Kept the box contents."}${info.watertight ? "" : " It still has a few holes: press Repair mesh."} Ctrl+Z puts it back.`, true);
  });
};

// ------------------------------------------------------------ a base on the model
// A base under the model itself (not the shell): its bottom outline carried
// straight down, or a flat slab round the whole footprint. You see it in blue
// while you set the height, then Add base puts it on the model for good.
function baseH() { return +$("#baseH").value || 0; }
function baseShape() { return $("#baseShape .on")?.dataset.bshape || "outline"; }
let baseT = null, baseShown = 0; // the height the preview was made at
let reachSet = false; // false: Reach up follows what the engine works out for this model
function baseLabels() {
  $("#baseHv").textContent = baseH() ? `${baseH()} mm` : "off";
  $("#baseFv").textContent = `${$("#baseF").value}°`;
  $("#baseMv").textContent = `${$("#baseM").value} mm`;
  $("#baseRv").textContent = `${$("#baseR").value} mm`;
  $("#baseRv").title = reachSet ? "" : "Set for you so the base meets the whole underside";
  if (!baseH()) $("#baseNote").hidden = true;
  $("#baseMRow").hidden = baseShape() !== "slab";
  $("#baseWRow").hidden = baseShape() === "slab";
  $("#baseWv").textContent = `${$("#baseW").value} mm`;
  $("#baseAdd").disabled = !baseH();
  $("#baseAdd").textContent = baseH() ? `Add ${baseH()} mm base` : "Add base";
}
function baseStretch() { // while dragging: stretch the last preview to the new height
  const h = baseH(), g = groups.base, z0 = S.scan ? S.scan.center[2] - (S.scan.size || S.scan.dims)[2] / 2 : 0;
  const k = baseShown > 0 ? Math.max(h, 0.01) / baseShown : 1;
  g.scale.set(1, 1, k); g.position.set(0, 0, z0 * (1 - k));
}
function setBaseH(h, live) {
  $("#baseH").value = h; baseLabels();
  if (!h) { groups.base.clear(); baseShown = 0; return; }
  baseStretch();
  clearTimeout(baseT); baseT = setTimeout(updateBase, live ? 450 : 0);
}
async function updateBase() {
  if (!S.scan || !baseH()) { groups.base.clear(); baseShown = 0; return; }
  if (sizeDrag && sizeDrag.kind === "b") { clearTimeout(baseT); baseT = setTimeout(updateBase, 300); return; }
  const v = { height: baseH(), flare: +$("#baseF").value, shape: baseShape(), margin: +$("#baseM").value, reach: reachSet ? +$("#baseR").value : "auto", widen: +$("#baseW").value };
  try {
    const r = await api("/api/base", v);
    if (!r.url || !baseH()) return;
    if (r.auto) {
      $("#baseR").value = r.reach; baseLabels();
      $("#baseNote").hidden = !(r.reach > 0);
      if (r.reach > 0) $("#baseNote").textContent = `Only part of the model touches the floor, so Reach up is set to ${r.reach} mm to meet the rest of the underside. Move it to change that.`;
      return finishBase(r, v);
    }
    const low = r.cover != null && r.cover < 0.45;
    $("#baseNote").hidden = !low;
    if (low) $("#baseNote").textContent = `Only part of the model reaches the floor${v.reach ? ` at ${v.reach} mm` : ""}, so the base meets about ${Math.round(r.cover * 100)}% of its underside. Raise Reach up until the blue meets the rest${v.shape === "slab" ? "" : ", or try Flat slab"}.`;
    const g = await loadSTL(r.url);
    groups.base.clear(); groups.base.scale.set(1, 1, 1); groups.base.position.set(0, 0, 0);
    groups.base.add(new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: "#8cc8ff", transparent: true, opacity: 0.5, roughness: 0.8, side: THREE.DoubleSide })));
    baseShown = v.height;
    baseStretch(); // in case it moved on while the preview was made
  } catch (e) { if (!/Still working/.test(e.message)) toast(e.message); else { clearTimeout(baseT); baseT = setTimeout(updateBase, 600); } }
}
async function finishBase(r, v) {
  try {
    const g = await loadSTL(r.url);
    groups.base.clear(); groups.base.scale.set(1, 1, 1); groups.base.position.set(0, 0, 0);
    groups.base.add(new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: "#8cc8ff", transparent: true, opacity: 0.5, roughness: 0.8, side: THREE.DoubleSide })));
    baseShown = v.height;
    baseStretch();
  } catch (e) { if (!/Still working/.test(e.message)) toast(e.message); else { clearTimeout(baseT); baseT = setTimeout(updateBase, 600); } }
}
function baseReset() { $("#baseH").value = 0; $("#baseR").value = 0; reachSet = false; $("#baseNote").hidden = true; groups.base.clear(); baseShown = 0; baseLabels(); }
$("#baseH").addEventListener("input", () => { setBaseH(baseH(), true); drawSizer(); });
$("#baseR").addEventListener("input", () => { reachSet = true; $("#baseNote").hidden = true; });
["baseF", "baseM", "baseR", "baseW"].forEach((id) => $("#" + id).addEventListener("input", () => { baseLabels(); clearTimeout(baseT); baseT = setTimeout(updateBase, 350); }));
$$("#baseShape [data-bshape]").forEach((b) => b.onclick = () => {
  $$("#baseShape [data-bshape]").forEach((x) => x.classList.toggle("on", x === b));
  baseLabels(); clearTimeout(baseT); baseT = setTimeout(updateBase, 50);
});
// ---- pour spout: placed by clicking the model, previewed here, joined on by the engine
var SPOUT = { picking: false, at: null, normal: null }; // var: drawSizer may run before this line
function spoutDir() {
  const up = $("#spoutDir .on")?.dataset.dir !== "normal";
  return up || !SPOUT.normal ? new V3(0, 0, 1) : SPOUT.normal.clone().normalize();
}
function drawSpout() {
  const g = groups.spout; g.clear();
  g.visible = !!(S.scan && curTab() === "scan" && S.step === "cut");
  groups.air.visible = g.visible;
  $("#spoutAdd").disabled = !SPOUT.at;
  if (!SPOUT.at || !g.visible) return;
  const d = Math.max(3, +$("#spoutD").value || 20), h = Math.max(2, +$("#spoutH").value || 30), sink = Math.max(d, 5);
  const dir = spoutDir();
  const m = new THREE.Mesh(new THREE.CylinderGeometry(d / 2, d / 2, h + sink, 40), new THREE.MeshStandardMaterial({ color: "#7fd89a", transparent: true, opacity: 0.75, roughness: 0.6 }));
  m.quaternion.setFromUnitVectors(new V3(0, 1, 0), dir);
  m.position.copy(SPOUT.at.clone().add(dir.clone().multiplyScalar((h - sink) / 2)));
  g.add(m);
  $("#spoutAdd").textContent = `Add ${d} mm spout`;
}
function spoutReset() { SPOUT.at = null; SPOUT.normal = null; SPOUT.picking = false; $("#spoutPick").classList.remove("on"); $("#spoutPick").textContent = "Place on model"; drawSpout(); }
canvas.addEventListener("pointerdown", (e) => {
  if (!SPOUT.picking || !latexMesh || e.button !== 0) return;
  setRay(e);
  const hit = ray.intersectObject(latexMesh, false)[0];
  if (!hit) return;
  e.stopImmediatePropagation(); e.preventDefault();
  SPOUT.at = hit.point.clone();
  SPOUT.normal = hit.face ? hit.face.normal.clone().transformDirection(latexMesh.matrixWorld) : null;
  SPOUT.picking = false; $("#spoutPick").classList.remove("on"); $("#spoutPick").textContent = "Place on model";
  drawSpout();
}, true);
$("#spoutPick").onclick = () => {
  SPOUT.picking = !SPOUT.picking;
  $("#spoutPick").classList.toggle("on", SPOUT.picking);
  $("#spoutPick").textContent = SPOUT.picking ? "Click the model…" : "Place on model";
};
$("#spoutTop").onclick = () => {
  if (!latexMesh) return;
  const pos = latexMesh.geometry.attributes.position; let best = -Infinity, at = null;
  for (let i = 0; i < pos.count; i++) { const z = pos.getZ(i); if (z > best) { best = z; at = i; } }
  // the top point, then straight down onto the surface there (a hair inside)
  SPOUT.at = new V3(pos.getX(at), pos.getY(at), best - 0.3); SPOUT.normal = new V3(0, 0, 1);
  drawSpout();
};
$$("#spoutDir button").forEach((b) => b.onclick = () => { $$("#spoutDir button").forEach((x) => x.classList.toggle("on", x === b)); drawSpout(); });
["spoutD", "spoutH"].forEach((id) => $("#" + id).addEventListener("input", drawSpout));
// and back: the hand-placed spout's size is the Pour spout diameter and height below
[["spoutD", "pour_d_mm"], ["spoutH", "pour_h_mm"]].forEach(([a, b]) => $("#" + a).addEventListener("change", () => {
  const from = $("#" + a), to = $("#" + b);
  to.value = from.value;
  to.dispatchEvent(new Event("change"));
  from.value = S.settings[b]; // a size it can't be was refused: both go back
  drawSpout();
}));
$("#spoutAdd").onclick = () => {
  if (!SPOUT.at) return;
  const d = +$("#spoutD").value, h = +$("#spoutH").value, dir = spoutDir();
  if (!(d >= 3 && d <= 100 && h >= 2 && h <= 200)) { toast("Spout diameter must be from 3 to 100 mm and height from 2 to 200 mm."); return; }
  withBusy("Adding the spout", async () => {
    const info = await api("/api/prep", { op: "add_spout", value: { point: SPOUT.at.toArray(), dir: dir.toArray(), d, h } });
    spoutReset(); await showScan(info, true); drawSizer();
    toast(`Added a ${d} mm spout, ${h} mm tall. The shell will be left open where it comes out. Reset scan takes it off.`, true);
  });
};

// ---- air vents and pour spouts: where air gets stuck, and spouts suggested to let it out
var AIR = { sug: [], on: [], spouts: [], r: null }; // var: drawSizer may run before this line
function airReset() { AIR.sug = []; AIR.on = []; AIR.spouts = []; AIR.r = null; groups.air.clear(); renderAir(); }
// what's wrong with a spout, in words (empty when it's fine)
function spoutTrouble(c, kind) {
  const out = [];
  if (c.up <= 0.05) out.push(`points ${c.up < -0.05 ? "down" : "sideways"} in the pour, so air cannot get out through it`);
  else if (!c.rises) out.push(kind === "pour" ? "does not reach above the rest of the pour"
    : `is short of the pour line, so concrete comes out of it before the mold is full: plug it when it shows${c.need_h != null ? `, or make it ${Math.ceil(c.need_h)} mm to rise above the pour line` : ""}`);
  if (c.blocked) out.push("runs into the model, so move it or turn it");
  return out;
}
function renderAir() {
  const r = AIR.r;
  if (!r) { $("#airList").innerHTML = ""; $("#airAdd").hidden = true; return; }
  const cm3 = (v) => v >= 1000 ? `${f1(v / 1000)} cm³` : `${v} mm³`;
  const lines = [];
  lines.push(r.pockets.length ? `<div>${r.pockets.length} air ${r.pockets.length === 1 ? "pocket" : "pockets"}, about ${cm3(r.air_mm3)} in all (red on the model).</div>`
    : "<div class=\"ok\">No air gets stuck: every pocket has a way out.</div>");
  if (r.pour_from === "base") lines.push(`<div class="muted">Pouring through the base: ${f1(r.open_area_mm2 / 100)} cm² open where it meets the floor.</div>`);
  r.spouts.forEach((c, k) => {
    const t = spoutTrouble(c, c.kind);
    lines.push(`<div>${c.kind === "vent" ? "Vent" : "Spout"} ${k + 1} on the model (${c.d} mm): ${t.length ? `<span class="bad">${t.join("; ")}</span>` : "<span class=\"ok\">fine</span>"}</div>`);
  });
  AIR.sug.forEach((x, k) => {
    const t = spoutTrouble(x.check, x.kind);
    lines.push(`<label class="check"><input type="checkbox" data-air="${k}"${AIR.on[k] ? " checked" : ""}> ${x.kind === "pour" ? "Pour spout" : "Vent"} ${x.d} mm × ${Math.round(x.h)} mm: ${x.why}${t.length ? ` <span class="bad">(${t.join("; ")})</span>` : ""}</label>`);
  });
  $("#airList").innerHTML = lines.join("");
  const n = AIR.on.filter(Boolean).length;
  $("#airAdd").hidden = !AIR.sug.length;
  $("#airAdd").disabled = !n;
  $("#airAdd").textContent = n === 1 ? "Add 1 spout" : `Add ${n} spouts`;
}
function drawAir() {
  // the suggested spouts as see-through ghosts: orange vents, green pour spouts; dim when unticked
  groups.air.children.filter((m) => m.userData.ghost).forEach((m) => { m.geometry.dispose(); m.material.dispose(); groups.air.remove(m); });
  AIR.sug.forEach((x, k) => {
    const dir = new V3(...x.dir).normalize(), sink = Math.max(x.d, 5);
    const m = new THREE.Mesh(new THREE.CylinderGeometry(x.d / 2, x.d / 2, x.h + sink, 32),
      new THREE.MeshStandardMaterial({ color: x.kind === "pour" ? "#7fd89a" : "#f0a040", transparent: true, opacity: AIR.on[k] ? 0.8 : 0.25, roughness: 0.6, depthWrite: false }));
    m.quaternion.setFromUnitVectors(new V3(0, 1, 0), dir);
    m.position.copy(new V3(...x.point).add(dir.clone().multiplyScalar((x.h - sink) / 2)));
    m.userData.ghost = true; m.renderOrder = 3;
    groups.air.add(m);
  });
}
async function findAir() {
  const r = await api("/api/pour_check", { settings: S.settings });
  AIR.r = r; AIR.sug = r.suggested; AIR.on = r.suggested.map(() => true);
  groups.air.children.forEach((m) => { m.geometry.dispose(); m.material.dispose(); });
  groups.air.clear();
  if (r.air_url) {
    const g = await loadSTL(r.air_url);
    const m = new THREE.Mesh(g, new THREE.MeshBasicMaterial({ color: "#e0453a", transparent: true, opacity: 0.85, side: THREE.DoubleSide,
      polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2, depthWrite: false }));
    m.renderOrder = 2; groups.air.add(m);
  }
  drawAir(); renderAir(); drawSpout();
  return r;
}
$("#airFind").onclick = () => withBusy("Finding where air gets stuck", async () => {
  const r = await findAir();
  const nv = r.suggested.filter((x) => x.kind === "vent").length, np = r.suggested.length - nv;
  toast(r.pockets.length || np ? `${r.pockets.length} air ${r.pockets.length === 1 ? "pocket" : "pockets"} (red).${nv ? ` ${nv} ${nv === 1 ? "vent" : "vents"} suggested.` : ""}${np ? " A pour spout is suggested too." : ""} Untick any you do not want, then Add spouts.`
    : "No air gets stuck and the way in is fine: no spouts needed.", true);
});
$("#airList").addEventListener("change", (e) => {
  const k = e.target.dataset.air; if (k == null) return;
  AIR.on[+k] = e.target.checked; drawAir(); renderAir();
});
$("#airAdd").onclick = () => {
  const pick = AIR.sug.filter((x, k) => AIR.on[k]);
  if (!pick.length) return;
  withBusy("Adding the spouts", async () => {
    const info = await api("/api/prep", { op: "add_spouts", value: { spouts: pick.map((x) => ({ point: x.point, dir: x.dir, d: x.d, h: x.h, kind: x.kind })) } });
    await showScan(info, true); drawSizer();
    const r = await findAir(); // check again with them on
    const left = r.pockets.length;
    toast(`Added ${pick.length} ${pick.length === 1 ? "spout" : "spouts"}. The shell will be left open where each comes out.${left ? ` ${left} small ${left === 1 ? "pocket is" : "pockets are"} still red.` : " No air gets stuck now."} Reset scan takes them off.`, true);
  });
};

// ---- seam cards: placed by clicking (or suggested), made and shown by the engine
var SEAM = { picking: false, cards: [] }; // var: drawSizer may run before this line
let seamT = null;
function renderSeam() {
  const z0 = S.scan ? S.scan.center[2] - (S.scan.size || S.scan.dims)[2] / 2 : 0, z1 = S.scan ? z0 + +(S.scan.size || S.scan.dims)[2] : 100;
  const slide = (k, c, a, name, most) => `<label class="slider">${name}<input type="range" data-a="${a}" min="${-most}" max="${most}" step="1" value="${c[a] || 0}"><span class="mono">${seamDeg(c[a])}</span></label>`;
  $("#seamCards").innerHTML = SEAM.cards.map((c, k) => {
    const lean = leans(c), long = Math.round((c.back || 0) + (c.ahead || 0));
    const row = lean ? `<span>Card ${k + 1} · length</span><input type="range" data-len min="10" max="${Math.max(long, Math.ceil(markSize()))}" step="1" value="${long}"><input type="number" data-len class="mono" step="1" min="1" value="${long}" title="Length of the card along the model (mm)">`
      : `<span>Card ${k + 1} · top</span><input type="range" min="${Math.ceil(z0 + 5)}" max="${Math.floor(z1)}" step="1" value="${Math.round(c.top)}"><input type="number" class="mono" step="1" value="${Math.round(c.top - z0)}" title="Height of the card's top above the bottom (mm)">`;
    return `<div class="web-card" data-k="${k}"><div class="split-cut" data-k="${k}">${row}<button type="button" class="btn sm" title="Remove this card">×</button></div>
      ${slide(k, c, "lean", "Lean", 90)}${lean ? slide(k, c, "turn", "Turn", 60) : ""}<ul class="adv-list seam-note" role="status"></ul></div>`;
  }).join("");
  seamNotes();
  $("#seamSave").disabled = $("#seamClear").disabled = !SEAM.cards.length;
  $("#seamSave").textContent = SEAM.cards.length > 1 ? `Save ${SEAM.cards.length} seam card STLs` : "Save seam card STL";
}
const seamDeg = (v) => `${v > 0 ? "+" : ""}${v || 0}°`;
const seamSpecs = () => SEAM.cards.map(cardSpec);
const seamKey = () => JSON.stringify([seamSpecs(), S.scan?.stl_url, ...["seam_w_mm", "seam_t_mm", "seam_gap_mm", "seam_rim_w_mm", "seam_rim_t_mm"].map((k) => S.settings?.[k])]);
// the cards whose flap the shell leaves room for: all that can be made, on an original with a planned skin.
// null while they are still being worked out
function flapSpecs() {
  if (!SEAM?.cards.length || !skinIs()) return [];
  return SEAM.info?.key === seamKey() ? seamSpecs().filter((_, k) => !SEAM.info.cards[k]?.error) : null;
}
// the check on what the mother mold catches on, for the pieces as they are: (what the engine says of a card, the card) to the pieces, from 0
function seamCatch() {
  const T = S.T, pieces = T?.pieces.map((P, i) => ({ pull: T.pull[i].toArray(), cells: P.cells.map((ci) => T.cells[ci].hs.map((h) => ({ n: h.n.toArray(), d: h.d }))) })) || [];
  return (q, c) => (!q.normal || !S.cuts.length || !(skinIs() || leans(c)) ? [] // round a finished skin an upright card has always gone in as it is
    : cardCatches(q, pieces, tol(), Math.max(2, skinIs() ? skinMM() : 0) + (q.thick || 0) / 2));
}
// What's wrong with each card, as {k, stop, text}: one that can't be made, or that the mother mold would catch on
function seamTrouble() {
  const info = SEAM.info?.key === seamKey() ? SEAM.info.cards : [], out = [], catches = seamCatch();
  info.forEach((q, k) => {
    if (q.error) { out.push({ k, stop: true, text: q.error }); return; }
    const on = catches(q, SEAM.cards[k]).map((i) => i + 1);
    if (on.length) out.push({ k, stop: false, text: `Mother mold ${on.length > 1 ? "pieces" : "piece"} ${on.join(" and ")} would catch on this card${skinIs() ? "'s flap" : ""} coming off. ${leans(SEAM.cards[k]) ? `Change Turn or Lean, or the ${on.length > 1 ? "pieces' arrows" : "piece's arrow"} or cut on the Cuts tab.` : "Place the card where a cut runs, or turn a cut on the Cuts tab to run along it."}` });
  });
  return out;
}
function seamNotes() {
  const bad = seamTrouble();
  $$("#seamCards .seam-note").forEach((el, k) => {
    const html = bad.filter((b) => b.k === k).map((b) => `<li class="${b.stop ? "stop" : "less"}"><span>${maskEsc(b.text)}</span></li>`).join("");
    if (el.innerHTML !== html) el.innerHTML = html;
    el.hidden = !html;
  });
  $("#seamFit").hidden = !SEAM.cards.length || skinIs();
}
// What was placed on the model and isn't part of it yet: seam cards, gap webs and the printer's cuts. They go
// along when the model is turned or sized. Untouched since, undo puts back exactly what was there
const placedNow = () => ({ seam: JSON.stringify(SEAM.cards), webs: JSON.stringify(WEB.webs.map(({ err, ...w }) => w)), split: JSON.stringify(SPLIT.cuts) });
function placedMove(M, was, then) {
  if (still(M)) return;
  const now = placedNow(), kept = (k) => (was && then && was[k] === now[k] ? JSON.parse(then[k]) : null);
  if (SEAM.cards.length || kept("seam")?.length) {
    SEAM.cards = kept("seam") || SEAM.cards.map((c) => moveCard(c, M));
    groups.seam.clear(); // it was drawn for the model as it stood
    setTimeout(() => { renderSeam(); updateSeam(); }, 0);
  }
  if (WEB.webs.length || kept("webs")?.length) {
    WEB.webs = kept("webs") || WEB.webs.map((w) => moveWeb(w, M));
    groups.web.clear();
    setTimeout(() => { renderWebs(); updateWebs(); }, 0);
  }
  if (SPLIT.cuts.length || kept("split")?.length) {
    SPLIT.cuts = kept("split") || moveSplit(SPLIT.cuts, M);
    SPLIT.parts = []; SPLIT.pins = null; SPLIT.saved = null; SPLIT.moved = true;
    setTimeout(() => { renderSplit(); splitChanged(); }, 0);
  }
}
function drawSeamVis() { groups.seam.visible = !!(S.scan && S.step === "cut" && $("#tSeam").checked && !insViewOn()); }
$("#tSeam").onchange = () => drawSeamVis();
function updateSeam() {
  clearTimeout(seamT);
  seamT = setTimeout(async () => {
    if (!SEAM.cards.length) { groups.seam.clear(); return; }
    try {
      const key = seamKey(), r = await api("/api/seam", { cards: seamSpecs() });
      SEAM.info = { key, cards: r.cards }; seamNotes();
      if (S.T && skinIs()) measureRoom(S.T);
      if (!r.url) { groups.seam.clear(); return; }
      const g = await loadSTL(r.url);
      groups.seam.clear();
      groups.seam.add(new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: "#a28cf0", transparent: true, opacity: 0.8, roughness: 0.6, side: THREE.DoubleSide })));
      drawSeamVis();
    } catch (e) { if (/Still working/.test(e.message)) updateSeam(); else toast(e.message); }
  }, 300);
}
function seamReset() { SEAM.cards = []; SEAM.picking = false; $("#seamPick").classList.remove("on"); $("#seamPick").textContent = "Place on model"; groups.seam.clear(); renderSeam(); }
canvas.addEventListener("pointerdown", (e) => {
  if (!SEAM.picking || !latexMesh || e.button !== 0) return;
  setRay(e);
  const hit = ray.intersectObject(latexMesh, false)[0];
  if (!hit || !hit.face) return;
  e.stopImmediatePropagation(); e.preventDefault();
  const n = hit.face.normal.clone().transformDirection(latexMesh.matrixWorld);
  let out = new V3(n.x, n.y, 0);
  if (out.length() < 0.2) { const c = S.scan.center; out = new V3(hit.point.x - c[0], hit.point.y - c[1], 0); }
  out.normalize();
  SEAM.cards.push({ point: hit.point.toArray(), out: out.toArray(), top: hit.point.z });
  SEAM.picking = false; $("#seamPick").classList.remove("on"); $("#seamPick").textContent = "Place on model";
  renderSeam(); updateSeam();
}, true);
$("#seamPick").onclick = () => {
  SEAM.picking = !SEAM.picking;
  $("#seamPick").classList.toggle("on", SEAM.picking);
  $("#seamPick").textContent = SEAM.picking ? "Click where its top goes…" : SEAM.cards.length ? "Add another card" : "Place on model";
};
// suggested cards, somewhere the mother mold comes off past them if there is such a place. Cards already there stay
function seamClear(main, own) {
  if (!skinIs() || !S.cuts.length || !S.T) return { main, own };
  const catches = seamCatch(), there = seamSpecs(), n = there.length;
  const ask = async (path, body) => {
    for (let k = 0; ; k++) {
      try { return await api(path, body); } catch (e) { if (!/^Still working/.test(e.message) || k > 60) throw e; await new Promise((ok) => setTimeout(ok, 500)); }
    }
  };
  const cuts = [...S.T.planes.values()].map((q) => ({ point: q.n.clone().multiplyScalar(q.d).toArray(), normal: q.n.toArray() }));
  return clearSpots({ main, own }, () => ask("/api/seam_suggest", { cuts }), catches,
    async (cards) => (await ask("/api/seam", { cards: [...there, ...cards] })).cards.slice(n).map((q, k) => !!q.error || catches(q, cards[k]).length > 0));
}
$("#seamSuggest").onclick = () => withBusy("Checking the skin", async () => {
  const r = await api("/api/seam_suggest", {});
  const { main, own } = await seamClear(r.needed ? { point: r.point, out: r.out, top: r.top } : null, (r.openings || []).filter((o) => o.card).map(limbCard)); // own: parts that need an opening of their own
  if (!r.needed && own.length) {
    SEAM.cards.push(...own); renderSeam(); updateSeam();
    toast(`The body does not need a seam card, but ${own.length > 1 ? `${own.length} parts standing clear of it do` : "a part standing clear of it does"}: the skin there has to stretch up to ${r.ratio}×.`, true); return;
  }
  if (!r.needed) { toast(`This one does not need a seam card: nothing above is much bigger round than the narrowest part below it (${r.ratio}×).`, true); return; }
  SEAM.cards.push(main, ...own);
  renderSeam(); updateSeam();
  toast(`The skin has to stretch ${r.body}× over a part bigger round than the narrowest part below it, so it needs a seam card. Put one up ${main.out[0] === r.out[0] && main.out[1] === r.out[1] ? "the plainest side" : "a plain side the mother mold comes off past"}, from the bottom to ${Math.round(r.top - (S.scan.center[2] - (S.scan.size || S.scan.dims)[2] / 2))} mm up. ${own.length > 1 ? `${own.length} parts standing clear of the body get cards of their own. ` : own.length ? "A part standing clear of the body gets a card of its own. " : ""}Move ${own.length ? "them" : "it"} if you like.`, true);
});
$("#seamCards").addEventListener("input", (e) => {
  const row = e.target.closest(".web-card"); if (!row) return;
  const c = SEAM.cards[+row.dataset.k], z0 = S.scan.center[2] - (S.scan.size || S.scan.dims)[2] / 2, a = e.target.dataset.a;
  const v = +e.target.value; if (!Number.isFinite(v)) return;
  if (a) {
    if (!c.along && c.back == null) Object.assign(c, { back: Math.round(Math.min(Math.max(10, c.top - z0), Math.max(30, markSize() * 0.25))), ahead: 0 }); // one placed by clicking starts to lean
    c[a] = v; e.target.nextElementSibling.textContent = seamDeg(v);
    updateSeam(); return;
  }
  const [rg, nm] = row.querySelectorAll(".split-cut input");
  if ("len" in e.target.dataset) { // the end where it joins stays; the far end moves
    if (v < 1) return;
    const more = v - (c.back + c.ahead), cut = Math.min(0, c.ahead + more);
    c.ahead = Math.max(0, c.ahead + more);
    if (cut < 0) { const s = cardSpec(c); c.point = c.point.map((x, i) => x + s.along[i] * cut); c.back = Math.max(1, c.back + cut); }
    if (e.target === rg) nm.value = v; else rg.value = v;
    updateSeam(); return;
  }
  c.top = e.target.type === "range" ? v : z0 + v;
  if (e.target === rg) nm.value = Math.round(c.top - z0); else rg.value = Math.round(c.top);
  updateSeam();
});
$("#seamCards").addEventListener("change", (e) => { if (e.target.dataset.a) { const k = e.target.closest(".web-card").dataset.k, a = e.target.dataset.a; renderSeam(); $(`#seamCards [data-k="${k}"] [data-a="${a}"]`)?.focus({ preventScroll: true }); } }); // an upright card and one that leans have different rows
$("#seamCards").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  SEAM.cards.splice(+b.closest(".split-cut").dataset.k, 1); renderSeam(); updateSeam();
});
$("#seamClear").onclick = () => seamReset();
$("#seamSave").onclick = () => withBusy("Making the seam cards", async () => {
  const r = await api("/api/seam_save", { cards: seamSpecs(), open: true });
  toast(`Saved ${r.files.map((f) => `${f.file} (${f.size[0]} × ${f.size[1]} mm)`).join(", ")} in the scan's folder, laid flat for printing. The folder is opening.`, true);
});
["seam_w_mm", "seam_t_mm", "seam_gap_mm", "seam_rim_w_mm", "seam_rim_t_mm"].forEach((id) => $("#" + id).addEventListener("change", () => setTimeout(updateSeam, 500)));

// ---- gap webs: thin sheets across see-through gaps, joined onto the model
var WEB = { picking: false, webs: [] }; // var: drawSizer may run before this line
let webT = null;
function renderWebs() {
  $("#webCards").innerHTML = WEB.webs.map((w, k) => `<div class="web-card" data-k="${k}">
    <div class="web-head"><span>Web ${k + 1}</span><span class="faint small">${w.err ? `<span class="bad">${w.err}</span>` : w.area ? `${w.area} cm²` : ""}</span><button type="button" class="x" title="Remove this web" aria-label="Remove web ${k + 1}">×</button></div>
    <label class="slider">Turn<input type="range" data-a="dAz" min="-45" max="45" step="1" value="${w.dAz}"><span class="mono">${w.dAz > 0 ? "+" : ""}${w.dAz}°</span></label>
    <label class="slider">Tilt<input type="range" data-a="dTilt" min="-45" max="45" step="1" value="${w.dTilt}"><span class="mono">${w.dTilt > 0 ? "+" : ""}${w.dTilt}°</span></label>
  </div>`).join("");
  $("#webAdd").disabled = $("#webClear").disabled = !WEB.webs.length;
  $("#webAdd").textContent = WEB.webs.length > 1 ? `Add ${WEB.webs.length} webs` : "Add web";
  $("#webSum").textContent = WEB.webs.length ? `${WEB.webs.length} placed` : "";
}
const webSpec = (w) => ({ point: w.point, az: w.az + w.dAz, tilt: Math.max(-Math.max(80, Math.abs(w.tilt)), Math.min(Math.max(80, Math.abs(w.tilt)), w.tilt + w.dTilt)) }); // steeper only for one that went over with the model
function drawWebVis() { groups.web.visible = !!(S.scan && curTab() === "scan" && S.step === "cut"); }
function updateWebs() {
  clearTimeout(webT);
  webT = setTimeout(async () => {
    if (!WEB.webs.length) { groups.web.clear(); return; }
    try {
      const r = await api("/api/web_preview", { webs: WEB.webs.map(webSpec) });
      r.webs.forEach((info, k) => { const w = WEB.webs[k]; if (!w) return; w.err = info.error || null; if (info.area) w.area = info.area; });
      renderWebs();
      groups.web.clear();
      if (r.url) {
        const g = await loadSTL(r.url);
        groups.web.add(new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: "#5fc7d9", transparent: true, opacity: 0.85, roughness: 0.6, side: THREE.DoubleSide })));
      }
      drawWebVis();
    } catch (e) { if (/Still working/.test(e.message)) updateWebs(); else toast(e.message); }
  }, 350);
}
function webReset() { WEB.webs = []; WEB.picking = false; $("#webPick").classList.remove("on"); $("#webPick").textContent = "Click a gap"; groups.web.clear(); renderWebs(); }
const addWeb = (r) => WEB.webs.push({ point: r.point, az: r.az, tilt: r.tilt, area: r.area, dAz: 0, dTilt: 0, err: null });
canvas.addEventListener("pointerdown", (e) => {
  if (!WEB.picking || !latexMesh || e.button !== 0) return;
  e.stopImmediatePropagation(); e.preventDefault();
  setRay(e);
  // the point along the click's line that passes nearest the middle of the model: the gap is there
  const c = new V3(...S.scan.center), o = ray.ray.origin.clone(), d = ray.ray.direction.clone().normalize();
  const p = o.clone().add(d.clone().multiplyScalar(c.clone().sub(o).dot(d)));
  WEB.picking = false; $("#webPick").classList.remove("on"); $("#webPick").textContent = "Click a gap";
  withBusy("Finding the best angle for the gap", async () => {
    addWeb(await api("/api/web_click", { point: p.toArray(), look: d.toArray() }));
    renderWebs(); updateWebs();
  });
}, true);
$("#webPick").onclick = () => {
  WEB.picking = !WEB.picking;
  $("#webPick").classList.toggle("on", WEB.picking);
  $("#webPick").textContent = WEB.picking ? "Click in the gap…" : "Click a gap";
};
$("#webFind").onclick = () => withBusy("Looking for gaps", async () => {
  const r = await api("/api/web_find", {});
  const fresh = r.webs.filter((w) => !WEB.webs.some((x) => new V3(...x.point).distanceTo(new V3(...w.point)) < 10));
  if (!fresh.length) { toast(r.webs.length ? "No other gaps found." : "No closed-in gaps found. If there is a gap you can see through, turn the model to look through it and use Click a gap.", true); return; }
  fresh.forEach(addWeb); renderWebs(); updateWebs();
  toast(`Found ${fresh.length} gap${fresh.length > 1 ? "s" : ""}, shown in blue. Turn or tilt any of them, remove the ones you do not want, then Add.`, true);
}, true);
$("#webCards").addEventListener("input", (e) => {
  const card = e.target.closest(".web-card"); if (!card || !e.target.dataset.a) return;
  const w = WEB.webs[+card.dataset.k]; w[e.target.dataset.a] = +e.target.value;
  e.target.nextElementSibling.textContent = `${w[e.target.dataset.a] > 0 ? "+" : ""}${w[e.target.dataset.a]}°`;
  updateWebs();
});
$("#webCards").addEventListener("click", (e) => {
  const b = e.target.closest(".x"); if (!b) return;
  WEB.webs.splice(+b.closest(".web-card").dataset.k, 1); renderWebs(); updateWebs();
});
$("#webClear").onclick = () => webReset();
$("#webAdd").onclick = () => {
  if (WEB.webs.some((w) => w.err)) { toast("One of the webs cannot be made at that angle. Turn it back, or remove it, then Add."); return; }
  const n = WEB.webs.length;
  withBusy(n > 1 ? `Joining ${n} gap webs onto the model` : "Joining the gap web onto the model", async () => {
    clearTimeout(webT); // no new preview; wait out one that's still running
    let info = null;
    for (let k = 0; ; k++) {
      try { info = await api("/api/prep", { op: "add_webs", value: { webs: WEB.webs.map(webSpec) } }); break; } catch (e) {
        if (!/Still working/.test(e.message) || k > 120) throw e;
        await new Promise((r) => setTimeout(r, 500));
      }
    }
    const again = ADV.r ? S.scan.name : null;
    webReset(); await showScan(info, true); drawSizer();
    ADV.again = again;
    toast(`Joined ${n > 1 ? n + " gap webs" : "the gap web"} onto the model. Ctrl+Z takes ${n > 1 ? "them" : "it"} off again.`, true);
  }, true);
};
$("#web_t_mm").addEventListener("change", () => setTimeout(updateWebs, 500));

$("#baseAdd").onclick = () => {
  const v = { height: baseH(), flare: +$("#baseF").value, shape: baseShape(), margin: +$("#baseM").value, reach: +$("#baseR").value, widen: +$("#baseW").value };
  if (!v.height) return;
  withBusy("Adding the base", async () => {
    const info = await api("/api/prep", { op: "add_base", value: v });
    baseReset(); await showScan(info, true); drawSizer();
    toast(`Added a ${v.height} mm base. The model is now ${fmtDims(S.scan.size)} mm. Save model STL keeps a copy; Reset scan takes the base off.`, true);
  });
};
$("#saveModel").onclick = () => withBusy(baseH() ? "Adding the base and saving" : "Saving the model", async () => {
  // a base still showing in blue goes on first, so the saved model has it
  let added = "";
  if (baseH()) {
    const v = { height: baseH(), flare: +$("#baseF").value, shape: baseShape(), margin: +$("#baseM").value, reach: +$("#baseR").value, widen: +$("#baseW").value };
    const info = await api("/api/prep", { op: "add_base", value: v });
    baseReset(); await showScan(info, true); drawSizer();
    added = `Added the ${v.height} mm base and saved`;
  }
  const r = await api("/api/save_model", { open: true });
  toast(`${added || "Saved"} ${r.file}. The folder is opening with it selected.`, true);
});
$("#showModel").onclick = () => api("/api/show_model", {}).catch((e) => toast(e.message));
baseLabels();

// ------------------------------------------------------------ what the model is
// A scan of the finished skin (the shell is carved to it), or the original with
// a skin still to be brushed on: then the engine works out the outside of that
// skin, and everything about the shell uses it (outMesh).
const SKIN_COL = "#7fb0dc", BRIDGE_COL = "#ff9d3b";
var skinLook = null; // var: the render loop runs before this line. { ghost, gaps }: the see-through skin over the original, and where it closes a gap
const skinIs = () => S.scan?.skin?.model === "original";
const skinMM = () => (skinIs() ? S.scan.skin.thickness_mm + S.scan.skin.clearance_mm : 0);
function skinClear() {
  dispose(groups.skin); groups.skin.clear(); skinLook = null;
  outMesh = latexMesh; outTri = latexTri; outBins = latexBins;
  edgesClear();
}
async function skinLoad() {
  skinClear(); skinFill();
  const k = S.scan.skin;
  if (!skinIs() || !k.url) return;
  const scan = S.scan, g = await loadSTL(k.url), b = k.bridge_url ? await loadSTL(k.bridge_url) : null;
  if (S.scan !== scan || S.scan.skin !== k) return; // another scan opened meanwhile
  g.setAttribute("color", new THREE.BufferAttribute(new Float32Array(g.attributes.position.count * 3), 3));
  outMesh = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.75, metalness: 0 }));
  outTri = prepTriangles(g.attributes.position.array, new Set(k.buried)); outBins = binFaces(outTri);
  const ghost = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: SKIN_COL, transparent: true, opacity: 0.34, roughness: 0.6, depthWrite: false }));
  ghost.renderOrder = 2;
  const gaps = b && new THREE.Mesh(b, new THREE.MeshStandardMaterial({ color: BRIDGE_COL, transparent: true, opacity: 0.85, roughness: 0.6, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 }));
  if (gaps) gaps.renderOrder = 3;
  skinLook = { ghost, gaps };
  groups.skin.add(outMesh, ghost); if (gaps) groups.skin.add(gaps);
}
// every frame, like the scene list: solid where the shell is the subject (Cuts, Insert, Settings, the built
// shell), see-through over the original on the Scan and Mold tabs, away while the model itself is worked on
function skinVis() {
  if (!latexMesh) return;
  const has = !!skinLook, tab = curTab();
  const work = insViewOn() || boxOn() || twoOn() || handOn() || KEEP?.on || groups.latex.scale.x !== 1 || groups.latex.scale.y !== 1 || groups.latex.scale.z !== 1 || splitApart?.children.length;
  const on = has && $("#tSkin").checked && !work && (S.step === "cut" ? tab !== "mask" : S.step === "done" && S.show === "latex");
  const solid = on && (S.step === "done" || !["scan", "mold"].includes(tab));
  latexMesh.layers.mask = solid ? 2 : 1; // out of the camera's sight, whatever else turns it on
  if (!has) return;
  groups.skin.visible = on;
  outMesh.visible = solid; skinLook.ghost.visible = !solid;
  if (skinLook.gaps) skinLook.gaps.visible = !solid;
}
function skinPlaces(k) { // where it closes a gap
  const list = k.bridges || [], most = 6;
  if (!list.length) return '<div class="ok">The skin closes no gaps.</div>';
  const row = (p, i) => `<button type="button" class="gap-row" data-bridge="${i}"><i class="sw" aria-hidden="true"></i><span>${p.hollow_mm3 != null ? `Hollow closed over, ${p.hollow_mm3 >= 1000 ? `${f1(p.hollow_mm3 / 1000)} cm³` : `${p.hollow_mm3} mm³`}` :
    `Gap up to ${p.gap_mm[1]} mm wide, ${p.size_mm} mm long`}</span><span class="mono faint">${Math.round(p.at[2])} mm up</span></button>`;
  return `<div class="row-label">The skin fills ${advPlural(list.length, "gap")}</div>${list.slice(0, most).map(row).join("")}` +
    (list.length > most ? `<div class="faint small">and ${list.length - most} smaller</div>` : "");
}
function skinFill() {
  const k = S.scan?.skin; if (!k) return;
  const orig = skinIs(), sum = $("#skinSum");
  $$("#skinModel button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.model === k.model)));
  $("#skinBody").hidden = !orig;
  sum.textContent = orig ? `original · ${k.thickness_mm} mm skin` : "finished skin";
  $("#tSkinRow").hidden = !orig;
  if (!orig) return;
  $("#skinMat").innerHTML = k.materials.map((m) => `<button type="button" data-mat="${m.id}" aria-pressed="${m.id === k.material}">${maskEsc(m.name.replace(/^Brushed (.)/, (_, c) => c.toUpperCase()))}</button>`).join("");
  $("#skin_t_mm").value = k.thickness_mm; $("#skin_c_mm").value = k.clearance_mm;
  $("#skinTotal").textContent = `${+(k.thickness_mm + k.clearance_mm).toFixed(2)} mm`;
  $("#skinGaps").innerHTML = k.error ? `<div class="bad">${maskEsc(k.error)}</div>` : skinPlaces(k);
}
function skinOpen() {
  const d = $('details[data-pnl="skin"]'); d.open = true;
  setTimeout(() => d.scrollIntoView({ block: "start" }), 60);
}
// change what the model is, or its skin; the cuts stay where they are
function skinSet(v) {
  const k = S.scan.skin;
  const want = { model: k.model, material: k.material, thickness_mm: k.thickness_mm, clearance_mm: k.clearance_mm ?? k.clearance_default, ...v };
  if (want.model === "original" && want.thickness_mm == null) {
    const m = k.materials.find((x) => x.id === k.suggest) || k.materials[0];
    want.material = m.id; want.thickness_mm = m.thickness_mm;
  }
  return withBusy(want.model === "original" ? "Working out the skin" : "Going back to the scan itself", async () => {
    let r;
    try { r = await api("/api/prep", { op: "skin", value: want }); } catch (e) { skinFill(); throw e; }
    const planes = new Map(S.cuts.map((c, i) => [c.id, S.T?.info[i]?.valid ? S.T.info[i].d : null]));
    S.scan.skin = r.skin; CAST = r.cast; castSeq++; showCast();
    await skinLoad(); spareDraw();
    pullCache = {};
    if (S.cuts.length) refit(planes);
    renderCuts(); refresh(); updatePour(); renderOutliner(); scanMarked();
    if (TWO.r) { TWO.want = true; setTimeout(twoOpen, 0); }
    if (HAND.r) { HAND.want = true; setTimeout(handOpen, 0); }
    if (ADV.r) advReset();
  });
}
$$("#skinModel button").forEach((b) => b.onclick = () => { if (S.scan && b.dataset.model !== S.scan.skin.model) skinSet({ model: b.dataset.model }); });
$("#skinMat").addEventListener("click", (e) => {
  const m = S.scan?.skin.materials.find((x) => x.id === e.target.closest("[data-mat]")?.dataset.mat);
  if (m && (m.id !== S.scan.skin.material || m.thickness_mm !== S.scan.skin.thickness_mm)) skinSet({ material: m.id, thickness_mm: m.thickness_mm });
});
[["skin_t_mm", "thickness_mm"], ["skin_c_mm", "clearance_mm"]].forEach(([id, key]) => $("#" + id).addEventListener("change", (e) => {
  const bad = badNumber(e.target);
  if (bad) { toast(bad); skinFill(); return; }
  if (+e.target.value !== S.scan.skin[key]) skinSet({ [key]: +e.target.value });
}));
$("#skinGaps").addEventListener("click", (e) => { // look at the gap
  const p = S.scan?.skin.bridges?.[+e.target.closest("[data-bridge]")?.dataset.bridge]; if (!p) return;
  const at = new V3(...p.at), way = at.clone().sub(center()); way.z = 0;
  if (way.lengthSq() < 4) way.copy(camera.position).sub(orbit.target).setZ(0);
  orbit.target.copy(at);
  camera.position.copy(at).addScaledVector(way.normalize().setZ(0.35).normalize(), Math.max(60, size() * 0.9)); orbit.update();
});
const skinBuilt = (res) => (res.skin ? `
    <dt>Built around</dt><dd>the original with a ${res.skin.thickness_mm} mm skin and ${res.skin.clearance_mm} mm clearance</dd>
    <dt>Check the fit</dt><dd>a brushed skin varies in thickness: try the test slice first</dd>` : "");

// ------------------------------------------------------------ mold advisor
// The engine measures the model and ranks the ways to mold it; this shows them.
var ADV = { opt: null, r: null, open: new Set(), seq: 0 }; // var: showScan may run before this line
const advUS = () => window.__units?.get() === "in";
const advKg = (v, us = advUS()) => kgText(v, us);
const advL = (v) => lText(v, advUS());
const advText = (t) => maskEsc(t).replace(/\{(kg|l):([\d.]+)\}/g, (m, u, v) => (u === "kg" ? advKg(+v) : advL(+v)));
const advPlural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const ADV_VERDICT = { suited: ["Suited", ""], possible: ["Possible", " warn"], unsuitable: ["Unsuitable", " bad"] };
const ADV_FACTS = {
  density_g_cc: ["Density", "g/cm³"], wet_density_g_cc: ["Density, wet", "g/cm³"], solids_pct: ["Solids", "%"], water_per_100: ["Water per 100 plaster", ""],
  hardness_shore_a: ["Hardness", "Shore A"], elongation_pct: ["Elongation", "%"], tear: ["Tear strength", ""], shrinkage_pct: ["Shrinkage", "%"],
  thickness_mm: ["Typical thickness", "mm"], coats: ["Coats", ""], cure: ["Cure", ""], softens_c: ["Softens at", "°C"], layer_mm: ["One layer", "mm"], glass_pct: ["Glass by weight", "%"], resin_g_cc: ["Resin density", "g/cm³"],
};
const ADV_SHORT = { latex: "latex", urethane_brush: "urethane", silicone_brush: "silicone", urethane_pour: "urethane", silicone_pour: "silicone", plaster_piece: "plaster" };
const ADV_LINKS = { box: "Mold box", two: "Skin in pieces", skin: "Planned skin", cuts: "Cuts", seam: "Seam card", webs: "Gap webs", vents: "Air vents" };
const advChip = (v) => `<span class="chip${ADV_VERDICT[v][1]}">${ADV_VERDICT[v][0]}</span>`;
function advSource(id, text) {
  const s = ADV.r.sources[id];
  return s ? `<a href="${maskEsc(s.url)}" target="_blank" rel="noopener" title="${maskEsc(`${s.maker}: ${s.title}. Read ${priceDay(s.read)} (${s.how}).`)}">${maskEsc(text || s.maker)}</a>` : "";
}
function advFacts(facts) {
  const used = [];
  const rows = Object.entries(facts).map(([k, f]) => {
    const [name, unit] = ADV_FACTS[k] || [k, ""];
    if (f.source && !used.includes(f.source)) used.push(f.source);
    const u = unit === "%" ? "%" : unit ? " " + unit : "", v = f.value;
    const text = v == null ? "unknown" : Array.isArray(v) ? (v[0] === v[1] ? `${v[0]}${u}` : `${v[0]}${unit === "mm" ? " mm" : ""} to ${v[1]}${u}`)
      : typeof v === "number" ? `${v}${u}` : /\d$/.test(v) ? v + u : v;
    return `<dt>${name}</dt><dd class="${v == null ? "faint" : ""}">${maskEsc(text)}${v != null && f.note ? ` <span class="faint">(${maskEsc(f.note)})</span>` : ""}</dd>`;
  });
  return `<dl class="kv">${rows.join("")}</dl>` + (used.length ? `<div class="adv-src">${used.map((id) => {
    const s = ADV.r.sources[id];
    return `<span>${advSource(id, `${s.maker}: ${s.title}`)}, read ${priceDay(s.read)} (${maskEsc(s.how)})</span>`;
  }).join("")}</div>` : "");
}
const advGroup = (key, head, body, extra = "") => `<details class="group${extra}" data-adv="${key}"${ADV.open.has(key) ? " open" : ""}><summary>${head}</summary><div class="group-body">${body}</div></details>`;
// ---- what a method costs and how long it takes, from the engine's estimate
const usd = (v, exact) => (v == null ? null : `$${v.toLocaleString("en-US", v % 1 && (exact || v < 10) ? { minimumFractionDigits: 2, maximumFractionDigits: 2 } : { maximumFractionDigits: 0 })}`);
const usdSpan = ([a, b]) => (usd(Math.min(a, b)) === usd(Math.max(a, b)) ? usd(a) : `${usd(Math.min(a, b))} to ${usd(Math.max(a, b))}`);
const estNone = '<span class="faint">Not available</span>';
const estCost = (c) => (c.used == null ? "Cost not available" : `Cost ${usd(c.used)} used, ${usd(c.buy)} to buy${c.complete ? ", without release agent or sealer" : ", incomplete"}`);
const estReady = (t, whole) => (t ? `Ready in ${t}${whole ? "" : ", incomplete"}` : "Time not available");
const priceDay = (d) => { const t = new Date(`${d}T12:00:00`); return isNaN(t) ? "date unknown" : t.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" }); };
const priceFrom = (r) => (r.own ? `Your price${r.read ? `, ${priceDay(r.read)}` : ""}` : `${/^https?:/.test(r.url || "") ? `<a href="${maskEsc(r.url)}" target="_blank" rel="noopener">${maskEsc(r.seller || "Seller")}</a>` : maskEsc(r.seller || "Seller unknown")}, ${priceDay(r.read)}`);
function costBody(x) {
  const c = x.estimate.cost, part = c.complete ? "" : ", incomplete", casting = $("#advCasting").selectedOptions[0]?.textContent.toLowerCase() || "casting material";
  const line = (q) => `<dt>${maskEsc(q.what)}<span class="faint"> ${maskEsc(q.name)}</span></dt><dd>${q.used == null ? estNone : usd(q.used)}<span class="faint"> ${q.kg != null ? advKg(q.kg) : q.l != null ? advL(q.l) : "amount unknown"}${q.missing === "price" ? ", no price" : ""}</span></dd>`;
  const lots = c.buys.flatMap((b) => b.containers.map((r) => `<li><span>${r.count} × ${maskEsc(r.product || b.name)}, ${maskEsc(r.size || "container")}, ${usd(r.price, true)} each<span class="est-from">${priceFrom(r)}</span></span></li>`)).join("");
  const molds = c.molds[0] === c.molds[1] ? advPlural(c.molds[0], "mold") : `${c.molds[0]} to ${c.molds[1]} molds`;
  const guess = c.lines.filter((q) => q.key === "filament").map((q) => q.note)[0];
  return `<dl class="kv est">${c.lines.map(line).join("")}
      <dt class="strong">Material used</dt><dd class="strong">${c.used == null ? estNone : usd(c.used) + part}</dd>
      <dt class="strong">To buy, whole containers</dt><dd class="strong">${c.buy == null ? estNone : usd(c.buy) + part}</dd>
      ${c.per_cast ? `<dt>Per cast, material used</dt><dd>${usdSpan(c.per_cast.used)}${part}</dd><dt>Per cast, to buy</dt><dd>${usdSpan(c.per_cast.buy)}${part}</dd>` : ""}
      <dt>Molds for ${advPlural(c.casts, "cast")}</dt><dd>${c.life ? molds : "1 mold"}</dd>
      <dt>Mold life</dt><dd>${c.life ? `${c.life.casts[0] === c.life.casts[1] ? c.life.casts[0] : c.life.casts.join(" to ")} casts ${advSource(c.life.source)}` : '<span class="faint">Not published</span>'}</dd>
      ${guess ? `<dt>Printed parts</dt><dd>${maskEsc(guess)}</dd>` : ""}</dl>
    ${lots ? `<div class="row-label">To buy</div><ul class="adv-list est-buy">${lots}</ul>` : ""}
    ${c.extras.length ? `<div class="row-label">Amount unknown, not in the total</div><ul class="adv-list est-buy">${c.extras.map((r) => `<li><span>${maskEsc(r.name)}: ${maskEsc(r.product || "")}, ${maskEsc(r.size || "container")}, ${usd(r.price, true)}<span class="est-from">${priceFrom(r)}</span></span></li>`).join("")}</ul>` : ""}
    <p class="adv-note">Not included: release agent, sealer, hardware, labor, shipping, tax, and the ${maskEsc(casting)} for the casts.</p>
    <div class="card-acts"><button type="button" class="btn sm" data-prices="${x.id}">Change prices</button></div>`;
}
function readyBody(x) {
  const r = x.estimate.ready;
  return `<dl class="kv est">${r.steps.map((s) => `<dt>${maskEsc(s.what)}</dt><dd>${s.text ? maskEsc(s.text) : estNone}${s.source ? ` ${advSource(s.source)}` : ""}</dd>`).join("")}
      <dt class="strong">Mold ready to use</dt><dd class="strong">${r.text ? maskEsc(r.text) + (r.complete ? "" : ", incomplete") : estNone}</dd></dl>
    <p class="adv-note">Varies with temperature and humidity. Working and printing time are not included.</p>`;
}
// ---- the products of one material, the best match first; the one picked is what the card's amounts are for
function advProducts(x) {
  if (!x.products.length) return "";
  const say = (f, u) => { // a figure borrowed from another product (it has a note) is left to Material facts
    if (f?.value == null || f.note?.includes("not ")) return null;
    return [...new Set([].concat(f.value))].map((v) => v.toLocaleString("en-US") + (u === "%" ? "" : u)).join(" to ") + (u === "%" ? "%" : "");
  };
  const did = (p) => { const n = ADV.r.by_product?.[x.id]?.find((q) => q.key === p.id); return n ? `<span class="prod-use">Your results: ${resWorked(n)} on similar models</span>` : ""; };
  const rows = x.products.map((p) => {
    const F = p.facts, facts = [say(F.hardness_shore_a, "") && `Shore A ${say(F.hardness_shore_a, "")}`, say(F.elongation_pct, "%") && `Stretches ${say(F.elongation_pct, "%")}`, x.mothers.length && `${say(F.thickness_mm, " mm")} thick`].filter(Boolean);
    return `<button type="button" class="prod" role="radio" aria-checked="${p.id === x.product}" data-prod="${p.id}" data-for="${x.id}"><span class="prod-name">${maskEsc(p.name)}${p.best && x.id !== "latex" ? '<span class="chip">Best match</span>' : ""}</span>
      <span class="prod-cost">${p.cost.rubber ? `${usd(p.cost.buy)}${p.cost.complete ? "" : ", incomplete"}` : '<span class="faint">No price</span>'}</span>
      <span class="prod-facts">${facts.join(" · ")}</span><span class="prod-use">${maskEsc(p.use)}</span>${did(p)}</button>`;
  });
  const now = x.products.find((p) => p.id === x.product);
  const all = x.products.length <= 4 || ADV.open.has(x.id + ":allprods"), shown = rows.filter((t, i) => all || i < 3 || x.products[i].id === x.product).join("");
  return advGroup(x.id + ":products", `<span>Product<span class="est-facts"><span>${maskEsc(now.name)}</span></span></span>`, `
    <ul class="adv-list">${x.product_why.map((r) => `<li><span>${advText(r.text)}${r.source ? ` ${advSource(r.source)}` : ""}</span></li>`).join("")}</ul>
    <div class="prods" role="radiogroup" aria-label="${maskEsc(x.name)}: product">${shown}</div>${all ? "" : `<button type="button" class="btn sm" data-allprods="${x.id}">Show all ${x.products.length} products</button>`}
    <p class="adv-note">Prices are for one whole mold, in whole containers, without release agent or sealer.</p>`);
}
function advProduct(key, id) { // a product picked: the best match again is no choice of its own
  const x = ADV.r.methods.find((m) => m.id === key);
  if (id === x.product) return;
  ADV.picks = { ...ADV.picks }; delete ADV.picks[key];
  if (!x.products.find((p) => p.id === id).best) ADV.picks[key] = id;
  ADV.open.add(key);
  advAsk().then(() => $(`#advOut [data-for="${key}"][data-prod="${id}"]`)?.focus({ preventScroll: true }));
}
function advCard(x) {
  const a = x.amount, reasons = x.reasons.map((r, i) => `<li class="${r.points <= -100 ? "stop" : r.good ? "good" : "less"}"><span>${advReason(x, r, i)}${r.source ? ` ${advSource(r.source)}` : ""}</span>${advPlace(x.id + "|" + i)}</li>`).join("");
  const shells = x.mothers.map((m) => `<div class="adv-shell"><span>${maskEsc(m.name)}</span>${advChip(m.verdict)}<p>${advText(m.why)}</p><p class="faint">${estCost(x.estimate.mothers[m.id])}. ${estReady(x.estimate.mothers[m.id].ready, x.estimate.mothers[m.id].ready_complete)}.${m.id === "plaster" ? " Glass fiber: amount unknown." : ""}</p></div>`).join("");
  const kv = [...(x.products.length ? [] : [["Example", maskEsc(x.example)]]), [x.id === "plaster_piece" || !x.mothers.length ? "Wall" : "Skin thickness", `${a.thickness_mm} mm`],
    ["Build-up", maskEsc(a.coats)], ...(isPlaster(x.id) ? plasterRows(x) : [["To mix", `<span title="${maskEsc(`Estimate: ${a.how}, with extra for waste.`)}">${advL(a.l)} · ${advKg(a.kg)}</span>`]])];
  const body = `<button type="button" class="btn adv-look" data-pieces="${x.id}">${svgI(EYE)}Preview the pieces</button><div class="adv-pills">${advPill(x)}<span class="chip plain">${maskEsc(x.mother)}</span></div>
    ${ADV.sel?.key === x.id + "|seam" ? advPlace(x.id + "|seam") : ""}
    ${advSimilar(x.id)}
    ${advProducts(x)}
    <ul class="adv-list">${reasons}</ul>
    <dl class="kv">${kv.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>
    ${advGroup(x.id + ":cost", "<span>Estimated cost</span>", costBody(x))}
    ${advGroup(x.id + ":ready", "<span>Time until ready</span>", readyBody(x))}
    <div class="row-label">Risks</div>
    <ul class="adv-list">${x.risks.map((r) => `<li><span>${advText(r.text)}${r.source ? ` ${advSource(r.source)}` : ""}</span></li>`).join("")}</ul>
    ${shells ? advGroup(x.id + ":shells", "<span>Mother mold options</span>", shells + (x.mothers[0] ? `<div class="row-label">${maskEsc(x.mothers[0].name)}</div>` + advFacts(x.mothers[0].facts) : "")) : ""}
    ${advGroup(x.id + ":facts", "<span>Material facts</span>", advFacts(x.facts))}
    <p class="adv-note">${maskEsc(x.support.text)}</p>
    <div class="acts-grid"><button type="button" class="btn" data-resuse="${x.id}">Record a result</button><button type="button" class="btn" data-sheet="${x.id}">Build sheet</button>${x.links.map((l) => `<button type="button" class="btn" data-advgo="${l}">${ADV_LINKS[l]}</button>`).join("")}</div>`;
  return advGroup(x.id, `<span>${maskEsc(x.name)}<span class="est-facts"><span>${estCost(x.estimate.cost)}</span><span>${estReady(x.estimate.ready.text, x.estimate.ready.complete)}</span></span></span>${advChip(x.verdict)}`, body, " adv");
}
function advMeasured(r) {
  const m = r.measures, b = m.back, last = m.cuts.at(-1), one = m.cuts[0], pc = (v) => `${+v.toFixed(1)}%`;
  const rows = [["Size", sizeHTML(m.dims)], ["Volume, as loaded", m.closed ? advL(m.volume_mm3 / 1e6) : "unknown, the mesh has holes"],
    ["Surface", `${(m.area_mm2 / 100).toFixed(0)} cm²`], [r.insert_mm3 ? "Cast weight, around the insert" : "Cast weight", r.cast_kg == null ? "unknown" : advKg(r.cast_kg)],
    ["Overhang, lifted straight off", pc(m.lift_pct)], ["Overhang, 2 pieces", pc(one[1])]];
  if (last !== one) rows.push([`Overhang, ${last[0]} pieces`, pc(last[1])]);
  const M = m.mother, own = r.methods[0].mothers.length ? M[{ two_piece: "two", multi_piece: "multi" }[r.methods[0].seam.id]] || null : null, cut = own ? own.cuts : M.cuts.at(-1), hooks = own ? own.hooks : M.hooks[cut[0]];
  if (M.on_skin) rows.push([`Overhang on the planned skin${own?.edges ? " with its rubber edges" : ""}, ${cut[0]} pieces`, pc(cut[1])]);
  rows.push(["Mother mold pieces that hook", hooks.length ? `${hooks.length} of ${cut[0]}, up to ${Math.max(...hooks.map((h) => h.depth_mm))} mm` : "none"]);
  rows.push(["Stretch to come off whole", `${m.stretch.toFixed(1)}×`], ["Closed gaps", m.gaps_cm2.length ? `${m.gaps_cm2.length} (${m.gaps_cm2.map((g) => `${g} cm²`).join(", ")})` : "none"],
    ["Thin parts", m.thin_pct ? `${pc(m.thin_pct)} of the surface` : "none"], [r.relief ? "Thinnest part of the figure" : "Thinnest", m.thinnest == null ? (r.relief ? "nothing stands free of the backing" : "unknown") : `${m.thinnest} mm`],
    ["Fine detail", m.detail_seen ? `${pc(m.detail_pct)} of the surface` : "unknown, the mesh is coarse"], ["Air pockets in the pour", m.air_pockets || "none"]);
  if (r.relief) rows.push(["Flat relief", `${b.depth} mm deep`]);
  return `<dl class="kv">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>`;
}
function advRender() {
  const r = ADV.r, out = $("#advOut");
  $("#tabMold").textContent = r && r.methods[0].verdict !== "unsuitable" ? ADV_SHORT[r.methods[0].id] : "";
  $("#advGo").textContent = r ? "Recommend again" : "Recommend a mold";
  $("#advGo").hidden = !!r; // a change to any choice updates the advice by itself
  advMarks();
  if (!r) { out.innerHTML = ""; return; }
  const [first, ...rest] = r.methods;
  out.innerHTML = `<h2>${first.verdict === "unsuitable" ? "Closest fit" : "Recommended"}</h2>${advCard(first)}<h2>Alternatives</h2>${rest.map(advCard).join("")}
    <h2>This model</h2>${advGroup("measures", "<span>Measurements</span>", advMeasured(r), " adv-meas")}
    ${advGroup("unknown", "<span>Not judged from the model</span>", `<ul class="adv-list">${r.unknown.map((t) => `<li><span>${advText(t)}</span></li>`).join("")}</ul>`)}`;
}
function advReset() {
  ADV.r = null; ADV.sel = null; ADV.picks = {}; ADV.seq++; ADV.open.clear(); advRender();
  if (curTab() === "mold") setTimeout(() => { advOpen(); resOpen(); }, 0);
}
function advChoices(v) { ADV.picks = v.products || {}; $("#advCasting").value = v.casting; $("#advCasts").value = v.casts; $("#advOriginal").value = v.original; }
function advShow(r) {
  const top = ADV.r?.methods[0].id, picked = ADV.sel;
  ADV.r = r; ADV.sel = null; ADV.again = null;
  if (top !== r.methods[0].id) { if (top) ADV.open.delete(top); ADV.open.add(r.methods[0].id); ADV.open.add(r.methods[0].id + ":products"); }
  advChoices(r.inputs); if (CAST) { CAST.casting = r.inputs.casting; showCast(); }
  advRender(); if (picked) refresh({ keepHandle: true });
}
// ---- the findings on the model: press a reason to see where it is
// marks.js draws them from the engine's places. They show on the Mold tab, and
// on any tab while one is picked, and go away with the advice when the model changes.
var markLabels = []; // var: the render loop runs before this line
var MARKS = { items: [], key: "" };
const markSize = () => Math.max(...(S.scan?.size || S.scan?.dims || [200]).map(Number));
const showOf = (key) => { const [id, k] = key.split("|"), x = ADV.r?.methods.find((m) => m.id === id); return x && (k === "seam" ? x.seam_show : x.reasons[+k]?.show); };
const advReason = (x, r, i) => (canShow(ADV.r.places, r.show) ? `<button type="button" class="adv-show" data-advshow="${x.id}|${i}" aria-pressed="${ADV.sel?.key === x.id + "|" + i}"><span>${advText(r.text)}</span>${svgI(EYE)}</button>` : advText(r.text));
const advPill = (x) => (canShow(ADV.r.places, x.seam_show) ? `<button type="button" class="chip plain adv-pill" data-advshow="${x.id}|seam" aria-pressed="${ADV.sel?.key === x.id + "|seam"}">${maskEsc(x.seam.name)}${svgI(EYE)}</button>` : `<span class="chip plain">${maskEsc(x.seam.name)}</span>`);
// the dry plaster the cost goes by: the pieces' own once they were shown or built, before that a guess from the surface
const plasterRows = (x) => { const q = x.estimate.cost.lines[0]; return q.note ? [["To mix", `<span title="From the plaster pieces, with extra for waste. Dry plaster, without the water.">${advKg(q.kg)}</span>`]] :
  [["To mix, first guess", `<span title="Estimate: the model's surface times the wall, with extra for waste. Show the plaster pieces under Mold box for the real amount.">${advKg(q.kg)}</span>`]]; };
const isPour = (id) => id.endsWith("_pour"), isPlaster = (id) => id === "plaster_piece";
function carryTo(key) { // the tool a finding goes on to, or null
  const id = key.split("|")[0], s = showOf(key); if (!s) return null;
  if (s.what === "gaps") return "Gap webs";
  if (s.what === "cuts" || s.what === "hooks") return "Cuts";
  if (s.what === "seams") return "Skin in pieces";
  if (s.what === "upright") return isPour(id) ? "Mold box" : "Skin in pieces";
  if (s.what === "slit") return isPour(id) ? "Mold box" : s.main || s.limbs.some((k) => ADV.r.places.limbs[k]?.card) ? "Seam card" : null;
  return null;
}
function advPlace(key) { // under the picked reason: each place, and the way on to the tool
  if (ADV.sel?.key !== key) return "";
  const list = MARKS.items, to = carryTo(key), s = showOf(key);
  const rows = list.length > 1 ? list.map((x, i) => `<button type="button" class="gap-row" data-markitem="${i}" aria-pressed="${ADV.sel.i === i}"><i class="sw" style="background:${x.tone}" aria-hidden="true"></i><span>${x.label}</span><span class="mono faint">${x.note == null ? "" : `${Math.round(x.note)} mm up`}</span></button>`).join("") : "";
  const name = s.what === "gaps" && list.length > 1 ? `Open gap ${(ADV.sel.i ?? 0) + 1} in Gap webs` : `Open in ${to}`;
  return `<div class="adv-place">${rows}${to ? `<button type="button" class="btn sm" data-carry>${name}</button>` : ""}${to === "Skin in pieces" && s.limbs?.some((k) => ADV.r.places.limbs[k]?.card) ? `<button type="button" class="btn sm" data-carry="apart">${s.limbs.length > 1 ? "Open the separate openings" : "Open the separate opening"} in Seam card</button>` : ""}</div>`;
}
function advMarks() { // drawn again whenever the advice or the pick changes
  const r = ADV.r, P = r?.places, sel = ADV.sel, first = r?.methods[0];
  $("#tMarksRow").hidden = !P;
  const show = sel && P ? showOf(sel.key) : null, rim = show?.two && r.measures.mother?.[show.kind || "two"]?.edges && ["overhang", "hooks"].includes(show.what) ? { point: P.upright[0].point, normal: P.upright[0].normal, line: "shape", ...(show.more ? { more: show.more } : {}) } : null;
  const edged = rim && EDGES.off.find((x) => x.key === edgeKey(rim) && x.mesh);
  if (rim && !edged) edgesOf(rim).then((x) => { if (x?.mesh && ADV.sel === sel && ADV.r === r) advMarks(); }); // the mother mold was judged with the rubber edges on: drawn again on them once they are here
  const key = P ? `${edged ? "edges|" : ""}${sel ? JSON.stringify(show) : "all|" + JSON.stringify(first.seam_show)}` : "";
  if (key !== MARKS.key || P !== MARKS.P) {
    dispose(groups.marks); groups.marks.clear(); MARKS.key = key; MARKS.P = P; MARKS.items = [];
    if (P && latexTri) {
      const of = (s) => (s?.of === "mother" ? markItems(P, s, markSize(), edged?.tri || EDGES.plain?.tri || outTri, edged?.bend) : markItems(P, s, markSize(), latexTri)); // a mother mold lies on the skin
      MARKS.items = sel ? of(showOf(sel.key)) : [...of({ what: "gaps" }), ...of(first.seam_show)];
      if (edged && MARKS.items.length) { // the edges themselves, faintly, or what is marked on them hangs in the air
        const look = new THREE.Mesh(edged.mesh.geometry.clone(), new THREE.MeshStandardMaterial({ color: SKIN_COL, transparent: true, opacity: 0.22, roughness: 0.6, depthWrite: false }));
        look.renderOrder = 2; MARKS.items[0].objs.push(look);
      }
      MARKS.items.forEach((x) => x.objs.forEach((o) => groups.marks.add(o)));
    }
  }
  const box = $("#markLabels"); box.innerHTML = ""; markLabels = [];
  MARKS.items.forEach((x, i) => {
    const pick = !sel && x.tone === MARK.gap, el = document.createElement(pick || (sel && !x.wide) ? "button" : "span");
    el.className = `plabel mark${x.wide ? " wide" : ""}${sel && sel.i === i && MARKS.items.length > 1 ? " sel" : ""}`; el.style.setProperty("--c", x.tone); el.textContent = x.tag;
    if (el.tagName === "BUTTON") { el.type = "button"; el.title = x.label; el.onclick = () => (sel ? advLook(i) : advGap(i)); }
    box.appendChild(el); markLabels.push({ el, at: x.at, live: true });
  });
}
function marksVis() { // every frame, like the rest of the scene list
  for (const g of [groups.seam, groups.web]) { g.position.copy(groups.latex.position); g.scale.copy(groups.latex.scale); g.quaternion.copy(groups.latex.quaternion); }
  if (!MARKS) return;
  const on = !!(MARKS.items.length && S.step === "cut" && S.scan && $("#tMarks").checked && !insViewOn() && !KEEP?.on && curTab() !== "mask" && (ADV.sel || (curTab() === "mold" && !boxOn() && !twoOn() && !handOn())));
  groups.marks.visible = on; $("#markLabels").hidden = !on;
  groups.marks.position.copy(groups.latex.position); groups.marks.scale.copy(groups.latex.scale); groups.marks.quaternion.copy(groups.latex.quaternion); // while the model is being sized
}
function advRedraw(focus) { advRender(); if (focus) $("#advOut").querySelector(focus)?.focus({ preventScroll: true }); }
function advPick(key) { // a reason pressed: show it, or let go of it
  if (ADV.sel?.key === key) { ADV.sel = null; advRedraw(`[data-advshow="${key}"]`); refresh({ keepHandle: true }); return; }
  ADV.sel = { key, i: null }; $("#tMarks").checked = true;
  advMarks(); // the items first: the list under the reason comes from them
  const s = showOf(key), one = ["gaps", "thin", "overhang", "hooks"].includes(s.what);
  if (one || MARKS.items.length < 2) ADV.sel.i = 0;
  advRedraw(`[data-advshow="${key}"]`); renderOutliner(); refresh({ keepHandle: true });
  if (MARKS.items.length) frameItems(one ? [MARKS.items[0]] : MARKS.items, camera, orbit, markSize());
}
function advLook(i) { // one of several places
  const x = MARKS.items[i]; if (!x || !ADV.sel) return;
  ADV.sel.i = i; advRedraw(`[data-markitem="${i}"]`);
  frameItems([x], camera, orbit, markSize());
}
function advGap(i) { // a gap's number pressed in the view: the reason that counts it
  for (const x of ADV.r.methods) {
    const k = x.reasons.findIndex((r) => r.show?.what === "gaps"); if (k < 0) continue;
    ADV.open.add(x.id); advPick(`${x.id}|${k}`); advLook(i);
    $(`#advOut [data-advshow="${x.id}|${k}"]`)?.scrollIntoView({ block: "center" });
    return;
  }
}
const limbCard = (o) => ({ ...o.card });
function advScanPanel(name) { showTab("scan"); const d = $(`details[data-pnl="${name}"]`); d.open = true; setTimeout(() => d.scrollIntoView({ block: "start" }), 60); }
async function advCarry(apart) { // on to the tool, with this finding in it. apart: only the separate parts' openings, as seam cards
  const { key, i } = ADV.sel, x = ADV.r.methods.find((m) => m.id === key.split("|")[0]), s = showOf(key), P = ADV.r.places, more = s.what === "seams" ? ADV.r.measures.mother.seams.more : [], to = apart ? "Seam card" : carryTo(key);
  ADV.sel = null; refresh({ keepHandle: true });
  if (to === "Gap webs") {
    const g = P.gaps[i ?? 0];
    advRender(); advScanPanel("webs");
    if (!WEB.webs.some((w) => new V3(...w.point).distanceTo(new V3(...g.point)) < 10)) addWeb(g);
    renderWebs(); updateWebs();
  } else if (to === "Seam card") {
    const own = s.limbs.map((k) => P.limbs[k]), none = own.filter((o) => !o.card).length;
    const cards = [...(s.main && P.slit ? [{ point: P.slit.point, out: P.slit.out, top: P.slit.top }] : []), ...own.filter((o) => o.card).map(limbCard)];
    advRender(); advScanPanel("seam");
    const same = (a, b) => new V3(...a.point).distanceTo(new V3(...b.point)) < 5;
    SEAM.cards.push(...cards.filter((c) => !SEAM.cards.some((q) => same(c, q))));
    renderSeam(); updateSeam();
    if (none) toast(`A flat card cannot follow ${none > 1 ? `${none} of the openings, so they have` : `${own.length > 1 || s.main ? "one of the openings" : "this opening"}, so it has`} to be cut by hand.`);
    if (apart) return;
  } else if (to === "Mold box") { advRender(); boxFrom(x.id); }
  else if (to === "Skin in pieces") {
    advRender(); twoShowPanel();
    const k = S.scan.skin;
    if (!skinIs() || k.material !== x.id) await skinSet({ model: "original", material: x.id, thickness_mm: x.amount.thickness_mm });
    if (!skinIs()) return;
    await twoSuggestCut(false, P.upright[0]);
    S.two = { ...twoDefaults(), ...S.two, on: true, more: [] };
    more.forEach(twoSeamAt); // kept from before: a change of the skin clears the advice
    autosaveSoon(); twoRender(); twoAsk(); twoShowPanel();
  } else if (to === "Cuts") { advRender(); advCuts(cutsOf(P, s), s.of === "plaster" ? P.plaster.overhang[s.n].map((q) => ({ ...q, turned: true })) : turnedOf(P, s), s.two && ADV.r.measures.mother[s.kind || "two"]?.edges && skinIs() ? s.more || [] : null); showTab("cuts"); }
}
const cutsFrom = (list, id0 = 1) => cutsFromEngine(list, outTri, outPos(), opts(), id0);
function advCuts(list, parts, two) { // two: they are for a two-piece skin, so its rubber edges count. parts: the pieces, each with the way it comes off, for the arrow of those that need theirs turned; the suggested cuts in place of the ones there; Ctrl+Z brings those back
  const had = S.cuts.length;
  mark(null);
  S.cuts = cutsFrom(list, S.nextId); S.nextId += list.length; S.joins = []; S.pulls = {};
  S.active = S.cuts[0]?.id ?? null; S.selCuts = new Set(S.active == null ? [] : [S.active]); S.selSegs.clear(); S.selPieces.clear();
  if (two && S.cuts.length) S.two = { ...twoDefaults(), ...S.two, on: true, cut: S.cuts[0].id, line: "shape", more: S.cuts.slice(1, 1 + two.length).map((c) => c.id) }; // as the advisor counted them
  renderCuts(); refresh();
  if (parts && S.T?.pieces.length === parts.length) { S.T.pieces.forEach((p, i) => { if (parts[i].turned) S.pulls[p.id] = parts[i].pull; }); renderCuts(); refresh(); }
  autosaveSoon();
  toast(`Put in the ${advPlural(list.length, "suggested cut")}${two ? ` and set the skin to ${["two halves", "three pieces", "four pieces"][two.length]}` : ""}${had ? `, in place of the ${had === 1 ? "one" : had} there. Ctrl+Z brings ${had === 1 ? "it" : "them"} back` : ""}.`, true);
}
// ---- the preview of a method's finished pieces (pieces.js draws it, engine/pieces.py makes them)
// What to show for a method: what is set up here, and the advisor's suggestion for what isn't. Nothing is changed or saved.
var PIECES = null, suggestedT = { key: null, T: null }; // var: the render loop runs before this line
const cutsSet = () => S.cuts.length > 0 && !(S.cuts.length === 1 && S.cuts[0].auto); // more than the one cut every scan starts with
function suggestedPlan(list, parts) { // the suggested cuts, worked out as if they were on the Cuts tab. parts: the engine's own way off for each piece, where it counted the rubber edges or turned an arrow
  const key = JSON.stringify([list, parts, S.settings.draft_deg, S.settings.wall_mm]) + outMesh.uuid;
  if (suggestedT.key !== key) { const cuts = cutsFrom(list); let T = compute(cuts, [], {}); if (parts?.length === T.pieces.length) T = compute(cuts, [], Object.fromEntries(T.pieces.map((p, i) => [p.id, parts[i].pull]))); T.slicePlans = []; suggestedT = { key, T }; }
  return suggestedT.T;
}
function piecesArgs(id, pick) {
  const x = ADV.r?.methods.find((m) => m.id === id); if (!x) throw new Error("Press Recommend a mold first.");
  const P = ADV.r.places, k = S.scan.skin, brushed = x.mothers.length > 0, M = brushed ? P.mother : P, show = x.seam_show || {}, mine = skinIs() && k.material === id;
  const mother = brushed ? (x.mothers.find((m) => m.id === pick.mother) || x.mothers[0]).id : null;
  const model = brushed ? pick.model || (skinIs() || !k.chosen ? "original" : "finished") : null;
  const ownTwo = brushed && mine ? twoSpec() : null, cardsOn = brushed && !ownTwo && SEAM.cards.length > 0;
  const several = !ownTwo && !cardsOn && brushed && x.seam.id === "multi_piece" && M.multi ? ADV.r.measures.mother.seams.more : null; // more pieces, as the advisor found them
  const seam = ownTwo || several ? "two_piece" : cardsOn ? "slit" : x.seam.id, two = seam === "two_piece" && brushed ? ownTwo || { point: P.upright[0].point, normal: P.upright[0].normal, line: mother === "printed" && !contourStyle() && !several ? "shape" : "flat", ...(several ? { more: several } : {}) } : null;
  const cards = seam !== "slit" || !brushed ? [] : cardsOn ? seamSpecs() :
    [...(show.main && P.slit ? [{ point: P.slit.point, out: P.slit.out, top: P.slit.top }] : []), ...(show.limbs || []).map((i) => P.limbs[i]).filter((o) => o?.card).map(limbCard).map(cardSpec)];
  // the cuts: the person's own once there are any, unless they don't part the shell where the skin parts
  const rigid = id === "plaster_piece", whole = rigid && seam === "one_piece", needs = (brushed || rigid) && !whole;
  const fits = !two || boxCuts().some((c) => Math.abs(c.inf.n.dot(new V3(...two.normal))) > 0.99999 && Math.abs(new V3(...two.point).dot(c.inf.n) - c.inf.d) < 0.05);
  const from = needs && cutsSet() && fits && pick.cuts !== "suggested" ? "yours" : "suggested";
  const n = show.what === "cuts" ? show.n : x.mothers[0]?.pieces, sug = several ? "multi" : "two", list = two ? (!ownTwo && M[sug]?.length ? M[sug] : [{ id: 1, parent: null, ...two }]) : M.cuts[n] || Object.values(M.cuts)[0];
  const parts = rigid && needs && from === "suggested" ? plasterParts(x) : null;
  const T = !needs || parts ? null : from === "yours" ? S.T : suggestedPlan(list, two && !ownTwo ? M[`${sug}_overhang`] : brushed && !two ? turnedOf(P, { of: "mother", n: M.cuts[n] ? n : Object.keys(M.cuts)[0] }) : null);
  if (T?.locked.length) throw new Error(`Pieces ${T.locked.map((i) => i + 1).join(", ")} cannot come off as set. Change one of their arrows on the Cuts tab.`);
  const a = T ? shellArgs(T) : { cuts: [], pieces: [], frame: null };
  const pieces = parts ? plasterPieces(parts) : a.pieces.map(({ slice, ...p }) => p);
  return { mother, model, cuts_from: from,
    options: { mothers: x.mothers.map((m) => ({ id: m.id, name: m.name })), cuts: needs && cutsSet() && fits ? [{ id: "yours", name: "Yours" }, { id: "suggested", name: "Suggested" }] : [],
      models: brushed && seam !== "two_piece" ? [{ id: "original", name: "Original" }, { id: "finished", name: "Finished skin" }] : [] },
    body: { scan: S.scan.name, method: id, mother, model, thickness_mm: mine && model === "original" ? k.thickness_mm : x.amount.thickness_mm, clearance_mm: k.clearance_mm ?? k.clearance_default,
      seam, cards, placed: brushed ? seamSpecs() : [], cards_left: seam === "slit" && brushed && !cardsOn ? (show.limbs || []).filter((i) => !P.limbs[i]?.card).length : 0, two, skin_pieces: seam === "multi_piece" && brushed ? pieces : null, cuts: a.cuts, pieces, frame: a.frame, relief: !!ADV.r.relief,
      box: isPour(id) ? (S.box?.method === id ? boxSpec() : { method: id }) : rigid ? { method: id, wall_mm: S.box?.method === id ? S.box.wall_mm : null, outside: (S.box?.method === id && S.box.outside) || "block", ...(parts ? plasterTried() : {}) } : null, insert: brushed ? insSpec() : null, measured: ADV.r.measures, settings: S.settings } };
}
const piecesSheetKey = (a) => JSON.stringify({ ...a.body, settings: 0 });
function piecesShot(id) { // the last preview of this method, if it still is what it would show
  try { return PIECES.shot(id, piecesSheetKey(piecesArgs(id, PIECES.choiceOf(id)))); } catch (e) { return null; }
}
PIECES = initPieces($("#piecesView"), {
  api, toast, text: advText, icon: (on) => svgI(on ? EYE : EYE_OFF), args: piecesArgs, sheetKey: piecesSheetKey,
  methods: () => (ADV.r?.methods || []).map((m) => ({ id: m.id, name: m.name })), scan: () => S.scan?.name, measured: () => !!ADV.r, again: () => advAsk(), busy: busyNow,
  casting: () => ($("#advCasting").selectedOptions[0]?.textContent || "Cast"), opened: () => { closeMenu(); if (innerWidth <= 760) $(".body").scrollTop = 0; /* the view is above the list there */ $("#keys").hidden = true; PIECES.hint ??= $("#hint").textContent; $("#hint").textContent = "Click a piece to find it in the list · Double-click fits the view · Esc closes the preview"; },
  closed: () => { $("#hint").textContent = PIECES.hint ?? ""; PIECES.hint = null; },
});
window.__pieces = PIECES; // for testing
// ---- the build sheet: one method as a page to print, in its own window
function modelPicture(w = 1000, h = 1000) { // the model on white, light enough to print without color
  if (!latexMesh) return null;
  const c = document.createElement("canvas"), R = new THREE.WebGLRenderer({ canvas: c, antialias: true, preserveDrawingBuffer: true });
  const g = latexMesh.geometry.clone(), mat = new THREE.MeshStandardMaterial({ color: "#c9c9c9", roughness: 0.9, metalness: 0 });
  try {
    R.setSize(w, h, false); R.setClearColor(0xffffff, 1);
    const sc = new THREE.Scene(), cam = new THREE.PerspectiveCamera(24, w / h, 1, 100000), mesh = new THREE.Mesh(g, mat);
    mesh.applyMatrix4(latexMesh.matrixWorld); sc.add(mesh);
    sc.add(new THREE.HemisphereLight(0xffffff, 0x777777, 1.9));
    const key = new THREE.DirectionalLight(0xffffff, 1.9); key.position.set(-500, -500, 800); sc.add(key);
    g.computeBoundingBox();
    const box = g.boundingBox.clone().applyMatrix4(latexMesh.matrixWorld), mid = box.getCenter(new V3());
    cam.up.set(0, 0, 1);
    const flat = box.max.z - box.min.z < 0.35 * Math.min(box.max.x - box.min.x, box.max.y - box.min.y); // a relief lying down: from higher up
    const dir = new V3(0.45, -1, flat ? 1.5 : 0.38).normalize();
    cam.position.copy(mid).add(dir); cam.lookAt(mid); cam.updateMatrixWorld();
    const inv = cam.matrixWorldInverse.clone(), t = Math.tan(cam.fov * Math.PI / 360) * 0.96, p = g.attributes.position, v = new V3();
    let far = 0; // back far enough that every point is in the picture
    for (let i = 0; i < p.count; i++) { v.fromBufferAttribute(p, i).applyMatrix4(latexMesh.matrixWorld).applyMatrix4(inv); far = Math.max(far, v.z + Math.max(Math.abs(v.x) / cam.aspect, Math.abs(v.y)) / t); }
    cam.position.copy(mid).addScaledVector(dir, far + 1); cam.near = Math.max(0.1, far / 100); cam.far = far * 10; cam.updateProjectionMatrix();
    R.render(sc, cam);
    return c.toDataURL("image/png");
  } finally { g.dispose(); mat.dispose(); R.dispose(); R.forceContextLoss(); }
}
// The sheet opens with its words at once. A picture of the pieces that the preview
// has not made yet is worked out after that, and goes onto the open sheet.
async function sheetAsk(method, shot, more) {
  let picture = null; try { picture = modelPicture(); } catch (e) { /* the sheet does without */ }
  // the mother mold's counts come from the pieces the preview made, never from the number of cuts
  const counted = shot?.mother === "printed" ? { printed: shot.count } : {};
  return api("/api/sheet", { mother_pieces: counted, hand: shot?.hand || null, scan: S.scan.name, method, inputs: advInputs(), picture, pieces_picture: shot?.data, pieces_mother: shot?.mother, compare: PIECES.comparison(method), box: isPlaster(method) ? plasterSpec() : S.box ? boxSpec() : null, seam_cards: seamSpecs(), webs: WEB.webs.length,
    shell: S.T ? { ...shellArgs(S.T), insert: insSpec() } : null, ...more });
}
let sheetQueue = Promise.resolve(); // one picture at a time: the engine makes one preview at a time
async function sheetPicture(id, method, scan) {
  let last = "", at = 0;
  const tell = (text, done) => api("/api/sheet_progress", { id, text, done }).catch(() => {});
  const say = (text) => { if (text !== last || Date.now() - at > 3000) { last = text; at = Date.now(); tell(`Making the picture of the mold pieces: ${text}`); } };
  try {
    if (S.scan?.name !== scan) throw new Error("Another scan was opened.");
    const shot = await PIECES.picture(method, say);
    if (S.scan?.name !== scan) throw new Error("Another scan was opened.");
    for (let n = 0; ; n++) { // the engine may be busy with something else for a moment
      try { await sheetAsk(method, shot, { id }); break; } catch (e) { if (n > 60 || !/Still working/.test(e.message)) throw e; await new Promise((r) => setTimeout(r, 1000)); }
    }
    await tell(null, true);
  } catch (e) { await tell(`The picture of the mold pieces was not made. ${e.message}`, true); }
}
async function sheetOpen(method) {
  const win = window.open("/sheet.html", "_blank"); // opened by the click itself, or the browser blocks it
  if (!win) { toast("The build sheet's window was blocked. Allow pop-ups for GnomeShell, then press Build sheet again."); return; }
  let id = null;
  const shot = piecesShot(method), scan = S.scan.name;
  await withBusy("Making the build sheet", async () => {
    const r = await sheetAsk(method, shot, { pending: !shot });
    id = r.id; win.location.replace(`/sheet/${r.id}?units=${window.__units.get()}`);
  }, true);
  if (!id) { win.close(); return; }
  if (!shot) sheetQueue = sheetQueue.then(() => sheetPicture(id, method, scan));
}
const advInputs = () => ({ casting: $("#advCasting").value, casts: +$("#advCasts").value, original: $("#advOriginal").value, products: ADV.picks || {} });
function advLimits() {
  const f = (u) => (advUS() ? { kg: 2.20462, l: 0.264172 }[u] || 1 : 1), un = (u) => (advUS() ? { kg: "lb", l: "gal" }[u] || u : { l: "L" }[u] || u);
  const rows = ADV.opt.limits.map((l) => {
    const el = document.createElement("label"), id = `lim_${l.id}${l.unit === "mm" && !l.id.endsWith("_mm") ? "_mm" : ""}`;
    el.htmlFor = id; el.innerHTML = `${maskEsc(l.label)}${l.unit ? ` (${un(l.unit)})` : ""}<input id="${id}" data-lim="${l.id}" data-f="${f(l.unit)}" type="number" step="any" value="${+(l.value * f(l.unit)).toFixed(3)}">`;
    return { el, text: l.label };
  });
  longList($("#advLimitList"), rows, { search: "Search limits", noun: "limits" });
}
async function advOptions() {
  if (ADV.opt) return;
  ADV.opt = await api("/api/advisor");
  const fill = (id, list, v) => { $(id).innerHTML = list.map((o) => `<option value="${o.id}">${maskEsc(o.name)}</option>`).join(""); $(id).value = v; };
  fill("#advCasting", ADV.opt.castings, CAST?.casting || ADV.opt.defaults.casting); fill("#advOriginal", ADV.opt.originals, ADV.opt.defaults.original);
  $("#advCasts").value = ADV.opt.defaults.casts;
  advLimits();
}
async function advOpen() { // the tab opened: bring back what was worked out for this scan before
  if (!S.scan || curTab() !== "mold") return;
  const ins = JSON.stringify(insSpec()); // an insert takes its room off the cast
  if (ADV.r && ADV.ins === ins) return;
  ADV.ins = ins;
  const seq = ADV.seq, again = () => { if (seq === ADV.seq) setTimeout(() => { if (seq === ADV.seq) advOpen(); }, 400); };
  if (busyNow()) return again(); // a scan still opening, say
  try {
    await advOptions();
    const r = await api("/api/advise", { peek: true, insert: insSpec() });
    if (r.methods.length && seq === ADV.seq) advShow(r);
    else if (r.again && seq === ADV.seq) { advChoices(r.inputs); advAsk(); } // another skin is planned: only its mother mold is judged again
    else if (ADV.again === S.scan.name && seq === ADV.seq) { ADV.again = null; advAsk(); } // a web went on since: the reasons are for the model without it
  } catch (e) { if (/Still working/.test(e.message)) again(); /* otherwise the button still works */ }
}
async function advAsk() {
  if (!S.scan) return;
  const first = !ADV.r;
  await withBusy("Working out how to mold it", async () => { await advOptions(); ADV.ins = JSON.stringify(insSpec()); advShow(await api("/api/advise", { inputs: advInputs(), insert: insSpec() })); }, true);
  if (first && ADV.r) $("#advOut").scrollIntoView({ block: "start" });
}
$("#advGo").onclick = advAsk;
["#advCasting", "#advOriginal", "#advCasts"].forEach((id) => $(id).addEventListener("change", () => {
  const n = $("#advCasts"), v = +n.value;
  if (!(v >= 1 && v <= 10000 && Number.isInteger(v))) { toast("Casts planned must be a whole number from 1 to 10000."); n.value = ADV.r?.inputs.casts ?? 10; return; }
  if (id === "#advCasting" && CAST) { CAST.casting = $(id).value; showCast(); if (!ADV.r) castAsk({ casting: CAST.casting }); }
  if (ADV.r) advAsk();
}));
$("#advOut").addEventListener("toggle", (e) => { const k = e.target.dataset?.adv; if (k) ADV.open[e.target.open ? "add" : "delete"](k); }, true);
$("#advOut").addEventListener("keydown", (e) => { // the arrow keys move along the products, Enter or Space picks one
  const at = e.target.closest("[data-prod]"), way = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
  if (!at || !way) return;
  e.preventDefault(); e.stopPropagation();
  const all = [...at.parentElement.children]; all[(all.indexOf(at) + way + all.length) % all.length].focus();
});
$("#advOut").addEventListener("click", (e) => {
  const more = e.target.closest("[data-allprods]")?.dataset.allprods;
  if (more) { ADV.open.add(more + ":allprods"); advRedraw(`[data-for="${more}"][aria-checked="true"]`); return; }
  const prod = e.target.closest("[data-prod]");
  if (prod) { advProduct(prod.dataset.for, prod.dataset.prod); return; }
  const use = e.target.closest("[data-resuse]")?.dataset.resuse, row = e.target.closest("[data-res]")?.dataset.res;
  if (use) { resNew(ADV.r.methods.find((m) => m.id === use)); return; }
  if (row) { resEdit(row); return; }
  const mk = e.target.closest("[data-advshow]")?.dataset.advshow, at = e.target.closest("[data-markitem]")?.dataset.markitem;
  if (mk) { advPick(mk); return; }
  if (at) { advLook(+at); return; }
  const go = e.target.closest("[data-carry]");
  if (go) { advCarry(go.dataset.carry === "apart"); return; }
  const pr = e.target.closest("[data-prices]")?.dataset.prices;
  if (pr) { priceOpen(ADV.r.methods.find((m) => m.id === pr)); return; }
  const pv = e.target.closest("[data-pieces]")?.dataset.pieces;
  if (pv) { PIECES.open(pv); return; }
  const sh = e.target.closest("[data-sheet]")?.dataset.sheet;
  if (sh) { sheetOpen(sh); return; }
  const to = e.target.closest("[data-advgo]")?.dataset.advgo; if (!to) return;
  if (to === "cuts") { showTab("cuts"); return; }
  if (to === "box") { boxFrom(e.target.closest("[data-advgo]").closest(".adv").dataset.adv); return; }
  if (to === "two") { twoFrom(ADV.r.methods.find((m) => m.id === e.target.closest("[data-advgo]").closest(".adv").dataset.adv)); return; }
  if (to === "skin") {
    const x = ADV.r.methods.find((m) => m.links.includes("skin") && e.target.closest(`[data-adv="${m.id}"]`));
    showTab("scan"); skinOpen();
    skinSet({ model: "original", material: x.id, thickness_mm: x.amount.thickness_mm });
    return;
  }
  showTab("scan");
  const d = $(`details[data-pnl="${{ seam: "seam", webs: "webs", vents: "spout" }[to]}"]`);
  d.open = true;
  setTimeout(() => (to === "vents" ? $("#airFind") : d).scrollIntoView({ block: to === "vents" ? "center" : "start" }), 60);
});
// ---- prices: the built-in ones, and the person's own over them
var PRICES = null;
const priceNow = (p) => (p.own ? { price: p.own.price, size: `${p.own.amount} ${PRICES.units.find((u) => u.id === p.own.unit)?.name || p.own.unit}`, product: p.own.product } : p.built_in[0]);
function priceRender() {
  const open = new Set($$("#priceList details[open]").map((d) => d.dataset.price));
  const rows = PRICES.prices.map((p) => {
    const n = priceNow(p), o = p.own || {}, id = `price_${p.key}`;
    return `<details class="group" data-price="${p.key}"${open.has(p.key) ? " open" : ""}><summary><span>${maskEsc(p.name)}</span><span class="sum-meta">${n ? `${usd(n.price, true)}, ${maskEsc(n.size || "container")}${p.own ? ", yours" : ""}` : "Not available"}</span></summary><div class="group-body">
      ${p.built_in.length ? `<ul class="adv-list est-buy">${p.built_in.map((r) => `<li><span>${maskEsc(r.product || p.name)}, ${maskEsc(r.size || "container")}, ${usd(r.price, true)}<span class="est-from">${priceFrom(r)}</span></span></li>`).join("")}</ul>` : ""}
      <div class="row-label">Your price</div>
      <form class="fields" data-priceform="${p.key}" novalidate>
        <label for="${id}_p">Product<input id="${id}_p" name="product" type="text" maxlength="80" autocomplete="off" value="${maskEsc(o.product || "")}"></label>
        <label for="${id}_a">Container size<input id="${id}_a" name="amount" type="number" step="any" min="0" value="${o.amount ?? ""}"></label>
        <label for="${id}_u">Unit<select id="${id}_u" name="unit">${PRICES.units.map((u) => `<option value="${u.id}"${u.id === (o.unit || "lb") ? " selected" : ""}>${u.name}</option>`).join("")}</select></label>
        <label for="${id}_c">Price ($)<input id="${id}_c" name="price" type="number" step="any" min="0" value="${o.price ?? ""}"></label>
        <div class="card-acts"><button type="submit" class="btn sm">Save price</button>${p.own ? `<button type="button" class="btn sm" data-pricereset="${p.key}">Reset</button>` : ""}</div>
      </form></div></details>`;
  }).map((html, i) => { const t = document.createElement("template"); t.innerHTML = html; return { el: t.content.firstElementChild, text: PRICES.prices[i].name }; });
  longList($("#priceList"), rows, { search: "Search prices", noun: "prices" });
  $("#priceReset").disabled = !PRICES.prices.some((p) => p.own);
}
async function priceSend(body) {
  try { PRICES = await api("/api/mold_prices", body); } catch (e) { toast(e.message); return; }
  priceRender();
  if (body && ADV.r) await advAsk();
}
async function priceOpen(x) { // from a method: its own materials, opened
  $("#priceBox").open = true;
  if (!PRICES) await priceSend();
  if (!PRICES) return;
  const keys = x.estimate.cost.lines.map((q) => q.key);
  $("#priceList")._long = { q: "", all: true }; priceRender(); // its materials may be further down than the first rows
  $$("#priceList details").forEach((d) => { d.open = keys.includes(d.dataset.price); });
  setTimeout(() => $(`#priceList [data-price="${keys[0]}"]`).scrollIntoView({ block: "start" }), 60);
}
$("#priceBox").addEventListener("toggle", (e) => { if (e.target.open && !PRICES) priceSend(); });
$("#priceList").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  priceSend({ set: { key: e.target.dataset.priceform, product: f.get("product"), amount: f.get("amount"), unit: f.get("unit"), price: f.get("price") } });
});
$("#priceList").addEventListener("click", (e) => { const k = e.target.closest("[data-pricereset]")?.dataset.pricereset; if (k) priceSend({ reset: k }); });
$("#priceReset").onclick = () => priceSend({ reset: true });
$("#advLimitList").addEventListener("change", async (e) => {
  const k = e.target.dataset.lim; if (!k) return;
  try { ADV.opt = await api("/api/advisor_limits", { limits: { [k]: +(+e.target.value / +e.target.dataset.f).toFixed(4) } }); } catch (err) { toast(err.message); advLimits(); return; }
  if (ADV.r) await advAsk();
  boxOpen(); twoOpen(); handOpen();
});
$("#advLimitReset").onclick = async () => {
  try { ADV.opt = await api("/api/advisor_limits", { reset: true }); } catch (e) { toast(e.message); return; }
  advLimits();
  if (ADV.r) await advAsk();
  boxOpen(); twoOpen(); handOpen();
};
$$("[data-units]").forEach((b) => b.addEventListener("click", () => setTimeout(() => { if (ADV.opt) advLimits(); if (ADV.r) advRender(); showCast(); resProps(); boxRender(); twoRender(); handRender(); }, 0)));

// ------------------------------------------------------------ mold box
// A printed box to pour rubber in, round the original itself. The choices are
// part of the layout (undo, saved layouts, reopening); the engine works out the
// box, the rubber and the amounts, and this shows them round the model.
var BOX = { r: null, key: null, seq: 0, pour: 1 }; // var: the render loop and showScan run before this line
const BOX_KIND = { face: "Open face", block: "One block", halves: "Two halves", pieces: "Plaster pieces" };
const boxDefaults = () => ({ method: "urethane_pour", kind: "auto", wall_mm: null, depth_mm: null, hold: "screws", cut: "auto", vents: true, parting: "auto" });
function boxOn() { return !!((BOX?.r?.previews || BOX?.picking) && S.step === "cut" && curTab() === "mold" && ($("#tBox").checked || BOX.picking) && !insViewOn()); } // or its pour opening is being placed: the cuts stay out of the way
// whole cuts through the model that stand up: the ones two halves can part along
const boxCuts = () => S.cuts.map((c, i) => ({ c, i, inf: S.T?.info[i] })).filter((x) => x.c.parent == null && x.inf?.valid);
const plasterParts = (x) => (x?.seam_show?.of === "plaster" && ADV.r.places.plaster?.overhang?.[x.seam_show.n]) || null;
const plasterTried = () => { const q = ADV.r.measures.plaster; return q && !q.free ? { searched: q.most } : {}; }; // no cuts free every piece: the mold says so
const plasterPieces = (parts) => parts.map((q) => ({ hs: q.hs, pull: q.pull, order: 1 }));
// the cuts a plaster mold is parted along: the person's own, or the advisor's while there are none
function plasterCuts(pick = S.box?.cuts) {
  const x = ADV.r?.methods.find((m) => m.id === "plaster_piece"), P = ADV.r?.places, own = cutsSet() || !x;
  const from = own && pick !== "suggested" ? "yours" : "suggested", one = from === "suggested" && x.seam.id === "one_piece";
  const free = from === "suggested" && !one && plasterParts(x); // the engine's own pieces and ways off, looked for so that nothing catches
  const T = one || free ? null : from === "yours" ? S.T : suggestedPlan(P.cuts[x.seam_show?.n] || Object.values(P.cuts)[0]);
  return { from, both: cutsSet() && !!x, T, parts: free || null, locked: T?.locked || [], relief: one && !!ADV.r.relief };
}
function plasterSpec(b = S.box?.method === "plaster_piece" ? S.box : {}) {
  const c = plasterCuts(b.cuts);
  return { method: "plaster_piece", wall_mm: b.wall_mm ?? null, hold: b.hold || "screws", outside: b.outside || "block", relief: c.relief, ...(c.parts ? plasterTried() : {}), pieces: c.parts ? plasterPieces(c.parts) : c.T ? shellArgs(c.T).pieces.map(({ slice, ...p }) => p) : [] };
}
function boxSpec() {
  if (isPlaster(S.box?.method || "")) return plasterSpec();
  const b = { ...boxDefaults(), ...S.box }, x = b.parting === "auto" ? null : boxCuts().find((q) => q.c.id === b.parting);
  const { pour_at: at, ...rest } = b;
  return { ...rest, ...(at ? { pour_at: spotOnModel(at).toArray().map((v) => +v.toFixed(2)) } : {}), parting: x ? { point: x.inf.n.clone().multiplyScalar(x.inf.d).toArray(), normal: x.inf.n.toArray() } : null };
}
// the pour opening placed by hand is kept where it is on the scan as loaded. The engine says how the model was turned
// and sized since, so undo, saved layouts and opening the scan again all find it in its place
const scanFrame = () => new THREE.Matrix4().set(...(S.scan?.frame || [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]).flat());
const spotOnModel = (p) => new V3(...p).applyMatrix4(scanFrame());
const boxKey = () => JSON.stringify([boxSpec(), ADV.opt?.limits.filter((l) => (isPlaster(S.box?.method || "") ? /^(box|relief|plaster_[wkcd])/ : /^(box|block|relief)/).test(l.id)).map((l) => l.value), S.settings?.pour_d_mm, S.settings?.vent_d_mm, S.settings?.vent_min_mm3, S.settings?.bed_mm, S.settings?.bed_d_mm, S.settings?.bed_h_mm, boxSpec().parting ? 0 : S.spare]);
function boxTake(b) { // undo, a saved layout, or a scan opened again
  S.box = { ...boxDefaults(), ...b };
  boxRender();
  if (BOX.r) boxOpen();
}
function boxClear() { dispose(groups.box); groups.box.clear(); BOX.r = null; BOX.key = null; $("#tBoxRow").hidden = true; }
function boxReset(keep) { // the model changed: what was worked out is for the shape it had
  const was = !!BOX.r;
  spotPick(false); boxClear(); BOX.seq++; BOX.want = !!keep && (was || BOX.want); $("#boxApart").value = 0;
  if (!keep || !S.box) S.box = { ...boxDefaults(), ...S.scan?.layouts?.auto?.box };
  boxRender();
  if (BOX.want) setTimeout(boxOpen, 0);
}
function boxOpen() { // worked out again if anything it depends on changed
  if (!S.scan || curTab() !== "mold" || !(BOX.r || BOX.want)) return;
  if (busyNow()) { setTimeout(boxOpen, 400); return; }
  if (BOX.key !== boxKey()) boxAsk();
}
async function boxAsk() {
  if (!S.scan) return;
  if (!S.scan.watertight) { toast($("#scanWarnText").textContent); showTab("scan"); return; }
  const locked = isPlaster(S.box?.method || "") ? plasterCuts().locked : [];
  if (locked.length) { toast(`Pieces ${locked.map((i) => i + 1).join(", ")} cannot come off as set. Change one of their arrows on the Cuts tab.`); return; }
  const seq = ++BOX.seq, key = boxKey(), first = !BOX.r?.previews, kind = BOX.r?.kind;
  BOX.want = true;
  await withBusy(isPlaster(S.box?.method || "") ? "Working out the plaster pieces" : "Working out the mold box", async () => {
    let r;
    try { r = await api("/api/mold_box", { box: boxSpec() }); } catch (e) {
      if (/Still working/.test(e.message)) { setTimeout(() => { if (seq === BOX.seq) { BOX.key = null; boxOpen(); } }, 400); return; } // the engine is on something else just now
      boxClear(); BOX.want = false; boxRender(); refresh({ keepHandle: true }); throw e; }
    const geo = await Promise.all((r.previews || []).map((p) => loadSTL(p.url)));
    if (seq !== BOX.seq) return;
    boxClear(); BOX.r = r; BOX.key = key; BOX.want = false; BOX.pour = Math.min(BOX.pour, r.pours?.length || 1);
    (r.previews || []).forEach((p, i) => groups.box.add(boxMesh(p, geo[i], 0.3)));
    $("#tBoxRow").hidden = !r.previews;
    boxRender(); boxPlace(); renderOutliner(); refresh({ keepHandle: true });
    if (r.previews && (first || kind !== r.kind)) boxFrame(r);
    if (r.kind === "pieces" && ADV.r) { const a = await api("/api/advise", { peek: true, insert: insSpec() }); if (a.methods.length) advShow(a); } // its cost goes by these pieces now
  }, true);
}
function boxFrame(r) { // two halves: from the side the first one is poured on, over the bed
  frameGroup(groups.box);
  const back = Math.max(1, 1 / camera.aspect); // a narrow window needs more room
  if (r.kind !== "halves") { camera.position.sub(orbit.target).multiplyScalar(back).add(orbit.target); orbit.update(); return; }
  const n = new V3(...r.previews.find((p) => p.name === "RUBBER_1").pull), d = camera.position.distanceTo(orbit.target);
  camera.position.copy(orbit.target).addScaledVector(n.clone().addScaledVector(new V3(-n.y, n.x, 0), 0.55).setZ(0.4).normalize(), d * 0.82 * back); orbit.update();
}
const BOX_LOOK = { rubber: ["#4f9be0", 0.34], bed: ["#c9b27a", 1], filler: ["#6f7f93", 1], dam: ["#c9b27a", 1], plaster: ["#ece8dc", 1], catch: ["#e5674a", 1], air: ["#f0b070", 1], vent: ["#e6e08a", 1] };
function boxMesh(p, g, side = 1) {
  const [col, op] = BOX_LOOK[p.kind] || [/_BASE/.test(p.name) ? "#8592a1" : /_END/.test(p.name) ? "#5fa497" : "#5a8cc4", /_BASE/.test(p.name) ? 1 : side];
  const m = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: p.name === "RUBBER_2" ? "#957dcb" : col, roughness: 0.6, side: THREE.DoubleSide, transparent: op < 1, opacity: op, depthWrite: op >= 1 }));
  if (p.kind === "rubber" || p.kind === "plaster") Object.assign(m.material, { polygonOffset: true, polygonOffsetFactor: 2, polygonOffsetUnits: 2 }); // it lies right on the original
  if (p.kind === "catch" || p.kind === "air") { m.material.depthTest = false; m.renderOrder = 5; } // seen through the pieces: it is on their inside
  Object.assign(m.userData, { name: p.name, kind: p.kind, label: p.label, pull: new V3(...p.pull), op });
  if (op < 1) m.renderOrder = p.kind === "rubber" ? 2 : 3;
  return m;
}
function boxPlace() {
  const v = +$("#boxApart").value; $("#boxApartV").textContent = `${v} mm`;
  groups.box.children.forEach((m) => m.position.copy(m.userData.pull).multiplyScalar(v * (m.userData.kind === "rubber" ? 0.6 : 1)));
}
function boxVis() { // every frame, like the rest of the scene list
  if (!BOX) return;
  if (BOX.picking && !(S.step === "cut" && curTab() === "mold")) spotPick(false);
  groups.boxSpot.visible = !!(S.scan && S.box?.pour_at && S.step === "cut" && curTab() === "mold" && spotAsked() && !BOX.picking && !insViewOn() && !PIECES?.on);
  groups.box.visible = boxOn() && !BOX.picking;
  grid.visible = !groups.box.visible && !BOX.picking && !(S.step === "done" && S.build?.box && S.show !== "plates"); // its base goes under the floor
  if (!groups.box.visible) return;
  if (BOX.r.kind === "pieces") { plasterVis(); return; }
  const halves = BOX.r.kind === "halves", two = BOX.pour === 2;
  groups.box.children.forEach((m) => { m.visible = !halves || (two ? !["BOX_BED", "BOX_BASE_2"].includes(m.userData.name) : !["BOX_BASE_1", "BOX_BASE_2", "RUBBER_2"].includes(m.userData.name)); });
}
// one pour of a plaster mold: what stands in the box then, or with 0 the finished pieces alone
function plasterVis(r = BOX.r, k = BOX.pour, list = groups.box.children) {
  const done = new Set(r.pour_pieces.slice(0, k || undefined).flat().map((n) => `PLASTER_${n}`)), dams = new Set(k ? r.pour_dams[k - 1] : []);
  list.forEach((m) => { const u = m.userData; m.visible = u.kind === "plaster" ? done.has(u.name) : u.kind === "dam" ? dams.has(u.label.replace(/[ A-Z]+$/, "")) : u.kind === "catch" ? true : u.kind === "air" ? !k || r.pour_pieces[k - 1].includes(+u.name.slice(4)) : !!k; });
}
const boxMix = (p) => `${advL(p.l)} · ${advKg(p.kg)}`;
const plasterMix = (p) => `${advKg(p.kg)} plaster, ${advKg(p.water_kg)} water`;
function boxNumbers(r) {
  const rows = [], us = advUS();
  if (r.kind === "pieces") {
    if (r.pours.length > 1) r.pours.forEach((p, i) => rows.push([`Piece ${r.pour_pieces[i].join(" and ")}`, plasterMix(p)]));
    rows.push([r.pours.length > 1 ? "To mix, all" : "To mix", plasterMix(r.pours.reduce((a, p) => ({ kg: a.kg + p.kg, water_kg: a.water_kg + p.water_kg }), { kg: 0, water_kg: 0 }))]);
    const air = r.pour_air?.reduce((a, v) => a + v, 0) ?? 0;
    rows.push(["Waste included", `${+r.waste_pct}%`], ["Air caught in the pours", air ? `${+(air / 1000).toFixed(1)} cm³` : "none"], ...(r.saved_kg ? [["Plaster saved by the outside", `${advKg(r.saved_kg)} dry, ${advKg(r.lighter_kg)} off the finished mold`], ["Printed fillers", `${r.fillers.length}, held by ${advPlural(r.filler_screws, "screw")}`]] : []), ["Plaster pieces", r.pieces], ["Printed dams", r.dams.length || "none"], ["Keys", r.keys ? `${r.keys}, ${r.key_mm} mm across` : "none"]);
    if (r.off.length > 1) rows.push(["Come off in this order", r.off.map((q) => q.join(" and ")).join(", then ")]);
    rows.push(["Box, outside", `${r.box_mm.join(" × ")} mm`], ["Pour opening", r.plug ? "printed plug" : "through the base"], ["Original held by", r.screws ? `${advPlural(r.screws, "screw")}, ${r.screw_mm} mm holes` : "glue"],
      ["Wet plaster can lift it with", `up to ${advKg(r.lift_kg)}`], ["Clamp with", `${advPlural(r.straps, "strap")}, ${r.strap_mm} mm round, or ${r.rods} threaded rods, 1/4 in or M6, longer than ${r.rod_mm} mm`]);
    return rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
  }
  if (r.pours.length > 1) r.pours.forEach((p, i) => rows.push([`To mix, ${i ? "second" : "first"} half`, boxMix(p)]));
  rows.push([r.pours.length > 1 ? "To mix, both" : "To mix", boxMix(r.pours.reduce((a, p) => ({ l: a.l + p.l, kg: a.kg + p.kg }), { l: 0, kg: 0 }))]);
  rows.push(["Waste included", `${+r.waste_pct}%`], ["Box, outside", `${r.box_mm.join(" × ")} mm`]);
  if (r.kind === "halves") rows.push(["Overhang at the cut", `${r.overhang_pct}%`], ["Keys", r.keys ? `${r.keys}, ${r.key_mm} mm across` : "none"]);
  if (r.kind !== "face") rows.push(["Pour opening", `${{ hand: "placed by hand, ", suggested: "suggested place, " }[r.pour?.by] || ""}${r.plug ? "printed plug" : "through the base"}`], ["Air vents", r.vents || "none"]);
  if (r.kind === "block") rows.push(["Cut line", r.cut ? "down one side" : "none"]);
  rows.push(["Original held by", r.screws ? `${advPlural(r.screws, "screw")}, ${r.screw_mm} mm holes` : "glue"], ["Rubber can lift it with", `up to ${advKg(r.lift_kg)}`]);
  rows.push(["Clamp with", `${advPlural(r.straps, "strap")}, ${r.strap_mm} mm round, or ${r.rods} threaded rods, 1/4 in or M6, longer than ${r.rod_mm} mm`]);
  return rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
}
function boxRender() {
  if (!BOX || !S.box) return;
  const r = BOX.r, b = S.box, kind = b.kind === "auto" ? r?.kind : b.kind, spec = r?.spec;
  const press = (id, v) => $$(`#${id} button`).forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.v === String(v))));
  press("boxMethod", b.method); press("boxKind", kind); press("boxHold", b.hold);
  press("boxCut", b.cut === "auto" ? (r?.kind === "block" ? (r.cut ? "side" : "none") : "") : b.cut); press("boxPour", BOX.pour);
  $$("#boxKind button").forEach((x) => { x.title = r?.fit?.[x.dataset.v]?.why || ""; });
  $("#boxVents").checked = b.vents;
  for (const [id, k] of [["box_t_mm", "wall_mm"], ["box_o_mm", "depth_mm"]]) { const v = b[k] ?? spec?.[k] ?? boxStart(b.method); if (v != null) $("#" + id).value = v; }
  const pl = isPlaster(b.method);
  $("#boxKindRow").hidden = $("#boxDepthRow").hidden = pl; $("#boxWallName").textContent = pl ? "Plaster wall (mm)" : "Rubber wall (mm)"; $("#box_t_mm").min = pl ? 10 : 3; $("#box_t_mm").max = pl ? 200 : 100;
  $("#boxShow").textContent = pl ? "Show the plaster pieces" : "Show the box"; $("#boxBuild").textContent = pl ? "Build box and dams" : "Build mold box";
  $("#boxSpotRow").hidden = !spotAsked(); spotRender();
  if (pl) { boxRenderPlaster(r); return; }
  $("#boxPour").innerHTML = '<button type="button" data-v="1">First pour</button><button type="button" data-v="2">Second pour</button>'; BOX.pour = BOX.pour === 2 ? 2 : 1; press("boxPour", BOX.pour); $("#boxBuild").disabled = false;
  $("#boxPlasterRow").hidden = $("#boxOutsideRow").hidden = true;
  $("#boxPartRow").hidden = kind !== "halves"; $("#boxCutRow").hidden = kind !== "block"; $("#boxVentRow").hidden = !kind || kind === "face";
  const cuts = boxCuts();
  $("#boxPart").innerHTML = `<button type="button" data-v="auto">Best upright cut</button>` + cuts.map((x) => `<button type="button" data-v="${x.c.id}">Cut ${x.i + 1}</button>`).join("");
  press("boxPart", cuts.some((x) => x.c.id === b.parting) ? b.parting : "auto");
  const f = r && kind ? r.fit?.[kind] : null;
  $("#boxWhy").innerHTML = !r ? "" : r.unsuited && !r.pour?.bad ? `<li class="stop"><span>${advText(r.unsuited)}</span></li>` : f ? `<li class="${f.fit === "suited" ? "good" : "less"}"><span>${advText(f.why)}</span></li>` : "";
  $("#boxShow").hidden = !!r; $("#boxOut").hidden = !r?.pours;
  $("#boxSum").textContent = r?.pours ? `${BOX_KIND[r.kind].toLowerCase()} · ${advL(r.pours.reduce((a, p) => a + p.l, 0))}` : "";
  if (!r?.pours) return;
  $("#boxPourRow").hidden = r.kind !== "halves";
  $("#boxKv").innerHTML = boxNumbers(r);
  const notes = [...r.notes, ...boxTooBig(r)];
  $("#boxNotes").innerHTML = notes.map((t) => `<li class="less"><span>${advText(t)}</span></li>`).join("");
}
function boxRenderPlaster(r) {
  const c = S.T ? plasterCuts() : null, press = (id, v) => $$(`#${id} button`).forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.v === String(v))));
  $("#boxPartRow").hidden = $("#boxCutRow").hidden = $("#boxVentRow").hidden = true;
  if (S.box.wall_mm == null && !r) $("#box_t_mm").value = ADV.opt?.limits.find((l) => l.id === "plaster_wall_mm")?.value ?? 40;
  $("#boxPlasterRow").hidden = !c?.both; press("boxPlasterCuts", c?.from); $("#boxOutsideRow").hidden = false; press("boxOutside", S.box.outside || "block");
  $("#boxWhy").innerHTML = !r ? "" : r.stop.length ? r.stop.map((t, i) => `<li class="stop"><span>${i ? "" : "<b>Not ready.</b> "}${advText(t)}</span></li>`).join("") : `<li class="good"><span>${r.pieces > 1 ? "Every piece comes straight off the original and off the other pieces." : "The mold lifts straight off the original."}</span></li>`;
  $("#boxShow").hidden = !!r; $("#boxOut").hidden = !r?.pours;
  $("#boxSum").textContent = r?.pours ? `${advPlural(r.pieces, "plaster piece")}${r.ready ? "" : " · not ready"}` : "";
  if (!r?.pours) return;
  $("#boxPourRow").hidden = false;
  $("#boxPour").innerHTML = r.pours.map((p, i) => `<button type="button" data-v="${i + 1}">${r.pours.length > 1 ? `Pour ${i + 1}` : "In the box"}</button>`).join("") + '<button type="button" data-v="0">Finished pieces</button>';
  press("boxPour", BOX.pour); $("#boxKv").innerHTML = boxNumbers(r); $("#boxBuild").disabled = !r.ready;
  $("#boxNotes").innerHTML = [...r.notes, ...boxTooBig(r)].map((t) => `<li class="less"><span>${advText(t)}</span></li>`).join("");
}
const boxTooBig = (r) => (!r.too_big?.length ? [] : [S.settings.split_big_pieces !== false ? `${r.too_big.join(", ")} ${r.too_big.length > 1 ? "are" : "is"} bigger than your printer, so ${r.too_big.length > 1 ? "they get" : "it gets"} split. Sides and ends overlap at their joints, and a base gets a strip over each. Glue every joint over its whole surface so it does not leak.`
  : `${r.too_big.join(", ")} will not fit your printer. Turn on Split shell pieces under Settings, Printer & cutting.`]);
// ---- the pour opening, placed by clicking the model
const spotAsked = () => !isPlaster(S.box?.method || "") && (S.box?.kind === "auto" ? BOX.r?.kind : S.box?.kind) !== "face" && BOX.r?.pour?.by !== "spouts";
function spotRender() {
  const at = S.box?.pour_at, hand = $("#boxSpot [data-v=hand]");
  $("#boxSpot [data-v=auto]").setAttribute("aria-pressed", String(!at && !BOX.picking)); hand.setAttribute("aria-pressed", String(!!at || !!BOX.picking));
  $("#boxSpotWhy").innerHTML = at && !BOX.picking && BOX.r?.unsuited && BOX.r.pour?.bad ? `<li class="stop"><span>${advText(BOX.r.unsuited)}</span></li>` : "";
  hand.textContent = BOX.picking ? "Click the model…" : at ? "Placed by hand" : "Place on model"; hand.title = at && !BOX.picking ? "Click to choose another place" : "";
  const g = groups.boxSpot; dispose(g); g.clear();
  if (!at || !S.scan) return;
  const d = +S.settings?.pour_d_mm || 20, bad = BOX.r?.unsuited && BOX.r.pour?.bad;
  const look = new THREE.MeshBasicMaterial({ color: bad ? "#e5674a" : "#4f9be0", depthTest: false, transparent: true, side: THREE.DoubleSide });
  const ring = new THREE.Mesh(new THREE.RingGeometry(d / 2 - Math.max(0.8, d / 14), d / 2, 48), look), dot = new THREE.Mesh(new THREE.CircleGeometry(d / 12, 24), look);
  ring.renderOrder = dot.renderOrder = 6; g.add(ring, dot); g.position.copy(spotOnModel(at)).add(new V3(0, 0, -0.5));
}
function spotPick(on) {
  if (!!BOX.picking === on) return;
  BOX.picking = on; canvas.style.cursor = on ? "crosshair" : "";
  if (on) { // the base is what it goes on, so look at the model from below
    BOX.view = [camera.position.clone(), orbit.target.clone()];
    const c = center().setZ(S.scan.dims[2] * 0.2);
    camera.position.copy(c).add(new V3(0.3, -0.55, -1).normalize().multiplyScalar(size() * 2.1 * Math.max(1, 1 / camera.aspect))); orbit.target.copy(c); orbit.update();
    if (innerWidth < 760) scrollTo(0, 0);
    toast("Click a spot that faces the base.", true);
  } else if (BOX.view) { camera.position.copy(BOX.view[0]); orbit.target.copy(BOX.view[1]); orbit.update(); BOX.view = null; }
  spotRender(); if (S.T) refresh({ keepHandle: true });
}
canvas.addEventListener("pointerdown", (e) => {
  if (!BOX.picking || !latexMesh || e.button !== 0) return;
  setRay(e);
  const hit = ray.intersectObject(latexMesh, false)[0];
  if (!hit) return;
  e.stopImmediatePropagation(); e.preventDefault();
  const at = hit.point.clone().applyMatrix4(scanFrame().invert()).toArray().map((v) => +v.toFixed(4)), shown = !!BOX.r;
  spotPick(false); boxSet({ pour_at: at });
  if (!shown) boxAsk();
}, true);
addEventListener("keydown", (e) => { if (e.key === "Escape" && BOX.picking) { spotPick(false); e.stopImmediatePropagation(); } }, true);
$("#boxSpot").addEventListener("click", (e) => {
  const v = e.target.dataset?.v; if (!v || !S.scan) return;
  if (v === "hand") { spotPick(!BOX.picking); return; }
  spotPick(false);
  if (S.box?.pour_at) boxSet({ pour_at: null });
});
const boxStart = (m) => ADV.r?.methods.find((x) => x.id === m)?.amount.thickness_mm; // the method's own wall, once the advisor has it
function boxSet(v) { // one choice changed
  if (!S.scan) return;
  mark(Object.keys(v)[0] + "box"); S.box = { ...boxDefaults(), ...S.box, ...v };
  autosaveSoon(); boxRender();
  if (BOX.r) boxAsk();
}
function boxShowPanel() { const d = $("#boxPanel"); d.open = true; setTimeout(() => d.scrollIntoView({ block: "start" }), 60); }
function boxFrom(method) { // from the advisor: this rubber, its own wall, the kind it recommends
  boxShowPanel();
  mark("box"); S.box = { ...boxDefaults(), hold: S.box?.hold || "screws", method };
  autosaveSoon(); boxRender(); boxAsk();
}
$("#boxMethod").addEventListener("click", (e) => { const v = e.target.dataset?.v; if (v && v !== S.box?.method) boxSet({ method: v, wall_mm: null, depth_mm: null }); });
$("#boxKind").addEventListener("click", (e) => { const v = e.target.dataset?.v; if (!v) return; boxSet({ kind: v }); if (!BOX.r) boxAsk(); });
$("#boxHold").addEventListener("click", (e) => { const v = e.target.dataset?.v; if (v && v !== S.box?.hold) boxSet({ hold: v }); });
$("#boxCut").addEventListener("click", (e) => { const v = e.target.dataset?.v; if (v) boxSet({ cut: v }); });
$("#boxPart").addEventListener("click", (e) => { const v = e.target.dataset?.v; if (v) boxSet({ parting: v === "auto" ? v : +v }); });
$("#boxPour").addEventListener("click", (e) => { const v = e.target.dataset?.v; if (v) { BOX.pour = +v; boxRender(); } });
$("#boxOutside").addEventListener("click", (e) => { const v = e.target.dataset?.v; if (v && v !== (S.box?.outside || "block")) boxSet({ outside: v }); });
$("#boxPlasterCuts").addEventListener("click", (e) => { const v = e.target.dataset?.v; if (v) boxSet({ cuts: v }); });
$("#boxVents").addEventListener("change", (e) => boxSet({ vents: e.target.checked }));
[["box_t_mm", "wall_mm"], ["box_o_mm", "depth_mm"]].forEach(([id, k]) => $("#" + id).addEventListener("change", (e) => {
  const bad = badNumber(e.target);
  if (bad) { toast(bad); boxRender(); return; }
  boxSet({ [k]: +(+e.target.value).toFixed(3) });
}));
$("#boxShow").onclick = boxAsk;
$("#boxApart").addEventListener("input", boxPlace);
$("#tBox").addEventListener("change", () => refresh({ keepHandle: true }));
$("#boxBuild").onclick = () => {
  const tab = tabNow();
  api("/api/build", { cuts: [], settings: S.settings, box: boxSpec() }).then((j) => {
    if (tab) { tab.job = j; tab.unseen = false; }
    renderTabs(); pollBuilds();
    if (j.place) toast(`${j.place === 1 ? "1 build is" : `${j.place} builds are`} ahead of this one. It starts by itself; you can keep working.`, true);
  }).catch((e) => toast(e.message));
};
// ---- the built box, on the Build step
function boxFit() { if (S.build?.box) frameGroup(groups.pieces); else viewFrom("fit"); } // a box stands well outside the model
// the original and the rubber wait for With rubber; the bed has no place once the second half is poured
function boxHides(u) {
  if (S.step !== "done" || !S.build?.box) return false;
  if (S.build.box.kind === "pieces") return S.show === "latex" ? u.kind === "dam" : u.kind === "plaster"; // a dam has the place of a piece
  return S.show === "latex" ? u.name === "BOX_BED" : u.kind === "rubber";
}
function boxDoneLabels(on) {
  $("#doneTools [data-show=shell]").textContent = on ? "Mold box" : "Shell";
  $("#filesShellHead").textContent = on ? "Mold box" : "Shell";
  $("#openBambu").textContent = on ? "Open mold box" : "Open shell";
  $("#sendShell").textContent = on ? "Send mold box to printers" : "Send shell to printers";
  $("#backCuts").textContent = on ? "Back to the mold box" : "Back to cuts";
  $("#openSlices").hidden = on; $("#doneTools [data-show=slices]").hidden = on; $("#doneTools [data-show=flange]").hidden = true;
  $("#openBambu").style.gridColumn = on ? "1 / -1" : "";
}
async function showBoxBuild(res) {
  const b = res.box, geo = await Promise.all(res.previews.filter((p) => p.kind !== "original").map((p) => loadSTL(p.url)));
  res.previews.filter((p) => p.kind !== "original").forEach((p, i) => {
    const m = boxMesh(p, geo[i]);
    if (b.kind === "halves" && /^BOX_BASE_2/.test(p.name)) m.userData.aside = m.userData.pull.clone().multiplyScalar(b.box_mm[2]); // clear of the bed, which has its place first
    groups.pieces.add(m);
  });
  spread(); drawPlates(res); boxDoneLabels(true);
  const put = (id, list) => fileList(id, list, res.name);
  put("#filesFirst", []); put("#filesInsert", []);
  put("#filesShell", res.files.filter((f) => /\.3mf$/.test(f.name) && !/assembled/.test(f.name)));
  put("#filesOther", res.files.filter((f) => /\.stl$|assembled/.test(f.name)));
  $("#doneTools [data-show=shell]").hidden = false; $("#doneTools [data-show=plates]").hidden = false;
  $("#doneTools [data-show=latex]").textContent = b.kind === "pieces" ? "With plaster" : "With rubber";
  $("#openBambu").hidden = $("#sendShell").hidden = false; $("#buildNow").hidden = $("#shellNext").hidden = true;
  $("#doneTitle").textContent = `Mold box built in ${res.seconds} s`;
  $("#doneSub").textContent = `${BOX_KIND[b.kind]}, ${b.material.toLowerCase()}, ${advPlural(res.pieces, "part")}`;
  const bad = res.open_pieces || [], air = res.split_pieces.flatMap((s) => s.supports || []);
  $("#doneWarn").hidden = !bad.length;
  $("#doneWarn").textContent = bad.length ? `${bad.join(", ")} did not come out closed, so do not print ${bad.length === 1 ? "it" : "them"}. Change the ${b.kind === "pieces" ? "plaster" : "rubber"} wall a little and build again.` : "";
  $("#doneKv").innerHTML = (b.kind === "pieces" ? `<dt>Plaster</dt><dd>${b.spec.wall_mm} mm wall, at its thinnest</dd>` : `<dt>Rubber</dt><dd>${b.spec.wall_mm} mm wall, ${b.spec.depth_mm} mm deep</dd>`) + boxNumbers(b) +
    `<dt>Fits your printer</dt><dd class="${res.fits_plate ? "good" : "bad"}">${res.fits_plate ? "yes" : "no"}</dd><dt>Plates</dt><dd>${res.plates.length}</dd>` +
    (res.split_pieces.length ? `<dt>Split to fit</dt><dd>${res.split_pieces.map((s) => `${maskEsc(s.piece)} into ${s.parts}, ${s.lap_mm ? `overlapping ${+s.lap_mm} mm` : s.strips ? `joined by ${advPlural(s.strips, "strip")}` : s.pegs ? advPlural(s.pegs, "peg") : "no room for pegs"}`).join("; ")}.</dd>` : "");
  const has = (k) => res.split_pieces.some((s) => s[k]), glue = [ // the split parts come first
    has("lap_mm") && "Sides and ends: lay the parts with the overlap on the outside down first, and spread glue over the whole overlap.",
    has("strips") && "Bases: glue the parts edge to edge on a flat table, inner face up. Then glue the strips into the channels over the joints.",
    res.split_pieces.some((s) => !s.lap_mm && !s.strips) && "Glue the other joints over their whole surface, so nothing leaks.",
    air.length && `Print ${air.join(", ")} with supports.`].filter(Boolean);
  $("#doneOrder").innerHTML = (glue.length ? `<h2>Glue the split parts</h2><ul class="adv-list">${glue.map((t) => `<li class="less"><span>${advText(t)}</span></li>`).join("")}</ul>` : "") + `<h2>Order of work</h2><ol class="adv-list steps-list">${b.steps.map((t) => `<li><span>${advText(t)}</span></li>`).join("")}</ol>` +
    (b.notes.length ? `<h2>Watch for</h2><ul class="adv-list">${b.notes.map((t) => `<li class="less"><span>${advText(t)}</span></li>`).join("")}</ul>` : "");
  showFolder(res.folder);
  renderOutliner();
}

// ------------------------------------------------------------ places seams keep off
// Marked by hand on the model, with a click or by brushing over it: a face, or
// whatever else must not have a seam. They are part of the layout and stay where
// they are on the scan as loaded (as the pour opening does), so turning, sizing,
// undo and opening the scan again find them in place. Every request takes them to
// the engine (api), and what the screen looks for itself goes by spareMarks().
var SPARE = { picking: false, stroke: null, parts: new Map(), key: "", marks: [] }; // var: the render loop and showScan run before this line
const spareNow = () => placesAt(S.spare || [], S.scan?.frame || [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]);
const sparePart = (tri, kind, d, off) => { // each disc is worked out once for each surface
  const key = `${kind}|${off}|${d.map((v) => v.toFixed(2)).join()}`;
  if (!SPARE.parts.has(key)) { if (SPARE.parts.size > 3000) SPARE.parts.clear(); SPARE.parts.set(key, discPart(tri, d, off)); }
  return SPARE.parts.get(key);
};
function spareMarks() { // [{id, pts, area}] on the model itself, as crossing() takes them
  if (!S.spare?.length || !latexTri) return [];
  const key = JSON.stringify([S.spare, S.scan?.frame]);
  if (SPARE.key !== key) {
    SPARE.key = key;
    SPARE.marks = spareNow().map((q) => {
      const parts = q.discs.map((d) => sparePart(latexTri, "model", d, 0)), all = parts.reduce((n, p) => n + p.pts.length / 3, 0), step = Math.max(1, Math.floor(all / 4000)), pts = [];
      parts.forEach((p) => { for (let i = 0; i < p.pts.length; i += 3 * step) pts.push(p.pts[i], p.pts[i + 1], p.pts[i + 2]); });
      return { id: q.id, pts: Float32Array.from(pts), area: spareArea(q, parts) };
    });
  }
  return SPARE.marks;
}
function spareArea(q, parts) { // discs along a stroke lie over one another: a triangle counts for the first disc it is in
  let a = 0;
  parts.forEach((p, k) => {
    const n = p.pts.length / 3; if (!n) return;
    let own = 0;
    for (let i = 0; i < p.pts.length; i += 3) if (!q.discs.slice(0, k).some((d) => (p.pts[i] - d[0]) ** 2 + (p.pts[i + 1] - d[1]) ** 2 + (p.pts[i + 2] - d[2]) ** 2 < d[6] ** 2)) own++;
    a += p.area * own / n;
  });
  return a;
}
const spareOff = () => (outMesh && outMesh !== latexMesh ? (+S.scan?.skin?.thickness_mm || 0) + (+S.scan?.skin?.clearance_mm || 0) : 0);
function spareDraw() { // the marks on the model, and on the planned skin where that covers it
  const g = groups.spare; if (!g) return;
  dispose(g); g.clear();
  $("#tSpareRow").hidden = !S.spare?.length;
  if (!S.spare?.length || !latexTri) return;
  const off = spareOff();
  for (const [kind, tri, by] of [["model", latexTri, 0], ...(off ? [["skin", EDGES?.plain?.tri || outTri, off]] : [])]) {
    const parts = spareNow().flatMap((q) => q.discs.map((d) => sparePart(tri, kind === "model" ? kind : outMesh.uuid, d, by).pos)), all = new Float32Array(parts.reduce((n, p) => n + p.length, 0));
    let k = 0; parts.forEach((p) => { all.set(p, k); k += p.length; });
    const geo = new THREE.BufferGeometry(); geo.setAttribute("position", new THREE.BufferAttribute(all, 3)); geo.computeVertexNormals();
    const m = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ color: "#4fb3bf", roughness: 0.7, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -3, polygonOffsetUnits: -3 }));
    m.userData.kind = kind; m.renderOrder = 1; g.add(m);
  }
}
function spareVis() { // every frame, like the rest of the scene list
  const g = groups.spare; if (!g?.children.length) return;
  g.visible = S.step === "cut" && curTab() !== "mask" && !insViewOn() && ($("#tSpare").checked || SPARE.picking);
  const skin = !!(outMesh && outMesh !== latexMesh && groups.skin.visible && outMesh.visible);
  g.children.forEach((m) => { m.visible = (m.userData.kind === "skin") === skin; m.scale.copy(groups.latex.scale); });
}
const spareCrossed = () => { // "Cut 1 crosses place 2. Cut 3 crosses places 1 and 2."
  const T = S.T; if (!T?.crossed?.length) return "";
  return T.crossed.map(([, ids], i) => (ids.length ? `Cut ${i + 1} crosses ${saidPlaces(ids)}.` : "")).filter(Boolean).join(" ");
};
function spareSay() { // under the list: which cuts run across what is marked
  const box = $("#spareWhy"); if (!box) return;
  const has = S.spare?.length && S.cuts.length, said = has ? spareCrossed() : "", wait = has && EDGES?.wait && S.two?.line !== "flat" && twoMore().length === 0;
  const html = !has ? "" : wait ? `<li><span>The parting line is being worked out.</span></li>` : said ? `<li class="less"><span>${said} Find best first cut, Slice automatically and Suggest a parting cut look for cuts that keep off.</span></li>` :
    `<li class="good"><span>Every cut keeps off ${S.spare.length > 1 ? "the marked places" : "the marked place"}.</span></li>`;
  if (box.innerHTML !== html) box.innerHTML = html;
}
function spareSuggested(sg, what) { // a suggested cut that could not keep off, or that costs something
  const k = sg?.kept_off; if (!k) return;
  if (k.crossed.length) toast(`No ${what} that was tried keeps off every marked place. This one crosses ${saidPlaces(k.crossed)}.`);
  else if (sg.overhang_pct - k.free_pct >= 0.5) toast(`This cut keeps off the marked ${S.spare.length > 1 ? "places" : "place"}. It leaves ${slicePct(sg.overhang_pct)} overhang. The best cut without the mark${S.spare.length > 1 ? "s" : ""} leaves ${slicePct(k.free_pct)}.`, true);
}
function spareRender() {
  const n = S.spare?.length || 0, on = SPARE.picking;
  $("#spareSum").textContent = n ? `${n} marked` : "";
  $("#sparePick").textContent = on ? "Done" : n ? "Mark another place" : "Mark a place"; $("#sparePick").setAttribute("aria-pressed", String(on));
  $("#spareHow").hidden = !on;
  $("#spareList").innerHTML = spareMarks().map((q) => `<div class="spare-row"><span>Place ${q.id}</span><span class="mono faint">${(q.area / 100).toFixed(q.area < 1000 ? 1 : 0)} cm²</span><button type="button" class="btn sm" data-spare="${q.id}" aria-label="Remove place ${q.id}">Remove</button></div>`).join("") +
    (n > 1 ? `<button type="button" class="btn sm" id="spareNone">Remove all</button>` : "");
  spareSay();
}
function spareTake(v) { // undo, a saved layout, or a scan opened again
  const was = JSON.stringify(S.spare || []);
  S.spare = JSON.parse(JSON.stringify(v || []));
  if (JSON.stringify(S.spare) !== was) spareChanged(true);
}
function spareReset(keep) { // the model changed: turned and sized it keeps its places, another scan brings its own
  sparePick(false);
  if (!keep || !S.spare) S.spare = JSON.parse(JSON.stringify(S.scan?.layouts?.auto?.spare || []));
}
function spareChanged(quiet) { // what was worked out with other places is put right
  spareDraw(); spareRender();
  if (ADV?.r) { ADV.again = S.scan?.name; if (!SPARE.picking) advReset(); else SPARE.advice = true; }
  if (quiet) return;
  if (S.T) refresh({ keepHandle: true });
  if (!SPARE.picking) spareAfter();
}
function spareAfter() { // a flange or a box shown for the places as they were is worked out again
  if (SPARE.advice) { SPARE.advice = false; ADV.again = S.scan?.name; advReset(); }
  boxRender(); twoRender(); boxOpen(); twoOpen();
}
function sparePick(on) {
  if (SPARE.picking === on) return;
  SPARE.picking = on; SPARE.stroke = null; canvas.style.cursor = on ? "crosshair" : ""; maskRing(null, null);
  if (on && innerWidth < 760) scrollTo(0, 0);
  if (!latexMesh) return;
  spareRender(); if (S.T) refresh({ keepHandle: true });
  if (!on) spareAfter();
}
const spareSize = () => clamp(+$("#spare_mm").value || 30, 2, 1000);
function spareHit(xy) { // the place on the model under the pointer, through the planned skin where that covers it
  const r = canvas.getBoundingClientRect();
  ray.setFromCamera(new THREE.Vector2(xy[0] / r.width * 2 - 1, -(xy[1] / r.height) * 2 + 1), camera);
  const at = ray.intersectObject(latexMesh, false)[0]; if (at) return at;
  const off = spareOff(), over = off && ray.intersectObject(outMesh, false)[0]; // past the edge of the original, but on its skin
  if (!over) return null;
  const n = over.face.normal.clone().negate(), back = new THREE.Raycaster(over.point.clone(), n, 0, 4 * off);
  back.layers.enableAll();
  return back.intersectObject(latexMesh, false)[0] || null;
}
function spareAdd(hit) {
  const r = spareSize() / 2, k = SPARE.stroke, p = hit.point, last = k.last;
  if (last && last.distanceTo(p) < 0.4 * r) return;
  let q = S.spare.find((x) => x.id === k.id);
  if (q && q.discs.length >= 400) return;
  const inv = scanFrame().invert(), n = hit.face.normal.clone(), at = p.clone().applyMatrix4(inv), f = Math.cbrt(Math.abs(inv.determinant()));
  if (n.dot(ray.ray.direction) > 0) n.negate(); // a face the wrong way round in the file
  n.transformDirection(inv);
  if (!q) S.spare = [...S.spare, q = { id: k.id, discs: [] }];
  q.discs.push([...at.toArray(), ...n.toArray(), r * f].map((v) => +v.toFixed(4)));
  k.last = p.clone();
  spareDraw();
}
canvas.addEventListener("pointerdown", (e) => {
  if (!SPARE.picking || !latexMesh || e.button !== 0 || e.shiftKey) return;
  const xy = screenXY(e), hit = spareHit(xy);
  if (!hit) return; // beside the model: turn the view as usual
  e.stopImmediatePropagation(); e.preventDefault();
  const p = hit.point, on = spareNow().find((q) => q.discs.some((d) => (d[0] - p.x) ** 2 + (d[1] - p.y) ** 2 + (d[2] - p.z) ** 2 < d[6] ** 2)); // from within a place that place grows
  if (!on && (S.spare || []).length >= 20) { toast("There can be 20 marked places at most. Remove one first."); return; }
  orbit.enabled = false; canvas.setPointerCapture(e.pointerId);
  mark(null);
  S.spare = JSON.parse(JSON.stringify(S.spare || []));
  SPARE.stroke = { id: on ? on.id : Math.max(0, ...S.spare.map((q) => q.id)) + 1, xy, last: null };
  spareAdd(hit); spareRing(xy, hit);
}, true);
function spareRing(xy, hit) { const was = [MASK.size, MASK.brush]; MASK.size = spareSize() / 2; MASK.brush = "add"; maskRing(xy, hit); [MASK.size, MASK.brush] = was; }
canvas.addEventListener("pointermove", (e) => {
  if (!SPARE.picking || !latexMesh) return;
  const xy = screenXY(e), k = SPARE.stroke;
  if (!k) { if (!e.buttons) spareRing(xy, spareHit(xy)); return; }
  const steps = Math.max(1, Math.ceil(Math.hypot(xy[0] - k.xy[0], xy[1] - k.xy[1]) / 6)); // a quick stroke leaves no gaps
  let hit = null;
  for (let s = 1; s <= steps; s++) { hit = spareHit([k.xy[0] + (xy[0] - k.xy[0]) * s / steps, k.xy[1] + (xy[1] - k.xy[1]) * s / steps]); if (hit) spareAdd(hit); }
  k.xy = xy; spareRing(xy, hit);
}, true);
const spareEnd = (e) => { if (!SPARE.stroke) return; SPARE.stroke = null; orbit.enabled = true; canvas.releasePointerCapture?.(e.pointerId); e.stopImmediatePropagation(); spareChanged(); };
canvas.addEventListener("pointerup", spareEnd, true);
canvas.addEventListener("pointercancel", spareEnd, true);
canvas.addEventListener("pointerleave", () => { if (SPARE.picking && !SPARE.stroke) maskRing(null, null); });
addEventListener("keydown", (e) => { if (e.key === "Escape" && SPARE.picking) { sparePick(false); e.stopImmediatePropagation(); } }, true);
$("#sparePick").onclick = () => sparePick(!SPARE.picking);
$("#spareList").addEventListener("click", (e) => {
  const id = +e.target.dataset?.spare, all = e.target.id === "spareNone"; if (!id && !all) return;
  mark(null); S.spare = all ? [] : S.spare.filter((q) => q.id !== id); spareChanged();
});
function sparePlace(t) { // one panel, on the two tabs it matters on
  if (SPARE.picking && t !== "cuts" && t !== "mold") sparePick(false);
  const slot = $(`[data-spare-slot="${t}"]`); if (slot) slot.append($("#sparePanel"));
}

// ------------------------------------------------------------ two-piece skin
// A skin brushed in two halves against a printed flange. The choice is part of
// the layout; the engine works out the flange, both halves and the rubber, and
// this shows them round the original. The cuts go on working from the planned
// skin itself: the room for the edges is added by the engine when it builds.
var TWO = { r: null, key: null, seq: 0, stage: 1 }; // var: the render loop and showScan run before this line
const twoDefaults = () => ({ on: false, cut: null, line: "shape", more: [] }); // more: the cuts that part one side again
const twoKept = (v) => (v?.on && !v.line ? { ...v, line: "flat" } : v); // from before the parting line could follow the shape
function twoOn() { return !!(TWO?.r?.previews && S.step === "cut" && curTab() === "mold" && $("#tTwo").checked && !insViewOn() && !boxOn() && !handOn()); }
// the cut the halves part along: the one picked, else the first that runs right through and stands upright, else one that leans (it says so)
const twoCuts = () => boxCuts().filter((x) => x.c.kind !== "level");
const twoPick = () => { const c = twoCuts(); return c.find((x) => x.c.id === S.two?.cut) || c.find((x) => Math.abs(x.inf.n.z) < 0.01) || c[0] || null; };
// a cut that can be a second seam: upright, square on the parting cut, and right through one side of it. side: 1 or -1
function twoSeams() {
  const p = twoPick(); if (!p || !S.T) return [];
  return S.cuts.map((c, i) => ({ c, i, inf: S.T.info[i] })).filter((x) => x.inf?.valid && x.c.kind !== "level" && x.inf.scopeHs.length === 1 && x.inf.scopeHs[0].cut === p.c.id && Math.abs(x.inf.n.z) < 0.01 && Math.abs(x.inf.n.dot(p.inf.n)) < 0.035)
    .map((x) => ({ ...x, side: x.inf.scopeHs[0].n.dot(p.inf.n) > 0 ? 1 : -1 }));
}
function twoMore() { // the ones picked, at most one for each side
  const got = [], all = twoSeams();
  for (const id of S.two?.more || []) { const x = all.find((q) => q.c.id === id); if (x && !got.some((q) => q.side === x.side)) got.push(x); }
  return got;
}
const twoCount = () => (S.two?.on ? 2 + twoMore().length : 1);
const seamSpec = (x) => ({ point: x.inf.n.clone().multiplyScalar(x.inf.d).toArray(), normal: x.inf.n.toArray(), side: x.side });
function twoSpec() { // what a build gets, or null
  const x = S.two?.on && S.scan && skinIs() ? twoPick() : null;
  return x ? { point: x.inf.n.clone().multiplyScalar(x.inf.d).toArray(), normal: x.inf.n.toArray(), line: S.two.line === "flat" || contourStyle() ? "flat" : "shape", ...(twoMore().length ? { more: twoMore().map(seamSpec) } : {}) } : null; // the strips of a contour shell run along flat cuts
}
const twoKey = (spec = twoSpec()) => JSON.stringify([spec, skinIs() ? [S.scan.skin.thickness_mm, S.scan.skin.clearance_mm, S.scan.skin.material] : 0, ADV.opt?.limits.filter((l) => /^(flange_|thin_skin|waste)/.test(l.id)).map((l) => l.value),
  ...["flange_w_mm", "flange_t_mm", "flange_gap_mm", "bed_mm", "bed_d_mm", "bed_h_mm", "draft_deg", "pour_extend_mm", "pour_flare_deg"].map((k) => S.settings?.[k]), spec?.line === "shape" && !spec.more ? S.spare : 0]);
// ---- the rubber edges on the Cuts tab
// With the two-piece skin on, what catches is counted on the skin with its
// edges and keys, the surface the engine carves the shell round. The engine
// makes it a moment after the parting cut stops moving; until then, and where
// no flange can be made, the skin alone is counted, and the note says so.
var EDGES = { key: "", skin: null, plain: null, bend: null, wait: false, why: null, spec: null, timer: 0, off: [] }; // skin: the plain skin's mesh while the one with edges stands in for it
const edgesOn = () => !!EDGES?.skin;
const edgeKey = (spec) => `${S.scan?.name}|${twoKey(spec)}`;
async function edgesOf(spec) { // the skin parted along this cut with its edges on: { mesh, tri, bins } or { why }
  const key = edgeKey(spec), had = EDGES.off.find((x) => x.key === key);
  if (had) return had;
  const r = busyNow() ? { busy: true } : await api("/api/edges", { two_piece: spec }).catch(() => null);
  if (!r || r.busy) return null;
  const got = { key, why: r.why || null, bend: r.bend ? bendSide(r.bend) : null, line: r.line };
  if (r.url) {
    const g = await loadSTL(r.url).catch(() => null); if (!g) return null;
    g.setAttribute("color", new THREE.BufferAttribute(new Float32Array(g.attributes.position.count * 3), 3));
    got.mesh = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.75, metalness: 0 }));
    got.tri = prepTriangles(g.attributes.position.array, new Set(r.buried)); got.bins = binFaces(got.tri);
    got.tri.whole = (EDGES.skin ? EDGES.plain.tri : outTri).total; // the share that catches is of the skin itself, so edges can only add to it
  }
  EDGES.off.push(got);
  if (EDGES.off.length > 2) { const i = EDGES.off.findIndex((x) => x.mesh !== outMesh || !x.mesh), [old] = EDGES.off.splice(i, 1); old.mesh?.geometry.dispose(); }
  return got;
}
function edgesOut(got) { // put the skin with its edges in place of the plain one, or with null the plain one back
  const now = EDGES.skin ? outMesh : null; if ((got?.mesh || null) === now) return;
  if (now) groups.skin.remove(now);
  if (got?.mesh) {
    if (!EDGES.skin) { EDGES.skin = outMesh; EDGES.plain = { tri: outTri, bins: outBins }; groups.skin.remove(outMesh); }
    outMesh = got.mesh; outTri = got.tri; outBins = got.bins; EDGES.bend = got.bend;
  } else { outMesh = EDGES.skin; outTri = EDGES.plain.tri; outBins = EDGES.plain.bins; EDGES.skin = EDGES.plain = EDGES.bend = null; }
  groups.skin.add(outMesh);
  pullCache = {}; heldKey = ""; heldNow = heldTurn = heldFill = null;
}
function edgesClear() { // another model or skin
  if (!EDGES) return;
  clearTimeout(EDGES.timer);
  EDGES.off.forEach((x) => x.mesh?.geometry.dispose());
  Object.assign(EDGES, { key: "", skin: null, plain: null, bend: null, wait: false, why: null, spec: null, off: [] });
}
function edgesUse() { // before anything is counted: the surface that goes with the two-piece skin as it is set
  if (!EDGES || outMesh === latexMesh) return; // no planned skin
  const spec = S.two?.on && !twoTrouble() && S.scan.watertight ? twoSpec() : null, key = spec ? edgeKey(spec) : "";
  if (key === EDGES.key) return;
  clearTimeout(EDGES.timer);
  const had = key && EDGES.off.find((x) => x.key === key);
  Object.assign(EDGES, { key, spec, wait: !!key && !had, why: had?.why || null });
  edgesOut(had || null);
  if (!key || had) return;
  const ask = async (tries) => {
    const got = await edgesOf(spec);
    if (EDGES.key !== key) return;
    if (!got && tries) { EDGES.timer = setTimeout(ask, 2000, tries - 1); return; }
    Object.assign(EDGES, { wait: false, why: got?.why || (got ? null : "They could not be worked out.") });
    edgesOut(got); refresh({ keepHandle: true });
  };
  EDGES.timer = setTimeout(ask, 700, 30);
}
async function edgesSettled() { for (let i = 0; EDGES.wait && i < 300; i++) await new Promise((r) => setTimeout(r, 200)); }
const twoFresh = () => !!TWO?.r?.previews && !!S.two?.on && TWO.key === twoKey();
function twoTake(v) { // undo, a saved layout, or a scan opened again
  S.two = { ...twoDefaults(), ...twoKept(v) };
  twoRender();
  if (TWO.r || TWO.want) setTimeout(twoOpen, 0);
}
function twoClear() { dispose(groups.two); groups.two.clear(); TWO.r = null; TWO.key = null; $("#tTwoRow").hidden = true; }
function twoReset(keep) { // the model changed: what was worked out is for the shape it had
  const was = !!TWO.r;
  twoClear(); TWO.seq++; TWO.want = !!keep && (was || TWO.want); $("#twoApart").value = 0;
  if (!keep || !S.two) S.two = { ...twoDefaults(), ...twoKept(S.scan?.layouts?.auto?.two) };
  twoRender();
  if (TWO.want) setTimeout(twoOpen, 0);
}
function twoOpen() { // worked out again if anything it depends on changed
  if (!S.scan || curTab() !== "mold" || !(TWO.r || TWO.want)) return;
  if (!S.two?.on) { twoClear(); twoRender(); refresh({ keepHandle: true }); return; }
  if (busyNow()) { setTimeout(twoOpen, 400); return; }
  if (!twoFresh()) twoAsk();
}
function twoTrouble() { // why it can't be made yet, in the app's own words
  if (!skinIs()) return "Set the loaded model to original for a skin in pieces.";
  const x = twoPick();
  if (!x) return "Pick an upright cut for the two halves to part along, or press Suggest a parting cut.";
  const lean = Math.round(Math.asin(Math.min(1, Math.abs(x.inf.n.z))) * 180 / Math.PI * 10) / 10;
  if ((S.two.more?.length || 0) > twoMore().length) return `${S.two.more.length > 1 ? "One of the other seams" : "The second seam"} is not there any more, or does not run square through one side of cut ${x.i + 1}. Press Suggest ${S.two.more.length > 1 ? "both seams" : "a second seam"}, or pick another cut.`;
  return lean > 0.6 ? `Cut ${x.i + 1} leans ${lean}°. The flange has to stand upright on the bench, so set the cut's tilt to 0 or press Suggest a parting cut.` : null;
}
async function twoAsk() {
  if (!S.scan || !S.two?.on) return;
  if (!S.scan.watertight) { toast($("#scanWarnText").textContent); showTab("scan"); return; }
  if (twoTrouble()) { TWO.want = !!TWO.r || TWO.want; twoClear(); twoRender(); // shown again once it's put right
    refresh({ keepHandle: true }); return; }
  const seq = ++TWO.seq, first = !TWO.r?.previews;
  TWO.want = true;
  await withBusy("Working out the flange", async () => {
    await advOptions();
    clearTimeout(saveT); await api("/api/settings", S.settings); // the engine works from the saved ones
    const key = twoKey();
    let r;
    try { r = await api("/api/two_piece", { two_piece: twoSpec() }); } catch (e) { twoClear(); TWO.want = false; TWO.bad = { key, text: e.message }; twoRender(); refresh({ keepHandle: true }); return; }
    const geo = await Promise.all(r.previews.map((p) => loadSTL(p.url)));
    if (seq !== TWO.seq) return;
    twoClear(); TWO.r = r; TWO.key = key; TWO.n = new V3(...r.normal); TWO.d = TWO.n.dot(new V3(...r.point)); TWO.want = false; TWO.bad = null;
    r.previews.forEach((p, i) => groups.two.add(twoMesh(p, geo[i])));
    $("#tTwoRow").hidden = false; $("#tTwo").checked = true;
    twoRender(); twoPlace(); renderOutliner(); refresh({ keepHandle: true });
    if (first) twoFrame(r);
  }, true);
}
function twoFrame(r) { // from the side of the first half, a little round and up
  frameGroup(groups.two);
  const n = new V3(...r.normal).multiplyScalar(r.pieces > 2 ? -1 : 1), d = camera.position.distanceTo(orbit.target);
  camera.position.copy(orbit.target).addScaledVector(n.clone().addScaledVector(new V3(-n.y, n.x, 0), 0.6).setZ(0.35).normalize(), d * 0.94 * Math.max(1, 1 / camera.aspect)); orbit.update();
}
const skinCol = (name) => ({ SKIN_HALF_2: "#957dcb", SKIN_HALF_3: "#84ab58", SKIN_HALF_4: "#c9b45a" })[name]; // the first is TWO_LOOK's own
const TWO_LOOK = { flange: ["#c9b27a", 1], foot: ["#5fa497", 1], clip: ["#e6e08a", 1], half: ["#4f9be0", 0.42] };
function twoMesh(p, g) {
  const [col, op] = TWO_LOOK[p.kind];
  const m = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: skinCol(p.name) || col, roughness: 0.6, side: THREE.DoubleSide, transparent: op < 1, opacity: op, depthWrite: op >= 1 }));
  if (p.kind === "half") { Object.assign(m.material, { polygonOffset: true, polygonOffsetFactor: 2, polygonOffsetUnits: 2 }); m.renderOrder = 2; } // it lies right on the original
  Object.assign(m.userData, { name: p.name, kind: p.kind, label: p.label, pull: new V3(...p.pull), op });
  return m;
}
function twoPlace() {
  const v = +$("#twoApart").value; $("#twoApartV").textContent = `${v} mm`;
  groups.two.children.forEach((m) => m.position.copy(m.userData.pull).multiplyScalar(v * (m.userData.kind === "half" ? 0.6 : 1)));
}
function twoVis() { // every frame, like the rest of the scene list
  if (!TWO) return;
  const on = groups.two.visible = twoOn();
  if (!on) return;
  const st = TWO.stage, stage = TWO.r?.stages?.[st - 1];
  if (stage) { groups.two.children.forEach((m) => { m.visible = stage.show.includes(m.userData.name); }); return; }
  groups.two.children.forEach((m) => { const u = m.userData; m.visible = u.kind === "half" ? (u.name === "SKIN_HALF_1" ? st > 1 : st > 2) : st < 3; });
}
function twoNumbers(r) {
  const rows = [], a = r.amount, some = (n, w, ws) => `${n} ${n === 1 ? w : ws || w + "s"}`;
  if (a) rows.push([r.material === "Brushed latex" ? `Latex to brush, ${r.pieces > 2 ? "all pieces" : "both halves"}` : `Rubber to brush, ${r.pieces > 2 ? "all pieces" : "both halves"}`, boxMix(a)], ["Of that, the flanges", boxMix(r.edges)], ["Waste included", `${+r.waste_pct}%`]);
  if (r.pieces > 2) rows.push(["Pieces of the skin", `${r.pieces}, parted by ${r.seams.length} seams`]);
  rows.push(["Printed parts", [some(r.parts, "flange part"), r.feet && some(r.feet, "foot", "feet"), r.clips && some(r.clips, "clip")].filter(Boolean).join(", ")]);
  rows.push(["Keys", r.keys ? `${r.keys}, ${r.key_mm} mm across, ${r.key_h_mm} mm tall` : "none"], ["Rubber edges squeezed by", `${r.squeeze_mm} mm each`]);
  if (r.fill_mm) rows.push(["Gap to fill with clay", `up to ${r.fill_mm} mm`]);
  rows.push([r.pieces > 2 ? "Overhang at the seams" : "Overhang at the seam", `${r.overhang_pct}%`]);
  if (r.gaps) { const free = r.gaps.filter((g) => g.free).length, held = r.gaps.length - free; rows.push(["Closed gaps", r.gaps.length ? [free && `${free} freed by the seam${r.pieces > 2 ? "s" : ""}`, held && `${held} not freed`].filter(Boolean).join(", ") : "none"]); }
  return rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
}
function twoAcross() { // pieces from other cuts that would be pulled back over their own rubber edge
  const T = S.T, x = twoPick(); if (!T || !x || T.pieces.length < 3 || twoMore().length) return [];
  return T.pieces.map((P, i) => [i + 1, T.pull[i].dot(x.inf.n) * (P.cells.every((ci) => T.cells[ci].hs.some((h) => h.cut === x.c.id && h.n.dot(x.inf.n) > 0)) ? 1 : -1)]).filter(([, d]) => d < -0.02).map(([k]) => k);
}
function twoRender() {
  if (!TWO || !S.two || !S.scan) return;
  const on = S.two.on, r = TWO.r, orig = skinIs(), pick = on ? twoPick() : null, fresh = twoFresh();
  const press = (id, v) => $$(`#${id} button`).forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.v === String(v))));
  const n = on ? Math.max(twoCount(), 2 + Math.min(2, S.two.more?.length || 0)) : 1, more = on ? twoMore() : [];
  if ($("#twoStage").dataset.of !== (r?.stages ? JSON.stringify(r.stages.map((q) => q.label)) : "")) { // its steps, for more than two pieces
    $("#twoStage").dataset.of = r?.stages ? JSON.stringify(r.stages.map((q) => q.label)) : "";
    $("#twoStage").innerHTML = (r?.stages?.map((q) => q.label) || ["Flange", "First half", "Both halves"]).map((t, i) => `<button type="button" data-v="${i + 1}">${t}</button>`).join("");
    if (TWO.stage > (r?.stages?.length || 3)) TWO.stage = 1;
  }
  press("twoOn", n); press("twoStage", TWO.stage); press("twoLine", S.two.line);
  $("#twoMore").hidden = n < 3; $("#twoMoreLabel").textContent = n > 3 ? "Seams besides the parting cut" : "Second seam";
  $("#twoMoreSuggest").textContent = n > 3 ? "Suggest both seams" : "Suggest a second seam";
  if (n > 2) $("#twoMoreCut").innerHTML = twoSeams().map((x) => `<button type="button" data-v="${x.c.id}" aria-pressed="${more.some((q) => q.c.id === x.c.id)}">Cut ${x.i + 1}</button>`).join("") || '<span class="faint small">No cut runs square through one side</span>';
  $$("#twoLine button").forEach((b) => { b.disabled = n > 2 && b.dataset.v === "shape"; });
  if (n > 2) press("twoLine", "flat");
  { const g = TWO.said, t = n > 2 && g && more.some((q) => q.c.id === g.id) ? g.text : ""; $("#twoMoreWhy").textContent = t; $("#twoMoreWhy").hidden = !t; }
  $("#twoBody").hidden = !on;
  const said_ = ["", "", "two halves", "three pieces", "four pieces"][twoCount()] || "";
  $("#twoSum").textContent = on ? (fresh && r.amount ? `${said_} · ${advL(r.amount.l)}` : said_) : "";
  if (!on) return;
  $("#twoModel").hidden = orig;
  $("#twoCut").innerHTML = twoCuts().map((x) => `<button type="button" data-v="${x.c.id}">Cut ${x.i + 1}</button>`).join("") || '<span class="faint small">No upright cut</span>';
  press("twoCut", pick?.c.id);
  const bad = orig ? twoTrouble() || (TWO.bad?.key === twoKey() ? TWO.bad.text : null) : null;
  $("#twoWhy").innerHTML = bad ? `<li class="stop"><span>${advText(bad)}</span></li>` : "";
  $("#twoShow").hidden = !orig || fresh; $("#twoShow").disabled = !!twoTrouble();
  $("#twoShow").textContent = r ? "Show the flange again" : "Show the flange";
  $("#twoOut").hidden = !fresh;
  const said = n > 2 ? "With more than two pieces the parting line stays on the flat cut, so the other seams stand square on it." : S.two.line !== "flat" && contourStyle() ? "The strips of a contour shell run along flat cuts, so the flat cut is used." : (fresh && r.line?.text) || "";
  $("#twoLineWhy").textContent = said; $("#twoLineWhy").hidden = !said;
  if (!fresh) return;
  $("#twoKv").innerHTML = twoNumbers(r);
  const notes = [...r.notes], back = twoAcross();
  if (back.length) notes.push(`${back.length > 1 ? "Pieces" : "Piece"} ${back.join(", ")} would pull back across the rubber edge. Change ${back.length > 1 ? "their arrows" : "its arrow"} on the Cuts tab.`);
  if (r.too_big?.length) notes.push(`${r.too_big.join(", ")} will not fit your printer.`);
  $("#twoNotes").innerHTML = notes.map((t) => `<li class="less"><span>${advText(t)}</span></li>`).join("");
  $("#twoSteps").innerHTML = r.steps.map((t) => `<li><span>${advText(t)}</span></li>`).join("");
}
function twoShowPanel() { const d = $("#twoPanel"); d.open = true; setTimeout(() => d.scrollIntoView({ block: "start" }), 60); }
async function twoSuggestCut(marked, given) { // the upright cut that leaves the least overhang (or the one given), in place of the parting cut
  await withBusy("Finding the best parting cut", async () => {
    const sg = given || await api("/api/suggest", { max_tilt: 0 });
    if (!marked) mark(null);
    const seams = S.two?.more?.length || 0; if (seams) { twoDrop(S.two.more); S.two = { ...S.two, more: [] }; }
    const old = twoPick()?.c || (S.cuts.length && S.cuts[0].auto ? S.cuts[0] : null), i = old ? cutIndex(old.id) : -1;
    const { c, point } = cutFromSuggestion(sg, old?.id);
    if (i >= 0) S.cuts[i] = c; else S.cuts.push(c);
    placeFromPoint(c, point); c.auto = true;
    S.two = { ...S.two, cut: c.id }; S.active = c.id; S.selCuts = new Set([c.id]);
    renderCuts(); refresh(); autosaveSoon();
    if (!given) spareSuggested(sg, "upright cut");
  });
  twoRender();
}
async function twoTurn(n) { // how many pieces the skin has: 1, 2, 3 or 4
  if (!S.scan || twoCount() === n && (S.two.more?.length || 0) === Math.max(0, n - 2)) return;
  const on = n > 1;
  mark(null);
  if (n < 3 && S.two?.on) twoDrop(S.two.more?.slice(0) || []);
  S.two = { ...twoDefaults(), ...S.two, on, more: n > 2 ? S.two?.more || [] : [] };
  if (!on) { TWO.want = false; twoClear(); }
  autosaveSoon();
  if (on && (!twoPick() || Math.abs(twoPick().inf.n.z) > 0.01)) await twoSuggestCut(true);
  if (on && twoPick()) S.two.cut = twoPick().c.id; // it stays this one, wherever it's moved
  if (n > 2 && skinIs()) {
    if (n === 3 && twoMore().length > 1) { twoDrop([twoMore()[1].c.id]); S.two.more = [twoMore()[0].c.id]; }
    if (twoMore().length < n - 2) await twoSuggestMore(n - 2, true);
  }
  twoRender(); renderOutliner(); refresh({ keepHandle: true });
  if (on && skinIs()) twoAsk();
}
function twoDrop(ids) { // a seam that was suggested goes with its cut; one laid by hand stays on the Cuts tab
  for (const id of ids) { const i = cutIndex(id); if (i >= 0 && S.cuts[i].auto) removeCut(i, { cascade: false }); }
  if (ids.length) { renderCuts(); refresh({ keepHandle: true }); }
}
async function twoSuggestMore(count, marked) { // the seams that free the most, in place of the ones suggested before
  await withBusy("Finding the best second seam", async () => {
    if (!marked) mark(null);
    twoDrop(S.two.more || []); S.two = { ...S.two, more: [] };
    refresh({ keepHandle: true });
    let last = null;
    for (let k = 0; k < count; k++) {
      const got = last = await api("/api/second_seam", { two_piece: twoSpec() });
      twoSeamAt(got);
    }
    const K = last.kept_off, kept = !K ? "" : K.crossed.length ? ` No place for this seam keeps off ${saidPlaces(K.crossed)}, so it crosses ${K.crossed.length > 1 ? "them" : "it"}.` :
      K.held < last.held ? ` Another seam would free ${advPlural(last.held - K.held, "more gap")}, but it would cross a marked place.` : "";
    const free = last.held_two - last.held, piece = (v) => `${v}% of the surface still catches`;
    TWO.said = last && { id: S.two.more.at(-1), text: count > 1 ? null : last.held_two ? (free ? `It frees ${free === last.held_two ? (free > 1 ? `all ${free} closed gaps` : "the closed gap") : `${free} of ${last.held_two} closed gaps`} that two halves leave locked.` :
      `Two halves leave ${advPlural(last.held_two, "closed gap")} locked, and a second seam does not free ${last.held_two > 1 ? "them" : "it"} either. Fill ${last.held_two > 1 ? "them" : "it"} with a gap web on the Scan tab.`) :
      `Two halves already part in every closed gap, so a second seam is not needed for that. ${piece(last.catch_pct)} with it, ${last.catch_two}% with two halves.` };
    if (TWO.said && kept) TWO.said.text = (TWO.said.text || "") + kept;
    renderCuts(); refresh({ keepHandle: true }); autosaveSoon();
  });
}
function twoSeamAt(q) { // put a suggested seam on the Cuts tab, through its own side of the parting cut
  const p = twoPick(), side = q.side * p.inf.n.dot(new V3(...twoSpec().normal)) > 0 ? "p" : "n";
  const c = newCut(`0.${p.c.id}${side}`, canonical(new V3(...q.normal)), 0.5); c.auto = true;
  placeFromPoint(c, new V3(...q.point)); refresh({ keepHandle: true });
  S.two = { ...S.two, more: [...(S.two.more || []), c.id] };
}
async function twoFrom(x) { // from the advisor: the original with this skin on it, in the pieces it advised
  if (x.seam_show?.what === "seams" && !twoMore().length) { ADV.sel = { key: `${x.id}|seam`, i: null }; await advCarry(); return; }
  twoShowPanel();
  const k = S.scan.skin;
  if (!skinIs() || k.material !== x.id) await skinSet({ model: "original", material: x.id, thickness_mm: x.amount.thickness_mm });
  if (!skinIs()) return;
  if (S.two?.on) twoAsk(); else await twoTurn(2);
  twoShowPanel();
}
$("#twoOn").addEventListener("click", (e) => { const v = e.target.dataset?.v; if (v) twoTurn(+v); });
$("#twoMoreCut").addEventListener("click", (e) => { // pressed again it is let go; on a side that has one it takes its place
  const v = +e.target.dataset?.v, x = twoSeams().find((q) => q.c.id === v); if (!x) return;
  mark(null); const now = twoMore().filter((q) => q.side !== x.side || q.c.id === v).map((q) => q.c.id);
  S.two = { ...S.two, more: now.includes(v) ? (now.length > 1 ? now.filter((k) => k !== v) : now) : [...now, v] }; autosaveSoon(); twoRender(); refresh({ keepHandle: true }); if (TWO.r) twoAsk();
});
$("#twoMoreSuggest").onclick = async () => { await twoSuggestMore(Math.max(1, S.two.more?.length || 1)); if (skinIs()) twoAsk(); };
$("#twoOrig").onclick = async () => { await skinSet({ model: "original" }); twoRender(); if (skinIs()) twoAsk(); };
$("#twoCut").addEventListener("click", (e) => { const v = +e.target.dataset?.v; if (!v || v === twoPick()?.c.id) return; mark(null); S.two = { ...S.two, cut: v }; autosaveSoon(); twoRender(); refresh({ keepHandle: true }); if (TWO.r) twoAsk(); });
$("#twoLine").addEventListener("click", (e) => { const v = e.target.dataset?.v; if (!v || v === S.two.line) return; mark(null); S.two = { ...S.two, line: v }; autosaveSoon(); twoRender(); refresh({ keepHandle: true }); if (TWO.r) twoAsk(); });
$("#twoSuggest").onclick = async () => { await twoSuggestCut(); if (skinIs()) twoAsk(); };
$("#twoShow").onclick = twoAsk;
$("#twoStage").addEventListener("click", (e) => { const v = e.target.dataset?.v; if (v) { TWO.stage = +v; twoRender(); } });
$("#twoApart").addEventListener("input", twoPlace);
$("#tTwo").addEventListener("change", () => refresh({ keepHandle: true }));
["flange_w_mm", "flange_t_mm", "flange_gap_mm"].forEach((id) => $("#" + id).addEventListener("change", () => setTimeout(() => { twoRender(); if (TWO.r) twoOpen(); }, 0)));
const twoSaved = (open) => api("/api/two_piece", { two_piece: twoSpec(), save: true, open });
$("#twoSave").onclick = () => withBusy("Saving the flange", async () => {
  const r = await twoSaved(true);
  toast(r.open_parts.length ? `${r.open_parts.join(", ")} did not come out closed, so do not print ${r.open_parts.length === 1 ? "it" : "them"}. Move the parting cut a little and save again.`
    : `Saved ${r.files[0]} (${advPlural(r.plates, "plate")}) and an STL for each part. The folder is opening with it picked out.`, !r.open_parts.length, 9000);
}, true);
$("#twoSend").onclick = () => sendFlange();
// ---- the built skin, on the Build step: each view has its own parts
function twoHides(u) {
  if (S.step !== "done" || !S.build?.two_piece) return false;
  const own = ["flange", "foot", "clip"].includes(u.kind);
  return S.show === "flange" ? !own : S.show === "latex" ? own : own || u.kind === "half";
}

// ------------------------------------------------------------ hand-laid mother mold
// A rigid shell laid up over the skin against printed shims, in the pieces of the
// cuts. Only its material is part of the layout; the engine works out the pieces,
// the shims and whether each piece comes off, and this shows them round the skin.
var HAND = { r: null, key: null, seq: 0, stage: 1 }; // var: the render loop and showScan run before this line
const HAND_THICK = { bandage: "bandage_shell_mm", plaster: "plaster_shell_mm", fiberglass: "fiberglass_layers" }; // the limit that sets it; troweled plastic has its maker's
const handDefaults = () => ({ mother: "plaster" });
function handOn() { return !!(HAND?.r?.previews && S.step === "cut" && curTab() === "mold" && $("#tHand").checked && !insViewOn() && !boxOn()); }
const handSpec = () => ({ mother: S.hand?.mother || handDefaults().mother, pieces: S.T ? shellArgs(S.T).pieces.map(({ slice, id, ...p }) => p) : [], two_piece: twoSpec(), seam_cards: seamSpecs() });
const handKey = () => JSON.stringify([handSpec(), S.scan?.skin, ADV.opt?.limits.filter((l) => /^(hand_|bandage_shell|plaster_shell|fiberglass|flange_|box_gap)/.test(l.id)).map((l) => l.value),
  ...["flange_w_mm", "flange_t_mm", "flange_gap_mm", "seam_t_mm", "seam_w_mm", "seam_gap_mm", "seam_rim_w_mm", "seam_rim_t_mm", "bed_mm", "bed_d_mm", "bed_h_mm"].map((k) => S.settings?.[k])]);
const handFresh = () => !!HAND?.r?.previews && HAND.key === handKey();
function handTake(v) { // undo, a saved layout, or a scan opened again
  S.hand = { ...handDefaults(), ...v };
  handRender();
  if (HAND.r || HAND.want) setTimeout(handOpen, 0);
}
function handClear() { dispose(groups.hand); groups.hand.clear(); HAND.r = null; HAND.key = null; $("#tHandRow").hidden = true; }
function handReset(keep) { // the model changed: what was worked out is for the shape it had
  const was = !!HAND.r;
  handClear(); HAND.seq++; HAND.bad = null; HAND.want = !!keep && (was || HAND.want); $("#handApart").value = 0;
  if (!keep || !S.hand) S.hand = { ...handDefaults(), ...S.scan?.layouts?.auto?.hand };
  handRender();
  if (HAND.want) setTimeout(handOpen, 0);
}
function handOpen() { // worked out again if anything it depends on changed
  if (!S.scan || curTab() !== "mold" || !(HAND.r || HAND.want)) return;
  if (busyNow()) { setTimeout(handOpen, 400); return; }
  if (!handFresh()) handAsk();
}
async function handAsk() {
  if (!S.scan || !S.T) return;
  if (!S.scan.watertight) { toast($("#scanWarnText").textContent); showTab("scan"); return; }
  if (S.T.locked.length) { toast(`Pieces ${S.T.locked.map((i) => i + 1).join(", ")} cannot come off as set. Change one of their arrows on the Cuts tab.`); return; }
  if (S.two?.on && twoTrouble()) { toast(twoTrouble()); twoShowPanel(); return; }
  const seq = ++HAND.seq, first = !HAND.r?.previews;
  HAND.want = true;
  await withBusy("Working out the mother mold", async () => {
    await advOptions();
    clearTimeout(saveT); await api("/api/settings", S.settings); // the engine works from the saved ones
    const key = handKey();
    let r;
    try { r = await api("/api/hand_shell", { hand: handSpec() }); } catch (e) { handClear(); HAND.want = false; HAND.bad = { key, text: e.message }; handRender(); refresh({ keepHandle: true }); return; }
    const geo = await Promise.all(r.previews.map((p) => loadSTL(p.url)));
    if (seq !== HAND.seq) return;
    handClear(); HAND.r = r; HAND.key = key; HAND.want = false; HAND.bad = null; HAND.stage = Math.min(HAND.stage, r.stages.length);
    r.previews.forEach((p, i) => groups.hand.add(handMesh(p, geo[i])));
    $("#tHandRow").hidden = false; $("#tHand").checked = true;
    handRender(); handPlace(); renderOutliner(); refresh({ keepHandle: true });
    if (first) handFrame(r);
  }, true);
}
function handFrame(r) { // from the side the first shims stand on, a little round and up
  frameGroup(groups.hand);
  const n = new V3(...(r.previews.find((p) => p.kind === "shim") || r.previews[0]).pull), d = camera.position.distanceTo(orbit.target);
  if (Math.abs(n.z) > 0.7) return;
  camera.position.copy(orbit.target).addScaledVector(n.clone().addScaledVector(new V3(-n.y, n.x, 0), 0.6).setZ(0.35).normalize(), d * Math.max(1, 1 / camera.aspect)); orbit.update();
}
const HAND_LOOK = { shim: "#c9b27a", catch: "#e5674a", hand: ["#ece8dc", "#a9bccb", "#b9c9a6", "#d3b3a0", "#c3b4d2", "#cfc79a"] };
function handMesh(p, g) {
  const c = HAND_LOOK[p.kind], k = p.kind === "hand" ? +p.name.split("_")[1] - 1 : 0;
  const m = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: Array.isArray(c) ? c[k % c.length] : c, roughness: 0.6, side: THREE.DoubleSide }));
  if (p.kind === "hand") Object.assign(m.material, { polygonOffset: true, polygonOffsetFactor: 2, polygonOffsetUnits: 2 }); // it lies right on the skin
  if (p.kind === "catch") { m.material.depthTest = false; m.renderOrder = 5; } // seen through the pieces: it is on their inside
  Object.assign(m.userData, { name: p.name, kind: p.kind, label: p.label, pull: new V3(...p.pull), op: 1 });
  return m;
}
function handPlace() {
  const v = +$("#handApart").value; $("#handApartV").textContent = `${v} mm`;
  groups.hand.children.forEach((m) => m.position.copy(m.userData.pull).multiplyScalar(v));
}
function handVis() { // every frame: one piece as it is laid against its shims, or with 0 the finished mother mold
  if (!HAND) return;
  const on = groups.hand.visible = handOn();
  if (!on) return;
  const st = HAND.r.stages, k = HAND.stage, done = new Set(st.slice(0, k || undefined).flatMap((q) => q.pieces.map((n) => `HAND_${n}`))), shims = new Set(k ? st[k - 1].shims : []);
  groups.hand.children.forEach((m) => { const u = m.userData; m.visible = u.kind === "hand" ? done.has(u.name) : u.kind === "shim" ? shims.has(u.label) : true; });
}
function handNumbers(r) {
  const rows = [["Pieces", r.pieces], ["Printed shims", r.shims.length || "none"], ["Shell thickness", `${+r.thickness_mm.toFixed(1)} mm`]];
  if (r.shims.length) rows.push(["Flange, from the skin", `${r.flange_mm} mm`], ["Keys", r.keys ? `${r.keys}, ${r.key_mm} mm across` : "none"], ["Bolts", r.bolts ? `${r.bolts}, for ${r.hole_mm} mm holes, longer than ${r.bolt_mm} mm` : "none, hold it with clamps"],
    ["Gap to fill with clay", r.fill_mm ? `${r.gap_mm} mm, in places up to ${r.fill_mm} mm` : `${r.gap_mm} mm`]);
  if (r.off.length > 1) rows.push(["Come off in this order", r.off.map((q) => q.join(" and ")).join(", then ")]);
  return rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
}
function handRender() {
  if (!HAND || !S.hand || !S.scan) return;
  const r = HAND.r, mo = S.hand.mother, fresh = handFresh(), lim = HAND_THICK[mo], l = lim && ADV.opt?.limits.find((q) => q.id === lim), n = $(mo === "fiberglass" ? "#hand_layers" : "#hand_t_mm");
  const press = (id, v) => $$(`#${id} button`).forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.v === String(v))));
  press("handMother", mo);
  $("#handFields").hidden = !l; $("#handThickRow").hidden = !l || mo === "fiberglass"; $("#handLayerRow").hidden = !l || mo !== "fiberglass";
  if (l) { n.min = l.min; n.max = l.max; n.value = l.value; }
  const bad = HAND.bad?.key === handKey() ? HAND.bad.text : null;
  $("#handWhy").innerHTML = bad ? `<li class="stop"><span>${advText(bad)}</span></li>` : !fresh ? "" : r.stop.length ? r.stop.map((t, i) => `<li class="stop"><span>${i ? "" : "<b>Not ready.</b> "}${advText(t)}</span></li>`).join("") :
    `<li class="good"><span>${r.pieces > 1 ? "Every piece comes straight off the skin and off the other pieces." : "The mother mold lifts straight off the skin."}</span></li>`;
  $("#handShow").hidden = fresh; $("#handShow").textContent = r ? "Show the mother mold again" : "Show the mother mold";
  $("#handOut").hidden = !fresh;
  $("#handSum").textContent = !fresh ? "" : r.ready ? `${advPlural(r.pieces, "piece")} · ${advPlural(r.shims.length, "shim")}` : "not ready";
  if (!fresh) return;
  $("#handStage").innerHTML = r.stages.map((q, i) => `<button type="button" data-v="${i + 1}">${q.shims.length ? `Piece ${q.pieces.join(" and ")} and its shims` : `Piece ${q.pieces.join(" and ")} laid`}</button>`).join("") + '<button type="button" data-v="0">Finished</button>';
  press("handStage", HAND.stage);
  $("#handKv").innerHTML = handNumbers(r);
  $("#handNotes").innerHTML = `<li><span>${advText(r.why[0].toUpperCase() + r.why.slice(1))}</span></li>` + r.notes.map((t) => `<li class="less"><span>${advText(t)}</span></li>`).join("");
  $("#handOrder").hidden = !r.ready; $("#handSteps").innerHTML = r.steps.map((t) => `<li><span>${advText(t)}</span></li>`).join("");
  $("#handActs").hidden = !r.shims.length; $("#handSave").disabled = $("#handSend").disabled = !r.ready;
}
$("#handMother").addEventListener("click", (e) => {
  const v = e.target.dataset?.v; if (!v || !S.scan || v === S.hand?.mother) return;
  mark(null); S.hand = { ...S.hand, mother: v }; autosaveSoon(); handRender();
  if (HAND.r) handAsk();
});
["#hand_t_mm", "#hand_layers"].forEach((id) => $(id).addEventListener("change", async (e) => {
  const bad = badNumber(e.target), k = HAND_THICK[S.hand.mother];
  if (bad) { toast(bad); handRender(); return; }
  try { ADV.opt = await api("/api/advisor_limits", { limits: { [k]: +e.target.value } }); } catch (err) { toast(err.message); handRender(); return; }
  advLimits();
  if (ADV.r) await advAsk();
  handRender(); handOpen();
}));
$("#handShow").onclick = handAsk;
$("#handStage").addEventListener("click", (e) => { const v = e.target.dataset?.v; if (v) { HAND.stage = +v; handRender(); } });
$("#handApart").addEventListener("input", handPlace);
$("#tHand").addEventListener("change", () => refresh({ keepHandle: true }));
$("#handPanel").addEventListener("toggle", async (e) => { if (e.target.open && !ADV.opt) { try { await advOptions(); } catch (err) { return; } handRender(); } }); // the thickness is one of the limits
const handSaved = (open) => api("/api/hand_shell", { hand: handSpec(), save: true, open });
$("#handSave").onclick = () => withBusy("Saving the shims", async () => {
  const r = await handSaved(true);
  toast(r.open_parts.length ? `${r.open_parts.join(", ")} did not come out closed, so do not print ${r.open_parts.length === 1 ? "it" : "them"}. Move the cut a little and save again.`
    : `Saved ${r.files[0]} (${advPlural(r.plates, "plate")}) and an STL for each shim. The folder is opening with it picked out.`, !r.open_parts.length, 9000);
}, true);
$("#handSend").onclick = () => sendShims();


// ---- mold results: what really happened, kept by the engine in Documents
const RES_FEW = 8;
var RES = { d: null, all: false, form: null, drafts: {}, bad: null }; // form: { id, scan, v }; var: showScan may run before this line
const RES_CHIP = { clean: "", hard: " warn" };
const RES_UNITS = { g: "g", kg: "kg", oz: "oz", lb: "lb", ml: "ml", l: "L", floz: "fl oz", gal: "gal" };
const resChip = (o) => `<span class="chip${RES_CHIP[o] ?? " bad"}">${maskEsc(RES.d.names.outcomes[o] || o)}</span>`;
const resDate = (t) => { const d = new Date(t); return isNaN(d) ? "" : d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" }); };
const resBy = (id) => RES.d?.results.find((r) => r.id === id);
const resCap = (t) => t[0].toUpperCase() + t.slice(1);
function resSub(r, method = true) {
  const v = r.result, n = RES.d.names;
  return [method ? n.methods[v.method] : null, v.product || null, n.seams[v.seam], v.coats ? advPlural(v.coats, "coat") : null, v.casts != null ? advPlural(v.casts, "cast") : null, method ? resDate(r.created) : null].filter(Boolean).join(", ");
}
const RES_OLD = { older: "Older measurement", missing: "Older measurement, scan missing", changed: "Older measurement, scan changed since" };
const resPhoto = (r, p, small) => `/api/results/photo/${r.id}/${p.id}${small ? "?small" : ""}`;
const resRow = (r, method) => `<button type="button" class="res-row${r.photos?.length ? " pic" : ""}" data-res="${r.id}">${r.photos?.length ? `<img class="res-pic" src="${resPhoto(r, r.photos[0], true)}" alt="" loading="lazy">` : ""}<span class="nm" data-raw>${maskEsc(r.scan)}</span>${resChip(r.result.outcome)}<span class="sub"><span data-raw>${maskEsc(resSub(r, method))}</span>${r.photos?.length > 1 ? `, ${r.photos.length} photos` : ""}${RES_OLD[r.standing] ? `<span class="res-old">${RES_OLD[r.standing]}</span>` : ""}</span></button>`;
// how the products did on models like this one: "Brush-On 50: 3 of 4 molds worked on similar models"
const resWorked = (p) => `${p.worked} of ${advPlural(p.total, "mold")} worked`;
const resProduct = (p) => `<li><span><span class="res-title" data-raw>${maskEsc(p.name || "Product not noted")}</span>: ${resWorked(p)} on similar models${p.hard ? `, ${p.hard} hard to remove` : ""}${p.older ? `. ${p.older === p.total ? "Compared" : `${p.older} compared`} by an older measurement` : ""}</span></li>`;
function advProductCounts(method) {
  const ps = ADV.r.by_product?.[method] || [];
  if (!ps.length) return "";
  return `<ul class="adv-list">${ps.slice(0, 4).map(resProduct).join("")}</ul>${ps.length > 4 ? advGroup(method + ":counts", `<span>${advPlural(ps.length - 4, "more product")}</span>`, `<ul class="adv-list">${ps.slice(4).map(resProduct).join("")}</ul>`) : ""}`;
}
// results from models like this one, in the card of the material they used
function advSimilar(method) {
  const list = (ADV.r.similar || []).filter((x) => x.method === method && resBy(x.id));
  if (!list.length) return "";
  const one = (x) => `<div class="res-like">${resRow(resBy(x.id), false)}<ul class="adv-list">${x.why.map((w) => `<li><span>${maskEsc(resCap(w))}</span></li>`).join("")}</ul></div>`;
  return `<div class="row-label with-help">Your results with similar models<span class="help" tabindex="0" role="button" aria-label="Help" data-tip="A mold worked when it came off clean. Similar means close in size, stretch and overhang, with the same kind of gaps, thin parts and detail. A result measured in an older way is marked, because its numbers can differ from the ones used now.">?</span></div>${advProductCounts(method)}<div>${list.slice(0, 2).map(one).join("")}</div>${list.length > 2 ? advGroup(method + ":like", `<span>${list.length - 2} more similar</span>`, `<div>${list.slice(2).map(one).join("")}</div>`) : ""}`;
}
const resVal = (v, u) => (u === "kg" ? advKg(v) : u === "l" ? advL(v) : `${+(+v).toFixed(2)}${u === "×" || u === "%" ? u : u ? " " + u : ""}`);
// changes to limits the results call for: shown with what's behind them, made only when accepted
function resProps() {
  const ps = RES.d?.proposals || [];
  const ev = (p, x, cls) => { const r = resBy(x.id); return r ? `<li class="${cls}"><span><span data-raw>${maskEsc(r.scan)}</span>: ${maskEsc(!x.held && r.result.failed.length ? RES.d.names.failures[r.result.failed[0]].toLowerCase() : RES.d.names.outcomes[r.result.outcome].toLowerCase())} at ${resVal(x.value, p.unit)}${x.older ? ", older measurement" : ""}</span></li>` : ""; };
  const few = (a) => (a.length > 8 ? a.slice(0, 8) : a), rest = (a) => (a.length > 8 ? `<li><span>and ${a.length - 8} more</span></li>` : "");
  $("#resProps").innerHTML = !ps.length ? "" : `<h2>${ps.length === 1 ? "Suggested limit change" : "Suggested limit changes"}</h2>` + ps.map((p) => `<div class="res-prop">
    <div class="adv-pills"><span class="res-title">${maskEsc(p.label)}</span></div>
    <div class="res-move"><span class="was">${resVal(p.from, p.unit)}</span><span>to</span><span>${resVal(p.to, p.unit)}</span></div>
    <div class="adv-pills"><span class="chip plain">${advPlural(p.support.length, "result")} for${p.against.length ? `, ${p.against.length} against` : ""}</span>${p.weak ? '<span class="chip warn">Weak evidence</span>' : ""}</div>
    <ul class="adv-list">${few(p.support).map((x) => ev(p, x, "good")).join("")}${rest(p.support)}${few(p.against).map((x) => ev(p, x, "less")).join("")}${rest(p.against)}</ul>
    <div class="card-acts"><button type="button" class="btn primary" data-prop="accept" data-limit="${p.limit}" data-to="${p.to}">Use ${resVal(p.to, p.unit)}</button><button type="button" class="btn" data-prop="dismiss" data-limit="${p.limit}" data-to="${p.to}">Not now</button></div></div>`).join("");
}
function resText(r) { // everything a search looks through
  const v = r.result, n = RES.d.names;
  return (r._t ??= [r.scan, n.methods[v.method], v.product, n.seams[v.seam], v.mother === "none" ? "no mother mold" : n.mothers[v.mother], n.castings[v.casting], n.outcomes[v.outcome], ...v.failed.map((f) => n.failures[f]), v.notes, resDate(r.created)].filter(Boolean).join(" \n ").toLowerCase());
}
function resListRender() {
  const all = RES.d?.results || [], words = $("#resFind").value.toLowerCase().split(/\s+/).filter(Boolean);
  const hit = words.length ? all.filter((r) => words.every((w) => resText(r).includes(w))) : all, open = RES.all || hit.length <= RES_FEW + 1;
  $("#resFind").hidden = all.length < 2;
  $("#resCount").textContent = RES.bad || (!all.length ? "" : words.length ? `${hit.length} of ${advPlural(all.length, "result")}` : advPlural(all.length, "result"));
  $("#resList").innerHTML = (open ? hit : hit.slice(0, RES_FEW)).map((r) => resRow(r, true)).join("");
  $("#resMore").hidden = open; $("#resMore").textContent = `Show all ${hit.length} results`;
}
function resTake(d) { RES.d = d; RES.bad = null; resProps(); resListRender(); resAgainRender(d.again); if (d.again?.state === "running") resAgainWatch(); }

// ---- results measured in an older way: their scans can be measured again, beside the numbers recorded then
function resAgainRender(j) {
  const box = $("#resAgain"), all = RES.d?.results || [], n = all.filter((r) => r.standing === "older").length, no = all.filter((r) => r.standing === "missing" || r.standing === "changed").length;
  const on = j?.state === "running";
  box.hidden = !on && !n && !no;
  if (box.hidden) { box.innerHTML = ""; return; }
  const cannot = no ? `${advPlural(no, "result")} cannot be measured again, because the scan is missing or has changed. ${no === 1 ? "It stays" : "They stay"} marked.` : "";
  if (on) box.innerHTML = `<span role="status">Measuring scan ${Math.min(j.done + 1, j.total)} of ${j.total}${j.scan ? `: <span data-raw>${maskEsc(j.scan)}</span>` : ""}</span><p class="adv-note">You can keep working.</p><button type="button" class="btn" data-again="stop">Stop</button>`;
  else if (n) box.innerHTML = `<span>${n === 1 ? "1 result was" : `${n.toLocaleString("en-US")} results were`} measured in an older way.</span><p class="adv-note">Measure ${n === 1 ? "its scan" : "their scans"} again to compare old and new numbers. What was recorded stays as it is.${cannot ? " " + cannot : ""}</p><button type="button" class="btn" data-again="all">Measure again</button>`;
  else box.innerHTML = `<p class="adv-note">${cannot}</p>`;
}
let againT = null;
function resAgainWatch() {
  if (againT) return;
  againT = setInterval(async () => {
    let j; try { j = await api("/api/results/again"); } catch (e) { return; }
    if (j.state === "running") { resAgainRender(j); return; }
    clearInterval(againT); againT = null;
    try { await resAfter(await api("/api/results")); } catch (e) { toast(e.message); return; }
    if (RES.form?.id) { resRead(); resFormRender(); }
    if (j.state === "failed") toast(j.problem);
    else if (j.done) toast(`${advPlural(j.done - j.failed, "scan")} measured again.${j.failed ? ` ${j.failed} could not be: the reason is with the result.` : ""}`, true);
  }, 1200);
}
async function resAgain(what) {
  try {
    const j = await api("/api/results", what === "stop" ? { op: "remeasure_stop" } : { op: "remeasure", ids: what === "all" ? undefined : [what] });
    if (what !== "stop") { resAgainRender(j); resAgainWatch(); if (what !== "all") toast("Measuring the scan again. You can keep working.", true); }
  } catch (e) { toast(e.message); }
}
$("#resAgain").addEventListener("click", (e) => { const b = e.target.closest("[data-again]"); if (b) { b.disabled = true; resAgain(b.dataset.again); } });
async function resOpen(again) {
  if (RES.d && !again) return;
  try { resTake(await api("/api/results")); if (ADV.r) advRender(); } catch (e) { RES.bad = e.message; resListRender(); }
}
// after a change: the similar results and the limits may both be different now
async function resAfter(d) {
  resTake(d);
  try { ADV.opt = await api("/api/advisor"); advLimits(); } catch (e) { /* shown next time */ }
  if (!ADV.r) { await advOpen(); return; }
  const seq = ADV.seq;
  try { const r = await api("/api/advise", { inputs: advInputs(), peek: true }); if (r.methods.length && seq === ADV.seq) advShow(r); } catch (e) { advRender(); }
}

// ---- the form: mold material, seam and how it came off are all it needs
function resScan() { // another scan is open: its own half-written result comes back with it
  if (!RES.form || RES.form.scan === S.scan?.name) { if (!RES.form && RES.drafts[S.scan?.name]) { RES.form = RES.drafts[S.scan.name]; resFormRender(); } return; }
  resRead(); RES.drafts[RES.form.scan] = RES.form;
  RES.form = RES.drafts[S.scan?.name] || null;
  resFormRender();
}
async function resNew(m) {
  await resOpen(); try { await advOptions(); } catch (e) { toast(e.message); return; }
  if (!RES.d) { toast(RES.bad); return; }
  const v = m ? { method: m.id, seam: resSeamOf(m), mother: m.mothers[0]?.id || "none", product: m.products.find((p) => p.id === m.product)?.name || "" } : {};
  RES.form = { id: null, scan: S.scan.name, photos: [], drop: [], v: { failed: [], casting: $("#advCasting").value, casts: 1, amount_unit: advUS() ? "lb" : "kg", ...v } };
  resFormRender(true);
}
const resSeamOf = (m) => (m.id === "plaster_piece" ? { one_piece: "rigid_one", two_piece: "rigid_two", multi_piece: "rigid_multi" } : m.id.endsWith("_pour") ? { glove: "block", slit: "block_slit", two_piece: "block_two" } : { glove: "glove", slit: "slit", two_piece: "two_piece", multi_piece: "multi_piece" })[m.seam.id];
async function resEdit(id) {
  try { await advOptions(); } catch (e) { toast(e.message); return; }
  const r = resBy(id); if (!r) return;
  RES.form = { id, scan: S.scan.name, photos: (r.photos || []).map((p) => ({ id: p.id, full: resPhoto(r, p), small: resPhoto(r, p, true) })), drop: [], v: JSON.parse(JSON.stringify(r.result)) };
  resFormRender(true);
}
const resOpts = (o, v, first) => `<option value="">${first}</option>` + Object.entries(o).map(([k, t]) => `<option value="${k}"${k === v ? " selected" : ""}>${maskEsc(t)}</option>`).join("");
function resAdvice(r) { // what was measured and advised when it was recorded
  const m = r.measures, a = r.advice?.methods?.[0];
  const rows = [["Recorded", resDate(r.created)], r.updated !== r.created ? ["Changed", resDate(r.updated)] : null, ["Size", sizeHTML(m.dims)], ["Stretch to come off whole", `${m.stretch.toFixed(1)}×`],
    ["Overhang after cuts", `${+m.cuts.at(-1)[1].toFixed(1)}%`], ["Closed gaps", m.gaps_cm2.length || "none"], a ? ["Recommended", `${maskEsc(a.name)}, ${maskEsc(a.seam.name.toLowerCase())}`] : null, a ? ["Mother mold advised", maskEsc(a.mother)] : null].filter(Boolean);
  return `<details class="group"><summary><span>Model and advice at the time</span></summary><div class="group-body"><dl class="kv">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl></div></details>${resCompare(r)}`;
}
// the numbers recorded then beside the ones the same scan gives now
function resCompare(r) {
  if (r.standing === "current") return "";
  if (!r.again) return `<div class="res-again"><p class="adv-note">${r.standing === "missing" ? "This result was measured in an older way, and its scan is no longer among your scans, so it cannot be measured again."
    : r.standing === "changed" ? `This result was measured in an older way. ${maskEsc(r.again_failed?.why || "")}` : "This result was measured in an older way. Measure its scan again to compare the numbers."}</p>${r.standing === "missing" ? "" : `<button type="button" class="btn" data-again="${r.id}">${r.standing === "changed" ? "Try again" : "Measure again"}</button>`}</div>`;
  const a = r.measures, b = r.again.measures, pc = (x) => (x == null ? "unknown" : `${+(+x).toFixed(1)}%`), last = (m) => m.cuts.at(-1);
  const rows = [["Stretch to come off whole", (m) => `${m.stretch.toFixed(1)}×`], ["Overhang, lifted straight off", (m) => pc(m.lift_pct)], ["Overhang, 2 pieces", (m) => pc(m.cuts[0][1])],
    ["Overhang after all cuts", (m) => `${pc(last(m)[1])}, ${last(m)[0]} pieces`], ["Closed gaps", (m) => String(m.gaps_cm2.length || "none")], ["Thin parts", (m) => pc(m.thin_pct)], ["Fine detail", (m) => pc(m.detail_pct)], ["Flat back", (m) => (m.back ? `${Math.round(100 * m.back.flat)}% flat` : "none")]];
  return `<details class="group" open><summary><span>Measured again</span><span class="sum-meta">${resDate(r.again.at)}</span></summary><div class="group-body"><table class="res-cmp"><thead><tr><td></td><th scope="col">Then</th><th scope="col">Now</th></tr></thead><tbody>
    ${rows.map(([k, f]) => [k, f(a), f(b)]).map(([k, x, y]) => `<tr${x === y ? "" : ' class="diff"'}><th scope="row">${k}</th><td>${x}</td><td>${y}</td></tr>`).join("")}</tbody></table>${RES_OLD[r.standing] ? `<p class="adv-note">The way the app measures has changed again since.</p>${r.standing === "missing" ? "" : `<button type="button" class="btn" data-again="${r.id}">Measure again</button>`}` : ""}</div></details>`;
}
// the skin that was planned: recorded with the result, or for a new one the plan of the open scan
function resPlanned(r, v) {
  const p = r ? r.planned : S.scan.skin?.model === "original" ? S.scan.skin : null;
  if (!p || !RES.d.seams_for[v.method]?.includes("glove")) return "";
  return `<dl class="kv"><dt>Planned skin thickness</dt><dd>${+(+p.thickness_mm).toFixed(2)} mm${p.material && p.material !== v.method && RES.d.names.methods[p.material] ? `, for ${maskEsc(RES.d.names.methods[p.material].toLowerCase())}` : ""}</dd></dl>`;
}
const resOwn = (v) => { const p = RES.d.products[v.method]; return p ? [...p.listed, ...p.own] : []; };
function resProductField(F) {
  const v = F.v, all = resOwn(v), other = F.other || (!!v.product && !all.includes(v.product));
  return `<label for="resProduct">Product<select id="resProduct"${v.method ? "" : " disabled"}><option value="">Not noted</option>${all.map((n) => `<option value="${maskEsc(n)}"${!other && n === v.product ? " selected" : ""}>${maskEsc(n)}</option>`).join("")}<option value="*other"${other ? " selected" : ""}>Another product</option></select></label>
      ${other ? `<label for="resProductOwn">Product name<input id="resProductOwn" type="text" maxlength="120" autocomplete="off" value="${v.product == null ? "" : maskEsc(v.product)}"></label>` : ""}`;
}
const X_ICON = '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';
const resPhotosField = (F) => `<div class="row-label" id="resPhotoL">Photos</div>
    <div class="res-photos" role="group" aria-labelledby="resPhotoL">${F.photos.map((p, i) => `<div class="res-shot"><button type="button" data-shot="${i}" aria-label="View photo ${i + 1} large"><img src="${p.small}" alt=""></button><button type="button" class="res-x" data-unshot="${i}" aria-label="Remove photo ${i + 1}">${X_ICON}</button></div>`).join("")}</div>
    <button type="button" class="btn" id="resAddPhoto"${F.photos.length >= RES.d.max_photos ? " disabled" : ""}>Add photos</button>
    <input id="resPhotoFile" type="file" accept="${PHOTO_TYPES}" multiple hidden>`;
async function resAddPhotos(files) {
  const F = RES.form, bad = [], room = RES.d.max_photos - F.photos.length; if (!F || !files.length) return;
  resRead();
  await withBusy(files.length === 1 ? "Preparing the photo" : "Preparing the photos", async () => {
    for (const f of files.slice(0, room)) { try { F.photos.push(await readPhoto(f)); } catch (e) { bad.push(e.message); } }
  });
  if (files.length > room) bad.push(`A result can have at most ${RES.d.max_photos} photos, so ${advPlural(files.length - room, "photo")} ${files.length - room === 1 ? "was" : "were"} not added.`);
  if (RES.form !== F) return;
  resRead(); resFormRender(); $("#resAddPhoto").focus({ preventScroll: true });
  if (bad.length) toast(bad.slice(0, 3).join(" ") + (bad.length > 3 ? ` ${bad.length - 3} more were not added.` : ""));
}
function resFormRender(focus) {
  const f = $("#resForm"), F = RES.form;
  f.hidden = !F; $("#resNew").hidden = !!F;
  if (UPDATING) updPing().catch(() => {}); // tell a waiting update at once that a result is being typed
  if (!F) { f.innerHTML = ""; return; }
  const v = F.v, n = RES.d.names, r = F.id ? resBy(F.id) : null, seams = v.method ? Object.fromEntries(RES.d.seams_for[v.method].map((k) => [k, n.seams[k]])) : {};
  const val = (x) => (x == null ? "" : maskEsc(x));
  const pill = (k, t, on, a) => `<button type="button" aria-pressed="${on}" data-${a}="${k}">${maskEsc(t)}</button>`;
  const more = v.coats || v.thickness_mm || v.amount || v.notes || F.more;
  f.innerHTML = `<div class="res-title" data-raw>${maskEsc(r ? r.scan : F.scan)}</div>
    <div class="fields">
      <label for="resMethod">Mold material<select id="resMethod">${resOpts(n.methods, v.method, "Choose")}</select></label>
      ${resProductField(F)}
      <label for="resSeam">Seam<select id="resSeam"${v.method ? "" : " disabled"}>${resOpts(seams, v.seam, "Choose")}</select></label>
      <label for="resMother">Mother mold<select id="resMother">${resOpts({ none: "None", ...n.mothers }, v.mother, "Not noted")}</select></label>
      <label for="resCasting">Casting material<select id="resCasting">${resOpts(n.castings, v.casting, "Not noted")}</select></label>
    </div>
    <div class="row-label" id="resOutL">How it came off</div>
    <div class="pills" role="group" aria-labelledby="resOutL">${Object.entries(n.outcomes).map(([k, t]) => pill(k, t, v.outcome === k, "out")).join("")}</div>
    ${v.outcome && (v.outcome !== "clean" || v.failed.length) ? `<div class="row-label" id="resFailL">What failed</div><div class="pills" role="group" aria-labelledby="resFailL">${Object.entries(n.failures).map(([k, t]) => pill(k, t, v.failed.includes(k), "fail")).join("")}</div>` : ""}
    <div class="fields"><label for="resCasts">Casts so far<input id="resCasts" type="number" step="1" min="0" max="100000" value="${val(v.casts)}"></label></div>
    ${resPlanned(r, v)}
    ${resPhotosField(F)}
    <details class="group" id="resMoreBox"${more ? " open" : ""}><summary><span>Amounts and notes</span></summary><div class="group-body">
      <div class="fields">
        <label for="resCoats">Coats<input id="resCoats" type="number" step="1" min="1" max="200" value="${val(v.coats)}"></label>
        <label for="res_thick_mm">Thickness (mm)<input id="res_thick_mm" type="number" step="0.1" min="0.1" max="500" value="${val(v.thickness_mm)}"></label>
        <label for="resAmount">Amount mixed<span class="two"><input id="resAmount" type="number" step="any" min="0" value="${val(v.amount)}"><select id="resUnit" aria-label="Unit of the amount mixed">${Object.entries(RES_UNITS).map(([k, t]) => `<option value="${k}"${k === v.amount_unit ? " selected" : ""}>${t}</option>`).join("")}</select></span></label>
      </div>
      <label class="stack" for="resNotes">Notes<textarea id="resNotes" maxlength="4000">${val(v.notes)}</textarea></label>
    </div></details>
    ${r?.measures ? resAdvice(r) : ""}
    <p class="res-err" id="resErr" role="alert"></p>
    <div class="card-acts"><button type="submit" class="btn primary">${F.id ? "Save changes" : "Save result"}</button><button type="button" class="btn" id="resCancel">Cancel</button>${F.id ? '<button type="button" class="btn" id="resDelete">Delete</button>' : ""}</div>`;
  if (focus) { f.scrollIntoView({ block: "start" }); $("#resMethod").focus({ preventScroll: true }); }
}
function resRead() { // what's in the fields now
  const F = RES.form; if (!F || !$("#resMethod")) return;
  Object.assign(F.v, { method: $("#resMethod").value, product: $("#resProductOwn") ? $("#resProductOwn").value : $("#resProduct").value === "*other" ? "" : $("#resProduct").value, seam: $("#resSeam").value, mother: $("#resMother").value, casts: $("#resCasts").value, coats: $("#resCoats").value,
    thickness_mm: $("#res_thick_mm").value, amount: $("#resAmount").value, amount_unit: $("#resUnit").value, casting: $("#resCasting").value, notes: $("#resNotes").value });
  F.more = $("#resMoreBox").open;
}
$("#resNew").onclick = () => resNew();
$("#resForm").addEventListener("change", (e) => {
  const F = RES.form;
  if (e.target.id === "resPhotoFile") { resAddPhotos([...e.target.files]); return; }
  if (e.target.id === "resProduct") {
    F.other = e.target.value === "*other"; const had = $("#resProductOwn"); resRead();
    F.v.product = F.other ? "" : e.target.value;
    if (F.other || had) { resFormRender(); $(F.other ? "#resProductOwn" : "#resProduct").focus(); }
    return;
  }
  if (e.target.id !== "resMethod") return;
  const known = resOwn(F.v); resRead(); const v = F.v; // the product of another material goes with it, a typed one stays
  if (known.includes(v.product)) v.product = "";
  if (!RES.d.seams_for[v.method]?.includes(v.seam)) v.seam = "";
  resFormRender(); $("#resMethod").focus();
});
$("#resForm").addEventListener("click", (e) => {
  const o = e.target.closest("[data-out]")?.dataset.out, x = e.target.closest("[data-fail]")?.dataset.fail;
  if (o || x) {
    resRead(); const v = RES.form.v;
    if (o) { v.outcome = o; } else v.failed = v.failed.includes(x) ? v.failed.filter((k) => k !== x) : [...v.failed, x];
    resFormRender(); $(o ? `#resForm [data-out="${o}"]` : `#resForm [data-fail="${x}"]`).focus({ preventScroll: true });
  }
  const at = e.target.closest("[data-shot]")?.dataset.shot, off = e.target.closest("[data-unshot]")?.dataset.unshot, again = e.target.closest("[data-again]");
  if (at) viewPhotos(RES.form.photos.map((p) => p.full), +at, RES.form.id ? resBy(RES.form.id).scan : RES.form.scan);
  if (off) resUnshot(+off);
  if (again) { again.disabled = true; resAgain(again.dataset.again); }
  if (e.target.id === "resAddPhoto") $("#resPhotoFile").click();
  if (e.target.id === "resCancel") { delete RES.drafts[RES.form.scan]; RES.form = null; resFormRender(); }
  if (e.target.id === "resDelete") resAskDelete(RES.form.id);
});
async function resUnshot(i) { // a kept photo is gone for good once the result is saved, so that one is asked about
  const F = RES.form, p = F.photos[i];
  if (p.id && !(await askFirst({ title: "Remove this photo?", text: "It is deleted from this computer when you save the changes.", yes: "Remove photo", danger: true }))) return;
  if (RES.form !== F) return;
  resRead(); F.photos.splice(F.photos.indexOf(p), 1); if (p.id) F.drop.push(p.id);
  resFormRender(); $("#resAddPhoto").focus({ preventScroll: true });
}
$("#resForm").addEventListener("submit", async (e) => {
  e.preventDefault(); resRead();
  const F = RES.form, err = (t) => { const p = $("#resErr"); if (p) { p.textContent = t; p.scrollIntoView({ block: "nearest" }); } };
  if (!F || F.busy) return;
  err("");
  if ([...$$("#resForm input[type=number]")].some((i) => i.validity.badInput)) { err("One of the numbers cannot be read."); return; }
  F.busy = true; let d = null, bad = "";
  await withBusy(F.id ? "Saving the changes" : "Saving the result", async () => {
    try { d = await api("/api/results", { op: "save", id: F.id, scan: F.scan, fields: F.v, drop: F.drop, photos: F.photos.filter((p) => !p.id).map((p) => ({ full: p.full.split(",")[1], small: p.small.split(",")[1] })), inputs: ADV.opt ? advInputs() : undefined }); } catch (x) { bad = x.message; }
  }, true);
  F.busy = false;
  if (!d) { err(bad); return; }
  const before = (RES.d.proposals || []).map((p) => p.limit + p.to).join();
  delete RES.drafts[F.scan]; RES.form = null; resFormRender(); $("#resFind").value = "";
  await resAfter(d);
  const fresh = d.proposals.length && d.proposals.map((p) => p.limit + p.to).join() !== before;
  $(fresh ? "#resProps" : "#resHead").scrollIntoView({ block: "start" });
  toast(fresh ? "Result saved. It suggests a change to a limit. Nothing changes until you accept it." : "Result saved.", true);
});
async function resAskDelete(id) {
  const r = resBy(id); if (!r) return;
  if (!(await askFirst({ title: "Delete this result?", text: `${r.scan}, ${RES.d.names.methods[r.result.method].toLowerCase()}, ${resDate(r.created)}. ${r.photos?.length ? `Its ${r.photos.length === 1 ? "photo is" : `${r.photos.length} photos are`} deleted too. ` : ""}It also stops counting toward limit changes. This cannot be undone.`, yes: "Delete result", danger: true }))) return;
  let d; try { d = await api("/api/results", { op: "delete", id }); } catch (e) { toast(e.message); return; }
  RES.form = null; resFormRender(); await resAfter(d); $("#resHead").scrollIntoView({ block: "start" }); toast("Result deleted.", true);
}
$("#resFind").addEventListener("input", () => { RES.all = false; resListRender(); });
$("#resMore").onclick = () => { RES.all = true; resListRender(); $("#resList").children[RES_FEW]?.focus({ preventScroll: true }); };
$("#resList").addEventListener("click", (e) => { const id = e.target.closest("[data-res]")?.dataset.res; if (id) resEdit(id); });
$("#resProps").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-prop]"); if (!b) return;
  let d; try { d = await api("/api/results", { op: b.dataset.prop, limit: b.dataset.limit, to: +b.dataset.to }); } catch (x) { toast(x.message); resOpen(true); return; }
  await resAfter(d);
  toast(b.dataset.prop === "accept" ? "Limit changed. You can change it back under Limits." : "No change made. It is suggested again if new results support it.", true);
});

// ------------------------------------------------------------ side panel tabs
// One job per tab. Each tab keeps its own scroll place.
const tabScroll = {};
function curTab() { return $("#paneCut").dataset.tab || "cuts"; }
function showTab(t) {
  const pane = $("#paneCut"), sc = pane.querySelector(".scroll"), was = curTab();
  if (was === t) return;
  PIECES?.close(); // it belongs to the Mold tab
  tabScroll[was] = sc.scrollTop;
  pane.dataset.tab = t;
  $$("#ptabs [data-tab]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === t)));
  sparePlace(t);
  sc.scrollTop = tabScroll[t] || 0;
  if (t !== "scan" && KEEP?.on) keepOff();
  drawSizer();
  if (S.T && (t === "scan" || was === "scan" || t === "mask" || was === "mask")) refresh({ keepHandle: true });
  maskVis();
  if (t === "mold") { advOpen(); resOpen(); boxOpen(); twoRender(); twoOpen(); handRender(); handOpen(); }
  if (S.T && (t === "mold" || was === "mold") && (BOX.r?.previews || TWO.r?.previews || HAND.r?.previews)) refresh({ keepHandle: true });
}
$$("#ptabs [data-tab]").forEach((b) => b.onclick = () => showTab(b.dataset.tab));
function paintTabs() {
  const d = S.scan ? modelDims() : null; // from the numbers, not the text (that may be in cm or inches)
  $("#tabScan").textContent = d && d.length >= 3 ? `${Math.round(+d[2])} mm` : "";
  $("#tabCuts").textContent = S.T ? `${S.T.pieces.length} piece${S.T.pieces.length === 1 ? "" : "s"}` : "";
  $("#tabInsert").textContent = S.insert?.on ? "on" : "off";
  $("#tabSettings").textContent = contourStyle() ? `${+S.settings.contour_mm} mm` : S.settings?.wall_mm != null ? `${+(+S.settings.wall_mm).toFixed(2)} mm` : "";
}

// ------------------------------------------------------------ steps
function go(step) {
  const offPlates = S.step === "done" && S.show === "plates" && step !== "done"; // the plates are laid out away from the scan
  S.step = step;
  if (step !== "cut") PIECES?.close();
  $$(".step").forEach((b) => b.classList.toggle("on", b.dataset.step === step));
  $(".step[data-step=cut]").disabled = !S.scan;
  $(".step[data-step=done]").disabled = !S.build;
  $("#paneLoad").hidden = step !== "load"; $("#paneCut").hidden = step !== "cut"; $("#paneDone").hidden = step !== "done";
  $("#drop").hidden = step !== "load";
  $("#toolhdr").hidden = step === "load"; $("#outliner").hidden = step === "load"; renderOutliner();
  if (step !== "cut") $("#hint").textContent = step === "done" ? "Scene list: the eye on a folder hides everything in it, the eye on a row just that part · Alt+H shows everything" : "Drop a scan on the view, or press Ctrl+O";
  else if (S.T) setMode(S.mode || "pieces");
  $("#rail").hidden = step !== "cut"; $("#viewTools").hidden = step !== "cut" && step !== "done"; $("#editTools").hidden = step !== "cut"; $("#toggles").hidden = step !== "cut"; $("#legend").hidden = step !== "cut"; $("#hud").hidden = step !== "cut";
  if (step !== "cut") { $("#keys").hidden = true; closeMenu(); }
  $("#labels").hidden = step !== "cut";
  $("#doneTools").hidden = step !== "done"; $("#spreadBox").hidden = step !== "done" || S.show === "plates";
  groups.latex.visible = step === "cut" || (step === "done" && (S.show === "latex" || S.show === "flange"));
  drawSplitApart(); // the model's own pulled-apart parts show only on the Scan tab
  groups.slicePlan.visible = step === "cut" && $("#tSlices").checked;
  groups.pour.visible = step === "cut" && $("#tPour").checked;
  groups.insert.visible = step === "cut" && !!S.insert?.on;
  groups.pieces.visible = step === "done" && S.show !== "slices" && S.show !== "plates";
  groups.plates.visible = step === "done" && S.show === "plates";
  groups.slices.visible = step === "done" && (S.show === "slices" || (S.show === "latex" && !!S.build?.slices_only));
  if (step === "load") { groups.latex.visible = false; loadRecent(); }
  if (step === "cut" && S.T) refresh();
  else { detachHandle(); groups.planes.visible = groups.regions.visible = groups.arrows.visible = false; }
  const see = step === "done" && S.show === "latex" && !S.build?.slices_only;
  groups.pieces.children.forEach((m) => {
    const op = m.userData.op ?? 1, o = see ? Math.min(op, 0.32) : op;
    m.material.transparent = o < 1; m.material.opacity = o; m.material.depthWrite = o >= 1; m.material.needsUpdate = true;
  });
  for (const m of new Set([latexMesh, outMesh])) if (m) { m.material.transparent = step === "done"; m.material.opacity = step === "done" ? 0.9 : 1; m.material.depthWrite = true; m.material.needsUpdate = true; }
  applyInsView();
  maskVis();
  if (offPlates && step === "cut") viewFrom("fit");
}
$$(".step").forEach((b) => b.onclick = () => go(b.dataset.step));
$("#drop").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("#fileInput").click(); } });
document.addEventListener("pointerdown", (e) => { const t = $("#toggles"); if (t.open && !t.contains(e.target)) t.open = false; }, true);
document.addEventListener("keydown", (e) => { const t = $("#toggles"); if (e.key === "Escape" && t.open) { t.open = false; t.querySelector("summary").focus(); } }, true);

// file in
async function takeFile(file) {
  if (!file) return;
  if (!/\.(stl|obj|ply|blend)$/i.test(file.name)) { toast("GnomeShell opens STL, OBJ, PLY and .blend files. Export the model as one of those and drag it in."); return; }
  let info = null;
  await openInTab(null, async () => (info = await api("/api/load", await file.arrayBuffer(), file.name)));
  const big = info ? Math.max(...info.dims) : 99;
  if (info && !info.grown && big < 30) {
    showTab("scan");
    toast(`This scan is only ${big} mm across. If it was saved in cm or inches, choose that under File units.`);
  }
}
$("#fileInput").onchange = (e) => takeFile(e.target.files[0]);
const view = $("#view");
// only a file dragged in from outside shows the drop screen: dragging the view round
// can start the browser's own drag of a label or selected text, which isn't a file
const dragsFile = (e) => !!e.dataTransfer && [...(e.dataTransfer.types || [])].includes("Files");
["dragenter", "dragover"].forEach((t) => view.addEventListener(t, (e) => { if (!dragsFile(e)) return; e.preventDefault(); $("#drop").classList.add("over"); if (S.step !== "load") $("#drop").hidden = false; }));
["dragleave", "drop"].forEach((t) => view.addEventListener(t, (e) => { if (!dragsFile(e)) return; e.preventDefault(); $("#drop").classList.remove("over"); if (S.step !== "load") $("#drop").hidden = true; }));
view.addEventListener("drop", (e) => { if (dragsFile(e) && e.dataTransfer.files[0]) takeFile(e.dataTransfer.files[0]); });
// and the view's own bits (labels, the canvas) are never dragged by the browser
view.addEventListener("dragstart", (e) => { if (!dragsFile(e)) e.preventDefault(); });

// a scan that came in only millimetres across gets scaled up on loading: say so
function grownNote(info) {
  showTab("scan");
  toast(`This scan came in only ${+(+info.grown.was).toPrecision(2)} mm across, so it was probably saved in meters or another unit. ` +
    `GnomeShell made it ${info.grown.factor}× bigger: it is now ${fmtDims(info.size || info.dims)} mm. If that is not right, type the real size under Size.`, true);
}
async function openRecent(name) {
  await openInTab(name, () => api("/api/load_recent", { name }));
}
async function fileMenu() {
  const b = $("#fileMenu"), r = b.getBoundingClientRect();
  const list = (await api("/api/recent").catch(() => null)) || [];
  const here = S.scan && S.scan.name;
  const items = [{ label: "New tab", key: "Ctrl+T", act: () => newTab() }, { label: "Open scan…", key: "Ctrl+O", act: () => $("#fileInput").click() }];
  const recent = list.filter((x) => x.name !== here).slice(0, 8);
  if (recent.length) {
    items.push("-");
    recent.forEach((x) => items.push({ label: x.name, act: () => openRecent(x.name) }));
  }
  items.push("-", { label: "Show this scan's folder", disabled: !here, act: () => openOut("folder", here) });
  items.push({ label: "Close tab", key: "Ctrl+W", disabled: TABS.active == null, act: () => askCloseTab(TABS.active) });
  openMenu(r.left, r.bottom + 2, items);
  $("#ctx").classList.add("file-menu");
}
$("#fileMenu").onclick = async (e) => { e.stopPropagation(); if (!$("#ctx").hidden && $("#ctx").dataset.menu === "file") { closeMenu(); return; } await fileMenu(); $("#ctx").dataset.menu = "file"; };
addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "o") { e.preventDefault(); $("#fileInput").click(); }
});
async function loadRecent() {
  const list = await api("/api/recent").catch(() => null);
  const box = $("#recent");
  if (!list || !list.length) return;
  const rows = list.map((r) => {
    const b = document.createElement("button"); b.type = "button";
    const dims = r.scan_dims ? `${sizeHTML(r.scan_dims)} · ` : "";
    const what = r.built_at && r.built_at >= (r.saved_at || "") ? (r.slices_only ? `test slices built ${dayText(r.built_at)}` : `${r.pieces} pieces · built ${dayText(r.built_at)}`) : `layout saved ${dayText(r.saved_at)}`;
    b.innerHTML = `<span class="strong"></span><span class="mono">${dims}${what}${r.layouts ? ` · ${r.layouts} saved layout${r.layouts === 1 ? "" : "s"}` : ""}</span>`;
    b.querySelector(".strong").textContent = r.name;
    b.onclick = () => openRecent(r.name);
    return { text: r.name, el: b };
  });
  longList(box, rows, { few: 6, search: "Search scans", noun: "scans" });
}

// ------------------------------------------------------------ phone scans
// Photos from the GnomeShell Scan phone app come in over Wi-Fi; the engine
// builds the 3D model from them (photoscan.py). This panel shows the code the
// app needs, the scans as they build, and opens a finished one like any scan.
let phoneSig = "";
async function loadPhone() {
  const r = await api("/api/phone").catch(() => null);
  if (!r) return;
  if (r.error && !r.code) { $("#phoneAddr").textContent = r.error; return; }
  $("#phoneCode").textContent = r.code.replace(/(\d{3})(\d{3})/, "$1 $2");
  $("#phoneAddr").textContent = r.error ? r.error : `Address: ${(r.addresses || []).map((a) => a + ":" + r.port).join(" or ") || "not found"}`;
  const sel = $("#phoneDetail");
  if (!sel.options.length) Object.entries(r.details).forEach(([k, v]) => sel.add(new Option(v, k)));
  if (document.activeElement !== sel) sel.value = r.detail;
  const sig = JSON.stringify(r.scans);
  if (sig === phoneSig) return;
  phoneSig = sig;
  const box = $("#phoneScans");
  if (!r.scans.length) { box.innerHTML = '<p class="muted">No phone scans.</p>'; return; }
  const rows = r.scans.map((s) => {
    const d = document.createElement("div"); d.className = "pscan";
    d.innerHTML = '<div class="ps-top"><span class="strong"></span><span class="ps-when mono"></span></div><div class="ps-msg"></div><div class="ps-acts"></div>';
    d.querySelector(".strong").textContent = s.name || s.id;
    d.querySelector(".ps-when").textContent = `${s.photos || 0} photos · ${dayText(s.created, true)}`;
    const msg = d.querySelector(".ps-msg");
    const st = s.state;
    msg.textContent = st === "receiving" ? "Photos coming in from the phone…"
      : st === "received" ? "All photos here. Press Build to make the 3D model."
      : st === "queued" ? "Waiting its turn…"
      : st === "building" ? `${s.message || "Building"} · ${s.percent || 0}%`
      : st === "done" ? (s.message || "Ready") + (s.seconds ? ` · took ${Math.max(1, Math.round(s.seconds / 60))} min` : "")
      : st === "failed" ? "Not built: " + (s.error || s.message || "")
      : st === "stopped" ? (s.message && s.message !== "Stopped" ? s.message : "Stopped.") : (s.message || "");
    msg.classList.toggle("ok", st === "done"); msg.classList.toggle("bad", st === "failed");
    if (st === "building" || st === "queued") {
      const b = document.createElement("div"); b.className = "ps-bar"; b.innerHTML = "<i></i>";
      b.firstChild.style.width = (s.percent || 0) + "%"; d.insertBefore(b, d.querySelector(".ps-acts"));
    }
    const acts = d.querySelector(".ps-acts");
    const add = (label, primary, fn) => { const b = document.createElement("button"); b.type = "button"; b.className = "btn sm" + (primary ? " primary" : ""); b.textContent = label; b.onclick = fn; acts.appendChild(b); };
    if (s.has_model) add("Open scan", false, () => openPhoneScan(s.id));
    if (st === "building" || st === "queued") add("Stop", false, () => api("/api/phone/stop", { id: s.id }).then(loadPhone).catch((e) => toast(e.message)));
    else if (st !== "receiving") add(s.has_model ? "Build again" : "Build 3D model", false, () => api("/api/phone/build", { id: s.id }).then(() => { toast("Building the 3D model. It takes a while: you can keep using GnomeShell.", true); loadPhone(); }).catch((e) => toast(e.message)));
    add("Open folder", false, () => api("/api/phone/folder", { id: s.id }).catch((e) => toast(e.message)));
    return { text: s.name || s.id, el: d };
  });
  const find = box.querySelector(".find"), typing = find && document.activeElement === find, at = find?.selectionStart;
  longList(box, rows, { few: 5, search: "Search phone scans", noun: "phone scans" });
  if (typing) { const n = box.querySelector(".find"); n?.focus(); n?.setSelectionRange(at, at); } // a scan's progress moved on while somebody was typing
}
async function openPhoneScan(id) {
  await openInTab(null, () => api("/api/phone/open", { id }));
}
$("#phoneNewCode").onclick = () => api("/api/phone/settings", { new_code: true }).then(() => { phoneSig = ""; loadPhone(); toast("New code made. Type it into the phone app.", true); }).catch((e) => toast(e.message));
$("#phoneDetail").onchange = (e) => api("/api/phone/settings", { detail: e.target.value }).catch((e2) => toast(e2.message));
setInterval(() => { if (S.step === "load" && !document.hidden) loadPhone(); }, 3000);

// ------------------------------------------------------------ build
// every line between two pieces, so channels that a line would cut get skipped
function engineCuts(T) {
  const byId = new Map(T.cells.map((L) => [L.id, L]));
  const cuts = [];
  for (const s of T.segs) {
    const pl = T.planes.get(s.cut);
    for (const [a, b] of s.pairs) {
      const scope = [...byId.get(a).hs, ...byId.get(b).hs].filter((h) => h.cut !== s.cut).map((h) => [h.point.toArray(), h.n.toArray()]);
      cuts.push({ id: s.cut, point: pl.n.clone().multiplyScalar(pl.d).toArray(), normal: pl.n.toArray(), scope });
    }
  }
  return cuts;
}
// When the model fills its box into the corners, the engine makes the box
// bigger so the bungee channels stay clear of the latex. It says by how much,
// and the printer fit and the insert's holder go by that box. The cuts are
// placed across T.boxLo to T.boxHi, which stays as it is, so none of them move.
const ROOM = { key: null, base: null, mesh: null, tight: false, grown: 0, timer: 0, box: null }; // box: the whole box, with a two-piece skin's edges and the seam cards' flaps in it
const shellBox = (T) => ROOM.box ? { lo: ROOM.box.slice(0, 3), hi: ROOM.box.slice(3) } : ({ lo: [T.boxLo[0] - ROOM.grown, T.boxLo[1] - ROOM.grown, T.boxLo[2]], hi: [T.boxHi[0] + ROOM.grown, T.boxHi[1] + ROOM.grown, T.boxHi[2]] });
function measureRoom(T) {
  const s = S.settings;
  const mesh = (EDGES.skin || outMesh).uuid;
  if (ROOM.mesh !== mesh) Object.assign(ROOM, { mesh, base: null, tight: false, grown: 0, box: null });
  const two = twoFresh() || edgesOn() ? twoSpec() : null; // once it is worked out, so this doesn't hold up the engine
  const flaps = flapSpecs();
  if (flaps === null) return; // it comes back once the cards are worked out
  if (ROOM.box && !two && !flaps.length) Object.assign(ROOM, { box: null, base: null, key: null });
  const none = contourStyle() || (!(+s.holes_per_corner >= 1) && !two && !flaps.length) || !S.cuts.length;
  const base = none ? "" : JSON.stringify([mesh, T.frame.ex.toArray(), T.frame.ey.toArray(),
    ...["wall_mm", "bottom_trim_mm", "hole_d_mm", "holes_per_corner", "hole_edge_mm", "channel_pairs", "pair_gap_mm", "pour_extend_mm", "pour_flare_deg"].map((k) => s[k]), two && twoKey(), flaps.length ? SEAM.info.key : 0]);
  const cuts = none ? [] : engineCuts(T), key = base + (ROOM.base === base && !ROOM.tight ? "" : JSON.stringify(cuts));
  if (key === ROOM.key) return;
  clearTimeout(ROOM.timer);
  ROOM.key = key;
  if (none) { ROOM.base = base; ROOM.tight = false; ROOM.grown = 0; ROOM.box = null; return; }
  if (ROOM.base === base && !ROOM.tight) return;
  ROOM.timer = setTimeout(async () => {
    const r = await api("/api/box", { cuts, frame: [T.frame.ex.toArray(), T.frame.ey.toArray()], settings: s, two_piece: two, seam_cards: flaps }).catch(() => null);
    if (ROOM.key !== key) return; // something changed since: that has its own turn
    if (!r) { ROOM.key = null; return; } // asked again at the next change
    const was = JSON.stringify([ROOM.grown, ROOM.box]);
    Object.assign(ROOM, { base, tight: r.tight, grown: r.grown_mm, box: r.box || null });
    if (!r.tight) ROOM.key = base;
    if (was !== JSON.stringify([ROOM.grown, ROOM.box])) refresh();
  }, 400);
}
function shellArgs(T, cuts = engineCuts(T)) { // the cuts and pieces as a build gets them
  const plans = T.slicePlans || slicePlans(T);
  return { cuts, frame: [T.frame.ex.toArray(), T.frame.ey.toArray()], two_piece: twoSpec(),
    pieces: T.pieces.map((P, i) => ({ id: P.id, ...pieceSpec(T, P), pull: T.pull[i].toArray(), order: T.order[i], slice: planJSON(plans[i]) })) };
}
async function startBuild(slicesOnly, send, checked, cards) { // cards: the seam cards to build, once any trouble with them is settled
  if (!S.cuts.length || !S.T) { toast("Add at least one cut first."); return; }
  if (EDGES.wait) { toast("Working out the rubber edges first.", true); await edgesSettled(); } // the pieces' ways off go by them
  if (S.scan && !S.scan.watertight) { toast($("#scanWarnText").textContent); showTab("scan"); return; }
  const T = S.T;
  if (T.locked.length) { toast(`Pieces ${T.locked.map((i) => i + 1).join(", ")} cannot come off as set. Change one of their arrows first.`); return; }
  if (!slicesOnly && insPokes()) return;
  if (S.two?.on && twoTrouble()) { toast(twoTrouble()); showTab("mold"); twoShowPanel(); return; }
  if (send && !String(S.settings.gnomework_token || "").trim()) {
    toast("Paste the GnomeWork token under Settings, Printing first. GnomeWork makes it with php artisan gnomeshell:token.");
    showTab("settings"); return;
  }
  if (!cards && (!slicesOnly || skinIs())) { // test slices need the room for a flap too
    cards = seamSpecs();
    if (cards.some((c) => c.along) || (cards.length && skinIs())) {
      if (SEAM.info?.key !== seamKey()) await withBusy("Checking the seam cards", async () => {
        clearTimeout(seamT);
        for (let k = 0; ; k++) {
          try { const key = seamKey(), r = await api("/api/seam", { cards: seamSpecs() }); SEAM.info = { key, cards: r.cards }; updateSeam(); break; } catch (e) {
            if (!/Still working/.test(e.message) || k > 60) throw e;
            await new Promise((r) => setTimeout(r, 500));
          }
        }
      });
      if (SEAM.info?.key !== seamKey()) return; // it said why
      const bad = slicesOnly ? [] : seamTrouble(); seamNotes();
      if (slicesOnly) cards = flapSpecs() || [];
      if (bad.length) { askSeamCards(bad, cards, send, checked); return; }
    }
  }
  const cuts = engineCuts(T);
  // a cut that only just touches a flat bit or the tip of a bump can leave a
  // piece that isn't closed: say so before building, and offer to move it
  const tab = tabNow(); // the tab this build belongs to, even if another is picked while the cuts are checked
  if (!slicesOnly && !checked) {
    const r = await api("/api/cut_check", { cuts }).catch(() => null);
    if (r && ((r.risky && r.risky.length) || (r.spouts && r.spouts.length))) { askRiskyCuts(r.risky || [], send, r.spouts || [], cards); return; }
  }
  // it goes in the engine's queue and builds in the background; buildFinished() shows it when it's done
  api("/api/build", { ...shellArgs(T, cuts), settings: S.settings, slices_only: !!slicesOnly, send: !!send, insert: slicesOnly ? null : insSpec(), seam_cards: cards || [] })
    .then((j) => {
      if (tab) { tab.job = j; tab.unseen = false; }
      renderTabs(); pollBuilds();
      if (j.place) toast(`${j.place === 1 ? "1 build is" : `${j.place} builds are`} ahead of this one. It starts by itself; you can keep working.`, true);
    })
    .catch((e) => toast(e.message));
}
// a leaning card that can't be made, or that the mother mold would catch on, is never built without asking
function askSeamCards(bad, cards, send, checked) {
  const stuck = bad.some((b) => b.stop), many = bad.length > 1, rest = cards.filter((_, k) => !bad.some((b) => b.k === k));
  $("#cutAskTitle").textContent = many ? "Some seam cards need another look" : `Seam card ${bad[0].k + 1} ${stuck ? "cannot be made" : "would catch on the mother mold"}`;
  $("#cutAskText").textContent = bad.map((b) => `${many ? `Card ${b.k + 1}: ` : ""}${b.text}`).join(" ");
  $("#cutAskNo").hidden = stuck; $("#cutAskNo").textContent = "Build as is";
  $("#cutAskYes").hidden = false; $("#cutAskYes").textContent = many ? "Build without them" : "Build without it";
  $("#cutAsk").hidden = false; $("#cutAskYes").focus();
  $("#cutAskNo").onclick = () => { $("#cutAsk").hidden = true; startBuild(false, send, checked, cards); };
  $("#cutAskYes").onclick = () => { $("#cutAsk").hidden = true; startBuild(false, send, checked, rest); };
}
function askRiskyCuts(risky, send, spouts = [], cards = undefined) {
  const name = (x) => `Cut ${cutIndex(x.id) + 1}`;
  const what = (x) => x.why === "flat" ? "runs right along a flat bit of the scan" : "only just catches the tip of a bump";
  // one move per cut: a cut through a spout as well as risky moves for the first reason found
  const byCut = new Map();
  for (const x of [...risky, ...spouts]) if (x.move_mm != null && cutById(x.id) && !byCut.has(x.id)) byCut.set(x.id, x);
  const movable = [...byCut.values()];
  $("#cutAskTitle").textContent = !risky.length ? (spouts.length === 1 ? `${name(spouts[0])} runs through a spout` : "Some cuts run through spouts")
    : risky.length === 1 && !spouts.length ? `${name(risky[0])} may leave a piece that is not closed` : "Some cuts may leave pieces that are not closed";
  $("#cutAskText").textContent = [...risky.map((x) => `${name(x)} ${what(x)}, so it can leave a sliver of wall the pieces cannot close round.` +
    (x.move_mm != null ? ` Moving it ${f1(Math.abs(x.move_mm))} mm clears it.` : " Try moving it a few mm.")),
  ...spouts.map((x) => `${name(x)} runs through ${x.kind === "vent" ? "a vent" : "the pour spout"}, so its opening would be split between two pieces. Moving it ${f1(Math.abs(x.move_mm))} mm clears it.`)].join(" ");
  $("#cutAskNo").hidden = false;
  $("#cutAskYes").hidden = !movable.length;
  $("#cutAskYes").textContent = movable.length === 1 ? `Move it ${f1(Math.abs(movable[0].move_mm))} mm and build` : "Move them and build";
  $("#cutAsk").hidden = false; (movable.length ? $("#cutAskYes") : $("#cutAskNo")).focus();
  $("#cutAskNo").onclick = () => { $("#cutAsk").hidden = true; startBuild(false, send, true, cards); };
  $("#cutAskYes").onclick = () => {
    $("#cutAsk").hidden = true;
    for (const x of movable) {
      const c = cutById(x.id), inf = infoOf(x.id);
      if (!c || !inf || !inf.valid) continue;
      const span = inf.range[1] - inf.range[0];
      const along = inf.n.dot(new V3(...x.normal)) < 0 ? -1 : 1; // the check moved it along the normal it was sent
      if (span > 0) { c.pos = Math.min(0.99, Math.max(0.01, c.pos + along * x.move_mm / span)); c.auto = false; }
    }
    renderCuts(); refresh();
    startBuild(false, send); // checks again where they ended up
  };
}
$("#cutAsk").addEventListener("keydown", (e) => {
  if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); $("#cutAsk").hidden = true; }
});
$("#cutAsk").addEventListener("pointerdown", (e) => { if (e.target === $("#cutAsk")) $("#cutAsk").hidden = true; });
$("#build").onclick = () => startBuild(false);
$("#buildSlices").onclick = () => startBuild(true);
$("#sendSlices").onclick = () => startBuild(true, true);
$("#buildNow").onclick = () => { go("cut"); startBuild(false); };

// the files of a build under one heading; a press opens the file
function fileList(id, list, name) {
  const el = $(id), mb = (b) => b > 1e6 ? (b / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1e3)) + " KB";
  el.innerHTML = list.map((f) => `<button type="button" title="Open this file"><span data-raw></span><span class="mono">${mb(f.size)}</span></button>`).join("");
  [...el.children].forEach((d, i) => { d.firstChild.textContent = list[i].name; d.onclick = () => openOut("file", name, list[i].name); });
  el.previousElementSibling.hidden = el.hidden = !list.length;
}
async function showBuild(res) {
  groups.pieces.clear(); groups.slices.clear();
  if (res.box) { await showBoxBuild(res); return; }
  boxDoneLabels(false);
  let k = 0;
  // the insert's parts and the seam cards have their own colours; the silicone is see-through
  const look = { holder: ["#a77ce8", 1], cup: ["#c9b27a", 1], insert: ["#4f9be0", 0.55], pour: ["#4f9be0", 0.55], seam: ["#a28cf0", 1], ...TWO_LOOK };
  for (const p of res.previews) {
    const g = await loadSTL(p.url);
    const kind = p.kind || (p.test ? "test" : p.holder ? "holder" : "piece");
    const [col, op] = look[kind] || [null, 1];
    const mat = new THREE.MeshStandardMaterial({ color: kind === "test" ? COL.slice : skinCol(p.name) ? skinCol(p.name) : col ? new THREE.Color(col) : new THREE.Color(pieceColor(k++)), roughness: 0.6, side: THREE.DoubleSide,
      transparent: op < 1, opacity: op, depthWrite: op >= 1 });
    const m = new THREE.Mesh(g, mat); m.userData.pull = new V3(...p.pull); m.userData.name = p.name; m.userData.kind = kind; m.userData.label = p.label; m.userData.op = op;
    if (op < 1) m.renderOrder = 2;
    (kind === "test" ? groups.slices : groups.pieces).add(m);
  }
  spread();
  drawPlates(res);
  const put = (id, list) => fileList(id, list, res.name);
  const first = res.files.filter((f) => /TEST|test[_ ]slices| - flange/.test(f.name)); // the flange comes before the skin, and so before the shell
  const shell = res.files.filter((f) => /^SHELL_\d+[A-Z]?\.stl$|^shell\.3mf$|^plate \d+\.3mf$/.test(f.name));
  const forIns = res.files.filter((f) => /^(holder|insert_cup)\.| - seam card/.test(f.name));
  const other = res.files.filter((f) => !first.includes(f) && !shell.includes(f) && !forIns.includes(f));
  put("#filesFirst", first); put("#filesShell", shell); put("#filesInsert", forIns); put("#filesOther", other);
  const only = !!res.slices_only;
  $("#doneTools [data-show=shell]").hidden = only; $("#doneTools [data-show=flange]").hidden = !res.two_piece;
  $("#doneTools [data-show=plates]").hidden = !(res.plates || []).length;
  $("#doneTools [data-show=latex]").textContent = res.skin ? (only ? "On the skin" : "With skin") : only ? "On the latex" : "With latex";
  $("#openBambu").hidden = only; $("#buildNow").hidden = !only; $("#sendShell").hidden = only;
  $("#shellNext").hidden = !only;
  $("#doneTitle").textContent = only ? `Test slices cut in ${res.seconds} s` : `Shell built in ${res.seconds} s`;
  $("#doneSub").textContent = only ? `${res.pieces} ${res.pieces === 1 ? "slice" : "slices"}, ${res.slice_mm} mm thick` :
    `${res.pieces} pieces${res.loose_bits_removed ? `, ${res.loose_bits_removed} loose bits removed` : ""}`;
  const d = res.box_mm || [0, 0, 0];
  const openP = res.open_pieces || [];
  $("#doneWarn").hidden = !openP.length;
  $("#doneWarn").textContent = openP.length ? `${openP.map((n) => n.replace("SHELL_", "Piece ").replace("_TEST", " test slice")).join(", ")} did not come out closed, so do not print ${openP.length === 1 ? "it" : "them"}. GnomeShell already tried mending ${openP.length === 1 ? "it" : "them"}${openP.some((n) => /^SHELL_\d+[A-Z]$/.test(n)) ? " and moving the cut that splits it to fit your printer" : ""}. Move the cut near ${openP.length === 1 ? "it" : "them"} a few mm and build again.` : "";
  if (only) {
    $("#doneKv").innerHTML = `
    <dt>Shell box</dt><dd>${d.join(" × ")} mm</dd>
    <dt>Fits your plate</dt><dd style="color:${res.fits_plate ? "var(--ok)" : "var(--bad-ink)"}">${res.fits_plate ? "yes" : "no"}</dd>
    <dt>Slices</dt><dd>${S.settings.test_slice_style === "VERTICAL" ? "upright, across the seam" : "level"}</dd>` + skinBuilt(res);
    $("#doneOrder").innerHTML = "";
    showFolder(res.folder);
    return;
  }
  $("#doneKv").innerHTML = `
    ` + (res.shell_style === "CONTOUR" ? `<dt>Shell</dt><dd>contour shell · ${d.join(" × ")} mm across</dd>
    <dt>Cord notches</dt><dd>${res.notches}</dd>
    <dt>Alignment bumps</dt><dd>${res.bumps || "none"}</dd>
    <dt>Pour stand</dt><dd>${res.stand_mm ? `${res.stand_mm} mm skirt ring at the top: turn it over to pour` : maskEsc(res.stand_note || "none")}</dd>` : `<dt>Box</dt><dd>${d.join(" × ")} mm${res.box_grown_mm ? `. ${res.box_grown_mm} mm bigger on each side than the wall alone needs, to make room for the bungee channels at the latex's corners` : ""}</dd>
    <dt>Bungee channels</dt><dd>${res.channels}${res.skipped_channels ? ` (${res.skipped_channels} skipped at a cut)` : ""}${res.moved_channels ? `. ${res.moved_channels === res.channels ? "All" : res.moved_channels} moved toward the corner edge, by up to ${res.channel_moved_mm} mm, to keep the full wall to the latex` : ""}</dd>`) + `
    <dt>Fits your printer</dt><dd style="color:${res.fits_plate || (res.split_pieces || []).length ? "var(--ok)" : "var(--bad-ink)"}">${res.fits_plate ? "yes" : (res.split_pieces || []).length ? "each part does" : "no"}</dd>` + ((res.plates || []).length ? `
    <dt>Plates</dt><dd>${res.plates.length}${res.plates.filter((p) => p.kind !== "test").length > 1 ? `, all in shell.3mf` : ", in shell.3mf"}</dd>` : "") + ((res.split_pieces || []).length ? `
    <dt>Split to fit</dt><dd>${res.split_pieces.every((s) => !s.pegs)
      ? `${res.split_pieces.map((s) => `${s.piece.replace("SHELL_", "piece ")} into ${s.parts}`).join(", ")}. Too thin for pegs: glue the parts together.`
      : res.split_pieces.map((s) => `${s.piece.replace("SHELL_", "piece ")} into ${s.parts}, ${s.pegs ? `${s.pegs} pegs` : "glue (too thin for pegs)"}`).join("; ")}${res.split_pieces.some((s) => s.nudged_mm)
      ? ` ${res.split_pieces.filter((s) => s.nudged_mm).map((s) => `${s.piece.replace("SHELL_", "Piece ")}'s cut was moved ${Math.abs(s.nudged_mm)} mm so every part came out closed.`).join(" ")}` : ""}</dd>` : "") + `
    <dt>Pour collar</dt><dd>${+S.settings.pour_extend_mm ? S.settings.pour_extend_mm + " mm" : "off"}</dd>` + skinBuilt(res) + (res.bits_joined || res.bits_own_piece ? `
    <dt>Stray bits</dt><dd>${[res.bits_joined ? `${res.bits_joined} joined onto the piece beside ${res.bits_joined === 1 ? "it" : "them"}` : "", res.bits_own_piece ? `${res.bits_own_piece} big enough to be ${res.bits_own_piece === 1 ? "a piece of its own" : "pieces of their own"}` : ""].filter(Boolean).join(", ")}</dd>` : "") + (res.insert ? `
    <dt>Thinnest concrete</dt><dd style="color:${res.insert.thinnest_mm >= (S.insert.least || 20) ? "var(--ok)" : "var(--bad-ink)"}">${res.insert.thinnest_mm} mm</dd>
    <dt>Silicone to mix</dt><dd>about ${res.insert.silicone_l} L</dd>
    <dt>Holder</dt><dd>${res.insert.holder_mm.join(" × ")} mm</dd>
    <dt>Air holes</dt><dd>${res.insert.air_holes === 1 ? "1 (core too narrow for 3)" : res.insert.air_holes}</dd>
    <dt>Insert mold</dt><dd>${res.insert.cup_mm.join(" × ")} mm${res.insert.taper ? `, ${res.insert.taper}° taper` : ""}</dd>` : "") + (res.seam_cards ? `
    <dt>Seam cards</dt><dd>${res.seam_cards}, on the plate${(res.plates || []).filter((p) => p.kind !== "test").length > 1 ? "s" : ""}${res.flap_room ? `. The shell leaves room for ${res.flap_room.cards > 1 ? "their flaps" : "its flap"}${Math.max(...res.flap_room.bigger_mm) >= 1 ? `, and is bigger there` : ""}` : ""}</dd>` : "");
  if (res.two_piece) $("#doneKv").innerHTML += twoNumbers(res.two_piece);
  const ord = (res.order || []).filter((o) => o.order);
  const steps = [...new Set(ord.map((o) => o.order))].sort((a, b) => a - b);
  $("#doneOrder").innerHTML = ord.length && steps.length > 1 ? `<h2>Take them off in this order</h2><div class="order">${steps.map((s) =>
    `<div><span class="chip">${ordinal(s)}</span><span>${ord.filter((o) => o.order === s).map((o) => o.name.replace("SHELL_", "Piece ")).join(", ")}</span></div>`).join("")}</div>` :
    ord.length ? '<p class="muted small">The pieces can come off in any order.</p>' : "";
  const held = res.flap_room?.caught || [], watch = [...(res.room_words || []), ...(res.two_piece?.notes || []), ...(held.length ? [`Shell piece${held.length > 1 ? "s" : ""} ${held.join(" and ")} would catch on a seam card's flap coming off. Move the card, the cut or the piece's arrow and build again.`] : [])];
  if (watch.length) $("#doneOrder").innerHTML += `<h2>Watch for</h2><ul class="adv-list">${watch.map((t) => `<li class="less"><span>${advText(t)}</span></li>`).join("")}</ul>`;
  showFolder(res.folder);
  renderOutliner();
}
function showFolder(path) {
  const el = $("#donePath"), name = String(path || "").split(/[\\/]/).filter(Boolean).pop() || "";
  el.textContent = name ? `Saved in the folder "${name}"` : ""; el.title = path || "";
}
// every printed piece on printer plates, side by side, as the engine laid them out
function textSprite(text, h, color = "#c9cdd1", bg = null) {
  const c = document.createElement("canvas"), x = c.getContext("2d");
  x.font = "500 64px Inter, sans-serif";
  c.width = Math.max(88, Math.ceil(x.measureText(text).width) + (bg ? 48 : 24)); c.height = 88;
  if (bg) { x.fillStyle = bg; x.beginPath(); x.roundRect(2, 2, c.width - 4, c.height - 4, 40); x.fill(); }
  x.font = "500 64px Inter, sans-serif"; x.fillStyle = color; x.textBaseline = "middle"; x.textAlign = "center"; x.fillText(text, c.width / 2, 46);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace;
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: t, depthTest: false, transparent: true }));
  s.scale.set(h * c.width / c.height, h, 1); s.renderOrder = 20;
  return s;
}
function drawPlates(res) {
  dispose(groups.plates); groups.plates.clear();
  const plates = res.plates || [];
  if (!plates.length) return;
  const [W, D] = res.plate_bed, gap = Math.max(40, W * 0.18);
  const byName = new Map([...groups.pieces.children, ...groups.slices.children].map((m) => [m.userData.name, m]));
  let shellNo = 0;
  plates.forEach((pl, k) => {
    // several plates go in rows, so each stays big enough to see
    const cols = Math.ceil(Math.sqrt(plates.length)), g = new THREE.Group();
    g.position.x = (k % cols) * (W + gap); g.position.y = -Math.floor(k / cols) * (D + gap * 1.5);
    const bed = new THREE.Mesh(new THREE.PlaneGeometry(W, D), new THREE.MeshBasicMaterial({ color: "#2a3035", side: THREE.DoubleSide }));
    bed.position.set(W / 2, D / 2, -0.3);
    const edge = new THREE.LineSegments(lineGeometry([new V3(0, 0, 0), new V3(W, 0, 0), new V3(W, 0, 0), new V3(W, D, 0), new V3(W, D, 0), new V3(0, D, 0), new V3(0, D, 0), new V3(0, 0, 0)]),
      new THREE.LineBasicMaterial({ color: "#5d666e" }));
    const big = pl.items.some((it) => it.too_big), n = pl.items.filter((it) => !it.ghost).length;
    const nShell = plates.filter((p) => p.kind !== "test").length, nTest = plates.length - nShell;
    const title = pl.kind === "test" ? `Test slices${nTest > 1 ? ` ${k + 1 - nShell}` : ""}` : `Plate ${++shellNo}`;
    const label = textSprite(`${title} · ${n} ${n === 1 ? "part" : "parts"}${big ? " · too big" : ""}`, Math.max(10, W * 0.06));
    label.position.set(W / 2, -Math.max(14, W * 0.07), 0);
    g.add(bed, edge, label);
    for (const it of pl.items) {
      const src = byName.get(it.name); if (!src) continue;
      const m = new THREE.Mesh(src.geometry, it.too_big ? new THREE.MeshStandardMaterial({ color: COL.bad, roughness: 0.6, side: THREE.DoubleSide }) : src.material);
      m.matrixAutoUpdate = false; m.matrix.set(...it.matrix); m.userData.name = it.name;
      if (it.ghost) m.renderOrder = 2;
      g.add(m);
      if (it.ghost) continue; // the poured silicone, in its mold: not printed, so no tag of its own
      if (!src.geometry.boundingBox) src.geometry.computeBoundingBox();
      const bb = src.geometry.boundingBox.clone().applyMatrix4(m.matrix), c = bb.getCenter(new V3()), h = Math.max(8, W * 0.045);
      const text = (it.label || it.name.replace("SHELL_", "")) + (pl.items.some((o) => o.ghost && it.name === "CUP") ? " (silicone shown poured)" : "");
      const tag = textSprite(text, h, "#e9ecef", "rgba(22,24,26,0.78)");
      tag.position.set(c.x, c.y, bb.max.z + h * 0.8);
      g.add(tag);
    }
    groups.plates.add(g);
  });
}
function spread() {
  const v = +$("#spread").value; $("#spreadVal").textContent = `${v} mm`;
  groups.pieces.children.forEach((m) => { m.position.copy(m.userData.pull).multiplyScalar(v); if (m.userData.aside && S.show !== "latex") m.position.add(m.userData.aside); });
  groups.slices.children.forEach((m) => m.position.copy(m.userData.pull).multiplyScalar(S.show === "slices" ? v * 0.5 : 0));
}
function frameGroup(g) {
  const b = new THREE.Box3().setFromObject(g); if (b.isEmpty()) return;
  const c = b.getCenter(new V3()), r = Math.max(30, b.getSize(new V3()).length());
  camera.position.copy(c).add(new V3(0.8, -1, 0.55).normalize().multiplyScalar(r * 1.6));
  orbit.target.copy(c); orbit.update();
}
$("#spread").addEventListener("input", spread);
function framePlates() {
  const b = new THREE.Box3().setFromObject(groups.plates); if (b.isEmpty()) return;
  const c = b.getCenter(new V3()), s = b.getSize(new V3());
  // far enough back that every plate and the tallest piece are in view
  const fit = Math.max(s.x / camera.aspect, s.y + s.z * 0.6) / (2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)));
  camera.position.copy(c).add(new V3(0, -0.4, 1).normalize().multiplyScalar(fit * 1.35));
  orbit.target.copy(c); orbit.update();
}
function setShow(v) { S.show = v; $$("#doneTools button").forEach((x) => x.classList.toggle("on", x.dataset.show === v)); }
$$("#doneTools [data-show]").forEach((b) => b.onclick = () => {
  setShow(b.dataset.show); go("done"); spread();
  if (b.dataset.show === "slices") frameGroup(groups.slices);
  else if (b.dataset.show === "plates") { groups.plates.visible = true; framePlates(); }
  else boxFit();
});
// The window comes to the front by itself once it shows; Bambu Studio can take a few seconds to start.
function openOut(what, name, file) {
  toast(what === "folder" ? "Opening the folder…" : what === "file" ? `Opening ${file}…` : "Opening in Bambu Studio…", true, 4000);
  return api("/api/open", name === undefined ? { what } : { what, name, file }).catch((e) => toast(e.message));
}
$("#openBambu").onclick = () => openOut(S.build?.box ? "box" : "bambu", S.build?.name || S.scan?.name);
$("#openSlices").onclick = () => openOut("slices", S.build?.name || S.scan?.name);
$("#openFolder").onclick = () => openOut("folder", S.build?.name || S.scan?.name);
$("#backCuts").onclick = () => { go("cut"); if (S.build?.box) { showTab("mold"); boxShowPanel(); } };

// ------------------------------------------------------------ busy + toast
let pollT = null;
async function withBusy(title, fn, poll) {
  $("#busyTitle").textContent = title + "…"; $("#busySub").textContent = ""; $("#busy").hidden = false;
  if (poll) pollT = setInterval(async () => { try { const s = await api("/api/status"); $("#busySub").textContent = s.progress || ""; } catch (e) { /* engine busy */ } }, 700);
  try { await fn(); } catch (e) { toast(e.message); } finally { clearInterval(pollT); $("#busy").hidden = true; }
}
let toastT = null;
function toast(msg, good, ms = 6000) {
  const t = $("#toast"); t.textContent = msg; t.className = "toast" + (good ? " good" : ""); t.hidden = false;
  clearTimeout(toastT); toastT = setTimeout(() => (t.hidden = true), ms);
}

// ------------------------------------------------------------ app window
// let the engine know the window is open, and when it closes. If the engine
// goes away, or a different one takes over this port, say so instead of
// leaving buttons that quietly fail.
let engineBoot = null, pingMisses = 0, warnKind = null;
function engineWarn(kind, msg) {
  if (warnKind === "old" && kind !== "old") return; // the clearest reason stays
  warnKind = kind;
  const w = $("#engineWarn");
  if (!msg) { w.hidden = true; warnKind = null; return; }
  $("#engineWarnText").textContent = msg; w.hidden = false;
}
$("#engineWarnClose").onclick = () => {
  window.close();
  setTimeout(() => { $("#engineWarnText").textContent += " (Use the X at the top right to close it.)"; $("#engineWarnClose").hidden = true; }, 400);
};
async function ping() {
  if (UPDATING) return; // the engine is restarting on purpose
  try {
    const j = await (await fetch("/api/ping")).json();
    pingMisses = 0;
    if (j.version !== APP_VERSION) engineWarn("old", OLD_ENGINE);
    else if (engineBoot && j.boot && j.boot !== engineBoot)
      engineWarn("replaced", "GnomeShell was started again, so this window is out of date. Close it and keep working in the newer window.");
    else if (warnKind === "gone") engineWarn("gone", null);
    if (!engineBoot) engineBoot = j.boot;
  } catch (e) {
    if (++pingMisses >= 2) engineWarn("gone", "GnomeShell's engine has stopped, so this window cannot do anything. Close it and start GnomeShell again.");
  }
}
setInterval(ping, 5000);
ping();

// ------------------------------------------------------------ updates from GitHub
var UPDATING = false;
// a card at the bottom: Update or Ignore (ignoring skips that version; the next one asks again)
async function checkUpdate() {
  try {
    const u = await api("/api/update_check", {});
    if (!u.newer) return;
    let skipped = null; try { skipped = localStorage.getItem("gs.skipUpdate"); } catch (e) { /* none */ }
    if (skipped === u.latest) return;
    $("#updatePop").dataset.v = u.latest;
    $("#updTitle").textContent = `GnomeShell ${u.latest} is ready to install`;
    const notes = $("#updNotes"); notes.textContent = "";
    (u.notes || "").split("\n").map((l) => l.replace(/^\s*[-*]\s*/, "").trim()).filter(Boolean).slice(0, 5)
      .forEach((l) => { const d = document.createElement("div"); d.textContent = l; notes.appendChild(d); });
    $("#updatePop").hidden = false;
  } catch (e) { /* offline: no update shown */ }
}
$("#updIgnore").onclick = () => {
  try { localStorage.setItem("gs.skipUpdate", $("#updatePop").dataset.v); } catch (e) { /* not kept */ }
  $("#updatePop").hidden = true;
};
$("#updGo").onclick = () => updateNow($("#updatePop").dataset.v);
// Update works while GnomeShell is busy: it downloads straight away, and the
// engine installs it and restarts once the job on screen, queued builds and
// phone scans are done. The window then reloads by itself. A mold result that
// is typed but not saved holds it too, since reloading would lose it.
const resUnsaved = () => !!RES.form || Object.keys(RES.drafts).length > 0;
const updPing = async () => (await fetch(`/api/ping?hold=${resUnsaved() ? 1 : 0}`)).json();
const updScreen = (v) => { $("#busy").hidden = false; $("#busyTitle").textContent = `Updating GnomeShell to ${v}…`; $("#busySub").textContent = "Restarting with the new version…"; };
function updWaitText(v, waiting) {
  const words = { job: "what it is doing now", "phone scan": "the phone scan", "piece preview": "the mold preview", measuring: "measuring older scans again", "result form": "the mold result you are typing (save or cancel it)" };
  const what = waiting.map((w) => words[w] || `the ${w} in the queue`).join(" and ");
  return `GnomeShell ${v} is downloaded. It installs and restarts by itself after ${what}. Keep working: the window reloads then.`;
}
async function updateNow(v) {
  $("#updatePop").hidden = true;
  let r = null;
  await withBusy(`Downloading GnomeShell ${v}`, async () => {
    UPDATING = true;
    try { r = await api("/api/update_install", { hold: resUnsaved() }); } catch (e) { UPDATING = false; throw e; }
  });
  if (!r) return;
  const waiting = r.waiting || [];
  if (waiting.length) toast(updWaitText(v, waiting), true, 12000);
  else updScreen(v);
  waitForVersion(v);
}
async function waitForVersion(v) {
  // a restart that waits for builds can take a long time: keep looking until the engine says
  let gone = 0;
  for (;;) {
    await new Promise((res) => setTimeout(res, 1000));
    try {
      const j = await updPing();
      if (j.version === v) { location.reload(); return; }
      if (j.restart_error) { updFailed(j.restart_error); return; }
      gone = 0;
      if (j.restarting) updScreen(v);
    } catch (e) { updScreen(v); if (++gone > 180) break; } // restarting
  }
  updFailed(`GnomeShell ${v} is installed, but it could not restart by itself. Close this window and open GnomeShell again from its shortcut.`);
}
function updFailed(msg) {
  UPDATING = false;
  $("#busy").hidden = true;
  toast(msg, false, 20000);
}
addEventListener("pagehide", () => navigator.sendBeacon("/api/bye", ""));

// ------------------------------------------------------------ scan tabs
// Each open scan has a tab, like a browser's. The engine works on one scan at a
// time, so switching tabs opens that scan again (its cuts come back from the
// layout kept as you go) and puts back what the window showed: the step, the
// side panel tab, the view, the build, and the seam cards, printer cuts, gap
// webs and base you were trying. Builds wait their turn in the engine's queue
// and run in the background, so you can keep working in another tab.
const TABS = { list: [], active: null, seq: 1, saveT: null, poll: null };
function tabNow() { return TABS.list.find((t) => t.key === TABS.active) || null; }
function tabMake(name) { return { key: TABS.seq++, name: name || null, ui: null, job: null, unseen: false }; }
function tabsSaveSoon() {
  clearTimeout(TABS.saveT);
  TABS.saveT = setTimeout(() => {
    const names = TABS.list.filter((t) => t.name).map((t) => t.name);
    api("/api/tabs", { tabs: names, active: tabNow()?.name || null }).catch(() => {});
  }, 300);
}
function renderTabs() {
  const box = $("#tabs"); box.innerHTML = "";
  for (const t of TABS.list) {
    const el = document.createElement("div");
    el.className = "tab" + (t.key === TABS.active ? " on" : ""); el.setAttribute("role", "tab"); el.tabIndex = t.key === TABS.active ? 0 : -1;
    el.setAttribute("aria-selected", String(t.key === TABS.active)); el.dataset.key = t.key;
    const st = t.job ? t.job.state : null;
    const dot = st === "running" ? "running" : st === "queued" ? "queued" : st === "failed" && t.unseen ? "failed" : st === "done" && t.unseen ? "done" : "";
    el.innerHTML = `${dot ? `<span class="tdot ${dot}" aria-hidden="true"></span>` : ""}<span class="tname"></span><button type="button" class="tx" aria-label="Close tab" title="Close tab (Ctrl+W)">✕</button>`;
    el.querySelector(".tname").textContent = t.name || "New tab";
    el.title = (t.name || "New tab") + (st === "running" ? ` · building: ${t.job.progress || ""}` : st === "queued" ? " · waiting to build" :
      st === "done" && t.unseen ? " · built" : st === "failed" && t.unseen ? " · the build did not finish" : "");
    el.onclick = (e) => { if (!e.target.closest(".tx")) switchTab(t.key); };
    el.onauxclick = (e) => { if (e.button === 1) { e.preventDefault(); askCloseTab(t.key); } }; // middle click closes, as in a browser
    el.querySelector(".tx").onclick = (e) => { e.stopPropagation(); askCloseTab(t.key); };
    el.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); stepTab(e.key === "ArrowRight" ? 1 : -1); }
      if (e.key === "Delete") { e.preventDefault(); askCloseTab(t.key); }
    });
    box.appendChild(el);
  }
  box.querySelector(".tab.on")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  buildBar();
}
// what the window shows for the scan open now, to put back when you come back to its tab
function stashTab() {
  const t = tabNow();
  if (!t || !t.name || !S.scan || S.scan.name !== t.name) return;
  t.ui = {
    step: S.step, side: curTab(), show: S.show, build: S.build,
    cam: [camera.position.toArray(), orbit.target.toArray()],
    unit: unitScale, seam: JSON.parse(JSON.stringify(SEAM.cards)), split: JSON.parse(JSON.stringify(SPLIT.cuts)), webs: JSON.parse(JSON.stringify(WEB.webs)),
    base: { h: $("#baseH").value, f: $("#baseF").value, m: $("#baseM").value, r: $("#baseR").value, w: $("#baseW").value, shape: baseShape(), reachSet },
  };
}
async function saveLayoutNow() { // the cuts, saved before the engine moves to another scan
  clearTimeout(autoT);
  if (!S.scan || !S.T) return;
  const L = layoutNow(), key = JSON.stringify([L.cuts, L.joins, L.pulls, L.insert, L.slice_at, L.box, L.two]);
  if (key === autoLast) return;
  autoLast = key;
  await api("/api/layouts", { op: "auto", layout: L }).catch(() => {});
}
async function unstashTab(t, info) {
  const u = t.ui;
  drawSizer(); // a different scan: clears the last one's seam cards, printer cuts and webs
  if (u) {
    unitScale = u.unit || 1; $$("[data-scale]").forEach((x) => x.classList.toggle("on", +x.dataset.scale === unitScale));
    SPLIT.cuts = u.split || []; SPLIT.parts = []; renderSplit();
    SEAM.cards = u.seam || []; renderSeam(); updateSeam();
    WEB.webs = u.webs || []; renderWebs(); if (WEB.webs.length) updateWebs();
    const b = u.base || {};
    $("#baseF").value = b.f ?? $("#baseF").value; $("#baseM").value = b.m ?? $("#baseM").value; $("#baseW").value = b.w ?? $("#baseW").value;
    $$("#baseShape [data-bshape]").forEach((x) => x.classList.toggle("on", x.dataset.bshape === (b.shape || "outline")));
    reachSet = !!b.reachSet; $("#baseR").value = b.r ?? 0;
    if (+b.h) { $("#baseH").value = b.h; baseLabels(); updateBase(); }
    if (u.side) showTab(u.side);
  } else {
    unitScale = 1; $$("[data-scale]").forEach((x) => x.classList.toggle("on", x.dataset.scale === "1"));
  }
  drawSizer();
  // a build that finished while you were away shows first
  const fresh = t.unseen && t.job && t.job.state === "done" && !t.job.send ? t.job.result : null;
  const kept = !fresh && !u ? keptBuild(info) : null; // opened again after GnomeShell closed: its last build
  const res = fresh || (u && u.build) || kept || null;
  if (res) { S.build = res; setShow(fresh ? (res.slices_only ? "latex" : "shell") : kept ? keptShow(kept) : u.show || "shell"); await showBuild(res); }
  const step = fresh || kept ? "done" : u && u.step !== "load" && !(u.step === "done" && !res) ? u.step : "cut";
  go(step);
  if (u && !fresh) { camera.position.fromArray(u.cam[0]); orbit.target.fromArray(u.cam[1]); orbit.update(); }
  else if (kept && S.show === "plates") framePlates();
  else viewFrom("fit");
  if (t.unseen && t.job && t.job.state === "failed") toast(t.job.send ? `Sending ${t.name}'s ${t.job.send === "box" ? "mold box" : t.job.send === "shell" ? "shell" : t.job.send === "parts" ? "parts" : "test slices"} did not finish: ${t.job.error}` : `The last build of ${t.name} did not finish: ${t.job.error}`);
  t.unseen = false;
}
// A scan's last build, kept in its folder, comes back when the scan is opened again.
// Only if its files are still there: a build that was deleted or failed halfway isn't shown.
function keptBuild(info) {
  const b = info && info.last_build;
  return b && (b.files || []).length ? b : null;
}
const keptShow = (b) => (b.plates || []).length ? "plates" : b.slices_only ? "latex" : "shell";
async function showKept(info) {
  const b = keptBuild(info);
  if (!b) return false;
  S.build = b; setShow(keptShow(b)); await showBuild(b); go("done");
  if (S.show === "plates") framePlates(); else viewFrom("fit");
  return true;
}
function showBlank() { // a new tab: the Load scan screen
  S.scan = null; S.build = null; S.T = null; groups.pieces.clear(); groups.slices.clear(); groups.latex.clear(); latexMesh = null; skinClear();
  $("#fileName").textContent = ""; $("#fileMeta").textContent = "Open a scan in this tab"; $("#fileMeta").classList.remove("bad");
  go("load");
}
async function switchTab(key) {
  if (busyNow() || key === TABS.active) return;
  const to = TABS.list.find((t) => t.key === key);
  if (!to) return;
  stashTab(); await saveLayoutNow();
  const from = TABS.active;
  TABS.active = key; renderTabs(); tabsSaveSoon();
  if (!to.name) { showBlank(); return; }
  let ok = false;
  await withBusy(`Opening ${to.name}`, async () => {
    const info = await api("/api/load_recent", { name: to.name });
    S.build = null; groups.pieces.clear(); groups.slices.clear();
    go("cut"); await showScan(info, false, true, true);
    await unstashTab(to, info);
    ok = true;
  });
  if (!ok) {
    if (TABS.list.some((t) => t.key === from)) { TABS.active = from; tabsSaveSoon(); } // the engine still has the last scan
    else showBlank();
  }
  renderTabs();
  return ok;
}
function stepTab(d) {
  if (TABS.list.length < 2) return;
  const i = TABS.list.findIndex((t) => t.key === TABS.active);
  switchTab(TABS.list[(i + d + TABS.list.length) % TABS.list.length].key);
}
async function newTab() {
  if (busyNow()) return;
  const blank = TABS.list.find((t) => !t.name);
  if (blank) { await switchTab(blank.key); return; }
  stashTab(); await saveLayoutNow();
  const i = TABS.list.findIndex((t) => t.key === TABS.active);
  const t = tabMake(null); TABS.list.splice(i + 1, 0, t);
  TABS.active = t.key; renderTabs(); showBlank();
}
// Opening a scan: into this tab if it's a new one, its own tab if it's already
// open, or else a new tab beside this one. load() asks the engine for it.
async function openInTab(name, load, title = "Loading scan") {
  if (busyNow()) return;
  const open = name && TABS.list.find((t) => t.name === name);
  if (open) { if (open.key !== TABS.active) await switchTab(open.key); return; }
  const from = tabNow();
  stashTab(); await saveLayoutNow();
  let t = from && !from.name ? from : null;
  const made = !t;
  if (made) { t = tabMake(null); TABS.list.splice(TABS.list.indexOf(from) + 1, 0, t); TABS.active = t.key; renderTabs(); }
  let ok = false;
  await withBusy(title, async () => {
    const info = await load();
    unitScale = 1; $$("[data-scale]").forEach((x) => x.classList.toggle("on", x.dataset.scale === "1"));
    S.build = null; groups.pieces.clear(); groups.slices.clear();
    const dup = TABS.list.find((x) => x !== t && x.name === info.name); // the same scan loaded again from its file
    if (dup) TABS.list.splice(TABS.list.indexOf(dup), 1);
    t.name = info.name; t.ui = null; t.unseen = false; t.job = null;
    go("cut"); await showScan(info, false, true); viewFrom("fit");
    await showKept(info);
    if (info.grown) grownNote(info);
    ok = true;
    return info;
  });
  if (!ok && made) { TABS.list.splice(TABS.list.indexOf(t), 1); TABS.active = from ? from.key : null; }
  renderTabs(); tabsSaveSoon(); pollBuilds();
  return ok;
}
// closing asks first; the scan itself, its cuts and its files stay on disk
function askCloseTab(key) {
  if (busyNow() || !$("#closeAsk").hidden) return;
  const t = TABS.list.find((x) => x.key === key);
  if (!t) return;
  const st = t.job?.state;
  $("#closeAskTitle").textContent = `Close ${t.name || "this new tab"}?`;
  $("#closeAskText").textContent = !t.name ? "Nothing is open in it." :
    st === "running" ? "It is building right now. The build carries on and its files are saved in the scan's folder, but you will not see it here. Your cuts are saved, and it is under Recent scans to open again." :
    st === "queued" ? "It is waiting to build. Closing it takes it out of the queue. Your cuts are saved, and it is under Recent scans to open again." :
    "Your cuts are saved, and it is under Recent scans (and the File menu) to open again.";
  $("#closeAskYes").textContent = "Close tab";
  $("#closeAsk").hidden = false; $("#closeAskYes").focus();
  $("#closeAskYes").onclick = () => { $("#closeAsk").hidden = true; closeTab(key); };
}
$("#closeAskNo").onclick = () => { $("#closeAsk").hidden = true; };
// Esc with nothing else to cancel asks to close GnomeShell. What Esc had to do
// is noted before the other Esc handlers run (they clear picks, close menus,
// stop a drawing), so one press does one thing.
let escHadWork = false;
addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  const typing = e.target.matches?.("input, select, textarea");
  const anyOpen = !$("#ctx").hidden || !$("#keys").hidden || !$("#closeAsk").hidden || !$("#cutAsk").hidden || busyNow() || $("#toggles").open;
  const drawing = !!(shapeDraw || SPLIT.draw || cutLine || MASK.stroke || sizeDrag || optRun || insViewOn());
  const picks = S.selPieces.size || S.selSegs.size || S.selCuts.size || S.active != null;
  escHadWork = !!(typing || anyOpen || drawing || picks || (curTab() === "mask" && MASK.tool !== "view"));
}, true);
addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || e.defaultPrevented || escHadWork || e.repeat) return;
  askQuit();
});
function askQuit() {
  if (!$("#closeAsk").hidden) return;
  const waiting = TABS.list.filter((t) => t.job && (t.job.state === "running" || t.job.state === "queued")).length;
  $("#closeAskTitle").textContent = "Close GnomeShell?";
  $("#closeAskText").textContent = waiting ?
    `${waiting === 1 ? "One build has not" : `${waiting} builds have not`} finished. ${waiting === 1 ? "It finishes" : "They finish"} in the background and ${waiting === 1 ? "its files are" : "their files are"} saved in the scan's folder. Your tabs and cuts are saved for next time.` :
    "Your tabs and cuts are saved and come back next time.";
  $("#closeAskYes").textContent = "Close GnomeShell";
  $("#closeAsk").hidden = false; $("#closeAskYes").focus();
  $("#closeAskYes").onclick = () => {
    $("#closeAsk").hidden = true;
    navigator.sendBeacon("/api/bye", "");
    window.close();
    setTimeout(() => toast("Use the X at the top right to close the window."), 400); // if this window can't close itself
  };
}
$("#closeAsk").addEventListener("keydown", (e) => {
  if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); $("#closeAsk").hidden = true; }
  if (e.key === "Tab") { e.preventDefault(); (document.activeElement === $("#closeAskYes") ? $("#closeAskNo") : $("#closeAskYes")).focus(); }
});
$("#closeAsk").addEventListener("pointerdown", (e) => { if (e.target === $("#closeAsk")) $("#closeAsk").hidden = true; });
async function closeTab(key) {
  const i = TABS.list.findIndex((t) => t.key === key);
  if (i < 0) return;
  const t = TABS.list[i];
  if (t.job && t.job.state === "queued") api("/api/build_cancel", { id: t.job.id }).catch(() => {});
  const wasActive = key === TABS.active;
  if (wasActive) await saveLayoutNow();
  TABS.list.splice(i, 1);
  if (!wasActive) { renderTabs(); tabsSaveSoon(); return; }
  const next = TABS.list[i] || TABS.list[i - 1];
  if (!next) { const b = tabMake(null); TABS.list.push(b); TABS.active = b.key; renderTabs(); tabsSaveSoon(); showBlank(); return; }
  TABS.active = null; // nothing to keep from the closed one
  await switchTab(next.key);
  tabsSaveSoon();
}
$("#tabNew").onclick = () => newTab();
// keys: Ctrl+W close, Ctrl+T new, Ctrl+Tab / Ctrl+Shift+Tab (and Ctrl+PageDown / PageUp) next and back
addEventListener("keydown", (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
  const k = e.key.toLowerCase();
  if (k === "w") { e.preventDefault(); if (TABS.active != null) askCloseTab(TABS.active); }
  else if (k === "t" && !e.shiftKey) { e.preventDefault(); newTab(); }
  else if (k === "tab") { e.preventDefault(); stepTab(e.shiftKey ? -1 : 1); }
  else if (k === "pagedown" || k === "pageup") { e.preventDefault(); stepTab(k === "pagedown" ? 1 : -1); }
}, true);

// ---- the build queue, as each tab sees it
function buildBar() {
  const t = tabNow(), j = t && t.job, st = j && j.state;
  const on = st === "running" || st === "queued";
  $("#buildBar").hidden = !on;
  if (!on) return;
  const what = j.send === "box" ? "mold box for the printers" : j.box ? "mold box" : j.send === "shell" ? "shell for the printers" : j.send === "parts" ? "parts for the printers" : j.send ? "test slices for the printer" : j.slices_only ? "test slices" : "shell";
  $("#buildBar").classList.toggle("queued", st === "queued");
  $("#bbTitle").textContent = st === "running" ? (j.send === "box" ? "Sending the mold box to the printers…" : j.box ? "Building the mold box…" : j.send === "shell" ? "Sending the shell to the printers…" : j.send === "parts" ? "Sending the parts to the printers…" : j.send ? "Sending the test slices…" : j.slices_only ? "Cutting the test slices…" : "Building the shell…") :
    `Waiting to build the ${what}: ${j.place === 1 ? "1 build" : `${j.place} builds`} ahead`;
  $("#bbSub").textContent = st === "running" ? (j.progress || "") + " · you can keep working, or open another tab" : "It starts by itself when the one before it is done.";
  $("#bbStop").textContent = st === "running" ? "Stop" : "Take it out";
  $("#bbStop").onclick = () => api("/api/build_cancel", { id: j.id }).then(pollBuilds).catch((e) => toast(e.message));
}
let buildsBusy = false, buildsAgain = false;
async function pollBuilds() {
  if (buildsBusy) { buildsAgain = true; return; }
  buildsBusy = true; buildsAgain = false;
  try {
    const list = await api("/api/builds");
    for (const t of TABS.list) {
      if (!t.name) continue;
      const j = list.filter((x) => x.name === t.name).pop() || null;
      const was = t.job && t.job.state;
      if (!j || !t.job || j.id !== t.job.id || j.state !== was || j.progress !== t.job.progress || j.place !== t.job.place) {
        const finished = (was === "running" || was === "queued") && j && j.id === t.job?.id && (j.state === "done" || j.state === "failed");
        t.job = j;
        if (finished) await buildFinished(t);
      }
    }
    renderTabs();
  } catch (e) { /* engine busy or gone: try again next time */ } finally { buildsBusy = false; }
  clearTimeout(TABS.poll);
  const waiting = TABS.list.some((t) => t.job && (t.job.state === "running" || t.job.state === "queued"));
  TABS.poll = setTimeout(pollBuilds, waiting || buildsAgain ? (buildsAgain ? 0 : 1000) : 5000);
}
async function buildFinished(t) {
  const j = t.job, here = t.key === TABS.active && S.scan && S.scan.name === t.name && !busyNow();
  if (j.state === "failed") {
    if (j.send) { toast(`${t.name}: the ${j.send === "box" ? "mold box was not" : j.send === "flange" ? "flange was not" : j.send === "shims" ? "shims were not" : j.send === "shell" ? "shell was not" : j.send === "parts" ? "parts were not" : "test slices were not"} sent. ${j.error}`, false, 15000); return; }
    if (here) toast(j.error); else { t.unseen = true; toast(`${t.name}: the build did not finish. ${j.error}`); }
    return;
  }
  if (j.send) { toast(sentText(t.name, j.result.send), true, 20000); return; }
  if (!here) { t.unseen = true; toast(`${t.name} is ${j.slices_only ? "sliced" : "built"}. Its tab has it.`, true); return; }
  S.build = j.result; setShow(j.result.slices_only ? "latex" : "shell"); await showBuild(j.result); go("done"); boxFit();
}
// what Send test slices did, in words
function sentText(name, r) {
  if (!r) return `${name}: it was sent.`;
  if (r.kind === "shell" || r.kind === "parts" || r.kind === "mold box" || r.kind === "flange" || r.kind === "shims") return shellSentText(name, r);
  const sizes = "for " + r.sizes.map((x) => `${x}`).join(" and ") + " mm tall";
  const n = r.prints.length;
  const where = n > 1 ? `${n} prints in ${r.printer}'s queue (they did not fit on one plate)` : `${r.printer}'s queue`;
  const next = r.ready ? `${r.printer} is free: press Start in GnomeWork's Print Queue and tick Bed is clear.`
    : `It waits its turn${r.prints[0]?.ahead ? ` behind ${r.prints[0].ahead} print${r.prints[0].ahead === 1 ? "" : "s"}` : ""}.`
      + (r.prints[0]?.problem ? ` GnomeWork says: ${r.prints[0].problem}` : ` Start it in GnomeWork when ${r.printer} is free.`);
  const bare = (r.unlabelled || []).length ? ` The ${r.unlabelled.join(" and ")} mm one had no room for its number, so keep track of which is which.` : "";
  return `${name}: test slices ${sizes} are in ${where}. ${next}${bare}`;
}
// what Send shell to printers did, in words: which plate went to which printer
function shellSentText(name, r) {
  const n = r.prints.length;
  const where = r.prints.map((p) => `${n > 1 ? `plate ${p.plate} → ` : ""}${p.printer}${p.ready ? " (free now)" : p.ahead ? ` (behind ${p.ahead})` : ""}`).join(", ");
  const probs = r.prints.filter((p) => p.problem).map((p) => `${p.printer}: ${p.problem}`).join(" ");
  return `${name}: the ${r.kind === "parts" ? "parts are" : r.kind === "mold box" ? "mold box is" : r.kind === "flange" ? "flange is" : r.kind === "shims" ? "shims are" : "shell is"} in GnomeWork's queue${n > 1 ? `, ${n} plates` : ""}: ${where}. Sliced for the ${r.model} at ${r.layer_mm} mm with ${r.infill_pct}% adaptive cubic infill. ` +
    `Nothing starts by itself: press Start in GnomeWork's Print Queue and tick Bed is clear.${probs ? " GnomeWork says: " + probs : ""}`;
}
// Send shell to printers: the last build's plates, sliced and queued in the background
async function sendShims() {
  if (!hasToken()) return;
  const tab = tabNow();
  let r = null;
  await withBusy("Saving the shims", async () => { r = await handSaved(false); }, true);
  if (!r) return;
  if (r.open_parts.length) { toast(`${r.open_parts.join(", ")} did not come out closed, so nothing was sent. Move the cut a little and try again.`); return; }
  sendParts("shims", "shims", tab);
}
async function sendFlange() { // saved first, so what's sent is what is shown
  if (!hasToken()) return;
  const tab = tabNow();
  let r = null;
  await withBusy("Saving the flange", async () => { r = await twoSaved(false); }, true);
  if (!r) return;
  if (r.open_parts.length) { toast(`${r.open_parts.join(", ")} did not come out closed, so nothing was sent. Move the parting cut a little and try again.`); return; }
  sendParts("flange", "flange", tab);
}
function hasToken() {
  if (String(S.settings.gnomework_token || "").trim()) return true;
  toast("Paste the GnomeWork token under Settings, Printing first. GnomeWork makes it with php artisan gnomeshell:token.");
  go("cut"); showTab("settings"); return false;
}
function sendParts(send, name, tab) {
  api("/api/build", { cuts: [], settings: S.settings, send })
    .then((j) => {
      if (tab) { tab.job = j; tab.unseen = false; }
      renderTabs(); pollBuilds();
      toast(`Slicing the ${name} for the ${S.settings.shell_printer} in Bambu Studio. It says where each plate went when it is done; you can keep working.`, true);
    })
    .catch((e) => toast(e.message));
}
async function sendShell() {
  if (!S.build || S.build.slices_only) { toast("Build shell first, then send it."); return; }
  const box = !!S.build.box;
  if (hasToken()) sendParts(box ? "box" : "shell", box ? "mold box" : "shell", tabNow());
}
$("#sendShell").onclick = sendShell;
// a 0.8 mm nozzle prints thicker layers: move the layer height along with it
$("#shell_nozzle").addEventListener("change", () => {
  const noz = +$("#shell_nozzle").value, h = +S.settings.shell_layer_mm;
  const want = noz >= 0.8 ? (h <= 0.3 ? 0.4 : h) : (h > 0.3 ? 0.28 : h);
  if (want !== h) { S.settings.shell_layer_mm = want; $("#shell_layer_mm").value = want; saveSettings(); toast(`Shell layer height is ${want} mm now, for the ${noz} mm nozzle.`, true); }
});
// the tabs you had open come back when GnomeShell starts
async function startTabs() {
  let saved = null;
  try { saved = await api("/api/tabs"); } catch (e) { /* none */ }
  const names = (saved && saved.tabs) || [];
  TABS.list = names.map((n) => tabMake(n));
  if (!TABS.list.length) TABS.list.push(tabMake(null));
  const first = TABS.list.find((t) => t.name === saved?.active) || TABS.list[0];
  if (!first.name) { TABS.active = first.key; renderTabs(); pollBuilds(); return; }
  TABS.active = null; renderTabs();
  await switchTab(first.key);
  pollBuilds();
}
// ------------------------------------------------------------ paint mask
// Choose the area a mask should cover on the model, take out the openings, and
// the engine builds a thin cover that fits over the piece with those openings
// to spray through. The area is a distance field on the model's corners, in
// mm: below zero inside the mask, above zero outside. Outlines, the brush and
// the raised features found by the engine each make a field of their own that
// is added (the lower of the two) or subtracted, so the mask's edge falls
// exactly where it was drawn, between corners, however big the triangles are.
// The engine numbers corners the same way (first appearance in the preview).
const MASK_OUT = 100;
const MASK = { f: null, nv: 0, nv0: 0, nt: 0, V: null, N: null, T: null, A: null, S: null, ns: 0, view: null, stamp: null, tick: 0, edge: 1, name: null,
  brush: "add", tool: "view", size: 6, stroke: null, undo: [], redo: [], mesh: null, saveT: 0, info: null, feats: null };
// colours for painting the area: the model, and the area picked for the mask
const MASK_LOOKS = {
  blue: { model: COL.latex, on: new THREE.Color("#4f86c6") },
  orange: { model: new THREE.Color("#b9bec4"), on: new THREE.Color("#ef8a2c") },
  magenta: { model: new THREE.Color("#eeeeee"), on: new THREE.Color("#c2348f") },
  green: { model: new THREE.Color("#6f7680"), on: new THREE.Color("#5fd16a") },
};
let MASK_LOOK = MASK_LOOKS.blue;
const maskEsc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;" })[c]);
const maskTab = () => !!(S.step === "cut" && S.scan && latexMesh && latexTri && MASK.f && curTab() === "mask" && !insViewOn() && !busyNow());
groups.maskLine = new THREE.Group(); groups.maskMarks = new THREE.Group(); scene.add(groups.maskLine, groups.maskMarks);
function maskB64(f) {
  const u = new Uint8Array(f.buffer, f.byteOffset, f.byteLength); let s = "";
  for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000));
  return btoa(s);
}
function maskBytes(b) {
  const s = atob(b), u = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i);
  return u;
}
const maskFromB64 = (b) => new Float32Array(maskBytes(b).buffer);
// corners shared by position, which triangle meets which, and each corner's normal
function maskTopo() {
  const p = latexPos(), n = latexTri.n, ids = new Map(), vid = new Uint32Array(n * 3);
  for (let i = 0; i < n * 3; i++) {
    const k = p[i * 3] + "," + p[i * 3 + 1] + "," + p[i * 3 + 2];
    let v = ids.get(k); if (v === undefined) { v = ids.size; ids.set(k, v); } vid[i] = v;
  }
  const nv = ids.size, edges = new Map(), adj = new Int32Array(n * 3).fill(-1);
  const vpos = new Float32Array(nv * 3), vnor = new Float32Array(nv * 3), nr = latexTri.nor, ar = latexTri.area;
  let el = 0;
  for (let i = 0; i < n; i++) for (let j = 0; j < 3; j++) {
    const c = i * 3 + j, a = vid[c], b = vid[i * 3 + (j + 1) % 3], key = a < b ? a * nv + b : b * nv + a;
    vpos[a * 3] = p[c * 3]; vpos[a * 3 + 1] = p[c * 3 + 1]; vpos[a * 3 + 2] = p[c * 3 + 2];
    for (let k = 0; k < 3; k++) vnor[a * 3 + k] += nr[i * 3 + k] * ar[i];
    const o = edges.get(key);
    if (o === undefined) edges.set(key, c);
    else { adj[c] = (o / 3) | 0; if (adj[o] < 0) adj[o] = i; }
  }
  for (let i = 0; i < Math.min(n, 3000); i++) { const a = i * 9; el += Math.hypot(p[a + 3] - p[a], p[a + 4] - p[a + 1], p[a + 5] - p[a + 2]); }
  for (let v = 0; v < nv; v++) { const l = Math.hypot(vnor[v * 3], vnor[v * 3 + 1], vnor[v * 3 + 2]) || 1; vnor[v * 3] /= l; vnor[v * 3 + 1] /= l; vnor[v * 3 + 2] /= l; }
  // the mask's own copy of the model starts as the scan's triangles
  Object.assign(MASK, { nv0: nv, nv, nt: n, capV: nv, capT: n, V: vpos, N: vnor, T: vid, A: adj, S: new Int32Array(0), ns: 0,
    f: new Float32Array(nv).fill(MASK_OUT), col: new Float32Array(nv * 3), stamp: new Uint32Array(n), tick: 0, viewDirty: true, edge: el / Math.min(n, 3000) || 1, cav: null });
}
// ---- finer detail where the mask's edge runs: each split puts a new corner
// halfway along one edge and cuts both triangles on it in two. The splits are
// kept in order (corner nv0 + k came from split k), so the engine can make the
// same mesh from the scan, and anything known per corner can be carried over.
const MASK_MAX = 600000; // corners added at most
function maskCap(nv, nt) {
  if (nv > MASK.capV) {
    const c = Math.max(nv, Math.ceil(MASK.capV * 1.5) + 1024), grow = (a, k, fill) => { const b = new a.constructor(c * k); if (fill !== undefined) b.fill(fill); b.set(a); return b; };
    MASK.V = grow(MASK.V, 3); MASK.N = grow(MASK.N, 3); MASK.f = grow(MASK.f, 1, MASK_OUT); MASK.col = grow(MASK.col, 3);
    const S = new Int32Array(2 * (c - MASK.nv0)); S.set(MASK.S.subarray(0, Math.min(MASK.S.length, S.length))); MASK.S = S;
    MASK.capV = c; MASK.viewDirty = true;
  }
  if (nt > MASK.capT) {
    const c = Math.max(nt, Math.ceil(MASK.capT * 1.5) + 2048);
    const T = new Uint32Array(c * 3); T.set(MASK.T); MASK.T = T;
    const A = new Int32Array(c * 3).fill(-1); A.set(MASK.A); MASK.A = A;
    const st = new Uint32Array(c); st.set(MASK.stamp); MASK.stamp = st;
    MASK.capT = c; MASK.viewDirty = true;
  }
}
const maskKey2 = (a, b) => (a < b ? a * 16777216 + b : b * 16777216 + a);
// split edge j of triangle t (corners j, j+1): returns the new corner
function maskSplit(t, j) {
  let u = MASK.A[t * 3 + j];
  maskCap(MASK.nv + 1, MASK.nt + (u >= 0 ? 2 : 1));
  const T = MASK.T, A = MASK.A, V = MASK.V, N = MASK.N, f = MASK.f, E = MASK.E;
  const a = T[t * 3 + j], b = T[t * 3 + (j + 1) % 3];
  const m = MASK.nv++;
  for (let k = 0; k < 3; k++) { V[m * 3 + k] = (V[a * 3 + k] + V[b * 3 + k]) / 2; N[m * 3 + k] = N[a * 3 + k] + N[b * 3 + k]; }
  const l = Math.hypot(N[m * 3], N[m * 3 + 1], N[m * 3 + 2]) || 1; N[m * 3] /= l; N[m * 3 + 1] /= l; N[m * 3 + 2] /= l;
  f[m] = (f[a] + f[b]) / 2;
  MASK.S[2 * MASK.ns] = a; MASK.S[2 * MASK.ns + 1] = b; MASK.ns++;
  // x (p, q, r) with the split edge p-q becomes x (p, m, r) and y (m, q, r);
  // edge 0 of each is its half of the split edge
  const cut = (x, k) => {
    const p = T[x * 3 + k], q = T[x * 3 + (k + 1) % 3], r = T[x * 3 + (k + 2) % 3];
    const nQR = A[x * 3 + (k + 1) % 3], nRP = A[x * 3 + (k + 2) % 3], y = MASK.nt++;
    T[x * 3] = p; T[x * 3 + 1] = m; T[x * 3 + 2] = r; A[x * 3] = -1; A[x * 3 + 1] = y; A[x * 3 + 2] = nRP;
    T[y * 3] = m; T[y * 3 + 1] = q; T[y * 3 + 2] = r; A[y * 3] = -1; A[y * 3 + 1] = nQR; A[y * 3 + 2] = x;
    if (nQR >= 0) for (let i = 0; i < 3; i++) if (A[nQR * 3 + i] === x && (T[nQR * 3 + i] === q || T[nQR * 3 + i] === r)) { A[nQR * 3 + i] = y; break; }
    if (E) { E.set(maskKey2(p, m), x); E.set(maskKey2(m, r), x); E.set(maskKey2(m, q), y); E.set(maskKey2(q, r), y); E.set(maskKey2(r, p), x); }
    return p;
  };
  const x1 = t, y1 = MASK.nt, p1 = cut(t, j);
  if (u >= 0) {
    let k = -1;
    for (let i = 0; i < 3; i++) { const s0 = T[u * 3 + i], s1 = T[u * 3 + (i + 1) % 3]; if ((s0 === a && s1 === b) || (s0 === b && s1 === a)) { k = i; break; } }
    if (k >= 0) {
      const x2 = u, y2 = MASK.nt, p2 = cut(u, k);
      if (p2 === p1) { A[x1 * 3] = x2; A[x2 * 3] = x1; A[y1 * 3] = y2; A[y2 * 3] = y1; } else { A[x1 * 3] = y2; A[y2 * 3] = x1; A[y1 * 3] = x2; A[x2 * 3] = y1; }
    }
  }
  if (E) E.delete(maskKey2(a, b));
  return m;
}
// make the triangles in list finer where val (the mask as it will be after
// this edit) comes near zero, down to edges of h mm. Returns every triangle
// that came from them.
function maskRefine(list, val, h) {
  const g = new Map(), G = (v) => { let x = g.get(v); if (x === undefined) { x = val(v); g.set(v, x); } return x; };
  const out = new Set(list), stack = [...list], h2 = h * h, limit = MASK.nv0 + MASK_MAX;
  while (stack.length && MASK.nv < limit) {
    const t = stack.pop(), T = MASK.T, V = MASK.V;
    let best = -1, L = h2;
    for (let j = 0; j < 3; j++) {
      const a = T[t * 3 + j] * 3, b = T[t * 3 + (j + 1) % 3] * 3;
      const d = (V[a] - V[b]) ** 2 + (V[a + 1] - V[b + 1]) ** 2 + (V[a + 2] - V[b + 2]) ** 2;
      if (d > L) { L = d; best = j; }
    }
    if (best < 0) continue;
    const g0 = G(T[t * 3]), g1 = G(T[t * 3 + 1]), g2 = G(T[t * 3 + 2]), len = Math.sqrt(L);
    if (Math.min(g0, g1, g2) > len || Math.max(g0, g1, g2) < -len) continue; // the edge doesn't come near
    const u = MASK.A[t * 3 + best], before = MASK.nt;
    maskSplit(t, best);
    stack.push(t); out.add(t);
    for (let y = before; y < MASK.nt; y++) { stack.push(y); out.add(y); }
    if (u >= 0) { stack.push(u); out.add(u); }
  }
  return out;
}
// anything known per corner of the scan, carried over to the corners added since
function maskExtend(arr) {
  if (arr.length >= MASK.nv) return arr.length === MASK.nv ? arr : arr.slice(0, MASK.nv);
  const out = new Float32Array(MASK.nv); out.set(arr);
  for (let v = arr.length; v < MASK.nv; v++) { const k = 2 * (v - MASK.nv0); out[v] = (out[MASK.S[k]] + out[MASK.S[k + 1]]) / 2; }
  return out;
}
const maskField = () => MASK.f.subarray(0, MASK.nv);
function maskSetF(arr) { MASK.f.fill(MASK_OUT); MASK.f.set(maskExtend(arr)); }
// the splits made on an earlier visit, made again on the scan as it is now
function maskReplay(S) {
  const T = MASK.T, E = new Map();
  for (let i = MASK.nt - 1; i >= 0; i--) for (let j = 0; j < 3; j++) E.set(maskKey2(T[i * 3 + j], T[i * 3 + (j + 1) % 3]), i);
  MASK.E = E;
  try {
    for (let k = 0; k < S.length; k += 2) {
      const a = S[k], b = S[k + 1], t = E.get(maskKey2(a, b));
      if (t === undefined || a >= MASK.nv || b >= MASK.nv) return false;
      let j = -1;
      for (let i = 0; i < 3; i++) { const s0 = MASK.T[t * 3 + i], s1 = MASK.T[t * 3 + (i + 1) % 3]; if ((s0 === a && s1 === b) || (s0 === b && s1 === a)) j = i; }
      if (j < 0) return false;
      maskSplit(t, j);
    }
    return true;
  } finally { MASK.E = null; }
}
// a new model in the view: keep the mask if it's the same scan (turned or sized), else what was saved with it
function maskNewMesh(info) {
  const name = info?.name || null, oldNv = MASK.nv0, keep = MASK.f && MASK.name === name;
  const oldF = keep ? maskField().slice() : null, oldS = keep ? MASK.S.slice(0, 2 * MASK.ns) : null;
  maskTopo();
  MASK.name = name;
  if (keep && oldNv === MASK.nv0 && maskReplay(oldS)) maskSetF(oldF);
  else {
    if (!(keep && oldNv === MASK.nv0)) { MASK.undo = []; MASK.redo = []; maskFeatsDrop(); }
    const saved = info && info.paint_mask;
    if (!keep && saved && saved.nv === MASK.nv0 && saved.field) {
      try {
        const S = saved.splits ? new Int32Array(maskBytes(saved.splits).buffer) : new Int32Array(0);
        const f = maskFromB64(saved.field);
        if (f.length === MASK.nv0 + S.length / 2 && maskReplay(S)) maskSetF(f);
        else maskTopo();
      } catch (e) { maskTopo(); }
    }
  }
  maskDropBuilt();
  maskViewSync();
  maskStats();
}
// the mask's copy of the model in the view (shown on the Mask tab in place of the scan)
function maskViewSync() {
  if (!latexMesh) return;
  if (!MASK.view || MASK.viewDirty || MASK.view.parent !== groups.latex) {
    if (MASK.view) { MASK.view.geometry.dispose(); MASK.view.parent?.remove(MASK.view); }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(MASK.V, 3));
    g.setAttribute("normal", new THREE.BufferAttribute(MASK.N, 3));
    g.setAttribute("color", new THREE.BufferAttribute(MASK.col, 3));
    g.setIndex(new THREE.BufferAttribute(MASK.T, 1));
    latexMesh.geometry.computeBoundingSphere(); latexMesh.geometry.computeBoundingBox();
    g.boundingSphere = latexMesh.geometry.boundingSphere.clone(); g.boundingBox = latexMesh.geometry.boundingBox.clone();
    MASK.view = new THREE.Mesh(g, latexMesh.material.clone());
    MASK.view.material.visible = true;
    groups.latex.add(MASK.view);
    MASK.viewDirty = false;
  } else {
    const g = MASK.view.geometry;
    g.attributes.position.needsUpdate = g.attributes.normal.needsUpdate = g.attributes.color.needsUpdate = g.index.needsUpdate = true;
  }
  MASK.view.geometry.setDrawRange(0, MASK.nt * 3);
  maskVis();
}
// how far each corner stands above or sinks below the surface round it
// (over about 1.5 mm), scaled so the plainest bumps and hollows show: a
// shade per corner, lighter on ridges and darker in grooves
function maskDetail() {
  if (MASK.cav && MASK.cav.length >= MASK.nv) return MASK.cav;
  if (MASK.cav && MASK.cav.length >= MASK.nv0) { MASK.cav = maskExtend(MASK.cav); return MASK.cav; }
  const n = MASK.nv, V = MASK.V, N = MASK.N, T = MASK.T, nt = MASK.nt;
  const E = [];
  for (let i = 0; i < nt * 3; i++) {
    const a = T[i], b = T[i - (i % 3) + ((i % 3) + 1) % 3];
    if (a < b) E.push(a, b);
  }
  let el = 0; const ne = E.length / 2;
  for (let k = 0; k < Math.min(ne, 5000); k++) { const a = E[2 * k] * 3, b = E[2 * k + 1] * 3; el += Math.hypot(V[a] - V[b], V[a + 1] - V[b + 1], V[a + 2] - V[b + 2]); }
  el /= Math.max(1, Math.min(ne, 5000));
  let P = Float64Array.from(V.subarray(0, n * 3));
  const its = Math.min(60, Math.max(3, Math.round((1.5 / Math.max(el, 1e-3)) ** 2)));
  for (let it = 0; it < its; it++) {
    const sum = new Float64Array(n * 3), cnt = new Float64Array(n);
    for (let k = 0; k < ne; k++) {
      const a = E[2 * k], b = E[2 * k + 1];
      for (let j = 0; j < 3; j++) { sum[a * 3 + j] += P[b * 3 + j]; sum[b * 3 + j] += P[a * 3 + j]; }
      cnt[a]++; cnt[b]++;
    }
    for (let v = 0; v < n; v++) if (cnt[v]) for (let j = 0; j < 3; j++) sum[v * 3 + j] = 0.5 * P[v * 3 + j] + 0.5 * sum[v * 3 + j] / cnt[v]; else for (let j = 0; j < 3; j++) sum[v * 3 + j] = P[v * 3 + j];
    P = sum;
  }
  const d = new Float32Array(n);
  for (let v = 0; v < n; v++) d[v] = (V[v * 3] - P[v * 3]) * N[v * 3] + (V[v * 3 + 1] - P[v * 3 + 1]) * N[v * 3 + 1] + (V[v * 3 + 2] - P[v * 3 + 2]) * N[v * 3 + 2];
  const sample = []; for (let v = 0; v < n; v += Math.max(1, Math.floor(n / 20000))) sample.push(Math.abs(d[v]));
  sample.sort((x, y) => x - y);
  const sc = sample[Math.floor(sample.length * 0.9)] || 1;
  for (let v = 0; v < n; v++) d[v] = Math.max(0.25, Math.min(1.7, 1 + d[v] / sc));
  return (MASK.cav = d);
}
function maskPaintAll() {
  if (!MASK.f || !latexMesh) return;
  const c = MASK.col, f = MASK.f, sh = $("#maskDetail")?.checked ? maskDetail() : null;
  for (let v = 0; v < MASK.nv; v++) {
    const col = f[v] < 0 ? MASK_LOOK.on : MASK_LOOK.model, k = sh ? sh[v] : 1;
    c[v * 3] = Math.min(1, col.r * k); c[v * 3 + 1] = Math.min(1, col.g * k); c[v * 3 + 2] = Math.min(1, col.b * k);
  }
  maskViewSync();
  maskOutline();
}
// the mask's edge, drawn on the model where the field crosses zero
function maskOutline() {
  groups.maskLine.clear();
  const V = MASK.V, T = MASK.T, f = MASK.f, pts = [];
  const lift = Math.max(0.15, MASK.edge * 0.05);
  for (let i = 0; i < MASK.nt; i++) {
    const ia = T[i * 3], ib = T[i * 3 + 1], ic = T[i * 3 + 2], a = f[ia], b = f[ib], c = f[ic];
    if ((a < 0) === (b < 0) && (b < 0) === (c < 0)) continue;
    const ux = V[ib * 3] - V[ia * 3], uy = V[ib * 3 + 1] - V[ia * 3 + 1], uz = V[ib * 3 + 2] - V[ia * 3 + 2];
    const wx = V[ic * 3] - V[ia * 3], wy = V[ic * 3 + 1] - V[ia * 3 + 1], wz = V[ic * 3 + 2] - V[ia * 3 + 2];
    let nx = uy * wz - uz * wy, ny = uz * wx - ux * wz, nz = ux * wy - uy * wx; const nl = Math.hypot(nx, ny, nz) || 1; nx /= nl; ny /= nl; nz /= nl;
    const ids = [ia, ib, ic], vals = [a, b, c], seg = [];
    for (let j = 0; j < 3; j++) {
      const k = (j + 1) % 3, fj = vals[j], fk = vals[k];
      if ((fj < 0) === (fk < 0)) continue;
      const t = fj / (fj - fk), s = ids[j] * 3, e = ids[k] * 3;
      seg.push(V[s] + t * (V[e] - V[s]) + nx * lift, V[s + 1] + t * (V[e + 1] - V[s + 1]) + ny * lift, V[s + 2] + t * (V[e + 2] - V[s + 2]) + nz * lift);
    }
    if (seg.length === 6) pts.push(...seg);
  }
  if (!pts.length) return;
  const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
  const line = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color: 0xffffff }));
  line.renderOrder = 5; groups.maskLine.add(line);
}
function maskHit(xy) {
  if (!MASK.view) return null;
  const r = canvas.getBoundingClientRect();
  ray.setFromCamera(new THREE.Vector2(xy[0] / r.width * 2 - 1, -(xy[1] / r.height) * 2 + 1), camera);
  const h = ray.intersectObject(MASK.view, false)[0];
  return h && h.faceIndex != null ? h : null;
}
function maskMark() {
  MASK.undo.push(maskField().slice()); if (MASK.undo.length > 30) MASK.undo.shift();
  MASK.redo = [];
}
function maskChanged() {
  if (MASK.feats && !MASK.featEdit) maskFeatsDrop(); // edited by hand: the openings stay as they are
  maskEditAgain();
  maskStats(); maskPaintAll();
  clearTimeout(MASK.saveT);
  const nv = MASK.nv0, name = MASK.name, f = maskField().slice(), S = MASK.S.slice(0, 2 * MASK.ns);
  // saved to this scan's own folder, even if another tab is open by then
  MASK.saveT = setTimeout(() => { if (name) api("/api/paint_mask_save", { nv, name, field: maskB64(f), splits: maskB64(S) }).catch(() => {}); }, 1500);
}
function maskUndo() { if (!MASK.undo.length) return; MASK.redo.push(maskField().slice()); maskSetF(MASK.undo.pop()); maskChanged(); }
function maskRedo() { if (!MASK.redo.length) return; MASK.undo.push(maskField().slice()); maskSetF(MASK.redo.pop()); maskChanged(); }
// put one shape's field in: Add keeps the lower, Subtract cuts it out
const maskComb = (fv, x) => (MASK.brush === "add" ? Math.min(fv, x) : Math.max(fv, -x));
function maskApply(idx, g) {
  const f = MASK.f;
  for (let k = 0; k < idx.length; k++) f[idx[k]] = maskComb(f[idx[k]], g[k]);
}
// how fine to make the mesh near the edge: 0.3 to 1 mm (finer for a brush under 1 mm)
const maskFine = (mm, lo = 0.3) => Math.max(lo, Math.min(1, mm));
const maskTriCen = (i, out) => { const T = MASK.T, V = MASK.V, a = T[i * 3] * 3, b = T[i * 3 + 1] * 3, c = T[i * 3 + 2] * 3; out[0] = (V[a] + V[b] + V[c]) / 3; out[1] = (V[a + 1] + V[b + 1] + V[c + 1]) / 3; out[2] = (V[a + 2] + V[b + 2] + V[c + 2]) / 3; return out; };
// one dab of the brush: the corners of every triangle joined to the one under
// the pointer within reach (so it never jumps through to a leg behind), made
// finer where the mask's edge will run
function maskDab(P, f0) {
  const reach = MASK.size + 2 * MASK.edge, r2 = reach * reach, cen = [0, 0, 0];
  const stamp = MASK.stamp, t = ++MASK.tick, stack = [f0], tris = [];
  stamp[f0] = t;
  while (stack.length) {
    const i = stack.pop();
    maskTriCen(i, cen);
    const dx = cen[0] - P.x, dy = cen[1] - P.y, dz = cen[2] - P.z;
    if (i !== f0 && dx * dx + dy * dy + dz * dz > r2) continue;
    tris.push(i);
    for (let j = 0; j < 3; j++) { const k = MASK.A[i * 3 + j]; if (k >= 0 && MASK.stamp[k] !== t) { MASK.stamp[k] = t; stack.push(k); } }
  }
  const gOf = (v) => Math.hypot(MASK.V[v * 3] - P.x, MASK.V[v * 3 + 1] - P.y, MASK.V[v * 3 + 2] - P.z) - MASK.size;
  const all = maskRefine(tris, (v) => maskComb(MASK.f[v], gOf(v)), maskFine(MASK.size / 10, Math.max(0.08, Math.min(0.3, MASK.size / 3))));
  const seen = new Set();
  for (const i of all) for (let j = 0; j < 3; j++) seen.add(MASK.T[i * 3 + j]);
  const idx = [...seen];
  maskApply(idx, idx.map(gOf));
}
// the brush's ring on the view, sized to the brush where it touches the model
function maskRing(xy, hit) {
  let el = $("#brushRing");
  if (!el) { el = document.createElement("div"); el.id = "brushRing"; canvas.parentElement.appendChild(el); }
  if (!hit) { el.hidden = true; return; }
  const r = canvas.getBoundingClientRect(), d = hit.point.distanceTo(camera.position);
  const px = MASK.size / (d * Math.tan(camera.fov * Math.PI / 360)) * (r.height / 2);
  el.hidden = false; el.classList.toggle("erase", MASK.brush === "erase");
  el.style.width = el.style.height = 2 * px + "px";
  el.style.left = (r.left - canvas.parentElement.getBoundingClientRect().left + xy[0]) + "px";
  el.style.top = (r.top - canvas.parentElement.getBoundingClientRect().top + xy[1]) + "px";
}
canvas.addEventListener("pointerdown", (e) => {
  // On the Mask tab the middle button, and Shift with the left, turn the view
  // even with a tool picked (the view's own Shift+left would pan instead).
  const mt = maskTab();
  orbit.mouseButtons.LEFT = mt && e.shiftKey ? THREE.MOUSE.PAN : THREE.MOUSE.ROTATE;
  orbit.mouseButtons.MIDDLE = mt ? THREE.MOUSE.ROTATE : THREE.MOUSE.DOLLY;
  if (!mt || e.button !== 0 || e.altKey || e.shiftKey || MASK.tool === "view") return; // turn the view as usual
  if (MASK.tool !== "brush") { // draw an outline round the area, on or off the model
    e.stopImmediatePropagation(); e.preventDefault();
    shapeDraw = { kind: MASK.tool, pts: [screenXY(e)], mask: true };
    orbit.enabled = false; canvas.setPointerCapture(e.pointerId);
    return;
  }
  const xy = screenXY(e), hit = maskHit(xy);
  if (!hit) return; // beside the model: turn the view as usual
  e.stopImmediatePropagation(); e.preventDefault();
  orbit.enabled = false; canvas.setPointerCapture(e.pointerId);
  maskMark();
  MASK.stroke = { xy };
  maskDab(hit.point, hit.faceIndex); maskPaintAll();
  maskRing(xy, hit);
}, true);
canvas.addEventListener("pointermove", (e) => {
  if (shapeDraw && shapeDraw.mask) {
    let p = screenXY(e);
    if (e.shiftKey && shapeDraw.kind !== "free") { // Shift: a circle or a square
      const a = shapeDraw.pts[0], d = Math.max(Math.abs(p[0] - a[0]), Math.abs(p[1] - a[1]));
      p = [a[0] + Math.sign(p[0] - a[0] || 1) * d, a[1] + Math.sign(p[1] - a[1] || 1) * d];
    }
    shapeDraw.pts.push(p); drawOverlay(); return;
  }
  if (MASK.tool !== "brush") { if ($("#brushRing")) $("#brushRing").hidden = true; return; }
  if (!MASK.stroke) { if (maskTab() && !e.buttons) maskRing(screenXY(e), maskHit(screenXY(e))); else if ($("#brushRing")) $("#brushRing").hidden = true; return; }
  const xy = screenXY(e), a = MASK.stroke.xy;
  // fill in between pointer events, so a quick stroke leaves no gaps
  const ringPx = parseFloat($("#brushRing")?.style.width || "20") / 2;
  const steps = Math.max(1, Math.ceil(Math.hypot(xy[0] - a[0], xy[1] - a[1]) / Math.max(2, ringPx * 0.5)));
  let last = null;
  for (let s = 1; s <= steps; s++) {
    const p = [a[0] + (xy[0] - a[0]) * s / steps, a[1] + (xy[1] - a[1]) * s / steps], hit = maskHit(p);
    if (hit) { maskDab(hit.point, hit.faceIndex); last = hit; }
  }
  if (last) maskPaintAll();
  MASK.stroke.xy = xy;
  maskRing(xy, last);
}, true);
function maskStrokeEnd(e) {
  if (shapeDraw && shapeDraw.mask) { orbit.enabled = true; canvas.releasePointerCapture?.(e.pointerId); maskShapeEnd(); return; }
  if (!MASK.stroke) return;
  MASK.stroke = null; orbit.enabled = true; canvas.releasePointerCapture?.(e.pointerId);
  maskChanged();
}
canvas.addEventListener("pointerup", maskStrokeEnd, true);
canvas.addEventListener("pointercancel", maskStrokeEnd, true);
canvas.addEventListener("pointerleave", () => { if (!MASK.stroke && $("#brushRing")) $("#brushRing").hidden = true; });
function polyDist(x, y, P) { // signed distance (px) from a point to an outline: below zero inside
  let d = Infinity;
  for (let i = 0, j = P.length - 1; i < P.length; j = i++) {
    const [ax, ay] = P[j], [bx, by] = P[i], ux = bx - ax, uy = by - ay, L = ux * ux + uy * uy || 1;
    const t = Math.max(0, Math.min(1, ((x - ax) * ux + (y - ay) * uy) / L));
    d = Math.min(d, Math.hypot(x - ax - t * ux, y - ay - t * uy));
  }
  return pointInPoly(x, y, P) ? -d : d;
}
// the outline drawn on the view: the part of the model inside it that you can
// see (facing you, and not hidden behind another part) is added or subtracted,
// with the edge exactly on the outline, and the mesh made finer along it
function maskShapeEnd() {
  let P = shapeOutline(); const kind = shapeDraw.kind;
  shapeDraw = null; drawOverlay();
  if (!P || P.length < 3) return;
  const xs = P.map((q) => q[0]), ys = P.map((q) => q[1]), pad = 12;
  const x0 = Math.min(...xs) - pad, x1 = Math.max(...xs) + pad, y0 = Math.min(...ys) - pad, y1 = Math.max(...ys) + pad;
  if (x1 - x0 < 6 + 2 * pad || y1 - y0 < 6 + 2 * pad) return toast("That shape is too small. Drag a bigger one.");
  if (kind === "free") { const keep = [P[0]]; for (const q of P) { const l = keep[keep.length - 1]; if (Math.hypot(q[0] - l[0], q[1] - l[1]) >= 3) keep.push(q); } P = keep; }
  const r = canvas.getBoundingClientRect(), n = MASK.nt, T = MASK.T, V = MASK.V, cp = camera.position;
  const v = new V3(), cen = [0, 0, 0], cell = 3, gw = Math.ceil(r.width / cell) + 1, gh = Math.ceil(r.height / cell) + 1;
  const zbuf = new Float32Array(gw * gh).fill(Infinity), sx = new Float32Array(n), sy = new Float32Array(n), dep = new Float32Array(n), cand = [];
  for (let i = 0; i < n; i++) {
    maskTriCen(i, cen);
    const dx = cen[0] - cp.x, dy = cen[1] - cp.y, dz = cen[2] - cp.z, d = Math.hypot(dx, dy, dz) || 1;
    v.set(cen[0], cen[1], cen[2]).project(camera);
    if (v.z > 1 || v.z < -1) continue;
    const x = (v.x + 1) / 2 * r.width, y = (1 - v.y) / 2 * r.height;
    if (x < 0 || y < 0 || x > r.width || y > r.height) continue;
    sx[i] = x; sy[i] = y; dep[i] = d;
    const k = ((y / cell) | 0) * gw + ((x / cell) | 0);
    if (d < zbuf[k]) zbuf[k] = d; // anything, facing or not, can hide what's behind it
    const a = T[i * 3] * 3, b = T[i * 3 + 1] * 3, c = T[i * 3 + 2] * 3;
    const ux = V[b] - V[a], uy = V[b + 1] - V[a + 1], uz = V[b + 2] - V[a + 2], wx = V[c] - V[a], wy = V[c + 1] - V[a + 1], wz = V[c + 2] - V[a + 2];
    const nx = uy * wz - uz * wy, ny = uz * wx - ux * wz, nz = ux * wy - uy * wx, nl = Math.hypot(nx, ny, nz) || 1;
    if ((nx * dx + ny * dy + nz * dz) / (nl * d) < -0.02 && x >= x0 && x <= x1 && y >= y0 && y <= y1) cand.push(i);
  }
  const tol = Math.max(1.5, size() * 0.01), hit = [], inside = new Uint8Array(n);
  for (const i of cand) {
    inside[i] = 1;
    const gx = (sx[i] / cell) | 0, gy = (sy[i] / cell) | 0;
    let zmin = Infinity; // the nearest surface round this spot
    for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) { const k = (gy + a) * gw + gx + b; if (k >= 0 && k < zbuf.length && zbuf[k] < zmin) zmin = zbuf[k]; }
    if (dep[i] <= zmin + tol) { hit.push(i); inside[i] = 2; }
  }
  // the surface you can see, spread over everything joined to it in the
  // outline's box, so steep sides come out whole instead of speckled
  for (let h = 0; h < hit.length; h++) {
    const i = hit[h];
    for (let j = 0; j < 3; j++) { const k = MASK.A[i * 3 + j]; if (k >= 0 && inside[k] === 1) { inside[k] = 2; hit.push(k); } }
  }
  const mmPx = 2 * Math.tan(camera.fov * Math.PI / 360) / r.height;
  const sd = (vv) => {
    const px = MASK.V[vv * 3], py = MASK.V[vv * 3 + 1], pz = MASK.V[vv * 3 + 2];
    v.set(px, py, pz).project(camera);
    const x = (v.x + 1) / 2 * r.width, y = (1 - v.y) / 2 * r.height, d = Math.hypot(px - cp.x, py - cp.y, pz - cp.z);
    return polyDist(x, y, P) * d * mmPx;
  };
  let any = false;
  for (const i of hit) { for (let j = 0; j < 3; j++) if (sd(MASK.T[i * 3 + j]) < 0) { any = true; break; } if (any) break; }
  if (!any) return toast("That shape misses the model. Draw it over the part you want.");
  maskMark();
  // finer along the outline: about two pixels on screen, 0.3 mm at the finest
  const h = maskFine(2 * mmPx * camera.position.distanceTo(orbit.target));
  const all = maskRefine(hit, (vv) => maskComb(MASK.f[vv], sd(vv)), h);
  const seen = new Set();
  for (const i of all) for (let j = 0; j < 3; j++) seen.add(MASK.T[i * 3 + j]);
  const idx = [...seen];
  maskApply(idx, idx.map(sd)); maskChanged();
}
// back to the painted area after a build: the built mask is hidden so the
// paint shows, and Build paint mask makes it again
function maskEditAgain(quiet) {
  if (!MASK.mesh || !$("#maskShow").checked) return;
  $("#maskShow").checked = false; maskVis();
  if (!quiet) toast("The built mask is hidden so you can change the painted area. Press Build paint mask again when you are done.", true);
}
function maskSetTool(t) {
  MASK.tool = MASK.tool === t ? "view" : t; // clicking the picked tool puts it down
  if (MASK.tool !== "view") { maskEditAgain(); $("#tMaskArea").checked = true; }
  $$("#maskTool [data-tool]").forEach((x) => x.classList.toggle("on", x.dataset.tool === MASK.tool));
  $("#maskSizeBox").hidden = MASK.tool !== "brush";
  maskVis();
  if (MASK.tool !== "brush" && $("#brushRing")) $("#brushRing").hidden = true;
}
$$("#maskTool [data-tool]").forEach((b) => b.onclick = () => maskSetTool(b.dataset.tool));
addEventListener("keydown", (e) => { // Esc puts the drawing tool down
  if (e.key === "Escape" && curTab() === "mask" && MASK.tool !== "view" && !e.target.matches?.("input, select, textarea") && $("#closeAsk").hidden) {
    if (shapeDraw && shapeDraw.mask) { shapeDraw = null; drawOverlay(); orbit.enabled = true; }
    MASK.tool = "brush"; maskSetTool("brush"); e.stopImmediatePropagation();
  }
}, true);
function maskSetBrush(b) {
  MASK.brush = b;
  $$("#maskBrush [data-brush]").forEach((x) => x.classList.toggle("on", x.dataset.brush === b));
  const ring = $("#brushRing"); if (ring) ring.classList.toggle("erase", b === "erase");
}
function maskSetSize(v) {
  MASK.size = Math.max(0.2, Math.min(40, +v));
  $("#maskSize").value = Math.round(100 * Math.log(MASK.size / 0.2) / Math.log(200)); // the slider runs 0.2 to 40 mm, spread evenly by ratio
  $("#maskSizeV").textContent = `${+MASK.size.toFixed(MASK.size < 1 ? 2 : 1)} mm`;
  try { localStorage.setItem("gs.maskBrush", String(MASK.size)); } catch (e) { /* no storage */ }
}
try { const v = +localStorage.getItem("gs.maskBrush"); if (v) maskSetSize(v); } catch (e) { /* no storage */ }
$$("#maskBrush [data-brush]").forEach((b) => b.onclick = () => maskSetBrush(b.dataset.brush));
$("#maskSize").addEventListener("input", () => maskSetSize(0.2 * Math.pow(200, $("#maskSize").value / 100)));
function maskKey(e) {
  if (e.ctrlKey || e.metaKey || e.altKey) return false;
  const k = e.key.toLowerCase();
  if (k === "b") { maskSetBrush("add"); return true; }
  if (k === "e") { maskSetBrush("erase"); return true; }
  const tool = { o: "ellipse", x: "box", f: "free", u: "brush" }[k];
  if (tool) { maskSetTool(tool); return true; }
  if (e.key === "[" || e.key === "]") { maskSetSize(MASK.size * (e.key === "]" ? 1.25 : 0.8)); return true; }
  return false;
}
// the whole area at once
function maskAll(fn) {
  if (!MASK.f || !latexTri) return;
  maskMark(); fn(maskField()); maskChanged();
}
$("#maskFacing").onclick = () => maskAll((f) => {
  const cp = camera.position, p = MASK.V, nr = MASK.N;
  for (let v = 0; v < MASK.nv; v++) {
    const dx = p[v * 3] - cp.x, dy = p[v * 3 + 1] - cp.y, dz = p[v * 3 + 2] - cp.z, l = Math.hypot(dx, dy, dz) || 1;
    if ((nr[v * 3] * dx + nr[v * 3 + 1] * dy + nr[v * 3 + 2] * dz) / l < -0.15) f[v] = Math.min(f[v], -1);
  }
});
$("#maskInvert").onclick = () => maskAll((f) => { for (let i = 0; i < f.length; i++) f[i] = -f[i]; });
$("#maskClear").onclick = () => { maskAll((f) => f.fill(MASK_OUT)); maskDropBuilt(); };
$("#maskGrow").onclick = () => maskAll((f) => { for (let i = 0; i < f.length; i++) f[i] -= 1; });
$("#maskShrink").onclick = () => maskAll((f) => { for (let i = 0; i < f.length; i++) f[i] += 1; });
function maskStats() {
  const kv = $("#maskKv");
  if (!MASK.f || !latexTri) { kv.innerHTML = ""; $("#tabMask").textContent = ""; return; }
  let a = 0; const T = MASK.T, V = MASK.V, f = MASK.f;
  for (let i = 0; i < MASK.nt; i++) {
    const p = T[i * 3], q = T[i * 3 + 1], r = T[i * 3 + 2];
    if (f[p] + f[q] + f[r] >= 0) continue;
    const ux = V[q * 3] - V[p * 3], uy = V[q * 3 + 1] - V[p * 3 + 1], uz = V[q * 3 + 2] - V[p * 3 + 2], wx = V[r * 3] - V[p * 3], wy = V[r * 3 + 1] - V[p * 3 + 1], wz = V[r * 3 + 2] - V[p * 3 + 2];
    a += 0.5 * Math.hypot(uy * wz - uz * wy, uz * wx - ux * wz, ux * wy - uy * wx);
  }
  const pct = 100 * a / latexTri.total;
  $("#tabMask").textContent = a > 0 ? `${pct < 1 ? pct.toFixed(1) : Math.round(pct)}%` : "";
  kv.innerHTML = a > 0 ? `<dt>Mask area</dt><dd>${(a / 100).toFixed(1)} cm² · ${pct.toFixed(pct < 10 ? 1 : 0)}% of the model</dd>` : "";
  $("#maskBuild").disabled = !(a > 0);
  $("#maskFind").disabled = !(a > 0) && !MASK.featBase;
}
// ---- raised features: once an area is selected, the engine finds the bumps
// inside it (the eyes, say) and each is cut out of it as an opening, Opening
// margin past its edge. Fill in puts one back.
function maskFeatsDrop() { MASK.feats = null; MASK.featBase = null; $("#maskFeat").hidden = true; groups.maskMarks.clear(); }
function maskFeatApply() {
  if (!MASK.featBase) return;
  const base = MASK.featBase = maskExtend(MASK.featBase), F = (MASK.feats || []).filter((x) => x.on);
  for (const x of F) x.d = maskExtend(x.d);
  const margin = +$("#maskMargin").value || 0, f = MASK.f;
  for (let v = 0; v < MASK.nv; v++) {
    let e = MASK_OUT;
    for (const x of F) if (x.d[v] < e) e = x.d[v];
    f[v] = Math.max(base[v], margin - e);
  }
}
function maskFeatEdit() { MASK.featEdit = true; try { maskFeatApply(); maskChanged(); } finally { MASK.featEdit = false; } }
function maskFeatRender() {
  const list = $("#maskFeatList"); list.innerHTML = "";
  groups.maskMarks.clear();
  MASK.feats.forEach((x, k) => {
    const row = document.createElement("div");
    row.className = x.on ? "" : "off";
    row.innerHTML = `<span class="num">${k + 1}</span><span>Opening ${k + 1} · ${x.width_mm} mm across</span><button type="button" class="btn sm">${x.on ? "Fill in" : "Cut out"}</button>`;
    row.querySelector("button").title = x.on ? "Puts this one back in the mask, with no opening" : "Cuts this one out of the mask as an opening";
    row.querySelector("button").onclick = () => { x.on = !x.on; maskMark(); maskFeatEdit(); maskFeatRender(); };
    list.appendChild(row);
    const tag = textSprite(String(k + 1), Math.max(4, size() * 0.035), "#1b1d20", "#f0b85a");
    tag.position.set(...x.center.map((c, i) => c + x.normal[i] * (x.width_mm * 0.35 + 3)));
    tag.renderOrder = 20; tag.material.depthTest = false;
    groups.maskMarks.add(tag);
  });
}
$("#maskFind").onclick = () => {
  if (!S.scan || !MASK.f) return;
  const base = MASK.featBase || maskField().slice(); // again: search the area as it was before the cut-outs
  withBusy("Looking for raised parts", async () => {
    const fs = +$("#maskFeatSize").value || null;
    const r = await api("/api/mask_features", { nv: MASK.nv0, field: maskB64(base.slice(0, MASK.nv0)), feature_mm: fs });
    if (r.nv !== MASK.nv0) throw new Error("The scan changed while looking. Try again.");
    if (!r.features.length) { toast("Nothing stands up from the rest of the selected area. Try a smaller Feature size, or draw around each opening with Subtract."); return; }
    maskMark();
    maskSetF(base); MASK.featBase = maskExtend(base);
    // the big ones (the eyes) are cut out; much smaller finds are listed but left filled in
    const wMax = Math.max(...r.features.map((x) => x.width_mm));
    MASK.feats = r.features.map((x) => ({ ...x, d: maskExtend(maskFromB64(x.dist)), on: x.cut ?? x.width_mm >= 0.65 * wMax }));
    $("#maskFeat").hidden = false; maskFeatRender(); maskFeatEdit();
    const n = MASK.feats.filter((x) => x.on).length, rest = MASK.feats.length - n;
    toast(`Cut out ${n} opening${n === 1 ? "" : "s"}, numbered in the view.${rest ? ` ${rest} smaller raised spot${rest === 1 ? " is" : "s are"} listed but left filled in.` : ""} Press Fill in or Cut out to change any.`, true);
  }, true);
};
$("#maskMargin").addEventListener("change", () => { if (!MASK.feats) return; maskMark(); maskFeatEdit(); });
// the built mask in the view
function maskDropBuilt() {
  groups.mask.clear(); MASK.mesh = null; MASK.info = null; $("#maskDone").hidden = true;
}
function maskVis() {
  const on = S.step === "cut" && curTab() === "mask";
  const area = on && $("#tMaskArea").checked;
  $("#tMask").checked = $("#maskShow").checked;
  groups.mask.visible = on && $("#maskShow").checked;
  groups.maskLine.visible = groups.maskMarks.visible = area;
  // the mask's own (finer) copy of the model stands in for the scan on this tab
  if (MASK.view) MASK.view.visible = area;
  if (latexMesh) latexMesh.material.visible = !area || !MASK.view;
  canvas.style.cursor = maskTab() && MASK.tool !== "view" && MASK.tool !== "brush" ? "crosshair" : canvas.style.cursor === "crosshair" && S.mode !== "draw" && !SPLIT.draw ? "" : canvas.style.cursor;
  if (!maskTab() && $("#brushRing")) $("#brushRing").hidden = true;
}
$("#maskShow").onchange = maskVis;
$("#tMask").onchange = () => { $("#maskShow").checked = $("#tMask").checked; maskVis(); };
$("#tMaskArea").onchange = maskVis;
$("#maskBuild").onclick = () => {
  if (!MASK.f || !S.scan) return;
  if (!maskField().some((x) => x < 0)) { toast("Select the area the mask should cover first."); return; }
  withBusy("Making the paint mask", async () => {
    const r = await api("/api/paint_mask", { nv: MASK.nv0, field: maskB64(maskField().slice()), splits: maskB64(MASK.S.slice(0, 2 * MASK.ns)), settings: S.settings });
    const g = await loadSTL(r.url);
    groups.mask.clear();
    MASK.mesh = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: 0xcfd8e3, roughness: 0.55, metalness: 0, transparent: true, opacity: 0.88, side: THREE.DoubleSide }));
    groups.mask.add(MASK.mesh);
    MASK.info = r;
    $("#maskShow").checked = true; maskVis();
    $("#maskDoneKv").innerHTML = `
      <dt>Saved</dt><dd>${maskEsc(r.files[0].name)}</dd>
      <dt>Size, as it prints</dt><dd>${r.print_mm.join(" × ")} mm</dd>
      <dt>Openings</dt><dd>${r.openings}</dd>` + (r.pieces > 1 ? `<dt>Separate pieces</dt><dd>${r.pieces}</dd>` : "") + `
      <dt>Thickness · gap</dt><dd>${r.thickness_mm} mm · ${r.gap_mm} mm</dd>` +
      (r.fits_plate ? "" : `<dt>Plate</dt><dd class="bad">bigger than your plate</dd>`);
    $("#maskDone").hidden = false;
    toast(`Saved ${r.files[0].name} in the scan's folder, dome up and ready to slice (it needs supports under the dome).`, true);
  }, true);
};
$("#maskEdit").onclick = () => { if (!$("#maskShow").checked) { toast("Change the painted area, then press Build paint mask again.", true); return; } maskEditAgain(); };
// how the model and the picked area look while painting
function maskLook() {
  try { localStorage.setItem("gs.maskLook", JSON.stringify({ colors: $("#maskColors").value, detail: $("#maskDetail").checked })); } catch (e) { /* no storage */ }
  MASK_LOOK = MASK_LOOKS[$("#maskColors").value] || MASK_LOOKS.blue;
  maskPaintAll();
}
try {
  const st = JSON.parse(localStorage.getItem("gs.maskLook") || "{}") || {};
  if (MASK_LOOKS[st.colors]) { $("#maskColors").value = st.colors; MASK_LOOK = MASK_LOOKS[st.colors]; }
  if (st.detail) $("#maskDetail").checked = true;
} catch (e) { /* no storage */ }
$("#maskColors").onchange = maskLook;
$("#maskDetail").onchange = maskLook;
$("#maskOpen").onclick = () => openOut("mask");
$("#maskFolder").onclick = () => openOut("folder");

// ------------------------------------------------------------ start
(async function start() {
  resize(); viewFrom("fit"); go("load");
  try {
    S.settings = await api("/api/settings");
    const info = await api("/api/info");
    $("#fileMeta").textContent = `Blender ${info.blender} ready`;
    setTimeout(checkUpdate, 1500);
    if (info.version !== APP_VERSION) engineWarn("old", OLD_ENGINE);
    if (!engineBoot) engineBoot = info.boot;
  } catch (e) {
    $("#fileMeta").textContent = "Engine not running"; toast("Cannot reach the engine. Start GnomeShell from its shortcut.");
  }
  fillSettings(); loadRecent(); loadPhone();
  await startTabs();
})();

// ------------------------------------------------------------ silicone insert
// A hollow silicone insert hangs in the latex from the shell's open face, on a
// printed holder that twist-locks into the shell's corners. The numbers match
// the engine's insert.py, so what's shown here is what gets built.
const INS = { arm_w: 14, arm_t: 6, frame_w: 10, hub_lip: 5, foot_r: 10, post_r: 6, fit: 0.4, flare: 1.5, squeeze: 0.1, tab_len: 10, tab_w: 12, groove_w: 6, peg_inset: 12, slot_margin: 3, taper_deg: 1, least_floor: 3, lip: 4, play: 0.3, air_n: 3, air_d: 4 };
const insDefaults = () => ({ on: false, shape: "round", w: 90, d: 70, h: 120, wall: 3, round: 6, least: 20, taper: 0, peg_d: 20, cup_wall: 0.56, arm_w: 14, frame_w: 10, arm_t: 6, cx: null, cy: null, keep: true });
S.insert = insDefaults();
const insD = (s) => (s.shape === "round" || s.shape === "square" ? s.w : s.d);

function insOutline(shape, w, d, r, seg = 72) {
  if (shape === "round" || shape === "oval") {
    if (shape === "round") d = w;
    return [...Array(seg)].map((_, i) => [w / 2 * Math.cos(2 * Math.PI * i / seg), d / 2 * Math.sin(2 * Math.PI * i / seg)]);
  }
  if (shape === "square") d = w;
  r = Math.max(0, Math.min(r, Math.min(w, d) / 2 - 0.01));
  if (r < 0.05) return [[-w / 2, -d / 2], [w / 2, -d / 2], [w / 2, d / 2], [-w / 2, d / 2]];
  const k = Math.max(2, seg / 4 | 0), pts = [];
  for (const [cx, cy, a0] of [[w / 2 - r, -d / 2 + r, -90], [w / 2 - r, d / 2 - r, 0], [-w / 2 + r, d / 2 - r, 90], [-w / 2 + r, -d / 2 + r, 180]])
    for (let i = 0; i <= k; i++) { const a = (a0 + 90 * i / k) * Math.PI / 180; pts.push([cx + r * Math.cos(a), cy + r * Math.sin(a)]); }
  return pts;
}
const insGrown = (s, by) => insOutline(s.shape, s.w + 2 * by, insD(s) + 2 * by, (s.shape === "square" || s.shape === "rect") ? Math.max(0, s.round + by) : 0);
// the outline grown by `by`, then brought in by `inset` (the taper, toward the
// far end); always the same number of points for the same `by`, so rings at
// different depths join up (the engine's ring())
function insRing(s, by, inset = 0) {
  const w = s.w + 2 * (by - inset), d = insD(s) + 2 * (by - inset);
  if (s.shape === "square" || s.shape === "rect") { const r0 = s.round + by; return insOutline(s.shape, w, d, r0 >= 0.05 ? Math.max(r0 - inset, 0.06) : 0); }
  return insOutline(s.shape, w, d, 0);
}
const slopeOf = (deg) => Math.tan((+deg || 0) * Math.PI / 180);
const polyArea = (pts) => Math.abs(pts.reduce((a, p, i) => { const q = pts[(i + 1) % pts.length]; return a + p[0] * q[1] - q[0] * p[1]; }, 0)) / 2;

// The pegs' size from the head's diameter (the engine's spec_from does the same)
function insPegSize(s) {
  const d = Math.min(30, Math.max(10, +s.peg_d || 20)), r = d / 2;
  INS.foot_r = r; INS.post_r = +(r * 0.6).toFixed(2); INS.flare = Math.min(1.5, 0.15 * r); INS.peg_inset = r + 2;
  // the holder's arms (from the hub to the corners), the frame between the corners, and how thick they all are
  INS.arm_w = clamp(+s.arm_w || 14, 4, 40); INS.frame_w = clamp(+s.frame_w || 10, 4, 40); INS.arm_t = clamp(+s.arm_t || 6, 3, 20);
}
// The four pegs, where they lock (same as the engine's peg_places). Each turns
// about the box centre from its entry hole to here, on an arc centred on a spot
// in from the corner, moved in until the whole slot keeps 3 mm of shell
// between it and the box's sides.
function insPegs(x0, y0, x1, y1) {
  const bc = [(x0 + x1) / 2, (y0 + y1) / 2], holeR = INS.foot_r + INS.fit, room = holeR + INS.slot_margin;
  for (let e = INS.peg_inset; ; e += 0.5) {
    const spots = [[x0 + e, y0 + e], [x1 - e, y0 + e], [x1 - e, y1 - e], [x0 + e, y1 - e]];
    const R = Math.hypot(spots[0][0] - bc[0], spots[0][1] - bc[1]), theta = (2 * holeR + 3) / R;
    let ok = true;
    const pegs = spots.map(([px, py]) => {
      const a = Math.atan2(py - bc[1], px - bc[0]);
      for (let k = 0; k <= 8; k++) {
        const t = a - theta / 2 + theta * k / 8, x = bc[0] + R * Math.cos(t), y = bc[1] + R * Math.sin(t);
        ok = ok && x >= x0 + room && x <= x1 - room && y >= y0 + room && y <= y1 - room;
      }
      return [bc[0] + R * Math.cos(a + theta / 2), bc[1] + R * Math.sin(a + theta / 2)];
    });
    if (ok || e >= Math.min(x1 - x0, y1 - y0) / 2 - room) return { pegs, R, theta, spots };
  }
}
// The pegs for slots centred on the given spots (the engine's pegs_at). The
// holder turns about the box centre, so every peg turns the same angle, each on
// its own circle. null if a slot would come too close to the box's sides.
function insPegsAt(x0, y0, x1, y1, spots, minTheta = 0) {
  const bc = [(x0 + x1) / 2, (y0 + y1) / 2], holeR = INS.foot_r + INS.fit, room = holeR + INS.slot_margin;
  const Rs = spots.map(([x, y]) => Math.hypot(x - bc[0], y - bc[1]));
  if (Math.min(...Rs) < 2 * holeR) return null;
  const theta = Math.max(minTheta, ...Rs.map((R) => (2 * holeR + 3) / R));
  const pegs = [];
  for (let i = 0; i < 4; i++) {
    const [px, py] = spots[i], R = Rs[i], a = Math.atan2(py - bc[1], px - bc[0]);
    for (let k = 0; k <= 8; k++) {
      const t = a - theta / 2 + theta * k / 8, x = bc[0] + R * Math.cos(t), y = bc[1] + R * Math.sin(t);
      if (!(x >= x0 + room - 0.01 && x <= x1 - room + 0.01 && y >= y0 + room - 0.01 && y <= y1 - room + 0.01)) return null;
    }
    pegs.push([bc[0] + R * Math.cos(a + theta / 2), bc[1] + R * Math.sin(a + theta / 2)]);
  }
  return { pegs, R: Math.min(...Rs), Rs, theta, spots };
}
// How much shell is left between each slot (entry to locked end, top to bottom
// of the pocket) and the latex, in mm. Below 0 the slot breaks into the latex.
function insSlotRoom(T, bc, spot, R, theta) {
  const holeR = INS.foot_r + INS.fit, z0 = T.boxLo[2], a = Math.atan2(spot[1] - bc[1], spot[0] - bc[0]);
  const edges = twoFresh() ? TWO.r.bases || (TWO.r.base ? [{ ...TWO.r.base, normal: TWO.n.toArray(), point: TWO.n.clone().multiplyScalar(TWO.d).toArray() }] : []) : [];
  let least = Infinity;
  for (let k = 0; k <= 8; k++) {
    const t = a - theta / 2 + theta * k / 8, x = bc[0] + R * Math.cos(t), y = bc[1] + R * Math.sin(t);
    for (const dz of [5, 9.5]) least = Math.min(least, -latexDistance(frameToWorld(T, x, y, z0 + dz)).d - skinMM() - holeR);
    for (const edge of edges) { // and the rubber edges at the bench
      const q = frameToWorld(T, x, y, z0), a2 = q.x * edge.along[0] + q.y * edge.along[1], off = Math.max(0, edge.span[0] - a2, a2 - edge.span[1]);
      least = Math.min(least, Math.hypot(off, Math.max(0, Math.abs(q.clone().sub(new V3(...edge.point)).dot(new V3(...edge.normal))) - edge.half)) - holeR);
    }
  }
  return least;
}
// The pegs at the box's four corners, and how much shell each slot keeps
// between it and the latex. Worked out once per shell box and peg size.
let pegCache = null;
function insPegsClear(T) {
  const { lo: [x0, y0], hi: [x1, y1] } = shellBox(T), key = [x0, y0, x1, y1, T.boxLo[2], INS.foot_r, skinMM(), twoFresh() ? TWO.seq : -1].map((v) => v.toFixed(2)).join(",");
  if (pegCache && pegCache.key === key && pegCache.tri === latexTri) return pegCache.L;
  const def = insPegs(x0, y0, x1, y1), bc = [(x0 + x1) / 2, (y0 + y1) / 2];
  const L = { ...def, Rs: [def.R, def.R, def.R, def.R], rooms: def.spots.map((sp) => insSlotRoom(T, bc, sp, def.R, def.theta)), moved: [], shifted: false };
  pegCache = { key, tri: latexTri, L };
  return L;
}
// The biggest pegs (20 mm heads down to 10) whose slots all keep 3 mm of shell to the latex
function insFitPegs(T) {
  for (let d = 20; d >= 10; d--) {
    S.insert.peg_d = d;
    const L = insLayout(S.insert, T);
    if (!L.rooms || Math.min(...L.rooms) >= 3) return d;
  }
  return null;
}
function insLayout(s, T) {
  insPegSize(s);
  const { lo: [x0, y0, z0], hi: [x1, y1] } = shellBox(T);
  const bc = [(x0 + x1) / 2, (y0 + y1) / 2];
  // the centre is kept in scan x, y so it stays put if the cuts turn the box
  const c = s.cx == null ? bc : [T.frame.ex.x * s.cx + T.frame.ex.y * s.cy, T.frame.ey.x * s.cx + T.frame.ey.y * s.cy];
  const P = latexTri ? insPegsClear(T) : { ...insPegs(x0, y0, x1, y1), rooms: null, moved: [], shifted: false };
  const { pegs, R, theta } = P, Rs = P.Rs || [R, R, R, R];
  const coreH = s.h - s.wall, innerMin = Math.min(s.w, insD(s)) - 2 * s.wall;
  // the outside comes in by the taper toward the far end; the core by at least 1°, so the holder slides out
  const outIn = slopeOf(s.taper) * s.h, coreIn = slopeOf(Math.max(+s.taper || 0, INS.taper_deg)) * coreH;
  const taper = Math.max(0.05, (innerMin - 2 * coreIn) / innerMin);
  return { z0, bc, c, pegs, R, Rs, theta, coreH, taper, outIn, coreIn, innerMin, rooms: P.rooms, moved: P.moved, spots: P.shifted ? P.spots : null };
}
// what the insert takes up inside the cast, mm³ (the engine's displaced_mm3)
function insTakes() {
  if (!S.insert?.on || !(S.insert.h > 0)) return 0;
  const s = S.insert, c = slopeOf(s.taper) * s.h;
  return s.h / 6 * (polyArea(insRing(s, 0)) + 4 * polyArea(insRing(s, 0, c / 2)) + polyArea(insRing(s, 0, c)));
}
function insSiliconeL(s, L) {
  const loft = (by, inset, h) => h / 6 * (polyArea(insRing(s, by)) + 4 * polyArea(insRing(s, by, inset / 2)) + polyArea(insRing(s, by, inset)));
  return (loft(0, L.outIn, s.h) - loft(-s.wall, L.coreIn, L.coreH)) / 1e6;
}
const frameToWorld = (T, x, y, z) => new V3().addScaledVector(T.frame.ex, x).addScaledVector(T.frame.ey, y).addScaledVector(T.frame.ez, z);

// nearest latex triangle, by its centre, on a grid of 6 mm cells
// The scan's flat base is the mold's opening, not latex the concrete meets, so
// it's left out (and anything below the shell's open face, which is cut off).
let insGrid = null;
function latexGrid() {
  const z0 = S.T ? S.T.boxLo[2] : -Infinity;
  if (insGrid && insGrid.tri === latexTri && insGrid.z0 === z0) return insGrid;
  const { n, cen, nor } = latexTri, cs = 6, map = new Map();
  const key = (i, j, k) => ((i + 1024) * 2048 + (j + 1024)) * 2048 + (k + 1024);
  for (let t = 0; t < n; t++) {
    const z = cen[t * 3 + 2];
    if (z < z0 + 0.5 || (nor[t * 3 + 2] < -0.7 && z < z0 + 5)) continue;
    const kk = key(Math.floor(cen[t * 3] / cs), Math.floor(cen[t * 3 + 1] / cs), Math.floor(cen[t * 3 + 2] / cs));
    let a = map.get(kk); if (!a) map.set(kk, (a = [])); a.push(t);
  }
  insGrid = { tri: latexTri, cs, map, key, z0 };
  return insGrid;
}
// signed distance from q to the latex: + inside the scan, - outside
function latexDistance(q) {
  const g = latexGrid(), { cen, nor } = latexTri, cs = g.cs;
  const ix = Math.floor(q.x / cs), iy = Math.floor(q.y / cs), iz = Math.floor(q.z / cs);
  let best = Infinity, bi = -1;
  for (let r = 0; r < 60; r++) {
    // only the cells on the shell of the cube r cells out
    for (let dx = -r; dx <= r; dx++) for (let dy = -r; dy <= r; dy++) for (let dz = -r, edge = Math.abs(dx) === r || Math.abs(dy) === r; dz <= r; dz += edge || r === 0 ? 1 : 2 * r) {
      const a = g.map.get(g.key(ix + dx, iy + dy, iz + dz)); if (!a) continue;
      for (const t of a) {
        const ddx = q.x - cen[t * 3], ddy = q.y - cen[t * 3 + 1], ddz = q.z - cen[t * 3 + 2], d2 = ddx * ddx + ddy * ddy + ddz * ddz;
        if (d2 < best) { best = d2; bi = t; }
      }
    }
    if (bi >= 0 && r * cs >= Math.sqrt(best)) break;
  }
  if (bi < 0) return { d: -Infinity, t: -1 };
  return { d: insideLatex(q) ? Math.sqrt(best) : -Math.sqrt(best), t: bi };
}
// inside the scan? Count the surface crossings straight up from q (odd = inside).
let upGrid = null;
function insideLatex(q) {
  const pos = latexMesh.geometry.attributes.position.array, cs = 4;
  if (!upGrid || upGrid.pos !== pos) {
    const map = new Map();
    for (let t = 0; t < pos.length / 9; t++) {
      const o = t * 9, xs = [pos[o], pos[o + 3], pos[o + 6]], ys = [pos[o + 1], pos[o + 4], pos[o + 7]];
      for (let i = Math.floor(Math.min(...xs) / cs); i <= Math.floor(Math.max(...xs) / cs); i++)
        for (let j = Math.floor(Math.min(...ys) / cs); j <= Math.floor(Math.max(...ys) / cs); j++) {
          const k = (i + 4096) * 8192 + (j + 4096); let a = map.get(k); if (!a) map.set(k, (a = [])); a.push(t);
        }
    }
    upGrid = { pos, map };
  }
  const x = q.x + 0.00137, y = q.y + 0.00291; // off any shared edge
  const a = upGrid.map.get((Math.floor(x / cs) + 4096) * 8192 + (Math.floor(y / cs) + 4096)) || [];
  let n = 0;
  for (const t of a) {
    const o = t * 9, x1 = pos[o], y1 = pos[o + 1], x2 = pos[o + 3], y2 = pos[o + 4], x3 = pos[o + 6], y3 = pos[o + 7];
    const det = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3); if (Math.abs(det) < 1e-12) continue;
    const l1 = ((y2 - y3) * (x - x3) + (x3 - x2) * (y - y3)) / det, l2 = ((y3 - y1) * (x - x3) + (x1 - x3) * (y - y3)) / det, l3 = 1 - l1 - l2;
    if (l1 < 0 || l2 < 0 || l3 < 0) continue;
    if (l1 * pos[o + 2] + l2 * pos[o + 5] + l3 * pos[o + 8] > q.z) n++;
  }
  return n % 2 === 1;
}
function insEven(ring, n) { // n points evenly round an outline
  const segs = ring.map((p, i) => [p, ring[(i + 1) % ring.length]]);
  const lens = segs.map(([a, b]) => Math.hypot(b[0] - a[0], b[1] - a[1])), per = lens.reduce((a, b) => a + b, 0), even = [];
  for (let k = 0; k < n; k++) {
    let t = per * k / n;
    for (let i = 0; i < segs.length; i++) { if (t <= lens[i]) { const u = lens[i] ? t / lens[i] : 0, [a, b] = segs[i]; even.push([a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u]); break; } t -= lens[i]; }
  }
  return even;
}
function insSamples(s, L, step = 5) {
  const base = insGrown(s, 0), per = base.reduce((a, p, i) => a + Math.hypot(base[(i + 1) % base.length][0] - p[0], base[(i + 1) % base.length][1] - p[1]), 0);
  const nR = Math.max(24, per / step | 0), slope = L.outIn / s.h;
  const pts = [], nz = Math.max(2, s.h / step | 0);
  for (let i = 0; i <= nz; i++) { const dz = s.h * i / nz; for (const [x, y] of insEven(insRing(s, 0, slope * dz), nR)) pts.push([L.c[0] + x, L.c[1] + y, L.z0 + dz]); }
  const far = insEven(insRing(s, 0, L.outIn), nR);
  for (const f of [0.75, 0.5, 0.25, 0]) for (const [x, y] of far.filter((_, i) => i % Math.max(1, Math.round(2 / Math.max(f, 0.25))) === 0)) pts.push([L.c[0] + x * f, L.c[1] + y * f, L.z0 + s.h]);
  return pts;
}
// thinnest concrete between insert and latex, with the holder turned by `angle` from locked
function insThinnest(s, T, angle = 0, stopBelow = -Infinity) {
  const L = insLayout(s, T), ca = Math.cos(angle), sa = Math.sin(angle);
  let best = { d: Infinity };
  for (const [x, y, z] of insSamples(s, L)) {
    const dx = x - L.bc[0], dy = y - L.bc[1];
    const q = frameToWorld(T, L.bc[0] + ca * dx - sa * dy, L.bc[1] + sa * dx + ca * dy, z);
    const r = latexDistance(q);
    if (r.d < best.d) { best = { d: r.d, q, t: r.t }; if (r.d < stopBelow) break; }
  }
  return best;
}
const insValid = (s) => Math.min(s.w, insD(s)) - 2 * s.wall >= 10 && s.h - s.wall >= 10 &&
  Math.min(s.w, insD(s)) - 2 * s.wall - 2 * slopeOf(Math.max(+s.taper || 0, INS.taper_deg)) * (s.h - s.wall) >= 6;
// the spot in the opening farthest from its edge, so the insert has the most room there
function insCentreOnOpening(T) {
  const L = insLayout(S.insert, T);
  const seg = latexSection(T.frame.ez.clone(), L.z0 + 3, latexMesh), n = seg.length / 6;
  if (!n) { const w = frameToWorld(T, L.bc[0], L.bc[1], 0); S.insert.cx = +w.x.toFixed(2); S.insert.cy = +w.y.toFixed(2); return null; }
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (let i = 0; i < seg.length; i += 3) { x0 = Math.min(x0, seg[i]); x1 = Math.max(x1, seg[i]); y0 = Math.min(y0, seg[i + 1]); y1 = Math.max(y1, seg[i + 1]); }
  const room = (x, y) => {
    let inside = false, best = Infinity;
    for (let i = 0; i < seg.length; i += 6) {
      const ax = seg[i], ay = seg[i + 1], bx = seg[i + 3], by = seg[i + 4];
      if ((ay > y) !== (by > y) && x < ax + (y - ay) * (bx - ax) / (by - ay)) inside = !inside;
      const dx = bx - ax, dy = by - ay, l2 = dx * dx + dy * dy, t = l2 ? Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / l2)) : 0;
      best = Math.min(best, Math.hypot(x - ax - t * dx, y - ay - t * dy));
    }
    return inside ? best : -best;
  };
  let bx = (x0 + x1) / 2, by = (y0 + y1) / 2, br = room(bx, by);
  for (let step = Math.max(x1 - x0, y1 - y0) / 24; step > 0.25; step /= 3) {
    const cx = bx, cy = by;
    for (let i = -12; i <= 12; i++) for (let j = -12; j <= 12; j++) {
      const x = cx + i * step, y = cy + j * step; if (x < x0 || x > x1 || y < y0 || y > y1) continue;
      const r = room(x, y); if (r > br) { br = r; bx = x; by = y; }
    }
  }
  S.insert.cx = +bx.toFixed(2); S.insert.cy = +by.toFixed(2);
  return br; // half the opening's narrowest width, about
}
// As wide as the latex allows (same proportions), then as deep, with the least
// concrete all round and nothing rubbing while it turns to lock. The opening
// is usually what limits the width; the depth comes after.
function insFit(T) {
  // a rectangle or oval takes the opening's own shape: width and depth fitted on their own
  if (S.insert.shape === "rect" || S.insert.shape === "oval") return insFitFree(T);
  // keep the shape's proportions if they fit; if not, try squarer ones
  const s0 = { ...S.insert }, r0 = s0.w / insD(s0);
  for (const r of [...new Set([r0, Math.min(r0, 1.5), 1].map((v) => +v.toFixed(3)))]) {
    if (s0.shape === "rect" || s0.shape === "oval") S.insert.d = Math.round(S.insert.w / r);
    const got = insFitAt(T);
    if (got) return got;
    Object.assign(S.insert, { w: s0.w, d: s0.d });
    if (s0.shape === "round" || s0.shape === "square") break;
  }
  return null;
}
function insFitFree(T) {
  const base = { ...S.insert }, L0 = insLayout(base, T), least = base.least;
  const good = (s) => insValid(s) && insThinnest(s, T, 0, least).d >= least && insThinnest(s, T, -L0.theta, 0).d >= 0;
  const m = Math.ceil(2 * base.wall + 10.5);
  const s = { ...base, w: m, d: m, h: base.wall + 10.5 };
  if (!good(s)) { S.insertFitFail = { w: m, d: m, thin: insThinnest(s, T).d }; return null; }
  // as wide as it goes, then as deep, then wider again if the depth left room
  const grow = (k, top) => {
    let lo = s[k], hi = top;
    for (let i = 0; i < 14; i++) { const mid = (lo + hi) / 2; if (good({ ...s, [k]: mid })) lo = mid; else hi = mid; }
    s[k] = Math.max(m, Math.floor(lo * 0.995));
  };
  const span = Math.max(T.boxHi[0] - T.boxLo[0], T.boxHi[1] - T.boxLo[1]);
  grow("w", span); grow("d", span); grow("w", span);
  let hLo = s.h, hHi = T.boxHi[2] - T.boxLo[2];
  for (let i = 0; i < 12; i++) { const mid = (hLo + hHi) / 2; if (good({ ...s, h: mid })) hLo = mid; else hHi = mid; }
  S.insert.w = s.w; S.insert.d = s.d; S.insert.h = Math.floor(hLo);
  return S.insert;
}
function insFitAt(T) {
  const base = { ...S.insert }, L0 = insLayout(base, T), least = base.least;
  const good = (s) => insValid(s) && insThinnest(s, T, 0, least).d >= least && insThinnest(s, T, -L0.theta, 0).d >= 0;
  const hMin = base.wall + 10.5;
  const wide = (k) => ({ ...base, w: base.w * k, d: base.d * k, h: hMin });
  const kMin = (2 * base.wall + 10) / Math.min(base.w, insD(base)) * 1.001;
  if (!good(wide(kMin))) {
    const s = wide(kMin);
    S.insertFitFail = { w: Math.ceil(s.w), d: Math.ceil(insD(s)), thin: insThinnest(s, T).d };
    return null;
  }
  let lo = kMin, hi = Math.max(4, kMin * 2);
  for (let i = 0; i < 12; i++) { const m = (lo + hi) / 2; if (good(wide(m))) lo = m; else hi = m; }
  const w = Math.floor(base.w * lo * 0.995), d = Math.floor(base.d * lo * 0.995);
  let hLo = hMin, hHi = T.boxHi[2] - T.boxLo[2];
  for (let i = 0; i < 12; i++) { const m = (hLo + hHi) / 2; if (good({ ...base, w, d, h: m })) hLo = m; else hHi = m; }
  S.insert.w = w; S.insert.d = d; S.insert.h = Math.floor(hLo);
  return S.insert;
}

function insFill() {
  const s = S.insert;
  $("#insOn").checked = !!s.on; $("#insBody").hidden = !s.on; $("#insKeep").checked = s.keep !== false;
  $$("#insShape button").forEach((b) => b.classList.toggle("on", b.dataset.shape === s.shape));
  $$("[data-ins]").forEach((el) => { el.value = s[el.dataset.ins]; });
  $("#insWl").textContent = s.shape === "round" ? "Diameter (mm)" : "Width (mm)";
  $("#insDbox").hidden = s.shape === "round" || s.shape === "square";
  $("#insRoundBox").hidden = !(s.shape === "square" || s.shape === "rect");
  const name = { round: "round", oval: "oval", square: "square", rect: "rectangle" }[s.shape];
  $("#insSum").textContent = s.on ? `${name} ${s.shape === "round" ? "Ø" + s.w : s.w + " × " + insD(s)} × ${s.h} mm${+s.taper ? `, ${s.taper}° taper` : ""}` : "off";
}
function drawInsert(T) {
  dispose(groups.insert); groups.insert.clear();
  groups.insert.visible = S.step === "cut" && !!S.insert.on;
  const kv = $("#insKv");
  if (!S.insert.on || !T) { kv.innerHTML = ""; return; }
  const s = S.insert, L = insLayout(s, T);
  if (!insValid(s)) {
    kv.innerHTML = Math.min(s.w, insD(s)) - 2 * s.wall >= 10 && s.h - s.wall >= 10
      ? `<dt>Insert</dt><dd class="bad">a ${s.taper}° taper over ${s.h} mm brings the core to a point. Use less taper, or make it wider or shorter.</dd>`
      : `<dt>Insert</dt><dd class="bad">a ${s.wall} mm wall needs it at least ${Math.ceil(2 * s.wall + 10)} mm across and ${Math.ceil(s.wall + 10)} mm high</dd>`;
    return;
  }
  const W = (x, y, z) => frameToWorld(T, x, y, z);
  // the insert: blue, see-through
  const ring = insRing(s, 0), pos = [];
  const top = ring.map(([x, y]) => W(L.c[0] + x, L.c[1] + y, L.z0)), far = insRing(s, 0, L.outIn).map(([x, y]) => W(L.c[0] + x, L.c[1] + y, L.z0 + s.h));
  const mid = W(L.c[0], L.c[1], L.z0 + s.h);
  for (let i = 0; i < ring.length; i++) {
    const j = (i + 1) % ring.length;
    pos.push(...top[i].toArray(), ...top[j].toArray(), ...far[j].toArray(), ...top[i].toArray(), ...far[j].toArray(), ...far[i].toArray());
    pos.push(...far[i].toArray(), ...far[j].toArray(), ...mid.toArray());
  }
  const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.computeVertexNormals();
  if (!insViewOn()) groups.insert.add(new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: "#4f9be0", transparent: true, opacity: 0.4, side: THREE.DoubleSide, depthWrite: false })));
  // lines: insert outline, the core inside it, and the holder on the open face
  const lines = [], add = (a, b) => lines.push(...a.toArray(), ...b.toArray());
  const loop = (pts) => pts.forEach((p, i) => add(p, pts[(i + 1) % pts.length]));
  loop(top); loop(far);
  loop(insRing(s, -s.wall).map(([x, y]) => W(L.c[0] + x, L.c[1] + y, L.z0)));
  loop(insRing(s, -s.wall, L.coreIn).map(([x, y]) => W(L.c[0] + x, L.c[1] + y, L.z0 + L.coreH)));
  const blue = new THREE.LineSegments(new THREE.BufferGeometry().setAttribute("position", new THREE.Float32BufferAttribute(lines.splice(0), 3)), new THREE.LineBasicMaterial({ color: "#7cb8f0" }));
  groups.insert.add(blue);
  const zf = L.z0 - INS.arm_t;
  loop(insGrown(s, INS.hub_lip).map(([x, y]) => W(L.c[0] + x, L.c[1] + y, zf)));
  L.pegs.forEach((p, i) => {
    add(W(L.c[0], L.c[1], zf), W(p[0], p[1], zf)); add(W(p[0], p[1], zf), W(L.pegs[(i + 1) % 4][0], L.pegs[(i + 1) % 4][1], zf));
    const circ = [...Array(24)].map((_, k) => W(p[0] + (INS.foot_r + 4) * Math.cos(k * Math.PI / 12), p[1] + (INS.foot_r + 4) * Math.sin(k * Math.PI / 12), zf));
    loop(circ);
    loop(insTab(L, p, INS.foot_r + 2, INS.foot_r + 4 + INS.tab_len, INS.tab_w / 2).map(([x, y]) => W(x, y, zf)));
    // the twist-lock slot in the shell's face: from where the peg goes in to where it locks
    const a = Math.atan2(p[1] - L.bc[1], p[0] - L.bc[0]), arc = [];
    for (let k = 0; k <= 12; k++) { const t = a - L.theta + L.theta * k / 12; arc.push(W(L.bc[0] + L.Rs[i] * Math.cos(t), L.bc[1] + L.Rs[i] * Math.sin(t), L.z0)); }
    arc.slice(1).forEach((q, k) => add(arc[k], q));
  });
  // corner numbers, out past each peg's tab: the same numbers the notes below use
  const tightAt = new Set((L.rooms || []).map((r, i) => (r < 3 ? i : -1)));
  L.pegs.forEach((p, i) => {
    const dx = p[0] - L.bc[0], dy = p[1] - L.bc[1], n = Math.hypot(dx, dy) || 1, out = INS.foot_r + 4 + INS.tab_len + 12;
    const tag = textSprite(String(i + 1), Math.max(9, size() * 0.035), "#16181a", tightAt.has(i) ? "#ff8a6a" : "#f0c060");
    tag.position.copy(W(p[0] + dx / n * out, p[1] + dy / n * out, zf));
    tag.userData.cornerTag = i + 1;
    groups.insert.add(tag);
  });
  groups.insert.add(new THREE.LineSegments(new THREE.BufferGeometry().setAttribute("position", new THREE.Float32BufferAttribute(lines, 3)), new THREE.LineBasicMaterial({ color: "#b48cf0" })));
  // readouts, and the thinnest spot marked
  const thin = insThinnest(s, T), turn = insThinnest(s, T, -L.theta);
  if (thin.t >= 0) {
    const lp = new V3(latexTri.cen[thin.t * 3], latexTri.cen[thin.t * 3 + 1], latexTri.cen[thin.t * 3 + 2]);
    const bad = thin.d < s.least, col = bad ? "#ff6a4a" : "#7cf0b0";
    const dot = (p) => { const m = new THREE.Mesh(new THREE.SphereGeometry(Math.max(1.5, size() * 0.008), 12, 8), new THREE.MeshBasicMaterial({ color: col, depthTest: false })); m.position.copy(p); m.renderOrder = 5; return m; };
    const ln = new THREE.Line(new THREE.BufferGeometry().setFromPoints([thin.q, lp]), new THREE.LineBasicMaterial({ color: col, depthTest: false }));
    ln.renderOrder = 5;
    groups.insert.add(dot(thin.q), dot(lp), ln);
  }
  const lockRoom = L.rooms || [];
  const tight = lockRoom.map((r, i) => [r, i + 1]).filter(([r]) => r < 3);
  const worst = tight.length ? Math.min(...tight.map(([r]) => r)) : 0, small = INS.foot_r * 2 <= 10;
  const lockNote = tight.length
    ? `<dt>Lock holes</dt><dd class="bad">corner ${tight.map(([, i]) => i).join(", ")} ${worst < 0.5 ? (tight.length > 1 ? "break" : "breaks") + " into the latex" : (tight.length > 1 ? "have" : "has") + " only " + worst.toFixed(0) + " mm of shell to the latex"} with ${INS.foot_r * 2} mm pegs. ${small ? "Even the smallest pegs do not fit: the latex comes too close to the box's corners." : "Press Fit the pegs to make them smaller."} The corners are numbered in the view.</dd>`
    : "";
  const mm = (v) => (Number.isFinite(v) ? `${v < 0 ? "pokes through by " + (-v).toFixed(0) : v.toFixed(0)} mm` : "–");
  const litres = insSiliconeL(s, L);
  const tooBig = thin.d < s.least, hits = turn.d < 0;
  const most = tooBig && s.keep && S.insertRelaxed && thin.d >= S.insertRelaxed.least - 0.5;
  kv.innerHTML = `
    <dt>Thinnest concrete</dt><dd class="${most ? "warn" : tooBig ? "bad" : "good"}">${thin.d < 0 ? "" : "about "}${mm(thin.d)}${most ? `, the most this opening allows (want ${s.least} mm)` : tooBig ? ` (want ${s.least} mm)` : ""}</dd>
    <dt>While turning to lock</dt><dd class="${hits ? "bad" : ""}">${hits ? "rubs the latex" : "about " + mm(turn.d)}</dd>
    <dt>Silicone to mix</dt><dd>about ${litres.toFixed(2)} L</dd>
    <dt>To lock</dt><dd>turn ${Math.round(L.theta * 180 / Math.PI)}° clockwise</dd>
    ${lockNote}`;
  S.insertCheck = { thin: thin.d, turn: turn.d, litres }; showCast();
  if (insViewOn()) insSolids(s, L, T);
  // handles to pull: white on the side for width (and depth), at the far end
  // for height; gold at the opening to slide it
  const hs = Math.max(2.5, size() * 0.012), midZ = L.z0 + s.h / 2;
  const knob = (p, kind, col) => {
    const m = new THREE.Mesh(new THREE.SphereGeometry(hs * (insDrag?.kind === kind ? 1.25 : 1), 16, 12), new THREE.MeshBasicMaterial({ color: col, depthTest: false, transparent: true, opacity: 0.95 }));
    m.position.copy(p); m.renderOrder = 6; m.userData.insHandle = kind; groups.insert.add(m);
  };
  knob(W(L.c[0] + s.w / 2 - L.outIn / 2, L.c[1], midZ), "w", "#ffffff");
  if (s.shape === "oval" || s.shape === "rect") knob(W(L.c[0], L.c[1] + insD(s) / 2 - L.outIn / 2, midZ), "d", "#ffffff");
  knob(W(L.c[0], L.c[1], L.z0 + s.h), "h", "#ffffff");
  knob(W(L.c[0], L.c[1], L.z0), "move", "#f0c060");
}
// ------------------------------------------------------------ the insert view
// Just the insert and its holder, solid, with the latex and shell greyed out,
// for sizing them. The holder is drawn the way it's built: hub over the
// insert, tapered core, arms and frame, a pad and twist-lock peg per corner.
function insViewOn() { return !!(S.insView && S.step === "cut" && S.insert?.on && S.T); } // a declaration: paint() can run before this line
var insCam = null;
function setInsView(on) {
  if (on && !(S.insert?.on && S.T)) return;
  if (on && !S.insView) insCam = { p: camera.position.clone(), t: orbit.target.clone() };
  S.insView = on;
  if (on) showTab("insert");
  go(S.step);
  if (on) { // close on the insert and holder, not the whole shell
    const b = new THREE.Box3();
    groups.insert.traverse((o) => { if (o.isMesh && !o.userData.ghost && !o.userData.insHandle) b.expandByObject(o); });
    if (!b.isEmpty()) {
      const c = b.getCenter(new V3()), r = Math.max(30, b.getSize(new V3()).length());
      camera.position.copy(c).add(new V3(0.8, -1, 0.55).normalize().multiplyScalar(r * 1.5)); orbit.target.copy(c); orbit.update();
    }
  }
  else if (insCam) { camera.position.copy(insCam.p); orbit.target.copy(insCam.t); orbit.update(); insCam = null; }
}
function applyInsView() {
  drawSizer();
  const on = insViewOn();
  $("#insView").classList.toggle("on", on);
  $("#insView").textContent = on ? "Back to the cuts" : "Insert view";
  $("#insViewBar").hidden = !on;
  $("#railIns").classList.toggle("on", on);
  $("#railIns").setAttribute("aria-pressed", String(on));
  $("#railIns").dataset.tip = S.insert?.on ? "Just the insert and its holder, with the latex and shell grayed out." : "Turn the silicone insert on first, on the Insert tab.";
  paintTabs();
  const box = boxOn(); // the box covers the model: what is said about the shell waits
  if (S.step === "cut") { $("#legend").hidden = $("#hud").hidden = $("#labels").hidden = on || box; $("#toggles").hidden = on; }
  if (!on) return;
  groups.planes.visible = groups.regions.visible = groups.arrows.visible = groups.slicePlan.visible = groups.pour.visible = false;
  detachHandle();
  const m = latexMesh.material; m.transparent = true; m.opacity = 0.2; m.depthWrite = false; m.needsUpdate = true;
}
function insTab(L, p, r0, r1, hw) { // a rectangle off a corner pad, pointing away from the shell's middle
  const dx = p[0] - L.bc[0], dy = p[1] - L.bc[1], n = Math.hypot(dx, dy) || 1, nx = dx / n, ny = dy / n, px = -ny, py = nx;
  return [[p[0] + nx * r0 - px * hw, p[1] + ny * r0 - py * hw], [p[0] + nx * r1 - px * hw, p[1] + ny * r1 - py * hw],
    [p[0] + nx * r1 + px * hw, p[1] + ny * r1 + py * hw], [p[0] + nx * r0 + px * hw, p[1] + ny * r0 + py * hw]];
}
function insSolids(s, L, T) {
  const g = new THREE.Group();
  const e = T.frame;
  g.matrixAutoUpdate = false;
  g.matrix.makeBasis(e.ex, e.ey, e.ez);
  const mat = (c, o = 1) => new THREE.MeshStandardMaterial({ color: c, roughness: 0.6, transparent: o < 1, opacity: o, depthWrite: o >= 1, side: THREE.DoubleSide });
  const purple = mat("#9b7be0"), peg = mat("#b9a2f0");
  const prism = (ring, z0, z1, top = 1, material = purple, at = L.c) => {
    const sh = new THREE.Shape(ring.map(([x, y]) => new THREE.Vector2(x, y)));
    const geo = new THREE.ExtrudeGeometry(sh, { depth: z1 - z0, bevelEnabled: false, curveSegments: 1 });
    if (top !== 1) { const p = geo.attributes.position; for (let i = 0; i < p.count; i++) if (p.getZ(i) > (z1 - z0) - 1e-6) { p.setX(i, p.getX(i) * top); p.setY(i, p.getY(i) * top); } geo.computeVertexNormals(); }
    const m = new THREE.Mesh(geo, material); m.position.set(at[0], at[1], z0); return m;
  };
  const prismAt = (pts, z0, z1) => prism(pts, z0, z1, 1, purple, [0, 0]);
  // a prism whose far ring is its own outline (same number of points): the taper
  const loft = (ring, ringHi, z0, z1, material) => {
    const m = prism(ring, z0, z1, 1, material), p = m.geometry.attributes.position, h = z1 - z0;
    for (let i = 0; i < p.count; i++) {
      if (p.getZ(i) < h - 1e-6) continue;
      let k = 0, best = Infinity;
      ring.forEach(([x, y], j) => { const d = (x - p.getX(i)) ** 2 + (y - p.getY(i)) ** 2; if (d < best) { best = d; k = j; } });
      p.setX(i, ringHi[k][0]); p.setY(i, ringHi[k][1]);
    }
    m.geometry.computeVertexNormals();
    return m;
  };
  const rod = (r0, r1, z0, z1, at, material = peg) => {
    const m = new THREE.Mesh(new THREE.CylinderGeometry(r1, r0, z1 - z0, 32), material);
    m.rotation.x = Math.PI / 2; m.position.set(at[0], at[1], (z0 + z1) / 2); return m;
  };
  const bar = (a, b, w, z0, z1) => {
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
    const m = new THREE.Mesh(new THREE.BoxGeometry(len, w, z1 - z0), purple);
    m.position.set((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (z0 + z1) / 2); m.rotation.z = Math.atan2(b[1] - a[1], b[0] - a[0]); return m;
  };
  const z0 = L.z0, t = INS.arm_t;
  // the silicone: solid-looking blue round the core
  g.add(loft(insRing(s, 0), insRing(s, 0, L.outIn), z0, z0 + s.h, mat("#4f9be0", 0.55)));
  // holder: hub, core, arms, frame, pads, pegs
  g.add(prism(insGrown(s, INS.hub_lip), z0 - t, z0));
  g.add(loft(insRing(s, -s.wall), insRing(s, -s.wall, L.coreIn), z0 - 0.5, z0 + L.coreH, purple));
  const footLo = z0 + INS.lip - INS.fit - INS.squeeze, footHi = footLo + (INS.foot_r - INS.post_r) + 2;
  L.pegs.forEach((p, i) => {
    g.add(bar(L.c, p, INS.arm_w, z0 - t, z0), bar(p, L.pegs[(i + 1) % 4], INS.frame_w, z0 - t, z0));
    g.add(rod(INS.foot_r + 4, INS.foot_r + 4, z0 - t, z0, p, purple));
    // the bungee tab: two blocks either side of the groove, and the thin floor under it
    const padR = INS.foot_r + 4, mid = padR + INS.tab_len / 2 + 1, gw = INS.groove_w / 2;
    g.add(prismAt(insTab(L, p, padR - 2, mid - gw, INS.tab_w / 2), z0 - t, z0), prismAt(insTab(L, p, mid + gw, padR + INS.tab_len, INS.tab_w / 2), z0 - t, z0),
      prismAt(insTab(L, p, mid - gw, mid + gw, INS.tab_w / 2), z0 - t + 3, z0));
    g.add(rod(INS.post_r + INS.flare, INS.post_r, z0, z0 + INS.flare, p));
    g.add(rod(INS.post_r, INS.post_r, z0 - 0.5, footLo, p), rod(INS.post_r, INS.foot_r, footLo, footLo + INS.foot_r - INS.post_r, p), rod(INS.foot_r, INS.foot_r, footLo + INS.foot_r - INS.post_r, footHi, p));
  });
  // air holes, as dark dots on the hub
  const inner = Math.min(s.w, insD(s)) - 2 * s.wall, n = inner * L.taper >= 4 * INS.air_d + 8 ? INS.air_n : 1;
  const rho = n === 1 ? 0 : Math.min(inner * L.taper / 2 - INS.air_d - 3, inner * 0.25);
  for (let k = 0; k < n; k++) {
    const a = Math.PI / 2 + 2 * Math.PI * k / n;
    g.add(rod(INS.air_d / 2, INS.air_d / 2, z0 - t - 0.3, z0 + 0.3, [L.c[0] + rho * Math.cos(a), L.c[1] + rho * Math.sin(a)], mat("#1d1f22")));
  }
  // the shell, greyed: its outline and the face the holder sits on
  const { lo: [bx0, by0, bz0], hi: [bx1, by1, bz1] } = shellBox(T);
  const box = new THREE.BoxGeometry(bx1 - bx0, by1 - by0, bz1 - bz0);
  const edges = new THREE.LineSegments(new THREE.EdgesGeometry(box), new THREE.LineBasicMaterial({ color: "#8a9096", transparent: true, opacity: 0.6 }));
  edges.position.set((bx0 + bx1) / 2, (by0 + by1) / 2, (bz0 + bz1) / 2);
  const face = new THREE.Mesh(new THREE.PlaneGeometry(bx1 - bx0, by1 - by0), mat("#8a9096", 0.12));
  face.position.set((bx0 + bx1) / 2, (by0 + by1) / 2, bz0);
  edges.userData.ghost = face.userData.ghost = true;
  g.add(edges, face);
  g.updateMatrixWorld(true);
  groups.insert.add(g);
}
$("#insView").onclick = () => setInsView(!insViewOn());
$("#railIns").onclick = () => {
  if (S.insert?.on) { setInsView(!insViewOn()); return; }
  showTab("insert"); toast("Tick \"Use a silicone insert for this scan\" first, then Insert view shows it on its own.");
};
$("#insViewBack").onclick = () => setInsView(false);
// ------------------------------------------------------------ pulling the insert's handles
var insDrag = null; // var: drawInsert can run before this line does
// ------------------------------------------------------------ dragging the test slice
var sliceDrag = null;
function sliceHandleAt(e) {
  if (!groups.slicePlan.visible || S.step !== "cut") return false;
  setRay(e);
  return !!ray.intersectObjects(groups.slicePlan.children.filter((o) => o.userData.sliceHandle), false)[0];
}
function sliceDragStart(e) {
  const pl = (S.T.slicePlans || []).find(Boolean); if (!pl) return;
  mark(null);
  setRay(e);
  sliceDrag = { o: pl.at.clone(), n: pl.normal.clone(), from: (S.sliceAt == null ? pl.d - pl.d0 : S.sliceAt), t0: lineParam(pl.at, pl.normal) || 0 };
  orbit.enabled = false; canvas.setPointerCapture(e.pointerId); canvas.style.cursor = "grabbing";
}
let sliceFrame = null;
function sliceDragMove(e) {
  setRay(e);
  const t = lineParam(sliceDrag.o, sliceDrag.n); if (t == null) return;
  S.sliceAt = +(sliceDrag.from + t - sliceDrag.t0).toFixed(1);
  if (!sliceFrame) sliceFrame = requestAnimationFrame(() => { sliceFrame = null; drawSlicePlan(S.T); });
}
function sliceDragEnd(e) {
  sliceDrag = null;
  orbit.enabled = true; canvas.releasePointerCapture?.(e.pointerId); canvas.style.cursor = "";
  drawSlicePlan(S.T); autosaveSoon();
}
function insHandleAt(e) {
  if (!groups.insert.visible || S.step !== "cut") return null;
  setRay(e);
  const hit = ray.intersectObjects(groups.insert.children.filter((o) => o.userData.insHandle), false)[0];
  return hit ? hit.object.userData.insHandle : null;
}
// where along a line (through o, along u) the mouse ray passes closest
function lineParam(o, u) {
  const r = ray.ray, w0 = o.clone().sub(r.origin), b = u.dot(r.direction), d = u.dot(w0), e = r.direction.dot(w0), den = 1 - b * b;
  return Math.abs(den) < 1e-6 ? null : (b * e - d) / den;
}
function insDragStart(e, kind) {
  showTab("insert");
  const T = S.T, s = S.insert, L = insLayout(s, T);
  mark(null);
  const o = frameToWorld(T, L.c[0], L.c[1], kind === "h" ? L.z0 : L.z0 + s.h / 2);
  insDrag = { kind, o, ex: T.frame.ex.clone(), ey: T.frame.ey.clone(), ez: T.frame.ez.clone(), wasKeep: s.keep };
  if (kind === "move") {
    const p = new V3(), pl = new THREE.Plane().setFromNormalAndCoplanarPoint(T.frame.ez, frameToWorld(T, L.c[0], L.c[1], L.z0));
    setRay(e);
    insDrag.plane = pl;
    insDrag.grab = ray.ray.intersectPlane(pl, p) ? [p.dot(T.frame.ex) - L.c[0], p.dot(T.frame.ey) - L.c[1]] : [0, 0];
  }
  orbit.enabled = false; canvas.setPointerCapture(e.pointerId);
  canvas.style.cursor = "grabbing";
}
let insDragFrame = null;
function insDragMove(e) {
  const s = S.insert, D = insDrag, T = S.T;
  setRay(e);
  if (D.kind === "move") {
    const p = new V3(); if (!ray.ray.intersectPlane(D.plane, p)) return;
    const w = frameToWorld(T, p.dot(D.ex) - D.grab[0], p.dot(D.ey) - D.grab[1], 0);
    s.cx = +w.x.toFixed(1); s.cy = +w.y.toFixed(1);
  } else {
    const t = lineParam(D.o, D.kind === "w" ? D.ex : D.kind === "d" ? D.ey : D.ez); if (t == null) return;
    const minAcross = Math.ceil(2 * s.wall + 10);
    if (D.kind === "w") s.w = clamp(Math.round(2 * Math.abs(t)), minAcross, 500); // either side of the middle
    if (D.kind === "d") s.d = clamp(Math.round(2 * Math.abs(t)), minAcross, 500);
    if (D.kind === "h") s.h = clamp(Math.round(t), Math.ceil(s.wall + 10.5), Math.floor(T.boxHi[2] - T.boxLo[2]));
    s.keep = false;
  }
  if (!insDragFrame) insDragFrame = requestAnimationFrame(() => { insDragFrame = null; insFill(); drawInsert(S.T); });
}
function insDragEnd(e) {
  const D = insDrag; insDrag = null;
  orbit.enabled = true; canvas.releasePointerCapture?.(e.pointerId); canvas.style.cursor = "";
  if (D.kind === "move" && S.insert.keep) insKeepFitted();
  insChanged();
  if (D.wasKeep && !S.insert.keep) toast("Sizing it yourself now. Tick \"Match latex size\" or press Fit to go back.", true);
}
function insChanged() { insFill(); paintTabs(); if (S.T) drawInsert(S.T); autosaveSoon(); }
$("#insOn").onchange = () => {
  mark(null);
  S.insert.on = $("#insOn").checked;
  if (!S.insert.on && S.insView) setInsView(false);
  if (S.insert.on && S.T && S.insert.cx == null) {
    insCentreOnOpening(S.T);
    S.insert.keep = true;
    insKeepFitted();
  }
  insChanged();
};
$("#insKeep").onchange = () => {
  mark(null);
  S.insert.keep = $("#insKeep").checked;
  insKeepFitted();
  insChanged();
};
$$("#insShape button").forEach((b) => b.onclick = () => { mark(null); S.insert.shape = b.dataset.shape; insKeepFitted(); insChanged(); });
$$("[data-ins]").forEach((el) => el.addEventListener("change", () => {
  const bad = badNumber(el);
  if (bad) { toast(`${bad} Kept ${S.insert[el.dataset.ins]}.`); el.value = S.insert[el.dataset.ins]; el.classList.add("bad"); setTimeout(() => el.classList.remove("bad"), 2500); return; }
  mark(null);
  const k = el.dataset.ins;
  S.insert[k] = +el.value;
  if (k === "w" || k === "d" || k === "h") {
    if (S.insert.keep) toast("Sizing it yourself now. Tick \"Match latex size\" or press Fit to go back.", true);
    S.insert.keep = false;
  } else insKeepFitted();
  if (!insValid(S.insert)) toast(`A ${S.insert.wall} mm silicone wall needs the insert at least ${Math.ceil(2 * S.insert.wall + 10)} mm across. Make it bigger, make the wall thinner, or press Fit.`);
  insChanged();
}));
$("#insFit").onclick = () => {
  if (!S.T) return;
  mark(null);
  const before = `${S.insert.w}×${insD(S.insert)}×${S.insert.h}`;
  const r = insAutoFit(S.T);
  if (!r) { toast(insFitFailText()); return; }
  S.insert.keep = true;
  insChanged();
  toast(`Sized to the latex: ${S.insert.shape === "round" ? "Ø" + S.insert.w : S.insert.w + " × " + insD(S.insert)} × ${S.insert.h} mm (was ${before}).${r.least ? " " + insAutoFitText(r) : ""}`, true);
};
// Fit, and if the opening is too narrow for your least concrete with your
// wall, fit with the most concrete it does allow (your wall kept). Returns
// what it had to give up, or null if nothing fits at all.
function insAutoFit(T) {
  S.insertRelaxed = null;
  if (insFit(T)) return {};
  const most = Math.floor(S.insertFitFail?.thin ?? -1);
  if (most < INS.least_floor) return null;
  const want = S.insert.least;
  S.insert.least = most;
  const ok = insFit(T);
  S.insert.least = want;
  if (!ok) return null;
  S.insertRelaxed = { least: most, want };
  return S.insertRelaxed;
}
function insAutoFitText(r) {
  if (!r) return insFitFailText();
  if (!r.least) return "";
  return `The opening is too narrow for ${r.want} mm of concrete with ${S.insert.wall} mm walls. Fitted with the most it allows: about ${r.least} mm.`;
}
// refit if "Keep it sized to the latex" is ticked; says so only when it had to give something up
function insKeepFitted(quiet) {
  if (!S.insert.on || !S.insert.keep || !S.T) return;
  const r = insAutoFit(S.T), msg = insAutoFitText(r);
  if (msg && !quiet) toast(msg);
}
function insFitFailText() {
  const f = S.insertFitFail || {}, s = S.insert;
  const thin = Number.isFinite(f.thin) ? (f.thin < 0 ? "pokes through the latex" : `leaves only ${Math.max(0, Math.floor(f.thin))} mm of concrete`) : "does not fit";
  return `Even the smallest insert this shape can be with ${s.wall} mm walls (${f.w} mm across) ${thin}, and you want ${s.least} mm. ` +
    "The opening is usually the narrow part. Try a smaller least concrete or a thinner wall.";
}
$("#insPegFit").onclick = () => {
  if (!S.T || !S.insert.on) return;
  mark(null);
  const before = S.insert.peg_d, d = insFitPegs(S.T);
  insFill(); insChanged();
  if (d == null) toast("Even 10 mm pegs come too close to the latex at a corner: the latex runs too close to the box's corners there.");
  else toast(d === before ? `The ${d} mm pegs already fit.` : `Pegs sized to ${d} mm, the biggest that fit all four corners.`, true);
};
$("#insCentre").onclick = () => { if (S.T) { mark(null); insCentreOnOpening(S.T); insKeepFitted(); insChanged(); } };
const insSpec = () => {
  if (!S.insert.on || !S.T) return null;
  const L = insLayout(S.insert, S.T);
  return { shape: S.insert.shape, w: S.insert.w, d: insD(S.insert), h: S.insert.h, wall: S.insert.wall, round: S.insert.round, least: S.insert.least, taper: +S.insert.taper || 0, peg_d: Math.min(30, Math.max(10, +S.insert.peg_d || 20)), cup_wall: Math.min(5, Math.max(0.3, +S.insert.cup_wall || 0.56)), arm_w: INS.arm_w, frame_w: INS.frame_w, arm_t: INS.arm_t, cx: L.c[0], cy: L.c[1], spots: null };
};
// the insert can't go through the latex: say so, and show it, instead of building
function insPokes() {
  const c = S.insert?.on && S.insertCheck;
  if (!c || !(c.thin < 0)) return false;
  toast(`The silicone insert pokes through the latex by ${(-c.thin).toFixed(0)} mm, so the concrete would have a hole. Press Fit to the latex, make it smaller, or turn the insert off, then build.`);
  showTab("insert");
  return true;
}
$("#insOnly").onclick = () => {
  if (!S.T || !S.insert.on) return;
  if (insPokes()) return;
  if (!insValid(S.insert)) { toast("The insert's wall leaves no room for the core."); return; }
  const T = S.T;
  withBusy("Making the holder and cup", async () => {
    const r = await api("/api/insert", { insert: insSpec(), cuts: engineCuts(T), frame: [T.frame.ex.toArray(), T.frame.ey.toArray()], settings: S.settings, two_piece: twoSpec(), seam_cards: flapSpecs() || [] });
    const i = r.insert;
    toast(`Saved holder.3mf (${i.holder_mm.slice(0, 2).join(" × ")} mm) and insert_cup.3mf in the scan's folder. Mix about ${i.silicone_l} L of silicone.${i.fits_plate ? "" : " The holder is bigger than your plate."}`, true);
  }, true);
};

// for testing
window.__ms = { sliceShell, suggestMore, sliceCtx, showTab, splitPartOf, SPLIT, splitApart: () => splitApart, setDrawMode, tri: () => latexTri, bins: () => latexBins, verts: () => latexPos(), opts, renderCuts, SEAM, drawSlicePlan, sliceDragStart, curTab, sizerAt, drawSizer, sizerOn, baseH, setBaseH, latexDistance, INS, S, insCentre: (T) => insCentreOnOpening(T), insFit, insAutoFit, insHandleAt, setInsView, insViewOn, insThinnest, insLayout, drawInsert, insSpec, loadRecent, frameGroup, slicePlans, startBuild, pickAt, pieceSpec, refresh, compute, splitPieces, splitNormal, pickAllPieces, mirrorCuts, mirrorPlane, applyLayout, layoutNow, labels: () => labels, renderCuts, camera, groups, removeCut, deleteSegs, deleteCuts, mergePieces, optimize, undo, redo, setMode, selectSeg, selectPiece, selectCut, H, meshes, handle, gizmoT, gizmoR, onHandleMove };

// ------------------------------------------------------------ tooltips and panels
// Press a ? to read what it explains; it stays until you press elsewhere. A button with a title shows that when you point at it.
(() => {
  const tip = document.createElement("div"); tip.className = "tip"; tip.setAttribute("role", "tooltip"); document.body.appendChild(tip);
  let timer = 0, cur = null, pinned = false;
  const hide = () => { pinned = false; clearTimeout(timer); timer = 0; cur = null; tip.classList.remove("show"); };
  const place = (el) => {
    const r = el.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight;
    const x = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), innerWidth - w - 8);
    let y = r.bottom + 8; if (y + h > innerHeight - 8) y = r.top - h - 8;
    tip.style.left = x + "px"; tip.style.top = Math.max(8, y) + "px";
  };
  const show = (el) => { const t = el.dataset.tip; if (!t || !el.isConnected) return; tip.textContent = t; tip.classList.add("show"); place(el); };
  const target = (e) => {
    const el = e.target.closest?.("[title], [data-tip]");
    if (el && el.hasAttribute("title")) { el.dataset.tip = el.getAttribute("title"); el.removeAttribute("title"); }
    return el && el.dataset.tip && !el.dataset.tname ? el : null; // the tool rail has tips of its own
  };
  document.addEventListener("pointerover", (e) => {
    const el = target(e); if (el === cur || pinned) return; hide(); if (!el) return;
    cur = el; timer = setTimeout(() => show(el), el.classList.contains("help") ? 120 : 600);
  });
  document.addEventListener("pointerdown", (e) => { if (!e.target.closest?.(".help")) hide(); }, true);
  document.addEventListener("keydown", hide, true);
  document.addEventListener("scroll", hide, { passive: true, capture: true });
  document.addEventListener("wheel", hide, { passive: true, capture: true });
  document.addEventListener("focusin", (e) => { if (e.target.classList?.contains("help")) { hide(); cur = e.target; } });
  document.addEventListener("focusout", (e) => { if (e.target === cur && !pinned) hide(); });
  // a ? in a panel header shows its help instead of opening or closing the panel
  document.addEventListener("click", (e) => { const h = e.target.closest?.(".help"); if (h) { e.preventDefault(); e.stopPropagation(); const shut = pinned && cur === h; hide(); if (!shut) { cur = h; show(h); pinned = true; } } }, true);
  document.addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && e.target.classList?.contains("help")) { e.preventDefault(); e.stopPropagation(); e.target.click(); } }, true);
})();
// panels stay open or closed the way you left them
(() => {
  let st = {}; try { st = JSON.parse(localStorage.getItem("gs.panels") || "{}") || {}; } catch (e) { st = {}; }
  $$("details.group").forEach((d) => {
    const key = d.dataset.pnl || d.querySelector("summary span")?.textContent.trim(); if (!key) return;
    if (key in st) d.open = !!st[key];
    d.addEventListener("toggle", () => {
      if (d.open && d.dataset.in === "scan") $$('details.group[data-in="scan"]').forEach((o) => { if (o !== d && o.open) o.open = false; });
      st[key] = d.open; try { localStorage.setItem("gs.panels", JSON.stringify(st)); } catch (e) { /* not kept */ }
    });
  });
  const open = $$('details.group[data-in="scan"]').filter((d) => d.open);
  open.slice(1).forEach((d) => { d.open = false; });
})();

// Units shown: everything inside stays in mm. Inputs that hold a length show
// it in the chosen unit (and hand back mm to the code), and any "12 mm" in
// the page's text is shown as cm or inches. "Scan was saved in" is separate:
// that's about the file.
(() => {
  const F = LEN;
  let U = "mm";
  try { U = localStorage.getItem("gs.units") || "mm"; } catch (e) { /* default */ }
  if (!F[U]) U = "mm";
  const desc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value");
  const conv = (s) => convText(s, U);

  // inputs that hold a length
  const SEL = '#sizeX, #sizeY, #sizeZ, #spoutD, #spoutH, #trimMm, #insW, #insD, #insH, #insWall, #insRound, #insLeast, #insTaper, #insPeg, #insCupWall, #insArmW, #insFrameW, #insArmT, input[type=number][id$="_mm"]';
  const shown = (mm) => String(+(mm / F[U]).toFixed(U === "in" ? 3 : 2));
  function wrap(el) {
    if (el._mm) return;
    el._mm = { min: el.getAttribute("min"), max: el.getAttribute("max"), step: el.getAttribute("step") };
    const raw = desc.get.call(el); // in mm until now
    Object.defineProperty(el, "value", {
      configurable: true,
      get() {
        const raw = desc.get.call(this);
        if (U === "mm" || raw === "") return raw;
        if (this._mmLast && raw === this._mmLast.shown) return this._mmLast.mm; // no drift from rounding
        const n = parseFloat(raw);
        return isFinite(n) ? String(+(n * F[U]).toFixed(4)) : raw;
      },
      set(v) {
        const n = parseFloat(v);
        if (U === "mm" || v === "" || v == null || !isFinite(n)) { this._mmLast = null; desc.set.call(this, v); return; }
        const s = shown(n);
        this._mmLast = { mm: String(v), shown: s };
        desc.set.call(this, s);
      },
    });
    if (raw !== "") el.value = raw;
    attrs(el);
  }
  function attrs(el) {
    for (const a of ["min", "max"]) {
      const o = el._mm[a];
      if (o == null) continue;
      el.setAttribute(a, U === "mm" ? o : shown(+o));
    }
    if (el._mm.step != null) el.setAttribute("step", U === "mm" ? el._mm.step : "any");
  }

  // text: remember each text node's mm wording, show it converted
  const orig = new WeakMap();
  const skip = (n) => { const p = n.parentElement; return !p || p.closest("script, style, textarea, [data-raw], .seg[aria-label='Scan units']"); };
  function doNode(n) {
    if (skip(n)) return;
    let o = orig.get(n);
    if (o == null || (n.data !== o.out)) { o = { src: n.data, out: null }; orig.set(n, o); }
    const out = conv(o.src);
    o.out = out;
    if (n.data !== out) n.data = out;
  }
  function walk(root) {
    if (root.nodeType === 1) { if (root.matches(SEL)) wrap(root); root.querySelectorAll(SEL).forEach(wrap); }
    if (root.nodeType === 3) { if (/mm/.test(root.data) || orig.has(root)) doNode(root); return; }
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) if (/mm/.test(n.data) || orig.has(n)) doNode(n);
  }
  const mo = new MutationObserver((recs) => {
    mo.disconnect();
    for (const r of recs) {
      if (r.type === "characterData") walk(r.target);
      else r.addedNodes.forEach((n) => walk(n));
    }
    watch();
  });
  const watch = () => mo.observe(document.body, { childList: true, subtree: true, characterData: true });

  function apply() {
    $$(SEL).forEach(wrap);
    mo.disconnect();
    walk(document.body);
    watch();
    $$("[data-size]").forEach((el) => { el.textContent = sizeText(el.dataset.size.split(",").map(Number), U); });
    $$("[data-units]").forEach((b) => { b.classList.toggle("on", b.dataset.units === U); b.setAttribute("aria-pressed", b.dataset.units === U); });
  }
  $$("[data-units]").forEach((b) => b.onclick = () => {
    const vals = new Map();
    $$(SEL).forEach((el) => vals.set(el, el.value)); // mm, read with the old unit
    U = b.dataset.units;
    try { localStorage.setItem("gs.units", U); } catch (e) { /* not kept */ }
    vals.forEach((v, el) => { el.value = v; attrs(el); });
    apply();
  });
  window.__units = { get: () => U, conv };
  apply();
})();

// ------------------------------------------------------------ 0.14: scene list, axes, menus, tool rail, more keys
// What the eye buttons in the scene list have hidden. Kept per name, so it
// survives a rebuild of the same parts, and re-applied every frame because
// other code turns groups back on as you work.
// var, not const: the render loop and go() run before this part of the file does
var HID = new Set();
var OL = { open: new Set(["shell", "split", "insert", "cut-scan", "cut-guides"]), closed: new Set(), sel: null };
function applyHidden() {
  if (!HID) return;
  skinVis(); boxVis(); twoVis(); handVis(); marksVis(); spareVis();
  if (HID.has("latex") && S.step === "cut") groups.latex.visible = false;
  for (const g of [groups.pieces, groups.slices]) g.children.forEach((m) => { m.visible = !HID.has(m.userData.name) && !boxHides(m.userData) && !twoHides(m.userData); });
  groups.plates.children.forEach((pl) => pl.children.forEach((m) => { if (m.userData.name) m.visible = !HID.has(m.userData.name); }));
}
// the cut step's rows stand for the Show menu's switches, so the two always agree
const CUT_ROWS = [
  { id: "latex", name: "Latex scan", kind: "scan" },
  { id: "tSkin", name: "Planned skin", kind: "scan", box: true },
  { id: "tPlanes", name: "Cut planes", kind: "cut", box: true },
  { id: "tPieces", name: "Piece colors", kind: "piece", box: true },
  { id: "tPour", name: "Pour collar", kind: "pour", box: true },
  { id: "tSlices", name: "Test slices", kind: "test", box: true },
  { id: "tSeam", name: "Seam cards", kind: "seam", box: true },
  { id: "tTwo", name: "Skin in pieces", kind: "seam", box: true },
  { id: "tHand", name: "Hand-laid mother mold", kind: "seam", box: true },
  { id: "tBox", name: "Mold box", kind: "holder", box: true },
  { id: "tMarks", name: "Mold findings", kind: "cut", box: true },
];
const OL_ICON = {
  folder: '<path d="M3 6h6l2 2h10v11H3z"/>',
  scan: '<path d="M12 3c-3 0-5 3-5 6 0 2 1 3 1 5-2 1-4 3-4 7h16c0-4-2-6-4-7 0-2 1-3 1-5 0-3-2-6-5-6z"/>',
  piece: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M12 12l8-4.5M12 12v9M12 12L4 7.5"/>',
  cut: '<path d="M4 20L20 4"/><path d="M4 14l6 6M14 4l6 6"/>',
  pour: '<path d="M6 4h12l-2 16H8z"/>',
  test: '<path d="M4 8h16M4 12h16M4 16h16"/>',
  seam: '<rect x="5" y="3" width="14" height="18" rx="1"/>',
  holder: '<path d="M4 8h16v11H4z"/><path d="M8 8V5h8v3"/>',
};
const EYE = '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>';
const EYE_OFF = '<path d="M3 3l18 18"/><path d="M10.6 6.1A10 10 0 0 1 12 6c6 0 10 6 10 6a17 17 0 0 1-3 3.6M6.6 6.6C3.8 8.4 2 12 2 12s4 7 10 7a9 9 0 0 0 4-1"/>';
const svgI = (body, cls = "") => `<svg class="${cls}" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;

// the built parts, in folders: the mold shell (a piece split to fit the printer
// gets a folder of its own inside it), the insert, the seam cards, the test slices
function builtTree() {
  const parts = groups.pieces.children.map((m) => m.userData), tests = groups.slices.children.map((m) => m.userData);
  const leaf = (u, kind) => ({ id: u.name, name: u.label || u.name, kind });
  const shell = [], splits = new Map();
  for (const u of parts.filter((u) => u.kind === "piece")) {
    const m = /^(SHELL_\d+)([A-Z])$/.exec(u.name);
    if (!m) { shell.push(leaf(u, "piece")); continue; }
    if (!splits.has(m[1])) splits.set(m[1], []);
    splits.get(m[1]).push(leaf(u, "piece"));
  }
  for (const [base, kids] of splits) shell.push({ id: "split-" + base, name: `${base.replace("SHELL_", "Shell ")} · split to fit`, folder: true, kids });
  shell.sort((a, b) => (a.id.replace("split-", "") > b.id.replace("split-", "") ? 1 : -1));
  const tree = [];
  if (shell.length) tree.push({ id: "shell", name: "Mold Shell", folder: true, kids: shell });
  const ins = parts.filter((u) => ["holder", "cup", "insert", "pour"].includes(u.kind)).map((u) => leaf(u, u.kind === "holder" || u.kind === "cup" ? "holder" : "pour"));
  if (ins.length) tree.push({ id: "insert", name: "Silicone insert", folder: true, kids: ins });
  const seams = parts.filter((u) => u.kind === "seam").map((u) => leaf(u, "seam"));
  const two = parts.filter((u) => TWO_LOOK[u.kind]);
  if (two.length) tree.push({ id: "twoparts", name: "Skin in pieces", folder: true, kids: two.map((u) => leaf(u, u.kind === "half" ? "pour" : "seam")) });
  if (seams.length) tree.push({ id: "seams", name: "Seam cards", folder: true, kids: seams });
  const box = parts.filter((u) => ["box", "bed", "vent", "filler", "dam"].includes(u.kind)), rub = parts.filter((u) => u.kind === "rubber"), plaster = parts.filter((u) => u.kind === "plaster");
  if (box.length) tree.push({ id: "moldbox", name: "Mold box", folder: true, kids: box.map((u) => leaf(u, "holder")) });
  if (plaster.length) tree.push({ id: "plaster", name: "Plaster pieces", folder: true, kids: plaster.map((u) => leaf(u, "pour")) });
  if (rub.length) tree.push({ id: "rubber", name: "Rubber", folder: true, kids: rub.map((u) => leaf(u, "pour")) });
  if (tests.length) tree.push({ id: "tests", name: "Test slices", folder: true, kids: tests.map((u) => leaf(u, "test")) });
  return tree;
}
function cutTree() {
  const rows = CUT_ROWS.filter((r) => (r.id !== "tSeam" || SEAM.cards.length) && (r.id !== "tBox" || BOX.r?.previews) && (r.id !== "tTwo" || TWO.r?.previews) && (r.id !== "tHand" || HAND.r?.previews) && (r.id !== "tMarks" || ADV.r?.places) && r.id !== "tSkin").map((r) => ({ ...r })), sk = outMesh !== latexMesh ? [CUT_ROWS.find((r) => r.id === "tSkin")] : [];
  return [
    { id: "cut-scan", name: "Scan", folder: true, kids: [{ ...rows[0], name: S.scan?.file || S.scan?.name || "Latex scan" }, ...sk] },
    { id: "cut-guides", name: "Guides", folder: true, kids: rows.slice(1) },
  ];
}
const leaves = (n) => (n.folder ? n.kids.flatMap(leaves) : [n]);
const isShown = (n) => (n.box ? $("#" + n.id).checked : !HID.has(n.id));
function setShown(n, on) {
  if (n.box) { const b = $("#" + n.id); if (b.checked !== on) { b.checked = on; b.dispatchEvent(new Event("change", { bubbles: true })); } return; }
  if (on) HID.delete(n.id); else HID.add(n.id);
  if (n.id === "latex" && on) groups.latex.visible = S.step === "cut";
}
let olTree = [];
function renderOutliner() {
  if (!OL_READY) return;
  const box = $("#olTree"); if (!box) return;
  olTree = S.step === "done" ? builtTree() : S.step === "cut" ? cutTree() : [];
  const rows = [];
  const walk = (n, depth) => {
    const L = leaves(n), on = L.filter(isShown).length, all = on === L.length;
    const open = n.folder && !OL.closed.has(n.id);
    rows.push(`<div class="ol-row${OL.sel === n.id ? " sel" : ""}${on ? "" : " off"}" role="treeitem" aria-level="${depth + 1}" ${n.folder ? `aria-expanded="${open}"` : ""} aria-selected="${OL.sel === n.id}" data-id="${n.id}" style="--d:${depth}" tabindex="-1">` +
      (n.folder ? `<button type="button" class="ol-fold" data-fold="${n.id}" aria-label="${open ? "Collapse" : "Expand"}">${svgI('<path d="M9 6l6 6-6 6"/>', open ? "rot" : "")}</button>` : `<span class="ol-fold"></span>`) +
      svgI(OL_ICON[n.folder ? "folder" : n.kind] || OL_ICON.piece, "ol-ic k-" + (n.folder ? "folder" : n.kind)) +
      `<span class="ol-name"></span>` +
      `<span class="ol-meta">${n.folder && !all ? `${on} of ${L.length}` : n.folder ? L.length : ""}</span>` +
      `<button type="button" class="ol-eye${on && !all ? " part" : ""}" data-eye="${n.id}" aria-pressed="${on > 0}" aria-label="${on ? "Hide" : "Show"}">${svgI(on ? EYE : EYE_OFF)}</button></div>`);
    if (open) n.kids.forEach((k) => walk(k, depth + 1));
  };
  olTree.forEach((n) => walk(n, 0));
  box.innerHTML = rows.join("");
  // names come from files, so they go in as text
  const byId = new Map(); const index = (n) => { byId.set(n.id, n); if (n.folder) n.kids.forEach(index); }; olTree.forEach(index);
  box.querySelectorAll(".ol-row").forEach((r) => {
    const n = byId.get(r.dataset.id); r.querySelector(".ol-name").textContent = n.name;
    r.querySelector(".ol-eye").title = (isShown(n) || (n.folder && leaves(n).some(isShown)) ? "Hide " : "Show ") + n.name + (n.folder ? " and everything in it" : "");
  });
  renderOutliner.byId = byId;
}
function olToggle(id) {
  const n = renderOutliner.byId?.get(id); if (!n) return;
  const L = leaves(n), any = L.some(isShown);
  L.forEach((l) => setShown(l, !any));
  renderOutliner();
}
// open on a computer, folded where there is little height, and then the way it was left
(() => {
  const b = $("#olHead"), set = (open) => { b.setAttribute("aria-expanded", String(open)); $("#outliner").classList.toggle("shut", !open); };
  let was = null; try { was = localStorage.getItem("gs.scene"); } catch (e) { /* default */ }
  set(was ? was === "open" : innerWidth > 760 && innerHeight > 700);
  b.onclick = () => { const open = b.getAttribute("aria-expanded") !== "true"; set(open); try { localStorage.setItem("gs.scene", open ? "open" : "shut"); } catch (e) { /* not kept */ } };
})();
$("#olTree").addEventListener("click", (e) => {
  const eye = e.target.closest("[data-eye]"), fold = e.target.closest("[data-fold]"), row = e.target.closest(".ol-row");
  if (eye) { olToggle(eye.dataset.eye); return; }
  if (fold) { const id = fold.dataset.fold; if (OL.closed.has(id)) OL.closed.delete(id); else OL.closed.add(id); renderOutliner(); return; }
  if (row) { OL.sel = OL.sel === row.dataset.id ? null : row.dataset.id; renderOutliner(); }
});
$("#olTree").addEventListener("dblclick", (e) => { const row = e.target.closest(".ol-row"); if (row && !e.target.closest("button")) olToggle(row.dataset.id); });
$$(".show-list input").forEach((b) => b.addEventListener("change", () => { if (S.step === "cut") renderOutliner(); }));
function showAll() { HID.clear(); CUT_ROWS.filter((r) => r.box).forEach((r) => setShown(r, true)); if (S.step === "cut") groups.latex.visible = !insViewOn(); renderOutliner(); }
function hideSelected() {
  if (!OL.sel) { toast("Click a row in the Scene list first, then press H to hide it. Alt+H shows everything again.", true); return; }
  const n = renderOutliner.byId?.get(OL.sel); if (!n) return;
  leaves(n).forEach((l) => setShown(l, false)); renderOutliner();
}

// the little X / Y / Z axes in the corner turn with the view
var AX = [["X", new V3(1, 0, 0), "#e5674a", "#1a0b08"], ["Y", new V3(0, 1, 0), "#7cb342", "#0d1a05"], ["Z", new V3(0, 0, 1), "#4f86f7", "#0b1220"]];
var axesKey = "";
function drawAxes() {
  if (!AX) return;
  const g = $("#axesG"); if (!g || $("#axes").hidden) return;
  const q = camera.quaternion.clone().invert();
  const pts = AX.map(([n, v, c, ink]) => { const p = v.clone().applyQuaternion(q); return { n, c, ink, x: p.x * 26, y: -p.y * 26, z: p.z }; });
  const key = pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(";");
  if (key === axesKey) return; axesKey = key;
  pts.sort((a, b) => a.z - b.z); // far ones first
  g.innerHTML = '<circle cx="0" cy="0" r="3" fill="#4a5157"/>' + pts.map((p) =>
    `<line x1="0" y1="0" x2="${p.x}" y2="${p.y}" stroke="${p.c}" stroke-width="2" opacity="${p.z < -0.2 ? 0.45 : 1}"/>` +
    `<circle cx="${p.x}" cy="${p.y}" r="8" fill="${p.c}" opacity="${p.z < -0.2 ? 0.55 : 1}"/>` +
    `<text x="${p.x}" y="${p.y + 3.5}" text-anchor="middle" font-size="10" font-weight="600" fill="${p.ink}">${p.n}</text>`).join("");
}
// click an axis ball to look down it
$("#axes").addEventListener("click", (e) => {
  const r = $("#axes").getBoundingClientRect(), x = e.clientX - r.left - r.width / 2, y = e.clientY - r.top - r.height / 2;
  const q = camera.quaternion.clone().invert();
  const hit = AX.map(([n, v]) => { const p = v.clone().applyQuaternion(q); return { n, d: Math.hypot(p.x * 26 - x, -p.y * 26 - y) }; }).sort((a, b) => a.d - b.d)[0];
  if (hit && hit.d < 12) viewFrom({ X: "side", Y: "front", Z: "top" }[hit.n]);
});

// menus along the top
function topMenu(id, items) {
  const b = $("#" + id);
  b.onclick = (e) => {
    e.stopPropagation();
    if (!$("#ctx").hidden && $("#ctx").dataset.menu === id) { closeMenu(); return; }
    const r = b.getBoundingClientRect(); openMenu(r.left, r.bottom + 2, items().filter((it, i, a) => it !== "-" || (i && a[i - 1] !== "-")));
    $("#ctx").classList.add("file-menu"); $("#ctx").dataset.menu = id;
  };
}
const inCut = () => S.step === "cut" && !!S.T;
topMenu("editMenu", () => [
  { label: "Undo", key: "Ctrl+Z", disabled: !H.undo.length, act: undo },
  { label: "Redo", key: "Ctrl+Y", disabled: !H.redo.length, act: redo },
  "-",
  { label: "Select all pieces", key: "Ctrl+A", disabled: !inCut(), act: pickAllPieces },
  { label: "Clear selection", key: "Esc", disabled: !inCut(), act: clearPicks },
  { label: "Join selected pieces", key: "M", disabled: !inCut() || S.selPieces.size < 2, act: () => mergePieces([...S.selPieces]) },
  "-",
  { label: "Add a cut", key: "C", disabled: !inCut(), act: railCut },
  { label: "Save this layout", key: "Ctrl+S", disabled: !inCut(), act: saveLayout },
  { label: "Build shell", key: "Ctrl+B", disabled: !inCut() || $("#build").disabled, act: () => startBuild(false) },
]);
topMenu("viewMenu", () => [
  { label: "Front", key: "Numpad 1", disabled: S.step === "load", act: () => viewFrom("front") },
  { label: "Side", key: "Numpad 3", disabled: S.step === "load", act: () => viewFrom("side") },
  { label: "Top", key: "Numpad 7", disabled: S.step === "load", act: () => viewFrom("top") },
  { label: "Bottom", key: "Ctrl+Numpad 7", disabled: S.step === "load", act: () => viewFrom("bottom") },
  { label: "Fit", key: "F", disabled: S.step === "load", act: () => viewFrom("fit") },
  "-",
  { label: ($("#tOver").checked ? "Hide" : "Show") + " overhangs in red", key: "X", disabled: S.step !== "cut", act: () => flip("tOver") },
  { label: ($("#tSlices").checked ? "Hide" : "Show") + " test slices", key: "T", disabled: S.step !== "cut", act: () => flip("tSlices") },
  { label: (document.body.classList.contains("no-panel") ? "Show" : "Hide") + " the side panel", key: "N", act: togglePanel },
  "-",
  { label: "Hide selected row", key: "H", disabled: !OL.sel, act: hideSelected },
  { label: "Show everything", key: "Alt+H", act: showAll },
]);
topMenu("helpMenu", () => [
  { label: "Keyboard shortcuts", key: "?", act: () => { $("#keys").hidden = false; } },
  { label: `GnomeShell ${APP_VERSION}`, disabled: true, act: () => {} },
]);

// the tool rail
function railCut() { if (!inCut()) return; showTab("cuts"); $("#addCut").click(); }
$("#railCut").onclick = railCut;
$("#railOpt").onclick = () => { if (S.active == null) { toast("Click a cut first, then optimize it.", true); return; } optimize(S.active, ["az", "tilt", "pos"]); };
$("#railJoin").onclick = () => { if (S.selPieces.size < 2) { toast("Shift-click two or more pieces first, then join them.", true); return; } mergePieces([...S.selPieces]); };
$("#railScale").onclick = () => showTab("scan");
$("#railRot").onclick = (e) => $(e.shiftKey ? '[data-rot="z,15"]' : '[data-rot="z,90"]').click();
function flip(id) { const b = $("#" + id); b.checked = !b.checked; b.dispatchEvent(new Event("change", { bubbles: true })); }
function togglePanel() {
  const off = document.body.classList.toggle("no-panel");
  $("#panelBtn").setAttribute("aria-pressed", String(!off));
  dispatchEvent(new Event("resize"));
}
$("#panelBtn").onclick = togglePanel;
$("#sbRight").textContent = `GnomeShell ${APP_VERSION}`;

// more keys, in every step
addEventListener("keydown", (e) => {
  if (e.target.matches("input[type=number], input[type=text], select, textarea") || !$("#busy").hidden) return;
  const k = e.key.toLowerCase(), mod = e.ctrlKey || e.metaKey;
  if (mod && k === "s") { e.preventDefault(); if (inCut()) saveLayout(); return; }
  if (mod && k === "b") { e.preventDefault(); if (inCut() && !$("#build").disabled) startBuild(false); return; }
  if (mod) return;
  if (e.altKey && k === "h") { e.preventDefault(); showAll(); return; }
  if (e.altKey || S.step === "load") return;
  if (k === "h") { e.preventDefault(); hideSelected(); return; }
  if (k === "n") { e.preventDefault(); togglePanel(); return; }
  if (S.step !== "cut" || insViewOn()) return;
  if (k === "x") { e.preventDefault(); flip("tOver"); return; }
  if (k === "t") { e.preventDefault(); flip("tSlices"); return; }
  if (k === "k") { e.preventDefault(); keepToggle(); }
});

// the tool rail's tips: name, key and a line on what it does, beside the button
(() => {
  const t = document.createElement("div"); t.className = "rtip"; t.setAttribute("role", "tooltip"); document.body.appendChild(t);
  let timer = 0;
  const hide = () => { clearTimeout(timer); t.classList.remove("show"); };
  const show = (b) => {
    t.innerHTML = '<div class="rtip-top"><span class="rtip-name"></span><kbd></kbd></div><div class="rtip-desc"></div>';
    t.querySelector(".rtip-name").textContent = b.dataset.tname; t.querySelector("kbd").textContent = b.dataset.tkey; t.querySelector(".rtip-desc").textContent = b.dataset.tip || "";
    const r = b.getBoundingClientRect(); t.style.left = r.right + 10 + "px"; t.style.top = Math.max(8, r.top + r.height / 2 - t.offsetHeight / 2) + "px";
    t.classList.add("show");
  };
  $$("#rail [data-tname]").forEach((b) => {
    b.addEventListener("pointerenter", () => { clearTimeout(timer); timer = setTimeout(() => show(b), t.classList.contains("show") ? 0 : 350); });
    b.addEventListener("pointerleave", hide);
    b.addEventListener("focus", () => show(b)); b.addEventListener("blur", hide);
    b.addEventListener("click", hide);
  });
})();
var OL_READY = true;
renderOutliner();
