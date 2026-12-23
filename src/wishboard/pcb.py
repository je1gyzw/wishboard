"""PCB 流水线：导入变更 → 布局 → 布线 → DRC → 导出制造文件。

三段式：prepare / route / finish。每段是一次独立 invoke，失败能定位到具体阶段，
不会出现"跑了两分钟最后告诉你失败了但不知道在哪一步"。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import experience as exp_mod
from .eda import run_invoke
from .ir import IR
from .pcb_layout import build_layout_plan, compute_auto_edge_refs
from .session import resolve as resolve_session

MM_TO_MIL = 39.3701
MARGIN_MIL = 90
GAP_MIL = 80  # 器件最小间距：60 mil 时实测有焊盘被走线贴到 0.38mm（要求 0.60mm）


@dataclass
class StageResult:
    name: str
    ok: bool
    data: dict = field(default_factory=dict)
    note: str = ""


PREPARE_JS = """
const out = {};
const LAYOUT = __LAYOUT_PLAN__;
var info = null;
for (var wi = 0; wi < 25; wi++) {
  info = await eda.dmt_Project.getCurrentProjectInfo();
  if (info && info.uuid) break;
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('wp' + Math.random(), 1000, r); });
}
if (!info || !info.uuid) {
  var projIds = await eda.dmt_Project.getAllProjectsUuid() || [];
  if (projIds.length) {
    await eda.dmt_Project.openProject(projIds[0]);
    await eda.dmt_Project.waitForReady(projIds[0], 30000);
    info = await eda.dmt_Project.getCurrentProjectInfo();
  }
}
if (!info || !info.uuid) throw new Error('PROJECT_NOT_OPEN：请先在客户端里打开工程');
const projectId = info.uuid;
out.projectName = info.friendlyName || info.name || '(未命名工程)';

var pcbs = [];
for (var pi = 0; pi < 25; pi++) {
  pcbs = await eda.dmt_Pcb.getAllPcbsInfo() || [];
  if (pcbs.length) break;
  await eda.dmt_Project.waitForReady(projectId, 5000);
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('wpc' + Math.random(), 1000, r); });
}
if (!pcbs.length) throw new Error('NO_PCB：工程里没有 PCB 文档');
if (pcbs.length > 1) throw new Error('MULTI_PCB：工程里有 ' + pcbs.length + ' 块 PCB，请先清理');
const pcb = pcbs[0];
try {
  var schList = await eda.dmt_Schematic.getAllSchematicsInfo();
  out.sourceSchematic = (schList || []).filter(Boolean).map(function (s) { return s.name; }).join(',');
} catch (e) { out.sourceSchematic = '(读取失败)'; }

await eda.dmt_EditorControl.openDocument(pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000);

// 0) 可选：按 eda.json 的 layers/copperLayers 设置铜层数（例如 4 层）
const COPPER_LAYERS = __LAYERS__;
if (COPPER_LAYERS && COPPER_LAYERS > 0) {
  try {
    const layerRes = await eda.pcb_Layer.setTheNumberOfCopperLayers(Number(COPPER_LAYERS));
    await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('wl' + Math.random(), 800, r); });
    out.copperLayers = Number(COPPER_LAYERS);
    out.copperLayersSet = layerRes !== false;
  } catch (e) { out.copperLayersErr = String(e && e.message || e).slice(0, 80); }
}

// 1) 从原理图导入
out.imported = await eda.pcb_Document.importChanges(null, true);
await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('wb' + Math.random(), 2000, r); });

// 1b) 槽区探测：记录 hole 为 SLOT 的焊盘几何，用于布局/报告与后续槽区避让
out.slotRegions = [];
try {
  const allPads = await eda.pcb_PrimitivePad.getAll() || [];
  const seenSlots = {};
  for (const p of allPads) {
    const hole = p.hole || [];
    if (!Array.isArray(hole) || hole[0] !== 'SLOT') continue;
    const shape = p.pad || [];
    const sw = Number(hole[1] || (shape[1] || 0));
    const sh = Number(hole[2] || (shape[2] || 0));
    const key = [Math.round(+p.x), Math.round(+p.y), Math.round(sw), Math.round(sh)].join(',');
    if (seenSlots[key]) continue;
    seenSlots[key] = true;
    out.slotRegions.push({ x: +p.x, y: +p.y, w: sw, h: sh, pad: String(p.padNumber || p.pad || '') });
  }
} catch (e) { out.slotRegionsErr = String(e && e.message || e).slice(0, 80); }

// 2) 清掉旧走线与过孔
var lines = await eda.pcb_PrimitiveLine.getAllPrimitiveId() || [];
for (var i = 0; i < lines.length; i++) { await eda.pcb_PrimitiveLine.delete(lines[i]); }
var oldVias = await eda.pcb_PrimitiveVia.getAllPrimitiveId() || [];
for (var j = 0; j < oldVias.length; j++) { await eda.pcb_PrimitiveVia.delete(oldVias[j]); }
await eda.pcb_Document.clearRouting();

const W = __BOARD_W__;
const H = __BOARD_H__;

// 3) 板框：先清后画（getPrimitiveBoardLine 在 4.1.126 上恒为 undefined）
try {
  var olds = await eda.pcb_PrimitivePolyline.getAllPrimitiveId() || [];
  for (var oi = 0; oi < olds.length; oi++) { await eda.pcb_PrimitivePolyline.delete(olds[oi]); }
} catch (e) { /* 无折线时忽略 */ }
const poly = eda.pcb_MathPolygon.createPolygon([0, 0, 'L', W, 0, W, H, 0, H, 0, 0]);
await eda.pcb_PrimitivePolyline.create('', 11, poly, 10, true);

// 4) 取每个器件的真实包围盒（含丝印/本体），并记录锚点到盒心的偏移
const ids = await eda.pcb_PrimitiveComponent.getAllPrimitiveId() || [];
const comps = [];
for (const id of ids) {
  const c = await eda.pcb_PrimitiveComponent.get(id);
  if (!c) continue;
  var compBox = null;
  try {
    var cb = await eda.pcb_Primitive.getPrimitivesBBox([id]);
    if (cb && isFinite(cb.minX) && isFinite(cb.maxX)) compBox = cb;
  } catch (e) { /* 退化到焊盘包围盒 */ }
  if (!compBox) {
    var pads = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(id) || [];
    var pids = pads.map(function (p) { return String(p.primitiveId || ''); }).filter(function (s) { return s; });
    var mnX = Infinity, mnY = Infinity, mxX = -Infinity, mxY = -Infinity;
    if (pids.length) {
      try {
        // 批量取包围盒：89 器件 × 每器件几十~上百焊盘，逐个 await 会把准备阶段拖到十几分钟
        var bbs = await eda.pcb_Primitive.getPrimitivesBBox(pids);
        var list = Array.isArray(bbs) ? bbs : [bbs];
        for (const bb of list) {
          if (bb && isFinite(bb.minX)) {
            if (bb.minX < mnX) mnX = bb.minX;
            if (bb.maxX > mxX) mxX = bb.maxX;
            if (bb.minY < mnY) mnY = bb.minY;
            if (bb.maxY > mxY) mxY = bb.maxY;
          }
        }
      } catch (e) { /* 批量失败则退化为逐个 */
        for (const pid of pids) {
          try {
            var bb2 = await eda.pcb_Primitive.getPrimitivesBBox([pid]);
            if (bb2 && isFinite(bb2.minX)) {
              if (bb2.minX < mnX) mnX = bb2.minX;
              if (bb2.maxX > mxX) mxX = bb2.maxX;
              if (bb2.minY < mnY) mnY = bb2.minY;
              if (bb2.maxY > mxY) mxY = bb2.maxY;
            }
          } catch (e2) {}
        }
      }
    }
    if (isFinite(mnX)) compBox = { minX: mnX, maxX: mxX, minY: mnY, maxY: mxY };
  }
  var bx = compBox || { minX: c.x - 60, maxX: c.x + 60, minY: c.y - 60, maxY: c.y + 60 };
  comps.push({
    id: id, ref: c.designator,
    ox: (bx.minX + bx.maxX) / 2 - c.x,
    oy: (bx.minY + bx.maxY) / 2 - c.y,
    w: Math.max(bx.maxX - bx.minX, 80),
    h: Math.max(bx.maxY - bx.minY, 80),
  });
}

var usedArea = 0;
for (var ua = 0; ua < comps.length; ua++) usedArea += comps[ua].w * comps[ua].h;
out.utilization = Math.round(usedArea / (W * H) * 1000) / 10;

// 5) 排序：智能布局聚类优先 → 模块顺序（可选）→ 连接器优先 → 面积降序
var ORDER = __ORDER__;
var orderIndex = {};
for (var oi2 = 0; oi2 < ORDER.length; oi2++) orderIndex[ORDER[oi2]] = oi2;
var CLUSTER_ORDER = (LAYOUT && LAYOUT.clusterOrder) || [];
var clusterIndex = {};
for (var ci2 = 0; ci2 < CLUSTER_ORDER.length; ci2++) clusterIndex[CLUSTER_ORDER[ci2]] = ci2;
const prio = ['J1', 'J2', 'U3', 'U1', 'U2', 'SW1'];
const CONN_RE2 = /^(?:J|P|CN)[0-9]+$|^(?:CON|HDR|HEADER)[0-9]*$/i;
comps.sort(function (a, b) {
  var conA = CONN_RE2.test(a.ref), conB = CONN_RE2.test(b.ref);
  if (conA && conB) {
    var pca = prio.indexOf(a.ref), pcb2 = prio.indexOf(b.ref);
    if (pca !== pcb2) return (pca < 0 ? 99 : pca) - (pcb2 < 0 ? 99 : pcb2);
    return (b.w * b.h) - (a.w * a.h);
  }
  if (conA !== conB) return conA ? -1 : 1;
  var ca = clusterIndex[a.ref], cb = clusterIndex[b.ref];
  var hca = typeof ca === 'number', hcb = typeof cb === 'number';
  if (hca && hcb && ca !== cb) return ca - cb;
  if (hca !== hcb) return hca ? -1 : 1;
  var oa = orderIndex[a.ref], ob = orderIndex[b.ref];
  var hasA = typeof oa === 'number', hasB = typeof ob === 'number';
  if (hasA && hasB && oa !== ob) return oa - ob;
  if (hasA !== hasB) return hasA ? -1 : 1;
  var pa = prio.indexOf(a.ref), pb = prio.indexOf(b.ref);
  if (pa !== pb) return (pa < 0 ? 99 : pa) - (pb < 0 ? 99 : pb);
  return (b.w * b.h) - (a.w * a.h);
});

// 6) 布局：能切出统一格子就网格均分，否则分行 + 两端对齐（把空余摊开）
const INNER_W = W - 2 * __MARGIN__;
const INNER_H = H - 2 * __MARGIN__;
var maxW = 0, maxH = 0;
for (var bi = 0; bi < comps.length; bi++) {
  if (comps[bi].w > maxW) maxW = comps[bi].w;
  if (comps[bi].h > maxH) maxH = comps[bi].h;
}
var n = comps.length;
var cols = Math.max(1, Math.round(Math.sqrt(n * INNER_W / INNER_H)));
var rows = Math.ceil(n / cols);
var cellW = INNER_W / cols, cellH = INNER_H / rows;
while ((cellW < maxW || cellH < maxH) && cols > 1) {
  cols -= 1;
  rows = Math.ceil(n / cols);
  cellW = INNER_W / cols;
  cellH = INNER_H / rows;
}
var gridFits = (cellW >= maxW && cellH >= maxH);
out.grid = { used: gridFits, cols: cols, rows: rows, cellW: Math.round(cellW), cellH: Math.round(cellH) };
var gridBottom;
const centers = {};
if (gridFits) {
  for (var gi = 0; gi < comps.length; gi++) {
    var gc = comps[gi];
    var gcol = gi % cols, grow = Math.floor(gi / cols);
    var gtx = __MARGIN__ + cellW * (gcol + 0.5), gty = __MARGIN__ + cellH * (grow + 0.5);
    await eda.pcb_PrimitiveComponent.modify(gc.id, { x: gtx - gc.ox, y: gty - gc.oy });
    centers[gc.ref] = { x: gtx, y: gty };
  }
  gridBottom = __MARGIN__ + cellH * rows;
} else {
  var rowsData = [];
  var curRow = [], curW2 = 0, curH = 0;
  for (var si = 0; si < comps.length; si++) {
    var sc = comps[si];
    if (curRow.length && curW2 + sc.w + __GAP__ + __MARGIN__ > W) {
      rowsData.push({ items: curRow, height: curH });
      curRow = []; curW2 = 0; curH = 0;
    }
    curRow.push(sc);
    curW2 += sc.w + __GAP__;
    if (sc.h > curH) curH = sc.h;
  }
  if (curRow.length) rowsData.push({ items: curRow, height: curH });

  var totalH = 0;
  for (var ri = 0; ri < rowsData.length; ri++) totalH += rowsData[ri].height;
  var freeY = INNER_H - totalH - __GAP__ * (rowsData.length - 1);
  var gapY = rowsData.length > 1 ? Math.max(__GAP__, freeY / (rowsData.length - 1)) : 0;

  var yCursor = __MARGIN__;
  for (var rj = 0; rj < rowsData.length; rj++) {
    var rd = rowsData[rj];
    var sumW = 0;
    for (var wi2 = 0; wi2 < rd.items.length; wi2++) sumW += rd.items[wi2].w;
    var freeX = INNER_W - sumW;
    var gapX = rd.items.length > 1 ? Math.max(__GAP__, freeX / (rd.items.length + 1)) : Math.max(0, freeX / 2);
    var xCursor = __MARGIN__ + gapX;
    for (var wk = 0; wk < rd.items.length; wk++) {
      var it2 = rd.items[wk];
      var rcx = xCursor + it2.w / 2, rcy = yCursor + rd.height / 2;
      await eda.pcb_PrimitiveComponent.modify(it2.id, { x: rcx - it2.ox, y: rcy - it2.oy });
      centers[it2.ref] = { x: rcx, y: rcy };
      xCursor += it2.w + gapX;
    }
    yCursor += rd.height + gapY;
  }
  gridBottom = yCursor - gapY;
  out.justified = { rows: rowsData.length, gapY: Math.round(gapY) };
}

// 7) 接口类器件贴板边、开口朝外（配置来自 eda.json 的 edgeRefs）
const EDGE_REFS = __EDGE_REFS__;
if (EDGE_REFS.length) {
  out.edge = [];
  for (const entry of EDGE_REFS) {
    const ref = (typeof entry === 'string') ? entry : String(entry.ref || '');
    const forced = (typeof entry === 'string') ? '' : String(entry.side || '');
    const it = comps.find(function (c) { return c.ref === ref; });
    if (!it) { out.edge.push({ ref: ref, err: 'NOT_FOUND' }); continue; }
    var cb = null;
    try { cb = await eda.pcb_Primitive.getPrimitivesBBox([it.id]); } catch (e) { cb = null; }
    if (!cb || !isFinite(cb.minX)) { out.edge.push({ ref: ref, err: 'NO_BBOX' }); continue; }
    const cw = cb.maxX - cb.minX, ch = cb.maxY - cb.minY;
    var pads = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(it.id) || [];
    var pmnX = Infinity, pmnY = Infinity, pmxX = -Infinity, pmxY = -Infinity;
    for (const p of pads) {
      const pid = String(p.primitiveId || '');
      if (!pid) continue;
      try { const bb = await eda.pcb_Primitive.getPrimitivesBBox([pid]); if (bb && isFinite(bb.minX)) { pmnX = Math.min(pmnX, bb.minX); pmnY = Math.min(pmnY, bb.minY); pmxX = Math.max(pmxX, bb.maxX); pmxY = Math.max(pmxY, bb.maxY); } } catch (e) {}
    }
    const margins = isFinite(pmnX) ? { left: pmnX - cb.minX, right: cb.maxX - pmxX, bottom: pmnY - cb.minY, top: cb.maxY - pmxY } : { left: 0, right: 0, bottom: 0, top: 0 };
    var side = 'top', bestM = -Infinity;
    for (const k of ['top', 'bottom', 'left', 'right']) { if (margins[k] > bestM) { bestM = margins[k]; side = k; } }
    var auto = side;
    if (forced === 'top' || forced === 'bottom' || forced === 'left' || forced === 'right') side = forced;
    const INSET = 60;   // 贴边内缩：10 mil 时外壳焊盘会越出板框（实测 Board Outline-TH Pad）
    var cx0 = (cb.minX + cb.maxX) / 2, cy0 = (cb.minY + cb.maxY) / 2;
    var cl = function (v, lo, hi) { return Math.max(lo, Math.min(hi, v)); };
    var ncx = cx0, ncy = cy0;
    if (side === 'top') { ncy = H - INSET - ch / 2; ncx = cl(cx0, INSET + cw / 2, W - INSET - cw / 2); }
    if (side === 'bottom') { ncy = INSET + ch / 2; ncx = cl(cx0, INSET + cw / 2, W - INSET - cw / 2); }
    if (side === 'left') { ncx = INSET + cw / 2; ncy = cl(cy0, INSET + ch / 2, H - INSET - ch / 2); }
    if (side === 'right') { ncx = W - INSET - cw / 2; ncy = cl(cy0, INSET + ch / 2, H - INSET - ch / 2); }
    const c = await eda.pcb_PrimitiveComponent.get(it.id);
    await eda.pcb_PrimitiveComponent.modify(it.id, { x: c.x + (ncx - cx0), y: c.y + (ncy - cy0) });
    centers[ref] = { x: ncx, y: ncy };
    out.edge.push({ ref: ref, side: side, auto: auto, forced: forced || null, margins: margins, moved: [Math.round(ncx - cx0), Math.round(ncy - cy0)] });
  }
}

// 8) 智能规则：去耦电容/显式 near 目标在目标器件四周找空位就近摆放，找不到则回退原网格位置
const NEAR_TARGETS = (LAYOUT && LAYOUT.nearTargets) || {};
out.near = { planned: 0, placed: 0, fallback: 0, items: [] };
if (Object.keys(NEAR_TARGETS).length) {
  var LCFG = (LAYOUT && LAYOUT.config) || {};
  var gapBase = Math.max(10, Number(LCFG.decapGapMil || 40));
  var clearBase = Math.max(10, Number(LCFG.decapClearMil || 30));
  var maxOffset = Math.max(gapBase, Number(LCFG.decapMaxOffsetMil || 240));
  var rectOf = function (ref) {
    var cc = null;
    for (var ri2 = 0; ri2 < comps.length; ri2++) { if (comps[ri2].ref === ref) { cc = comps[ri2]; break; } }
    var ctr = centers[ref];
    if (!cc || !ctr) return null;
    return { ref: ref, id: cc.id, ox: cc.ox, oy: cc.oy, w: cc.w, h: cc.h,
      x0: ctr.x - cc.w / 2, y0: ctr.y - cc.h / 2, x1: ctr.x + cc.w / 2, y1: ctr.y + cc.h / 2 };
  };
  var hitBox = function (a, b, clear) {
    return !(a.x1 + clear <= b.x0 || b.x1 + clear <= a.x0 || a.y1 + clear <= b.y0 || b.y1 + clear <= a.y0);
  };
  var nearKeys = Object.keys(NEAR_TARGETS);
  out.near.planned = nearKeys.length;
  for (var ni = 0; ni < nearKeys.length; ni++) {
    var dref = nearKeys[ni], tref = String(NEAR_TARGETS[dref] || '');
    var drect = rectOf(dref), trect = rectOf(tref);
    if (!drect || !trect) {
      out.near.fallback++;
      out.near.items.push({ ref: dref, target: tref, ok: false, reason: 'NO_COMP' });
      continue;
    }
    var others = [];
    for (var oi4 = 0; oi4 < comps.length; oi4++) {
      if (comps[oi4].ref === dref || comps[oi4].ref === tref) continue;
      var rr = rectOf(comps[oi4].ref);
      if (rr) others.push(rr);
    }
    var sides = ['right', 'left', 'top', 'bottom'];
    var gaps = [gapBase];
    for (var go = gapBase + 40; go <= maxOffset; go += 40) gaps.push(go);
    var best = null;
    for (var gi3 = 0; gi3 < gaps.length && !best; gi3++) {
      var gpx = gaps[gi3];
      for (var si = 0; si < sides.length && !best; si++) {
        var side = sides[si];
        var tcx = (trect.x0 + trect.x1) / 2, tcy = (trect.y0 + trect.y1) / 2;
        var ncx = tcx, ncy = tcy;
        if (side === 'right') { ncx = trect.x1 + gpx + drect.w / 2; }
        else if (side === 'left') { ncx = trect.x0 - gpx - drect.w / 2; }
        else if (side === 'top') { ncy = trect.y1 + gpx + drect.h / 2; }
        else { ncy = trect.y0 - gpx - drect.h / 2; }
        var cand = { x0: ncx - drect.w / 2, y0: ncy - drect.h / 2, x1: ncx + drect.w / 2, y1: ncy + drect.h / 2 };
        if (cand.x0 < __MARGIN__ || cand.y0 < __MARGIN__ || cand.x1 > W - __MARGIN__ || cand.y1 > H - __MARGIN__) continue;
        var hit = false;
        for (var oi5 = 0; oi5 < others.length; oi5++) {
          if (hitBox(cand, others[oi5], clearBase)) { hit = true; break; }
        }
        if (!hit) best = { x: ncx, y: ncy, side: side, gap: gpx };
      }
    }
    if (best) {
      await eda.pcb_PrimitiveComponent.modify(drect.id, { x: best.x - drect.ox, y: best.y - drect.oy });
      centers[dref] = { x: best.x, y: best.y };
      out.near.placed++;
      out.near.items.push({ ref: dref, target: tref, ok: true, side: best.side, gap: best.gap });
    } else {
      out.near.fallback++;
      out.near.items.push({ ref: dref, target: tref, ok: false, reason: 'NO_SPACE' });
    }
  }
}
// 9) 热源/禁布安全距离：敏感器件离热源过近时，尝试移到满足最小间距的空位
const SEPARATION = (LAYOUT && LAYOUT.separationTargets) || [];
out.separation = { planned: SEPARATION.length, alreadyOk: 0, moved: 0, fallback: 0, items: [] };
if (SEPARATION.length) {
  var scfg = (LAYOUT && LAYOUT.config) || {};
  var sclear = Math.max(10, Number(scfg.decapClearMil || 30));
  var sRectOf = function (ref) {
    var cc2 = null;
    for (var sri = 0; sri < comps.length; sri++) { if (comps[sri].ref === ref) { cc2 = comps[sri]; break; } }
    var ctr2 = centers[ref];
    if (!cc2 || !ctr2) return null;
    return { ref: ref, id: cc2.id, ox: cc2.ox, oy: cc2.oy, w: cc2.w, h: cc2.h,
      x0: ctr2.x - cc2.w / 2, y0: ctr2.y - cc2.h / 2, x1: ctr2.x + cc2.w / 2, y1: ctr2.y + cc2.h / 2 };
  };
  var sBoxHit = function (a, b, clear) {
    return !(a.x1 + clear <= b.x0 || b.x1 + clear <= a.x0 || a.y1 + clear <= b.y0 || b.y1 + clear <= a.y0);
  };
  var sGap = function (a, b) {
    var dx = Math.max(0, Math.max(a.x0 - b.x1, b.x0 - a.x1));
    var dy = Math.max(0, Math.max(a.y0 - b.y1, b.y0 - a.y1));
    return Math.hypot(dx, dy);
  };
  for (var spi = 0; spi < SEPARATION.length; spi++) {
    var rule = SEPARATION[spi] || {};
    var sref = String(rule.ref || ''), src = String(rule.source || '');
    var need = Number(rule.minMil || 0);
    var sr = sRectOf(sref), so = sRectOf(src);
    if (!sr || !so) {
      out.separation.fallback++;
      out.separation.items.push({ ref: sref, source: src, ok: false, reason: 'NO_COMP' });
      continue;
    }
    if (sGap(sr, so) >= need - 0.5) {
      out.separation.alreadyOk++;
      out.separation.items.push({ ref: sref, source: src, ok: true, action: 'already', gap: Math.round(sGap(sr, so)) });
      continue;
    }
    var sOthers = [];
    for (var soi = 0; soi < comps.length; soi++) {
      var oref = comps[soi].ref;
      if (oref === sref || oref === src) continue;
      var orr = sRectOf(oref);
      if (orr) sOthers.push(orr);
    }
    var scx = (so.x0 + so.x1) / 2, scy = (so.y0 + so.y1) / 2;
    var sdirs = [[1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [1, -1], [-1, 1], [-1, -1]];
    var sBest = null;
    for (var ring = 1.0; ring <= 2.6 && !sBest; ring += 0.4) {
      for (var sdi = 0; sdi < sdirs.length && !sBest; sdi++) {
        var dirx = sdirs[sdi][0], diry = sdirs[sdi][1];
        var needX = so.w / 2 + sr.w / 2 + need * ring;
        var needY = so.h / 2 + sr.h / 2 + need * ring;
        var ncx2 = scx + (dirx !== 0 ? dirx * needX * (diry !== 0 ? 0.75 : 1) : 0);
        var ncy2 = scy + (diry !== 0 ? diry * needY * (dirx !== 0 ? 0.75 : 1) : 0);
        var cand2 = { x0: ncx2 - sr.w / 2, y0: ncy2 - sr.h / 2, x1: ncx2 + sr.w / 2, y1: ncy2 + sr.h / 2 };
        if (cand2.x0 < __MARGIN__ || cand2.y0 < __MARGIN__ || cand2.x1 > W - __MARGIN__ || cand2.y1 > H - __MARGIN__) continue;
        var shit = false;
        for (var soi2 = 0; soi2 < sOthers.length; soi2++) {
          if (sBoxHit(cand2, sOthers[soi2], sclear)) { shit = true; break; }
        }
        if (!shit && sGap(cand2, so) >= need - 0.5) sBest = { x: ncx2, y: ncy2, gap: Math.round(sGap(cand2, so)) };
      }
    }
    if (sBest) {
      await eda.pcb_PrimitiveComponent.modify(sr.id, { x: sBest.x - sr.ox, y: sBest.y - sr.oy });
      centers[sref] = { x: sBest.x, y: sBest.y };
      out.separation.moved++;
      out.separation.items.push({ ref: sref, source: src, ok: true, action: 'moved', gap: sBest.gap });
    } else {
      out.separation.fallback++;
      out.separation.items.push({ ref: sref, source: src, ok: false, reason: 'NO_SPACE' });
    }
  }
}
out.layoutRules = {
  enabled: !!(LAYOUT && LAYOUT.enabled),
  clusters: (LAYOUT && LAYOUT.clusters) ? LAYOUT.clusters.length : 0,
  near: out.near,
  separation: out.separation,
};

await eda.pcb_Document.save();
out.projectId = projectId;
out.pcbUuid = pcb.uuid;
out.pcbName = pcb.name;
out.components = comps.length;
out.usedHeight = Math.round(gridBottom);
out.boardW = W;
return out;
"""

VIA_STITCH_JS = """
const out = { viaPads: [] };
var VIA_PADS = __VIA_PADS__;
var compIds = await eda.pcb_PrimitiveComponent.getAllPrimitiveId() || [];
var byRef = {};
for (var ci = 0; ci < compIds.length; ci++) {
  var c = await eda.pcb_PrimitiveComponent.get(compIds[ci]);
  if (c) byRef[c.designator] = compIds[ci];
}
for (var i = 0; i < VIA_PADS.length; i++) {
  var parts = String(VIA_PADS[i]).split('.');
  var cid = byRef[parts[0]];
  if (!cid) { out.viaPads.push({ pad: VIA_PADS[i], err: 'NO_COMP' }); continue; }
  var pads = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(cid) || [];
  var target = null;
  for (var p = 0; p < pads.length; p++) { if (String(pads[p].padNumber) === parts[1]) { target = pads[p]; break; } }
  if (!target) { out.viaPads.push({ pad: VIA_PADS[i], err: 'NO_PAD' }); continue; }
  if (!target.net) { out.viaPads.push({ pad: VIA_PADS[i], err: 'NO_NET' }); continue; }
  try {
    var v = await eda.pcb_PrimitiveVia.create(String(target.net), +target.x, +target.y, 12, 24);
    out.viaPads.push({ pad: VIA_PADS[i], ok: !!v });
  } catch (e) { out.viaPads.push({ pad: VIA_PADS[i], err: String(e && e.message || e).slice(0, 60) }); }
}
await eda.pcb_Document.save();
if (!VIA_PADS.length) { out.skipped = true; return out; }

// 打过孔后再补一轮布线（KEEP）：中心焊盘从另一层变得够得着
const _allLayers = await eda.pcb_Layer.getAllLayers() || [];
const _sigLayers = _allLayers.filter(function (l) { return l.type === 'SIGNAL' && l.layerStatus === 1; }).map(function (l) { return l.id; });
const _routeLayers = (_sigLayers.length ? _sigLayers : [1, 2]).map(function (id, idx) { return { id: id, dir: idx % 2 === 0 ? 'H' : 'V' }; });
const job = await eda.pcb_Document.startAutoRouting({
  optimization: EPCB_AutoRoutingOptimization.ULTRA_FAST,
  existingPrimitiveMode: EPCB_AutoRoutingExistingPrimitiveMode.KEEP,
  engineConfig: {
    layers: _routeLayers,
    classes: __CLASSES__,
  },
});
var status = null;
for (var k = 0; k < 120; k++) {
  status = await eda.pcb_Document.getAutoJobStatus(job.jobId);
  var st = String((status && (status.state || status.status)) || '');
  if (/done|finish|complete|success|fail|error|cancel/i.test(st)) break;
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('ws' + Math.random(), 3000, r); });
}
out.state = status && status.state;
await eda.pcb_Document.save();
var total = 0, page = 1;
for (;;) { var rl = await eda.pcb_Document.getRatlines({ page: page, pageSize: 200 }); var items = (rl && rl.items) || []; total += items.length; if (items.length < 200) break; page += 1; }
out.ratlines = total;
out.tracks = (await eda.pcb_PrimitiveLine.getAllPrimitiveId() || []).length;
out.vias = (await eda.pcb_PrimitiveVia.getAllPrimitiveId() || []).length;
return out;
"""

ROUTE_JS = """
const out = {};
const _allLayers = await eda.pcb_Layer.getAllLayers() || [];
const _sigLayers = _allLayers.filter(function (l) { return l.type === 'SIGNAL' && l.layerStatus === 1; }).map(function (l) { return l.id; });
const _routeLayers = (_sigLayers.length ? _sigLayers : [1, 2]).map(function (id, idx) { return { id: id, dir: idx % 2 === 0 ? 'H' : 'V' }; });
const job = await eda.pcb_Document.startAutoRouting({
  optimization: EPCB_AutoRoutingOptimization.ULTRA_FAST,
  existingPrimitiveMode: EPCB_AutoRoutingExistingPrimitiveMode.REMOVE,
  engineConfig: {
    layers: _routeLayers,
    classes: __CLASSES__,
  },
});
var status = null;
for (var i = 0; i < 700; i++) {
  status = await eda.pcb_Document.getAutoJobStatus(job.jobId);
  var st = String((status && (status.state || status.status)) || '');
  if (/done|finish|complete|success|fail|error|cancel/i.test(st)) break;
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('wr' + Math.random(), 3000, r); });
}
out.state = status && status.state;
out.progress = status && status.progress;
await eda.pcb_Document.save();
var total = 0, page = 1;
try {
  for (;;) {
    var rl = await eda.pcb_Document.getRatlines({ page: page, pageSize: 200 });
    var items = (rl && rl.items) || [];
    total += items.length;
    if (items.length < 200) break;
    page += 1;
  }
} catch (e) { out.ratlineErr = String((e && e.message) || e).slice(0, 100); }
out.ratlines = total;
out.tracks = (await eda.pcb_PrimitiveLine.getAllPrimitiveId() || []).length;
out.vias = (await eda.pcb_PrimitiveVia.getAllPrimitiveId() || []).length;
return out;
"""

SLOTFIX_JS = """
const out = { rounds: [], deleted: [], created: [], remaining: null, reverted: false, note: '' };
const sleep = function (ms) { return new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('sl' + Math.random(), ms, r); }); };
const drc = async function (warm) {
  if (warm) { try { await eda.pcb_Drc.checkDetailed({}); } catch (e) {} await sleep(2500); }
  let d = {}; try { d = await eda.pcb_Drc.checkDetailed({}) || {}; } catch (e) { d = {}; }
  return (d.issues || d.violations) || [];
};
const isSlot = function (i) {
  const t = String(i.obj1Type || '') + ' ' + String(i.obj2Type || '') + ' ' + String(i.ruleName || '');
  return /slot/i.test(t);
};
const distPtSeg = function (px, py, x1, y1, x2, y2) {
  const dx = x2 - x1, dy = y2 - y1;
  const len2 = dx * dx + dy * dy;
  if (len2 <= 0) return Math.hypot(px - x1, py - y1);
  let t = ((px - x1) * dx + (py - y1) * dy) / len2;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
};
// 焊盘当障碍物：TH 焊盘（有孔）四层都挡，SMD 只挡自己那层；半径取 pad/hole 最大值的一半再加 clearance
const CLEAR = 8;
const pads = await eda.pcb_PrimitivePad.getAll() || [];
const obstacles = [];
for (const p of pads) {
  if (!p.metallization) continue;   // 焊盘字段名是 metallization（不是 metal）
  const shape = p.pad || [];
  const hole = p.hole || [];
  const w = Math.max(+shape[1] || 0, +hole[1] || 0);
  const h = Math.max(+shape[2] || 0, +hole[2] || 0);
  const isTH = !!p.hole;
  const isSlot = hole[0] === 'SLOT';
  // 槽孔焊盘按孔的斜对角线半径算，保证折线离槽本身也有余量
  const radius = isSlot ? Math.hypot(+hole[1] || w, +hole[2] || h) / 2 + CLEAR * 2 : Math.max(w, h) / 2 + CLEAR;
  obstacles.push({ x: +p.x, y: +p.y, r: radius, layer: isTH ? 0 : +p.layer, slot: isSlot });
}
out.padObstacles = obstacles.length;
const polyClear = function (pts, layer, width) {
  const need = width / 2;
  for (const o of obstacles) {
    if (o.layer !== 0 && o.layer !== layer) continue;
    for (let i = 0; i < pts.length - 1; i++) {
      const d = distPtSeg(o.x, o.y, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]);
      if (d < o.r + need) return false;
    }
  }
  return true;
};
let issues = await drc(true);
const total0 = issues.length, slot0 = issues.filter(isSlot).length;
out.issues0 = slot0; out.total0 = total0;
for (let round = 0; round < 4; round++) {
  const slots = issues.filter(isSlot);
  if (!slots.length) break;
  let changed = 0;
  for (const it of slots) {
    const p = it.position || {};
    if (typeof p.x !== 'number' || typeof p.y !== 'number') continue;
    const wantLayer = (it.layerIds || []).filter(function (l) { return l >= 1 && (l <= 2 || (l >= 15 && l <= 46)); })[0];
    const ids = await eda.pcb_PrimitiveLine.getAllPrimitiveId() || [];
    let best = null, bestD = 8;
    for (const id of ids) {
      const l = await eda.pcb_PrimitiveLine.get(id);
      if (!l) continue;
      const layer = +l.getState_Layer();
      if (wantLayer && layer !== wantLayer) continue;
      const x1 = +l.getState_StartX(), y1 = +l.getState_StartY(), x2 = +l.getState_EndX(), y2 = +l.getState_EndY();
      const d = distPtSeg(p.x, p.y, x1, y1, x2, y2);
      if (d < bestD) { bestD = d; best = { id: id, layer: layer, x1: x1, y1: y1, x2: x2, y2: y2, net: String(l.getState_Net() || ''), w: +l.getState_LineWidth() }; }
    }
    if (!best) continue;
    const vx = best.x2 - best.x1, vy = best.y2 - best.y1;
    const len = Math.hypot(vx, vy) || 1;
    const ux = vx / len, uy = vy / len, nx = -uy, ny = ux;
    const gap = Math.max(30, best.w * 3);
    const clamp = function (v, lo, hi) { return Math.max(lo, Math.min(hi, v)); };
    const s1x = clamp(p.x - ux * gap, Math.min(best.x1, best.x2), Math.max(best.x1, best.x2));
    const s1y = clamp(p.y - uy * gap, Math.min(best.y1, best.y2), Math.max(best.y1, best.y2));
    const s2x = clamp(p.x + ux * gap, Math.min(best.x1, best.x2), Math.max(best.x1, best.x2));
    const s2y = clamp(p.y + uy * gap, Math.min(best.y1, best.y2), Math.max(best.y1, best.y2));
    let chosen = null;
    for (const dir of [1, -1]) {
      for (const off of [8, 12, 16, 24, 32, 48, 64]) {
        const o = off * dir;
        const pts = [
          [best.x1, best.y1], [s1x, s1y],
          [s1x + nx * o, s1y + ny * o], [s2x + nx * o, s2y + ny * o],
          [s2x, s2y], [best.x2, best.y2],
        ];
        if (polyClear(pts, best.layer, best.w)) { chosen = { pts: pts, off: o }; break; }
      }
      if (chosen) break;
    }
    if (!chosen) { out.skipped = (out.skipped || 0) + 1; continue; }
    try {
      await eda.pcb_PrimitiveLine.delete(best.id);
      out.deleted.push({ net: best.net, layer: best.layer, x1: best.x1, y1: best.y1, x2: best.x2, y2: best.y2, w: best.w });
      for (let i = 0; i < chosen.pts.length - 1; i++) {
        const a = chosen.pts[i], b = chosen.pts[i + 1];
        if (Math.hypot(b[0] - a[0], b[1] - a[1]) < 1) continue;
        const l2 = await eda.pcb_PrimitiveLine.create(best.net, best.layer, a[0], a[1], b[0], b[1], best.w, false);
        if (l2 && l2.getState_PrimitiveId) out.created.push(l2.getState_PrimitiveId());
      }
      changed += 1;
    } catch (e) { out.err = String((e && e.message) || e).slice(0, 100); }
  }
  try { await eda.pcb_Document.save(); } catch (e) {}
  await sleep(2000);
  issues = await drc(true);
  out.rounds.push({ round: round + 1, moved: changed, slotLeft: issues.filter(isSlot).length, total: issues.length });
  if (!changed) break;
  if (!issues.filter(isSlot).length && issues.length <= total0) break;
}
out.remaining = issues.filter(isSlot).length; out.drcTotal = issues.length;
const keep = (out.remaining < slot0) && (issues.length <= total0);
if (!keep) {
  out.reverted = true;
  for (const id of out.created) { try { await eda.pcb_PrimitiveLine.delete(id); } catch (e) {} }
  for (const s of out.deleted) { try { await eda.pcb_PrimitiveLine.create(s.net, s.layer, s.x1, s.y1, s.x2, s.y2, s.w, false); } catch (e) {} }
  try { await eda.pcb_Document.save(); } catch (e) {}
  await sleep(2000);
  const after = await drc(true);
  out.drcTotalAfterRevert = after.length;
  out.remainingAfterRevert = after.filter(isSlot).length;
  out.note = '绕行未能同时减少穿槽且不增加总数，已回退';
}
return out;
"""

FINISH_JS = """
const out = {};
const DIR = '__OUTDIR__';

// 清掉零长度走线：路由器会吐出首尾重合的线段，渲染成小 X，
// 既不导电也会让铜层统计虚高（实测一块板 364 段里 67 段是零长）。
var zeroIds = [];
for (const lid of await eda.pcb_PrimitiveLine.getAllPrimitiveId() || []) {
  const l = await eda.pcb_PrimitiveLine.get(lid);
  if (!l) continue;
  const g = function (k) { try { return +l['getState_' + k](); } catch (e) { return NaN; } };
  if (Math.hypot(g('EndX') - g('StartX'), g('EndY') - g('StartY')) < 1) zeroIds.push(lid);
}
for (const zid of zeroIds) { try { await eda.pcb_PrimitiveLine.delete(zid); } catch (e) {} }
out.zeroLengthDeleted = zeroIds.length;
if (zeroIds.length) await eda.pcb_Document.save();
out.drcBanned = false;
var detail = await eda.pcb_Drc.checkDetailed({});
var issues = (detail && (detail.issues || detail.violations)) || [];
out.drc = issues.length;
var by = {};
out.slotViolations = [];
for (var i = 0; i < issues.length; i++) {
  var k = String(issues[i].obj1Type || '') + '-' + String(issues[i].obj2Type || '');
  by[k] = (by[k] || 0) + 1;
  var issueText = k + ' ' + String(issues[i].ruleName || '');
  if (/slot/i.test(issueText)) {
    var pos = issues[i].position || {};
    out.slotViolations.push({
      obj1: String(issues[i].obj1Type || ''), obj2: String(issues[i].obj2Type || ''),
      rule: String(issues[i].ruleName || ''), layers: issues[i].layerIds || [],
      x: (typeof pos.x === 'number') ? Math.round(pos.x) : null,
      y: (typeof pos.y === 'number') ? Math.round(pos.y) : null,
    });
  }
}
out.drcByType = by;
out.files = {};
const saveIt = async function (file, name, type) {
  if (!file) return null;
  var blob = (typeof file.arrayBuffer === 'function') ? new Blob([await file.arrayBuffer()], { type: type }) : file;
  var ok = await eda.sys_FileSystem.saveFileToFileSystem(DIR, blob, name);
  return { saved: ok, size: blob.size };
};
try { out.files['Gerber.zip'] = await saveIt(await eda.pcb_ManufactureData.getGerberFile('wb_gerber'), 'Gerber.zip', 'application/zip'); } catch (e) { out.files['Gerber.zip'] = 'ERR ' + String(e && e.message || e).slice(0, 80); }
try { out.files['BOM.csv'] = await saveIt(await eda.pcb_ManufactureData.getBomFile('wb_bom', 'csv'), 'BOM.csv', 'text/csv'); } catch (e) { out.files['BOM.csv'] = 'ERR ' + String(e && e.message || e).slice(0, 80); }
try { out.files['PickAndPlace.csv'] = await saveIt(await eda.pcb_ManufactureData.getPickAndPlaceFile('wb_pnp', 'csv', 'mm'), 'PickAndPlace.csv', 'text/csv'); } catch (e) { out.files['PickAndPlace.csv'] = 'ERR ' + String(e && e.message || e).slice(0, 80); }
try { out.files['Netlist.net'] = await saveIt(await eda.pcb_ManufactureData.getNetlistFile('wb_netlist'), 'Netlist.net', 'text/plain'); } catch (e) { out.files['Netlist.net'] = 'ERR ' + String(e && e.message || e).slice(0, 80); }
return out;
"""


def board_from_ir(case_dir: Path, fallback: tuple[float, float] = (40.0, 30.0)) -> tuple[float, float]:
    """板框优先取 ir.json，没有就用调用方给的默认值。"""
    ir_path = case_dir / "ir.json"
    if not ir_path.exists():
        return fallback
    ir = IR.load(ir_path)
    return ir.board_mm


def power_nets(case_dir: Path) -> list[str]:
    """ir.json 里的电源/地网络名，用于给布线器加宽。"""
    ir_path = case_dir / "ir.json"
    if not ir_path.exists():
        return []
    ir = IR.load(ir_path)
    return [net.name for net in ir.nets if net.kind in ("power", "ground")]


def _declared_project(case: Path) -> Path | None:
    """案例 eda.json 里声明的工程目录（没有就是 None）。"""
    config = case / "eda.json"
    if not config.exists():
        return None
    eprj3 = json.loads(config.read_text(encoding="utf-8")).get("eprj3")
    if not eprj3:
        return None
    path = Path(eprj3)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[2] / path
    return path.parent.resolve()


def _assert_project_matches(case: Path, session: str) -> None:
    """会话打开的工程必须就是这个案例的工程，否则宁可报错也不要去改别人的板子。"""
    from .session import list_sessions

    declared = _declared_project(case)
    if declared is None:
        return
    try:
        sessions = {s.session_id: s for s in list_sessions()}
    except Exception:  # noqa: BLE001 - 列不出来就不拦
        return
    found = sessions.get(session)
    if found is None or not found.path:
        return
    actual = Path(found.path).parent.resolve()
    if actual == declared:
        return
    # 会话路径可能是"建工程之前打开的那个工程"：place 会在同一个窗口里 createProject，
    # 而 session.path 仍指向旧工程。路径对不上时，以窗口里真正打开的工程名为准。
    try:
        current = run_invoke(
            session,
            "const i = await eda.dmt_Project.getCurrentProjectInfo();"
            " return { name: (i && i.name) || '', uuid: (i && i.uuid) || '' };",
            timeout_ms=30_000,
        ) or {}
    except Exception:  # noqa: BLE001 - 问不到就按路径判断
        current = {}
    opened = str(current.get("name") or "").strip("/ ").strip()
    if opened and opened == declared.name:
        return
    raise ValueError(
        f"会话 {session[:8]}… 打开的是 {actual.name}（当前工程 {opened or '未知'}），"
        f"不是本案例的 {declared.name}。请在客户端切换到 {declared.name} 后重试。"
    )


def _prepare_with_retry(
    session: str,
    size: tuple[float, float],
    timeout_ms: int,
    gap: int | None = None,
    order: list[str] | None = None,
    via_pads: list[str] | None = None,
    edge_refs: list[str] | None = None,
    layout_plan: dict | None = None,
    layers: int | None = None,
) -> dict:
    """文档树没就绪时重试一次：这是竞态，不是错误，重试比加长超时更靠谱。"""
    import time

    last_error: Exception | None = None
    for attempt in range(2):
        try:
            return run_invoke(session, _prepare_js(size, gap, order, via_pads, edge_refs, layout_plan, layers), timeout_ms=timeout_ms)
        except Exception as exc:  # noqa: BLE001
            text = str(exc)
            transient = any(k in text for k in ("PROJECT_NOT_OPEN", "NO_PCB", "reading 'map'", "MULTI_PCB"))
            last_error = exc
            if attempt == 0 and transient:
                time.sleep(8)
                continue
            raise
    raise last_error  # pragma: no cover


def _via_pads(case: Path) -> list[str]:
    """案例声明的"焊盘中心打过孔"列表（如 SW1.3）。

    有些封装的焊盘压在器件本体正中（本例是轻触开关的中心脚），布线器够不到；
    在焊盘上打过孔从另一层接出去是标准做法，不需要改引脚定义或换料。
    """
    config = case / "eda.json"
    if not config.exists():
        return []
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
        return [str(x) for x in (data.get("viaPads") or [])]
    except (OSError, json.JSONDecodeError):
        return []


def _module_order(case: Path) -> list[str]:
    """案例的 modules.json（由 wishboard group 生成）。

    默认不用：按模块分组会让观感成块，但跨模块走线变长、布线更难（实测
    密码锁 60x45 从 4 飞线涨到 10）。案例可在 eda.json 里 useModules=true 打开。
    """
    eda_config = case / "eda.json"
    if eda_config.exists():
        try:
            if not json.loads(eda_config.read_text(encoding="utf-8")).get("useModules"):
                return []
        except (OSError, json.JSONDecodeError):
            return []
    config = case / "modules.json"
    if not config.exists():
        return []
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
        order = data.get("order") or []
        return [str(x) for x in order]
    except (OSError, json.JSONDecodeError):
        return []


def _copper_layers(case: Path) -> int | None:
    """可选铜层数：eda.json 的 layers 或 copperLayers，仅接受 2..6。"""
    config = case / "eda.json"
    if not config.exists():
        return None
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
        value = data.get("layers", data.get("copperLayers"))
        if value is None:
            return None
        layers = int(value)
        return layers if 2 <= layers <= 6 else None
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return None


def _case_gap(case: Path) -> int:
    """允许案例自己定器件最小间距：小板需要更紧，大板可以更松。"""
    config = case / "eda.json"
    if config.exists():
        try:
            value = json.loads(config.read_text(encoding="utf-8")).get("gapMil")
            if isinstance(value, (int, float)) and value > 0:
                return int(value)
        except (OSError, json.JSONDecodeError):
            pass
    return GAP_MIL


def _edge_refs(case: Path) -> list:
    """贴板边接口器件：显式 eda.json edgeRefs + 自动识别的连接器（layoutRules.autoEdgeConnectors）。

    写法：字符串（按几何自动判方向）或 {"ref": ..., "side": "top|bottom|left|right"}
    显式指定方向/显式 edgeRefs 优先；自动连接器可用 layoutRules.connectorSides 指定朝向。
    """
    out: list = []
    config = case / "eda.json"
    if config.exists():
        try:
            data = json.loads(config.read_text(encoding="utf-8"))
            raw = data.get("edgeRefs") or []
            for item in raw:
                if isinstance(item, str):
                    out.append(item)
                elif isinstance(item, dict) and item.get("ref"):
                    out.append({"ref": str(item["ref"]), "side": str(item.get("side") or "")})
        except (OSError, json.JSONDecodeError):
            pass
    try:
        auto = compute_auto_edge_refs(case)
    except Exception:  # noqa: BLE001 - 自动识别失败不影响显式配置
        auto = []
    existing = {
        str(item) if isinstance(item, str) else str(item.get("ref") or "")
        for item in out
    }
    for item in auto:
        ref = str(item) if isinstance(item, str) else str(item.get("ref") or "")
        if ref and ref not in existing:
            out.append(item)
            existing.add(ref)
    return out


def _prepare_js(
    board_mm: tuple[float, float],
    gap: int | None = None,
    order: list[str] | None = None,
    via_pads: list[str] | None = None,
    edge_refs: list[str] | None = None,
    layout_plan: dict | None = None,
    layers: int | None = None,
) -> str:
    width_mil = round(board_mm[0] * MM_TO_MIL, 1)
    height_mil = round(board_mm[1] * MM_TO_MIL, 1)
    return (
        PREPARE_JS
        .replace("__BOARD_W__", repr(width_mil))
        .replace("__BOARD_H__", repr(height_mil))
        .replace("__MARGIN__", str(MARGIN_MIL))
        .replace("__GAP__", str(gap if gap is not None else GAP_MIL))
        .replace("__ORDER__", json.dumps(order or [], ensure_ascii=False))
        .replace("__VIA_PADS__", json.dumps(via_pads or [], ensure_ascii=False))
        .replace("__EDGE_REFS__", json.dumps(edge_refs or [], ensure_ascii=False))
        .replace("__LAYOUT_PLAN__", json.dumps(layout_plan or {}, ensure_ascii=False))
        .replace("__LAYERS__", "null" if layers is None else str(int(layers)))
    )


def _route_js(nets: list[str]) -> str:
    classes = [
        {"name": "PWR", "nets": [n for n in nets if n not in ("GND",)], "width": 12, "priority": 20},
        {"name": "GND", "nets": ["GND"] if "GND" in nets else [], "width": 12, "priority": 10},
    ]
    classes = [c for c in classes if c["nets"]]
    return ROUTE_JS.replace("__CLASSES__", json.dumps(classes, ensure_ascii=False))


def _stitch_js(via_pads: list[str], nets: list[str]) -> str:
    classes = [
        {"name": "PWR", "nets": [n for n in nets if n != "GND"], "width": 12, "priority": 20},
        {"name": "GND", "nets": ["GND"] if "GND" in nets else [], "width": 12, "priority": 10},
    ]
    classes = [c for c in classes if c["nets"]]
    return (VIA_STITCH_JS
            .replace("__VIA_PADS__", json.dumps(via_pads, ensure_ascii=False))
            .replace("__CLASSES__", json.dumps(classes, ensure_ascii=False)))


def _finish_js(out_dir: Path) -> str:
    return FINISH_JS.replace("__OUTDIR__", out_dir.as_posix() + "/")


def run(
    case_dir: str | Path,
    session: str | None = None,
    *,
    board_mm: tuple[float, float] | None = None,
    out_dir: str | Path | None = None,
    timeout_ms: int = 900_000,
    slot_fix: bool = False,
    layout_rules: bool | None = None,
) -> dict:
    """跑完整条 PCB 链路，返回汇总（也写进 case_dir/out/pcb-report.json）。

    layout_rules=None 跟随 eda.json 的 layoutRules.enabled；False 本次强制关闭（对照实验）；
    True 本次强制启用。
    """
    case = Path(case_dir).resolve()
    size = board_mm or board_from_ir(case)
    target = Path(out_dir) if out_dir else case / "out"
    target.mkdir(parents=True, exist_ok=True)
    session = resolve_session(session, _declared_project(case))
    _assert_project_matches(case, session)

    stages: list[StageResult] = []
    gap_mil = _case_gap(case)
    copper_layers = _copper_layers(case)
    layout_plan = build_layout_plan(case, enabled_override=layout_rules)

    prepared = _prepare_with_retry(
        session, size, timeout_ms, gap_mil, _module_order(case), _via_pads(case), _edge_refs(case),
        layout_plan, copper_layers,
    )
    stages.append(StageResult("prepare", True, prepared))

    nets = power_nets(case)
    routed = run_invoke(session, _route_js(nets), timeout_ms=timeout_ms)
    stages.append(StageResult("route", True, routed))

    # 中心焊盘打过孔 + KEEP 补布。
    # 必须放在布线之后：REMOVE 模式会把刚放的过孔一起清掉。
    via_pads = _via_pads(case)
    if via_pads:
        stitched = run_invoke(session, _stitch_js(via_pads, nets), timeout_ms=timeout_ms)
        stages.append(StageResult("stitch", True, stitched))
        routed = {
            **routed,
            "ratlines": stitched.get("ratlines", routed.get("ratlines")),
            "tracks": stitched.get("tracks", routed.get("tracks")),
            "vias": stitched.get("vias", routed.get("vias")),
            "viaPads": stitched.get("viaPads"),
        }

    # 槽区绕行：EDA 的自动布线器不避让槽区（Slot Region），穿槽会被 DRC 判为非法。
    # 这里按 DRC 反馈迭代地把越线走线改成绕行，作为固定阶段跑，不针对某个案例。
    # 默认不跑：实测「删线+重建折线」会让 EDA 在相交处原生分割走线，删不回原状，
    # 三次尝试分别是 2→3、2→2、2→37（37 那次回退也修不回来）。要用必须显式开 --slot-fix。
    if slot_fix:
        slot_fixed = run_invoke(session, SLOTFIX_JS, timeout_ms=timeout_ms)
        stages.append(StageResult("slotfix", True, slot_fixed))
    else:
        slot_fixed = {"skipped": "disabled（槽区绕行默认关闭，见 docs/probes/LAYER-PROBE-G4-1.md）"}

    # saveFileToFileSystem 不能覆盖已有文件（会返回 false），先清掉再导
    for name in ("Gerber.zip", "BOM.csv", "PickAndPlace.csv", "Netlist.net"):
        stale = target / name
        if stale.exists():
            stale.unlink()
    finished = run_invoke(session, _finish_js(target), timeout_ms=timeout_ms)
    stages.append(StageResult("finish", True, finished))

    report = {
        "case": case.name,
        "projectName": prepared.get("projectName"),
        "pcbName": prepared.get("pcbName"),
        "pcbUuid": prepared.get("pcbUuid"),
        "sessionId": session,
        "sourceSchematic": prepared.get("sourceSchematic"),
        "grid": prepared.get("grid"),
        "edgePlacement": prepared.get("edge"),
        "justified": prepared.get("justified"),
        "boardMm": list(size),
        "components": prepared.get("components"),
        "utilizationPct": prepared.get("utilization"),
        "tracks": routed.get("tracks"),
        "vias": routed.get("vias"),
        "ratlines": routed.get("ratlines"),
        "routeState": routed.get("state"),
        "drc": finished.get("drc"),
        "drcByType": finished.get("drcByType"),
        "slotRegions": prepared.get("slotRegions") or [],
        "slotViolations": finished.get("slotViolations") or [],
        "files": finished.get("files"),
        "gapMil": gap_mil,
        "layers": prepared.get("copperLayers") or copper_layers,
        "slotFix": slot_fixed,
        "layoutPlan": layout_plan.get("summary"),
        "layoutRules": prepared.get("layoutRules"),
        "stages": [{"name": s.name, "ok": s.ok} for s in stages],
    }
    report["pass"] = report["ratlines"] == 0 and report["drc"] == 0
    report["experienceRecorded"] = False
    if (
        os.environ.get("WB_NO_EXPERIENCE") != "1"
        and layout_plan.get("enabled")
        and (case / "eda.json").exists()
    ):
        try:
            refs = [comp.ref for comp in IR.load(case / "ir.json").components] if (case / "ir.json").exists() else []
            exp_mod.record_pcb_layout(case.name, refs, layout_plan, report)
            report["experienceRecorded"] = True
        except Exception:  # noqa: BLE001 - 经验落盘失败不影响 PCB 结果
            report["experienceRecorded"] = False
    (case / "out").mkdir(parents=True, exist_ok=True)
    (case / "out" / "pcb-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report
