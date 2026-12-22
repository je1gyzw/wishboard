from wishboard.ir import Component, Endpoint, IR, Net
from wishboard import mapping


def make_ir(parts):
    return IR(
        project="t", board_mm=(40, 30),
        components=[Component(ref=f"U{i+1}", part=p, footprint="X") for i, p in enumerate(parts)],
        nets=[Net(name="N", endpoints=[Endpoint(ref="U1", pin="1"), Endpoint(ref="U2", pin="1")])],
    )


def test_normalize_strips_noise():
    assert mapping.normalize("RES-0805 电阻") == "res0805"
    assert mapping.normalize("TLC555") == "tlc555"


def test_score_exact_and_contains():
    assert mapping.score("TP4056", "TP4056") == 1.0
    assert mapping.score("TP4056", "TP4056_C17702041") > 0.6
    assert mapping.score("TP4056", "DW01A") < 0.3


def test_best_match_picks_highest():
    cands = [{"name": "DW01A", "footprint": "SOT-23-6", "uuid": "a"},
             {"name": "TP4056", "footprint": "ESOP-8", "uuid": "b"}]
    res = mapping.best_match("TP4056", cands)
    assert res.device == "TP4056" and res.ok


def test_best_match_reports_candidates_when_weak():
    cands = [{"name": "DW01A"}, {"name": "MMBT3904"}]
    res = mapping.best_match("XYZ999", cands)
    assert res.ok is False
    assert res.candidates  # 必须给出候选，不能静默跳过


def test_resolve_summary_flags_unmatched():
    ir = make_ir(["TP4056", "雾件"])
    search = {
        "TP4056": [{"name": "TP4056", "footprint": "ESOP-8", "uuid": "b"}],
        "雾件": [{"name": "DW01A", "footprint": "SOT-23-6", "uuid": "c"}],
    }
    results, summary = mapping.resolve(ir, search=search)
    assert summary["matched"] == 1
    assert summary["pass"] is False
    assert summary["unmatched"][0]["part"] == "雾件"
    assert "DW01A" in summary["unmatched"][0]["candidates"]


def test_resolve_handles_error_entries():
    ir = make_ir(["TP4056"])
    results, summary = mapping.resolve(ir, search={"TP4056": {"error": "LIB_NOT_READY"}})
    assert summary["pass"] is False
    assert results[0].candidates == []


def test_footprint_ok_rejects_wrong_package():
    assert mapping.footprint_ok("SOIC-8", "TSSOP-14_L5.0") is False
    assert mapping.footprint_ok("SOIC-8", "SOIC-8_L4.9") is True
    assert mapping.footprint_ok("0805", "R0805") is True
    assert mapping.footprint_ok("SW-SPDT", "SW-TH_PEC11R") is None


def test_pin_count_ignores_letter_d_and_parses_numeric_suffix():
    assert mapping.pin_count("LGA-12_L3.0-W3.0-P0.50-BL_RENESAS_ZMOD44XX") == 12
    assert mapping.pin_count("SENSORM-SMD_SHT40-AD1B") is None


def test_generic_part_prefers_alias():
    variants = mapping.query_variants("SW-SPDT", None)
    alias_bonus = dict(variants)["SS12D00"]
    assert alias_bonus == 1.0
    assert dict(variants)["SW-SPDT"] < 0
