"""原理图排版：分模块（框+中文说明）、全部在图纸内、清旧图元。

连线规则：电源/地、跨模块、多分支网络默认用同名网络标签；只有同模块、2 端点、
短且顺信号流向的信号连接才使用直接导线（详见 plan_wires）。
"""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path

from . import experience as exp_mod
from .eda import run_invoke
from .ir import IR
from .schrules import (
    check_domains,
    check_wiring,
    split_module_groups,
    check_flow,
    check_grounding,
    check_net_names,
    check_near,
    check_notes,
    check_title_block,
    check_version,
    check_wires,
    near_distance,
    near_max_mil,
)

W, H = 1170, 825
MARGIN = 40
TITLE_H = 34
PAD = 48
BLOCK_GAP = 30
GAPS = (70, 55, 45, 35, 28)
COLS = (2, 1, 3)
TB_RESERVE = 200   # 底部标题栏保留带高度（y 向上视角的底部）
TB_X0 = 450        # 标题栏实际左边界约 x=461（A4 1170 宽，PNG 量测）；留 11mil 安全间距，x 越过这条线的块才扣底部保留带
STUB = 26
CLEAR = 5
DIRS = {"left": (-1, 0), "right": (1, 0), "top": (0, 1), "bottom": (0, -1)}

# 网标文字宽度（单位 mil）：按 EDA 实测的 NetLabel 包围盒拟合，width ≈ 常数 + Σ 每字符宽
_GLYPH_W = {
    "0": 4.936, "1": 4.728, "2": 4.7, "3": 4.764, "4": 4.952, "5": 5.54,
    "6": 4.952, "7": 4.952, "8": 4.952, "9": 5.465, "A": 4.201, "B": 5.071,
    "C": 5.882, "D": 6.072, "E": 4.11, "F": 5.04, "G": 6.385, "H": 6.642,
    "I": 1.728, "K": 4.84, "L": 5.031, "M": 6.703, "N": 6.434, "O": 5.717,
    "P": 5.511, "R": 5.896, "S": 5.561, "T": 4.976, "U": 4.673, "V": 6.222,
    "W": 6.996, "X": 5.554, "Y": 1.267, "Z": 3.133, "_": 3.783,
}
_LABEL_CONST = -3.335
_LABEL_MIN = 8.0
_LABEL_H = 8.0
LABEL_CLEAR = 6.0
LABEL_RIGHT_OFF = 10.0   # 右侧引脚：EDA 把网标文字放在 pin.x + 10 起，向右排
LABEL_LEFT_OFF = 30.0    # 左侧引脚：EDA 把网标文字放在 pin.x - 30 起，向右排
LABEL_STUB = 30.0        # 网标自带 30 mil 的水平引线（从引脚向外），走线也不能压它


def _text_w(text: str) -> float:
    return max(_LABEL_MIN, _LABEL_CONST + sum(_GLYPH_W.get(ch, 5.5) for ch in str(text)))


def _label_blocks(comps: dict, pref: list[str], ir: IR, sizes=None) -> dict:
    """每个器件左右两侧引脚的网标占位，坐标相对排布“槽位”边界（槽位尺寸取 sizes，器件包围盒居中放在槽里）。"""
    net_of: dict[tuple[str, str], str] = {}
    for net in ir.nets:
        if net.kind == "noconnect":
            continue
        for ep in net.endpoints:
            net_of[(ep.ref, str(ep.pin))] = net.name
    out = {}
    for ref in pref:
        c = comps[ref]
        bb = c.get("bb") or {}
        minx, maxx, miny, maxy = (float(bb.get(k, 0)) for k in ("minX", "maxX", "minY", "maxY"))
        bw, bh = max(maxx - minx, 1.0), max(maxy - miny, 1.0)
        sw, sh = (sizes[ref] if sizes and ref in sizes else (bw, bh))
        ox, oy = (float(sw) - bw) / 2.0, (float(sh) - bh) / 2.0
        slot_minx, slot_maxx, slot_maxy = minx - ox, maxx + ox, maxy + oy
        rp, lp = [], []
        for p in (c.get("pins") or []):
            net = net_of.get((ref, str(p.get("n"))))
            tw = _text_w(net) if net else None
            top_rel = slot_maxy - float(p["y"])
            if p.get("side") == "right":
                rp.append((top_rel, tw, float(p["x"]) - slot_maxx))
            elif p.get("side") == "left":
                lp.append((top_rel, tw, float(p["x"]) - slot_minx))
        out[ref] = {"rp": rp, "lp": lp}
    return out


def _ref_label_extents(labels: dict | None, ref: str):
    """该器件网标占位向槽位左右两边超出多少（左, 右）。"""
    le = re = 0.0
    info = (labels or {}).get(ref) or {}
    for _top, tw, lb in info.get("lp", []):
        if tw is None:
            continue
        ext = (tw + 2.0) if tw > 31 else LABEL_LEFT_OFF
        le = max(le, ext - lb)
    for _top, tw, ra in info.get("rp", []):
        if tw is None:
            continue
        re = max(re, ra + max(LABEL_STUB, LABEL_RIGHT_OFF + tw))
    return le, re


def _gap_need(a: str, b: str, gap: float, labels: dict | None) -> float:
    """相邻两器件（a 左 b 右）之间至少留多少：对向同行引脚的网标文字不能叠字。"""
    if not labels:
        return gap
    la, lb = labels.get(a), labels.get(b)
    if not la or not lb:
        return gap
    need = float(gap)
    for ya, wa, ra in la["rp"]:
        for yb, wb, left_off in lb["lp"]:
            if abs(ya - yb) < _LABEL_H:
                ext_a = max(LABEL_STUB, LABEL_RIGHT_OFF + wa) if wa is not None else 0.0
                ext_b = ((wb + 2.0) if wb > 31 else LABEL_LEFT_OFF) if wb is not None else 0.0
                need = max(need, ext_a + ext_b + LABEL_CLEAR - left_off + ra)
    return need


_AUTO_MODULE_ORDER = (
    ("power_input", "电源入口与接口", "power"),
    ("protection", "输入保护", "power"),
    ("power_conversion", "电源转换与稳压", "power"),
    ("power_filter", "电源滤波", "power"),
    ("clock_reset", "时钟与复位", "clock"),
    ("mcu", "主控核心", "digital"),
    ("sensor", "传感器与功能芯片", "analog"),
    ("display", "显示", "digital"),
    ("communication", "通信与调试接口", "digital"),
    ("interface", "接口与连接器", "mixed"),
    ("actuator", "执行器与指示", "power"),
    ("filter", "去耦与滤波电容", "power"),
    ("passive", "电阻与上拉", "mixed"),
    ("other", "其它", "mixed"),
)


def _guess_function(c) -> tuple[str, str]:
    ref = str(c.ref)
    part = str(getattr(c, "part", "") or "").upper()
    txt = part + " " + str(getattr(c, "value", "") or "").upper()
    if ref.startswith("Y") or "CRYSTAL" in txt or "XTAL" in txt or "晶振" in txt:
        return ("clock_reset", "clock")
    if any(k in txt for k in ("AMS1117", "AMS1117-3.3", "LDO", "REG", "TPS", "LM2596", "MP1584", "MP2315", "XC62", "RT9013", "78M", "7805", "1117")):
        return ("power_conversion", "power")
    if ref.startswith(("USB", "DC", "POWER")) or "TYPE-C" in txt or "USB" in txt:
        return ("power_input", "power")
    if ref.startswith(("F", "FB")) or "FUSE" in txt or "TVS" in txt or "ESD" in txt or "保险" in txt:
        return ("protection", "power")
    if ref.startswith("L") or "IND" in txt or "FERRITE" in txt or "磁珠" in txt:
        return ("power_filter", "power")
    if any(k in txt for k in ("STM32", "ESP32", "ESP8266", "CH32", "GD32", "STM8", "ATmega", "LCKFB", "MCU", "系统板", "核心板")):
        return ("mcu", "digital")
    if ref.startswith(("LCD", "OLED")) or any(k in txt for k in ("LCD", "OLED", "TFT", "ST7789", "SSD1306", "ILI")):
        return ("display", "digital")
    if ref.startswith(("BZ", "MOTOR", "M", "Q", "LED")):
        return ("actuator", "power")
    if ref.startswith("SW") or "RESET" in txt or "KEY" in txt:
        return ("clock_reset", "digital")
    if ref.startswith("J") or ref.startswith(("SD", "TF")):
        return ("communication", "digital") if "DEBUG" in txt or "SWD" in txt or "UART" in txt else ("interface", "mixed")
    if ref.startswith("U") or any(k in txt for k in ("SENSOR", "传感器", "BME", "SCD", "SHT", "ZMOD", "ZPH", "MPU", "BMP", "AHT")):
        return ("sensor", "analog")
    if ref.startswith("C"):
        return ("filter", "power")
    if ref.startswith("R"):
        return ("passive", "mixed")
    return ("other", "mixed")


def _auto_modules(ir: IR) -> list[dict]:
    groups: dict[str, list[str]] = {}
    funcs: dict[str, str] = {}
    for c in ir.components:
        fn, domain = _guess_function(c)
        groups.setdefault(fn, []).append(c.ref)
        funcs.setdefault(fn, domain)
    mods: list[dict] = []
    for fn, name, domain in _AUTO_MODULE_ORDER:
        refs = groups.get(fn) or []
        if refs:
            mods.append({"name": name, "refs": refs, "note": "", "page": "", "function": fn,
                         "domain": funcs.get(fn, domain), "flow": len(mods) + 1})
    return mods


def load_modules(case: Path, ir: IR) -> list[dict]:
    path = case / "schematic.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        mods = [m for m in (data.get("modules") or []) if m.get("refs")]
        if mods:
            known = {c.ref for c in ir.components}
            used, out = set(), []
            for idx, m in enumerate(mods):
                refs = [r for r in m["refs"] if r in known and r not in used]
                if refs:
                    used.update(refs)
                    flow = m.get("flow")
                    try:
                        flow_v = float(flow) if flow not in (None, "") else float(idx + 1)
                    except (TypeError, ValueError):
                        flow_v = float(idx + 1)
                    out.append({"name": str(m.get("name") or "模块"), "refs": refs,
                                "note": str(m.get("note") or ""), "page": str(m.get("page") or ""),
                                "function": str(m.get("function") or ""), "domain": str(m.get("domain") or ""),
                                "flow": flow_v, "order": idx})
            rest = sorted(known - used)
            if rest:
                out.append({"name": "未分组", "refs": rest, "note": "", "page": "", "function": "other",
                            "domain": "mixed", "flow": float(len(out) + 1), "order": len(out)})
            return out
    return _auto_modules(ir)


def _pack_block(sizes, refs, max_w, gap, labels=None):
    x, y = float(PAD), float(PAD + TITLE_H)
    row_h, w_used, pos = 0.0, 0.0, {}
    prev = None
    for ref in refs:
        w, h = sizes[ref]
        if prev is None:
            x = float(PAD)
        else:
            x = pos[prev][0] + sizes[prev][0] + _gap_need(prev, ref, gap, labels)
        if x > PAD and x + w + PAD > max_w:
            y += row_h + gap; x = float(PAD); row_h = 0.0
        pos[ref] = (x, y)
        row_h = max(row_h, h); w_used = max(w_used, x + w + PAD); prev = ref
    return max(w_used, 200.0), y + row_h + PAD, pos




def _rows_of(sizes, refs, max_w, gap, labels):
    """按给定顺序排成若干行（行宽上限 max_w，行内按 _gap_need 留距），坐标为行内相对左端。"""
    rows, row = [], []
    row_h = right = 0.0
    for ref in refs:
        w, h = sizes[ref]
        nx = 0.0
        if row:
            sep = _gap_need(row[-1][0], ref, gap, labels)
            nx = row[-1][1] + sizes[row[-1][0]][0] + sep
            if nx + w > max_w:
                rows.append({"items": row, "w": right, "h": row_h})
                row, row_h, right = [], 0.0, 0.0
                nx = 0.0
        row.append((ref, nx))
        row_h = max(row_h, h)
        right = max(right, nx + w)
    if row:
        rows.append({"items": row, "w": right, "h": row_h})
    return rows


def _pack_block_centered(sizes, refs, max_w, gap, labels, meta):
    """大件（非 R/C）居中，小件（R/C）按连接关系放在上/下方并按目标 x 对齐。无可分时退回原排法。"""
    bigs = [r for r in meta["big"] if r in sizes]
    smalls = [r for r in meta["small"] if r in sizes]
    if not bigs or not smalls:
        return _pack_block(sizes, refs, max_w, gap, labels)
    maxc = max_w - 2 * PAD
    big_rows = _rows_of(sizes, bigs, maxc, gap, labels)
    y = 0.0
    big_pos = {}
    for row in big_rows:
        row["y"] = y
        for r, x in row["items"]:
            big_pos[r] = (x, y)
        y += row["h"] + gap
    big_bottom = y - gap
    above, below = [], []
    for r in smalls:
        hits = [ht for ht in (meta["links"].get(r) or []) if ht[0] in big_pos]
        if hits:
            tx = sum(big_pos[b][0] + px for b, px, py in hits) / len(hits)
            ups = sum(1 for b, px, py in hits if py < sizes[b][1] / 2.0)
            side = ups * 2 >= len(hits)
            (above if side else below).append((tx, r))
        else:
            below.append((0.0, r))
    above.sort(key=lambda t: (t[0], t[1]))
    below.sort(key=lambda t: (t[0], t[1]))

    def rows_from_pairs(pairs):
        rows, row, targets, row_h, right = [], [], [], 0.0, 0.0
        for tx, ref in pairs:
            w, h = sizes[ref]
            nx = 0.0
            if row:
                sep = _gap_need(row[-1][0], ref, gap, labels)
                nx = row[-1][1] + sizes[row[-1][0]][0] + sep
                if nx + w > maxc:
                    rows.append({"items": row, "w": right, "h": row_h, "target": sum(targets) / len(targets)})
                    row, targets, row_h, right = [], [], 0.0, 0.0
                    nx = 0.0
            row.append((ref, nx))
            targets.append(tx)
            row_h = max(row_h, h)
            right = max(right, nx + w)
        if row:
            rows.append({"items": row, "w": right, "h": row_h, "target": sum(targets) / len(targets)})
        return rows

    above_rows = rows_from_pairs(above)
    below_rows = rows_from_pairs(below)
    ah = sum(r["h"] for r in above_rows) + gap * max(0, len(above_rows) - 1)
    y = -gap - ah
    for row in above_rows:
        row["y"] = y
        y += row["h"] + gap
    y = big_bottom + gap
    for row in below_rows:
        row["y"] = y
        y += row["h"] + gap
    all_rows = above_rows + big_rows + below_rows
    W = max(row["w"] for row in all_rows)
    for row in all_rows:
        if row in big_rows:
            row["off"] = (W - row["w"]) / 2.0
        else:
            row["off"] = max(0.0, min(W - row["w"], row["target"] - row["w"] / 2.0))
    miny = min(row["y"] for row in all_rows)
    maxy = max(row["y"] + row["h"] for row in all_rows)
    pos = {}
    for row in all_rows:
        yy = row["y"] - miny
        for r, x in row["items"]:
            pos[r] = (PAD + row["off"] + x, PAD + TITLE_H + yy)
    return max(W + 2 * PAD, 200.0), (maxy - miny) + 2 * PAD + TITLE_H, pos


def plan_layout(modules, sizes, labels=None, meta=None):
    usable_w = W - 2 * MARGIN
    usable_h = H - MARGIN - (MARGIN + TB_RESERVE)
    for gap in GAPS:
        for cols in COLS:
            bmw = (usable_w - (cols - 1) * BLOCK_GAP) / cols
            col_y = [float(MARGIN)] * cols
            blocks, ok = [], True
            for mod in modules:
                m = meta.get(mod["name"]) if meta else None
                if m is not None:
                    bw, bh, pos = _pack_block_centered(sizes, mod["refs"], bmw, gap, labels, m)
                else:
                    bw, bh, pos = _pack_block(sizes, mod["refs"], bmw, gap, labels)
                if bh > H - 2 * MARGIN: ok = False; break   # 列级余量由下面的 bottom_res 判断
                ci = min(range(cols), key=lambda i: col_y[i])
                bx0 = MARGIN + ci * (bmw + BLOCK_GAP)
                bottom_res = TB_RESERVE if (bx0 + bw) > TB_X0 else 0
                if col_y[ci] + bh > H - MARGIN - bottom_res + 0.5: ok = False; break
                bx = bx0; by = col_y[ci]
                blocks.append({"name": mod["name"], "note": mod.get("note", ""), "x": bx, "y": by, "w": bw, "h": bh, "pos": pos})
                col_y[ci] = by + bh + BLOCK_GAP
            if ok: return {"gap": gap, "cols": cols, "blocks": blocks}
    raise ValueError("A4 放不下这些模块（需要分页：启用自动拆页、减少每页模块/器件，或关闭 WB_NO_AUTO_PAGINATE）")


# ======================= 连接驱动排布（先摆模块→边摆边连线→框最后画） =======================
CONN_PAD = 11.0
CONN_PART_GAP = 4.0
CONN_ANCHOR_GAP = 62.0
CONN_CLUSTER_GAP = 18.0
CONN_MARGIN = 6.0
CONN_MAX_W = 620.0
CONN_WIRE_MIN = 40.0


def _pin_footprint(px, py, side, net):
    """该引脚网标（含 30mil 引线）占据的矩形。"""
    tw = _text_w(net)
    if side == "right":
        return (px, py, px + max(LABEL_STUB, LABEL_RIGHT_OFF + tw), py + _LABEL_H)
    if side == "left":
        return (px - max(LABEL_STUB, tw + 2.0), py, px, py + _LABEL_H)
    if side == "bottom":
        return (px - 8.0, py - 30.0, px, max(py, py - 30.0 + tw))
    if side == "top":
        return (px - 8.0, min(py, py + 30.0 - tw), px, py + 30.0)
    return None


def _boxes_hit(a, b, m=0.0):
    return a[0] < b[2] + m and b[0] < a[2] + m and a[1] < b[3] + m and b[1] < a[3] + m


_ATTR_H = 8.0
ATTR_CLEAR = 1.5


def _attr_text_w(text: str) -> float:
    """器件位号/参数文字宽度（mil）：ASCII 沿用 _text_w 拟合，CJK 按 10 mil/字留足。"""
    total = 0.0
    for ch in str(text):
        total += 10.0 if ord(ch) > 0x2E80 else _GLYPH_W.get(ch, 5.5)
    return max(_LABEL_MIN, _LABEL_CONST + total)


def _part_model(comps, ref):
    c = comps[ref]
    bb = c.get("bb") or {}
    minx, maxx, miny, maxy = (float(bb.get(k, 0)) for k in ("minX", "maxX", "minY", "maxY"))
    ax, ay = float(c.get("x", (minx + maxx) / 2.0)), float(c.get("y", (miny + maxy) / 2.0))
    pins = []
    for p in (c.get("pins") or []):
        pins.append({"n": str(p["n"]), "dx": float(p["x"]) - ax, "dy": float(p["y"]) - ay, "side": p.get("side")})
    bx0, by0, bx1, by1 = minx - ax, miny - ay, maxx - ax, maxy - ay
    attrs = []
    for a in (c.get("attrs") or []):
        text = str(a.get("text") or "")
        if not text:
            continue
        try:
            dx = float(a["dx"])
            dy = float(a["dy"])
        except (KeyError, TypeError, ValueError):
            if a.get("x") is None or a.get("y") is None:
                continue
            dx, dy = float(a["x"]) - ax, float(a["y"]) - ay
        rot = float(a.get("rot", a.get("rotation", 0)) or 0)
        tw, th = _attr_text_w(text), _ATTR_H
        if abs(rot) % 180 == 90:
            tw, th = th, tw
        attrs.append({"text": text, "dx": dx, "dy": dy, "w": tw, "h": th, "rot": rot})
    return {"ref": ref, "w": maxx - minx, "h": maxy - miny, "pins": pins, "attrs": attrs,
            "bx0": bx0, "by0": by0, "bx1": bx1, "by1": by1,
            "coffx": (bx0 + bx1) / 2.0, "coffy": (by0 + by1) / 2.0,
            "ax": ax, "ay": ay}


def _attr_boxes(part, X, Y):
    """该器件可见属性文字（位号/参数）的占位矩形。文字锚点 (X,Y) 为左下角，向右上展开。"""
    out = []
    for a in part.get("attrs") or []:
        ax, ay = X + a["dx"], Y + a["dy"]
        w, h = a["w"], a["h"]
        if abs(a.get("rot", 0)) % 180 == 90:
            out.append((ax - h, ay, ax, ay + w))
        else:
            out.append((ax, ay, ax + w, ay + h))
    return out


def _is_passive(part):
    return len(part["pins"]) == 2 and sorted(str(p["side"]) for p in part["pins"]) == ["left", "right"]


def _part_box(part, X, Y):
    return (X + part["bx0"], Y + part["by0"], X + part["bx1"], Y + part["by1"])


class _PlaceState:
    def __init__(self, parts, net_of, kind_of, wireable, max_w):
        self.parts = parts
        self.net_of = net_of
        self.kind_of = kind_of
        self.wireable = wireable
        self.max_w = max_w
        self.center = {}
        self.pbox = {}
        self.lbox = {}
        self.plbox = {}
        self.abox = {}
        self.pins = []
        self.by_net = {}
        self.minx = None
        self.maxx = None

    def add(self, ref, X, Y):
        part = self.parts[ref]
        self.center[ref] = (X, Y)
        pb = _part_box(part, X, Y)
        self.pbox[ref] = pb
        abs_box = _attr_boxes(part, X, Y)
        self.abox[ref] = abs_box
        boxes = [pb] + list(abs_box)
        for p in part["pins"]:
            ax, ay = X + p["dx"], Y + p["dy"]
            net = self.net_of.get((ref, p["n"]))
            if net and net not in self.wireable:
                fp = _pin_footprint(ax, ay, p["side"], net)
                if fp:
                    boxes.append(fp)
        for bx in boxes:
            self.minx = bx[0] if self.minx is None else min(self.minx, bx[0])
            self.maxx = bx[2] if self.maxx is None else max(self.maxx, bx[2])
        for p in part["pins"]:
            ax, ay = X + p["dx"], Y + p["dy"]
            self.pins.append((ref, p["n"], ax, ay, p["side"]))
            net = self.net_of.get((ref, p["n"]))
            if net:
                self.by_net.setdefault(net, []).append((ref, p["n"], {"x": ax, "y": ay, "side": p["side"]}))
                fp = _pin_footprint(ax, ay, p["side"], net)
                if fp:
                    self.plbox[(ref, p["n"])] = fp
                    if net not in self.wireable:
                        self.lbox[(ref, p["n"])] = fp

    def span_ok(self, ref, X, Y, max_w):
        part = self.parts[ref]
        boxes = [_part_box(part, X, Y)] + _attr_boxes(part, X, Y)
        lo = min(b[0] for b in boxes)
        hi = max(b[2] for b in boxes)
        if self.minx is not None:
            lo = min(lo, self.minx)
            hi = max(hi, self.maxx)
        return (hi - lo) <= max_w + 0.01

    def candidate_ok(self, ref, X, Y):
        part = self.parts[ref]
        pb = _part_box(part, X, Y)
        attrs_new = _attr_boxes(part, X, Y)
        for r2, b2 in self.pbox.items():
            if r2 != ref and _boxes_hit(pb, b2, CONN_PART_GAP):
                return False
        existing_attrs = [(r2, a2) for r2, lst in self.abox.items() if r2 != ref for a2 in lst]
        # 新器件本体 / 属性文字 与已有属性文字 / 本体 互不压
        for r2, b2 in self.pbox.items():
            if r2 == ref:
                continue
            for a in attrs_new:
                if _boxes_hit(a, b2, ATTR_CLEAR):
                    return False
        for _r2, a2 in existing_attrs:
            if _boxes_hit(pb, a2, ATTR_CLEAR):
                return False
            for a in attrs_new:
                if _boxes_hit(a, a2, ATTR_CLEAR):
                    return False
        nl, nlp, npins = [], [], []
        for p in part["pins"]:
            ax, ay = X + p["dx"], Y + p["dy"]
            npins.append((ax, ay, p["n"]))
            net = self.net_of.get((ref, p["n"]))
            if net:
                fp = _pin_footprint(ax, ay, p["side"], net)
                if fp:
                    if net not in self.wireable:
                        nl.append(fp)
                    else:
                        nlp.append(fp)
        pl_other = {k: v for k, v in self.plbox.items() if k[0] != ref}
        l_other = {k: v for k, v in self.lbox.items() if k[0] != ref}
        for fp in nl:
            for r2, b2 in self.pbox.items():
                if r2 != ref and _boxes_hit(fp, b2, 3.0):
                    return False
            for fp2 in self.lbox.values():
                if _boxes_hit(fp, fp2, 4.0):
                    return False
            for fp2 in pl_other.values():
                if _boxes_hit(fp, fp2, 4.0):
                    return False
            for _r2, a2 in existing_attrs:
                if _boxes_hit(fp, a2, ATTR_CLEAR):
                    return False
            for (r2, _n2, x2, y2, _s2) in self.pins:
                if r2 != ref and fp[0] - 1.0 <= x2 <= fp[2] + 1.0 and fp[1] - 1.0 <= y2 <= fp[3] + 1.0:
                    return False
        # 可直连引脚仍可能留网标：其网标占位不能压已有固定网标/属性文字/引脚
        for fp in nlp:
            for _k, fp2 in l_other.items():
                if _boxes_hit(fp, fp2, 4.0):
                    return False
            for _r2, a2 in existing_attrs:
                if _boxes_hit(fp, a2, ATTR_CLEAR):
                    return False
            for (r2, _n2, x2, y2, _s2) in self.pins:
                if r2 != ref and fp[0] - 1.0 <= x2 <= fp[2] + 1.0 and fp[1] - 1.0 <= y2 <= fp[3] + 1.0:
                    return False
        # 新属性文字不压已有网标、引脚；新网标不压已有属性文字
        for a in attrs_new:
            for (r2, _n2), fp2 in pl_other.items():
                if _boxes_hit(a, fp2, ATTR_CLEAR):
                    return False
            for (r2, _n2, x2, y2, _s2) in self.pins:
                if r2 != ref and a[0] - 1.0 <= x2 <= a[2] + 1.0 and a[1] - 1.0 <= y2 <= a[3] + 1.0:
                    return False
            for fp in nl + nlp:
                if _boxes_hit(a, fp, 0.0):
                    return False
        for fp2 in self.lbox.values():
            if _boxes_hit(pb, fp2, 2.0):
                return False
        for ax, ay, _nn in npins:
            for fp2 in self.lbox.values():
                if fp2[0] - 1.0 <= ax <= fp2[2] + 1.0 and fp2[1] - 1.0 <= ay <= fp2[3] + 1.0:
                    return False
            for _r2, a2 in existing_attrs:
                if a2[0] - 1.0 <= ax <= a2[2] + 1.0 and a2[1] - 1.0 <= ay <= a2[3] + 1.0:
                    return False
            for (r2, _n2, x2, y2, _s2) in self.pins:
                if r2 != ref and abs(ax - x2) < 8.0 and abs(ay - y2) < 8.0:
                    return False
        return True


def _near_pin_candidates(parts, net_of, ref, rule):
    """按 near 规则在目标引脚旁生成候选中心坐标（相对目标器件中心）。返回 (score, dx, dy)。"""
    target = str(rule.get("target") or "")
    if ref not in parts or target not in parts or target == ref:
        return []
    pin_req = str(rule["pin"]) if rule.get("pin") not in (None, "") else None
    net_req = str(rule["net"]) if rule.get("net") not in (None, "") else None
    rpart, tpart = parts[ref], parts[target]
    seen = {}
    for tp in tpart["pins"]:
        tn = str(tp["n"])
        if pin_req is not None and tn != pin_req:
            continue
        tnet = net_of.get((target, tn))
        if net_req is not None and tnet != net_req:
            continue
        if not tnet:
            continue
        rps = [p for p in rpart["pins"] if net_of.get((ref, str(p["n"]))) == tnet]
        if not rps:
            continue
        d = DIRS.get(tp.get("side")) or (0.0, 1.0)
        perp = (-d[1], d[0])
        max_r = near_max_mil(rule) + 2.0
        for off in (16.0, 20.0, 24.0, 28.0, 32.0, 38.0, 44.0, 50.0, 56.0, 64.0, 72.0, 80.0):
            for lat in (0.0, 24.0, -24.0, 48.0, -48.0, 72.0, -72.0, 96.0, -96.0, 120.0, -120.0):
                if math.hypot(off, lat) > max_r:
                    continue
                for rp in rps:
                    X = round(float(tp["dx"]) + d[0] * off + perp[0] * lat - float(rp["dx"]), 1)
                    Y = round(float(tp["dy"]) + d[1] * off + perp[1] * lat - float(rp["dy"]), 1)
                    sc = round(off + 0.8 * abs(lat), 2)
                    key = (X, Y)
                    if key not in seen or sc < seen[key]:
                        seen[key] = sc
    return sorted(((sc, X, Y) for (X, Y), sc in seen.items()), key=lambda t: (t[0], t[1], t[2]))


def _passive_candidates(st, r, near_rule=None):
    part = st.parts[r]
    if near_rule:
        target = str(near_rule.get("target") or "")
        if target in st.parts and target in st.center:
            baseX, baseY = st.center[target]
            return [(sc - 1000.0, round(baseX + X, 1), round(baseY + Y, 1))
                    for sc, X, Y in _near_pin_candidates(st.parts, st.net_of, r, near_rule)]
    out = []
    non_gnd = {st.net_of.get((r, p["n"])) for p in part["pins"]} - {None}
    non_gnd = {n for n in non_gnd if st.kind_of.get(n) != "ground"}
    for p_s in part["pins"]:
        net = st.net_of.get((r, p_s["n"]))
        if not net:
            continue
        if non_gnd and st.kind_of.get(net) == "ground":
            continue
        is_w = net in st.wireable
        tw = _text_w(net)
        if is_w:
            D = max(CONN_WIRE_MIN, 2.0 * tw + 26.0)
        else:
            D = max(LABEL_STUB, LABEL_RIGHT_OFF + tw) + max(LABEL_STUB, tw + 2.0) + 10.0
        kindw = {"signal": 0.0, "power": 18.0}.get(st.kind_of.get(net), 55.0)
        for (_r2, _n2, q) in st.by_net.get(net, []):
            if p_s["side"] == "left" and q["side"] == "right":
                sign = 1.0
            elif p_s["side"] == "right" and q["side"] == "left":
                sign = -1.0
            else:
                continue
            baseX = q["x"] + sign * D - p_s["dx"]
            baseY = q["y"] - p_s["dy"]
            sgn_pen = 0.0 if sign > 0 else 5.0
            out.append((kindw + (0.0 if is_w else 6.0) + sgn_pen, baseX, baseY))
            for k in range(1, 13):
                for off in (-k * 15.0, k * 15.0):
                    out.append((kindw + (0.0 if is_w else 6.0) + sgn_pen + 5.0 + abs(off) * 0.35, baseX, baseY + off))
        # 同侧近放：引脚朝向与目标同侧，不能直线相接，但可贴近后让走线绕一小段
        for (_r2, _n2, q) in st.by_net.get(net, []):
            if p_s["side"] == q["side"]:
                if p_s["side"] == "right":
                    baseX = q["x"] + 12.0 - p_s["dx"]
                else:
                    baseX = q["x"] - 12.0 - p_s["dx"]
                baseY = q["y"] - p_s["dy"]
                sc = kindw + (0.0 if is_w else 6.0) + 28.0
                out.append((sc, baseX, baseY))
                for k in range(1, 9):
                    for off in (-k * 15.0, k * 15.0):
                        out.append((sc + 5.0 + abs(off) * 0.35, baseX, baseY + off))
    out.sort(key=lambda t: t[0])
    return out


def _anchor_order(anchors, parts, net_of, kind_of, order_idx):
    if len(anchors) <= 1:
        return list(anchors)
    aset = set(anchors)
    sig = {}
    for net in {net_of.get((r, p["n"])) for r in anchors for p in parts[r]["pins"]}:
        if not net or kind_of.get(net) != "signal":
            continue
        rs = sorted({r for r in anchors for p in parts[r]["pins"] if net_of.get((r, p["n"])) == net})
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                sig[(rs[i], rs[j])] = sig.get((rs[i], rs[j]), 0) + 1
    def weight(a, b):
        return sig.get((a, b), 0) + sig.get((b, a), 0)
    rem = list(anchors)
    first = max(rem, key=lambda r: (sum(weight(r, o) for o in rem if o != r), -order_idx.get(r, 0)))
    order = [first]
    rem.remove(first)
    while rem:
        nxt = max(rem, key=lambda r: (sum(weight(o, r) for o in order), -order_idx.get(r, 0)))
        order.append(nxt)
        rem.remove(nxt)
    return order


def _place_anchor(st, r):
    part = st.parts[r]
    placed_anchors = [q for q in st.center if not _is_passive(st.parts[q])]
    yvotes = {}
    for qr in placed_anchors:
        qc = st.center[qr]
        for qpin in st.parts[qr]["pins"]:
            if qpin["side"] != "right":
                continue
            qnet = st.net_of.get((qr, qpin["n"]))
            if not qnet or st.kind_of.get(qnet) != "signal":
                continue
            for npin in part["pins"]:
                if npin["side"] == "left" and st.net_of.get((r, npin["n"])) == qnet:
                    Y = round(qc[1] + qpin["dy"] - npin["dy"], 1)
                    yvotes[Y] = yvotes.get(Y, 0) + 1
    if yvotes:
        Y = max(yvotes.items(), key=lambda kv: (kv[1], -abs(kv[0])))[0]
    else:
        Y = 0.0
    right_edge = max(st.pbox[q][2] for q in st.pbox)
    X = right_edge + CONN_ANCHOR_GAP - part["bx0"]
    if st.pbox and not st.span_ok(r, X, Y, st.max_w):
        # 当前锚点行放不下：另起一行（不再强行对齐；左侧缩进留给挂在该锚点左侧的小件）
        _place_anchor_new_row(st, r)
        return
    for q in list(st.pbox):
        qpart = st.parts[q]
        qc = st.center[q]
        for qpin in qpart["pins"]:
            if qpin["side"] != "right":
                continue
            qnet = st.net_of.get((q, qpin["n"]))
            if not qnet:
                continue
            qpx, qpy = qc[0] + qpin["dx"], qc[1] + qpin["dy"]
            for npin in part["pins"]:
                if npin["side"] != "left":
                    continue
                nnet = st.net_of.get((r, npin["n"]))
                if not nnet:
                    continue
                npy = Y + npin["dy"]
                if nnet == qnet and qnet in st.wireable:
                    if abs(npy - qpy) < 4.0:
                        D = max(CONN_WIRE_MIN, 2.0 * _text_w(qnet) + 26.0)
                        X = max(X, qpx + D - npin["dx"])
                else:
                    qfp = _pin_footprint(qpx, qpy, "right", qnet)
                    if qpy - 12.0 < npy < qpy + 12.0:
                        ext_left = max(LABEL_STUB, _text_w(nnet) + 2.0)
                        X = max(X, qfp[2] + 8.0 + ext_left - npin["dx"])
    for _ in range(40):
        if st.pbox and not st.span_ok(r, X, Y, st.max_w):
            break
        if st.candidate_ok(r, X, Y):
            st.add(r, X, Y)
            return
        X += 12.0
    _place_anchor_new_row(st, r)


def _place_anchor_new_row(st, r):
    """锚点另起一行放下：逐行向下找空位，属性文字与已有内容冲突就继续让开。"""
    part = st.parts[r]
    if st.pbox:
        left_box = min(b[0] for b in st.pbox.values())
        bottom = min(b[1] for b in st.pbox.values())
    else:
        left_box, bottom = 0.0, 0.0
    step = CONN_ANCHOR_GAP * 0.7
    for row in range(24):
        Y = bottom - step * (row + 1) - part["by1"]
        for xshift in (115.0, 60.0, 15.0):
            X0 = left_box + xshift - part["bx0"]
            if st.pbox and not st.span_ok(r, X0, Y, st.max_w):
                continue
            for k in range(30):
                X = X0 + k * 12.0
                if st.pbox and not st.span_ok(r, X, Y, st.max_w):
                    break
                if st.candidate_ok(r, X, Y):
                    st.add(r, X, Y)
                    return
    raise ValueError("anchor 放不下")


def _bump_place(st, refs, order_idx):
    refs = sorted(refs, key=lambda r: order_idx.get(r, 0))
    if st.pbox:
        bx0 = st.minx
        by0 = min(b[1] for b in st.pbox.values()) - 60.0
    else:
        bx0, by0 = 0.0, 0.0
    cursor_x, row_y, row_h = bx0, by0, 0.0
    for r in refs:
        part = st.parts[r]
        ok = False
        x, y = cursor_x, row_y
        for _ in range(400):
            if x + part["w"] > bx0 + st.max_w + 0.01:
                cursor_x = bx0
                x = bx0
                row_y = row_y - max(row_h, part["h"]) - 26.0
                y = row_y
                row_h = 0.0
            ax, ay = x - part["bx0"], y - part["by1"]
            if st.candidate_ok(r, ax, ay):
                st.add(r, ax, ay)
                cursor_x = x + part["w"] + 18.0
                row_h = max(row_h, part["h"])
                ok = True
                break
            x += 15.0
        if not ok:
            return False
    return True


def _layout_cluster(refs, parts, net_of, kind_of, wireable, order_idx, max_w, near_map=None):
    anchors = [r for r in refs if not _is_passive(parts[r])]
    smalls = [r for r in refs if _is_passive(parts[r])]
    near_map = near_map or {}
    st = _PlaceState(parts, net_of, kind_of, wireable, max_w)
    if anchors:
        order = _anchor_order(anchors, parts, net_of, kind_of, order_idx)
        st.add(order[0], 0.0, 0.0)
        for r in order[1:]:
            _place_anchor(st, r)
    rem = list(smalls)
    while rem and anchors:
        best = None
        for r in rem:
            for sc, X, Y in _passive_candidates(st, r, near_map.get(r)):
                if st.candidate_ok(r, X, Y):
                    key = (sc, order_idx.get(r, 0))
                    if best is None or key < best[0]:
                        best = (key, r, X, Y)
                    break
        if best is None:
            break
        _k, r, X, Y = best
        st.add(r, X, Y)
        rem.remove(r)
    if rem or not anchors:
        if not _bump_place(st, rem if anchors else refs, order_idx):
            raise ValueError("cluster bump 放不下")
    return st


def _cluster_env(st):
    ab = [b for boxes in st.abox.values() for b in boxes]
    xs0 = [b[0] for b in st.pbox.values()] + [b[0] for b in st.lbox.values()] + [b[0] for b in ab]
    xs1 = [b[2] for b in st.pbox.values()] + [b[2] for b in st.lbox.values()] + [b[2] for b in ab]
    ys0 = [b[1] for b in st.pbox.values()] + [b[1] for b in st.lbox.values()] + [b[1] for b in ab]
    ys1 = [b[3] for b in st.pbox.values()] + [b[3] for b in st.lbox.values()] + [b[3] for b in ab]
    return (min(xs0), min(ys0), max(xs1), max(ys1))


def _build_clusters(refs, parts, net_of, kind_of, order_idx, near_map=None):
    parent = {r: r for r in refs}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for r in refs:
        for p in parts[r]["pins"]:
            net = net_of.get((r, p["n"]))
            if not net or kind_of.get(net) != "signal":
                continue
            others = [o for o in refs if o != r and any(net_of.get((o, q["n"])) == net for q in parts[o]["pins"])]
            for o in others:
                union(r, o)
    groups = {}
    for r in refs:
        groups.setdefault(find(r), []).append(r)
    clusters = [sorted(v, key=lambda x: order_idx.get(x, 0)) for v in groups.values()]
    clusters.sort(key=lambda v: min(order_idx.get(x, 0) for x in v))
    # 没有信号连接的孤立无源件：按共享电源网络挂到最合适的簇（平局时选附着最少的簇）
    extras = {i: 0 for i in range(len(clusters))}
    for r in list(refs):
        if not _is_passive(parts[r]):
            continue
        idx = next(i for i, c in enumerate(clusters) if r in c)
        if near_map and r in near_map:
            tgt = str((near_map.get(r) or {}).get("target") or "")
            tidx = next((j for j, c in enumerate(clusters) if j != idx and tgt in c), None)
            if tidx is not None:
                clusters[tidx].append(r)
                clusters[idx].remove(r)
                extras[tidx] += 1
                continue
        if len(clusters[idx]) > 1:
            continue
        anchor_clusters = [i for i, c in enumerate(clusters) if i != idx and any(not _is_passive(parts[o]) for o in c)]
        if not anchor_clusters:
            continue
        nets_r = {net_of.get((r, p["n"])) for p in parts[r]["pins"]}
        nets_r = {n for n in nets_r if n and kind_of.get(n) != "ground"}
        best = None
        for i in anchor_clusters:
            c = clusters[i]
            shared = 0
            for o in c:
                nets_o = {net_of.get((o, p["n"])) for p in parts[o]["pins"]}
                shared += len(nets_r & {n for n in nets_o if n and kind_of.get(n) != "ground"})
            if shared > 0:
                key = (-shared, extras[i], i)
                if best is None or key < best[0]:
                    best = (key, i)
        if best is not None:
            ti = best[1]
            clusters[ti].append(r)
            clusters[idx].remove(r)
            extras[ti] += 1
    clusters = [sorted(c, key=lambda x: order_idx.get(x, 0)) for c in clusters if c]
    clusters.sort(key=lambda v: min(order_idx.get(x, 0) for x in v))
    return clusters


def _place_module_connections(mod, parts, net_of, kind_of, order_idx, wireable, max_w, near_map=None):
    refs = [r for r in mod["refs"] if r in parts]
    near_map = near_map or {}
    clusters = _build_clusters(refs, parts, net_of, kind_of, order_idx, near_map=near_map)
    placed_clusters = []
    for c in clusters:
        try:
            st = _layout_cluster(c, parts, net_of, kind_of, wireable, order_idx, max_w, near_map=near_map)
        except ValueError:
            return None
        placed_clusters.append(st)
    envs = [_cluster_env(st) for st in placed_clusters]
    cur_x, cur_y, row_h = 0.0, 0.0, 0.0
    offsets = []
    for env in envs:
        w = env[2] - env[0]
        h = env[3] - env[1]
        if cur_x > 0 and cur_x + w > max_w + 0.01:
            cur_x = 0.0
            cur_y -= row_h + CONN_CLUSTER_GAP
            row_h = 0.0
        offsets.append((cur_x - env[0], cur_y - env[3]))
        cur_x += w + CONN_CLUSTER_GAP
        row_h = max(row_h, h)
    center = {}
    for st, (ox, oy) in zip(placed_clusters, offsets):
        for ref, (X, Y) in st.center.items():
            center[ref] = (X + ox, Y + oy)
    xs0, ys0, xs1, ys1 = [], [], [], []
    for st, (ox, oy) in zip(placed_clusters, offsets):
        e = _cluster_env(st)
        xs0.append(e[0] + ox)
        ys0.append(e[1] + oy)
        xs1.append(e[2] + ox)
        ys1.append(e[3] + oy)
    env = (min(xs0), min(ys0), max(xs1), max(ys1))
    # 可直连网里没配成直线的引脚会保留网标：把它们的网标占位也算进模块包围盒，避免网标出框
    by_net = {}
    for ref, (X, Y) in center.items():
        for p in parts[ref]["pins"]:
            net = net_of.get((ref, p["n"]))
            if net and net in wireable:
                by_net.setdefault(net, []).append({"x": X + p["dx"], "y": Y + p["dy"], "side": p["side"]})
    e0, e1, e2, e3 = env
    for net, pins in by_net.items():
        matched = set()
        for i, j, _gap in _straight_pairs(pins):
            if i in matched or j in matched:
                continue
            matched.add(i); matched.add(j)
        for i, p in enumerate(pins):
            if i in matched:
                continue
            fp = _pin_footprint(p["x"], p["y"], p["side"], net)
            if not fp:
                continue
            e0 = min(e0, fp[0]); e1 = min(e1, fp[1]); e2 = max(e2, fp[2]); e3 = max(e3, fp[3])
    env = (e0, e1, e2, e3)
    return center, env


CONN_WIDTHS = (620.0, 520.0, 420.0, 320.0, 250.0)


def _straight_pair_count(center, parts, net_of, wireable):
    """估算该模块布局里能直接拉成单段直线的成对引脚数（用于优先选能直连的变体）。"""
    by_net = {}
    for ref, (X, Y) in center.items():
        for p in parts[ref]["pins"]:
            net = net_of.get((ref, p["n"]))
            if net and net in wireable:
                by_net.setdefault(net, []).append({"x": X + p["dx"], "y": Y + p["dy"], "side": p["side"]})
    n = 0
    for _net, pins in by_net.items():
        used = set()
        for i, j, _gap in _straight_pairs(pins):
            if i in used or j in used:
                continue
            used.add(i)
            used.add(j)
            n += 1
    return n


def _proxy_wire_cost(center, parts, net_of, kind_of):
    """布局优化用快速代价：各网络引脚的最小生成树长度 + 非对齐拐弯惩罚（越低越顺）。"""
    by_net = {}
    for ref, (X, Y) in center.items():
        part = parts[ref]
        for p in part["pins"]:
            net = net_of.get((ref, p["n"]))
            if not net:
                continue
            if kind_of.get(net) != "signal" and len(part["pins"]) != 2:
                continue
            by_net.setdefault(net, []).append((X + p["dx"], Y + p["dy"]))
    total = 0.0
    for _net, pts in by_net.items():
        n = len(pts)
        if n < 2:
            continue
        used = [False] * n
        best = [1e18] * n
        best[0] = 0.0
        for _ in range(n):
            i = min((j for j in range(n) if not used[j]), key=lambda j: best[j])
            used[i] = True
            total += best[i]
            ax, ay = pts[i]
            for j in range(n):
                if used[j]:
                    continue
                bx, by = pts[j]
                dx, dy = abs(ax - bx), abs(ay - by)
                bend = 0.0 if (dx < 0.6 or dy < 0.6) else 12.0
                w = dx + dy + bend
                if w < best[j]:
                    best[j] = w
    return total


def _module_env_from_center(center, parts, net_of, kind_of, wireable):
    xs0, ys0, xs1, ys1 = [], [], [], []
    for ref, (X, Y) in center.items():
        part = parts[ref]
        boxes = [_part_box(part, X, Y)] + _attr_boxes(part, X, Y)
        for p in part["pins"]:
            net = net_of.get((ref, p["n"]))
            if net and net not in wireable:
                fp = _pin_footprint(X + p["dx"], Y + p["dy"], p["side"], net)
                if fp:
                    boxes.append(fp)
        for b in boxes:
            xs0.append(b[0]); ys0.append(b[1]); xs1.append(b[2]); ys1.append(b[3])
    e0, e1, e2, e3 = min(xs0), min(ys0), max(xs1), max(ys1)
    by_net = {}
    for ref, (X, Y) in center.items():
        for p in parts[ref]["pins"]:
            net = net_of.get((ref, p["n"]))
            if net and net in wireable:
                by_net.setdefault(net, []).append({"x": X + p["dx"], "y": Y + p["dy"], "side": p["side"]})
    for net, pins in by_net.items():
        matched = set()
        for i, j, _gap in _straight_pairs(pins):
            if i in matched or j in matched:
                continue
            matched.add(i); matched.add(j)
        for i, p in enumerate(pins):
            if i in matched:
                continue
            fp = _pin_footprint(p["x"], p["y"], p["side"], net)
            if not fp:
                continue
            e0 = min(e0, fp[0]); e1 = min(e1, fp[1]); e2 = max(e2, fp[2]); e3 = max(e3, fp[3])
    return (e0, e1, e2, e3)


def _refine_placement(center, env, parts, net_of, kind_of, wireable, max_w, near_map=None):
    """优先移动无源件位置来减少走线绕路/拐弯：小步移动、成组贴近共用网络的邻近器件；
    约束：互不重叠、属性/网标不压、模块尺寸不增大。"""
    try:
        cur = {r: (round(float(v[0]), 1), round(float(v[1]), 1)) for r, v in center.items()}
    except Exception:
        return center, env
    near_refs = {r: rule for r, rule in (near_map or {}).items()
                 if r in cur and str((rule or {}).get("target") or "") in cur
                 and str((rule or {}).get("target") or "") != r}
    old_w = env[2] - env[0]
    old_h = env[3] - env[1]

    def _power_only(ref):
        part = parts[ref]
        if not _is_passive(part):
            return False
        has_net = False
        for p in part["pins"]:
            net = net_of.get((ref, p["n"]))
            if not net:
                continue
            has_net = True
            if kind_of.get(net) not in ("power", "ground"):
                return False
        return has_net

    def _has_signal(ref):
        part = parts[ref]
        if not _is_passive(part):
            return False
        return any(kind_of.get(net_of.get((ref, p["n"]))) == "signal" for p in part["pins"])

    def _stub_ends(center, focus=None):
        by_net = {}
        for rr, (XX, YY) in center.items():
            if focus is not None and rr != focus:
                continue
            part = parts[rr]
            for p in part["pins"]:
                net = net_of.get((rr, p["n"]))
                if not net or kind_of.get(net) != "signal":
                    continue
                d = DIRS.get(p.get("side")) or (0, 0)
                by_net.setdefault(net, []).append((XX + p["dx"] + d[0] * TREE_STUB,
                                                   YY + p["dy"] + d[1] * TREE_STUB))
        return by_net

    def _align_score(center, focus):
        """焦点器件所在信号网里，引脚引出段端点对齐（同 x 或同 y）的对数。"""
        own = _stub_ends(center, focus)
        allp = _stub_ends(center)
        score = 0
        for net, mine in own.items():
            for (xi, yi) in mine:
                for j, (xj, yj) in enumerate(allp.get(net, [])):
                    if abs(xi - xj) < 0.6 or abs(yi - yj) < 0.6:
                        score += 1
        return score

    movable = [r for r in cur if _power_only(r) and r not in near_refs]

    def make_state(c, skip=()):
        s = _PlaceState(parts, net_of, kind_of, wireable, max_w)
        for r, (X, Y) in c.items():
            if r in skip:
                continue
            s.add(r, X, Y)
        return s

    def env_ok(c):
        e = _module_env_from_center(c, parts, net_of, kind_of, wireable)
        return (e[2] - e[0]) <= old_w + 0.5 and (e[3] - e[1]) <= old_h + 0.5

    cur_cost = _proxy_wire_cost(cur, parts, net_of, kind_of)

    # 1) 同网对的无源件成组微调：贴近共用网络的邻近器件，排成整齐的并联/竖直支路
    groups = {}
    for r in movable:
        pins = parts[r]["pins"]
        if len(pins) != 2:
            continue
        info = []
        ok = True
        for p in pins:
            net = net_of.get((r, p["n"]))
            if not net or p.get("side") not in ("left", "right"):
                ok = False
                break
            info.append((p["side"], net))
        if not ok:
            continue
        info.sort(key=lambda t: 0 if t[0] == "left" else 1)
        groups.setdefault(tuple(n for _s, n in info), []).append(r)

    for key, group in groups.items():
        if not (2 <= len(group) <= 3):
            continue
        gset = set(group)
        gx = sum(cur[r][0] for r in group) / len(group)
        gy = sum(cur[r][1] for r in group) / len(group)
        refs = []
        for qref in cur:
            if qref in gset:
                continue
            if not any(net_of.get((qref, q["n"])) in key for q in parts[qref]["pins"]):
                continue
            d = abs(cur[qref][0] - gx) + abs(cur[qref][1] - gy)
            refs.append((d, qref))
        refs.sort()
        refs = [qr for _d, qr in refs[:3]]
        placements = []
        g0 = group[0]
        for qref in refs:
            QX, QY = cur[qref]
            for q in parts[qref]["pins"]:
                qnet = net_of.get((qref, q["n"]))
                if qnet not in key:
                    continue
                gp = None
                for p in parts[g0]["pins"]:
                    if net_of.get((g0, p["n"])) == qnet and p.get("side") == q.get("side"):
                        gp = p
                        break
                if gp is None:
                    continue
                baseX = round(QX + q["dx"] - gp["dx"], 1)
                baseY = round(QY + q["dy"] - gp["dy"], 1)
                for off in (35.0, 40.0, 45.0, 50.0, 55.0):
                    for pitch in (40.0, 45.0, 50.0, 55.0):
                        for sgn in (-1.0, 1.0):
                            ys = [round(baseY + sgn * (off + i * pitch), 1) for i in range(len(group))]
                            placements.append([(group[i], baseX, ys[i]) for i in range(len(group))])
                for pitch in (55.0, 65.0, 75.0):
                    for sgn in (-1.0, 1.0):
                        xs = [round(baseX + sgn * (pitch + i * pitch), 1) for i in range(len(group))]
                        placements.append([(group[i], xs[i], baseY) for i in range(len(group))])
        seen = set()
        uniq = []
        for pl in placements:
            cx = sum(x for _r, x, _y in pl) / len(pl)
            cy = sum(y for _r, _x, y in pl) / len(pl)
            if abs(cx - gx) + abs(cy - gy) > 115.0:
                continue
            sig = tuple((r, x, y) for r, x, y in pl)
            if sig in seen:
                continue
            seen.add(sig)
            uniq.append(pl)
        base = make_state(cur, gset)
        best_cost = cur_cost
        best_pl = None
        for pl in uniq[:260]:
            s = base
            placed = []
            ok = True
            for r, x, y in pl:
                if not s.candidate_ok(r, x, y):
                    ok = False
                    break
                placed.append((r, x, y))
                s = _PlaceState(parts, net_of, kind_of, wireable, max_w)
                for rr, (XX, YY) in cur.items():
                    if rr in gset:
                        continue
                    s.add(rr, XX, YY)
                for rr, XX, YY in placed:
                    s.add(rr, XX, YY)
            if not ok:
                continue
            nc = dict(cur)
            for r, x, y in pl:
                nc[r] = (x, y)
            if not env_ok(nc):
                continue
            c = _proxy_wire_cost(nc, parts, net_of, kind_of)
            if c < best_cost - 0.5:
                best_cost = c
                best_pl = pl
        if best_pl is not None:
            for r, x, y in best_pl:
                cur[r] = (x, y)
            cur_cost = best_cost

    # 2) 单个无源件小步微调（只接受距离原位置 80mil 内的候选）
    def single_cands(ref, c):
        part = parts[ref]
        X0, Y0 = c[ref]
        out = set()
        for p in part["pins"]:
            net = net_of.get((ref, p["n"]))
            if not net:
                continue
            for qref, (QX, QY) in c.items():
                if qref == ref:
                    continue
                qp = parts[qref]
                for q in qp["pins"]:
                    if net_of.get((qref, q["n"])) != net:
                        continue
                    bx = QX + q["dx"] - p["dx"]
                    by = QY + q["dy"] - p["dy"]
                    out.add((round(bx, 1), round(by, 1)))
                    out.add((round(bx, 1), Y0))
                    out.add((X0, round(by, 1)))
                    # 让两个引脚朝外的引出段端点对齐（左右/上下朝向相反时相差 2*TREE_STUB）
                    dp = DIRS.get(p.get("side")) or (0, 0)
                    dq = DIRS.get(q.get("side")) or (0, 0)
                    sx = QX + q["dx"] - p["dx"] + (dq[0] - dp[0]) * TREE_STUB
                    sy = QY + q["dy"] - p["dy"] + (dq[1] - dp[1]) * TREE_STUB
                    out.add((round(sx, 1), Y0))
                    out.add((X0, round(sy, 1)))
                    out.add((round(sx, 1), round(sy, 1)))
                    if _is_passive(qp):
                        for pitch in (45.0, 50.0, 55.0):
                            for sgn in (1.0, -1.0):
                                out.add((round(bx, 1), round(by + sgn * pitch, 1)))
        for dx, dy in ((0, 20), (0, -20), (0, 40), (0, -40), (0, 60), (0, -60),
                       (20, 0), (-20, 0), (40, 0), (-40, 0), (60, 0), (-60, 0)):
            out.add((round(X0 + dx, 1), round(Y0 + dy, 1)))
        out = [t for t in out if t != (round(X0, 1), round(Y0, 1)) and abs(t[0] - X0) + abs(t[1] - Y0) <= 80.0]
        cand = sorted(out, key=lambda t: abs(t[0] - X0) + abs(t[1] - Y0))
        return cand[:100]

    for _rnd in range(2):
        changed = False
        for ref in movable:
            base = make_state(cur, {ref})
            best_cost = cur_cost
            best_pos = cur[ref]
            for (x, y) in single_cands(ref, cur):
                if not base.candidate_ok(ref, x, y):
                    continue
                nc = dict(cur)
                nc[ref] = (x, y)
                if not env_ok(nc):
                    continue
                c = _proxy_wire_cost(nc, parts, net_of, kind_of)
                if c < best_cost - 0.25:
                    best_cost = c
                    best_pos = (x, y)
            if best_pos != cur[ref]:
                cur[ref] = best_pos
                cur_cost = best_cost
                changed = True
        if not changed:
            break

    # 3) 信号两脚无源件：只在“引出段端点对齐”能增加时平移（减少走线拐弯），不靠缩短走线
    sig_parts = [r for r in cur if _has_signal(r) and not _power_only(r) and r not in near_refs]
    for _rnd in range(2):
        changed = False
        for ref in sig_parts:
            base = make_state(cur, {ref})
            cur_score = _align_score(cur, ref)
            best = None
            part = parts[ref]
            X0, Y0 = cur[ref]
            cands = set()
            for p in part["pins"]:
                net = net_of.get((ref, p["n"]))
                if not net or kind_of.get(net) != "signal":
                    continue
                dp = DIRS.get(p.get("side")) or (0, 0)
                for qref, (QX, QY) in cur.items():
                    if qref == ref:
                        continue
                    for q in parts[qref]["pins"]:
                        if net_of.get((qref, q["n"])) != net:
                            continue
                        dq = DIRS.get(q.get("side")) or (0, 0)
                        sx = round(QX + q["dx"] - p["dx"] + (dq[0] - dp[0]) * TREE_STUB, 1)
                        sy = round(QY + q["dy"] - p["dy"] + (dq[1] - dp[1]) * TREE_STUB, 1)
                        cands.add((sx, round(Y0, 1)))
                        cands.add((round(X0, 1), sy))
            for (x, y) in cands:
                if abs(x - X0) + abs(y - Y0) > 80.0 or (x == round(X0, 1) and y == round(Y0, 1)):
                    continue
                if not base.candidate_ok(ref, x, y):
                    continue
                # 与既有引脚保持至少 8mil 距离
                bad = False
                for p in part["pins"]:
                    ax, ay = x + p["dx"], y + p["dy"]
                    for (r2, _n2, x2, y2, _s2) in base.pins:
                        if r2 != ref and abs(ax - x2) < 8.0 and abs(ay - y2) < 8.0:
                            bad = True
                            break
                    if bad:
                        break
                if bad:
                    continue
                nc = dict(cur)
                nc[ref] = (x, y)
                if not env_ok(nc):
                    continue
                sc = _align_score(nc, ref)
                if sc <= cur_score:
                    continue
                c = _proxy_wire_cost(nc, parts, net_of, kind_of)
                key = (-sc, c, abs(x - X0) + abs(y - Y0))
                if best is None or key < best[0]:
                    best = (key, (x, y))
            if best is not None:
                cur[ref] = best[1]
                changed = True
        if not changed:
            break

    # 4) near 约束：把器件吸附到目标芯片对应引脚旁，只接受更近且不越界/不重叠的候选
    for ref, rule in near_refs.items():
        target = str(rule.get("target") or "")
        cur_d = near_distance(cur, parts, net_of, ref, rule)
        if cur_d is None:
            continue
        base = make_state(cur, {ref})
        TX, TY = cur[target]
        best = None
        for sc, X, Y in _near_pin_candidates(parts, net_of, ref, rule):
            x, y = round(TX + X, 1), round(TY + Y, 1)
            if (x, y) == (round(cur[ref][0], 1), round(cur[ref][1], 1)):
                continue
            if not base.candidate_ok(ref, x, y):
                continue
            nc = dict(cur)
            nc[ref] = (x, y)
            if not env_ok(nc):
                continue
            d = near_distance(nc, parts, net_of, ref, rule)
            if d is None:
                continue
            if best is None or (d, sc) < (best[0], best[1]):
                best = (d, sc, x, y)
        if best is not None and best[0] < cur_d - 0.5:
            cur[ref] = (best[2], best[3])

    new_env = _module_env_from_center(cur, parts, net_of, kind_of, wireable)
    if (new_env[2] - new_env[0]) > old_w + 0.5 or (new_env[3] - new_env[1]) > old_h + 0.5:
        return center, env
    return cur, new_env


def _module_candidates_task(payload):
    """并行摆放工作单元：一个模块依次评估所有宽度候选，返回候选列表（可 pickle）。"""
    mod, parts, net_of, kind_of, order_idx, wireable, caps, near_sub = payload
    mod_refs = set(str(r) for r in mod["refs"])
    all_net_refs = {}
    for ref, part in parts.items():
        for p in part["pins"]:
            net = net_of.get((ref, str(p["n"])))
            if net and kind_of.get(net) == "signal":
                all_net_refs.setdefault(net, set()).add(ref)
    direct_set = {net for net, refs in all_net_refs.items() if len(refs) == 2 and refs <= mod_refs}
    vs, seen = [], set()
    for cap in caps:
        got = _place_module_connections(mod, parts, net_of, kind_of, order_idx, wireable, cap, near_map=near_sub)
        if got is None:
            continue
        center, env = got
        minx, miny, maxx, maxy = env
        w = (maxx - minx) + 2.0 * CONN_MARGIN + 2.0 * CONN_PAD
        h = (maxy - miny) + 2.0 * CONN_MARGIN + 2.0 * CONN_PAD + TITLE_H
        key = (round(w, 1), round(h, 1))
        if key in seen:
            continue
        seen.add(key)
        near_fail = 0
        for rr, rule in (near_sub or {}).items():
            tgt = str((rule or {}).get("target") or "")
            if rr not in center or tgt not in center:
                continue
            d = near_distance(center, parts, net_of, rr, rule)
            if d is None or d > near_max_mil(rule) + 1e-6:
                near_fail += 1
        vs.append({"name": mod["name"], "note": mod.get("note", ""), "w": w, "h": h,
                   "center": center, "env": env, "cap": cap, "nearFail": near_fail,
                   "links": _straight_pair_count(center, parts, net_of, direct_set)})
    return vs


def _plan_fits_sheet(plan, width=None, height=None) -> bool:
    """连接驱动排布结果必须全部落在图纸 [0,W]×[0,H] 内；越界视为不可用，交给兜底打包。"""
    w_lim = float(width if width is not None else W)
    h_lim = float(height if height is not None else H)
    blocks = plan.get("blocks") if isinstance(plan, dict) else None
    if not blocks:
        return False
    for block in blocks:
        try:
            x, y, w, h = float(block["x"]), float(block["y"]), float(block["w"]), float(block["h"])
        except (KeyError, TypeError, ValueError):
            return False
        if x < -1e-6 or y < -1e-6 or (x + w) > w_lim + 1e-6 or (y + h) > h_lim + 1e-6:
            return False
    return True


def _plan_page_connections(mods, comps, ir, pref, near_map=None, cap_seeds=None):
    import itertools
    near_map = near_map or {}
    cap_seeds = cap_seeds or {}
    order_idx = {}
    for i, r in enumerate(pref):
        order_idx[r] = i
    parts = {}
    for r in pref:
        if r in comps and "pid" in comps[r]:
            parts[r] = _part_model(comps, r)
    net_of, kind_of = {}, {}
    for net in ir.nets:
        if net.kind == "noconnect":
            continue
        for ep in net.endpoints:
            net_of[(ep.ref, str(ep.pin))] = net.name
            kind_of[net.name] = net.kind
    entries = []
    wireable_by_mod = {}
    tasks = []
    for mod in mods:
        refs = [r for r in mod["refs"] if r in parts]
        if not refs:
            continue
        mod_set = set(mod["refs"])
        # 新连线规则：排布阶段所有引脚都按“带网标”预留空间（直连只是后续的局部优化），
        # 避免停止直连后网标溢出模块框或互相叠压。
        wireable = set()
        wireable_by_mod[mod["name"]] = wireable
        near_sub = {r: rule for r, rule in near_map.items() if r in mod_set}
        caps = list(CONN_WIDTHS)
        seed = cap_seeds.get(mod["name"])
        if seed is not None:
            try:
                sf = float(seed)
                caps = [sf] + [c for c in caps if float(c) != sf]
            except (TypeError, ValueError):
                pass
        tasks.append((mod, parts, net_of, kind_of, order_idx, wireable, tuple(caps), near_sub))
    if not tasks:
        return None
    results = None
    used_parallel = False
    if len(tasks) > 1 and os.environ.get("WB_NO_PARALLEL") != "1":
        try:
            from concurrent.futures import ProcessPoolExecutor
            workers = min(len(tasks), max(1, min(4, os.cpu_count() or 1)))
            with ProcessPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(_module_candidates_task, tasks))
            used_parallel = True
        except Exception:
            results = None
    if results is None:
        results = [_module_candidates_task(t) for t in tasks]
    for vs in results:
        if not vs:
            return None
        entries.append(vs)
    best = None
    pack_cache = {}
    max_area = (W - 2.0 * MARGIN) * (H - 2.0 * MARGIN)
    for combo in itertools.product(*entries):
        if sum(b["w"] * b["h"] for b in combo) > max_area * 1.35:
            continue
        ckey = tuple((round(b["w"], 1), round(b["h"], 1)) for b in combo)
        if ckey not in pack_cache:
            pack_cache[ckey] = _pack_modules_page(list(combo), min_gap=20.0)
        packed = pack_cache[ckey]
        if packed is None:
            continue
        placed_map, gap, cols = packed
        score = (gap * 10.0 - cols * 4.0 + sum(b["h"] for b in combo) * 0.001
                 + sum(b.get("links", 0) for b in combo) * 120.0
                 - sum(b.get("nearFail", 0) for b in combo) * 500.0)
        if best is None or score > best[0]:
            best = (score, combo, placed_map, gap, cols)
    if best is None:
        return None
    _score, combo, placed_map, gap, cols = best
    near_by_mod = {mod["name"]: {r: rule for r, rule in near_map.items() if r in set(mod["refs"])} for mod in mods}
    for b in combo:
        wset = wireable_by_mod.get(b["name"], set())
        c2, e2 = _refine_placement(b["center"], b["env"], parts, net_of, kind_of, wset, b.get("cap") or CONN_MAX_W, near_map=near_by_mod.get(b["name"]))
        b["center"] = c2
        b["env"] = e2
    out_blocks = []
    for i, b in enumerate(combo):
        bx, by = placed_map[i]
        env = b["env"]
        minx, maxy = env[0], env[3]
        content_top = (H - by) - TITLE_H - CONN_PAD - CONN_MARGIN
        content_left = bx + CONN_PAD + CONN_MARGIN
        anchor_page = {}
        for ref, (lx, ly) in b["center"].items():
            anchor_page[ref] = (round(content_left + (lx - minx), 1), round(content_top - (maxy - ly), 1))
        out_blocks.append({"name": b["name"], "note": b["note"], "x": bx, "y": by, "w": b["w"], "h": b["h"],
                           "anchor": anchor_page})
    return {"gap": gap, "cols": cols, "blocks": out_blocks, "planner": "connections",
            "parallel": used_parallel, "caps": {b["name"]: b["cap"] for b in combo}}


def _pack_modules_page(blocks, min_gap=24.0):
    import itertools
    usable_w = W - 2.0 * MARGIN
    usable_h = H - 2.0 * MARGIN
    n = len(blocks)
    if n == 0:
        return {}, 0.0, 1

    def attempt(k, g):
        best = None
        # 只允许连续分段到各列（列从左到右、同列从上到下），保证模块几何顺序与 flow 一致
        for cuts in itertools.combinations(range(1, n), k - 1):
            bounds = (0,) + cuts + (n,)
            groups = [list(range(bounds[c], bounds[c + 1])) for c in range(k)]
            col_w = [max(blocks[i]["w"] for i in grp) for grp in groups]
            if sum(col_w) + (k - 1) * g > usable_w + 1e-6:
                continue
            x = float(MARGIN)
            placed, ok = {}, True
            for ci, grp in enumerate(groups):
                y = float(MARGIN)
                for i in grp:
                    blk = blocks[i]
                    lim = MARGIN + usable_h - (TB_RESERVE if (x + blk["w"]) > TB_X0 else 0.0)
                    if y + blk["h"] > lim + 0.5:
                        ok = False
                        break
                    placed[i] = (x, y)
                    y += blk["h"] + g
                if not ok:
                    break
                x += col_w[ci] + g
            if ok:
                used_w = x - g - MARGIN
                bottom = max(placed[i][1] + blocks[i]["h"] for i in placed)
                sc = used_w + bottom * 0.6
                if best is None or sc < best[0]:
                    best = (sc, placed)
        return None if best is None else best[1]

    for g in (60.0, 50.0, 42.0, 34.0, 26.0, 20.0, 18.0):
        if g < min_gap:
            continue
        for k in (2, 3, 1, 4):
            if k > n:
                continue
            r = attempt(k, g)
            if r is not None:
                return r, g, k
    return None

def _seg_hits_bbox(p1, p2, box, margin=CLEAR):
    x1, y1 = p1; x2, y2 = p2
    minx, miny, maxx, maxy = box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin
    if abs(x1 - x2) < 0.01:
        lo, hi = sorted((y1, y2))
        return minx < x1 < maxx and hi > miny and lo < maxy
    if abs(y1 - y2) < 0.01:
        lo, hi = sorted((x1, x2))
        return miny < y1 < maxy and hi > minx and lo < maxx
    return False


def _seg2_hit(p1, p2, q1, q2, eps=3.0):
    """两条轴对齐线段相交或重叠（含贴近 eps）→ True。"""
    h1 = abs(p1[1] - p2[1]) < 0.01; h2 = abs(q1[1] - q2[1]) < 0.01
    if h1 and h2:
        if abs(p1[1] - q1[1]) > eps: return False
        a = sorted((p1[0], p2[0])); b = sorted((q1[0], q2[0]))
        return a[1] + eps > b[0] and b[1] + eps > a[0]
    if (not h1) and (not h2):
        if abs(p1[0] - q1[0]) > eps: return False
        a = sorted((p1[1], p2[1])); b = sorted((q1[1], q2[1]))
        return a[1] + eps > b[0] and b[1] + eps > a[0]
    if h1 and not h2:
        x1, x2 = sorted((p1[0], p2[0])); y1, y2 = sorted((q1[1], q2[1]))
        return x1 - eps <= q1[0] <= x2 + eps and y1 - eps <= p1[1] <= y2 + eps
    x1, x2 = sorted((q1[0], q2[0])); y1, y2 = sorted((p1[1], p2[1]))
    return x1 - eps <= p1[0] <= x2 + eps and y1 - eps <= q1[1] <= y2 + eps


def _clean_crossing(p, q, a, b, eps=0.8):
    """两条轴对齐线段是否为干净的十字交叉：交点在两段内部，不碰端点、不共线。"""
    h1 = abs(p[1] - q[1]) < 0.01
    h2 = abs(a[1] - b[1]) < 0.01
    if h1 == h2:
        return False
    if not _seg2_hit(p, q, a, b, eps=eps):
        return False
    if h1:
        ix, iy = a[0], p[1]
        xlo, xhi = sorted((p[0], q[0]))
        ylo, yhi = sorted((a[1], b[1]))
    else:
        ix, iy = p[0], a[1]
        xlo, xhi = sorted((a[0], b[0]))
        ylo, yhi = sorted((p[1], q[1]))
    return xlo + eps < ix < xhi - eps and ylo + eps < iy < yhi - eps


def _wire_conflict(p, q, w, net):
    """新线段 (p,q) 与已有导线线段 w 是否冲突。同网允许只在共同端点相触/共线首尾相接，不允许重叠或穿越。"""
    w1, w2 = w[0], w[1]
    wnet = w[2] if len(w) > 2 else None
    if wnet is None or net is None or wnet != net:
        return _seg2_hit(p, q, w1, w2)
    h1 = abs(p[1] - q[1]) < 0.01
    h2 = abs(w1[1] - w2[1]) < 0.01
    if h1 and h2:
        if abs(p[1] - w1[1]) > 0.5:
            return False
        a = sorted((p[0], q[0])); b = sorted((w1[0], w2[0]))
        return min(a[1], b[1]) - max(a[0], b[0]) > 0.5
    if (not h1) and (not h2):
        if abs(p[0] - w1[0]) > 0.5:
            return False
        a = sorted((p[1], q[1])); b = sorted((w1[1], w2[1]))
        return min(a[1], b[1]) - max(a[0], b[0]) > 0.5
    if h1:
        ix, iy = w1[0], p[1]
        a = sorted((p[0], q[0])); b = sorted((w1[1], w2[1]))
        if not (a[0] - 0.5 <= ix <= a[1] + 0.5 and b[0] - 0.5 <= iy <= b[1] + 0.5):
            return False
    else:
        ix, iy = p[0], w1[1]
        a = sorted((p[1], q[1])); b = sorted((w1[0], w2[0]))
        if not (a[0] - 0.5 <= iy <= a[1] + 0.5 and b[0] - 0.5 <= ix <= b[1] + 0.5):
            return False
    at_new_end = (abs(ix - p[0]) < 0.5 and abs(iy - p[1]) < 0.5) or (abs(ix - q[0]) < 0.5 and abs(iy - q[1]) < 0.5)
    at_old_end = (abs(ix - w1[0]) < 0.5 and abs(iy - w1[1]) < 0.5) or (abs(ix - w2[0]) < 0.5 and abs(iy - w2[1]) < 0.5)
    return not (at_new_end and at_old_end)


def _rects_overlap(a, b, margin=0.0):
    return (a[0] - margin < b[2] and b[0] - margin < a[2]
            and a[1] - margin < b[3] and b[1] - margin < a[3])


def _expand_rect(b):
    m = b[4] if len(b) > 4 else CLEAR
    return (b[0] - m, b[1] - m, b[2] + m, b[3] + m)


def _autobox_of(p0, p1, tw):
    """预测 EDA 在导线首段中点放的自动网标包围盒（水平段向右排，竖直段在左侧竖排）。
    实测 EDA 实际文字盒比估算宽约 0.6~0.9，这里加 1.0 余量避免导线贴字。"""
    mx, my = (p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0
    if abs(p0[1] - p1[1]) < 0.01:
        return (mx, my, mx + tw + 1.0, my + _LABEL_H)
    return (mx - _LABEL_H, my, mx, my + tw + 1.0)


def _route_two(pa, pb, obstacles, bounds, wires=None, pins=None, net=None):
    """正交走线：两端引脚先沿朝外方向各走一段足够长的引出线（让首段自动网标整个落在引出段上、
    拐点在线标之外），再用 Hanan 坐标网格 + Dijkstra 绕过障碍。"""
    import heapq
    da, db = DIRS.get(pa.get("side")), DIRS.get(pb.get("side"))
    if not da or not db:
        return None
    ax, ay, bx, by = pa["x"], pa["y"], pb["x"], pb["y"]
    tw = _text_w(net) if net else 0.0
    # EDA 把自动网标放在导线最后一段的中点：水平段向右排、竖直段向上排。
    # 终点引出段要让网标落在引脚外侧的空位里（左侧/下侧引脚网标朝器件方向排，必须够长）；
    # 起点不产生网标，只留一小段朝外引出。
    stub_a = 8.0
    need_long = pb.get("side") in ("left", "bottom")
    stub_b = (max(10.0, 2.0 * tw + 16.0) if need_long else 8.0) if tw else 8.0
    a1 = (ax + da[0] * stub_a, ay + da[1] * stub_a)
    b1 = (bx + db[0] * stub_b, by + db[1] * stub_b)
    own_labels = []
    if tw:
        own_labels.append(_autobox_of(b1, (bx, by), tw))

    def attempt():
        rects = [_expand_rect(b) for b in obstacles]
        if pins:
            rects += [(px - 4, py - 4, px + 4, py + 4) for px, py in pins]
        rects += own_labels
        lo_x, lo_y, hi_x, hi_y = bounds
        for p in (a1, b1):
            if not (lo_x <= p[0] <= hi_x and lo_y <= p[1] <= hi_y):
                return None
        if any(_seg_hits_bbox((ax, ay), a1, r, margin=0) for r in rects):
            return None
        if any(_seg_hits_bbox((bx, by), b1, r, margin=0) for r in rects):
            return None
        if wires:
            for w in wires:
                if _wire_conflict((ax, ay), a1, w, net) or _wire_conflict((bx, by), b1, w, net):
                    return None
        xs = {a1[0], b1[0], lo_x, hi_x}
        ys = {a1[1], b1[1], lo_y, hi_y}
        for r in rects:
            xs.add(r[0]); xs.add(r[2]); ys.add(r[1]); ys.add(r[3])
        for w in (wires or []):
            xs.add(w[0][0]); xs.add(w[1][0]); ys.add(w[0][1]); ys.add(w[1][1])
        xs = sorted(x for x in xs if lo_x - 0.01 <= x <= hi_x + 0.01)
        ys = sorted(y for y in ys if lo_y - 0.01 <= y <= hi_y + 0.01)

        def _dedupe(vals, eps=0.05):
            out = []
            for v in vals:
                if not out or abs(v - out[-1]) > eps:
                    out.append(v)
            return out
        xs = _dedupe(xs)
        ys = _dedupe(ys)
        # 引出段端点必须精确落在网格坐标里
        for v in (a1[0], b1[0]):
            if not any(abs(x - v) <= 1e-9 for x in xs):
                k = min(range(len(xs)), key=lambda i: abs(xs[i] - v))
                if abs(xs[k] - v) <= 0.05:
                    xs[k] = v
                else:
                    xs.append(v)
            xs.sort()
        for v in (a1[1], b1[1]):
            if not any(abs(y - v) <= 1e-9 for y in ys):
                k = min(range(len(ys)), key=lambda i: abs(ys[i] - v))
                if abs(ys[k] - v) <= 0.05:
                    ys[k] = v
                else:
                    ys.append(v)
            ys.sort()
        xi0, yi0 = xs.index(a1[0]), ys.index(a1[1])
        xi1, yi1 = xs.index(b1[0]), ys.index(b1[1])
        nx, ny = len(xs), len(ys)

        def free(p, q):
            if abs(p[0] - q[0]) < 0.01 and abs(p[1] - q[1]) < 0.01:
                return False
            if any(_seg_hits_bbox(p, q, r, margin=0) for r in rects):
                return False
            if wires and any(_wire_conflict(p, q, w, net) for w in wires):
                return False
            return True

        dist = {}
        prev = {}
        heap = []
        st0 = (xi0, yi0, 1 if da[0] != 0 else 2)
        dist[st0] = 0.0
        prev[st0] = None
        heapq.heappush(heap, (0.0, st0))
        goal = None
        while heap:
            d, st = heapq.heappop(heap)
            if d > dist.get(st, 1e18) + 1e-9:
                continue
            ix, iy, dr = st
            if ix == xi1 and iy == yi1:
                goal = st
                break
            p = (xs[ix], ys[iy])
            for dix, diy, ndir in ((1, 0, 1), (-1, 0, 1), (0, 1, 2), (0, -1, 2)):
                jx, jy = ix + dix, iy + diy
                if not (0 <= jx < nx and 0 <= jy < ny):
                    continue
                q = (xs[jx], ys[jy])
                if not free(p, q):
                    continue
                step = abs(q[0] - p[0]) + abs(q[1] - p[1])
                nd = d + step + (0.0 if dr == ndir else 5.0)
                nst = (jx, jy, ndir)
                if nd + 1e-9 < dist.get(nst, 1e18):
                    dist[nst] = nd
                    prev[nst] = st
                    heapq.heappush(heap, (nd, nst))
        if goal is None:
            return None
        chain = []
        st = goal
        while st is not None:
            chain.append((xs[st[0]], ys[st[1]]))
            st = prev[st]
        chain.reverse()
        pts = [(ax, ay), a1] + chain + [b1, (bx, by)]
        clean = [pts[0]]
        for pt in pts[1:]:
            if abs(pt[0] - clean[-1][0]) > 0.01 or abs(pt[1] - clean[-1][1]) > 0.01:
                clean.append(pt)
        out = [clean[0]]
        for i in range(1, len(clean) - 1):
            p, q, r = out[-1], clean[i], clean[i + 1]
            if (abs(p[0] - q[0]) < 0.01 and abs(q[0] - r[0]) < 0.01) or (abs(p[1] - q[1]) < 0.01 and abs(q[1] - r[1]) < 0.01):
                continue
            out.append(q)
        out.append(clean[-1])
        return out

    res = attempt()
    if res is None and stub_b > 8.0:
        # 长引出段被障碍挡住时退回短引出段（网标避让由调用方校验）
        a1 = (ax + da[0] * 8.0, ay + da[1] * 8.0)
        b1 = (bx + db[0] * 8.0, by + db[1] * 8.0)
        own_labels[:] = [_autobox_of(b1, (bx, by), tw)] if tw else []
        res = attempt()
    return res


LIST_JS = """
var info = null;
for (var wi = 0; wi < 25; wi++) { info = await eda.dmt_Project.getCurrentProjectInfo(); if (info && info.uuid) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("w" + Math.random(), 1000, r); }); }
var schs = [], pages = [];
for (var si = 0; si < 25; si++) { schs = await eda.dmt_Schematic.getAllSchematicsInfo() || []; pages = await eda.dmt_Schematic.getAllSchematicPagesInfo() || []; if (schs.length && pages.length) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("s" + Math.random(), 1000, r); }); }
if (!pages.length) throw new Error("NO_PAGE");
const pageObj = (pages.find(function (p) { return p.name === __PAGE__; }) || pages[0]);
const identity = { projectId: info.uuid, schematicName: schs[0].name, pageName: pageObj.name };
await eda.dmt_EditorControl.openDocument(pageObj.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pageObj.uuid, 30000);
const out = { comps: {} };
for (const ref of __REFS__) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: ref });
  if (!g.ok) { out.comps[ref] = { err: g.error && g.error.code }; continue; }
  const pid = g.value.primitiveId;
  const bb = await eda.sch_Primitive.getPrimitivesBBox([pid]);
  var pins = [];
  try { const geo = await eda.sch_SourcePin.getGeometry({ ...identity, primitiveId: pid }); for (const p of ((geo && geo.ok && geo.value) || [])) pins.push({ n: String(p.pinNumber), x: p.x, y: p.y, side: p.side }); } catch (e) {}
  var attrs = [];
  try {
    const arr = await eda.sch_PrimitiveAttribute.getAll(pid) || [];
    const vals = {};
    for (const a of arr) { try { const k = a.getState_Key(); if (k) vals[k] = a.getState_Value(); } catch (e) {} }
    for (const a of arr) {
      let key = null, val = null, vis = null, ax = null, ay = null, rot = 0;
      try { key = a.getState_Key(); } catch (e) {}
      if (key !== "Designator" && key !== "Name") continue;
      try { val = a.getState_Value(); vis = a.getState_ValueVisible(); } catch (e) {}
      if (vis === false) continue;
      let text = String(val == null ? "" : val);
      if (text.indexOf("={") === 0 && text.charAt(text.length - 1) === "}") {
        const kn = text.slice(2, -1);
        text = String(vals[kn] == null ? "" : vals[kn]);
      }
      if (!text) continue;
      try { ax = a.getState_X(); ay = a.getState_Y(); rot = a.getState_Rotation() || 0; } catch (e) {}
      if (ax == null || ay == null) continue;
      attrs.push({ text: text, dx: Math.round((ax - g.value.x) * 10) / 10, dy: Math.round((ay - g.value.y) * 10) / 10, rot: rot });
    }
  } catch (e) {}
  out.comps[ref] = { pid: pid, x: g.value.x, y: g.value.y, bb: bb, pins: pins, attrs: attrs };
}
return out;
"""

APPLY_JS = """
var info = null;
for (var wi = 0; wi < 25; wi++) { info = await eda.dmt_Project.getCurrentProjectInfo(); if (info && info.uuid) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("w" + Math.random(), 1000, r); }); }
var schs = [], pages = [];
for (var si = 0; si < 25; si++) { schs = await eda.dmt_Schematic.getAllSchematicsInfo() || []; pages = await eda.dmt_Schematic.getAllSchematicPagesInfo() || []; if (schs.length && pages.length) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("s" + Math.random(), 1000, r); }); }
const pageObj = (pages.find(function (p) { return p.name === __PAGE__; }) || pages[0]);
const identity = { projectId: info.uuid, schematicName: schs[0].name, pageName: pageObj.name };
await eda.dmt_EditorControl.openDocument(pageObj.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pageObj.uuid, 30000);
const out = { cleaned: { labels: 0, wires: 0, texts: 0, rects: 0 }, moved: 0, failed: [], rects: 0, texts: 0, wires: 0, wireFailed: [] };
try { const els = await eda.sch_Document.getElementsInRegion({ ...identity, region: { minX: -100000, minY: -100000, maxX: 100000, maxY: 100000 }, types: ["NetLabel"] }); for (const e of ((els && els.value) || [])) { const r = await eda.sch_SourcePrimitiveAttribute.removeNetLabel({ ...identity, primitiveId: e.primitiveId }); if (r.ok) out.cleaned.labels++; } } catch (e) {}
try { for (const id of (await eda.sch_PrimitiveWire.getAllPrimitiveId() || [])) { let ok = false; try { const r = await eda.sch_SourcePrimitiveWire.remove({ ...identity, primitiveId: id }); ok = !!(r && r.ok); } catch (e) {} if (!ok) { try { await eda.sch_PrimitiveWire.delete(id); ok = true; } catch (e) {} } if (ok) out.cleaned.wires++; } } catch (e) {}
try { for (const id of (await eda.sch_PrimitiveText.getAllPrimitiveId() || [])) { let ok = false; try { const r = await eda.sch_SourcePrimitiveText.remove({ ...identity, primitiveId: id }); ok = !!(r && r.ok); } catch (e) {} if (!ok) { try { await eda.sch_PrimitiveText.delete(id); ok = true; } catch (e) {} } if (ok) out.cleaned.texts++; } } catch (e) {}
try { for (const id of (await eda.sch_PrimitiveRectangle.getAllPrimitiveId() || [])) { let ok = false; try { const r = await eda.sch_SourcePrimitiveRectangle.remove({ ...identity, primitiveId: id }); ok = !!(r && r.ok); } catch (e) {} if (!ok) { try { await eda.sch_PrimitiveRectangle.delete(id); ok = true; } catch (e) {} } if (ok) out.cleaned.rects++; } } catch (e) {}
for (const m of __MOVES__) { const r = await eda.sch_SourcePrimitiveComponent.update({ ...identity, primitiveId: m.pid, x: m.x, y: m.y }); if (r.ok) out.moved++; else out.failed.push({ ref: m.ref, err: r.error && r.error.code }); }
for (const b of __BOXES__) { try { const rr = await eda.sch_SourcePrimitiveRectangle.add({ ...identity, x: b.left, y: b.bottom, width: b.w, height: b.h }); if (rr && rr.ok) out.rects++; } catch (e) {} }
for (const t of __TEXTS__) { try { const r = await eda.sch_SourcePrimitiveText.add({ ...identity, text: t.text, x: t.x, y: t.y }); if (r.ok) out.texts++; } catch (e) {} }
return out;
"""

WIRE_JS = """
var info = null;
for (var wi = 0; wi < 25; wi++) { info = await eda.dmt_Project.getCurrentProjectInfo(); if (info && info.uuid) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("w" + Math.random(), 1000, r); }); }
var schs = [], pages = [];
for (var si = 0; si < 25; si++) { schs = await eda.dmt_Schematic.getAllSchematicsInfo() || []; pages = await eda.dmt_Schematic.getAllSchematicPagesInfo() || []; if (schs.length && pages.length) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("s" + Math.random(), 1000, r); }); }
const pageObj = (pages.find(function (p) { return p.name === __PAGE__; }) || pages[0]);
await eda.dmt_EditorControl.openDocument(pageObj.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pageObj.uuid, 30000);
const out = { created: 0, failed: [] };
for (const e of __EDGES__) {
  try {
    const obj = await eda.sch_PrimitiveWire.create([e[0], e[1], e[2], e[3]]);
    if (obj) out.created++; else out.failed.push({ gid: e[4], err: "CREATE_NULL" });
  } catch (err) {
    out.failed.push({ gid: e[4], err: String((err && err.message) || err).slice(0, 80) });
  }
}
return out;
"""

LABEL_JS = """
var info = null;
for (var wi = 0; wi < 25; wi++) { info = await eda.dmt_Project.getCurrentProjectInfo(); if (info && info.uuid) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("w" + Math.random(), 1000, r); }); }
var schs = [], pages = [];
for (var si = 0; si < 25; si++) { schs = await eda.dmt_Schematic.getAllSchematicsInfo() || []; pages = await eda.dmt_Schematic.getAllSchematicPagesInfo() || []; if (schs.length && pages.length) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("s" + Math.random(), 1000, r); }); }
const pageObj = (pages.find(function (p) { return p.name === __PAGE__; }) || pages[0]);
const identity = { projectId: info.uuid, schematicName: schs[0].name, pageName: pageObj.name };
await eda.dmt_EditorControl.openDocument(pageObj.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pageObj.uuid, 30000);
const out = { ok: 0, failed: [] };
for (const l of __LABELS__) {
  try {
    const lr = await eda.sch_SourcePrimitiveAttribute.addNetLabel({ ...identity, net: l.net, x: l.x, y: l.y, rotation: l.rot });
    if (lr && lr.ok) out.ok++; else out.failed.push({ tid: l.tid, err: (lr && lr.error && lr.error.code) || "LABEL_FAIL" });
  } catch (err) {
    out.failed.push({ tid: l.tid, err: String((err && err.message) || err).slice(0, 80) });
  }
}
return out;
"""

AUTO_SPLIT_JS = """
const FROM = __FROM__;
const WANT = __NAME__;
const MOVES = __MOVES__;
const TBDATA = __TB_DATA__;
const USED = __USED__;
const sleep = function (ms) { return new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("as" + Math.random(), ms, r); }); };
const out = { ok: false, moved: [], failed: [], fields: {} };
let pages = [];
for (let i = 0; i < 30; i++) { pages = await eda.dmt_Schematic.getAllSchematicPagesInfo() || []; if (pages.length) break; await sleep(300); }
const schs = await eda.dmt_Schematic.getAllSchematicsInfo() || [];
const info = await eda.dmt_Project.getCurrentProjectInfo();
const schUuid = schs[0].uuid;
const pFrom = pages.find(function (p) { return p.name === FROM; });
if (!pFrom) { out.err = "FROM_NOT_FOUND"; return out; }
let name = WANT, k = 2;
while (pages.some(function (p) { return p.name === name; })) { name = WANT + "-" + k; k++; }
let puid = null, pname = null;
// 优先复用 place 新建工程阶段预建的空备用页（本地重开工程时 createSchematicPage 可能返回空）。
// 必须排除本次已使用的页名并确认备用页里没有器件，避免改名失败后把多组器件塞进同一页。
const isUsed = function (n) { return USED.indexOf(String(n || "")) >= 0 || String(n || "") === FROM; };
const spareCands = pages.filter(function (p) {
  return /^SPARE_[0-9]+$/i.test(String(p.name || "")) && !isUsed(p.name);
}).sort(function (a, b) { return String(a.name).localeCompare(String(b.name)); });
for (const cand of spareCands) {
  let parts = -1;
  try {
    await eda.dmt_EditorControl.openDocument(cand.uuid);
    await eda.dmt_EditorControl.waitForDocumentReady(cand.uuid, 15000);
    await sleep(200);
    parts = ((await eda.sch_PrimitiveComponent.getAllPrimitiveId("part")) || []).length;
  } catch (e) { parts = -1; }
  if (parts === 0) {
    puid = cand.uuid; pname = cand.name; out.reusedSpare = cand.name; break;
  }
  out.skippedSpares = (out.skippedSpares || []).concat([{ name: cand.name, parts: parts }]);
}
if (!puid) {
  puid = await eda.dmt_Schematic.createSchematicPage(schUuid);
  if (!puid) { out.err = "CREATE_FAIL: createSchematicPage 返回空（当前 EDA 会话/本地重开工程可能不允许 API 建页；可在客户端手动新建图页后重试，或检查版本/权限）"; return out; }
  for (let i = 0; i < 25; i++) {
    await sleep(300);
    for (const p of (await eda.dmt_Schematic.getAllSchematicPagesInfo() || [])) { if (p.uuid === puid) pname = p.name; }
    if (pname) break;
  }
  if (!pname) { out.uuid = puid; out.err = "NO_PAGE_NAME"; return out; }
}
if (pname !== name) {
  try { await eda.dmt_Schematic.modifySchematicPageName(puid, name); } catch (e) { out.renameErr = String((e && e.message) || e).slice(0, 80); }
  await sleep(800);
}
let after = null;
for (let i = 0; i < 10; i++) {
  for (const p of (await eda.dmt_Schematic.getAllSchematicPagesInfo() || [])) { if (p.uuid === puid) after = p.name; }
  if (after === name) break;
  await sleep(300);
}
out.uuid = puid;
out.name = after || pname;
out.renamed = (after === name);
out.wantName = name;
const identityFrom = { projectId: info.uuid, schematicName: schs[0].name, pageName: pFrom.name };
const identityTo = { projectId: info.uuid, schematicName: schs[0].name, pageName: out.name };
try { await eda.dmt_EditorControl.openDocument(puid); await eda.dmt_EditorControl.waitForDocumentReady(puid, 15000); await sleep(300); } catch (e) {}
for (let i = 0; i < MOVES.length; i++) {
  const m = MOVES[i];
  try {
    const g = await eda.sch_SourcePrimitiveComponent.get({ ...identityFrom, designator: m.ref });
    if (!g.ok) { out.failed.push({ ref: m.ref, err: "GET " + (g.error && g.error.code) }); continue; }
    const rm = await eda.sch_SourcePrimitiveComponent.remove({ ...identityFrom, primitiveId: g.value.primitiveId });
    if (!(rm && rm.ok)) { out.failed.push({ ref: m.ref, err: "REMOVE" }); continue; }
    await sleep(50);
    const props = m.value ? { Value: m.value } : {};
    const res = await eda.sch_SourcePrimitiveComponent.add({ ...identityTo, libraryUuid: m.libraryUuid || undefined, name: m.device, x: 220 + (i % 4) * 260, y: 680 - Math.floor(i / 4) * 170, designator: m.ref, properties: props });
    if (res && res.ok) out.moved.push(m.ref); else out.failed.push({ ref: m.ref, err: "ADD " + JSON.stringify((res && res.error) || res).slice(0, 80) });
  } catch (e) { out.failed.push({ ref: m.ref, err: String(e && e.message || e).slice(0, 80) }); }
  await sleep(50);
}
await sleep(300);
if (TBDATA && Object.keys(TBDATA).length) {
  try { await eda.dmt_Schematic.modifySchematicPageTitleBlock(true, TBDATA); await sleep(700); } catch (e) { out.tbErr = String(e && e.message || e).slice(0, 80); }
}
try { await eda.sch_Document.save(); await sleep(300); } catch (e) {}
try {
  const pi = await eda.dmt_Schematic.getSchematicPageInfo(puid);
  const tb = (pi && pi.titleBlockData) || {};
  for (const f of ["Company", "Drawed", "Reviewed", "Part Number", "Version", "@Project Name", "@Schematic Name", "@Page Name", "@Page Count", "@Page No", "@Create Date", "@Update Date", "Size"]) out.fields[f] = tb[f] ? tb[f].value : null;
} catch (e) { out.fieldsErr = String(e && e.message || e).slice(0, 80); }
out.ok = out.failed.length === 0 && out.moved.length === MOVES.length;
return out;
"""


def _tb_data(cfg):
    spec = [("company", "Company", False), ("drawn", "Drawed", False), ("reviewed", "Reviewed", False),
            ("partNumber", "Part Number", True), ("version", "Version", False)]
    data = {}
    for key, field, show_value in spec:
        val = (cfg or {}).get(key)
        if val is not None and str(val).strip() != "":
            data[field] = {"value": str(val), "showTitle": False, "showValue": show_value}
    return data


CHECK_JS = """
const out = {};
var info = null;
for (var wi = 0; wi < 25; wi++) { info = await eda.dmt_Project.getCurrentProjectInfo(); if (info && info.uuid) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("w" + Math.random(), 1000, r); }); }
var schs = [], pages = [];
for (var si = 0; si < 25; si++) { schs = await eda.dmt_Schematic.getAllSchematicsInfo() || []; pages = await eda.dmt_Schematic.getAllSchematicPagesInfo() || []; if (schs.length && pages.length) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("s" + Math.random(), 1000, r); }); }
const pageObj = (pages.find(function (p) { return p.name === __PAGE__; }) || pages[0]);
const identity = { projectId: info.uuid, schematicName: schs[0].name, pageName: pageObj.name };
await eda.dmt_EditorControl.openDocument(pageObj.uuid); await eda.dmt_EditorControl.waitForDocumentReady(pageObj.uuid, 30000);
const comps = [], boxes = [];
for (const ref of __REFS__) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: ref });
  if (!g.ok) continue;
  const bb = await eda.sch_Primitive.getPrimitivesBBox([g.value.primitiveId]);
  comps.push({ ref: ref, minX: bb.minX, maxX: bb.maxX, minY: bb.minY, maxY: bb.maxY });
  boxes.push({ type: "Component", id: ref, minX: bb.minX, maxX: bb.maxX, minY: bb.minY, maxY: bb.maxY });
}
out.minX = Math.min.apply(null, comps.map(function (c) { return c.minX; }));
out.maxX = Math.max.apply(null, comps.map(function (c) { return c.maxX; }));
out.minY = Math.min.apply(null, comps.map(function (c) { return c.minY; }));
out.maxY = Math.max.apply(null, comps.map(function (c) { return c.maxY; }));
try { for (const id of await eda.sch_PrimitiveRectangle.getAllPrimitiveId() || []) { try { const bb = await eda.sch_Primitive.getPrimitivesBBox([id]); if (bb) boxes.push({ type: "Rectangle", id: id, minX: bb.minX, maxX: bb.maxX, minY: bb.minY, maxY: bb.maxY }); } catch (e) {} } } catch (e) { out.rectErr = String((e && e.message) || e).slice(0, 60); }
try { for (const id of await eda.sch_PrimitiveText.getAllPrimitiveId() || []) { try { const bb = await eda.sch_Primitive.getPrimitivesBBox([id]); if (bb) boxes.push({ type: "Text", id: id, minX: bb.minX, maxX: bb.maxX, minY: bb.minY, maxY: bb.maxY }); } catch (e) {} } } catch (e) { out.textErr = String((e && e.message) || e).slice(0, 60); }
try { for (const id of await eda.sch_PrimitiveWire.getAllPrimitiveId() || []) { try { const bb = await eda.sch_Primitive.getPrimitivesBBox([id]); if (bb) boxes.push({ type: "Wire", id: id, minX: bb.minX, maxX: bb.maxX, minY: bb.minY, maxY: bb.maxY }); } catch (e) {} } } catch (e) { out.wireErr = String((e && e.message) || e).slice(0, 60); }
const hitBoxes = boxes.filter(function (b) { return b.minY < __TB_LINE__ && b.maxX > __TB_X0__; });
out.tbHits = hitBoxes.length;
out.tbDetail = {};
for (const b of hitBoxes) out.tbDetail[b.type] = (out.tbDetail[b.type] || 0) + 1;
out.tbSamples = hitBoxes.slice(0, 8).map(function (b) { return { type: b.type, id: b.id, minX: +Number(b.minX).toFixed(1), maxX: +Number(b.maxX).toFixed(1), minY: +Number(b.minY).toFixed(1), maxY: +Number(b.maxY).toFixed(1) }; });
try {
  out.allMinX = Math.min.apply(null, boxes.map(function (b) { return b.minX; }));
  out.allMaxX = Math.max.apply(null, boxes.map(function (b) { return b.maxX; }));
  out.allMinY = Math.min.apply(null, boxes.map(function (b) { return b.minY; }));
  out.allMaxY = Math.max.apply(null, boxes.map(function (b) { return b.maxY; }));
} catch (e) {}
try { const r = await eda.sch_Document.checkComponentOverlaps(); out.overlaps = (r.overlaps || []).length; out.unchecked = (r.uncheckedComponents || []).length; } catch (e) { out.ovErr = String((e && e.message) || e).slice(0, 80); }
const pi = await eda.dmt_Schematic.getSchematicPageInfo(pageObj.uuid);
out.page = { Size: pi.titleBlockData.Size && pi.titleBlockData.Size.value, W: pi.titleBlockData.Width && pi.titleBlockData.Width.value, H: pi.titleBlockData.Height && pi.titleBlockData.Height.value };
return out;
"""

TITLEBLOCK_JS = """
const cfg = __CFG__;
const pages = __PAGES__;
const out = { pages: [] };
const FIELD_MAP = { company: ["Company", false], drawn: ["Drawed", false], reviewed: ["Reviewed", false], partNumber: ["Part Number", true], version: ["Version", false] };
const WANT = ["Company", "Drawed", "Reviewed", "Part Number", "Version", "@Project Name", "@Schematic Name", "@Page Name", "@Page Count", "@Page No", "@Create Date", "@Update Date", "Size"];
let all = [];
for (let wi = 0; wi < 40; wi++) {
  all = await eda.dmt_Schematic.getAllSchematicPagesInfo() || [];
  if (all.length && all.some(function (x) { return pages.indexOf(x.name) >= 0; })) break;
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("tw" + wi, 500, r); });
}
for (const name of pages) {
  const p = all.find(function (x) { return x.name === name; }) || all.find(function (x) { return x.uuid === name; });
  if (!p) { out.pages.push({ page: name, ok: false, err: "PAGE_NOT_FOUND" }); continue; }
  try { await eda.dmt_EditorControl.openDocument(p.uuid); await eda.dmt_EditorControl.waitForDocumentReady(p.uuid, 30000); } catch (e) {}
  const data = {};
  for (const k of Object.keys(FIELD_MAP)) {
    const v = cfg[k];
    const spec = FIELD_MAP[k];
    if (v !== undefined && v !== null && String(v).trim() !== "") data[spec[0]] = { value: String(v), showTitle: false, showValue: spec[1] };
  }
  let changed = false, err = null;
  if (Object.keys(data).length) {
    try { changed = await eda.dmt_Schematic.modifySchematicPageTitleBlock(true, data); }
    catch (e) { err = String((e && e.message) || e).slice(0, 120); }
  }
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("tb" + Math.random(), 400, r); });
  try { await eda.sch_Document.save(); } catch (e) {}
  const fields = {};
  try {
    const pi = await eda.dmt_Schematic.getSchematicPageInfo(p.uuid);
    const tb = (pi && pi.titleBlockData) || {};
    for (const f of WANT) fields[f] = tb[f] ? tb[f].value : null;
  } catch (e) { err = err || String((e && e.message) || e).slice(0, 120); }
  out.pages.push({ page: name, uuid: p.uuid, changed: changed, err: err, fields: fields });
}
try { await eda.sch_Document.save(); } catch (e) {}
return out;
"""


def _page_display(case: Path) -> dict[str, str]:
    path = case / "schematic.json"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return {str(x["page"]): str(x.get("name") or x["page"]) for x in (data.get("pages") or []) if isinstance(x, dict) and x.get("page")}
        except Exception:
            return {}
    return {}



def _straight_pairs(pins_ok):
    """找出“同一直线、朝向相对”的成对引脚（可直连），按间距从小到大排。pins_ok 元素需含 x/y/side。"""
    out = []
    for i in range(len(pins_ok)):
        pa = pins_ok[i]
        for j in range(i + 1, len(pins_ok)):
            pb = pins_ok[j]
            sa, sb = pa["side"], pb["side"]
            if sa == "right" and sb == "left" and abs(pa["y"] - pb["y"]) < 0.01 and pa["x"] < pb["x"]:
                out.append((i, j, pb["x"] - pa["x"]))
            elif sa == "left" and sb == "right" and abs(pa["y"] - pb["y"]) < 0.01 and pb["x"] < pa["x"]:
                out.append((i, j, pa["x"] - pb["x"]))
            elif sa == "top" and sb == "bottom" and abs(pa["x"] - pb["x"]) < 0.01 and pa["y"] < pb["y"]:
                out.append((i, j, pb["y"] - pa["y"]))
            elif sa == "bottom" and sb == "top" and abs(pa["x"] - pb["x"]) < 0.01 and pb["y"] < pa["y"]:
                out.append((i, j, pa["y"] - pb["y"]))
    out.sort(key=lambda t: (t[2], t[0], t[1]))
    return out


TREE_STUB = 8.0
TREE_CLUSTER_DIST = 130.0
ROUTE_COMP_CLEAR = 1.5
ROUTE_ATTR_CLEAR = 0.8
ROUTE_LABEL_CLEAR = 1.5
ROUTE_WIRE_CLEAR = 0.8
TREE_BEND_COST = 6.0


def _inflate_rect(b, m):
    return (b[0] - m, b[1] - m, b[2] + m, b[3] + m)


def _cluster_pin_keys(keys, pin_new, dist):
    keys = list(keys)
    parent = list(range(len(keys)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    for i in range(len(keys)):
        pi = pin_new[keys[i]]
        for j in range(i + 1, len(keys)):
            pj = pin_new[keys[j]]
            if abs(pi["x"] - pj["x"]) + abs(pi["y"] - pj["y"]) <= dist:
                union(i, j)
    groups = {}
    for i, k in enumerate(keys):
        groups.setdefault(find(i), []).append(k)
    out = list(groups.values())
    out.sort(key=lambda g: (-len(g), g[0]))
    return out


def _split_cluster(keys, pin_new):
    if len(keys) <= 2:
        return [keys]
    best = None
    for i in range(len(keys)):
        pi = pin_new[keys[i]]
        for j in range(i + 1, len(keys)):
            pj = pin_new[keys[j]]
            d = abs(pi["x"] - pj["x"]) + abs(pi["y"] - pj["y"])
            if best is None or d > best[0]:
                best = (d, keys[i], keys[j])
    if best is None:
        return [keys]
    pa, pb = pin_new[best[1]], pin_new[best[2]]
    g1, g2 = [], []
    for k in keys:
        p = pin_new[k]
        da = abs(p["x"] - pa["x"]) + abs(p["y"] - pa["y"])
        db = abs(p["x"] - pb["x"]) + abs(p["y"] - pb["y"])
        (g1 if da <= db else g2).append(k)
    if not g1 or not g2:
        return [keys]
    return [g1, g2]


def _route_tree_once(terms, comp_rects, other_rects, wire_segs, bounds, net_name, pin_points, long_key=None, long_len=None, wire_space=3.0):
    """在模块内把同网引脚用一棵正交树连起来；wire_space 为平行导线最小间距（0.03~0.05in）。"""
    import bisect
    import heapq

    lo_x, lo_y, hi_x, hi_y = bounds
    tw = _text_w(net_name)
    # 只保留与本模块相交的已有导线，避免整页其它模块的导线端点把 Hanan 网格撑大
    l_ws = []
    for seg in wire_segs:
        sx0, sx1 = sorted((seg[0][0], seg[1][0]))
        sy0, sy1 = sorted((seg[0][1], seg[1][1]))
        if sx1 < lo_x - 1.0 or sx0 > hi_x + 1.0 or sy1 < lo_y - 1.0 or sy0 > hi_y + 1.0:
            continue
        l_ws.append(seg)

    def p2(x, y):
        return (round(float(x), 2), round(float(y), 2))

    # 1) 每个引脚先沿朝外方向走一段引出线
    infos = []
    prot_long = None
    prot_s = None
    cur_stub = None
    route_goal_pts = set()

    def _point_on_seg(pt, a, b):
        if abs(a[0] - b[0]) < 0.01:
            if abs(pt[0] - a[0]) > 0.05:
                return False
            lo, hi = sorted((a[1], b[1]))
            return lo - 0.05 <= pt[1] <= hi + 0.05
        if abs(a[1] - b[1]) < 0.01:
            if abs(pt[1] - a[1]) > 0.05:
                return False
            lo, hi = sorted((a[0], b[0]))
            return lo - 0.05 <= pt[0] <= hi + 0.05
        return False

    def _parallel_close(p, q, a, b, space, touch_blocks=True):
        h1 = abs(p[1] - q[1]) < 0.01
        h2 = abs(a[1] - b[1]) < 0.01
        if h1 != h2:
            return False
        if h1:
            dist = abs(p[1] - a[1])
            lo = max(min(p[0], q[0]), min(a[0], b[0]))
            hi = min(max(p[0], q[0]), max(a[0], b[0]))
        else:
            dist = abs(p[0] - a[0])
            lo = max(min(p[1], q[1]), min(a[1], b[1]))
            hi = min(max(p[1], q[1]), max(a[1], b[1]))
        overlap = hi - lo
        if dist < 0.05:
            if overlap > 0.05:
                return True
            return touch_blocks and overlap > -0.05
        return dist < space and overlap > 0.05

    for t in terms:
        d = DIRS.get(t["side"])
        if not d:
            return None
        p = p2(t["x"], t["y"])
        stub = TREE_STUB
        if long_key is not None and t["key"] == long_key:
            stub = max(TREE_STUB, float(long_len) if long_len is not None else 2.0 * tw + 10.0)
        s = p2(t["x"] + d[0] * stub, t["y"] + d[1] * stub)
        if stub > TREE_STUB:
            prot_long = (p, s)
            prot_s = s
        if not (lo_x - 0.01 <= s[0] <= hi_x + 0.01 and lo_y - 0.01 <= s[1] <= hi_y + 0.01):
            return None
        for ref, box in comp_rects.items():
            if ref == t["ref"]:
                continue
            if _seg_hits_bbox(p, s, box, 0.0):
                return None
        for box in other_rects:
            if _seg_hits_bbox(p, s, box, 0.0):
                return None
        for seg in l_ws:
            h1 = abs(p[1] - s[1]) < 0.01
            h2 = abs(seg[0][1] - seg[1][1]) < 0.01
            if h1 == h2:
                if _parallel_close(p, s, seg[0], seg[1], wire_space):
                    return None
                continue
            if not _seg2_hit(p, s, seg[0], seg[1], eps=0.05):
                continue
            if len(seg) > 2 and seg[2] != net_name and _clean_crossing(p, s, seg[0], seg[1], eps=ROUTE_WIRE_CLEAR):
                continue
            return None
        for kk, ox, oy in pin_points.get(t["ref"], []):
            if kk == t["key"]:
                continue
            if _seg_hits_bbox(p, s, (ox - 2.0, oy - 2.0, ox + 2.0, oy + 2.0), 0.0):
                return None
        infos.append(dict(t, p=p, s=s))

    obstacles = list(comp_rects.values()) + list(other_rects)

    # 2) Hanan 网格坐标
    xs = {round(lo_x, 2), round(hi_x, 2)}
    ys = {round(lo_y, 2), round(hi_y, 2)}
    for inf in infos:
        for pt in (inf["s"], inf["p"]):
            if lo_x - 0.01 <= pt[0] <= hi_x + 0.01:
                xs.add(pt[0])
            if lo_y - 0.01 <= pt[1] <= hi_y + 0.01:
                ys.add(pt[1])
    for r in obstacles:
        for v in (r[0], r[2]):
            if lo_x - 0.01 <= v <= hi_x + 0.01:
                xs.add(round(v, 2))
        for v in (r[1], r[3]):
            if lo_y - 0.01 <= v <= hi_y + 0.01:
                ys.add(round(v, 2))
    for seg in l_ws:
        for pt in (seg[0], seg[1]):
            if lo_x - 0.01 <= pt[0] <= hi_x + 0.01:
                xs.add(round(pt[0], 2))
            if lo_y - 0.01 <= pt[1] <= hi_y + 0.01:
                ys.add(round(pt[1], 2))
        # 为平行走线预留 0.03/0.05in 车道
        if abs(seg[0][0] - seg[1][0]) < 0.01:
            for off in (-5.0, -3.0, 3.0, 5.0):
                v = round(seg[0][0] + off, 2)
                if lo_x - 0.01 <= v <= hi_x + 0.01:
                    xs.add(v)
        elif abs(seg[0][1] - seg[1][1]) < 0.01:
            for off in (-5.0, -3.0, 3.0, 5.0):
                v = round(seg[0][1] + off, 2)
                if lo_y - 0.01 <= v <= hi_y + 0.01:
                    ys.add(v)

    def norm(vals, extras):
        vals = sorted(float(v) for v in vals)
        out = []
        for v in vals:
            if not out or abs(v - out[-1]) > 0.06:
                out.append(v)
        for e in extras:
            e = float(e)
            idx = min(range(len(out)), key=lambda i: abs(out[i] - e))
            if abs(out[idx] - e) <= 0.06:
                out[idx] = e
            else:
                out.append(e)
                out.sort()
        return out

    xs = norm(xs, [inf["s"][0] for inf in infos])
    ys = norm(ys, [inf["s"][1] for inf in infos])
    nx, ny = len(xs), len(ys)

    def idx_of(vals, v):
        i = bisect.bisect_left(vals, v - 1e-6)
        if i < len(vals) and abs(vals[i] - v) <= 0.02:
            return i
        i = min(range(len(vals)), key=lambda k: abs(vals[k] - v))
        return i if abs(vals[i] - v) <= 0.06 else None

    # 网格点上若压着别的网络导线（且在其内部），只能沿垂直于该导线的方向直穿过去
    wire_nodes = {}
    for seg in l_ws:
        if len(seg) > 2 and seg[2] == net_name:
            continue
        a, b = seg[0], seg[1]
        if abs(a[0] - b[0]) < 0.01:
            ix = idx_of(xs, a[0])
            if ix is None:
                continue
            ylo, yhi = sorted((a[1], b[1]))
            for iy, yv in enumerate(ys):
                if ylo + ROUTE_WIRE_CLEAR < yv < yhi - ROUTE_WIRE_CLEAR:
                    wire_nodes.setdefault((ix, iy), set()).add(1)
        elif abs(a[1] - b[1]) < 0.01:
            iy = idx_of(ys, a[1])
            if iy is None:
                continue
            xlo, xhi = sorted((a[0], b[0]))
            for ix, xv in enumerate(xs):
                if xlo + ROUTE_WIRE_CLEAR < xv < xhi - ROUTE_WIRE_CLEAR:
                    wire_nodes.setdefault((ix, iy), set()).add(2)

    def _touch_wire_interior(pt, seg):
        a, b = seg[0], seg[1]
        if abs(a[0] - b[0]) < 0.01:
            if abs(pt[0] - a[0]) > 0.05:
                return False
            lo, hi = sorted((a[1], b[1]))
            return lo + ROUTE_WIRE_CLEAR < pt[1] < hi - ROUTE_WIRE_CLEAR
        if abs(a[1] - b[1]) < 0.01:
            if abs(pt[1] - a[1]) > 0.05:
                return False
            lo, hi = sorted((a[0], b[0]))
            return lo + ROUTE_WIRE_CLEAR < pt[0] < hi - ROUTE_WIRE_CLEAR
        return False

    adj = {}
    edges = set()

    def add_node(n):
        if n not in adj:
            adj[n] = set()

    def edge_key(a, b):
        return (a, b) if a <= b else (b, a)

    def add_edge(a, b):
        a = p2(a[0], a[1])
        b = p2(b[0], b[1])
        if a == b:
            return
        add_node(a)
        add_node(b)
        adj[a].add(b)
        adj[b].add(a)
        edges.add(edge_key(a, b))

    def remove_edge(a, b):
        a = p2(a[0], a[1])
        b = p2(b[0], b[1])
        if a in adj:
            adj[a].discard(b)
        if b in adj:
            adj[b].discard(a)
        edges.discard(edge_key(a, b))
        if a in adj and not adj[a]:
            adj.pop(a, None)
        if b in adj and not adj[b]:
            adj.pop(b, None)

    def split_edge_at(T):
        T = p2(T[0], T[1])
        if T in adj:
            return
        for k in list(edges):
            a, b = k
            if abs(a[0] - b[0]) < 0.01 and abs(T[0] - a[0]) < 0.01 and min(a[1], b[1]) - 0.01 <= T[1] <= max(a[1], b[1]) + 0.01:
                remove_edge(a, b)
                add_edge(a, T)
                add_edge(T, b)
                return
            if abs(a[1] - b[1]) < 0.01 and abs(T[1] - a[1]) < 0.01 and min(a[0], b[0]) - 0.01 <= T[0] <= max(a[0], b[0]) + 0.01:
                remove_edge(a, b)
                add_edge(a, T)
                add_edge(T, b)
                return

    def tree_grid_points():
        pts = set()
        for a, b in edges:
            ia = (idx_of(xs, a[0]), idx_of(ys, a[1]))
            ib = (idx_of(xs, b[0]), idx_of(ys, b[1]))
            if ia[0] is not None and ia[1] is not None:
                pts.add(ia)
            if ib[0] is not None and ib[1] is not None:
                pts.add(ib)
            if ia[0] is not None and ia[1] is not None and ib[0] is not None and ib[1] is not None:
                if (a in term_nodes) or (b in term_nodes):
                    # 引脚引出段上不设中间分支点，避免在引脚旁 1~2mil 处打 T 结
                    continue
                if prot_long is not None and ((a == prot_long[0] and b == prot_long[1]) or (a == prot_long[1] and b == prot_long[0])):
                    continue
                if ia[0] == ib[0]:
                    for jy in range(min(ia[1], ib[1]), max(ia[1], ib[1]) + 1):
                        pts.add((ia[0], jy))
                elif ia[1] == ib[1]:
                    for jx in range(min(ia[0], ib[0]), max(ia[0], ib[0]) + 1):
                        pts.add((jx, ia[1]))
        return pts

    def seg_free(p, q):
        if abs(p[0] - q[0]) < 0.01 and abs(p[1] - q[1]) < 0.01:
            return False
        if not (lo_x - 0.01 <= min(p[0], q[0]) and max(p[0], q[0]) <= hi_x + 0.01
                and lo_y - 0.01 <= min(p[1], q[1]) and max(p[1], q[1]) <= hi_y + 0.01):
            return False
        for r in obstacles:
            if _seg_hits_bbox(p, q, r, -0.03):
                return False
        if cur_stub is not None:
            sp, ss = cur_stub
            if _parallel_close(p, q, sp, ss, wire_space, touch_blocks=False):
                return False
        for (ea, eb) in edges:
            if _parallel_close(p, q, ea, eb, wire_space):
                return False
            if _seg2_hit(p, q, ea, eb, eps=0.05):
                h1 = abs(p[1] - q[1]) < 0.01
                h2 = abs(ea[1] - eb[1]) < 0.01
                if h1 != h2:
                    pk = (round(p[0], 2), round(p[1], 2))
                    qk = (round(q[0], 2), round(q[1], 2))
                    if (pk in route_goal_pts and _point_on_seg(p, ea, eb)) or (qk in route_goal_pts and _point_on_seg(q, ea, eb)):
                        continue
                return False
        for seg in l_ws:
            h1 = abs(p[1] - q[1]) < 0.01
            h2 = abs(seg[0][1] - seg[1][1]) < 0.01
            if h1 == h2:
                if _parallel_close(p, q, seg[0], seg[1], wire_space):
                    return False
                continue
            if not _seg2_hit(p, q, seg[0], seg[1], eps=0.05):
                continue
            if len(seg) > 2 and seg[2] != net_name:
                if _clean_crossing(p, q, seg[0], seg[1], eps=ROUTE_WIRE_CLEAR):
                    continue
                if _touch_wire_interior(p, seg) or _touch_wire_interior(q, seg):
                    continue
            return False
        if prot_long is not None:
            pa, pb = prot_long
            if _seg2_hit(p, q, pa, pb, eps=ROUTE_WIRE_CLEAR):
                h_new = abs(p[1] - q[1]) < 0.01
                h_old = abs(pa[1] - pb[1]) < 0.01
                if h_new == h_old:
                    return False
                if h_new:
                    ix, iy = pa[0], p[1]
                else:
                    ix, iy = p[0], pa[1]
                at_s = abs(ix - prot_s[0]) < 0.01 and abs(iy - prot_s[1]) < 0.01
                at_new = (abs(ix - p[0]) < 0.01 and abs(iy - p[1]) < 0.01) or (abs(ix - q[0]) < 0.01 and abs(iy - q[1]) < 0.01)
                if not (at_s and at_new):
                    return False
        return True

    INF = 1e18

    def route_to_tree(start, goals):
        if not goals:
            return None
        si = (idx_of(xs, start[0]), idx_of(ys, start[1]))
        if si[0] is None or si[1] is None:
            return None
        route_goal_pts.clear()
        for gk in goals:
            route_goal_pts.add((round(xs[gk[0]], 2), round(ys[gk[1]], 2)))
        if si in goals and si not in wire_nodes:
            return [start]
        dist = {}
        prev = {}
        heap = []
        st0 = (si[0], si[1], 0)
        dist[st0] = 0.0
        prev[st0] = None
        heapq.heappush(heap, (0.0, st0))
        goal = None
        while heap:
            d, st = heapq.heappop(heap)
            if d > dist.get(st, INF) + 1e-9:
                continue
            ix, iy, dr = st
            if (ix, iy) in goals and (ix, iy) not in wire_nodes:
                goal = st
                break
            p = (xs[ix], ys[iy])
            if (ix, iy) in wire_nodes:
                allow = wire_nodes[(ix, iy)]
                pst = prev.get(st)
                if len(allow) != 1 or pst is None or dr not in allow:
                    continue
                moves = ((ix - pst[0], iy - pst[1], dr),)
            else:
                moves = ((1, 0, 1), (-1, 0, 1), (0, 1, 2), (0, -1, 2))
            for dix, diy, ndir in moves:
                jx, jy = ix + dix, iy + diy
                if not (0 <= jx < nx and 0 <= jy < ny):
                    continue
                if (jx, jy) in wire_nodes and ndir not in wire_nodes[(jx, jy)]:
                    continue
                q = (xs[jx], ys[jy])
                if not seg_free(p, q):
                    continue
                step = abs(q[0] - p[0]) + abs(q[1] - p[1])
                nd = d + step + (0.0 if dr == ndir or dr == 0 else TREE_BEND_COST)
                nst = (jx, jy, ndir)
                if nd + 1e-9 < dist.get(nst, INF):
                    dist[nst] = nd
                    prev[nst] = st
                    heapq.heappush(heap, (nd, nst))
        if goal is None:
            return None
        chain = []
        st = goal
        while st is not None:
            chain.append((xs[st[0]], ys[st[1]]))
            st = prev[st]
        chain.reverse()
        out = [chain[0]]
        for i in range(1, len(chain) - 1):
            a, b, c = out[-1], chain[i], chain[i + 1]
            if (abs(a[0] - b[0]) < 0.01 and abs(b[0] - c[0]) < 0.01) or (abs(a[1] - b[1]) < 0.01 and abs(b[1] - c[1]) < 0.01):
                continue
            out.append(b)
        out.append(chain[-1])
        return out

    term_nodes = {p2(inf["p"][0], inf["p"][1]) for inf in infos}
    t0 = infos[0]
    add_edge(t0["p"], t0["s"])
    remaining = list(infos[1:])
    while remaining:
        tg = tree_grid_points()
        if not tg:
            return None

        def nearest_dist(inf):
            sx, sy = inf["s"]
            return min(abs(xs[ix] - sx) + abs(ys[iy] - sy) for ix, iy in tg)

        remaining.sort(key=nearest_dist)
        inf = remaining.pop(0)
        cur_stub = (inf["p"], inf["s"])
        path = route_to_tree(inf["s"], tg)
        if path is None:
            return None
        add_edge(inf["p"], inf["s"])
        T = p2(path[-1][0], path[-1][1])
        split_edge_at(T)
        for a, b in zip(path, path[1:]):
            add_edge(a, b)

    changed = True
    while changed:
        changed = False
        for v in list(adj.keys()):
            if v in term_nodes:
                continue
            ns = list(adj[v])
            if len(ns) == 1:
                remove_edge(v, ns[0])
                changed = True
                break
            if len(ns) == 2:
                a, b = ns
                if (abs(a[0] - v[0]) < 0.01 and abs(v[0] - b[0]) < 0.01) or (abs(a[1] - v[1]) < 0.01 and abs(v[1] - b[1]) < 0.01):
                    remove_edge(v, a)
                    remove_edge(v, b)
                    add_edge(a, b)
                    changed = True
                    break
    # 合同长度 < 0.3 的超短边（EDA 坐标容差 0.25，太短的段 create 会失败）
    for _tiny_round in range(200):
        found = None
        for a, b in list(edges):
            if abs(a[0] - b[0]) + abs(a[1] - b[1]) < 0.3:
                found = (a, b)
                break
        if found is None:
            break
        a, b = found

        def _chain_at(start, axis, val):
            seen = {start}
            stack = [start]
            while stack:
                v = stack.pop()
                for nb in adj.get(v, ()):
                    same_axis = (abs(nb[0] - val) < 0.01 if axis == "x" else abs(nb[1] - val) < 0.01)
                    if same_axis and nb not in seen:
                        seen.add(nb)
                        stack.append(nb)
            return seen

        horiz = abs(a[1] - b[1]) < 0.01
        axis = "x" if horiz else "y"
        if horiz:
            va, vb = a[0], b[0]
        else:
            va, vb = a[1], b[1]
        ta = any(v in term_nodes for v in _chain_at(a, axis, va))
        tb = any(v in term_nodes for v in _chain_at(b, axis, vb))
        if ta and not tb:
            target_val, move_val, move_start = va, vb, b
        elif tb and not ta:
            target_val, move_val, move_start = vb, va, a
        elif not ta and not tb:
            target_val, move_val, move_start = va, vb, b
        else:
            break
        chain = _chain_at(move_start, axis, move_val)
        mapping = {v: ((target_val, v[1]) if axis == "x" else (v[0], target_val)) for v in chain}
        new_edges = set()
        for (p0, q0) in list(edges):
            p1 = mapping.get(p0, p0)
            q1 = mapping.get(q0, q0)
            if abs(p1[0] - q1[0]) < 0.01 and abs(p1[1] - q1[1]) < 0.01:
                continue
            new_edges.add(edge_key(p1, q1))
        edges.clear()
        adj.clear()
        for (p0, q0) in sorted(new_edges):
            add_edge(p0, q0)

    if not edges:
        return None

    best = None
    for (a, b) in sorted(edges):
        lb = _autobox_of(a, b, tw)
        if not (bounds[0] - 0.5 <= lb[0] and lb[2] <= bounds[2] + 0.5
                and bounds[1] - 0.5 <= lb[1] and lb[3] <= bounds[3] + 0.5):
            continue
        ok = True
        for r in obstacles:
            if _rects_overlap(lb, r, 0.0):
                ok = False
                break
        if not ok:
            continue
        for seg in l_ws:
            if _seg_hits_bbox(seg[0], seg[1], lb, 0.5):
                ok = False
                break
        if not ok:
            continue
        host_key = edge_key(a, b)
        for (ea, eb) in edges:
            if edge_key(ea, eb) == host_key:
                continue
            if _seg_hits_bbox(ea, eb, lb, 0.0):
                ok = False
                break
        if not ok:
            continue
        horiz = abs(a[1] - b[1]) < 0.01
        ln = round(abs(a[0] - b[0]) + abs(a[1] - b[1]), 2)
        mx, my = round((a[0] + b[0]) / 2.0, 2), round((a[1] + b[1]) / 2.0, 2)
        score = (0 if horiz else 1, -ln, a, b)
        if best is None or score < best[0]:
            best = (score, {"x": mx, "y": my, "rot": 0 if horiz else 90}, lb)
    if best is None:
        # 走线本身已连通，只是找不到放网标的空位；交给调用方尝试加长引出段
        return {"edges": [(a, b) for (a, b) in sorted(edges)], "label_anchor": None, "label": None}
    return {"edges": [(a, b) for (a, b) in sorted(edges)], "label_anchor": best[1], "label": best[2]}

def _route_tree(terms, comp_rects, other_rects, wire_segs, bounds, net_name, pin_points):
    """平行导线间距优先 0.05in，空间不够退到 0.03in；网标无空位时用长引出段托住网标。"""
    tw = _text_w(net_name)
    order = {"right": 0, "top": 1, "left": 2, "bottom": 3}
    cand = sorted(terms, key=lambda t: order.get(t.get("side"), 9))
    for wire_space in (5.0, 3.0):
        res = _route_tree_once(terms, comp_rects, other_rects, wire_segs, bounds, net_name,
                               pin_points, wire_space=wire_space)
        if res is not None and res.get("label_anchor") is not None:
            return res
        if res is not None:
            for t in cand[:8]:
                for extra in (3.4, 5.0, 8.0, 12.0, 20.0):
                    res = _route_tree_once(terms, comp_rects, other_rects, wire_segs, bounds, net_name,
                                           pin_points, long_key=t["key"], long_len=2.0 * tw + extra,
                                           wire_space=wire_space)
                    if res is not None and res.get("label_anchor") is not None:
                        return res
    return None


def _note_text_w(text):
    total = 0.0
    for ch in str(text):
        total += 10.0 if ord(ch) > 0x2E80 else _GLYPH_W.get(ch, 5.5)
    return max(12.0, total + 6.0)


def _free_rect(occ, bw, bh, step_x=6.0, step_y=4.0):
    """从图纸左下角开始扫描一块不碰任何占位矩形的空白区（y 向上）。"""
    y = MARGIN + 4.0
    while y + bh <= H - MARGIN + 0.1:
        x = MARGIN + 4.0
        while x + bw <= W - MARGIN + 0.1:
            box = (x, y, x + bw, y + bh)
            if not any(_rects_overlap(box, r, 6.0) for r in occ):
                return (x, y)
            x += step_x
        y += step_y
    return None


def _text_occ(t):
    w = _note_text_w(t.get("text", ""))
    x, y = float(t.get("x", 0)), float(t.get("y", 0))
    return (x - 2.0, y - 4.0, x + w + 2.0, y + 10.0)


def _safe_page_name(name, fallback):
    base = re.sub(r"[\\/:*?\"<>|\s]+", "_", str(name or ""))[:20]
    return base or fallback


def _persist_split_state(case, raw_sch: dict, ref_page: dict) -> None:
    """自动拆页每成功一页立即落盘案例配置，避免项目已迁页但配置仍是旧页的半状态。"""
    try:
        (Path(case) / "schematic.json").write_text(
            json.dumps(raw_sch, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except Exception:
        pass
    try:
        (Path(case) / "pages.json").write_text(
            json.dumps(ref_page, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except Exception:
        pass


def _legend_texts(blocks, extra_occ=None):
    """在图纸空白处放一段说明：同名网标相连（可跨页），不同名各自独立。"""
    lines = [
        "注：同名网标在电气上相连（可跨页）；不同名网标彼此独立。",
        "短且顺信号流向的同模块连接用导线；电源/地、长线、跨区与多分支用同名网标。",
    ]
    bw = 285.0
    bh = 38.0
    occ = [(b["x"], H - b["y"] - b["h"], b["x"] + b["w"], H - b["y"]) for b in blocks]
    occ.append((TB_X0, MARGIN, W - MARGIN, MARGIN + TB_RESERVE))
    occ.extend(extra_occ or [])
    pos = _free_rect(occ, bw, bh)
    if pos is None:
        return []
    x0, y0 = pos
    return [{"text": lines[0], "x": round(x0 + 4, 1), "y": round(y0 + bh - 10, 1)},
            {"text": lines[1], "x": round(x0 + 4, 1), "y": round(y0 + bh - 26, 1)}]


def _note_ok(box, occ, margin=3.0):
    if box[0] < MARGIN or box[2] > W - MARGIN or box[1] < MARGIN or box[3] > H - MARGIN:
        return False
    if _rects_overlap(box, (TB_X0, MARGIN, W - MARGIN, MARGIN + TB_RESERVE), 4.0):
        return False
    return not any(_rects_overlap(box, r, margin) for r in occ)


def _place_notes(note_items, new_bbox, base_occ):
    """特殊器件/注意事项标注：优先贴近目标器件，放不下则退到页面空白区；避让所有占位。"""
    occ = list(base_occ)
    placed, info, unplaced = [], [], []
    for note in note_items:
        text = str(note.get("text") or "").strip()
        if not text:
            continue
        ref = str(note.get("ref") or "").strip()
        shown = text if (not ref or text.startswith(ref)) else ref + "：" + text
        tw, th = _note_text_w(shown), 10.0
        cands = []
        if ref and ref in new_bbox:
            x0, y0, x1, y1 = new_bbox[ref]
            for delta in (10.0, 16.0, 24.0, 34.0, 46.0, 60.0):
                cands += [(x0, y0 - th - delta), (x0, y1 + delta),
                          (x1 + 8.0, (y0 + y1) / 2.0 - th / 2.0),
                          (x0 - tw - 8.0, (y0 + y1) / 2.0 - th / 2.0)]
        pos = None
        for x, y in cands:
            box = (x, y - 2.0, x + tw + 2.0, y + th + 2.0)
            if _note_ok(box, occ, 3.0):
                pos = (x, y)
                break
        if pos is None:
            free = _free_rect(occ, tw + 4.0, th + 4.0)
            if free is not None:
                pos = (free[0] + 2.0, free[1] + 2.0)
        if pos is None:
            unplaced.append({"ref": ref or None, "text": text, "err": "NO_SPACE"})
            continue
        x, y = pos
        box = (x, y - 2.0, x + tw + 2.0, y + th + 2.0)
        occ.append(box)
        placed.append({"text": shown, "x": round(x, 1), "y": round(y, 1)})
        info.append({"ref": ref or None, "text": text, "x": round(x, 1), "y": round(y, 1)})
    return placed, info, unplaced


def _net_voltage(name):
    m = re.search(r"(\d+)V(\d+)?", str(name).upper())
    if not m:
        return None
    whole = float(m.group(1))
    frac = m.group(2)
    return whole + (float("0." + frac) if frac else 0.0)


def _power_tree_lines(ir, cfg=None):
    """电源树：可用 schematic.json 的 powerTree 显式文本覆盖，否则自动从跨两个 power 网络的器件推断。"""
    power = [n for n in ir.nets if getattr(n, "kind", None) == "power"]
    ground = [n.name for n in ir.nets if getattr(n, "kind", None) == "ground"]
    lines = []
    explicit = None
    if isinstance(cfg, dict):
        explicit = cfg.get("powerTree")
    elif isinstance(cfg, list):
        explicit = cfg
    if isinstance(explicit, list) and explicit:
        lines.extend(str(x) for x in explicit if str(x).strip())
        if ground:
            lines.append("地网络：" + " / ".join(ground) + ("（单地）" if len(ground) == 1 else "（多地需汇接）"))
        return lines
    if power:
        part_of = {str(c.ref): str(getattr(c, "part", "") or "") for c in getattr(ir, "components", [])}
        ref_nets = {}
        for n in power:
            for ep in n.endpoints:
                ref_nets.setdefault(ep.ref, set()).add(n.name)
        conv, used = [], set()
        for ref, nets in ref_nets.items():
            if len(nets) >= 2:
                ordered = [n.name for n in power if n.name in nets]
                ordered.sort(key=lambda nm: (_net_voltage(nm) is None, _net_voltage(nm) or 0.0))
                part = part_of.get(str(ref), "")
                label = f"{ref}({part})" if part and part.upper() not in ("RES_0805", "CAP_0805") else ref
                conv.append("电源树：" + ordered[0] + " → " + label + " → " + " / ".join(ordered[1:]))
                used.update(ordered)
        if conv:
            lines.extend(conv)
        else:
            lines.append("电源网络：" + " / ".join(n.name for n in power))
        # 负载：每个电源网络上的非阻容器件（限 8 个，避免文字过长）
        loads = []
        for n in power:
            refs = []
            for ep in n.endpoints:
                ref = str(ep.ref)
                if ref[:1] in ("R", "C") or ref in refs:
                    continue
                refs.append(ref)
            if refs:
                shown = "/".join(refs[:8]) + ("…" if len(refs) > 8 else "")
                loads.append(f"{n.name} → {shown}")
        if loads:
            lines.append("负载：" + "；".join(loads))
        others = [n.name for n in power if n.name not in used] if conv else []
        if others:
            lines.append("其它电源：" + " / ".join(others))
    if ground:
        lines.append("地网络：" + " / ".join(ground) + ("（单地）" if len(ground) == 1 else "（多地需汇接）"))
    return lines


def _block_diagram_lines(ir, modules, pages_order, power_cfg=None):
    lines = ["系统框图 / 电源树"]
    for pg in pages_order:
        mods = sorted([m for m in modules if m.get("page") == pg],
                      key=lambda m: (float(m.get("flow", 0) or 0), int(m.get("order", 0) or 0)))
        if mods:
            lines.append(pg + "：" + " → ".join(str(m.get("name") or "") for m in mods))
    lines.extend(_power_tree_lines(ir, power_cfg))
    return lines


def _place_block_diagram(lines, occ):
    if not lines:
        return None
    width = min(max(_note_text_w(l) for l in lines) + 24.0, 480.0)
    height = 16.0 * len(lines) + 12.0
    free = _free_rect(occ, width, height)
    if free is None:
        return None
    x0, y0 = free
    rect = (round(x0, 1), round(y0, 1), round(x0 + width, 1), round(y0 + height, 1))
    texts = []
    for i, line in enumerate(lines):
        texts.append({"text": line, "x": round(x0 + 10.0, 1),
                      "y": round(y0 + height - 14.0 - 14.0 * i, 1)})
    return {"rect": rect, "texts": texts, "lines": lines}


def _wire_bends(edges):
    """简单路径的拐弯数；有分支或成环返回 999（不允许直接直连）。"""
    if not edges:
        return 0
    adj = {}
    for a, b in edges:
        p, q = (round(float(a[0]), 2), round(float(a[1]), 2)), (round(float(b[0]), 2), round(float(b[1]), 2))
        adj.setdefault(p, []).append(q)
        adj.setdefault(q, []).append(p)
    ends = [n for n, ns in adj.items() if len(ns) == 1]
    if len(ends) != 2:
        return 999
    prev, cur = None, ends[0]
    dirs = []
    seen = set()
    for _ in range(len(edges) + 2):
        nxts = [n for n in adj.get(cur, []) if n != prev]
        if not nxts:
            break
        nxt = nxts[0]
        dx, dy = nxt[0] - cur[0], nxt[1] - cur[1]
        d = (1 if dx > 0 else -1 if dx < 0 else 0, 1 if dy > 0 else -1 if dy < 0 else 0)
        if not dirs or dirs[-1] != d:
            dirs.append(d)
        prev, cur = cur, nxt
        if cur in seen:
            break
        seen.add(cur)
    return max(0, len(dirs) - 1)


def _pin_direction_ok(pa, pb):
    """两个引脚是否相向（顺信号流，避免同侧引脚的回头/绕 U 形线）。"""
    dx, dy = float(pb["x"]) - float(pa["x"]), float(pb["y"]) - float(pa["y"])
    if abs(dx) >= abs(dy):
        if dx >= 0:
            return pa.get("side") == "right" and pb.get("side") == "left"
        return pa.get("side") == "left" and pb.get("side") == "right"
    if dy >= 0:
        return pa.get("side") == "top" and pb.get("side") == "bottom"
    return pa.get("side") == "bottom" and pb.get("side") == "top"


def plan_wires(ir, plan, boxes_ref, pin_new, new_bbox, label_boxes, guards, H, attr_boxes=None, wiring_cfg=None):
    """同模块信号只对满足规范的短连接用直导线；其余（电源/地、长线、多分支、跨区）全部用网标。
    返回 (wires, wired_nets, wired_pins, wire_segs, auto_labels, failed)。"""
    import os
    if os.environ.get("WB_NO_DIRECT_WIRES") == "1":
        return [], [], set(), [], [], []
    wires, wired_nets, wire_segs, auto_labels, failed = [], [], [], [], []
    task_nets = set()
    wired_pins = set()
    keep_labels = dict(label_boxes)
    attr_boxes = attr_boxes or {}
    cfg = wiring_cfg or {}
    label_only = {str(x) for x in (cfg.get("labelOnlyNets") or [])}
    direct_nets = {str(x) for x in (cfg.get("directNets") or [])}
    max_len = float(cfg.get("maxLengthMil", 150.0))
    max_bends = int(cfg.get("maxBends", 2))
    min_abs = float(cfg.get("minAbsoluteMil", 80.0))
    factor = float(cfg.get("minLengthFactor", 1.6))
    allow_multi = bool(cfg.get("allowMultipinLocal", False))

    modules = {}
    for ref, mod in boxes_ref.items():
        modules.setdefault(mod, []).append(ref)
    pins_by_ref = {}
    for (ref, pin), pv in pin_new.items():
        pins_by_ref.setdefault(ref, []).append((pin, pv))
    ref_pin_count = {ref: len(pins_by_ref.get(ref, [])) for ref in boxes_ref}
    keepout = {}
    for ref in boxes_ref:
        bb = new_bbox.get(ref)
        if not bb:
            continue
        xs = [bb[0], bb[2]]
        ys = [bb[1], bb[3]]
        for _pin, pv in pins_by_ref.get(ref, []):
            xs.append(pv["x"])
            ys.append(pv["y"])
        keepout[ref] = (min(xs), min(ys), max(xs), max(ys))

    for blk in plan["blocks"]:
        mod = blk["name"]
        refs = modules.get(mod, [])
        if not refs:
            continue
        # 纯排母/接插件引出模块不画直连线，统一用网标（排母之间保持可读）
        if all(str(r).startswith("J") for r in refs):
            continue
        refset = set(refs)
        bounds = (blk["x"] + 2.0, H - blk["y"] - blk["h"] + 2.0,
                  blk["x"] + blk["w"] - 2.0, H - blk["y"] - TITLE_H + 2.0)
        pin_points = {}
        for ref in refs:
            pin_points[ref] = [((ref, pin), pv["x"], pv["y"]) for pin, pv in pins_by_ref.get(ref, [])]

        tasks = []
        for net in ir.nets:
            if net.kind != "signal":
                # 电源/地/非连接一律不直连：每个引脚保留自己的同名网标/符号
                continue
            if net.name in label_only:
                continue
            eps = list(dict.fromkeys((ep.ref, str(ep.pin)) for ep in net.endpoints
                                     if ep.ref in refset and (ep.ref, str(ep.pin)) in pin_new))
            if len(eps) < 2:
                continue
            all_in = all(e.ref in refset for e in net.endpoints)
            forced = net.name in direct_nets
            if not forced:
                if not all_in:
                    continue
                if len(net.endpoints) > 2 and not (allow_multi and len(net.endpoints) <= 3):
                    continue
            tasks.append((0 if forced else 1, len(eps), net.name, eps, net.kind))
        tasks.sort(key=lambda t: (t[0], t[1], t[2]))

        def try_keys(keys, netname):
            keys = [k for k in keys if k in keep_labels]
            if len(keys) < 2:
                return False
            comp_rects = {ref: _inflate_rect(keepout[ref], ROUTE_COMP_CLEAR) for ref in refs if ref in keepout}
            other_rects = []
            for ref in refs:
                for ab in (attr_boxes.get(ref) or []):
                    other_rects.append(_inflate_rect(ab, ROUTE_ATTR_CLEAR))
            for k, box in keep_labels.items():
                if boxes_ref.get(k[0]) != mod or k in keys:
                    continue
                other_rects.append(_inflate_rect(box, ROUTE_LABEL_CLEAR))
            for g in guards:
                if g[1] not in refset:
                    continue
                k1, k2 = (g[1], g[2]), (g[1], g[3])
                if k1 not in keep_labels or k2 not in keep_labels:
                    continue
                if k1 in keys or k2 in keys:
                    continue
                other_rects.append(_inflate_rect(g[0], 0.3))
            for ab in auto_labels:
                other_rects.append(_inflate_rect(ab, 0.5))
            # 过滤离模块太远的障碍，避免网格点无谓变大
            near = (bounds[0] - 40.0, bounds[1] - 40.0, bounds[2] + 40.0, bounds[3] + 40.0)
            other_rects = [r for r in other_rects if _rects_overlap(r, near, 0.0)]
            terms = [{"key": k, "ref": k[0], "pin": k[1],
                      "x": pin_new[k]["x"], "y": pin_new[k]["y"], "side": pin_new[k]["side"]} for k in keys]
            res = _route_tree(terms, comp_rects, other_rects, wire_segs, bounds, netname, pin_points)
            if res is None:
                return False
            if res.get("label_anchor") is None:
                return False
            edges = res["edges"]
            wlen = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in edges)
            wbends = _wire_bends(edges)
            forced = netname in direct_nets
            if len(keys) == 2:
                pa, pb = pin_new[keys[0]], pin_new[keys[1]]
                manh = abs(pa["x"] - pb["x"]) + abs(pa["y"] - pb["y"])
                limit = min(max_len, max(min_abs, factor * manh))
                if not forced and (wlen > limit + 0.5 or wbends > max_bends or not _pin_direction_ok(pa, pb)):
                    # 超长/绕路/方向不顺：放弃直连，保留两端网标
                    return False
            if wbends > max_bends or (wlen > max_len + 0.5 and not forced):
                return False
            wires.append({"net": netname, "edges": edges, "label": res["label_anchor"],
                          "lengthMil": round(wlen, 1), "bends": wbends})
            for a, b in res["edges"]:
                wire_segs.append((a, b, netname))
            auto_labels.append(res["label"])
            if netname not in wired_nets:
                wired_nets.append(netname)
            for k in keys:
                wired_pins.add(k)
                keep_labels.pop(k, None)
            return True

        def attempt(keys, netname, depth=0):
            if len(keys) < 2:
                return False
            if try_keys(keys, netname):
                return True
            if len(keys) > 2 and depth < 4:
                parts = _split_cluster(keys, pin_new)
                if len(parts) == 2 and parts[0] and parts[1] and len(parts[0]) < len(keys) and len(parts[1]) < len(keys):
                    ok1 = attempt(parts[0], netname, depth + 1)
                    ok2 = attempt(parts[1], netname, depth + 1)
                    return ok1 or ok2
            return False

        for _prio, _npin, netname, eps, kind in tasks:
            keys_all = [k for k in eps if k in keep_labels]
            if len(keys_all) < 2:
                continue
            # 满足规则的尝试直连；超长/绕路/失败则保留各引脚网标（不算错误）
            if attempt(keys_all, netname):
                task_nets.add(netname)

    failed = [n for n in sorted(task_nets) if n not in wired_nets]
    return wires, wired_nets, wired_pins, wire_segs, auto_labels, failed

def run(case_dir: str | Path, session: str) -> dict:
    case = Path(case_dir).resolve()
    ir = IR.load(case / "ir.json")
    modules = load_modules(case, ir)
    raw_sch: dict = {}
    sch_path = case / "schematic.json"
    if sch_path.exists():
        try:
            raw_sch = json.loads(sch_path.read_text(encoding="utf-8"))
        except Exception:
            raw_sch = {}
    disp = _page_display(case)
    first = next(iter(disp.values()), "P1")
    for i, m in enumerate(modules):
        raw = m.get("page") or ""
        m["page"] = disp.get(raw, raw) if raw else first
        m.setdefault("flow", float(i + 1))
        m.setdefault("function", "")
        m.setdefault("domain", "")
    order = []
    for pgraw in (raw_sch.get("pages") or []):
        if isinstance(pgraw, dict) and pgraw.get("page"):
            pgn = disp.get(str(pgraw["page"]), str(pgraw.get("name") or pgraw["page"]))
            if pgn not in order:
                order.append(pgn)
    for m in modules:
        if m["page"] not in order:
            order.append(m["page"])
    near_map = raw_sch.get("near") or {}
    title_cfg = raw_sch.get("titleBlock") or {}
    # 标题栏在排版前写入（此时会话状态干净；排版只清理框/文字/导线，不碰标题栏）
    tb_pages = []
    if title_cfg:
        tb_raw = run_invoke(session, TITLEBLOCK_JS.replace("__CFG__", json.dumps(title_cfg, ensure_ascii=False)).replace("__PAGES__", json.dumps(order, ensure_ascii=False)), timeout_ms=90_000) or {}
        tb_pages = tb_raw.get("pages") or []
    ref_page = {}
    pj = case / "pages.json"
    if pj.exists():
        try:
            ref_page = json.loads(pj.read_text(encoding="utf-8"))
        except Exception:
            ref_page = {}
    if not ref_page:
        for m in modules:
            for r in m["refs"]:
                ref_page[r] = m["page"]
    # 自动拆页：单页模块用连接驱动排布器放不下时，按 flow 连续边界拆到新图页并迁移器件
    prefetched_comps = {}
    auto_splits = []
    if os.environ.get("WB_NO_AUTO_PAGINATE") != "1":
        devices_by_ref = {}
        dev_path = case / "devices.json"
        if dev_path.exists():
            try:
                dev_raw = json.loads(dev_path.read_text(encoding="utf-8"))
                dev_list = dev_raw.get("devices") if isinstance(dev_raw, dict) else dev_raw
                for item in dev_list or []:
                    if isinstance(item, dict) and item.get("ref"):
                        devices_by_ref[str(item["ref"])] = item
            except Exception:
                devices_by_ref = {}
        comp_by_ref = {c.ref: c for c in ir.components}
        idx = 0
        while idx < len(order):
            pg = order[idx]
            mods_pg = sorted([m for m in modules if m["page"] == pg],
                             key=lambda m: (float(m.get("flow", 0) or 0), int(m.get("order", 0) or 0)))
            if len(mods_pg) <= 1:
                idx += 1
                continue
            pref_pg = [c.ref for c in ir.components if ref_page.get(c.ref, pg) == pg]
            if not pref_pg:
                pref_pg = [r for m in mods_pg for r in m["refs"]]
            listed_pg = run_invoke(session, LIST_JS.replace("__PAGE__", json.dumps(pg)).replace("__REFS__", json.dumps(pref_pg)), timeout_ms=300_000) or {}
            comps_pg = listed_pg.get("comps") or {}
            if any(not comps_pg.get(r) or "pid" not in comps_pg[r] for r in pref_pg):
                idx += 1
                continue
            prefetched_comps[pg] = comps_pg
            try:
                seeds_pg = exp_mod.suggest_caps(mods_pg) if os.environ.get("WB_NO_EXPERIENCE") != "1" else {}
            except Exception:
                seeds_pg = {}
            plan_cache = {}

            def _plan_group(ms):
                key = tuple(m["name"] for m in ms)
                if key not in plan_cache:
                    candidate = _plan_page_connections(ms, comps_pg, ir, pref_pg, near_map=near_map, cap_seeds=seeds_pg)
                    if candidate is not None and not _plan_fits_sheet(candidate):
                        candidate = None
                    plan_cache[key] = candidate
                return plan_cache[key]

            if _plan_group(mods_pg) is not None:
                idx += 1
                continue
            groups = split_module_groups(mods_pg, _plan_group)
            if not groups or len(groups) < 2:
                idx += 1
                continue
            base_pos = None
            if isinstance(raw_sch.get("pages"), list):
                for pi, pgent in enumerate(raw_sch["pages"]):
                    if isinstance(pgent, dict) and disp.get(str(pgent.get("page") or ""), str(pgent.get("name") or pgent.get("page") or "")) == pg:
                        base_pos = pi
                        break
            tb_data = _tb_data(title_cfg)
            new_names = []
            for gi, grp in enumerate(groups[1:], start=1):
                grp_refs = [r for m in grp for r in m["refs"]]
                missing_dev = [r for r in grp_refs if r not in devices_by_ref or not devices_by_ref[r].get("device")]
                if missing_dev:
                    raise ValueError("自动拆页缺少 devices.json 映射：" + "、".join(missing_dev[:5]))
                base = _safe_page_name(grp[0].get("name"), pg + "-" + str(gi + 1))
                moves_payload = []
                for ref in grp_refs:
                    d = devices_by_ref[ref]
                    moves_payload.append({"ref": ref, "device": d.get("device"), "libraryUuid": d.get("libraryUuid"),
                                          "value": comp_by_ref[ref].value if ref in comp_by_ref else None})
                used_names = list(order) + list(new_names)
                js = (AUTO_SPLIT_JS.replace("__FROM__", json.dumps(pg, ensure_ascii=False))
                      .replace("__NAME__", json.dumps(base, ensure_ascii=False))
                      .replace("__MOVES__", json.dumps(moves_payload, ensure_ascii=False))
                      .replace("__TB_DATA__", json.dumps(tb_data, ensure_ascii=False))
                      .replace("__USED__", json.dumps(used_names, ensure_ascii=False)))
                res = run_invoke(session, js, timeout_ms=300_000) or {}
                if not res.get("ok"):
                    raise ValueError(f"自动拆页失败：{res.get('err') or res.get('failed')}")
                new_pg = str(res.get("name") or "")
                if not new_pg or new_pg == pg:
                    raise ValueError("自动拆页未返回新页名")
                new_names.append(new_pg)
                tb_pages.append({"page": new_pg, "changed": True, "fields": res.get("fields") or {}})
                for m in grp:
                    if isinstance(raw_sch.get("modules"), list):
                        for rawm in raw_sch["modules"]:
                            if isinstance(rawm, dict) and str(rawm.get("name") or "") == str(m.get("name") or ""):
                                rawm["page"] = new_pg
                    m["page"] = new_pg
                for ref in grp_refs:
                    ref_page[ref] = new_pg
                if isinstance(raw_sch.get("pages"), list):
                    entry = {"page": new_pg, "name": new_pg, "note": "自动拆页"}
                    if base_pos is None:
                        raw_sch["pages"].append(entry)
                    else:
                        raw_sch["pages"].insert(base_pos + gi, entry)
                auto_splits.append({"from": pg, "newPage": new_pg, "modules": [m["name"] for m in grp],
                                    "refs": grp_refs, "reusedSpare": res.get("reusedSpare"),
                                    "renamed": res.get("renamed")})
                # 每成功拆出一页就立即落盘案例配置：即使后续页超时/失败，项目与案例配置仍保持一致，可重跑续做
                _persist_split_state(case, raw_sch, ref_page)
            order[idx + 1:idx + 1] = new_names
            idx += 1
    # P1 规则：信号域/接地/网标命名/版本管理
    domain_rep = check_domains(modules)
    grounding_rep = check_grounding(ir, raw_sch.get("groundTies") or [])
    net_name_rep = check_net_names(ir)
    try:
        spec_raw = json.loads((case / "spec.json").read_text(encoding="utf-8")) if (case / "spec.json").exists() else {}
    except Exception:
        spec_raw = {}
    rev_dir = case / "revisions"
    revisions = sorted(p.name for p in rev_dir.glob("REV-*.json")) if rev_dir.exists() else []
    version_rep = check_version(title_cfg, spec_raw.get("version"), revisions)
    notes_cfg = raw_sch.get("notes") or []
    notes_by_page = {}
    mods_by_name = {m["name"]: m for m in modules}
    for note in notes_cfg:
        if not isinstance(note, dict) or not str(note.get("text") or "").strip():
            continue
        if note.get("page"):
            rawpg = str(note["page"])
            pg_note = disp.get(rawpg, rawpg)
        elif note.get("ref"):
            pg_note = ref_page.get(str(note["ref"]), first)
        elif note.get("module"):
            pg_note = (mods_by_name.get(str(note["module"])) or {}).get("page") or first
        else:
            pg_note = first
        notes_by_page.setdefault(pg_note, []).append(note)
    if "blockDiagram" in raw_sch:
        diagram_enabled = bool(raw_sch.get("blockDiagram"))
        bd_cfg = raw_sch.get("blockDiagram")
        pref_page = disp.get(str(bd_cfg.get("page")), str(bd_cfg.get("page"))) if isinstance(bd_cfg, dict) and bd_cfg.get("page") else order[0]
    else:
        diagram_enabled = len(order) >= 3
        pref_page = order[0]
    diagram_lines = _block_diagram_lines(ir, modules, order, raw_sch.get("powerTree")) if diagram_enabled else []
    diagram_state = {"enabled": diagram_enabled, "placed": False, "page": None, "lines": diagram_lines, "preferredPage": pref_page, "prefDone": False}
    pages_out = []
    for pg in order:
        mods = sorted([m for m in modules if m["page"] == pg], key=lambda m: (float(m.get("flow", 0)), m.get("order", 0)))
        pref = [c.ref for c in ir.components if ref_page.get(c.ref, pg) == pg]
        if not pref:
            pref = [r for m in mods for r in m["refs"]]
        if pg in prefetched_comps:
            comps = prefetched_comps[pg]
        else:
            listed = run_invoke(session, LIST_JS.replace("__PAGE__", json.dumps(pg)).replace("__REFS__", json.dumps(pref)), timeout_ms=300_000) or {}
            comps = listed.get("comps") or {}
        missing = [r for r in pref if not comps.get(r) or "pid" not in comps[r]]
        if missing:
            raise ValueError(f"页 {pg} 这些位号读不到：" + "、".join(missing[:10]))
        sizes = {}
        for r in pref:
            bb = comps[r].get("bb") or {}
            sizes[r] = (max(float(bb.get("maxX", 0)) - float(bb.get("minX", 0)), 40.0), max(float(bb.get("maxY", 0)) - float(bb.get("minY", 0)), 30.0))
        net_of = {}
        net_eps = {}
        for net in ir.nets:
            if net.kind == "noconnect":
                continue
            eps = [(ep.ref, str(ep.pin)) for ep in net.endpoints]
            net_eps[net.name] = eps
            for ep in net.endpoints:
                net_of[(ep.ref, str(ep.pin))] = net.name
        centered_meta = {}
        for mod in mods:
            refs_m = [r for r in mod["refs"] if r in sizes]
            big = [r for r in refs_m if str(r)[0] not in ("R", "C")]
            small = [r for r in refs_m if str(r)[0] in ("R", "C")]
            links = {}
            for r in small:
                hits = []
                for p in (comps[r].get("pins") or []):
                    nname = net_of.get((r, str(p.get("n"))))
                    if not nname:
                        continue
                    for er, epn in net_eps.get(nname, []):
                        if er == r or str(er)[0] in ("R", "C") or er not in refs_m:
                            continue
                        bc = comps.get(er)
                        if not bc:
                            continue
                        bbb = bc.get("bb") or {}
                        for bp in (bc.get("pins") or []):
                            if str(bp.get("n")) == epn:
                                hits.append((er, float(bp["x"]) - float(bbb.get("minX", 0)), float(bbb.get("maxY", 0)) - float(bp["y"])))
                                break
                links[r] = hits
            centered_meta[mod["name"]] = {"big": big, "small": small, "links": links}
        labels_info = _label_blocks(comps, pref, ir, sizes)
        # 连接驱动排布器：按网络把相连引脚对齐，再打包进页；失败才退回旧排布
        try:
            cap_seeds = exp_mod.suggest_caps(mods) if os.environ.get("WB_NO_EXPERIENCE") != "1" else {}
        except Exception:
            cap_seeds = {}
        plan = _plan_page_connections(mods, comps, ir, pref, near_map=near_map, cap_seeds=cap_seeds)
        if plan is not None and not _plan_fits_sheet(plan):
            plan = None
        if plan is None:
            try:
                plan = plan_layout(mods, sizes, labels_info, centered_meta)
            except ValueError:
                plan = plan_layout(mods, sizes, labels_info)
            # 把网标占位也算进模块框：框内放不下就把内容右移并加宽模块框（只影响溢出的模块）
            mod_refs = {m["name"]: m["refs"] for m in mods}
            for b in plan["blocks"]:
                minx = maxx = None
                for ref in mod_refs.get(b["name"], []):
                    if ref not in b["pos"] or ref not in sizes:
                        continue
                    px = b["pos"][ref][0]
                    le, re = _ref_label_extents(labels_info, ref)
                    if minx is None or px - le < minx:
                        minx = px - le
                    if maxx is None or px + sizes[ref][0] + re > maxx:
                        maxx = px + sizes[ref][0] + re
                if minx is None:
                    continue
                shift = 2.0 - minx if minx < 2.0 else 0.0
                if shift > 0:
                    for ref in mod_refs.get(b["name"], []):
                        if ref in b["pos"]:
                            b["pos"][ref] = (b["pos"][ref][0] + shift, b["pos"][ref][1])
                    maxx += shift
                if maxx + 2.0 > b["w"]:
                    b["w"] = maxx + 2.0
            plan.setdefault("planner", "packing")
        moves, boxes, texts, boxes_ref = [], [], [], {}
        new_anchor, new_bbox = {}, {}
        for b in plan["blocks"]:
            top = round(H - b["y"], 1); left = round(b["x"], 1)
            boxes.append({"left": left, "bottom": round(H - b["y"] - b["h"], 1), "w": round(b["w"], 1), "h": round(b["h"], 1)})
            cap = b["name"] + ((" —— " + b["note"]) if b.get("note") else "")
            texts.append({"text": cap, "x": round(b["x"] + 10, 1), "y": round(top - 22, 1)})
            mod = next(m for m in mods if m["name"] == b["name"])
            for ref in mod["refs"]:
                if ref not in comps:
                    continue
                c = comps[ref]; bb = c.get("bb") or {}
                if "anchor" in b:
                    if ref not in b["anchor"]:
                        continue
                    nx, ny = b["anchor"][ref]
                else:
                    dx, dy = b["pos"][ref]; w, h = sizes[ref]
                    tx = b["x"] + dx + w / 2; ty = H - (b["y"] + dy + h / 2)
                    cx = (float(bb.get("minX", 0)) + float(bb.get("maxX", 0))) / 2
                    cy = (float(bb.get("minY", 0)) + float(bb.get("maxY", 0))) / 2
                    nx = round(tx - (cx - float(c["x"])), 1); ny = round(ty - (cy - float(c["y"])), 1)
                moves.append({"ref": ref, "pid": c["pid"], "x": nx, "y": ny})
                boxes_ref[ref] = b["name"]; new_anchor[ref] = (nx, ny)
                ddx, ddy = nx - float(c["x"]), ny - float(c["y"])
                new_bbox[ref] = (float(bb.get("minX", 0)) + ddx, float(bb.get("minY", 0)) + ddy, float(bb.get("maxX", 0)) + ddx, float(bb.get("maxY", 0)) + ddy)
        occ = [(b["left"], b["bottom"], b["left"] + b["w"], b["bottom"] + b["h"]) for b in boxes]
        occ.append((TB_X0, MARGIN, W - MARGIN, MARGIN + TB_RESERVE))
        legend = _legend_texts(plan["blocks"], extra_occ=occ)
        texts.extend(legend)
        for t in legend:
            occ.append(_text_occ(t))
        if diagram_enabled and not diagram_state["placed"]:
            allow = (pg == pref_page) or diagram_state["prefDone"] or (pref_page not in order)
            if allow:
                placed_d = _place_block_diagram(diagram_lines, occ)
                if placed_d is not None:
                    x0, y0, x1, y1 = placed_d["rect"]
                    boxes.append({"left": round(x0, 1), "bottom": round(y0, 1), "w": round(x1 - x0, 1), "h": round(y1 - y0, 1)})
                    texts.extend(placed_d["texts"])
                    occ.append(placed_d["rect"])
                    diagram_state["placed"] = True
                    diagram_state["page"] = pg
            if pg == pref_page:
                diagram_state["prefDone"] = True
        note_items = notes_by_page.get(pg, [])
        note_texts, notes_info, notes_unplaced = _place_notes(note_items, new_bbox, occ)
        texts.extend(note_texts)
        for t in note_texts:
            occ.append(_text_occ(t))
        notes_rep = check_notes(len(note_items), len(notes_info), notes_unplaced)
        notes_rep["items"] = notes_info
        pin_new = {}
        for ref in pref:
            c = comps[ref]; ox, oy = float(c["x"]), float(c["y"]); nx, ny = new_anchor[ref]
            for p in (c.get("pins") or []):
                pin_new[(ref, str(p["n"]))] = {"x": float(p["x"]) - ox + nx, "y": float(p["y"]) - oy + ny, "side": p.get("side")}
        attr_boxes = {}
        for ref in pref:
            if ref not in new_anchor:
                continue
            nx, ny = new_anchor[ref]
            attr_boxes[ref] = _attr_boxes(_part_model(comps, ref), nx, ny)
        # 预测网标文字占位（别让直连导线从别人的网标文字上穿过去）
        net_of = {}
        for net in ir.nets:
            if net.kind == "noconnect":
                continue
            for ep in net.endpoints:
                net_of[(ep.ref, str(ep.pin))] = net.name
        label_boxes = {}
        for (ref, pin), pv in pin_new.items():
            net = net_of.get((ref, pin))
            if not net:
                continue
            w = _text_w(net)
            if pv.get("side") == "right":
                x0 = pv["x"]
                x1 = max(pv["x"] + LABEL_STUB, pv["x"] + LABEL_RIGHT_OFF + w)
            elif pv.get("side") == "left":
                if w > 31:
                    # 左侧超长网标：schematic 把网标左移到 [pin-w-2, pin-2] 并补一小段载体线
                    x0 = pv["x"] - (w + 2.0)
                    x1 = pv["x"]
                else:
                    x0 = pv["x"] - LABEL_LEFT_OFF
                    x1 = max(pv["x"], pv["x"] - LABEL_LEFT_OFF + w)
            elif pv.get("side") in ("top", "bottom"):
                # 上下引脚：网标引线竖直 30 mil，文字竖排，占位按包围矩形估
                ln = max(LABEL_STUB, w + 8.0)
                x0 = pv["x"] - 12.0
                x1 = pv["x"] + 8.0
                if pv["side"] == "top":
                    label_boxes[(ref, pin)] = (x0, pv["y"], x1, pv["y"] + ln)
                else:
                    label_boxes[(ref, pin)] = (x0, pv["y"] - ln, x1, pv["y"])
                continue
            else:
                continue
            # 水平方向多留 3 mil（竖直方向不能加，相邻引脚只差 10 mil）
            label_boxes[(ref, pin)] = (x0 - 3.0, pv["y"], x1 + 3.0, pv["y"] + _LABEL_H)
        # 同一器件同一侧相邻引脚的网标之间只差 2 mil，禁止别的导线从这条缝里穿过去
        guards = []
        by_ref = {}
        for (ref, pin), box in label_boxes.items():
            side = (pin_new.get((ref, pin)) or {}).get("side")
            if side in ("left", "right"):
                by_ref.setdefault((ref, side), []).append((pin, box))
        for (ref, side), items in by_ref.items():
            if len(items) < 2:
                continue
            items.sort(key=lambda t: pin_new[(ref, t[0])]["y"])
            for (p1, b1), (p2, b2) in zip(items, items[1:]):
                y1 = pin_new[(ref, p1)]["y"] + _LABEL_H
                y2 = pin_new[(ref, p2)]["y"]
                if y2 - y1 > 0.2:
                    guards.append(((min(b1[0], b2[0]), y1, max(b1[2], b2[2]), y2), ref, p1, p2))
        wiring_cfg = raw_sch.get("wiring") or {}
        wires, wired_nets, wired_pins, wire_segs, auto_labels, wire_failed = plan_wires(
            ir, plan, boxes_ref, pin_new, new_bbox, label_boxes, guards, H, attr_boxes=attr_boxes, wiring_cfg=wiring_cfg)
        js = (APPLY_JS.replace("__PAGE__", json.dumps(pg))
              .replace("__MOVES__", json.dumps(moves, ensure_ascii=False))
              .replace("__BOXES__", json.dumps(boxes, ensure_ascii=False))
              .replace("__TEXTS__", json.dumps(texts, ensure_ascii=False)))
        applied = run_invoke(session, js, timeout_ms=300_000) or {}
        # 导线分小批 invoke 创建（sch_PrimitiveWire.create 会把同组相邻段并入同一 WIRE 组；
        # 每批 24 条，失败边下一批重试，避免单次调用过长导致的瞬时失败）
        import time as _time
        edge_items = []
        gid = 0
        for wi, w in enumerate(wires):
            for a, b in w["edges"]:
                edge_items.append([a[0], a[1], b[0], b[1], gid, wi])
                gid += 1
        edge_err = {}
        pending = edge_items
        for _round in range(8):
            if not pending:
                break
            next_pending = []
            for k in range(0, len(pending), 24):
                chunk = pending[k:k + 24]
                payload = [[e[0], e[1], e[2], e[3], e[4]] for e in chunk]
                try:
                    res = run_invoke(session, WIRE_JS.replace("__PAGE__", json.dumps(pg))
                                     .replace("__EDGES__", json.dumps(payload)), timeout_ms=120_000) or {}
                    bad = {int(x["gid"]): x.get("err", "") for x in (res.get("failed") or []) if "gid" in x}
                    for e in chunk:
                        if e[4] in bad:
                            edge_err[e[4]] = bad[e[4]]
                            next_pending.append(e)
                        else:
                            edge_err.pop(e[4], None)
                except Exception as exc:
                    for e in chunk:
                        edge_err[e[4]] = str(exc)[:80]
                        next_pending.append(e)
                _time.sleep(0.08)
            pending = next_pending
        for e in pending:
            edge_err.setdefault(e[4], "RETRY_EXHAUSTED")
        gid_tree = {e[4]: e[5] for e in edge_items}
        tree_edge_ok = [True] * len(wires)
        for g in edge_err:
            tree_edge_ok[gid_tree[g]] = False
        label_items = []
        for wi, w in enumerate(wires):
            if tree_edge_ok[wi]:
                lb = w["label"]
                label_items.append({"tid": wi, "net": w["net"], "x": lb["x"], "y": lb["y"], "rot": lb["rot"]})
        label_ok = [False] * len(wires)
        label_err = {}
        pending_l = label_items
        for _round in range(4):
            if not pending_l:
                break
            next_pending_l = []
            for k in range(0, len(pending_l), 24):
                chunk = pending_l[k:k + 24]
                try:
                    res = run_invoke(session, LABEL_JS.replace("__PAGE__", json.dumps(pg))
                                     .replace("__LABELS__", json.dumps(chunk)), timeout_ms=120_000) or {}
                    bad = {int(x["tid"]): x.get("err", "") for x in (res.get("failed") or []) if "tid" in x}
                    for l in chunk:
                        if l["tid"] in bad:
                            label_err[l["tid"]] = bad[l["tid"]]
                            next_pending_l.append(l)
                        else:
                            label_err.pop(l["tid"], None)
                            label_ok[l["tid"]] = True
                except Exception as exc:
                    for l in chunk:
                        label_err[l["tid"]] = str(exc)[:80]
                        next_pending_l.append(l)
                _time.sleep(0.08)
            pending_l = next_pending_l
        applied["wires"] = sum(1 for i in range(len(wires)) if tree_edge_ok[i] and label_ok[i])
        wf = []
        for wi, w in enumerate(wires):
            if not tree_edge_ok[wi]:
                for g in edge_items:
                    if g[5] == wi and g[4] in edge_err:
                        wf.append({"net": w["net"], "err": edge_err[g[4]]})
            elif not label_ok[wi]:
                wf.append({"net": w["net"], "err": label_err.get(wi, "LABEL_FAIL")})
        applied["wireFailed"] = wf
        chk = run_invoke(session, CHECK_JS.replace("__PAGE__", json.dumps(pg)).replace("__REFS__", json.dumps(pref)).replace("__TB_LINE__", str(MARGIN + TB_RESERVE)).replace("__TB_X0__", str(TB_X0)), timeout_ms=180_000) or {}
        inside = (chk.get("minX", -1) >= MARGIN - 10 and chk.get("maxX", 9999) <= W - MARGIN + 10 and chk.get("minY", -1) >= MARGIN - 10 and chk.get("maxY", 9999) <= H - MARGIN + 10)
        all_inside = True
        if chk.get("allMinX") is not None:
            all_inside = (chk.get("allMinX") >= MARGIN - 10 and chk.get("allMaxX") <= W - MARGIN + 10
                          and chk.get("allMinY") >= MARGIN - 10 and chk.get("allMaxY") <= H - MARGIN + 10)
        part_pins_model = {}
        for ref in pref:
            c = comps[ref]
            ax, ay = float(c["x"]), float(c["y"])
            part_pins_model[ref] = {"pins": [{"n": str(p["n"]), "dx": float(p["x"]) - ax, "dy": float(p["y"]) - ay} for p in (c.get("pins") or [])]}
        pin_pos = {k: (v["x"], v["y"]) for k, v in pin_new.items()}
        near_page = {r: rule for r, rule in near_map.items() if r in set(pref)}
        near_rep = check_near(near_page, pin_pos, net_of, pref, part_pins_model)
        block_flow = []
        for b in plan["blocks"]:
            mod = next((m for m in mods if m["name"] == b["name"]), None)
            block_flow.append({"name": b["name"], "x": b["x"], "y": b["y"], "w": b["w"], "h": b["h"],
                               "flow": float(mod.get("flow", 0)) if mod else 0.0})
        flow_rep = check_flow(block_flow)
        captions = sum(1 for t in texts[:len(plan["blocks"])] if str(t.get("text") or "").strip())
        module_labels = {"modules": len(plan["blocks"]), "captions": captions, "ok": captions == len(plan["blocks"]) and captions > 0}
        tb_hits = chk.get("tbHits") or 0
        tb_collision = {"hits": tb_hits, "detail": chk.get("tbDetail") or {}, "samples": chk.get("tbSamples") or [], "ok": tb_hits == 0}
        comp_present = {"expected": len(pref), "moved": applied.get("moved"), "ok": applied.get("moved") == len(moves) and not (applied.get("failed") or [])}
        no_overlap = {"componentOverlaps": chk.get("overlaps"), "unchecked": chk.get("unchecked"), "ok": chk.get("overlaps") == 0 and chk.get("unchecked") == 0}
        wire_rep = check_wires(len(wires), applied.get("wires") or 0, applied.get("wireFailed") or [])
        wiring_rep = check_wiring(ir, wires, wiring_cfg)
        page_rep = {
            "page": pg, "refs": len(pref), "planner": plan.get("planner", "packing"), "parallel": bool(plan.get("parallel")), "gap": plan["gap"], "cols": plan["cols"], "blocks": len(plan["blocks"]),
            "moved": applied.get("moved"), "failed": applied.get("failed"), "rects": applied.get("rects"), "texts": applied.get("texts"),
            "wiresPlanned": len(wires), "wiresCreated": applied.get("wires"), "wireFailed": applied.get("wireFailed"),
            "wiredNets": wired_nets, "wireNotWired": wire_failed, "cleaned": applied.get("cleaned"),
            "bbox": {k: chk.get(k) for k in ("minX", "maxX", "minY", "maxY")}, "insideSheet": inside, "allInsideSheet": all_inside,
            "overlaps": chk.get("overlaps"), "unchecked": chk.get("unchecked"), "titleBlockHits": tb_hits,
            "titleBlockDetail": chk.get("tbDetail") or {}, "titleBlockSamples": chk.get("tbSamples") or [], "pageInfo": chk.get("page"),
            "near": near_rep, "flow": flow_rep, "notes": notes_rep, "wireCheck": wire_rep, "wiring": wiring_rep,
            "rules": {"componentsPresent": comp_present, "noOverlap": no_overlap, "moduleLabels": module_labels,
                      "titleBlockCollision": tb_collision, "flow": flow_rep, "near": near_rep,
                      "wireCheck": wire_rep, "wiring": wiring_rep, "notes": notes_rep},
        }
        page_rep["pass"] = bool(comp_present["ok"] and no_overlap["ok"] and module_labels["ok"] and tb_collision["ok"]
                                and flow_rep["ok"] and near_rep["ok"] and wire_rep["ok"] and wiring_rep["ok"] and notes_rep["ok"]
                                and inside and all_inside)
        page_rep["experienceSeeds"] = {k: v for k, v in (cap_seeds or {}).items()}
        if os.environ.get("WB_NO_EXPERIENCE") != "1":
            try:
                exp_mod.record_layout(case.name, pg, mods, plan, page_rep)
            except Exception:
                pass
        pages_out.append(page_rep)
    # 标题栏回读校验（写入已在排版前完成）
    tb_by_page = {str(x.get("page")): x for x in tb_pages}
    tb_all_ok = True
    tb_page_reports = []
    for page_rep in pages_out:
        one = tb_by_page.get(page_rep["page"]) or {}
        chk_tb = check_title_block(title_cfg, one.get("fields") or {})
        chk_tb["page"] = page_rep["page"]
        chk_tb["changed"] = one.get("changed")
        if one.get("err"):
            chk_tb["err"] = one.get("err")
        page_rep["rules"]["titleBlock"] = chk_tb
        page_rep["titleBlock"] = chk_tb
        if not chk_tb["ok"]:
            page_rep["pass"] = False
            tb_all_ok = False
        tb_page_reports.append(chk_tb)
    bd_rep = {"enabled": diagram_enabled, "ok": (not diagram_enabled) or bool(diagram_state["placed"]),
              "page": diagram_state["page"], "preferredPage": pref_page, "lines": diagram_lines}
    auto_rep = {"triggered": bool(auto_splits), "splits": auto_splits}
    global_ok = bool(domain_rep["ok"] and grounding_rep["ok"] and net_name_rep["ok"] and version_rep["ok"] and bd_rep["ok"])
    pages_ok = all(pg["pass"] for pg in pages_out)
    report = {"case": case.name, "planner": "connections" if all(pg.get("planner") == "connections" for pg in pages_out) else "mixed",
              "pages": pages_out,
              "titleBlock": {"ok": tb_all_ok, "config": title_cfg, "pages": tb_page_reports},
              "blockDiagram": bd_rep,
              "autoPagination": auto_rep,
              "rules": {"pages": {p["page"]: p.get("rules") for p in pages_out},
                        "domains": domain_rep, "grounding": grounding_rep, "netNames": net_name_rep,
                        "version": version_rep, "blockDiagram": bd_rep, "autoPagination": auto_rep,
                        "pass": bool(pages_ok and global_ok)},
              "pass": bool(pages_ok and global_ok)}
    (case / "out").mkdir(parents=True, exist_ok=True)
    (case / "out" / "schlayout-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report
