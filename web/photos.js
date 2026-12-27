// Photos kept with a mold result: a picture file made upright and small enough
// to keep, and a large view to look through them. All of it happens in this
// window; the engine on this computer gets the finished JPEG, nothing else does.

const EDGE = 2000, SMALL = 320; // the longest side in pixels, of the photo and of its small copy
export const PHOTO_TYPES = "image/*,.heic,.heif";
export const NOT_A_PHOTO = "is not a picture GnomeShell can read. Use a JPEG, PNG, WebP or HEIC file.";

// an iPhone's own format, which no Windows browser opens; its reader is big, so it is loaded only when one comes along
let heif = null;
async function isHeic(file) {
  const t = String.fromCharCode(...new Uint8Array(await file.slice(0, 12).arrayBuffer()));
  return t.slice(4, 8) === "ftyp" && /^(hei|hev|mif1|msf1)/.test(t.slice(8));
}
async function fromHeic(file) {
  heif ??= await (await import("./vendor/libheif.js")).default();
  const all = new heif.HeifDecoder().decode(await file.arrayBuffer()), img = all[0];
  if (!img) throw new Error("no picture");
  const w = img.get_width(), h = img.get_height(), px = new ImageData(w, h);
  await new Promise((ok, no) => img.display(px, (d) => (d ? ok() : no(new Error("no picture")))));
  all.forEach((i) => i.free?.());
  return createImageBitmap(px);
}

function drawn(pic, edge) {
  const k = Math.min(1, edge / Math.max(pic.width, pic.height)), c = document.createElement("canvas");
  c.width = Math.max(1, Math.round(pic.width * k)); c.height = Math.max(1, Math.round(pic.height * k));
  const g = c.getContext("2d");
  g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height); // under a see-through picture: a JPEG has no see-through
  g.imageSmoothingQuality = "high"; g.drawImage(pic, 0, 0, c.width, c.height);
  return c;
}

// { full, small }: JPEGs as data addresses, upright, without the place and camera data the file came with
export async function readPhoto(file) {
  let pic;
  try { pic = await createImageBitmap(file, { imageOrientation: "from-image" }); } catch (e) {
    try { if (!(await isHeic(file))) throw e; pic = await fromHeic(file); } catch (x) { throw new Error(`${file.name} ${NOT_A_PHOTO}`); }
  }
  const big = drawn(pic, EDGE); pic.close();
  return { full: big.toDataURL("image/jpeg", 0.85), small: drawn(big, SMALL).toDataURL("image/jpeg", 0.8) };
}

// ---- one photo large, with the others a press or an arrow key away
export function viewPhotos(urls, at, title) {
  const from = document.activeElement, m = document.createElement("div"), many = urls.length > 1;
  m.className = "modal photo-view"; m.setAttribute("role", "dialog"); m.setAttribute("aria-modal", "true"); m.setAttribute("aria-label", title);
  const icon = (d) => `<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`;
  m.innerHTML = `<div class="photo-top"><span class="nm" data-raw></span><span class="mono" role="status"></span><button type="button" class="btn" data-k="Escape">Close</button></div>
    <div class="photo-stage"><img alt=""><p hidden>This photo's file is missing.</p></div>
    ${many ? `<button type="button" class="photo-step prev" data-k="ArrowLeft" aria-label="Previous photo">${icon("M15 5l-7 7 7 7")}</button><button type="button" class="photo-step next" data-k="ArrowRight" aria-label="Next photo">${icon("M9 5l7 7-7 7")}</button>` : ""}`;
  m.querySelector(".nm").textContent = title;
  const img = m.querySelector("img"), gone = m.querySelector("p"), btns = [...m.querySelectorAll("button")];
  const show = () => { gone.hidden = true; img.hidden = false; img.src = urls[at]; img.alt = `Photo ${at + 1} of ${urls.length}`; m.querySelector(".mono").textContent = many ? `${at + 1} of ${urls.length}` : ""; };
  img.onerror = () => { img.hidden = true; gone.hidden = false; };
  const act = (k) => {
    if (k === "Escape") { removeEventListener("keydown", keys, true); m.remove(); if (from?.isConnected) from.focus({ preventScroll: true }); }
    else if (many) { at = (at + (k === "ArrowLeft" ? -1 : 1) + urls.length) % urls.length; show(); }
  };
  const keys = (e) => {
    if (["Escape", "ArrowLeft", "ArrowRight"].includes(e.key)) { e.preventDefault(); act(e.key); }
    else if (e.key === "Tab") { e.preventDefault(); const i = btns.indexOf(document.activeElement); btns[(i + (e.shiftKey ? -1 : 1) + btns.length) % btns.length].focus(); }
    else if (e.key !== "Enter" && e.key !== " ") e.preventDefault();
    e.stopImmediatePropagation();
  };
  addEventListener("keydown", keys, true);
  m.addEventListener("click", (e) => { const k = e.target.closest("[data-k]")?.dataset.k; if (k) act(k); else if (e.target.matches(".photo-stage, .photo-view")) act("Escape"); });
  document.body.appendChild(m); show(); btns[0].focus();
}
