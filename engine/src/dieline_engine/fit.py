"""The design's own checks: partition sets, fit links and stacks
(docs/DESIGN-SYSTEM.md, "Fit between parts" and "Partition checks").

A fit link compares the contained part's or group's **assembled outside**
with the container's **assembled inside**:

- a standard box: inside is its L x W x D; outside is inside + 2 x CAL
- a partition set: its pieces' lengths and its height
- a stack: its widest tier, and the tiers' heights plus the layer pads
- a builder part: the inside and the outside its fold model measures (a pad
  holds nothing; its outside is its size and one caliper)

Across the two plan axes (longer matched with longer): under 1/16" of
clearance warns that it's tight, over 1/2" that it's loose, and a negative
clearance that it doesn't fit. Upwards, taller than the container's inside
depth warns (the lid won't close); a shorter insert is normal, so there's no
loose warning on depth. These are provisional limits.

Not checked, and said so: loading past inside joints and flaps, and on a
telescoping pair whether features on the lid and base walls line up.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from .boards import get_board
from .checks import CheckResult, fmt_in

TIGHT = 1 / 16
LOOSE = 1 / 2
EPS = 1e-6


@dataclass(frozen=True, slots=True)
class Envelope:
    a: float  # the two plan sizes, longer first
    b: float
    height: float
    what: str  # in words, for messages


def _plan(spec: Any):
    from .partitions import plan_set

    return plan_set(spec)


def _part(state: Any, ref: str):
    return next((p for p in state.parts if p.id == ref), None)


def _group(state: Any, ref: str):
    return next((g for g in state.groups if g.id == ref), None)


def _is_partition(params: Any) -> bool:
    return getattr(params, "style", None) == "partition-slotted"


def _is_builder(params: Any) -> bool:
    return getattr(params, "style", None) == "builder"


def _builder_meta(params: Any) -> dict[str, Any]:
    from .builder import built  # noqa: PLC0415

    return built(params)[0].meta


def set_spec(state: Any, g: Any):
    """The spec every piece of a set shares, or None when its pieces disagree (or are gone)."""
    specs = []
    for m in g.members:
        p = _part(state, m.ref)
        if p is None or not _is_partition(p.params):
            return None
        specs.append(p.params.set)
    if not specs or any(s != specs[0] for s in specs[1:]):
        return None
    return specs[0]


def inside(state: Any, ref: str) -> Envelope | str:
    p = _part(state, ref)
    if p is not None:
        if _is_partition(p.params):
            return "a partition piece holds nothing"
        if _is_builder(p.params):
            cav = _builder_meta(p.params).get("inside_in")
            if not cav:
                return f"{p.label} is a builder part with no closed inside (walls on all four sides of its base)"
            a, b = sorted((cav["length"], cav["width"]), reverse=True)
            meta = _builder_meta(p.params)
            preset = (meta.get("preset") or {}).get("id")
            note = "measured by the fold model"
            if preset and not meta.get("calibrated"):
                note += f"; provisional until preset {preset} is calibrated"
            return Envelope(
                a,
                b,
                cav["depth"],
                f"{p.label} inside {fmt_in(cav['length'])} x {fmt_in(cav['width'])} x {fmt_in(cav['depth'])} in "
                f"({note})",
            )
        dims = p.params.dims_in()
        if p.params.style == "tel-lid-side-sl":
            b = get_board(p.params.board)
            # Tel_Lid_Side_SL top is (L+3*CAL) x (W+5*CAL), walls D+2*IL.
            # Length has no corner flaps on end walls: (L+3*CAL) - CAL = L + 2*CAL.
            # Width has two corner flaps folded inside wall_front/wall_back:
            # (W+5*CAL) - CAL (bends) - 2*CAL (two inside corner flaps) = W + 2*CAL.
            in_l, in_w, in_d = dims.length + 2 * b.cal, dims.width + 2 * b.cal, dims.depth + b.il
            a, b_ = sorted((in_l, in_w), reverse=True)
            return Envelope(a, b_, in_d, f"{p.label} inside {fmt_in(in_l)} x {fmt_in(in_w)} x {fmt_in(in_d)} in")
        a, b = sorted((dims.length, dims.width), reverse=True)
        return Envelope(
            a, b, dims.depth, f"{p.label} inside {fmt_in(dims.length)} x {fmt_in(dims.width)} x {fmt_in(dims.depth)} in"
        )
    g = _group(state, ref)
    kind = g.kind if g else "group"
    return f"a {kind} group as a container isn't modelled yet; link the box itself"


def outside(state: Any, ref: str, _visiting: frozenset[str] = frozenset()) -> Envelope | str:
    if ref in _visiting:
        return f"{ref} contains itself (a group that's its own member); remove it from the group"
    p = _part(state, ref)
    if p is not None:
        if _is_partition(p.params):
            owner = next((g.id for g in state.groups if any(m.ref == p.id for m in g.members)), None)
            return f"{p.label} is one piece of a set; link the whole set{f' ({owner})' if owner else ''}"
        if _is_builder(p.params):
            env = _builder_meta(p.params)["outside_in"]
            x, y, z = env["x"], env["y"], env["z"]
            a, b = sorted((x, y), reverse=True)
            return Envelope(a, b, z, f"{p.label} outside {fmt_in(x)} x {fmt_in(y)} x {fmt_in(z)} in (folded)")
        dims = p.params.dims_in()
        cal = get_board(p.params.board).cal
        if p.params.style == "tel-body-side-sl":
            # Tel_Body_Side_Sl base is (L+CAL) x (W+2*CAL) (corner flaps tucked inside the side walls), open top.
            out_l, out_w, out_d = dims.length + 2 * cal, dims.width + 3 * cal, dims.depth + cal
            a, b = sorted((out_l, out_w), reverse=True)
            return Envelope(a, b, out_d, f"{p.label} outside {fmt_in(out_l)} x {fmt_in(out_w)} in")
        if p.params.style == "hsc-gl" and p.params.options.get("use", "tray") == "tray":
            out_l, out_w, out_d = dims.length + 2 * cal, dims.width + 2 * cal, dims.depth + cal
            a, b = sorted((out_l, out_w), reverse=True)
            return Envelope(a, b, out_d, f"{p.label} outside {fmt_in(out_l)} x {fmt_in(out_w)} in")
        a, b = sorted((dims.length + 2 * cal, dims.width + 2 * cal), reverse=True)
        return Envelope(
            a,
            b,
            dims.depth + 2 * cal,
            f"{p.label} outside {fmt_in(dims.length + 2 * cal)} x {fmt_in(dims.width + 2 * cal)} in",
        )
    g = _group(state, ref)
    if g is None:
        return f"{ref} isn't in the design"
    if g.kind == "partition_set":
        spec = set_spec(state, g)
        if spec is None:
            return f"set {g.id}'s pieces don't make one set"
        lo, so, ho = _plan(spec).outside
        a, b = sorted((lo, so), reverse=True)
        return Envelope(a, b, ho, f"set {g.id} {fmt_in(lo)} x {fmt_in(so)} x {fmt_in(ho)} in")
    if g.kind == "stack":
        if not g.members:
            return f"stack {g.id} has no tiers"
        tiers = [outside(state, m.ref, _visiting | {ref}) for m in g.members]
        bad = [t for t in tiers if isinstance(t, str)]
        if bad:
            return bad[0]
        extra = dict(g.extra)
        pads = extra.get("pads", 0)
        if isinstance(pads, bool) or not isinstance(pads, int) or pads < 0:
            return f"stack {g.id}'s pad count isn't a whole number"
        try:
            pad_cal = get_board(extra["pad_board"]).cal if pads else 0.0
        except (KeyError, TypeError, ValueError):
            return f"stack {g.id} has {pads} pads but no known pad board"
        h = sum(t.height for t in tiers) + pads * pad_cal  # type: ignore[union-attr]
        a = max(t.a for t in tiers)  # type: ignore[union-attr]
        b = max(t.b for t in tiers)  # type: ignore[union-attr]
        return Envelope(a, b, h, f"stack {g.id} ({len(tiers)} tiers, {pads} pads) {fmt_in(h)} in high")
    return f"a {g.kind} group's assembled envelope isn't modelled yet"


def _is_telescoping_link(state: Any, lk: Any) -> bool:
    p = _part(state, lk.container)
    if p is not None and not _is_partition(p.params) and not _is_builder(p.params):
        if p.params.style == "tel-lid-side-sl":
            return True
        if p.params.style == "hsc-gl" and p.params.options.get("use") == "lid":
            return True
    for g in state.groups:
        if g.kind == "telescoping":
            refs = {m.ref for m in g.members}
            if lk.container in refs and lk.contained in refs:
                return True
    return False


def link_checks(state: Any, lk: Any) -> list[CheckResult]:
    cid = lk.id if lk.id.startswith("fit") else f"fit_{lk.id}"
    box, held = inside(state, lk.container), outside(state, lk.contained)
    for env in (box, held):
        if isinstance(env, str):
            return [CheckResult(cid, "unavailable", f"fit {lk.id} couldn't be checked: {env}")]
    assert isinstance(box, Envelope) and isinstance(held, Envelope)
    out: list[CheckResult] = []
    gaps = [box.a - held.a, box.b - held.b]
    words = []
    worst = "pass"
    for gap in gaps:
        if gap < -EPS:
            words.append(f"{fmt_in(-gap)} in too big")
            worst = "warn"
        elif gap < TIGHT - EPS:
            words.append(f"tight ({fmt_in(gap)} in clearance)")
            worst = "warn"
        elif gap > LOOSE + EPS:
            words.append(f"loose ({fmt_in(gap)} in clearance)")
            worst = "warn"
        else:
            words.append(f"{fmt_in(gap)} in clearance")
    msg = f"fit {lk.id}: {held.what} in {box.what}: {words[0]} along the length, {words[1]} across"
    if worst == "warn" and any(g < -EPS for g in gaps):
        msg += "; it doesn't go in"
    out.append(CheckResult(cid, worst, msg))
    g = _group(state, lk.contained)
    if g is not None and g.kind == "stack":  # the stack's own check reports its height, once
        if held.height > box.height + EPS:
            out.append(
                CheckResult(
                    f"stack_{g.id}",
                    "warn",
                    f"stack {g.id}: tiers and pads come to "
                    f"{fmt_in(held.height)} in, over the "
                    f"{fmt_in(box.height)} in inside depth: the lid won't "
                    "close",
                )
            )
        else:
            out.append(
                CheckResult(
                    f"stack_{g.id}",
                    "pass",
                    f"stack {g.id}: tiers and pads {fmt_in(held.height)} in, inside the {fmt_in(box.height)} in depth",
                )
            )
    elif _is_telescoping_link(state, lk):
        # A telescoping lid slides down over its base: a shallower partial-telescope skirt is normal;
        # warn only if the lid's inside depth exceeds the base's outside height.
        if box.height > held.height + EPS:
            out.append(
                CheckResult(
                    f"{cid}_depth",
                    "warn",
                    f"fit {lk.id}: lid inside depth {fmt_in(box.height)} in is deeper than the base's "
                    f"{fmt_in(held.height)} in outside height; the lid skirt will overhang the base bottom",
                )
            )
    elif held.height > box.height + EPS:
        out.append(
            CheckResult(
                f"{cid}_depth",
                "warn",
                f"fit {lk.id}: {fmt_in(held.height)} in high in a "
                f"{fmt_in(box.height)} in deep box: the lid won't close",
            )
        )
    return out


def design_checks(state: Any) -> list[CheckResult]:
    from .partitions import Refused, set_checks

    out: list[CheckResult] = []
    for g in state.groups:
        if g.kind != "partition_set":
            continue
        spec = set_spec(state, g)
        if spec is None:
            out.append(
                CheckResult(
                    f"partition_{g.id}_reciprocity",
                    "fail",
                    f"set {g.id}'s pieces don't come from one set any more (a piece was changed or "
                    "removed on its own); replace the set or remove it",
                )
            )
            continue
        present: dict[str, int] = {}
        for m in g.members:
            p = _part(state, m.ref)
            present[p.params.role] = present.get(p.params.role, 0) + m.quantity  # type: ignore[union-attr]
        try:
            out += set_checks(g.id, _plan(spec), present)
        except Refused as exc:
            out.append(CheckResult(f"partition_{g.id}_reciprocity", "fail", str(exc)))
    # A partition piece is made, checked and exported with its set: one on its own (a job file or a
    # replace that kept a piece but not its group) skips the set's crossing, interlock and fit checks.
    # Each piece is in exactly one set, once, and makes what the set counts (the set's count is what's
    # checked, the part's quantity what's exported).
    held: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for g in state.groups:
        if g.kind == "partition_set":
            for m in g.members:
                held[m.ref].append((g.id, m.quantity))
    for p in state.parts:
        if not _is_partition(p.params):
            continue
        sets = held.get(p.id, [])
        if not sets:
            out.append(
                CheckResult(
                    f"partition_{p.id}_set",
                    "fail",
                    f"partition piece {p.id} isn't in a partition set, so its slots aren't checked "
                    "against the pieces they cross; recreate the set with create_partition",
                )
            )
        elif len(sets) > 1:
            where = ", ".join(sorted({g for g, _ in sets}))
            out.append(
                CheckResult(
                    f"partition_{p.id}_set",
                    "fail",
                    f"partition piece {p.id} is listed {len(sets)} times (in {where}), but it's one "
                    "part; replace the set so each piece is listed once",
                )
            )
        elif sets[0][1] != p.quantity:
            out.append(
                CheckResult(
                    f"partition_{p.id}_quantity",
                    "fail",
                    f"set {sets[0][0]} holds {sets[0][1]} of {p.id} but the part makes {p.quantity}; "
                    "replace the set or set the part's quantity back",
                )
            )
    known = state.ids()
    per_container: dict[str, list[str]] = defaultdict(list)
    for lk in state.links:
        if lk.container not in known or lk.contained not in known:
            continue  # stale: reported by the store
        out += link_checks(state, lk)
        per_container[lk.container].append(lk.contained)
    for container, held in per_container.items():
        sets = [r for r in held if getattr(_group(state, r), "kind", None) == "partition_set"]
        if len(sets) > 1:
            out.append(
                CheckResult(
                    f"fit_{container}_stack",
                    "warn",
                    f"{len(sets)} partition sets ({', '.join(sets)}) are linked into {container} "
                    "without a stack group; make them a stack (with their layer pads) so their "
                    "heights are checked together",
                )
            )
    if any(lk.container in known and lk.contained in known for lk in state.links):
        out.append(
            CheckResult(
                "fit_unchecked",
                "info",
                "fit checks compare envelopes only: loading past inside joints and flaps isn't checked",
            )
        )
    if any(g.kind == "telescoping" for g in state.groups):
        out.append(
            CheckResult(
                "fit_telescoping_unchecked",
                "info",
                "on the telescoping pair, whether features on the lid and base walls line up isn't checked",
            )
        )
    for p in state.parts:
        if getattr(p.params, "style", None) == "reg-gli-ext-2pc":
            if p.quantity == 1:
                out.append(
                    CheckResult(
                        f"part_{p.id}_quantity",
                        "warn",
                        f"{p.label} (reg-gli-ext-2pc) has quantity 1, which is only half a box "
                        "(2 identical half-blanks make one box)",
                        category="geometry",
                        part_id=p.id,
                    )
                )
            elif p.quantity % 2 != 0:
                out.append(
                    CheckResult(
                        f"part_{p.id}_quantity",
                        "warn",
                        f"{p.label} (reg-gli-ext-2pc) has odd quantity {p.quantity} "
                        "(2 identical half-blanks make one box)",
                        category="geometry",
                        part_id=p.id,
                    )
                )
    return out
