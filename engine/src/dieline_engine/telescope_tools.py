"""The chat's telescope-pair convenience tool. Kept out of agent.py so the agent
loop stays generic; agent.py lists this tool and sends calls here.

Parameter-only: the model gives the body's inside dimensions, optional lid depth,
board(s) and slip-fit clearance; the engine sizes the lid from the body's outside
envelope, creates both parts in a `telescoping` group, links lid -> body for fit
checks, and returns a combined picture of both blanks.
"""

from __future__ import annotations

import io
import uuid
from typing import Any

from PIL import Image

from . import designs, render, telescope
from .designs import parse_length

NAMES = ("create_telescope",)

_LEN = {
    "type": ["number", "string"],
    "description": "A length in the units given: a number or fraction string like '14 1/8'",
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "create_telescope",
        "description": (
            "Make a matched telescoping body + lid pair as a two-part design in one call: sizes the lid from "
            "the body's assembled outside envelope plus clearance (inside lid = outside body + clearance), groups "
            "both parts in a telescoping group, and adds a fit link (lid contains body) so fit checks run on every "
            "revision. Default variant 'side_slotted' uses R&L's Tel_Body_Side_Sl and Tel_Lid_Side_SL standards "
            "(design-style trays); variant 'hsc' uses an HSC_GL tray and HSC_GL lid. Omit lid_depth for a full "
            "telescope (lid depth = body depth), or set lid_depth (e.g. '2' or '3') for a partial-telescope lid."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "length": {**_LEN, "description": "Body inside length (L >= W)"},
                "width": {**_LEN, "description": "Body inside width"},
                "depth": {**_LEN, "description": "Body inside depth"},
                "units": {"type": "string", "enum": ["in", "mm"], "description": "Units of the dimensions"},
                "board": {"type": "string", "description": "ArtiosCAD board code for the body (e.g. '32 C KR')"},
                "lid_depth": {
                    **_LEN,
                    "description": "Lid inside depth (omit for full telescope = body depth; smaller for partial lid)",
                },
                "lid_board": {"type": "string", "description": "Board code for the lid (default: same as board)"},
                "clearance": {
                    **_LEN,
                    "description": "Slip-fit clearance per plan axis between body outside and lid inside "
                    "(default 1/8 in; 0 gives zero nominal clearance line-to-line)",
                },
                "variant": {
                    "type": "string",
                    "enum": list(telescope.VARIANTS),
                    "description": "side_slotted (default: Tel_Body_Side_Sl + Tel_Lid_Side_SL) or hsc "
                    "(HSC_GL tray + HSC_GL lid)",
                },
                "flute": {
                    "type": "string",
                    "enum": ["vertical", "horizontal"],
                    "description": "Flute direction on the assembled box (default vertical)",
                },
                "hand_slots": {
                    "type": "string",
                    "enum": ["standard", "none"],
                    "description": 'side_slotted variant only: include Tel_Body_Side_Sl\'s two 3 1/2" x 1 1/4" '
                    "obround end-wall hand slots (default 'standard' when the body end walls fit, else 'none')",
                },
                "order": {
                    "type": "string",
                    "enum": ["eses", "sese"],
                    "description": "HSC variant only: panel arrangement",
                },
                "closure": {
                    "type": "string",
                    "enum": ["inside", "outside"],
                    "description": "HSC variant only: glued joint side",
                },
                "action": {
                    "type": "string",
                    "enum": ["replace_design", "add"],
                    "description": "replace_design (default) or add to the current design",
                },
                "label": {"type": "string", "description": "Optional prefix for the two part labels (e.g. 'tray')"},
                "dry_run": {"type": "boolean", "description": "Build and check without changing the design"},
            },
            "required": ["length", "width", "depth", "units", "board"],
            "additionalProperties": False,
        },
    }
]

KEYS = {t["name"]: set(t["input_schema"]["properties"]) for t in TOOLS}

PROMPT = """

## Telescope pairs
Use create_telescope when the user asks for a telescoping box (lid and base / \
cover and tray). It defaults to R&L's side-slotted design-style pair \
(tel-body-side-sl + tel-lid-side-sl), or variant 'hsc' for an HSC lid over an \
HSC tray. Give the BODY's inside L x W x D; omit lid_depth for a full \
telescope, or pass lid_depth (e.g. 2" or 3") for a partial lid. The engine \
sizes the lid from the body's outside envelope plus clearance (default 1/8 in; \
pass 0 for zero nominal clearance), creates a telescoping group and \
fit link, and runs the fit check automatically. After creating a telescope \
pair, read back the body inside/outside, lid inside/depth, clearance, both \
blank sizes, any fit warnings, and that the standards are not yet calibrated \
against an ArtiosCAD rebuild."""


def _stack_pngs(pngs: list[bytes]) -> bytes:
    """Stack rendered part PNGs vertically into one image so the model and UI see both blanks."""
    imgs = [Image.open(io.BytesIO(raw)).convert("RGB") for raw in pngs]
    gap = 12
    w = max(im.width for im in imgs)
    h = sum(im.height for im in imgs) + gap * (len(imgs) - 1)
    canvas = Image.new("RGB", (w, h), (255, 255, 255))
    y = 0
    for im in imgs:
        canvas.paste(im, ((w - im.width) // 2, y))
        y += im.height + gap
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()


def _bool(args: dict[str, Any], key: str) -> bool:
    v = args.get(key, False)
    if not isinstance(v, bool):
        raise ValueError(f"{key} must be true or false")
    return v


def _opt_str(args: dict[str, Any], key: str) -> str | None:
    v = args.get(key)
    if v is not None and not isinstance(v, str):
        raise ValueError(f"{key} must be a string")
    return v


def dispatch(ag: Any, s: Any, name: str, args: dict[str, Any], call_id: str | None) -> dict[str, Any]:
    unknown = sorted(set(args) - KEYS[name])
    if unknown:
        raise ValueError(f"{name} has no argument(s) {', '.join(unknown)}")
    replay = ag.store.replay(s.id, ag._request_id(s, call_id) or "")
    if replay is not None:
        ag._advance(s, replay)
        return view(replay, replay.get("focus"))
    action = args.get("action", "replace_design")
    if action not in ("replace_design", "add"):
        raise ValueError("action must be replace_design or add")
    if action == "add":
        ag._check_bound(s)
    dry = _bool(args, "dry_run")
    label = _opt_str(args, "label")
    length = parse_length(args.get("length"))
    width = parse_length(args.get("width"))
    depth = parse_length(args.get("depth"))
    lid_depth = parse_length(args["lid_depth"]) if args.get("lid_depth") is not None else None
    clearance = parse_length(args["clearance"]) if args.get("clearance") is not None else None
    units = args.get("units", "in")
    board = args.get("board")
    if not isinstance(board, str):
        raise ValueError("board must be an ArtiosCAD board code")
    body, lid, sizing = telescope.pair_params(
        length=length,
        width=width,
        depth=depth,
        units=units,
        board=board,
        lid_depth=lid_depth,
        lid_board=_opt_str(args, "lid_board"),
        clearance=clearance,
        variant=args.get("variant", "side_slotted"),
        flute=args.get("flute", "vertical"),
        hand_slots=_opt_str(args, "hand_slots"),
        order=_opt_str(args, "order"),
        closure=_opt_str(args, "closure"),
    )
    gid = f"tel_{uuid.uuid4().hex[:6]}"

    def change(cur: Any) -> Any:
        base = cur if action == "add" else None
        return telescope.add_telescope(base, body, lid, label=label, gid=gid)[0]

    payload = ag._mutate(s, change, call_id, dry, gid)
    return view(payload, gid, sizing)


def view(payload: dict[str, Any], focus: str | None, sizing: dict[str, Any] | None = None) -> dict[str, Any]:
    parts = payload["parts"]
    group = next((g for g in payload["groups"] if g["id"] == focus), None)
    if group is None:
        group = next((g for g in reversed(payload["groups"]) if g["kind"] == "telescoping"), None)
    out: dict[str, Any] = {
        "design_id": payload["design_id"],
        "revision": payload["revision"],
        "parts": [
            {
                "part": p["part_id"],
                "label": p["label"],
                "quantity": p["quantity"],
                "name": p["name"],
                "overall": p["overall"],
            }
            for p in parts
        ],
        "groups": payload["groups"],
        "links": payload["links"],
        "design_overall": payload["overall"],
    }
    if payload.get("design_checks"):
        out["design_checks"] = payload["design_checks"]
    if payload.get("dry_run"):
        out["dry_run"] = "nothing was changed"
    if sizing is not None:
        out["read_back"] = sizing
    if group is not None:
        out["group"] = group["id"]
        ids = [m["ref"] for m in group["members"]]
        members = [p for p in parts if p["part_id"] in ids]
        out["pair"] = [
            {
                "part": p["part_id"],
                "label": p["label"],
                "role": next((m["role"] for m in group["members"] if m["ref"] == p["part_id"]), ""),
                **designs.agent_view(p),
            }
            for p in members
        ]
        pngs = []
        views = []
        for p in members:
            title = f"{p['label']} ({p['part_id']}) x{p['quantity']}: {p['name']}"
            png, info = render.render_png(designs.build(designs.parse_params(p["params"])), title=title)
            pngs.append(png)
            views.append({"part": p["part_id"], **info})
        if pngs:
            out["views"] = views
            out["_image"] = _stack_pngs(pngs) if len(pngs) > 1 else pngs[0]
    return out
