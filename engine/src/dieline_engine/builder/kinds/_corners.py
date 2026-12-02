"""Shared corner geometry for the tray kinds: which base corner a wall's end sits at, and which
wall meets it there. Kept apart so dust flaps, rollovers and lock tabs read corners the same way."""

from __future__ import annotations

from typing import Any

from .. import geom as g
from ..model import BuilderRefused, Node, Structure


def walls(st: Structure) -> list[Node]:
    """The base's folded children: the walls."""
    root = st.root.name
    return [n for n in st.nodes.values() if n.parent == root and n.fold]


def end_point(p: Any, end: int) -> g.Pt:
    """A placed panel's hinge end in the flat: end 0 is its face-left (x = 0), 1 its right."""
    return p.to_flat((0.0, 0.0)) if end == 0 else p.to_flat((p.width, 0.0))


def corner_name(st: Structure, c: g.Pt) -> str | None:
    """'back-left' and so on for a corner of the base (box sides), None if c isn't one."""
    root = st.root
    xs = {0.0: "left", round(root.w, 9): "right"}
    ys = {0.0: "front", round(root.h, 9): "back"}
    x = next((v for k, v in xs.items() if abs(c[0] - k) <= 1e-6), None)
    y = next((v for k, v in ys.items() if abs(c[1] - k) <= 1e-6), None)
    return f"{y}-{x}" if x and y else None


def mate_at(st: Structure, placed: dict[str, Any], wall: str, end: int) -> tuple[g.Pt, str | None, Node | None, int]:
    """For one end of a wall's hinge: the point, the base corner there (or None), and the other wall whose
    hinge ends at that corner with its end index."""
    c = end_point(placed[wall], end)
    name = corner_name(st, c)
    if name is None:
        return c, None, None, 0
    for w in walls(st):
        if w.name == wall:
            continue
        for e in (0, 1):
            if g.same(end_point(placed[w.name], e), c, 1e-6):
                return c, name, w, e
    return c, name, None, 0


def rollover_on(st: Structure, wall: str) -> Node | None:
    """The rollover's bridge on a wall's free edge, if it has one."""
    return next(
        (n for n in st.nodes.values() if n.parent == wall and n.kind == "rollover" and n.role == "bridge"), None
    )


def require_wall(st: Structure, node: Node, what: str) -> Node:
    parent = st.nodes[node.parent]  # type: ignore[index]
    if parent.is_root or parent.parent != st.root.name or not parent.fold:
        raise BuilderRefused(
            f"{node.name} hangs from {parent.name}; a {what} hangs from the left or right edge of a wall folded up "
            f"from the base ({st.root.name})"
        )
    return parent
