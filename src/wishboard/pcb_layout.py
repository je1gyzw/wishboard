"""PCB 智能布局规则：从网表和案例配置计算功能区聚类、去耦/就近目标。

规则与 EDA 执行解耦：
- 本模块只做确定性计算（纯 Python，可单测），产出 layout plan；
- pcb.PREPARE_JS 拿着 plan 里每个器件的真实包围盒执行摆放：
  1. 按网表聚类结果让同一功能块连续摆放；
  2. 去耦电容/显式 near 目标在目标器件四周找不重叠的空位就近摆放，找不到就回退原网格位置；
  3. 原有网格/分行排布、edgeRefs 贴边逻辑保留为兜底。

配置位于案例 eda.json 的 layoutRules（都可不写，使用默认值）：
{
  "layoutRules": {
    "enabled": true,
    "cluster": true,
    "decapNear": true,
    "clusterMaxParts": 14,
    "decapGapMil": 40,
    "decapClearMil": 30,
    "decapMaxOffsetMil": 240,
    "decapTargets": {"C5": "U2"}
  }
}
另外会读取 schematic.json 的 near 规则（{\"C5\": {\"target\": \"U2\"}}）作为显式就近目标。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import experience as exp_mod
from .ir import IR

DEFAULT_RULES: dict = {
    "enabled": True,
    "cluster": True,
    "decapNear": True,
    "clusterMaxParts": 14,
    "decapGapMil": 40,
    "decapClearMil": 30,
    "decapMaxOffsetMil": 240,
    "autoEdgeConnectors": False,
    "autoEdgeLayout": False,
    "fanoutKeepoutMil": 0,
    "mountingHoleEdgeMarginMm": 1.1,
    "thermalMinDistanceMil": 400,
}

_PASSIVE_RE = re.compile(r"^[RCLD]\d")
_CAP_RE = re.compile(r"^C\d")
_CONNECTOR_RE = re.compile(r"^(?:J|P|CN)\d+$|^(?:CON|HDR|HEADER)\d*$", re.I)
_IC_REF_RE = re.compile(r"^(?:U|IC|LCD)\d")
_RULE_EXTRA_KEYS = ("connectorSides", "thermalSensitive", "heatSources", "separationRules")


def is_passive(ref: str) -> bool:
    """R1/C5/L2/D3 这类两脚无源件；LCD1/LED1/DS1 不算（首字母后不是数字）。"""
    return bool(_PASSIVE_RE.match(ref))


def _explicit_rule_block(case: Path) -> dict:
    config_path = case / "eda.json"
    if not config_path.exists():
        return {}
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    block = raw.get("layoutRules") if isinstance(raw, dict) else None
    return block if isinstance(block, dict) else {}


def _coerce_rules(rules: dict) -> dict:
    rules = dict(rules)
    rules["enabled"] = bool(rules.get("enabled", True))
    rules["cluster"] = bool(rules.get("cluster", True))
    rules["decapNear"] = bool(rules.get("decapNear", True))
    try:
        rules["clusterMaxParts"] = max(2, int(rules.get("clusterMaxParts", 14)))
    except (TypeError, ValueError):
        rules["clusterMaxParts"] = 14
    for key, default in (("decapGapMil", 40), ("decapClearMil", 30), ("decapMaxOffsetMil", 240)):
        try:
            rules[key] = max(0, int(rules.get(key, default)))
        except (TypeError, ValueError):
            rules[key] = default
    targets = rules.get("decapTargets")
    if isinstance(targets, dict):
        rules["decapTargets"] = {
            str(ref): str(target) for ref, target in targets.items()
            if str(ref).strip() and str(target).strip()
        }
    else:
        rules["decapTargets"] = {}
    rules["autoEdgeConnectors"] = bool(rules.get("autoEdgeConnectors", False))
    rules["autoEdgeLayout"] = bool(rules.get("autoEdgeLayout", False))
    try:
        rules["fanoutKeepoutMil"] = max(0, int(rules.get("fanoutKeepoutMil", 0)))
    except (TypeError, ValueError):
        rules["fanoutKeepoutMil"] = 0
    try:
        rules["mountingHoleEdgeMarginMm"] = max(0.0, float(rules.get("mountingHoleEdgeMarginMm", 1.1)))
    except (TypeError, ValueError):
        rules["mountingHoleEdgeMarginMm"] = 1.1
    try:
        rules["thermalMinDistanceMil"] = max(0, int(rules.get("thermalMinDistanceMil", 400)))
    except (TypeError, ValueError):
        rules["thermalMinDistanceMil"] = 400
    sides = rules.get("connectorSides")
    if isinstance(sides, dict):
        rules["connectorSides"] = {
            str(ref).strip(): str(side).strip().lower()
            for ref, side in sides.items()
            if str(ref).strip() and str(side).strip().lower() in ("top", "bottom", "left", "right")
        }
    else:
        rules["connectorSides"] = {}
    for key in ("thermalSensitive", "heatSources"):
        raw = rules.get(key)
        if isinstance(raw, str):
            raw = [raw]
        if isinstance(raw, list):
            seen: list[str] = []
            for item in raw:
                text = str(item).strip()
                if text and text not in seen:
                    seen.append(text)
            rules[key] = seen
        else:
            rules[key] = []
    raw_rules = rules.get("separationRules")
    rules["separationRules"] = raw_rules if isinstance(raw_rules, list) else []
    return rules


def load_rules(case_dir: str | Path) -> dict:
    case = Path(case_dir)
    rules = dict(DEFAULT_RULES)
    block = _explicit_rule_block(case)
    for key in DEFAULT_RULES:
        if key in block and block[key] is not None:
            rules[key] = block[key]
    targets = block.get("decapTargets") or block.get("nearTargets")
    if isinstance(targets, dict):
        rules["decapTargets"] = targets
    for key in _RULE_EXTRA_KEYS:
        if key in block:
            rules[key] = block[key]
    return _coerce_rules(rules)


def _signal_adjacency(ir: IR) -> dict[str, dict[str, int]]:
    """信号网络（排除电源/地/悬空）上两两器件的共享网络计数。"""
    refs = {comp.ref for comp in ir.components}
    adj: dict[str, dict[str, int]] = {ref: {} for ref in refs}
    for net in ir.nets:
        if net.kind != "signal":
            continue
        members = sorted({ep.ref for ep in net.endpoints if ep.ref in refs})
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                a, b = members[i], members[j]
                adj[a][b] = adj[a].get(b, 0) + 1
                adj[b][a] = adj[b].get(a, 0) + 1
    return adj


def _nets_by_ref(ir: IR) -> dict[str, list]:
    by_ref: dict[str, list] = {comp.ref: [] for comp in ir.components}
    for net in ir.nets:
        for ep in net.endpoints:
            if ep.ref in by_ref and net not in by_ref[ep.ref]:
                by_ref[ep.ref].append(net)
    return by_ref


def compute_near_targets(case_dir: str | Path, ir: IR, rules: dict) -> dict[str, str]:
    """显式配置/schematic near/自动去耦电容 → 目标器件位号。"""
    case = Path(case_dir)
    refs = {comp.ref for comp in ir.components}
    targets: dict[str, str] = {}
    for ref, target in (rules.get("decapTargets") or {}).items():
        if ref in refs and target in refs and ref != target:
            targets[ref] = target

    sch_path = case / "schematic.json"
    if sch_path.exists():
        try:
            sch = json.loads(sch_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            sch = {}
        near = sch.get("near") if isinstance(sch, dict) else None
        if isinstance(near, dict):
            for ref, rule in near.items():
                if not isinstance(rule, dict):
                    continue
                target = str(rule.get("target") or "").strip()
                if ref in refs and target in refs and target != ref and ref not in targets:
                    targets[ref] = target

    if not rules.get("decapNear", True):
        return targets

    by_ref = _nets_by_ref(ir)
    assigned: dict[str, int] = {}
    for target in targets.values():
        assigned[target] = assigned.get(target, 0) + 1

    for ref in sorted(refs):
        if ref in targets or not _CAP_RE.match(ref):
            continue
        nets = by_ref.get(ref) or []
        if not nets:
            continue
        kinds = {net.kind for net in nets}
        if not kinds <= {"power", "ground"}:
            continue
        power_nets = [net for net in nets if net.kind == "power"]
        if not power_nets:
            continue
        candidates: list[str] = []
        for net in power_nets:
            for ep in net.endpoints:
                # 去耦目标只挂 IC/模块类器件，不能挂到连接器/开关/无源件上
                if ep.ref == ref or ep.ref not in refs or not _IC_REF_RE.match(ep.ref):
                    continue
                if ep.ref not in candidates:
                    candidates.append(ep.ref)
        if not candidates:
            continue
        target = min(candidates, key=lambda r: (assigned.get(r, 0), r))
        targets[ref] = target
        assigned[target] = assigned.get(target, 0) + 1
    return targets


def compute_clusters(ir: IR, rules: dict, near_targets: dict[str, str]) -> list[list[str]]:
    """按信号网耦合把器件聚成连续功能区；无信号连接的孤立件退回独立/末尾簇。"""
    refs = [comp.ref for comp in ir.components]
    if not refs:
        return []
    adj = _signal_adjacency(ir)
    passives = {ref for ref in refs if is_passive(ref)}
    anchors = [ref for ref in refs if ref not in passives]
    max_parts = int(rules.get("clusterMaxParts") or 14)
    unassigned = set(refs)

    def strength(ref: str, members: list[str]) -> int:
        return sum(adj.get(ref, {}).get(member, 0) for member in members)

    clusters: list[list[str]] = []
    anchor_order = sorted(anchors, key=lambda r: (-sum(adj.get(r, {}).values()), r))
    for seed in anchor_order:
        if seed not in unassigned:
            continue
        cluster = [seed]
        unassigned.remove(seed)
        while len(cluster) < max_parts and unassigned:
            cands = [ref for ref in unassigned if strength(ref, cluster) > 0]
            if not cands:
                break
            cands.sort(key=lambda ref: (-strength(ref, cluster), 0 if ref in passives else 1, ref))
            pick = cands[0]
            cluster.append(pick)
            unassigned.remove(pick)
        clusters.append(cluster)

    # 没有 anchor 的情况（全是 R/C 等）：按信号耦合从最大连接件继续分簇
    rest = sorted(unassigned, key=lambda r: (-sum(adj.get(r, {}).values()), r))
    for ref in rest:
        if ref not in unassigned:
            continue
        best_index, best_score = -1, 0
        for idx, cluster in enumerate(clusters):
            score = strength(ref, cluster)
            if score > best_score:
                best_index, best_score = idx, score
        if best_index >= 0 and len(clusters[best_index]) < max_parts + 4:
            clusters[best_index].append(ref)
            unassigned.remove(ref)
        else:
            clusters.append([ref])
            unassigned.remove(ref)

    # 把去耦/就近目标挪到目标所在功能区，保证同块摆放
    cluster_of = {ref: idx for idx, cluster in enumerate(clusters) for ref in cluster}
    for ref, target in near_targets.items():
        if ref not in cluster_of or target not in cluster_of:
            continue
        src, dst = cluster_of[ref], cluster_of[target]
        if src != dst:
            clusters[src].remove(ref)
            clusters[dst].append(ref)
            cluster_of[ref] = dst
    return [cluster for cluster in clusters if cluster]


def is_connector_ref(ref: str) -> bool:
    """连接器类位号：J1/P2/CN1/CON1/HDR1/HEADER2；不匹配 USB-C1/LCD1 等。"""
    return bool(_CONNECTOR_RE.match(str(ref).strip()))


def compute_auto_edge_refs(case_dir: str | Path, ir: IR | None = None) -> list:
    """自动识别连接器并返回 edgeRefs 条目；显式 connectorSides 可指定朝向。"""
    case = Path(case_dir).resolve()
    rules = load_rules(case)
    if not rules.get("autoEdgeConnectors", False):
        return []
    if ir is None:
        ir_path = case / "ir.json"
        if not ir_path.exists():
            return []
        try:
            ir = IR.load(ir_path)
        except Exception:  # noqa: BLE001
            return []
    sides = rules.get("connectorSides") or {}
    out: list = []
    for comp in ir.components:
        ref = str(comp.ref)
        if not is_connector_ref(ref):
            continue
        side = str(sides.get(ref) or "").strip().lower()
        if side in ("top", "bottom", "left", "right"):
            out.append({"ref": ref, "side": side})
        else:
            out.append(ref)
    return out


SIDE_ANGLES = {"right": 0, "top": 90, "left": 180, "bottom": 270}


def _norm_angle(angle: float) -> float:
    value = float(angle) % 360.0
    if value > 180.0:
        value -= 360.0
    return float(int(value) if float(value).is_integer() else round(value, 3))


def _connector_text(comp) -> str:
    return f"{getattr(comp, 'part', '')} {getattr(comp, 'footprint', '')}".lower()


def connector_opening_side(comp) -> str | None:
    """按常见封装关键词估计连接器在 rot=0 时的开口方向（未识别返回 None）。"""
    text = _connector_text(comp)
    if "hdmi" in text:
        return "bottom"
    if any(key in text for key in ("fpc", "ffc", "fh41")):
        return "top"
    return None


def is_header_connector(comp) -> bool:
    text = _connector_text(comp)
    return any(key in text for key in ("xh2.54", "conn-th", "排针", "排母", "header", "pin header", "hdr"))


def connector_rotation(comp, side: str) -> float | None:
    """把连接器旋转到开口/长边朝向指定板边；显式 Component.rotation 优先。"""
    if getattr(comp, "rotation", None) is not None:
        return _norm_angle(float(comp.rotation))
    if side not in SIDE_ANGLES:
        return None
    opening = connector_opening_side(comp)
    if opening:
        return _norm_angle(SIDE_ANGLES[side] - SIDE_ANGLES[opening])
    if is_header_connector(comp):
        return 90.0 if side in ("left", "right") else 0.0
    return None


def infer_connector_side(comp, used_sides: set[str]) -> str | None:
    """无显式 side 时的四边自动分配启发式；已占用方向会换用空闲方向。"""
    text = _connector_text(comp)
    preferred: str | None = None
    if "hdmi" in text:
        preferred = "left"
    elif any(key in text for key in ("fpc", "ffc", "fh41", "mipi", "dsi", "display")):
        preferred = "right"
    elif any(key in text for key in ("5v", "vbus", "pwr", "power", "供电", "电源")):
        preferred = "top"
    elif any(key in text for key in ("i2c", "sda", "scl", "uart", "swd", "jtag", "config", "配置")):
        preferred = "bottom"
    if preferred and preferred not in used_sides:
        return preferred
    for side in ("left", "right", "top", "bottom"):
        if side not in used_sides:
            return side
    return None


def compute_edge_layout(
    case_dir: str | Path,
    ir: IR | None = None,
    rules: dict | None = None,
) -> list[dict]:
    """IR/配置驱动的贴边接口布局：返回 [{ref, side, rotation?}]。

    优先级：eda.json edgeRefs（由调用方处理）> IR Component.edge / Component.rotation >
    layoutRules.connectorSides > layoutRules.autoEdgeLayout 自动四边分配。
    """
    case = Path(case_dir).resolve()
    if rules is None:
        rules = load_rules(case)
    if ir is None:
        ir_path = case / "ir.json"
        if not ir_path.exists():
            return []
        try:
            ir = IR.load(ir_path)
        except Exception:  # noqa: BLE001
            return []
    sides_cfg = rules.get("connectorSides") or {}
    auto = bool(rules.get("autoEdgeLayout", False)) and bool(rules.get("enabled", True))
    explicit_edges: dict[str, str] = {}
    for comp in ir.components:
        side = getattr(comp, "edge", None) or sides_cfg.get(comp.ref)
        if side in SIDE_ANGLES:
            explicit_edges[comp.ref] = side
    used = set(explicit_edges.values())
    out: list[dict] = []
    for comp in ir.components:
        ref = str(comp.ref)
        side = explicit_edges.get(ref)
        explicit = side is not None
        if side is None and auto and is_connector_ref(ref):
            side = infer_connector_side(comp, used)
            if side:
                used.add(side)
        if side not in SIDE_ANGLES:
            continue
        rot = connector_rotation(comp, side)
        entry: dict = {"ref": ref, "side": side}
        if rot is not None:
            entry["rotation"] = rot
        entry["center"] = True
        if explicit:
            entry["fromIr"] = True
        out.append(entry)
    return out


def _normalize_hole(entry: dict, default_number: str) -> dict | None:
    try:
        x_mm = float(entry.get("xMm"))
        y_mm = float(entry.get("yMm"))
        hole_mm = float(entry.get("holeMm"))
        pad_mm = float(entry.get("padMm"))
    except (TypeError, ValueError):
        return None
    if x_mm != x_mm or y_mm != y_mm or hole_mm <= 0 or pad_mm <= hole_mm:
        return None
    return {
        "padNumber": str(entry.get("padNumber") or default_number),
        "xMm": x_mm, "yMm": y_mm, "holeMm": hole_mm, "padMm": pad_mm,
        "net": str(entry.get("net") or ""),
    }


def compute_mounting_holes(
    case_dir: str | Path,
    ir: IR | None = None,
    rules: dict | None = None,
) -> list[dict]:
    """合并 eda.json mountingHoles 与 IR mounting_holes；IR 未给坐标时自动排布到板角。"""
    case = Path(case_dir).resolve()
    if rules is None:
        rules = load_rules(case)
    out: list[dict] = []
    explicit_numbers: set[str] = set()
    config = case / "eda.json"
    if config.exists():
        try:
            data = json.loads(config.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        raw = data.get("mountingHoles") if isinstance(data, dict) else None
        if isinstance(raw, list):
            for idx, item in enumerate(raw, start=1):
                if not isinstance(item, dict):
                    continue
                norm = _normalize_hole(item, f"MH{idx}")
                if norm:
                    out.append(norm)
                    explicit_numbers.add(norm["padNumber"])
    if ir is None:
        ir_path = case / "ir.json"
        if ir_path.exists():
            try:
                ir = IR.load(ir_path)
            except Exception:  # noqa: BLE001
                ir = None
    if ir is not None and getattr(ir, "mounting_holes", None):
        width_mm, height_mm = ir.board_mm
        margin = float(rules.get("mountingHoleEdgeMarginMm", 1.1))
        corner_idx = 0
        for idx, hole in enumerate(ir.mounting_holes, start=1):
            number = str(hole.pad_number or f"MH{idx}")
            if number in explicit_numbers:
                continue
            if hole.x_mm is not None and hole.y_mm is not None:
                x_mm, y_mm = float(hole.x_mm), float(hole.y_mm)
            else:
                inset = max(1.0, hole.pad_mm / 2.0 + margin)
                corners = [
                    (inset, height_mm - inset),
                    (width_mm - inset, height_mm - inset),
                    (inset, inset),
                    (width_mm - inset, inset),
                ]
                x_mm, y_mm = corners[corner_idx % 4]
                corner_idx += 1
            norm = _normalize_hole({
                "padNumber": number, "xMm": x_mm, "yMm": y_mm,
                "holeMm": hole.hole_mm, "padMm": hole.pad_mm, "net": hole.net or "",
            }, number)
            if norm:
                out.append(norm)
                explicit_numbers.add(number)
    return out


def compute_component_rotations(ir: IR) -> dict[str, float]:
    """IR 里显式声明的器件旋转（Component.rotation），供 PREPARE 在建包围盒前统一应用。"""
    out: dict[str, float] = {}
    for comp in ir.components:
        if getattr(comp, "rotation", None) is not None:
            try:
                out[str(comp.ref)] = float(comp.rotation)
            except (TypeError, ValueError):
                continue
    return out


def compute_fanout_targets(ir: IR) -> list[str]:
    """高速差分器件（如桥接 IC）：这些器件周边需要留引脚扇出通道。"""
    pair_nets: dict[str, set[str]] = {}
    net_refs: dict[str, set[str]] = {}
    for net in ir.nets:
        net_refs[net.name] = {ep.ref for ep in net.endpoints}
    for pair in ir.differential_pairs:
        for net_name in (pair.positive_net, pair.negative_net):
            for ref in net_refs.get(net_name, set()):
                if not is_connector_ref(ref):
                    pair_nets.setdefault(ref, set()).add(pair.name)
    return sorted(ref for ref, names in pair_nets.items() if len(names) >= 2)


def compute_separation_targets(case_dir: str | Path, ir: IR, rules: dict) -> list[dict]:
    """生成最小间距约束（热源敏感器件 + 显式 separationRules），供 JS 做摆放后分离。"""
    case = Path(case_dir)
    known = {comp.ref for comp in ir.components}
    pairs: list[dict] = []
    seen: set[tuple[str, str]] = set()
    default_min = int(rules.get("thermalMinDistanceMil") or 400)

    def add(ref: str, source: str, min_mil: int) -> None:
        if ref == source or ref not in known or source not in known or min_mil <= 0:
            return
        key = (ref, source)
        if key in seen:
            return
        seen.add(key)
        pairs.append({"ref": ref, "source": source, "minMil": min_mil})

    sensitive = [str(x) for x in (rules.get("thermalSensitive") or [])]
    heat = [str(x) for x in (rules.get("heatSources") or [])]
    for ref in sensitive:
        for source in heat:
            add(ref, source, default_min)

    for rule in rules.get("separationRules") or []:
        if not isinstance(rule, dict):
            continue
        try:
            min_mil = int(rule.get("minMil") if rule.get("minMil") is not None else default_min)
        except (TypeError, ValueError):
            min_mil = default_min
        refs = rule.get("refs") or rule.get("targets") or []
        sources = rule.get("from") or rule.get("sources") or rule.get("heat") or []
        if isinstance(refs, str):
            refs = [refs]
        if isinstance(sources, str):
            sources = [sources]
        for ref in refs:
            for source in sources:
                add(str(ref), str(source), max(0, min_mil))
    return pairs


def build_layout_plan(
    case_dir: str | Path,
    *,
    enabled_override: bool | None = None,
    use_experience: bool = True,
) -> dict:
    """读取案例生成布局计划；缺 ir.json 或规则禁用时返回 enabled=false 的安全空计划。

    经验闭环：WB_NO_EXPERIENCE!=1 时从 experience/pcb.json 找相似案例的通过记录，
    只填补 eda.json 未显式配置的规则键；gapMil/boardMm 仅作为提示写进 experience 元数据。
    """
    case = Path(case_dir).resolve()
    rules = load_rules(case)
    if enabled_override is False:
        rules["enabled"] = False
    elif enabled_override is True:
        rules["enabled"] = True
    experience_info: dict = {"used": False, "applied": {}, "suggestion": {}}
    empty = {
        "enabled": False,
        "config": rules,
        "clusters": [],
        "clusterOrder": [],
        "nearTargets": {},
        "separationTargets": [],
        "edgeLayout": [],
        "mountingHoles": [],
        "fanoutTargets": [],
        "primaryTarget": "",
        "rotations": {},
        "experience": experience_info,
        "summary": {"clusters": 0, "nearTargets": 0, "separationPairs": 0, "edgeLayout": 0,
                    "mountingHoles": 0, "fanoutTargets": 0, "experience": experience_info},
    }
    ir_path = case / "ir.json"
    if not rules.get("enabled", True) or not ir_path.exists():
        return empty
    try:
        ir = IR.load(ir_path)
    except Exception:  # noqa: BLE001 - IR 损坏交给后续阶段报错，这里只返回空计划
        return empty

    explicit = _explicit_rule_block(case)
    if use_experience and os.environ.get("WB_NO_EXPERIENCE") != "1":
        try:
            suggestion = exp_mod.suggest_pcb_rules([comp.ref for comp in ir.components])
        except Exception:  # noqa: BLE001 - 经验文件损坏不应阻断布局
            suggestion = {}
        if suggestion:
            applied: dict = {}
            sugg_rules = suggestion.get("rules") or {}
            for key in ("cluster", "decapNear", "clusterMaxParts", "decapGapMil", "decapClearMil",
                        "decapMaxOffsetMil", "autoEdgeConnectors", "thermalMinDistanceMil"):
                if key in sugg_rules and key not in explicit:
                    rules[key] = sugg_rules[key]
                    applied[key] = sugg_rules[key]
            rules = _coerce_rules(rules)
            experience_info = {
                "used": bool(applied),
                "sourceCase": suggestion.get("sourceCase"),
                "similarity": suggestion.get("similarity"),
                "applied": applied,
                "suggestion": suggestion,
                "hintedGapMil": suggestion.get("gapMil"),
                "hintedBoardMm": suggestion.get("boardMm"),
            }

    if "fanoutKeepoutMil" not in explicit and ir.differential_pairs:
        rules["fanoutKeepoutMil"] = 100
    near_targets = compute_near_targets(case, ir, rules)
    clusters = compute_clusters(ir, rules, near_targets) if rules.get("cluster", True) else []
    separation_targets = compute_separation_targets(case, ir, rules)
    edge_layout = compute_edge_layout(case, ir, rules)
    mounting_holes = compute_mounting_holes(case, ir, rules)
    fanout_targets = compute_fanout_targets(ir)
    primary_target = fanout_targets[0] if fanout_targets else ""
    rotations = compute_component_rotations(ir)
    cluster_entries = [
        {"name": f"K{idx + 1}", "refs": cluster, "anchor": cluster[0]}
        for idx, cluster in enumerate(clusters)
    ]
    cluster_order = [ref for cluster in clusters for ref in cluster]
    summary = {
        "clusters": len(cluster_entries),
        "nearTargets": len(near_targets),
        "separationPairs": len(separation_targets),
        "edgeLayout": len(edge_layout),
        "mountingHoles": len(mounting_holes),
        "fanoutTargets": len(fanout_targets),
        "primaryTarget": primary_target,
        "rotations": len(rotations),
        "fanoutKeepoutMil": rules.get("fanoutKeepoutMil"),
        "clusterMaxParts": rules.get("clusterMaxParts"),
        "experience": experience_info,
    }
    plan = {
        "enabled": True,
        "config": rules,
        "clusters": cluster_entries,
        "clusterOrder": cluster_order,
        "nearTargets": near_targets,
        "separationTargets": separation_targets,
        "edgeLayout": edge_layout,
        "mountingHoles": mounting_holes,
        "fanoutTargets": fanout_targets,
        "primaryTarget": primary_target,
        "rotations": rotations,
        "experience": experience_info,
        "summary": summary,
    }
    return plan
