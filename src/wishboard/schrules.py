"""原理图规则校验：标题栏、就近约束、模块流向、验收报告。

纯 Python 规则，不依赖 EDA；排版阶段把实测数据传进来判定，
报告里输出可追溯的 rules 块。
"""

from __future__ import annotations

import math
import re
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

VALID_DOMAINS = ("power", "analog", "digital", "mixed", "rf", "high_speed", "high_current", "sensitive")


def check_domains(modules: list[dict[str, Any]]) -> dict[str, Any]:
    """模块信号域合法性 + 每页内同域模块连续（mixed 可穿插）。"""
    bad: list[dict[str, Any]] = []
    order = []
    pages: list[str] = []
    for m in modules:
        pg = str(m.get("page") or "_all")
        if pg not in pages:
            pages.append(pg)
    for pg in pages:
        ordered = sorted([m for m in modules if str(m.get("page") or "_all") == pg],
                         key=lambda m: (float(m.get("flow", 0) or 0), int(m.get("order", 0) or 0)))
        last: dict[str, int] = {}
        for i, m in enumerate(ordered):
            dom = str(m.get("domain") or "").strip()
            if dom not in VALID_DOMAINS:
                bad.append({"module": m.get("name"), "domain": dom, "err": "INVALID_DOMAIN", "page": pg})
            elif dom != "mixed":
                if dom in last and last[dom] != i - 1:
                    bad.append({"module": m.get("name"), "domain": dom, "err": "DOMAIN_NOT_CONTIGUOUS", "page": pg})
                last[dom] = i
            order.append({"page": pg, "name": m.get("name"), "domain": dom, "flow": m.get("flow")})
    return {"ok": not bad, "order": order, "violations": bad,
            "domains": sorted({str(m.get("domain")) for m in modules if m.get("domain")})}


def check_grounding(ir, ties: list[str] | None = None) -> dict[str, Any]:
    """地网络检查：多于 1 个地网时必须有器件跨接（0Ω/磁珠/网络桥）汇接成同一地组。"""
    ground_nets = [n.name for n in ir.nets if getattr(n, "kind", None) == "ground"]
    gset = set(ground_nets)
    if len(ground_nets) <= 1:
        return {"ok": True, "groundNets": ground_nets, "ties": [], "groups": [ground_nets],
                "note": "single-ground" if ground_nets else "no-ground"}
    parent = {n: n for n in ground_nets}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    tie_refs = set(ties or [])
    net_refs: dict[str, set[str]] = {}
    for net in ir.nets:
        if net.kind == "noconnect":
            continue
        for ep in net.endpoints:
            net_refs.setdefault(ep.ref, set()).add(net.name)
    found = []
    for c in ir.components:
        nets = sorted(net_refs.get(c.ref, set()) & gset)
        if len(nets) >= 2 or (c.ref in tie_refs and nets):
            found.append({"ref": c.ref, "nets": nets})
            for n in nets[1:]:
                union(nets[0], n)
    groups: dict[str, list[str]] = {}
    for n in ground_nets:
        groups.setdefault(find(n), []).append(n)
    return {"ok": len(groups) == 1, "groundNets": ground_nets, "ties": found,
            "groups": [sorted(v) for v in groups.values()],
            "note": "tied" if len(groups) == 1 else "multiple-grounds-need-tie"}


_NET_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_+\-]*$")


def check_net_names(ir) -> dict[str, Any]:
    """网标命名 lint：非空、无空白/$ 自动名、字母开头且只含字母数字_+-。"""
    bad = []
    checked = 0
    for net in ir.nets:
        if net.kind == "noconnect":
            continue
        checked += 1
        name = str(net.name or "")
        if not name or "$" in name or not _NET_NAME_RE.match(name):
            bad.append(name)
    return {"ok": not bad, "checked": checked, "bad": bad}


def check_wires(planned: int, created: int, failed: list[Any] | None = None) -> dict[str, Any]:
    failed = failed or []
    return {"ok": int(created or 0) == int(planned or 0) and not failed,
            "planned": planned, "created": created, "failed": failed}


def check_notes(configured: int, placed: int, unplaced: list[Any] | None = None) -> dict[str, Any]:
    unplaced = unplaced or []
    return {"ok": placed == configured and not unplaced, "configured": configured,
            "placed": placed, "unplaced": unplaced}


def check_version(title_cfg: dict[str, Any], spec_version: Any = None, revisions: list[str] | None = None) -> dict[str, Any]:
    v = str((title_cfg or {}).get("version") or "").strip()
    sv = str(spec_version or "").strip()
    revs = list(revisions or [])
    ok = bool(v) and (not sv or v == sv)
    return {"ok": ok, "titleVersion": v, "specVersion": sv or None,
            "revisions": revs, "latestRevision": revs[-1] if revs else None}


def check_wiring(ir, wires: list[dict[str, Any]], cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """连线规则验收：电源/地不得直连、直连长度/拐弯不超阈值、未被强制网络不超长。"""
    cfg = cfg or {}
    label_only = {str(x) for x in (cfg.get("labelOnlyNets") or [])}
    direct_nets = {str(x) for x in (cfg.get("directNets") or [])}
    max_len = float(cfg.get("maxLengthMil", 150.0))
    max_bends = int(cfg.get("maxBends", 2))
    kind_of = {str(getattr(n, "name", "")): str(getattr(n, "kind", "")) for n in getattr(ir, "nets", [])}
    items, violations = [], []
    for w in wires or []:
        net = str(w.get("net") or "")
        kind = kind_of.get(net, "")
        edges = w.get("edges") or []
        length = float(w.get("lengthMil")) if w.get("lengthMil") is not None else sum(
            abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in edges)
        bends = int(w.get("bends") or 0)
        item = {"net": net, "kind": kind, "lengthMil": round(length, 1), "bends": bends, "edges": len(edges)}
        items.append(item)
        if kind in ("power", "ground") or net in label_only:
            violations.append({"net": net, "err": "POWER_OR_GROUND_DIRECT"})
        if net not in direct_nets:
            if length > max_len + 0.5:
                violations.append({"net": net, "err": "WIRE_TOO_LONG", "lengthMil": round(length, 1), "maxLengthMil": max_len})
            if bends > max_bends:
                violations.append({"net": net, "err": "TOO_MANY_BENDS", "bends": bends, "maxBends": max_bends})
    return {"ok": not violations, "directWires": len(items),
            "powerGroundDirect": sum(1 for x in items if x["kind"] in ("power", "ground")),
            "violations": violations, "items": items}


def split_module_groups(mods: list[dict[str, Any]], planner, max_depth: int = 8) -> list[list[dict[str, Any]]] | None:
    """按连续 flow 边界递归拆模块，直到每组都能被 planner 排下；单模块也放不下返回 None。"""
    if not mods:
        return []
    if planner(mods) is not None:
        return [mods]
    if len(mods) < 2 or max_depth <= 0:
        return None
    n = len(mods)
    for cut in sorted(range(1, n), key=lambda c: abs(c - n / 2.0)):
        left, right = mods[:cut], mods[cut:]
        lg = split_module_groups(left, planner, max_depth - 1)
        if lg is None:
            continue
        rg = split_module_groups(right, planner, max_depth - 1)
        if rg is None:
            continue
        return lg + rg
    return None
