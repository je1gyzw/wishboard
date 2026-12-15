from wishboard import schlayout as S


def test_text_width_monotonic():
    assert S._text_w("CAN_TX") > S._text_w("V5")
    assert S._text_w("") == S._LABEL_MIN
    # 实测值附近（实测 CAN_TX=27.62，V5 约 12.46）
    assert 24 <= S._text_w("CAN_TX") <= 31
    assert 6 <= S._text_w("V5") <= 14


def test_gap_need_absent_labels_keeps_gap():
    assert S._gap_need("A", "B", 55, None) == 55
    assert S._gap_need("A", "B", 55, {}) == 55


def test_gap_need_no_facing_row_keeps_gap():
    labels = {
        "A": {"rp": [(0.0, S._text_w("CAN_TX"), 0.0)], "lp": []},
        "B": {"rp": [], "lp": [(20.0, S._text_w("V5"), 5.0)]},   # 不同行，不叠字
    }
    assert S._gap_need("A", "B", 55, labels) == 55


def test_gap_need_facing_labels_widen():
    labels = {
        "A": {"rp": [(0.0, S._text_w("CAN_TX"), 0.0)], "lp": []},
        "B": {"rp": [], "lp": [(0.0, S._text_w("V5"), 5.0)]},
    }
    need = S._gap_need("A", "B", 55, labels)
    assert need > 55
    # 右侧文字从 pin+10 起＋宽，左侧文字从 pin-30 起
    assert abs(need - (10 + S._text_w("CAN_TX") + 30 + S.LABEL_CLEAR - 5)) < 1e-6


def test_pack_block_applies_label_spacing_and_wraps():
    sizes = {"A": (50, 30), "B": (50, 30)}
    labels = {
        "A": {"rp": [(0.0, S._text_w("CAN_TX"), 0.0)], "lp": []},
        "B": {"rp": [], "lp": [(0.0, S._text_w("V5"), 5.0)]},
    }
    bw, bh, pos = S._pack_block(sizes, ["A", "B"], 400, 55, labels)
    need = S._gap_need("A", "B", 55, labels)
    assert abs(pos["B"][0] - (pos["A"][0] + 50 + need)) < 1e-6
    assert abs(bw - (pos["B"][0] + 50 + S.PAD)) < 1e-6
    # 无 labels 时退回固定 gap
    _, _, pos0 = S._pack_block(sizes, ["A", "B"], 400, 55)
    assert abs(pos0["B"][0] - (pos0["A"][0] + 50 + 55)) < 1e-6
    # 放不下就换行（行内需要的间距比固定 gap 大，后面这个宽度会触发换行）
    _, _, posw = S._pack_block(sizes, ["A", "B"], 150, 55, labels)
    assert posw["B"][1] > posw["A"][1]


def _seg_hits(p, q, b, margin=0.0):
    x1, y1 = p
    x2, y2 = q
    minx, miny, maxx, maxy = b[0] - margin, b[1] - margin, b[2] + margin, b[3] + margin
    if abs(x1 - x2) < 0.01:
        lo, hi = sorted((y1, y2))
        return minx < x1 < maxx and hi > miny and lo < maxy
    if abs(y1 - y2) < 0.01:
        lo, hi = sorted((x1, x2))
        return miny < y1 < maxy and hi > minx and lo < maxx
    return False


def test_route_two_detours_around_component_box():
    pa = {"x": 0.0, "y": 50.0, "side": "right"}
    pb = {"x": 100.0, "y": 50.0, "side": "left"}
    box = (40.0, 20.0, 60.0, 80.0)  # 挡住直线
    pts = S._route_two(pa, pb, [box], (-10.0, -10.0, 110.0, 110.0), None, None, "SIG")
    assert pts is not None
    assert pts[0] == (0.0, 50.0) and pts[-1] == (100.0, 50.0)
    for i in range(len(pts) - 1):
        p, q = pts[i], pts[i + 1]
        assert abs(p[0] - q[0]) < 0.01 or abs(p[1] - q[1]) < 0.01  # 全是正交线段
        assert not _seg_hits(p, q, box, margin=0.0)


def test_route_two_takes_straight_line_when_free():
    pa = {"x": 0.0, "y": 50.0, "side": "right"}
    pb = {"x": 100.0, "y": 50.0, "side": "left"}
    pts = S._route_two(pa, pb, [], (-10.0, -10.0, 110.0, 110.0), None, None, "SIG")
    assert pts == [(0.0, 50.0), (100.0, 50.0)]


def test_route_two_detours_existing_wire():
    pa = {"x": 0.0, "y": 50.0, "side": "right"}
    pb = {"x": 100.0, "y": 50.0, "side": "left"}
    wire = ((50.0, 0.0), (50.0, 100.0))  # 一条竖线挡住直线
    pts = S._route_two(pa, pb, [], (-10.0, -10.0, 110.0, 110.0), [wire], None, "SIG")
    assert pts is not None
    for i in range(len(pts) - 1):
        assert not S._seg2_hit(pts[i], pts[i + 1], wire[0], wire[1])
