import pytest
from pydantic import ValidationError

from wishboard.ir import Component, Endpoint, IR, Net
from wishboard.revise import (
    EndpointPatch,
    Locked,
    NetOps,
    NewNet,
    PartChange,
    Revision,
    RevisionError,
    apply_revision,
)


def make_ir() -> IR:
    """VCC -> R1 -> D1 -> GND，另外 R2/D2 一条支路，够用来测改值/锁约束。"""
    return IR(
        project="demo",
        board_mm=(50.0, 40.0),
        components=[
            Component(ref="R1", part="RES-1K", footprint="R0805", value="1k"),
            Component(ref="R2", part="RES-1K", footprint="R0805", value="1k"),
            Component(ref="D1", part="LED-RED", footprint="LED0805"),
            Component(ref="D2", part="LED-RED", footprint="LED0805"),
        ],
        nets=[
            Net(name="VCC", kind="power", endpoints=[Endpoint(ref="R1", pin="1"), Endpoint(ref="R2", pin="1")]),
            Net(name="N1", endpoints=[Endpoint(ref="R1", pin="2"), Endpoint(ref="D1", pin="1")]),
            Net(name="N2", endpoints=[Endpoint(ref="R2", pin="2"), Endpoint(ref="D2", pin="1")]),
            Net(name="GND", kind="ground", endpoints=[Endpoint(ref="D1", pin="2"), Endpoint(ref="D2", pin="2")]),
        ],
    )


def test_value_change_applies_and_asks_for_bom_reverify() -> None:
    ir = make_ir()
    new_ir, impact = apply_revision(ir, Revision(id="REV-01", reason="加大电流", values={"R1": "470R"}))

    assert impact.ok
    assert impact.values == [{"ref": "R1", "from": "1k", "to": "470R"}]
    assert new_ir.components[0].value == "470R"
    assert any("BOM" in line for line in impact.needs_reverify)
    assert impact.nets_changed == []


def test_part_change_replaces_name() -> None:
    ir = make_ir()
    new_ir, impact = apply_revision(
        ir,
        Revision(id="REV-02", reason="换料号", parts={"D1": PartChange(name="LED-GREEN", footprint="LED0805")}),
    )

    assert impact.parts == [{"ref": "D1", "from": "LED-RED", "to": "LED-GREEN"}]
    assert new_ir.components[2].part == "LED-GREEN"


def test_unknown_ref_is_rejected() -> None:
    with pytest.raises(RevisionError, match="没有器件 R9"):
        apply_revision(make_ir(), Revision(id="REV-03", reason="x", values={"R9": "1k"}))


def test_locked_ref_blocks_value_change() -> None:
    ir = make_ir()
    new_ir, impact = apply_revision(
        ir,
        Revision(id="REV-04", reason="x", values={"R1": "470R"}, locked=Locked(refs=["R1"])),
    )

    assert not impact.ok
    assert "locked.refs" in impact.locked_violations[0]
    # 被拦下的改动不落地
    assert new_ir.components[0].value == "1k"


def test_locked_board_blocks_resize() -> None:
    ir = make_ir()
    new_ir, impact = apply_revision(
        ir,
        Revision(id="REV-05", reason="x", board_mm=(60.0, 50.0), locked=Locked(board_mm=True)),
    )

    assert not impact.ok
    assert "板框" in impact.locked_violations[0]
    assert tuple(new_ir.board_mm) == (50.0, 40.0)


def test_board_resize_asks_for_pcb_reverify() -> None:
    ir = make_ir()
    new_ir, impact = apply_revision(ir, Revision(id="REV-06", reason="收薄", board_mm=(50.0, 36.0)))

    assert impact.ok
    assert impact.board == {"from": [50.0, 40.0], "to": [50.0, 36.0]}
    assert tuple(new_ir.board_mm) == (50.0, 36.0)
    assert any("PCB" in line for line in impact.needs_reverify)


def test_locked_net_that_did_not_change_passes() -> None:
    ir = make_ir()
    _, impact = apply_revision(
        ir,
        Revision(id="REV-07", reason="x", values={"R1": "470R"}, locked=Locked(nets=["VCC", "GND"])),
    )

    assert impact.ok
    assert impact.nets_changed == []


def test_locked_net_must_exist() -> None:
    with pytest.raises(RevisionError, match="不存在"):
        apply_revision(
            make_ir(),
            Revision(id="REV-08", reason="x", locked=Locked(nets=["NOPE"])),
        )


def test_no_change_reports_nothing_to_verify() -> None:
    _, impact = apply_revision(make_ir(), Revision(id="REV-09", reason="空改版"))
    assert impact.needs_reverify == ["无：本次改版没有改动参数/型号/器件/板框/网络"]


def test_revision_id_is_required() -> None:
    with pytest.raises(ValidationError):
        Revision(id="   ", reason="x")


def test_car_taillight_revision_chain_replays_to_current_ir() -> None:
    """案例的修订链可重放：REV-01 → REV-02 逐步应用，应当得到当前 ir.json。"""
    from pathlib import Path

    from wishboard.ir import IR
    from wishboard.revise import load_revision

    case = Path(__file__).resolve().parents[1] / "cases" / "car-taillight"
    before1 = case / "revisions" / "REV-01-ir-before.json"
    if not before1.exists():
        pytest.skip("案例改版备份不存在")

    ir = IR.load(before1)
    for name in ("REV-01", "REV-02"):
        ir, impact = apply_revision(ir, load_revision(case / "revisions" / f"{name}.json"))
        assert impact.ok, impact.locked_violations

    current = IR.load(case / "ir.json")

    def endpoints(model: IR) -> dict[str, set[tuple[str, str]]]:
        return {net.name: {(e.ref, e.pin) for e in net.endpoints} for net in model.nets}

    assert ir.components == current.components
    assert tuple(ir.board_mm) == tuple(current.board_mm)
    assert endpoints(ir) == endpoints(current)
    assert ir.stats() == current.stats()
    assert ir.stats()["endpoints"] == 210


def _write_revision(case, name: str, payload: dict) -> "object":
    import json

    folder = case / "revisions"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{name}.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def _pin_of(ir: IR, ref: str, pin: str) -> str | None:
    for net in ir.nets:
        for ep in net.endpoints:
            if ep.ref == ref and ep.pin == pin:
                return net.name
    return None


def test_locked_pin_blocks_connection_mutations() -> None:
    ir = make_ir()
    locked = Locked(pins=["R1.2"])

    new_ir, impact = apply_revision(
        ir, Revision(id="P1", reason="剪端点", nets=NetOps(trim={"N1": [EndpointPatch(ref="R1", pin="2")]}), locked=locked)
    )
    assert not impact.ok and any("R1.2" in line for line in impact.locked_violations)
    assert _pin_of(new_ir, "R1", "2") == "N1"

    new_ir, impact = apply_revision(
        ir, Revision(id="P2", reason="加端点", nets=NetOps(extend={"N2": [EndpointPatch(ref="R1", pin="2")]}), locked=locked)
    )
    assert not impact.ok and any("R1.2" in line for line in impact.locked_violations)
    assert _pin_of(new_ir, "R1", "2") == "N1"
    assert "R1" not in {ep.ref for net in new_ir.nets if net.name == "N2" for ep in net.endpoints}

    new_ir, impact = apply_revision(
        ir, Revision(id="P3", reason="删网络", nets=NetOps(drop=["N1"]), locked=locked)
    )
    assert not impact.ok and any("R1.2" in line for line in impact.locked_violations)
    assert _pin_of(new_ir, "R1", "2") == "N1"

    new_ir, impact = apply_revision(
        ir, Revision(id="P4", reason="删器件", remove=["R1"], nets=NetOps(drop=["N1"]), locked=locked)
    )
    assert not impact.ok
    assert "R1" in {c.ref for c in new_ir.components}
    assert any("锁定引脚" in line for line in impact.locked_violations)

    new_ir, impact = apply_revision(
        ir,
        Revision(
            id="P5", reason="新网络占用",
            nets=NetOps(add=[NewNet(name="NEW", endpoints=[EndpointPatch(ref="R1", pin="2"), EndpointPatch(ref="D2", pin="2")])]),
            locked=locked,
        ),
    )
    assert not impact.ok and any("R1.2" in line for line in impact.locked_violations)
    assert "NEW" not in {net.name for net in new_ir.nets}


def test_locked_pin_allows_value_change_and_validates_format() -> None:
    ir = make_ir()
    new_ir, impact = apply_revision(
        ir, Revision(id="P6", reason="改值", values={"R1": "470R"}, locked=Locked(pins=["R1.2"]))
    )
    assert impact.ok
    assert new_ir.components[0].value == "470R"

    with pytest.raises(RevisionError, match="格式"):
        apply_revision(ir, Revision(id="P7", reason="x", locked=Locked(pins=["R1"])))
    with pytest.raises(RevisionError, match="不存在"):
        apply_revision(ir, Revision(id="P8", reason="x", locked=Locked(pins=["R1.99"])))


def test_merge_locked_inherits_and_unlocks() -> None:
    from wishboard.revise import merge_locked

    inherited = Locked(refs=["D1", "R1"], nets=["VCC"], pins=["R1.2"], board_mm=True)
    current = Locked(nets=["GND"], pins=["R1.1"])
    unlock = Locked(refs=["D1"], board_mm=True)
    merged = merge_locked(inherited, current, unlock)
    assert merged.refs == ["R1"]
    assert merged.nets == ["VCC", "GND"]
    assert merged.pins == ["R1.2", "R1.1"]
    assert merged.board_mm is False
    # 当前修订自己写的锁不会因为 unlock 被意外取消
    assert merge_locked(Locked(board_mm=True), Locked(board_mm=True), Locked(board_mm=True)).board_mm is True


def test_revision_chain_records_inherits_and_restores(tmp_path) -> None:
    from wishboard.revise import chain_history, load_chain, restore_revision, run

    case = tmp_path / "chaincase"
    case.mkdir()
    original = make_ir()
    original.save(case / "ir.json")
    rev1 = _write_revision(case, "REV-01", {
        "id": "REV-01", "reason": "改 R1 并锁 D1/R1.2",
        "values": {"R1": "470R"},
        "locked": {"refs": ["D1"], "pins": ["R1.2"]},
    })
    rev2 = _write_revision(case, "REV-02", {
        "id": "REV-02", "reason": "改 R2（继承上一版锁）",
        "values": {"R2": "470R"},
    })
    report1 = run(case, rev1, write=True)
    assert report1["pass"] and report1["written"]
    assert report1["chain"]["seq"] == 1 and report1["chain"]["applied"]
    assert report1["lockedEffective"]["refs"] == ["D1"]
    assert report1["lockedEffective"]["pins"] == ["R1.2"]
    assert (case / "revisions" / "REV-01-ir-before.json").exists()
    assert (case / "revisions" / "REV-01-ir-after.json").exists()
    chain = load_chain(case)
    assert chain["current"] == "REV-01"
    assert chain["locked"]["pins"] == ["R1.2"]

    report2 = run(case, rev2, write=True)
    assert report2["pass"] and report2["written"]
    assert report2["chain"]["seq"] == 2
    assert report2["chain"]["entry"]["base"] == "REV-01"
    assert report2["lockedInherited"]["refs"] == ["D1"]
    assert report2["lockedEffective"]["pins"] == ["R1.2"]
    assert IR.load(case / "ir.json").components[1].value == "470R"

    with pytest.raises(RevisionError, match="已在修订链"):
        run(case, rev2, write=True)

    history = chain_history(case)
    assert history["exists"] and history["current"] == "REV-02"
    assert len(history["entries"]) == 2
    assert all(e["beforeExists"] and e["afterExists"] for e in history["entries"])

    # 继承锁会拦截后续修订：REV-02 之后 D1 仍被 REV-01 的 refs 锁着
    blocked = _write_revision(case, "REV-03", {
        "id": "REV-03", "reason": "试图改锁住的 D1", "values": {"D1": "GREEN"},
    })
    report3 = run(case, blocked, write=True)
    assert report3["pass"] is False and report3["written"] is False
    assert report3["lockedViolations"]
    assert len(load_chain(case)["entries"]) == 2

    # 显式 unlock 后可以改 D1，但 R1.2 的引脚锁仍保留
    unlocked = _write_revision(case, "REV-04", {
        "id": "REV-04", "reason": "释放 D1 锁并改值",
        "unlock": {"refs": ["D1"]},
        "values": {"D1": "GREEN"},
    })
    report4 = run(case, unlocked, write=True)
    assert report4["pass"] and report4["written"]
    assert report4["lockedEffective"]["refs"] == []
    assert report4["lockedEffective"]["pins"] == ["R1.2"]
    assert IR.load(case / "ir.json").components[2].value == "GREEN"

    # 恢复预览不改文件；正式恢复可回到任意版本或 base
    preview = restore_revision(case, "REV-01")
    assert preview["written"] is False and preview["currentAfter"] == "REV-04"
    assert IR.load(case / "ir.json").components[2].value == "GREEN"

    restored = restore_revision(case, "REV-01", write=True)
    assert restored["written"] is True
    restored_ir = IR.load(case / "ir.json")
    assert restored_ir.components[0].value == "470R"
    assert restored_ir.components[1].value == "1k"
    assert restored_ir.components[2].value is None
    chain_after_restore = load_chain(case)
    assert chain_after_restore["current"] == "REV-01"
    assert chain_after_restore["locked"]["refs"] == ["D1"]
    assert chain_after_restore["restores"][-1]["to"] == "REV-01"

    base = restore_revision(case, "base", write=True)
    assert base["written"] is True
    base_ir = IR.load(case / "ir.json")
    assert base_ir.components[0].value == "1k"
    assert base_ir.components[1].value == "1k"
    assert load_chain(case)["current"] == "base"
    assert load_chain(case)["locked"]["refs"] == []


def test_revision_chain_detects_manual_drift(tmp_path) -> None:
    from wishboard.revise import run

    case = tmp_path / "drift"
    case.mkdir()
    ir = make_ir()
    ir.save(case / "ir.json")
    rev1 = _write_revision(case, "REV-01", {"id": "REV-01", "reason": "改值", "values": {"R1": "470R"}})
    assert run(case, rev1, write=True)["pass"]
    # 手工改 ir.json，不经过修订链
    changed = IR.load(case / "ir.json")
    changed.components[0].value = "999R"
    changed.save(case / "ir.json")
    rev2 = _write_revision(case, "REV-02", {"id": "REV-02", "reason": "再改", "values": {"R2": "470R"}})
    report = run(case, rev2, write=True)
    assert report["pass"] and report["written"]
    assert report["chain"]["drift"] is True
    assert "不一致" in report["chain"]["driftNote"]
    assert report["chain"]["entry"]["drift"] is True


def test_cli_revise_history_and_restore(tmp_path) -> None:
    from typer.testing import CliRunner

    from wishboard.cli import app
    from wishboard.revise import run

    case = tmp_path / "cli-chain"
    case.mkdir()
    make_ir().save(case / "ir.json")
    rev1 = _write_revision(case, "REV-01", {"id": "REV-01", "reason": "改值", "values": {"R1": "470R"}})
    assert run(case, rev1, write=True)["pass"]

    runner = CliRunner()
    hist = runner.invoke(app, ["revise", str(case), "--history", "--json"])
    assert hist.exit_code == 0, hist.output
    assert "REV-01" in hist.output and "current" in hist.output

    restore = runner.invoke(app, ["revise", str(case), "--restore", "base", "--write", "--json"])
    assert restore.exit_code == 0, restore.output
    assert '"written": true' in restore.output.lower() or '"written":true' in restore.output.replace(" ", "")
    assert IR.load(case / "ir.json").components[0].value == "1k"

    missing = runner.invoke(app, ["revise", str(case)])
    assert missing.exit_code == 2
