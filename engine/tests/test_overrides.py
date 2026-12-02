"""Changes to a standard (docs/DESIGN-SYSTEM.md, "Changes to a standard"): each override,
compatibility, the glue lug and flap checks, stale features and artwork, export blocking,
resizing, labelling and the agent's tool."""

import math

import pytest

from dieline_engine import designs, exports, overrides
from dieline_engine.designs import BoxParams
from dieline_engine.designstore import DesignStore, new_design, set_features, set_overrides, update_part
from dieline_engine.geometry import Arc, Line
from dieline_engine.geometry import LineType as T
from dieline_engine.overrides import OverrideError
from dieline_engine.topology import validate

BOX = {"style": "reg-glio-nx", "length": 12, "width": 10, "depth": 8, "units": "in", "board": "32 B KR"}
STYLES = ("reg-glio-nx", "reg-gli-ext", "hsc-gl", "tube-glued")


def params(ovs=(), feats=(), **kw):
    return BoxParams.model_validate({**BOX, **kw, "overrides": list(ovs), "features": list(feats)})


def build(ovs=(), feats=(), **kw):
    return designs.build(params(ovs, feats, **kw))


def payload(ovs=(), feats=(), **kw):
    return designs.create_box(params(ovs, feats, **kw))


def checks(p):
    return {c["id"]: c for c in p["checks"]}


def outline(d):
    return [s for s in d.segments if s.op == "outline"]


def crease(d, op):
    return [s for s in d.segments if s.op == op]


def flap_tip_y(d, face):
    """The flat y of a flap's free edge, from the face map."""
    f = d.faces.faces[face]
    return f.to_flat((0.0, f.height))[1]


DEPTH = {"kind": "flap_depth", "face": "top_flap_P2", "depth": 3}
CUT_P2 = {"kind": "cut_down", "face": "P2", "cut_by": 3}


# ------------------------------------------------------------------ input and compatibility


def test_overrides_need_a_face_known_fields_and_exactly_one_cut_amount():
    with pytest.raises(OverrideError, match="face"):
        overrides.normalize({"kind": "flap_depth", "depth": 3})
    with pytest.raises(OverrideError, match="kind must be one of"):
        overrides.normalize({"kind": "move_score", "face": "P2"})
    with pytest.raises(OverrideError, match="no field"):
        overrides.normalize({"kind": "remove_flap", "face": "top_flap_P1", "x": 2})
    with pytest.raises(OverrideError, match="exactly one of cut_by and remaining_height"):
        overrides.normalize({"kind": "cut_down", "face": "P2", "cut_by": 2, "remaining_height": 4})
    with pytest.raises(OverrideError, match="exactly one"):
        overrides.normalize({"kind": "cut_down", "face": "P2"})
    with pytest.raises(OverrideError, match="shoulder"):
        overrides.normalize({"kind": "cut_down", "face": "P2", "cut_by": 2, "mode": "u_cut"})
    with pytest.raises(OverrideError, match="only apply to mode u_cut"):
        overrides.normalize({"kind": "cut_down", "face": "P2", "cut_by": 2, "shoulder": 1})
    with pytest.raises(OverrideError, match="angle_deg"):
        overrides.normalize({"kind": "flap_profile", "face": "top_flap_P1", "profile": "tapered", "angle_deg": 60})
    with pytest.raises(OverrideError, match="radius"):
        overrides.normalize({"kind": "flap_profile", "face": "top_flap_P1", "profile": "rounded"})
    u = overrides.normalize({"kind": "cut_down", "face": "P2", "cut_by": 2, "mode": "u_cut", "shoulder": 1})
    assert u["corner_radius"] == overrides.U_CORNER  # the provisional default is stored, so the record says it


def test_batch_upsert_by_id_keeps_ids_and_switches_the_amount():
    ovs, touched = overrides.upsert([], [DEPTH, CUT_P2], None)
    assert [o["id"] for o in ovs] == ["o1", "o2"] and touched == ["o1", "o2"]
    ovs, touched = overrides.upsert(ovs, [{"id": "o2", "remaining_height": 4}], ["o1"])
    assert [o["id"] for o in ovs] == ["o2"] and touched == ["o2"]
    assert ovs[0]["remaining_height"] == 4 and "cut_by" not in ovs[0]
    ovs, _ = overrides.upsert(ovs, [{"kind": "remove_flap", "face": "top_flap_P1"}], None)
    assert ovs[-1]["id"] == "o3"  # ids are never reused
    with pytest.raises(OverrideError, match="no override 'o9'"):
        overrides.upsert(ovs, [{"id": "o9", "depth": 2}], None)
    with pytest.raises(OverrideError, match="is a cut_down"):
        overrides.upsert(ovs, [{"id": "o2", "kind": "remove_flap"}], None)


def test_depth_and_profile_combine_on_one_flap_depth_first():
    d = build(
        [{**DEPTH, "depth": 4}, {"kind": "flap_profile", "face": "top_flap_P2", "profile": "rounded", "radius": 1}]
    )
    f = d.faces.faces["top_flap_P2"]
    assert f.height == pytest.approx(4)
    arcs = [s for s in outline(d) if isinstance(s, Arc)]
    assert len(arcs) == 2 and all(a.radius == pytest.approx(1) for a in arcs)
    assert all(max(a.start[1], a.end[1]) == pytest.approx(flap_tip_y(d, "top_flap_P2")) for a in arcs)


@pytest.mark.parametrize(
    ("first", "second", "why"),
    [
        (DEPTH, {**DEPTH, "depth": 2}, "two flap_depth overrides on top_flap_P2"),
        ({"kind": "remove_flap", "face": "top_flap_P2"}, DEPTH, "top_flap_P2 is removed"),
        (DEPTH, {"kind": "remove_flap", "face": "top_flap_P2"}, "top_flap_P2 is removed"),
        (CUT_P2, DEPTH, "cutting down P2 removes top_flap_P2"),
        (CUT_P2, {**CUT_P2, "cut_by": 1}, "two cut_down overrides on P2"),
        (
            {"kind": "flap_profile", "face": "top_flap_P2", "profile": "tapered", "angle_deg": 5},
            {"kind": "flap_profile", "face": "top_flap_P2", "profile": "rounded", "radius": 1},
            "two flap_profile",
        ),
    ],
)
def test_a_conflicting_override_is_refused_naming_the_first(first, second, why):
    with pytest.raises(OverrideError, match=f"o2 .* conflicts with o1 .*{why}"):
        build([first, second])
    state = new_design(params([first]))
    with pytest.raises(OverrideError, match="conflicts with o1"):
        set_overrides(state, "p1", [second], None)


def test_each_override_declares_what_it_reads_and_writes():
    p = payload([CUT_P2, {"kind": "cut_down", "face": "P4", "cut_by": 2}, DEPTH | {"face": "top_flap_P3"}])
    by = {o["id"]: o for o in p["overrides"]}
    assert "face:top_flap_P2" in by["o1"]["writes"] and "hinge:hinge_P1_P2" in by["o1"]["writes"]
    assert "edge:P1.right" in by["o1"]["writes"] or "edge:P1.left" in by["o1"]["writes"]
    assert "face:glue_lug" in by["o2"]["writes"]
    assert by["o3"]["reads"] == ["face:top_flap_P3", "hinge:hinge_top_flap_P3"]
    assert by["o1"]["removes"] == ["top_flap_P2"]


# ------------------------------------------------------------------ each override


def test_flap_depth_moves_the_tip_and_its_slot_walls_follow():
    plain, d = build(), build([DEPTH])
    assert d.faces.faces["top_flap_P2"].height == pytest.approx(3)
    y0 = d.faces.faces["top_flap_P2"].origin[1]
    assert flap_tip_y(d, "top_flap_P2") == pytest.approx(y0 + 3)
    # The slot walls are the flap's sides: they now end at the new tip, and the neighbours keep theirs.
    tip = flap_tip_y(d, "top_flap_P2")
    assert any(isinstance(s, Line) and s.start[1] == s.end[1] == pytest.approx(tip) for s in outline(d))
    assert flap_tip_y(d, "top_flap_P1") == pytest.approx(flap_tip_y(plain, "top_flap_P1"))
    assert validate(d).ok
    assert d.meta["top_flaps_in"][1] == pytest.approx(3)  # per panel now, never the standard's pair
    assert d.meta["flap_depths_in"]["top_flap_P2"] == pytest.approx(3)


def test_a_tapered_profile_leans_both_sides_and_keeps_a_straight_tip():
    d = build([{"kind": "flap_profile", "face": "top_flap_P1", "profile": "tapered", "angle_deg": 10}])
    f = d.faces.faces["top_flap_P1"]
    slanted = [s for s in outline(d) if isinstance(s, Line) and abs(s.start[0] - s.end[0]) > 0.01]
    hinge_y = f.origin[1]
    slanted = [s for s in slanted if abs(s.start[1] - s.end[1]) > 0.01 and min(s.start[1], s.end[1]) >= hinge_y - 1e-6]
    assert len(slanted) == 2
    lean = math.degrees(
        math.atan2(abs(slanted[0].start[0] - slanted[0].end[0]), abs(slanted[0].start[1] - slanted[0].end[1]))
    )
    assert lean == pytest.approx(10, abs=1e-3)
    assert f.lines["left"].kind == "datum" and f.lines["right"].kind == "datum"  # the sides aren't edges any more
    assert validate(d).ok


def test_a_profile_that_leaves_no_straight_tip_is_stale_and_refused_by_the_tool():
    p = payload([{"kind": "flap_profile", "face": "top_flap_P1", "profile": "rounded", "radius": 6}])
    assert p["overrides"][0]["status"] == "stale" and "straight tip" in p["overrides"][0]["reason"]
    assert checks(p)["override_o1"]["status"] == "stale" and p["overall"] == "fail"


def test_remove_flap_cuts_the_hinge_and_drops_the_face():
    d = build([{"kind": "remove_flap", "face": "top_flap_P3"}])
    fm = d.faces
    assert "top_flap_P3" not in fm.faces and "hinge_top_flap_P3" not in fm.hinges
    assert not crease(d, "hinge_top_flap_P3") and "hinge_top_flap_P3" not in d.ops
    assert fm.selectors["top_flaps"] == ["top_flap_P1", "top_flap_P2", "top_flap_P4"]
    # The hinge line is now a cut along the body score, between the neighbouring slot walls.
    p3 = fm.faces["P3"]
    top = p3.to_flat((0.0, p3.height))[1]
    lo, hi = sorted(x for x, _ in p3.corners_flat()[:2])
    assert any(s.start[1] == s.end[1] == pytest.approx(top) and min(s.start[0], s.end[0]) < lo for s in outline(d))
    assert validate(d).ok
    c = checks(payload([{"kind": "remove_flap", "face": "top_flap_P3"}]))
    assert c["flap_closure_top"]["status"] == "not_applicable" and "top_flap_P3" in c["flap_closure_top"]["message"]
    assert d.meta["top_flaps_in"][2] is None


def test_straight_cut_down_removes_the_top_flap_and_exposes_the_neighbouring_scores():
    plain, d = build(), build([CUT_P2])
    fm = d.faces
    p2 = fm.faces["P2"]
    assert p2.height == pytest.approx(plain.faces.faces["P2"].height - 3)
    assert "top_flap_P2" not in fm.faces and "top_score" not in p2.lines and p2.lines["top"].kind == "cut"
    new_top = p2.to_flat((0.0, p2.height))[1]
    # Both side scores of P2 now stop at its new top; above it, they're cut.
    for hid in ("hinge_P1_P2", "hinge_P2_P3"):
        (seg,) = crease(d, hid)
        assert max(seg.start[1], seg.end[1]) == pytest.approx(new_top)
        x = seg.start[0]
        assert any(
            isinstance(s, Line)
            and s.start[0] == s.end[0] == pytest.approx(x)
            and min(s.start[1], s.end[1]) == pytest.approx(new_top)
            for s in outline(d)
        )
    assert validate(d).ok
    # Neighbours' edges changed although the override didn't name them.
    assert any(k.startswith("P1.") for k in fm.changed) and any(k.startswith("P3.") for k in fm.changed)
    assert d.meta["body_heights_in"]["P2"] == pytest.approx(p2.height)


def test_remaining_height_and_cut_by_give_the_same_cut():
    h = build().faces.faces["P2"].height
    a = build([CUT_P2])
    b = build([{"kind": "cut_down", "face": "P2", "remaining_height": h - 3}])
    assert sorted(map(str, outline(a))) == sorted(map(str, outline(b)))


def test_neighbouring_cut_downs_make_one_skyline():
    d = build([{"kind": "cut_down", "face": "P1", "cut_by": 3}, {"kind": "cut_down", "face": "P2", "cut_by": 2}])
    assert validate(d).ok
    (seg,) = crease(d, "hinge_P1_P2")  # runs up to the lower of the two
    p1 = d.faces.faces["P1"]
    assert max(seg.start[1], seg.end[1]) == pytest.approx(p1.to_flat((0.0, p1.height))[1])


def test_u_cut_keeps_the_shoulders_and_scores():
    u = {"kind": "cut_down", "face": "P2", "cut_by": 3, "mode": "u_cut", "shoulder": 2}
    plain, d = build(), build([u])
    p2 = d.faces.faces["P2"]
    assert p2.height == pytest.approx(plain.faces.faces["P2"].height)  # the shoulders stand full height
    for hid in ("hinge_P1_P2", "hinge_P2_P3"):
        assert crease(d, hid)[0].length == pytest.approx(crease(plain, hid)[0].length)
    arcs = [s for s in outline(d) if isinstance(s, Arc)]
    assert len(arcs) == 2 and all(a.radius == pytest.approx(0.25) for a in arcs)
    assert p2.lines["u_bottom"].start[1] == pytest.approx(p2.height - 3)
    assert "top_flap_P2" not in d.faces.faces and validate(d).ok
    sq = build([{**u, "corner_radius": 0}])
    assert not [s for s in outline(sq) if isinstance(s, Arc)]


def test_too_big_a_cut_or_shoulder_is_stale():
    p = payload([{"kind": "cut_down", "face": "P2", "cut_by": 20}])
    assert p["overrides"][0]["status"] == "stale" and "must stay" in p["overrides"][0]["reason"]
    p = payload([{"kind": "cut_down", "face": "P2", "cut_by": 2, "mode": "u_cut", "shoulder": 7}])
    assert p["overrides"][0]["status"] == "stale" and "opening" in p["overrides"][0]["reason"]


@pytest.mark.parametrize("style", STYLES)
def test_every_override_kind_validates_on_every_slotted_standard(style):
    flaps = [] if style == "tube-glued" else [None]
    face = "bottom_flap_P1" if style == "hsc-gl" else "top_flap_P1"
    sets = [
        [{"kind": "cut_down", "face": "P2", "cut_by": 2}],
        [{"kind": "cut_down", "face": "P1", "cut_by": 2}, {"kind": "cut_down", "face": "P4", "cut_by": 3}],
        [{"kind": "cut_down", "face": "P3", "cut_by": 2, "mode": "u_cut", "shoulder": 2}],
        [{"kind": "cut_down", "face": "P4", "cut_by": 2, "mode": "u_cut", "shoulder": 1, "corner_radius": 0}],
    ]
    if flaps:
        sets += [
            [{"kind": "flap_depth", "face": face, "depth": 2}],
            [{"kind": "flap_profile", "face": face, "profile": "tapered", "angle_deg": 8}],
            [{"kind": "remove_flap", "face": face}],
        ]
    for ovs in sets:
        p = payload(ovs, style=style)
        assert all(o["status"] == "ok" for o in p["overrides"]), (style, ovs, p["overrides"])
        assert validate(build(ovs, style=style)).ok
        assert not [c for c in p["checks"] if c["status"] == "fail"], (style, ovs)


# ------------------------------------------------------------------ the glue lug and the flap checks


def test_cutting_down_p4_trims_the_lug_and_reapplies_its_tapers():
    d = build([{"kind": "cut_down", "face": "P4", "cut_by": 3}])
    lug, p4 = d.faces.faces["glue_lug"], d.faces.faces["P4"]
    assert lug.height == pytest.approx(p4.height)
    top = p4.to_flat((0.0, p4.height))[1]
    free_x = min(x for x, _ in lug.polygon)
    # The taper: from half a slot past the glue score at the new top, down 1/4 in at the free end.
    assert any(
        isinstance(s, Line)
        and {round(s.start[1], 6), round(s.end[1], 6)} == {round(top, 6), round(top - 0.25, 6)}
        and min(s.start[0], s.end[0]) == pytest.approx(free_x)
        for s in outline(d)
    )
    (glue,) = crease(d, "hinge_glue")
    assert max(glue.start[1], glue.end[1]) == pytest.approx(top)
    c = checks(payload([{"kind": "cut_down", "face": "P4", "cut_by": 3}]))
    assert c["glue_lug_length"]["status"] == "pass"


def test_a_lug_under_two_inches_warns_and_one_too_short_for_its_tapers_is_stale():
    h = build().faces.faces["P4"].height
    c = checks(payload([{"kind": "cut_down", "face": "P4", "remaining_height": 1.5}]))
    assert c["glue_lug_length"]["status"] == "warn" and "under 2 in" in c["glue_lug_length"]["message"]
    del h
    p = payload([{"kind": "cut_down", "face": "P4", "remaining_height": 0.5}])
    assert p["overrides"][0]["status"] == "stale" and "tapers" in p["overrides"][0]["reason"]


def test_reg_gli_ext_cut_down_p4_removes_the_upper_lug_extension():
    p = payload([{"kind": "cut_down", "face": "P4", "cut_by": 3}], style="reg-gli-ext")
    d = build([{"kind": "cut_down", "face": "P4", "cut_by": 3}], style="reg-gli-ext")
    assert "glue_lug_ext_top" not in d.faces.faces and "glue_lug_ext_bottom" in d.faces.faces
    assert not crease(d, "hinge_lug_ext_top") and crease(d, "hinge_lug_ext_bottom")
    assert "glue_lug_ext_top" in p["overrides"][0]["removes"]
    assert validate(d).ok


def test_cutting_down_p1_warns_the_lug_has_nothing_to_land_on():
    c = checks(payload([{"kind": "cut_down", "face": "P1", "cut_by": 3}]))
    assert c["glue_lug_landing"]["status"] == "warn" and "nothing to land on" in c["glue_lug_landing"]["message"]
    # Cut both the same: the lug is trimmed with P4 and lands fully again.
    c = checks(
        payload([{"kind": "cut_down", "face": "P1", "cut_by": 3}, {"kind": "cut_down", "face": "P4", "cut_by": 3}])
    )
    assert c["glue_lug_landing"]["status"] == "pass"
    d = build([{"kind": "cut_down", "face": "P1", "cut_by": 3}])
    (landing,) = [k for k in d.faces.faces["P1"].keepouts if k.kind == "glue_landing"]
    assert landing.rect[3] == pytest.approx(d.faces.faces["P1"].height)


def test_removing_p1s_top_flap_on_reg_gli_ext_warns_the_extension_has_no_landing():
    c = checks(payload([{"kind": "remove_flap", "face": "top_flap_P1"}], style="reg-gli-ext"))
    assert (
        c["glue_lug_landing"]["status"] == "warn"
        and "extension has nothing to land on" in c["glue_lug_landing"]["message"]
    )
    plain = checks(payload([{"kind": "remove_flap", "face": "top_flap_P1"}]))
    assert "glue_lug_landing" in plain and plain["glue_lug_landing"]["status"] == "pass"


def test_flap_checks_fold_flat_minimum_and_overlap():
    c = checks(payload([{"kind": "flap_depth", "face": "top_flap_P1", "depth": 12}]))
    assert c["flap_fold_top_flap_P1"]["status"] == "warn" and "won't fold flat" in c["flap_fold_top_flap_P1"]["message"]
    assert (
        c["flap_overlap_top"]["status"] == "warn" and "top_flap_P1 and top_flap_P3" in c["flap_overlap_top"]["message"]
    )
    c = checks(payload([{"kind": "flap_depth", "face": "top_flap_P2", "depth": "3/4"}]))
    assert c["flap_min_top_flap_P2"]["status"] == "warn"
    assert c["flap_fold_top_flap_P2"]["status"] == "pass" and c["flap_overlap_top"]["status"] == "pass"
    # Overlap is only a regular style's concern.
    c = checks(
        payload([{"kind": "flap_depth", "face": "top_flap_P1", "depth": 9}], options={"top_flaps": "full_overlap"})
    )
    assert "flap_overlap_top" not in c


def test_flap_rows_keep_their_overlap_bands_from_each_flaps_own_depth():
    plain = build()
    d = build([{"kind": "flap_depth", "face": "top_flap_P1", "depth": 9}])
    band = [k for k in d.faces.faces["top_flap_P1"].keepouts if k.kind == "overlap_band"]
    assert band and not [k for k in plain.faces.faces["top_flap_P1"].keepouts if k.kind == "overlap_band"]
    # Untouched rows keep exactly the standard's keep-outs.
    for fid in ("bottom_flap_P1", "bottom_flap_P2"):
        assert d.faces.faces[fid].keepouts == plain.faces.faces[fid].keepouts


# ------------------------------------------------------------------ dependent features, staleness and export

HH_TOP = {
    "kind": "handhole",
    "placement": {"on": "P2", "x": "centred", "y": {"from": "top_score", "to": "near_edge", "distance": 1.5}},
}
VENT_SIDE = {
    "kind": "vent",
    "placement": {"on": "P1", "y": "centred", "x": {"from": "right", "to": "near_edge", "distance": 1}},
}
VENT_BOTTOM = {
    "kind": "vent",
    "placement": {"on": "P3", "x": "centred", "y": {"from": "bottom_score", "to": "near_edge", "distance": 1}},
}


def _vent_side():
    """A vent on P1 measured from its score with P2 (left or right, whichever it is)."""
    fm = build().faces
    p1, p2 = fm.faces["P1"], fm.faces["P2"]
    side = overrides._side_toward(p1, p2)
    return {**VENT_SIDE, "placement": {**VENT_SIDE["placement"], "x": {**VENT_SIDE["placement"]["x"], "from": side}}}


def test_features_whose_references_an_override_removes_or_changes_go_stale_and_ghost():
    state = new_design(params(feats=[]))
    state, _, _ = set_features(state, "p1", [HH_TOP, _vent_side(), VENT_BOTTOM], None)
    state, _, _ = set_overrides(state, "p1", [CUT_P2], None)
    store = DesignStore()
    p = store.payload(state)
    feats = {f["id"]: f for f in p["parts"][0]["features"]}
    assert feats["f1"]["status"] == "stale" and "top_score" in feats["f1"]["reason"]  # its reference is gone
    assert feats["f2"]["status"] == "stale" and "changed by override o1" in feats["f2"]["reason"]  # on a face not named
    assert feats["f3"]["status"] == "ok"  # measured from a score the cut doesn't touch
    c = checks(p["parts"][0])
    assert c["feature_f1"]["status"] == "stale" and c["feature_f2"]["status"] == "stale" and p["overall"] == "fail"
    d = store.dieline(state)
    ghosts = {d.extras["tags"][s]["feature_id"] for s in d.segments if d.extras["tags"].get(s, {}).get("stale")}
    assert ghosts == {"f1", "f2"}  # never silently dropped: drawn ghosted where they were
    assert all(s.type == T.ANNOTATION for s in d.segments if d.extras["tags"].get(s, {}).get("stale"))


def test_a_stale_feature_blocks_export_naming_it_until_rebound(tmp_path):
    state = new_design(params(feats=[_vent_side()]))
    state, _, _ = set_overrides(state, "p1", [CUT_P2], None)
    part = state.part("p1")
    with pytest.raises(designs.DesignCheckFailed, match="vent f1 is stale"):
        exports.export(part.params, tmp_path, "job")
    # Placing it again (same id, same placement) rebinds it to the changed edge.
    state, _, _ = set_features(state, "p1", [{"id": "f1"}], None)
    assert state.part("p1").params.features[0]["bound_refs"]
    p = DesignStore().payload(state)
    assert p["parts"][0]["features"][0]["status"] == "ok"
    out = exports.export(state.part("p1").params, tmp_path, "job")
    assert out["files"]
    # Taking the override away changes the edge back: stale again until placed again.
    state, _, _ = set_overrides(state, "p1", None, ["o1"])
    p = DesignStore().payload(state)
    assert (
        p["parts"][0]["features"][0]["status"] == "stale" and "no longer does" in p["parts"][0]["features"][0]["reason"]
    )


def test_a_stale_override_blocks_export(tmp_path):
    bad = params([{"kind": "flap_depth", "face": "top_flap_P9", "depth": 3}])
    with pytest.raises(designs.DesignCheckFailed, match="override o1"):
        exports.export(bad, tmp_path, "job")


def test_features_set_with_the_overrides_in_one_call_are_bound_and_fine():
    state = new_design(params([CUT_P2], [_vent_side()]))
    p = DesignStore().payload(state)
    assert p["parts"][0]["features"][0]["status"] == "stale"  # given raw, it wasn't placed against the change
    base = params([CUT_P2])
    from dieline_engine.designstore import with_features

    bound, _ = with_features(base, [_vent_side()], None)
    assert designs.create_box(bound)["features"][0]["status"] == "ok"


def test_artwork_measured_from_a_changed_edge_goes_stale_too():
    from dieline_engine.designstore import set_artwork

    art = {
        "kind": "shape",
        "shape": "circle",
        "diameter": 1,
        "placement": {"on": "P2", "x": "centred", "y": {"from": "top_score", "to": "near_edge", "distance": 1}},
    }
    state = new_design(params())
    state, _, _ = set_artwork(state, "p1", [art], None)
    state, _, _ = set_overrides(state, "p1", [CUT_P2], None)
    p = DesignStore().payload(state)
    (a,) = [f for f in p["parts"][0]["features"] if f["id"] == "a1"]
    assert a["status"] == "stale"


def test_a_resize_keeps_overrides_and_leaves_one_that_no_longer_fits_stale():
    state = new_design(params([{"kind": "cut_down", "face": "P2", "cut_by": 6}]))
    small = BoxParams.model_validate({**state.part("p1").params.model_dump(), "depth": 4})
    state2 = update_part(state, "p1", small)  # the resize itself succeeds
    p = DesignStore().payload(state2)
    assert p["parts"][0]["overrides"][0]["status"] == "stale" and p["overall"] == "fail"
    big = BoxParams.model_validate({**state.part("p1").params.model_dump(), "depth": 12})
    p = DesignStore().payload(update_part(state, "p1", big))
    assert p["parts"][0]["overrides"][0]["status"] == "ok"
    # A style change that takes the face away: stale, not a crash.
    tube = BoxParams.model_validate({**state.part("p1").params.model_dump(), "style": "tube-glued", "options": {}})
    tube = BoxParams.model_validate({**tube.model_dump(), "overrides": [DEPTH]})
    assert designs.create_box(tube)["overrides"][0]["status"] == "stale"


# ------------------------------------------------------------------ labelling and the record


def test_the_name_record_and_calibration_note_list_the_overrides(tmp_path):
    p = payload([CUT_P2, DEPTH | {"face": "top_flap_P3"}])
    assert "modified (P2 cut down by 3; top_flap_P3 depth 3)" in p["name"]
    c = checks(p)
    assert c["calibration"]["status"] == "warn" and "modified from REG-GLIO-NX" in c["calibration"]["message"]
    assert c["overrides"]["status"] == "info"
    assert p["summary"]["modified_from"] == "REG-GLIO-NX"
    out = exports.export(params([CUT_P2]), tmp_path, "job")
    import json

    record = json.loads((tmp_path / "job.dieline.json").read_text(encoding="utf-8"))
    part = record["parts"][0]
    assert part["params"]["overrides"][0]["kind"] == "cut_down"
    assert part["summary"]["overrides"][0]["summary"] == "P2 cut down by 3"
    assert "modified" in part["name"]
    assert out["files"]


def test_a_part_without_overrides_reads_exactly_as_before():
    plain = BoxParams.model_validate(BOX)
    assert "overrides" not in plain.model_dump()
    p = designs.create_box(plain)
    assert "overrides" not in p and "modified_from" not in p["summary"]
    assert "formulas copied from" in checks(p)["calibration"]["message"]


def test_overrides_reopen_from_a_job_record(tmp_path):
    exports.export(params([CUT_P2]), tmp_path, "job")
    import json

    record = json.loads((tmp_path / "job.dieline.json").read_text(encoding="utf-8"))
    opened = exports.open_job(record, "regenerate")
    text = json.dumps(opened)
    assert "P2 cut down by 3" in text


# ------------------------------------------------------------------ the agent's tool


def _agent(tmp_path):
    from dieline_engine import agent as agent_mod
    from dieline_engine.settings import SettingsStore

    ag = agent_mod.Agent(SettingsStore(tmp_path / "settings.json"), lambda e: None)
    s = agent_mod.Session("s1", turns=1)
    t = agent_mod.Turn("s1", 1, [], None)
    s.active = t
    ag.sessions["s1"] = s
    return ag, t


def test_set_overrides_tool_upserts_through_the_revision_pipeline(tmp_path):
    from dieline_engine.agent import SYSTEM_PROMPT, TOOL_KEYS, tools_for
    from dieline_engine.settings import Settings

    names = {t["name"]: t for t in tools_for(Settings())}
    assert "set_overrides" in names and "overrides" in names["create_box"]["input_schema"]["properties"]
    assert "overrides" in names["update_part"]["input_schema"]["properties"] and "overrides" in TOOL_KEYS["update_part"]
    item = names["set_overrides"]["input_schema"]["properties"]["items"]["items"]
    for banned in ("points", "x", "y", "line", "coordinates", "start", "end"):
        assert banned not in item["properties"]
    assert "set_overrides" in SYSTEM_PROMPT and "Read-back after any override change" in SYSTEM_PROMPT

    ag, t = _agent(tmp_path)
    out = ag._dispatch(t, "create_box", {**BOX, "overrides": [DEPTH | {"face": "top_flap_P3"}]}, "c1")
    assert out["overrides"][0]["id"] == "o1" and out["overrides"][0]["status"] == "ok"
    rev = out["revision"]
    out = ag._dispatch(t, "set_overrides", {"items": [CUT_P2]}, "c2")
    assert [o["id"] for o in out["overrides"]] == ["o1", "o2"] and out["revision"] == rev + 1
    # A conflict is refused naming the first; nothing changes.
    with pytest.raises(OverrideError, match="conflicts with o2"):
        ag._dispatch(t, "set_overrides", {"items": [{"kind": "remove_flap", "face": "top_flap_P2"}]}, "c3")
    # One that can't apply is refused too (the previous revision stays).
    with pytest.raises(ValueError, match="can't be applied"):
        ag._dispatch(t, "set_overrides", {"items": [{"kind": "cut_down", "face": "P4", "cut_by": 40}]}, "c4")
    assert ag.store.current("s1").revision == rev + 1
    out = ag._dispatch(t, "set_overrides", {"remove": ["o1"], "dry_run": True}, "c5")
    assert out["dry_run"] and [o["id"] for o in out["overrides"]] == ["o2"]
    assert ag.store.current("s1").revision == rev + 1
    # A resize carries override and feature changes in the same call; the resize itself succeeds.
    out = ag._dispatch(
        t,
        "update_part",
        {"depth": 10, "overrides": {"items": [{"id": "o2", "cut_by": 4}]}, "features": [VENT_BOTTOM]},
        "c6",
    )
    by = {o["id"]: o for o in out["overrides"]}
    assert by["o2"]["values_in"]["cut_by"] == pytest.approx(4) and out["features"][0]["status"] == "ok"


def _ghosts(d, fid):
    return [
        s for s in d.segments if d.extras["tags"].get(s, {}).get("stale") and d.extras["tags"][s]["feature_id"] == fid
    ]


@pytest.mark.parametrize(
    ("notch", "cut"),
    [
        # Its reference is gone: P1's top score goes with a cut-down of P1.
        (
            {
                "kind": "notch",
                "on": "P1",
                "edge": "free_edge",
                "shape": "half_circle",
                "width": 1,
                "along": {"from": "top_score", "to": "centre", "distance": 2},
            },
            {"kind": "cut_down", "face": "P1", "cut_by": 3},
        ),
        # Its face is gone: cutting P2 down removes P2's top flap.
        (
            {
                "kind": "notch",
                "on": "top_flap_P2",
                "edge": "free_edge",
                "shape": "v",
                "width": 1,
                "depth": "1/2",
                "along": "centred",
            },
            CUT_P2,
        ),
    ],
)
def test_a_stale_notch_is_ghosted_where_it_was(notch, cut):
    state = new_design(params())
    state, _, _ = set_features(state, "p1", [notch], None)
    plain = DesignStore().dieline(state)
    state, _, _ = set_overrides(state, "p1", [cut], None)
    d = DesignStore().dieline(state)
    assert d.extras["features"][0].status == "stale"
    ghosts = _ghosts(d, "f1")
    assert ghosts and all(s.type == T.ANNOTATION for s in ghosts)
    # Exactly where the notch was cut before the override.
    cut_then = [s for s in plain.segments if plain.extras["tags"].get(s, {}).get("feature_id") == "f1"]
    assert sorted((round(s.start[0], 4), round(s.start[1], 4)) for s in ghosts) == sorted(
        (round(s.start[0], 4), round(s.start[1], 4)) for s in cut_then
    )


def test_a_feature_on_a_removed_face_is_ghosted_too():
    vent = {"kind": "vent", "placement": {"on": "top_flap_P2", "x": "centred", "y": "centred"}}
    state = new_design(params())
    state, _, _ = set_features(state, "p1", [vent], None)
    state, _, _ = set_overrides(state, "p1", [CUT_P2], None)
    d = DesignStore().dieline(state)
    assert d.extras["features"][0].status == "stale" and _ghosts(d, "f1")


def test_a_changed_reference_ghosts_the_feature_where_it_was_placed():
    """P2's top is still there after a cut-down, but it's the cut edge now, not the score: the ghost
    sits 1 in below the old top score, not below the new edge."""
    vent = {
        "kind": "vent",
        "diameter": 1,
        "placement": {"on": "P2", "x": "centred", "y": {"from": "top", "to": "near_edge", "distance": 1}},
    }
    state = new_design(params())
    state, _, _ = set_features(state, "p1", [vent], None)
    plain = DesignStore().dieline(state)
    state, _, _ = set_overrides(state, "p1", [CUT_P2], None)
    d = DesignStore().dieline(state)
    f = d.extras["features"][0]
    assert f.status == "stale" and "changed by override o1" in f.reason
    (g,) = _ghosts(d, "f1")
    (was,) = [s for s in plain.segments if plain.extras["tags"].get(s, {}).get("feature_id") == "f1"]
    assert g.center == pytest.approx(was.center)


def test_the_catalog_lists_the_overrides_provisional_limits():
    cat = designs.catalog()["overrides"]
    assert set(cat["kinds"]) == set(overrides.KINDS)
    assert "1/2 in" in cat["provisional"]["min_remaining"] and "U-cut" in cat["provisional"]["u_corner"]
    p = payload([{"kind": "cut_down", "face": "P2", "cut_by": 20}])
    assert "provisional" in p["overrides"][0]["reason"]


# ------------------------------------------------------------------ the other slotted standards, telescopes and builder parts


@pytest.mark.parametrize("style", ["reg-taped", "rsc-gs-nx", "reg-gli-ext-2pc"])
def test_overrides_come_free_on_the_other_slotted_standards(style):
    fm = build(style=style).faces
    bodies = [f for f in fm.selectors["body_panels"]]
    flap = next(f.id for f in fm.faces.values() if f.kind == "flap")
    sets = [[{"kind": "cut_down", "face": b, "cut_by": 2}] for b in bodies]
    sets += [
        [{"kind": "cut_down", "face": a, "cut_by": 2}, {"kind": "cut_down", "face": b, "cut_by": 3}]
        for a, b in zip(bodies, bodies[1:])
    ]
    sets += [
        [{"kind": "cut_down", "face": bodies[-1], "cut_by": 2, "mode": "u_cut", "shoulder": 1}],
        [
            {"kind": "flap_depth", "face": flap, "depth": 2},
            {"kind": "flap_profile", "face": flap, "profile": "rounded", "radius": "1/2"},
        ],
        [{"kind": "remove_flap", "face": flap}],
    ]
    for ovs in sets:
        p = payload(ovs, style=style)
        assert all(o["status"] == "ok" for o in p["overrides"]), (style, ovs)
        assert validate(build(ovs, style=style)).ok, (style, ovs)
        assert not [c for c in p["checks"] if c["status"] == "fail"], (style, ovs)


def test_a_taped_box_cuts_down_to_either_free_edge_and_has_no_lug_to_trim():
    d = build([{"kind": "cut_down", "face": "P4", "cut_by": 2}], style="reg-taped")
    p4 = d.faces.faces["P4"]
    free = p4.to_flat(p4.lines["free_edge"].start)[0]
    top = p4.to_flat((0.0, p4.height))[1]
    # The free edge runs straight up to the new top: no spike back up to the old one.
    assert max(
        max(s.start[1], s.end[1]) for s in outline(d) if s.start[0] == s.end[0] == pytest.approx(free)
    ) == pytest.approx(top)
    c = checks(payload([{"kind": "cut_down", "face": "P4", "cut_by": 2}], style="reg-taped"))
    assert c["glue_lug"]["status"] == "not_applicable"


def test_the_two_piece_half_blank_trims_the_lug_on_the_panel_it_hangs_on():
    lug_panel = build(style="reg-gli-ext-2pc").faces.faces["glue_lug"].parent
    d = build([{"kind": "cut_down", "face": lug_panel, "cut_by": 2}], style="reg-gli-ext-2pc")
    assert d.faces.faces["glue_lug"].height == pytest.approx(d.faces.faces[lug_panel].height)
    assert "glue_lug_ext_top" not in d.faces.faces and validate(d).ok


@pytest.mark.parametrize("style", ["tel-body-side-sl", "tel-lid-side-sl"])
def test_telescope_parts_refuse_overrides_with_the_reason(style):
    fm = build(style=style).faces
    wall = next(f for f in fm.selectors["body_panels"])
    p = payload([{"kind": "cut_down", "face": wall, "cut_by": 1}], style=style)
    assert p["overrides"][0]["status"] == "stale" and "slotted styles" in p["overrides"][0]["reason"]
    state = new_design(params(style=style))
    ag_state, _, touched = set_overrides(state, "p1", [{"kind": "cut_down", "face": wall, "cut_by": 1}], None)
    from dieline_engine.designstore import refuse_stale_overrides

    with pytest.raises(ValueError, match="slotted styles"):
        refuse_stale_overrides(DesignStore().payload(ag_state), "p1", touched)


def test_builder_parts_take_no_overrides():
    from dieline_engine.builder import BuilderParams
    from dieline_engine.designstore import with_overrides

    structure = {
        "units": "in",
        "flute": "y",
        "dims": {"L": 12, "W": 8, "D": 3},
        "root": {"name": "base", "w": "L", "h": "W", "dims": "inside"},
        "attach": [{"to": "base", "edge": "back", "name": "wall_back", "depth": "D"}],
    }
    bp = BuilderParams(board="32 B KR", structure=structure)
    assert "overrides" not in designs.create_box(bp)  # builder parts build exactly as before
    with pytest.raises(ValueError, match="standard box parts only"):
        with_overrides(bp, [{"kind": "remove_flap", "face": "wall_back"}], None)
