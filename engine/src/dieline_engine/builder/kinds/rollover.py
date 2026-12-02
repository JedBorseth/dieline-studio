"""`kind: rollover` (docs/DESIGN-SYSTEM.md, "Panel builder / Structure").

A double hinge on a wall's free edge: the wall (the outer wall) rolls over through 180 degrees, two
90 degree creases with a bridge face between them, and comes back down as an inner wall. One attachment
makes two faces: `<name>_bridge` and the inner wall `<name>` (what lock tabs hang from). Naming the
attachment in `sequence` folds both, bridge first.

- **Bridge** (score width): one CAL per layer of board it bends around, itself and the dust flaps it traps
  (`traps`). Flaps side by side at the two corners are one layer; flaps that overlap along the wall are two.
  `bridge` overrides it (a shop standard's formula).
- **Inner wall**: its height is reduced so it rests on the base: by the fold model's bend offsets its
  score depth is the outer wall's less IL. `depth` (optional) asks for less; more is cut back to resting.
- **Step-in**: the bridge's sides lean in so the inner wall ends clear of the walls beside it: at each end
  by how far the outer wall laps past the base corner, plus that wall's IL, plus one CAL per layer standing
  inside it there (dust flaps of this wall lying against it, and its own rollover's inner wall unless that
  one gives way: the wall that owns the corner's dust flap gives way; with no dust flap, the later fold does).
- On heavy board (CAL >= 3/16, or double wall) a rollover whose creases run along the flutes warns that the
  outer liner may crack.

Allowances: the outer wall is a plain panel, so its inside depth gets IL at the base and IL at the bridge;
across the base, the inner wall is a layer inside the outer wall, sitting where the bridge puts it
(bridge less 2 x IL, plus its own thickness), and trapped dust flaps add nothing beyond the bridge.
"""

from __future__ import annotations

import math
from typing import Any

from ...checks import CheckResult, fmt_in
from ..model import BuilderRefused, Node, Profile, Span
from . import Kind, register
from ._corners import mate_at, rollover_on

MAX_STEP_DEG = 80.0


class Rollover(Kind):
    name = "rollover"
    description = (
        "A double hinge on a wall's free edge: a bridge (CAL per layer it bends around: itself plus the dust "
        "flaps in traps) and an inner wall that rests on the base, stepped in to clear the walls beside it. "
        "Makes <name>_bridge and the inner wall <name>"
    )
    fields = frozenset({"to", "edge", "name", "kind", "span", "depth", "dims", "traps", "bridge"})
    role = "inner_wall"
    needs_depth = False
    needs_fold = False
    order = 20

    def parse(self, raw: dict[str, Any], node: Node, pc: Any) -> None:
        if node.edge != "free":
            raise BuilderRefused(f"{node.name}.edge must be free: a rollover rolls a wall over its free edge")
        traps = raw.get("traps", [])
        if not isinstance(traps, list) or not all(isinstance(t, str) for t in traps) or len(traps) > 4:
            raise BuilderRefused(f"{node.name}.traps must list the dust flaps it traps (at most 4), by name")
        if len(set(traps)) != len(traps):
            raise BuilderRefused(f"{node.name}.traps names a flap twice")
        node.extra["traps"] = list(traps)
        node.extra["bridge_given"] = pc.length(raw["bridge"], f"{node.name}.bridge") if "bridge" in raw else None
        node.extra["bridge_expr"] = raw.get("bridge")
        node.fold, node.angle = "crease", 90.0
        if "depth" in raw:
            node.depth_expr = raw["depth"]
            node.depth_req = pc.length(raw["depth"], f"{node.name}.depth")
            node.extra["depth_given"] = True
        else:
            node.depth_expr = "rests on the base"
            node.mode = "score"

    def expand(self, node: Node, pc: Any) -> list[Node]:
        bridge = Node(
            f"{node.name}_bridge",
            self.name,
            parent=node.parent,
            edge="free",
            span=node.span,
            fold="crease",
            angle=90.0,
            mode="score",
            role="bridge",
            attachment=node.name,
            order=node.order,
        )
        bridge.depth_expr = node.extra["bridge_expr"] or "CAL x (1 + trapped layers)"
        bridge.extra.update(inner=node.name, traps=node.extra["traps"], bridge_given=node.extra["bridge_given"])
        node.parent, node.edge, node.span = bridge.name, "free", Span("full")
        node.extra["bridge"] = bridge.name
        return [bridge, node]

    # ------------------------------------------------------------ allowances

    def adjust(self, node: Node, a: Any, st: Any, board: Any) -> None:
        if node.role == "bridge":
            b, why = bridge_width(st, node, board)
            a.requested = a.score = b
            a.terms = []
            node.depth_req = b
            node.extra["why"] = why
            return
        bridge = st.nodes[node.extra["bridge"]]
        outer = st.nodes[bridge.parent]
        resting = outer.depth - board.il
        node.extra["resting"] = resting
        if not node.extra.get("depth_given"):
            a.requested = a.score = resting
            a.terms = []
            return
        from ..allowance import Term  # noqa: PLC0415

        if a.score > resting + 1e-6:
            a.terms.append(
                Term(
                    "rests_on_base",
                    resting - a.score,
                    "free",
                    f"cut back {fmt_in(round(a.score - resting, 4))} so it rests on the base (outer wall less IL)",
                )
            )
            a.score = resting

    def layer(self, node: Node, st: Any, board: Any) -> tuple[float, str] | None:
        if node.role != "inner_wall":
            return None
        bridge = st.nodes[node.extra["bridge"]]
        b, _why = bridge_width(st, bridge, board)
        t = b - 2 * board.il + board.il + board.og
        return t, f"bridge {fmt_in(round(b, 4))} less 2 x IL, plus its own board"

    # ------------------------------------------------------------ layout

    def prepare(self, st: Any, board: Any) -> None:
        from ..layout import place  # noqa: PLC0415

        bridges = [n for n in st.nodes.values() if n.kind == self.name and n.role == "bridge"]
        if not bridges:
            return
        placed = place(st)
        for bridge in bridges:
            outer = st.nodes[bridge.parent]
            inner = st.nodes[bridge.extra["inner"]]
            if outer.is_root or outer.parent != st.root.name or outer.fold != "crease" or abs(outer.angle - 90) > 1e-9:
                raise BuilderRefused(
                    f"{inner.name} rolls over {outer.name}; a rollover goes on the free edge of a wall creased up "
                    f"90 degrees from the base ({st.root.name})"
                )
            _traps(st, bridge, outer)
            steps = []
            ext = outer.extra.get("hinge_ext") or (0.0, 0.0)
            for e in (0, 1):
                _c, cname, mate, _mend = mate_at(st, placed, outer.name, e)
                if mate is None:
                    steps.append(max(ext[e], 0.0))
                    continue
                layers = [
                    f.name
                    for f in st.nodes.values()
                    if f.kind == "dust_flap"
                    and f.extra.get("owner") == outer.name
                    and f.extra.get("mating") == mate.name
                ]
                if _yields(st, outer, mate, cname):
                    other = rollover_on(st, mate.name)
                    if other is not None:
                        layers.append(other.extra["inner"])
                steps.append(ext[e] + board.il + board.cal * len(layers))
            b = bridge.depth
            degs = []
            for s in steps:
                deg = math.degrees(math.atan2(max(s, 0.0), b))
                if deg > MAX_STEP_DEG:
                    raise BuilderRefused(
                        f"{inner.name} steps in {fmt_in(round(s, 4))} over a {fmt_in(round(b, 4))} bridge; that's "
                        "too steep to fold. Widen the bridge (bridge) or lap the corner differently"
                    )
                degs.append(deg)
            bridge.profile = Profile("tapered", degs[0], degs[1])
            inner.extra["step_in"] = steps

    # ------------------------------------------------------------ after the layout

    def finish(self, part: Any) -> None:
        from ..fold import Constraint  # noqa: PLC0415

        st, m = part.st, part.model
        root = st.root.name
        for inner in (n for n in st.nodes.values() if n.kind == self.name and n.role == "inner_wall"):
            F = m.frames[inner.name]
            tip = F.at((part.flat.placed[inner.name].width / 2, inner.depth))
            gap = tip[2]
            inner.extra["gap"] = gap
            if abs(gap) <= 1e-3:
                part.constraints.append(Constraint("rest", inner.name, root, f"{inner.name} rests on {root}"))
            for t in inner.extra.get("traps", []) or st.nodes[inner.extra["bridge"]].extra["traps"]:
                part.constraints.append(
                    Constraint(
                        "stack",
                        t,
                        inner.name,
                        f"{t} is trapped between {st.nodes[inner.extra['bridge']].parent} and {inner.name}",
                    )
                )

    def checks(self, part: Any) -> list[CheckResult]:
        st, b = part.st, part.board
        out: list[CheckResult] = []
        rows, warn = [], []
        heavy = b.cal >= 3 / 16 - 1e-9 or len(b.flute) == 2
        flute = (1.0, 0.0) if st.flute == "x" else (0.0, 1.0)
        for bridge in (n for n in st.nodes.values() if n.kind == self.name and n.role == "bridge"):
            inner = st.nodes[bridge.extra["inner"]]
            traps = bridge.extra["traps"]
            gap = bridge.depth - 2 * b.il
            layers = _trapped_layers(st, bridge)
            need = layers * b.cal
            steps = inner.extra.get("step_in", [0.0, 0.0])
            rows.append(
                f"{inner.name}: bridge {fmt_in(round(bridge.depth, 4))} ({bridge.extra.get('why', '')}), inner wall "
                f"{fmt_in(round(inner.depth, 4))}"
                + (
                    " resting on the base"
                    if abs(inner.extra.get("gap", 0.0)) <= 1e-3
                    else f", {fmt_in(round(inner.extra.get('gap', 0.0), 4))} above the base"
                )
                + f", stepped in {fmt_in(round(steps[0], 4))} and {fmt_in(round(steps[1], 4))}"
            )
            if traps and gap < need - 1e-6:
                warn.append(
                    f"{inner.name}'s bridge leaves {fmt_in(round(gap, 4))} between the walls for {layers} trapped "
                    f"layer{'s' if layers > 1 else ''} ({fmt_in(round(need, 4))} of board): the flaps are squeezed "
                    "(the board crushes or the rollover stands proud)"
                )
            if heavy:
                p = part.flat.placed[bridge.name]
                if abs(p.x[0] * flute[0] + p.x[1] * flute[1]) > 0.99:
                    warn.append(
                        f"{inner.name}'s creases run along the flutes on heavy board ({b.id}): the outer liner may "
                        "crack at the bridge. Run the flutes across the rollover if you can"
                    )
        if rows:
            out.append(CheckResult("builder_rollover", "pass" if not warn else "warn", "; ".join(rows + warn)))
        return out


def _traps(st: Any, bridge: Node, outer: Node) -> None:
    """The dust flaps a rollover traps: each named one lies against its outer wall, and every flap lying there
    is named."""
    inner = bridge.extra["inner"]
    traps = bridge.extra["traps"]
    for t in traps:
        f = st.nodes.get(t)
        if f is None or f.kind != "dust_flap":
            raise BuilderRefused(f"{inner}.traps names {t!r}, which isn't a dust flap here")
        if f.extra.get("mating") != outer.name:
            raise BuilderRefused(
                f"{inner}.traps names {t}, but {t} folds against {f.extra.get('mating')}, not {outer.name}"
            )
        f.extra["trapped_by"] = inner
    for f in st.nodes.values():
        if f.kind == "dust_flap" and f.extra.get("mating") == outer.name and f.name not in traps:
            raise BuilderRefused(
                f"{f.name} folds against {outer.name}, inside its rollover {inner}: list it in {inner}.traps"
            )


def _trapped_layers(st: Any, bridge: Node) -> int:
    """Layers of board the trapped flaps make: flaps from the two corners side by side are one layer;
    if they overlap along the wall they're two."""
    traps = [st.nodes[t] for t in bridge.extra["traps"] if t in st.nodes]
    if not traps:
        return 0
    if len(traps) == 1:
        return 1
    outer = st.nodes[bridge.parent]
    root = st.root
    sp = outer.span
    length = (
        sp.length if sp is not None and sp.kind != "full" else (root.w if outer.edge in ("front", "back") else root.h)
    )
    corners = {}
    for f in traps:
        corners.setdefault(f.extra.get("corner_name", f.name), []).append(f.depth_req)
    if len(corners) < 2:
        return len(traps)
    a, b = (max(v) for v in list(corners.values())[:2])
    return 2 if a + b > length + 1e-9 else 1


def bridge_width(st: Any, bridge: Node, board: Any) -> tuple[float, str]:
    given = bridge.extra.get("bridge_given")
    if given is not None:
        return given, f"as given: {bridge.extra.get('bridge_expr', bridge.depth_expr)}"
    n = _trapped_layers(st, bridge)
    names = ", ".join(bridge.extra["traps"])
    return board.cal * (1 + n), (
        f"CAL x {1 + n}: itself" + (f" and {n} trapped layer{'s' if n > 1 else ''} ({names})" if n else "")
    )


def _yields(st: Any, outer: Node, mate: Node, corner: str | None) -> bool:
    """Whether this wall's inner wall gives way to the mate's at their corner (steps in past it)."""
    for f in st.nodes.values():
        if f.kind == "dust_flap" and f.extra.get("corner_name") == corner:
            return f.extra.get("owner") == outer.name
    seq = {n: i for i, n in enumerate(st.sequence)}
    return seq.get(outer.name, 0) > seq.get(mate.name, 0)


ROLLOVER = register(Rollover())
