"""Agent tools and UI helpers for multi-up sheet layouts (sheet_layout.py).

Follows the same candidate-card and revision-binding pattern as partition_tools.py:
- `layout_sheet` computes ranked N-up candidates and returns them as cards without
  mutating the design.
- The designer clicks a card (RPC `sheet_layout.choose`) or names a candidate id
  in chat so the model can commit it with `choose_sheet_layout`.
- Committed layouts live on the design through `DesignStore.mutate` and export as
  `<stem>-layout.cf2` / `<stem>-layout.dxf` alongside the unchanged single-up files.
"""

from __future__ import annotations

import uuid
from typing import Any

from . import designs, sheet_layout
from .checks import fmt_in
from .designstore import remove_sheet_layout, set_sheet_layout
from .layouts import names_candidate

NAMES = ("layout_sheet", "choose_sheet_layout", "remove_sheet_layout")

_LEN = {
    "type": ["number", "string"],
    "description": "A length in inches: a number or a fraction ('46', '58 1/2')",
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "layout_sheet",
        "description": (
            "Compute ranked multi-up die-board sheet layouts (step-and-repeat / nesting) for a part on a press "
            "or custom sheet {w, h}. Respects flute direction (never rotates 90 deg against the part's flute), "
            "optional 180 deg head-to-head / tail-to-tail nesting of alternate rows/columns, optional shared-cut "
            "(common-line) nesting with deduplicated knives, and trim/gripper/gutter margins (provisional defaults). "
            "Returns ranked candidates as cards (draws nothing yet): wait for the designer to click a card or "
            "name a candidate id (e.g. s1) before calling choose_sheet_layout."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "part": {
                    "type": ["string", "array"],
                    "items": {"type": "string"},
                    "description": "Part id/label (optional when the design has one part), a partition set id, "
                    "'all', or a list of compatible same-board part ids for a mixed-part sheet",
                },
                "press": {
                    "type": "string",
                    "description": "Press name from the shop machine table, e.g. 'Flatbed 60 x 46', "
                    "'Bausse 44 x 33', 'Pioneer 120 x 100', 'Jumbo 66 x 190', 'Jumbo 66 x 187', or 'slotter'",
                },
                "sheet": {
                    "type": "object",
                    "description": "Custom sheet size in inches: {w, h}",
                    "properties": {"w": _LEN, "h": _LEN},
                    "required": ["w", "h"],
                    "additionalProperties": False,
                },
                "max_ups": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": sheet_layout.MAX_UPS_LIMIT,
                    "default": sheet_layout.DEFAULT_MAX_UPS,
                    "description": (
                        f"Maximum ups per sheet (default {sheet_layout.DEFAULT_MAX_UPS}, "
                        f"max {sheet_layout.MAX_UPS_LIMIT})"
                    ),
                },
                "allow_rotation": {
                    "type": "boolean",
                    "description": "Allow 180 deg rotation of alternate rows/columns for nesting (default true; "
                    "never rotates 90 deg against the part's flute)",
                },
                "common_line": {
                    "type": "boolean",
                    "description": "Try shared-cut (common-line) placement where straight cut edges allow it "
                    "(default true; shared knives are deduplicated)",
                },
                "sheet_flute": {
                    "type": "string",
                    "enum": ["x", "y"],
                    "description": "Sheet flute axis: 'y' (default, along sheet height/feed) or 'x'",
                },
                "margins": {
                    "type": "object",
                    "description": "Optional provisional margin overrides in inches",
                    "properties": {
                        "gripper_in": _LEN,
                        "trim_in": _LEN,
                        "trim_top_in": _LEN,
                        "trim_left_in": _LEN,
                        "trim_right_in": _LEN,
                        "gutter_in": _LEN,
                    },
                    "additionalProperties": False,
                },
                "dry_run": {
                    "type": "boolean",
                    "description": "Compute and preview candidates without registering them for selection",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "choose_sheet_layout",
        "description": (
            "Commit a multi-up sheet layout candidate returned by layout_sheet onto the design. Only call after "
            "the designer has named that candidate id (e.g. s1) in a message: pass that message's id "
            "(each user message starts with [message m<n>]). The designer can also click a card directly."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "candidate_id": {"type": "string"},
                "message_id": {"type": "string", "description": "The designer's message that names the candidate"},
                "dry_run": {"type": "boolean"},
            },
            "required": ["candidate_id", "message_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "remove_sheet_layout",
        "description": "Remove a committed multi-up sheet layout from the design (by id, or the only layout).",
        "input_schema": {
            "type": "object",
            "properties": {
                "layout_id": {"type": "string", "description": "Layout id (optional when there is only one)"},
                "dry_run": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
    },
]

KEYS = {t["name"]: set(t["input_schema"]["properties"]) for t in TOOLS}

PROMPT = """

## Multi-up sheet layouts & spec sheets
- layout_sheet computes ranked multi-up die-board layouts for a part (or compatible same-board parts) \
on a press (Flatbed 60 x 46, Bausse 44 x 33, Pioneer 120 x 100, Jumbo 66 x 190, Jumbo 66 x 187, slotter) \
or custom sheet {w, h}. It respects flute direction (never rotating 90 deg against the part's flute), \
supports 180 deg alternating-row/column nesting and deduplicated common-line (shared-cut) knives, and checks \
overlaps, margins, press fit and minimum web. It returns candidates as cards and does not change the design: \
wait for the designer to click a card or name a candidate id (e.g. s1) in a message before calling \
choose_sheet_layout.
- After committing a sheet layout, read it back in plain words: ups per sheet (cols x rows), sheet size \
in fractions, press name, board yield %, flute direction, whether common-line shared cuts or 180 deg \
rotation are used, and that trim/gripper/gutter margins are provisional defaults.
- Committed sheet layouts export automatically as <stem>-layout.cf2 (and -layout.dxf if dxf is chosen) \
alongside the unchanged single-up files via export_files.
- Spec / approval sheets: pass "pdf" in export_files formats (e.g. ["cf2", "pdf"]) to write a dimensioned \
approval drawing (<stem>-spec.pdf) per part."""


def _bool(args: dict[str, Any], key: str, default: bool = False) -> bool:
    v = args.get(key, default)
    if not isinstance(v, bool):
        raise ValueError(f"{key} must be true or false")
    return v


def _margins_from_settings(cfg: Any, raw_override: dict[str, Any] | None = None) -> sheet_layout.LayoutMargins:
    trim = float(getattr(cfg, "layout_trim_in", sheet_layout.DEFAULT_TRIM_IN))
    base = sheet_layout.LayoutMargins(
        gripper_in=float(getattr(cfg, "layout_gripper_in", sheet_layout.DEFAULT_GRIPPER_IN)),
        trim_top_in=trim,
        trim_left_in=trim,
        trim_right_in=trim,
        gutter_in=float(getattr(cfg, "layout_gutter_in", sheet_layout.DEFAULT_GUTTER_IN)),
    )
    if not raw_override:
        return base
    if not isinstance(raw_override, dict):
        raise ValueError("margins must be an object")
    parsed = {k: designs.parse_length(v) for k, v in raw_override.items() if v is not None}
    return sheet_layout.LayoutMargins.from_dict(parsed, defaults=base)


def _resolve_parts(cur: Any, part_arg: Any) -> list[tuple[str, Any]]:
    """Resolve `part` argument to [(part_id, Part), ...]."""
    if part_arg is None:
        if len(cur.parts) == 1:
            return [(cur.parts[0].id, cur.parts[0])]
        listing = ", ".join(f"{p.id} ({p.label})" for p in cur.parts)
        raise ValueError(f"this design has {len(cur.parts)} parts; specify part (or 'all' for mixed sheet): {listing}")
    if isinstance(part_arg, str):
        if part_arg == "all":
            return [(p.id, p) for p in cur.parts]
        grp = next((g for g in cur.groups if g.id == part_arg), None)
        if grp is not None:
            ids = [m.ref for m in grp.members]
            return [(p.id, p) for p in cur.parts if p.id in ids]
        p = cur.part(part_arg)
        return [(p.id, p)]
    if isinstance(part_arg, list) and part_arg and all(isinstance(x, str) for x in part_arg):
        seen: set[str] = set()
        out = []
        for ref in part_arg:
            p = cur.part(ref)
            if p.id not in seen:
                seen.add(p.id)
                out.append((p.id, p))
        return out
    raise ValueError("part must be a part id/label, group id, 'all', or list of part ids")


def _parse_sheet(raw: Any) -> dict[str, float] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("sheet must be {w, h} in inches")
    if "w" not in raw and "width" not in raw:
        raise ValueError("sheet needs w (width in inches)")
    if "h" not in raw and "height" not in raw:
        raise ValueError("sheet needs h (height in inches)")
    w = designs.parse_length(raw.get("w", raw.get("width")))
    h = designs.parse_length(raw.get("h", raw.get("height")))
    return {"w": w, "h": h}


def _read_back(spec: dict[str, Any], shared_count: int = 0) -> str:
    sw, sh = spec["sheet_in"]["width"], spec["sheet_in"]["height"]
    press = spec.get("press") or "custom sheet"
    flute = "vertical (Y)" if spec.get("sheet_flute", "y") == "y" else "horizontal (X)"
    bits = [
        f"{spec['ups']}-up ({spec['cols']} x {spec['rows']}, {spec['mode']})",
        f"sheet {fmt_in(sw)} x {fmt_in(sh)} in ({press})",
        f"board yield {spec['yield_pct']:.1f}%",
        f"flutes {flute}",
    ]
    if shared_count:
        bits.append(f"{shared_count} shared-cut line(s) deduplicated")
    bits.append("margins are provisional defaults")
    return "; ".join(bits)


def dispatch(ag: Any, s: Any, name: str, args: dict[str, Any], call_id: str | None) -> dict[str, Any]:
    unknown = sorted(set(args) - KEYS[name])
    if unknown:
        raise ValueError(f"{name} has no argument(s) {', '.join(unknown)}")
    replay = ag.store.replay(s.id, ag._request_id(s, call_id) or "")
    if replay is not None:
        ag._advance(s, replay)
        return _committed_view(replay, replay.get("focus"))

    if name == "layout_sheet":
        return _layout_sheet(ag, s, args)
    if name == "choose_sheet_layout":
        return _choose(ag, s, args, call_id)
    if name == "remove_sheet_layout":
        return _remove(ag, s, args, call_id)
    raise ValueError(f"unknown sheet layout tool {name!r}")


def _layout_sheet(ag: Any, s: Any, args: dict[str, Any]) -> dict[str, Any]:
    cur = ag._read(s)
    ag._check_bound(s)
    resolved = _resolve_parts(cur, args.get("part"))
    parts_dielines = [(pid, ag.store.dieline(cur, pid)) for pid, _ in resolved]
    part_boards = [p.params.board for _, p in resolved]

    press = args.get("press")
    if press is not None and not isinstance(press, str):
        raise ValueError("press must be a string")
    sheet = _parse_sheet(args.get("sheet"))
    raw_max_ups = args.get("max_ups")
    max_ups = sheet_layout.DEFAULT_MAX_UPS if raw_max_ups is None else raw_max_ups
    allow_rotation = _bool(args, "allow_rotation", True)
    common_line = _bool(args, "common_line", True)
    sheet_flute = args.get("sheet_flute")
    margins = _margins_from_settings(ag.settings.settings, args.get("margins"))
    dry_run = _bool(args, "dry_run", False)

    found = sheet_layout.compute_candidates(
        parts_dielines,
        press=press,
        sheet=sheet,
        margins=margins,
        max_ups=max_ups,
        allow_rotation=allow_rotation,
        common_line=common_line,
        sheet_flute=sheet_flute,
    )
    if not found:
        raise ValueError(
            "no valid layout fits this sheet or press with the current margins; try a larger press/sheet or smaller margins"
        )
    if dry_run:
        offered = [{"id": f"dry_{i + 1}", **summary} for i, (_, summary) in enumerate(found)]
    else:
        offered = ag.sheet_layouts.offer(s.id, found, s.binding, part_boards, turn=s.number)

    top_built = found[0][0]
    png, view_info = sheet_layout.render_layout_png(top_built)
    out: dict[str, Any] = {
        "candidates": offered,
        "top_preview": view_info,
        "_image": png,
        "design_unchanged": True,
        "note": (
            "Dry run only (not registered)."
            if dry_run
            else "Nothing is committed yet. These layout cards are shown to the designer: wait for them to "
            "click one, or to name one (its id, e.g. s1) in a message before calling choose_sheet_layout. "
            "Trim, gripper and gutter margins are provisional defaults."
        ),
    }
    return out


def _choose(ag: Any, s: Any, args: dict[str, Any], call_id: str | None) -> dict[str, Any]:
    cid, mid = args.get("candidate_id"), args.get("message_id")
    if not isinstance(cid, str) or not isinstance(mid, str):
        raise ValueError("candidate_id and message_id must be strings")
    session = ag.sessions.get(s.id)
    said = session.user_messages.get(mid) if session is not None else None
    if said is None:
        raise ValueError(
            f"there's no designer message {mid!r} in this chat; choose_sheet_layout needs the id of the "
            "designer's message that names the candidate"
        )
    ag._check_bound(s)
    cand = ag.sheet_layouts.get(s.id, cid, s.binding)
    if int(mid.lstrip("m") or 0) <= cand.turn or not names_candidate(said, cid):
        raise ValueError(
            f"the designer hasn't named {cid} in message {mid}. Wait until they name it (or click its card); "
            "don't choose for them"
        )
    lid = f"sl_{uuid.uuid4().hex[:6]}"
    spec = {**cand.spec, "id": lid, "chosen": {"candidate": cid, "via": "chat", "message_id": mid}}
    dry = _bool(args, "dry_run", False)
    payload = ag._mutate(s, lambda d: set_sheet_layout(d, spec), call_id, dry, lid)
    return _committed_view(payload, lid)


def _remove(ag: Any, s: Any, args: dict[str, Any], call_id: str | None) -> dict[str, Any]:
    cur = ag._read(s)
    ag._check_bound(s)
    lid = args.get("layout_id")
    if lid is not None and not isinstance(lid, str):
        raise ValueError("layout_id must be a string")
    if lid is None:
        if len(cur.sheet_layouts) == 1:
            lid = cur.sheet_layouts[0]["id"]
        elif not cur.sheet_layouts:
            raise ValueError("this design has no committed sheet layout")
        else:
            raise ValueError(
                f"this design has {len(cur.sheet_layouts)} layouts; specify layout_id: "
                + ", ".join(x["id"] for x in cur.sheet_layouts)
            )
    dry = _bool(args, "dry_run", False)
    payload = ag._mutate(s, lambda d: remove_sheet_layout(d, lid), call_id, dry, None)
    return {
        "design_id": payload["design_id"],
        "revision": payload["revision"],
        "removed": lid,
        "sheet_layouts": [
            {"id": x["id"], "ups": x["ups"], "yield_pct": x["yield_pct"]} for x in payload.get("sheet_layouts", [])
        ],
        **({"dry_run": "nothing was changed"} if payload.get("dry_run") else {}),
    }


def choose_from_card(ag: Any, session_id: str, cid: str) -> dict[str, Any]:
    """The designer clicked a sheet-layout candidate card: commit it as the designer's own change."""
    cur = ag.store.current(session_id)
    binding = (cur.id, cur.revision) if cur else None
    cand = ag.sheet_layouts.get(session_id, cid, binding)
    lid = f"sl_{uuid.uuid4().hex[:6]}"
    spec = {**cand.spec, "id": lid, "chosen": {"candidate": cid, "via": "card"}}
    payload = ag.store.mutate(
        session_id,
        lambda d: set_sheet_layout(d, spec),
        expected=binding,
        focus=lid,
        origin="form",
    )
    ag.note_choice(
        session_id,
        f"[The designer chose sheet layout {cid} ({spec['ups']}-up, {spec['yield_pct']:.1f}% yield) by clicking its card; it is now layout {lid}.]",
    )
    return payload


def compute_for_ui(ag: Any, session_id: str, params: dict[str, Any]) -> dict[str, Any]:
    """Direct UI invocation from the Layout view (works without chat/AI)."""
    cur = ag.store.current(session_id)
    if cur is None:
        raise ValueError("no design yet")
    binding = (cur.id, cur.revision)
    resolved = _resolve_parts(cur, params.get("part"))
    parts_dielines = [(pid, ag.store.dieline(cur, pid)) for pid, _ in resolved]
    part_boards = [p.params.board for _, p in resolved]
    press = params.get("press")
    sheet = _parse_sheet(params.get("sheet"))
    raw_max_ups = params.get("max_ups")
    max_ups = sheet_layout.DEFAULT_MAX_UPS if raw_max_ups is None else raw_max_ups
    allow_rotation = _bool(params, "allow_rotation", True)
    common_line = _bool(params, "common_line", True)
    sheet_flute = params.get("sheet_flute")
    margins = _margins_from_settings(ag.settings.settings, params.get("margins"))

    found = sheet_layout.compute_candidates(
        parts_dielines,
        press=press,
        sheet=sheet,
        margins=margins,
        max_ups=max_ups,
        allow_rotation=allow_rotation,
        common_line=common_line,
        sheet_flute=sheet_flute,
    )
    if not found:
        raise ValueError("no valid layout fits this press or sheet with the current margins")
    offered = ag.sheet_layouts.offer(session_id, found, binding, part_boards, turn=0)
    return {"candidates": offered}


def remove_from_ui(ag: Any, session_id: str, layout_id: str) -> dict[str, Any]:
    cur = ag.store.current(session_id)
    if cur is None:
        raise ValueError("no design yet")
    binding = (cur.id, cur.revision)
    payload = ag.store.mutate(
        session_id,
        lambda d: remove_sheet_layout(d, layout_id),
        expected=binding,
        origin="form",
    )
    ag.note_choice(session_id, f"[The designer removed sheet layout {layout_id} in the preview pane.]")
    return payload


def _committed_view(payload: dict[str, Any], focus_id: str | None) -> dict[str, Any]:
    layouts = payload.get("sheet_layouts") or []
    chosen = next((x for x in layouts if x["id"] == focus_id), layouts[-1] if layouts else None)
    out: dict[str, Any] = {
        "design_id": payload["design_id"],
        "revision": payload["revision"],
        "design_overall": payload["overall"],
    }
    if payload.get("dry_run"):
        out["dry_run"] = "nothing was changed"
    if chosen is not None:
        out["layout"] = {k: v for k, v in chosen.items() if k not in ("cf2", "shared_cuts")}
        out["read_back"] = _read_back(chosen, int(chosen.get("shared_cut_count", 0)))
        # Render image from current parts via rebuild.
        parts = {p["part_id"]: designs.build(designs.parse_params(p["params"])) for p in payload["parts"]}
        built = sheet_layout.rebuild_layout(chosen, parts)
        png, info = sheet_layout.render_layout_png(built)
        out["view"], out["_image"] = info, png
    return out
