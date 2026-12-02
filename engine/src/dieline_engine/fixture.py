"""The import and cut fixture (docs/DESIGN-SYSTEM.md, phase 2; docs/IMPORT-FIXTURE.md).

Before a perforation, a reverse crease, a partial cut or mixed pointage can be
exported, the codes they need must be proved on the receiving equipment:
imported into ArtiosCAD and cut on the sample table. This module writes the
test sheet for that, a CF2 and a sample-table DXF, plus the checklist the
designer follows, and reads back the CF2 and DXF the designer exports from
ArtiosCAD after retyping the test lines, so the codes come from ArtiosCAD
itself, never from a guess.

Nothing here unblocks an export. The codes the designer confirms are recorded
in the settings (`rule_codes`, each `verified: false` until they say
otherwise) and shown with the capability table; wiring them into the writers
is a separate, reviewed change once real codes are in hand.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .cf2 import write_cf2
from .dxf import write_dxf
from .geometry import Dieline, Line, LineType, Operation, Point
from .rules import PERF_CUT, PERF_TIE, RuleSpec

NAME = "dieline-import-fixture"
BLANK = (14.0, 10.0)  # inches


@dataclass(frozen=True, slots=True)
class Item:
    id: str
    what: str
    centre: Point  # inches from the sheet's lower-left corner
    box: tuple[float, float, float, float]  # where its lines are, for reading a file back
    cf2: str  # what the fixture's CF2 writes for it
    dxf: str  # what the fixture's DXF writes for it
    confirm: str  # what the designer checks


ITEMS: list[Item] = [
    Item(
        "T1",
        "Obround hole 3 5/8 x 1 3/8 (the File_Box_1 handhole), cut 2 pt",
        (2.5, 8.0),
        (0.6, 7.2, 4.4, 8.8),
        "cut (code 1) lines and two half-round arcs",
        "colour 1 lines and arcs",
        "a closed hole with round ends, the right size, no gaps at the joins",
    ),
    Item(
        "T2",
        "Circle 1 1/2 dia, cut 2 pt",
        (6.0, 8.0),
        (5.1, 7.1, 6.9, 8.9),
        "two half arcs (a full circle as CF2 carries it)",
        "one CIRCLE, colour 1",
        "one round hole, 1 1/2 across",
    ),
    Item(
        "T3",
        "D-shape, round side to the RIGHT (arc counter-clockwise)",
        (8.875, 8.0),
        (8.4, 7.1, 9.4, 8.9),
        "a line and a counter-clockwise arc",
        "a line and an ARC, colour 1",
        "the round side faces right, as drawn here",
    ),
    Item(
        "T4",
        "D-shape, round side to the LEFT (its mirror: arc clockwise)",
        (12.125, 8.0),
        (11.6, 7.1, 12.6, 8.9),
        "a line and a clockwise arc",
        "a line and an ARC, colour 1",
        "the round side faces left; if it faces right, the CF2 arc direction flag is read the other way",
    ),
    Item(
        "T5",
        "Perforation 3/16 cut / 3/16 tie, 5 in long",
        (3.5, 6.0),
        (0.9, 5.9, 6.1, 6.1),
        "one line, candidate code 3",
        "dashed cuts, colour 1 (3/16 on, 3/16 off)",
        "ArtiosCAD: which line type it imported as; the table: the dashes cut through and the ties hold",
    ),
    Item(
        "T6",
        "Reverse crease, 5 in long",
        (10.5, 6.0),
        (7.9, 5.9, 13.1, 6.1),
        "code 2 (no reverse code is known yet: expect a normal crease)",
        "left out (no table colour known)",
        "ArtiosCAD: what it imported as; then retype it as a reverse crease and export (step 4)",
    ),
    Item(
        "T7",
        "Partial cut (cut-score), 5 in long",
        (3.5, 4.0),
        (0.9, 3.9, 6.1, 4.1),
        "one line, candidate code 4",
        "left out (no table colour known)",
        "ArtiosCAD: what it imported as; the table operator: which tool and colour does a partial cut",
    ),
    Item(
        "T8",
        "Crease 2 pt, 5 in long (control)",
        (10.5, 4.0),
        (7.9, 3.9, 13.1, 4.1),
        "code 2",
        "colour 2",
        "a normal crease, as every standard has",
    ),
    Item(
        "T9",
        "Rectangle hole 2 x 1, cut 3 pt (mixed pointage)",
        (3.5, 2.0),
        (2.4, 1.4, 4.6, 2.6),
        "code 1 at 3 pt (everything else is 2 pt)",
        "colour 1 (DXF carries no pointage)",
        "ArtiosCAD: the hole's rule is 3 pt while the outline stays 2 pt",
    ),
    Item(
        "T10",
        "Rectangle hole 2 x 1, cut 2 pt (control)",
        (10.5, 2.0),
        (9.4, 1.4, 11.6, 2.6),
        "code 1 at 2 pt",
        "colour 1",
        "a plain hole",
    ),
]


def build() -> Dieline:
    """The fixture sheet: a 14 x 10 in cut rectangle holding the test items."""
    d = Dieline(NAME, "in")
    W, H = BLANK
    d.add_op(Operation("outline", "outline", closed=True))
    d.add_polyline([(0.0, 0.0), (W, 0.0), (W, H), (0.0, H)], LineType.CUT, closed=True, op="outline")

    def hole(oid: str, rule: RuleSpec | None = None) -> str:
        return d.add_op(Operation(oid, "hole", closed=True, rule=rule))

    # T1 obround
    cx, cy, w, h = 2.5, 8.0, 3.625, 1.375
    r, a = h / 2, w / 2 - h / 2
    op = hole("T1")
    d.add_line((cx + a, cy + r), (cx - a, cy + r), LineType.CUT, op)
    d.add_arc((cx - a, cy + r), (cx - a, cy - r), (cx - a, cy), False, LineType.CUT, op=op)
    d.add_line((cx - a, cy - r), (cx + a, cy - r), LineType.CUT, op)
    d.add_arc((cx + a, cy - r), (cx + a, cy + r), (cx + a, cy), False, LineType.CUT, op=op)
    # T2 circle
    d.add_arc((6.75, 8.0), (6.75, 8.0), (6.0, 8.0), False, LineType.CUT, True, hole("T2"))
    # T3 / T4: mirror images, so the arc direction flag shows
    x3, x4, rr = 8.5, 12.5, 0.75
    op = hole("T3")
    d.add_line((x3, cy + rr), (x3, cy - rr), LineType.CUT, op)
    d.add_arc((x3, cy - rr), (x3, cy + rr), (x3, cy), False, LineType.CUT, op=op)
    op = hole("T4")
    d.add_line((x4, cy + rr), (x4, cy - rr), LineType.CUT, op)
    d.add_arc((x4, cy - rr), (x4, cy + rr), (x4, cy), True, LineType.CUT, op=op)
    # T5-T8 rule lines
    perf = RuleSpec("perforation", cut=PERF_CUT, tie=PERF_TIE)
    d.add_line(
        (1.0, 6.0), (6.0, 6.0), LineType.PERFORATION, d.add_op(Operation("T5", "perf", open_ends="free", rule=perf))
    )
    rev = RuleSpec("crease", side="reverse")
    d.add_line((8.0, 6.0), (13.0, 6.0), LineType.CREASE, d.add_op(Operation("T6", "score", open_ends="free", rule=rev)))
    part = RuleSpec("cut_score")
    d.add_line((1.0, 4.0), (6.0, 4.0), LineType.SCORE, d.add_op(Operation("T7", "score", open_ends="free", rule=part)))
    d.add_line((8.0, 4.0), (13.0, 4.0), LineType.CREASE, d.add_op(Operation("T8", "score", open_ends="free")))
    # T9 / T10 rectangles, 3 pt and 2 pt
    for oid, x, pt in (("T9", 3.5, 3.0), ("T10", 10.5, None)):
        op = hole(oid, RuleSpec("cut", pointage=pt) if pt else None)
        d.add_polyline([(x - 1, 1.5), (x + 1, 1.5), (x + 1, 2.5), (x - 1, 2.5)], LineType.CUT, closed=True, op=op)
    d.meta = {"fixture": True, "items": [i.id for i in ITEMS]}
    return d


def dxf_version(d: Dieline) -> Dieline:
    """The sample-table copy: the perforation as 3/16 dashed cuts, and without the reverse crease and
    the partial cut (the table has no colour known for them)."""
    out = Dieline(d.name, d.units, [], dict(d.meta), dict(d.ops))
    for s in d.segments:
        if s.op in ("T6", "T7"):
            continue
        if s.op == "T5" and isinstance(s, Line):
            length = s.length
            ux, uy = (s.end[0] - s.start[0]) / length, (s.end[1] - s.start[1]) / length
            t = 0.0
            while t < length - 1e-9:
                e = min(t + PERF_CUT, length)
                out.add_line(
                    (s.start[0] + ux * t, s.start[1] + uy * t),
                    (s.start[0] + ux * e, s.start[1] + uy * e),
                    LineType.CUT,
                    "T5",
                )
                t = e + PERF_TIE
            continue
        out.segments.append(s)
    return out


def write(folder: Path) -> dict[str, Any]:
    """Write the fixture CF2, DXF and checklist into `folder` (made if needed). Returns their paths."""
    folder.mkdir(parents=True, exist_ok=True)
    d = build()
    files = {
        "cf2": folder / f"{NAME}.cf2",
        "dxf": folder / f"{NAME}.dxf",
        "checklist": folder / f"{NAME}-checklist.md",
    }
    # Written directly, not through the export pipeline: these rules are blocked there until confirmed.
    files["cf2"].write_text(write_cf2(d), encoding="ascii", newline="")
    files["dxf"].write_text(write_dxf(dxf_version(d)), encoding="ascii", newline="")
    files["checklist"].write_text(checklist(), encoding="utf-8")
    return {"files": {k: str(v) for k, v in files.items()}, "items": [i.id for i in ITEMS]}


# ------------------------------------------------------------------ reading back what ArtiosCAD wrote


def _item_at(p: Point) -> str | None:
    for it in ITEMS:
        x0, y0, x1, y1 = it.box
        if x0 - 0.05 <= p[0] <= x1 + 0.05 and y0 - 0.05 <= p[1] <= y1 + 0.05:
            return it.id
    return None


def read_back_cf2(text: str) -> dict[str, Any]:
    """Each test item's CF2 records as ArtiosCAD wrote them: line-type code, pointage and, for arcs,
    the direction flag. Records are matched to items by position (inches from the lower-left corner
    of the sheet's outline), so export the sheet without moving it."""
    scale: float | None = None
    recs: list[tuple[str, list[str]]] = []
    for raw in text.splitlines():
        row = raw.strip()
        if row in ("UM", "UI"):
            scale = 1 / 25.4 if row == "UM" else 1.0
        elif re.fullmatch(r"U[A-Z]", row):
            raise ValueError(f"unrecognised CF2 unit marker {row!r}: only UM (millimetres) and UI (inches) are read")
        if row.startswith(("L,", "A,")):
            if scale is None:
                raise ValueError("the CF2 has lines before any unit marker (UM or UI), so its units aren't known")
            recs.append((row[0], row.split(",")))
    pts: list[tuple[str, str, str, Point, str | None]] = []
    for kind, f in recs:
        try:
            pt, code = f[1], f[2]
            x, y = float(f[4]) * scale, float(f[5]) * scale
            flag = f[10] if kind == "A" and len(f) > 10 else None
        except (IndexError, ValueError):
            continue
        pts.append((kind, pt, code, (x, y), flag))
    if not pts:
        raise ValueError("no L or A records in that file: is it a CF2?")
    xs = [p[3][0] for p in pts]
    ys = [p[3][1] for p in pts]
    ox, oy = min(xs), min(ys)  # the outline's lower-left corner
    out: dict[str, Any] = {i.id: {"lines": 0, "arcs": 0, "codes": [], "pointages": [], "arc_flags": []} for i in ITEMS}
    unmatched = 0
    for kind, pt, code, (x, y), flag in pts:
        iid = _item_at((x - ox, y - oy))
        if iid is None:
            unmatched += 1
            continue
        e = out[iid]
        e["lines" if kind == "L" else "arcs"] += 1
        for key, v in (("codes", code), ("pointages", pt)):
            if v not in e[key]:
                e[key].append(v)
        if flag is not None and flag not in e["arc_flags"]:
            e["arc_flags"].append(flag)
    return {"format": "cf2", "items": out, "unmatched_records": unmatched}


def read_back_dxf(text: str) -> dict[str, Any]:
    """Each test item's DXF entities as written: entity type, layer and colour (sample table)."""
    lines = text.splitlines()
    pairs = [(lines[i].strip(), lines[i + 1].strip()) for i in range(0, len(lines) - 1, 2)]
    ents: list[dict[str, str]] = []
    section = None
    cur: dict[str, str] | None = None
    for code, value in pairs:
        if code == "0":
            if cur is not None:
                ents.append(cur)
                cur = None
            if value in ("LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE", "SPLINE") and section == "ENTITIES":
                cur = {"type": value}
            continue
        if code == "2" and cur is None:
            section = value
        elif cur is not None and code in ("8", "62", "10", "20") and code not in cur:
            cur[code] = value
    if cur is not None:
        ents.append(cur)
    pts = []
    for e in ents:
        try:
            pts.append((e, (float(e["10"]), float(e["20"]))))
        except (KeyError, ValueError):
            continue
    if not pts:
        raise ValueError("no entities with coordinates in that file: is it a DXF?")
    ox, oy = min(p[1][0] for p in pts), min(p[1][1] for p in pts)
    out: dict[str, Any] = {i.id: {"entities": [], "colours": [], "layers": []} for i in ITEMS}
    unmatched = 0
    for e, (x, y) in pts:
        # A CIRCLE's point is its centre, still inside the item's box.
        iid = _item_at((x - ox, y - oy))
        if iid is None:
            unmatched += 1
            continue
        o = out[iid]
        if e["type"] not in o["entities"]:
            o["entities"].append(e["type"])
        for key, v in (("colours", e.get("62", "BYLAYER")), ("layers", e.get("8", "0"))):
            if v not in o[key]:
                o[key].append(v)
    return {"format": "dxf", "items": out, "unmatched_entities": unmatched}


def read_back(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="latin-1")
    if path.suffix.lower() == ".cf2":
        return read_back_cf2(text)
    if path.suffix.lower() == ".dxf":
        return read_back_dxf(text)
    raise ValueError("read back a .cf2 or .dxf exported from ArtiosCAD")


# ------------------------------------------------------------------ recorded codes

# What the designer can record (Settings.rule_codes), keyed "<target>.<rule>".
CODE_KEYS = (
    "cf2.perforation",
    "cf2.reverse_crease",
    "cf2.partial_cut",
    "cf2.mixed_pointage",
    "cf2.arc_direction",
    "dxf.perforation",
    "dxf.reverse_crease",
    "dxf.partial_cut",
)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def validate_codes(raw: Any) -> dict[str, dict[str, Any]]:
    """Recorded codes, checked. Each entry: code (an int, or null when the target has none), an
    optional pointage and note, the date, and verified (false unless the designer says it is)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("rule_codes must be an object keyed like cf2.perforation")
    out: dict[str, dict[str, Any]] = {}
    for key, v in raw.items():
        if key not in CODE_KEYS:
            raise ValueError(f"rule_codes has no entry {key!r}; entries: {', '.join(CODE_KEYS)}")
        if not isinstance(v, dict) or set(v) - {"code", "pointage", "note", "date", "verified"}:
            raise ValueError(f"rule_codes.{key} takes code, pointage, note, date and verified")
        code = v.get("code")
        if code is not None and (isinstance(code, bool) or not isinstance(code, int) or not 0 <= code <= 999):
            raise ValueError(f"rule_codes.{key}.code must be a whole number (or null)")
        pt = v.get("pointage")
        if pt is not None and (isinstance(pt, bool) or not isinstance(pt, (int, float)) or not 0 < pt <= 12):
            raise ValueError(f"rule_codes.{key}.pointage must be in points")
        note = v.get("note", "")
        if not isinstance(note, str) or len(note) > 500:
            raise ValueError(f"rule_codes.{key}.note must be a short text")
        date = v.get("date", "")
        if date and (not isinstance(date, str) or not _DATE.fullmatch(date)):
            raise ValueError(f"rule_codes.{key}.date must be YYYY-MM-DD")
        verified = v.get("verified", False)
        if not isinstance(verified, bool):
            raise ValueError(f"rule_codes.{key}.verified must be true or false")
        out[key] = {"code": code, "pointage": pt, "note": note, "date": date, "verified": verified}
    return out


# ------------------------------------------------------------------ the checklist


def checklist() -> str:
    """The checklist the designer follows (also docs/IMPORT-FIXTURE.md)."""
    rows = "\n".join(
        f"| {i.id} | {i.what} | {i.centre[0]:g}, {i.centre[1]:g} | {i.cf2} | {i.dxf} | {i.confirm} |" for i in ITEMS
    )
    return f"""# Import and cut fixture checklist

The fixture proves which codes ArtiosCAD and the AOLCUT sample table need for
the rules the app can draw but doesn't export yet: perforation, reverse crease,
partial cut (cut-score) and mixed pointage, plus round and mirrored arcs.
Until the codes are confirmed here, those exports stay blocked.

In the app, open Settings, then the import and cut test section, and click
**Write import test files**. It writes three files into the export folder's
`import-fixture` folder and shows where: `{NAME}.cf2`, `{NAME}.dxf` and this
checklist. The sheet is a
{BLANK[0]:g} x {BLANK[1]:g} in cut rectangle. Positions below are the item's
centre, in inches from the sheet's lower-left corner, as seen in ArtiosCAD
after import.

| Item | What | Centre (x, y) | Written in the CF2 | Written in the DXF | Confirm |
|---|---|---|---|---|---|
{rows}

## 1. Import the CF2 into ArtiosCAD

1. Open `{NAME}.cf2` with the shop's CF2 import (the default tuning).
2. For each item, use Info on one of its lines and write down the line type
   and pointage ArtiosCAD shows. Check the shapes against the Confirm column.
3. T3 and T4 must be mirror images: T3's round side to the right, T4's to the
   left. If they're the same way round, stop: the arc direction flag is read the
   other way, and that must be fixed before any arc is trusted.
4. Fold nothing; this sheet is only for line types.

## 2. Retype the test lines in ArtiosCAD and export

1. Change T5 to the shop's 3/16 x 3/16 perforation rule, T6 to a reverse
   crease, T7 to a partial cut (cut-score) and T9 to a 3 pt cut. Leave
   everything else as imported. Don't move anything.
2. Export it as CF2 (the same tuning) and as the sample-table DXF (Artios DXF -
   Inch), as `{NAME}-artios.cf2` and `{NAME}-artios.dxf`.
3. In the app (Settings, import and cut test), click **Read back ArtiosCAD
   export…** and pick each file. It lists each item's codes, pointages and arc
   direction flags (CF2) or entity types, layers and colours (DXF), straight
   from ArtiosCAD's own files. A CF2 must say its units (UI or UM); any other
   unit marker is refused rather than guessed.

## 3. Cut the DXF on the sample table

1. Cut `{NAME}.dxf` (the app's) on scrap of a known board, then
   `{NAME}-artios.dxf`.
2. Check: T1-T4 and T9-T10 drop out cleanly with no nicks at the joins; T5's
   dashes cut through and its ties hold; T8 creases.
3. Ask the operator which colour or layer the table uses for a perforation, a
   partial cut and a reverse crease (if it can make one at all), and whether
   it creases from one side only.

## 4. Record the codes

In Settings, under **Confirmed codes**, enter each value with a note of where
it came from (CF2 perforation, reverse crease and partial cut codes; the 3 pt
cut's pointage; the CF2 arc flag for clockwise; the table's colours for a
perforation, reverse crease and partial cut) and click Save. Changed entries
are dated. Leave **confirmed** unticked until the sheet has both imported and
cut correctly. Recording a code doesn't unblock anything by itself: the
exporters are changed to use it in a reviewed change, and the capability table
is marked verified then.
"""
