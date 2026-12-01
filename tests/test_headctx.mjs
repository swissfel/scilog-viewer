// The outline at one place, as the editor's card shows it (static/headctx.js): which
// headings are open there, the ones beside them, and what each level would make of a line.
// Run by tests/test_headctx.py; needs node only.
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const { hcChain, hcPlace, hcDescribe, hcRows } = createRequire(import.meta.url)("../scilog_viewer/static/headctx.js");
const H = (level, text) => ({ level, text });

// a day with sections, the second with parts, the last part with a detail
const before = [
  H(2, "Day 1"), H(3, "Setup"), H(3, "Alignment"),
  H(2, "Day 2"), H(3, "A"), H(3, "B"), H(3, "C"), H(3, "D"), H(4, "detail of D"),
];

{
  const chain = hcChain(before);
  assert.deepEqual(chain.map((c) => c.node.text), ["Day 2", "D", "detail of D"]);
  assert.deepEqual(chain[0].earlier.map((n) => n.text), ["Day 1"]);
  assert.deepEqual(chain[1].earlier.map((n) => n.text), ["A", "B", "C"]);
  assert.equal(chain[2].earlier.length, 0);
}

{
  const chain = hcChain(before);
  const p2 = hcPlace(chain, 2), p3 = hcPlace(chain, 3), p4 = hcPlace(chain, 4);
  assert.equal(p2.parent, null); assert.equal(p2.prev.text, "Day 2"); assert.equal(p2.depth, 0);
  assert.equal(p3.parent.text, "Day 2"); assert.equal(p3.prev.text, "D"); assert.equal(p3.depth, 1);
  assert.equal(p4.parent.text, "D"); assert.equal(p4.prev.text, "detail of D"); assert.equal(p4.depth, 2);
  assert.match(hcDescribe(chain, 3).words, /^next to “D” in “Day 2”$/);
  assert.equal(hcDescribe(chain, 2).words, "next to “Day 2”");
}

{ // nothing before: every level is a new top section, only the lowest does not skip
  const chain = hcChain([]);
  assert.equal(hcDescribe(chain, 2).words, "a new top section");
  assert.equal(hcPlace(chain, 4).skips, false);
}

{ // a minor heading straight under a heading skips a level
  const chain = hcChain([H(2, "Day")]);
  assert.equal(hcPlace(chain, 4).skips, true);
  assert.equal(hcPlace(chain, 3).skips, false);
  assert.equal(hcDescribe(chain, 3).words, "first inside “Day”");
}

{ // the rows: open headings, some of the ones beside them, the line, the next one
  const rows = hcRows(before, 3, H(2, "Day 3"));
  const kinds = rows.map((r) => `${r.kind}:${r.depth}:${r.text ?? ""}`);
  assert.deepEqual(kinds, [
    "beside:0:Day 1", "open:0:Day 2",
    "more:1:… 1 earlier", "beside:1:B", "beside:1:C", "open:1:D",
    "open:2:detail of D",
    "here:1:", "next:0:Day 3",
  ]);
  assert.ok(rows.length <= 10);
  // a heading under the line comes inside it
  const sub = hcRows(before, 3, H(4, "after")).at(-1);
  assert.equal(sub.depth, 2); assert.equal(sub.inside, true);
  // text (no level) is drawn below the deepest open heading
  assert.equal(hcRows(before, 0, null).at(-1).depth, 3);
}

{ // a long outline stays short: the ones beside are dropped from the top first
  const many = [];
  for (let d = 1; d <= 30; d++) { many.push(H(2, `Day ${d}`)); for (let s = 1; s <= 8; s++) many.push(H(3, `s${d}.${s}`)); }
  many.push(H(4, "x1"), H(4, "x2"), H(4, "x3"));
  const rows = hcRows(many, 4, H(3, "next"));
  assert.ok(rows.length <= 10, `${rows.length} rows`);
  assert.deepEqual(rows.filter((r) => r.kind === "open").map((r) => r.text), ["Day 30", "s30.8", "x3"]);
  assert.ok(rows.some((r) => r.kind === "beside" && r.text === "x2"));
}

console.log("ok");
