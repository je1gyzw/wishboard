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
