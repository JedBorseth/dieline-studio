"""The flat blank of a builder part: where each panel lies, how neighbours meet at their corners,
and the outline, creases and slits that come out of it (docs/DESIGN-SYSTEM.md, "Panel builder").

Frames (the geometry contract):

- The blank is drawn inside up. The root's frame is the flat frame: x runs to the
  box's right side, y to its back, so its edges are front (y = 0), back, left
  (x = 0) and right.
- An attached panel's frame is seen from outside with its free edge up: y runs
  from its hinge to its free edge, x to its right. Seen from outside an
  inside-up drawing, that's a mirror: x = (-n_y, n_x) for the outward normal n.

Corners between neighbouring attachments (two hinges that meet end to end on one
line, or two hinges that meet at their parent's corner):

| corner | along one line (same edge, or across a hinge) | at a parent's corner |
|---|---|---|
| none   | a slit between them (default on one edge)      | open (default)        |
| slot   | a gap of `width`, square bottom on the edge (default 3/8 across a hinge: a wrap spine) | refused |
| mitre  | each side leans 45 degrees away from the meeting point | refused |
| relief | a round (or V) relief of `size` cut round the meeting point in every panel that touches it | the same |
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..geometry import Dieline, LineType, Operation
from . import geom as g
from .geom import Pt, Seg
from .kinds import get_kind
from .model import EDGE_ENDS, BuilderRefused, Corner, Node, Structure

WRAP_SLOT = 3 / 8  # the default inter-flap slot on a wrap spine (spec)
MIN_EDGE = 1 / 32  # a free edge shorter than this comes to a point


@dataclass(slots=True)
class Placed:
    node: Node
    origin: Pt  # flat point of the face frame's (0, 0)
    x: Pt  # flat direction of face +x
    y: Pt  # flat direction of face +y
    width: float
    height: float
    path: list[Seg]  # face frame, with insets and mitres
    edges: dict[str, tuple[Pt, Pt]]  # face frame straight edges, ordered by EDGE_ENDS
    hinge: tuple[Pt, Pt] | None = None  # flat: the span on the parent's edge (unordered)
    insets: list[float] = field(default_factory=lambda: [0.0, 0.0])  # face x at the left and right hinge ends
    mitres: list[bool] = field(default_factory=lambda: [False, False])
    # flat: where its crease may run, when a kind extends the hinge past the span (a lapping wall at a
    # dust-flap corner); None: the span
    crease_span: tuple[Pt, Pt] | None = None

    def to_flat(self, p: Pt) -> Pt:
        return (
            self.origin[0] + p[0] * self.x[0] + p[1] * self.y[0],
            self.origin[1] + p[0] * self.x[1] + p[1] * self.y[1],
        )

    def from_flat(self, p: Pt) -> Pt:
        d = g.sub(p, self.origin)
        return (g.dot(d, self.x), g.dot(d, self.y))

    def flat_path(self) -> list[Seg]:
        return [
            Seg(self.to_flat(s.a), self.to_flat(s.b), self.to_flat(s.center) if s.center else None, self._cw(s.cw))
            for s in self.path
        ]

    def _cw(self, cw: bool) -> bool:
        mirrored = g.cross(self.x, self.y) < 0
        return (not cw) if mirrored else cw


@dataclass(slots=True)
class Neighbours:
    a: str
    b: str
    at: Pt  # flat
    kind: str  # line (along one line) | corner (at a parent's corner)
    same_parent: bool


@dataclass(slots=True)
class Flat:
    placed: dict[str, Placed]
    corners: list[Corner]
    neighbours: list[Neighbours]
    paths: dict[str, list[Seg]]  # flat, after reliefs
    dieline: Dieline
    creases: dict[str, list[Seg]]  # per attached panel: its hinge's crease pieces
    slits: list[tuple[str, str, list[Seg]]]


# ------------------------------------------------------------------ placing panels


def _root_edges(w: float, h: float) -> dict[str, tuple[Pt, Pt]]:
    return {"front": ((0, 0), (w, 0)), "back": ((0, h), (w, h)), "left": ((0, 0), (0, h)), "right": ((w, 0), (w, h))}


def _profile_path(n: Node, w: float, d: float, insets: list[float], mitres: list[bool]) -> tuple[list[Seg], dict]:
    """The panel in its own frame: hinge along y = 0 from x = 0 to w, free edge at y = d."""
    if "outline" in n.extra:  # a kind draws this face's outline (a dust flap)
        return n.extra["outline"](n, w, d, insets, mitres)
    p = n.profile
    iL, iR = insets
    tl = math.tan(math.radians(max(p.left_deg if p.kind == "tapered" else 0.0, 45.0 if mitres[0] else 0.0)))
    tr = math.tan(math.radians(max(p.right_deg if p.kind == "tapered" else 0.0, 45.0 if mitres[1] else 0.0)))
    if p.kind == "rounded" and any(mitres):
        raise BuilderRefused(f"{n.name} has a rounded free end, so its corner can't be mitred; use a slot or relief")
    if p.kind == "rounded":
        r = p.radius
        if r > d + 1e-9 or 2 * r > w - iL - iR + 1e-9:
            raise BuilderRefused(
                f"{n.name}'s rounded corners (radius {r:.4g} in) don't fit a panel {w - iL - iR:.4g} x {d:.4g} in"
            )
        a, b = (iL, 0.0), (w - iR, 0.0)
        c1, c2 = (w - iR, d - r), (w - iR - r, d)
        c3, c4 = (iL + r, d), (iL, d - r)
        path: list[Seg] = [Seg(a, b)]
        if d - r > 1e-9:
            path.append(Seg(b, c1))
        path.append(Seg(c1 if d - r > 1e-9 else b, c2, (w - iR - r, d - r), False))
        if c2[0] - c3[0] > 1e-9:
            path.append(Seg(c2, c3))
        path.append(Seg(c3, c4 if d - r > 1e-9 else a, (iL + r, d - r), False))
        if d - r > 1e-9:
            path.append(Seg(c4, a))
        edges = {"free": (c3, c2), "left": (a, c4), "right": (b, c1)}
        return path, edges
    tlx, trx = iL + d * tl, w - iR - d * tr
    if trx - tlx < MIN_EDGE - 1e-9:
        raise BuilderRefused(
            f"{n.name}'s free end comes to a point ({max(trx - tlx, 0):.4g} in): its tapers, mitres or slots meet. "
            "Make it narrower or shallower, or taper it less"
        )
    pts = [(iL, 0.0), (w - iR, 0.0), (trx, d), (tlx, d)]
    return g.polygon(pts), {"free": ((tlx, d), (trx, d)), "left": (pts[0], pts[3]), "right": (pts[1], pts[2])}


def _edge_flat(parent: Placed, edge: str) -> tuple[Pt, Pt, float, str]:
    """A parent's edge in flat coordinates, ordered by its named ends, its length, and its kind of ends."""
    a, b = parent.edges[edge]
    kind = edge if parent.node.is_root or edge == "free" else f"panel_{edge}"
    return parent.to_flat(a), parent.to_flat(b), math.dist(a, b), kind


def _place_child(n: Node, parent: Placed, insets: list[float], mitres: list[bool]) -> Placed:
    a, b, length, ends = _edge_flat(parent, n.edge)  # type: ignore[arg-type]
    sp = n.span
    assert sp is not None
    if length < MIN_EDGE:
        raise BuilderRefused(f"{n.name} hangs from {parent.node.name}'s {n.edge} edge, which comes to a point")
    if sp.kind == "full":
        s0, s1 = 0.0, length
    elif sp.kind == "centred":
        s0, s1 = (length - sp.length) / 2, (length + sp.length) / 2
    else:
        if sp.ref == EDGE_ENDS[ends][0]:
            s0, s1 = sp.offset, sp.offset + sp.length
        else:
            s0, s1 = length - sp.offset - sp.length, length - sp.offset
    if s0 < -1e-6 or s1 > length + 1e-6:
        raise BuilderRefused(
            f"{n.name}'s span runs past the end of {parent.node.name}'s {n.edge} edge, which is "
            f"{length:.4g} in score to score (the span runs {s0:.4g} to {s1:.4g} in from its "
            f"{EDGE_ENDS[ends][0]} end)"
        )
    if (
        parent.node.profile.kind == "rounded"
        and n.edge in ("free", "left", "right")
        and ((n.edge == "free" and (s0 < 1e-6 or s1 > length - 1e-6)) or (n.edge != "free" and s1 > length - 1e-6))
    ):
        raise BuilderRefused(
            f"{n.name} would run into {parent.node.name}'s rounded corner, where its hinge would meet the curve "
            "tangentially (a sliver the die can't make); give it a span that stops short of the corners"
        )
    u = g.unit(g.sub(b, a))
    S0, S1 = g.add(a, g.mul(u, max(s0, 0.0))), g.add(a, g.mul(u, min(s1, length)))
    # Outward: away from the parent's middle.
    nrm = (-u[1], u[0])
    centre = parent.to_flat((parent.width / 2, parent.height / 2))
    if g.dot(g.sub(centre, S0), nrm) > 0:
        nrm = (u[1], -u[0])
    x = (-nrm[1], nrm[0])
    origin = S0 if g.dot(S0, x) <= g.dot(S1, x) else S1
    w = math.dist(S0, S1)
    # A kind may move the hinge's ends: + extends it past the span, - sets it in (face-left end first).
    ext = n.extra.get("hinge_ext") or (0.0, 0.0)
    insets = [insets[0] - ext[0], insets[1] - ext[1]]
    if insets[0] + insets[1] >= w - MIN_EDGE:
        raise BuilderRefused(f"the slots at {n.name}'s ends leave nothing of its {w:.4g} in hinge")
    custom = get_kind(n.kind).custom_path(n, w, n.depth, insets, mitres, g.same(origin, S0, 1e-6))
    if custom is not None:
        path, edges = custom
        h = n.depth if n.depth > 1e-9 else max((p[1] for p in g.sample(path, 6)), default=0.0)
    else:
        path, edges = _profile_path(n, w, n.depth, insets, mitres)
        h = n.depth
    pl = Placed(n, origin, x, nrm, w, h, path, edges, (S0, S1), list(insets), list(mitres))
    if ext[0] > 0 or ext[1] > 0:
        pl.crease_span = (pl.to_flat((min(insets[0], 0.0), 0.0)), pl.to_flat((w - min(insets[1], 0.0), 0.0)))
    return pl


def place(st: Structure, insets: dict[str, list[float]] | None = None, mitres: dict[str, list[bool]] | None = None):
    """Every panel placed on the flat blank (parents before children)."""
    insets, mitres = insets or {}, mitres or {}
    root = st.root
    out: dict[str, Placed] = {}
    rp = g.polygon([(0, 0), (root.w, 0), (root.w, root.h), (0, root.h)])
    out[root.name] = Placed(root, (0.0, 0.0), (1.0, 0.0), (0.0, 1.0), root.w, root.h, rp, _root_edges(root.w, root.h))
    todo = [n for n in st.nodes.values() if not n.is_root]
    while todo:
        ready = [n for n in todo if n.parent in out]
        for n in ready:
            out[n.name] = _place_child(
                n, out[n.parent], insets.get(n.name, [0.0, 0.0]), mitres.get(n.name, [False, False])
            )  # type: ignore[index]
        todo = [n for n in todo if n.name not in out]
    return out


# ------------------------------------------------------------------ corners


def _shared_edges(placed: dict[str, Placed]) -> None:
    """Attachments on one edge may share it only where their spans don't overlap."""
    kids = [p for p in placed.values() if p.hinge is not None]
    for i, A in enumerate(kids):
        for B in kids[i + 1 :]:
            if (A.node.parent, A.node.edge) != (B.node.parent, B.node.edge):
                continue
            a0, a1 = A.hinge  # type: ignore[misc]
            u = g.unit(g.sub(a1, a0))
            ia = sorted((0.0, g.dot(g.sub(a1, a0), u)))
            ib = sorted(g.dot(g.sub(q, a0), u) for q in B.hinge)  # type: ignore[union-attr]
            if min(ia[1], ib[1]) - max(ia[0], ib[0]) > 1e-6:
                raise BuilderRefused(
                    f"{A.node.name} and {B.node.name} overlap on {A.node.parent}'s {A.node.edge} edge; attachments "
                    "can share an edge only where their spans don't overlap"
                )


def neighbours(st: Structure, placed: dict[str, Placed]) -> list[Neighbours]:
    """Pairs of attachments whose hinges meet end to end: along one line (both on the same side),
    or at their common parent's corner."""
    _shared_edges(placed)
    out: list[Neighbours] = []
    kids = [p for p in placed.values() if p.hinge is not None]
    for i, A in enumerate(kids):
        for B in kids[i + 1 :]:
            ha, hb = A.hinge, B.hinge
            assert ha is not None and hb is not None
            meet = next(((p, q) for p in ha for q in hb if g.same(p, q, 1e-6)), None)
            if meet is None:
                continue
            t = meet[0]
            da = g.unit(g.sub(ha[1] if g.same(ha[0], t, 1e-6) else ha[0], t))
            db = g.unit(g.sub(hb[1] if g.same(hb[0], t, 1e-6) else hb[0], t))
            same_parent = A.node.parent == B.node.parent
            if abs(g.cross(da, db)) < 1e-9:
                if g.dot(da, db) > 0:
                    raise BuilderRefused(
                        f"{A.node.name} and {B.node.name} overlap on {A.node.parent}'s {A.node.edge} edge"
                        if same_parent
                        else f"{A.node.name} and {B.node.name} hinge along the same line and overlap"
                    )
                if g.dot(A.y, B.y) > 0.5:  # both on one side: neighbours along one line
                    out.append(Neighbours(A.node.name, B.node.name, t, "line", same_parent))
            elif same_parent:  # two edges of one panel, meeting at its corner
                out.append(Neighbours(A.node.name, B.node.name, t, "corner", True))
    return out


def resolve_corners(st: Structure, nb: list[Neighbours]) -> list[Corner]:
    """The corner at every neighbouring pair: as given, or the default for its kind."""
    by_pair = {frozenset((x.a, x.b)): x for x in nb}
    given = {frozenset((c.a, c.b)): c for c in st.corners}
    for key, c in given.items():
        if key not in by_pair:
            raise BuilderRefused(
                f"{c.a} and {c.b} don't meet: a corner goes between attachments whose hinges meet end to end "
                "(on one edge, across a hinge, or at their parent's corner)"
            )
    out = []
    for key, x in by_pair.items():
        c = given.get(key)
        if c is None:
            if x.kind == "line" and not x.same_parent:
                c = Corner(x.a, x.b, "slot", width=WRAP_SLOT, given=False)  # a wrap spine
            else:
                c = Corner(x.a, x.b, "none", given=False)
        elif x.kind == "corner" and c.type in ("slot", "mitre"):
            raise BuilderRefused(
                f"{c.a} and {c.b} meet at their parent's corner, where a {c.type} doesn't apply; use relief or none"
            )
        out.append(c)
    return out


def _end_of(p: Placed, t: Pt) -> int:
    """Which hinge end of a placed panel is at t: 0 for its face-left (x = 0), 1 for its right."""
    return 0 if g.same(p.origin, t, 1e-6) else 1


def insets_for(placed: dict[str, Placed], nb: list[Neighbours], corners: list[Corner]):
    ins: dict[str, list[float]] = {}
    mit: dict[str, list[bool]] = {}
    by_pair = {frozenset((x.a, x.b)): x for x in nb}
    for c in corners:
        x = by_pair[frozenset((c.a, c.b))]
        if x.kind != "line":
            continue
        for name in (c.a, c.b):
            end = _end_of(placed[name], x.at)
            if c.type == "slot":
                ins.setdefault(name, [0.0, 0.0])[end] = c.width / 2
            elif c.type == "mitre":
                mit.setdefault(name, [False, False])[end] = True
    return ins, mit


# ------------------------------------------------------------------ the drawing


def draw(st: Structure, name: str) -> Flat:
    """Place the panels (their score sizes are solved), work out the corners, and draw the blank."""
    first = place(st)
    nb = neighbours(st, first)
    corners = resolve_corners(st, nb)
    ins, mit = insets_for(first, nb, corners)
    placed = place(st, ins, mit) if (ins or mit) else first
    # Overlaps first: a guard below could otherwise mask one, and its advice would lead to this refusal next.
    _no_overlaps(placed)
    again = neighbours(st, placed)
    if {(x.a, x.b, x.kind) for x in again} != {(x.a, x.b, x.kind) for x in nb}:
        raise BuilderRefused(
            "the corner slots and mitres move panels that hang from them onto new corners; give those panels "
            "explicit spans"
        )
    paths = {n: p.flat_path() for n, p in placed.items()}
    by_pair = {frozenset((x.a, x.b)): x for x in nb}
    for c in corners:
        if c.type != "relief":
            continue
        t = by_pair[frozenset((c.a, c.b))].at
        hit = False
        for fname, path in paths.items():
            try:
                cut = g.relief(path, t, c.size, c.shape, g.sample(path))
            except ValueError as exc:
                raise BuilderRefused(f"the relief between {c.a} and {c.b} doesn't fit {fname}: {exc}") from None
            if cut is not None:
                paths[fname], hit = cut, True
        if not hit:
            raise BuilderRefused(f"the relief between {c.a} and {c.b} has no panel corner to cut")
    from .kinds import ordered  # noqa: PLC0415

    for kind in ordered(n.kind for n in st.nodes.values() if not n.is_root):
        kind.paths(st, placed, paths)
    d, creases, slits = _union(st, placed, paths, name)
    return Flat(placed, corners, nb, paths, d, creases, slits)


def _no_overlaps(placed: dict[str, Placed]) -> None:
    items = list(placed.values())
    polys = {p.node.name: g.sample(p.flat_path(), 4) for p in items}
    for i, A in enumerate(items):
        for B in items[i + 1 :]:
            if A.node.parent == B.node.name or B.node.parent == A.node.name:
                continue
            if g.overlap(polys[A.node.name], polys[B.node.name]):
                corner = _corner_flaps(placed, A, B)
                if corner:
                    raise BuilderRefused(f"panels {A.node.name} and {B.node.name} overlap in the flat blank: {corner}")
                raise BuilderRefused(
                    f"panels {A.node.name} and {B.node.name} overlap in the flat blank; they can't both be cut "
                    "from one sheet. Shorten one, change a span, or hang one from another edge"
                )


def _corner_flaps(placed: dict[str, Placed], A: Placed, B: Placed) -> str | None:
    """Why two flaps overlap when they hang from the sides of two panels that meet at their parent's
    corner (two walls of a tray): no depth or span fixes that."""
    pa, pb = placed.get(A.node.parent or ""), placed.get(B.node.parent or "")
    if pa is None or pb is None or pa is pb or pa.node.parent is None or pa.node.parent != pb.node.parent:
        return None
    if A.node.edge not in ("left", "right") or B.node.edge not in ("left", "right"):
        return None
    if abs(g.dot(pa.y, pb.y)) > 1e-6:  # the walls aren't perpendicular
        return None
    return (
        f"they hang from the sides of {pa.node.name} and {pb.node.name}, which meet at {pa.node.parent}'s corner, "
        "and perpendicular corner flaps always overlap in the flat whatever their depth or span. Put end flaps "
        "on one pair of opposite walls only"
    )


def _union(st: Structure, placed: dict[str, Placed], paths: dict[str, list[Seg]], name: str):
    pcs = g.pieces(paths)
    outline: list[Seg] = []
    creases: dict[str, list[Seg]] = {}
    slits: dict[frozenset[str], list[Seg]] = {}
    for pc in pcs:
        if len(pc.owners) == 1:
            outline.append(pc.seg)
            continue
        if len(pc.owners) > 2:
            raise BuilderRefused(f"panels {', '.join(sorted(pc.owners))} overlap along an edge")
        a, b = pc.owners
        child = a if placed[a].node.parent == b else b if placed[b].node.parent == a else None
        if child is not None and _on_hinge(placed[child], pc.seg):
            if placed[child].node.extra.get("seam") == "none":
                continue  # one piece of board with its parent (a lock tab): no line between them
            creases.setdefault(child, []).append(pc.seg)
        else:
            slits.setdefault(frozenset((a, b)), []).append(pc.seg)
    for n in placed.values():
        if n.hinge is not None and n.node.extra.get("seam") != "none" and not creases.get(n.node.name):
            raise BuilderRefused(
                f"{n.node.name}'s hinge is cut away entirely (by slots or reliefs), so it would fall off; make the "
                "corners smaller"
            )
    # Keep every point where a crease or slit ends, so pieces only join where nothing meets them.
    keep = {g._key(p) for segs in [*creases.values(), *slits.values()] for s in segs for p in (s.a, s.b)}
    outline = g.merge_lines(outline, keep)
    try:
        rings = g.loops(outline)
    except ValueError as exc:
        raise BuilderRefused(f"the blank's outline doesn't close ({exc}); check the spans and corners") from None
    rings.sort(key=lambda r: -abs(g.area(g.sample(r))))
    d = Dieline(name=name, units="in")
    ends = ("outline", "hole", "hinge", "slit")
    d.add_op(Operation("outline", "outline", closed=True))
    for s in rings[0]:
        _emit(d, s, LineType.CUT, "outline")
    for i, ring in enumerate(rings[1:], 1):
        hid = d.add_op(Operation(f"relief_{i}", "hole", closed=True))
        for s in ring:
            _emit(d, s, LineType.CUT, hid)
    from ..rules import RuleSpec  # noqa: PLC0415

    for child, segs in creases.items():
        n = placed[child].node
        krule = get_kind(n.kind).hinge_rule(n)
        rule = (
            krule if krule is not None else (RuleSpec("crease", side="reverse") if n.fold == "reverse_crease" else None)
        )
        ltype = LineType.PERFORATION if (rule is not None and rule.kind == "perforation") else LineType.CREASE
        op = d.add_op(Operation(f"hinge_{child}", "hinge", open_ends="on", ends_on=ends, rule=rule))
        for s in g.merge_lines(segs):
            _emit(d, s, ltype, op)
    out_slits = []
    for k, (pair, segs) in enumerate(sorted(slits.items(), key=lambda kv: sorted(kv[0]))):
        a, b = sorted(pair)
        op = d.add_op(Operation(f"slit_{k + 1}", "slit", open_ends="on", ends_on=ends))
        merged = g.merge_lines(segs)
        for s in merged:
            _emit(d, s, LineType.CUT, op)
        out_slits.append((a, b, merged))
    return d, {k: g.merge_lines(v) for k, v in creases.items()}, out_slits


def _on_hinge(p: Placed, s: Seg) -> bool:
    assert p.hinge is not None
    a, b = p.crease_span or p.hinge
    return all(g.on_segment(q, a, b, 1e-6) is not None for q in (s.a, s.b))


def _emit(d: Dieline, s: Seg, t: LineType, op: str) -> None:
    if s.center is None:
        d.add_line(s.a, s.b, t, op)
    else:
        d.add_arc(s.a, s.b, s.center, s.cw, t, op=op)
