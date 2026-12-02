"""`kind: lock_tab` (docs/DESIGN-SYSTEM.md, "Panel builder / Structure" and "Fold model / Lock tabs and slots").

One or more tabs on a panel's free edge, each one piece of board with its panel (no crease between), that lock
into a receiving face: `mates: {face, near}` names the face and the edge of it the tab lands near. The engine
makes the opening from the folded part (builder/locks.py); a slot is never placed from a given position.

- `tabs`: `{pair: {inset, length}}` (the usual symmetric pair, each `inset` from an end of the edge),
  `{centred: length}`, or a list of `{from: left | right, offset, length}` and `{centred: length}`. A single tab is the face `<name>`;
  several are `<name>_1`, `<name>_2`, ... from the edge's left end. At most 8.
- `depth`: how far each tab reaches past its edge (default CAL + IL: through the mate and IL beyond, as the
  shop's DC trays draw it). `shoulder`: the angle its sides lean in (default 45; 0 square).
- `slot` (optional, for a shop standard's own opening): `{from: band | edge, depth, clearance, corners:
  rule | square, relief}`. `from: edge` runs the slot from the near edge's score `depth` into the face, as
  DC_TRAY_2_ROLLOVERS does; `relief` adds the standard's hook at a weave slit's far end.

A part with lock tabs must give its `sequence`. The assembly sweep checks how each tab goes in.
"""

from __future__ import annotations

from typing import Any

from ...checks import CheckResult
from ..model import BuilderRefused, Node, Profile, Span
from . import Kind, register

MAX_TABS = 8


class LockTab(Kind):
    name = "lock_tab"
    description = (
        "Tabs on a free edge (pair(inset, length), centred, or from an end) that lock into a mate face near one "
        "of its edges; the engine cuts the slot from the folded part's landing band (clearance 1/32), splitting "
        "the crease when it reaches it. Needs a sequence"
    )
    fields = frozenset({"to", "edge", "name", "kind", "tabs", "mates", "depth", "shoulder", "slot"})
    role = "lock_tab"
    face_kind = "tab"
    needs_depth = False
    needs_fold = False
    needs_sequence = True
    order = 30

    def parse(self, raw: dict[str, Any], node: Node, pc: Any) -> None:
        name = node.name
        if node.edge != "free":
            raise BuilderRefused(f"{name}.edge must be free: lock tabs go on a panel's free edge")
        node.extra["spans"] = _tabs(raw.get("tabs"), name, pc)
        node.extra["mates"] = _mates(raw.get("mates"), name)
        node.depth_expr = raw.get("depth", "CAL + IL")
        node.depth_req = pc.length(node.depth_expr, f"{name}.depth")
        node.mode = "score"
        node.extra["shoulder"] = pc.number(raw.get("shoulder", 45), f"{name}.shoulder", 0.0, 60.0)
        node.extra["slot"] = slot_spec(raw.get("slot"), name, pc)

    def expand(self, node: Node, pc: Any) -> list[Node]:
        spans: list[Span] = node.extra.pop("spans")
        out = []
        for k, sp in enumerate(spans):
            n = node if len(spans) == 1 else Node(f"{node.name}_{k + 1}", self.name, parent=node.parent)
            n.edge, n.span, n.fold, n.angle = "free", sp, None, 0.0
            n.role, n.face_kind, n.attachment, n.order, n.mode = (
                self.role,
                self.face_kind,
                node.name,
                node.order,
                "score",
            )
            n.depth_expr, n.depth_req = node.depth_expr, node.depth_req
            sh = node.extra["shoulder"]
            n.profile = Profile("tapered", sh, sh) if sh > 0 else Profile()
            n.extra.update(seam="none", mates=node.extra["mates"], slot=node.extra["slot"])
            out.append(n)
        return out

    def layer(self, node: Node, st: Any, board: Any) -> tuple[float, str] | None:
        return 0.0, "in its panel's plane"

    def finish(self, part: Any) -> None:
        from ..fold import Constraint  # noqa: PLC0415
        from ..locks import make  # noqa: PLC0415

        for n in [n for n in part.st.nodes.values() if n.kind == self.name]:
            spec = {**n.extra["mates"], **n.extra["slot"]}
            lk = make(part, n.name, spec)
            part.locks.append(lk)
            part.constraints.append(
                Constraint("lock", n.name, lk.mate, f"{n.name} locks into {lk.mate} near its {lk.near} edge")
            )

    def checks(self, part: Any) -> list[CheckResult]:
        return lock_checks(part, self.name)


def lock_checks(part: Any, kind: str) -> list[CheckResult]:
    from ...checks import fmt_in  # noqa: PLC0415

    rows = []
    for lk in part.locks:
        if part.st.nodes[lk.tab].kind != kind:
            continue
        if lk.opening == "slot":
            what = (
                f"slot {fmt_in(round(lk.width, 4))} x {fmt_in(round(lk.length, 4))} "
                f"{fmt_in(round(lk.from_edge, 4))} in from its {lk.near} edge"
                + (", splitting the crease" if lk.splits else "")
            )
        elif lk.opening == "slit":
            what = (
                f"slit {fmt_in(round(lk.length, 4))} long, {fmt_in(round(lk.from_edge, 4))} in from its {lk.near} edge"
            )
        else:
            what = f"against its {lk.near} side"
        rows.append(f"{lk.tab} into {lk.mate}: {what} ({lk.status}{': ' + lk.note if lk.note else ''})")
    if not rows:
        return []
    bad = any(lk.status == "interferes" for lk in part.locks if part.st.nodes[lk.tab].kind == kind)
    return [CheckResult(f"builder_{kind}", "warn" if bad else "pass", "; ".join(rows))]


def _tabs(v: Any, name: str, pc: Any) -> list[Span]:
    if isinstance(v, dict) and set(v) == {"pair"}:
        p = v["pair"]
        if not isinstance(p, dict) or set(p) != {"inset", "length"}:
            raise BuilderRefused(f"{name}.tabs.pair must be {{inset, length}}")
        inset = pc.length(p["inset"], f"{name}.tabs.pair.inset", zero=True)
        length = pc.length(p["length"], f"{name}.tabs.pair.length")
        return [
            Span("from", "left", p["inset"], p["length"], inset, length),
            Span("from", "right", p["inset"], p["length"], inset, length),
        ]
    if isinstance(v, dict) and set(v) == {"centred"}:
        return [Span("centred", length_expr=v["centred"], length=pc.length(v["centred"], f"{name}.tabs.centred"))]
    if isinstance(v, list) and 0 < len(v) <= MAX_TABS:
        out = []
        for i, t in enumerate(v):
            if isinstance(t, dict) and set(t) == {"centred"}:
                out.append(
                    Span(
                        "centred", length_expr=t["centred"], length=pc.length(t["centred"], f"{name}.tabs[{i}].centred")
                    )
                )
                continue
            if not isinstance(t, dict) or set(t) != {"from", "offset", "length"} or t["from"] not in ("left", "right"):
                raise BuilderRefused(
                    f"{name}.tabs[{i}] must be {{from: left | right, offset, length}} or {{centred: length}}"
                )
            out.append(
                Span(
                    "from",
                    t["from"],
                    t["offset"],
                    t["length"],
                    pc.length(t["offset"], f"{name}.tabs[{i}].offset", zero=True),
                    pc.length(t["length"], f"{name}.tabs[{i}].length"),
                )
            )
        return out
    raise BuilderRefused(
        f'{name}.tabs must be {{"pair": {{"inset", "length"}}}}, {{"centred": length}} or a list of up to {MAX_TABS} '
        '{"from": left | right, "offset", "length"} or {"centred": length}'
    )


def _mates(v: Any, name: str) -> dict[str, str]:
    if not isinstance(v, dict) or set(v) != {"face", "near"} or not all(isinstance(x, str) for x in v.values()):
        raise BuilderRefused(
            f"{name}.mates is required: {{face, near}}, the face it locks into and the edge of that face it lands "
            'near (e.g. {"face": "base", "near": "back"})'
        )
    return dict(v)


def slot_spec(v: Any, name: str, pc: Any) -> dict[str, Any]:
    from ..locks import CLEARANCE  # noqa: PLC0415

    if v is None:
        return {"from": "band", "clearance": CLEARANCE, "corners": "rule"}
    keys = {"from", "depth", "clearance", "corners", "relief"}
    if not isinstance(v, dict) or set(v) - keys:
        raise BuilderRefused(f"{name}.slot takes {', '.join(sorted(keys))}")
    frm = v.get("from", "band")
    if frm not in ("band", "edge"):
        raise BuilderRefused(f"{name}.slot.from must be band (the engine's landing band) or edge")
    out: dict[str, Any] = {"from": frm, "corners": v.get("corners", "rule")}
    if out["corners"] not in ("rule", "square"):
        raise BuilderRefused(f"{name}.slot.corners must be rule or square")
    out["clearance"] = pc.length(v.get("clearance", f"{CLEARANCE}in"), f"{name}.slot.clearance", zero=True)
    if frm == "edge":
        if "depth" in v:
            out["depth"] = pc.length(v["depth"], f"{name}.slot.depth")
    elif "depth" in v:
        raise BuilderRefused(f"{name}.slot.depth goes with from: edge")
    if "relief" in v:
        out["relief"] = pc.length(v["relief"], f"{name}.slot.relief")
    return out


LOCK_TAB = register(LockTab())
