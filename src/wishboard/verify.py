"""统一验证：把各阶段报告与最终产物汇总成一份可判定的验收结论。

原则：只读取已经落盘的文件与报告，不调用 EDA；需要真机回读的部分由
schematic / pcb 阶段各自执行并把结果写进报告，verify 负责核对证据是否完整、
数值是否满足验收口径，并给出下一步动作。
"""

from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .ir import IR
from .schematic import load_expected

NEXT_ACTIONS = {
    "ir": "先修正 ir.json 的结构问题（重新 plan 或手动修复后再跑 verify）",
    "mapping": "运行 wishboard map <case> 并处理 devices.json 的 unmatched 项",
    "i2cPullups": "为 I2C 的 SDA/SCL 各加 4.7k 上拉到电源（可用 wishboard revise 增补器件/网络）",
    "decoupling": "为缺少去耦的 IC 电源轨补 100nF 对地电容（可用 wishboard revise 增补）",
    "powerGround": "修正网络 kind 或网络命名，避免电源/地混淆",
    "project": "确认 cases/<case>/eda.json 的 eprj3 指向存在的工程，且工程目录含 .esch2 与 .epcb2",
    "schematic": "运行 wishboard schematic <case> --session <id> 补连并逐引脚复核",
    "layout": "运行 wishboard layout <case> --session <id>，查看 out/schlayout-report.json 中失败项",
    "pcb": "运行 wishboard pcb <case> --session <id>，修复 DRC/飞线（可调整板框或 eda.json 的 gapMil）",
    "artifacts": "重新运行 wishboard pcb <case> 导出 Gerber/BOM/坐标/网表并确认文件非空",
}

_I2C_NET_RE = re.compile(r"(?:^|_)(SDA|SCL)(?:$|_)", re.I)
_IC_REF_RE = re.compile(r"^(U|IC|LCD)\d")
_CAP_REF_RE = re.compile(r"^C\d")
_GND_NAME_RE = re.compile(r"(?:^|_)(GND|AGND|DGND|PGND|VSS)(?:_|$)", re.I)
_PWR_NAME_RE = re.compile(r"(?:^|_)(VCC|VDD|VBUS|VIN|VPP|3V3|5V)(?:_|$)", re.I)


def _load_json(path: Path) -> tuple[Any | None, str | None]:
    if not path.exists():
        return None, f"缺少 {path.name}"
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"读取 {path.name} 失败：{exc}"


def _check(cid: str, title: str, ok: bool, detail: str, evidence: str) -> dict:
    return {"id": cid, "title": title, "ok": bool(ok), "detail": detail, "evidence": evidence}


def _declared_project(case: Path) -> Path | None:
    eda_path = case / "eda.json"
    if not eda_path.exists():
        return None
    try:
        raw = json.loads(eda_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    eprj3 = str(raw.get("eprj3") or "").strip()
    if not eprj3:
        return None
    path = Path(eprj3)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[2] / path
    return path


def _check_ir(case: Path) -> tuple[IR | None, dict]:
    path = case / "ir.json"
    raw, err = _load_json(path)
    if raw is None:
        return None, _check("ir", "IR 结构自检", False, err or "ir.json 不存在", "ir.json")
    try:
        ir = IR.model_validate(raw)
        ir.assert_valid()
    except Exception as exc:  # noqa: BLE001 - pydantic 与 IR 自检都可能抛异常
        return None, _check("ir", "IR 结构自检", False, str(exc)[:500], "ir.json")
    stats = ir.stats()
    detail = (
        f"器件 {stats['components']} / 网络 {stats['nets']} / 端点 {stats['endpoints']}，"
        f"电源地网络 {stats['power_nets']} 个"
    )
    return ir, _check("ir", "IR 结构自检", True, detail, "ir.json")


def _check_mapping(case: Path, ir: IR) -> dict:
    path = case / "devices.json"
    raw, err = _load_json(path)
    if raw is None:
        return _check("mapping", "器件映射完整性", False, err or "devices.json 不存在", "devices.json")
    devices = raw.get("devices") if isinstance(raw, dict) else raw
    if not isinstance(devices, list):
        return _check("mapping", "器件映射完整性", False, "devices.json 缺少 devices 数组", "devices.json")
    mapped = {
        str(item.get("ref")) for item in devices
        if isinstance(item, dict) and item.get("ref") and item.get("device")
    }
    wanted = {comp.ref for comp in ir.components}
    missing = sorted(wanted - mapped)
    declared = raw.get("summary") if isinstance(raw, dict) else None
    declared_ok = True if not isinstance(declared, dict) else bool(declared.get("pass", True))
    ok = not missing and declared_ok
    detail = f"已匹配 {len(wanted) - len(missing)} / {len(wanted)}"
    if missing:
        detail += f"；未匹配：{'、'.join(missing[:8])}" + ("…" if len(missing) > 8 else "")
    elif not declared_ok:
        detail += "；devices.json 的 summary.pass 为 false"
    return _check("mapping", "器件映射完整性", ok, detail, "devices.json")


def _nets_by_ref(ir: IR) -> dict[str, list[tuple[str, str, str]]]:
    by_ref: dict[str, list[tuple[str, str, str]]] = {comp.ref: [] for comp in ir.components}
    for net in ir.nets:
        for ep in net.endpoints:
            if ep.ref in by_ref:
                by_ref[ep.ref].append((net.name, net.kind, ep.pin))
    return by_ref


def _check_i2c_pullups(ir: IR) -> dict:
    nets = [net for net in ir.nets if net.kind != "noconnect" and _I2C_NET_RE.search(net.name)]
    if not nets:
        return _check("i2cPullups", "I2C 上拉检查", True, "未检测到 I2C SDA/SCL 网络", "ir.json")
    by_ref = _nets_by_ref(ir)
    missing: list[str] = []
    for net in nets:
        ok = False
        for ep in net.endpoints:
            if not ep.ref.upper().startswith("R"):
                continue
            for other_name, other_kind, _pin in by_ref.get(ep.ref, []):
                if other_name != net.name and other_kind == "power":
                    ok = True
                    break
            if ok:
                break
        if not ok:
            missing.append(net.name)
    detail = f"I2C 网络 {len(nets)} 条：{'、'.join(net.name for net in nets)}"
    if missing:
        detail += f"；缺少上拉到电源：{'、'.join(missing)}"
    else:
        detail += "，均有上拉到电源"
    return _check("i2cPullups", "I2C 上拉检查", not missing, detail, "ir.json")


def _check_decoupling(ir: IR) -> dict:
    by_ref = _nets_by_ref(ir)
    caps_pg: set[str] = set()
    for comp in ir.components:
        if not _CAP_REF_RE.match(comp.ref):
            continue
        nets = by_ref.get(comp.ref, [])
        if any(kind == "power" for _name, kind, _pin in nets) and any(kind == "ground" for _name, kind, _pin in nets):
            caps_pg.update(name for name, kind, _pin in nets if kind == "power")
    bad: list[dict] = []
    checked = 0
    for comp in ir.components:
        if not _IC_REF_RE.match(comp.ref):
            continue
        nets = by_ref.get(comp.ref, [])
        powers = sorted({name for name, kind, _pin in nets if kind == "power"})
        grounds = {name for name, kind, _pin in nets if kind == "ground"}
        if not powers or not grounds:
            continue
        checked += 1
        missing = [rail for rail in powers if rail not in caps_pg]
        if missing:
            bad.append({"ref": comp.ref, "rails": missing})
    ok = not bad
    detail = f"检查 {checked} 个有电源/地的 IC；"
    if ok:
        detail += "所有电源轨均有对地去耦电容"
    else:
        sample = "；".join(f"{item['ref']} 缺 {','.join(item['rails'])}" for item in bad[:8])
        detail += f"{len(bad)} 个 IC 电源轨缺少去耦电容：{sample}" + ("…" if len(bad) > 8 else "")
    return _check("decoupling", "去耦电容覆盖", ok, detail, "ir.json")


def _check_power_ground(ir: IR) -> dict:
    issues: list[str] = []
    for net in ir.nets:
        if net.kind == "power" and _GND_NAME_RE.search(net.name):
            issues.append(f"{net.name} 标为 power 但命名像地网络")
        elif net.kind == "ground" and _PWR_NAME_RE.search(net.name):
            issues.append(f"{net.name} 标为 ground 但命名像电源网络")
    detail = "电源/地网络 kind 与命名一致" if not issues else "；".join(issues[:10])
    return _check("powerGround", "电源/地命名一致性", not issues, detail, "ir.json")


def _check_project(case: Path) -> dict:
    path = _declared_project(case)
    if path is None:
        return _check("project", "设计工程文件", False, "eda.json 缺失或未声明 eprj3", "eda.json")
    if not path.exists():
        return _check("project", "设计工程文件", False, f"工程文件不存在：{path.name}", "eda.json")
    root = path.parent
    try:
        sch = sorted(root.rglob("*.esch2"))
        pcb = sorted(root.rglob("*.epcb2"))
    except OSError as exc:
        return _check("project", "设计工程文件", False, f"扫描工程目录失败：{exc}", "eda.json")
    ok = bool(sch) and bool(pcb)
    detail = f"工程 {path.name}；原理图源文件 {len(sch)} 个，PCB 源文件 {len(pcb)} 个"
    if not ok:
        detail += "；缺少 .esch2 或 .epcb2"
    return _check("project", "设计工程文件", ok, detail, "eda.json")


def _check_schematic(case: Path, expected_total: int | None) -> dict:
    path = case / "out" / "schematic-report.json"
    raw, err = _load_json(path)
    if not isinstance(raw, dict):
        return _check("schematic", "原理图逐引脚一致", False, err or "schematic-report.json 格式不对", "out/schematic-report.json")
    missing = raw.get("missing") or []
    wrong = raw.get("wrong") or []
    bad_nc = raw.get("badNoConnect") or []
    total, matched = raw.get("total"), raw.get("matched")
    ok = (
        bool(raw.get("pass"))
        and isinstance(total, int)
        and isinstance(matched, int)
        and matched == total
        and not missing and not wrong and not bad_nc
        and (expected_total is None or total == expected_total)
    )
    detail = (
        f"一致 {matched}/{total}；未连 {len(missing)}、名字不符 {len(wrong)}、"
        f"悬空脚误连 {len(bad_nc)}"
    )
    if expected_total is not None and total != expected_total:
        detail += f"；IR 期望端点数 {expected_total}，报告 total={total}（报告可能过期）"
    elif expected_total is None:
        detail += "；IR 期望端点数无法计算"
    return _check("schematic", "原理图逐引脚一致", ok, detail, "out/schematic-report.json")


def _check_layout(case: Path) -> dict:
    path = case / "out" / "schlayout-report.json"
    raw, err = _load_json(path)
    if not isinstance(raw, dict):
        return _check("layout", "原理图排版与规则", False, err or "schlayout-report.json 格式不对", "out/schlayout-report.json")
    pages = raw.get("pages") or []
    rules = raw.get("rules") or {}
    bad_pages = [str(p.get("page")) for p in pages if not p.get("pass")]
    ok = bool(raw.get("pass")) and bool(rules.get("pass")) and bool(pages) and not bad_pages
    detail = f"页数 {len(pages)}；失败页：{'、'.join(bad_pages) if bad_pages else '无'}"
    if pages:
        overlaps = sum(int(p.get("overlaps") or 0) for p in pages)
        tb_hits = sum(int(p.get("titleBlockHits") or 0) for p in pages)
        detail += f"；重叠 {overlaps}、压标题栏 {tb_hits}"
    return _check("layout", "原理图排版与规则", ok, detail, "out/schlayout-report.json")


def _check_pcb(case: Path, ir: IR | None = None) -> dict:
    path = case / "out" / "pcb-report.json"
    raw, err = _load_json(path)
    if not isinstance(raw, dict):
        return _check("pcb", "PCB 布通与 DRC", False, err or "pcb-report.json 格式不对", "out/pcb-report.json")
    ratlines, drc = raw.get("ratlines"), raw.get("drc")
    ok = raw.get("pass") is True and ratlines == 0 and drc == 0
    detail = f"飞线 {ratlines}、DRC {drc}、走线 {raw.get('tracks')}、过孔 {raw.get('vias')}"
    slot_violations = raw.get("slotViolations") if isinstance(raw.get("slotViolations"), list) else []
    if slot_violations:
        detail += f"（其中槽区 {len(slot_violations)} 条）"
    extras: list[str] = []
    if ir is not None and ir.board_layers is not None:
        actual_layers = raw.get("layers")
        enabled = raw.get("enabledCopperLayers") if isinstance(raw.get("enabledCopperLayers"), list) else []
        if actual_layers != ir.board_layers or (enabled and len(enabled) != ir.board_layers):
            ok = False
            extras.append(f"层数不符（期望 {ir.board_layers}，报告 {actual_layers}，启用 {len(enabled)}）")
        else:
            extras.append(f"{ir.board_layers} 层")
    stack = raw.get("stackup") if isinstance(raw.get("stackup"), dict) else {}
    thick = stack.get("totalThickness")
    unit = str(stack.get("unit") or "").lower()
    if isinstance(thick, (int, float)) and thick > 0:
        if "mil" in unit:
            thick_mm = float(thick) * 0.0254
        elif "inch" in unit:
            thick_mm = float(thick) * 25.4
        else:
            thick_mm = float(thick)
        if ir is not None and ir.board_thickness_mm:
            if abs(thick_mm - ir.board_thickness_mm) <= 0.2:
                extras.append(f"叠层板厚读回 {thick_mm:.3f}mm（目标 {ir.board_thickness_mm}mm；EDA 只读）")
            else:
                ok = False
                extras.append(f"叠层板厚读回 {thick_mm:.3f}mm，偏离目标 {ir.board_thickness_mm}mm")
        else:
            extras.append(f"叠层板厚读回 {thick_mm:.3f}mm")
    if ir is not None and ir.differential_pairs:
        pairs = raw.get("differentialPairs") if isinstance(raw.get("differentialPairs"), list) else []
        have = {
            (str(p.get("positiveNet") or ""), str(p.get("negativeNet") or ""))
            for p in pairs if isinstance(p, dict)
        }
        missing = [dp.name for dp in ir.differential_pairs if (dp.positive_net, dp.negative_net) not in have]
        if missing:
            ok = False
            extras.append("缺少差分对：" + "、".join(missing))
        else:
            extras.append(f"差分对 {len(ir.differential_pairs)} 对已创建/回读")
        targets = sorted({dp.impedance_ohm for dp in ir.differential_pairs if dp.impedance_ohm})
        if targets:
            design = raw.get("impedanceDesign") if isinstance(raw.get("impedanceDesign"), dict) else None
            pairs_design = design.get("pairs") if design and isinstance(design.get("pairs"), list) else None
            if pairs_design:
                by_name = {str(item.get("name")): item for item in pairs_design if isinstance(item, dict)}
                bad = [
                    dp.name for dp in ir.differential_pairs
                    if dp.impedance_ohm is not None and not (by_name.get(dp.name) or {}).get("withinTolerance")
                ]
                if bad:
                    ok = False
                    extras.append("阻抗设计估算未达标：" + "、".join(bad))
                else:
                    sample = pairs_design[0]
                    model = design.get("model") if isinstance(design.get("model"), dict) else {}
                    widths = raw.get("pairTrackWidths") if isinstance(raw.get("pairTrackWidths"), dict) else {}
                    w_txt = ""
                    if widths:
                        items = sorted(widths.items(), key=lambda kv: str(kv[0]))
                        w_txt = "；布线实际线宽 " + "、".join(f"{k}mil×{v}" for k, v in items) + " 段"
                    extras.append(
                        f"差分阻抗设计估算 {len(ir.differential_pairs)} 对 目标 {'/'.join(str(x) for x in targets)}Ω"
                        f"（宽 {sample.get('widthMil')}mil/距 {sample.get('gapMil')}mil{w_txt}，模型 {model.get('name', 'custom')}，需板厂复核）"
                    )
            else:
                extras.append("差分阻抗目标 " + "/".join(str(x) for x in targets) + "Ω（无求解接口/模型，未自动验证）")
        tune = raw.get("lengthTune") if isinstance(raw.get("lengthTune"), dict) else None
        tune_pairs = tune.get("pairs") if tune and isinstance(tune.get("pairs"), list) else None
        if tune_pairs:
            cleaned = [p for p in tune_pairs if isinstance(p, dict)]
            tuned_n = sum(1 for p in cleaned if p.get("status") == "tuned")
            within_n = sum(1 for p in cleaned if p.get("status") == "within-tolerance")
            resids = [float(p.get("residualAfter")) for p in cleaned if isinstance(p.get("residualAfter"), (int, float))]
            tol = tune.get("toleranceMil") if isinstance(tune.get("toleranceMil"), (int, float)) else None
            max_r = max(resids) if resids else None
            over = [
                str(p.get("name")) for p in cleaned
                if tol is not None and isinstance(p.get("residualAfter"), (int, float))
                and float(p.get("residualAfter")) > float(tol) + 0.05
            ]
            if over:
                ok = False
                extras.append("差分等长残差超容差：" + "、".join(over))
            elif max_r is not None and tol is not None:
                extras.append(
                    f"差分等长 {len(cleaned)} 对（加凸起调整 {tuned_n} 对、容差内 {within_n} 对，"
                    f"最大残差 {max_r:.2f}mil / 容差 {float(tol):.2f}mil）"
                )
        phys = raw.get("physicalFix") if isinstance(raw.get("physicalFix"), dict) else None
        if phys:
            moves = phys.get("viaMoves") if isinstance(phys.get("viaMoves"), list) else []
            del_v = phys.get("deletedVias") if isinstance(phys.get("deletedVias"), list) else []
            nudges = phys.get("nudges") if isinstance(phys.get("nudges"), list) else []
            if moves or del_v or nudges:
                extras.append(f"物理 DRC 修复：移动过孔 {len(moves)}、删除冗余过孔 {len(del_v)}、走线外推 {len(nudges)}")
    if extras:
        detail += "；" + "；".join(extras)
    return _check("pcb", "PCB 布通与 DRC", ok, detail, "out/pcb-report.json")


def _check_artifacts(case: Path) -> dict:
    out = case / "out"
    names = ("Gerber.zip", "BOM.csv", "PickAndPlace.csv", "Netlist.net")
    missing = [name for name in names if not (out / name).exists()]
    zero = [name for name in names if (out / name).exists() and (out / name).stat().st_size == 0]
    problems: list[str] = []
    if missing:
        problems.append("缺少 " + "、".join(missing))
    if zero:
        problems.append("空文件 " + "、".join(zero))
    gerber = out / "Gerber.zip"
    layer_info = ""
    if gerber.exists() and gerber.stat().st_size > 0:
        try:
            with zipfile.ZipFile(gerber) as zf:
                upper = [info.filename.upper() for info in zf.infolist()]
            has_top = any(name.endswith(".GTL") for name in upper)
            has_bottom = any(name.endswith(".GBL") for name in upper)
            has_outline = any(name.endswith(".GKO") or "OUTLINE" in name for name in upper)
            has_drill = any(name.endswith(".DRL") or name.endswith(".XLN") for name in upper)
            if not (has_top and has_bottom and has_outline and has_drill):
                problems.append("Gerber.zip 缺少铜层/板框/钻孔文件")
            layer_info = f"；Gerber 条目 {len(upper)} 个"
        except (zipfile.BadZipFile, OSError):
            problems.append("Gerber.zip 不是有效 zip")
    ok = not problems
    detail = ("四份制造文件齐全且有效" if ok else "；".join(problems)) + layer_info
    return _check("artifacts", "制造文件完整性", ok, detail, "out/")


def verify_case(case_dir: str | Path, *, write: bool = True) -> dict:
    """读取案例产物并给出统一验收结论；默认写 out/verify-report.json。"""
    case = Path(case_dir).resolve()
    if not case.exists():
        raise FileNotFoundError(f"案例目录不存在：{case}")

    checks: list[dict] = []
    ir, ir_check = _check_ir(case)
    checks.append(ir_check)

    expected_total: int | None = None
    if ir is not None:
        try:
            expected, noconnect = load_expected(case)
            expected_total = len(expected) + len(noconnect)
        except Exception:  # noqa: BLE001 - 期望值只用于交叉核对，失败时报告里标注
            expected_total = None
        checks.append(_check_mapping(case, ir))
    else:
        checks.append(_check("mapping", "器件映射完整性", False, "IR 无效，无法核对器件映射", "devices.json"))
    if ir is not None:
        checks.append(_check_i2c_pullups(ir))
        checks.append(_check_decoupling(ir))
        checks.append(_check_power_ground(ir))
    else:
        checks.append(_check("i2cPullups", "I2C 上拉检查", False, "IR 无效，无法检查 I2C 上拉", "ir.json"))
        checks.append(_check("decoupling", "去耦电容覆盖", False, "IR 无效，无法检查去耦", "ir.json"))
        checks.append(_check("powerGround", "电源/地命名一致性", False, "IR 无效，无法检查电源地", "ir.json"))

    checks.append(_check_project(case))
    checks.append(_check_schematic(case, expected_total))
    checks.append(_check_layout(case))
    checks.append(_check_pcb(case, ir))
    checks.append(_check_artifacts(case))

    failed = [item for item in checks if not item["ok"]]
    actions: list[str] = []
    for item in failed:
        action = NEXT_ACTIONS.get(item["id"])
        if action and action not in actions:
            actions.append(action)
    if any(item["id"] == "pcb" for item in failed):
        pcb_report, _err = _load_json(case / "out" / "pcb-report.json")
        if isinstance(pcb_report, dict) and pcb_report.get("slotViolations"):
            slot_items = [it for it in pcb_report["slotViolations"] if isinstance(it, dict)]
            layers = sorted({str(layer) for it in slot_items for layer in (it.get("layers") or [])})
            coords = "、".join(
                f"({it.get('x')},{it.get('y')},层{','.join(str(x) for x in (it.get('layers') or []))})"
                for it in slot_items[:5]
            )
            action = (
                f"PCB 槽区违例 {len(slot_items)} 条（层 {','.join(layers) or '?'}）：坐标 {coords}；"
                "在客户端将对应走线绕开槽区/换层，或在槽区周围留禁布带后重跑 pcb"
            )
            if action not in actions:
                actions.append(action)

    out = case / "out"
    out.mkdir(parents=True, exist_ok=True)
    report_path = out / "verify-report.json"
    report = {
        "case": case.name,
        "pass": not failed,
        "summary": {
            "total": len(checks),
            "passed": len(checks) - len(failed),
            "failed": len(failed),
        },
        "checkedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "checks": checks,
        "failed": [item["id"] for item in failed],
        "nextActions": actions,
    }
    if write:
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report["reportPath"] = str(report_path)
    return report
