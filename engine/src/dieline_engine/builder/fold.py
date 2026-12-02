"""The builder's fold model (docs/DESIGN-SYSTEM.md, "Fold model").

**Hinge tree.** Every panel hangs from one parent by one hinge (structure.py
refuses two parents and loops), which gives each panel's 3D frame. The root
lies at z = 0 with its inside surface up (+z, toward the box's inside).

**Bend offsets** follow the geometry contract: a 90 degree crease puts the
inside corner IL inward from the score line on both panels, and the outside
corner OG outward, so a panel's inside surface spans its score-to-score size
less IL at each bounding fold. A child is placed from that corner, not rotated
about the score line. Other angles scale IL (and a reverse crease's OG) by
angle / 90; that's provisional. A reverse crease swaps the sides: the inside
surfaces meet OG beyond the score.

**Surfaces.** A panel's inside surface is its frame's plane; its outside surface
is IL + OG behind it, so an outside corner lands OG beyond the score as the
board record says (for most boards IL + OG is the caliper).

**Measuring** (the allowance policy's independent check): a line runs along the
panel just inside its inside surface; at each end it stops at the innermost (or,
for outside sizes, outermost) surface of the wall there and of every panel
stacked against that wall where the line meets it, or at the panel's own free
edge.

**Constraint graph** (a scaffold the lock and glue kinds fill): layer stacks and
resting contacts found by the model, plus whatever the kinds add.

**Assembly:** panels fold one at a time in `sequence` order, each swept from
flat to its angle in 10 degree steps against everything folded before it. The
board is its inside surface with a one-caliper band. The result is one of: fits
through the motion, interferes (with where), or needs board flex the model
doesn't simulate (two panels closing onto the same plane).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from . import geom as g
from .geom import Pt
from .layout import Placed
from .model import Node, Structure

V3 = tuple[float, float, float]
EPS_LINE = 1e-3  # the measuring line runs this far inside the inside surface
STEP_DEG = 10.0


def v_add(a: V3, b: V3) -> V3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def v_sub(a: V3, b: V3) -> V3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def v_mul(a: V3, k: float) -> V3:
    return (a[0] * k, a[1] * k, a[2] * k)


def v_dot(a: V3, b: V3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a: V3, b: V3) -> V3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def v_len(a: V3) -> float:
    return math.sqrt(v_dot(a, a))


@dataclass(frozen=True, slots=True)
class Frame3:
    o: V3  # 3D point of the face frame's (0, 0) (on a child: its score line, after the bend offset)
    ex: V3
    ey: V3
    n: V3  # the inside surface's normal (toward the box's inside)

    def at(self, p: Pt) -> V3:
        return v_add(self.o, v_add(v_mul(self.ex, p[0]), v_mul(self.ey, p[1])))

    def vec(self, p: Pt) -> V3:
        return v_add(v_mul(self.ex, p[0]), v_mul(self.ey, p[1]))

    def local(self, q: V3) -> Pt:
        d = v_sub(q, self.o)
        return (v_dot(d, self.ex), v_dot(d, self.ey))


@dataclass(slots=True)
class Constraint:
    kind: str  # stack | rest | glue | lock
    a: str
    b: str
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        out = {"kind": self.kind, "a": self.a, "b": self.b}
        if self.note:
            out["note"] = self.note
        return out


@dataclass(slots=True)
class End:
    """One end of a measured size: the wall it stops at (None: a free edge) and the panels stacked there."""

    name: str  # left | right | front | back | hinge | free
    wall: str | None
    t: float  # where the measurement stops, along the line
    stack: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Measure:
    panel: str
    dim: str  # w | h | depth
    value: float
    ends: tuple[End, End]


class FoldModel:
    def __init__(self, st: Structure, placed: dict[str, Placed], board: Any, angles: dict[str, float] | None = None):
        self.st, self.placed, self.board = st, placed, board
        self.cal, self.il, self.og = board.cal, board.il, board.og
        self.skin = board.il + board.og  # inside surface to outside surface
        self.angles = {n.name: n.angle for n in st.nodes.values() if not n.is_root}
        if angles:
            self.angles.update(angles)
        self.rank = {name: i for i, name in enumerate(st.sequence)}
        self.rank[st.root.name] = -1
        # Convex outlines for the 3D tests (a dust flap's setback notch is far smaller than the contact band).
        self.polys = {name: _convex(g.sample(p.path, 4)) for name, p in placed.items()}
        self.frames: dict[str, Frame3] = {}
        self._build()

    # ------------------------------------------------------------ frames

    def _build(self) -> None:
        root = self.st.root.name
        self.frames[root] = Frame3((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        for name, c in self.placed.items():  # parents come first
            if name == root:
                continue
            self.frames[name] = self._child(c)

    def _child(self, c: Placed) -> Frame3:
        n = c.node
        p = self.placed[n.parent]  # type: ignore[index]
        F = self.frames[n.parent]  # type: ignore[index]
        oc = p.from_flat(c.origin)
        x3 = F.vec((g.dot(c.x, p.x), g.dot(c.x, p.y)))
        o3 = F.vec((g.dot(c.y, p.x), g.dot(c.y, p.y)))
        a3 = F.at(oc)
        ang = self.angles.get(n.name, 0.0)
        th = math.radians(ang)
        s = 1.0 if n.fold != "reverse_crease" else -1.0
        v = v_add(v_mul(o3, math.cos(th)), v_mul(F.n, s * math.sin(th)))
        nn = v_sub(v_mul(F.n, math.cos(th)), v_mul(o3, s * math.sin(th)))
        delta = (-self.il if s > 0 else self.og) * ang / 90.0
        origin = v_add(a3, v_add(v_mul(o3, delta), v_mul(v, delta)))
        return Frame3(origin, x3, v, nn)

    def poly3(self, name: str) -> list[V3]:
        F = self.frames[name]
        return [F.at(p) for p in self.polys[name]]

    def subtree(self, name: str) -> set[str]:
        out = {name}
        grew = True
        while grew:
            grew = False
            for n in self.st.nodes.values():
                if n.parent in out and n.name not in out:
                    out.add(n.name)
                    grew = True
        return out

    # ------------------------------------------------------------ measuring

    def _t(self, p0: V3, d: V3, o: V3, n: V3) -> float | None:
        den = v_dot(d, n)
        if abs(den) < 1e-9:
            return None
        return v_dot(v_sub(o, p0), n) / den

    def _contains(self, name: str, q: V3, margin: float = 1e-4) -> bool:
        F = self.frames[name]
        if abs(v_dot(v_sub(q, F.o), F.n)) > self.skin + 1e-3:
            return False
        p = F.local(q)
        poly = self.polys[name]
        if g.inside(poly, p):
            return True
        return any(_seg_dist(p, a, b) <= margin for a, b in zip(poly, poly[1:] + poly[:1]))

    def stacked(self, wall: str, p0: V3, d: V3, exclude: set[str]) -> list[tuple[str, float]]:
        """Panels lying against `wall` (parallel, within a few calipers) where the line meets them,
        with their signed offset from the wall's inside surface (+ toward the wall's inside)."""
        W = self.frames[wall]
        out = []
        for name, F in self.frames.items():
            if name == wall or name in exclude:
                continue
            if abs(abs(v_dot(F.n, W.n)) - 1.0) > 1e-6:
                continue
            off = v_dot(v_sub(F.o, W.o), W.n)
            if abs(off) > 3 * self.cal + 1e-6:
                continue
            t = self._t(p0, d, F.o, F.n)
            if t is None or not self._contains(name, v_add(p0, v_mul(d, t))):
                continue
            out.append((name, off))
        return out

    def _surfaces(self, name: str, p0: V3, d: V3) -> list[float]:
        F = self.frames[name]
        out = []
        for o in (F.o, v_sub(F.o, v_mul(F.n, self.skin))):
            t = self._t(p0, d, o, F.n)
            if t is not None:
                out.append(t)
        return out

    def wall_at(self, parent: str, edge: str) -> str | None:
        """The folded attachment that bounds a parent's edge: the longest one there."""
        cands = [p for p in self.placed.values() if p.node.parent == parent and p.node.edge == edge and p.node.fold]
        if not cands:
            return None
        return max(cands, key=lambda p: (p.width, -p.node.order)).node.name

    def line(self, node: Node, dim: str) -> tuple[V3, V3, list[tuple[str, str | None, float]]]:
        """The measuring line for a size and its two ends: (end name, wall, t of the free edge)."""
        F = self.frames[node.name]
        P = self.placed[node.name]
        if node.is_root:
            a, b = ("left", "right") if dim == "w" else ("front", "back")
            wa, wb = self.wall_at(node.name, a), self.wall_at(node.name, b)
            across = self._across(node, [w for w in (wa, wb) if w], dim)
            start = (0.0, across) if dim == "w" else (across, 0.0)
            p0 = v_add(F.at(start), v_mul(F.n, EPS_LINE))
            d = F.ex if dim == "w" else F.ey
            length = node.w if dim == "w" else node.h
            return p0, d, [(a, wa, 0.0), (b, wb, length)]
        xm = P.width / 2
        poly = self.polys[node.name]
        top = max((y for y in _ys_at(poly, xm)), default=P.height)
        p0 = v_add(F.at((xm, 0.0)), v_mul(F.n, EPS_LINE))
        return p0, F.ey, [("hinge", node.parent, 0.0), ("free", self.wall_at(node.name, "free"), top)]

    def _across(self, root: Node, walls: list[str], dim: str) -> float:
        """Where on the root to measure: the middle of the walls' common span."""
        full = root.h if dim == "w" else root.w
        lo, hi = 0.0, full
        for w in walls:
            h = self.placed[w].hinge
            assert h is not None
            k = 1 if dim == "w" else 0
            a, b = sorted((h[0][k], h[1][k]))
            if min(hi, b) - max(lo, a) > 1e-6:
                lo, hi = max(lo, a), min(hi, b)
            else:
                lo, hi = a, b
        return (lo + hi) / 2

    def measure(self, node: Node, dim: str, mode: str) -> Measure:
        """The size the folded part really has, between the surfaces `mode` names."""
        p0, d, ends = self.line(node, dim)
        out: list[End] = []
        for i, (ename, wall, t_edge) in enumerate(ends):
            if wall is None:
                out.append(End(ename, None, t_edge))
                continue
            near = i == 0
            members = [wall] + [n for n, _ in self.stacked(wall, p0, d, {node.name})]
            ts = [t for m in members for t in self._surfaces(m, p0, d)]
            if not ts:
                out.append(End(ename, wall, t_edge, members))
                continue
            inner = (max if near else min)(ts)
            outer = (min if near else max)(ts)
            out.append(End(ename, wall, inner if mode != "outside" else outer, members))
        return Measure(node.name, dim, out[1].t - out[0].t, (out[0], out[1]))

    # ------------------------------------------------------------ layers for the allowance policy

    def layers(self, node: Node, dim: str, mode: str) -> dict[str, list[str]]:
        """For each folded end of a size: the panels stacked inside (inside sizes) or outside
        (outside sizes) its wall there. Earlier in the folding order is further in; the root is first."""
        p0, d, ends = self.line(node, dim)
        out: dict[str, list[str]] = {}
        for ename, wall, _t in ends:
            if wall is None:
                continue
            found = []
            wnode = self.st.nodes[wall]
            for other, off in self.stacked(wall, p0, d, {node.name}):
                if wnode.kind == "glue_flap" and other == wnode.extra.get("mate"):
                    # Inside glue seam lies inside its mate (mate isn't wrapped inside the flap);
                    # outside glue seam wraps outside its mate.
                    inner = wnode.extra.get("seam") == "outside"
                elif abs(off) <= 1e-6:
                    inner = self.rank.get(other, 0) < self.rank.get(wall, 0)
                else:
                    inner = off > 0
                if (mode == "inside" and inner) or (mode == "outside" and not inner):
                    found.append(other)
            if found:
                out[ename] = found
        return out

    def separation(self, a: str, b: str) -> float:
        A, B = self.frames[a], self.frames[b]
        return abs(v_dot(v_sub(B.o, A.o), A.n))

    # ------------------------------------------------------------ what the folded part is

    def envelope(self) -> tuple[float, float, float]:
        """The folded part's outside size in the root's frame (x, y, z extents)."""
        pts: list[V3] = []
        for name, F in self.frames.items():
            for q in self.poly3(name):
                pts += [q, v_sub(q, v_mul(F.n, self.cal))]
        return tuple(max(p[i] for p in pts) - min(p[i] for p in pts) for i in range(3))  # type: ignore[return-value]

    def height_inside(self) -> float | None:
        """From the root's inside surface up to the first panel lying over it (a wrap's top), if any."""
        root = self.st.root
        F = self.frames[root.name]
        p0 = F.at((root.w / 2, root.h / 2))
        best = None
        for name, G in self.frames.items():
            if name == root.name or abs(abs(v_dot(G.n, F.n)) - 1) > 1e-6:
                continue
            for t in self._surfaces(name, p0, F.n):
                if t > self.cal and self._contains(name, v_add(p0, v_mul(F.n, t)), 1e-3):
                    best = t if best is None else min(best, t)
        return best

    def constraints(self) -> list[Constraint]:
        out = []
        seen = set()
        for a in self.frames:
            for b in self.frames:
                if a >= b or self._related(a, b):
                    continue
                A, B = self.frames[a], self.frames[b]
                if abs(abs(v_dot(A.n, B.n)) - 1) > 1e-6:
                    continue
                off = abs(v_dot(v_sub(B.o, A.o), A.n))
                if off <= 2 * self.cal + 1e-6 and _overlap(self, a, b):
                    key = (a, b)
                    if key not in seen:
                        seen.add(key)
                        inner, outer = (a, b) if self.rank.get(a, 0) < self.rank.get(b, 0) else (b, a)
                        out.append(Constraint("stack", inner, outer, f"{outer} lies over {inner}"))
        return out

    def _related(self, a: str, b: str) -> bool:
        na, nb = self.st.nodes[a], self.st.nodes[b]
        return na.parent == b or nb.parent == a


def _convex(pts: list[Pt]) -> list[Pt]:
    return pts if g.is_convex(pts) else g.hull(pts)


def _ys_at(poly: list[Pt], x: float) -> list[float]:
    out = []
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        if (x0 - x) * (x1 - x) <= 0 and abs(x1 - x0) > 1e-12:
            out.append(y0 + (x - x0) * (y1 - y0) / (x1 - x0))
    return out


def _seg_dist(p: Pt, a: Pt, b: Pt) -> float:
    d = g.sub(b, a)
    L2 = g.dot(d, d)
    if L2 <= 1e-18:
        return math.dist(p, a)
    t = max(0.0, min(1.0, g.dot(g.sub(p, a), d) / L2))
    return math.dist(p, g.add(a, g.mul(d, t)))


def _poly_dist(poly: list[Pt], p: Pt) -> float:
    return min(_seg_dist(p, a, b) for a, b in zip(poly, poly[1:] + poly[:1]))


def _overlap(m: FoldModel, a: str, b: str) -> bool:
    """Whether two parallel panels cover each other (projected onto a's plane)."""
    A = m.frames[a]
    pb = [A.local(q) for q in m.poly3(b)]
    return g.convex_overlap(m.polys[a], pb, tol=2 * m.cal)


# ------------------------------------------------------------------ assembly


@dataclass(slots=True)
class Assembly:
    status: str  # fits | interferes | flex | final (final pose only) | none
    message: str
    pairs: list[tuple[str, str]] = field(default_factory=list)


def _clip_line(poly: list[Pt], p: Pt, d: Pt) -> tuple[float, float] | None:
    """The parameter interval where the 2D line p + s d is inside a convex polygon."""
    lo, hi = -math.inf, math.inf
    area = g.area(poly)
    for a, b in zip(poly, poly[1:] + poly[:1]):
        e = g.sub(b, a)
        if math.hypot(*e) <= 1e-12:
            continue
        nrm = (e[1], -e[0]) if area > 0 else (-e[1], e[0])  # outward
        den = g.dot(d, nrm)
        num = g.dot(g.sub(a, p), nrm)
        if abs(den) < 1e-15:
            if num < 0:
                return None
            continue
        t = num / den
        if den > 0:
            hi = min(hi, t)
        else:
            lo = max(lo, t)
    return (lo, hi) if hi > lo else None


def interferes(m: FoldModel, a: str, b: str) -> str | None:
    """'cross' when two panels pass through each other away from their edges, 'flex' when they lie in
    one plane over each other, None when they're clear or only touch at an edge."""
    A, B = m.frames[a], m.frames[b]
    band = 2 * m.cal + m.il
    if abs(abs(v_dot(A.n, B.n)) - 1) <= 1e-6:
        off = v_dot(v_sub(B.o, A.o), A.n)
        b_lo, b_hi = (off - m.skin, off) if v_dot(A.n, B.n) > 0 else (off, off + m.skin)
        if min(0.0, b_hi) - max(-m.skin, b_lo) <= 1e-6:
            return None  # their boards touch or have air between them
        if abs(off) >= 0.5 * m.cal - 1e-9:
            return None
        pb = [A.local(q) for q in m.poly3(b)]
        return "flex" if g.convex_overlap(m.polys[a], pb, tol=band) else None
    d3 = v_cross(A.n, B.n)
    L = v_len(d3)
    d3 = v_mul(d3, 1 / L)
    # A point on both planes: solve along the in-plane direction of A perpendicular to the line.
    u = v_cross(A.n, d3)  # in A's plane
    den = v_dot(u, B.n)
    if abs(den) < 1e-12:
        return None
    s = v_dot(v_sub(B.o, A.o), B.n) / den
    q = v_add(A.o, v_mul(u, s))
    ia = _clip_line(m.polys[a], A.local(q), (v_dot(d3, A.ex), v_dot(d3, A.ey)))
    ib = _clip_line(m.polys[b], B.local(q), (v_dot(d3, B.ex), v_dot(d3, B.ey)))
    if ia is None or ib is None:
        return None
    lo, hi = max(ia[0], ib[0]), min(ia[1], ib[1])
    if hi - lo <= 1e-4:
        return None
    for f in (0.1, 0.3, 0.5, 0.7, 0.9):
        p = v_add(q, v_mul(d3, lo + (hi - lo) * f))
        da = _poly_dist(m.polys[a], A.local(p))
        db = _poly_dist(m.polys[b], B.local(p))
        if da > band and db > band:
            return "cross"
    return None


def assemble(st: Structure, placed: dict[str, Placed], board: Any, locks: Any = ()) -> Assembly:
    """Fold in sequence order, each panel swept from flat in 10 degree steps. Locks (locks.Lock) are
    checked on their own: a tab may only meet its mate inside its opening, and only in its final pose (else
    it comes in on an arc and needs flex); a weave or a friction tuck is checked in its final pose only.
    Contact between a lock (or declared kind contact pair) and its mate is the only exception besides the band
    along each hinge."""
    from .kinds import get_kind  # noqa: PLC0415
    from .locks import motion  # noqa: PLC0415

    folded = [n for n in st.sequence if st.nodes[n].fold]
    if not folded:
        return Assembly("none", "no folds")
    targets = {n.name: n.angle for n in st.nodes.values() if not n.is_root}
    exempt: set[frozenset[str]] = {frozenset((lk.tab, lk.mate)) for lk in locks if lk.mate}
    for n in st.nodes.values():
        if not n.is_root:
            for a, b in get_kind(n.kind).contact_pairs(n):
                exempt.add(frozenset((a, b)))
    done: set[str] = set()
    flex: list[tuple[str, str]] = []
    rank = {n: i for i, n in enumerate(folded)}
    seating = {}
    for lk in locks:
        anc, cur = [], st.nodes[lk.tab]
        while cur.parent is not None:
            if cur.fold:
                anc.append(cur.name)
            cur = st.nodes[cur.parent]
        seating[lk.tab] = max(anc, key=lambda a: rank.get(a, -1)) if anc else None
    for name in folded:
        m0 = FoldModel(st, placed, board, {k: (v if k in done else 0.0) for k, v in targets.items()})
        moving = m0.subtree(name)
        target = targets[name]
        steps = max(1, math.ceil(target / STEP_DEG))
        for k in range(1, steps + 1):
            angle = target * k / steps
            angles = {n: (targets[n] if n in done else 0.0) for n in targets}
            angles[name] = angle
            m = FoldModel(st, placed, board, angles)
            for a in moving:
                for b in m.frames:
                    if b in moving or m._related(a, b) or frozenset((a, b)) in exempt:
                        continue
                    hit = interferes(m, a, b)
                    if hit == "cross":
                        return Assembly(
                            "interferes",
                            f"folding {name} to {angle:.0f} degrees, {a} passes through {b}",
                            [(a, b)],
                        )
                    if hit == "flex" and k == steps and (b in done or b == st.root.name):
                        pair = tuple(sorted((a, b)))
                        if pair not in flex:
                            flex.append(pair)  # type: ignore[arg-type]
            for lk in locks:
                if lk.kind not in ("into", "tuck") or lk.opening == "none" or lk.status != "fits":
                    continue
                if lk.tab not in moving or lk.mate in moving:
                    continue
                if lk.mate != st.root.name and lk.mate not in done:
                    continue
                if name == seating.get(lk.tab) and k == steps:
                    continue  # its final pose: in its opening by construction
                why = motion(m, lk, m.polys[lk.mate], 1e-3)
                if why:
                    lk.status = "flex"
                    lk.note = (
                        f"{why} while {name} folds through {angle:.0f} degrees: it comes in on an arc, so seating "
                        "it needs the board to flex"
                    )
        done.add(name)
    notes = []
    for lk in locks:
        if lk.kind == "through":
            lk.status, lk.note = "final", "a weave through its mate: only its final pose is checked"
        if lk.status != "fits":
            notes.append(f"{lk.tab}: {lk.note}")
    tail = (" Locks: " + "; ".join(notes) + ".") if notes else ""
    bad = [lk for lk in locks if lk.status == "interferes"]
    if bad:
        return Assembly(
            "interferes",
            f"{bad[0].tab} {bad[0].note}." + (tail if len(notes) > 1 else ""),
            [(lk.tab, lk.mate) for lk in bad],
        )
    if flex:
        listed = "; ".join(f"{a} and {b}" for a, b in flex[:4]) + (" ..." if len(flex) > 4 else "")
        return Assembly(
            "flex",
            f"these panels close onto the same plane over each other: {listed}. Folding them needs board flex "
            "the model doesn't simulate." + tail,
            list(flex),
        )
    if any(lk.status == "flex" for lk in locks):
        return Assembly("flex", f"fits through the motion except for the locks.{tail}")
    if any(lk.status == "final" for lk in locks):
        return Assembly("final", f"final pose only: {len(folded)} folds swept, but not every lock's motion.{tail}")
    locked = f", {len(locks)} lock{'s' if len(locks) > 1 else ''} seated" if locks else ""
    return Assembly(
        "fits",
        f"fits through the motion: {len(folded)} folds in sequence, checked every {STEP_DEG:.0f} degrees{locked}",
    )
