"""`kind: glue_flap`: a glued seam flap with width, taper, mate face and inside/outside seam
(docs/DESIGN-SYSTEM.md, "Panel builder / Structure").

- Adds a `glue` constraint to the fold model's constraint graph.
- Checks in 3D that the folded glue flap lands parallel on its mate face, on the
  requested side (inside or outside), within board-thickness contact tolerance,
  and with adequate overlap.
- Registers a `glue_landing` keep-out zone on the mate face so features and
  artwork placed there trigger the standard glue-zone warnings.
- Supports optional 45-degree diagonal corner creases (for 4-corner glued trays
  like 4CNR-GL) and perforation hinges (for QUADLOCK).
"""

from __future__ import annotations

import math
from typing import Any

from ...checks import CheckResult, fmt_in
from ...faces import KeepOut
from ...geometry import LineType, Operation
from ...rules import RuleSpec
from .. import geom as g
from ..fold import Constraint, v_dot, v_mul, v_sub
from ..geom import Pt, Seg
from ..layout import MIN_EDGE
from ..model import BuilderRefused, Node
from . import COMMON, Kind, register

DEFAULT_TAPER = "1/4in"  # R&L standard glue-lug taper (REG-GLIO-NX, File_Box_1, QUADLOCK, TUCK_123)
MIN_CORRUGATED_WIDTH = 1.0  # provisional minimum glue flap width on corrugated board (inches)
MIN_CARTON_WIDTH = 0.5  # provisional minimum glue flap width on solid/folding carton board (inches)
SEAMS = ("inside", "outside")
HINGE_RULES = ("crease", "perf")
DIAGONAL_MODES = ("none", "crease", "cut_crease")


class GlueFlap(Kind):
    name = "glue_flap"
    description = (
        "A glued seam flap: width, taper (length setback or degrees, default 1/4 in), mate face, "
        "and seam side (inside or outside); adds a glue seam to the constraint graph and verifies landing in 3D"
    )
    fields = COMMON | frozenset({"width", "taper", "mate", "seam", "hinge_rule", "diagonal_crease"})
    role = "glue_flap"
    face_kind = "lug"
    needs_depth = False

    def parse(self, raw: dict[str, Any], node: Node, pc: Any) -> None:
        name = node.name
        has_w, has_d = "width" in raw, "depth" in raw
        if has_w and has_d:
            raise BuilderRefused(f"{name}: give width or depth for a glue_flap, not both")
        if not has_w and not has_d:
            raise BuilderRefused(f"{name}.width is required for a glue_flap (e.g. '1 1/4' or '1.5')")
        w_key = "width" if has_w else "depth"
        node.depth_expr = raw[w_key]
        node.depth_req = pc.length(raw[w_key], f"{name}.{w_key}")
        # A glue flap's width is a physical score-to-edge width unless dims was explicitly set on it.
        if "dims" not in raw:
            node.mode = "score"

        mate = raw.get("mate")
        if not isinstance(mate, str) or not mate:
            raise BuilderRefused(f"{name}.mate is required: name the panel this glue flap glues onto")
        if mate == name:
            raise BuilderRefused(f"{name}.mate can't be itself")
        if mate == node.parent:
            raise BuilderRefused(f"{name}.mate can't be its own parent {node.parent}")
        if pc.nodes and mate not in pc.nodes:
            raise BuilderRefused(
                f"{name}.mate names {mate!r}, which isn't a panel here; panels: {', '.join(pc.nodes)}"
            )

        seam = raw.get("seam", "inside")
        if seam not in SEAMS:
            raise BuilderRefused(f"{name}.seam must be 'inside' or 'outside', got {seam!r}")

        hinge_rule = raw.get("hinge_rule", "crease")
        if hinge_rule not in HINGE_RULES:
            raise BuilderRefused(f"{name}.hinge_rule must be 'crease' or 'perf', got {hinge_rule!r}")

        diag = raw.get("diagonal_crease", "none")
        if diag not in DIAGONAL_MODES:
            raise BuilderRefused(
                f"{name}.diagonal_crease must be 'none', 'crease' or 'cut_crease', got {diag!r}"
            )

        if "taper" in raw and "profile" in raw and raw["profile"] != "square":
            raise BuilderRefused(f"{name}: give taper or profile, not both")
        taper = _parse_taper(raw.get("taper"), name, pc, use_profile=("taper" not in raw and "profile" in raw))

        node.extra["mate"] = mate
        node.extra["seam"] = seam
        node.extra["taper"] = taper
        node.extra["hinge_rule"] = hinge_rule
        node.extra["diagonal_crease"] = diag

    def custom_path(
        self,
        node: Node,
        w: float,
        d: float,
        insets: list[float],
        mitres: list[bool],
        origin_is_s0: bool,
    ) -> tuple[list[Seg], dict[str, tuple[Pt, Pt]]] | None:
        taper = node.extra.get("taper")
        if taper is None:
            return None
        mode, left_v, right_v = taper
        iL, iR = insets
        if mode == "length":
            dx_l = max(left_v, d if mitres[0] else 0.0)
            dx_r = max(right_v, d if mitres[1] else 0.0)
        elif mode == "angle":
            tl = math.tan(math.radians(max(left_v, 45.0 if mitres[0] else 0.0)))
            tr = math.tan(math.radians(max(right_v, 45.0 if mitres[1] else 0.0)))
            dx_l, dx_r = d * tl, d * tr
        else:
            dx_l = d if mitres[0] else 0.0
            dx_r = d if mitres[1] else 0.0
        tlx, trx = iL + dx_l, w - iR - dx_r
        if trx - tlx < MIN_EDGE - 1e-9:
            raise BuilderRefused(
                f"{node.name}'s free end comes to a point ({max(trx - tlx, 0):.4g} in): its tapers or slots meet. "
                "Reduce taper or widen the flap's span"
            )
        pts = [(iL, 0.0), (w - iR, 0.0), (trx, d), (tlx, d)]
        return g.polygon(pts), {"free": ((tlx, d), (trx, d)), "left": (pts[0], pts[3]), "right": (pts[1], pts[2])}

    def hinge_rule(self, node: Node) -> Any:
        if node.extra.get("hinge_rule") == "perf":
            return RuleSpec("perforation", cut=0.5, tie=0.5)
        return None

    def contact_pairs(self, node: Node) -> list[tuple[str, str]]:
        mate = node.extra.get("mate")
        return [(node.name, mate)] if mate else []

    def finish(self, part: Any) -> None:
        st = part.st
        model = part.model
        cal = part.board.cal
        skin = model.skin
        for node in st.nodes.values():
            if node.kind != self.name:
                continue
            mate = node.extra["mate"]
            seam = node.extra["seam"]

            # Optional 45-degree diagonal corner fold (e.g. 4CNR-GL).
            diag_mode = node.extra.get("diagonal_crease", "none")
            if diag_mode != "none":
                _emit_diagonal(part, node, mate, diag_mode)

            # Evaluate 3D landing on mate.
            F = model.frames[node.name]
            M = model.frames[mate]
            ndot = v_dot(F.n, M.n)
            parallel = abs(abs(ndot) - 1.0) <= 1e-3

            # Signed mid-plane offset along mate's inside normal (+ = inside side of mate, - = outside side).
            f_mid = v_sub(F.o, v_mul(F.n, 0.5 * skin))
            m_mid = v_sub(M.o, v_mul(M.n, 0.5 * skin))
            c_off = v_dot(v_sub(f_mid, m_mid), M.n)
            gap = max(0.0, abs(c_off) - skin)

            proj = [M.local(q) for q in model.poly3(node.name)]
            clipped = g.clip_convex(proj, model.polys[mate])
            flap_area = abs(g.area(model.polys[node.name]))
            ov_area = abs(g.area(clipped)) if clipped else 0.0
            ov_ratio = (ov_area / flap_area) if flap_area > 1e-9 else 0.0

            landing_rect: tuple[float, float, float, float] | None = None
            if clipped and ov_area > 1e-6:
                xs = [p[0] for p in clipped]
                ys = [p[1] for p in clipped]
                landing_rect = (round(min(xs), 6), round(min(ys), 6), round(max(xs), 6), round(max(ys), 6))

            side_ok = (c_off >= -0.25 * cal - 1e-6) if seam == "inside" else (c_off <= 0.25 * cal + 1e-6)
            reasons: list[str] = []
            if not parallel:
                ang = math.degrees(math.acos(max(-1.0, min(1.0, abs(ndot)))))
                reasons.append(f"not parallel to {mate} (off by {ang:.1f} deg)")
            elif ov_ratio < 0.01:
                reasons.append(f"misses {mate} when folded")
            else:
                if not side_ok:
                    actual = "inside" if c_off > 0 else "outside"
                    reasons.append(f"lands on {mate}'s {actual} side instead of {seam}")
                if gap > 2 * cal + 1e-4:
                    reasons.append(f"gap of {fmt_in(round(gap, 4))} in from {mate}")
                if ov_ratio < 0.5:
                    reasons.append(f"only {ov_ratio * 100:.0f}% of the flap overlaps {mate}")

            status = "pass" if not reasons else "warn"
            if status == "pass":
                msg = (
                    f"{node.name} ({fmt_in(round(node.depth, 4))} in) lands on {mate}'s {seam} face "
                    f"({ov_ratio * 100:.0f}% overlap)"
                )
            else:
                msg = f"{node.name} -> {mate} ({seam} seam): " + "; ".join(reasons)

            part.constraints.append(
                Constraint("glue", node.name, mate, f"{node.name} glues to {mate} ({seam} seam; {status})")
            )
            part.seams.append(
                {
                    "panel": node.name,
                    "mate": mate,
                    "seam": seam,
                    "width_in": round(node.depth, 6),
                    "status": status,
                    "overlap_pct": round(ov_ratio * 100, 1),
                    "gap_in": round(gap, 6),
                    "landing_rect": list(landing_rect) if landing_rect else None,
                    "summary": f"{node.name} -> {mate} ({seam}, {status})",
                    "message": msg,
                }
            )

    def keep_outs(self, part: Any) -> list[tuple[str, Any]]:
        out: list[tuple[str, Any]] = []
        for s in part.seams:
            rect = s.get("landing_rect")
            if rect is not None:
                out.append(
                    (
                        s["mate"],
                        KeepOut(
                            "glue_landing",
                            tuple(rect),  # type: ignore[arg-type]
                            s["seam"],
                            f"{s['panel']} ({s['seam']} glue seam, {fmt_in(round(s['width_in'], 4))} in) lands here",
                        ),
                    )
                )
        return out

    def checks(self, part: Any) -> list[CheckResult]:
        out: list[CheckResult] = []
        min_w = MIN_CORRUGATED_WIDTH if part.board.corrugated else MIN_CARTON_WIDTH
        for s in part.seams:
            out.append(CheckResult(f"builder_glue_{s['panel']}", s["status"], s["message"]))
            if s["width_in"] < min_w - 1e-6:
                out.append(
                    CheckResult(
                        f"builder_glue_{s['panel']}_width",
                        "warn",
                        f"{s['panel']} is {fmt_in(round(s['width_in'], 4))} in wide; below the provisional "
                        f"{fmt_in(min_w)} in minimum for a glue flap on this board",
                    )
                )
        return out


def _parse_taper(raw: Any, name: str, pc: Any, *, use_profile: bool) -> tuple[str, float, float] | None:
    if use_profile:
        return None
    if raw is None:
        v = pc.length(DEFAULT_TAPER, f"{name}.taper")
        return ("length", v, v)
    if raw == "none" or raw == 0 or raw == "0":
        return ("none", 0.0, 0.0)
    if isinstance(raw, (int, float, str)) and not isinstance(raw, bool):
        v = pc.length(raw, f"{name}.taper", zero=True)
        return ("none", 0.0, 0.0) if v <= 1e-9 else ("length", v, v)
    if isinstance(raw, dict):
        if "angles" in raw:
            ang = raw["angles"]
            if len(raw) != 1 or not isinstance(ang, list) or len(ang) != 2:
                raise BuilderRefused(f"{name}.taper.angles must be [left_deg, right_deg]")
            lo = pc.number(ang[0], f"{name}.taper left", 0.0, 80.0)
            hi = pc.number(ang[1], f"{name}.taper right", 0.0, 80.0)
            return ("angle", lo, hi)
        if "angle" in raw:
            if len(raw) != 1:
                raise BuilderRefused(f"{name}.taper with angle takes no other keys")
            a = pc.number(raw["angle"], f"{name}.taper.angle", 0.0, 80.0)
            return ("angle", a, a)
        if set(raw) <= {"left", "right"} and raw:
            lo = pc.length(raw.get("left", 0), f"{name}.taper.left", zero=True)
            hi = pc.length(raw.get("right", 0), f"{name}.taper.right", zero=True)
            return ("length", lo, hi)
        if set(raw) <= {"left_deg", "right_deg"} and raw:
            lo = pc.number(raw.get("left_deg", 0), f"{name}.taper.left_deg", 0.0, 80.0)
            hi = pc.number(raw.get("right_deg", 0), f"{name}.taper.right_deg", 0.0, 80.0)
            return ("angle", lo, hi)
    raise BuilderRefused(
        f"{name}.taper must be 'none', a length (e.g. '1/4in'), {{left, right}}, "
        "{{angle: deg}} or {{angles: [left_deg, right_deg]}}"
    )


def _emit_diagonal(part: Any, node: Node, mate: str, mode: str) -> None:
    """Emit a 45-degree diagonal fold across a corner glue flap (e.g. 4CNR-GL) from the hinge end nearest mate."""
    placed = part.flat.placed[node.name]
    mate_pts = g.sample(part.flat.paths[mate], 2)
    iL, iR = placed.insets
    p_left = placed.to_flat((iL, 0.0))
    p_right = placed.to_flat((placed.width - iR, 0.0))
    d_left = min(math.dist(p_left, q) for q in mate_pts)
    d_right = min(math.dist(p_right, q) for q in mate_pts)
    from_left = d_left <= d_right

    start_local = (iL, 0.0) if from_left else (placed.width - iR, 0.0)
    ray = (1.0, 1.0) if from_left else (-1.0, 1.0)
    poly = g.sample(placed.path, 4)

    # Find where the 45-degree ray from start_local exits the flap's boundary.
    best_t = 0.0
    for a, b in zip(poly, poly[1:] + poly[:1]):
        e = g.sub(b, a)
        den = g.cross(ray, e)
        if abs(den) < 1e-12:
            continue
        diff = g.sub(a, start_local)
        t = g.cross(diff, e) / den
        u = g.cross(diff, ray) / den
        if t > 1e-5 and -1e-6 <= u <= 1.0 + 1e-6 and t > best_t:
            best_t = t
    if best_t <= 1e-4:
        return
    end_local = (start_local[0] + ray[0] * best_t, start_local[1] + ray[1] * best_t)
    d = part.flat.dieline
    ends = ("outline", "hole", "hinge", "slit")
    if mode == "cut_crease":
        rule = RuleSpec("perforation", cut=0.5, tie=0.5)
        op = d.add_op(Operation(f"glue_diag_{node.name}", "extra_score", open_ends="on", ends_on=ends, rule=rule))
        d.add_line(placed.to_flat(start_local), placed.to_flat(end_local), LineType.PERFORATION, op)
    else:
        op = d.add_op(Operation(f"glue_diag_{node.name}", "extra_score", open_ends="on", ends_on=ends))
        d.add_line(placed.to_flat(start_local), placed.to_flat(end_local), LineType.CREASE, op)


GLUE_FLAP = register(GlueFlap())
