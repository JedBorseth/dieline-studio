"""`kind: wing_lock`: a locking wing that catches in a cavity or slit
(docs/DESIGN-SYSTEM.md, "Panel builder": Structure, Fold model).

Geometry follows the shop's Brake_Shoe_Wing_Locks and MEATBOX_WL_DF_1SL detail:
- Hinge crease along the parent wall's side edge, inset from the catch end by
  `setback` (default `CAL + IL`).
- Circular cam arc of radius `R` (parent edge length, e.g. `D`) centered at the
  catch-end corner, sweeping smoothly from the wall's free edge.
- Quarter-circle blend of `small_radius` (the shop's "Wing Lock Small Radius",
  default 1/2 in) turning into the straight catch shoulder at `setback`.

Mate resolution (never from agent coordinates):
- `mode: cavity`: verifies in 3D that the folded wing seats inside the cavity
  between `mates.face` and `mates.inner_face` (or an adjacent stacked panel).
- `mode: slit`: projects the folded wing onto `mates.face` in 3D and cuts the
  slit/slot of width `band + 2 * clearance` (default 1/32 in per side) directly
  from the fold model.
"""

from __future__ import annotations

import math
from typing import Any

from ...checks import CheckResult, fmt_in
from ...geometry import LineType, Operation
from .. import geom as g
from ..fold import Constraint, v_dot, v_mul, v_sub
from ..geom import Pt, Seg
from ..layout import MIN_EDGE
from ..model import BuilderRefused, Node
from . import COMMON, Kind, register

DEFAULT_SMALL_RADIUS = "1/2in"  # shop "Wing Lock Small Radius" (WR = 0.5 in)
DEFAULT_SETBACK = "CAL + IL"  # shop wing-lock setback in Brake_Shoe_Wing_Locks & MEATBOX_WL_DF_1SL
DEFAULT_CLEARANCE = "1/32in"  # spec: slot covers landing band plus 1/32 in clearance per side
CATCH_ENDS = ("hinge", "free")
MATE_MODES = ("cavity", "slit")
MATE_KEYS = frozenset({"face", "inner_face", "mode", "clearance"})


class WingLock(Kind):
    name = "wing_lock"
    description = (
        "A wing that catches in a cavity or slit, with a circular cam arc and the shop's "
        "'Wing Lock Small Radius' shoulder (default 1/2 in); the engine verifies cavity seating "
        "or places the slit on the mate face from the 3D fold model, never from agent coordinates"
    )
    fields = COMMON | frozenset({"small_radius", "setback", "catch_end", "mates"})
    role = "wing_lock"
    face_kind = "flap"
    needs_depth = False
    needs_sequence = True

    def parse(self, raw: dict[str, Any], node: Node, pc: Any) -> None:
        name = node.name
        if "depth" in raw:
            node.depth_expr = raw["depth"]
            node.depth_req = pc.length(raw["depth"], f"{name}.depth")
        if "dims" not in raw:
            node.mode = "score"

        small_r = pc.length(raw.get("small_radius", DEFAULT_SMALL_RADIUS), f"{name}.small_radius", zero=True)
        setback = pc.length(raw.get("setback", DEFAULT_SETBACK), f"{name}.setback", zero=True)
        catch_end = raw.get("catch_end", "hinge")
        if catch_end not in CATCH_ENDS:
            raise BuilderRefused(f"{name}.catch_end must be 'hinge' or 'free', got {catch_end!r}")

        mates = raw.get("mates")
        if not isinstance(mates, dict):
            raise BuilderRefused(
                f"{name}.mates is required: {{face, mode: 'cavity' | 'slit', inner_face?, clearance?}} "
                "(the engine places any slit from the mate, never from coordinates)"
            )
        unknown = sorted(set(mates) - MATE_KEYS)
        if unknown:
            raise BuilderRefused(
                f"{name}.mates has no field(s) {', '.join(unknown)}; it supports {', '.join(sorted(MATE_KEYS))} "
                "(slits are placed from the mate face by the fold model, never from coordinates or offsets)"
            )
        face = mates.get("face")
        if not isinstance(face, str) or not face:
            raise BuilderRefused(f"{name}.mates.face is required: name the receiving panel")
        if face == name:
            raise BuilderRefused(f"{name}.mates.face can't be itself")
        if face == node.parent:
            raise BuilderRefused(f"{name}.mates.face can't be its own parent {node.parent}")
        if pc.nodes and face not in pc.nodes:
            raise BuilderRefused(
                f"{name}.mates.face names {face!r}, which isn't a panel here; panels: {', '.join(pc.nodes)}"
            )
        inner_face = mates.get("inner_face")
        if inner_face is not None:
            if not isinstance(inner_face, str) or not inner_face:
                raise BuilderRefused(f"{name}.mates.inner_face must name a panel")
            if inner_face in (name, face):
                raise BuilderRefused(f"{name}.mates.inner_face must be a different panel from {name} and {face}")
            if pc.nodes and inner_face not in pc.nodes:
                raise BuilderRefused(
                    f"{name}.mates.inner_face names {inner_face!r}, which isn't a panel here; "
                    f"panels: {', '.join(pc.nodes)}"
                )
        mode = mates.get("mode", "cavity" if inner_face else "slit")
        if mode not in MATE_MODES:
            raise BuilderRefused(f"{name}.mates.mode must be 'cavity' or 'slit', got {mode!r}")
        if mode == "slit" and inner_face is not None:
            raise BuilderRefused(f"{name}.mates.inner_face goes with mode 'cavity' only")
        clearance = pc.length(mates.get("clearance", DEFAULT_CLEARANCE), f"{name}.mates.clearance", zero=True)

        node.extra["small_radius"] = small_r
        node.extra["setback"] = setback
        node.extra["catch_end"] = catch_end
        node.extra["mates"] = {
            "face": face,
            "inner_face": inner_face,
            "mode": mode,
            "clearance": clearance,
        }

    def custom_path(
        self,
        node: Node,
        w: float,
        d: float,
        insets: list[float],
        mitres: list[bool],
        origin_is_s0: bool,
    ) -> tuple[list[Seg], dict[str, tuple[Pt, Pt]]] | None:
        if any(mitres):
            raise BuilderRefused(f"{node.name} is a wing_lock and can't have a mitred corner; use none or slot")
        s_cfg = float(node.extra["setback"])
        r_s = float(node.extra["small_radius"])
        catch_end = node.extra["catch_end"]
        catch_at_left = (catch_end == "hinge") == origin_is_s0

        inset_catch = insets[0] if catch_at_left else insets[1]
        inset_far = insets[1] if catch_at_left else insets[0]
        s = max(s_cfg, inset_catch)
        w_end = w - inset_far
        R = w_end

        if w_end - s < MIN_EDGE - 1e-9:
            raise BuilderRefused(f"{node.name}'s setback ({s:.4g} in) leaves no hinge along its {w:.4g} in parent edge")
        if s + r_s >= R - 1e-4:
            raise BuilderRefused(
                f"{node.name}'s setback ({s:.4g} in) plus small_radius ({r_s:.4g} in) exceeds the wing radius "
                f"({R:.4g} in); reduce small_radius or make the parent wall deeper"
            )
        y_arc = math.sqrt(R * R - (s + r_s) ** 2)
        capped = d > 1e-9 and d < y_arc - 1e-6
        y_top = d if capped else y_arc
        if y_top <= r_s + 1e-4:
            raise BuilderRefused(
                f"{node.name}'s small_radius ({r_s:.4g} in) doesn't fit the wing's {y_top:.4g} in reach; "
                "reduce small_radius or increase depth"
            )

        # Canonical CCW path with catch shoulder at x = s and cam arc centered at (0, 0) from (w_end, 0).
        p0: Pt = (s, 0.0)
        p1: Pt = (w_end, 0.0)
        segs: list[Seg] = [Seg(p0, p1)]
        if capped:
            x_cap = math.sqrt(R * R - y_top * y_top)
            p_cap: Pt = (x_cap, y_top)
            p2: Pt = (s + r_s, y_top)
            segs.append(Seg(p1, p_cap, (0.0, 0.0), False))
            if x_cap - (s + r_s) > 1e-6:
                segs.append(Seg(p_cap, p2))
        else:
            p2 = (s + r_s, y_top)
            segs.append(Seg(p1, p2, (0.0, 0.0), False))
        if r_s > 1e-6:
            p3: Pt = (s, y_top - r_s)
            segs.append(Seg(p2, p3, (s + r_s, y_top - r_s), False))
            segs.append(Seg(p3, p0))
            shoulder = (p0, p3)
        else:
            segs.append(Seg(p2, p0))
            shoulder = (p0, p2)

        if not catch_at_left:
            segs = [_mirror_x(seg, w) for seg in reversed(segs)]
            shoulder = ((w - shoulder[0][0], shoulder[0][1]), (w - shoulder[1][0], shoulder[1][1]))

        node.extra["_shoulder"] = shoulder
        node.extra["_reach"] = y_top
        node.extra["_radius"] = R
        node.extra["_hinge_len"] = w_end - s
        edges = {
            "free": ((s, y_top), (w_end, y_top)) if catch_at_left else ((w - w_end, y_top), (w - s, y_top)),
            "left": shoulder if catch_at_left else ((w - w_end, 0.0), (w - w_end, y_top)),
            "right": ((w_end, 0.0), (w_end, y_top)) if catch_at_left else shoulder,
        }
        return segs, edges

    def contact_pairs(self, node: Node) -> list[tuple[str, str]]:
        mates = node.extra.get("mates") or {}
        out: list[tuple[str, str]] = []
        if mates.get("face"):
            out.append((node.name, mates["face"]))
        if mates.get("inner_face"):
            out.append((node.name, mates["inner_face"]))
        return out

    def finish(self, part: Any) -> None:
        st = part.st
        for node in st.nodes.values():
            if node.kind != self.name:
                continue
            mates = node.extra["mates"]
            if mates["mode"] == "cavity":
                _finish_cavity(part, node, mates)
            else:
                _finish_slit(part, node, mates)

    def checks(self, part: Any) -> list[CheckResult]:
        out: list[CheckResult] = []
        min_bend = 3 / 16 if part.board.cal >= 3 / 16 - 1e-6 else 1 / 8
        for lk in part.wing_locks:
            if lk.get("kind") != self.name:
                continue
            out.append(CheckResult(f"builder_lock_{lk['panel']}", lk["status"], lk["message"]))
            sr = lk.get("small_radius_in", 0.0)
            if 0 < sr < min_bend - 1e-6:
                out.append(
                    CheckResult(
                        f"builder_lock_{lk['panel']}_radius",
                        "warn",
                        f"{lk['panel']}'s Wing Lock Small Radius ({fmt_in(round(sr, 4))} in) is tighter than "
                        f"the provisional {fmt_in(min_bend)} in minimum bend radius",
                    )
                )
        return out


def _mirror_x(seg: Seg, w: float) -> Seg:
    def mx(p: Pt) -> Pt:
        return (w - p[0], p[1])

    # Mirroring x flips handedness; reversing a->b restores CCW order while keeping the arc sweep on the same side.
    return Seg(mx(seg.b), mx(seg.a), mx(seg.center) if seg.center is not None else None, seg.cw)


def _finish_cavity(part: Any, node: Node, mates: dict[str, Any]) -> None:
    model = part.model
    cal = part.board.cal
    mate = mates["face"]
    inner = mates.get("inner_face")
    W = model.frames[node.name]
    M = model.frames[mate]
    ndot = v_dot(W.n, M.n)
    parallel = abs(abs(ndot) - 1.0) <= 1e-3

    # Auto-detect an inner cavity wall stacked parallel inside `mate` if none was named explicitly.
    if inner is None:
        for other, F in model.frames.items():
            if other in (node.name, mate, node.parent):
                continue
            if abs(abs(v_dot(F.n, M.n)) - 1.0) > 1e-3:
                continue
            off = v_dot(v_sub(F.o, M.o), M.n)
            if cal * 0.5 <= off <= 6 * cal:
                inner = other
                break

    proj = [M.local(q) for q in model.poly3(node.name)]
    clipped = g.clip_convex(proj, model.polys[mate])
    w_area = abs(g.area(model.polys[node.name]))
    ov_area = abs(g.area(clipped)) if clipped else 0.0
    ov_ratio = (ov_area / w_area) if w_area > 1e-9 else 0.0

    # Wing mid-plane offset from mate's inside surface along mate's inside normal (+ = inside box).
    w_mid = v_sub(W.o, v_mul(W.n, 0.5 * model.skin))
    off_from_mate = v_dot(v_sub(w_mid, M.o), M.n)

    cavity_gap: float | None = None
    reasons: list[str] = []
    if not parallel:
        ang = math.degrees(math.acos(max(-1.0, min(1.0, abs(ndot)))))
        reasons.append(f"wing isn't parallel to {mate} (off by {ang:.1f} deg)")
    elif ov_ratio < 0.4:
        reasons.append(f"wing overlaps only {ov_ratio * 100:.0f}% of {mate}")
    else:
        if off_from_mate < -1.5 * cal:
            reasons.append(f"wing lands outside {mate} rather than inside its cavity")
        if inner is not None:
            inner_frame = model.frames[inner]
            cavity_gap = abs(v_dot(v_sub(inner_frame.o, M.o), M.n))
            if cavity_gap < cal - 1e-4:
                reasons.append(
                    f"cavity between {mate} and {inner} is {fmt_in(round(cavity_gap, 4))} in, "
                    f"tighter than one board caliper ({fmt_in(cal)} in)"
                )
            elif off_from_mate > cavity_gap + 1.5 * cal:
                reasons.append(f"wing sits past {inner}, outside the {mate}/{inner} cavity")

    status = "pass" if not reasons else "warn"
    target = f"{mate}/{inner} cavity" if inner else f"{mate} cavity"
    if status == "pass":
        msg = (
            f"{node.name} (R {fmt_in(round(node.extra['_radius'], 4))}, WR {fmt_in(round(node.extra['small_radius'], 4))}) "
            f"seats in {target} ({ov_ratio * 100:.0f}% overlap)"
        )
    else:
        msg = f"{node.name} -> {target}: " + "; ".join(reasons)

    part.constraints.append(Constraint("lock", node.name, mate, f"{node.name} catches in {target} ({status})"))
    part.wing_locks.append(
        {
            "kind": "wing_lock",
            "panel": node.name,
            "mate": mate,
            "inner_face": inner,
            "mode": "cavity",
            "status": status,
            "overlap_pct": round(ov_ratio * 100, 1),
            "cavity_gap_in": round(cavity_gap, 6) if cavity_gap is not None else None,
            "small_radius_in": round(node.extra["small_radius"], 6),
            "setback_in": round(node.extra["setback"], 6),
            "summary": f"{node.name} in {target} ({status})",
            "message": msg,
        }
    )


def _finish_slit(part: Any, node: Node, mates: dict[str, Any]) -> None:
    """Project the folded wing onto `mates.face` and cut the receiving slit/slot from the 3D fold model."""
    model = part.model
    cal = part.board.cal
    mate = mates["face"]
    clearance = float(mates["clearance"])
    W = model.frames[node.name]
    M = model.frames[mate]
    ndot = v_dot(W.n, M.n)

    band_center: tuple[Pt, Pt] | None = None
    band_nrm: Pt | None = None
    band_width = cal
    reason: str | None = None

    if abs(ndot) < 0.7:
        # Transverse insertion: intersect wing polygon's inside plane with mate's plane (z = 0 in M).
        pts3 = model.poly3(node.name)
        crossings: list[Pt] = []
        for a, b in zip(pts3, pts3[1:] + pts3[:1]):
            za = v_dot(v_sub(a, M.o), M.n)
            zb = v_dot(v_sub(b, M.o), M.n)
            if abs(za) <= 1e-6:
                crossings.append(M.local(a))
            if (za > 1e-6 and zb < -1e-6) or (za < -1e-6 and zb > 1e-6):
                t = za / (za - zb)
                q = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)
                crossings.append(M.local(q))
        if len(crossings) < 2:
            reason = f"folded wing doesn't reach {mate}'s plane"
        else:
            # Extreme points along the intersection line.
            best_pair = max(
                ((p, q) for i, p in enumerate(crossings) for q in crossings[i + 1 :]),
                key=lambda pq: math.dist(pq[0], pq[1]),
            )
            if math.dist(*best_pair) < MIN_EDGE:
                reason = f"wing intersection with {mate} is too narrow ({math.dist(*best_pair):.4g} in)"
            else:
                band_center = best_pair
                sin_th = math.sqrt(max(1e-6, 1.0 - ndot * ndot))
                band_width = cal / sin_th
                nx, ny = v_dot(W.n, M.ex), v_dot(W.n, M.ey)
                nlen = math.hypot(nx, ny)
                band_nrm = (nx / nlen, ny / nlen) if nlen > 1e-9 else None
    else:
        # Parallel landing: project the wing's straight catch shoulder onto mate.
        off = abs(v_dot(v_sub(W.o, M.o), M.n))
        if off > 3 * cal + 1e-4:
            reason = f"wing is {fmt_in(round(off, 4))} in away from {mate} (too far to catch)"
        else:
            sh0, sh1 = node.extra["_shoulder"]
            p0, p1 = M.local(W.at(sh0)), M.local(W.at(sh1))
            if math.dist(p0, p1) < MIN_EDGE:
                reason = "wing catch shoulder is too short to form a slit"
            else:
                band_center = (p0, p1)
                u = g.unit(g.sub(p1, p0))
                band_nrm = (-u[1], u[0])

    slot_info: dict[str, Any] | None = None
    if reason is None and band_center is not None and band_nrm is not None:
        a, b = band_center
        u = g.unit(g.sub(b, a))
        # Ensure normal is strictly perpendicular to slot axis.
        nrm = (-u[1], u[0])
        if g.dot(nrm, band_nrm) < 0:
            nrm = (u[1], -u[0])
        slot_w = band_width + 2 * clearance
        # Shift center by -band_width/2 along nrm when transverse (board sits on -W.n side of W.o).
        shift = -0.5 * band_width if abs(ndot) < 0.7 else 0.0
        half_w = slot_w / 2
        mate_poly = model.polys[mate]

        # Clip the projected slot line to stay inside `mate` with a solid web at cut edges.
        from ..fold import _clip_line  # noqa: PLC0415

        mid_a = g.add(a, g.mul(nrm, shift))
        span_len = math.dist(a, b)
        clipped = _clip_line(mate_poly, mid_a, u)
        if clipped is None:
            reason = f"engine-projected slit misses {mate}"
        else:
            web = max(0.25, 2 * cal)
            lo = max(-clearance, clipped[0] + web)
            hi = min(span_len + clearance, clipped[1] - web)
            if hi - lo < max(MIN_EDGE, slot_w):
                # Fall back to tighter clearance if the panel is small, still keeping a 1/16 in web.
                lo = max(-clearance, clipped[0] + 1 / 16)
                hi = min(span_len + clearance, clipped[1] - 1 / 16)
            if hi - lo < MIN_EDGE:
                reason = f"engine-projected slit on {mate} doesn't fit inside {mate}'s boundary"
            else:
                a_ext = g.add(a, g.mul(u, lo))
                b_ext = g.add(a, g.mul(u, hi))
                slot_l = hi - lo
                c_pts_local = [
                    g.add(a_ext, g.mul(nrm, shift - half_w)),
                    g.add(b_ext, g.mul(nrm, shift - half_w)),
                    g.add(b_ext, g.mul(nrm, shift + half_w)),
                    g.add(a_ext, g.mul(nrm, shift + half_w)),
                ]
                inside_ok = all(g.inside(mate_poly, p) and _poly_margin(mate_poly, p) > 1e-3 for p in c_pts_local)
                if not inside_ok:
                    reason = f"engine-projected slit on {mate} runs onto or outside {mate}'s boundary"
                else:
                    min_bend = 3 / 16 if cal >= 3 / 16 - 1e-6 else 1 / 8
                    corner_r = slot_w / 2 if slot_w / 2 >= min_bend - 1e-6 and slot_l > slot_w + 1e-4 else 0.0
                    placed_m = part.flat.placed[mate]
                    _emit_slot(part.flat.dieline, placed_m, a_ext, b_ext, u, nrm, shift, slot_w, corner_r, node.name)
                    slot_info = {
                        "length_in": round(slot_l, 6),
                        "width_in": round(slot_w, 6),
                        "corner_radius_in": round(corner_r, 6),
                    }

    status = "pass" if reason is None else "warn"
    if status == "pass" and slot_info is not None:
        r_txt = f", R {fmt_in(slot_info['corner_radius_in'])}" if slot_info["corner_radius_in"] > 0 else ", square ends"
        msg = (
            f"{node.name} catches in engine-placed slit on {mate} "
            f"({fmt_in(round(slot_info['length_in'], 4))} x {fmt_in(round(slot_info['width_in'], 4))} in{r_txt})"
        )
    else:
        msg = f"{node.name} -> slit on {mate}: {reason}"

    part.constraints.append(Constraint("lock", node.name, mate, f"{node.name} catches in slit on {mate} ({status})"))
    part.wing_locks.append(
        {
            "kind": "wing_lock",
            "panel": node.name,
            "mate": mate,
            "mode": "slit",
            "status": status,
            "slot_in": slot_info,
            "small_radius_in": round(node.extra["small_radius"], 6),
            "setback_in": round(node.extra["setback"], 6),
            "summary": f"{node.name} slit on {mate} ({status})",
            "message": msg,
        }
    )


def _poly_margin(poly: list[Pt], p: Pt) -> float:
    best = math.inf
    for a, b in zip(poly, poly[1:] + poly[:1]):
        d = g.sub(b, a)
        L2 = g.dot(d, d)
        t = 0.0 if L2 <= 1e-18 else max(0.0, min(1.0, g.dot(g.sub(p, a), d) / L2))
        best = min(best, math.dist(p, g.add(a, g.mul(d, t))))
    return best


def _emit_slot(
    d: Any,
    placed_m: Any,
    a: Pt,
    b: Pt,
    u: Pt,
    nrm: Pt,
    shift: float,
    width: float,
    radius: float,
    wing_name: str,
) -> None:
    """Emit a closed cut slot (obround when radius == width/2, else rectangle) onto mate's flat blank."""
    half = width / 2
    op = d.add_op(Operation(f"wing_slot_{wing_name}", "hole", closed=True))
    if radius > 1e-6:
        ca = g.add(g.add(a, g.mul(u, radius)), g.mul(nrm, shift))
        cb = g.add(g.sub(b, g.mul(u, radius)), g.mul(nrm, shift))
        p0 = g.add(ca, g.mul(nrm, -half))
        p1 = g.add(cb, g.mul(nrm, -half))
        p2 = g.add(cb, g.mul(nrm, half))
        p3 = g.add(ca, g.mul(nrm, half))
        segs = [
            Seg(p0, p1),
            Seg(p1, p2, cb, False),
            Seg(p2, p3),
            Seg(p3, p0, ca, False),
        ]
    else:
        p0 = g.add(a, g.mul(nrm, shift - half))
        p1 = g.add(b, g.mul(nrm, shift - half))
        p2 = g.add(b, g.mul(nrm, shift + half))
        p3 = g.add(a, g.mul(nrm, shift + half))
        segs = [Seg(p0, p1), Seg(p1, p2), Seg(p2, p3), Seg(p3, p0)]
    for s in segs:
        fa, fb = placed_m.to_flat(s.a), placed_m.to_flat(s.b)
        if s.center is None:
            d.add_line(fa, fb, LineType.CUT, op)
        else:
            d.add_arc(fa, fb, placed_m.to_flat(s.center), placed_m._cw(s.cw), LineType.CUT, op=op)


WING_LOCK = register(WingLock())
