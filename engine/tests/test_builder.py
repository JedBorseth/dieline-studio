"""The panel builder (docs/DESIGN-SYSTEM.md, "Panel builder" and "Builder as built")."""

import copy
import math

import pytest

from dieline_engine import designs
from dieline_engine.boards import get_board
from dieline_engine.builder import BuilderParams, BuilderRefused, built, checks_for
from dieline_engine.geometry import Line, LineType
from dieline_engine.topology import validate

TRAY = {
    "units": "in",
    "flute": "y",
    "dims": {"L": 12, "W": 8, "D": 3},
    "root": {"name": "base", "w": "L", "h": "W", "dims": "inside"},
    "attach": [
        {"to": "base", "edge": e, "name": f"wall_{e}", "depth": "D"} for e in ("front", "back", "left", "right")
    ],
}

# The spec's reference example: a 12 x 8 x 3 inside rollover tray.
ROLLOVER_TRAY = {
    "units": "in",
    "flute": "y",
    "dims": {"L": 12, "W": 8, "D": 3},
    "root": {"name": "base", "w": "L", "h": "W", "dims": "inside"},
    "attach": [
        {"to": "base", "edge": "back", "name": "wall_back", "kind": "panel", "depth": "D", "fold": "crease", "angle": 90},
        {"to": "wall_back", "edge": "free", "name": "roll_back", "kind": "rollover", "depth": "D",
         "traps": ["dust_left_back", "dust_right_back"]},
        {"to": "base", "edge": "left", "name": "wall_left", "kind": "panel", "depth": "D", "fold": "crease", "angle": 90},
        {"to": "base", "edge": "right", "name": "wall_right", "kind": "panel", "depth": "D", "fold": "crease", "angle": 90},
        {"to": "wall_left", "edge": "left", "name": "dust_left_back", "kind": "dust_flap", "length": "W/2 - 1/4"},
        {"to": "wall_right", "edge": "right", "name": "dust_right_back", "kind": "dust_flap", "length": "W/2 - 1/4"},
        {"to": "roll_back", "edge": "free", "name": "locks_back", "kind": "lock_tab",
         "tabs": {"pair": {"inset": 1, "length": 2}}, "mates": {"face": "base", "near": "back"}},
    ],
    "sequence": ["wall_left", "dust_left_back", "wall_right", "dust_right_back", "wall_back", "roll_back", "locks_back"],
}  # fmt: skip


def _second_claim():
    """The reference tray with a second dust flap at the back-left corner (wall_back's right, seen from outside)."""
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"].append({"to": "wall_back", "edge": "right", "name": "dust_x", "kind": "dust_flap", "length": 2})
    return s


def part(structure=None, board="32 B KR", **kw):
    if structure is not None:
        kw["structure"] = structure
    return BuilderParams(board=board, **kw)


def made(structure=None, **kw):
    return designs.create_box(part(structure, **kw))


def creases(d):
    return [s for s in d.segments if s.type == LineType.CREASE]


# ------------------------------------------------------------------ refusals


def test_the_reference_rollover_tray_validates():
    """The spec's 12 x 8 x 3 rollover tray builds, passes topology, and the fold model measures it as asked."""
    p = part(ROLLOVER_TRAY)
    d, bp = built(p)
    assert validate(d).ok
    c = {x.id: x for x in checks_for(p)}
    assert c["builder_measure"].status == "pass"
    by = {(a.panel, a.dim): a for a in bp.allowances}
    b = get_board("32 B KR")
    # Generic rules: IL per fold; across the base the inner wall sits where the bridge puts it.
    assert math.isclose(by[("base", "w")].score, 12 + 2 * b.il)
    assert math.isclose(by[("base", "h")].score, 8 + b.il + (2 * b.cal - 2 * b.il + b.il + b.og))
    assert math.isclose(by[("wall_back", "depth")].score, 3 + 2 * b.il)
    assert math.isclose(bp.st.nodes["roll_back_bridge"].depth, 2 * b.cal)  # itself + one trapped layer
    assert math.isclose(bp.st.nodes["roll_back"].depth, bp.st.nodes["wall_back"].depth - b.il)  # rests on the base
    assert {lk.tab for lk in bp.locks} == {"locks_back_1", "locks_back_2"}
    for lk in bp.locks:
        assert lk.mate == "base" and lk.opening == "slot" and lk.near == "back"
        assert math.isclose(lk.width, b.cal + 2 / 32) and math.isclose(lk.length, 2 + 2 / 32)
    assert {o.kind for o in d.ops.values() if o.id.startswith("slot_")} == {"hole"}
    kinds = {x.kind for x in bp.constraints}
    assert {"lock", "rest", "stack"} <= kinds
    assert bp.assembly.status in ("fits", "flex") and c["builder_rollover"].status == "pass"
    from dieline_engine.builder import read_back

    assert "locks_back_1 into a 3/16 x 2 1/16 slot in base 0.1562 in from its back edge" in read_back(p)


@pytest.mark.parametrize(
    "change, match",
    [
        (lambda s: s.pop("flute"), "flute is required"),
        (lambda s: s["root"].pop("dims"), "root.dims is required"),
        (lambda s: s.update(colour="red"), "has no field.*colour"),
        (lambda s: s["attach"][0].update(edge="hinge"), "edge must be one of"),
        (lambda s: s["attach"][0].update(angle=120), "at most 90.*rollover"),
        (lambda s: s["attach"][0].update(kind="gusset"), "isn't a builder kind"),
        (lambda s: s["attach"][0].update(to="lid"), "isn't a panel here"),
        (lambda s: s["attach"][1].update(name="wall_front"), "declared twice.*one parent"),
        (lambda s: s["attach"][0].update(depth="L * W"), "multiplies lengths"),
        (lambda s: s["attach"][0].update(depth="D - 4"), "must be above zero"),
        (lambda s: s["attach"][0].update(profile="tuck"), "a tuck isn.t a profile.*tuck_flap"),
        (lambda s: s["attach"][0].update(span={"from": "left", "offset": 11, "length": 4}), "runs past the end"),
        (lambda s: s.update(sequence=["wall_left", "wall_left"]), "more than once"),
        (lambda s: s.update(corners=[{"between": ["wall_back", "wall_left"], "type": "slot"}]), "relief or none"),
        (lambda s: s.update(corners=[{"between": ["wall_back", "wall_front"], "type": "none"}]), "don't meet"),
    ],
)
def test_refusals_say_what_to_change(change, match):
    s = copy.deepcopy(TRAY)
    change(s)
    with pytest.raises(BuilderRefused, match=match):
        made(s)


def test_a_loop_of_parents_is_refused():
    s = {
        "flute": "y",
        "root": {"name": "r", "w": 4, "h": 4, "dims": "score"},
        "attach": [
            {"to": "b", "edge": "free", "name": "a", "depth": 1},
            {"to": "a", "edge": "free", "name": "b", "depth": 1},
        ],
    }
    with pytest.raises(BuilderRefused, match="in a loop: a -> b -> a|in a loop: b -> a -> b"):
        made(s)


def test_overlapping_spans_on_one_edge_are_refused_naming_both():
    s = copy.deepcopy(TRAY)
    s["attach"].append(
        {"to": "base", "edge": "back", "name": "tab", "span": {"from": "left", "offset": 1, "length": 2}, "depth": 1}
    )
    with pytest.raises(BuilderRefused, match="wall_back and tab overlap on base's back edge"):
        made(s)


def test_side_by_side_spans_share_an_edge_with_a_slit_between():
    s = {
        "flute": "y",
        "root": {"name": "r", "w": 10, "h": 6, "dims": "score"},
        "attach": [
            {"to": "r", "edge": "back", "name": "a", "span": {"from": "left", "offset": 0, "length": 5}, "depth": 2},
            {"to": "r", "edge": "back", "name": "b", "span": {"from": "right", "offset": 0, "length": 5}, "depth": 3},
        ],
    }
    d, _ = built(part(s))
    slits = [s_ for s_ in d.segments if s_.op and s_.op.startswith("slit")]
    assert len(slits) == 1 and math.isclose(slits[0].length, 2)  # up to the shorter panel's free edge
    assert validate(d).ok


def test_limits_40_panels_and_profile_parameters():
    s = {"flute": "y", "root": {"name": "r", "w": 100, "h": 2, "dims": "score"}, "attach": []}
    prev = "r"
    for i in range(40):
        s["attach"].append({"to": prev, "edge": "back" if prev == "r" else "free", "name": f"p{i}", "depth": 1})
        prev = f"p{i}"
    with pytest.raises(BuilderRefused, match="at most 40 panels"):
        made(s)


# ------------------------------------------------------------------ allowances and the fold model


def test_tray_allowances_are_il_per_fold_and_the_fold_model_measures_the_request():
    b = get_board("32 B KR")
    d, p = built(part(TRAY))
    base = p.st.nodes["base"]
    assert math.isclose(base.w, 12 + 2 * b.il) and math.isclose(base.h, 8 + 2 * b.il)
    assert all(math.isclose(p.st.nodes[f"wall_{e}"].depth, 3 + b.il) for e in ("front", "back", "left", "right"))
    a = next(x for x in p.allowances if x.panel == "base" and x.dim == "w")
    assert [t.rule for t in a.terms] == ["fold_il", "fold_il"]  # recorded rule by rule, one deduction
    assert d.meta["inside_in"] == {"length": 12.0, "width": 8.0, "depth": 3.0}
    assert all(abs(m.value - {"w": 12, "h": 8, "depth": 3}[m.dim]) < 1e-6 for m in p.measures)
    checks = {c.id: c for c in checks_for(part(TRAY))}
    assert checks["builder_measure"].status == "pass"
    assert checks["builder_assembly"].status == "pass"
    assert checks["calibration"].status == "warn"


def test_outside_and_score_sizes_and_a_c_flute_board():
    b = get_board("32 C KR")
    s = copy.deepcopy(TRAY)
    s["root"]["dims"] = "outside"
    _, p = built(part(s, board="32 C KR"))
    assert math.isclose(p.st.nodes["base"].w, 12 - 2 * b.og)
    s["root"]["dims"] = "score"
    _, p = built(part(s, board="32 C KR"))
    assert math.isclose(p.st.nodes["base"].w, 12) and math.isclose(p.st.nodes["wall_back"].depth, 3)


def test_a_round_trip_from_inside_to_score_and_back_in_mm():
    s = copy.deepcopy(TRAY)
    s.update(units="mm", dims={"L": 300, "W": 200, "D": 75})
    d, p = built(part(s, units="mm"))
    assert d.units == "in"
    assert abs(d.meta["inside_in"]["length"] * 25.4 - 300) < 1e-4
    assert abs(d.meta["inside_in"]["depth"] * 25.4 - 75) < 1e-4


def test_non_90_folds_scale_il_and_the_check_reports_the_measurement():
    s = copy.deepcopy(TRAY)
    for a in s["attach"]:
        a["angle"] = 60
    d, p = built(part(s))
    b = get_board("32 B KR")
    assert math.isclose(p.st.nodes["wall_back"].depth, 3 + b.il * 60 / 90)
    assert any(t.note.endswith("(provisional for folds other than 90 deg)") for a in p.allowances for t in a.terms)
    assert d.meta["assembly"]["status"] == "fits"


def test_a_wrap_chain_grows_one_cal_for_the_layer_it_wraps():
    """The closure laps outside the front side, so the top wraps one layer more than the bottom."""
    b = get_board("32 B KR")
    d, p = built(part(preset={"id": "five_panel_wrap", "params": {"L": 12, "W": 8, "D": 6}}))
    n = p.st.nodes
    assert math.isclose(n["bottom"].h, 8 + 2 * b.il)
    assert math.isclose(n["top"].depth, 8 + 2 * b.il + b.cal)
    top = next(a for a in p.allowances if a.panel == "top")
    assert any(t.rule == "wrapped_layers" and "side_front" in t.note for t in top.terms)
    assert math.isclose(n["closure"].depth, 6 + b.il) and math.isclose(n["side_front"].depth, 6 + b.il)
    # The fold model, measuring independently, finds every requested inside size.
    assert all(abs(t["measured_in"] - t["value_in"]) < 1e-6 for t in d.meta["targets"])
    assert {"kind": "stack", "a": "side_front", "b": "closure", "note": "closure lies over side_front"} in d.meta[
        "constraints"
    ]
    # The end flaps all close onto the end planes: the model says it needs flex, never "fits".
    assert d.meta["assembly"]["status"] == "flex"
    checks = {c.id: c for c in checks_for(part(preset={"id": "five_panel_wrap", "params": {"L": 12, "W": 8, "D": 6}}))}
    assert checks["builder_assembly"].status == "warn"


def test_wrap_spines_get_a_three_eighths_slot_by_default():
    d, p = built(part(preset={"id": "five_panel_wrap", "params": {"L": 12, "W": 8, "D": 6}}))
    slots = [c for c in p.flat.corners if c.type == "slot"]
    assert slots and all(math.isclose(c.width, 3 / 8) and not c.given for c in slots)


def test_corners_relief_mitre_and_none():
    s = {
        "flute": "y",
        "root": {"name": "a", "w": 10, "h": 6, "dims": "score"},
        "attach": [
            {"to": "a", "edge": "left", "name": "f1", "depth": 2},
            {"to": "a", "edge": "back", "name": "b", "depth": 4},
            {"to": "b", "edge": "right", "name": "f2", "depth": 2},
        ],
    }
    for corner, holes, slits in (("none", 0, 1), ("mitre", 0, 0), ("relief", 1, 1)):
        s["corners"] = [{"between": ["f1", "f2"], "type": corner, **({"size": "3/16"} if corner == "relief" else {})}]
        d, _ = built(part(copy.deepcopy(s)))
        assert validate(d).ok
        assert len([o for o in d.ops.values() if o.kind == "hole"]) == holes, corner
        assert len([o for o in d.ops.values() if o.kind == "slit"]) == slits, corner


# ------------------------------------------------------------------ 5PW against the shop's formulas


@pytest.mark.parametrize("board", ["32 B KR", "32 C KR", "48 BC KR"])
@pytest.mark.parametrize("L, W, D", [(12, 8, 6), (20, 11.5, 4.25)])
def test_5pw_scores_match_the_standards_formulas(board, L, W, D):
    """The 5pw preset reproduces 5PW's construction script: panels D+IL, W+CAL, D+CAL, W+CAL, D+IL; body
    L+4*CAL-2*IL+0.125 between the end-flap creases; end flaps D deep; 3/8 slots centred on every score."""
    b = get_board(board)
    cal, il = b.cal, b.il
    d, p = built(part(preset={"id": "5pw", "params": {"L": L, "W": W, "D": D}}, board=board))
    body = L + 4 * cal - 2 * il + 0.125
    panels = [D + il, W + cal, D + cal, W + cal, D + il]
    w, h = d.size()
    assert math.isclose(w, body + 2 * D, abs_tol=1e-6)
    assert math.isclose(h, sum(panels), abs_tol=1e-6)
    xs0 = min(x for s in d.segments for x in (s.start[0], s.end[0]))
    ys0 = min(y for s in d.segments for y in (s.start[1], s.end[1]))
    horiz = sorted(
        {round(s.start[1] - ys0, 6) for s in creases(d) if isinstance(s, Line) and abs(s.start[1] - s.end[1]) < 1e-9}
    )
    want = [round(sum(panels[:i]), 6) for i in range(1, 5)]
    assert horiz == want  # the four panel scores
    vert = sorted(
        {round(s.start[0] - xs0, 6) for s in creases(d) if isinstance(s, Line) and abs(s.start[0] - s.end[0]) < 1e-9}
    )
    assert vert == [round(D, 6), round(D + body, 6)]  # the end-flap creases
    # End-flap creases stop half a slot short of every score (flush at the two free edges).
    for x in vert:
        spans = sorted(
            (round(min(s.start[1], s.end[1]) - ys0, 6), round(max(s.start[1], s.end[1]) - ys0, 6))
            for s in creases(d)
            if abs(s.start[0] - xs0 - x) < 1e-6 and abs(s.end[0] - xs0 - x) < 1e-6
        )
        edges = [0.0] + want + [sum(panels)]
        expect = [
            (round(edges[i] + (0 if i == 0 else 3 / 16), 6), round(edges[i + 1] - (0 if i == 4 else 3 / 16), 6))
            for i in range(5)
        ]
        assert spans == expect
    assert validate(d).ok


def test_5pw_corner_cut_drops_the_first_panels_end_flaps():
    d, p = built(part(preset={"id": "5pw", "params": {"L": 12, "W": 8, "D": 6, "corner_cut": "yes"}}))
    assert not [n for n in p.st.nodes if n.startswith("side_front_flap")]
    assert validate(d).ok


def test_5pw_against_the_generic_wrap_rules():
    """What calibration has to settle: where the shop's 5PW and the builder's generic rules differ (32 B KR)."""
    b = get_board("32 B KR")
    _, shop = built(part(preset={"id": "5pw", "params": {"L": 12, "W": 8, "D": 6}}))
    _, gen = built(part(preset={"id": "five_panel_wrap", "params": {"L": 12, "W": 8, "D": 6}}))
    s, g_ = shop.st.nodes, gen.st.nodes
    # Agree: the bottom, both sides and the closure (CAL = 2 x IL on this board).
    for name in ("side_front", "side_back", "closure"):
        assert math.isclose(s[name].depth, g_[name].depth), name
    assert math.isclose(s["bottom"].h, g_["bottom"].h)
    # Differ: 5PW's top doesn't wrap the front side's layer; its body allows 2 x CAL - IL + 1/16 a side for
    # the end flaps where the generic rule allows IL; its end flaps are D, the generic ones D + IL.
    assert math.isclose(g_["top"].depth - s["top"].depth, b.cal)
    assert math.isclose(s["bottom"].w - g_["bottom"].w, 4 * b.cal - 4 * b.il + 0.125)
    assert math.isclose(g_["bottom_flap_left"].depth - s["bottom_flap_left"].depth, b.il)
    # The fold model reports the 5PW's measured inside against L x W x D. A shop standard missing its own
    # target warns, so a misread formula can't hide at info level.
    c = {x.id: x for x in checks_for(part(preset={"id": "5pw", "params": {"L": 12, "W": 8, "D": 6}}))}
    pm = c["builder_preset_measure"]
    assert pm.status == "warn" and "inside length 12: measures 12 3/8 (+3/8)" in pm.message
    assert "ArtiosCAD rebuild" in pm.message
    g = {x.id: x for x in checks_for(part(preset={"id": "five_panel_wrap", "params": {"L": 12, "W": 8, "D": 6}}))}
    assert g["builder_preset_measure"].status == "info"  # generic rules, every target met
    assert c["calibration"].status == "warn" and "5PW" in c["calibration"].message


# ------------------------------------------------------------------ pads, faces, features and artwork


def test_pads_have_no_folds_and_take_holes():
    feats = [
        {
            "kind": "vent",
            "placement": {
                "on": "pad",
                "x": "centred",
                "y": "centred",
                "pattern": {"kind": "row", "count": 3, "pitch": 2},
            },
        }
    ]
    out = designs.create_box(part(preset={"id": "layer_pad", "params": {"L": 16, "W": 12}}, features=feats))
    assert out["summary"]["blank_in"] == {"width": 15.875, "height": 11.875}
    assert out["summary"]["pattern"] == "pad" and out["summary"]["inside_in"] is None
    assert out["features"][0]["status"] == "ok"
    ids = {c["id"]: c for c in out["checks"]}
    assert ids["builder_assembly"]["status"] == "not_applicable"
    assert "calibration" not in ids  # a flat pad has no allowances to calibrate


def test_builder_faces_take_selectors_features_and_artwork():
    from dieline_engine.designstore import with_artwork, with_features

    p = part(TRAY)
    fm = designs.face_map(p)
    ids = [f["id"] for f in fm["faces"]]
    assert ids[0] == "base" and set(ids) == {"base", "wall_front", "wall_back", "wall_left", "wall_right"}
    assert fm["selectors"]["walls"] == ["wall_front", "wall_back", "wall_left", "wall_right"]
    back = next(f for f in fm["faces"] if f["id"] == "wall_back")
    assert "left edge is on the box's right side" in back["orientation"]
    hh = {
        "kind": "handhole",
        "placement": {
            "on": "walls",
            "x": "centred",
            "y": {"from": "free_edge", "to": "near_edge", "distance": "3/4"},
            "mirror": "none",
        },
    }
    p2, touched = with_features(p, [hh], None)
    out = designs.create_box(p2)
    assert out["features"][0]["status"] == "ok" and out["features"][0]["copies"] == 4
    # The base refuses generic left/right: it's measured from the box's sides.
    bad = {
        "kind": "vent",
        "placement": {"on": "base", "x": {"from": "left", "to": "centre", "distance": 2}, "y": "centred"},
    }
    p3, _ = with_features(p, [bad], None)
    out = designs.create_box(p3)
    assert out["features"][0]["status"] == "stale" and "box's sides" in out["features"][0]["reason"]
    art = {"kind": "shape", "shape": "star", "diameter": 2, "placement": {"on": "base", "x": "centred", "y": "centred"}}
    p4, _ = with_artwork(p, [art], None)
    out = designs.create_box(p4)
    assert out["features"][0]["status"] == "ok"


def test_flute_axis_and_die_cut_machines():
    out = made(TRAY)
    assert out["summary"]["flute_axis"] == "y" and out["summary"]["options"]["flute"] == "vertical"
    m = next(c for c in out["checks"] if c["id"] == "machines")
    assert "die-cut part" in m["message"] and "slotter" not in m["message"].split("is within")[-1]


# ------------------------------------------------------------------ exports, records, the store and the agent


def test_export_and_reopen_round_trip(tmp_path):
    import json
    from pathlib import Path

    from dieline_engine import exports
    from dieline_engine.cf2 import read_cf2

    wrap = part(preset={"id": "5pw", "params": {"L": 12, "W": 8, "D": 6}})
    pad = part(preset={"id": "pad", "params": {"L": 10, "W": 7}})
    parts = [exports.ExportPart("p1", "wrap", wrap), exports.ExportPart("p2", "pad", pad, 2)]
    out = exports.export_design(parts, tmp_path, "RL26-0900", ["cf2", "dxf"], design_id="d1", revision=1)
    record = json.loads(Path(out["job_path"]).read_text())
    rec = {p["part_id"]: p for p in record["parts"]}
    assert rec["p1"]["params"]["preset"] == {
        "id": "5pw",
        "params": {"L": 12, "W": 8, "D": 6, "corner_cut": "no", "flute": "y"},
    }
    assert rec["p1"]["params"]["structure"]["root"]["w"] == "L + 4*CAL - 2*IL + 1/8in"  # the formulas, as expressions
    back = read_cf2(Path(next(f["path"] for f in rec["p1"]["files"] if f["format"] == "cf2")).read_text()).dieline
    assert len([s for s in back.segments if s.type == LineType.CREASE]) == len(creases(built(wrap)[0]))
    again = exports.open_job(record)
    assert again["mode"] == "regenerate" and again["changes"] == []
    assert again["parts"][0]["params"]["style"] == "builder"
    shown = exports.open_job(record, "exported")
    assert shown["parts"][1]["quantity"] == 2


def test_the_store_builds_replaces_and_links_builder_parts():
    from dieline_engine.designstore import DesignStore, add_part, new_design, update_part
    from dieline_engine.partsets import add_link

    store = DesignStore()
    wrap = part(preset={"id": "five_panel_wrap", "params": {"L": 12, "W": 8, "D": 6}})
    out = store.mutate("s", lambda c: new_design(wrap, "wrap"), expected=None)
    assert out["parts"][0]["summary"]["style"] == "builder" and out["parts"][0]["read_back"].startswith("wrap, folds")
    pad = part(preset={"id": "layer_pad", "params": {"L": 12, "W": 8}})
    out = store.mutate("s", lambda c: add_part(c, pad, "pad"))
    out = store.mutate("s", lambda c: add_link(c, "p1", "p2")[0])
    fit = next(c for c in out["design_checks"] if c["id"].startswith("fit"))
    assert fit["status"] == "pass" and "measured by the fold model" in fit["message"]
    bigger = part(preset={"id": "five_panel_wrap", "params": {"L": 14, "W": 8, "D": 6}})
    out = store.mutate("s", lambda c: update_part(c, "p1", bigger))
    fit = next(c for c in out["design_checks"] if c["id"].startswith("fit"))
    assert fit["status"] == "warn" and "loose (2 1/8 in clearance) along the length" in fit["message"]
    with pytest.raises(BuilderRefused):
        store.mutate("s", lambda c: update_part(c, "p1", part(_second_claim())))
    assert store.current("s").revision == 4  # the refused change left the previous revision


def _agent(tmp_path):
    from dieline_engine import agent as agent_mod
    from dieline_engine.settings import SettingsStore

    ag = agent_mod.Agent(SettingsStore(tmp_path / "settings.json"), lambda e: None)
    s = agent_mod.Session("s1", turns=1)
    t = agent_mod.Turn("s1", 1, [], None)
    s.active = t
    ag.sessions["s1"] = s
    return ag, t


def test_build_part_through_the_agent(tmp_path):
    from dieline_engine.agent import SYSTEM_PROMPT, TOOL_KEYS, tools_for  # noqa: F401
    from dieline_engine.settings import Settings

    assert "build_part" in {t["name"] for t in tools_for(Settings())}
    assert "build_part" in SYSTEM_PROMPT and "read it back" in SYSTEM_PROMPT
    ag, t = _agent(tmp_path)
    out = ag._dispatch(
        t, "build_part", {"preset": "5pw", "preset_params": {"L": 12, "W": 8, "D": 6}, "label": "wrap"}, "c1"
    )
    assert out["part"] == "p1" and out["read_back"].startswith("wrap") and out["_image"][:4] == b"\x89PNG"
    dry = ag._dispatch(t, "build_part", {"structure": TRAY, "action": "add", "dry_run": True}, "c2")
    assert dry["dry_run"] and len(ag.store.current("s1").parts) == 1
    out = ag._dispatch(t, "build_part", {"structure": TRAY, "action": "add", "label": "tray"}, "c3")
    assert out["part"] == "p2" and "measured inside 12 x 8 x 3 in" in out["read_back"]
    again = ag._dispatch(t, "build_part", {"structure": TRAY, "action": "add", "label": "tray"}, "c3")  # a retry
    assert again["revision"] == out["revision"] and len(ag.store.current("s1").parts) == 2
    hh = {"kind": "vent", "placement": {"on": "base", "x": "centred", "y": "centred"}}
    ag._dispatch(t, "set_features", {"part": "tray", "items": [hh]}, "c4")
    taller = copy.deepcopy(TRAY)
    taller["dims"]["D"] = 4
    out = ag._dispatch(t, "build_part", {"structure": taller, "action": "replace_part", "part": "tray"}, "c5")
    assert out["part"] == "p2" and out["features"][0]["status"] == "ok"  # kept and placed again
    with pytest.raises(ValueError, match="refused, nothing changed: base's back-left corner already has a dust flap"):
        ag._dispatch(t, "build_part", {"structure": _second_claim(), "action": "replace_part", "part": "p2"}, "c6")
    out = ag._dispatch(t, "build_part", {"structure": ROLLOVER_TRAY, "action": "replace_part", "part": "p2"}, "c6b")
    assert (
        out["read_back"].startswith("tray, folds in order")
        and "locks_back_1 into a 3/16 x 2 1/16 slot" in out["read_back"]
    )
    with pytest.raises(ValueError, match="build_part"):
        ag._dispatch(t, "update_part", {"part": "p2", "length": 3}, "c7")
    out = ag._dispatch(t, "update_part", {"part": "p2", "quantity": 3}, "c8")
    assert next(p for p in out["parts"] if p["part"] == "p2")["quantity"] == 3
    faces = ag._dispatch(t, "list_faces", {"part": "p2"}, "c9")
    assert "builder part" in faces["viewing"]
    with pytest.raises(ValueError, match="either a structure or a preset"):
        ag._dispatch(t, "build_part", {"action": "add"}, "c10")
    cat = designs.catalog()["builder"]
    assert {p["id"] for p in cat["presets"]} >= {"pad", "layer_pad", "five_panel_wrap", "5pw"}
    assert {"panel", "rollover", "dust_flap", "lock_tab", "tuck_flap", "glue_flap", "wing_lock"} <= {
        k["kind"] for k in cat["kinds"]["supported"]
    }
    assert cat["kinds"]["not_yet_supported"] == []


def test_5pw_keeps_the_standards_length_check():
    c = {x.id: x for x in checks_for(part(preset={"id": "5pw", "params": {"L": 8, "W": 10, "D": 6}}))}
    assert c["length_width"].status == "fail" and "greater than width & depth" in c["length_width"].message


def test_reliefs_and_rounded_ends_export_and_read_back(tmp_path):
    from dieline_engine import exports

    s = copy.deepcopy(TRAY)
    s["attach"].append({"to": "wall_back", "edge": "free", "name": "lid", "depth": "W", "profile": {"rounded": "1/2"}})
    s["corners"] = [
        {"between": ["wall_back", "wall_left"], "type": "relief", "size": "1/4"},
        {"between": ["wall_front", "wall_right"], "type": "relief", "shape": "V", "size": "1/4"},
    ]
    out = exports.export_design([exports.ExportPart("p1", "tray", part(s))], tmp_path, "tray", ["cf2", "dxf"])
    assert {f["format"] for f in out["files"]} == {"cf2", "dxf"}


def test_a_layer_on_a_shared_crease_line_gets_no_allowance_and_says_so():
    """A flap folding inside a wall from the same crease line can't be stacked apart by the model."""
    s = {
        "flute": "y",
        "dims": {"L": 10, "W": 6, "D": 3},
        "root": {"name": "base", "w": "L", "h": "W", "dims": "inside"},
        "attach": [
            {"to": "base", "edge": "back", "name": "wall_back", "depth": "D"},
            {"to": "base", "edge": "front", "name": "wall_front", "depth": "D"},
            {"to": "base", "edge": "left", "name": "end", "depth": "D"},
            {"to": "wall_back", "edge": "right", "name": "flap", "depth": "4"},
        ],
        "sequence": ["wall_back", "flap", "end", "wall_front"],
    }
    d, p = built(part(s))
    c = {x.id: x for x in checks_for(part(s))}
    assert any(z == "flap" for _p, _e, z in p.unseparated)
    assert c["builder_layers"].status == "warn" and "flap" in c["builder_layers"].message


def _end_flaps(walls):
    return [
        {"to": f"wall_{w}", "edge": side, "name": f"{w}_flap_{side}", "depth": 2}
        for w in walls
        for side in ("left", "right")
    ]


def test_end_flaps_on_all_four_walls_are_refused_with_the_true_cause():
    s = copy.deepcopy(TRAY)
    s["attach"] += _end_flaps(("front", "back", "left", "right"))
    with pytest.raises(BuilderRefused) as exc:
        made(s)
    msg = str(exc.value)
    assert "perpendicular corner flaps always overlap in the flat" in msg
    assert "one pair of opposite walls" in msg and "explicit spans" not in msg
    # The advice works: end flaps on one pair of opposite walls build, slots and all.
    s = copy.deepcopy(TRAY)
    s["attach"] += _end_flaps(("front", "back"))
    d, p = built(part(s))
    assert validate(d).ok and any(c.type == "slot" for c in p.flat.corners)


def test_fit_links_on_an_uncalibrated_preset_say_the_inside_is_provisional():
    from dieline_engine.designstore import DesignStore, add_part, new_design
    from dieline_engine.partsets import add_link

    store = DesignStore()
    wrap = part(preset={"id": "5pw", "params": {"L": 12, "W": 8, "D": 6}})
    store.mutate("s", lambda c: new_design(wrap, "wrap"), expected=None)
    store.mutate("s", lambda c: add_part(c, part(preset={"id": "pad", "params": {"L": 12, "W": 8}}), "pad"))
    out = store.mutate("s", lambda c: add_link(c, "p1", "p2")[0])
    fit = next(c for c in out["design_checks"] if c["id"].startswith("fit"))
    assert "provisional until preset 5pw is calibrated" in fit["message"]


def test_feature_distances_can_use_the_structures_params():
    from dieline_engine.designstore import with_features

    s = copy.deepcopy(TRAY)
    s["params"] = {"INSET": "3/4"}
    x = {"from": "left_edge", "to": "centre", "distance": "INSET"}
    vent = {"kind": "vent", "placement": {"on": "base", "x": x, "y": "centred"}}
    p, _ = with_features(part(s), [vent], None)
    out = designs.create_box(p)
    assert out["features"][0]["status"] == "ok"


def test_small_corner_slots_and_reliefs_warn():
    s = {
        "flute": "y",
        "root": {"name": "a", "w": 10, "h": 6, "dims": "score"},
        "attach": [
            {"to": "a", "edge": "left", "name": "f1", "depth": 2},
            {"to": "a", "edge": "back", "name": "b", "depth": 4},
            {"to": "b", "edge": "right", "name": "f2", "depth": 2},
        ],
    }
    ok = {c.id: c for c in checks_for(part(copy.deepcopy(s)))}  # the default 3/8 spine slot
    assert ok["builder_corners"].status == "pass"
    s["corners"] = [{"between": ["f1", "f2"], "type": "slot", "width": "1/16"}]
    c = {x.id: x for x in checks_for(part(copy.deepcopy(s)))}
    assert c["builder_corners"].status == "warn" and "slot 1/16 in (under 3/16 in)" in c["builder_corners"].message
    s["corners"] = [{"between": ["f1", "f2"], "type": "relief", "size": "1/16"}]
    c = {x.id: x for x in checks_for(part(copy.deepcopy(s)))}
    assert c["builder_corners"].status == "warn" and "relief radius 1/16 in" in c["builder_corners"].message


def test_the_prompt_steers_five_panel_wraps_to_the_shop_standard():
    from dieline_engine.builder_tools import PROMPT

    assert "For a five-panel wrap use 5pw" in PROMPT and "params" in PROMPT


def test_builder_parts_fold_in_the_3d_preview():
    from dieline_engine import fold3d

    s = copy.deepcopy(TRAY)
    s["attach"][0]["fold"] = "reverse_crease"
    p = part(s)
    d = designs.build(p)
    assert d.faces.sequence == ["wall_front", "wall_back", "wall_left", "wall_right"]
    assert d.faces.hinges["hinge_wall_front"].fold_sign == "reverse_crease"
    sc = fold3d.fold_scene(part(TRAY), designs.build(part(TRAY)))
    assert sc["measured"]["inside_in"] == {"length": 12.0, "width": 8.0, "depth": 3.0}
