"""打板前自动复核（review）：把人工复核清单变成结构化检查。

输出三类结果：
- blocker（阻断项）：不解决不应下单/贴片；
- action=auto_fix（可自动修复，配合 --fix 执行，如重算阻抗设计）；
- action=user_decision（需用户/板厂确认的外部决策，如叠层、料号、ESD/测试点）。
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import zipfile
from pathlib import Path

from . import impedance as imp_mod
from . import pcb_layout as layout_mod
from .ir import IR

_CAP_RE = re.compile(r"^C\d", re.I)
_RES_RE = re.compile(r"^R\d", re.I)
_IC_RE = re.compile(r"^(?:U|IC)\d")
_CONN_RE = re.compile(r"^(?:J|P|CN|CON|HDR|HEADER)\d*$", re.I)
_PROTECT_RE = re.compile(r"ESD|TVS|PESD|USBLC|SMAJ|SMF|FUSE|保险丝|自恢复", re.I)


def _load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _item(item_id: str, category: str, severity: str, title: str, detail: str,
          evidence: str, action: str = "none", suggestions: list[str] | None = None,
          fix: str | None = None) -> dict:
    out = {
        "id": item_id, "category": category, "severity": severity,
        "title": title, "detail": detail, "evidence": evidence, "action": action,
    }
    if suggestions:
        out["suggestions"] = suggestions
    if fix:
        out["fix"] = fix
    return out


def _passive_hint(designator: str, value: str, footprint: str) -> str:
    text = f"{value} {footprint}".lower()
    if _CAP_RE.match(designator):
        if any(k in text for k in ("10uf", "22uf", "1uf", "4.7uf")):
            return f"{designator}={value}：建议 X5R/X7R、耐压 ≥10–16V、0805，并补 LCSC 料号"
        if "100nf" in text or "0.1uf" in text:
            return f"{designator}={value}：建议 X7R、耐压 ≥16V、0805，并补 LCSC 料号"
        if "pf" in text:
            return f"{designator}={value}：建议 C0G/NP0、耐压 ≥50V、0805，并补 LCSC 料号"
        return f"{designator}={value}：确认容值/耐压/介质与 0805 封装并补 LCSC 料号"
    if _RES_RE.match(designator):
        return f"{designator}={value}：建议 1% 精度 0805 并补 LCSC 料号"
    return f"{designator}：补 Manufacturer Part / Supplier Part 料号"


def _check_bom(case: Path, items: list[dict]) -> dict:
    bom_path = case / "out" / "BOM.csv"
    if not bom_path.exists():
        items.append(_item("BOM-000", "bom", "blocker", "缺少 BOM.csv", "未找到 out/BOM.csv，无法核对器件料号与贴片清单",
                           "out/BOM.csv", "user_decision"))
        return {"ok": False}
    missing = []
    raw_bom = b""
    try:
        raw_bom = bom_path.read_bytes()
    except OSError:
        raw_bom = b""
    text_bom = ""
    for enc in ("utf-8-sig", "utf-16", "gb18030", "latin-1"):
        try:
            text_bom = raw_bom.decode(enc)
            if "Designator" in text_bom or "Comment" in text_bom or "位号" in text_bom:
                break
        except (UnicodeDecodeError, LookupError):
            continue
    rows = []
    for delim in ("\t", ","):
        try:
            cand = list(csv.DictReader(io.StringIO(text_bom), delimiter=delim))
        except (csv.Error, UnicodeError):
            cand = []
        if cand and any("Designator" in (k or "") or "位号" in (k or "") or "Comment" in (k or "") for k in cand[0].keys()):
            rows = cand
            break
    if not rows:
        try:
            rows = list(csv.DictReader(io.StringIO(text_bom), delimiter="\t"))
        except (csv.Error, UnicodeError):
            rows = []
    for row in rows:
        part = str(row.get("Manufacturer Part") or "").strip()
        supplier = str(row.get("Supplier Part") or "").strip()
        if part or supplier:
            continue
        desig = str(row.get("Designator") or "").strip()
        value = str(row.get("Value") or row.get("Comment") or "").strip()
        footprint = str(row.get("Footprint") or "").strip()
        missing.append((desig, value, footprint))
    if missing:
        hints = []
        for desig, value, footprint in missing:
            for ref in [x.strip() for x in desig.split(",") if x.strip()]:
                hints.append(_passive_hint(ref, value, footprint))
        items.append(_item(
            "BOM-001", "bom", "blocker",
            f"BOM 有 {len(missing)} 行器件缺少 Manufacturer/Supplier Part（涉及 {sum(len(d.split(',')) for d, _, _ in missing)} 个位号）",
            "贴片（PCBA）下单前需补齐 LCSC/供应商料号，并明确无源器件耐压/介质/精度；若为手焊请保留选型清单",
            "out/BOM.csv", "user_decision", hints,
        ))
    # 无源件未带耐压/精度字段
    passive_rows = [r for r in rows if _CAP_RE.match(str(r.get("Designator") or "").split(",")[0].strip())
                    or _RES_RE.match(str(r.get("Designator") or "").split(",")[0].strip())]
    if passive_rows:
        items.append(_item(
            "BOM-002", "bom", "info",
            "BOM 无源器件缺少耐压/介质/精度列",
            "BOM 仅含值+封装；如按 PCBA 下单，请在料号选型时确认电容耐压/介质（X7R/X5R/C0G）与电阻精度（1%）",
            "out/BOM.csv", "user_decision",
        ))
    return {"ok": not missing, "missingRows": len(missing)}


def _check_pcb_stackup(case: Path, ir: IR | None, report: dict, items: list[dict]) -> dict:
    if not report:
        items.append(_item("PCB-000", "pcb", "blocker", "缺少 out/pcb-report.json", "无法核对 DRC/飞线/叠层/阻抗设计",
                           "out/pcb-report.json", "user_decision"))
        return {"ok": False}
    if report.get("pass") is not True or report.get("drc") not in (0, None) or report.get("ratlines") not in (0, None):
        items.append(_item(
            "PCB-001", "pcb", "blocker", "PCB DRC/飞线未清零",
            f"pass={report.get('pass')} drc={report.get('drc')} ratlines={report.get('ratlines')} drcByType={report.get('drcByType')}",
            "out/pcb-report.json", "user_decision",
        ))
    # DRC 规则集名称与板层匹配
    rule = str(report.get("drcRuleName") or "")
    layers = report.get("layers") or (ir.board_layers if ir else None)
    if isinstance(layers, int) and layers >= 4 and rule and re.search(r"two layers|single layer|两层|单层", rule, re.I):
        items.append(_item(
            "DRC-001", "drc_rule", "warning", f"{layers} 层板仍使用规则集 {rule}",
            "多层规则相对两层规则主要放宽内层 0.5oz 与最小过孔/线宽下限，外层 1oz 间距、孔距 0.3mm 等关键值相同或更严；"
            "建议在客户端切换到 JLCPCB Capability(Multiple Layers Board) 或与板厂确认按 4 层能力生产（API 覆写系统规则未生效）",
            "out/pcb-report.json", "user_decision",
        ))
    # 阻抗与叠层
    if ir is not None and ir.differential_pairs:
        design = report.get("impedanceDesign") if isinstance(report.get("impedanceDesign"), dict) else None
        pairs_design = design.get("pairs") if design and isinstance(design.get("pairs"), list) else None
        if not pairs_design:
            model = _load_json(case / "eda.json").get("stackupModel")
            if isinstance(model, dict):
                items.append(_item(
                    "IMP-001", "stackup_impedance", "warning", "已配置 stackupModel 但 pcb-report 缺少 impedanceDesign",
                    "可自动按 stackupModel 重算并写回 pcb-report（或重新运行 pcb）",
                    "out/pcb-report.json", "auto_fix", fix="recompute_impedance_design",
                ))
            else:
                items.append(_item(
                    "IMP-002", "stackup_impedance", "blocker", "存在差分对但缺少阻抗设计模型",
                    "请在 eda.json 提供 stackupModel（介质厚度/Er/铜厚/间距/目标阻抗）或确认板厂叠层",
                    "eda.json", "user_decision",
                ))
        else:
            bad = [str(p.get("name")) for p in pairs_design if isinstance(p, dict) and not p.get("withinTolerance")]
            if bad:
                items.append(_item(
                    "IMP-003", "stackup_impedance", "blocker", "阻抗设计估算未达标：" + "、".join(bad),
                    "按 stackupModel 估算超出容差，需调整线宽/间距或叠层参数",
                    "out/pcb-report.json", "user_decision",
                ))
            model_out = design.get("model") if isinstance(design.get("model"), dict) else {}
            name = str(model_out.get("name") or "")
            note = str(design.get("note") or "")
            assumed = bool(re.search(r"assum|假设|design|估算", name + " " + note, re.I))
            if assumed:
                sample = pairs_design[0] if isinstance(pairs_design[0], dict) else {}
                widths = report.get("pairTrackWidths") if isinstance(report.get("pairTrackWidths"), dict) else {}
                neck = sum(int(v) for k, v in widths.items() if isinstance(v, (int, float)) and abs(float(k) - float(sample.get("widthMil", 0) or 0)) > 0.2)
                items.append(_item(
                    "IMP-004", "stackup_impedance", "blocker", "100Ω 阻抗为假设叠层设计估算，缺板厂确认",
                    f"模型 {name}；设计线宽 {sample.get('widthMil')}mil/间距 {sample.get('gapMil')}mil ≈ {sample.get('estimatedOhm')}Ω；"
                    f"EDA 只读叠层总厚 {((report.get('stackup') or {}).get('totalThickness'))}；"
                    f"实际布线另有非设计线宽段 {neck} 段（颈缩）。需板厂按实际叠层复核并做阻抗管控/测试条",
                    "out/pcb-report.json", "user_decision",
                ))
            else:
                items.append(_item(
                    "IMP-005", "stackup_impedance", "info", "阻抗设计估算在容差内",
                    f"模型 {name}；设计线宽 {pairs_design[0].get('widthMil')}mil/间距 {pairs_design[0].get('gapMil')}mil "
                    f"≈ {pairs_design[0].get('estimatedOhm')}Ω（仍建议板厂复核）",
                    "out/pcb-report.json", "none",
                ))
    return {"ok": True}


def _check_gerber(case: Path, ir: IR | None, report: dict, items: list[dict]) -> dict:
    out = case / "out"
    gz = out / "Gerber.zip"
    if not gz.exists():
        items.append(_item("GERC-000", "gerber_drill", "blocker", "缺少 Gerber.zip", "未找到制造文件压缩包", "out/Gerber.zip", "user_decision"))
        return {"ok": False}
    try:
        with zipfile.ZipFile(gz) as z:
            names = z.namelist()
            lower = [n.upper() for n in names]
            copper = [n for n in lower if n.endswith((".GTL", ".GBL", ".G1", ".G2", ".G3", ".G4"))]
            has_outline = any(n.endswith(".GKO") or "OUTLINE" in n for n in lower)
            drill_names = [n for n in names if n.startswith("Drill") and n.endswith(".DRL")]
            holes = []
            for dn in drill_names:
                txt = z.read(dn).decode("utf-8", "replace")
                tool = None
                for line in txt.splitlines():
                    m = re.match(r"^T\d+C([0-9.]+)", line.strip())
                    if m:
                        tool = float(m.group(1))
                        continue
                    if tool is not None and re.match(r"^X[-0-9.]+Y[-0-9.]+", line.strip()):
                        holes.append(tool)
    except (OSError, zipfile.BadZipFile) as exc:
        items.append(_item("GERC-001", "gerber_drill", "blocker", "Gerber.zip 无法读取", str(exc), "out/Gerber.zip", "user_decision"))
        return {"ok": False}
    issues = []
    if not copper or not has_outline or not drill_names:
        issues.append(f"铜层 {len(copper)} / 轮廓 {has_outline} / 钻孔文件 {len(drill_names)}")
    expected_layers = ir.board_layers if ir is not None else report.get("layers")
    if isinstance(expected_layers, int) and copper and len(copper) != expected_layers:
        issues.append(f"Gerber 铜层 {len(copper)} 与期望 {expected_layers} 不一致")
    for fn in ("BOM.csv", "PickAndPlace.csv", "Netlist.net"):
        fp = out / fn
        if not fp.exists() or fp.stat().st_size == 0:
            issues.append(f"缺少或为空：{fn}")
    if issues:
        items.append(_item("GERC-002", "gerber_drill", "blocker", "制造文件不完整", "；".join(issues), "out/", "user_decision"))
    # 安装孔数量与钻带核对
    holes_cfg = layout_mod.compute_mounting_holes(case) if (case / "ir.json").exists() else []
    if holes_cfg:
        want = [round(float(h["padMm"] if False else h["holeMm"]), 2) for h in holes_cfg]
        matched = 0
        for target in want:
            if any(abs(d - target) <= 0.05 for d in holes):
                matched += 1
        if matched < len(want):
            items.append(_item(
                "GERC-003", "gerber_drill", "blocker", f"安装孔未全部出现在钻带（期望 {len(want)}，匹配 {matched}）",
                f"IR/eda 声明安装孔 {len(want)} 个，钻带中同孔径孔数不足；请重新运行 pcb 导出制造文件",
                "out/Gerber.zip", "auto_fix",
            ))
        else:
            items.append(_item(
                "GERC-004", "gerber_drill", "info", f"制造文件与安装孔核对通过（{len(copper)} 铜层，安装孔 {len(want)} 个）",
                f"Gerber 条目 {len(names)}，钻孔文件 {len(drill_names)} 个", "out/Gerber.zip", "none",
            ))
    elif ir is not None and not holes_cfg:
        items.append(_item(
            "MECH-001", "mechanical", "warning", "未声明安装孔",
            "IR/eda 均未配置安装孔；请确认机械固定方式（可在 IR 增加 mounting_holes 或 eda.json mountingHoles）",
            "ir.json", "user_decision",
        ))
    return {"ok": not issues}


def _check_electrical(case: Path, ir: IR | None, items: list[dict]) -> dict:
    if ir is None:
        return {"ok": False}
    # 1) 高引脚数 IC 去耦数量
    net_map = {n.name: n for n in ir.nets}
    power_nets = {n.name for n in ir.nets if n.kind in ("power", "ground")}
    for comp in ir.components:
        if not _IC_RE.match(comp.ref):
            continue
        supply_pins = 0
        supply_nets: set[str] = set()
        for net in ir.nets:
            if net.kind != "power":
                continue
            cnt = sum(1 for ep in net.endpoints if ep.ref == comp.ref)
            if cnt:
                supply_pins += cnt
                supply_nets.add(net.name)
        if supply_pins >= 6:
            caps = []
            for c in ir.components:
                if not _CAP_RE.match(c.ref):
                    continue
                cnets = {n.name for n in ir.nets if any(ep.ref == c.ref for ep in n.endpoints)}
                if cnets & supply_nets and "GND" in cnets:
                    caps.append(c.ref)
            if len(caps) < max(4, supply_pins // 2):
                items.append(_item(
                    "ELEC-001", "electrical", "warning",
                    f"{comp.ref} 有 {supply_pins} 个电源引脚，但该电源网络仅 {len(caps)} 颗去耦电容（{','.join(caps) or '无'}）",
                    "建议对照参考设计确认是否需要在芯片四周补局部 100nF 去耦（改动需重新布局/布线）",
                    "ir.json", "user_decision",
                ))
    # 2) 连接器信号直连 IC（HPD / DET 等 5V 可能进入 IC）
    for net in ir.nets:
        if net.kind != "signal":
            continue
        if not re.search(r"HPD|DET|ID|INT|ENABLE", net.name, re.I):
            continue
        conn = [ep.ref for ep in net.endpoints if _CONN_RE.match(ep.ref)]
        ic = [ep.ref for ep in net.endpoints if _IC_RE.match(ep.ref)]
        others = [ep.ref for ep in net.endpoints if ep.ref not in conn and ep.ref not in ic]
        if conn and ic and not others:
            items.append(_item(
                "ELEC-002", "electrical", "warning",
                f"网络 {net.name} 由连接器直连 {','.join(sorted(set(ic)))}（无串阻/电平/保护）",
                "请对照 IC 数据手册确认该引脚耐压（如 HDMI HPD 为 5V 信号）及是否需要电平转换/保护",
                "ir.json", "user_decision",
            ))
    # 3) 测试点与 ESD/保护
    if not any(re.match(r"^TP\d", c.ref, re.I) for c in ir.components):
        items.append(_item(
            "ELEC-003", "electrical", "info", "未设计测试点",
            "建议评估 I2C/复位/电源轨等关键信号测试点（量产与首板调试用）",
            "ir.json", "user_decision",
        ))
    has_conn = any(_CONN_RE.match(c.ref) for c in ir.components)
    has_protect = any(_PROTECT_RE.search(f"{c.part} {c.value or ''} {c.note or ''}") for c in ir.components)
    if has_conn and not has_protect:
        items.append(_item(
            "ELEC-004", "electrical", "warning", "外部接口未配置 ESD/TVS/保险丝保护",
            "按产品定位确认是否增加 ESD/TVS、5V 输入防反接/保险丝（当前 BOM 无相关器件）",
            "ir.json", "user_decision",
        ))
    return {"ok": True}


def _check_verify_artifacts(case: Path, items: list[dict]) -> dict:
    rep = _load_json(case / "out" / "verify-report.json")
    if not rep:
        items.append(_item("VER-000", "verify", "warning", "缺少 verify-report.json", "建议先运行 wishboard verify 生成统一验证结果",
                           "out/verify-report.json", "user_decision"))
        return {"ok": False}
    if rep.get("pass") is not True:
        failed = [str(x.get("id")) for x in rep.get("checks", []) if isinstance(x, dict) and not x.get("ok")]
        items.append(_item("VER-001", "verify", "blocker", "统一验证未通过", "失败项：" + "、".join(failed or ["unknown"]),
                           "out/verify-report.json", "user_decision"))
        return {"ok": False}
    items.append(_item("VER-002", "verify", "info", "统一验证 10/10 通过", str((rep.get("summary") or {})), "out/verify-report.json", "none"))
    return {"ok": True}


def apply_auto_fixes(case_dir: str | Path) -> list[dict]:
    """执行可自动修复项；当前支持：按 stackupModel 重算 impedanceDesign 并写回 pcb-report。"""
    case = Path(case_dir).resolve()
    applied: list[dict] = []
    report_path = case / "out" / "pcb-report.json"
    report = _load_json(report_path)
    design = imp_mod.design(case)
    if report and design:
        if report.get("impedanceDesign") != design:
            report["impedanceDesign"] = design
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            applied.append({"fix": "recompute_impedance_design", "ok": True})
    return applied


def review_case(case_dir: str | Path, *, auto_fix: bool = False, write: bool = True) -> dict:
    case = Path(case_dir).resolve()
    if not case.exists():
        raise FileNotFoundError(f"案例目录不存在：{case}")
    fixes: list[dict] = []
    if auto_fix:
        fixes = apply_auto_fixes(case)
    ir_path = case / "ir.json"
    ir = None
    if ir_path.exists():
        try:
            ir = IR.load(ir_path)
        except Exception:  # noqa: BLE001
            ir = None
    report = _load_json(case / "out" / "pcb-report.json")
    items: list[dict] = []
    checks = {
        "verify": _check_verify_artifacts(case, items),
        "bom": _check_bom(case, items),
        "pcb": _check_pcb_stackup(case, ir, report, items),
        "gerber": _check_gerber(case, ir, report, items),
        "electrical": _check_electrical(case, ir, items),
    }
    if ir is not None:
        holes = layout_mod.compute_mounting_holes(case, ir) if hasattr(layout_mod, "compute_mounting_holes") else []
        if holes and any(not str(h.get("net") or "") for h in holes):
            items.append(_item(
                "MECH-002", "mechanical", "info",
                f"安装孔 {len(holes)} 个为独立金属化焊环（未接网络）",
                "机械安装可用；若需机壳接地/屏蔽接地，请确认是否连到 GND",
                "ir.json", "user_decision",
            ))
    counts = {
        "blockers": sum(1 for i in items if i["severity"] == "blocker"),
        "warnings": sum(1 for i in items if i["severity"] == "warning"),
        "info": sum(1 for i in items if i["severity"] == "info"),
        "autoFixable": sum(1 for i in items if i.get("action") == "auto_fix"),
        "needsUserDecision": sum(1 for i in items if i.get("action") == "user_decision"),
    }
    out = {
        "case": case.name,
        "pass": counts["blockers"] == 0,
        "summary": counts,
        "checks": {k: {"ok": bool(v.get("ok"))} for k, v in checks.items()},
        "items": items,
        "autoFixesApplied": fixes,
    }
    report_path = case / "out" / "review-report.json"
    if write:
        (case / "out").mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        out["reportPath"] = str(report_path)
    return out
