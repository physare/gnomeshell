// The build sheet's page. The engine puts the sheet in window.SHEET; this lays
// it out, in the units GnomeShell shows.
import { LEN, convText, kgText, lText, sizeText } from "./units.js";

const $ = (s) => document.querySelector(s);
const Q = new URLSearchParams(location.search);
let D = window.SHEET, pics = Q.get("pics") !== "0", shown = 0;
const U = LEN[Q.get("units")] ? Q.get("units") : "mm";
const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;" })[c]);
const txt = (t) => esc(convText(t, U)).replace(/\{(kg|l):([\d.]+)\}/g, (m, u, v) => (u === "kg" ? kgText : lText)(+v, U === "in").replace(" ", "\u00a0"));
const star = (r) => (r.mark ? "*" : "");
const NONE = '<span class="none">Not published<i></i></span>';
const val = (r) => (r.v == null ? NONE : r.dims ? sizeText(r.dims, U) : txt(r.v) + star(r));
const rows = (list, cls) => `<dl class="${cls}">${list.map((r) => `<div><dt>${txt(r.k)}</dt><dd>${val(r)}${r.sub ? `<small>${esc(r.sub)}</small>` : ""}</dd></div>`).join("")}</dl>`;
const when = (t, opt) => { const d = t ? new Date(t) : new Date(); return isNaN(d) ? "" : d.toLocaleString("en-US", { month: "short", day: "numeric", year: "numeric", ...opt }); };
const sq = '<span class="sq"></span>';

function amount(q) {
  return q.amount.map((a) => (a.v == null ? (a.k ? `<span class="none">${esc(a.k)}: not published<i></i></span>` : NONE)
    : `<div>${a.k ? `<small>${esc(a.k)}:</small> ` : ""}${txt(a.v)}${star(q)}</div>`)).join("");
}
function partsHTML(p) {
  const st = p.standing, none = p.by_hand || p.none;
  return (st?.text ? `<p class="warn">${txt(st.text)}${st.state === "old" ? " Build them again before you print." : ""}</p>` : "")
    + (none ? `<p>${esc(none)}</p>` : "")
    + (p.list.length ? `<ul class="parts">${p.list.map((n) => `<li>${sq}${esc(n)}</li>`).join("")}</ul>
      <p class="sub">${esc(p.file)}, ${p.plates} ${p.plates === 1 ? "plate" : "plates"}, built ${esc(when(p.built_at, { hour: "numeric", minute: "2-digit" }))}</p>` : "")
    + (p.notes || []).map((n) => `<p class="sub">${esc(n)}</p>`).join("")
    + (p.extra.length ? `<ul class="parts sub">${p.extra.map((n) => `<li>${sq}${esc(n)}</li>`).join("")}</ul>` : "");
}
const figure = (title, src, alt, cls) => `<section class="figure ${cls}"><h2>${esc(title)}</h2><img src="${src}" alt="${esc(alt)}"></section>`;
function render(k) {
  const s = D.sheets[k], r = s.record;
  document.title = `${s.name} - build sheet - ${s.method.name.toLowerCase()}`;
  const page = `
    <div class="kicker"><span>Build sheet</span><span>${esc(when())}</span></div>
    <div class="head${pics && D.picture ? "" : " bare"}">${pics && D.picture ? `<img class="pic" src="${D.picture}" alt="Picture of the model">` : ""}
      <div><h1 class="${s.name.length > 42 ? "long" : ""}">${esc(s.name)}</h1>${rows(s.facts, "facts")}</div></div>
    <section><h2>Materials</h2><table><thead><tr><th>Item</th><th>Product</th><th>Amount</th><th>Note</th></tr></thead><tbody>
      ${s.materials.map((q) => `<tr><td>${esc(q.what)}</td><td class="prod">${q.product ? esc(q.product) : '<span class="none"><i></i></span>'}</td><td class="amt"${q.note ? "" : ' colspan="2"'}>${amount(q)}</td>${q.note ? `<td>${txt(q.note)}</td>` : ""}</tr>`).join("")}
    </tbody></table></section>
    <div class="cols"><div id="left">
      <section><h2>Order of work</h2><ol class="steps">${s.steps.map((q, i) => `<li>${sq}<span class="num">${i + 1}</span><div>${txt(q.text)}${q.boxes ? `<div class="track">${Array.from({ length: q.boxes }, (_, n) => `<span>${n + 1}</span>`).join("")}</div>` : ""}</div></li>`).join("")}</ol></section>
    </div><div id="right">
      <section><h2>Thickness and times</h2>${rows(s.times, "kv")}</section>
      <section><h2>Sealing and release</h2>${rows(s.release, "kv text")}</section>
      <section class="move"><h2>${esc(s.parts.title)}</h2>${partsHTML(s.parts)}</section>
      <section class="move"><h2>Risks</h2><ul class="risks">${s.risks.map((q) => `<li class="${q.stop ? "stop" : ""}">${txt(q.text)}${star(q)}</li>`).join("")}</ul></section>
    </div></div>
    ${pics && D.pieces_picture && (D.pieces_mother || null) === (s.mother?.id || null) ? figure("Mold pieces", D.pieces_picture, "The pieces of this mold, pulled apart, with a key to the material colors", "pieces") : ""}
    ${pics && D.compare ? figure("Methods compared", D.compare.data, "The pieces of the two compared molds, side by side", "compare") : ""}
    ${pics && D.photo ? figure(`Photo from a result recorded ${when(D.photo.date)}`, D.photo.data, "Photo of a mold from a recorded result", "photo") : ""}
    <section class="record"><h2>Mold result</h2>
      <div class="blanks">${r.fields.map((f) => `<div>${esc(f)}<i></i></div>`).join("")}</div>
      <div class="ticks"><b>How it came off</b>${r.outcomes.map((t) => `<span>${sq}${esc(t)}</span>`).join("")}</div>
      <div class="ticks"><b>What failed</b>${r.failures.map((t) => `<span>${sq}${esc(t)}</span>`).join("")}</div>
      <div class="notes" id="notes"><b>Notes</b><i></i><i></i></div></section>`;
  const foot = `<div class="foot"><span>Follow each product's own label and safety data sheet.${page.includes("*<") ? " * Not yet confirmed against the maker's data sheet." : ""}</span><span>GnomeShell ${esc(D.app)}</span></div>`;
  $("#page").innerHTML = page + foot;
  // the parts and the risks go in the shorter column; of the ways to share them out, the one that stands lowest
  const L = $("#left"), R = $("#right"), move = [...document.querySelectorAll(".move")];
  const put = (n) => { move.forEach((m, i) => (n >> i & 1 ? L : R).append(m)); return Math.max(L.offsetHeight, R.offsetHeight); };
  put([0, 1, 2, 3].map((n) => [put(n), n]).sort((a, b) => a[0] - b[0] || a[1] - b[1])[0][1]);
  // when it runs to a second page anyway, there's room for more notes
  const foots = $(".foot").getBoundingClientRect().bottom - $(".kicker").getBoundingClientRect().top;
  if (foots > 10.2 * 96) $("#notes").insertAdjacentHTML("beforeend", "<i></i>".repeat(8));
}

if (D?.gone) $("#page").innerHTML = '<p class="wait">This sheet is no longer open in GnomeShell. Press Build sheet on the Mold tab to make it again.</p>';
else if (D) {
  let k = Q.has("k") ? Math.min(D.sheets.length - 1, Math.max(0, +Q.get("k") || 0)) : D.start;
  $(".bar").hidden = false;
  if (D.sheets.length > 1) {
    $("#motherPick").hidden = false;
    $("#mother").innerHTML = D.sheets.map((s, i) => `<option value="${i}">${esc(s.mother.name)}</option>`).join("");
    $("#mother").value = k;
    $("#mother").onchange = (e) => { k = +e.target.value; render(k); $("#said").textContent = ""; };
  }
  // what is still being made is asked for until it is here
  const print = () => { $("#print").textContent = D.pending && pics ? "Print without the new picture" : "Print"; };
  $("#pics").checked = pics;
  $("#pics").onchange = (e) => { pics = e.target.checked; render(k); print(); };
  const watch = async () => {
    let st; try { st = await (await fetch(`/api/sheet_state?id=${D.id}`)).json(); } catch (e) { $("#said").textContent = "GnomeShell is not running, so no more pictures are coming."; D.pending = false; print(); return; }
    if (st.gone) { D.pending = false; print(); return; }
    if (st.rev !== shown) { const next = await (await fetch(`/api/sheet_data?id=${D.id}`)).json(); if (!next.gone) { D = next; shown = st.rev; render(k); } }
    D.pending = st.pending && st.quiet_s < 90;
    $("#said").textContent = st.pending && !D.pending ? "The picture of the mold pieces was not made. GnomeShell's window stopped answering." : st.progress || "";
    print();
    if (D.pending) setTimeout(watch, 700);
  };
  shown = D.rev;
  await document.fonts.ready;
  render(k); print();
  if (D.pending) watch();
  document.fonts.ready.then(() => render(k)); // the fonts it uses are loaded now: measured again
  $("#print").onclick = () => window.print();
  $("#pdf").onclick = async () => {
    const b = $("#pdf"), said = $("#said");
    b.disabled = true; said.textContent = "Saving the PDF…";
    try {
      const r = await fetch("/api/sheet_pdf", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: D.id, k, units: U, pictures: pics }) });
      const j = await r.json();
      said.textContent = j.error ? j.error : `Saved ${j.file} in the scan's folder.`;
    } catch (e) { said.textContent = "GnomeShell is not running, so the PDF was not saved."; }
    b.disabled = false;
  };
}
