/** The import and cut fixture in the app (engine fixture.py, docs/IMPORT-FIXTURE.md): which rule
 *  codes can be recorded, the record a Save sends, and the read-back in rows. */
import type { FixtureReadBack, RuleCode } from "./protocol.ts";

/** What the designer can record, keyed as the engine keys Settings.rule_codes. */
export const RULE_CODE_KEYS: { key: string; label: string; pointage?: boolean }[] = [
  { key: "cf2.perforation", label: "CF2 perforation" },
  { key: "cf2.reverse_crease", label: "CF2 reverse crease" },
  { key: "cf2.partial_cut", label: "CF2 partial cut" },
  { key: "cf2.mixed_pointage", label: "CF2 3 pt cut", pointage: true },
  { key: "cf2.arc_direction", label: "CF2 arc flag, clockwise" },
  { key: "dxf.perforation", label: "Table perforation colour" },
  { key: "dxf.reverse_crease", label: "Table reverse crease colour" },
  { key: "dxf.partial_cut", label: "Table partial cut colour" },
];

/** One row being edited: text as typed. */
export interface CodeDraft {
  code: string;
  pointage: string;
  note: string;
  verified: boolean;
}

export function draftsFrom(codes: Record<string, RuleCode> | undefined): Record<string, CodeDraft> {
  const out: Record<string, CodeDraft> = {};
  for (const { key } of RULE_CODE_KEYS) {
    const c = codes?.[key];
    out[key] = {
      code: c?.code === null || c?.code === undefined ? "" : String(c.code),
      pointage: c?.pointage === null || c?.pointage === undefined ? "" : String(c.pointage),
      note: c?.note ?? "",
      verified: c?.verified ?? false,
    };
  }
  return out;
}

/** The rule_codes a Save sends, or null when nothing changed. An entry the designer changed is dated
 *  today; an emptied entry (no code, note or tick) is dropped. A code must be a whole number. */
export function codesUpdate(
  before: Record<string, RuleCode> | undefined,
  drafts: Record<string, CodeDraft>,
  today: string,
): Record<string, RuleCode> | null {
  const was = draftsFrom(before);
  const out: Record<string, RuleCode> = {};
  let changed = false;
  for (const { key, label } of RULE_CODE_KEYS) {
    const d = drafts[key];
    const same =
      d.code.trim() === was[key].code &&
      d.pointage.trim() === was[key].pointage &&
      d.note.trim() === was[key].note &&
      d.verified === was[key].verified;
    if (!same) changed = true;
    const code = d.code.trim();
    if (code && !/^\d{1,3}$/.test(code)) throw new Error(`${label}: the code must be a whole number`);
    const pt = d.pointage.trim();
    if (pt && !(Number(pt) > 0 && Number(pt) <= 12)) throw new Error(`${label}: pointage is in points (2, 3, ...)`);
    if (!code && !pt && !d.note.trim() && !d.verified) continue;
    out[key] = {
      code: code ? Number(code) : null,
      pointage: pt ? Number(pt) : null,
      note: d.note.trim(),
      date: same ? (before?.[key]?.date ?? "") : today,
      verified: d.verified,
    };
  }
  return changed ? out : null;
}

/** The read-back as rows: each test item and what the file carried for it. */
export function readBackRows(r: FixtureReadBack): { item: string; text: string }[] {
  const list = (v: unknown) => (Array.isArray(v) && v.length ? v.join(", ") : "—");
  return Object.entries(r.items).map(([item, e]) => ({
    item,
    text:
      r.format === "cf2"
        ? `code ${list(e.codes)} · ${list(e.pointages)} pt · ${Number(e.lines ?? 0)} lines, ${Number(e.arcs ?? 0)} arcs` +
          (Array.isArray(e.arc_flags) && e.arc_flags.length ? ` · arc flag ${list(e.arc_flags)}` : "")
        : `${list(e.entities)} · colour ${list(e.colours)} · layer ${list(e.layers)}`,
  }));
}
