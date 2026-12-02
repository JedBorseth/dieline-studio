"""The allowance policy (docs/DESIGN-SYSTEM.md, "Allowance policy").

One function turns every requested size into a score-to-score value, once, and
records how: the rule, the board values and the layers it counted. A size is
never deducted twice: a panel's depth is given as what it measures (inside,
outside or score) and the policy does the rest.

Generic rules, all provisional until a pattern is calibrated against a shop
reference:

- **Fold ends.** A size ends at a fold when the panel there folds from (or to)
  it. Inside sizes add the board's IL per 90 degree crease (a panel's inside
  surface spans its score-to-score size less IL at each fold), not a flat CAL.
  Outside sizes take off OG. Other angles scale the term by angle / 90; a
  reverse crease swaps IL and OG (its inside surfaces meet OG beyond the score).
- **Wrapped layers.** Where other panels are stacked against the wall at a fold
  end (on the inside for inside sizes, on the outside for outside sizes), the
  size grows (or shrinks) by one CAL per layer. The fold model finds the
  stacks: earlier in the folding order is further in.
- **Free ends** take nothing.
- **Score** sizes are used as given.

Kinds may add their own terms (a rollover's layer-stack bridge).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..checks import fmt_in
from .kinds import get_kind
from .model import BuilderRefused, Node, Structure


@dataclass(slots=True)
class Term:
    rule: str  # fold_il | fold_og | reverse_og | reverse_il | wrapped_layers | <kind rule>
    value: float  # inches, signed
    end: str
    note: str

    def to_dict(self) -> dict[str, Any]:
        return {"rule": self.rule, "end": self.end, "value_in": round(self.value, 6), "note": self.note}


@dataclass(slots=True)
class Allowance:
    panel: str
    dim: str  # w | h | depth
    mode: str
    expr: Any
    requested: float  # inches
    score: float = 0.0
    terms: list[Term] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "panel": self.panel,
            "dim": self.dim,
            "mode": self.mode,
            "expr": self.expr,
            "requested_in": round(self.requested, 6),
            "score_in": round(self.score, 6),
            "terms": [t.to_dict() for t in self.terms],
        }


def dims_of(node: Node) -> list[str]:
    return ["w", "h"] if node.is_root else (["depth"] if node.depth_expr is not None else [])


def end_walls(st: Structure, node: Node, dim: str) -> list[tuple[str, list[Node]]]:
    """The two ends of a size and the folded panels that bound each (empty: a free end)."""
    kids = st.children(node.name)

    def on(edge: str) -> list[Node]:
        return [k for k in kids if k.edge == edge and k.fold]

    if node.is_root:
        a, b = ("left", "right") if dim == "w" else ("front", "back")
        return [(a, on(a)), (b, on(b))]
    return [("hinge", [node]), ("free", on("free"))]


def _fold_term(mode: str, fold: str, angle: float, board: Any, end: str) -> Term | None:
    k = angle / 90.0
    scaled = "" if abs(angle - 90) < 1e-9 else f" x {angle:g}/90 (provisional for folds other than 90 deg)"
    if mode == "inside":
        if fold == "crease":
            return Term("fold_il", board.il * k, end, f"inside size: + IL {fmt_in(board.il)}{scaled}")
        return Term(
            "reverse_og", -board.og * k, end, f"inside size at a reverse crease: - OG {fmt_in(board.og)}{scaled}"
        )
    if mode == "outside":
        if fold == "crease":
            return Term("fold_og", -board.og * k, end, f"outside size: - OG {fmt_in(board.og)}{scaled}")
        return Term(
            "reverse_il", board.il * k, end, f"outside size at a reverse crease: + IL {fmt_in(board.il)}{scaled}"
        )
    return None


def _wrapped(st: Structure, board: Any, mode: str, end: str, stacked: list[str]) -> Term:
    """One CAL per layer stacked against the wall, unless the layer's kind says how far it really moves the
    wall's innermost surface (a rollover's inner wall, a dust flap)."""
    sign = 1 if mode == "inside" else -1
    k = len(stacked)
    own = {
        z: (None if st.nodes[z].is_root else get_kind(st.nodes[z].kind).layer(st.nodes[z], st, board)) for z in stacked
    }
    if all(v is None for v in own.values()):
        return Term(
            "wrapped_layers",
            sign * k * board.cal,
            end,
            f"{'+' if sign > 0 else '-'} CAL {fmt_in(board.cal)} x {k} wrapped layer"
            f"{'s' if k > 1 else ''} ({', '.join(stacked)})",
        )
    total, bits = 0.0, []
    for z, v in own.items():
        t, why = v if v is not None else (board.cal, "CAL")
        total += t
        bits.append(f"{z} {fmt_in(round(t, 4))} ({why})")
    return Term(
        "wrapped_layers", sign * total, end, f"{'+' if sign > 0 else '-'} layers inside the wall: " + "; ".join(bits)
    )


def solve(
    st: Structure,
    board: Any,
    layers: dict[tuple[str, str], dict[str, list[str]]] | None = None,
) -> list[Allowance]:
    """Set every panel's score-to-score size from its request. `layers` maps (panel, dim) to the
    panels stacked at each end (from the fold model; none on the first pass)."""
    layers = layers or {}
    out: list[Allowance] = []
    for node in st.nodes.values():
        for dim in dims_of(node):
            expr = {"w": node.w_expr, "h": node.h_expr, "depth": node.depth_expr}[dim]
            req = {"w": node.w_req, "h": node.h_req, "depth": node.depth_req}[dim]
            a = Allowance(node.name, dim, node.mode, expr, req)
            for end, walls in end_walls(st, node, dim):
                if not walls or node.mode == "score":
                    continue
                folds = {(w.fold, round(w.angle, 9)) for w in walls}
                if len(folds) > 1:
                    names = ", ".join(f"{w.name} ({w.fold} {w.angle:g})" for w in walls)
                    raise BuilderRefused(
                        f"the panels on {node.name}'s {end} edge fold differently ({names}), so its {node.mode} "
                        "size has no single fold allowance there; fold them alike or give score sizes"
                    )
                fold, angle = next(iter(folds))
                t = _fold_term(node.mode, fold, angle, board, end)  # type: ignore[arg-type]
                if t is not None:
                    a.terms.append(t)
                stacked = layers.get((node.name, dim), {}).get(end, [])
                if stacked and fold == "crease":
                    a.terms.append(_wrapped(st, board, node.mode, end, stacked))
                for w in walls:
                    a.terms += get_kind(w.kind).allowance_terms(node, end, {"board": board, "dim": dim, "wall": w})
            a.score = a.requested + sum(t.value for t in a.terms)
            if not node.is_root:
                get_kind(node.kind).adjust(node, a, st, board)
            if a.score <= 1e-6:
                raise BuilderRefused(
                    f"{node.name}'s {dim} comes to {a.score:.4g} in score to score after its allowances; it's too small"
                )
            setattr(node, dim, a.score)
            out.append(a)
    return out
