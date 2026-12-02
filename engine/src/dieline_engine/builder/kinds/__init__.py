"""The builder's attachment kinds (docs/DESIGN-SYSTEM.md, "Panel builder / Structure").

A kind is a self-contained module that registers one `Kind` here. The core
(parse, allowance, fold model, flat layout, face map, checks) calls a kind
only through the hooks below, so adding one (rollover, dust_flap, lock_tab,
glue_flap, wing_lock, ...) means writing its module and importing it at the
bottom of this file; nothing else in the core changes.

Hooks, in pipeline order:

- `fields`: the attachment keys the kind accepts (the common ones it uses
  plus its own). Anything else is refused, naming what it supports.
- `parse(raw, node, pc)`: read and check its own fields into `node.extra`
  (expressions through `pc.length`). The common fields (span, depth, fold,
  angle, dims, profile) are already on the node when it's called.
- `expand(node, pc)`: the faces the attachment makes, in order. Most kinds make
  one; a rollover makes its bridge and inner wall.
- `allowance_terms(node, end, ctx)`: extra terms for the allowance policy on
  one end of one of its faces.
- `layer(node, st, board)`: how far one of its faces, stacked against a wall,
  moves that wall's innermost surface: (inches, why), or None for one CAL
  (a rollover's inner wall sits where its bridge puts it; a trapped dust
  flap adds nothing).
- `adjust(node, allowance, st, board)`: after a size's generic terms, a last
  say on its score (a rollover's bridge and its inner wall resting on the base).
- `prepare(st, board)`: once per build pass, after the allowances and before
  the flat layout: hinge insets and extensions, computed outlines.
- `paths(st, placed, paths)`: changes to the flat outlines before they're
  joined into the blank (a dust flap's corner ear on the base).
- `finish(part)`: after the flat layout and the fold model: extra operations
  (a lock tab's slot on its mate face) and constraint-graph edges.
- `checks(part)`: its own checks.

`order` sets the order kinds run their once-per-part hooks in (dust flaps
settle the corners before rollovers step their inner walls in).

Roadmap kinds parse (so a structure naming one gets a clear answer) but are
refused as "not yet supported" until their module registers them.
"""

from __future__ import annotations

from typing import Any

from ..model import BuilderRefused, Node

# Keys every attachment may carry; a kind lists the ones it uses in `fields`.
COMMON = frozenset({"to", "edge", "name", "kind", "span", "depth", "fold", "angle", "dims", "profile"})


class Kind:
    name = ""
    description = ""
    fields: frozenset[str] = COMMON
    role = "panel"
    face_kind = "body"
    needs_depth = True
    needs_fold = True
    needs_sequence = False  # a part with this kind must give its folding order (locks)
    order = 50

    def parse(self, raw: dict[str, Any], node: Node, pc: Any) -> None:  # noqa: B027
        """Read the kind's own fields into node.extra."""

    def expand(self, node: Node, pc: Any) -> list[Node]:
        return [node]

    def allowance_terms(self, node: Node, end: str, ctx: Any) -> list[Any]:
        return []

    def layer(self, node: Node, st: Any, board: Any) -> tuple[float, str] | None:
        return None

    def adjust(self, node: Node, allowance: Any, st: Any, board: Any) -> None:  # noqa: B027
        """A last say on a size's score after its generic terms."""

    def prepare(self, st: Any, board: Any) -> None:  # noqa: B027
        """Before the flat layout, once per build pass."""

    def paths(self, st: Any, placed: Any, paths: Any) -> None:  # noqa: B027
        """Change flat outlines before they're joined into the blank."""

    def custom_path(
        self,
        node: Node,
        w: float,
        d: float,
        insets: list[float],
        mitres: list[bool],
        origin_is_s0: bool,
    ) -> tuple[list[Any], dict[str, tuple[Any, Any]]] | None:
        """Optional custom face-frame outline (path, edges); None uses the standard profile."""
        return None

    def hinge_rule(self, node: Node) -> Any:
        """Optional RuleSpec for this node's hinge; None uses the default crease/reverse_crease."""
        return None

    def contact_pairs(self, node: Node) -> list[tuple[str, str]]:
        """Declared local contact pairs (glue seams, locks) exempt from assembly flex/clash."""
        return []

    def finish(self, part: Any) -> None:  # noqa: B027
        """Extra operations and constraints once the part is laid out and folded."""

    def keep_outs(self, part: Any) -> list[tuple[str, Any]]:
        """Optional (face_id, KeepOut) entries to attach to the face map."""
        return []

    def checks(self, part: Any) -> list[Any]:
        return []

    def read_back_notes(self, part: Any) -> list[str]:
        """Optional plain-words notes (seams, locks) appended to read_back."""
        return []

    def describe(self) -> dict[str, Any]:
        return {"kind": self.name, "description": self.description, "fields": sorted(self.fields)}


KINDS: dict[str, Kind] = {}

# Kinds the spec names that aren't built yet: the reason each is still refused.
ROADMAP: dict[str, str] = {
    "rollover": "a double hinge with a bridge sized from the layer stack and an inner wall",
    "dust_flap": "a corner flap owned by one wall, with a clearance taper, hinge inset and setback",
    "lock_tab": "tabs on a free edge that lock into engine-made slots on a mate face",
    "glue_flap": "a glued seam flap (width, taper, mate, inside or outside seam)",
    "wing_lock": "a wing that catches in a cavity or slit",
    "tuck_flap": "a tuck that catches in a slit instead of a base slot",
}


def register(kind: Kind) -> Kind:
    if not kind.name:
        raise ValueError("a builder kind needs a name")
    KINDS[kind.name] = kind
    ROADMAP.pop(kind.name, None)
    return kind


def get_kind(name: Any) -> Kind:
    if not isinstance(name, str):
        raise BuilderRefused("an attachment's kind must be a string, e.g. 'panel'")
    if name in KINDS:
        return KINDS[name]
    supported = ", ".join(sorted(KINDS))
    if name in ROADMAP:
        raise BuilderRefused(
            f"kind {name!r} is not yet supported ({ROADMAP[name]}); it's on the roadmap until a shop "
            f"reference is reproduced. Supported kinds: {supported}"
        )
    raise BuilderRefused(
        f"{name!r} isn't a builder kind. Supported: {supported}; not yet supported: {', '.join(sorted(ROADMAP))}"
    )


def ordered(names: Any) -> list[Kind]:
    """The kinds of these names, in the order their once-per-part hooks run."""
    return sorted((get_kind(n) for n in set(names)), key=lambda k: (k.order, k.name))


def catalog() -> dict[str, Any]:
    return {
        "supported": [k.describe() for k in KINDS.values()],
        "not_yet_supported": [{"kind": k, "what": v} for k, v in sorted(ROADMAP.items())],
    }


# Each kind registers itself on import.
from . import dust_flap, glue_flap, lock_tab, panel, rollover, tuck_flap, wing_lock  # noqa: E402, F401
