"""原理图排版：分模块（框+中文说明）、全部在图纸内、清旧图元、模块内能直连的用导线。"""

from __future__ import annotations

import json
from pathlib import Path

from .eda import run_invoke
from .ir import IR

W, H = 1170, 825
MARGIN = 40
TITLE_H = 34
PAD = 48
BLOCK_GAP = 30
GAPS = (70, 55, 45, 35, 28)
COLS = (2, 1, 3)
TB_RESERVE = 200   # 底部标题栏保留带高度（y 向上视角的底部）
TB_X0 = 560        # 标题栏从 x=560 起向右（A4 1170 宽）：左列可用满高度，x 超过这条线的块才扣底部保留带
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


def _auto_modules(ir: IR) -> list[dict]:
    ic, conn, res, cap, other = [], [], [], [], []
    for c in ir.components:
        r = c.ref
        if r.startswith("U"): ic.append(r)
        elif r[:1] in ("J", "D") or r.startswith(("USB", "SD", "SW", "BZ", "Y", "DS", "F", "L", "Q")): conn.append(r)
        elif r.startswith("R"): res.append(r)
        elif r.startswith("C"): cap.append(r)
        else: other.append(r)
    mods = []
    if ic: mods.append({"name": "主控与芯片", "refs": ic})
    if conn: mods.append({"name": "接口与器件", "refs": conn})
    if res: mods.append({"name": "电阻", "refs": res})
    if cap: mods.append({"name": "电容", "refs": cap})
    if other: mods.append({"name": "其它", "refs": other})
    return mods


def load_modules(case: Path, ir: IR) -> list[dict]:
    path = case / "schematic.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        mods = [m for m in (data.get("modules") or []) if m.get("refs")]
        if mods:
            known = {c.ref for c in ir.components}
            used, out = set(), []
            for m in mods:
                refs = [r for r in m["refs"] if r in known and r not in used]
                if refs:
                    used.update(refs)
                    out.append({"name": str(m.get("name") or "模块"), "refs": refs, "note": str(m.get("note") or ""), "page": str(m.get("page") or "")})
            rest = sorted(known - used)
            if rest: out.append({"name": "未分组", "refs": rest})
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
    raise ValueError("A4 放不下这些模块（需要分页，分页尚未实现）")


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


def _route_two(pa, pb, obstacles, bounds, wires=None, pins=None, net=None):
    """正交走线：引脚朝外走引出段后，用 Hanan 坐标网格 + Dijkstra 绕过所有障碍（含端点器件自身包围盒）。
    默认短引出段；若路径会压到端点自己的网标文字，再试加长引出段（右侧跨过文字右缘、左侧跨过文字左缘）。"""
    import heapq
    da, db = DIRS.get(pa["side"]), DIRS.get(pb["side"])
    if not da or not db: return None
    ax, ay, bx, by = pa["x"], pa["y"], pb["x"], pb["y"]
    tw = _text_w(net) if net else 0.0
    # 右侧端点引脚：EDA 把导线的自动网标放在首段中点并向右排；
    # 若首段长 L 后在 pin.x+L 处向上拐，当 L < 2*字宽+余量 时竖线会切到自己的网标文字 → 禁掉这种上拐
    guard = []
    if tw:
        for p in (pa, pb):
            if p["side"] == "right":
                guard.append((p["x"], p["y"], tw))

    def attempt():
        a1 = (ax, ay)
        b1 = (bx, by)
        rects = [_expand_rect(b) for b in obstacles]
        if pins:
            rects += [(px - 4, py - 4, px + 4, py + 4) for px, py in pins]
        lo_x, lo_y, hi_x, hi_y = bounds
        if not (lo_x <= a1[0] <= hi_x and lo_y <= a1[1] <= hi_y and lo_x <= b1[0] <= hi_x and lo_y <= b1[1] <= hi_y):
            return None
        xs = {a1[0], b1[0], lo_x, hi_x}
        ys = {a1[1], b1[1], lo_y, hi_y}
        for r in rects:
            xs.add(r[0]); xs.add(r[2]); ys.add(r[1]); ys.add(r[3])
        for w in (wires or []):
            xs.add(w[0][0]); xs.add(w[1][0]); ys.add(w[0][1]); ys.add(w[1][1])
        xs = sorted(x for x in xs if lo_x - 0.01 <= x <= hi_x + 0.01)
        ys = sorted(y for y in ys if lo_y - 0.01 <= y <= hi_y + 0.01)

        def near(v, arr):
            return min(range(len(arr)), key=lambda i: abs(arr[i] - v))

        def free(p, q):
            if abs(p[0] - q[0]) < 0.01 and abs(p[1] - q[1]) < 0.01:
                return False
            if any(_seg_hits_bbox(p, q, r, margin=0) for r in rects):
                return False
            if guard and abs(p[0] - q[0]) < 0.01 and q[1] > p[1]:
                for gx, gy, gw in guard:
                    if p[1] <= gy + 0.01 < q[1] and gx + 0.01 < p[0] < gx + 2.0 * gw + 6.0:
                        return False
            if wires and any(_wire_conflict(p, q, w, net) for w in wires):
                return False
            return True

        # 引脚坐标必须精确落在网格坐标集里（a1/b1 即引脚点）
        xs = sorted(set(xs) | {ax, bx})
        ys = sorted(set(ys) | {ay, by})
        xi0, yi0 = near(ax, xs), near(ay, ys)
        xi1, yi1 = near(bx, xs), near(by, ys)
        nx, ny = len(xs), len(ys)
        # 状态 = (ix, iy, 方向 1横/2纵)；代价含 5 mil 折弯惩罚
        dist = {}
        prev = {}
        heap = []
        for st in ((xi0, yi0, 1), (xi0, yi0, 2)):
            dist[st] = 0.0
            prev[st] = None
            heapq.heappush(heap, (0.0, st))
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
                if jx == xi0 and jy == yi0:
                    continue  # 不回访起点引脚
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
        # 直连导线自带的网标文字（EDA 放在首段中点）不能顶出模块框
        if tw and len(out) >= 2:
            p0, p1 = out[0], out[1]
            mx, my = (p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0
            if abs(p0[1] - p1[1]) < 0.01:
                b = (mx, my, mx + tw, my + _LABEL_H)
            else:
                b = (mx - _LABEL_H, my, mx, my + tw)
            if not (lo_x - 0.5 <= b[0] and b[2] <= hi_x + 0.5 and lo_y - 0.5 <= b[1] and b[3] <= hi_y + 0.5):
                return None
        return out

    return attempt()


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
  out.comps[ref] = { pid: pid, x: g.value.x, y: g.value.y, bb: bb, pins: pins };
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
for (const w of __WIRES__) { try { const r = await eda.sch_SourcePrimitiveWire.add({ ...identity, line: w.pts, net: w.net }); if (r.ok) out.wires++; else out.wireFailed.push({ net: w.net, err: r.error && r.error.code }); } catch (e) { out.wireFailed.push({ net: w.net, err: String((e && e.message) || e).slice(0, 60) }); } }
try { await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 20000 }); } catch (e) {}
return out;
"""

CHECK_JS = """
const out = {};
var info = null;
for (var wi = 0; wi < 25; wi++) { info = await eda.dmt_Project.getCurrentProjectInfo(); if (info && info.uuid) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("w" + Math.random(), 1000, r); }); }
var schs = [], pages = [];
for (var si = 0; si < 25; si++) { schs = await eda.dmt_Schematic.getAllSchematicsInfo() || []; pages = await eda.dmt_Schematic.getAllSchematicPagesInfo() || []; if (schs.length && pages.length) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("s" + Math.random(), 1000, r); }); }
const pageObj = (pages.find(function (p) { return p.name === __PAGE__; }) || pages[0]);
const identity = { projectId: info.uuid, schematicName: schs[0].name, pageName: pageObj.name };
await eda.dmt_EditorControl.openDocument(pageObj.uuid); await eda.dmt_EditorControl.waitForDocumentReady(pageObj.uuid, 30000);
const comps = [];
for (const ref of __REFS__) { const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: ref }); if (!g.ok) continue; const bb = await eda.sch_Primitive.getPrimitivesBBox([g.value.primitiveId]); comps.push({ ref: ref, minX: bb.minX, maxX: bb.maxX, minY: bb.minY, maxY: bb.maxY }); }
out.minX = Math.min.apply(null, comps.map(function (c) { return c.minX; }));
out.maxX = Math.max.apply(null, comps.map(function (c) { return c.maxX; }));
out.minY = Math.min.apply(null, comps.map(function (c) { return c.minY; }));
out.maxY = Math.max.apply(null, comps.map(function (c) { return c.maxY; }));
out.tbHits = comps.filter(function (c) { return c.minY < __TB_LINE__ && c.maxX > __TB_X0__; }).length;
try { const r = await eda.sch_Document.checkComponentOverlaps(); out.overlaps = (r.overlaps || []).length; out.unchecked = (r.uncheckedComponents || []).length; } catch (e) { out.ovErr = String((e && e.message) || e).slice(0, 80); }
const pi = await eda.dmt_Schematic.getSchematicPageInfo(pageObj.uuid);
out.page = { Size: pi.titleBlockData.Size && pi.titleBlockData.Size.value, W: pi.titleBlockData.Width && pi.titleBlockData.Width.value, H: pi.titleBlockData.Height && pi.titleBlockData.Height.value };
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


def run(case_dir: str | Path, session: str) -> dict:
    case = Path(case_dir).resolve()
    ir = IR.load(case / "ir.json")
    modules = load_modules(case, ir)
    disp = _page_display(case)
    first = next(iter(disp.values()), "P1")
    for m in modules:
        raw = m.get("page") or ""
        m["page"] = disp.get(raw, raw) if raw else first
    order = []
    for m in modules:
        if m["page"] not in order:
            order.append(m["page"])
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
    pages_out = []
    for pg in order:
        mods = [m for m in modules if m["page"] == pg]
        pref = [c.ref for c in ir.components if ref_page.get(c.ref, pg) == pg]
        if not pref:
            pref = [r for m in mods for r in m["refs"]]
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
        moves, boxes, texts, boxes_ref = [], [], [], {}
        new_anchor, new_bbox = {}, {}
        for b in plan["blocks"]:
            top = round(H - b["y"], 1); left = round(b["x"], 1)
            boxes.append({"left": left, "bottom": round(H - b["y"] - b["h"], 1), "w": round(b["w"], 1), "h": round(b["h"], 1)})
            cap = b["name"] + ((" —— " + b["note"]) if b.get("note") else "")
            texts.append({"text": cap, "x": round(b["x"] + 10, 1), "y": round(top - 22, 1)})
            mod = next(m for m in mods if m["name"] == b["name"])
            for ref in mod["refs"]:
                dx, dy = b["pos"][ref]; w, h = sizes[ref]
                tx = b["x"] + dx + w / 2; ty = H - (b["y"] + dy + h / 2)
                c = comps[ref]; bb = c.get("bb") or {}
                cx = (float(bb.get("minX", 0)) + float(bb.get("maxX", 0))) / 2
                cy = (float(bb.get("minY", 0)) + float(bb.get("maxY", 0))) / 2
                nx = round(tx - (cx - float(c["x"])), 1); ny = round(ty - (cy - float(c["y"])), 1)
                moves.append({"ref": ref, "pid": c["pid"], "x": nx, "y": ny})
                boxes_ref[ref] = b["name"]; new_anchor[ref] = (nx, ny)
                ddx, ddy = nx - float(c["x"]), ny - float(c["y"])
                new_bbox[ref] = (float(bb.get("minX", 0)) + ddx, float(bb.get("minY", 0)) + ddy, float(bb.get("maxX", 0)) + ddx, float(bb.get("maxY", 0)) + ddy)
        pin_new = {}
        for ref in pref:
            c = comps[ref]; ox, oy = float(c["x"]), float(c["y"]); nx, ny = new_anchor[ref]
            for p in (c.get("pins") or []):
                pin_new[(ref, str(p["n"]))] = {"x": float(p["x"]) - ox + nx, "y": float(p["y"]) - oy + ny, "side": p.get("side")}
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
        wires, wired_nets, wire_segs = [], [], []
        auto_labels = []  # 已布直连导线自带的网标占位（EDA 放在首段中点），后面的导线不能压

        def _chain_orders(pins_ok):
            k = len(pins_ok)
            if k == 2:
                return [[0, 1]]
            pv = [p for _e, p in pins_ok]

            def dist(i, j):
                return abs(pv[i]["x"] - pv[j]["x"]) + abs(pv[i]["y"] - pv[j]["y"])

            orders = [list(range(k)), list(reversed(range(k)))]
            for start in range(k):
                rem = [i for i in range(k) if i != start]
                order = [start]
                cur = start
                while rem:
                    nxt = min(rem, key=lambda j: dist(cur, j))
                    order.append(nxt)
                    rem.remove(nxt)
                    cur = nxt
                if order not in orders:
                    orders.append(order)
            return orders

        for net in ir.nets:
            if net.kind != "signal" or len(net.endpoints) < 2:
                continue
            eps = list(net.endpoints)
            mod_name = boxes_ref.get(eps[0].ref)
            if not mod_name or any(boxes_ref.get(e.ref) != mod_name for e in eps):
                continue
            pins_ok = []
            for e in eps:
                pv = pin_new.get((e.ref, str(e.pin)))
                if pv is None:
                    break
                pins_ok.append((e, pv))
            if len(pins_ok) != len(eps):
                continue
            blk = next(b for b in plan["blocks"] if b["name"] == mod_name)
            bounds = (blk["x"] + 2, H - blk["y"] - blk["h"] + 2, blk["x"] + blk["w"] - 2, H - blk["y"] - TITLE_H + 2)
            # 器件包围盒上下再留出位号/型号文字的高度（走线别压在 U11 下方 "RT9013-33GB" 这类文字上）
            obstacles = [(new_bbox[r][0], new_bbox[r][1] - 12.0, new_bbox[r][2], new_bbox[r][3] + 2.0)
                         for r in boxes_ref if boxes_ref[r] == mod_name]
            ep_keys = {(e.ref, str(e.pin)) for e in eps}
            obstacles += [(*box, 1.0) for (rr, pp), box in label_boxes.items()
                          if boxes_ref.get(rr) == mod_name and (rr, pp) not in ep_keys]
            obstacles += [(*g[0], 0.3) for g in guards
                          if (g[1], g[2]) not in ep_keys and (g[1], g[3]) not in ep_keys]
            obstacles += [(*b, 1.5) for b in auto_labels]
            others = [(v["x"], v["y"]) for (rr, pp), v in pin_new.items()
                      if boxes_ref.get(rr) == mod_name and (rr, pp) not in ep_keys]
            tw_n = _text_w(net.name)

            def _autobox(pts):
                p0, p1 = pts[0], pts[1]
                mx, my = (p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0
                if abs(p0[1] - p1[1]) < 0.01:
                    return (mx, my, mx + tw_n, my + _LABEL_H)
                return (mx - _LABEL_H, my, mx, my + tw_n)

            best = None
            for order in _chain_orders(pins_ok):
                temp = list(wire_segs)
                order_extra = []
                new_labels = []
                paths = []
                ok = True
                for a, b in zip(order, order[1:]):
                    pts = _route_two(pins_ok[a][1], pins_ok[b][1], obstacles + order_extra, bounds, temp, others, net.name)
                    if not pts:
                        ok = False
                        break
                    paths.append(pts)
                    ab = _autobox(pts)
                    new_labels.append(ab)
                    order_extra.append((*ab, 1.5))
                    for kk in range(len(pts) - 1):
                        temp.append((pts[kk], pts[kk + 1], net.name))
                if ok:
                    bad = False
                    for i, lb in enumerate(new_labels):
                        for s1, s2, _sn in wire_segs:
                            if _seg_hits_bbox(s1, s2, lb, margin=0.8):
                                bad = True
                                break
                        if bad:
                            break
                        # 同网链的其它段也不许穿过自己的自动网标文字（首段贴标签不算）
                        for j, pj in enumerate(paths):
                            for kk in range(len(pj) - 1):
                                if j == i and kk == 0:
                                    continue
                                if _seg_hits_bbox(pj[kk], pj[kk + 1], lb, margin=0.0):
                                    bad = True
                                    break
                            if bad:
                                break
                        if bad:
                            break
                        for eb in auto_labels:
                            if _rects_overlap(lb, eb, 1.0):
                                bad = True
                                break
                        if bad:
                            break
                    if not bad:
                        best = (paths, temp, new_labels)
                        break
            if best:
                paths, wire_segs, new_labels = best
                auto_labels.extend(new_labels)
                for pts in paths:
                    wires.append({"net": net.name, "pts": [[round(x, 1), round(y, 1)] for x, y in pts]})
                wired_nets.append(net.name)
        js = (APPLY_JS.replace("__PAGE__", json.dumps(pg))
              .replace("__MOVES__", json.dumps(moves, ensure_ascii=False))
              .replace("__BOXES__", json.dumps(boxes, ensure_ascii=False))
              .replace("__TEXTS__", json.dumps(texts, ensure_ascii=False))
              .replace("__WIRES__", json.dumps(wires, ensure_ascii=False)))
        applied = run_invoke(session, js, timeout_ms=600_000) or {}
        chk = run_invoke(session, CHECK_JS.replace("__PAGE__", json.dumps(pg)).replace("__REFS__", json.dumps(pref)).replace("__TB_LINE__", str(MARGIN + TB_RESERVE)).replace("__TB_X0__", str(TB_X0)), timeout_ms=180_000) or {}
        inside = (chk.get("minX", -1) >= MARGIN - 10 and chk.get("maxX", 9999) <= W - MARGIN + 10 and chk.get("minY", -1) >= MARGIN - 10 and chk.get("maxY", 9999) <= H - MARGIN + 10)
        page_rep = {
            "page": pg, "refs": len(pref), "gap": plan["gap"], "cols": plan["cols"], "blocks": len(plan["blocks"]),
            "moved": applied.get("moved"), "failed": applied.get("failed"), "rects": applied.get("rects"), "texts": applied.get("texts"),
            "wiresPlanned": len(wires), "wiresCreated": applied.get("wires"), "wireFailed": applied.get("wireFailed"),
            "wiredNets": wired_nets, "cleaned": applied.get("cleaned"),
            "bbox": {k: chk.get(k) for k in ("minX", "maxX", "minY", "maxY")}, "insideSheet": inside,
            "overlaps": chk.get("overlaps"), "unchecked": chk.get("unchecked"), "titleBlockHits": chk.get("tbHits"), "pageInfo": chk.get("page"),
        }
        page_rep["pass"] = bool(applied.get("moved") == len(moves) and not page_rep["failed"] and inside and page_rep["overlaps"] == 0 and page_rep["unchecked"] == 0 and (page_rep.get("titleBlockHits") or 0) == 0)
        pages_out.append(page_rep)
    report = {"case": case.name, "pages": pages_out, "pass": all(pg["pass"] for pg in pages_out)}
    (case / "out").mkdir(parents=True, exist_ok=True)
    (case / "out" / "schlayout-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report
