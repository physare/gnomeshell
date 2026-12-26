// Lengths, weights and volumes as text in the chosen unit. Everything inside
// GnomeShell stays in mm, kg and liters. Shared by the app and the build sheet.
export const LEN = { mm: 1, cm: 10, in: 25.4 };
const num = /-?\d+(?:\.\d+)?/g;
// every "12 mm" and "80 × 60 × 20 mm" in a text, in unit U
export function convText(s, U) {
  if (U === "mm") return s;
  const fmt = (x) => {
    const v = parseFloat(x) / LEN[U], a = Math.abs(v);
    return String(+v.toFixed(U === "in" ? (a < 1 ? 3 : 2) : (a < 1 ? 2 : 1)));
  };
  return s.replace(/\(mm\)/g, `(${U})`)
    .replace(/(-?\d+(?:\.\d+)?)((?:\s*×\s*-?\d+(?:\.\d+)?)*)(\s*)mm\b(?![²³23])/g, (m, a, rest, sp) => fmt(a) + rest.replace(num, fmt) + sp + U);
}
// a model's size with the other unit beside it: "152 × 98 × 210 mm (6.0 × 3.9 × 8.3 in)",
// or inches first when inches are chosen
export function sizeText(mm, U = "mm") {
  const small = Math.min(...mm) < LEN.in, show = {
    mm: (v) => String(+v.toFixed(1)), cm: (v) => String(+(v / 10).toFixed(2)), in: (v, main) => (v / LEN.in).toFixed(main || small ? 2 : 1) };
  const all = (u, main) => `${mm.map((v) => show[u](+v, main)).join(" × ")} ${u}`.replace(/ /g, "\u00a0"); // breaks only between the two
  return `${all(U, true)} (${all(U === "in" ? "mm" : "in")})`;
}
const round = (v) => String(+(v >= 100 ? v.toFixed(0) : v >= 10 ? v.toFixed(1) : v.toFixed(2)));
export const kgText = (v, us) => (us ? (v * 2.20462 < 1 ? `${round(v * 35.274)} oz` : `${round(v * 2.20462)} lb`) : v < 1 ? `${Math.round(v * 1000)} g` : `${round(v)} kg`);
export const lText = (v, us) => (us ? (v * 0.264172 < 0.25 ? `${round(v * 33.814)} fl oz` : `${round(v * 0.264172)} gal`) : v < 1 ? `${Math.round(v * 1000)} ml` : `${round(v)} L`);
