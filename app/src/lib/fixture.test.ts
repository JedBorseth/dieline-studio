import assert from "node:assert/strict";
import { test } from "node:test";

import { codesUpdate, draftsFrom, readBackRows, RULE_CODE_KEYS } from "./fixture.ts";

test("recording rule codes dates what changed and stays unverified until ticked", () => {
  const drafts = draftsFrom(undefined);
  assert.equal(Object.keys(drafts).length, RULE_CODE_KEYS.length);
  assert.equal(codesUpdate(undefined, drafts, "2026-12-02"), null); // nothing changed, nothing sent
  drafts["cf2.perforation"] = { ...drafts["cf2.perforation"], code: "3", note: "fixture T5" };
  const out = codesUpdate(undefined, drafts, "2026-12-02");
  assert.deepEqual(out, {
    "cf2.perforation": { code: 3, pointage: null, note: "fixture T5", date: "2026-12-02", verified: false },
  });
  // Unchanged entries keep their date; ticking "confirmed" re-dates that one only.
  const later = draftsFrom(out!);
  later["cf2.perforation"] = { ...later["cf2.perforation"], verified: true };
  assert.equal(codesUpdate(out!, later, "2026-12-09")!["cf2.perforation"].date, "2026-12-09");
  const bad = { ...draftsFrom(undefined), "cf2.partial_cut": { code: "4a", pointage: "", note: "", verified: false } };
  assert.throws(() => codesUpdate(undefined, bad, "2026-12-02"), /whole number/);
});

test("read-back rows say what the file carried for each item", () => {
  const rows = readBackRows({
    format: "cf2",
    items: { T3: { lines: 1, arcs: 1, codes: ["1"], pointages: ["2"], arc_flags: ["1"] } },
  });
  assert.deepEqual(rows, [{ item: "T3", text: "code 1 · 2 pt · 1 lines, 1 arcs · arc flag 1" }]);
  const dxf = readBackRows({ format: "dxf", items: { T8: { entities: ["LINE"], colours: ["2"], layers: ["Design"] } } });
  assert.equal(dxf[0].text, "LINE · colour 2 · layer Design");
});
