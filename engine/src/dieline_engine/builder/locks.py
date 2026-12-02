"""Locks: engine-made slots and slits for lock tabs and tucks (docs/DESIGN-SYSTEM.md, "Fold model / Lock tabs
and slots").

A lock is a tab (or a tuck) that goes into a receiving face (its mate). Nothing about the opening comes from
the agent: it's made from the folded part.

- **Into** (the tab crosses its mate, as a rollover's tab goes down through the base): the tab's inner and
  outer surfaces are projected onto the mate along the tab's own direction (its insertion path) where it
  crosses the mate's inside surface. That is the landing band. The slot covers the band plus a clearance
  each side (default 1/32): one CAL plus two clearances wide for a single-thickness tab, centred on the band,
  and the tab's width at the crossing plus two clearances long. A tuck catching in a slit gets a single cut
  along the band's middle instead.
- **Through** (the tab lies along its mate, as a corner lock's tongue weaves through the wall it lies
  against): a slit across the tab's root, as long as the tab is wide plus a clearance each end.
- A slot whose band reaches into the crease zone of the mate's near edge (within IL of the score) runs to the
  score: it splits the crease and cuts into the face.
- A standard's own opening (`slot: {from: edge, depth}`) runs from the near edge's score line `depth` into
  the face, along the tab plus the clearance; the band must lie inside it.
- Corners: radius at most half the slot's width and at least the minimum bend radius (1/8 in); when it can't be
  both, square.

After the openings are cut, hinge connectivity is rebuilt: a hinge whose crease is cut away entirely no
longer joins its panels, and a panel left with no connection is refused.

The insertion motion is checked by the assembly sweep (fold.py): a tab that meets its mate away from its slot
while folding (it comes in on an arc) needs board flex; a weave can only be checked in its final pose.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from ..geometry import Line, LineType, Operation
from . import geom as g
from .fold import V3, v_add, v_dot, v_mul, v_sub
from .model import BuilderRefused

CLEARANCE = 1 / 32  # spec default, provisional
MIN_BEND_RADIUS = 1 / 8  # 2-pt steel rule (as partitions.py)


@dataclass(slots=True)
class Lock:
    tab: str
    mate: str
    near: str
    kind: str  # into | through | tuck
    opening: str = "slot"  # slot | slit | none
    poly: list[g.Pt] = field(default_factory=list)  # the opening in the mate's face frame (slot) or its 2 ends (slit)
    flat: list[g.Pt] = field(default_factory=list)
    width: float = 0.0
    length: float = 0.0
    from_edge: float = 0.0  # distance from the near edge's line to the slot's near side
    along: float = 0.0  # distance from the near edge's start (its first named end) to the slot's start
    radius: float = 0.0
    splits: bool = False
    status: str = "fits"  # fits | flex | final | interferes (a friction tuck reaching past what holds it)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "tab": self.tab,
            "mate": self.mate,
            "near": self.near,
            "kind": self.kind,
            "opening": self.opening,
            "status": self.status,
        }
        if self.opening != "none":
            out.update(
                width_in=round(self.width, 6),
                length_in=round(self.length, 6),
                from_edge_in=round(self.from_edge, 6),
                along_in=round(self.along, 6),
            )
            if self.radius:
                out["corner_radius_in"] = round(self.radius, 6)
            if self.splits:
                out["splits_crease"] = True
        if self.note:
            out["note"] = self.note
        return out


def mate_edges(p: Any) -> dict[str, tuple[g.Pt, g.Pt]]:
    """The receiving face's named edges in its face frame, each running from its first named end."""
    w, h = p.width, p.height
    if p.node.is_root:
        return {
            "front": ((0, 0), (w, 0)),
            "back": ((0, h), (w, h)),
            "left": ((0, 0), (0, h)),
            "right": ((w, 0), (w, h)),
        }
    return {"hinge": ((0, 0), (w, 0)), "free": ((0, h), (w, h)), "left": ((0, 0), (0, h)), "right": ((w, 0), (w, h))}


def _line_dist(p: g.Pt, a: g.Pt, b: g.Pt) -> float:
    u = g.unit(g.sub(b, a))
    return abs(g.cross(u, g.sub(p, a)))


def _x_range(poly: list[g.Pt], y: float) -> tuple[float, float] | None:
    xs = []
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        if (y0 - y) * (y1 - y) <= 0 and abs(y1 - y0) > 1e-12:
            xs.append(x0 + (y - y0) * (x1 - x0) / (y1 - y0))
        elif abs(y0 - y) <= 1e-12:
            xs.append(x0)
    return (min(xs), max(xs)) if xs else None


def make(part: Any, tab: str, spec: dict[str, Any], kind: str = "into", opening: str = "slot") -> Lock:
    """The lock's opening, from the folded part (refused, with why, when the tab can't lock as declared)."""
    st, m = part.st, part.model
    mate, near = spec["face"], spec["near"]
    if mate not in st.nodes:
        if mate in st.attachments:
            raise BuilderRefused(
                f"{tab} mates {mate}, which makes several faces ({', '.join(st.attachments[mate])}); name one"
            )
        raise BuilderRefused(f"{tab} mates {mate!r}, which isn't a panel here")
    if mate == tab or mate in m.subtree(tab):
        raise BuilderRefused(f"{tab} can't lock into itself")
    pm, pt = part.flat.placed[mate], part.flat.placed[tab]
    edges = mate_edges(pm)
    if near not in edges:
        raise BuilderRefused(f"{tab}.mates.near must be one of {', '.join(edges)} on {mate}, got {near!r}")
    FT, FM = m.frames[tab], m.frames[mate]
    lk = Lock(tab, mate, near, kind, opening)
    clear = spec.get("clearance", CLEARANCE)
    if abs(abs(v_dot(FT.n, FM.n)) - 1) <= 0.02:
        _through(part, lk, spec, pt, pm, FT, FM, edges, clear)
    else:
        _into(part, lk, spec, pt, pm, FT, FM, edges, clear)
    lk.flat = [pm.to_flat(q) for q in lk.poly]
    return lk


def _project(P: V3, d: V3, o: V3, n: V3) -> V3 | None:
    den = v_dot(d, n)
    if abs(den) < 1e-9:
        return None
    return v_add(P, v_mul(d, v_dot(v_sub(o, P), n) / den))


def _into(part, lk, spec, pt, pm, FT, FM, edges, clear) -> None:
    m, board = part.model, part.board
    poly = m.polys[lk.tab]
    depth = pt.height
    # Heights above the mate's inside surface along its normal.
    root_h = min(v_dot(v_sub(FT.at((x, 0.0)), FM.o), FM.n) for x in (0.0, pt.width))
    tip_h = max(v_dot(v_sub(FT.at((x, depth)), FM.o), FM.n) for x in (pt.width * 0.25, pt.width * 0.75))
    if tip_h > -1e-6:
        raise BuilderRefused(
            f"{lk.tab} doesn't reach {lk.mate}: folded, its tip stops {fmt(tip_h)} in short of {lk.mate}'s inside "
            "surface. Make the tab longer or the panel it hangs from rest on the mate"
        )
    if root_h < -1e-3:
        raise BuilderRefused(f"{lk.tab}'s root is already past {lk.mate}'s inside surface when folded")
    d = FT.ey
    if v_dot(d, FM.n) > -1e-6:
        raise BuilderRefused(f"{lk.tab} doesn't point into {lk.mate} (it runs along or away from it)")
    # Where the tab crosses the mate's inside surface, along its own direction: its width there.
    y_c = v_dot(v_sub(FM.o, FT.at((0.0, 0.0))), FM.n) / v_dot(d, FM.n)
    y_c = max(0.0, min(y_c, depth))
    xr = _x_range(poly, y_c)
    if xr is None:
        raise BuilderRefused(f"{lk.tab} doesn't cross {lk.mate}")
    pts = []
    for x in xr:
        for s in (0.0, -(board.il + board.og)):
            P = v_add(FT.at((x, y_c)), v_mul(FT.n, s))
            Q = _project(P, d, FM.o, FM.n)
            assert Q is not None
            pts.append(FM.local(Q))
    u = g.unit(g.sub(pts[2], pts[0]))
    v = (-u[1], u[0])
    us = [g.dot(p, u) for p in pts]
    vs = [g.dot(p, v) for p in pts]
    band = (min(vs), max(vs))
    mid = sum(band) / 2
    a, b = edges[lk.near]
    if abs(g.cross(g.unit(g.sub(b, a)), u)) > 1e-3:
        raise BuilderRefused(f"{lk.tab} lands across {lk.mate}'s {lk.near} edge, not along it")
    centre = g.add(g.mul(u, (min(us) + max(us)) / 2), g.mul(v, mid))
    nearest = min(edges, key=lambda e: _line_dist(centre, *edges[e]))
    if nearest != lk.near:
        raise BuilderRefused(
            f"{lk.tab} lands nearest {lk.mate}'s {nearest} edge, not its {lk.near} edge; check mates.near"
        )
    # Distances measured from the near edge's line, inward.
    line_v = g.dot(a, v)
    inward = 1.0 if mid > line_v else -1.0
    lo_b, hi_b = sorted(((band[0] - line_v) * inward, (band[1] - line_v) * inward))
    u0, u1 = min(us) - clear, max(us) + clear
    mode = spec.get("from", "band")
    if mode == "edge" and lk.opening == "slit":
        raise BuilderRefused(
            f"{lk.tab}'s slit is cut along its landing band; slot.from: edge only applies to a slot (leave it out)"
        )
    if mode == "edge" and "depth" not in spec:
        raise BuilderRefused(
            f"{lk.tab} goes into {lk.mate}, so slot.from: edge needs depth: how far the slot runs into {lk.mate} "
            f"from its {lk.near} edge's score (e.g. \"2*CAL + IL\"), or leave from out for the engine's landing band"
        )
    if lk.opening == "slit":
        dist = (lo_b + hi_b) / 2
        lk.poly = [_pt(u, v, u0, line_v + inward * dist), _pt(u, v, u1, line_v + inward * dist)]
        lk.width, lk.length, lk.from_edge = 0.0, u1 - u0, dist
    else:
        if mode == "edge":
            near_d, far_d = 0.0, spec["depth"]
            if hi_b > far_d + 1e-6 or lo_b < -1e-6:
                raise BuilderRefused(
                    f"{lk.tab} lands {fmt(lo_b)} to {fmt(hi_b)} in from {lk.mate}'s {lk.near} edge, outside its "
                    f"{fmt(far_d)} in slot"
                )
        else:
            w = max(board.cal, hi_b - lo_b) + 2 * clear
            c = (lo_b + hi_b) / 2
            near_d, far_d = c - w / 2, c + w / 2
            if near_d < board.il:  # the crease zone: run to the score and split the crease
                near_d = 0.0
        lk.width, lk.length, lk.from_edge = far_d - near_d, u1 - u0, near_d
        lk.splits = near_d <= 1e-9
        lk.poly = [
            _pt(u, v, u0, line_v + inward * near_d),
            _pt(u, v, u1, line_v + inward * near_d),
            _pt(u, v, u1, line_v + inward * far_d),
            _pt(u, v, u0, line_v + inward * far_d),
        ]
        corners = spec.get("corners", "rule")
        lk.radius = MIN_BEND_RADIUS if corners == "rule" and MIN_BEND_RADIUS <= lk.width / 2 + 1e-9 else 0.0
    eu = g.unit(g.sub(b, a))
    lk.along = min(g.dot(g.sub(q, a), eu) for q in lk.poly)
    _inside_face(lk, pm)


def _through(part, lk, spec, pt, pm, FT, FM, edges, clear) -> None:
    """A tab lying along its mate: a slit across its root (where it passes through the mate)."""
    sep = abs(v_dot(v_sub(FT.o, FM.o), FM.n))
    if sep > 3 * part.board.cal + 1e-6:
        raise BuilderRefused(
            f"{lk.tab} lies parallel to {lk.mate} but {fmt(sep)} in away from it, so it can't pass through it"
        )
    r0, r1 = (FM.local(FT.at((x, 0.0))) for x in (0.0, pt.width))
    u = g.unit(g.sub(r1, r0))
    a, b = edges[lk.near]
    eu = g.unit(g.sub(b, a))
    if abs(g.cross(eu, u)) < 0.99:
        raise BuilderRefused(f"{lk.tab}'s root doesn't run across {lk.mate}'s {lk.near} edge")
    # Order the root from the near edge outward.
    if _line_dist(r0, a, b) > _line_dist(r1, a, b):
        r0, r1 = r1, r0
        u = (-u[0], -u[1])
    clear0 = clear
    p0 = g.sub(r0, g.mul(u, clear0))
    if spec.get("from") == "edge":
        p0 = g.sub(r0, g.mul(u, _line_dist(r0, a, b)))
    p1 = g.add(r1, g.mul(u, clear))
    lk.opening = "slit"
    lk.poly = [p0, p1]
    relief = spec.get("relief", 0.0)
    if relief:
        # A hook at the slit's far end, running the way the tab goes (the standard's L-slit).
        dirn = FM.local(v_add(FM.o, FT.ey))
        dirn = g.unit(g.sub(dirn, (0.0, 0.0)))
        lk.poly.append(g.add(p1, g.mul(dirn, relief)))
    lk.length = math.dist(p0, p1)
    lk.from_edge = _line_dist(p0, a, b)
    lk.along = g.dot(g.sub(p0, a), eu)
    lk.kind = "through"
    _inside_face(lk, pm)


def _pt(u: g.Pt, v: g.Pt, su: float, sv: float) -> g.Pt:
    return (u[0] * su + v[0] * sv, u[1] * su + v[1] * sv)


def _inside_face(lk: Lock, pm: Any) -> None:
    w, h = pm.width, pm.height
    for q in lk.poly:
        if q[0] < -1e-6 or q[0] > w + 1e-6 or q[1] < -1e-6 or q[1] > h + 1e-6:
            raise BuilderRefused(f"the opening for {lk.tab} runs off {lk.mate}; move the tab or shorten it")


def fmt(v: float) -> str:
    from ..checks import fmt_in  # noqa: PLC0415

    return fmt_in(round(abs(v), 4))


# ------------------------------------------------------------------ drawing the openings


def draw(part: Any, locks: list[Lock]) -> None:
    """Cut every opening into the blank, split the creases they cross, and rebuild hinge connectivity."""
    d = part.flat.dieline
    if not locks:
        return
    holes = [lk for lk in locks if lk.opening == "slot"]
    for i, a in enumerate(holes):
        for b in holes[i + 1 :]:
            if a.mate == b.mate and g.convex_overlap(a.poly, b.poly, tol=1e-6):
                raise BuilderRefused(f"the slots for {a.tab} and {b.tab} overlap on {a.mate}")
    slits = [lk for lk in locks if lk.opening == "slit"]
    for i, a in enumerate(slits):
        for b in slits[i + 1 :]:
            if a.mate == b.mate and _polylines_meet(a.poly, b.poly):
                raise BuilderRefused(
                    f"the slits for {a.tab} and {b.tab} meet on {a.mate}; make {a.mate} wider or the locks smaller"
                )
    for lk in locks:
        if lk.opening == "slot":
            _slot(part, d, lk)
        elif lk.opening == "slit":
            op = d.add_op(
                Operation(f"lock_slit_{lk.tab}", "slit", open_ends="free", ends_on=("hinge", "outline", "hole"))
            )
            for p, q in zip(lk.flat, lk.flat[1:]):
                d.add_line(p, q, LineType.CUT, op)
    connected(part)


def _polylines_meet(p: list[g.Pt], q: list[g.Pt], tol: float = 1e-6) -> bool:
    for a, b in zip(p, p[1:]):
        for c, e in zip(q, q[1:]):
            d1, d2 = g.cross(g.sub(b, a), g.sub(c, a)), g.cross(g.sub(b, a), g.sub(e, a))
            d3, d4 = g.cross(g.sub(e, c), g.sub(a, c)), g.cross(g.sub(e, c), g.sub(b, c))
            if (d1 * d2 <= tol) and (d3 * d4 <= tol):
                ab, ce = (
                    (min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])),
                    (min(c[0], e[0]), max(c[0], e[0]), min(c[1], e[1]), max(c[1], e[1])),
                )
                if ab[0] <= ce[1] + tol and ce[0] <= ab[1] + tol and ab[2] <= ce[3] + tol and ce[2] <= ab[3] + tol:
                    return True
    return False


def _slot(part: Any, d: Any, lk: Lock) -> None:
    pts = lk.flat
    r = lk.radius
    op = d.add_op(Operation(f"slot_{lk.tab}", "hole", closed=True))
    if lk.splits:
        _split(part, d, pts[0], pts[1], lk)
    n = len(pts)
    # Round the corners away from the split edge (all four when it doesn't split).
    rounded = {2, 3} if lk.splits else {0, 1, 2, 3}
    if r <= 1e-9:
        rounded = set()
    starts, ends = {}, {}
    for i in range(n):
        p_prev, p, p_next = pts[i - 1], pts[i], pts[(i + 1) % n]
        if i in rounded:
            a = g.add(p, g.mul(g.unit(g.sub(p_prev, p)), r))
            b = g.add(p, g.mul(g.unit(g.sub(p_next, p)), r))
            ends[i], starts[i] = a, b
        else:
            ends[i] = starts[i] = p
    cw = g.area(pts) < 0
    for i in range(n):
        j = (i + 1) % n
        if not g.same(starts[i], ends[j], 1e-9):
            d.add_line(starts[i], ends[j], LineType.CUT, op)
        if j in rounded:
            p_prev, p, p_next = pts[i], pts[j], pts[(j + 1) % n]
            c = g.add(
                g.add(p, g.mul(g.unit(g.sub(p_prev, p)), r)),
                g.mul(g.unit(g.sub(p_next, p)), r),
            )
            d.add_arc(ends[j], starts[j], c, cw, LineType.CUT, op=op)


def _split(part: Any, d: Any, a: g.Pt, b: g.Pt, lk: Lock) -> None:
    """Remove the crease between a and b (the slot's edge on the score line)."""
    u = g.unit(g.sub(b, a))
    L = math.dist(a, b)
    keep = []
    cut = False
    for s in d.segments:
        if not (isinstance(s, Line) and s.type == LineType.CREASE):
            keep.append(s)
            continue
        if abs(g.cross(u, g.sub(s.start, a))) > 1e-6 or abs(g.cross(u, g.sub(s.end, a))) > 1e-6:
            keep.append(s)
            continue
        t0, t1 = sorted((g.dot(g.sub(s.start, a), u), g.dot(g.sub(s.end, a), u)))
        if t1 <= 1e-6 or t0 >= L - 1e-6:
            keep.append(s)
            continue
        cut = True
        for lo, hi in ((t0, min(t1, 0.0)), (max(t0, L), t1)):
            if hi - lo > 1e-6:
                keep.append(Line(_r(g.add(a, g.mul(u, lo))), _r(g.add(a, g.mul(u, hi))), s.type, s.op))
    if not cut:
        raise BuilderRefused(
            f"the slot for {lk.tab} runs to {lk.mate}'s {lk.near} edge, which isn't a crease (it would notch the "
            "outline); move the tab in from that edge"
        )
    d.segments[:] = keep
    for child, segs in part.flat.creases.items():
        out = []
        for s in segs:
            if abs(g.cross(u, g.sub(s.a, a))) > 1e-6 or abs(g.cross(u, g.sub(s.b, a))) > 1e-6:
                out.append(s)
                continue
            t0, t1 = sorted((g.dot(g.sub(s.a, a), u), g.dot(g.sub(s.b, a), u)))
            for lo, hi in ((t0, min(t1, 0.0)), (max(t0, L), t1)) if not (t1 <= 1e-6 or t0 >= L - 1e-6) else ((t0, t1),):
                if hi - lo > 1e-6:
                    out.append(g.Seg(g.add(a, g.mul(u, lo)), g.add(a, g.mul(u, hi))))
        part.flat.creases[child] = out


def _r(p: g.Pt) -> g.Pt:
    return (round(p[0], 9) + 0.0, round(p[1], 9) + 0.0)


def connected(part: Any) -> None:
    """Hinge connectivity after the openings: every panel must still reach the root through a crease (or a
    seamless join, as a lock tab has with its panel)."""
    st = part.st
    joins: dict[str, set[str]] = {n: set() for n in st.nodes}
    for n in st.nodes.values():
        if n.is_root:
            continue
        if n.extra.get("seam") == "none" or part.flat.creases.get(n.name):
            joins[n.name].add(n.parent)
            joins[n.parent].add(n.name)
    seen = {st.root.name}
    todo = [st.root.name]
    while todo:
        x = todo.pop()
        for y in joins[x]:
            if y not in seen:
                seen.add(y)
                todo.append(y)
    lost = [n for n in st.nodes if n not in seen]
    if lost:
        raise BuilderRefused(
            f"the slots cut away every crease joining {', '.join(lost)}, so it would fall off; move or shorten the tabs"
        )


# ------------------------------------------------------------------ the insertion motion


def motion(m_at: Any, lk: Lock, poly_mate: list[g.Pt], tol: float) -> str | None:
    """At one step of the sweep: where the tab meets its mate's inside surface outside its opening (a message),
    or None."""
    FT, FM = m_at.frames[lk.tab], m_at.frames[lk.mate]
    tab = m_at.polys[lk.tab]
    hs = [v_dot(v_sub(FT.at(p), FM.o), FM.n) for p in tab]
    if min(hs) > -tol or max(hs) < tol:
        return None
    pts = []
    for (p, hp), (q, hq) in zip(zip(tab, hs), zip(tab[1:] + tab[:1], hs[1:] + hs[:1])):
        if (hp > 0) != (hq > 0) and abs(hq - hp) > 1e-12:
            t = hp / (hp - hq)
            pts.append(FM.local(FT.at((p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t))))
    if len(pts) < 2:
        return None
    a, b = pts[0], pts[-1]
    opening = lk.poly if lk.opening == "slot" else []
    for f in (0.1, 0.3, 0.5, 0.7, 0.9):
        q = g.add(a, g.mul(g.sub(b, a), f))
        if not g.inside(poly_mate, q):
            continue
        if opening and (g.inside(opening, q) or _poly_near(opening, q) <= tol):
            continue
        return f"{lk.tab} meets {lk.mate} {fmt(_poly_near(opening, q) if opening else 0)} in from its opening"
    return None


def _poly_near(poly: list[g.Pt], p: g.Pt) -> float:
    best = math.inf
    for a, b in zip(poly, poly[1:] + poly[:1]):
        dd = g.sub(b, a)
        L2 = g.dot(dd, dd)
        t = 0.0 if L2 <= 1e-18 else max(0.0, min(1.0, g.dot(g.sub(p, a), dd) / L2))
        best = min(best, math.dist(p, g.add(a, g.mul(dd, t))))
    return best
