"""The agent's override tool, `set_overrides` (docs/DESIGN-SYSTEM.md, "Agent tools" and
"Changes to a standard").

- `set_overrides(part?, items?, remove?, dry_run?)`: batch upsert by id like
  set_features, through the same mutation and revision pipeline. An override
  that can't be applied, or that conflicts with another, refuses the call and
  the previous revision stays.
- `create_box` and `update_part` take `overrides` too (agent.py), so a box and
  its changes can be made, or resized, in one call.
"""

from __future__ import annotations

from typing import Any

from .designstore import refuse_stale_overrides, set_overrides
from .overrides import KINDS, MAX_OVERRIDES, MODES, PROFILES

DIST = {
    "type": ["number", "string"],
    "description": "A length in the part's units: a number, a fraction ('2 3/4') or an expression ('D/2', 'W/2 - 1')",
}

ITEM = {
    "type": "object",
    "description": (
        "One change to the standard, on ONE named face (never a line). id: leave out for a new one; give it to "
        "change that override (fields left out keep their values). kind and its fields: "
        "flap_depth {face (a flap, e.g. top_flap_P2), depth (hinge to tip)}; "
        "flap_profile {face (a flap), profile rounded (radius of the two tip corners) | tapered (angle_deg: both "
        "sides lean in from the hinge to the tip)}; "
        "remove_flap {face (a flap)}: its hinge becomes a cut; "
        "cut_down {face (a body panel P1-P4), exactly one of cut_by | remaining_height (the panel's height from its "
        "bottom score after the cut), mode straight (default: lowers the whole top, removes the panel's top flap, "
        "and the exposed bits of the neighbouring side scores become cuts; cutting down P4 trims the glue lug) | "
        "u_cut (a display cut-out: keeps shoulders at full height on both sides and the side scores; shoulder "
        "width, corner_radius default 1/4)}."
    ),
    "properties": {
        "id": {"type": "string"},
        "kind": {"type": "string", "enum": list(KINDS)},
        "face": {"type": "string", "description": "One face id from list_faces (P2, top_flap_P1, ...)"},
        "label": {"type": "string"},
        "depth": DIST,
        "profile": {"type": "string", "enum": list(PROFILES)},
        "radius": DIST,
        "angle_deg": {"type": "number", "description": "Tapered profile: how far each side leans in (0-45)"},
        "cut_by": DIST,
        "remaining_height": DIST,
        "mode": {"type": "string", "enum": list(MODES)},
        "shoulder": DIST,
        "corner_radius": DIST,
    },
    "required": [],
    "additionalProperties": False,
}
LIST = {"type": "array", "items": ITEM, "maxItems": MAX_OVERRIDES}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "set_overrides",
        "description": (
            "Change a standard box part's structure, face by face: a flap's depth or tip profile, remove a flap, or "
            "cut a body panel down (straight or a display U-cut). Batch upsert by id like set_features. Overrides "
            "name faces, never lines; the engine redraws the outline, scores and slots. Conflicting overrides "
            "(two of one kind on a face, anything on a removed flap) are refused naming the first. Features and "
            "artwork that measured from an edge the change removes or alters become stale (ghosted, export "
            "blocked) until placed again. Returns the overrides, the features, the checks and a picture."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "part": {"type": "string", "description": "Part id (p1, p2, ...) or label"},
                "items": LIST,
                "remove": {"type": "array", "items": {"type": "string"}, "description": "Override ids to remove"},
                "dry_run": {"type": "boolean", "description": "Apply and check without changing the design"},
            },
            "additionalProperties": False,
        },
    }
]
NAMES = {t["name"] for t in TOOLS}
KEYS = {"set_overrides": {"part", "items", "remove", "dry_run"}}

PROMPT = """

## Changes to a standard (overrides)
set_overrides (or overrides on create_box / update_part) changes a standard \
box's own structure, one named face at a time: flap_depth, flap_profile \
(rounded tip corners or tapered sides), remove_flap, and cut_down (straight, \
or u_cut for a display opening with shoulders). They work on the slotted \
styles: reg-glio-nx, reg-gli-ext, hsc-gl, tube-glued (no flaps, so only \
cut_down), reg-taped, rsc-gs-nx and reg-gli-ext-2pc. Telescope trays and lids \
and panel-builder parts don't take overrides (change a builder part's \
structure with build_part instead).
- Name faces from list_faces, never lines or coordinates. "Cut the front down \
3 inches" needs the face: ask which panel is the front if the user didn't say. \
remaining_height is the panel's height from its bottom score after the cut.
- flap_depth and flap_profile combine on one flap. Anything else on the same \
face conflicts (cut_down removes its panel's top flap) and is refused, naming \
the override it conflicts with: change or remove that one instead.
- Cutting down the panel the glue lug hangs on (P4; P2 on reg-gli-ext-2pc) trims the glue lug (on reg-gli-ext it also drops the upper \
lug extension); cutting P1 down, or removing P1's top flap on reg-gli-ext, \
leaves the lug with nothing to land on, which the checks warn about.
- Features and artwork measured from an edge an override removed or changed \
(a cut-down panel's top score, the neighbouring scores it exposes, a tapered \
flap's sides) become stale: ghosted in the preview, export blocked, never \
dropped. Tell the user which, and place them again (set_features with the \
same id rebinds) or remove them, as the user wants.
- Checks may say not_applicable (flap closure after a flap is removed) or \
unavailable (the data isn't there); neither is a pass.
- Every override is uncalibrated: the part is "modified from" its standard.
- Read-back after any override change: each override in plain words (face, \
what changed, the amount and what it's measured from), what it removed (flaps, \
the lug extension), the flap and glue-lug warnings, and every feature that \
became stale. Mention overrides by id (o1, o2)."""


def _lists(args: dict[str, Any]) -> tuple[list[Any] | None, list[Any] | None]:
    items, remove = args.get("items"), args.get("remove")
    if items is not None and not isinstance(items, list):
        raise ValueError("items must be a list of overrides")
    if remove is not None and (not isinstance(remove, list) or not all(isinstance(r, str) for r in remove)):
        raise ValueError("remove must be a list of override ids")
    if not items and not remove:
        raise ValueError("set_overrides needs items to add or change, or ids to remove")
    return items, remove


def override_args(v: Any, what: str) -> tuple[list[Any] | None, list[Any] | None]:
    """(items, remove) from create_box's or update_part's overrides argument."""
    if v is None:
        return None, None
    if isinstance(v, list):
        return v, None
    if not isinstance(v, dict) or set(v) - {"items", "remove"}:
        raise ValueError(f"{what} must be a list of overrides or {{items, remove}}")
    items, remove = v.get("items"), v.get("remove")
    if items is not None and not isinstance(items, list):
        raise ValueError(f"{what}.items must be a list of overrides")
    if remove is not None and (not isinstance(remove, list) or not all(isinstance(r, str) for r in remove)):
        raise ValueError(f"{what}.remove must be a list of override ids")
    return items, remove


def dispatch(ag: Any, s: Any, name: str, args: dict[str, Any], call_id: str | None) -> dict[str, Any]:
    unknown = sorted(set(args) - KEYS[name])
    if unknown:
        raise ValueError(f"{name} has no argument(s) {', '.join(unknown)}")
    replay = ag.store.replay(s.id, ag._request_id(s, call_id) or "")
    if replay is not None:
        ag._advance(s, replay)
        return ag._design_view(replay, replay.get("focus"))
    ag._check_bound(s)
    cur = ag._read(s)
    part = cur.part(args.get("part") if isinstance(args.get("part"), str) else None)
    items, remove = _lists(args)
    dry = args.get("dry_run", False)
    if not isinstance(dry, bool):
        raise ValueError("dry_run must be true or false")
    _, _, touched = set_overrides(cur, part.id, items, remove)  # validates before anything runs
    accept = (lambda p: refuse_stale_overrides(p, part.id, touched)) if touched else None  # noqa: E731
    payload = ag._mutate(s, lambda d: set_overrides(d, part.id, items, remove)[0], call_id, dry, part.id, accept)
    return ag._design_view(payload, part.id)
