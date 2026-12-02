"""A builder part's face map: the same contract as the standards' (faces.py), so features,
artwork, selectors, list_faces and the tagged preview work on builder parts unchanged.

- The root is a builder base: it stays horizontal and fixed, so it's measured from the box's
  sides (front_edge, back_edge, left_edge, right_edge) with x toward right_edge and y toward
  back_edge. Generic left/right/top/bottom are refused on it, because they flip with the
  viewing side.
- An attached panel is seen from outside with its free edge up: its hinge is at the bottom,
  its free edge at the top, left and right as seen from there.
"""

from __future__ import annotations

from typing import Any

from ..checks import fmt_in
from ..faces import Face, FaceMap, Hinge, RefLine, attach_edges
from . import geom as g
from .fold import FoldModel, v_sub
from .layout import Flat

BASE_REFUSED = (
    "a builder base is measured from the box's sides: front_edge, back_edge, left_edge or right_edge "
    "(generic left/right flip with the viewing side)"
)


class BuilderFaceMap(FaceMap):
    def agent_view(self) -> dict[str, Any]:
        faces = []
        for f in self.faces.values():
            entry: dict[str, Any] = {
                "id": f.id,
                "role": f.role,
                "size_in": f"{fmt_in(f.width)} x {fmt_in(f.height)}",
                "orientation": f.up,
                "lines": sorted(n for n in f.lines if n not in f.refused and n not in ("centre_x", "centre_y")),
            }
            if f.parent:
                entry["hinged_to"] = f.parent
            faces.append(entry)
        return {
            "units": "in",
            "viewing": "A builder part. The base is seen from inside the box looking down, measured from the box's "
            "sides: x runs toward right_edge, y toward back_edge, from the front-left corner. Every other panel is "
            "seen from OUTSIDE the folded part with its free edge up: its hinge is at the bottom (y = 0) and x runs "
            "to its right from its bottom-left corner. Each face's orientation says which side of the box its left "
            "and right edges are on.",
            "faces": faces,
            "selectors": dict(self.selectors),
            "unavailable_selectors": dict(self.unavailable),
        }


def _rect_lines(f: Face, names: dict[str, tuple[str, str]]) -> None:
    w, h = f.width, f.height
    sides = {
        "bottom": ((0.0, 0.0), (w, 0.0), (0.0, 1.0)),
        "top": ((0.0, h), (w, h), (0.0, -1.0)),
        "left": ((0.0, 0.0), (0.0, h), (1.0, 0.0)),
        "right": ((w, 0.0), (w, h), (-1.0, 0.0)),
    }
    for side, (a, b, n) in sides.items():
        phys, kind = names[side]
        f.lines[side] = RefLine(f"{f.id}.{side}", side, kind, a, b, n)
        if phys != side:
            f.lines[phys] = RefLine(f"{f.id}.{phys}", phys, kind, a, b, n)
    f.lines["centre_x"] = RefLine(f"{f.id}.centre_x", "centre_x", "centre", (w / 2, 0.0), (w / 2, h), None)
    f.lines["centre_y"] = RefLine(f"{f.id}.centre_y", "centre_y", "centre", (0.0, h / 2), (w, h / 2), None)
    f.centre_x = f.material_centre_x = w / 2


def _box_side(m: FoldModel, name: str, p: tuple[float, float]) -> str:
    """Which side of the box a point of a face ends up on, folded (in the root's frame)."""
    root = m.st.root
    c = (root.w / 2, root.h / 2, 0.0)
    q = v_sub(m.frames[name].at(p), c)
    axes = [("right", "left"), ("back", "front"), ("top", "bottom")]
    i = max(range(3), key=lambda k: abs(q[k]))
    return axes[i][0] if q[i] > 0 else axes[i][1]


def build(flat: Flat, model: FoldModel, d: Any) -> BuilderFaceMap:
    st = flat.placed
    faces: dict[str, Face] = {}
    hinges: dict[str, Hinge] = {}
    root = model.st.root
    folded_on = {(p.node.parent, p.node.edge) for p in st.values() if p.node.fold}
    for name, p in st.items():
        n = p.node
        f = Face(name, n.face_kind, n.role, p.width, p.height, p.origin, p.x, p.y)
        if n.is_root:

            def kind(edge: str, name: str = name) -> str:
                return "score" if (name, edge) in folded_on else "free_edge"

            _rect_lines(
                f,
                {
                    "bottom": ("front_edge", kind("front")),
                    "top": ("back_edge", kind("back")),
                    "left": ("left_edge", kind("left")),
                    "right": ("right_edge", kind("right")),
                },
            )
            f.refused = {k: BASE_REFUSED for k in ("left", "right", "top", "bottom")}
            f.up = (
                "the base, seen from inside the box looking down; x runs toward the box's right side "
                "(right_edge), y toward its back (back_edge)"
            )
        else:
            free_kind = "score" if (name, "free") in folded_on else "free_edge"
            tapered = n.profile.kind != "square" or any(p.mitres) or any(p.insets)

            def side_kind(edge: str, name: str = name) -> str:
                return "score" if (name, edge) in folded_on else ("datum" if tapered else "cut")

            _rect_lines(
                f,
                {
                    "bottom": ("hinge", "score"),
                    "top": ("top_score" if free_kind == "score" else "free_edge", free_kind),
                    "left": ("left_edge", side_kind("left")),
                    "right": ("right_edge", side_kind("right")),
                },
            )
            f.parent, f.hinge = n.parent, (None if n.extra.get("seam") == "none" else f"hinge_{name}")
            left = _box_side(model, name, (0.0, p.height / 2))
            right = _box_side(model, name, (p.width, p.height / 2))
            fold = f"{n.fold.replace('_', ' ')} {n.angle:g} deg" if n.fold else "flat"
            f.up = (
                f"{n.kind} on {n.parent}'s {n.edge} edge ({fold}), seen from outside with its free edge up; its "
                f"hinge is at the bottom; its left edge is on the box's {left} side, its right edge on the {right}"
            )
            segs = flat.creases.get(name, [])
            dirn = (p.y[1], -p.y[0])  # child on the left of the direction of travel, seen on the inside
            pts = sorted((q for s in segs for q in (s.a, s.b)), key=lambda q: g.dot(q, dirn))
            if pts:
                hinges[f.hinge] = Hinge(
                    f.hinge,
                    n.parent,  # type: ignore[arg-type]
                    name,
                    pts[0],
                    pts[-1],
                    model.il,
                    model.og,
                    fold_sign=n.fold or "crease",
                    target_angle=n.angle,
                )
        f.polygon = g.sample(flat.paths[name], 4)
        faces[name] = f
    fm = BuilderFaceMap(faces, hinges)
    attached = [n for n in faces if n != root.name]
    walls = [p.node.name for p in st.values() if p.node.parent == root.name and p.node.fold]
    fm.selectors = {"all_panels": list(faces), "attached_panels": attached}
    if walls:
        fm.selectors["walls"] = walls
    else:
        fm.unavailable["walls"] = "nothing folds from the base"
    why = "builder parts name their own panels; use the panel names (or all_panels, attached_panels, walls)"
    for sel in ("body_panels", "end_panels", "side_panels", "top_flaps", "bottom_flaps"):
        fm.unavailable[sel] = why
    pairs = []
    for a, b in (("front", "back"), ("left", "right")):
        pa = next((p.node.name for p in st.values() if p.node.parent == root.name and p.node.edge == a), None)
        pb = next((p.node.name for p in st.values() if p.node.parent == root.name and p.node.edge == b), None)
        if pa and pb:
            pairs.append((pa, pb))
    fm.pairs = pairs
    fm.sequence = _steps(model.st, faces)
    fm.upright_root = _is_ring_wall_root(model.st, model.cal)
    attach_edges(fm, d)
    return fm


def _is_ring_wall_root(st: Any, cal: float) -> bool:
    """True when the root is one vertical wall of a 4-wall horizontal ring (file box, quadlock,
    tuck carton, glued sleeve): a chain of 90-degree panels starting on the root's left or right edge
    and wrapping around its vertical y-axis (not a rollover on a tray wall)."""
    root = st.root.name
    min_wall = 4.0 * cal
    by_parent: dict[str, list[Any]] = {}
    for n in st.nodes.values():
        if not n.is_root and n.parent is not None:
            by_parent.setdefault(n.parent, []).append(n)

    def _wall_child(parent: str, edges: tuple[str, ...]) -> Any | None:
        for c in by_parent.get(parent, ()):
            if (
                c.kind == "panel"
                and c.edge in edges
                and c.fold == "crease"
                and abs(c.angle - 90.0) <= 1.0
                and c.depth > min_wall
            ):
                return c
        return None

    p2 = _wall_child(root, ("right", "left"))
    if p2 is None:
        return False
    p3 = _wall_child(p2.name, ("free",))
    if p3 is None:
        return False
    p4 = _wall_child(p3.name, ("free",))
    return p4 is not None


def _steps(st: Any, faces: dict[str, Any]) -> list[str | list[str]]:
    """The folding order for the fold preview: a rollover's bridge and inner wall roll over as one step."""
    out: list[str | list[str]] = []
    seen: set[str] = set()
    for x in st.sequence:
        if x in seen or x not in faces or not st.nodes[x].fold:
            continue
        group = [f for f in st.attachments.get(st.nodes[x].attachment, [x]) if f in faces and st.nodes[f].fold]
        if st.nodes[x].kind == "rollover" and len(group) > 1:
            out.append(group)
            seen.update(group)
        else:
            out.append(x)
            seen.add(x)
    return out
