import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  apply,
  applyDir,
  dot,
  foldReadout,
  type FoldScene,
  foldTransforms,
  IDENTITY,
  matMul,
  rotation,
  stepProgress,
  type Vec3,
  worldBasis,
  worldPoints,
} from "./fold.ts";

// A 12 x 10 x 8 REG-GLIO-NX on 32 B KR, as the engine's fold.scene returns it (fold3d.py).
const RSC = JSON.parse(
  readFileSync(new URL("./fixtures/fold-rsc-12x10x8.json", import.meta.url), "utf8"),
) as FoldScene;

const near = (a: number, b: number, tol = 1e-9) => assert.ok(Math.abs(a - b) <= tol, `${a} ≉ ${b}`);
const nearVec = (a: readonly number[], b: readonly number[], tol = 1e-9) => a.forEach((x, i) => near(x, b[i], tol));

test("rotations compose and undo", () => {
  const pivot: Vec3 = [1, 2, -0.0625];
  const axis: Vec3 = [0, 1, 0];
  nearVec(matMul(rotation(pivot, axis, 90), rotation(pivot, axis, -90)), IDENTITY);
  nearVec(matMul(rotation(pivot, axis, 90), rotation(pivot, axis, 90)), rotation(pivot, axis, 180));
  nearVec(apply(rotation(pivot, axis, 90), pivot), pivot); // the hinge line stays put
  nearVec(applyDir(rotation(pivot, axis, 90), [1, 0, 0]), [0, 0, -1]); // right-handed about +y
});

test("step progress runs each step in turn", () => {
  assert.deepEqual([0, 1, 2, 3].map((k) => stepProgress(0.5, k, 4)), [1, 1, 0, 0]);
  assert.equal(stepProgress(0.375, 1, 4), 0.5);
});

test("the RSC folded to 90° is a closed rectangle of the inside size", () => {
  const m = foldTransforms(RSC, 1, false);
  const face = (id: string) => RSC.faces.find((f) => f.id === id)!;
  const inside = (id: string) => face(id).outline.map(([x, y]) => apply(m.get(id)!, [x, y, 0]));
  nearVec(m.get("P1")!, IDENTITY);
  const n = (id: string) => applyDir(m.get(id)!, [0, 0, 1]);
  for (const [a, b] of [["P1", "P2"], ["P2", "P3"], ["P3", "P4"], ["P4", "P1"]]) near(dot(n(a), n(b)), 0);
  nearVec(n("P3"), n("P1").map((v) => -v));
  // P3's inside is the length (12) from P1's; P2's and P4's the width (10) apart.
  for (const q of inside("P3")) near(q[2], 12);
  const x2 = inside("P2")[0][0];
  const x4 = inside("P4")[0][0];
  for (const q of inside("P2")) near(q[0], x2);
  near(Math.abs(x2 - x4), 10);
  // The engine measured the same thing.
  near(RSC.measured.inside_in!.length!, 12);
  near(RSC.measured.inside_in!.width!, 10);
});

test("flat at 0, and the shown pose lifts the glue lug onto P1", () => {
  for (const mat of foldTransforms(RSC, 0).values()) nearVec(mat, IDENTITY);
  const m = foldTransforms(RSC, 1);
  const lug = RSC.faces.find((f) => f.id === "glue_lug")!;
  const zs = lug.outline.flatMap(([x, y]) => [0, -RSC.caliper].map((z) => apply(m.get("glue_lug")!, [x, y, z])[2]));
  near(Math.min(...zs), 0);
  near(Math.max(...zs), RSC.caliper);
});

test("the world basis puts the box's up on +y and its front toward the viewer", () => {
  const w = worldBasis(RSC.up, RSC.front);
  nearVec(applyDir(w, RSC.up), [0, 1, 0]);
  nearVec(applyDir(w, RSC.front), [0, 0, 1]);
  const pts = worldPoints(RSC, 1);
  const ys = pts.map((p) => p[1]);
  // Standing up: the folded box is about its depth plus two flaps tall... and flat it's the blank.
  assert.ok(Math.max(...ys) - Math.min(...ys) > 8);
});

test("the readout says a difference the standard's formulas predict is its allowance", () => {
  const lines = foldReadout(RSC);
  assert.equal(lines[0].text, "Folded inside 12 × 10 × 8 3/16 in");
  assert.equal(lines[0].tone, "head");
  const depth = lines.find((l) => l.text.startsWith("Reads +3/16 deep"));
  assert.ok(depth, JSON.stringify(lines));
  assert.equal(depth.tone, "muted");
  assert.match(depth.text, /the standard's depth allowance under rigid folds, not a build error$/);
  assert.match(depth.title ?? "", /its body is \+5\/16 over D/);
  // A difference nothing explains is a warning.
  const odd: FoldScene = {
    ...RSC,
    measured: {
      ...RSC.measured,
      readings: [{ dimension: "depth", difference_in: 0.5, explained: false, summary: "reads +1/2 deep, but…", text: "reads +1/2 deep, but…" }],
    },
  };
  assert.equal(foldReadout(odd).find((l) => l.text.startsWith("Reads +1/2"))?.tone, "warn");
});
