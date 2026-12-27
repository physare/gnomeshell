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

// Suggest a spot: a place that passes the check, the plainest of those, and never a card moved for nothing
{
  const { clearSpots, goodSpots } = await import("../../web/cards.js");
  const spot = (id, score, bad, openings = []) => ({ card: { out: [id, 0, 0], top: 9 }, score, look: { bad }, openings });
  const catches = (q) => (q.bad ? [0] : []), sp = [spot(0, 1, true), spot(1, 5, false), spot(2, 3, false), spot(3, 2, false, [{ card: { out: [5, 0, 0] } }])];
  assert.deepEqual(goodSpots(sp, catches).map((s) => s.card.out[0]), [2, 1, 3]); // the plainest first, but one that needs another opening last
  const main = sp[0].card, lean = { out: [7, 0, 0], along: [1, 0, 0] }, asked = [];
  const run = (first, all, bad) => clearSpots(first, async () => all, catches, async (cards) => { asked.push(cards.map((c) => c.out[0])); return cards.map((c) => bad.includes(c.out[0])); });
  const first = { main, own: [] };
  assert.equal(await clearSpots(first, () => assert.fail("asked for more"), catches, async () => [false]), first); // it passes: nothing is looked for
  assert.equal((await run(first, { spots: sp }, [0])).main.out[0], 2);
  assert.equal((await run(first, { spots: sp }, [0, 2])).main.out[0], 1); // the made card catches after all: the next one
  assert.equal((await run(first, { spots: sp }, [0, 1, 2, 3])).main, main); // none passes: it stays, and the warning with it
  assert.equal((await run(first, { spots: [sp[0]] }, [0])).main, main);
  const arm = { card: lean, spots: [spot(7, 0, true), spot(8, 1, false)] }, two = { main, own: [lean] };
  let r = await run(two, { spots: [{ ...sp[0], openings: [arm] }] }, [7]); // only the arm's card moves
  assert.equal(r.main, main); assert.equal(r.own[0].out[0], 8);
  r = await run(two, { spots: [{ ...sp[0], openings: [arm] }, spot(4, 1, false, [arm])] }, [0, 7]); // both do
  assert.equal(r.main.out[0], 4); assert.equal(r.own[0].out[0], 8);
  r = await run({ main: null, own: [lean] }, { spots: [], openings: [arm] }, [7]); // a body that needs none
  assert.equal(r.main, null); assert.equal(r.own[0].out[0], 8);
}
console.log("spots: all passed");
