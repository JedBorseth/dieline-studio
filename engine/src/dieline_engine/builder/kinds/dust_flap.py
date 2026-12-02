"""`kind: dust_flap` (docs/DESIGN-SYSTEM.md, "Panel builder / Structure").

A corner flap on the left or right edge of a wall folded up from the base. It folds 90 degrees on a crease to
lie against the wall that meets its own at that base corner (the mating wall), inside it.

- **Owned by one wall.** One wall owns each base corner: a second dust flap at the same corner is refused,
  naming the first and its owner.
- **Length** is explicit (`length`, from its hinge to its tip, a score size) until a calibrated default exists.
- **Hinge inset** (`inset`, default IL): the owner wall's hinge stops `inset` short of the base corner, so
  the flap hinges at the mating wall's inside surface; the mating wall's hinge runs `inset` past the corner to
  lap the owner's end, and the base gets a 45 degree ear between them. The flap's edge along the base is
  set back by the same amount, starting with a 45 degree chamfer from its hinge (the ear's edge). That's how
  DC_TRAY_2_ROLLOVERS and DC_TRAY_4_ROLLOVERS draw the corner. `inset: 0` gives a plain corner.
- **Setback and clearance taper**: past the mating wall's top (its score depth plus the inset, measured along
  the flap) the flap's base edge steps back by `setback` and then tapers toward the tip at `taper` degrees
  (default 10). The setback defaults to min(1/4 in, max(CAL, D/8)), D the owner wall's depth, when the mating
  wall has a rollover, and to 0 when it hasn't.

The flap's top edge (along the owner wall's free edge) stays square. Folded against a wall with a rollover,
the flap is trapped between the rollover's outer and inner walls; the rollover lists it in `traps`.
"""

from __future__ import annotations

import math
from typing import Any

from .. import geom as g
from ..model import BuilderRefused, Node
from . import COMMON, Kind, register
from ._corners import end_point, mate_at, require_wall, rollover_on

MIN_TIP = 1 / 32


class DustFlap(Kind):
    name = "dust_flap"
    description = (
        "A corner flap on a wall's left or right edge that folds in against the wall meeting it at the base "
        "corner: explicit length, hinge inset (default IL, the mating wall laps the corner), clearance taper "
        "(default 10 deg) and setback past a rollover's top. One wall owns each corner"
    )
    fields = frozenset({"to", "edge", "name", "kind", "span", "length", "taper", "inset", "setback"})
    role = "dust_flap"
    face_kind = "flap"
    needs_depth = False
    order = 10

    def parse(self, raw: dict[str, Any], node: Node, pc: Any) -> None:
        if node.edge not in ("left", "right"):
            raise BuilderRefused(
                f"{node.name}.edge must be left or right: a dust flap hangs from a wall's side edge, got {node.edge!r}"
            )
        if "length" not in raw:
            raise BuilderRefused(
                f"{node.name}.length is required: how far the flap reaches from its hinge (explicit until a "
                "calibrated default exists), e.g. 'W/2 - 1/4'"
            )
        node.depth_expr = raw["length"]
        node.depth_req = pc.length(raw["length"], f"{node.name}.length")
        node.mode = "score"
        node.extra["taper"] = pc.number(raw.get("taper", 10), f"{node.name}.taper", 0.0, 45.0)
        node.extra["inset"] = pc.length(raw.get("inset", "IL"), f"{node.name}.inset", zero=True)
        node.extra["setback"] = (
            pc.length(raw["setback"], f"{node.name}.setback", zero=True) if "setback" in raw else None
        )
        node.extra["outline"] = _outline

    def layer(self, node: Node, st: Any, board: Any) -> tuple[float, str] | None:
        if node.extra.get("trapped_by"):
            return 0.0, f"inside {node.extra['trapped_by']}'s rollover"
        return node.extra.get("inset", board.il), "its hinge inset"

    def prepare(self, st: Any, board: Any) -> None:
        from ..layout import place  # noqa: PLC0415

        flaps = [n for n in st.nodes.values() if n.kind == self.name]
        for n in st.nodes.values():
            if n.extra.pop("dust_ext", None):
                n.extra.pop("hinge_ext", None)
        placed = place(st)
        claims: dict[tuple[int, int], Node] = {}
        ext: dict[str, list[float]] = {}
        for f in flaps:
            owner = require_wall(st, f, "dust flap")
            end = 0 if f.edge == "left" else 1
            c, cname, mate, mend = mate_at(st, placed, owner.name, end)
            if cname is None:
                raise BuilderRefused(
                    f"{f.name} is on {owner.name}'s {f.edge} edge, which doesn't reach a corner of {st.root.name} "
                    f"(its span stops short); a dust flap goes at a base corner"
                )
            if mate is None:
                raise BuilderRefused(
                    f"{f.name} has no wall to fold against at {st.root.name}'s {cname} corner; attach a wall to "
                    f"{st.root.name}'s {cname.split('-')[0]} edge"
                )
            key = (round(c[0] * 1e6), round(c[1] * 1e6))
            if key in claims:
                first = claims[key]
                raise BuilderRefused(
                    f"{st.root.name}'s {cname} corner already has a dust flap, {first.name} on {first.parent}: one "
                    f"wall owns each corner, so {f.name} on {owner.name} can't claim it too"
                )
            claims[key] = f
            pf = placed[f.name]
            base_end = 0 if math.dist(end_point(pf, 0), c) <= math.dist(end_point(pf, 1), c) else 1
            inset = f.extra["inset"]
            if inset > 0 and placed[f.name].insets[base_end] > 1e-9:
                raise BuilderRefused(f"{f.name} has a hinge inset, so its corner with {mate.name} can't take a slot")
            if inset > 0:
                ext.setdefault(owner.name, [0.0, 0.0])[end] -= inset
                ext.setdefault(mate.name, [0.0, 0.0])[mend] += inset
            rolled = rollover_on(st, mate.name) is not None
            setback = f.extra["setback"]
            if setback is None:
                setback = min(0.25, max(board.cal, owner.depth_req / 8)) if rolled else 0.0
            f.extra.update(
                owner=owner.name,
                mating=mate.name,
                corner=c,
                corner_name=cname,
                base_end=base_end,
                setback_in=setback,
                taper_from=mate.depth + inset,
                mating_rolls=rolled,
            )
        for name, (a, b) in ext.items():
            st.nodes[name].extra.update(hinge_ext=(a, b), dust_ext=True)

    def paths(self, st: Any, placed: Any, paths: Any) -> None:
        root = st.root.name
        for f in (n for n in st.nodes.values() if n.kind == self.name):
            i = f.extra.get("inset", 0.0)
            if i <= 0:
                continue
            owner = placed[f.extra["owner"]]
            c = f.extra["corner"]
            # The owner's hinge runs from the corner along the base's edge: u points along it.
            far = owner.hinge[0] if math.dist(owner.hinge[0], c) > math.dist(owner.hinge[1], c) else owner.hinge[1]
            u = g.unit(g.sub(far, c))
            p1 = g.add(c, g.mul(u, i))
            p2 = g.add(c, g.mul(owner.y, i))
            paths[root] = _ear(paths[root], c, p1, p2, f.name)


def _ear(path: list[g.Seg], c: g.Pt, p1: g.Pt, p2: g.Pt, who: str) -> list[g.Seg]:
    """The base's outline with a 45 degree ear at corner c: p1 on the owner's edge, p2 past the corner on the
    mating wall's line."""
    n = len(path)
    for j, s in enumerate(path):
        if s.is_arc or not g.same(s.b, c, 1e-6):
            continue
        k = (j + 1) % n
        nxt = path[k]
        if nxt.is_arc:
            break
        if g.on_segment(p1, s.a, s.b, 1e-6) is not None:  # arriving along the owner's edge
            new = [g.Seg(s.a, p1), g.Seg(p1, p2), g.Seg(p2, c)]
            return path[:j] + new + path[j + 1 :]
        if g.on_segment(p1, nxt.a, nxt.b, 1e-6) is not None:  # leaving along the owner's edge
            new = [g.Seg(c, p2), g.Seg(p2, p1), g.Seg(p1, nxt.b)]
            if k == 0:
                return new + path[1:]
            return path[: j + 1] + new + path[k + 1 :]
        break
    raise BuilderRefused(
        f"the base's corner at {who} is already cut (a relief there?), so the dust flap's corner can't be drawn"
    )


def _outline(n: Node, w: float, d: float, insets: list[float], mitres: list[bool]) -> tuple[list[g.Seg], dict]:
    """The flap in its own frame: hinge along y = 0 from x = 0 to w, tip at y = d. Drawn with its base side at
    x = 0, then mirrored if the base is at its other end."""
    if any(mitres):
        raise BuilderRefused(f"{n.name}'s corners are set by its dust-flap rules; it can't be mitred")
    e = n.extra
    base_end = e.get("base_end", 0)
    b0 = max(insets[base_end], 0.0)
    b1 = max(insets[1 - base_end], 0.0)
    i = e.get("inset", 0.0) if "corner" in e else 0.0
    s = e.get("setback_in", 0.0)
    ys = e.get("taper_from", d)
    tan = math.tan(math.radians(e.get("taper", 10.0)))
    top = w - b1
    x0 = max(i, b0)
    pts: list[g.Pt] = [(b0, 0.0), (top, 0.0), (top, d)]
    if d > ys + 1e-9:
        xt = x0 + s + (d - ys) * tan
        if xt > top - MIN_TIP:
            raise BuilderRefused(
                f"{n.name}'s setback and {e.get('taper', 10):g} degree taper leave no tip; shorten it or taper it less"
            )
        pts += [(xt, d), (x0 + s, ys)]
        if s > 1e-9:
            pts.append((x0, ys))
    else:
        pts.append((x0, d))
    if i > 1e-9 and b0 <= 1e-9:
        pts.append((i, i))  # the chamfer from the hinge's base end: the base's ear edge
    elif x0 > b0 + 1e-9:
        pts.append((x0, 0.0))
    if top - x0 < MIN_TIP:
        raise BuilderRefused(f"{n.name}'s inset leaves nothing of its {w:.4g} in hinge")
    if base_end == 1:
        pts = [(w - x, y) for x, y in reversed(pts)]
    path = g.polygon(pts)
    tip = sorted(p for p in pts if abs(p[1] - d) <= 1e-9)
    hinge = sorted(p for p in pts if abs(p[1]) <= 1e-9)
    return path, {"free": (tip[0], tip[-1]), "left": (hinge[0], tip[0]), "right": (hinge[-1], tip[-1])}


DUST_FLAP = register(DustFlap())
__all__ = ["DUST_FLAP"]
