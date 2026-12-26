// Tests for leaning seam cards on the screen's side:  node engine/tests/test_cards.mjs
import assert from "node:assert/strict";
import { cardSpec, moveCard, undoMove, cardCatches } from "../../web/cards.js";

const near = (a, b, e = 1e-6) => a.forEach((x, i) => assert.ok(Math.abs(x - b[i]) < e, `${a} is not ${b}`));
const up = { point: [40, 0, 30], out: [1, 0, 0], top: 80 };
assert.deepEqual(cardSpec(up), up); // one kept from before goes on exactly as it was
assert.deepEqual(cardSpec({ ...up, lean: 0 }), up);
const l = cardSpec({ ...up, lean: 30, back: 40, ahead: 0 });
near(l.along, [0, -0.5, Math.cos(Math.PI / 6)]); near(l.out, [1, 0, 0]);
near(cardSpec({ ...up, lean: 30, turn: 90, back: 1, ahead: 1 }).along, l.along); // turning keeps it on its line

// sized: an upright card stays one, and its top goes along
const scale = [[2, 0, 0, 0], [0, 1, 0, 0], [0, 0, 3, 0], [0, 0, 0, 1]], q = moveCard(up, scale);
near(q.point, [80, 0, 90]); assert.equal(q.top, 240); assert.equal(q.along, undefined);
// a leaning one: both ends land where the model's own points do
const arm = { point: [50, 0, 100], out: [0, 0, -1], along: [1, 0, 0], back: 10, ahead: 20, turn: 20 }, a = moveCard(arm, scale);
near(a.point, [100, 0, 300]); assert.equal(a.back + a.ahead, 60); near(a.along, [1, 0, 0]);
// tipped over it leans; back again it is the card it was
const tip = [[1, 0, 0, 3], [0, 0, -1, 7], [0, 1, 0, 0], [0, 0, 0, 1]], t = moveCard(up, tip);
near(t.along, [0, -1, 0]);
const home = moveCard(t, undoMove(tip));
near(home.point, up.point); near(home.out, up.out); assert.ok(Math.abs(home.top - 80) < 1e-6); assert.equal(home.along, undefined); assert.equal(home.bottom, undefined);

// the mother mold: two pieces parting along y = 0, pulled to either side
const face = []; for (let x = 0; x < 40; x += 4) for (let z = 0; z < 40; z += 4) face.push([x, z]);
const two = [{ cells: [[{ n: [0, 1, 0], d: 0 }]], pull: [0, 1, 0] }, { cells: [[{ n: [0, -1, 0], d: 0 }]], pull: [0, -1, 0] }];
const card = (n, at, rim = []) => ({ normal: n, face: face.map(at), cell_mm2: 16, rim });
assert.deepEqual(cardCatches(card([0, 1, 0], ([x, z]) => [x, 0.5, z]), two, 0.035, 3), []); // in the parting cut: both let go
assert.deepEqual(cardCatches(card([0, 1, 0], ([x, z]) => [x, 20, z]), two, 0.035, 3), [0]); // deep in one piece: it catches
assert.deepEqual(cardCatches(card([1, 0, 0], ([x, z]) => [5, x + 10, z]), two, 0.035, 3), []); // edge on to the pull: it slides off
const end = [[[20, 20, 20], [0, -1, 0], 40]];
assert.deepEqual(cardCatches({ normal: [1, 0, 0], face: [], cell_mm2: 1, rim: end }, two, 0.035, 3), [0]); // its end is behind the piece
console.log("cards: all passed");
