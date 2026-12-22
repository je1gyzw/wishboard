"""原理图规则校验：标题栏、就近约束、模块流向、验收报告。

纯 Python 规则，不依赖 EDA；排版阶段把实测数据传进来判定，
报告里输出可追溯的 rules 块。
"""

from __future__ import annotations

import math
from typing import Any

NEAR_DEFAULT_MAX = {
    "decap": 60.0,
    "pullup": 80.0,
    "crystal": 40.0,
    "esd": 60.0,
    "termination": 80.0,
    "inductor": 60.0,
    "default": 80.0,
}

TITLE_FIELDS = (
    ("company", "Company"),
    ("drawn", "Drawed"),
    ("reviewed", "Reviewed"),
    ("partNumber", "Part Number"),
    ("version", "Version"),
)


def near_max_mil(rule: dict[str, Any]) -> float:
    if rule.get("maxMil") is not None:
        return float(rule["maxMil"])
    return float(NEAR_DEFAULT_MAX.get(str(rule.get("kind") or ""), NEAR_DEFAULT_MAX["default"]))


def check_title_block(config: dict[str, Any], readback: dict[str, Any] | None) -> dict[str, Any]:
    """标题栏必填字段与回读值比对。"""
    cfg = config or {}
    rb = readback or {}
    expected: dict[str, str] = {}
    read: dict[str, str] = {}
    missing_cfg: list[str] = []
    mismatch: list[dict[str, str]] = []
    for cfg_key, field in TITLE_FIELDS:
        want = str(cfg.get(cfg_key) or "").strip()
        got = str(rb.get(field) or "").strip()
        expected[field] = want
        read[field] = got
        if not want:
            missing_cfg.append(cfg_key)
        elif got != want:
            mismatch.append({"field": field, "want": want, "got": got})
    return {
        "ok": not missing_cfg and not mismatch,
        "missingConfig": missing_cfg,
        "mismatch": mismatch,
        "expected": expected,
        "readBack": read,
    }


def _near_target_pins(rule: dict[str, Any], target_pins: list[tuple[str, str]], net_of: dict[tuple[str, str], str], target: str):
    pin_req = str(rule["pin"]) if rule.get("pin") not in (None, "") else None
    net_req = str(rule["net"]) if rule.get("net") not in (None, "") else None
    out = []
    for pin in target_pins:
        net = net_of.get((target, pin))
        if pin_req is not None and pin != pin_req:
            continue
        if net_req is not None and net != net_req:
            continue
        if not net:
            continue
        out.append((pin, net))
    return out


def near_distance(
    pos: dict[str, tuple[float, float]],
    part_pins: dict[str, list[dict[str, Any]]],
    net_of: dict[tuple[str, str], str],
    ref: str,
    rule: dict[str, Any],
) -> float | None:
    """ref 与 target 在同一条网络上的引脚之间最小距离（mil）。"""
    target = str(rule.get("target") or "")
    if ref not in pos or target not in pos or ref not in part_pins or target not in part_pins:
        return None
    t_pins = [(str(p["n"]), str(p["n"])) for p in part_pins[target]["pins"]]
    targets = _near_target_pins(rule, [n for n, _ in t_pins], net_of, target)
    if not targets:
        return None
    best = None
    for tpin, net in targets:
        tp = next((p for p in part_pins[target]["pins"] if str(p["n"]) == tpin), None)
        if tp is None:
            continue
        tx, ty = pos[target][0] + float(tp["dx"]), pos[target][1] + float(tp["dy"])
        for rp in part_pins[ref]["pins"]:
            if net_of.get((ref, str(rp["n"]))) != net:
                continue
            rx, ry = pos[ref][0] + float(rp["dx"]), pos[ref][1] + float(rp["dy"])
            d = math.hypot(rx - tx, ry - ty)
            if best is None or d < best:
                best = d
    return best


def check_near(
    near_map: dict[str, dict[str, Any]],
    pin_pos: dict[tuple[str, str], tuple[float, float]],
    net_of: dict[tuple[str, str], str],
    refs: set[str] | list[str],
    part_pins: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """按 near 配置检查实测引脚坐标距离。pin_pos 是 (ref,pin)->(x,y) 页面坐标。"""
    refs_set = set(refs)
    items: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for ref, rule in (near_map or {}).items():
        if ref not in refs_set:
            continue
        target = str(rule.get("target") or "")
        limit = near_max_mil(rule)
        dist = None
        if not target or target not in refs_set or ref not in part_pins or target not in part_pins:
            item = {"ref": ref, "target": target, "kind": rule.get("kind", ""), "maxMil": limit,
                    "distMil": None, "ok": False, "err": "TARGET_OR_PART_NOT_ON_PAGE"}
        else:
            t_pins = [str(p["n"]) for p in part_pins[target]["pins"]]
            targets = _near_target_pins(rule, t_pins, net_of, target)
            if not targets:
                item = {"ref": ref, "target": target, "kind": rule.get("kind", ""), "maxMil": limit,
                        "distMil": None, "ok": False, "err": "NO_MATCHING_TARGET_PIN"}
            else:
                best = None
                for tpin, net in targets:
                    if (target, tpin) not in pin_pos:
                        continue
                    tx, ty = pin_pos[(target, tpin)]
                    for (r2, p2), (rx, ry) in pin_pos.items():
                        if r2 != ref or net_of.get((ref, p2)) != net:
                            continue
                        d = math.hypot(rx - tx, ry - ty)
                        if best is None or d < best:
                            best = d
                item = {"ref": ref, "target": target, "kind": rule.get("kind", ""), "maxMil": limit,
                        "distMil": round(best, 1) if best is not None else None,
                        "ok": best is not None and best <= limit + 1e-6}
                if best is None:
                    item["err"] = "NO_CONNECTED_PIN"
        items.append(item)
        if not item["ok"]:
            failed.append(item)
    return {"total": len(items), "passed": len(items) - len(failed), "failed": failed, "items": items, "ok": not failed}


def check_flow(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    """检查模块摆放几何顺序是否符合 flow：列从左到右，同列从上到下。"""
    flow_sorted = sorted(range(len(blocks)), key=lambda i: (float(blocks[i].get("flow", i + 1)), i))
    flow_names = [blocks[i]["name"] for i in flow_sorted]
    cols: list[float] = []
    for b in blocks:
        x = float(b["x"])
        if not any(abs(x - c) < 2.0 for c in cols):
            cols.append(x)
    cols.sort()
    geo_indices: list[int] = []
    for c in cols:
        col = [i for i, b in enumerate(blocks) if abs(float(b["x"]) - c) < 2.0]
        col.sort(key=lambda i: (float(blocks[i]["y"]), i))
        geo_indices.extend(col)
    geo_names = [blocks[i]["name"] for i in geo_indices]
    return {"ok": flow_names == geo_names, "flowOrder": flow_names, "geometricOrder": geo_names}
