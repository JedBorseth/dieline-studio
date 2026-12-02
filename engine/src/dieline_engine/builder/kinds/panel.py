"""`kind: panel`, the default: a plain panel folded from its parent's edge. Its free end is
square, tapered or rounded (the profile, parsed by the core). It needs nothing beyond the
common fields, so every hook keeps the base behaviour."""

from __future__ import annotations

from . import Kind, register


class Panel(Kind):
    name = "panel"
    description = (
        "A plain panel on a parent's edge: span, depth, fold (crease or reverse_crease) and angle (0-90), "
        "with a square, tapered or rounded free end"
    )


PANEL = register(Panel())
