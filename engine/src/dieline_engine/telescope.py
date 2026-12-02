"""Telescoping body + lid pairs built on the existing part, group and fit-link model.

Sizes the lid from the body's assembled outside envelope plus clearance
(`inside lid = outside body + clearance`), creates the two parts (body and lid),
groups them as a `telescoping` group, and links `lid` (container) -> `body`
(contained) so `fit.py` checks slip fit and depth on every revision.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import replace
from typing import Any

from .boards import Board, get_board
from .checks import fmt_in
from .designs import MM_PER_INCH, BoxParams
from .designstore import DesignState, FitLink, Group, Member, Part
from .partsets import _label, _new_id

VARIANTS = ("side_slotted", "hsc")
DEFAULT_CLEARANCE_IN = 1 / 8  # provisional slip-fit clearance per axis (inside fit.py's 1/16..1/2 window)


def lid_dims_for_body(
    body_length_in: float,
    body_width_in: float,
    body_depth_in: float,
    body_board: Board,
    lid_board: Board,
    *,
    lid_depth_in: float | None = None,
    clearance_in: float = DEFAULT_CLEARANCE_IN,
    variant: str = "side_slotted",
) -> tuple[float, float, float]:
    """Compute the lid's BoxParams (length, width, depth) in inches from the body's inside dims.

    Guarantees `lid_inside = body_outside + clearance_in` on both plan axes, matching
    `fit.inside` and `fit.outside`:
    - side_slotted (`tel-body-side-sl` + `tel-lid-side-sl`):
      body outside is `(L + 2*CAL_b, W + 3*CAL_b, D + CAL_b)` (base `(L+CAL) x (W+2*CAL)` + 1*CAL
      for opposite walls);
      lid flap-consistent clear inside is `(L_lid + 2*CAL_l, W_lid + 2*CAL_l, D_lid + IL_l)`
      (length has no corner flaps on end walls: `(L_lid+3*CAL)-CAL = L_lid+2*CAL`; width has two
      corner flaps folded inside wall_front/wall_back: `(W_lid+5*CAL)-CAL-2*CAL = W_lid+2*CAL`).
      Solving gives `L_lid = L + 2*(CAL_b - CAL_l) + clearance`,
      `W_lid = W + 3*CAL_b - 2*CAL_l + clearance` (on matching boards: `L + clearance`,
      `W + CAL + clearance`).
    - hsc (`hsc-gl` tray + `hsc-gl` lid):
      body outside is `(L + 2*CAL_b, W + 2*CAL_b, D + CAL_b)`;
      lid inside is `(L_lid, W_lid, D_lid)`.
      Solving gives `L_lid = L + 2*CAL_b + clearance`, `W_lid = W + 2*CAL_b + clearance`.
    """
    if not math.isfinite(clearance_in) or clearance_in < 0:
        raise ValueError("clearance must be a finite number of 0 or more")
    if lid_depth_in is not None and (not math.isfinite(lid_depth_in) or lid_depth_in <= 0):
        raise ValueError("lid_depth must be finite and greater than 0")
    d_lid = body_depth_in if lid_depth_in is None else lid_depth_in
    if variant == "side_slotted":
        body_out_l = body_length_in + 2 * body_board.cal
        body_out_w = body_width_in + 3 * body_board.cal
        lid_l = body_out_l + clearance_in - 2 * lid_board.cal
        lid_w = body_out_w + clearance_in - 2 * lid_board.cal
    elif variant == "hsc":
        lid_l = body_length_in + 2 * body_board.cal + clearance_in
        lid_w = body_width_in + 2 * body_board.cal + clearance_in
    else:
        raise ValueError(f"variant must be one of {', '.join(VARIANTS)}")
    if lid_l <= 0 or lid_w <= 0:
        raise ValueError("the lid board is too thick for these body dimensions; increase dimensions or clearance")
    return lid_l, lid_w, d_lid


def pair_params(
    *,
    length: float,
    width: float,
    depth: float,
    units: str = "in",
    board: str = "32 B KR",
    lid_depth: float | None = None,
    lid_board: str | None = None,
    clearance: float | None = None,
    variant: str = "side_slotted",
    flute: str = "vertical",
    hand_slots: str | None = None,
    order: str | None = None,
    closure: str | None = None,
) -> tuple[BoxParams, BoxParams, dict[str, Any]]:
    """Build (body_params, lid_params, sizing_info) for a telescoping pair."""
    if variant not in VARIANTS:
        raise ValueError(f"variant must be one of {', '.join(VARIANTS)}")
    if units not in ("in", "mm"):
        raise ValueError("units must be 'in' or 'mm'")
    b_body = get_board(board)
    b_lid = get_board(lid_board or board)
    scale = 1 / MM_PER_INCH if units == "mm" else 1.0
    l_in, w_in, d_in = length * scale, width * scale, depth * scale
    lid_d_in = None if lid_depth is None else lid_depth * scale
    clr_in = DEFAULT_CLEARANCE_IN if clearance is None else clearance * scale
    lid_l_in, lid_w_in, lid_d_in_resolved = lid_dims_for_body(
        l_in,
        w_in,
        d_in,
        b_body,
        b_lid,
        lid_depth_in=lid_d_in,
        clearance_in=clr_in,
        variant=variant,
    )
    inv = MM_PER_INCH if units == "mm" else 1.0
    if variant == "side_slotted":
        from .styles.telescope import HAND_SLOT_HEIGHT, HAND_SLOT_LENGTH, HAND_SLOT_OFFSET  # noqa: PLC0415

        if order is not None or closure is not None:
            raise ValueError("order and closure only apply to variant 'hsc'")
        body_style, lid_style = "tel-body-side-sl", "tel-lid-side-sl"
        if hand_slots is None:
            fits_slots = (
                d_in + b_body.il > HAND_SLOT_OFFSET + HAND_SLOT_HEIGHT + 1e-6
                and w_in + 2 * b_body.cal > HAND_SLOT_LENGTH + 1e-6
            )
            slots_val = "standard" if fits_slots else "none"
        else:
            slots_val = hand_slots
        body_opts: dict[str, Any] = {"hand_slots": slots_val, "flute": flute}
        lid_opts: dict[str, Any] = {"flute": flute}
        body_out = (l_in + 2 * b_body.cal, w_in + 3 * b_body.cal, d_in + b_body.cal)
        lid_in = (lid_l_in + 2 * b_lid.cal, lid_w_in + 2 * b_lid.cal, lid_d_in_resolved + b_lid.il)
    else:
        if hand_slots is not None:
            raise ValueError("hand_slots only applies to variant 'side_slotted'")
        body_style, lid_style = "hsc-gl", "hsc-gl"
        common = {"flute": flute}
        if order is not None:
            common["order"] = order
        if closure is not None:
            common["closure"] = closure
        body_opts = {**common, "use": "tray"}
        lid_opts = {**common, "use": "lid"}
        body_out = (l_in + 2 * b_body.cal, w_in + 2 * b_body.cal, d_in + b_body.cal)
        lid_in = (lid_l_in, lid_w_in, lid_d_in_resolved)

    body = BoxParams(
        style=body_style,
        length=round(length, 6),
        width=round(width, 6),
        depth=round(depth, 6),
        units=units,  # type: ignore[arg-type]
        board=b_body.id,
        options=body_opts,
    )
    lid = BoxParams(
        style=lid_style,
        length=round(lid_l_in * inv, 6),
        width=round(lid_w_in * inv, 6),
        depth=round(lid_d_in_resolved * inv, 6),
        units=units,  # type: ignore[arg-type]
        board=b_lid.id,
        options=lid_opts,
    )
    sizing = {
        "variant": variant,
        "body_inside_in": f"{fmt_in(l_in)} x {fmt_in(w_in)} x {fmt_in(d_in)}",
        "body_outside_in": f"{fmt_in(body_out[0])} x {fmt_in(body_out[1])} x {fmt_in(body_out[2])}",
        "lid_inside_in": f"{fmt_in(lid_in[0])} x {fmt_in(lid_in[1])} x {fmt_in(lid_in[2])}",
        "clearance_in": fmt_in(clr_in),
        "full_telescope": lid_depth is None or abs(lid_d_in_resolved - d_in) <= 1e-6,
        "body_board": b_body.id,
        "lid_board": b_lid.id,
        "flute": flute,
        **({"hand_slots": body_opts["hand_slots"]} if variant == "side_slotted" else {}),
        "calibration": "formulas copied from R&L's standards (not yet verified by an ArtiosCAD rebuild); "
        "slip-fit clearance is provisional",
    }
    return body, lid, sizing


def add_telescope(
    d: DesignState | None,
    body: BoxParams,
    lid: BoxParams,
    label: str | None = None,
    gid: str | None = None,
) -> tuple[DesignState, str, str, str, str]:
    """Add a telescoping body + lid pair as two parts, a `telescoping` group and a fit link (lid -> body)."""
    if d is None:
        d = DesignState(uuid.uuid4().hex[:12], 1, (), next_part=1)
    gid = gid or _new_id("tel")
    if any(g.id == gid for g in d.groups):
        raise ValueError(f"group {gid} already exists")
    prefix = f"{label.strip()} " if isinstance(label, str) and label.strip() else ""
    taken: set[str] = set()
    body_name = _label(d, f"{prefix}body", taken)
    taken.add(body_name)
    lid_name = _label(d, f"{prefix}lid", taken)
    n = d.next_part
    body_id, lid_id = f"p{n}", f"p{n + 1}"
    parts = (*d.parts, Part(body_id, body_name, body, 1), Part(lid_id, lid_name, lid, 1))
    group = Group(gid, "telescoping", (Member(body_id, "base", 1), Member(lid_id, "lid", 1)))
    link_id = _new_id("fit")
    links = (*d.links, FitLink(link_id, lid_id, body_id))
    return (
        replace(d, parts=parts, groups=(*d.groups, group), links=links, next_part=n + 2),
        gid,
        body_id,
        lid_id,
        link_id,
    )
