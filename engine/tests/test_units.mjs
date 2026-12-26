// Tests for how sizes read in each unit:  node engine/tests/test_units.mjs
import assert from "node:assert/strict";
import { convText, sizeText } from "../../web/units.js";

const text = (...a) => sizeText(...a).replaceAll("\u00a0", " ");
const size = [152, 98, 210.4], was = [...size];
assert.equal(text(size), "152 × 98 × 210.4 mm (6.0 × 3.9 × 8.3 in)");
assert.equal(text(size, "in"), "5.98 × 3.86 × 8.28 in (152 × 98 × 210.4 mm)");
assert.equal(text(size, "cm"), "15.2 × 9.8 × 21.04 cm (6.0 × 3.9 × 8.3 in)");
assert.equal(text([300, 220, 23]), "300 × 220 × 23 mm (11.81 × 8.66 × 0.91 in)"); // a thin side needs the second decimal
assert.deepEqual(size, was); // the stored size is left alone
assert.equal(convText("A 25.4 mm wall", "in"), "A 1 in wall");
console.log("units: all passed");
