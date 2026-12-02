"""Multi-up sheet layout (step-and-repeat / nesting for the die board).

Given a part (any part in the design: standard, partition piece, or future builder
part) — or multiple compatible parts on the same board — and a press from the shop
machine table (checks.MACHINES) or a custom sheet {w, h}, computes ranked N-up
sheet layouts:

- Plain N-up grids (0 deg) with configurable trim, gripper and gutter margins.
- Optional 180 deg rotation of alternate rows/columns (head-to-head / tail-to-tail
  nesting for interlocking outlines), trying both (0, 180) and (180, 0) phase pairs.
- Optional shared-cut (common-line) placement where adjacent straight cut edges
  allow zero-gutter cutting, with knife segments split and deduplicated so no rule
  is ever doubled.
- Flute direction is strictly respected: an up is never rotated 90 deg against the
  part's flute requirement relative to the sheet's flute axis.
- Layout checks verify: no overlapping ups (polygon + topology.validate), shared
  cuts deduplicated, margins respected, sheet fits the press, minimum web between
  non-shared ups, flute alignment, and provisional margin calibration notice.

All margin and web defaults are provisional until confirmed per press by the shop.
"""

from __future__ import annotations

import io
import math
import threading
from dataclasses import dataclass, field
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .boards import get_board
from .cf2 import write_cf2
from .checks import MACHINES, CheckResult, Machine, fmt_in, overall
from .geometry import Arc, Dieline, Line, LineType, Operation, Point, Segment
from .topology import validate

RULES_VERSION = "sheet-layout-rules-1"

# Provisional defaults (inches), flagged in checks until confirmed per press.
DEFAULT_GRIPPER_IN = 0.75
DEFAULT_TRIM_IN = 0.5
DEFAULT_GUTTER_IN = 0.375
DEFAULT_MIN_WEB_IN = 0.25

PROVISIONAL = {
    "gripper_in": DEFAULT_GRIPPER_IN,
    "trim_in": DEFAULT_TRIM_IN,
    "gutter_in": DEFAULT_GUTTER_IN,
    "min_web_in": DEFAULT_MIN_WEB_IN,
    "note": "Provisional die-board margins and web defaults; confirm per press before cutting a die.",
}

DEFAULT_MAX_UPS = 48
MAX_UPS_LIMIT = 200
MAX_CANDIDATES = 6
MAX_REGISTRY_PER_SESSION = 60
_TOL = 1e-4


@dataclass(frozen=True, slots=True)
class LayoutMargins:
    gripper_in: float = DEFAULT_GRIPPER_IN
    trim_top_in: float = DEFAULT_TRIM_IN
    trim_left_in: float = DEFAULT_TRIM_IN
    trim_right_in: float = DEFAULT_TRIM_IN
    gutter_in: float = DEFAULT_GUTTER_IN
    min_web_in: float = DEFAULT_MIN_WEB_IN

    def to_dict(self) -> dict[str, float]:
        return {
            "gripper_in": round(self.gripper_in, 4),
            "trim_top_in": round(self.trim_top_in, 4),
            "trim_left_in": round(self.trim_left_in, 4),
            "trim_right_in": round(self.trim_right_in, 4),
            "gutter_in": round(self.gutter_in, 4),
            "min_web_in": round(self.min_web_in, 4),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None, defaults: LayoutMargins | None = None) -> LayoutMargins:
        base = defaults or cls()
        if not raw:
            return base
        trim_all = raw.get("trim_in", raw.get("trim"))

        def _val(keys: tuple[str, ...], fallback: float) -> float:
            for k in keys:
                if k in raw and raw[k] is not None:
                    v = float(raw[k])
                    if not math.isfinite(v) or v < 0:
                        raise ValueError(f"margin {k} must be a non-negative finite number")
                    return v
            return fallback

        t_default = float(trim_all) if trim_all is not None else None
        if t_default is not None and (not math.isfinite(t_default) or t_default < 0):
            raise ValueError("margin trim must be a non-negative finite number")
        return cls(
            gripper_in=_val(("gripper_in", "gripper"), base.gripper_in),
            trim_top_in=_val(
                ("trim_top_in", "trim_top", "top"), t_default if t_default is not None else base.trim_top_in
            ),
            trim_left_in=_val(
                ("trim_left_in", "trim_left", "left"), t_default if t_default is not None else base.trim_left_in
            ),
            trim_right_in=_val(
                ("trim_right_in", "trim_right", "right"), t_default if t_default is not None else base.trim_right_in
            ),
            gutter_in=_val(("gutter_in", "gutter"), base.gutter_in),
            min_web_in=_val(("min_web_in", "min_web"), base.min_web_in),
        )


@dataclass(frozen=True, slots=True)
class UpPlacement:
    index: int
    part_id: str
    x: float  # lower-left of placed rotated bbox on sheet (inches)
    y: float
    rotation_deg: int  # 0, 90, 180, 270
    row: int
    col: int
    width_in: float
    height_in: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "part_id": self.part_id,
            "x": round(self.x, 6),
            "y": round(self.y, 6),
            "rotation_deg": self.rotation_deg,
            "row": self.row,
            "col": self.col,
            "width_in": round(self.width_in, 6),
            "height_in": round(self.height_in, 6),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> UpPlacement:
        if not isinstance(d, dict):
            raise ValueError("sheet layout placement must be an object")
        missing = [k for k in ("index", "part_id", "x", "y", "rotation_deg", "width_in", "height_in") if k not in d]
        if missing:
            raise ValueError(f"sheet layout placement is missing required field(s): {', '.join(missing)}")
        try:
            index = int(d["index"])
            part_id = str(d["part_id"])
            x = float(d["x"])
            y = float(d["y"])
            rotation_deg = int(d["rotation_deg"]) % 360
            row = int(d.get("row", 0))
            col = int(d.get("col", 0))
            width_in = float(d["width_in"])
            height_in = float(d["height_in"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"sheet layout placement has invalid numeric field: {exc}") from None
        if not all(math.isfinite(v) for v in (x, y, width_in, height_in)) or width_in <= 0 or height_in <= 0:
            raise ValueError("sheet layout placement coordinates and dimensions must be finite (positive size)")
        return cls(
            index=index,
            part_id=part_id,
            x=x,
            y=y,
            rotation_deg=rotation_deg,
            row=row,
            col=col,
            width_in=width_in,
            height_in=height_in,
        )


@dataclass(slots=True)
class BuiltLayout:
    """A fully realized, validated multi-up layout."""

    spec: dict[str, Any]
    dieline: Dieline
    checks: list[CheckResult]
    overall: str
    cf2: str
    shared_cut_count: int
    shared_cut_length_in: float
    ups_polygons: list[list[Point]]
    shared_segments: list[Line] = field(default_factory=list)

    def to_payload(self) -> dict[str, Any]:
        return {
            **self.spec,
            "cf2": self.cf2,
            "checks": [c.to_dict() for c in self.checks],
            "overall": self.overall,
            "shared_cut_count": self.shared_cut_count,
            "shared_cut_length_in": round(self.shared_cut_length_in, 4),
            "shared_cuts": [[list(s.start), list(s.end)] for s in self.shared_segments],
        }


# ------------------------------------------------------------------ press catalog


def presses_catalog() -> list[dict[str, Any]]:
    """Presses from checks.MACHINES, formatted for UI pickers and the agent."""
    out = []
    for m in MACHINES:
        out.append(
            {
                "name": m.name,
                "max_size_in": [round(m.max_size[0], 4), round(m.max_size[1], 4)],
                "min_size_in": [round(m.min_size[0], 4), round(m.min_size[1], 4)] if m.min_size else None,
                "feed": m.feed,
                "skip_feed_along_in": round(m.skip_feed_along, 4) if m.skip_feed_along else None,
                "process": m.process,
                "die_cut": m.die_cut,
                "rotations": list(m.rotations),
                "feed_axis": m.feed_axis,
            }
        )
    return out


def resolve_press(name: str, machines: list[Machine] = MACHINES) -> Machine:
    """Find a press by exact name or unambiguous case-insensitive substring."""
    q = name.strip().lower()
    if not q:
        raise ValueError("press name can't be empty")
    for m in machines:
        if m.name.lower() == q:
            return m
    # Normalize spaces and 'x' (e.g. "flatbed 60x46" -> "flatbed 60 x 46").
    qn = q.replace("×", "x").replace(" ", "")
    for m in machines:
        if m.name.lower().replace(" ", "") == qn:
            return m
    matches = [m for m in machines if q in m.name.lower() or qn in m.name.lower().replace(" ", "")]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ValueError(f"press {name!r} matches several presses: {', '.join(m.name for m in matches)}; be specific")
    raise ValueError(f"unknown press {name!r}; available presses: {', '.join(m.name for m in machines)}")


# ------------------------------------------------------------------ flute helpers


def part_flute_axis(d: Dieline) -> str:
    """Flat-blank flute axis ('x' or 'y') of a part.

    Checks `meta['flute_axis']` (builder parts & partitions), `meta['flute']`, and
    `meta['options']['flute']` (slotted & telescope standards). Defaults to 'y'.
    """
    opts = d.meta.get("options")
    candidates = [
        d.meta.get("flute_axis"),
        d.meta.get("flute"),
        opts.get("flute") if isinstance(opts, dict) else None,
    ]
    for val in candidates:
        raw = str(val or "").strip().lower()
        if raw in ("x", "horizontal"):
            return "x"
        if raw in ("y", "vertical"):
            return "y"
    return "y"


def rotated_flute_axis(part_flute: str, rotation_deg: int) -> str:
    """The flat flute axis after rotating a part by 0, 90, 180 or 270 degrees."""
    r = rotation_deg % 360
    if r in (0, 180):
        return part_flute
    if r in (90, 270):
        return "x" if part_flute == "y" else "y"
    raise ValueError(f"unsupported rotation {rotation_deg} deg; layouts use 90 deg steps")


def allowed_up_rotations(part_flute: str, sheet_flute: str, allow_rotation: bool) -> list[int]:
    """Rotations that keep the part's flute aligned with the sheet's flute."""
    if part_flute == sheet_flute:
        return [0, 180] if allow_rotation else [0]
    return [90, 270] if allow_rotation else [90]


# ------------------------------------------------------------------ geometry helpers


def _to_inches(d: Dieline) -> Dieline:
    """Return a copy of `d` normalized to inches with lower-left at (0, 0)."""
    k = 1.0 if d.units == "in" else 1.0 / 25.4
    xmin, ymin, _, _ = d.bounds()
    out = Dieline(d.name, "in", [], dict(d.meta), dict(d.ops), d.faces, dict(d.extras))
    for s in d.segments:
        if s.type == LineType.ANNOTATION:
            continue
        if isinstance(s, Line):
            p0 = ((s.start[0] - xmin) * k, (s.start[1] - ymin) * k)
            p1 = ((s.end[0] - xmin) * k, (s.end[1] - ymin) * k)
            out.add_line(p0, p1, s.type, s.op)
        else:
            p0 = ((s.start[0] - xmin) * k, (s.start[1] - ymin) * k)
            p1 = ((s.end[0] - xmin) * k, (s.end[1] - ymin) * k)
            c = ((s.center[0] - xmin) * k, (s.center[1] - ymin) * k)
            out.add_arc(p0, p1, c, s.clockwise, s.type, s.full_circle, s.op)
    return out


def _rot_pt(p: Point, bw: float, bh: float, rot_deg: int) -> Point:
    """Rotate point in [0, bw] x [0, bh] CCW by rot_deg and keep bbox anchored at (0, 0)."""
    x, y = p
    r = rot_deg % 360
    if r == 0:
        return (x, y)
    if r == 180:
        return (bw - x, bh - y)
    if r == 90:
        return (bh - y, x)
    if r == 270:
        return (y, bw - x)
    raise ValueError(f"unsupported rotation {rot_deg}")


def _rot_size(bw: float, bh: float, rot_deg: int) -> tuple[float, float]:
    return (bw, bh) if (rot_deg % 360) in (0, 180) else (bh, bw)


def _sample_arc(a: Arc, max_angle: float = math.radians(15)) -> list[Point]:
    sweep = a.sweep
    steps = max(4, int(math.ceil(abs(sweep) / max_angle)))
    a0 = math.atan2(a.start[1] - a.center[1], a.start[0] - a.center[0])
    r = a.radius
    pts = [a.start]
    for i in range(1, steps):
        ang = a0 + sweep * (i / steps)
        pts.append((a.center[0] + r * math.cos(ang), a.center[1] + r * math.sin(ang)))
    pts.append(a.end)
    return pts


def _shoelace_area(poly: list[Point]) -> float:
    n = len(poly)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return 0.5 * s


def extract_outer_polygon(d_in: Dieline) -> tuple[list[Point], float]:
    """Trace the outer closed cut contour of a normalized inch dieline.

    Returns (CCW polygon vertices, net area in sq in). Falls back to the blank
    bounding rectangle if the dieline has no traceable closed cut loop.
    """
    outline_segs: list[Segment] = []
    for s in d_in.segments:
        if s.type != LineType.CUT:
            continue
        op = d_in.ops.get(s.op) if s.op else None
        if op is None or op.kind == "outline":
            outline_segs.append(s)
    if not outline_segs:
        outline_segs = [s for s in d_in.segments if s.type == LineType.CUT]

    # Build endpoint graph for closed loop tracing.
    def _key(p: Point) -> tuple[int, int]:
        return (round(p[0] * 2000), round(p[1] * 2000))

    adj: dict[tuple[int, int], list[tuple[int, bool]]] = {}
    for idx, s in enumerate(outline_segs):
        if isinstance(s, Arc) and s.full_circle:
            continue
        adj.setdefault(_key(s.start), []).append((idx, True))
        adj.setdefault(_key(s.end), []).append((idx, False))

    used: set[int] = set()
    loops: list[list[Point]] = []
    for start_idx, seg in enumerate(outline_segs):
        if start_idx in used:
            continue
        if isinstance(seg, Arc) and seg.full_circle:
            used.add(start_idx)
            loops.append(_sample_arc(seg)[:-1])
            continue
        pts: list[Point] = []
        cur_idx, fwd = start_idx, True
        start_key = _key(seg.start)
        closed = False
        while cur_idx not in used:
            used.add(cur_idx)
            s = outline_segs[cur_idx]
            if isinstance(s, Line):
                pts.append(s.start if fwd else s.end)
                nxt_pt = s.end if fwd else s.start
            else:
                arc_pts = _sample_arc(s)
                if not fwd:
                    arc_pts = list(reversed(arc_pts))
                pts.extend(arc_pts[:-1])
                nxt_pt = arc_pts[-1]
            nk = _key(nxt_pt)
            if nk == start_key and len(pts) >= 3:
                closed = True
                break
            cands = [(i, f) for i, f in adj.get(nk, []) if i not in used]
            if not cands:
                break
            cur_idx, fwd = cands[0]
        if closed and len(pts) >= 3:
            loops.append(pts)

    if not loops:
        bw, bh = d_in.size()
        rect = [(0.0, 0.0), (bw, 0.0), (bw, bh), (0.0, bh)]
        return rect, bw * bh

    # Outer loop has the largest absolute area.
    best = max(loops, key=lambda lp: abs(_shoelace_area(lp)))
    area = _shoelace_area(best)
    if area < 0:
        best = list(reversed(best))
        area = -area
    return best, area


def _transform_poly(
    poly: list[Point], bw: float, bh: float, rot_deg: int, dx: float = 0.0, dy: float = 0.0
) -> list[Point]:
    out = [_rot_pt(p, bw, bh, rot_deg) for p in poly]
    if dx != 0.0 or dy != 0.0:
        out = [(x + dx, y + dy) for x, y in out]
    if _shoelace_area(out) < 0:
        out.reverse()
    return out


def _point_in_poly_strict(pt: Point, poly: list[Point], tol: float = 1e-5) -> bool:
    """True if `pt` is strictly inside `poly` (not on its boundary within `tol`)."""
    px, py = pt
    n = len(poly)
    # Boundary proximity check first.
    for i in range(n):
        if _pt_seg_dist(pt, poly[i], poly[(i + 1) % n]) <= tol:
            return False
    inside = False
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if (y0 > py) != (y1 > py):
            x_int = x0 + (py - y0) * (x1 - x0) / (y1 - y0)
            if px < x_int:
                inside = not inside
    return inside


def _pt_seg_dist(p: Point, a: Point, b: Point) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-18:
        return math.hypot(p[0] - ax, p[1] - ay)
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / l2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def _seg_proper_cross(a: Point, b: Point, c: Point, d: Point, tol: float = 1e-6) -> bool:
    """True if open segments (a, b) and (c, d) cross strictly in their interiors."""
    ax, ay = a
    bx, by = b
    cx, cy = c
    dx, dy = d
    if max(ax, bx) < min(cx, dx) - tol or max(cx, dx) < min(ax, bx) - tol:
        return False
    if max(ay, by) < min(cy, dy) - tol or max(cy, dy) < min(ay, by) - tol:
        return False
    rx, ry = bx - ax, by - ay
    sx, sy = dx - cx, dy - cy
    den = rx * sy - ry * sx
    if abs(den) < 1e-12:
        return False
    t = ((cx - ax) * sy - (cy - ay) * sx) / den
    u = ((cx - ax) * ry - (cy - ay) * rx) / den
    return tol < t < 1.0 - tol and tol < u < 1.0 - tol


def _seg_seg_dist(a: Point, b: Point, c: Point, d: Point) -> float:
    if _seg_proper_cross(a, b, c, d, tol=0.0):
        return 0.0
    return min(_pt_seg_dist(a, c, d), _pt_seg_dist(b, c, d), _pt_seg_dist(c, a, b), _pt_seg_dist(d, a, b))


def _poly_bbox(poly: list[Point]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return (min(xs), min(ys), max(xs), max(ys))


def polys_overlap(a: list[Point], b: list[Point], tol: float = 1e-4) -> bool:
    """True if polygons `a` and `b` have overlapping interiors (touching edges are allowed)."""
    ax0, ay0, ax1, ay1 = _poly_bbox(a)
    bx0, by0, bx1, by1 = _poly_bbox(b)
    if ax1 <= bx0 + tol or bx1 <= ax0 + tol or ay1 <= by0 + tol or by1 <= ay0 + tol:
        return False
    na, nb = len(a), len(b)
    for i in range(na):
        a0, a1 = a[i], a[(i + 1) % na]
        for j in range(nb):
            if _seg_proper_cross(a0, a1, b[j], b[(j + 1) % nb], tol=1e-5):
                return True
    for i in range(na):
        p = a[i]
        q = a[(i + 1) % na]
        if _point_in_poly_strict(p, b, tol) or _point_in_poly_strict(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2), b, tol):
            return True
    for j in range(nb):
        p = b[j]
        q = b[(j + 1) % nb]
        if _point_in_poly_strict(p, a, tol) or _point_in_poly_strict(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2), a, tol):
            return True
    return False


def poly_distance(a: list[Point], b: list[Point]) -> float:
    """Minimum Euclidean distance between boundaries of two non-overlapping polygons."""
    best = math.inf
    na, nb = len(a), len(b)
    for i in range(na):
        a0, a1 = a[i], a[(i + 1) % na]
        for j in range(nb):
            d = _seg_seg_dist(a0, a1, b[j], b[(j + 1) % nb])
            if d < best:
                best = d
                if best <= 1e-9:
                    return 0.0
    return best


def _min_contact_y(poly_a: list[Point], poly_b: list[Point], dx: float = 0.0) -> float:
    """Exact minimum vertical shift `dy` so `poly_b + (dx, dy)` sits above `poly_a`
    with zero interior overlap (exact vertical Minkowski contact)."""
    shifted_b = [(x + dx, y) for x, y in poly_b]
    na, nb = len(poly_a), len(shifted_b)
    req = 0.0

    def _y_at(p0: Point, p1: Point, x: float) -> list[float]:
        x0, y0 = p0
        x1, y1 = p1
        lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
        if x < lo - 1e-9 or x > hi + 1e-9:
            return []
        if abs(x1 - x0) <= 1e-9:
            return [y0, y1]
        t = (x - x0) / (x1 - x0)
        return [y0 + t * (y1 - y0)]

    for px, py in poly_a:
        for j in range(nb):
            for yb in _y_at(shifted_b[j], shifted_b[(j + 1) % nb], px):
                if py - yb > req:
                    req = py - yb
    for qx, qy in shifted_b:
        for i in range(na):
            for ya in _y_at(poly_a[i], poly_a[(i + 1) % na], qx):
                if ya - qy > req:
                    req = ya - qy
    return req


def min_pitch_y(poly_a: list[Point], poly_b: list[Point], clearance: float, dx: float = 0.0) -> float:
    """Minimum vertical pitch `dy` so `poly_b + (dx, dy)` has distance >= `clearance` from `poly_a`."""
    dy0 = _min_contact_y(poly_a, poly_b, dx)
    if clearance <= 1e-9:
        return round(dy0, 6)
    _, _, _, ha = _poly_bbox(poly_a)
    lo = dy0
    hi = ha + clearance
    # Start at dy0 + clearance; if oblique/vertical walls violate clearance, binary search upward.
    cand = min(dy0 + clearance, hi)
    shifted = [(x + dx, y + cand) for x, y in poly_b]
    if not polys_overlap(poly_a, shifted) and poly_distance(poly_a, shifted) >= clearance - 1e-5:
        return round(cand, 6)
    lo = cand
    for _ in range(18):
        mid = 0.5 * (lo + hi)
        shifted = [(x + dx, y + mid) for x, y in poly_b]
        if not polys_overlap(poly_a, shifted) and poly_distance(poly_a, shifted) >= clearance - 1e-5:
            hi = mid
        else:
            lo = mid
    return round(hi, 6)


def min_pitch_x(poly_a: list[Point], poly_b: list[Point], clearance: float, dy: float = 0.0) -> float:
    """Minimum horizontal pitch `dx` so `poly_b + (dx, dy)` has distance >= `clearance` from `poly_a`."""
    swap_a = [(y, x) for x, y in poly_a]
    swap_b = [(y, x) for x, y in poly_b]
    return min_pitch_y(swap_a, swap_b, clearance, dx=dy)


# ------------------------------------------------------------------ shared-cut detection & deduplication


def _transform_segment(s: Segment, bw: float, bh: float, rot_deg: int, dx: float, dy: float, op: str) -> Segment:
    if isinstance(s, Line):
        p0 = _rot_pt(s.start, bw, bh, rot_deg)
        p1 = _rot_pt(s.end, bw, bh, rot_deg)
        return Line(
            (round(p0[0] + dx, 6), round(p0[1] + dy, 6)), (round(p1[0] + dx, 6), round(p1[1] + dy, 6)), s.type, op
        )
    p0 = _rot_pt(s.start, bw, bh, rot_deg)
    p1 = _rot_pt(s.end, bw, bh, rot_deg)
    c = _rot_pt(s.center, bw, bh, rot_deg)
    return Arc(
        (round(p0[0] + dx, 6), round(p0[1] + dy, 6)),
        (round(p1[0] + dx, 6), round(p1[1] + dy, 6)),
        (round(c[0] + dx, 6), round(c[1] + dy, 6)),
        s.clockwise,
        s.type,
        s.full_circle,
        op,
    )


def _collinear_overlap(a: Line, b: Line, tol: float = 1e-4) -> tuple[Point, Point] | None:
    """If straight lines `a` and `b` are collinear and overlap with length > tol,
    return the overlapping sub-segment (p0, p1); else None."""
    ax0, ay0 = a.start
    ax1, ay1 = a.end
    dx, dy = ax1 - ax0, ay1 - ay0
    la = math.hypot(dx, dy)
    if la <= tol:
        return None
    ux, uy = dx / la, dy / la
    # Perpendicular distance of b's endpoints from line a.
    d0 = abs((b.start[0] - ax0) * (-uy) + (b.start[1] - ay0) * ux)
    d1 = abs((b.end[0] - ax0) * (-uy) + (b.end[1] - ay0) * ux)
    if d0 > tol or d1 > tol:
        return None
    t0 = (b.start[0] - ax0) * ux + (b.start[1] - ay0) * uy
    t1 = (b.end[0] - ax0) * ux + (b.end[1] - ay0) * uy
    lo = max(0.0, min(t0, t1))
    hi = min(la, max(t0, t1))
    if hi - lo <= tol:
        return None
    return (
        (round(ax0 + ux * lo, 6), round(ay0 + uy * lo, 6)),
        (round(ax0 + ux * hi, 6), round(ay0 + uy * hi, 6)),
    )


def _subtract_intervals(length: float, cuts: list[tuple[float, float]], tol: float = 1e-5) -> list[tuple[float, float]]:
    if not cuts:
        return [(0.0, length)]
    merged: list[tuple[float, float]] = []
    for a, b in sorted(cuts):
        a, b = max(0.0, a), min(length, b)
        if b - a <= tol:
            continue
        if merged and a <= merged[-1][1] + tol:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    out: list[tuple[float, float]] = []
    cur = 0.0
    for a, b in merged:
        if a - cur > tol:
            out.append((cur, a))
        cur = max(cur, b)
    if length - cur > tol:
        out.append((cur, length))
    return out


def _can_share_cut(
    segs_a: list[Segment],
    segs_b: list[Segment],
    poly_a: list[Point],
    poly_b: list[Point],
    min_shared_in: float = 0.25,
) -> tuple[bool, float]:
    """Whether two zero-clearance placed ups cleanly share at least one straight cut line
    without interior overlap or touching non-cut rules / arcs."""
    if polys_overlap(poly_a, poly_b):
        return False, 0.0
    # Check that no non-cut segment or arc from one up touches the other up.
    cuts_a = [s for s in segs_a if isinstance(s, Line) and s.type == LineType.CUT]
    cuts_b = [s for s in segs_b if isinstance(s, Line) and s.type == LineType.CUT]
    shared_len = 0.0
    for la in cuts_a:
        for lb in cuts_b:
            ov = _collinear_overlap(la, lb)
            if ov is not None:
                shared_len += math.dist(ov[0], ov[1])
    if shared_len < min_shared_in - 1e-6:
        return False, 0.0
    # Verify arcs don't touch lines or arcs of the other up (checked symmetrically).
    arcs_a = [s for s in segs_a if isinstance(s, Arc)]
    arcs_b = [s for s in segs_b if isinstance(s, Arc)]
    lines_a = [s for s in segs_a if isinstance(s, Line)]
    lines_b = [s for s in segs_b if isinstance(s, Line)]

    def _arc_touches_lines(arcs: list[Arc], lines: list[Line]) -> bool:
        for arc in arcs:
            sampled: list[Point] | None = None
            for ln in lines:
                if _pt_seg_dist(arc.center, ln.start, ln.end) < arc.radius + 1e-4:
                    if sampled is None:
                        sampled = _sample_arc(arc)
                    if any(_pt_seg_dist(pt, ln.start, ln.end) <= 1e-4 for pt in sampled):
                        return True
        return False

    if _arc_touches_lines(arcs_a, lines_b) or _arc_touches_lines(arcs_b, lines_a):
        return False, 0.0
    for aa in arcs_a:
        for ab in arcs_b:
            if math.dist(aa.center, ab.center) <= aa.radius + ab.radius + 1e-4:
                pa_pts = _sample_arc(aa)
                pb_pts = _sample_arc(ab)
                if any(math.dist(p, q) <= 1e-4 for p in pa_pts for q in pb_pts):
                    return False, 0.0

    # Verify non-cut lines (creases, perforations, scores) don't run collinearly along a cut of the other up.
    non_cuts_a = [s for s in lines_a if s.type != LineType.CUT]
    non_cuts_b = [s for s in lines_b if s.type != LineType.CUT]
    if any(_collinear_overlap(nc, lb) is not None for nc in non_cuts_a for lb in cuts_b):
        return False, 0.0
    if any(_collinear_overlap(nc, la) is not None for nc in non_cuts_b for la in cuts_a):
        return False, 0.0
    return True, shared_len


def build_sheet_dieline(
    parts_in: dict[str, Dieline],
    placements: list[UpPlacement],
    name: str,
    sheet_w: float,
    sheet_h: float,
    sheet_flute: str,
    margins: LayoutMargins,
    press: str | None = None,
) -> tuple[Dieline, list[Line], list[list[Point]]]:
    """Compose all placed ups into one multi-up Dieline with shared cuts deduplicated.

    Returns (composed_dieline, shared_cut_lines, placed_outer_polygons).
    """
    out = Dieline(
        name=name,
        units="in",
        meta={
            "kind": "sheet_layout",
            "sheet_in": {"width": round(sheet_w, 6), "height": round(sheet_h, 6)},
            "sheet_flute": sheet_flute,
            "ups": len(placements),
            "press": press,
            "margins_in": margins.to_dict(),
        },
    )
    up_polys: list[list[Point]] = []
    # Collect per-up transformed segments, keeping track of outline Lines separately for deduplication.
    up_outline_lines: list[list[Line]] = []
    other_segments: list[Segment] = []

    from . import rules as _rules  # noqa: PLC0415

    # Hoist outer-polygon tracing and bounding sizes once per distinct part rather than per up.
    part_polys = {pid: extract_outer_polygon(src)[0] for pid, src in parts_in.items()}
    part_sizes = {pid: src.size() for pid, src in parts_in.items()}
    used_pointages = {float(parts_in[up.part_id].meta.get("pointage", _rules.DEFAULT_POINTAGE)) for up in placements}
    if len(used_pointages) == 1:
        out.meta["pointage"] = next(iter(used_pointages))

    for up in placements:
        src = parts_in[up.part_id]
        bw, bh = part_sizes[up.part_id]
        poly = part_polys[up.part_id]
        up_polys.append(_transform_poly(poly, bw, bh, up.rotation_deg, up.x, up.y))

        prefix = f"up{up.index}"
        src_pt = float(src.meta.get("pointage", _rules.DEFAULT_POINTAGE))
        # Copy operations scoped to this up so topology checks know per-up declared contacts.
        src_ops = dict(src.ops)
        if not src_ops:
            src_ops = {"outline": Operation("outline", "outline", closed=True)}
        for oid, op in src_ops.items():
            new_id = f"{prefix}.{oid}"
            ends_on = tuple(f"{prefix}.{e}" if e in src_ops else e for e in op.ends_on)
            crosses = tuple(f"{prefix}.{e}" if e in src_ops else e for e in op.crosses)
            out.ops[new_id] = Operation(
                id=new_id,
                kind=op.kind,
                closed=op.closed,
                open_ends=op.open_ends,
                ends_on=ends_on,
                crosses=crosses,
                clearance=op.clearance,
                rule=op.rule,
            )

        outlines_here: list[Line] = []
        for s in src.segments:
            if s.type == LineType.ANNOTATION:
                continue
            oid = s.op if (s.op and s.op in src_ops) else "outline"
            new_op_id = f"{prefix}.{oid}"
            if new_op_id not in out.ops:
                out.ops[new_op_id] = Operation(new_op_id, "cut", open_ends="free", ends_on=("*",))
            # Preserve non-default part pointage on ops without an explicit RuleSpec so mixed/non-2pt blocks CF2.
            if out.ops[new_op_id].rule is None and src_pt != _rules.DEFAULT_POINTAGE:
                existing = out.ops[new_op_id]
                out.ops[new_op_id] = Operation(
                    id=existing.id,
                    kind=existing.kind,
                    closed=existing.closed,
                    open_ends=existing.open_ends,
                    ends_on=existing.ends_on,
                    crosses=existing.crosses,
                    clearance=existing.clearance,
                    rule=_rules.rule_of(src, s),
                )
            tseg = _transform_segment(s, bw, bh, up.rotation_deg, up.x, up.y, new_op_id)
            if isinstance(tseg, Line) and tseg.type == LineType.CUT and out.ops[new_op_id].kind == "outline":
                outlines_here.append(tseg)
            else:
                other_segments.append(tseg)
        up_outline_lines.append(outlines_here)

    # Deduplicate collinear overlapping outline cuts across different ups.
    # For each line (up_i, seg_j), collect intervals along it that overlap a line in another up.
    overlaps_on: dict[tuple[int, int], list[tuple[float, float]]] = {}
    shared_raw: list[tuple[Point, Point]] = []
    touched_outline_ops: set[str] = set()

    n_ups = len(up_outline_lines)
    for i in range(n_ups):
        for j in range(i + 1, n_ups):
            # Quick bbox reject.
            bi = _poly_bbox(up_polys[i])
            bj = _poly_bbox(up_polys[j])
            if bi[2] < bj[0] - _TOL or bj[2] < bi[0] - _TOL or bi[3] < bj[1] - _TOL or bj[3] < bi[1] - _TOL:
                continue
            for si_idx, la in enumerate(up_outline_lines[i]):
                for sj_idx, lb in enumerate(up_outline_lines[j]):
                    ov = _collinear_overlap(la, lb)
                    if ov is None:
                        continue
                    p0, p1 = ov
                    shared_raw.append((p0, p1))
                    if la.op:
                        touched_outline_ops.add(la.op)
                    if lb.op:
                        touched_outline_ops.add(lb.op)
                    for idx_pair, line in (((i, si_idx), la), ((j, sj_idx), lb)):
                        lx = line.end[0] - line.start[0]
                        ly = line.end[1] - line.start[1]
                        L = math.hypot(lx, ly)
                        if L <= 1e-9:
                            continue
                        ux, uy = lx / L, ly / L
                        t0 = (p0[0] - line.start[0]) * ux + (p0[1] - line.start[1]) * uy
                        t1 = (p1[0] - line.start[0]) * ux + (p1[1] - line.start[1]) * uy
                        overlaps_on.setdefault(idx_pair, []).append((min(t0, t1), max(t0, t1)))

    # Merge any duplicate/touching shared cut intervals so every shared knife is emitted exactly once.
    shared_lines: list[Line] = []
    for p0, p1 in shared_raw:
        cand = Line(p0, p1, LineType.CUT, "shared")
        if cand.length <= _TOL:
            continue
        # Subtract anything already covered by an existing shared line.
        already: list[tuple[float, float]] = []
        dx = p1[0] - p0[0]
        dy = p1[1] - p0[1]
        L = cand.length
        ux, uy = dx / L, dy / L
        for ex in shared_lines:
            ov = _collinear_overlap(cand, ex)
            if ov is not None:
                t0 = (ov[0][0] - p0[0]) * ux + (ov[0][1] - p0[1]) * uy
                t1 = (ov[1][0] - p0[0]) * ux + (ov[1][1] - p0[1]) * uy
                already.append((min(t0, t1), max(t0, t1)))
        for a_t, b_t in _subtract_intervals(L, already):
            q0 = (round(p0[0] + ux * a_t, 6), round(p0[1] + uy * a_t, 6))
            q1 = (round(p0[0] + ux * b_t, 6), round(p0[1] + uy * b_t, 6))
            if math.dist(q0, q1) > _TOL:
                sid = f"shared_{len(shared_lines)}"
                out.ops[sid] = Operation(
                    id=sid,
                    kind="shared_cut",
                    closed=False,
                    open_ends="on",
                    ends_on=("outline", "shared_cut"),
                )
                shared_lines.append(Line(q0, q1, LineType.CUT, sid))

    # Any up whose outline participates in a shared cut merges its non-shared perimeter onto
    # one closed outer outline (`sheet_outline`), while each shared interior knife is its own
    # `shared_cut` op ending cleanly on `outline` or `shared_cut`.
    if shared_lines:
        out.ops["sheet_outline"] = Operation("sheet_outline", "outline", closed=True)
        for oid, op in list(out.ops.items()):
            if "outline" in op.ends_on or any(e.endswith(".outline") for e in op.ends_on):
                out.ops[oid] = Operation(
                    id=op.id,
                    kind=op.kind,
                    closed=op.closed,
                    open_ends=op.open_ends,
                    ends_on=tuple(dict.fromkeys((*op.ends_on, "outline", "sheet_outline", "shared_cut"))),
                    crosses=op.crosses,
                    clearance=op.clearance,
                    rule=op.rule,
                )

    # Emit non-overlapping remainders of each up's outline lines.
    for i, lines in enumerate(up_outline_lines):
        for j, line in enumerate(lines):
            op_id = "sheet_outline" if line.op in touched_outline_ops else line.op
            cuts = overlaps_on.get((i, j))
            if not cuts:
                out.segments.append(Line(line.start, line.end, line.type, op_id))
                continue
            dx = line.end[0] - line.start[0]
            dy = line.end[1] - line.start[1]
            L = math.hypot(dx, dy)
            if L <= 1e-9:
                continue
            ux, uy = dx / L, dy / L
            for a_t, b_t in _subtract_intervals(L, cuts):
                q0 = (round(line.start[0] + ux * a_t, 6), round(line.start[1] + uy * a_t, 6))
                q1 = (round(line.start[0] + ux * b_t, 6), round(line.start[1] + uy * b_t, 6))
                if math.dist(q0, q1) > _TOL:
                    out.segments.append(Line(q0, q1, LineType.CUT, op_id))

    # Any non-Line outline segments (e.g. round slot bottoms on partitions) belonging to a
    # touched outline op also join `sheet_outline` so the outer perimeter stays one closed op.
    if touched_outline_ops:
        merged_other: list[Segment] = []
        for seg in other_segments:
            if seg.op in touched_outline_ops:
                if isinstance(seg, Line):
                    merged_other.append(Line(seg.start, seg.end, seg.type, "sheet_outline"))
                else:
                    merged_other.append(
                        Arc(seg.start, seg.end, seg.center, seg.clockwise, seg.type, seg.full_circle, "sheet_outline")
                    )
            else:
                merged_other.append(seg)
        other_segments = merged_other

    out.segments.extend(shared_lines)
    out.segments.extend(other_segments)
    return out, shared_lines, up_polys


# ------------------------------------------------------------------ checks


def check_layout(
    composed: Dieline,
    parts_in: dict[str, Dieline],
    placements: list[UpPlacement],
    up_polys: list[list[Point]],
    shared_lines: list[Line],
    sheet_w: float,
    sheet_h: float,
    sheet_flute: str,
    margins: LayoutMargins,
    press_machine: Machine | None = None,
) -> list[CheckResult]:
    """Run all layout checks: overlap, dedup, margins, press fit, min web, flute, calibration."""
    out: list[CheckResult] = []
    n = len(placements)
    if n == 0:
        return [CheckResult("layout_empty", "fail", "layout has no placed ups", "layout")]

    # 1. Overlap & topology check on the composed sheet dieline.
    poly_overlaps: list[tuple[int, int]] = []
    for i in range(n):
        for j in range(i + 1, n):
            if polys_overlap(up_polys[i], up_polys[j]):
                poly_overlaps.append((i, j))

    rep = validate(composed)
    overlap_issues = [iss for iss in rep.invalid if iss.kind == "overlap"]
    other_topo = [iss for iss in rep.invalid if iss.kind != "overlap"]

    if poly_overlaps:
        pairs = ", ".join(f"#{a + 1}/#{b + 1}" for a, b in poly_overlaps[:3])
        out.append(CheckResult("layout_overlap", "fail", f"ups overlap ({pairs})", "layout"))
    elif other_topo:
        msgs = "; ".join(iss.message for iss in other_topo[:2])
        out.append(CheckResult("layout_overlap", "fail", f"composed sheet geometry issue: {msgs}", "layout"))
    else:
        out.append(CheckResult("layout_overlap", "pass", f"all {n} ups are disjoint with valid topology", "layout"))

    # 2. Shared-cut deduplication check.
    if overlap_issues:
        msgs = "; ".join(iss.message for iss in overlap_issues[:2])
        out.append(CheckResult("layout_dedup", "fail", f"duplicate or overlapping knives on sheet: {msgs}", "layout"))
    elif shared_lines:
        total_len = sum(s.length for s in shared_lines)
        out.append(
            CheckResult(
                "layout_dedup",
                "pass",
                f"{len(shared_lines)} shared-cut line(s) deduplicated ({fmt_in(total_len)} in knife saved, no doubled cuts)",
                "layout",
            )
        )
    else:
        out.append(CheckResult("layout_dedup", "pass", "no duplicate or overlapping knives", "layout"))

    # 3. Margins respected (gripper at bottom y, trim on top/left/right).
    tol = 1e-4
    margin_violations: list[str] = []
    for up in placements:
        if up.x < margins.trim_left_in - tol:
            margin_violations.append(
                f"up #{up.index + 1} intrudes into left trim ({fmt_in(up.x)} < {fmt_in(margins.trim_left_in)} in)"
            )
        if up.x + up.width_in > sheet_w - margins.trim_right_in + tol:
            margin_violations.append(
                f"up #{up.index + 1} intrudes into right trim ({fmt_in(sheet_w - (up.x + up.width_in))} < {fmt_in(margins.trim_right_in)} in)"
            )
        if up.y < margins.gripper_in - tol:
            margin_violations.append(
                f"up #{up.index + 1} intrudes into gripper ({fmt_in(up.y)} < {fmt_in(margins.gripper_in)} in)"
            )
        if up.y + up.height_in > sheet_h - margins.trim_top_in + tol:
            margin_violations.append(
                f"up #{up.index + 1} intrudes into top trim ({fmt_in(sheet_h - (up.y + up.height_in))} < {fmt_in(margins.trim_top_in)} in)"
            )
    if margin_violations:
        out.append(CheckResult("layout_margins", "fail", "; ".join(margin_violations[:3]), "layout"))
    else:
        out.append(
            CheckResult(
                "layout_margins",
                "pass",
                f"margins respected (gripper {fmt_in(margins.gripper_in)}, trims L/R/T "
                f"{fmt_in(margins.trim_left_in)}/{fmt_in(margins.trim_right_in)}/{fmt_in(margins.trim_top_in)} in)",
                "layout",
            )
        )

    # 4. Fits the press (or custom sheet size).
    if press_machine is not None:
        m = press_machine
        if m.feed:
            along, across = sheet_h, sheet_w
            mx_al, mx_ac = m.max_size
            mn_al, mn_ac = m.min_size or (0.0, 0.0)
            if across > mx_ac + tol or (along > (m.skip_feed_along or mx_al) + tol):
                out.append(
                    CheckResult(
                        "layout_press",
                        "fail",
                        f"sheet {fmt_in(sheet_w)} x {fmt_in(sheet_h)} in exceeds {m.name} max "
                        f"{fmt_in(mx_ac)} across x {fmt_in(m.skip_feed_along or mx_al)} feed",
                        "machine",
                    )
                )
            elif along < mn_al - tol or across < mn_ac - tol:
                out.append(
                    CheckResult(
                        "layout_press",
                        "warn",
                        f"sheet {fmt_in(sheet_w)} x {fmt_in(sheet_h)} in is below {m.name} minimum sheet "
                        f"{fmt_in(mn_ac)} x {fmt_in(mn_al)} in",
                        "machine",
                    )
                )
            elif along > mx_al + tol:
                out.append(
                    CheckResult(
                        "layout_press",
                        "warn",
                        f"sheet {fmt_in(sheet_w)} x {fmt_in(sheet_h)} in requires skip-feed on {m.name}",
                        "machine",
                    )
                )
            else:
                out.append(
                    CheckResult(
                        "layout_press",
                        "pass",
                        f"sheet {fmt_in(sheet_w)} x {fmt_in(sheet_h)} in fits {m.name}",
                        "machine",
                    )
                )
        else:
            mx_a, mx_b = m.max_size
            mn_a, mn_b = m.min_size or (0.0, 0.0)
            fits_any = any(a <= mx_a + tol and b <= mx_b + tol for a, b in ((sheet_w, sheet_h), (sheet_h, sheet_w)))
            fits_min = any(
                mn_a - tol <= a <= mx_a + tol and mn_b - tol <= b <= mx_b + tol
                for a, b in ((sheet_w, sheet_h), (sheet_h, sheet_w))
            )
            if not fits_any:
                out.append(
                    CheckResult(
                        "layout_press",
                        "fail",
                        f"sheet {fmt_in(sheet_w)} x {fmt_in(sheet_h)} in exceeds {m.name} max "
                        f"{fmt_in(mx_a)} x {fmt_in(mx_b)} in",
                        "machine",
                    )
                )
            elif not fits_min:
                out.append(
                    CheckResult(
                        "layout_press",
                        "warn",
                        f"sheet {fmt_in(sheet_w)} x {fmt_in(sheet_h)} in is under {m.name} minimum sheet "
                        f"{fmt_in(mn_a)} x {fmt_in(mn_b)} in",
                        "machine",
                    )
                )
            else:
                out.append(
                    CheckResult(
                        "layout_press",
                        "pass",
                        f"sheet {fmt_in(sheet_w)} x {fmt_in(sheet_h)} in fits {m.name}",
                        "machine",
                    )
                )
        # Die-cut capability notice for slotter.
        needs_die = any(
            int(d.meta.get("die_cut_features", 0) or 0) > 0
            or bool(d.meta.get("die_cut_required"))
            or d.meta.get("style") == "partition-slotted"
            for d in parts_in.values()
        )
        if needs_die and m.die_cut is not True:
            out.append(
                CheckResult(
                    "layout_press_capability",
                    "warn",
                    f"{m.name} die-cutting is not confirmed; use a flatbed or rotary die press for die-cut parts",
                    "machine",
                )
            )
    else:
        out.append(
            CheckResult(
                "layout_press",
                "info",
                f"custom sheet {fmt_in(sheet_w)} x {fmt_in(sheet_h)} in (no press selected)",
                "machine",
            )
        )

    # 5. Minimum web between non-shared ups.
    max_cal = max((float(d.meta.get("cal_in") or 0.0) for d in parts_in.values()), default=0.0)
    min_web = max(margins.min_web_in, 2.0 * max_cal)
    thin_webs: list[str] = []
    min_gap_seen: float | None = None
    for i in range(n):
        for j in range(i + 1, n):
            bi, bj = _poly_bbox(up_polys[i]), _poly_bbox(up_polys[j])
            # Skip far-away pairs.
            if (
                bi[2] + min_web + 0.5 < bj[0]
                or bj[2] + min_web + 0.5 < bi[0]
                or bi[3] + min_web + 0.5 < bj[1]
                or bj[3] + min_web + 0.5 < bi[1]
            ):
                continue
            dist = poly_distance(up_polys[i], up_polys[j])
            if dist <= 1e-3:
                # Touching: allowed only if they share a deduplicated cut line.
                continue
            if min_gap_seen is None or dist < min_gap_seen:
                min_gap_seen = dist
            if dist < min_web - 1e-4:
                thin_webs.append(f"#{i + 1}/#{j + 1} gap {fmt_in(dist)} in < {fmt_in(min_web)} in")
    if thin_webs:
        out.append(
            CheckResult(
                "layout_web",
                "warn",
                f"narrow web between ups: {'; '.join(thin_webs[:3])} (provisional minimum {fmt_in(min_web)} in)",
                "layout",
            )
        )
    elif min_gap_seen is not None:
        out.append(
            CheckResult(
                "layout_web",
                "pass",
                f"minimum web between non-shared ups is {fmt_in(min_gap_seen)} in (>= {fmt_in(min_web)} in)",
                "layout",
            )
        )
    else:
        out.append(CheckResult("layout_web", "pass", "ups use shared-cut lines or single-up (no thin webs)", "layout"))

    # 6. Flute direction respected on every up.
    bad_flute: list[str] = []
    for up in placements:
        pf = part_flute_axis(parts_in[up.part_id])
        actual = rotated_flute_axis(pf, up.rotation_deg)
        if actual != sheet_flute:
            bad_flute.append(
                f"up #{up.index + 1} ({up.part_id}) rotated {up.rotation_deg} deg puts flutes along {actual}, "
                f"sheet flutes run along {sheet_flute}"
            )
    if bad_flute:
        out.append(CheckResult("layout_flute", "fail", "; ".join(bad_flute[:3]), "layout"))
    else:
        out.append(
            CheckResult(
                "layout_flute",
                "pass",
                f"flute direction respected (all ups aligned with sheet {sheet_flute.upper()}-axis flutes)",
                "layout",
            )
        )

    # 7. Provisional margins calibration notice.
    out.append(
        CheckResult(
            "layout_calibration",
            "warn",
            "layout trim, gripper and gutter margins are provisional defaults; confirm per press before ordering tooling",
            "calibration",
        )
    )
    return out


# ------------------------------------------------------------------ candidate generation


def _place_grid(
    part_id: str,
    d_in: Dieline,
    poly: list[Point],
    max_sheet_w: float,
    max_sheet_h: float,
    fixed_sheet: bool,
    min_sheet_w: float,
    min_sheet_h: float,
    margins: LayoutMargins,
    row_rots: tuple[int, int],
    col_rots: tuple[int, int],
    common_x: bool,
    common_y: bool,
    max_ups: int | None,
    mode: str,
    sheet_flute: str,
    press_machine: Machine | None,
    net_area: float,
) -> tuple[BuiltLayout | None, dict[str, Any] | None]:
    """Compute one grid / alternating-180 / common-line layout strategy."""
    bw, bh = d_in.size()
    # Validate rotation set: row_rots and col_rots combine by addition mod 360.
    avail_w = max_sheet_w - margins.trim_left_in - margins.trim_right_in
    avail_h = max_sheet_h - margins.gripper_in - margins.trim_top_in
    if avail_w <= 0 or avail_h <= 0:
        return None, None

    # Helper for rotation of cell (r, c).
    def cell_rot(r: int, c: int) -> int:
        return (row_rots[r % 2] + col_rots[c % 2]) % 360

    r00 = cell_rot(0, 0)
    rw, rh = _rot_size(bw, bh, r00)
    if rw > avail_w + _TOL or rh > avail_h + _TOL:
        return None, None

    # Precompute rotated polygons and segments for the distinct orientations used.
    used_rots = {cell_rot(r, c) for r in (0, 1) for c in (0, 1)}
    polys_by_rot = {rot: _transform_poly(poly, bw, bh, rot) for rot in used_rots}
    segs_by_rot = {
        rot: [
            _transform_segment(s, bw, bh, rot, 0.0, 0.0, s.op or "outline")
            for s in d_in.segments
            if s.type != LineType.ANNOTATION
        ]
        for rot in used_rots
    }

    # Compute exact step pitches along X (for c=0->1 and c=1->2) and Y (for r=0->1 and r=1->2).
    # For alternating columns, pitch_x(0->1) may differ from pitch_x(1->2)!
    def step_x(rot_a: int, rot_b: int) -> tuple[float, bool] | None:
        pa, pb = polys_by_rot[rot_a], polys_by_rot[rot_b]
        if common_x:
            dx0 = min_pitch_x(pa, pb, 0.0)
            pb_s = [(x + dx0, y) for x, y in pb]
            sa = segs_by_rot[rot_a]
            sb = [
                _transform_segment(s, bw, bh, rot_b, dx0, 0.0, s.op or "outline")
                for s in d_in.segments
                if s.type != LineType.ANNOTATION
            ]
            ok, _ = _can_share_cut(sa, sb, pa, pb_s)
            if ok:
                return dx0, True
            return None
        return min_pitch_x(pa, pb, margins.gutter_in), False

    def step_y(rot_a: int, rot_b: int) -> tuple[float, bool] | None:
        pa, pb = polys_by_rot[rot_a], polys_by_rot[rot_b]
        if common_y:
            dy0 = min_pitch_y(pa, pb, 0.0)
            pb_s = [(x, y + dy0) for x, y in pb]
            sa = segs_by_rot[rot_a]
            sb = [
                _transform_segment(s, bw, bh, rot_b, 0.0, dy0, s.op or "outline")
                for s in d_in.segments
                if s.type != LineType.ANNOTATION
            ]
            ok, _ = _can_share_cut(sa, sb, pa, pb_s)
            if ok:
                return dy0, True
            return None
        return min_pitch_y(pa, pb, margins.gutter_in), False

    # Hard cap on total ups (rows * cols), never just per-axis.
    cap = min(DEFAULT_MAX_UPS if max_ups is None else max_ups, MAX_UPS_LIMIT)

    # Compute conservative column X positions across both row parities (so no row pair overlaps!).
    xs = [0.0]
    used_common_x = False
    while True:
        c = len(xs)
        # Need step from c-1 to c valid for every row parity present.
        dxs = []
        ok_pair = True
        any_shared = False
        for rp in (0, 1) if row_rots[0] != row_rots[1] else (0,):
            res = step_x(cell_rot(rp, c - 1), cell_rot(rp, c))
            if res is None:
                ok_pair = False
                break
            dxs.append(res[0])
            any_shared = any_shared or res[1]
        if not ok_pair:
            if common_x:
                # Can't continue with common-line on this transition: fall back to gutter for c>=2 if c==1 already shared,
                # or reject this common_x candidate if even c==1 can't share.
                if c == 1:
                    return None, None
                dxs = [
                    min_pitch_x(polys_by_rot[cell_rot(rp, c - 1)], polys_by_rot[cell_rot(rp, c)], margins.gutter_in)
                    for rp in ((0, 1) if row_rots[0] != row_rots[1] else (0,))
                ]
            else:
                break
        else:
            used_common_x = used_common_x or any_shared
        nx = xs[-1] + max(dxs)
        if nx + rw > avail_w + _TOL:
            break
        xs.append(nx)
        if len(xs) >= cap:
            break

    # Compute row Y positions across both column parities.
    ys = [0.0]
    used_common_y = False
    while True:
        r = len(ys)
        dys = []
        ok_pair = True
        any_shared = False
        for cp in (0, 1) if col_rots[0] != col_rots[1] else (0,):
            res = step_y(cell_rot(r - 1, cp), cell_rot(r, cp))
            if res is None:
                ok_pair = False
                break
            dys.append(res[0])
            any_shared = any_shared or res[1]
        if not ok_pair:
            if common_y:
                if r == 1:
                    return None, None
                dys = [
                    min_pitch_y(polys_by_rot[cell_rot(r - 1, cp)], polys_by_rot[cell_rot(r, cp)], margins.gutter_in)
                    for cp in ((0, 1) if col_rots[0] != col_rots[1] else (0,))
                ]
            else:
                break
        else:
            used_common_y = used_common_y or any_shared
        ny = ys[-1] + max(dys)
        if ny + rh > avail_h + _TOL:
            break
        ys.append(ny)
        if len(ys) >= cap:
            break

    if common_x and (len(xs) < 2 or not used_common_x):
        return None, None
    if common_y and (len(ys) < 2 or not used_common_y):
        return None, None

    cols, rows = len(xs), len(ys)
    # Cap total ups (rows * cols <= cap) while keeping a compact rectangle (or partial last row).
    if rows * cols > cap:
        min_c = 2 if (common_x and cap >= 2) else 1
        min_r = 2 if (common_y and cap >= 2) else 1
        best_rc = None
        for r_try in range(min_r, rows + 1):
            for c_try in range(min_c, cols + 1):
                if r_try * c_try <= cap:
                    if best_rc is None or (r_try * c_try, -abs(r_try - c_try)) > (
                        best_rc[0] * best_rc[1],
                        -abs(best_rc[0] - best_rc[1]),
                    ):
                        best_rc = (r_try, c_try)
        if best_rc is not None and best_rc[0] * best_rc[1] == cap:
            rows, cols = best_rc
            ys, xs = ys[:rows], xs[:cols]
        elif best_rc is not None and (common_x or common_y) and cols >= cap:
            rows, cols = best_rc
            ys, xs = ys[:rows], xs[:cols]
        else:
            # Fill row by row up to cap (keep cols bounded so partial last row stays compact).
            if best_rc is not None and cols > cap:
                cols = cap
                xs = xs[:cols]
            rows = min(rows, math.ceil(cap / cols))
            ys = ys[:rows]

    # Build placements anchored at (trim_left, gripper).
    placements: list[UpPlacement] = []
    idx = 0
    for r in range(rows):
        for c in range(cols):
            if idx >= cap:
                break
            rot = cell_rot(r, c)
            pw, ph = _rot_size(bw, bh, rot)
            placements.append(
                UpPlacement(
                    index=idx,
                    part_id=part_id,
                    x=round(margins.trim_left_in + xs[c], 6),
                    y=round(margins.gripper_in + ys[r], 6),
                    rotation_deg=rot,
                    row=r,
                    col=c,
                    width_in=round(pw, 6),
                    height_in=round(ph, 6),
                )
            )
            idx += 1

    if not placements:
        return None, None

    rows = max(p.row for p in placements) + 1
    cols = max(p.col for p in placements) + 1

    used_w = max(p.x + p.width_in for p in placements) - margins.trim_left_in
    used_h = max(p.y + p.height_in for p in placements) - margins.gripper_in

    if fixed_sheet:
        sheet_w, sheet_h = max_sheet_w, max_sheet_h
    else:
        # Fit the sheet tightly to the ups + margins, clamped to press min_size, rounded up to 1/16".
        raw_w = max(used_w + margins.trim_left_in + margins.trim_right_in, min_sheet_w)
        raw_h = max(used_h + margins.gripper_in + margins.trim_top_in, min_sheet_h)
        sheet_w = min(max_sheet_w, math.ceil(raw_w * 16 - 1e-9) / 16)
        sheet_h = min(max_sheet_h, math.ceil(raw_h * 16 - 1e-9) / 16)

    sheet_area = sheet_w * sheet_h
    total_part_area = net_area * len(placements)
    yield_pct = round(min(100.0, (total_part_area / sheet_area) * 100.0), 2) if sheet_area > 0 else 0.0
    gross_yield_pct = round(min(100.0, (bw * bh * len(placements) / sheet_area) * 100.0), 2) if sheet_area > 0 else 0.0

    parts_map = {part_id: d_in}
    composed, shared_lines, up_polys = build_sheet_dieline(
        parts_map,
        placements,
        f"{d_in.name} ({len(placements)}-up)",
        sheet_w,
        sheet_h,
        sheet_flute,
        margins,
        press_machine.name if press_machine else None,
    )
    if (common_x or common_y) and not shared_lines:
        return None, None

    checks = check_layout(
        composed,
        parts_map,
        placements,
        up_polys,
        shared_lines,
        sheet_w,
        sheet_h,
        sheet_flute,
        margins,
        press_machine,
    )
    ov = overall(checks)
    if any(c.status == "fail" for c in checks):
        return None, None

    shared_len = sum(s.length for s in shared_lines)
    spec: dict[str, Any] = {
        "part_ids": [part_id],
        "press": press_machine.name if press_machine else None,
        "sheet_in": {"width": round(sheet_w, 4), "height": round(sheet_h, 4)},
        "sheet_area_sqft": round(sheet_area / 144.0, 3),
        "sheet_flute": sheet_flute,
        "margins_in": margins.to_dict(),
        "mode": mode,
        "common_line": bool(shared_lines),
        "allow_rotation": len({p.rotation_deg for p in placements}) > 1,
        "rows": rows,
        "cols": cols,
        "ups": len(placements),
        "yield_pct": yield_pct,
        "gross_yield_pct": gross_yield_pct,
        "placements": [p.to_dict() for p in placements],
        "rules": RULES_VERSION,
    }
    built = BuiltLayout(
        spec=spec,
        dieline=composed,
        checks=checks,
        overall=ov,
        cf2=write_cf2(composed),
        shared_cut_count=len(shared_lines),
        shared_cut_length_in=shared_len,
        ups_polygons=up_polys,
        shared_segments=shared_lines,
    )
    summary = {
        **spec,
        "overall": ov,
        "shared_cut_count": len(shared_lines),
        "shared_cut_length_in": round(shared_len, 4),
        "checks": [c.to_dict() for c in checks],
    }
    return built, summary


def _compute_mixed_candidates(
    parts_list: list[tuple[str, Dieline]],
    sheet_variants: list[tuple[float, float, float, float, str, bool]],
    margins: LayoutMargins,
    allow_rotation: bool,
    common_line: bool,
    max_ups: int | None,
    press_machine: Machine | None,
) -> list[tuple[BuiltLayout, dict[str, Any]]]:
    """Mixed-part strip layout on one sheet (e.g. partition long + short pieces
    sharing a cut line on the same board, as the shop's sample DXFs do)."""
    if len(parts_list) < 2:
        return []
    # Require matching board codes for mixed parts on one sheet.
    boards = {str(d.meta.get("board") or "") for _, d in parts_list}
    if len(boards) > 1:
        raise ValueError(f"mixed parts on one sheet must use the same board (found {', '.join(sorted(boards))})")
    parts_in = {pid: _to_inches(d) for pid, d in parts_list}
    polys = {pid: extract_outer_polygon(d) for pid, d in parts_in.items()}
    flutes = {pid: part_flute_axis(d) for pid, d in parts_in.items()}
    cap = min(DEFAULT_MAX_UPS if max_ups is None else max_ups, MAX_UPS_LIMIT)

    results: list[tuple[BuiltLayout, dict[str, Any]]] = []
    for max_w, max_h, min_w, min_h, sheet_flute, fixed_sheet in sheet_variants:
        avail_w = max_w - margins.trim_left_in - margins.trim_right_in
        avail_h = max_h - margins.gripper_in - margins.trim_top_in
        if avail_w <= 0 or avail_h <= 0:
            continue
        # Place each part in horizontal strips (rows) stacked along Y, sharing cuts where possible.
        for use_common in [True, False] if common_line else [False]:
            placements: list[UpPlacement] = []
            cur_y = margins.gripper_in
            prev_row_polys: list[list[Point]] = []
            prev_row_segs: list[Segment] = []
            idx = 0
            row_idx = 0
            ok = True
            for pid, d_in in parts_in.items():
                bw, bh = d_in.size()
                base_rot = allowed_up_rotations(flutes[pid], sheet_flute, allow_rotation=False)[0]
                rw, rh = _rot_size(bw, bh, base_rot)
                if rw > avail_w + _TOL:
                    ok = False
                    break
                # Try placing at least 1 row of this part (filling across X).
                poly_r = _transform_poly(polys[pid][0], bw, bh, base_rot)
                segs_r = [
                    _transform_segment(s, bw, bh, base_rot, 0.0, 0.0, s.op or "outline")
                    for s in d_in.segments
                    if s.type != LineType.ANNOTATION
                ]
                # Determine x pitch for repeats of this part in the row.
                dx_step = min_pitch_x(poly_r, poly_r, margins.gutter_in)
                if use_common:
                    dx0 = min_pitch_x(poly_r, poly_r, 0.0)
                    pb_s = [(x + dx0, y) for x, y in poly_r]
                    sb = [
                        _transform_segment(s, bw, bh, base_rot, dx0, 0.0, s.op or "outline")
                        for s in d_in.segments
                        if s.type != LineType.ANNOTATION
                    ]
                    can_x, _ = _can_share_cut(segs_r, sb, poly_r, pb_s)
                    if can_x:
                        dx_step = dx0
                # Determine y position relative to previous row (trying 0 and 180 for common-line).
                chosen_rot = base_rot
                if row_idx > 0:
                    y_gap = margins.gutter_in
                    if use_common:
                        # Test base_rot and (base_rot+180) if allow_rotation to see if a shared horizontal cut works.
                        rots_try = [base_rot, (base_rot + 180) % 360] if allow_rotation else [base_rot]
                        for rt in rots_try:
                            pr_t = _transform_poly(polys[pid][0], bw, bh, rt)
                            pr_at = [(x + margins.trim_left_in, y + cur_y) for x, y in pr_t]
                            sr_at = [
                                _transform_segment(s, bw, bh, rt, margins.trim_left_in, cur_y, s.op or "outline")
                                for s in d_in.segments
                                if s.type != LineType.ANNOTATION
                            ]
                            if not any(polys_overlap(pp, pr_at) for pp in prev_row_polys):
                                can_y, _ = _can_share_cut(prev_row_segs, sr_at, prev_row_polys[0], pr_at)
                                if can_y:
                                    y_gap = 0.0
                                    chosen_rot = rt
                                    break
                    cur_y += y_gap
                if cur_y + rh > max_h - margins.trim_top_in + _TOL:
                    ok = False
                    break
                # Pack copies of this part across the row, reserving at least 1 up per remaining part.
                remaining_parts = len(parts_in) - row_idx - 1
                row_budget = cap - len(placements) - remaining_parts
                col = 0
                cur_x = margins.trim_left_in
                row_polys: list[list[Point]] = []
                row_segs: list[Segment] = []
                while cur_x + rw <= max_w - margins.trim_right_in + _TOL and col < row_budget:
                    if len(placements) >= cap:
                        break
                    placements.append(
                        UpPlacement(
                            index=idx,
                            part_id=pid,
                            x=round(cur_x, 6),
                            y=round(cur_y, 6),
                            rotation_deg=chosen_rot,
                            row=row_idx,
                            col=col,
                            width_in=round(rw, 6),
                            height_in=round(rh, 6),
                        )
                    )
                    row_polys.append(_transform_poly(polys[pid][0], bw, bh, chosen_rot, cur_x, cur_y))
                    row_segs.extend(
                        _transform_segment(s, bw, bh, chosen_rot, cur_x, cur_y, s.op or "outline")
                        for s in d_in.segments
                        if s.type != LineType.ANNOTATION
                    )
                    idx += 1
                    col += 1
                    cur_x += dx_step
                if col == 0:
                    ok = False
                    break
                cur_y += rh
                prev_row_polys = row_polys
                prev_row_segs = row_segs
                row_idx += 1
            if not ok or len({p.part_id for p in placements}) < len(parts_in):
                continue

            used_w = max(p.x + p.width_in for p in placements) - margins.trim_left_in
            used_h = max(p.y + p.height_in for p in placements) - margins.gripper_in
            if fixed_sheet:
                sw, sh = max_w, max_h
            else:
                sw = min(
                    max_w, math.ceil(max(used_w + margins.trim_left_in + margins.trim_right_in, min_w) * 16 - 1e-9) / 16
                )
                sh = min(
                    max_h, math.ceil(max(used_h + margins.gripper_in + margins.trim_top_in, min_h) * 16 - 1e-9) / 16
                )
            sheet_area = sw * sh
            net_total = sum(polys[p.part_id][1] for p in placements)
            gross_total = sum(p.width_in * p.height_in for p in placements)
            yield_pct = round(min(100.0, (net_total / sheet_area) * 100.0), 2) if sheet_area > 0 else 0.0
            gross_pct = round(min(100.0, (gross_total / sheet_area) * 100.0), 2) if sheet_area > 0 else 0.0

            composed, shared_lines, up_polys = build_sheet_dieline(
                parts_in,
                placements,
                f"Mixed sheet ({len(placements)}-up)",
                sw,
                sh,
                sheet_flute,
                margins,
                press_machine.name if press_machine else None,
            )
            checks = check_layout(
                composed, parts_in, placements, up_polys, shared_lines, sw, sh, sheet_flute, margins, press_machine
            )
            if any(c.status == "fail" for c in checks):
                continue
            ov = overall(checks)
            shared_len = sum(s.length for s in shared_lines)
            spec: dict[str, Any] = {
                "part_ids": list(parts_in.keys()),
                "press": press_machine.name if press_machine else None,
                "sheet_in": {"width": round(sw, 4), "height": round(sh, 4)},
                "sheet_area_sqft": round(sheet_area / 144.0, 3),
                "sheet_flute": sheet_flute,
                "margins_in": margins.to_dict(),
                "mode": "mixed_common_line" if shared_lines else "mixed_strip",
                "common_line": bool(shared_lines),
                "allow_rotation": allow_rotation,
                "rows": row_idx,
                "cols": max((p.col for p in placements), default=0) + 1,
                "ups": len(placements),
                "yield_pct": yield_pct,
                "gross_yield_pct": gross_pct,
                "placements": [p.to_dict() for p in placements],
                "rules": RULES_VERSION,
            }
            built = BuiltLayout(
                spec=spec,
                dieline=composed,
                checks=checks,
                overall=ov,
                cf2=write_cf2(composed),
                shared_cut_count=len(shared_lines),
                shared_cut_length_in=shared_len,
                ups_polygons=up_polys,
                shared_segments=shared_lines,
            )
            summary = {
                **spec,
                "overall": ov,
                "shared_cut_count": len(shared_lines),
                "shared_cut_length_in": round(shared_len, 4),
                "checks": [c.to_dict() for c in checks],
            }
            results.append((built, summary))
    return results


def compute_candidates(
    parts: list[tuple[str, Dieline]],
    *,
    press: str | None = None,
    sheet: dict[str, Any] | None = None,
    margins: LayoutMargins | None = None,
    max_ups: int | None = None,
    allow_rotation: bool = True,
    common_line: bool = True,
    sheet_flute: str | None = None,
) -> list[tuple[BuiltLayout, dict[str, Any]]]:
    """Compute and rank multi-up layout candidates for one part (or compatible mixed parts).

    Exactly one of `press` or `sheet` ({w, h}) should be given (or both: a custom sheet
    checked against a press). Returns up to MAX_CANDIDATES (BuiltLayout, summary) pairs,
    ranked by ups per sheet and board yield %.
    """
    if not parts:
        raise ValueError("at least one part is required")
    if press is None and sheet is None:
        raise ValueError("specify either a press name (e.g. 'Flatbed 60 x 46') or a sheet {w, h}")
    if max_ups is not None and (isinstance(max_ups, bool) or not isinstance(max_ups, int) or max_ups < 1):
        raise ValueError("max_ups must be a whole number of at least 1")
    if max_ups is not None and max_ups > MAX_UPS_LIMIT:
        raise ValueError(f"max_ups can be at most {MAX_UPS_LIMIT}")
    effective_max_ups = DEFAULT_MAX_UPS if max_ups is None else max_ups

    mrg = margins or LayoutMargins()
    press_machine = resolve_press(press) if press is not None else None

    if sheet_flute is not None and sheet_flute not in ("x", "y"):
        raise ValueError("sheet_flute must be 'x' or 'y'")

    # Build sheet size variants: (max_w, max_h, min_w, min_h, flute_axis, fixed_sheet).
    variants: list[tuple[float, float, float, float, str, bool]] = []
    if sheet is not None:
        w = float(sheet.get("w", sheet.get("width", 0)))
        h = float(sheet.get("h", sheet.get("height", 0)))
        if not (math.isfinite(w) and math.isfinite(h) and w > 0 and h > 0):
            raise ValueError("sheet w and h must be positive finite numbers (inches)")
        fl = sheet_flute or "y"
        variants.append((w, h, 0.0, 0.0, fl, True))
    else:
        assert press_machine is not None
        pm = press_machine
        if pm.feed:
            # Slotter: first figure is along feed (y), second is across machine (x).
            mx_y, mx_x = pm.max_size
            mn_y, mn_x = pm.min_size or (0.0, 0.0)
            fl = sheet_flute or "y"
            variants.append((mx_x, mx_y, mn_x, mn_y, fl, False))
            if pm.skip_feed_along:
                variants.append((mx_x, pm.skip_feed_along, mn_x, mn_y, fl, False))
        else:
            mx_a, mx_b = pm.max_size
            mn_a, mn_b = pm.min_size or (0.0, 0.0)
            fl = sheet_flute or "y"
            # Die presses accept sheets fed either orientation: (max_a x max_b) and (max_b x max_a),
            # while every up on that sheet always aligns its flutes with the sheet's flute axis.
            variants.append((mx_b, mx_a, mn_b, mn_a, fl, False))
            if abs(mx_a - mx_b) > 1e-4 and 90 in pm.rotations:
                variants.append((mx_a, mx_b, mn_a, mn_b, fl, False))

    if len(parts) > 1:
        raw = _compute_mixed_candidates(
            parts, variants, mrg, allow_rotation, common_line, effective_max_ups, press_machine
        )
        return _rank_and_dedup(raw)

    part_id, d_orig = parts[0]
    d_in = _to_inches(d_orig)
    poly, net_area = extract_outer_polygon(d_in)
    p_flute = part_flute_axis(d_in)

    raw_candidates: list[tuple[BuiltLayout, dict[str, Any]]] = []
    for max_w, max_h, min_w, min_h, s_flute, fixed_sheet in variants:
        base_rots = allowed_up_rotations(p_flute, s_flute, allow_rotation=False)
        r0 = base_rots[0]
        r180 = (r0 + 180) % 360

        strategies: list[tuple[str, tuple[int, int], tuple[int, int], bool, bool]] = [
            ("grid", (r0, r0), (0, 0), False, False),
        ]
        if common_line:
            strategies += [
                ("common_line_x", (r0, r0), (0, 0), True, False),
                ("common_line_y", (r0, r0), (0, 0), False, True),
                ("common_line_both", (r0, r0), (0, 0), True, True),
            ]
        if allow_rotation:
            strategies += [
                ("alternate_rows_180", (r0, r180), (0, 0), False, False),
                ("alternate_rows_180_flip", (r180, r0), (0, 0), False, False),
                ("alternate_cols_180", (r0, r0), (0, 180), False, False),
                ("alternate_cols_180_flip", (r180, r180), (0, 180), False, False),
            ]
            if common_line:
                strategies += [
                    ("alternate_rows_180_common_y", (r0, r180), (0, 0), False, True),
                    ("alternate_rows_180_flip_common_y", (r180, r0), (0, 0), False, True),
                    ("alternate_cols_180_common_x", (r0, r0), (0, 180), True, False),
                    ("alternate_cols_180_flip_common_x", (r180, r180), (0, 180), True, False),
                    ("alternate_rows_180_common_both", (r0, r180), (0, 0), True, True),
                    ("alternate_rows_180_flip_common_both", (r180, r0), (0, 0), True, True),
                ]

        for mode, row_rots, col_rots, cx, cy in strategies:
            built, summary = _place_grid(
                part_id,
                d_in,
                poly,
                max_w,
                max_h,
                fixed_sheet,
                min_w,
                min_h,
                mrg,
                row_rots,
                col_rots,
                cx,
                cy,
                effective_max_ups,
                mode,
                s_flute,
                press_machine,
                net_area,
            )
            if built is not None and summary is not None:
                raw_candidates.append((built, summary))

    return _rank_and_dedup(raw_candidates)


def _rank_and_dedup(
    candidates: list[tuple[BuiltLayout, dict[str, Any]]],
) -> list[tuple[BuiltLayout, dict[str, Any]]]:
    """Rank candidates by ups per sheet and board yield %, dropping exact duplicates."""

    def _score(item: tuple[BuiltLayout, dict[str, Any]]) -> tuple:
        b, s = item
        warn_press = any(c.id == "layout_press" and c.status == "warn" for c in b.checks)
        simpler = 1 if s["mode"] == "grid" else 0
        return (
            0 if b.overall == "fail" else 1,
            0 if warn_press else 1,
            s["ups"],
            round(s["yield_pct"], 2),
            round(b.shared_cut_length_in, 2),
            simpler,
        )

    ordered = sorted(candidates, key=_score, reverse=True)
    seen: set[tuple] = set()
    unique: list[tuple[BuiltLayout, dict[str, Any]]] = []
    for b, s in ordered:
        sig = (
            s["ups"],
            s["rows"],
            s["cols"],
            round(s["sheet_in"]["width"], 2),
            round(s["sheet_in"]["height"], 2),
            s["common_line"],
            s["allow_rotation"],
            s["sheet_flute"],
        )
        if sig in seen:
            continue
        seen.add(sig)
        unique.append((b, s))
        if len(unique) >= MAX_CANDIDATES:
            break
    return unique


def rebuild_layout(spec: dict[str, Any], parts: dict[str, Dieline]) -> BuiltLayout:
    """Rebuild and re-check a committed layout spec against the design's current parts."""
    part_ids = list(spec.get("part_ids") or [])
    missing = [pid for pid in part_ids if pid not in parts]
    if missing:
        raise ValueError(f"layout references removed part(s): {', '.join(missing)}")
    parts_in = {pid: _to_inches(parts[pid]) for pid in part_ids}
    margins = LayoutMargins.from_dict(spec.get("margins_in"))
    sheet = spec["sheet_in"]
    sheet_w, sheet_h = float(sheet["width"]), float(sheet["height"])
    sheet_flute = str(spec.get("sheet_flute", "y"))
    press_name = spec.get("press")
    press_machine = resolve_press(press_name) if press_name else None

    # Recompute each placement's width/height from current part geometry (in case a part was resized).
    placements: list[UpPlacement] = []
    for raw in spec.get("placements") or []:
        up = UpPlacement.from_dict(raw)
        bw, bh = parts_in[up.part_id].size()
        pw, ph = _rot_size(bw, bh, up.rotation_deg)
        placements.append(
            UpPlacement(up.index, up.part_id, up.x, up.y, up.rotation_deg, up.row, up.col, round(pw, 6), round(ph, 6))
        )

    composed, shared_lines, up_polys = build_sheet_dieline(
        parts_in,
        placements,
        f"Sheet layout ({len(placements)}-up)",
        sheet_w,
        sheet_h,
        sheet_flute,
        margins,
        press_name,
    )
    checks = check_layout(
        composed, parts_in, placements, up_polys, shared_lines, sheet_w, sheet_h, sheet_flute, margins, press_machine
    )
    ov = overall(checks)
    sheet_area = sheet_w * sheet_h
    part_areas = {pid: extract_outer_polygon(d)[1] for pid, d in parts_in.items()}
    net_total = sum(part_areas[p.part_id] for p in placements)
    gross_total = sum(p.width_in * p.height_in for p in placements)
    yield_pct = round(min(100.0, (net_total / sheet_area) * 100.0), 2) if sheet_area > 0 else 0.0
    gross_pct = round(min(100.0, (gross_total / sheet_area) * 100.0), 2) if sheet_area > 0 else 0.0
    updated_spec = {
        **spec,
        "placements": [p.to_dict() for p in placements],
        "yield_pct": yield_pct,
        "gross_yield_pct": gross_pct,
        "sheet_area_sqft": round(sheet_area / 144.0, 3),
    }
    return BuiltLayout(
        spec=updated_spec,
        dieline=composed,
        checks=checks,
        overall=ov,
        cf2=write_cf2(composed),
        shared_cut_count=len(shared_lines),
        shared_cut_length_in=sum(s.length for s in shared_lines),
        ups_polygons=up_polys,
        shared_segments=shared_lines,
    )


# ------------------------------------------------------------------ rendering (PNG for agent & cards)


def render_layout_png(built: BuiltLayout) -> tuple[bytes, dict[str, Any]]:
    """Render a clear PNG preview of a multi-up sheet layout (sheet, margins, gripper, ups, flute)."""
    spec = built.spec
    sw = float(spec["sheet_in"]["width"])
    sh = float(spec["sheet_in"]["height"])
    margins = LayoutMargins.from_dict(spec.get("margins_in"))
    sheet_flute = str(spec.get("sheet_flute", "y"))

    pad = 96
    footer = 54
    max_side = 1280
    scale = min((max_side - 2 * pad) / max(sw, 1.0), (max_side - 2 * pad - footer) / max(sh, 1.0))
    w = max(int(sw * scale) + 2 * pad, 640)
    h = int(sh * scale) + 2 * pad + footer

    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        small = ImageFont.load_default(size=12)
        normal = ImageFont.load_default(size=14)
    except Exception:
        small = normal = ImageFont.load_default()

    ox = (w - sw * scale) / 2
    oy = pad

    def px(pt: Point) -> Point:
        return (ox + pt[0] * scale, oy + (sh - pt[1]) * scale)

    # Sheet board fill and outline.
    p_ll, p_ur = px((0.0, 0.0)), px((sw, sh))
    draw.rectangle([p_ll[0], p_ur[1], p_ur[0], p_ll[1]], fill=(248, 245, 238), outline=(70, 70, 70), width=2)

    # Gripper band at bottom (y = 0 .. gripper_in).
    if margins.gripper_in > 0:
        g_top = px((0.0, margins.gripper_in))[1]
        draw.rectangle([p_ll[0] + 1, g_top, p_ur[0] - 1, p_ll[1] - 1], fill=(252, 235, 210))
        draw.line([(p_ll[0], g_top), (p_ur[0], g_top)], fill=(190, 120, 40), width=1)
        draw.text((p_ll[0] + 6, g_top + 2), f'Gripper {fmt_in(margins.gripper_in)}"', fill=(140, 80, 15), font=small)

    # Usable area dashed border.
    u_ll = px((margins.trim_left_in, margins.gripper_in))
    u_ur = px((sw - margins.trim_right_in, sh - margins.trim_top_in))
    draw.rectangle([u_ll[0], u_ur[1], u_ur[0], u_ll[1]], outline=(150, 150, 150), width=1)

    # Fill each up softly so placements stand out.
    for poly in built.ups_polygons:
        pts = [px(pt) for pt in poly]
        if len(pts) >= 3:
            draw.polygon(pts, fill=(255, 255, 255))

    # Draw segments.
    colours = {
        LineType.CUT: (20, 20, 20),
        LineType.CREASE: (30, 90, 220),
        LineType.PERFORATION: (220, 120, 0),
        LineType.SCORE: (0, 150, 80),
    }
    for s in built.dieline.segments:
        col = colours.get(s.type)
        if col is None:
            continue
        is_shared = bool(s.op and s.op.startswith("shared_"))
        if is_shared:
            col = (200, 30, 30)
        width = 2 if (s.type == LineType.CUT or is_shared) else 1
        if isinstance(s, Line):
            draw.line([px(s.start), px(s.end)], fill=col, width=width)
        else:
            pts = [px(p) for p in _sample_arc(s)]
            if len(pts) >= 2:
                draw.line(pts, fill=col, width=width)

    # Label each up.
    for raw in spec["placements"]:
        cx = raw["x"] + raw["width_in"] / 2
        cy = raw["y"] + raw["height_in"] / 2
        p = px((cx, cy))
        rot = raw["rotation_deg"]
        tag = f"#{raw['index'] + 1}" + (f" ({rot}°)" if rot else "")
        draw.text((p[0] - 18, p[1] - 7), tag, fill=(60, 60, 60), font=small)

    # Sheet dimension labels & flute direction indicator.
    draw.text((ox + sw * scale / 2 - 48, oy - 24), f"Sheet W: {fmt_in(sw)} in", fill=(30, 30, 30), font=normal)
    draw.text((p_ur[0] + 8, oy + sh * scale / 2 - 8), f'H: {fmt_in(sh)}"', fill=(30, 30, 30), font=small)
    flute_txt = "Flute: Y (vertical)" if sheet_flute == "y" else "Flute: X (horizontal)"
    draw.text((ox, oy - 24), flute_txt, fill=(30, 90, 180), font=small)

    # Footer legend.
    press_lbl = spec.get("press") or "Custom sheet"
    line1 = (
        f"{spec['ups']}-up ({spec['cols']}x{spec['rows']}, {spec['mode']})  |  "
        f"Sheet {fmt_in(sw)} x {fmt_in(sh)} in  |  Yield {spec['yield_pct']:.1f}%  |  {press_lbl}"
    )
    line2 = "black = cut, blue = crease, red = shared cut, amber = gripper (provisional margins)"
    draw.text((12, h - footer + 8), line1, fill=(40, 40, 40), font=small)
    draw.text((12, h - footer + 28), line2, fill=(90, 90, 90), font=small)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), {
        "units": "in",
        "sheet_in": spec["sheet_in"],
        "ups": spec["ups"],
        "yield_pct": spec["yield_pct"],
        "image_px": [w, h],
    }


# ------------------------------------------------------------------ candidate registry


@dataclass(frozen=True, slots=True)
class SheetCandidate:
    id: str
    session: str
    spec: dict[str, Any]
    binding: tuple[str, int] | None
    boards: tuple[tuple[str, float, float, float], ...]
    rules: str
    summary: dict[str, Any] = field(default_factory=dict)
    turn: int = 0


def _boards_snapshot(part_boards: list[str]) -> tuple[tuple[str, float, float, float], ...]:
    out = []
    for code in sorted(set(part_boards)):
        b = get_board(code)
        out.append((b.id, b.cal, b.il, b.og))
    return tuple(out)


class SheetLayoutRegistry:
    """Stores sheet-layout candidates per chat session (like layouts.Registry for partitions)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_id: dict[tuple[str, str], SheetCandidate] = {}
        self._order: list[tuple[str, str]] = []
        self._next: dict[str, int] = {}

    def offer(
        self,
        session: str,
        found: list[tuple[BuiltLayout, dict[str, Any]]],
        binding: tuple[str, int] | None,
        part_boards: list[str],
        turn: int = 0,
    ) -> list[dict[str, Any]]:
        """Register candidates; returns them with unique ids (s1, s2, ... never reused in a session)."""
        out: list[dict[str, Any]] = []
        boards = _boards_snapshot(part_boards)
        with self._lock:
            for built, summary in found:
                n = self._next.get(session, 0) + 1
                self._next[session] = n
                cid = f"s{n}"
                cand = SheetCandidate(
                    id=cid,
                    session=session,
                    spec=dict(built.spec),
                    binding=binding,
                    boards=boards,
                    rules=RULES_VERSION,
                    summary=summary,
                    turn=turn,
                )
                self._by_id[(session, cid)] = cand
                self._order.append((session, cid))
                out.append({"id": cid, **summary})
            mine = [k for k in self._order if k[0] == session]
            for key in mine[:-MAX_REGISTRY_PER_SESSION]:
                self._by_id.pop(key, None)
                self._order.remove(key)
        return out

    def get(self, session: str, cid: str, binding: tuple[str, int] | None) -> SheetCandidate:
        with self._lock:
            cand = self._by_id.get((session, cid))
        if cand is None:
            raise ValueError(f"no sheet layout candidate {cid!r} in this chat; run layout_sheet again")
        if cand.binding != binding:
            raise ValueError(
                f"sheet layout candidate {cid} has expired: the design changed since it was offered. "
                "Run layout_sheet again for fresh candidates"
            )
        if cand.rules != RULES_VERSION:
            raise ValueError(f"sheet layout candidate {cid} has expired: the layout rules changed")
        return cand

    def expire_session(self, session: str) -> None:
        with self._lock:
            for key in [k for k in self._order if k[0] == session]:
                self._by_id.pop(key, None)
                self._order.remove(key)
