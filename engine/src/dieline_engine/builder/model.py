"""The panel builder's data: what a structure resolves to (docs/DESIGN-SYSTEM.md, "Panel builder").

Every length here is in inches, whatever units the structure was given in; the
structure's own expressions and their resolved values are kept for the record.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Builder limits (docs/DESIGN-SYSTEM.md, "Builder limits").
MAX_PANELS = 40
MAX_PROFILE_PARAMS = 8
MAX_CORNERS = 80
MAX_NAME = 32
TOL = 1e-6

MODES = ("inside", "outside", "score")
FOLDS = ("crease", "reverse_crease")
ROOT_EDGES = ("front", "back", "left", "right")
PANEL_EDGES = ("free", "left", "right")
# Which end of each edge a `from` span may be measured from.
EDGE_ENDS = {
    "front": ("left", "right"),
    "back": ("left", "right"),
    "left": ("front", "back"),
    "right": ("front", "back"),
    "free": ("left", "right"),
    "panel_left": ("hinge", "free"),
    "panel_right": ("hinge", "free"),
}


class BuilderRefused(ValueError):
    """The structure can't be built: says what to change and what is supported. Nothing is drawn."""


@dataclass(slots=True)
class Span:
    """Where an attachment sits along its parent's edge, in score (flat) lengths."""

    kind: str  # full | centred | from
    ref: str | None = None  # `from`: the edge end it's measured from
    offset_expr: Any = None
    length_expr: Any = None
    offset: float = 0.0  # inches
    length: float = 0.0  # inches (centred, from)

    def to_dict(self) -> dict[str, Any]:
        if self.kind == "full":
            return {"kind": "full"}
        out: dict[str, Any] = {"kind": self.kind, "length_in": round(self.length, 6)}
        if self.kind == "from":
            out.update(ref=self.ref, offset_in=round(self.offset, 6))
        return out


@dataclass(slots=True)
class Profile:
    """A panel's free end: square, tapered (each side leans in by its angle) or rounded corners."""

    kind: str = "square"  # square | tapered | rounded
    left_deg: float = 0.0
    right_deg: float = 0.0
    radius: float = 0.0  # inches

    def to_dict(self) -> dict[str, Any]:
        if self.kind == "tapered":
            return {"kind": "tapered", "left_deg": self.left_deg, "right_deg": self.right_deg}
        if self.kind == "rounded":
            return {"kind": "rounded", "radius_in": round(self.radius, 6)}
        return {"kind": "square"}


@dataclass(slots=True)
class Corner:
    """How two neighbouring attachments meet (docs: "Corners")."""

    a: str
    b: str
    type: str  # slot | relief | mitre | none
    width: float = 0.0  # slot: the gap (inches)
    shape: str = "radius"  # relief: radius | V
    size: float = 0.0  # relief: the radius (or the V's half width), inches
    given: bool = True  # False when it's the default for that kind of corner

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"between": [self.a, self.b], "type": self.type}
        if self.type == "slot":
            out["width_in"] = round(self.width, 6)
        if self.type == "relief":
            out.update(shape=self.shape, size_in=round(self.size, 6))
        if not self.given:
            out["default"] = True
        return out


@dataclass(slots=True)
class Node:
    """One panel (face) of a builder part. The root has w x h; an attached panel has a depth
    away from its parent's edge, and its width comes from its span."""

    name: str
    kind: str  # the attachment kind that made it (panel, ...)
    parent: str | None = None
    edge: str | None = None  # the parent's edge it hangs from
    span: Span | None = None
    fold: str | None = None  # crease | reverse_crease
    angle: float = 90.0  # degrees, 0 < angle <= 90
    mode: str = "inside"  # what its requested numbers mean
    profile: Profile = field(default_factory=Profile)
    role: str = "panel"  # base | panel | (kinds may set others)
    face_kind: str = "body"
    attachment: str = ""  # the attachment that made it (a kind may make several faces)
    chain: str | None = None  # the wrap chain it belongs to, when declared as one
    order: int = 0  # its place in the structure
    # Requested and solved sizes (inches). Root: w (box left-right) and h (box front-back). Others: depth.
    w_expr: Any = None
    h_expr: Any = None
    depth_expr: Any = None
    w_req: float = 0.0
    h_req: float = 0.0
    depth_req: float = 0.0
    w: float = 0.0
    h: float = 0.0
    depth: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)  # kind-specific

    @property
    def is_root(self) -> bool:
        return self.parent is None


@dataclass(slots=True)
class Structure:
    """A parsed, validated structure: the tree of panels and how they meet, before any arithmetic
    that needs the board's allowances."""

    units: str  # in | mm: the units the structure was given in
    flute: str  # x | y: the flute axis of the flat blank
    k: float  # inches per part unit
    nodes: dict[str, Node]  # the root first, then the attachments in order
    corners: list[Corner]
    sequence: list[str]  # the folding order (every folded panel once)
    sequence_given: bool
    resolved: dict[str, Any]  # every expression as given and its value in the part's units
    names: dict[str, float]  # the expression names (L, W, D, params) in the part's units
    raw: dict[str, Any]
    # Each attachment's name and the faces it made, in order (a rollover makes its bridge and inner wall,
    # a pair of lock tabs two tabs). A sequence or a mate may name the attachment.
    attachments: dict[str, list[str]] = field(default_factory=dict)

    @property
    def root(self) -> Node:
        return next(iter(self.nodes.values()))

    def children(self, name: str) -> list[Node]:
        return [n for n in self.nodes.values() if n.parent == name]
