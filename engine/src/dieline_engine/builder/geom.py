"""2D helpers for the builder's flat layout: closed paths of lines and arcs, corner reliefs,
and the blank's outline as the union of its panels.

The panels of a builder part tile the blank: neighbours share hinge lines (and,
at a corner of type `none`, a slit), never area. So the outline is every piece
of panel boundary that only one panel has, a hinge is a piece a parent and its
child share, and a slit is a piece two other panels share. No general polygon
clipping is needed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

Pt = tuple[float, float]
EPS = 1e-7  # inches: points closer than this are the same point


@dataclass(frozen=True, slots=True)
class Seg:
    """A line (center None) or an arc around center from a to b."""

    a: Pt
    b: Pt
    center: Pt | None = None
    cw: bool = False

    @property
    def is_arc(self) -> bool:
        return self.center is not None

    def length(self) -> float:
        if self.center is None:
            return math.dist(self.a, self.b)
        return abs(sweep(self)) * math.dist(self.center, self.a)

    def reversed(self) -> Seg:
        return Seg(self.b, self.a, self.center, not self.cw)


def sweep(s: Seg) -> float:
    c = s.center
    assert c is not None
    a0 = math.atan2(s.a[1] - c[1], s.a[0] - c[0])
    a1 = math.atan2(s.b[1] - c[1], s.b[0] - c[0])
    d = a1 - a0
    if s.cw:
        while d >= 0:
            d -= math.tau
    else:
        while d <= 0:
            d += math.tau
    return d


def same(p: Pt, q: Pt, eps: float = EPS) -> bool:
    return abs(p[0] - q[0]) <= eps and abs(p[1] - q[1]) <= eps


def sub(p: Pt, q: Pt) -> Pt:
    return (p[0] - q[0], p[1] - q[1])


def add(p: Pt, q: Pt) -> Pt:
    return (p[0] + q[0], p[1] + q[1])


def mul(p: Pt, k: float) -> Pt:
    return (p[0] * k, p[1] * k)


def dot(p: Pt, q: Pt) -> float:
    return p[0] * q[0] + p[1] * q[1]


def cross(p: Pt, q: Pt) -> float:
    return p[0] * q[1] - p[1] * q[0]


def unit(p: Pt) -> Pt:
    n = math.hypot(*p)
    return (p[0] / n, p[1] / n)


def polygon(points: list[Pt]) -> list[Seg]:
    """A closed path of lines through the points (zero-length steps dropped)."""
    out = []
    for i, p in enumerate(points):
        q = points[(i + 1) % len(points)]
        if not same(p, q):
            out.append(Seg(p, q))
    return out


def sample(path: list[Seg], per_quarter: int = 6) -> list[Pt]:
    """The path's vertices, with arcs sampled: for containment and overlap tests."""
    pts: list[Pt] = []
    for s in path:
        pts.append(s.a)
        if s.center is not None:
            sw = sweep(s)
            n = max(2, int(abs(sw) / (math.pi / 2) * per_quarter))
            c, r = s.center, math.dist(s.center, s.a)
            a0 = math.atan2(s.a[1] - c[1], s.a[0] - c[0])
            for i in range(1, n):
                t = a0 + sw * i / n
                pts.append((c[0] + r * math.cos(t), c[1] + r * math.sin(t)))
    return pts


def area(pts: list[Pt]) -> float:
    return sum(cross(a, b) for a, b in zip(pts, pts[1:] + pts[:1])) / 2


def hull(pts: list[Pt]) -> list[Pt]:
    """The convex hull, counter-clockwise (collinear points dropped)."""
    ps = sorted(set((round(p[0], 12), round(p[1], 12)) for p in pts))
    if len(ps) < 3:
        return ps

    def half(seq: list[Pt]) -> list[Pt]:
        out: list[Pt] = []
        for p in seq:
            while len(out) >= 2 and cross(sub(out[-1], out[-2]), sub(p, out[-2])) <= 1e-15:
                out.pop()
            out.append(p)
        return out

    lo, hi = half(ps), half(ps[::-1])
    return lo[:-1] + hi[:-1]


def is_convex(pts: list[Pt]) -> bool:
    n = len(pts)
    sign = 0
    for i in range(n):
        c = cross(sub(pts[(i + 1) % n], pts[i]), sub(pts[(i + 2) % n], pts[(i + 1) % n]))
        if abs(c) <= 1e-12:
            continue
        s = 1 if c > 0 else -1
        if sign and s != sign:
            return False
        sign = s
    return True


def triangles(pts: list[Pt]) -> list[list[Pt]]:
    """A simple polygon cut into triangles (ear clipping); a convex one is returned whole."""
    pts = [p for i, p in enumerate(pts) if not same(p, pts[i - 1])]
    if len(pts) < 3 or is_convex(pts):
        return [pts]
    if area(pts) < 0:
        pts = pts[::-1]
    out: list[list[Pt]] = []
    idx = list(range(len(pts)))
    guard = 0
    while len(idx) > 3 and guard < 10_000:
        guard += 1
        for k in range(len(idx)):
            a, b, c = pts[idx[k - 1]], pts[idx[k]], pts[idx[(k + 1) % len(idx)]]
            if cross(sub(b, a), sub(c, b)) <= 1e-12:
                continue
            tri = [a, b, c]
            if any(inside(tri, pts[j]) for j in idx if pts[j] not in tri):
                continue
            out.append(tri)
            del idx[k]
            break
        else:
            break
    out.append([pts[i] for i in idx])
    return out


def overlap(p: list[Pt], q: list[Pt], tol: float = 1e-5) -> bool:
    """Whether two simple polygons share area (convex or not)."""
    return any(convex_overlap(a, b, tol) for a in triangles(p) for b in triangles(q))


def inside(pts: list[Pt], p: Pt) -> bool:
    """Even-odd point in polygon (boundary points may go either way)."""
    x, y = p
    hit = False
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]):
        if (y0 > y) != (y1 > y):
            xc = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
            if xc > x:
                hit = not hit
    return hit


def convex_overlap(p: list[Pt], q: list[Pt], tol: float = 1e-5) -> bool:
    """Whether two convex polygons share area (touching along an edge or at a point doesn't count)."""
    for poly in (p, q):
        for a, b in zip(poly, poly[1:] + poly[:1]):
            e = sub(b, a)
            if math.hypot(*e) <= EPS:
                continue
            n = unit((-e[1], e[0]))
            pa = [dot(v, n) for v in p]
            qa = [dot(v, n) for v in q]
            if max(pa) <= min(qa) + tol or max(qa) <= min(pa) + tol:
                return False
    return True


def clip_convex(subject: list[Pt], clip: list[Pt]) -> list[Pt]:
    """Intersection of two polygons where `clip` is convex (Sutherland-Hodgman)."""
    if len(subject) < 3 or len(clip) < 3:
        return []
    clip_ccw = list(reversed(clip)) if area(clip) < 0 else list(clip)
    out = list(subject)
    for a, b in zip(clip_ccw, clip_ccw[1:] + clip_ccw[:1]):
        edge = sub(b, a)
        if math.hypot(*edge) <= EPS:
            continue
        inp = out
        out = []
        if not inp:
            break
        s = inp[-1]
        s_in = cross(edge, sub(s, a)) >= -1e-9
        for e in inp:
            e_in = cross(edge, sub(e, a)) >= -1e-9
            if e_in != s_in:
                ds = sub(e, s)
                den = cross(edge, ds)
                if abs(den) > 1e-12:
                    t = cross(edge, sub(a, s)) / den
                    out.append(add(s, mul(ds, max(0.0, min(1.0, t)))))
            if e_in:
                out.append(e)
            s, s_in = e, e_in
    return out if len(out) >= 3 else []


def on_segment(p: Pt, a: Pt, b: Pt, eps: float = 1e-6) -> float | None:
    """The distance along a→b where p lies on it (None if it's off the segment)."""
    d = sub(b, a)
    L = math.hypot(*d)
    if L <= EPS:
        return None
    u = (d[0] / L, d[1] / L)
    t = dot(sub(p, a), u)
    if t < -eps or t > L + eps:
        return None
    if abs(cross(u, sub(p, a))) > eps:
        return None
    return t


def relief(path: list[Seg], t: Pt, r: float, shape: str, interior: list[Pt]) -> list[Seg] | None:
    """The path with a relief of radius r cut round point t (a vertex or a point on a straight
    edge): an arc bulging into the panel, or a chamfer (V). None when t isn't on the path.
    `interior` is the panel's sampled outline, to tell which way is in."""
    n = len(path)
    for i, s in enumerate(path):
        if s.is_arc:
            continue
        if same(s.b, t):  # a vertex: the end of this segment and the start of the next
            nxt = path[(i + 1) % n]
            if nxt.is_arc or s.length() <= r + 1e-6 or nxt.length() <= r + 1e-6:
                raise ValueError("the relief is bigger than the edges it cuts into")
            pa = add(t, mul(unit(sub(s.a, t)), r))
            pb = add(t, mul(unit(sub(nxt.b, t)), r))
            mid = [Seg(pa, pb)] if shape == "V" else [_notch_arc(pa, pb, t, interior)]
            out = list(path)
            out[i] = Seg(s.a, pa)
            out[(i + 1) % n] = Seg(pb, nxt.b)
            return out[: i + 1] + mid + out[i + 1 :]
        d = on_segment(t, s.a, s.b)
        if d is not None and 1e-6 < d < s.length() - 1e-6:  # on the edge, between its ends
            if d <= r + 1e-6 or s.length() - d <= r + 1e-6:
                raise ValueError("the relief is bigger than the edge it cuts into")
            u = unit(sub(s.b, s.a))
            pa, pb = sub(t, mul(u, r)), add(t, mul(u, r))
            nin = (-u[1], u[0])
            if not inside(interior, add(t, mul(nin, r * 0.5))):
                nin = (u[1], -u[0])
            if shape == "V":
                mid = [Seg(pa, add(t, mul(nin, r))), Seg(add(t, mul(nin, r)), pb)]
            else:
                # Two quarter arcs, so neither is a half turn: through the deepest point.
                deep = add(t, mul(nin, r))
                mid = [_notch_arc(pa, deep, t, interior), _notch_arc(deep, pb, t, interior)]
            return path[:i] + [Seg(s.a, pa), *mid, Seg(pb, s.b)] + path[i + 1 :]
    return None


def _notch_arc(pa: Pt, pb: Pt, c: Pt, interior: list[Pt]) -> Seg:
    """The arc from pa to pb round c that runs through the panel (the side being cut away)."""
    for cw in (False, True):
        s = Seg(pa, pb, c, cw)
        sw = sweep(s)
        r = math.dist(c, pa)
        a0 = math.atan2(pa[1] - c[1], pa[0] - c[0])
        m = (c[0] + r * 0.999 * math.cos(a0 + sw / 2), c[1] + r * 0.999 * math.sin(a0 + sw / 2))
        if inside(interior, m) and abs(sw) < math.pi + 1e-9:
            return s
    return Seg(pa, pb, c, False)


# ------------------------------------------------------------------ the union


@dataclass(slots=True)
class Piece:
    seg: Seg
    owners: list[str]


def _collinear(s: Seg, o: Seg, eps: float = 1e-6) -> bool:
    d = sub(s.b, s.a)
    L = math.hypot(*d)
    if L <= EPS:
        return False
    u = (d[0] / L, d[1] / L)
    return abs(cross(u, sub(o.a, s.a))) <= eps and abs(cross(u, sub(o.b, s.a))) <= eps


def pieces(paths: dict[str, list[Seg]]) -> list[Piece]:
    """Every elementary piece of panel boundary with the panels that have it on their boundary."""
    lines = [(name, s) for name, path in paths.items() for s in path if not s.is_arc]
    out: list[Piece] = [Piece(s, [name]) for name, path in paths.items() for s in path if s.is_arc]
    split: list[tuple[str, Seg]] = []
    for name, s in lines:
        cuts = {0.0, s.length()}
        for _other, o in lines:
            if o is s or not _collinear(s, o):
                continue
            for p in (o.a, o.b):
                t = on_segment(p, s.a, s.b)
                if t is not None:
                    cuts.add(t)
        ts = sorted(cuts)
        u = unit(sub(s.b, s.a))
        merged = [ts[0]]
        for t in ts[1:]:
            if t - merged[-1] > 1e-6:
                merged.append(t)
        merged[-1] = s.length()
        for t0, t1 in zip(merged, merged[1:]):
            split.append((name, Seg(_r(add(s.a, mul(u, t0))), _r(add(s.a, mul(u, t1))))))
    by_key: dict[tuple, Piece] = {}
    for name, s in split:
        key = tuple(sorted((_key(s.a), _key(s.b))))
        if key in by_key:
            if name not in by_key[key].owners:
                by_key[key].owners.append(name)
        else:
            by_key[key] = Piece(s, [name])
    return out + list(by_key.values())


def _r(p: Pt) -> Pt:
    return (round(p[0], 9) + 0.0, round(p[1], 9) + 0.0)


def _key(p: Pt) -> tuple[int, int]:
    return (round(p[0] * 1e6), round(p[1] * 1e6))


def merge_lines(segs: list[Seg], keep: set[tuple[int, int]] = frozenset()) -> list[Seg]:  # type: ignore[assignment]
    """Join straight pieces that continue each other in line, through points nothing else
    ends at (`keep` lists points that must stay as ends)."""
    segs = list(segs)
    changed = True
    while changed:
        changed = False
        ends: dict[tuple[int, int], list[int]] = {}
        for i, s in enumerate(segs):
            for p in (s.a, s.b):
                ends.setdefault(_key(p), []).append(i)
        for k, idx in ends.items():
            if len(idx) != 2 or k in keep:
                continue
            i, j = idx
            s, o = segs[i], segs[j]
            if s.is_arc or o.is_arc:
                continue
            # orient s to end at the shared point and o to start there
            if _key(s.a) == k:
                s = s.reversed()
            if _key(o.b) == k:
                o = o.reversed()
            if abs(cross(unit(sub(s.b, s.a)), unit(sub(o.b, o.a)))) > 1e-9 or dot(sub(s.b, s.a), sub(o.b, o.a)) <= 0:
                continue
            segs[i] = Seg(s.a, o.b)
            del segs[j]
            changed = True
            break
    return segs


def loops(segs: list[Seg]) -> list[list[Seg]]:
    """Closed loops from a set of segments that form them (each point has two ends)."""
    left = list(segs)
    out: list[list[Seg]] = []
    while left:
        loop = [left.pop()]
        while not same(loop[-1].b, loop[0].a, 1e-6):
            for i, s in enumerate(left):
                if same(s.a, loop[-1].b, 1e-6):
                    loop.append(left.pop(i))
                    break
                if same(s.b, loop[-1].b, 1e-6):
                    loop.append(left.pop(i).reversed())
                    break
            else:
                raise ValueError("the panels' outline doesn't close")
        out.append(loop)
    return out
