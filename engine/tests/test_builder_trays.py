"""Builder trays: rollovers, dust flaps, lock tabs, tucks and the shop's tray standards
(docs/DESIGN-SYSTEM.md, "Panel builder" and "Builder as built")."""

import copy
import math
from collections import defaultdict

import pytest
from test_builder import ROLLOVER_TRAY, part

from dieline_engine.boards import get_board
from dieline_engine.builder import BuilderRefused, built, checks_for, read_back
from dieline_engine.geometry import Line, LineType
from dieline_engine.topology import validate

R6 = 6


def _blank(d):
    xs = [c for s in d.segments for c in (s.start[0], s.end[0])]
    ys = [c for s in d.segments for c in (s.start[1], s.end[1])]
    return min(xs), min(ys)


def lines(d, kind=LineType.CREASE, skip_y=()):
    """Straight lines of one type in blank coordinates, joined where they continue each other:
    {("h", y, x0, x1) | ("v", x, y0, y1)}."""
    x0, y0 = _blank(d)
    groups = defaultdict(list)
    for s in d.segments:
        if s.type != kind or not isinstance(s, Line):
            continue
        a, b = (s.start[0] - x0, s.start[1] - y0), (s.end[0] - x0, s.end[1] - y0)
        if abs(a[1] - b[1]) < 1e-9:
            if any(abs(a[1] - y) < 1e-6 for y in skip_y):
                continue
            groups[("h", round(a[1], R6))].append(sorted((a[0], b[0])))
        elif abs(a[0] - b[0]) < 1e-9:
            groups[("v", round(a[0], R6))].append(sorted((a[1], b[1])))
    out = set()
    for k, iv in groups.items():
        iv.sort()
        cur = list(iv[0])
        for lo, hi in iv[1:]:
            if lo <= cur[1] + 1e-6:
                cur[1] = max(cur[1], hi)
            else:
                out.add((*k, round(cur[0], R6), round(cur[1], R6)))
                cur = [lo, hi]
        out.add((*k, round(cur[0], R6), round(cur[1], R6)))
    return out


def holes(d, prefix="slot_"):
    """Each slot's bounding box in blank coordinates."""
    x0, y0 = _blank(d)
    out = []
    for op in d.ops.values():
        if not op.id.startswith(prefix):
            continue
        pts = [p for s in d.segments if s.op == op.id for p in (s.start, s.end)]
        xs, ys = [p[0] - x0 for p in pts], [p[1] - y0 for p in pts]
        out.append(tuple(round(v, R6) for v in (min(xs), min(ys), max(xs), max(ys))))
    return sorted(out)


def dc2(board="32 B KR", **params):
    p = part(preset={"id": "dc_tray_2_rollovers", "params": params}, board=board)
    return p, *built(p)


# ------------------------------------------------------------------ DC_TRAY_2_ROLLOVERS against real shop output


def test_dc_tray_2_reproduces_a_real_sample_table_export():
    """A 2026 DC_TRAY_2_ROLLOVERS design's sample-table DXF (32 C KR, side rollovers, inside 46 5/8 x 39 3/8 x 4,
    SD 4, SL 4 1/2). Its designer added a centred third tab and stretched the tuck flaps to 8 15/16 (the formula
    gives 8 7/8); with those two inputs every crease, slot, bridge and cut matches, except where the hand
    stretch left the tuck's taper 0.011 in short of 10 degrees."""
    p, d, bp = dc2(
        "32 C KR",
        L="46 5/8",
        W="39 3/8",
        D=4,
        rollovers="side",
        slot_distance=4,
        slot_length="4 1/2",
        tuck="8 15/16",
        centre_tab="yes",
    )
    assert d.size() == (54.8125, 58.0625)
    bridges = (4.3125, 4.6875, 53.375, 53.75)
    assert lines(d, skip_y=bridges) == {
        ("h", 8.8125, 3.875, 8.0),
        ("h", 8.8125, 12.5, 25.15625),
        ("h", 8.8125, 29.65625, 42.3125),
        ("h", 8.8125, 46.8125, 50.9375),
        ("h", 8.9375, 0.0, 4.0),
        ("h", 8.9375, 50.8125, 54.8125),
        ("h", 49.125, 0.0, 4.0),
        ("h", 49.125, 50.8125, 54.8125),
        ("h", 49.25, 3.875, 8.0),
        ("h", 49.25, 12.5, 25.15625),
        ("h", 49.25, 29.65625, 42.3125),
        ("h", 49.25, 46.8125, 50.9375),
        ("v", 4.0, 8.9375, 49.125),
        ("v", 50.8125, 8.9375, 49.125),
    }
    # The bridges: 2 x CAL apart, the outer crease lapping IL past the corners, the inner one IL inside them.
    assert {k for k in lines(d) if k[1] in bridges} == {
        ("h", 4.3125, 4.125, 50.6875),
        ("h", 4.6875, 3.875, 50.9375),
        ("h", 53.375, 3.875, 50.9375),
        ("h", 53.75, 4.125, 50.6875),
    }
    assert holes(d) == [
        (8.0, 8.8125, 12.5, 9.3125),
        (8.0, 48.75, 12.5, 49.25),
        (25.15625, 8.8125, 29.65625, 9.3125),
        (25.15625, 48.75, 29.65625, 49.25),
        (42.3125, 8.8125, 46.8125, 9.3125),
        (42.3125, 48.75, 46.8125, 49.25),
    ]
    cuts = lines(d, LineType.CUT)
    assert ("h", 0.0, 8.3125, 12.1875) in cuts and ("h", 58.0625, 42.625, 46.5) in cuts  # tab tips
    assert ("v", 54.8125, 0.0, 58.0625) in cuts  # the plain walls' free edges run on to the tucks' tips
    assert validate(d).ok


@pytest.mark.parametrize("board", ["32 B KR", "32 C KR", "48 BC KR"])
@pytest.mark.parametrize("rollovers", ["end", "side"])
@pytest.mark.parametrize("L, W, D", [(12.375, 7.5, 2), (20, 11.5, 4.25)])
def test_dc_tray_2_scores_slots_and_blank_match_the_formulas(board, rollovers, L, W, D):
    b = get_board(board)
    cal, il = b.cal, b.il
    p, d, bp = dc2(board, L=L, W=W, D=D, rollovers=rollovers)
    bp1, bp2 = (L + cal, W + 5 * cal + il) if rollovers == "side" else (W + cal, L + 5 * cal + il)
    roll = (D + il) + 2 * cal + D + (cal + il)  # outer wall, bridge, inner wall, tab
    assert d.size() == pytest.approx((bp1 + 2 * D, bp2 + 2 * roll), abs=1e-6)
    sd, sl = 1.5, 2.0
    y0, y1 = roll, roll + bp2
    x0, x1 = D, D + bp1
    want = {
        ("v", round(x0, 6), round(y0 + il, 6), round(y1 - il, 6)),
        ("v", round(x1, 6), round(y0 + il, 6), round(y1 - il, 6)),
        ("h", round(y0 + il, 6), 0.0, round(D, 6)),
        ("h", round(y0 + il, 6), round(x1, 6), round(x1 + D, 6)),
        ("h", round(y1 - il, 6), 0.0, round(D, 6)),
        ("h", round(y1 - il, 6), round(x1, 6), round(x1 + D, 6)),
    }
    for y in (y0, y1):  # the rolled walls' creases lap IL past each corner, split by the slots
        for lo, hi in ((x0 - il, x0 + sd), (x0 + sd + sl, x1 - sd - sl), (x1 - sd, x1 + il)):
            want.add(("h", round(y, 6), round(lo, 6), round(hi, 6)))
    for y, half in ((y0 - D - il, il), (y0 - D - il - 2 * cal, -il), (y1 + D + il, il), (y1 + D + il + 2 * cal, -il)):
        want.add(("h", round(y, 6), round(x0 - half, 6), round(x1 + half, 6)))
    assert lines(d) == want
    depth = 2 * cal + il
    want_slots = []
    for lo in (x0 + sd, x1 - sd - sl):
        want_slots += [
            tuple(round(v, 6) for v in (lo, y0, lo + sl, y0 + depth)),
            tuple(round(v, 6) for v in (lo, y1 - depth, lo + sl, y1)),
        ]
    assert holes(d) == sorted(want_slots)
    # Tuck flaps: TF = min(2D + 4CAL + IL, BP1/2) from a hinge IL inside the rolled wall's crease.
    tf = min(2 * D + 4 * cal + il, bp1 / 2)
    tips = {k[1] for k in lines(d, LineType.CUT) if k[0] == "h"}
    assert round(y1 - il + tf, 6) in tips and round(y0 + il - tf, 6) in tips
    assert validate(d).ok
    c = {x.id: x for x in checks_for(p)}
    assert c["calibration"].status == "warn" and "DC_TRAY_2_ROLLOVERS" in c["calibration"].message
    assert c["length_width"].status == "pass"


def test_dc_tray_2_keeps_the_standards_check_and_reads_back_its_locks():
    p, d, bp = dc2(L=8, W=10, D=2)
    c = {x.id: x for x in checks_for(p)}
    assert c["length_width"].status == "fail" and "Length must be >= Width" in c["length_width"].message
    p, d, bp = dc2(L=12.375, W=7.5, D=2)
    rb = read_back(p)
    assert (
        rb.startswith("tray, folds in order")
        and "locks_front_1 into a 5/16 x 2 slot in bottom 0 in from its front edge" in rb
    )
    assert "splitting the crease" in rb
    assert all(lk.splits and lk.radius == 0 for lk in bp.locks)
    assert len(bp.locks) == 4 and {lk.status for lk in bp.locks} <= {"fits", "flex"}


def test_dc_tray_2_heavy_board_with_flutes_along_the_rollover_warns():
    p, d, bp = dc2("32 C KR", L=20, W=11.5, D=4, rollovers="side", flute="x")
    c = {x.id: x for x in checks_for(p)}
    assert c["builder_rollover"].status == "warn" and "outer liner may crack" in c["builder_rollover"].message
    p, d, bp = dc2("32 C KR", L=20, W=11.5, D=4, rollovers="side", flute="y")
    assert "outer liner" not in {x.id: x for x in checks_for(p)}["builder_rollover"].message


# ------------------------------------------------------------------ DC_TRAY_4_ROLLOVERS


@pytest.mark.parametrize("board", ["32 B KR", "44 C KR"])
@pytest.mark.parametrize("L, W, D", [(20, 10, 2), (16, 12.5, 3.5)])
def test_dc_tray_4_matches_the_formulas(board, L, W, D):
    b = get_board(board)
    cal, il = b.cal, b.il
    p = part(preset={"id": "dc_tray_4_rollovers", "params": {"L": L, "W": W, "D": D}}, board=board)
    d, bp = built(p)
    wl, wh = L + 4 * cal + il, W + 4 * cal + il
    roll = (D + il) + 2 * cal + D + (cal + il)
    assert d.size() == pytest.approx((wl + 2 * roll, wh + 2 * roll), abs=1e-6)
    sd = sl = sd2 = sl2 = 2.0
    x0, x1, y0, y1 = roll, roll + wl, roll, roll + wh
    cr = lines(d)
    # Long walls (front, back) own the tucks: their creases stop IL short of the corners; the short walls'
    # creases lap IL past them. Slots split both.
    for y in (y0, y1):
        for lo, hi in ((x0 + il, x0 + sd), (x0 + sd + sl, x1 - sd - sl), (x1 - sd, x1 - il)):
            assert ("h", round(y, 6), round(lo, 6), round(hi, 6)) in cr
    for x in (x0, x1):
        for lo, hi in ((y0 - il, y0 + sd2), (y0 + sd2 + sl2, y1 - sd2 - sl2), (y1 - sd2, y1 + il)):
            assert ("v", round(x, 6), round(lo, 6), round(hi, 6)) in cr
    # Tuck hinges on the long walls' ends, D high (of the wall's D + IL), IL in from the short walls' creases.
    for x in (x0 + il, x1 - il):
        assert ("v", round(x, 6), round(y0 - D, 6), round(y0, 6)) in cr
    # Every wall: bridge 2 x CAL; the long walls' inner walls step in 2 x CAL, the short ones' 2 x IL.
    for name in ("front", "back", "left", "right"):
        assert math.isclose(bp.st.nodes[f"roll_{name}_bridge"].depth, 2 * cal)
        assert math.isclose(bp.st.nodes[f"roll_{name}"].depth, D)
        steps = bp.st.nodes[f"roll_{name}"].extra["step_in"]
        assert steps == pytest.approx([2 * cal] * 2 if name in ("front", "back") else [2 * il] * 2)
    depth = 2 * cal + il
    want = []
    for lo in (x0 + sd, x1 - sd - sl):
        want += [(lo, y0, lo + sl, y0 + depth), (lo, y1 - depth, lo + sl, y1)]
    for lo in (y0 + sd2, y1 - sd2 - sl2):
        want += [(x0, lo, x0 + depth, lo + sl2), (x1 - depth, lo, x1, lo + sl2)]
    assert holes(d) == sorted(tuple(round(v, 6) for v in w) for w in want)
    tuck = bp.st.nodes["tuck_front_left"]
    assert tuck.extra["taper"] == 15 and math.isclose(tuck.extra["setback_in"], 0.25 - il)
    assert math.isclose(tuck.depth, min(2 * D + 4 * cal + il, W / 2))
    assert validate(d).ok


# ------------------------------------------------------------------ Can_Style_Tray


def test_can_style_tray_matches_the_formulas():
    b = get_board("32 B KR")
    cal, il = b.cal, b.il
    L, W, D = 20, 15, 4
    p = part(preset={"id": "can_style_tray", "params": {"L": L, "W": W, "D": D}})
    d, bp = built(p)
    bw, bh, wall = W + cal, L + 2 * cal, D + il
    assert d.size() == pytest.approx((bw + 2 * wall, bh + 2 * wall), abs=1e-6)
    cr = lines(d)
    x0, x1, y0, y1 = wall, wall + bw, wall, wall + bh
    # The short walls' creases run on as the corner flaps' creases, broken by 3/8 slots on the side creases.
    for y in (y0, y1):
        assert ("h", round(y, 6), 0.0, round(x0 - 3 / 16, 6)) in cr
        assert ("h", round(y, 6), round(x0 + 3 / 16, 6), round(x1 - 3 / 16, 6)) in cr
        assert ("h", round(y, 6), round(x1 + 3 / 16, 6), round(x1 + wall, 6)) in cr
    for x in (x0, x1):
        assert ("v", round(x, 6), round(y0, 6), round(y1, 6)) in cr
    # Corner locks: an L-slit in each short wall CLO from the corner, from its crease up CLH, hooked D - CLO.
    slits = sorted(
        tuple(round(v, 6) for v in (s.start[0], s.start[1], s.end[0], s.end[1]))
        for s in d.segments
        if s.op and s.op.startswith("lock_slit_")
    )
    assert len(slits) == 8
    bx, by = _blank(d)
    clo = clh = D / 2
    xs = {round(s[0] - bx, 6) for s in slits} | {round(s[2] - bx, 6) for s in slits}
    assert {round(x0 + clo, 6), round(x1 - clo, 6), round(x0 + D, 6), round(x1 - D, 6)} <= xs
    ys = {round(s[1] - by, 6) for s in slits} | {round(s[3] - by, 6) for s in slits}
    assert {round(y0 - clh, 6), round(y1 + clh, 6)} <= ys
    assert {lk.kind for lk in bp.locks} == {"through"} and {lk.status for lk in bp.locks} == {"final"}
    assert bp.assembly.status == "flex"  # the corner flaps close onto the end walls' plane
    assert validate(d).ok
    c = {x.id: x for x in checks_for(p)}
    assert c["length_width"].status == "pass"
    bad = part(preset={"id": "can_style_tray", "params": {"L": 12, "W": 14, "D": 3}})
    assert {x.id: x for x in checks_for(bad)}["length_width"].status == "fail"


# ------------------------------------------------------------------ COW


def test_cow_reproduces_a_real_sample_table_export():
    """A 2026 COW design's sample-table DXF (32 C KR, inside 29 1/2 x 27 x 2, tucks 2): its major flaps are
    14 1/16 by hand (the formula gives (W + CAL)/2 = 13 19/32, which rounds to 13 5/8); given that, every line
    matches."""
    p = part(preset={"id": "cow", "params": {"L": "29 1/2", "W": 27, "D": 2, "major_flap": "14 1/16"}}, board="32 C KR")
    d, bp = built(p)
    assert d.size() == (59.9375, 38.0625)
    assert lines(d) == {
        ("v", 14.0625, 4.1875, 33.875),
        ("v", 16.375, 4.1875, 33.875),
        ("v", 43.5625, 4.1875, 33.875),
        ("v", 45.875, 4.1875, 33.875),
        ("h", 4.1875, 16.5, 43.4375),
        ("h", 2.0, 16.5, 43.4375),
        ("h", 33.875, 16.5, 43.4375),
        ("h", 36.0625, 16.5, 43.4375),
    }
    assert lines(d, LineType.CUT) == {
        ("h", 4.1875, 0.0, 16.5),
        ("h", 4.1875, 43.4375, 59.9375),
        ("h", 33.875, 0.0, 16.5),
        ("h", 33.875, 43.4375, 59.9375),
        ("h", 0.0, 16.5, 43.4375),
        ("h", 38.0625, 16.5, 43.4375),
        ("v", 16.5, 0.0, 4.1875),
        ("v", 43.4375, 0.0, 4.1875),
        ("v", 16.5, 33.875, 38.0625),
        ("v", 43.4375, 33.875, 38.0625),
        ("v", 0.0, 4.1875, 33.875),
        ("v", 59.9375, 4.1875, 33.875),
    }
    assert {lk.kind for lk in bp.locks} == {"tuck"} and all(lk.mate.startswith("major_") for lk in bp.locks)
    assert "tuck_front tucks in against major_" in read_back(p)
    assert math.isclose(
        built(part(preset={"id": "cow", "params": {"L": 20, "W": 12, "D": 2}}))[1].st.nodes["major_left"].depth,
        round((12 + 0.125) / 2 * 16) / 16,
    )


# ------------------------------------------------------------------ the kinds' rules and refusals


def test_dust_flap_corners_hinge_inset_lap_and_ear():
    """The owner wall stops IL short of the corner, the mating wall laps IL past it, and the base gets a 45
    degree ear between them."""
    b = get_board("32 B KR")
    d, bp = built(part(ROLLOVER_TRAY))
    il = b.il
    root = bp.st.root
    left = bp.flat.creases["wall_left"]
    assert max(max(s.a[1], s.b[1]) for s in left) == pytest.approx(root.h - il)
    back = bp.flat.creases["wall_back"]
    assert min(min(s.a[0], s.b[0]) for s in back) == pytest.approx(-il)
    ear = [s for s in d.segments if s.type == LineType.CUT and abs(abs(s.end[0] - s.start[0]) - il) < 1e-9
           and abs(abs(s.end[1] - s.start[1]) - il) < 1e-9]  # fmt: skip
    assert len(ear) == 2  # one diagonal at each back corner
    flap = bp.st.nodes["dust_left_back"].extra
    assert flap["owner"] == "wall_left" and flap["mating"] == "wall_back" and flap["corner_name"] == "back-left"
    assert flap["trapped_by"] == "roll_back" and math.isclose(flap["setback_in"], 0.25)


def test_dust_flap_refusals():
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"].append({"to": "wall_back", "edge": "right", "name": "dust_x", "kind": "dust_flap", "length": 2})
    with pytest.raises(BuilderRefused, match="back-left corner already has a dust flap, dust_left_back on wall_left"):
        built(part(s))
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"].append({"to": "base", "edge": "left", "name": "dust_x", "kind": "dust_flap", "length": 2})
    with pytest.raises(BuilderRefused, match="left or right edge of a wall"):
        built(part(s))
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"][4].pop("length")
    with pytest.raises(BuilderRefused, match="length is required"):
        built(part(s))
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"][4]["edge"] = "free"
    with pytest.raises(BuilderRefused, match="must be left or right"):
        built(part(s))


def test_rollover_traps_and_the_inner_wall_resting_on_the_base():
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"][1]["traps"] = ["dust_left_back"]
    with pytest.raises(BuilderRefused, match="dust_right_back folds against wall_back.*list it in roll_back.traps"):
        built(part(s))
    s["attach"][1]["traps"] = ["dust_left_back", "wall_left"]
    with pytest.raises(BuilderRefused, match="isn't a dust flap"):
        built(part(s))
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"][1]["depth"] = "D + 1"  # more than rests on the base: cut back
    d, bp = built(part(s))
    a = next(a for a in bp.allowances if a.panel == "roll_back")
    assert any(t.rule == "rests_on_base" for t in a.terms)
    assert math.isclose(bp.st.nodes["roll_back"].depth, bp.st.nodes["wall_back"].depth - get_board("32 B KR").il)
    s = copy.deepcopy(ROLLOVER_TRAY)
    del s["attach"][1]["depth"]  # by default it rests on the base
    _, bp2 = built(part(s))
    assert math.isclose(bp2.st.nodes["roll_back"].depth, bp.st.nodes["roll_back"].depth)
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"][1]["edge"] = "left"
    with pytest.raises(BuilderRefused, match="must be free"):
        built(part(s))


def test_sequence_naming_a_rollover_folds_its_bridge_first_and_locks_need_one():
    _, bp = built(part(ROLLOVER_TRAY))
    seq = bp.st.sequence
    assert seq.index("roll_back_bridge") + 1 == seq.index("roll_back")
    assert seq.index("locks_back_1") < seq.index("locks_back_2")
    s = copy.deepcopy(ROLLOVER_TRAY)
    del s["sequence"]
    with pytest.raises(BuilderRefused, match="sequence is required for a part with lock_tab"):
        built(part(s))


def test_lock_tab_refusals_and_the_landing_band():
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"][6]["mates"] = {"face": "base", "near": "front"}
    with pytest.raises(BuilderRefused, match="lands nearest base's back edge, not its front edge"):
        built(part(s))
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"][6]["mates"] = {"face": "lid", "near": "back"}
    with pytest.raises(BuilderRefused, match="isn't a panel here"):
        built(part(s))
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"][1]["depth"] = "D - 1"  # the inner wall hangs an inch above the base: the tabs don't reach
    with pytest.raises(BuilderRefused, match="doesn't reach base"):
        built(part(s))
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"][6]["mates"] = "base"
    with pytest.raises(BuilderRefused, match="mates is required"):
        built(part(s))
    # The band: the inner wall's two surfaces projected onto the base, CAL + 2 x 1/32 wide, centred on them.
    b = get_board("32 B KR")
    _, bp = built(part(ROLLOVER_TRAY))
    bridge = bp.st.nodes["roll_back_bridge"].depth
    centre = bridge - b.il + (b.il + b.og) / 2  # from the back crease to the inner wall's mid-thickness
    for lk in bp.locks:
        assert math.isclose(lk.from_edge + lk.width / 2, centre)
        assert not lk.splits and lk.radius == 0  # half the width is under the 1/8 minimum bend radius


def test_a_slot_in_the_crease_zone_splits_the_crease_and_rounds_where_it_can():
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"][1]["bridge"] = "CAL"  # the inner wall lands right against the outer wall: in the crease zone
    s["attach"][1]["traps"] = []
    for i in (4, 5):
        s["attach"][i]["inset"] = 0
    s["attach"] = [a for a in s["attach"] if a["kind"] != "dust_flap"]
    s["sequence"] = [x for x in s["sequence"] if not x.startswith("dust")]
    d, bp = built(part(s, board="48 BC KR"))
    assert all(lk.splits for lk in bp.locks)
    assert validate(d).ok
    assert all(lk.radius == pytest.approx(1 / 8) for lk in bp.locks)  # 48 BC: wide enough to round
    arcs = [x for x in d.segments if x.op and x.op.startswith("slot_") and not isinstance(x, Line)]
    assert len(arcs) == 4  # two rounded corners each, away from the split crease


def test_a_cut_away_hinge_is_refused():
    from dieline_engine.builder import locks

    _, bp = built(part(ROLLOVER_TRAY))
    bp.flat.creases["wall_back"] = []
    with pytest.raises(BuilderRefused, match="wall_back"):
        locks.connected(bp)


def test_tuck_flap_profiles_and_catches():
    b = get_board("32 B KR")
    lid = {
        "units": "in",
        "flute": "y",
        "dims": {"L": 10, "W": 6, "D": 3},
        "root": {"name": "base", "w": "L", "h": "W", "dims": "inside"},
        "attach": [{"to": "base", "edge": e, "name": f"wall_{e}", "depth": "D"} for e in ("front", "left", "right")]
        + [
            {"to": "base", "edge": "back", "name": "wall_back", "depth": "D"},
            {"to": "wall_back", "edge": "free", "name": "lid", "depth": "W"},
            {"to": "lid", "edge": "free", "name": "tuck", "kind": "tuck_flap", "depth": 2},
        ],
        "sequence": ["wall_left", "wall_right", "wall_front", "wall_back", "lid", "tuck"],
    }
    d, bp = built(part(lid))
    p = bp.flat.placed["tuck"]
    assert p.insets == pytest.approx([b.cal + b.il] * 2)  # the shop's shoulders
    assert len([s for s in d.segments if not isinstance(s, Line)]) == 2  # 1/2 in tip radii
    lk = next(x for x in bp.locks if x.tab == "tuck")
    assert lk.kind == "tuck" and lk.opening == "none" and lk.mate == "wall_front" and lk.status == "final"
    assert bp.assembly.status in ("final", "flex")
    assert validate(d).ok
    s = copy.deepcopy(lid)
    s["attach"][-1]["catch"] = "lock"
    d, bp = built(part(s))
    tabs = [x for x in d.segments if x.type == LineType.CUT and isinstance(x, Line)
            and abs(abs(x.end[0] - x.start[0]) - 2) < 1e-9]  # fmt: skip
    assert tabs  # the 2 in centre lock's cut across the tuck's crease
    assert validate(d).ok
    s = copy.deepcopy(lid)
    s["attach"][-1].update(catch="slit", mates={"face": "wall_front", "near": "free"})
    s["attach"][-2]["depth"] = "W + 1"  # long enough that the tuck reaches through the front wall
    s["attach"][-1]["depth"] = 1
    with pytest.raises(BuilderRefused):
        built(part(s))  # it runs along the front wall, not into it: refused, with why
    s = copy.deepcopy(lid)
    s["attach"][-1]["profile"] = "square"
    with pytest.raises(BuilderRefused, match="set shoulder and radius"):
        built(part(s))


def test_tray_presets_are_listed_and_flagged_not_calibrated():
    from dieline_engine import designs

    cat = designs.catalog()["builder"]
    ids = {p["id"]: p for p in cat["presets"]}
    for pid, std in (
        ("dc_tray_2_rollovers", "DC_TRAY_2_ROLLOVERS"),
        ("dc_tray_4_rollovers", "DC_TRAY_4_ROLLOVERS"),
        ("can_style_tray", "Can_Style_Tray"),
        ("cow", "COW"),
    ):
        assert ids[pid]["standard"] == std and ids[pid]["calibrated"] is False
    kinds = {k["kind"] for k in cat["kinds"]["supported"]}
    assert {"rollover", "dust_flap", "lock_tab", "tuck_flap"} <= kinds


def test_corner_lock_slits_that_meet_are_refused():
    with pytest.raises(BuilderRefused, match="the slits for lock_left_front and lock_right_front meet on wall_front"):
        built(part(preset={"id": "can_style_tray", "params": {"L": 20, "W": 10, "D": 6}}))


def test_rollover_trays_fold_in_the_3d_preview():
    """The fold preview rolls a rollover's bridge and inner wall over as one step, and lock tabs ride with
    their panel (they have no crease)."""
    from dieline_engine import designs, fold3d

    p = part(ROLLOVER_TRAY)
    d = designs.build(p)
    assert ["roll_back_bridge", "roll_back"] in d.faces.sequence
    assert d.faces.hinges["hinge_roll_back"].target_angle == 90
    sc = fold3d.fold_scene(p, d)
    m = fold3d.transforms(sc, 1.0, shown=False)
    assert m["locks_back_1"] == m["roll_back"] and m["locks_back_2"] == m["roll_back"]
    assert "hinge_locks_back_1" not in {h["id"] for h in sc["hinges"]}


def test_trays_export_and_reopen(tmp_path):
    import json
    from pathlib import Path

    from dieline_engine import exports

    parts = [
        exports.ExportPart(
            "p1", "tray", part(preset={"id": "dc_tray_2_rollovers", "params": {"L": 12, "W": 8, "D": 3}})
        ),
        exports.ExportPart("p2", "can", part(preset={"id": "can_style_tray", "params": {"L": 20, "W": 15, "D": 4}})),
        exports.ExportPart("p3", "cow", part(preset={"id": "cow", "params": {"L": 20, "W": 12, "D": 2}})),
    ]
    out = exports.export_design(parts, tmp_path, "RL26-0901", ["cf2", "dxf"], design_id="d1", revision=1)
    record = json.loads(Path(out["job_path"]).read_text())
    assert {p["part_id"] for p in record["parts"]} == {"p1", "p2", "p3"}
    assert exports.open_job(record)["changes"] == []


def test_a_rollover_tray_in_millimetres():
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["units"] = "mm"
    s["dims"] = {"L": 300, "W": 200, "D": 75}
    s["attach"][4]["length"] = s["attach"][5]["length"] = "W/2 - 6"
    s["attach"][6]["tabs"] = {"pair": {"inset": 25, "length": 50}}
    p = part(s, units="mm")
    d, bp = built(p)
    assert validate(d).ok and {x.id: x for x in checks_for(p)}["builder_measure"].status == "pass"
    assert all(math.isclose(lk.length, 50 / 25.4 + 2 / 32) for lk in bp.locks)


def _lid(D=3, tuck=2, **tuck_kw):
    """A tray with a lid on its back wall and a tuck on the lid's free edge."""
    return {
        "units": "in",
        "flute": "y",
        "dims": {"L": 10, "W": 6, "D": D},
        "root": {"name": "base", "w": "L", "h": "W", "dims": "inside"},
        "attach": [{"to": "base", "edge": e, "name": f"wall_{e}", "depth": "D"} for e in ("front", "left", "right")]
        + [
            {"to": "base", "edge": "back", "name": "wall_back", "depth": "D"},
            {"to": "wall_back", "edge": "free", "name": "lid", "depth": "W"},
            {"to": "lid", "edge": "free", "name": "tuck", "kind": "tuck_flap", "depth": tuck, **tuck_kw},
        ],
        "sequence": ["wall_left", "wall_right", "wall_front", "wall_back", "lid", "tuck"],
    }


def test_a_slot_from_the_edge_needs_its_depth():
    """Review fix: slot.from: edge without depth is a refusal with the fix in it, not a crash."""
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"][6]["slot"] = {"from": "edge"}
    with pytest.raises(BuilderRefused, match="slot.from: edge needs depth"):
        built(part(s))
    s["attach"][6]["slot"] = {"from": "edge", "depth": "2*CAL + IL"}
    d, bp = built(part(s))
    assert all(lk.splits for lk in bp.locks) and validate(d).ok
    s = _lid(catch="slit", mates={"face": "wall_front", "near": "free"}, slot={"from": "edge"})
    with pytest.raises(BuilderRefused, match="its slot takes only clearance"):
        built(part(s))


def test_a_slot_from_the_edge_without_depth_is_refused_through_the_agent(tmp_path):
    from test_builder import _agent

    ag, t = _agent(tmp_path)
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["attach"][6]["slot"] = {"from": "edge"}
    with pytest.raises(ValueError, match="refused, nothing changed: .*needs depth"):
        ag._dispatch(t, "build_part", {"structure": s}, "c1")


def test_a_friction_tuck_deeper_than_its_wall_interferes():
    """Review fix: a 5 in tuck against a 2 in wall pokes through the base; it's reported, not passed as final."""
    p = part(_lid(D=2, tuck=5))
    d, bp = built(p)
    lk = next(x for x in bp.locks if x.tab == "tuck")
    assert lk.status == "interferes" and "past wall_front" in lk.note
    assert bp.assembly.status == "interferes"
    c = {x.id: x for x in checks_for(p)}
    assert c["builder_assembly"].status == "warn" and c["builder_tuck_flap"].status == "warn"
    assert "interferes: reaches" in read_back(p)
    _, ok = built(part(_lid(D=3, tuck=2)))
    assert next(x for x in ok.locks if x.tab == "tuck").status == "final"


def test_a_dust_flap_folded_after_its_rollover_interferes():
    """The sweep's interferes branch: folding a trapped flap after its wall and rollover are up drives it through
    the wall it should have folded inside."""
    s = copy.deepcopy(ROLLOVER_TRAY)
    s["sequence"] = [
        "wall_left",
        "wall_right",
        "wall_back",
        "roll_back",
        "locks_back",
        "dust_left_back",
        "dust_right_back",
    ]
    _, bp = built(part(s))
    assert bp.assembly.status == "interferes"
    assert bp.assembly.message.startswith("folding dust_left_back to ")
    assert "dust_left_back passes through wall_back" in bp.assembly.message
    assert bp.assembly.pairs == [("dust_left_back", "wall_back")]
