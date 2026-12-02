"""The 3D fold preview (fold3d.py): hinge transforms, the folded inside size, holes, the
folding order, partitions' assembled sets, the RPC and the agent's folded picture."""

import io
import json
import math

import pytest

from dieline_engine import designs, fold3d, render
from dieline_engine import partitions as P
from dieline_engine.designs import BoxParams
from dieline_engine.faces import Face, FaceMap, Hinge
from dieline_engine.geometry import Dieline

RSC = {"style": "reg-glio-nx", "length": 12, "width": 10, "depth": 8, "units": "in", "board": "32 B KR"}


def scene(**kw):
    params = BoxParams.model_validate({**RSC, **kw})
    return designs.fold_scene(params)


def close(a, b, tol=1e-6):
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


# ------------------------------------------------------------------ the maths


def test_rotations_compose_and_undo():
    pivot, axis = (1.0, 2.0, -0.0625), (0.0, 1.0, 0.0)
    r90 = fold3d.rotation(pivot, axis, 90)
    assert close(fold3d.mat_mul(r90, fold3d.rotation(pivot, axis, -90)), fold3d.IDENTITY)
    assert close(fold3d.mat_mul(r90, r90), fold3d.rotation(pivot, axis, 180))
    assert close(fold3d.apply(r90, pivot), pivot)  # the hinge line stays put
    # Right-handed about +y: +x goes to -z.
    assert close(fold3d.apply_dir(r90, (1.0, 0.0, 0.0)), (0.0, 0.0, -1.0))


def test_step_progress_runs_each_step_in_turn():
    assert [fold3d.step_progress(0.5, k, 4) for k in range(4)] == [1.0, 1.0, 0.0, 0.0]
    assert fold3d.step_progress(0.375, 1, 4) == 0.5
    assert fold3d.step_progress(0.0, 0, 0) == 1.0  # nothing to fold


# ------------------------------------------------------------------ the RSC folds closed


def test_rsc_folded_to_90_is_a_closed_rectangle_of_the_inside_size():
    sc = scene()
    m = fold3d.transforms(sc, 1.0, shown=False)
    faces = {f["id"]: f for f in sc["faces"]}
    cal, il = sc["caliper"], sc["il"]
    assert sc["root"] == "P1" and close(m["P1"], fold3d.IDENTITY)
    normals = {p: fold3d.apply_dir(m[p], (0.0, 0.0, 1.0)) for p in ("P1", "P2", "P3", "P4")}
    # Each wall turns 90 degrees from the last; P3 faces P1 and P4 faces P2.
    for a, b in (("P1", "P2"), ("P2", "P3"), ("P3", "P4"), ("P4", "P1")):
        assert abs(fold3d.dot(normals[a], normals[b])) < 1e-9
    assert close(normals["P3"], tuple(-x for x in normals["P1"]))
    assert close(normals["P4"], tuple(-x for x in normals["P2"]))
    # Inside surfaces: P1 at z = 0, P3 the length away; P2 and P4 the width apart.
    inside = {p: [fold3d.apply(m[p], (x, y, 0.0)) for x, y in faces[p]["outline"]] for p in normals}
    z3 = {round(q[2], 9) for q in inside["P3"]}
    assert len(z3) == 1 and abs(z3.pop() - 12) < 1e-9  # P2A = L: 12 between P1 and P3
    x2 = {round(q[0], 9) for q in inside["P2"]}
    x4 = {round(q[0], 9) for q in inside["P4"]}
    assert len(x2) == len(x4) == 1 and abs(abs(x2.pop() - x4.pop()) - 10) < 1e-9
    # The corners meet: P4's far (glue score) edge reaches P1, IL past its inside surface (mid-board).
    glue = [fold3d.apply(m["P4"], (h["start"][0], h["start"][1], 0.0)) for h in sc["hinges"] if h["id"] == "hinge_glue"]
    assert abs(glue[0][2] - (-il)) < 1e-9
    # The measurement agrees, and says how it measured.
    meas = sc["measured"]
    assert meas["inside_in"]["length"] == pytest.approx(12) and meas["inside_in"]["width"] == pytest.approx(10)
    assert meas["difference_in"]["length"] == pytest.approx(0) and meas["difference_in"]["width"] == pytest.approx(0)
    assert meas["open"] == [] and "inside surfaces" in meas["how"]
    assert cal == 0.125


@pytest.mark.parametrize(("board", "loss"), [("32 B KR", 0.0), ("32 C KR", 1 / 16), ("48 BC KR", 1 / 16)])
def test_the_inside_reads_the_boards_il(board, loss):
    # The standards size P2/P3 as raw + CAL; folded, each loses IL at both scores (the geometry contract).
    meas = scene(board=board)["measured"]["inside_in"]
    assert meas["length"] == pytest.approx(12 - loss) and meas["width"] == pytest.approx(10 - loss)


def test_open_ends_are_measured_to_the_open_edge():
    tube = designs.fold_scene(BoxParams.model_validate({**RSC, "style": "tube-glued"}))["measured"]
    assert tube["open"] == ["up"] and tube["inside_in"]["depth"] == pytest.approx(8)
    hsc = designs.fold_scene(BoxParams.model_validate({**RSC, "style": "hsc-gl"}))
    assert hsc["measured"]["open"] == ["up"]
    # A tray's up is away from its flaps: flat -y.
    assert close(hsc["up"], (0.0, -1.0, 0.0))


def test_folding_order_and_the_flaps_over_flaps():
    sc = scene()
    by_child = {h["child"]: h for h in sc["hinges"]}
    steps = [{by_id["child"] for by_id in sc["hinges"] if by_id["id"] in s} for s in sc["steps"]]
    assert steps[0] == {"P2", "P3", "P4", "glue_lug"}
    assert steps[1:] == [
        {"bottom_flap_P1", "bottom_flap_P3"},
        {"bottom_flap_P2", "bottom_flap_P4"},
        {"top_flap_P1", "top_flap_P3"},
        {"top_flap_P2", "top_flap_P4"},
    ]
    # Outer flaps are shown tilted just enough to clear the inner ones; they still measure at 90.
    outer = by_child["top_flap_P2"]
    assert outer["layer"] == 1 and outer["target_angle"] == 90 and 85 < outer["shown_angle"] < 90
    assert by_child["top_flap_P1"]["shown_angle"] == 90
    # The glue lug is lifted onto P1's inside when shown, not drawn inside P1's board.
    m = fold3d.transforms(sc, 1.0)
    lug = next(f for f in sc["faces"] if f["id"] == "glue_lug")
    zs = [fold3d.apply(m["glue_lug"], (x, y, z))[2] for x, y in lug["outline"] for z in (0.0, -sc["caliper"])]
    assert min(zs) == pytest.approx(0) and max(zs) == pytest.approx(sc["caliper"])


def test_flat_at_zero():
    sc = scene()
    for fid, mat in fold3d.transforms(sc, 0.0).items():
        assert close(mat, fold3d.IDENTITY), fid


def test_hinges_carry_fold_sign_and_target_angle_from_the_face_map():
    d = designs.build(BoxParams.model_validate(RSC))
    h = d.faces.hinges["hinge_P1_P2"]
    assert (h.fold_sign, h.target_angle) == ("crease", 90.0)
    assert d.faces.to_dict()["hinges"][0]["fold_sign"] == "crease"


def _two_face_map(fold_sign: str, angle: float, sequence=None) -> tuple[FaceMap, Dieline]:
    base = Face(
        "base", "base", "base", 4, 4, (0.0, 0.0), (1.0, 0.0), (0.0, 1.0), polygon=[(0, 0), (4, 0), (4, 4), (0, 4)]
    )
    wall = Face(
        "wall", "panel", "panel", 4, 2, (0.0, 4.0), (1.0, 0.0), (0.0, 1.0), polygon=[(0, 4), (4, 4), (4, 6), (0, 6)]
    )
    wall.parent, wall.hinge = "base", "h1"
    # The axis runs -x so the wall (at +y) is on its left: either direction must work.
    hinge = Hinge("h1", "base", "wall", (4.0, 4.0), (0.0, 4.0), 1 / 16, 1 / 16, fold_sign, angle)
    fm = FaceMap({"base": base, "wall": wall}, {"h1": hinge}, sequence=sequence)
    return fm, Dieline("t", "in")


@pytest.mark.parametrize(("sign", "up"), [("crease", 1.0), ("reverse_crease", -1.0)])
def test_builder_hinges_fold_toward_their_sign(sign, up):
    fm, d = _two_face_map(sign, 60)
    d.faces = fm
    sc = fold3d.fold_scene(BoxParams.model_validate(RSC), d)
    h = sc["hinges"][0]
    assert h["target_angle"] == 60 and h["fold_sign"] == sign
    m = fold3d.transforms(sc, 1.0)
    tip = fold3d.apply(m["wall"], (2.0, 6.0, 0.0))
    assert tip[2] * up > 0  # toward the inside (+z on an inside-up drawing) for a crease
    n = fold3d.apply_dir(m["wall"], (0.0, 0.0, 1.0))
    assert math.degrees(math.acos(max(-1, min(1, n[2])))) == pytest.approx(60)
    # A lying root: the inside is up and its front edge toward the viewer.
    assert close(sc["up"], (0.0, 0.0, 1.0)) and close(sc["front"], (0.0, -1.0, 0.0))


def test_a_face_map_sequence_orders_the_steps():
    fm, d = _two_face_map("crease", 90, sequence=["wall"])
    d.faces = fm
    sc = fold3d.fold_scene(BoxParams.model_validate(RSC), d)
    assert sc["steps"] == [["h1"]]


def test_holes_from_features_and_artwork_are_on_their_faces():
    hh = {
        "kind": "handhole",
        "placement": {"on": "end_panels", "x": "centred", "y": {"from": "top_score", "to": "near_edge", "distance": 2}},
    }
    star = {
        "kind": "shape",
        "shape": "star",
        "points": 5,
        "diameter": 3,
        "placement": {"on": "P2", "x": "centred", "y": "centred"},
    }
    sc = scene(features=[hh], artwork=[star])
    holes = {f["id"]: len(f["holes"]) for f in sc["faces"] if f["holes"]}
    assert holes == {"P1": 1, "P2": 1, "P3": 1}
    hole = next(f for f in sc["faces"] if f["id"] == "P1")["holes"][0]
    assert fold3d._area(hole) < 0  # clockwise, as a hole


# ------------------------------------------------------------------ partitions


def test_a_partition_piece_has_its_slotted_outline_and_the_assembled_set():
    sp = P.spec_from_inputs("box_cells", {"length": 16, "width": 12, "depth": 8, "cells_long": 4, "cells_short": 3})
    plan = P.plan_set(sp)
    piece = plan.pieces[0]
    params = P.PartitionParams(board=piece.board, role=piece.role, set=sp)
    sc = designs.fold_scene(params)
    assert sc["kind"] == "partition" and sc["hinges"] == [] and sc["steps"] == []
    assert len(sc["faces"][0]["outline"]) > 4  # the slots are in the outline
    asm = sc["assembly"]
    assert sum(len(p["transforms"]) for p in asm["pieces"]) == sum(p.quantity for p in plan.pieces)
    # Crossed at the slots: a long piece's slot centre lands on a short piece's wall position.
    long = next(p for p in asm["pieces"] if p["axis"] == "long")
    short_x = {round(x, 6) for x in plan.positions_long}
    for m in long["transforms"]:
        for c in long["crossings"]:
            assert round(fold3d.apply(tuple(m), (c, 0.0, 0.0))[0], 6) in short_x
    short = next(p for p in asm["pieces"] if p["axis"] == "short")
    long_y = {round(y, 6) for y in plan.positions_short}
    for m in short["transforms"]:
        for c in short["crossings"]:
            assert round(fold3d.apply(tuple(m), (c, 0.0, 0.0))[1], 6) in long_y
    assert sc["measured"]["set_outside_in"]["height"] == pytest.approx(max(sp.height_long, sp.height_short))


# ------------------------------------------------------------------ the picture, the RPC and the agent


def test_the_folded_picture_renders():
    sc = scene()
    png, info = render.render_folded_png(sc, 0.6, "RSC")
    assert png[:4] == b"\x89PNG" and info["fold"] == 0.6
    from PIL import Image

    img = Image.open(io.BytesIO(png))
    assert img.size == tuple(info["image_px"])


def test_fold_scene_rpc_for_the_session_design_and_for_params(tmp_path):
    from dieline_engine.rpc import Server
    from dieline_engine.settings import SettingsStore

    out = io.StringIO()
    srv = Server(out, SettingsStore(tmp_path / "settings.json"))
    design = srv.methods["design.replace"]({"session_id": "s", "params": RSC})
    got = srv.methods["fold.scene"](
        {"session_id": "s", "design_id": design["design_id"], "revision": design["revision"], "part_id": "p1"}
    )
    assert got["version"] == fold3d.SCENE_VERSION and got["root"] == "P1"
    json.dumps(got)  # plain JSON
    assert srv.methods["fold.scene"]({"params": RSC})["measured"] == got["measured"]
    from dieline_engine.designstore import DesignChanged

    with pytest.raises(DesignChanged):
        srv.methods["fold.scene"]({"session_id": "s", "design_id": design["design_id"], "revision": 99})


def test_view_design_folded_for_the_agent(tmp_path):
    from dieline_engine import agent as agent_mod
    from dieline_engine.settings import SettingsStore

    ag = agent_mod.Agent(SettingsStore(tmp_path / "settings.json"), lambda e: None)
    s = agent_mod.Session("s1", turns=1)
    t = agent_mod.Turn("s1", 1, [], None)
    s.active = t
    ag.sessions["s1"] = s
    ag._dispatch(t, "create_box", {k: v for k, v in RSC.items()}, "c1")
    out = ag._dispatch(t, "view_design", {"view": "folded", "fold": 50}, "c2")
    assert out["_image"][:4] == b"\x89PNG" and out["view"]["fold"] == 0.5
    assert out["folded"]["measured"]["inside_in"]["length"] == pytest.approx(12)
    assert out["design"]["part"] == "p1"
    with pytest.raises(ValueError, match="fold must be"):
        ag._dispatch(t, "view_design", {"view": "folded", "fold": 150}, "c3")
    with pytest.raises(ValueError, match="leave out path and region"):
        ag._dispatch(t, "view_design", {"view": "folded", "region": [0, 0, 1, 1]}, "c4")
    schema = next(x for x in agent_mod.INSPECT_TOOLS if x["name"] == "view_design")["input_schema"]["properties"]
    assert schema["view"]["enum"] == ["flat", "folded"]
