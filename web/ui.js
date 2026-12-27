// The controls every screen shares. The page keeps using plain <select>,
// <input type=range> and .seg markup; this draws them in the app's own style
// and keeps the drawing in step with whatever the code sets.

const CHEVRON = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>';
const SEARCH_FROM = 11; // a list this long gets a search box
let seq = 0;

// `paint` runs whenever code sets one of the element's properties, which fires no event
function onSet(el, props, paint) {
  const proto = Object.getPrototypeOf(el);
  for (const k of props) {
    const d = Object.getOwnPropertyDescriptor(proto, k);
    if (d?.set) Object.defineProperty(el, k, { configurable: true, get() { return d.get.call(this); }, set(v) { d.set.call(this, v); paint(); } });
  }
}

// ------------------------------------------------------------ drop-down lists
let OPEN = null; // { sel, btn, list, find, at }
const optsOf = (sel) => [...sel.options].filter((o) => !o.hidden);
function labelOf(sel) {
  if (sel.getAttribute("aria-label")) return sel.getAttribute("aria-label");
  const l = sel.id && document.querySelector(`label[for="${CSS.escape(sel.id)}"]`) || sel.closest("label");
  if (!l) return "";
  return [...l.childNodes].filter((n) => n.nodeType === 3 || (n.nodeType === 1 && !n.matches("select, .dd, .help, input"))).map((n) => n.textContent.trim()).filter(Boolean).join(" ");
}
function dropdown(sel) {
  if (sel._dd) return;
  const box = document.createElement("span"), btn = document.createElement("button");
  box.className = `dd ${sel.className}`.trim(); if (sel.closest("[data-raw]")) box.dataset.raw = "";
  btn.type = "button"; btn.className = "dd-btn"; btn.innerHTML = `<span class="dd-now"></span>${CHEVRON}`;
  btn.setAttribute("aria-haspopup", "listbox"); btn.setAttribute("aria-expanded", "false");
  const tip = sel.getAttribute("title"); if (tip) { btn.title = tip; sel.removeAttribute("title"); }
  box.appendChild(btn); sel.classList.add("dd-native"); sel.tabIndex = -1; sel.after(box);
  const paint = () => {
    const t = sel.selectedOptions[0]?.textContent || "";
    if (btn.firstChild.textContent !== t) btn.firstChild.textContent = t;
    btn.setAttribute("aria-label", [labelOf(sel), t].filter(Boolean).join(": "));
    btn.disabled = sel.disabled; box.hidden = sel.hidden;
  };
  sel._dd = { btn, paint };
  onSet(sel, ["value", "selectedIndex"], paint);
  sel.focus = (o) => btn.focus(o);
  sel.addEventListener("change", paint);
  sel.addEventListener("click", () => btn.focus()); // its label was pressed
  new MutationObserver(() => { paint(); if (OPEN?.sel === sel) fillList(); }).observe(sel, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["disabled", "hidden", "aria-label"] });
  btn.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); if (OPEN?.sel === sel) closeList(); else openList(sel); });
  btn.addEventListener("keydown", (e) => {
    if (OPEN || e.ctrlKey || e.metaKey || e.altKey) return;
    if (["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key)) { e.preventDefault(); e.stopPropagation(); openList(sel); }
    else if (e.key.length === 1) e.stopPropagation(); // a letter here is not one of the view's shortcuts
  });
  paint();
}
function fillList() {
  const { sel, list, find } = OPEN, q = (find?.value || "").trim().toLowerCase();
  const rows = optsOf(sel).filter((o) => !q || o.textContent.toLowerCase().includes(q));
  const ul = list.querySelector("[role=listbox]"); ul.innerHTML = "";
  rows.forEach((o, i) => {
    const r = document.createElement("div"); r.className = "dd-row"; r.id = `dd-${OPEN.n}-${i}`; r.setAttribute("role", "option");
    r.textContent = o.textContent; r._opt = o;
    r.setAttribute("aria-selected", String(o.selected)); r.setAttribute("aria-disabled", String(o.disabled));
    ul.appendChild(r);
  });
  if (!rows.length) { const p = document.createElement("p"); p.className = "dd-none"; p.textContent = "No matches"; ul.appendChild(p); }
  OPEN.at = -1;
  moveTo(Math.max(0, rows.findIndex((o) => o.selected)));
}
function moveTo(i, quiet) { // the one lit row, the one Enter picks
  const rows = [...OPEN.list.querySelectorAll(".dd-row")]; if (!rows.length) return;
  OPEN.at = Math.min(rows.length - 1, Math.max(0, i));
  rows.forEach((r, k) => r.classList.toggle("on", k === OPEN.at));
  (OPEN.find || OPEN.btn).setAttribute("aria-activedescendant", rows[OPEN.at].id);
  if (!quiet) rows[OPEN.at].scrollIntoView({ block: "nearest" });
}
function placeList() {
  const { btn, list } = OPEN, r = btn.getBoundingClientRect();
  if (!btn.isConnected || !r.width) { closeList(); return; }
  list.style.width = r.width + "px"; list.style.maxHeight = "none";
  const below = innerHeight - r.bottom - 12, above = r.top - 12, h = Math.min(list.scrollHeight + 2, 320), up = below < h && above > below;
  list.style.maxHeight = Math.min(320, Math.max(88, up ? above : below)) + "px";
  list.style.left = Math.max(8, Math.min(r.left, innerWidth - r.width - 8)) + "px";
  list.style.top = up ? "auto" : r.bottom + 4 + "px"; list.style.bottom = up ? innerHeight - r.top + 4 + "px" : "auto";
}
function openList(sel) {
  closeList();
  if (sel.disabled) return;
  const btn = sel._dd.btn, list = document.createElement("div"), n = ++seq, many = optsOf(sel).length >= SEARCH_FROM;
  list.className = "dd-list"; if (sel.closest("[data-raw]")) list.dataset.raw = "";
  list.innerHTML = `${many ? '<input type="text" class="dd-find" placeholder="Search" aria-label="Search the list" autocomplete="off" spellcheck="false">' : ""}<div role="listbox" id="dd-${n}" aria-label="${labelOf(sel).replace(/"/g, "&quot;")}"></div>`;
  document.body.appendChild(list);
  OPEN = { sel, btn, list, n, at: -1, find: list.querySelector(".dd-find") };
  btn.setAttribute("aria-expanded", "true"); btn.setAttribute("aria-controls", `dd-${n}`);
  fillList(); placeList();
  OPEN.list.querySelector(".dd-row.on")?.scrollIntoView({ block: "nearest" });
  if (OPEN.find) { OPEN.find.addEventListener("input", () => { fillList(); placeList(); }); OPEN.find.focus(); }
  const rowOf = (e) => [...list.querySelectorAll(".dd-row")].indexOf(e.target.closest?.(".dd-row"));
  list.addEventListener("pointermove", (e) => { const i = rowOf(e); if (i >= 0 && i !== OPEN?.at) moveTo(i, true); });
  list.addEventListener("click", (e) => { const i = rowOf(e); if (i >= 0) { moveTo(i, true); choose(); } });
}
function closeList(back) {
  if (!OPEN) return;
  const { btn, list } = OPEN; OPEN = null;
  list.remove(); btn.setAttribute("aria-expanded", "false"); btn.removeAttribute("aria-activedescendant"); btn.removeAttribute("aria-controls");
  if (back) btn.focus({ preventScroll: true });
}
function choose() {
  const { sel, list, at } = OPEN, o = list.querySelectorAll(".dd-row")[at]?._opt;
  if (!o || o.disabled) return;
  closeList(true);
  if (o.selected) return;
  sel.value = o.value;
  if (sel.selectedOptions[0] !== o) o.selected = true; // two options with one value
  sel.dispatchEvent(new Event("input", { bubbles: true })); sel.dispatchEvent(new Event("change", { bubbles: true }));
}
let typed = "", typedAt = 0;
addEventListener("keydown", (e) => { // first in line, so an open list keeps its keys from the view
  if (!OPEN) return;
  const k = e.key, step = { ArrowDown: 1, ArrowUp: -1, PageDown: 8, PageUp: -8 }[k];
  if (k === "Tab") { closeList(true); return; }
  if (step) moveTo(OPEN.at + step);
  else if (k === "Home" && !OPEN.find) moveTo(0);
  else if (k === "End" && !OPEN.find) moveTo(1e6);
  else if (k === "Enter" || (k === " " && !OPEN.find)) choose();
  else if (k === "Escape") closeList(true);
  else if (!OPEN.find && k.length === 1 && !e.ctrlKey && !e.metaKey) {
    typed = Date.now() - typedAt > 700 ? k : typed + k; typedAt = Date.now();
    const i = [...OPEN.list.querySelectorAll(".dd-row")].findIndex((r) => r.textContent.trim().toLowerCase().startsWith(typed.toLowerCase()));
    if (i >= 0) moveTo(i);
  } else { e.stopImmediatePropagation(); return; }
  e.preventDefault(); e.stopImmediatePropagation();
}, true);
addEventListener("pointerdown", (e) => { if (OPEN && !OPEN.list.contains(e.target) && !OPEN.btn.contains(e.target)) closeList(); }, true);
addEventListener("resize", () => closeList());
addEventListener("scroll", (e) => { if (OPEN && !OPEN.list.contains(e.target)) placeList(); }, true);

// ------------------------------------------------------------ sliders: the part up to the thumb is filled
function slider(el) {
  if (el._fill) return;
  const paint = () => { const lo = +el.min || 0, hi = el.max === "" ? 100 : +el.max; el.style.setProperty("--p", hi > lo ? Math.min(1, Math.max(0, (el.value - lo) / (hi - lo))) : 0); };
  el._fill = paint;
  onSet(el, ["value", "min", "max"], paint);
  el.addEventListener("input", paint); el.addEventListener("change", paint);
  paint();
}

// ------------------------------------------------------------ pills: which one is chosen, said to a screen reader too
const PILLS = ".seg, .tgrp";
function pressed(b) { if (b.matches("button") && b.parentElement?.matches(PILLS) && !["editTools", "viewTools"].includes(b.parentElement.id)) { const v = String(b.classList.contains("on")); if (b.getAttribute("aria-pressed") !== v) b.setAttribute("aria-pressed", v); } }

function dress(root) {
  if (root.nodeType !== 1) return;
  const all = (q) => [...(root.matches(q) ? [root] : []), ...root.querySelectorAll(q)];
  all("select").forEach(dropdown);
  all("input[type=range]").forEach(slider);
  all(".seg button, .tgrp button").forEach(pressed);
}
dress(document.body);
new MutationObserver((recs) => {
  for (const r of recs) { if (r.type === "attributes") pressed(r.target); else r.addedNodes.forEach(dress); }
  if (OPEN && !OPEN.btn.isConnected) closeList();
}).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });

// ------------------------------------------------------------ a question before something that cannot be undone
export function askFirst({ title, text = "", yes, no = "Cancel", danger = false }) {
  return new Promise((done) => {
    const from = document.activeElement, m = document.createElement("div");
    m.className = "modal"; m.setAttribute("role", "dialog"); m.setAttribute("aria-modal", "true"); m.setAttribute("aria-label", title);
    m.innerHTML = '<div class="modal-card"><div class="modal-title" data-raw></div><p class="modal-text" data-raw></p><div class="modal-btns"><button type="button" class="btn"></button><button type="button" class="btn"></button></div></div>';
    m.querySelector(".modal-title").textContent = title; m.querySelector(".modal-text").textContent = text;
    const [n, y] = m.querySelectorAll("button"); n.textContent = no; y.textContent = yes; y.classList.add(danger ? "danger" : "primary");
    const end = (v) => { removeEventListener("keydown", keys, true); m.remove(); if (from?.isConnected) from.focus(); done(v); };
    const keys = (e) => {
      if (e.key === "Escape") { e.preventDefault(); end(false); }
      else if (e.key === "Tab") { e.preventDefault(); (document.activeElement === n ? y : n).focus(); }
      else if (e.key !== "Enter" && e.key !== " ") e.preventDefault();
      e.stopImmediatePropagation();
    };
    addEventListener("keydown", keys, true);
    m.addEventListener("pointerdown", (e) => { if (e.target === m) end(false); });
    n.onclick = () => end(false); y.onclick = () => end(true);
    document.body.appendChild(m); n.focus();
  });
}

// ------------------------------------------------------------ a list that grows: a search box once it is long, a few rows, then all of them
// rows: [{ text, el }], the text being what a search looks through
export function longList(box, rows, { few = 6, search = "Search", none = "No matches", noun = "" } = {}) {
  const st = box._long || (box._long = { q: "", all: false });
  box.innerHTML = "";
  let find = null;
  if (rows.length > few) {
    find = document.createElement("input"); find.type = "text"; find.className = "find"; find.placeholder = search; find.setAttribute("aria-label", search); find.autocomplete = "off"; find.value = st.q;
    box.appendChild(find);
  } else st.q = "";
  const list = document.createElement("div"); list.className = "long-rows"; box.appendChild(list);
  const draw = () => {
    const q = st.q.trim().toLowerCase(), hit = q ? rows.filter((r) => r.text.toLowerCase().includes(q)) : rows;
    list.replaceChildren(...(st.all || q ? hit : hit.slice(0, few)).map((r) => r.el));
    if (!hit.length) { const p = document.createElement("p"); p.className = "muted"; p.textContent = none; list.appendChild(p); }
    if (!q && !st.all && hit.length > few) {
      const b = document.createElement("button"); b.type = "button"; b.className = "btn"; b.textContent = `Show all ${hit.length}${noun ? ` ${noun}` : ""}`;
      b.onclick = () => { st.all = true; draw(); }; list.appendChild(b);
    }
  };
  find?.addEventListener("input", () => { st.q = find.value; draw(); });
  draw();
}

// a stored time ("2026-12-27T09:15:00" or with a space: this computer's own clock) as people write it
export function dayText(t, clock) {
  const d = new Date(String(t || "").replace(" ", "T")); if (isNaN(d)) return "";
  const day = d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  return clock ? `${day}, ${d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}` : day;
}
