/**
 * The 3D fold preview's scene (the engine's `fold.scene`, engine/src/dieline_engine/fold3d.py) and the
 * maths that folds it: plain numbers, no three.js, so it loads with the 2D preview and is unit-tested.
 *
 * Frame: the flat blank's, in inches (x, y as drawn, z out of the drawing). The board lies between
 * z = -caliper and z = 0. Matrices are 4x4, row-major, 16 numbers.
 */

import { fmtIn } from "./units.ts";

export type Vec3 = [number, number, number];
export type Mat = number[];
type Pt = [number, number];

export interface FoldFace {
  id: string;
  kind: string;
  role: string;
  parent: string | null;
  hinge: string | null;
  /** Counter-clockwise outline, flat frame. */
  outline: Pt[];
  /** Interior cut-outs (features, artwork), clockwise. */
  holes: Pt[][];
  /** The boundary as drawn, each piece a cut or a crease. */
  edges: { a: Pt; b: Pt; kind: "cut" | "crease" }[];
}

export interface FoldHinge {
  id: string;
  parent: string;
  child: string;
  start: Pt;
  end: Pt;
  fold_sign: "crease" | "reverse_crease";
  target_angle: number;
  /** Flaps closing over other flaps are shown tilted by just enough to clear them. */
  shown_angle: number;
  sign: number;
  axis: Vec3;
  pivot: Vec3;
  il: number;
  og: number;
  layer: number;
  /** A glue lug is shown lifted onto the face it's glued to, along its own z. */
  shown_lift?: number;
}

export interface AssemblyPiece {
  role: string;
  axis: string;
  outline: Pt[];
  board_z: [number, number];
  crossings: number[];
  transforms: Mat[];
  this_part: boolean;
}

export interface FoldMeasured {
  inside_in?: { length: number | null; width: number | null; depth: number | null };
  requested_in?: { length?: number; width?: number; depth?: number };
  difference_in?: Record<string, number>;
  open?: string[];
  /** What the standard's formulas predict the fold model reads, and from which formulas. */
  expected_in?: { length: number; width: number; depth: number };
  expected_from?: string;
  /** Each difference from the request, said plainly: `explained` when it's the standard's own allowance. */
  readings?: { dimension: string; difference_in: number; explained: boolean; summary: string; text: string }[];
  set_outside_in?: { length: number; width: number; height: number };
  box_inside_in?: { length: number; width: number };
  how: string;
}

export interface FoldScene {
  version: number;
  kind: "folding" | "partition";
  units: "in";
  board: string;
  caliper: number;
  il: number;
  og: number;
  drawing_side: "inside_up" | "outside_up" | "either";
  inside_z: number;
  board_z: [number, number];
  two_sided: boolean;
  root: string;
  /** The box's up and front (toward the viewer), in the flat frame. */
  up: Vec3;
  front: Vec3;
  faces: FoldFace[];
  hinges: FoldHinge[];
  /** Hinge ids that fold together, in order. */
  steps: string[][];
  notes: string[];
  measured: FoldMeasured;
  assembly?: { frame: "box"; up: Vec3; front: Vec3; box_inside_in: { long: number; short: number }; pieces: AssemblyPiece[] };
}

export const IDENTITY: Mat = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];

export function matMul(a: Mat, b: Mat): Mat {
  const out = new Array<number>(16).fill(0);
  for (let r = 0; r < 4; r++)
    for (let c = 0; c < 4; c++) {
      let s = 0;
      for (let k = 0; k < 4; k++) s += a[r * 4 + k] * b[k * 4 + c];
      out[r * 4 + c] = s;
    }
  return out;
}

/** Rotation by `degrees` (right-handed) about the line through `pivot` along the unit `axis`. */
export function rotation(pivot: Vec3, axis: Vec3, degrees: number): Mat {
  const [x, y, z] = axis;
  const t = (degrees * Math.PI) / 180;
  const c = Math.cos(t);
  const s = Math.sin(t);
  const C = 1 - c;
  const r = [
    [c + x * x * C, x * y * C - z * s, x * z * C + y * s],
    [y * x * C + z * s, c + y * y * C, y * z * C - x * s],
    [z * x * C - y * s, z * y * C + x * s, c + z * z * C],
  ];
  const [px, py, pz] = pivot;
  const tr = r.map((row, i) => pivot[i] - (row[0] * px + row[1] * py + row[2] * pz));
  return [...r[0], tr[0], ...r[1], tr[1], ...r[2], tr[2], 0, 0, 0, 1];
}

export function translation(x: number, y: number, z: number): Mat {
  return [1, 0, 0, x, 0, 1, 0, y, 0, 0, 1, z, 0, 0, 0, 1];
}

export function apply(m: Mat, p: Vec3): Vec3 {
  const [x, y, z] = p;
  return [
    m[0] * x + m[1] * y + m[2] * z + m[3],
    m[4] * x + m[5] * y + m[6] * z + m[7],
    m[8] * x + m[9] * y + m[10] * z + m[11],
  ];
}

export function applyDir(m: Mat, v: Vec3): Vec3 {
  const [x, y, z] = v;
  return [m[0] * x + m[1] * y + m[2] * z, m[4] * x + m[5] * y + m[6] * z, m[8] * x + m[9] * y + m[10] * z];
}

export function dot(a: Vec3, b: Vec3): number {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

export function cross(a: Vec3, b: Vec3): Vec3 {
  return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
}

/** How far step k of n has folded when the whole sequence is at t (0..1). */
export function stepProgress(t: number, k: number, n: number): number {
  if (n <= 0) return 1;
  return Math.min(1, Math.max(0, t * n - k));
}

/** Each face's transform with the sequence at t (0 flat, 1 assembled). `shown` uses the shown
 *  angles and the glue lug's lift (the picture); false the target angles (the measurement). */
export function foldTransforms(scene: FoldScene, t: number, shown = true): Map<string, Mat> {
  const n = scene.steps.length;
  const progress = new Map<string, number>();
  scene.steps.forEach((ids, k) => ids.forEach((id) => progress.set(id, stepProgress(t, k, n))));
  const byChild = new Map(scene.hinges.map((h) => [h.child, h]));
  const out = new Map<string, Mat>();
  const world = (id: string, depth: number): Mat => {
    const hit = out.get(id);
    if (hit) return hit;
    const h = byChild.get(id);
    let m = IDENTITY;
    if (h && depth < 1000) {
      const k = progress.get(h.id) ?? 1;
      const angle = (shown ? h.shown_angle : h.target_angle) * h.sign * k;
      m = matMul(world(h.parent, depth + 1), rotation(h.pivot, h.axis, angle));
      const lift = shown ? (h.shown_lift ?? 0) : 0;
      if (lift) m = matMul(m, translation(0, 0, lift * k));
    }
    out.set(id, m);
    return m;
  };
  for (const f of scene.faces) world(f.id, 0);
  return out;
}

/** The flat frame to a y-up world (three.js): x right, y the box's up, z toward the viewer. */
export function worldBasis(up: Vec3, front: Vec3): Mat {
  const r = cross(up, front);
  return [...r, 0, ...up, 0, ...front, 0, 0, 0, 0, 1];
}

/** The folded points of a scene (or its assembled set), in the world frame: for fitting the camera. */
export function worldPoints(scene: FoldScene, t: number, assembled = false): Vec3[] {
  const pts: Vec3[] = [];
  if (assembled && scene.assembly) {
    const w = worldBasis(scene.assembly.up, scene.assembly.front);
    for (const p of scene.assembly.pieces)
      for (const m of p.transforms) {
        const mm = matMul(w, m);
        for (const [x, y] of p.outline) pts.push(apply(mm, [x, y, 0]));
      }
    return pts;
  }
  const w = worldBasis(scene.up, scene.front);
  const mats = foldTransforms(scene, t);
  for (const f of scene.faces) {
    const mm = matMul(w, mats.get(f.id) ?? IDENTITY);
    for (const [x, y] of f.outline) pts.push(apply(mm, [x, y, 0]));
  }
  return pts;
}

export function bounds(pts: Vec3[]): { min: Vec3; max: Vec3 } {
  const min: Vec3 = [Infinity, Infinity, Infinity];
  const max: Vec3 = [-Infinity, -Infinity, -Infinity];
  for (const p of pts)
    for (let i = 0; i < 3; i++) {
      min[i] = Math.min(min[i], p[i]);
      max[i] = Math.max(max[i], p[i]);
    }
  return { min, max };
}

export interface ReadoutLine {
  text: string;
  /** head: the measurement; muted: context and explained readings; warn: a difference nothing explains. */
  tone: "head" | "muted" | "warn";
  title?: string;
}

/** The 3D view's corner readout: the folded inside size the engine measured, against the request, with
 *  each difference said plainly (the standard's own allowance under rigid folds, or one to check). */
export function foldReadout(scene: FoldScene): ReadoutLine[] {
  const m = scene.measured;
  const board = `${scene.board} · CAL ${fmtIn(scene.caliper)} in`;
  if (scene.kind === "partition") {
    const o = m.set_outside_in;
    return [
      { text: o ? `Set outside ${fmtIn(o.length)} × ${fmtIn(o.width)} × ${fmtIn(o.height)} in` : "Partition set", tone: "head" },
      { text: `${board} · not calibrated`, tone: "muted" },
    ];
  }
  const show = (v: number | null | undefined) => (v === null || v === undefined ? "?" : fmtIn(v));
  const ins = m.inside_in;
  const lines: ReadoutLine[] = [
    { text: `Folded inside ${show(ins?.length)} × ${show(ins?.width)} × ${show(ins?.depth)} in`, tone: "head" },
  ];
  const req = m.requested_in;
  if (req) lines.push({ text: `Requested ${show(req.length)} × ${show(req.width)} × ${show(req.depth)} in`, tone: "muted" });
  for (const r of m.readings ?? [])
    lines.push({ text: r.summary.charAt(0).toUpperCase() + r.summary.slice(1), tone: r.explained ? "muted" : "warn", title: r.text });
  if (m.open?.length) lines.push({ text: `Open ${m.open.includes("up") ? "top: depth to the open edge" : "side"}`, tone: "muted" });
  lines.push({ text: `${board} · fold model, provisional`, tone: "muted" });
  return lines;
}
