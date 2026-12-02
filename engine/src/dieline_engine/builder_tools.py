"""The chat's panel-builder tool, `build_part` (docs/DESIGN-SYSTEM.md, "Agent tools" and
"Panel builder"). Kept out of agent.py so the agent loop stays generic.

Parameter-only: the model sends a structure (panels, the edges they hang from, spans,
depths, folds, profiles, corners) or a preset and its inputs; the engine does the
allowances, the drawing, the fold model and the checks. Every call goes through the
agent's turn binding, retry ids and dry_run, like create_box.
"""

from __future__ import annotations

from typing import Any

from .builder import BuilderParams, BuilderRefused
from .builder.presets import PRESETS
from .designstore import add_part, new_design, refuse_stale, update_part, with_features

NAMES = ("build_part",)

_LEN = {"type": ["number", "string"]}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "build_part",
        "description": (
            "The panel builder, for one-off parts and shop presets no slotted style covers: pads, layer pads and "
            "slip sheets, wraps and folders, die-cut trays with rollovers, dust flaps, lock tabs and tucks, "
            "four-corner glued trays (4cnr_gl), file boxes (file_box_1), divided quadlock cartons (quadlock), "
            "tuck cartons (tuck_123), and wing-lock mailers/meat boxes (brake_shoe_wing_locks, "
            "brake_shoe_tuck_top, meatbox_wl_df_1sl). Send a structure (a root panel and panels attached to its "
            "edges with depths, folds, seams, locks and corners), or a preset and its inputs (list_options lists "
            "presets, kinds, corners and limits). The engine turns requested sizes into score-to-score sizes with "
            "the board's allowances, draws the blank, places every lock slot or slit from the mate face (never "
            "from coordinates), folds it in 3D to measure and check sizes, seams and locks, and checks it. Never "
            "put coordinates in a structure. Returns the part's read-back (panels and folds in order, measured "
            "inside, assembly result, glue seams and locks), its checks and a picture."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "structure": {
                    "type": "object",
                    "description": (
                        "{units: in|mm, flute: x|y (the flat blank's flute axis; required), dims: {L, W, D}, "
                        "params: {name: length}, root: {name, w (box left-right), h (box front-back), dims: "
                        "inside|outside|score (required: what the numbers measure)}, attach: [{to, edge (root: "
                        "front|back|left|right; a panel: free|left|right as seen from outside with its free edge "
                        "up), name, kind (panel | rollover | dust_flap | lock_tab | tuck_flap | glue_flap | "
                        "wing_lock), span (full | {centred: length} | {from: end, offset, length}), depth, fold "
                        "(crease|reverse_crease), angle (0-90, default 90), dims (to override the root's), profile "
                        "(square | {tapered: deg or [left, right]} | {rounded: radius}); rollover (on a wall's free "
                        "edge): depth (optional; rests on the base), traps [dust flaps], bridge; dust_flap (a wall's "
                        "left|right edge): length, taper (10), inset (IL), setback; lock_tab (a free edge): tabs "
                        "({pair: {inset, length}} | {centred: length} | [{from, offset, length}]), mates {face, "
                        "near}, depth (CAL+IL), shoulder (45); tuck_flap (a free edge): depth, catch "
                        "(friction|lock|slit), shoulder, radius, mates (slit); glue_flap: width, taper (default "
                        "'1/4in'), mate, seam (inside|outside), hinge_rule (crease|perf), diagonal_crease "
                        "(none|crease|cut_crease); wing_lock: small_radius (default '1/2in'), setback (default "
                        "'CAL + IL'), catch_end (hinge|free), mates {face, inner_face?, mode: cavity|slit, "
                        "clearance?}}], chains: [{to, edge, panels: [{name, depth}, ...]}] (a wrap: each panel on "
                        "the previous one's free edge), corners: [{between: [a, b], type: slot|relief|mitre|none, "
                        "width, shape: radius|V, size}], sequence: [folding order]}. Lengths may be expressions of "
                        "L, W, D, params and CAL, IL, OG. A part with lock_tab or wing_lock requires sequence; "
                        "naming a rollover in it folds its bridge then its inner wall."
                    ),
                },
                "preset": {"type": "string", "enum": list(PRESETS), "description": "A preset instead of a structure"},
                "preset_params": {
                    "type": "object",
                    "description": "The preset's inputs, e.g. {L, W, D} (see list_options builder.presets)",
                },
                "units": {"type": "string", "enum": ["in", "mm"]},
                "board": {"type": "string", "description": "ArtiosCAD board code (default 32 B KR)"},
                "action": {
                    "type": "string",
                    "enum": ["replace_design", "add", "replace_part"],
                    "description": "replace_design (default): the part becomes the whole design. add: another part. "
                    "replace_part: rebuild the part named by part, keeping its id, label, quantity, groups, links, "
                    "features and artwork (which are placed again; one that no longer fits goes stale)",
                },
                "part": {"type": "string", "description": "The part to replace (action replace_part): id or label"},
                "label": {"type": "string", "description": "A short name for the part, e.g. 'wrap' or 'pad'"},
                "quantity": {"type": "integer", "minimum": 1},
                "features": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Features to add with it (as set_features items), e.g. holes in a pad",
                },
                "dry_run": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
    }
]

KEYS = {t["name"]: set(t["input_schema"]["properties"]) for t in TOOLS}

PROMPT = """

## Panel builder (build_part)
For parts no slotted style covers, build them from panels with build_part. \
Prefer a preset when one fits (list_options shows builder.presets):
- "pad", "layer pad", "slip sheet" -> pad or layer_pad
- "5-panel wrap", "five-panel wrap", "folder" -> For a five-panel wrap use 5pw, \
the shop's standard, unless the user asks for the generic rules (five_panel_wrap) \
or a construction 5pw doesn't cover
- "rollover tray", "DC tray" -> dc_tray_2_rollovers (rollovers: end or side) or \
dc_tray_4_rollovers (all four walls rolled)
- "can style tray", "corner-lock tray" -> can_style_tray
- "COW", "cover" -> cow
- "4-corner tray", "four-corner glued tray" -> 4cnr_gl (R&L 4CNR-GL, side or end slots)
- "file box", "banker's box" -> file_box_1 (R&L File_Box_1; add the 3 5/8 x 1 3/8 handholes with set_features)
- "quadlock", "divided carton", "one-piece box with divider" -> quadlock (R&L QUADLOCK, length or width division)
- "tuck carton", "1-2-3 bottom", "folding carton" -> tuck_123 (R&L TUCK_123)
- "brake shoe mailer", "wing-lock mailer" -> brake_shoe_wing_locks (R&L Brake_Shoe_Wing_Locks)
- "brake shoe tuck top" -> brake_shoe_tuck_top (R&L Brake_Shoe_Tuck_Top)
- "meat box" -> meatbox_wl_df_1sl (R&L MEATBOX_WL_DF_1SL)

Supported kinds: panel, rollover, dust_flap, lock_tab, tuck_flap, glue_flap \
(width, taper, mate, seam: inside|outside; adds a glue seam to the constraint \
graph, checks landing in 3D, and puts a glue_landing keep-out on mate), and \
wing_lock (circular cam arc + Wing Lock Small Radius default 1/2 in; requires \
sequence; mates: {face, inner_face?, mode: cavity|slit, clearance?} — the engine \
places every slot and slit from the mate, never from coordinates).

Otherwise send a structure: a root panel (the base, measured with the box's \
sides: w left-right, h front-back) and panels attached to named edges with a \
depth, fold and angle. Say whether the numbers are inside, outside or score \
sizes (root.dims, overridable per panel); the engine adds the allowances once, \
so never deduct board thickness yourself. You never give coordinates: spans are \
full, centred or measured from a named end of the edge. An attached panel's left \
and right are as seen from outside with its free edge up, so a panel on the \
base's back edge has its left on the box's right; list_faces and the read-back \
say which box side each edge is on. Neighbouring flaps across a hinge get a 3/8 \
slot unless corners says otherwise. A refusal names what to change and what is \
supported. After any builder change, read it back in plain words before moving \
on: the panels and folds in order, the inside dimensions the fold model \
measured, the assembly result, every glue seam (mate, inside/outside, \
pass/warn), every lock result (slot, slit, cavity or tuck), and that the \
allowances are provisional / not calibrated (the tool result's read_back has \
these). A builder part takes features and artwork like a standard (set_features, \
set_artwork, list_faces); their distances may use the structure's L, W, D and \
params. To change it, call build_part again with action replace_part; \
update_part can only relabel it or change its quantity.

### Trays, mailers & glued cartons
- A shop preset first: dc_tray_2_rollovers (rollovers: end or side), \
dc_tray_4_rollovers, can_style_tray, cow, 4cnr_gl (slots: side or end), \
file_box_1, quadlock (division: length or width), tuck_123, \
brake_shoe_wing_locks, brake_shoe_tuck_top, meatbox_wl_df_1sl. Their inputs are \
inside L x W x D (L >= W) plus the standard's options; ask when the user hasn't \
said end or side rollovers/slots. A preset draws the standard's own formulas, \
flagged not calibrated.
- A custom structure only when no standard fits (a rollover on one wall, odd \
spans, a custom glued sleeve or wing-lock mailer). Walls on the base; a rollover \
on a wall's free edge (it makes <name>_bridge and the inner wall <name>, which \
rests on the base); dust_flap on a wall's left or right edge (one wall owns each \
corner; its mating wall laps the corner); list every dust flap folding inside a \
rollover in its traps; lock_tab on the inner wall's free edge with mates {face: \
base, near: <the wall's edge>}; tuck_flap on a lid's free edge; glue_flap with \
mate and seam (inside|outside); wing_lock with mates {face, inner_face?, mode: \
cavity|slit}. Give a sequence whenever using lock_tab or wing_lock: walls with \
dust flaps first, then their flaps, then the rolled walls, rollovers and locks. \
The engine makes every slot and slit; never give slot positions.
- Read a tray or mailer back in this order: the panels and folds in sequence, \
the inside dimensions the fold model measured (and, for a preset, how its \
formulas measure against the inside L x W x D), each glue seam, each lock (its \
slot, slit or cavity, where, and whether it seats, needs board flex or was \
checked in its final pose only), the assembly result, and that the allowances \
are provisional. A rollover lock that "needs board flex" is normal: say it, \
don't hide it.
- Examples:
  - Shop tray: build_part {preset: "dc_tray_2_rollovers", preset_params: {L: 12, W: 8, D: 3, rollovers: "end"}, board: "32 B KR"}.
  - Shop mailer: build_part {preset: "brake_shoe_wing_locks", preset_params: {L: 10, W: 6, D: 3}, board: "32 B KR"}.
  - Meat box: build_part {preset: "meatbox_wl_df_1sl", preset_params: {L: 5.5, W: 5.75, D: 2.5}, board: "32 B KR"}.
  - 4-corner glued tray: build_part {preset: "4cnr_gl", preset_params: {L: 20, W: 10, D: 2.5, slots: "side"}}.
  - Custom tray rolled at the back: root {name: base, w: L, h: W, dims: inside}; attach wall_left, wall_right, wall_back (depth D); {to: wall_back, edge: free, name: roll_back, kind: rollover, traps: [dust_left_back, dust_right_back]}; {to: wall_left, edge: left, name: dust_left_back, kind: dust_flap, length: "W/2 - 1/4"} and the right one on wall_right's right edge; {to: roll_back, edge: free, name: locks_back, kind: lock_tab, tabs: {pair: {inset: 1, length: 2}}, mates: {face: base, near: back}}; sequence [wall_left, dust_left_back, wall_right, dust_right_back, wall_back, roll_back, locks_back].
  - Custom glued sleeve: attach {to: "P4", edge: "free", name: "glue", kind: "glue_flap", width: "1.25in", mate: "P1", seam: "inside"}.
  - Custom slit wing lock: attach {to: "lid_front", edge: "left", name: "wing_r", kind: "wing_lock", small_radius: "0.5in", mates: {face: "wall_right", mode: "slit"}} with an explicit sequence."""


def _str(args: dict[str, Any], key: str) -> str | None:
    v = args.get(key)
    if v is not None and not isinstance(v, str):
        raise ValueError(f"{key} must be a string")
    return v


def params_from(args: dict[str, Any], base: Any = None) -> BuilderParams:
    """A builder part's parameters from the tool's arguments (keeping a replaced part's features)."""
    structure, preset = args.get("structure"), _str(args, "preset")
    if (structure is None) == (preset is None):
        raise ValueError("give either a structure or a preset (with preset_params), not both or neither")
    if structure is not None and not isinstance(structure, dict):
        raise ValueError("structure must be an object (see the tool's description)")
    if args.get("preset_params") is not None and preset is None:
        raise ValueError("preset_params goes with preset")
    raw: dict[str, Any] = {
        "style": "builder",
        "units": args.get("units") or (structure or {}).get("units") or "in",
        "board": args.get("board") or "32 B KR",
    }
    if preset is not None:
        raw["preset"] = {"id": preset, "params": args.get("preset_params") or {}}
    else:
        raw["structure"] = structure
    if base is not None:  # a replaced part keeps its features, artwork and acknowledgements
        for k in ("features", "artwork", "acknowledged"):
            if getattr(base, k, None):
                raw[k] = getattr(base, k)
    try:
        return BuilderParams.model_validate(raw)
    except BuilderRefused:
        raise
    except ValueError as exc:  # pydantic: the first error, in words
        errs = getattr(exc, "errors", None)
        if callable(errs):
            e = errs()[0]
            raise ValueError(str(e.get("msg", exc)).removeprefix("Value error, ")) from None
        raise


def dispatch(ag: Any, s: Any, name: str, args: dict[str, Any], call_id: str | None) -> dict[str, Any]:
    unknown = sorted(set(args) - KEYS[name])
    if unknown:
        raise ValueError(f"{name} has no argument(s) {', '.join(unknown)}")
    replay = ag.store.replay(s.id, ag._request_id(s, call_id) or "")
    if replay is not None:  # a retry of a call already applied
        ag._advance(s, replay)
        return view(ag, replay, replay.get("focus"))
    action = args.get("action", "replace_design")
    if action not in ("replace_design", "add", "replace_part"):
        raise ValueError("action must be replace_design, add or replace_part")
    label = _str(args, "label")
    q = args.get("quantity", 1)
    if isinstance(q, bool) or not isinstance(q, int) or q < 1:
        raise ValueError("quantity must be a whole number, 1 or more")
    dry = args.get("dry_run", False)
    if not isinstance(dry, bool):
        raise ValueError("dry_run must be true or false")
    feats = args.get("features")
    if feats is not None and not isinstance(feats, list):
        raise ValueError("features must be a list of features")
    try:
        if action == "replace_part":
            ag._check_bound(s)
            cur = ag._read(s)
            ref = _str(args, "part")
            if ref is None:
                raise ValueError("replace_part needs part: the id or label of the part to rebuild")
            old = cur.part(ref)
            if getattr(old.params, "style", None) == "partition-slotted":
                raise ValueError(f"{old.label} is a partition piece; change its set with create_partition")
            params = params_from(args, old.params)
            touched: list[str] = []
            if feats:
                params, touched = with_features(params, feats, None)
            focus = old.id
            quantity = q if "quantity" in args else None

            def change(d):
                return update_part(d, old.id, params, label, quantity)

        else:
            params = params_from(args)
            touched = []
            if feats:
                params, touched = with_features(params, feats, None)
            cur = ag.store.current(s.id)
            if action == "add":
                focus = f"p{cur.next_part}" if cur is not None else "p1"

                def change(c):
                    return new_design(params, label, q) if c is None else add_part(c, params, label, q)

            else:
                if args.get("part") is not None:
                    raise ValueError("part goes with action replace_part")
                focus = "p1"

                def change(c):
                    return new_design(params, label, q)

        accept = (lambda p: refuse_stale(p, focus, touched)) if touched else None  # noqa: E731
        payload = ag._mutate(s, change, call_id, dry, focus, accept)
    except BuilderRefused as exc:
        raise ValueError(f"refused, nothing changed: {exc}") from None
    return view(ag, payload, focus)


def view(ag: Any, payload: dict[str, Any], focus: str | None) -> dict[str, Any]:
    out = ag._design_view(payload, focus)
    part = next((p for p in payload["parts"] if p["part_id"] == out.get("part")), None)
    if part is not None and part.get("read_back"):
        out["read_back"] = part["read_back"]
    return out
