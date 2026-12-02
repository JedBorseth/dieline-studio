"""Dimensioned Spec / Approval Sheet generator (PDF and SVG).

Produces one US Letter Landscape (11 x 8.5 in) engineering approval drawing per
part containing:

- Scaled flat dieline (true vector lines & circular arcs, colored/dashed by rule type)
- Overall blank dimensions and panel/score dimension chains formatted as fractions
  to 1/16 in (or mm for metric parts)
- Face labels (P1..P4, GL) and flute direction arrow
- Specification summary: style/standard name, inside dimensions, blank size & area,
  board code & caliper, flute direction, quantity, rule lengths
- Features & artwork list (flagging agent-drawn artwork)
- Optional small 3D folded view rendered via a zero-dependency hook when
  `fold_scene` (built by the parallel 3D worker) is present on the dieline or
  supplied via `fold_hook`
- Engineering title block: design name, RL/job number (if set), date, revision,
  part id/label, scale, and "NOT CALIBRATED" / provisional notices

PDF output is built purely in Python using `pypdf` (already a dependency,
BSD-3-Clause) with Base-14 Type1 Helvetica fonts and Flate-compressed vector
content streams.
"""

from __future__ import annotations

import io
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from xml.sax.saxutils import escape as _xml_escape

from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
)

from . import rules
from .geometry import Dieline, Line, LineType, Point
from .sheet_layout import part_flute_axis

# Page geometry: US Letter Landscape (11 x 8.5 in = 792 x 612 pt).
PAGE_W = 792.0
PAGE_H = 612.0
BORDER = 24.0

# Layout regions in PDF coordinates (origin bottom-left, y up, points).
TITLE_H = 74.0
SIDEBAR_W = 216.0
DRAW_X0 = BORDER + 10.0
DRAW_Y0 = BORDER + TITLE_H + 10.0
DRAW_X1 = PAGE_W - BORDER - SIDEBAR_W - 10.0
DRAW_Y1 = PAGE_H - BORDER - 10.0

SIDE_X0 = PAGE_W - BORDER - SIDEBAR_W
SIDE_Y0 = BORDER + TITLE_H
SIDE_X1 = PAGE_W - BORDER
SIDE_Y1 = PAGE_H - BORDER

_RL_RE = re.compile(r"(?<![A-Za-z0-9])((?:RL|FD)\d{2,4}-\d{3,6})(?![A-Za-z0-9])", re.IGNORECASE)

FoldHook = Callable[[Dieline], dict[str, object] | None]


# ------------------------------------------------------------------ formatting


def fmt_frac16(x: float, units: str = "in") -> str:
    """Format a length as mixed fractions rounded to the nearest 1/16 in (app convention),
    or clean decimals in mm for metric designs."""
    if units == "mm":
        s = f"{x:.1f}".rstrip("0").rstrip(".")
        return f"{s} mm"
    if x < 0:
        return "-" + fmt_frac16(-x, units)
    sixteenths = round(x * 16)
    whole, rem = divmod(sixteenths, 16)
    if rem == 0:
        return f'{whole}"'
    num, den = rem, 16
    while num % 2 == 0:
        num //= 2
        den //= 2
    if whole:
        return f'{whole} {num}/{den}"'
    return f'{num}/{den}"'


def extract_rl_number(*candidates: str | None) -> str | None:
    """Extract an R&L / Fusion Dies job number (e.g. RL26-0771, FD26-0123) if present."""
    for text in candidates:
        if not text:
            continue
        m = _RL_RE.search(text)
        if m:
            return m.group(1).upper()
    return None


# ------------------------------------------------------------------ 3D fold hook


@dataclass(frozen=True, slots=True)
class FoldedPoly:
    """One painter's-ordered shaded 3D face projected into [0, 1] x [0, 1]."""

    pts: list[Point]
    holes: list[list[Point]]
    fill_rgb: tuple[float, float, float]
    edges: list[tuple[Point, Point, str]]  # (p0, p1, "cut"|"crease")


@dataclass(frozen=True, slots=True)
class FoldedSketch:
    """2D projected 3D folded view (normalized to [0, 1] x [0, 1])."""

    edges: list[tuple[Point, Point, str]]  # (p0, p1, style: "outer"|"crease")
    polys: list[FoldedPoly] = field(default_factory=list)
    note: str | None = None


def _iso_project(p: tuple[float, float, float]) -> Point:
    x, y, z = p
    c30 = 0.8660254037844386
    s30 = 0.5
    return ((x - y) * c30, z + (x + y) * s30)


def _normalize_2d_edges(raw: list[tuple[Point, Point, str]]) -> FoldedSketch | None:
    if not raw:
        return None
    xs = [p[0] for a, b, _ in raw for p in (a, b)]
    ys = [p[1] for a, b, _ in raw for p in (a, b)]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    span = max(xmax - xmin, ymax - ymin, 1e-6)
    ox = (span - (xmax - xmin)) / 2
    oy = (span - (ymax - ymin)) / 2
    norm = [
        (
            ((a[0] - xmin + ox) / span, (a[1] - ymin + oy) / span),
            ((b[0] - xmin + ox) / span, (b[1] - ymin + oy) / span),
            kind,
        )
        for a, b, kind in raw
    ]
    return FoldedSketch(edges=norm)


def _project_fold3d_scene(scene: dict[str, object], fold: float = 1.0) -> FoldedSketch | None:
    """Project a `fold3d.fold_scene` dict into painter's-ordered shaded 2D vector polygons."""
    from . import fold3d, render  # noqa: PLC0415

    polys3d = render._folded_polygons(scene, fold)
    if not polys3d:
        return None
    # Front-right isometric view from above (same camera as render.render_folded_png).
    cam = (1.0, -1.35, 1.05)
    cn = math.sqrt(fold3d.dot(cam, cam))
    c = (cam[0] / cn, cam[1] / cn, cam[2] / cn)
    r = fold3d.cross((0.0, 0.0, 1.0), c)
    rl = math.sqrt(fold3d.dot(r, r))
    r = (r[0] / rl, r[1] / rl, r[2] / rl)
    u = fold3d.cross(c, r)

    raw_pts = [(fold3d.dot(p, r), fold3d.dot(p, u)) for poly in polys3d for p in poly["pts"]]
    xs, ys = [p[0] for p in raw_pts], [p[1] for p in raw_pts]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    span = max(xmax - xmin, ymax - ymin, 1e-6)
    ox = (span - (xmax - xmin)) / 2.0
    oy = (span - (ymax - ymin)) / 2.0

    def proj(p: tuple[float, float, float]) -> Point:
        return ((fold3d.dot(p, r) - xmin + ox) / span, (fold3d.dot(p, u) - ymin + oy) / span)

    light = (0.35, -0.55, 0.76)
    bias = 0.2 * max(xmax - xmin, ymax - ymin)

    def order(q: dict[str, object]) -> float:
        pts_q = q["pts"]
        depth = sum(fold3d.dot(p, c) for p in pts_q) / len(pts_q)  # type: ignore[arg-type,operator]
        layer = int(q["layer"])  # type: ignore[arg-type]
        if layer:
            facing_out = fold3d.dot(q["normal"], c) * int(q["outside_sign"]) > 0  # type: ignore[arg-type]
            depth += bias * layer * (1 if facing_out else -1)
        return depth

    folded_polys: list[FoldedPoly] = []
    all_edges: list[tuple[Point, Point, str]] = []
    for poly in sorted(polys3d, key=order):
        facing = fold3d.dot(poly["normal"], c)
        base = poly["front"] if facing > 0 else poly["back"]
        shade = 0.68 + 0.32 * abs(fold3d.dot(poly["normal"], light))
        rgb = (
            min(1.0, (base[0] * shade) / 255.0),
            min(1.0, (base[1] * shade) / 255.0),
            min(1.0, (base[2] * shade) / 255.0),
        )
        pts2 = [proj(p) for p in poly["pts"]]
        holes2 = [[proj(p) for p in hole] for hole in poly["holes"]]
        edges2 = [(proj(a), proj(b), str(kind)) for a, b, kind in poly["edges"]]
        for hole in holes2:
            for i in range(len(hole)):
                edges2.append((hole[i], hole[(i + 1) % len(hole)], "cut"))
        folded_polys.append(FoldedPoly(pts=pts2, holes=holes2, fill_rgb=rgb, edges=edges2))
        all_edges.extend(edges2)

    return FoldedSketch(edges=all_edges, polys=folded_polys)


def extract_fold_view(
    dieline: Dieline,
    fold_hook: FoldHook | None = None,
    params: object | None = None,
) -> FoldedSketch | None:
    """Build the 3D folded view for the spec sheet's FOLDED VIEW (3D) box.

    Checks, in order:
    1. Explicit `fold_hook(dieline)` callable if provided.
    2. `dieline.extras.get("fold_scene")` if already attached to the dieline.
    3. `fold3d.fold_scene` (built from `dieline.faces`, using `params` when supplied
       or a minimal board/style shim otherwise).

    Falls back cleanly to None when the part has no face map or can't be folded.
    """
    scene: object | None = None
    if fold_hook is not None:
        scene = fold_hook(dieline)
    if scene is None:
        scene = dieline.extras.get("fold_scene")
    if scene is None and dieline.faces is not None:
        try:
            from . import fold3d  # noqa: PLC0415

            fold_params = params
            if fold_params is None:
                board_code = dieline.meta.get("board")
                if isinstance(board_code, str) and board_code:
                    # Without PartitionParams.set, fold the single piece rather than requesting assembly.
                    st = dieline.meta.get("style")
                    fold_params = SimpleNamespace(board=board_code, style="piece" if st == "partition-slotted" else st)
            if fold_params is not None:
                scene = fold3d.fold_scene(fold_params, dieline)
        except Exception:
            scene = None
    if not isinstance(scene, dict):
        return None

    # Native `fold3d.fold_scene` payload (has "faces" and "hinges").
    if isinstance(scene.get("faces"), list) and isinstance(scene.get("hinges"), list):
        try:
            sketch = _project_fold3d_scene(scene)
            if sketch is not None:
                return sketch
        except Exception:
            return None

    raw_2d: list[tuple[Point, Point, str]] = []
    # Shape 1: pre-projected 2D segments {"segments_2d": [[[x0,y0],[x1,y1]], ...]}
    segs_2d = scene.get("segments_2d")
    if isinstance(segs_2d, list):
        for item in segs_2d:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                a, b = item[0], item[1]
                kind = str(item[2]) if len(item) > 2 else "outer"
                raw_2d.append(((float(a[0]), float(a[1])), (float(b[0]), float(b[1])), kind))
    # Shape 2: 3D edges {"edges": [{"a": [x,y,z], "b": [x,y,z], "kind"?: ...}]}
    edges_3d = scene.get("edges")
    if not raw_2d and isinstance(edges_3d, list):
        for e in edges_3d:
            if isinstance(e, dict) and "a" in e and "b" in e:
                a = e["a"]
                b = e["b"]
                kind = str(e.get("kind", "outer"))
                raw_2d.append(
                    (
                        _iso_project((float(a[0]), float(a[1]), float(a[2]))),
                        _iso_project((float(b[0]), float(b[1]), float(b[2]))),
                        kind,
                    )
                )
    # Shape 3: 3D panels {"panels": [{"vertices": [[x,y,z], ...]}]}
    panels_3d = scene.get("panels")
    if not raw_2d and isinstance(panels_3d, list):
        for panel in panels_3d:
            verts = panel.get("vertices") if isinstance(panel, dict) else None
            if isinstance(verts, list) and len(verts) >= 3:
                pts2 = [_iso_project((float(v[0]), float(v[1]), float(v[2]))) for v in verts]
                for i in range(len(pts2)):
                    raw_2d.append((pts2[i], pts2[(i + 1) % len(pts2)], "outer"))

    return _normalize_2d_edges(raw_2d)


# ------------------------------------------------------------------ drawing model


@dataclass(slots=True)
class DimChain:
    """One linear dimension span (x0..x1 at y, or y0..y1 at x)."""

    axis: str  # "x" or "y"
    start: float
    end: float
    offset: float  # perpendicular position in dieline units
    label: str
    overall: bool = False


@dataclass(slots=True)
class SpecDrawing:
    """Shared structured representation rendered identically to both PDF and SVG."""

    dieline: Dieline
    design_name: str
    part_id: str
    part_label: str
    quantity: int
    rl_number: str | None
    date_str: str
    revision: int | None
    piece_no: str | None
    style_name: str
    board_code: str
    board_note: str
    inside_dims: str
    blank_dims: str
    flute_axis: str  # "x" or "y"
    flute_label: str
    calibrated: bool
    unverified_rules: list[str]
    notices: list[str]
    spec_rows: list[tuple[str, str]]
    features_list: list[str]
    dims: list[DimChain]
    face_labels: list[tuple[Point, str]]
    folded: FoldedSketch | None
    bounds: tuple[float, float, float, float]
    scale_pt_per_unit: float
    origin_pt: Point  # PDF point where dieline (xmin, ymin) maps


def _score_chains(d: Dieline) -> list[DimChain]:
    """Build overall blank + horizontal/vertical score-to-score dimension chains."""
    xmin, ymin, xmax, ymax = d.bounds()
    bw, bh = xmax - xmin, ymax - ymin
    units = d.units
    chains: list[DimChain] = []

    # Overall blank dimensions (top for width, left for height).
    chains.append(DimChain("x", xmin, xmax, ymax, fmt_frac16(bw, units), overall=True))
    chains.append(DimChain("y", ymin, ymax, xmin, fmt_frac16(bh, units), overall=True))

    # Extract distinct vertical score X positions and horizontal score Y positions.
    vx: list[float] = [xmin, xmax]
    hy: list[float] = [ymin, ymax]
    for s in d.segments:
        if not isinstance(s, Line):
            continue
        if s.type == LineType.CREASE:
            if abs(s.start[0] - s.end[0]) < 1e-4 and s.length > 0.2:
                vx.append(s.start[0])
            if abs(s.start[1] - s.end[1]) < 1e-4 and s.length > 0.2:
                hy.append(s.start[1])

    # For slotted partitions (no creases), dimension slot centres along X.
    slots = d.meta.get("slots_in")
    if len(vx) == 2 and isinstance(slots, list) and slots:
        for sl in slots:
            if isinstance(sl, dict) and "centre" in sl:
                vx.append(xmin + float(sl["centre"]))

    def _dedup(vals: list[float], tol: float = 0.02) -> list[float]:
        out: list[float] = []
        for v in sorted(vals):
            if not out or v - out[-1] > tol:
                out.append(v)
        return out

    xs = _dedup(vx)
    ys = _dedup(hy)
    if len(xs) > 2:
        for a, b in zip(xs, xs[1:]):
            if b - a > 0.05:
                chains.append(DimChain("x", a, b, ymin, fmt_frac16(b - a, units), overall=False))
    if len(ys) > 2:
        for a, b in zip(ys, ys[1:]):
            if b - a > 0.05:
                chains.append(DimChain("y", a, b, xmax, fmt_frac16(b - a, units), overall=False))
    return chains


def _face_labels(d: Dieline) -> list[tuple[Point, str]]:
    """Extract clean panel labels (GL, P1..P4, base/top/walls) from the dieline's FaceMap."""
    fm = d.faces
    if fm is None or not hasattr(fm, "faces"):
        return []
    out: list[tuple[Point, str]] = []
    for fid, face in fm.faces.items():  # type: ignore[attr-defined]
        kind = getattr(face, "kind", "")
        if fid == "glue_lug":
            lbl = "GL"
        elif kind in ("body", "base") or fid in ("P1", "P2", "P3", "P4", "base", "top", "piece"):
            lbl = fid
        else:
            continue
        poly = getattr(face, "polygon", None)
        if isinstance(poly, list) and len(poly) >= 3:
            cx = sum(p[0] for p in poly) / len(poly)
            cy = sum(p[1] for p in poly) / len(poly)
            out.append(((cx, cy), lbl))
        elif hasattr(face, "to_flat") and hasattr(face, "width") and hasattr(face, "height"):
            cx = getattr(face, "centre_x", 0.0) or (face.width / 2.0)
            out.append((face.to_flat((cx, face.height / 2.0)), lbl))
    return out


def _unverified_production_rules(dieline: Dieline) -> list[str]:
    """Return distinct drawn rule types that are unverified or unsupported for CF2/DXF production."""
    used = rules.rules_used(dieline)
    flagged: list[str] = []
    seen: set[str] = set()
    for r in used:
        cf2_status, _ = rules.capability("cf2", r)
        dxf_status, _ = rules.capability("dxf", r)
        if cf2_status != rules.VERIFIED or dxf_status != rules.VERIFIED:
            word = rules._kind_word(r)
            if word not in seen:
                seen.add(word)
                flagged.append(word)
    points = {r.pointage for r in used if r.kind != "annotation"}
    if len(points) > 1:
        listed = "/".join(f"{p:g}" for p in sorted(points))
        label = f"mixed pointage ({listed} pt)"
        if label not in seen:
            seen.add(label)
            flagged.append(label)
    return flagged


def build_spec_drawing(
    dieline: Dieline,
    *,
    design_name: str | None = None,
    part_id: str = "p1",
    part_label: str | None = None,
    quantity: int = 1,
    rl_number: str | None = None,
    date_str: str | None = None,
    revision: int | None = None,
    piece_no: str | None = None,
    fold_hook: FoldHook | None = None,
    params: object | None = None,
) -> SpecDrawing:
    """Assemble all dimensions, metadata, notices and layout geometry for one part's spec sheet."""
    meta = dieline.meta
    units = dieline.units
    xmin, ymin, xmax, ymax = dieline.bounds()
    bw, bh = max(xmax - xmin, 1e-4), max(ymax - ymin, 1e-4)

    d_name = design_name or dieline.name
    p_label = part_label or str(meta.get("standard") or meta.get("style") or "Part")
    rl = rl_number or extract_rl_number(design_name, piece_no, dieline.name)
    dt = date_str or datetime.now(UTC).date().isoformat()

    style_name = str(meta.get("standard") or meta.get("style") or "Custom")
    if meta.get("style") == "partition-slotted":
        role = str(meta.get("role") or "piece")
        style_name = f"Slotted Partition ({role})"
    elif meta.get("style") == "builder":
        preset = meta.get("preset")
        preset_id = preset.get("id") if isinstance(preset, dict) else None
        style_name = f"Panel Builder ({preset_id})" if preset_id else "Panel Builder"
    if meta.get("modified_from"):
        style_name = f"{style_name} (modified)"

    board_code = str(meta.get("board") or "Unspecified")
    cal_in = meta.get("cal_in")
    board_src = str(meta.get("board_source") or "")
    board_bits = [board_code]
    if isinstance(cal_in, (int, float)) and cal_in > 0:
        board_bits.append(f"CAL {fmt_frac16(float(cal_in), 'in')}")
    if board_src and board_src != "artioscad":
        board_bits.append(f"({board_src})")
    board_note = " ".join(board_bits)

    # Inside dimensions string (fractions to 1/16).
    inside = meta.get("inside_in")
    if isinstance(inside, dict) and {"length", "width", "depth"} <= inside.keys():
        inside_dims = (
            f"{fmt_frac16(float(inside['length']), 'in')} x "
            f"{fmt_frac16(float(inside['width']), 'in')} x "
            f"{fmt_frac16(float(inside['depth']), 'in')}"
        )
    elif isinstance(meta.get("piece_in"), dict):
        pc = meta["piece_in"]
        inside_dims = f"Piece {fmt_frac16(float(pc['length']), 'in')} x {fmt_frac16(float(pc['height']), 'in')}"  # type: ignore[index]
    elif isinstance(meta.get("outside_in"), dict) and {"x", "y", "z"} <= meta["outside_in"].keys():  # type: ignore[union-attr]
        out_in = meta["outside_in"]
        inside_dims = (
            f"Outside {fmt_frac16(float(out_in['x']), 'in')} x "  # type: ignore[index]
            f"{fmt_frac16(float(out_in['y']), 'in')} x "  # type: ignore[index]
            f"{fmt_frac16(float(out_in['z']), 'in')}"  # type: ignore[index]
        )
    else:
        inside_dims = "N/A (custom)"

    blank_dims = f"{fmt_frac16(bw, units)} x {fmt_frac16(bh, units)}"
    flute_axis = part_flute_axis(dieline)
    flute_label = "Vertical (Y)" if flute_axis == "y" else "Horizontal (X)"

    calibrated = bool(meta.get("calibrated", False))
    unverified_rules = _unverified_production_rules(dieline)
    notices: list[str] = []
    if unverified_rules:
        notices.append(f"UNVERIFIED FOR CF2/DXF PRODUCTION: {', '.join(unverified_rules)} (CAD/DXF export blocked).")
    if not calibrated:
        notices.append("NOT CALIBRATED: Verify allowances & scorelines before production.")
    if board_src and board_src != "artioscad":
        notices.append(f"Board {board_code} values are {board_src}; confirm in ArtiosCAD.")

    # Overrides, features & artwork list.
    features_list: list[str] = []
    for ov in dieline.extras.get("overrides") or []:  # type: ignore[union-attr]
        od = ov.to_dict() if hasattr(ov, "to_dict") else (ov if isinstance(ov, dict) else {})
        oid = od.get("id", "")
        lbl = od.get("label") or od.get("kind", "override")
        summ = od.get("summary") or od.get("reason") or ""
        tag = " [STALE]" if od.get("status") == "stale" else ""
        features_list.append(f"{oid} {lbl}{tag}: {summ}".strip(": "))
    for f in dieline.extras.get("features") or []:  # type: ignore[union-attr]
        fd = f.to_dict() if hasattr(f, "to_dict") else (f if isinstance(f, dict) else {})
        fid = fd.get("id", "")
        lbl = fd.get("label") or fd.get("kind", "feature")
        summ = fd.get("summary") or fd.get("reason") or ""
        status = fd.get("status", "ok")
        tag = " [STALE]" if status == "stale" else ""
        features_list.append(f"{fid} {lbl}{tag}: {summ}".strip(": "))
    has_agent_art = False
    for a in dieline.extras.get("artwork") or []:  # type: ignore[union-attr]
        ad = a.to_dict() if hasattr(a, "to_dict") else (a if isinstance(a, dict) else {})
        aid = ad.get("id", "")
        lbl = ad.get("label") or ad.get("kind", "artwork")
        prov = ad.get("provenance", "")
        if ad.get("agent_drawn"):
            has_agent_art = True
            prov = "AGENT-DRAWN"
        summ = ad.get("summary") or ""
        features_list.append(f"{aid} {lbl} ({prov}): {summ}".strip(": "))
    if has_agent_art:
        notices.append("Contains agent-drawn artwork: verify geometry before cutting.")
    if features_list and any(not calibrated for _ in [0]):
        pass

    # Specification table rows.
    spec_rows: list[tuple[str, str]] = [
        ("Style", style_name),
        ("Inside Dims", inside_dims),
        ("Blank Size", blank_dims),
        ("Board", board_note),
        ("Flute", flute_label),
        ("Quantity", f"{quantity} per design" + (f" (Piece {piece_no})" if piece_no else "")),
    ]
    if isinstance(meta.get("blank_area_sqft"), (int, float)):
        spec_rows.append(("Blank Area", f"{float(meta['blank_area_sqft']):.2f} sq ft"))
    rl_len = meta.get("rule_length_in")
    if isinstance(rl_len, dict) and rl_len:
        parts_r = [f'{k} {float(v):.1f}"' for k, v in rl_len.items()]
        spec_rows.append(("Rule Length", ", ".join(parts_r)))
    opts = meta.get("options")
    if isinstance(opts, dict) and opts:
        # Show non-default / key options compactly so the sidebar has ample room for features.
        interesting = [
            f"{k}={v}"
            for k, v in sorted(opts.items())
            if v is not None and (k in ("order", "closure", "top_flaps", "bottom_flaps", "use"))
        ]
        if interesting:
            spec_rows.append(("Options", ", ".join(interesting)))

    # Compute drawing viewport fit (leaving margins inside DRAW_X0..X1, DRAW_Y0..Y1 for dimension lines).
    dim_pad_l = 58.0
    dim_pad_r = 54.0
    dim_pad_t = 34.0
    dim_pad_b = 34.0
    avail_w = max((DRAW_X1 - DRAW_X0) - dim_pad_l - dim_pad_r, 40.0)
    avail_h = max((DRAW_Y1 - DRAW_Y0) - dim_pad_t - dim_pad_b, 40.0)
    scale = min(avail_w / bw, avail_h / bh)
    drawn_w = bw * scale
    drawn_h = bh * scale
    ox = DRAW_X0 + dim_pad_l + (avail_w - drawn_w) / 2.0
    oy = DRAW_Y0 + dim_pad_b + (avail_h - drawn_h) / 2.0

    chains = _score_chains(dieline)
    faces = _face_labels(dieline)
    folded = extract_fold_view(dieline, fold_hook=fold_hook, params=params)

    return SpecDrawing(
        dieline=dieline,
        design_name=d_name,
        part_id=part_id,
        part_label=p_label,
        quantity=quantity,
        rl_number=rl,
        date_str=dt,
        revision=revision,
        piece_no=piece_no,
        style_name=style_name,
        board_code=board_code,
        board_note=board_note,
        inside_dims=inside_dims,
        blank_dims=blank_dims,
        flute_axis=flute_axis,
        flute_label=flute_label,
        calibrated=calibrated,
        unverified_rules=unverified_rules,
        notices=notices,
        spec_rows=spec_rows,
        features_list=features_list,
        dims=chains,
        face_labels=faces,
        folded=folded,
        bounds=(xmin, ymin, xmax, ymax),
        scale_pt_per_unit=scale,
        origin_pt=(ox, oy),
    )


# ------------------------------------------------------------------ arc -> cubic Bezier


def _arc_to_cubics(cx: float, cy: float, r: float, a0: float, sweep: float) -> list[tuple[Point, Point, Point]]:
    """Split a circular arc into cubic Bezier segments (<= 90 deg each).
    Returns list of (cp1, cp2, end_pt) tuples starting from (cx + r*cos(a0), cy + r*sin(a0))."""
    n = max(1, int(math.ceil(abs(sweep) / (math.pi / 2))))
    da = sweep / n
    k = (4.0 / 3.0) * math.tan(da / 4.0)
    out: list[tuple[Point, Point, Point]] = []
    cur = a0
    for _ in range(n):
        nxt = cur + da
        c0, s0 = math.cos(cur), math.sin(cur)
        c1, s1 = math.cos(nxt), math.sin(nxt)
        p0 = (cx + r * c0, cy + r * s0)
        p3 = (cx + r * c1, cy + r * s1)
        p1 = (p0[0] - k * r * s0, p0[1] + k * r * c0)
        p2 = (p3[0] + k * r * s1, p3[1] - k * r * c1)
        out.append((p1, p2, p3))
        cur = nxt
    return out


# ------------------------------------------------------------------ PDF renderer (pypdf)


def _pdf_ascii(text: str) -> str:
    """Escape text for PDF Type1 WinAnsi literal string (...)."""
    clean = (
        text.replace("\u00d7", "x")
        .replace("\u2014", "-")
        .replace("\u2013", "-")
        .replace("\u2022", "*")
        .replace("\u00b0", " deg")
        .replace("\u2248", "~")
        .replace("\u2191", "^")
        .replace("\u2192", "->")
    )
    safe = clean.encode("latin-1", errors="replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap_text(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        if not cur:
            cur = w[:max_chars]
        elif len(cur) + 1 + len(w) <= max_chars:
            cur = f"{cur} {w}"
        else:
            lines.append(cur)
            cur = w[:max_chars]
    if cur:
        lines.append(cur)
    return lines or [text[:max_chars]]


class _PdfCanvas:
    """Minimal vector PDF content-stream builder (coordinates in pt, origin bottom-left)."""

    def __init__(self) -> None:
        self.ops: list[str] = []

    def stroke_rgb(self, r: float, g: float, b: float) -> None:
        self.ops.append(f"{r:.3f} {g:.3f} {b:.3f} RG")

    def fill_rgb(self, r: float, g: float, b: float) -> None:
        self.ops.append(f"{r:.3f} {g:.3f} {b:.3f} rg")

    def line_width(self, w: float) -> None:
        self.ops.append(f"{w:.3f} w")

    def dash(self, pattern: tuple[float, ...] = ()) -> None:
        if not pattern:
            self.ops.append("[] 0 d")
        else:
            self.ops.append("[" + " ".join(f"{v:.2f}" for v in pattern) + "] 0 d")

    def line(self, x0: float, y0: float, x1: float, y1: float) -> None:
        self.ops.append(f"{x0:.2f} {y0:.2f} m {x1:.2f} {y1:.2f} l S")

    def rect(self, x: float, y: float, w: float, h: float, *, fill: bool = False, stroke: bool = True) -> None:
        op = "B" if (fill and stroke) else ("f" if fill else "S")
        self.ops.append(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re {op}")

    def fill_polygon(self, outer: list[Point], holes: list[list[Point]] | None = None) -> None:
        if len(outer) < 3:
            return
        parts = [f"{outer[0][0]:.2f} {outer[0][1]:.2f} m"]
        parts.extend(f"{p[0]:.2f} {p[1]:.2f} l" for p in outer[1:])
        parts.append("h")
        for hole in holes or ():
            if len(hole) < 3:
                continue
            parts.append(f"{hole[0][0]:.2f} {hole[0][1]:.2f} m")
            parts.extend(f"{p[0]:.2f} {p[1]:.2f} l" for p in hole[1:])
            parts.append("h")
        parts.append("f*")
        self.ops.append(" ".join(parts))

    def arc(self, cx: float, cy: float, r: float, a0: float, sweep: float) -> None:
        sx, sy = cx + r * math.cos(a0), cy + r * math.sin(a0)
        parts = [f"{sx:.2f} {sy:.2f} m"]
        for cp1, cp2, ep in _arc_to_cubics(cx, cy, r, a0, sweep):
            parts.append(f"{cp1[0]:.2f} {cp1[1]:.2f} {cp2[0]:.2f} {cp2[1]:.2f} {ep[0]:.2f} {ep[1]:.2f} c")
        parts.append("S")
        self.ops.append(" ".join(parts))

    def text(self, x: float, y: float, s: str, size: float = 8.0, *, bold: bool = False, mono: bool = False) -> None:
        font = "/F3" if mono else ("/F2" if bold else "/F1")
        self.ops.append(f"BT {font} {size:.2f} Tf {x:.2f} {y:.2f} Td ({_pdf_ascii(s)}) Tj ET")

    def text_centered(self, cx: float, y: float, s: str, size: float = 8.0, *, bold: bool = False) -> None:
        # Helvetica average glyph width ~ 0.52 * size
        est_w = len(s) * size * 0.50
        self.text(cx - est_w / 2.0, y, s, size, bold=bold)

    def arrow_head(self, tip: Point, dx: float, dy: float, size: float = 4.5) -> None:
        L = math.hypot(dx, dy)
        if L <= 1e-9:
            return
        ux, uy = dx / L, dy / L
        bx, by = tip[0] - ux * size, tip[1] - uy * size
        px, py = -uy * (size * 0.42), ux * (size * 0.42)
        self.ops.append(f"{tip[0]:.2f} {tip[1]:.2f} m {bx + px:.2f} {by + py:.2f} l {bx - px:.2f} {by - py:.2f} l f")

    def to_bytes(self) -> bytes:
        return ("\n".join(self.ops) + "\n").encode("latin-1")


_PDF_COLOURS: dict[LineType, tuple[float, float, float]] = {
    LineType.CUT: (0.08, 0.08, 0.08),
    LineType.CREASE: (0.12, 0.35, 0.85),
    LineType.PERFORATION: (0.85, 0.45, 0.0),
    LineType.SCORE: (0.0, 0.55, 0.30),
    LineType.ANNOTATION: (0.55, 0.55, 0.55),
}
_PDF_DASHES: dict[LineType, tuple[float, ...]] = {
    LineType.CUT: (),
    LineType.CREASE: (4.0, 2.5),
    LineType.PERFORATION: (2.0, 2.0),
    LineType.SCORE: (3.0, 1.5),
    LineType.ANNOTATION: (1.5, 1.5),
}


def render_spec_pdf(drawing: SpecDrawing) -> bytes:
    """Render `SpecDrawing` as a crisp vector PDF using `pypdf`."""
    c = _PdfCanvas()
    xmin, ymin, xmax, ymax = drawing.bounds
    sc = drawing.scale_pt_per_unit
    ox, oy = drawing.origin_pt

    def pt(p: Point) -> Point:
        return (ox + (p[0] - xmin) * sc, oy + (p[1] - ymin) * sc)

    # 1. Outer page frame & structural dividers.
    c.stroke_rgb(0.15, 0.15, 0.15)
    c.line_width(1.2)
    c.dash()
    c.rect(BORDER, BORDER, PAGE_W - 2 * BORDER, PAGE_H - 2 * BORDER)
    # Title block top divider.
    c.line_width(0.9)
    c.line(BORDER, BORDER + TITLE_H, PAGE_W - BORDER, BORDER + TITLE_H)
    # Sidebar left divider.
    c.line(SIDE_X0, BORDER + TITLE_H, SIDE_X0, PAGE_H - BORDER)

    # 2. Uncalibrated / Provisional watermark banner inside top-left of drawing area.
    if not drawing.calibrated:
        c.fill_rgb(0.99, 0.94, 0.85)
        c.stroke_rgb(0.80, 0.45, 0.05)
        c.line_width(0.6)
        c.rect(DRAW_X0, DRAW_Y1 - 16, 215, 16, fill=True, stroke=True)
        c.fill_rgb(0.65, 0.30, 0.0)
        c.text(DRAW_X0 + 6, DRAW_Y1 - 11.5, "NOT CALIBRATED - PROVISIONAL APPROVAL SHEET", 7.2, bold=True)

    # 3. Draw flat dieline segments (creases first, cuts on top).
    for seg in sorted(drawing.dieline.segments, key=lambda s: s.type == LineType.CUT):
        if seg.type == LineType.ANNOTATION:
            continue
        col = _PDF_COLOURS.get(seg.type, (0.2, 0.2, 0.2))
        c.stroke_rgb(*col)
        c.dash(_PDF_DASHES.get(seg.type, ()))
        c.line_width(0.95 if seg.type == LineType.CUT else 0.7)
        if isinstance(seg, Line):
            a, b = pt(seg.start), pt(seg.end)
            c.line(a[0], a[1], b[0], b[1])
        else:
            cp = pt(seg.center)
            r_pt = seg.radius * sc
            a0 = math.atan2(seg.start[1] - seg.center[1], seg.start[0] - seg.center[0])
            c.arc(cp[0], cp[1], r_pt, a0, seg.sweep)

    # 4. Face labels (light grey inside panels).
    c.fill_rgb(0.45, 0.45, 0.45)
    for fp, lbl in drawing.face_labels:
        q = pt(fp)
        c.text_centered(q[0], q[1] - 3, lbl, 8.0, bold=True)

    # 5. Dimension lines (overall + score-to-score chains).
    c.dash()
    for dim in drawing.dims:
        c.stroke_rgb(0.25, 0.25, 0.25)
        c.fill_rgb(0.15, 0.15, 0.15)
        c.line_width(0.5)
        if dim.axis == "x":
            p0 = pt((dim.start, dim.offset))
            p1 = pt((dim.end, dim.offset))
            dy_off = 18.0 if dim.overall else -16.0
            y_line = p0[1] + dy_off
            ext_a = p0[1] + (3.0 if dim.overall else -3.0)
            ext_b = y_line + (4.0 if dim.overall else -4.0)
            c.line(p0[0], ext_a, p0[0], ext_b)
            c.line(p1[0], ext_a, p1[0], ext_b)
            c.line(p0[0], y_line, p1[0], y_line)
            if abs(p1[0] - p0[0]) > 14:
                c.arrow_head((p0[0], y_line), -1, 0, 3.8)
                c.arrow_head((p1[0], y_line), 1, 0, 3.8)
            txt_y = y_line + (3.0 if dim.overall else -9.0)
            c.text_centered((p0[0] + p1[0]) / 2.0, txt_y, dim.label, 7.5 if dim.overall else 6.5, bold=dim.overall)
        else:
            p0 = pt((dim.offset, dim.start))
            p1 = pt((dim.offset, dim.end))
            dx_off = -20.0 if dim.overall else 18.0
            x_line = p0[0] + dx_off
            ext_a = p0[0] + (-3.0 if dim.overall else 3.0)
            ext_b = x_line + (-4.0 if dim.overall else 4.0)
            c.line(ext_a, p0[1], ext_b, p0[1])
            c.line(ext_a, p1[1], ext_b, p1[1])
            c.line(x_line, p0[1], x_line, p1[1])
            if abs(p1[1] - p0[1]) > 14:
                c.arrow_head((x_line, p0[1]), 0, -1, 3.8)
                c.arrow_head((x_line, p1[1]), 0, 1, 3.8)
            mid_y = (p0[1] + p1[1]) / 2.0 - 2.5
            txt_x = x_line - (len(dim.label) * 3.8 + 4.0) if dim.overall else x_line + 4.0
            c.text(txt_x, mid_y, dim.label, 7.5 if dim.overall else 6.5, bold=dim.overall)

    # 6. Flute direction arrow (top-right inside drawing area).
    fx, fy = DRAW_X1 - 38.0, DRAW_Y1 - 24.0
    c.stroke_rgb(0.10, 0.35, 0.72)
    c.fill_rgb(0.10, 0.35, 0.72)
    c.line_width(1.0)
    c.dash()
    if drawing.flute_axis == "y":
        c.line(fx, fy - 18, fx, fy + 10)
        c.arrow_head((fx, fy + 10), 0, 1, 4.5)
        c.arrow_head((fx, fy - 18), 0, -1, 4.5)
        c.text_centered(fx, fy - 28, "FLUTE (Y)", 6.5, bold=True)
    else:
        c.line(fx - 16, fy - 4, fx + 16, fy - 4)
        c.arrow_head((fx + 16, fy - 4), 1, 0, 4.5)
        c.arrow_head((fx - 16, fy - 4), -1, 0, 4.5)
        c.text_centered(fx, fy - 16, "FLUTE (X)", 6.5, bold=True)

    # Legend at bottom-left of drawing area.
    c.fill_rgb(0.35, 0.35, 0.35)
    c.text(
        DRAW_X0,
        DRAW_Y0 + 2,
        "LINE KEY:  Solid Black = Cut  |  Blue Dashed = Crease  |  Orange = Perf  |  Green = Score",
        6.5,
    )

    # 7. Right Sidebar: Specifications, Features, 3D Folded View hook, Notices.
    sy = SIDE_Y1 - 14.0
    sx = SIDE_X0 + 8.0
    c.fill_rgb(0.12, 0.12, 0.12)
    c.text(sx, sy, "SPECIFICATIONS", 8.5, bold=True)
    sy -= 4.0
    c.stroke_rgb(0.75, 0.75, 0.75)
    c.line_width(0.5)
    c.line(sx, sy, SIDE_X1 - 8.0, sy)
    sy -= 12.0

    for key, val in drawing.spec_rows:
        c.fill_rgb(0.42, 0.42, 0.42)
        c.text(sx, sy, key, 7.0, bold=True)
        c.fill_rgb(0.10, 0.10, 0.10)
        for line in _wrap_text(val, 26):
            c.text(sx + 56.0, sy, line, 7.2)
            sy -= 10.0
        sy -= 1.5

    # Features & Artwork section.
    sy -= 4.0
    c.fill_rgb(0.12, 0.12, 0.12)
    c.text(sx, sy, "FEATURES & ARTWORK", 8.0, bold=True)
    sy -= 4.0
    c.stroke_rgb(0.75, 0.75, 0.75)
    c.line(sx, sy, SIDE_X1 - 8.0, sy)
    sy -= 11.0
    if drawing.features_list:
        c.fill_rgb(0.15, 0.15, 0.15)
        for feat in drawing.features_list[:6]:
            for line in _wrap_text(f"- {feat}", 38):
                if sy < SIDE_Y0 + 135:
                    break
                c.text(sx, sy, line, 6.8)
                sy -= 9.0
    else:
        c.fill_rgb(0.45, 0.45, 0.45)
        c.text(sx, sy, "None", 7.0)
        sy -= 10.0

    # Folded 3D View box (hook-driven).
    fold_h = 84.0 if drawing.unverified_rules else 92.0
    fold_y0 = SIDE_Y0 + (46.0 if drawing.unverified_rules else 36.0)
    fold_w = SIDEBAR_W - 16.0
    c.stroke_rgb(0.70, 0.70, 0.70)
    c.fill_rgb(0.98, 0.98, 0.99)
    c.line_width(0.6)
    c.rect(sx, fold_y0, fold_w, fold_h, fill=True, stroke=True)
    c.fill_rgb(0.30, 0.30, 0.30)
    c.text(sx + 5, fold_y0 + fold_h - 11, "FOLDED VIEW (3D)", 6.8, bold=True)
    if drawing.folded is not None:
        inner_pad = 10.0
        box_w = fold_w - 2 * inner_pad
        box_h = fold_h - 20.0
        side_len = min(box_w, box_h)
        fx0 = sx + (fold_w - side_len) / 2.0
        fy0 = fold_y0 + 5.0
        c.line_width(0.65)
        if drawing.folded.polys:
            for poly in drawing.folded.polys:
                c.fill_rgb(*poly.fill_rgb)
                outer = [(fx0 + p[0] * side_len, fy0 + p[1] * side_len) for p in poly.pts]
                holes = [[(fx0 + p[0] * side_len, fy0 + p[1] * side_len) for p in h] for h in poly.holes]
                c.fill_polygon(outer, holes)
                for a, b, kind in poly.edges:
                    if kind == "crease":
                        c.stroke_rgb(0.12, 0.35, 0.85)
                        c.dash((2.2, 1.4))
                    else:
                        c.stroke_rgb(0.16, 0.13, 0.11)
                        c.dash()
                    c.line(fx0 + a[0] * side_len, fy0 + a[1] * side_len, fx0 + b[0] * side_len, fy0 + b[1] * side_len)
        else:
            for a, b, kind in drawing.folded.edges:
                if kind == "crease":
                    c.stroke_rgb(0.12, 0.35, 0.85)
                    c.dash((2.5, 1.5))
                else:
                    c.stroke_rgb(0.10, 0.10, 0.10)
                    c.dash()
                c.line(fx0 + a[0] * side_len, fy0 + a[1] * side_len, fx0 + b[0] * side_len, fy0 + b[1] * side_len)
        c.dash()
    else:
        c.fill_rgb(0.50, 0.50, 0.50)
        c.text(sx + 8, fold_y0 + fold_h / 2 - 3, "Available when 3D fold scene is attached", 6.5)

    # Notices / unverified production rules box at bottom of sidebar (directly above approval block).
    if drawing.unverified_rules:
        box_h = 38.0
        box_y0 = SIDE_Y0 + 4.0
        c.fill_rgb(1.0, 0.94, 0.92)
        c.stroke_rgb(0.75, 0.18, 0.12)
        c.line_width(0.6)
        c.rect(sx, box_y0, fold_w, box_h, fill=True, stroke=True)
        c.fill_rgb(0.68, 0.10, 0.08)
        ny = box_y0 + box_h - 9.0
        c.text(sx + 4, ny, "UNVERIFIED FOR CF2/DXF PRODUCTION:", 6.0, bold=True)
        ny -= 8.5
        rules_str = ", ".join(drawing.unverified_rules) + " (CAD/DXF export blocked)"
        for line in _wrap_text(rules_str, 37)[:3]:
            if ny < box_y0 + 2.5:
                break
            c.text(sx + 4, ny, line, 6.0)
            ny -= 8.0
    elif drawing.notices:
        c.fill_rgb(0.65, 0.28, 0.0)
        ny = SIDE_Y0 + 26.0
        for note in drawing.notices[:2]:
            for line in _wrap_text(note, 38)[:2]:
                c.text(sx, ny, line, 6.2, bold=True)
                ny -= 8.0

    # 8. Title Block (bottom strip across full width).
    tb_y0 = BORDER
    tb_y1 = BORDER + TITLE_H
    tb_w = PAGE_W - 2 * BORDER
    col1 = BORDER + tb_w * 0.36
    col2 = BORDER + tb_w * 0.62
    col3 = BORDER + tb_w * 0.82
    c.stroke_rgb(0.20, 0.20, 0.20)
    c.line_width(0.7)
    c.dash()
    for cx_div in (col1, col2, col3):
        c.line(cx_div, tb_y0, cx_div, tb_y1)
    c.line(col1, tb_y0 + TITLE_H / 2, PAGE_W - BORDER, tb_y0 + TITLE_H / 2)

    # Cell 1: Design Name + Part Label
    c.fill_rgb(0.45, 0.45, 0.45)
    c.text(BORDER + 8, tb_y1 - 12, "DESIGN / PART", 6.5, bold=True)
    c.fill_rgb(0.08, 0.08, 0.08)
    c.text(BORDER + 8, tb_y1 - 28, drawing.design_name[:42], 11.0, bold=True)
    c.fill_rgb(0.25, 0.25, 0.25)
    c.text(BORDER + 8, tb_y1 - 43, f"Part: {drawing.part_id} ({drawing.part_label})  |  Qty: {drawing.quantity}", 8.0)
    status_stamp = "STATUS: NOT CALIBRATED (PROVISIONAL)" if not drawing.calibrated else "STATUS: CALIBRATED"
    c.fill_rgb(0.68, 0.25, 0.0) if not drawing.calibrated else c.fill_rgb(0.10, 0.48, 0.20)
    c.text(BORDER + 8, tb_y0 + 10, status_stamp, 7.2, bold=True)

    # Cell 2 top: RL / Job Number
    c.fill_rgb(0.45, 0.45, 0.45)
    c.text(col1 + 8, tb_y1 - 12, "RL / JOB NUMBER", 6.5, bold=True)
    c.fill_rgb(0.08, 0.08, 0.08)
    c.text(col1 + 8, tb_y1 - 28, drawing.rl_number or "Not assigned", 9.5, bold=bool(drawing.rl_number))

    # Cell 2 bottom: Board & Units
    c.fill_rgb(0.45, 0.45, 0.45)
    c.text(col1 + 8, tb_y0 + TITLE_H / 2 - 12, "BOARD / UNITS", 6.5, bold=True)
    c.fill_rgb(0.08, 0.08, 0.08)
    u_lbl = "Inches (1/16)" if drawing.dieline.units == "in" else "Millimetres"
    c.text(col1 + 8, tb_y0 + 10, f"{drawing.board_code}  |  {u_lbl}", 8.0)

    # Cell 3 top: Date & Revision
    c.fill_rgb(0.45, 0.45, 0.45)
    c.text(col2 + 8, tb_y1 - 12, "DATE / REVISION", 6.5, bold=True)
    c.fill_rgb(0.08, 0.08, 0.08)
    rev_txt = f"Rev {drawing.revision}" if drawing.revision is not None else "Rev -"
    c.text(col2 + 8, tb_y1 - 28, f"{drawing.date_str}   ({rev_txt})", 8.5, bold=True)

    # Cell 3 bottom: Scale
    c.fill_rgb(0.45, 0.45, 0.45)
    c.text(col2 + 8, tb_y0 + TITLE_H / 2 - 12, "SCALE (DRAWING)", 6.5, bold=True)
    c.fill_rgb(0.08, 0.08, 0.08)
    pt_per_in = 72.0 if drawing.dieline.units == "in" else 72.0 / 25.4
    ratio = pt_per_in / max(drawing.scale_pt_per_unit, 1e-6)
    c.text(col2 + 8, tb_y0 + 10, f"1 : {ratio:.2f}  (Not to scale on print)", 7.5)

    # Cell 4 top/bottom: Approval sign-off
    if drawing.unverified_rules:
        c.fill_rgb(0.68, 0.10, 0.08)
        c.text(col3 + 8, tb_y1 - 12, "APPROVAL (CF2/DXF BLOCKED)", 6.0, bold=True)
    else:
        c.fill_rgb(0.45, 0.45, 0.45)
        c.text(col3 + 8, tb_y1 - 12, "CUSTOMER APPROVAL", 6.5, bold=True)
    c.fill_rgb(0.25, 0.25, 0.25)
    c.text(col3 + 8, tb_y1 - 29, "Sign: ___________________", 7.2)
    c.fill_rgb(0.45, 0.45, 0.45)
    c.text(col3 + 8, tb_y0 + TITLE_H / 2 - 12, "APPROVAL DATE", 6.5, bold=True)
    c.fill_rgb(0.25, 0.25, 0.25)
    c.text(col3 + 8, tb_y0 + 10, "Date: ___________________", 7.2)

    # Assemble PDF with pypdf.
    writer = PdfWriter()
    page = writer.add_blank_page(width=PAGE_W, height=PAGE_H)

    fonts = DictionaryObject(
        {
            NameObject("/F1"): DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                    NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
                }
            ),
            NameObject("/F2"): DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica-Bold"),
                    NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
                }
            ),
            NameObject("/F3"): DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Courier"),
                    NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
                }
            ),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})

    stream = DecodedStreamObject()
    stream.set_data(c.to_bytes())
    page[NameObject("/Contents")] = writer._add_object(stream)

    writer.add_metadata(
        {
            "/Title": f"Spec Sheet - {drawing.design_name} ({drawing.part_id})",
            "/Creator": "Dieline Studio",
            "/Subject": f"{drawing.style_name} | {drawing.board_code} | {drawing.blank_dims}",
        }
    )
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ SVG renderer


_SVG_COLOURS: dict[LineType, str] = {
    LineType.CUT: "#141414",
    LineType.CREASE: "#1f59d9",
    LineType.PERFORATION: "#d97300",
    LineType.SCORE: "#008c4d",
    LineType.ANNOTATION: "#8c8c8c",
}
_SVG_DASHES: dict[LineType, str] = {
    LineType.CUT: "",
    LineType.CREASE: "4,2.5",
    LineType.PERFORATION: "2,2",
    LineType.SCORE: "3,1.5",
    LineType.ANNOTATION: "1.5,1.5",
}


def render_spec_svg(drawing: SpecDrawing) -> str:
    """Render the exact same `SpecDrawing` as a standalone UTF-8 SVG document."""
    xmin, ymin, xmax, ymax = drawing.bounds
    sc = drawing.scale_pt_per_unit
    ox, oy = drawing.origin_pt

    def svg_y(pdf_y: float) -> float:
        return PAGE_H - pdf_y

    def pt(p: Point) -> Point:
        return (ox + (p[0] - xmin) * sc, svg_y(oy + (p[1] - ymin) * sc))

    e = _xml_escape
    el: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {PAGE_W:.0f} {PAGE_H:.0f}" '
        f'width="{PAGE_W:.0f}" height="{PAGE_H:.0f}" font-family="Helvetica, Arial, sans-serif">',
        f'<rect x="0" y="0" width="{PAGE_W:.0f}" height="{PAGE_H:.0f}" fill="#ffffff"/>',
        f'<rect x="{BORDER:.1f}" y="{BORDER:.1f}" width="{PAGE_W - 2 * BORDER:.1f}" '
        f'height="{PAGE_H - 2 * BORDER:.1f}" fill="none" stroke="#262626" stroke-width="1.2"/>',
        f'<line x1="{BORDER:.1f}" y1="{svg_y(BORDER + TITLE_H):.1f}" '
        f'x2="{PAGE_W - BORDER:.1f}" y2="{svg_y(BORDER + TITLE_H):.1f}" stroke="#262626" stroke-width="0.9"/>',
        f'<line x1="{SIDE_X0:.1f}" y1="{svg_y(PAGE_H - BORDER):.1f}" '
        f'x2="{SIDE_X0:.1f}" y2="{svg_y(BORDER + TITLE_H):.1f}" stroke="#262626" stroke-width="0.9"/>',
    ]

    if not drawing.calibrated:
        el.append(
            f'<rect x="{DRAW_X0:.1f}" y="{svg_y(DRAW_Y1):.1f}" width="215" height="16" '
            f'fill="#fdf0d9" stroke="#cc730d" stroke-width="0.6"/>'
        )
        el.append(
            f'<text x="{DRAW_X0 + 6:.1f}" y="{svg_y(DRAW_Y1 - 11.5):.1f}" font-size="7.2" '
            f'font-weight="bold" fill="#a64d00">NOT CALIBRATED - PROVISIONAL APPROVAL SHEET</text>'
        )

    # Dieline geometry.
    el.append('<g id="dieline">')
    for seg in sorted(drawing.dieline.segments, key=lambda s: s.type == LineType.CUT):
        if seg.type == LineType.ANNOTATION:
            continue
        col = _SVG_COLOURS.get(seg.type, "#333333")
        dash = _SVG_DASHES.get(seg.type, "")
        sw = 0.95 if seg.type == LineType.CUT else 0.7
        da = f' stroke-dasharray="{dash}"' if dash else ""
        if isinstance(seg, Line):
            a, b = pt(seg.start), pt(seg.end)
            el.append(
                f'<line x1="{a[0]:.2f}" y1="{a[1]:.2f}" x2="{b[0]:.2f}" y2="{b[1]:.2f}" stroke="{col}" stroke-width="{sw}"{da}/>'
            )
        else:
            r_pt = seg.radius * sc
            if seg.full_circle:
                cp = pt(seg.center)
                el.append(
                    f'<circle cx="{cp[0]:.2f}" cy="{cp[1]:.2f}" r="{r_pt:.2f}" fill="none" stroke="{col}" stroke-width="{sw}"{da}/>'
                )
            else:
                a, b = pt(seg.start), pt(seg.end)
                large = 1 if abs(seg.sweep) > math.pi else 0
                # In SVG y-down coordinates, PDF CCW (clockwise=False) becomes sweep=0, CW becomes sweep=1.
                sweep_flag = 1 if seg.clockwise else 0
                el.append(
                    f'<path d="M {a[0]:.2f} {a[1]:.2f} A {r_pt:.2f} {r_pt:.2f} 0 {large} {sweep_flag} {b[0]:.2f} {b[1]:.2f}" '
                    f'fill="none" stroke="{col}" stroke-width="{sw}"{da}/>'
                )
    el.append("</g>")

    # Face labels.
    el.append('<g id="faces" fill="#737373" font-size="8" font-weight="bold" text-anchor="middle">')
    for fp, lbl in drawing.face_labels:
        q = pt(fp)
        el.append(f'<text x="{q[0]:.2f}" y="{q[1] + 3:.2f}">{e(lbl)}</text>')
    el.append("</g>")

    # Dimension lines.
    el.append('<g id="dimensions" stroke="#404040" stroke-width="0.5" fill="#262626">')
    for dim in drawing.dims:
        fw = ' font-weight="bold"' if dim.overall else ""
        fs = 7.5 if dim.overall else 6.5
        if dim.axis == "x":
            p0 = pt((dim.start, dim.offset))
            p1 = pt((dim.end, dim.offset))
            dy_off = -18.0 if dim.overall else 16.0
            y_line = p0[1] + dy_off
            ext_a = p0[1] + (-3.0 if dim.overall else 3.0)
            ext_b = y_line + (-4.0 if dim.overall else 4.0)
            el.append(f'<line x1="{p0[0]:.2f}" y1="{ext_a:.2f}" x2="{p0[0]:.2f}" y2="{ext_b:.2f}"/>')
            el.append(f'<line x1="{p1[0]:.2f}" y1="{ext_a:.2f}" x2="{p1[0]:.2f}" y2="{ext_b:.2f}"/>')
            el.append(f'<line x1="{p0[0]:.2f}" y1="{y_line:.2f}" x2="{p1[0]:.2f}" y2="{y_line:.2f}"/>')
            txt_y = y_line + (-3.0 if dim.overall else 9.0)
            el.append(
                f'<text x="{(p0[0] + p1[0]) / 2:.2f}" y="{txt_y:.2f}" stroke="none" text-anchor="middle" '
                f'font-size="{fs}"{fw}>{e(dim.label)}</text>'
            )
        else:
            p0 = pt((dim.offset, dim.start))
            p1 = pt((dim.offset, dim.end))
            dx_off = -20.0 if dim.overall else 18.0
            x_line = p0[0] + dx_off
            ext_a = p0[0] + (-3.0 if dim.overall else 3.0)
            ext_b = x_line + (-4.0 if dim.overall else 4.0)
            el.append(f'<line x1="{ext_a:.2f}" y1="{p0[1]:.2f}" x2="{ext_b:.2f}" y2="{p0[1]:.2f}"/>')
            el.append(f'<line x1="{ext_a:.2f}" y1="{p1[1]:.2f}" x2="{ext_b:.2f}" y2="{p1[1]:.2f}"/>')
            el.append(f'<line x1="{x_line:.2f}" y1="{p0[1]:.2f}" x2="{x_line:.2f}" y2="{p1[1]:.2f}"/>')
            anchor = "end" if dim.overall else "start"
            tx = x_line - 4.0 if dim.overall else x_line + 4.0
            el.append(
                f'<text x="{tx:.2f}" y="{(p0[1] + p1[1]) / 2 + 2.5:.2f}" stroke="none" text-anchor="{anchor}" '
                f'font-size="{fs}"{fw}>{e(dim.label)}</text>'
            )
    el.append("</g>")

    # Flute arrow.
    fx, fy = DRAW_X1 - 38.0, svg_y(DRAW_Y1 - 24.0)
    el.append('<g id="flute" stroke="#1a59b8" fill="#1a59b8">')
    if drawing.flute_axis == "y":
        el.append(f'<line x1="{fx:.1f}" y1="{fy - 10:.1f}" x2="{fx:.1f}" y2="{fy + 18:.1f}" stroke-width="1.0"/>')
        el.append(
            f'<text x="{fx:.1f}" y="{fy + 28:.1f}" stroke="none" text-anchor="middle" font-size="6.5" font-weight="bold">FLUTE (Y)</text>'
        )
    else:
        el.append(
            f'<line x1="{fx - 16:.1f}" y1="{fy + 4:.1f}" x2="{fx + 16:.1f}" y2="{fy + 4:.1f}" stroke-width="1.0"/>'
        )
        el.append(
            f'<text x="{fx:.1f}" y="{fy + 16:.1f}" stroke="none" text-anchor="middle" font-size="6.5" font-weight="bold">FLUTE (X)</text>'
        )
    el.append("</g>")

    # Sidebar text.
    sx = SIDE_X0 + 8.0
    sy = SIDE_Y1 - 14.0
    el.append('<g id="specifications">')
    el.append(
        f'<text x="{sx:.1f}" y="{svg_y(sy):.1f}" font-size="8.5" font-weight="bold" fill="#1f1f1f">SPECIFICATIONS</text>'
    )
    sy -= 16.0
    for key, val in drawing.spec_rows:
        el.append(
            f'<text x="{sx:.1f}" y="{svg_y(sy):.1f}" font-size="7" font-weight="bold" fill="#6b6b6b">{e(key)}</text>'
        )
        for line in _wrap_text(val, 26):
            el.append(f'<text x="{sx + 56:.1f}" y="{svg_y(sy):.1f}" font-size="7.2" fill="#1a1a1a">{e(line)}</text>')
            sy -= 10.0
        sy -= 1.5
    sy -= 4.0
    el.append(
        f'<text x="{sx:.1f}" y="{svg_y(sy):.1f}" font-size="8" font-weight="bold" fill="#1f1f1f">FEATURES &amp; ARTWORK</text>'
    )
    sy -= 14.0
    if drawing.features_list:
        for feat in drawing.features_list[:6]:
            for line in _wrap_text(f"- {feat}", 38):
                if sy < SIDE_Y0 + 135:
                    break
                el.append(f'<text x="{sx:.1f}" y="{svg_y(sy):.1f}" font-size="6.8" fill="#262626">{e(line)}</text>')
                sy -= 9.0
    else:
        el.append(f'<text x="{sx:.1f}" y="{svg_y(sy):.1f}" font-size="7" fill="#737373">None</text>')
    el.append("</g>")

    # Folded view box.
    fold_h = 84.0 if drawing.unverified_rules else 92.0
    fold_y0 = SIDE_Y0 + (46.0 if drawing.unverified_rules else 36.0)
    fold_w = SIDEBAR_W - 16.0
    el.append('<g id="folded-view">')
    el.append(
        f'<rect x="{sx:.1f}" y="{svg_y(fold_y0 + fold_h):.1f}" width="{fold_w:.1f}" height="{fold_h:.1f}" '
        f'fill="#fafafc" stroke="#b3b3b3" stroke-width="0.6"/>'
    )
    el.append(
        f'<text x="{sx + 5:.1f}" y="{svg_y(fold_y0 + fold_h - 11):.1f}" font-size="6.8" font-weight="bold" fill="#4d4d4d">FOLDED VIEW (3D)</text>'
    )
    if drawing.folded is not None:
        inner_pad = 10.0
        side_len = min(fold_w - 2 * inner_pad, fold_h - 20.0)
        fx0 = sx + (fold_w - side_len) / 2.0
        fy0 = fold_y0 + 5.0
        if drawing.folded.polys:
            for poly in drawing.folded.polys:
                if len(poly.pts) >= 3:
                    d_parts = [
                        "M "
                        + " L ".join(
                            f"{fx0 + p[0] * side_len:.2f} {svg_y(fy0 + p[1] * side_len):.2f}" for p in poly.pts
                        )
                        + " Z"
                    ]
                    for hole in poly.holes:
                        if len(hole) >= 3:
                            d_parts.append(
                                "M "
                                + " L ".join(
                                    f"{fx0 + p[0] * side_len:.2f} {svg_y(fy0 + p[1] * side_len):.2f}" for p in hole
                                )
                                + " Z"
                            )
                    r_i, g_i, b_i = (int(round(v * 255)) for v in poly.fill_rgb)
                    el.append(
                        f'<path d="{" ".join(d_parts)}" fill="rgb({r_i},{g_i},{b_i})" fill-rule="evenodd" stroke="none"/>'
                    )
                for a, b, kind in poly.edges:
                    col = "#1f59d9" if kind == "crease" else "#28221c"
                    da = ' stroke-dasharray="2.2,1.4"' if kind == "crease" else ""
                    el.append(
                        f'<line x1="{fx0 + a[0] * side_len:.2f}" y1="{svg_y(fy0 + a[1] * side_len):.2f}" '
                        f'x2="{fx0 + b[0] * side_len:.2f}" y2="{svg_y(fy0 + b[1] * side_len):.2f}" '
                        f'stroke="{col}" stroke-width="0.65"{da}/>'
                    )
        else:
            for a, b, kind in drawing.folded.edges:
                col = "#1f59d9" if kind == "crease" else "#1a1a1a"
                da = ' stroke-dasharray="2.5,1.5"' if kind == "crease" else ""
                el.append(
                    f'<line x1="{fx0 + a[0] * side_len:.2f}" y1="{svg_y(fy0 + a[1] * side_len):.2f}" '
                    f'x2="{fx0 + b[0] * side_len:.2f}" y2="{svg_y(fy0 + b[1] * side_len):.2f}" '
                    f'stroke="{col}" stroke-width="0.75"{da}/>'
                )
    else:
        el.append(
            f'<text x="{sx + 8:.1f}" y="{svg_y(fold_y0 + fold_h / 2 - 3):.1f}" font-size="6.5" fill="#808080">'
            f"Available when 3D fold scene is attached</text>"
        )
    el.append("</g>")

    # Notices / unverified production rules box at bottom of sidebar (directly above approval block).
    if drawing.unverified_rules:
        box_h = 38.0
        box_y0 = SIDE_Y0 + 4.0
        el.append('<g id="production-warnings">')
        el.append(
            f'<rect x="{sx:.1f}" y="{svg_y(box_y0 + box_h):.1f}" width="{fold_w:.1f}" height="{box_h:.1f}" '
            f'fill="#fff0eb" stroke="#bf2e1f" stroke-width="0.6"/>'
        )
        ny = box_y0 + box_h - 9.0
        el.append(
            f'<text x="{sx + 4:.1f}" y="{svg_y(ny):.1f}" font-size="6" font-weight="bold" fill="#ad1a14">'
            f"UNVERIFIED FOR CF2/DXF PRODUCTION:</text>"
        )
        ny -= 8.5
        rules_str = ", ".join(drawing.unverified_rules) + " (CAD/DXF export blocked)"
        for line in _wrap_text(rules_str, 37)[:3]:
            if ny < box_y0 + 2.5:
                break
            el.append(f'<text x="{sx + 4:.1f}" y="{svg_y(ny):.1f}" font-size="6" fill="#ad1a14">{e(line)}</text>')
            ny -= 8.0
        el.append("</g>")
    elif drawing.notices:
        el.append('<g id="notices">')
        ny = SIDE_Y0 + 26.0
        for note in drawing.notices[:2]:
            for line in _wrap_text(note, 38)[:2]:
                el.append(
                    f'<text x="{sx:.1f}" y="{svg_y(ny):.1f}" font-size="6.2" font-weight="bold" fill="#a64700">{e(line)}</text>'
                )
                ny -= 8.0
        el.append("</g>")

    # Title block.
    tb_y0 = BORDER
    tb_y1 = BORDER + TITLE_H
    tb_w = PAGE_W - 2 * BORDER
    col1 = BORDER + tb_w * 0.36
    col2 = BORDER + tb_w * 0.62
    col3 = BORDER + tb_w * 0.82
    el.append('<g id="title-block">')
    for cx_div in (col1, col2, col3):
        el.append(
            f'<line x1="{cx_div:.1f}" y1="{svg_y(tb_y1):.1f}" x2="{cx_div:.1f}" y2="{svg_y(tb_y0):.1f}" stroke="#333333" stroke-width="0.7"/>'
        )
    el.append(
        f'<text x="{BORDER + 8:.1f}" y="{svg_y(tb_y1 - 28):.1f}" font-size="11" font-weight="bold" fill="#141414">{e(drawing.design_name[:42])}</text>'
    )
    el.append(
        f'<text x="{BORDER + 8:.1f}" y="{svg_y(tb_y1 - 43):.1f}" font-size="8" fill="#404040">'
        f"Part: {e(drawing.part_id)} ({e(drawing.part_label)}) | Qty: {drawing.quantity}</text>"
    )
    status_stamp = "STATUS: NOT CALIBRATED (PROVISIONAL)" if not drawing.calibrated else "STATUS: CALIBRATED"
    el.append(
        f'<text x="{BORDER + 8:.1f}" y="{svg_y(tb_y0 + 10):.1f}" font-size="7.2" font-weight="bold" fill="#ad4000">{e(status_stamp)}</text>'
    )
    el.append(
        f'<text x="{col1 + 8:.1f}" y="{svg_y(tb_y1 - 28):.1f}" font-size="9.5" font-weight="bold" fill="#141414">{e(drawing.rl_number or "Not assigned")}</text>'
    )
    rev_txt = f"Rev {drawing.revision}" if drawing.revision is not None else "Rev -"
    el.append(
        f'<text x="{col2 + 8:.1f}" y="{svg_y(tb_y1 - 28):.1f}" font-size="8.5" font-weight="bold" fill="#141414">{e(drawing.date_str)} ({e(rev_txt)})</text>'
    )
    if drawing.unverified_rules:
        el.append(
            f'<text x="{col3 + 8:.1f}" y="{svg_y(tb_y1 - 12):.1f}" font-size="6" font-weight="bold" fill="#ad1a14">'
            f"APPROVAL (CF2/DXF BLOCKED)</text>"
        )
    else:
        el.append(
            f'<text x="{col3 + 8:.1f}" y="{svg_y(tb_y1 - 12):.1f}" font-size="6.5" font-weight="bold" fill="#737373">'
            f"CUSTOMER APPROVAL</text>"
        )
    el.append(
        f'<text x="{col3 + 8:.1f}" y="{svg_y(tb_y1 - 29):.1f}" font-size="7.2" fill="#404040">Sign: ___________________</text>'
    )
    el.append("</g>")

    el.append("</svg>\n")
    return "\n".join(el)


# ------------------------------------------------------------------ convenience writers


def write_spec_pdf(dieline: Dieline, **kwargs: object) -> bytes:
    """Build and render a part's dimensioned approval sheet as PDF bytes."""
    drawing = build_spec_drawing(dieline, **kwargs)  # type: ignore[arg-type]
    return render_spec_pdf(drawing)


def write_spec_svg(dieline: Dieline, **kwargs: object) -> str:
    """Build and render a part's dimensioned approval sheet as SVG text."""
    drawing = build_spec_drawing(dieline, **kwargs)  # type: ignore[arg-type]
    return render_spec_svg(drawing)
