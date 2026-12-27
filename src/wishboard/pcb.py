"""PCB 流水线：导入变更 → 布局 → 布线 → DRC → 导出制造文件。

三段式：prepare / route / finish。每段是一次独立 invoke，失败能定位到具体阶段，
不会出现"跑了两分钟最后告诉你失败了但不知道在哪一步"。
"""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import experience as exp_mod
from . import impedance as imp_mod
from .eda import run_invoke
from .ir import IR
from .pcb_layout import build_layout_plan, compute_auto_edge_refs, compute_edge_layout, compute_mounting_holes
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
const DIFF_PAIRS = __DIFF_PAIRS__;
var MH_CFG = __MOUNTING_HOLES__;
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
    try {
      const al = await eda.pcb_Layer.getAllLayers() || [];
      out.enabledCopperLayers = al.filter(function (l) { return l.type === 'SIGNAL' && l.layerStatus === 1; }).map(function (l) { return l.id; });
    } catch (e) {}
  } catch (e) { out.copperLayersErr = String(e && e.message || e).slice(0, 80); }
}

// 1) 从原理图导入
out.imported = await eda.pcb_Document.importChanges(null, true);
await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('wb' + Math.random(), 2000, r); });

// 1a) 差分对创建（必须等网表导入完成）与物理叠层读取
out.diffPairResults = [];
try {
  const exRaw = await eda.pcb_Drc.getAllDifferentialPairs() || [];
  const exList = Array.isArray(exRaw) ? exRaw : Object.values(exRaw);
  for (const dp of DIFF_PAIRS) {
    const found = exList.find(function (x) {
      return String(x.name || '') === String(dp.name) || (String(x.positiveNet || '') === String(dp.positive) && String(x.negativeNet || '') === String(dp.negative));
    });
    if (found) {
      out.diffPairResults.push({ name: dp.name, ok: true, existing: true, positiveNet: String(found.positiveNet || dp.positive), negativeNet: String(found.negativeNet || dp.negative) });
      continue;
    }
    let ok = false, err = '';
    try { ok = !!(await eda.pcb_Drc.createDifferentialPair(String(dp.name), String(dp.positive), String(dp.negative))); } catch (e) { err = String(e && e.message || e).slice(0, 120); }
    out.diffPairResults.push({ name: dp.name, ok: ok, existing: false, positiveNet: dp.positive, negativeNet: dp.negative, err: err || undefined });
  }
  const afterRaw = await eda.pcb_Drc.getAllDifferentialPairs() || [];
  const afterList = Array.isArray(afterRaw) ? afterRaw : Object.values(afterRaw);
  out.differentialPairs = afterList.map(function (x) { return { name: String(x.name || ''), positiveNet: String(x.positiveNet || ''), negativeNet: String(x.negativeNet || '') }; });
} catch (e) { out.diffPairErr = String(e && e.message || e).slice(0, 160); out.differentialPairs = []; }
try {
  const st = await eda.pcb_Layer.getStackup();
  out.stackup = {
    totalThickness: st.totalThickness, unit: st.unit,
    layers: (st.layers || []).map(function (l) { return { name: l.name || l.layerName || '', kind: l.kind || '', thickness: l.thickness, material: l.material || null, zIndex: l.zIndex }; })
  };
} catch (e) { out.stackupErr = String(e && e.message || e).slice(0, 120); }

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

// 3b) IR 显式旋转（Component.rotation）：在校验/包围盒之前统一应用，保证构尺寸与后续避让一致
const COMP_ROT = (LAYOUT && LAYOUT.rotations) ? LAYOUT.rotations : {};
const rotSleep = function (ms) { return new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('cr' + Math.random(), ms, r); }); };
if (COMP_ROT && Object.keys(COMP_ROT).length) {
  const rotIds = await eda.pcb_PrimitiveComponent.getAllPrimitiveId() || [];
  for (const rid of rotIds) {
    let rc = null;
    try { rc = await eda.pcb_PrimitiveComponent.get(rid); } catch (e) { rc = null; }
    if (!rc) continue;
    const rref = String(rc.designator || '');
    if (!(rref in COMP_ROT)) continue;
    try {
      await eda.pcb_PrimitiveComponent.modify(rid, { rotation: Number(COMP_ROT[rref]) });
      await rotSleep(100);
    } catch (e) {}
  }
}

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
const sortComps = function (useCluster) {
  comps.sort(function (a, b) {
    var conA = CONN_RE2.test(a.ref), conB = CONN_RE2.test(b.ref);
    if (conA && conB) {
      var pca = prio.indexOf(a.ref), pcb2 = prio.indexOf(b.ref);
      if (pca !== pcb2) return (pca < 0 ? 99 : pca) - (pcb2 < 0 ? 99 : pcb2);
      return (b.w * b.h) - (a.w * a.h);
    }
    if (conA !== conB) return conA ? -1 : 1;
    var ca = useCluster ? clusterIndex[a.ref] : undefined, cb = useCluster ? clusterIndex[b.ref] : undefined;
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
};
sortComps(true);

// 6) 布局：能切出统一格子就网格均分，否则分行 + 两端对齐（把空余摊开）
const INNER_W = W - 2 * __MARGIN__;
const INNER_H = H - 2 * __MARGIN__;
var maxW = 0, maxH = 0;
for (var bi = 0; bi < comps.length; bi++) {
  if (comps[bi].w > maxW) maxW = comps[bi].w;
  if (comps[bi].h > maxH) maxH = comps[bi].h;
}
var centers = {};
var gridBottom = null;
var gridFits = false, cols = 1, rows = 1, cellW = 0, cellH = 0;
var rowsData = null, totalH = 0, gapY = 0;
var triedLegacyOrder = false;
while (true) {
  var n = comps.length;
  cols = Math.max(1, Math.round(Math.sqrt(n * INNER_W / INNER_H)));
  rows = Math.ceil(n / cols);
  cellW = INNER_W / cols; cellH = INNER_H / rows;
  while ((cellW < maxW || cellH < maxH) && cols > 1) {
    cols -= 1;
    rows = Math.ceil(n / cols);
    cellW = INNER_W / cols;
    cellH = INNER_H / rows;
  }
  gridFits = (cellW >= maxW && cellH >= maxH);
  rowsData = null;
  if (!gridFits) {
    rowsData = [];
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
    totalH = 0;
    for (var ri = 0; ri < rowsData.length; ri++) totalH += rowsData[ri].height;
    var needH = totalH + __GAP__ * (rowsData.length - 1);
    if (needH > INNER_H + 0.5 && !triedLegacyOrder && LAYOUT && LAYOUT.enabled && CLUSTER_ORDER.length) {
      // 智能聚类顺序在紧凑板上导致行高溢出时，回退到模块顺序/面积排序重算，避免器件越出板框
      triedLegacyOrder = true;
      out.layoutFallback = 'row-overflow';
      sortComps(false);
      continue;
    }
  }
  break;
}
out.layoutFallback = out.layoutFallback || null;
out.grid = { used: gridFits, cols: cols, rows: rows, cellW: Math.round(cellW), cellH: Math.round(cellH) };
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
  var freeY = INNER_H - totalH - __GAP__ * (rowsData.length - 1);
  gapY = rowsData.length > 1 ? Math.max(__GAP__, freeY / (rowsData.length - 1)) : 0;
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

// 6b) 主高速 IC 居中（自动布局默认：差分器件扇出目标放到板中心，再让避让步骤清出通道）
const PRIMARY_REF = (LAYOUT && LAYOUT.primaryTarget) ? String(LAYOUT.primaryTarget) : '';
if (PRIMARY_REF) {
  const pcomp = comps.find(function (c) { return c.ref === PRIMARY_REF; });
  const pctr = centers[PRIMARY_REF];
  if (pcomp && pctr) {
    const ptx = Math.max(__MARGIN__ + pcomp.w / 2, Math.min(W - __MARGIN__ - pcomp.w / 2, W / 2));
    const pty = Math.max(__MARGIN__ + pcomp.h / 2, Math.min(H - __MARGIN__ - pcomp.h / 2, H / 2));
    try {
      await eda.pcb_PrimitiveComponent.modify(pcomp.id, { x: ptx - pcomp.ox, y: pty - pcomp.oy });
      centers[PRIMARY_REF] = { x: ptx, y: pty };
      out.primaryCentered = { ref: PRIMARY_REF, x: Math.round(ptx), y: Math.round(pty) };
    } catch (e) {}
  }
}

// 7) 接口类器件贴板边、开口朝外（配置来自 eda.json 的 edgeRefs）
const EDGE_REFS = __EDGE_REFS__;
var edgeBoxes = [];
if (EDGE_REFS.length) {
  out.edge = [];
  const edgeWait = function (ms) { return new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('eq' + Math.random(), ms, r); }); };
  const centeredSides = { top: [], bottom: [], left: [], right: [] };
  for (const entry of EDGE_REFS) {
    if (typeof entry !== 'object' || !entry || !entry.center) continue;
    const cside = String(entry.side || '');
    const cref = String(entry.ref || '');
    if (centeredSides[cside] && cref && centeredSides[cside].indexOf(cref) < 0) centeredSides[cside].push(cref);
  }
  for (const entry of EDGE_REFS) {
    const ref = (typeof entry === 'string') ? entry : String(entry.ref || '');
    const forced = (typeof entry === 'string') ? '' : String(entry.side || '');
    const forcedRot = (typeof entry === 'object' && entry && typeof entry.rotation === 'number' && isFinite(entry.rotation)) ? Number(entry.rotation) : null;
    const it = comps.find(function (c) { return c.ref === ref; });
    if (!it) { out.edge.push({ ref: ref, err: 'NOT_FOUND' }); continue; }
    if (forcedRot !== null) {
      try { await eda.pcb_PrimitiveComponent.modify(it.id, { rotation: forcedRot }); await edgeWait(120); } catch (e) {}
    }
    var cb = null;
    try { cb = await eda.pcb_Primitive.getPrimitivesBBox([it.id]); } catch (e) { cb = null; }
    if (!cb || !isFinite(cb.minX)) { out.edge.push({ ref: ref, err: 'NO_BBOX' }); continue; }
    const cw = cb.maxX - cb.minX, ch = cb.maxY - cb.minY;
    it.w = cw; it.h = ch;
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
    const wantCenter = (typeof entry === 'object' && entry && !!entry.center);
    const cgroup = centeredSides[side] || [];
    const ci = cgroup.indexOf(ref), cn = cgroup.length;
    if (side === 'top') { ncy = H - INSET - ch / 2; ncx = wantCenter ? (cn > 1 ? W * (ci + 1) / (cn + 1) : W / 2) : cx0; ncx = cl(ncx, INSET + cw / 2, W - INSET - cw / 2); }
    if (side === 'bottom') { ncy = INSET + ch / 2; ncx = wantCenter ? (cn > 1 ? W * (ci + 1) / (cn + 1) : W / 2) : cx0; ncx = cl(ncx, INSET + cw / 2, W - INSET - cw / 2); }
    if (side === 'left') { ncx = INSET + cw / 2; ncy = wantCenter ? (cn > 1 ? H * (ci + 1) / (cn + 1) : H / 2) : cy0; ncy = cl(ncy, INSET + ch / 2, H - INSET - ch / 2); }
    if (side === 'right') { ncx = W - INSET - cw / 2; ncy = wantCenter ? (cn > 1 ? H * (ci + 1) / (cn + 1) : H / 2) : cy0; ncy = cl(ncy, INSET + ch / 2, H - INSET - ch / 2); }
    const c = await eda.pcb_PrimitiveComponent.get(it.id);
    await eda.pcb_PrimitiveComponent.modify(it.id, { x: c.x + (ncx - cx0), y: c.y + (ncy - cy0) });
    centers[ref] = { x: ncx, y: ncy };
    try {
      const nb = await eda.pcb_Primitive.getPrimitivesBBox([it.id]);
      if (nb && isFinite(nb.minX)) edgeBoxes.push({ ref: ref, x0: nb.minX, y0: nb.minY, x1: nb.maxX, y1: nb.maxY });
    } catch (e) {}
    out.edge.push({ ref: ref, side: side, auto: auto, forced: forced || null, rotation: forcedRot === null ? null : forcedRot, margins: margins, moved: [Math.round(ncx - cx0), Math.round(ncy - cy0)] });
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
// 9b) 障碍避让：贴边连接器/安装孔/差分器件扇出通道占用后，把冲突的非连接器器件挪到最近空位
out.obstacleAvoid = { moved: 0, fallback: 0, items: [] };
if (Math.max(W, H) > 0) {
  const edgeSet = {};
  for (const e of (out.edge || [])) { if (e && e.ref) edgeSet[String(e.ref)] = true; }
  const obsBoxes = edgeBoxes.slice();
  for (const mh of (MH_CFG || [])) {
    const mx = Number(mh.xMm) * 39.3700787402, my = Number(mh.yMm) * 39.3700787402;
    const mr = Number(mh.padMm) * 39.3700787402 / 2 + 24;
    if (isFinite(mx) && isFinite(my) && isFinite(mr)) obsBoxes.push({ ref: String(mh.padNumber || 'MH'), x0: mx - mr, y0: my - mr, x1: mx + mr, y1: my + mr });
  }
  const haloBoxes = [];
  const FANOUT_TARGETS = (LAYOUT && Array.isArray(LAYOUT.fanoutTargets)) ? LAYOUT.fanoutTargets.map(String) : [];
  const FANOUT_KEEP = Number((LAYOUT && LAYOUT.config && LAYOUT.config.fanoutKeepoutMil) || 0);
  const fanoutSet = {};
  for (const fr of FANOUT_TARGETS) fanoutSet[fr] = true;
  if (FANOUT_KEEP > 0) {
    for (const fr of FANOUT_TARGETS) {
      const fc = comps.find(function (c) { return c.ref === fr; });
      const ct = centers[fr];
      if (fc && ct) {
        haloBoxes.push({ ref: fr, x0: ct.x - fc.w / 2 - FANOUT_KEEP, y0: ct.y - fc.h / 2 - FANOUT_KEEP,
          x1: ct.x + fc.w / 2 + FANOUT_KEEP, y1: ct.y + fc.h / 2 + FANOUT_KEEP });
      }
    }
  }
  if (obsBoxes.length || haloBoxes.length) {
    const abHit = function (a, b, clear) { return !(a.x1 + clear <= b.x0 || b.x1 + clear <= a.x0 || a.y1 + clear <= b.y0 || b.y1 + clear <= a.y0); };
    const aRectOf = function (cc) {
      const ct = centers[cc.ref];
      if (!ct) return null;
      return { ref: cc.ref, x0: ct.x - cc.w / 2, y0: ct.y - cc.h / 2, x1: ct.x + cc.w / 2, y1: ct.y + cc.h / 2 };
    };
    const aConflict = function (rect, ref) {
      for (const ob of obsBoxes) { if (ob.ref && ob.ref === ref) continue; if (abHit(rect, ob, 30)) return 'obstacle:' + String(ob.ref || ''); }
      if (!fanoutSet[ref] && !edgeSet[ref]) {
        for (const hb of haloBoxes) { if (hb.ref === ref) continue; if (abHit(rect, hb, 0)) return 'fanout:' + String(hb.ref || ''); }
      }
      return '';
    };
    const aMoveOne = async function (cc, why) {
      const r0 = aRectOf(cc);
      if (!r0) return false;
      const origCx = (r0.x0 + r0.x1) / 2, origCy = (r0.y0 + r0.y1) / 2;
      const others = [];
      for (const oc of comps) {
        if (oc.ref === cc.ref || edgeSet[oc.ref]) continue;
        const or = aRectOf(oc); if (or) others.push(or);
      }
      let best = null, bestD = Infinity;
      const step = 20;
      for (let cy = __MARGIN__ + cc.h / 2; cy <= H - __MARGIN__ - cc.h / 2 + 0.01; cy += step) {
        for (let cx = __MARGIN__ + cc.w / 2; cx <= W - __MARGIN__ - cc.w / 2 + 0.01; cx += step) {
          const cand = { ref: cc.ref, x0: cx - cc.w / 2, y0: cy - cc.h / 2, x1: cx + cc.w / 2, y1: cy + cc.h / 2 };
          if (aConflict(cand, cc.ref)) continue;
          let hitOther = false;
          for (const or of others) { if (abHit(cand, or, 30)) { hitOther = true; break; } }
          if (hitOther) continue;
          const d = (cx - origCx) * (cx - origCx) + (cy - origCy) * (cy - origCy);
          if (d < bestD) { bestD = d; best = { x: cx, y: cy }; }
        }
      }
      if (!best) return false;
      try {
        await eda.pcb_PrimitiveComponent.modify(cc.id, { x: best.x - cc.ox, y: best.y - cc.oy });
        centers[cc.ref] = { x: best.x, y: best.y };
        out.obstacleAvoid.moved++;
        out.obstacleAvoid.items.push({ ref: cc.ref, why: why, from: [Math.round(origCx), Math.round(origCy)], to: [Math.round(best.x), Math.round(best.y)] });
        return true;
      } catch (e) { return false; }
    };
    for (const cc of comps) {
      if (edgeSet[cc.ref]) continue;
      const rect = aRectOf(cc);
      if (!rect) continue;
      const why = aConflict(rect, cc.ref);
      if (!why) continue;
      const okMove = await aMoveOne(cc, why);
      if (!okMove) {
        out.obstacleAvoid.fallback++;
        out.obstacleAvoid.items.push({ ref: cc.ref, why: why, ok: false });
      }
    }
  }
}

out.layoutRules = {
  enabled: !!(LAYOUT && LAYOUT.enabled),
  clusters: (LAYOUT && LAYOUT.clusters) ? LAYOUT.clusters.length : 0,
  near: out.near,
  separation: out.separation,
  fallback: out.layoutFallback || null,
};

// 10) 显式摆位覆盖（eda.json fixedPlacement：mm、板左下角为原点、按器件外框中心定位；rotation 为 EDA 旋转角度）
const FIXED = __FIXED_PLACEMENT__;
out.fixedPlacement = [];
if (FIXED && Object.keys(FIXED).length) {
  const FP_MM = 39.3700787402;
  const fpSleep = function (ms) { return new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('fpl' + Math.random(), ms, r); }); };
  for (const fref of Object.keys(FIXED)) {
    const fp = FIXED[fref] || {};
    const fit = comps.find(function (c) { return c.ref === fref; });
    if (!fit) { out.fixedPlacement.push({ ref: fref, err: 'NOT_FOUND' }); continue; }
    const xm = Number(fp.xMm), ym = Number(fp.yMm);
    if (!isFinite(xm) || !isFinite(ym)) { out.fixedPlacement.push({ ref: fref, err: 'BAD_COORD' }); continue; }
    try {
      if (typeof fp.rotation === 'number' && isFinite(fp.rotation)) {
        await eda.pcb_PrimitiveComponent.modify(fit.id, { rotation: fp.rotation });
        await fpSleep(120);
      }
      const bb1 = await eda.pcb_Primitive.getPrimitivesBBox([fit.id]);
      if (!bb1 || !isFinite(bb1.minX)) throw new Error('NO_BBOX');
      const c1 = await eda.pcb_PrimitiveComponent.get(fit.id);
      const tx = xm * FP_MM, ty = ym * FP_MM;
      const fdx = tx - (bb1.minX + bb1.maxX) / 2, fdy = ty - (bb1.minY + bb1.maxY) / 2;
      await eda.pcb_PrimitiveComponent.modify(fit.id, { x: c1.x + fdx, y: c1.y + fdy });
      await fpSleep(80);
      const bb2 = await eda.pcb_Primitive.getPrimitivesBBox([fit.id]);
      centers[fref] = { x: (bb2.minX + bb2.maxX) / 2, y: (bb2.minY + bb2.maxY) / 2 };
      fit.w = bb2.maxX - bb2.minX; fit.h = bb2.maxY - bb2.minY;
      out.fixedPlacement.push({
        ref: fref, xMm: xm, yMm: ym, rotation: Number(fp.rotation || 0),
        x: Math.round((bb2.minX + bb2.maxX) / 2), y: Math.round((bb2.minY + bb2.maxY) / 2),
      });
    } catch (e) { out.fixedPlacement.push({ ref: fref, err: String(e && e.message || e).slice(0, 80) }); }
  }
}

// 11) 机械安装孔（非 BOM 焊盘孔：layer 12 通孔金属化焊环，net 默认空避免新增飞线）
const MHOLES = MH_CFG;
out.mountingHoles = [];
if (MHOLES && MHOLES.length) {
  const MH_MM = 39.3700787402;
  try {
    const oldPads = await eda.pcb_PrimitivePad.getAll() || [];
    for (const op of oldPads) {
      const opn = String(op.padNumber || '');
      if (opn.indexOf('MH') === 0) { try { await eda.pcb_PrimitivePad.delete(String(op.primitiveId || '')); } catch (e2) {} }
    }
  } catch (e) {}
  const mhSmp = { topSolderMask: 2, bottomSolderMask: 2, topPasteMask: 0, bottomPasteMask: 0 };
  for (let mhi = 0; mhi < MHOLES.length; mhi++) {
    const mh = MHOLES[mhi] || {};
    const mhNum = String(mh.padNumber || ('MH' + (mhi + 1)));
    try {
      const cr = await eda.pcb_PrimitivePad.create(
        12, mhNum,
        Number(mh.xMm) * MH_MM, Number(mh.yMm) * MH_MM, 0,
        ['ELLIPSE', Number(mh.padMm) * MH_MM, Number(mh.padMm) * MH_MM],
        String(mh.net || ''),
        ['ROUND', Number(mh.holeMm) * MH_MM],
        0, 0, 0, true, 0, [], mhSmp, null, false
      );
      out.mountingHoles.push({
        id: cr && cr.getState_PrimitiveId ? cr.getState_PrimitiveId() : '',
        padNumber: mhNum, xMm: Number(mh.xMm), yMm: Number(mh.yMm),
        holeMm: Number(mh.holeMm), padMm: Number(mh.padMm),
      });
    } catch (e) { out.mountingHoles.push({ padNumber: mhNum, err: String(e && e.message || e).slice(0, 80) }); }
  }
}

// 12) 布局预检：避免把重叠/越界/扇出阻塞/连接器或安装孔失败拖进昂贵的自动布线阶段
out.layoutPrecheck = { ok: true, overlaps: [], outOfBoard: [], fanoutBlocked: [], edgeErrors: [], holeErrors: [] };
try {
  const finalBoxes = [];
  for (const pc of comps) {
    const ct = centers[pc.ref];
    if (!ct) continue;
    const w2 = Number(pc.w) || 0, h2 = Number(pc.h) || 0;
    const bx = { ref: pc.ref, x0: ct.x - w2 / 2, y0: ct.y - h2 / 2, x1: ct.x + w2 / 2, y1: ct.y + h2 / 2 };
    finalBoxes.push(bx);
    if (bx.x0 < -1 || bx.y0 < -1 || bx.x1 > W + 1 || bx.y1 > H + 1) out.layoutPrecheck.outOfBoard.push(pc.ref);
  }
  for (let i = 0; i < finalBoxes.length; i++) {
    for (let j = i + 1; j < finalBoxes.length; j++) {
      const a = finalBoxes[i], b = finalBoxes[j];
      if (a.x0 < b.x1 - 2 && a.x1 > b.x0 + 2 && a.y0 < b.y1 - 2 && a.y1 > b.y0 + 2) {
        out.layoutPrecheck.overlaps.push([a.ref, b.ref]);
      }
    }
  }
  const prTargets = (LAYOUT && Array.isArray(LAYOUT.fanoutTargets)) ? LAYOUT.fanoutTargets.map(String) : [];
  const prKeep = Number((LAYOUT && LAYOUT.config && LAYOUT.config.fanoutKeepoutMil) || 0);
  if (prKeep > 0) {
    const prSet = {};
    for (const tr of prTargets) prSet[tr] = true;
    for (const fbx of finalBoxes) {
      if (!prSet[fbx.ref]) continue;
      const hx0 = fbx.x0 - prKeep, hy0 = fbx.y0 - prKeep, hx1 = fbx.x1 + prKeep, hy1 = fbx.y1 + prKeep;
      for (const obx of finalBoxes) {
        if (prSet[obx.ref]) continue;
        if (obx.x0 < hx1 - 2 && obx.x1 > hx0 + 2 && obx.y0 < hy1 - 2 && obx.y1 > hy0 + 2) {
          out.layoutPrecheck.fanoutBlocked.push(obx.ref);
        }
      }
    }
  }
  for (const ee of (out.edge || [])) { if (ee && ee.err) out.layoutPrecheck.edgeErrors.push(ee.ref + ':' + ee.err); }
  for (const mh of (out.mountingHoles || [])) { if (mh && mh.err) out.layoutPrecheck.holeErrors.push(String(mh.padNumber || '') + ':' + mh.err); }
  out.layoutPrecheck.ok = out.layoutPrecheck.overlaps.length === 0 && out.layoutPrecheck.outOfBoard.length === 0
    && out.layoutPrecheck.fanoutBlocked.length === 0 && out.layoutPrecheck.edgeErrors.length === 0
    && out.layoutPrecheck.holeErrors.length === 0;
} catch (e) { out.layoutPrecheckErr = String(e && e.message || e).slice(0, 100); }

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
const PAIR_CFG = __PAIR_CLASSES__;
const pairClasses = PAIR_CFG.map(function (p) { return { name: p.name, pairs: p.pairs, width: p.width, gap: p.gap, guard: p.guard, layers: (_sigLayers.length ? _sigLayers : [1, 2]) }; });
const job = await eda.pcb_Document.startAutoRouting({
  optimization: EPCB_AutoRoutingOptimization.ULTRA_FAST,
  existingPrimitiveMode: EPCB_AutoRoutingExistingPrimitiveMode.KEEP,
  engineConfig: {
    layers: _routeLayers,
    classes: __CLASSES__,
    pairClasses: pairClasses,
    pair: __PAIR_OPTIONS__,
    rules: __ROUTE_RULES__,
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
const PAIR_CFG = __PAIR_CLASSES__;
const pairClasses = PAIR_CFG.map(function (p) { return { name: p.name, pairs: p.pairs, width: p.width, gap: p.gap, guard: p.guard, layers: (_sigLayers.length ? _sigLayers : [1, 2]) }; });
const ROUTE_TIMEOUT_MS = __ROUTE_TIMEOUT_MS__;
const ROUTE_STALL_MS = __ROUTE_STALL_MS__;
const routeSleep = function (ms) { return new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('wr' + Math.random(), ms, r); }); };
const job = await eda.pcb_Document.startAutoRouting({
  optimization: EPCB_AutoRoutingOptimization.ULTRA_FAST,
  existingPrimitiveMode: EPCB_AutoRoutingExistingPrimitiveMode.REMOVE,
  engineConfig: {
    layers: _routeLayers,
    classes: __CLASSES__,
    pairClasses: pairClasses,
    pair: __PAIR_OPTIONS__,
    rules: __ROUTE_RULES__,
  },
});
out.jobId = job && job.jobId ? String(job.jobId) : '';
var status = null;
const routeStart = Date.now();
let lastChange = routeStart, lastProgress = -1, lastLogCount = -1;
for (var i = 0; i < 700; i++) {
  status = await eda.pcb_Document.getAutoJobStatus(job.jobId);
  var st = String((status && (status.state || status.status)) || '');
  if (/done|finish|complete|success|fail|error|cancel/i.test(st)) break;
  var logCount = lastLogCount;
  try {
    const lg = await eda.pcb_Document.getAutoJobLog(job.jobId);
    const logs = (lg && lg.logs) || [];
    logCount = logs.length;
    if (logs.length) out.lastLog = String(logs[logs.length - 1].message || '');
  } catch (e) {}
  const prog = (status && typeof status.progress === 'number') ? status.progress : lastProgress;
  if (prog !== lastProgress || logCount !== lastLogCount) {
    lastProgress = prog; lastLogCount = logCount; lastChange = Date.now();
  }
  const nowMs = Date.now();
  const elapsed = nowMs - routeStart;
  const silent = nowMs - lastChange;
  const timedOut = elapsed >= ROUTE_TIMEOUT_MS;
  const stalled = ROUTE_STALL_MS > 0 && silent >= ROUTE_STALL_MS;
  if (timedOut || stalled) {
    out.watchdog = { timedOut: timedOut, stalled: stalled, elapsedMs: elapsed, silentMs: silent, progress: prog, logCount: logCount };
    try { out.canceled = !!(await eda.pcb_Document.cancelAutoJob(job.jobId)); } catch (e) { out.cancelErr = String(e && e.message || e).slice(0, 100); }
    status = { state: 'canceled-watchdog', progress: prog };
    break;
  }
  await routeSleep(2000);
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
const out = { applied: [], created: [], createdVias: [], deleted: [], skipped: [], unsupported: {} };
const sleep = function (ms) { return new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('sf' + Math.random(), ms, r); }); };
let __info = null;
for (let __i = 0; __i < 30; __i++) { __info = await eda.dmt_Project.getCurrentProjectInfo(); if (__info && __info.uuid) break; await sleep(500); }
if (__info && __info.uuid) { try { await eda.dmt_Project.waitForReady(__info.uuid, 30000); } catch (e) {} }
const __pcbs = await eda.dmt_Pcb.getAllPcbsInfo() || [];
if (__pcbs.length) { try { await eda.dmt_EditorControl.openDocument(__pcbs[0].uuid); await eda.dmt_EditorControl.waitForDocumentReady(__pcbs[0].uuid, 30000); await sleep(300); } catch (e) {} }
const drc = async function (warm) {
  if (warm) { try { await eda.pcb_Drc.checkDetailed({}); } catch (e) {} await sleep(2000); }
  let d = {}; try { d = await eda.pcb_Drc.checkDetailed({}) || {}; } catch (e) { d = {}; }
  return (d.issues || d.violations) || [];
};
const isSlot = function (it) {
  const t = String(it.obj1Type || '') + ' ' + String(it.obj2Type || '') + ' ' + String(it.ruleName || '');
  return /slot/i.test(t);
};
const segHitsBox = function (x1, y1, x2, y2, b) {
  const eps = 0.2;
  const xmin = b.minX + eps, xmax = b.maxX - eps, ymin = b.minY + eps, ymax = b.maxY - eps;
  if (xmin >= xmax || ymin >= ymax) return false;
  let t0 = 0, t1 = 1;
  const dx = x2 - x1, dy = y2 - y1;
  const p = [-dx, dx, -dy, dy];
  const q = [x1 - xmin, xmax - x1, y1 - ymin, ymax - y1];
  for (let i = 0; i < 4; i++) {
    if (Math.abs(p[i]) < 1e-9) { if (q[i] < 0) return false; continue; }
    const r = q[i] / p[i];
    if (p[i] < 0) { if (r > t1) return false; if (r > t0) t0 = r; }
    else { if (r < t0) return false; if (r < t1) t1 = r; }
  }
  return t1 - t0 > 1e-6;
};
const ptSeg = function (px, py, x1, y1, x2, y2) {
  const dx = x2 - x1, dy = y2 - y1; const len2 = dx * dx + dy * dy;
  if (len2 < 1e-9) return Math.hypot(px - x1, py - y1);
  let t = ((px - x1) * dx + (py - y1) * dy) / len2; t = Math.max(0, Math.min(1, t));
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
};
const orient = function (ax, ay, bx, by, cx, cy) { return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax); };
const segIntersect = function (a, b, c, d) {
  const o1 = orient(a[0], a[1], b[0], b[1], c[0], c[1]);
  const o2 = orient(a[0], a[1], b[0], b[1], d[0], d[1]);
  const o3 = orient(c[0], c[1], d[0], d[1], a[0], a[1]);
  const o4 = orient(c[0], c[1], d[0], d[1], b[0], b[1]);
  return (o1 * o2 < 0) && (o3 * o4 < 0);
};
const segSeg = function (a, b, c, d) {
  if (segIntersect(a, b, c, d)) return 0;
  return Math.min(ptSeg(a[0], a[1], c[0], c[1], d[0], d[1]), ptSeg(b[0], b[1], c[0], c[1], d[0], d[1]), ptSeg(c[0], c[1], a[0], a[1], b[0], b[1]), ptSeg(d[0], d[1], a[0], a[1], b[0], b[1]));
};
let issues = await drc(true);
const slot0 = issues.filter(isSlot);
const total0 = issues.length;
out.issues0 = slot0.length; out.total0 = total0;
out.tracks0 = (await eda.pcb_PrimitiveLine.getAllPrimitiveId() || []).length;
out.vias0 = (await eda.pcb_PrimitiveVia.getAllPrimitiveId() || []).length;
if (!slot0.length) { out.kept = true; out.remaining = 0; out.drcTotal = total0; out.note = '无槽区违例'; return out; }
// 槽区包围盒
const slotBoxes = [];
const boxCache = {};
for (const it of slot0) {
  if (!it.obj2) continue;
  if (!(it.obj2 in boxCache)) {
    try { boxCache[it.obj2] = await eda.pcb_Primitive.getPrimitivesBBox([it.obj2]); } catch (e) { boxCache[it.obj2] = null; }
    if (boxCache[it.obj2]) slotBoxes.push(boxCache[it.obj2]);
  }
}
// 板框边界（prepare 按板框尺寸重画，坐标为 0..W × 0..H）
const BOARD_W = __BOARD_W__;
const BOARD_H = __BOARD_H__;
const EDGE_CLEAR = 12;
// 焊盘障碍：记录形状；SMD 只挡自身铜层，通孔/槽孔/Multi-Layer 挡所有层
const pads = await eda.pcb_PrimitivePad.getAll() || [];
const padObs = [];
for (const p of pads) {
  const shape = p.pad || [], hole = p.hole || [];
  const isSlotPad = Array.isArray(hole) && hole[0] === 'SLOT';
  const isTH = !!p.hole || +p.layer === 12;
  const type = String(shape[0] || '').toUpperCase();
  const w = +shape[1] || 0, h = +shape[2] || 0, rot = +shape[3] || 0;
  const hw = +hole[1] || 0, hh = +hole[2] || 0;
  const r = Math.max(w, h, hw, hh) / 2 + 6;
  padObs.push({ x: +p.x, y: +p.y, w: w, h: h, rot: rot, type: type, r: r, layer: isTH ? 0 : +p.layer, net: String(p.net || (p.getState_Net && p.getState_Net()) || ''), slot: isSlotPad, hole: !!p.hole });
}
// 过孔障碍（通孔过孔挡所有层）
let vias = [];
try { vias = await eda.pcb_PrimitiveVia.getAll() || []; } catch (e) {}
const viaObs = vias.map(function (v) { return { x: +v.x, y: +v.y, r: (+v.diameter || 24) / 2, net: String(v.net || '') }; });
// 铜层列表（同层被挡且两端有同网过孔时允许换层绕槽）
let copperLayers = [];
try {
  const stack = await eda.pcb_Layer.getStackup();
  const allLayers = await eda.pcb_Layer.getAllLayers() || [];
  const nameToId = {};
  for (const l of allLayers) nameToId[l.name] = l.id;
  // 只使用当前叠层里真实启用的铜层；取不到叠层就不做换层，避免把内层线画到 2 层板上
  copperLayers = ((stack && stack.layers) || []).filter(function (l) { return l.kind === 'copper'; }).map(function (l) { return nameToId[l.layerName]; }).filter(function (n) { return typeof n === 'number'; });
} catch (e) {}
const hasViaAt = function (x, y, net) {
  for (const v of vias) { if (String(v.net || '') === String(net || '') && Math.hypot(+v.x - x, +v.y - y) <= 6) return true; }
  return false;
};
const thPads = padObs.filter(function (p) { return p.hole || p.layer === 0; });
const hasAnchorAt = function (x, y, net) {
  if (hasViaAt(x, y, net)) return true;
  for (const p of thPads) {
    if (String(p.net || '') !== String(net || '')) continue;
    if (Math.hypot(p.x - x, p.y - y) <= 8) return true;
  }
  return false;
};
const smdPadNear = function (x, y) {
  for (const p of padObs) {
    if (p.hole || p.layer === 0) continue;
    if (Math.abs(x - p.x) <= p.w / 2 + 14 && Math.abs(y - p.y) <= p.h / 2 + 14) return true;
  }
  return false;
};
// 现有走线几何
const lineIds = await eda.pcb_PrimitiveLine.getAllPrimitiveId() || [];
const tracks = [];
const lineInfo = {};
for (const id of lineIds) {
  let l = null; try { l = await eda.pcb_PrimitiveLine.get(id); } catch (e) {}
  if (!l) continue;
  const info = { id: id, layer: +l.getState_Layer(), net: String(l.getState_Net() || ''), w: +l.getState_LineWidth(), x1: +l.getState_StartX(), y1: +l.getState_StartY(), x2: +l.getState_EndX(), y2: +l.getState_EndY(), active: true };
  tracks.push(info); lineInfo[id] = info;
}
const CLEAR = 10;
const SLOT_CLEAR = 46;
const padHit = function (p, a, b, width) {
  const padNeed = width / 2 + CLEAR + 2;
  const aligned = !p.rot || Math.abs(p.rot) < 0.001;
  if (p.type === 'RECT' && aligned && p.w > 0 && p.h > 0) {
    const eb = { minX: p.x - p.w / 2 - padNeed, maxX: p.x + p.w / 2 + padNeed, minY: p.y - p.h / 2 - padNeed, maxY: p.y + p.h / 2 + padNeed };
    return segHitsBox(a[0], a[1], b[0], b[1], eb);
  }
  if (p.type === 'OVAL' && aligned && p.w > 0 && p.h > 0) {
    const rad = Math.min(p.w, p.h) / 2;
    const need = rad + padNeed;
    if (p.w >= p.h) {
      const half = (p.w - p.h) / 2;
      return segSeg(a, b, [p.x - half, p.y], [p.x + half, p.y]) < need;
    }
    const half = (p.h - p.w) / 2;
    return segSeg(a, b, [p.x, p.y - half], [p.x, p.y + half]) < need;
  }
  return ptSeg(p.x, p.y, a[0], a[1], b[0], b[1]) < p.r + width / 2 + CLEAR;
};
const collides = function (pts, layer, net, width) {
  for (let i = 0; i < pts.length - 1; i++) {
    const a = pts[i], b = pts[i + 1];
    if (Math.hypot(b[0] - a[0], b[1] - a[1]) < 0.5) continue;
    if (a[0] < EDGE_CLEAR || a[0] > BOARD_W - EDGE_CLEAR || a[1] < EDGE_CLEAR || a[1] > BOARD_H - EDGE_CLEAR) return 'edge';
    if (b[0] < EDGE_CLEAR || b[0] > BOARD_W - EDGE_CLEAR || b[1] < EDGE_CLEAR || b[1] > BOARD_H - EDGE_CLEAR) return 'edge';
    for (const box of slotBoxes) {
      const eb = { minX: box.minX - SLOT_CLEAR, maxX: box.maxX + SLOT_CLEAR, minY: box.minY - SLOT_CLEAR, maxY: box.maxY + SLOT_CLEAR };
      if (segHitsBox(a[0], a[1], b[0], b[1], eb)) return 'slot';
    }
    for (const p of padObs) {
      if (p.layer !== 0 && p.layer !== layer) continue;
      if (p.net && net && p.net === net) continue;
      if (padHit(p, a, b, width)) return 'pad:' + p.net + '@' + Math.round(p.x) + ',' + Math.round(p.y);
    }
    for (const v of viaObs) {
      if (v.net && net && v.net === net) continue;
      if (ptSeg(v.x, v.y, a[0], a[1], b[0], b[1]) < v.r + width / 2 + CLEAR) return 'via:' + v.net;
    }
    for (const tr of tracks) {
      if (!tr.active || tr.layer !== layer || (tr.net && net && tr.net === net)) continue;
      if (segSeg(a, b, [tr.x1, tr.y1], [tr.x2, tr.y2]) < (tr.w + width) / 2 + CLEAR) return 'track:' + tr.net;
    }
  }
  return '';
};
const makeCandidates = function (x1, y1, x2, y2, box) {
  const margins = [50, 60, 75, 90, 110, 130, 155, 185, 225, 275, 340, 420, 520, 650];
  const list = [];
  for (const m of margins) {
    const x0 = box.minX - m, xb = box.maxX + m, y0 = box.minY - m, yb = box.maxY + m;
    const c = [[x0, y0], [xb, y0], [xb, yb], [x0, yb]];
    const sides = [[0, 1], [1, 2], [2, 3], [3, 0]];
    for (const side of sides) {
      for (const order of [0, 1]) {
        const a = c[side[order]], b = c[side[1 - order]];
        if (segHitsBox(x1, y1, a[0], a[1], box) || segHitsBox(b[0], b[1], x2, y2, box)) continue;
        const len = Math.hypot(a[0] - x1, a[1] - y1) + Math.hypot(b[0] - a[0], b[1] - a[1]) + Math.hypot(x2 - b[0], y2 - b[1]);
        list.push({ pts: [[x1, y1], a, b, [x2, y2]], len: len, margin: m });
      }
    }
  }
  list.sort(function (p, q) { return p.len - q.len; });
  return list;
};
const seen = {};
for (const it of slot0) {
  if (String(it.obj1Type || '') !== 'Track' || !it.obj1 || !it.obj2) {
    const tk = String(it.obj1Type || '') + '-' + String(it.obj2Type || '');
    out.unsupported[tk] = (out.unsupported[tk] || 0) + 1;
    out.skipped.push({ id: it.obj1 || '', why: 'UNSUPPORTED_OBJ_TYPE', type: tk });
    continue;
  }
  if (seen[it.obj1]) continue;
  seen[it.obj1] = true;
  const tr = lineInfo[it.obj1];
  const box = boxCache[it.obj2];
  if (!tr || !box) { out.skipped.push({ id: it.obj1, why: 'NO_INFO' }); continue; }
  if (!tr.active) continue;
  let chosen = null, chosenLayer = tr.layer;
  const reasons = {};
  let candCount = 0;
  const layersTry = [tr.layer].concat(copperLayers.filter(function (l) { return l !== tr.layer; }));
  const anchorA = hasAnchorAt(tr.x1, tr.y1, tr.net);
  const anchorB = hasAnchorAt(tr.x2, tr.y2, tr.net);
  const canSwitch = (anchorA || !smdPadNear(tr.x1, tr.y1)) && (anchorB || !smdPadNear(tr.x2, tr.y2));
  for (const candLayer of layersTry) {
    if (candLayer !== tr.layer && !canSwitch) continue;
    const cands = makeCandidates(tr.x1, tr.y1, tr.x2, tr.y2, box);
    candCount += cands.length;
    for (const cand of cands) {
      const why = collides(cand.pts, candLayer, tr.net, tr.w);
      if (!why) { chosen = cand; chosenLayer = candLayer; break; }
      const key = (candLayer !== tr.layer ? 'L' + candLayer + ':' : '') + why;
      reasons[key] = (reasons[key] || 0) + 1;
    }
    if (chosen) break;
  }
  if (!chosen) { out.skipped.push({ id: it.obj1, net: tr.net, layer: tr.layer, why: 'NO_CLEAN_CAND', reasons: reasons, candCount: candCount, canSwitch: canSwitch }); continue; }
  const usingOtherLayer = chosenLayer !== tr.layer;
  const tracksStart = tracks.length;
  const createdStart = out.created.length;
  const viaStart = out.createdVias.length;
  let deletedOk = false;
  try {
    await eda.pcb_PrimitiveLine.delete(tr.id);
    deletedOk = true;
    tr.active = false;
    if (usingOtherLayer) {
      const mkVia = async function (x, y) {
        const pv = await eda.pcb_PrimitiveVia.create(String(tr.net), x, y, 12, 24);
        const vid = pv && pv.getState_PrimitiveId ? pv.getState_PrimitiveId() : (pv && pv.primitiveId ? pv.primitiveId : '');
        if (!vid) throw new Error('VIA_CREATE_NO_ID');
        out.createdVias.push(vid);
      };
      if (!anchorA) await mkVia(tr.x1, tr.y1);
      if (!anchorB) await mkVia(tr.x2, tr.y2);
    }
    for (let i = 0; i < chosen.pts.length - 1; i++) {
      const p = chosen.pts[i], q = chosen.pts[i + 1];
      if (Math.hypot(q[0] - p[0], q[1] - p[1]) < 0.5) continue;
      const created = await eda.pcb_PrimitiveLine.create(tr.net, chosenLayer, p[0], p[1], q[0], q[1], tr.w, false);
      const cid = created && created.getState_PrimitiveId ? created.getState_PrimitiveId() : '';
      if (cid) {
        out.created.push(cid);
        tracks.push({ id: cid, layer: chosenLayer, net: tr.net, w: tr.w, x1: p[0], y1: p[1], x2: q[0], y2: q[1], active: true });
      }
    }
    out.deleted.push({ id: tr.id, layer: tr.layer, net: tr.net, w: tr.w, x1: tr.x1, y1: tr.y1, x2: tr.x2, y2: tr.y2 });
    out.applied.push({ id: tr.id, net: tr.net, layer: chosenLayer, layerFrom: tr.layer, layerChanged: usingOtherLayer, viasAdded: out.createdVias.length - viaStart, w: tr.w, margin: chosen.margin, pts: chosen.pts });
  } catch (e) {
    for (let ci = out.created.length - 1; ci >= createdStart; ci--) { try { await eda.pcb_PrimitiveLine.delete(out.created[ci]); } catch (e2) {} }
    out.created.length = createdStart;
    for (let vi = out.createdVias.length - 1; vi >= viaStart; vi--) { try { await eda.pcb_PrimitiveVia.delete(out.createdVias[vi]); } catch (e2) {} }
    out.createdVias.length = viaStart;
    tracks.length = tracksStart;
    if (deletedOk) { try { await eda.pcb_PrimitiveLine.create(tr.net, tr.layer, tr.x1, tr.y1, tr.x2, tr.y2, tr.w, false); tr.active = true; } catch (e2) {} }
    out.err = String(e && e.message || e).slice(0, 120);
  }
}

if (!out.applied.length) {
  out.remaining = slot0.length; out.drcTotal = total0; out.kept = false;
  out.note = '无可用绕行候选';
  return out;
}
try { await eda.pcb_Document.save(); } catch (e) {}
await sleep(1500);
const after = await drc(true);
const slotAfter = after.filter(isSlot);
const nonSlot0 = total0 - slot0.length;
const nonSlotAfter = after.length - slotAfter.length;
out.trackCountAfter = (await eda.pcb_PrimitiveLine.getAllPrimitiveId() || []).length;
out.viaCountAfter = (await eda.pcb_PrimitiveVia.getAllPrimitiveId() || []).length;
out.after = { total: after.length, slot: slotAfter.length, nonSlot: nonSlotAfter };
out.afterIssues = after.slice(0, 20).map(function (a) { return { t: String(a.obj1Type || '') + '-' + String(a.obj2Type || ''), rule: String(a.ruleName || ''), pos: a.position }; });
out.kept = (slotAfter.length < slot0.length) && (nonSlotAfter <= nonSlot0) && (after.length <= total0);
if (!out.kept) {
  out.reverted = true;
  let revErr = '';
  for (const id of out.created) { try { await eda.pcb_PrimitiveLine.delete(id); } catch (e) { revErr += 'del:' + String(e && e.message || e).slice(0, 40) + ';'; } }
  for (const id of out.createdVias) { try { await eda.pcb_PrimitiveVia.delete(id); } catch (e) { revErr += 'delv:' + String(e && e.message || e).slice(0, 40) + ';'; } }
  for (const s of out.deleted) { try { await eda.pcb_PrimitiveLine.create(s.net, s.layer, s.x1, s.y1, s.x2, s.y2, s.w, false); } catch (e) { revErr += 'add:' + String(e && e.message || e).slice(0, 40) + ';'; } }
  try { await eda.pcb_Document.save(); } catch (e) {}
  await sleep(1500);
  const rev = await drc(true);
  out.afterRevert = { total: rev.length, slot: rev.filter(isSlot).length };
  out.trackCountRevert = (await eda.pcb_PrimitiveLine.getAllPrimitiveId() || []).length;
  out.viaCountRevert = (await eda.pcb_PrimitiveVia.getAllPrimitiveId() || []).length;
  out.revertErr = revErr.slice(0, 160);
  out.revertUncertain = (out.afterRevert.slot !== slot0.length) || (out.afterRevert.total !== total0) || (out.trackCountRevert !== out.tracks0) || (out.viaCountRevert !== out.vias0);
  out.note = '绕行未能同时减少穿槽且不新增违例，已回退';
}
out.remaining = out.kept ? slotAfter.length : out.afterRevert.slot;
out.drcTotal = out.kept ? after.length : out.afterRevert.total;
out.viasAdded = out.kept ? out.createdVias.length : 0;
if (out.kept) out.note = '已绕行 ' + out.applied.length + ' 条穿槽走线';
return out;
"""

TUNE_JS = """
const out = { deletedVias: [], viaMoves: [], nudges: [], errors: [], pairs: [], start: {}, final: {}, kept: false, reverted: false };
const sleep = function (ms) { return new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('tn' + Math.random(), ms, r); }); };
const revert = { createdLines: [], createdVias: [], deletedLines: [], deletedVias: [] };
try {
  const T0 = Date.now();
  let info = null;
  for (let i = 0; i < 30; i++) { info = await eda.dmt_Project.getCurrentProjectInfo(); if (info && info.uuid) break; await sleep(500); }
  if (info && info.uuid) { try { await eda.dmt_Project.waitForReady(info.uuid, 30000); } catch (e) {} }
  const pcbs = await eda.dmt_Pcb.getAllPcbsInfo() || [];
  if (pcbs.length) { try { await eda.dmt_EditorControl.openDocument(pcbs[0].uuid); await eda.dmt_EditorControl.waitForDocumentReady(pcbs[0].uuid, 30000); } catch (e) {} }
  await sleep(400);
  const BOARD_W = __TUNE_BOARD_W__, BOARD_H = __TUNE_BOARD_H__;
  const EDGE = 10, CLEAR = 8, PAD_CLEAR = 8, VIA_CLEAR = 8, SLOT_CLEAR = 40;
  const TUNE_ENABLED = __TUNE_ENABLED__, PHYS_ENABLED = __TUNE_PHYS__, TARGET_RESID = __TUNE_TARGET__;
  const PAIRS = __TUNE_PAIRS__;
  const mkBox = function (minX, minY, maxX, maxY) { return { minX: minX, minY: minY, maxX: maxX, maxY: maxY }; };
  const boxOverlap = function (a, b) { return !(a.maxX < b.minX || b.maxX < a.minX || a.maxY < b.minY || b.maxY < a.minY); };
  const segBox = function (a, b, pad) { return mkBox(Math.min(a[0], b[0]) - pad, Math.min(a[1], b[1]) - pad, Math.max(a[0], b[0]) + pad, Math.max(a[1], b[1]) + pad); };
  const segHitsBox = function (x1, y1, x2, y2, b) {
    const eps = 0.15;
    const xmin = b.minX + eps, xmax = b.maxX - eps, ymin = b.minY + eps, ymax = b.maxY - eps;
    if (xmin >= xmax || ymin >= ymax) return false;
    let t0 = 0, t1 = 1;
    const dx = x2 - x1, dy = y2 - y1;
    const p = [-dx, dx, -dy, dy];
    const q = [x1 - xmin, xmax - x1, y1 - ymin, ymax - y1];
    for (let i = 0; i < 4; i++) {
      if (Math.abs(p[i]) < 1e-9) { if (q[i] < 0) return false; continue; }
      const r = q[i] / p[i];
      if (p[i] < 0) { if (r > t1) return false; if (r > t0) t0 = r; }
      else { if (r < t0) return false; if (r < t1) t1 = r; }
    }
    return t1 - t0 > 1e-6;
  };
  const ptSeg = function (px, py, x1, y1, x2, y2) {
    const dx = x2 - x1, dy = y2 - y1, l2 = dx * dx + dy * dy;
    if (l2 < 1e-9) return Math.hypot(px - x1, py - y1);
    let t = ((px - x1) * dx + (py - y1) * dy) / l2;
    t = Math.max(0, Math.min(1, t));
    return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
  };
  const orient = function (ax, ay, bx, by, cx, cy) { return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax); };
  const segIntersect = function (a, b, c, d) {
    const o1 = orient(a[0], a[1], b[0], b[1], c[0], c[1]), o2 = orient(a[0], a[1], b[0], b[1], d[0], d[1]);
    const o3 = orient(c[0], c[1], d[0], d[1], a[0], a[1]), o4 = orient(c[0], c[1], d[0], d[1], b[0], b[1]);
    return (o1 * o2 < 0) && (o3 * o4 < 0);
  };
  const segSeg = function (a, b, c, d) {
    if (segIntersect(a, b, c, d)) return 0;
    return Math.min(
      ptSeg(a[0], a[1], c[0], c[1], d[0], d[1]), ptSeg(b[0], b[1], c[0], c[1], d[0], d[1]),
      ptSeg(c[0], c[1], a[0], a[1], b[0], b[1]), ptSeg(d[0], d[1], a[0], a[1], b[0], b[1])
    );
  };
  const drc = async function () {
    let d = {};
    try { d = await eda.pcb_Drc.checkDetailed({}) || {}; } catch (e) { d = {}; }
    return Array.isArray(d.issues) ? d.issues : (Array.isArray(d.violations) ? d.violations : []);
  };
  const isDiff = function (it) { return /differentialPair/i.test(String(it.ruleName || '') + ' ' + String(it.errorType || '')); };
  const ratlines = async function () {
    let total = 0, page = 1;
    try { for (;;) { const rl = await eda.pcb_Document.getRatlines({ page: page, pageSize: 200 }); const items = (rl && rl.items) || []; total += items.length; if (items.length < 200) break; page++; } } catch (e) {}
    return total;
  };
  const issues0 = await drc();
  const rat0 = await ratlines();
  out.start = { total: issues0.length, diff: issues0.filter(isDiff).length, ratlines: rat0 };

  // 障碍：焊盘用 EDA 实际 bbox（处理 rotation），过孔/走线按几何
  const padsRaw = await eda.pcb_PrimitivePad.getAll() || [];
  const padObs = [];
  const padPrefixes = {};
  for (const p of padsRaw) {
    const shape = p.pad || [], hole = p.hole || [];
    const isSlot = Array.isArray(hole) && hole[0] === 'SLOT';
    const isTH = !!p.hole || +p.layer === 12;
    const w = +shape[1] || 0, h = +shape[2] || 0;
    const pid = String(p.primitiveId || '');
    if (pid.length >= 14) padPrefixes[pid.slice(0, 14)] = true;
    let bb = null;
    try { bb = await eda.pcb_Primitive.getPrimitivesBBox([pid]); } catch (e) {}
    if (!bb || typeof bb.minX !== 'number') {
      const r0 = Math.max(w, h, +hole[1] || 0, +hole[2] || 0) / 2;
      bb = mkBox(+p.x - r0, +p.y - r0, +p.x + r0, +p.y + r0);
    }
    padObs.push({
      id: pid, x: +p.x, y: +p.y, w: w, h: h, type: String(shape[0] || '').toUpperCase(),
      layer: isTH ? 0 : +p.layer, net: String(p.net || ''), slot: isSlot,
      holeW: +hole[1] || 0, holeH: +hole[2] || 0,
      bb: mkBox(bb.minX, bb.minY, bb.maxX, bb.maxY),
      box: mkBox(bb.minX - 30, bb.minY - 30, bb.maxX + 30, bb.maxY + 30)
    });
  }
  const viasRaw = await eda.pcb_PrimitiveVia.getAll() || [];
  const viaObs = [];
  for (const v of viasRaw) {
    const rec = { id: String(v.primitiveId || ''), x: +v.x, y: +v.y, d: +v.diameter || 24, h: +v.holeDiameter || 12, net: String(v.net || '') };
    rec.r = rec.d / 2;
    rec.box = mkBox(rec.x - rec.r - 20, rec.y - rec.r - 20, rec.x + rec.r + 20, rec.y + rec.r + 20);
    viaObs.push(rec);
  }
  const tracks = [];
  const loadTracks = async function () {
    tracks.length = 0;
    for (const id of await eda.pcb_PrimitiveLine.getAllPrimitiveId() || []) {
      let l = null;
      try { l = await eda.pcb_PrimitiveLine.get(id); } catch (e) {}
      if (!l) continue;
      const x1 = +l.getState_StartX(), y1 = +l.getState_StartY(), x2 = +l.getState_EndX(), y2 = +l.getState_EndY(), w = +l.getState_LineWidth();
      tracks.push({ id: id, layer: +l.getState_Layer(), net: String(l.getState_Net() || ''), w: w, x1: x1, y1: y1, x2: x2, y2: y2, active: true, bump: false, box: mkBox(Math.min(x1, x2) - w, Math.min(y1, y2) - w, Math.max(x1, x2) + w, Math.max(y1, y2) + w) });
    }
  };
  await loadTracks();
  const hiddenHoleObs = [];
  const collidesSeg = function (a, b, layer, net, width) {
    if (a[0] < EDGE || a[0] > BOARD_W - EDGE || a[1] < EDGE || a[1] > BOARD_H - EDGE) return 'edge';
    if (b[0] < EDGE || b[0] > BOARD_W - EDGE || b[1] < EDGE || b[1] > BOARD_H - EDGE) return 'edge';
    const sb = segBox(a, b, width / 2 + 26);
    for (const p of padObs) {
      if (p.net && net && p.net === net) continue;
      if (p.layer !== 0 && p.layer !== layer) continue;
      if (!boxOverlap(sb, p.box)) continue;
      if (p.slot && p.holeW > 0 && p.holeH > 0 && segHitsBox(a[0], a[1], b[0], b[1], mkBox(p.x - p.holeW / 2 - SLOT_CLEAR, p.y - p.holeH / 2 - SLOT_CLEAR, p.x + p.holeW / 2 + SLOT_CLEAR, p.y + p.holeH / 2 + SLOT_CLEAR))) return 'slot';
      if (p.type === 'RECT' || p.type === 'OVAL') {
        const need = width / 2 + PAD_CLEAR;
        if (segHitsBox(a[0], a[1], b[0], b[1], mkBox(p.bb.minX - need, p.bb.minY - need, p.bb.maxX + need, p.bb.maxY + need))) return 'pad:' + p.net;
      } else {
        const cx = (p.bb.minX + p.bb.maxX) / 2, cy = (p.bb.minY + p.bb.maxY) / 2;
        const r0 = Math.max(p.bb.maxX - p.bb.minX, p.bb.maxY - p.bb.minY) / 2;
        if (ptSeg(cx, cy, a[0], a[1], b[0], b[1]) < r0 + width / 2 + PAD_CLEAR) return 'pad:' + p.net;
      }
    }
    for (const v of viaObs) {
      if (v.net && net && v.net === net) continue;
      if (!boxOverlap(sb, v.box)) continue;
      if (ptSeg(v.x, v.y, a[0], a[1], b[0], b[1]) < v.r + width / 2 + VIA_CLEAR) return 'via:' + v.net;
    }
    for (const hh of hiddenHoleObs) {
      if (ptSeg(hh.x, hh.y, a[0], a[1], b[0], b[1]) < hh.r + width / 2 + CLEAR) return 'hole:' + hh.id;
    }
    for (const t of tracks) {
      if (!t.active || t.layer !== layer || t.net === net) continue;
      if (!boxOverlap(sb, t.box)) continue;
      if (segSeg(a, b, [t.x1, t.y1], [t.x2, t.y2]) < (t.w + width) / 2 + CLEAR) return 'track:' + t.net;
    }
    return '';
  };
  const isFootprintVia = function (id) { return !!padPrefixes[String(id).slice(0, 14)]; };
  const viaById = {};
  for (const v of viaObs) viaById[v.id] = v;

  // A) 物理 DRC 修复：同网 Hole-Hole 优先移动独立过孔（保持连接），其次删除独立冗余过孔；Track-Via 局部外推走线让开过孔
  if (PHYS_ENABLED) {
    // QFN 类封装的内嵌 EP 散热过孔 DRC 会以 Hole 对象报出但图元 API 取不到几何：
    // 按常见 3×3、1mm(39.37mil) 间距近似其位置加入障碍，供 Track-Hole/Track-Via 外推避让。
    try {
      const qfnIds = await eda.pcb_PrimitiveComponent.getAllPrimitiveId() || [];
      for (const qid of qfnIds) {
        let qc = null; try { qc = await eda.pcb_PrimitiveComponent.get(qid); } catch (e) { qc = null; }
        if (!qc) continue;
        const qfp = typeof qc.footprint === 'string' ? qc.footprint : JSON.stringify(qc.footprint || '');
        if (!/QFN/i.test(qfp)) continue;
        for (const qox of [-39.37, 0, 39.37]) for (const qoy of [-39.37, 0, 39.37]) {
          hiddenHoleObs.push({ id: 'epgrid_' + qid + '_' + qox + '_' + qoy, x: Number(qc.x) + qox, y: Number(qc.y) + qoy, r: 11.8, net: '' });
        }
      }
    } catch (e) {}
    const hiddenHoles = {};
    const addHiddenHole = async function (id) {
      if (!id || hiddenHoles[id] || viaById[id]) return;
      let bb = null;
      try { bb = await eda.pcb_Primitive.getPrimitivesBBox([id]); } catch (e) {}
      if (!bb || typeof bb.minX !== 'number') return;
      const cx = (bb.minX + bb.maxX) / 2, cy = (bb.minY + bb.maxY) / 2;
      const r = Math.max(bb.maxX - bb.minX, bb.maxY - bb.minY) / 4;
      hiddenHoles[id] = { id: id, x: cx, y: cy, r: r };
      viaById[id] = { id: id, x: cx, y: cy, d: r * 2, h: r, r: r, net: '', hidden: true };
      hiddenHoleObs.push({ id: id, x: cx, y: cy, r: r });
    };
    for (const it of issues0) {
      for (const side of ['1', '2']) {
        if (String(it['obj' + side + 'Type'] || '') === 'Hole') await addHiddenHole(String(it['obj' + side] || ''));
      }
    }
    const trackConnectedAt = function (net, x, y, r) {
      for (const t of tracks) { if (!t.active || t.net !== net) continue; if (ptSeg(x, y, t.x1, t.y1, t.x2, t.y2) <= t.w / 2 + 0.5) return true; }
      for (const p of padObs) {
        if (p.net !== net) continue;
        if (x >= p.bb.minX && x <= p.bb.maxX && y >= p.bb.minY && y <= p.bb.maxY) return true;
      }
      return false;
    };
    const viaSpotClear = function (net, x, y, r, holeR) {
      for (const p of padObs) {
        if (p.net && p.net === net) continue;
        const dx = x < p.bb.minX ? p.bb.minX - x : (x > p.bb.maxX ? x - p.bb.maxX : 0);
        const dy = y < p.bb.minY ? p.bb.minY - y : (y > p.bb.maxY ? y - p.bb.maxY : 0);
        if (Math.hypot(dx, dy) < r + CLEAR) return false;
      }
      for (const v of viaObs) {
        const dist = Math.hypot(v.x - x, v.y - y);
        if (dist < v.r + r + CLEAR) return false;
        if (dist < v.h / 2 + holeR + 13.0) return false;
      }
      for (const h of Object.keys(hiddenHoles).map(function (k) { return hiddenHoles[k]; })) {
        if (Math.hypot(h.x - x, h.y - y) < h.r + holeR + 8.0) return false;
      }
      for (const t of tracks) {
        if (!t.active || t.net === net) continue;
        if (ptSeg(x, y, t.x1, t.y1, t.x2, t.y2) < t.w / 2 + r + CLEAR) return false;
      }
      return x > EDGE + r && x < BOARD_W - EDGE - r && y > EDGE + r && y < BOARD_H - EDGE - r;
    };
    const copperLayerSet = {};
    for (const t of tracks) { if (t.active && t.layer) copperLayerSet[t.layer] = true; }
    for (const p of padObs) { if (p.layer) copperLayerSet[p.layer] = true; }
    const copperLayers = Object.keys(copperLayerSet).map(Number);
    const viaContactLayers = function (x, y, r, net) {
      const hit = {};
      for (const t of tracks) {
        if (!t.active || t.net !== net) continue;
        if (ptSeg(x, y, t.x1, t.y1, t.x2, t.y2) <= t.w / 2 + r - 0.3) hit[t.layer] = true;
      }
      for (const p of padObs) {
        if (!p.net || p.net !== net) continue;
        const dx = x < p.bb.minX ? p.bb.minX - x : (x > p.bb.maxX ? x - p.bb.maxX : 0);
        const dy = y < p.bb.minY ? p.bb.minY - y : (y > p.bb.maxY ? y - p.bb.maxY : 0);
        if (Math.hypot(dx, dy) <= r - 0.3) {
          if (p.layer === 0) { for (const l of copperLayers) hit[l] = true; } else hit[p.layer] = true;
        }
      }
      return hit;
    };
    const movedVias = {};
    for (const it of issues0) {
      if (!/otherClearance/i.test(String(it.ruleName || ''))) continue;
      if (String(it.obj1Type || '') !== 'Hole' || String(it.obj2Type || '') !== 'Hole') continue;
      const id1 = String(it.obj1 || ''), id2 = String(it.obj2 || '');
      if (movedVias[id1] || movedVias[id2]) continue;
      const v1 = viaById[id1], v2 = viaById[id2];
      if (v1 && v2 && !v1.hidden && !v2.hidden && v1.net !== v2.net) continue;
      const real = [v1, v2].filter(function (v) { return v && !v.hidden && !isFootprintVia(v.id); });
      if (!real.length) { out.errors.push('hole-hole-keep-footprint:' + id1 + '/' + id2); continue; }
      const target = real.sort(function (a, b) { return (movedVias[a.id] ? 1 : 0) - (movedVias[b.id] ? 1 : 0) || a.d - b.d; })[0];
      if (movedVias[target.id]) continue;
      const newD = Math.max(target.d, 20.0), newH = Math.max(target.h, 12.0);
      // 先试沿同网铜皮/走线挪开一个独立过孔位置，保持连通性
      let spot = null;
      const oldLayers = viaContactLayers(target.x, target.y, target.r, target.net);
      const oldLayerKeys = Object.keys(oldLayers);
      const cands = [];
      for (let dx = -60; dx <= 60; dx += 3) for (let dy = -60; dy <= 60; dy += 3) {
        if (dx === 0 && dy === 0) continue;
        const x = target.x + dx, y = target.y + dy;
        if (!trackConnectedAt(target.net, x, y, newD / 2)) continue;
        cands.push({ x: x, y: y, d: dx * dx + dy * dy });
      }
      cands.sort(function (a, b) { return a.d - b.d; });
      for (const c of cands) {
        if (!viaSpotClear(target.net, c.x, c.y, newD / 2, newH / 2)) continue;
        const hits = viaContactLayers(c.x, c.y, newD / 2, target.net);
        let layerOk = oldLayerKeys.length > 0;
        for (const lk of oldLayerKeys) { if (!hits[lk]) { layerOk = false; break; } }
        if (!layerOk) continue;
        spot = c;
        break;
      }
      if (spot) {
        try {
          const pv = await eda.pcb_PrimitiveVia.create(target.net, spot.x, spot.y, newH, newD);
          const nid = pv && pv.getState_PrimitiveId ? pv.getState_PrimitiveId() : (pv && pv.primitiveId ? pv.primitiveId : '');
          if (!nid) throw new Error('VIA_CREATE_NO_ID');
          await eda.pcb_PrimitiveVia.delete(target.id);
          revert.createdVias.push(nid);
          revert.deletedVias.push({ net: target.net, x: target.x, y: target.y, d: target.d, h: target.h });
          movedVias[target.id] = true;
          out.viaMoves.push({ fromId: target.id, toId: nid, net: target.net, from: [target.x, target.y], to: [Math.round(spot.x * 100) / 100, Math.round(spot.y * 100) / 100] });
          const idx = viaObs.findIndex(function (v) { return v.id === target.id; });
          if (idx >= 0) viaObs.splice(idx, 1);
          delete viaById[target.id];
          const rec = { id: nid, x: spot.x, y: spot.y, d: newD, h: newH, net: target.net };
          rec.r = rec.d / 2;
          rec.box = mkBox(rec.x - rec.r - 20, rec.y - rec.r - 20, rec.x + rec.r + 20, rec.y + rec.r + 20);
          viaObs.push(rec);
          viaById[nid] = rec;
        } catch (e) { out.errors.push('moveVia:' + target.id + ':' + String(e && e.message || e).slice(0, 60)); }
      } else {
        out.errors.push('hole-hole-no-safe-spot:' + target.id);
        movedVias[target.id] = true;
      }
    }
    const nudgedTrackIds = {};
    for (const it of issues0) {
      const t1 = String(it.obj1Type || ''), t2 = String(it.obj2Type || '');
      if (!((t1 === 'Track' && (t2 === 'Via' || t2 === 'Hole')) || ((t1 === 'Via' || t1 === 'Hole') && t2 === 'Track'))) continue;
      const tid = t1 === 'Track' ? String(it.obj1 || '') : String(it.obj2 || '');
      const vid = (t2 === 'Via' || t2 === 'Hole') ? String(it.obj2 || '') : String(it.obj1 || '');
      if (nudgedTrackIds[tid]) continue;
      const tr = tracks.find(function (t) { return t.id === tid && t.active; });
      let v = viaById[vid];
      if (!v) v = hiddenHoleObs.find(function (h) { return h.id === vid; });
      if (!v && it.position && typeof it.position.x === 'number') {
        let bestH = null, bestD = 1e9;
        for (const hh of hiddenHoleObs) {
          const hd = Math.hypot(hh.x - it.position.x, hh.y - it.position.y);
          if (hd < bestD) { bestD = hd; bestH = hh; }
        }
        if (bestH && bestD <= 45) v = bestH;
      }
      if (!tr || !v) { out.errors.push('track-via-missing:' + tid + ':' + vid); continue; }
      const dx = tr.x2 - tr.x1, dy = tr.y2 - tr.y1, L = Math.hypot(dx, dy);
      if (L < 1) { out.errors.push('track-via-short:' + tid); continue; }
      const ux = dx / L, uy = dy / L;
      let tt = ((v.x - tr.x1) * dx + (v.y - tr.y1) * dy) / (L * L);
      tt = Math.max(0, Math.min(1, tt));
      const px = tr.x1 + ux * tt * L, py = tr.y1 + uy * tt * L;
      const d0 = Math.hypot(v.x - px, v.y - py);
      const need = v.r + tr.w / 2 + CLEAR;
      if (d0 >= need) continue;
      let nx = -uy, ny = ux;
      const dPlus = Math.hypot(px + nx - v.x, py + ny - v.y), dMinus = Math.hypot(px - nx - v.x, py - ny - v.y);
      if (dPlus < dMinus) { nx = -nx; ny = -ny; }
      const shift = need - d0 + 1.5;
      let chosen = null, lastWhy = '';
      for (const dAlong of [25, 35, 50]) {
        if (tt * L < dAlong + 2 || (1 - tt) * L < dAlong + 2) continue;
        const Q = [
          [tr.x1, tr.y1],
          [px - ux * dAlong, py - uy * dAlong],
          [px - ux * dAlong + nx * shift, py - uy * dAlong + ny * shift],
          [px + ux * dAlong + nx * shift, py + uy * dAlong + ny * shift],
          [px + ux * dAlong, py + uy * dAlong],
          [tr.x2, tr.y2]
        ];
        let ok = true, why = '';
        for (let i = 0; i < Q.length - 1 && ok; i++) {
          why = collidesSeg(Q[i], Q[i + 1], tr.layer, tr.net, tr.w);
          if (why) ok = false;
        }
        if (ok) { chosen = Q; break; }
        lastWhy = why;
      }
      if (!chosen) { out.errors.push('nudge-failed:' + tid + ':' + lastWhy); continue; }
      try {
        await eda.pcb_PrimitiveLine.delete(tr.id);
        tr.active = false;
        revert.deletedLines.push({ net: tr.net, layer: tr.layer, x1: tr.x1, y1: tr.y1, x2: tr.x2, y2: tr.y2, w: tr.w });
        const segs = [];
        for (let i = 0; i < chosen.length - 1; i++) {
          const a = chosen[i], b = chosen[i + 1];
          if (Math.hypot(b[0] - a[0], b[1] - a[1]) < 0.5) continue;
          const cr = await eda.pcb_PrimitiveLine.create(tr.net, tr.layer, a[0], a[1], b[0], b[1], tr.w, false);
          const cid = cr && cr.getState_PrimitiveId ? cr.getState_PrimitiveId() : '';
          if (cid) {
            revert.createdLines.push(cid);
            segs.push(cid);
            tracks.push({ id: cid, layer: tr.layer, net: tr.net, w: tr.w, x1: a[0], y1: a[1], x2: b[0], y2: b[1], active: true, bump: false, box: mkBox(Math.min(a[0], b[0]) - tr.w, Math.min(a[1], b[1]) - tr.w, Math.max(a[0], b[0]) + tr.w, Math.max(a[1], b[1]) + tr.w) });
          }
        }
        nudgedTrackIds[tid] = true;
        out.nudges.push({ trackId: tid, viaId: vid, net: tr.net, layer: tr.layer, segments: segs.length, shiftMil: Math.round(shift * 100) / 100 });
      } catch (e) { out.errors.push('nudge-err:' + tid + ':' + String(e && e.message || e).slice(0, 80)); }
    }
  }

  // B) 差分对等长：在较短网络直段加 U 形凸起，最终 DRC 通过才保留
  const netLen = function (net) { let s = 0; for (const t of tracks) if (t.active && t.net === net) s += Math.hypot(t.x2 - t.x1, t.y2 - t.y1); return s; };
  const bumpSegs = [];
  const findBump = function (net, depth, wseg, margin, tCount) {
    const segs = tracks.filter(function (t) { return t.active && t.net === net && !t.bump; })
      .map(function (t) { return { t: t, len: Math.hypot(t.x2 - t.x1, t.y2 - t.y1) }; })
      .filter(function (s) { return s.len >= 2 * margin + wseg + 2; })
      .sort(function (a, b) { return b.len - a.len; });
    for (const item of segs) {
      const seg = item.t, L = item.len;
      const ux = (seg.x2 - seg.x1) / L, uy = (seg.y2 - seg.y1) / L, nx = -uy, ny = ux;
      const maxT = L - 2 * margin - wseg;
      const tchoices = [];
      for (let k = 0; k < tCount; k++) tchoices.push(maxT * k / (tCount - 1));
      for (const side of [1, -1]) {
        for (const rawT of tchoices) {
          const t1 = margin + Math.max(0, Math.min(maxT, rawT));
          const p1 = [seg.x1 + ux * t1, seg.y1 + uy * t1];
          const p4 = [seg.x1 + ux * (t1 + wseg), seg.y1 + uy * (t1 + wseg)];
          const p2 = [p1[0] + nx * depth * side, p1[1] + ny * depth * side];
          const p3 = [p4[0] + nx * depth * side, p4[1] + ny * depth * side];
          let why = collidesSeg(p1, p2, seg.layer, net, seg.w);
          if (!why) why = collidesSeg(p2, p3, seg.layer, net, seg.w);
          if (!why) why = collidesSeg(p3, p4, seg.layer, net, seg.w);
          if (why) continue;
          let nearBump = false;
          for (const bs of bumpSegs) {
            if (bs.layer !== seg.layer) continue;
            if (segSeg(p1, p2, bs.a, bs.b) < 10 || segSeg(p2, p3, bs.a, bs.b) < 10 || segSeg(p3, p4, bs.a, bs.b) < 10) { nearBump = true; break; }
          }
          if (nearBump) continue;
          return { seg: seg, depth: depth, pts: [[seg.x1, seg.y1], p1, p2, p3, p4, [seg.x2, seg.y2]] };
        }
      }
    }
    return null;
  };
  let tolMil = 10.0;
  out.lengthTune = { toleranceMil: tolMil, targetResidualMil: TARGET_RESID, pairs: out.pairs };
  if (TUNE_ENABLED && PAIRS.length) {
    try {
      const cfg = await eda.pcb_Drc.getCurrentRuleConfiguration();
      const stack = [cfg];
      while (stack.length) {
        const o = stack.pop();
        if (o && typeof o === 'object') {
          for (const k in o) {
            if (/differentailPairLenTolerMax|differentialPairLenTolerMax/i.test(k) && typeof o[k] === 'number' && o[k] > 0) tolMil = o[k] * 39.3700787;
            else if (o[k] && typeof o[k] === 'object') stack.push(o[k]);
          }
        }
      }
    } catch (e) {}
    const tol = Math.round(tolMil * 100) / 100;
    out.lengthTune.toleranceMil = tol;
    const targetResid = Math.min(TARGET_RESID, Math.max(0.5, tol * 0.2));
    out.lengthTune.targetResidualMil = Math.round(targetResid * 100) / 100;
    for (const pair of PAIRS) {
      const label = String(pair.name || ''), pnet = String(pair.positive || ''), nnet = String(pair.negative || '');
      let lp = netLen(pnet), ln = netLen(nnet);
      const residual0 = Math.abs(lp - ln);
      if (residual0 <= tol - 0.1) {
        out.pairs.push({ name: label, positive: pnet, negative: nnet, residualBefore: Math.round(residual0 * 100) / 100, residualAfter: Math.round(residual0 * 100) / 100, bumps: 0, status: 'within-tolerance' });
        continue;
      }
      const shortNet = lp < ln ? pnet : nnet;
      let remaining = residual0 - targetResid, bumps = 0, lastWhy = '';
      while (remaining > 0.8 && bumps < 6) {
        let chosen = null;
        const dOpts = [];
        for (const f of [1 / 2, 1 / 3, 1 / 4]) { const d = remaining * f; if (d >= 1.2) dOpts.push(Math.round(d * 100) / 100); }
        for (const fx of [24, 14, 8, 5, 3]) if (fx <= remaining / 2 + 0.01) dOpts.push(fx);
        const uniq = [];
        for (const d of dOpts) if (uniq.indexOf(d) < 0) uniq.push(d);
        uniq.sort(function (a, b) { return b - a; });
        for (const d of uniq) {
          for (const cfg2 of [[14, 5, 9], [10, 4, 7], [8, 3, 5], [6, 2, 5], [4, 1.5, 5]]) {
            const c = findBump(shortNet, d, cfg2[0], cfg2[1], cfg2[2]);
            if (c) { chosen = c; break; }
          }
          if (chosen) break;
        }
        if (!chosen) { lastWhy = 'no-free-bump:' + uniq.length; break; }
        try {
          await eda.pcb_PrimitiveLine.delete(chosen.seg.id);
          chosen.seg.active = false;
          revert.deletedLines.push({ net: chosen.seg.net, layer: chosen.seg.layer, x1: chosen.seg.x1, y1: chosen.seg.y1, x2: chosen.seg.x2, y2: chosen.seg.y2, w: chosen.seg.w });
          for (let i = 0; i < chosen.pts.length - 1; i++) {
            const a = chosen.pts[i], b = chosen.pts[i + 1];
            if (Math.hypot(b[0] - a[0], b[1] - a[1]) < 0.5) continue;
            const cr = await eda.pcb_PrimitiveLine.create(shortNet, chosen.seg.layer, a[0], a[1], b[0], b[1], chosen.seg.w, false);
            const cid = cr && cr.getState_PrimitiveId ? cr.getState_PrimitiveId() : '';
            if (cid) {
              revert.createdLines.push(cid);
              tracks.push({ id: cid, layer: chosen.seg.layer, net: shortNet, w: chosen.seg.w, x1: a[0], y1: a[1], x2: b[0], y2: b[1], active: true, bump: true, box: mkBox(Math.min(a[0], b[0]) - chosen.seg.w, Math.min(a[1], b[1]) - chosen.seg.w, Math.max(a[0], b[0]) + chosen.seg.w, Math.max(a[1], b[1]) + chosen.seg.w) });
            }
          }
          bumpSegs.push({ layer: chosen.seg.layer, a: chosen.pts[1], b: chosen.pts[2] });
          bumpSegs.push({ layer: chosen.seg.layer, a: chosen.pts[2], b: chosen.pts[3] });
          bumpSegs.push({ layer: chosen.seg.layer, a: chosen.pts[3], b: chosen.pts[4] });
          remaining -= 2 * chosen.depth;
          bumps++;
        } catch (e) { lastWhy = String(e && e.message || e).slice(0, 100); break; }
      }
      lp = netLen(pnet); ln = netLen(nnet);
      const residual = Math.abs(lp - ln);
      out.pairs.push({
        name: label, positive: pnet, negative: nnet, shorterNet: shortNet,
        residualBefore: Math.round(residual0 * 100) / 100, residualAfter: Math.round(residual * 100) / 100,
        bumps: bumps, status: bumps > 0 ? 'tuned' : 'no-bump', why: lastWhy
      });
    }
  }
  // 差分对实际布线宽度直方图（让报告如实反映布线器结果）
  const pairNets = {};
  for (const p of PAIRS) { pairNets[String(p.positive || '')] = true; pairNets[String(p.negative || '')] = true; }
  const widthHist = {};
  for (const t of tracks) {
    if (!t.active || !pairNets[t.net]) continue;
    const key = String(Math.round(t.w * 100) / 100);
    widthHist[key] = (widthHist[key] || 0) + 1;
  }
  out.pairTrackWidths = widthHist;
  out.physicalFix = { deletedVias: out.deletedVias, viaMoves: out.viaMoves, nudges: out.nudges, errors: out.errors };

  const changed = revert.createdLines.length || revert.createdVias.length || revert.deletedLines.length || revert.deletedVias.length;
  if (!changed) {
    out.final = out.start;
    out.kept = true;
    out.note = '无物理/等长修复改动';
  } else {
    try { await eda.pcb_Document.save(); } catch (e) {}
    await sleep(1000);
    const after = await drc();
    const diffAfter = after.filter(isDiff).length;
    const nonDiffAfter = after.length - diffAfter;
    const ratAfter = await ratlines();
    const diff0 = out.start.diff, nonDiff0 = out.start.total - diff0;
    out.final = {
      total: after.length, diff: diffAfter, nonDiff: nonDiffAfter, ratlines: ratAfter,
      issues: after.slice(0, 30).map(function (x) { return { rule: String(x.ruleName || ''), err: String(x.errorType || ''), t1: String(x.obj1Type || ''), t2: String(x.obj2Type || ''), pos: x.position }; })
    };
    const ok = after.length < out.start.total && diffAfter <= diff0 && nonDiffAfter <= nonDiff0 && ratAfter <= rat0;
    out.kept = ok;
    if (ok) {
      out.note = '已应用物理修复/等长，DRC ' + out.start.total + '→' + after.length;
    } else {
      out.reverted = true;
      for (const id of revert.createdLines) { try { await eda.pcb_PrimitiveLine.delete(id); } catch (e) {} }
      for (const id of revert.createdVias) { try { await eda.pcb_PrimitiveVia.delete(id); } catch (e) {} }
      for (const s of revert.deletedLines) { try { await eda.pcb_PrimitiveLine.create(s.net, s.layer, s.x1, s.y1, s.x2, s.y2, s.w, false); } catch (e) {} }
      for (const v of revert.deletedVias) { try { await eda.pcb_PrimitiveVia.create(v.net, v.x, v.y, v.h, v.d); } catch (e) {} }
      try { await eda.pcb_Document.save(); } catch (e) {}
      await sleep(600);
      for (const p of out.pairs) if (p.status === 'tuned') p.status = 'reverted';
      out.note = '修复候选未满足 DRC 验收条件（total<before 且不增非差分违例/飞线），已整体回退';
    }
  }
  out.timings = { total: Date.now() - T0 };
} catch (e) { out.error = String(e && e.stack || e).slice(0, 1200); }
return out;
"""

POUR_JS = """
const POURS = __POURS__;
const W = __BOARD_W__;
const H = __BOARD_H__;
const INSET = 12;
const sleep = function (ms) { return new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('pr' + Math.random(), ms, r); }); };
const out = { created: [], poured: [], layers: [] };
// 清理上次流水线创建的覆铜边框，保证重复运行幂等
try {
  for (const pid of await eda.pcb_PrimitivePour.getAllPrimitiveId() || []) {
    try {
      const b = await eda.pcb_PrimitivePour.get(pid);
      const nm = b && b.getState_PourName ? String(b.getState_PourName() || '') : '';
      if (nm.indexOf('wb_pour_') === 0) await eda.pcb_PrimitivePour.delete(pid);
    } catch (e) {}
  }
} catch (e) {}
for (const p of POURS) {
  for (const layer of p.layers) {
    try {
      const rect = Array.isArray(p.rect) && p.rect.length === 4 ? p.rect : null;
      const rx = rect ? +rect[0] : INSET;
      const ry = rect ? +rect[1] : INSET;
      const rw = rect ? +rect[2] : Math.max(10, W - 2 * INSET);
      const rh = rect ? +rect[3] : Math.max(10, H - 2 * INSET);
      const poly = eda.pcb_MathPolygon.createPolygon(['R', rx, ry, rw, rh, 0, 0]);
      const fill = p.fill === 'grid' ? '90grid' : (p.fill === 'grid45' ? '45grid' : 'solid');
      const bord = await eda.pcb_PrimitivePour.create(String(p.net), layer, poly, fill, false, String(p.name) + '_' + layer, 0, 10, false);
      const id = bord && bord.getState_PrimitiveId ? bord.getState_PrimitiveId() : '';
      out.created.push({ id: id, net: p.net, layer: layer });
    } catch (e) { out.err = String(e && e.message || e).slice(0, 160); }
  }
}
try { await eda.pcb_Document.save(); } catch (e) {}
await sleep(600);
try {
  const poured = await eda.pcb_PrimitivePour.rebuildAllCopperRegions() || [];
  out.poured = poured.map(function (p) { return { id: p.getState_PrimitiveId ? p.getState_PrimitiveId() : (p.primitiveId || ''), layer: p.getState_Layer ? p.getState_Layer() : null }; });
  out.pouredCount = poured.length;
  out.pouredIds = (await eda.pcb_PrimitivePoured.getAllPrimitiveId() || []).length;
  out.borders = (await eda.pcb_PrimitivePour.getAllPrimitiveId() || []).length;
} catch (e) { out.rebuildErr = String(e && e.message || e).slice(0, 200); }
await sleep(800);
try { await eda.pcb_Document.save(); } catch (e) {}
out.layers = out.created.map(function (c) { return c.layer; });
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
      obj1Id: String(issues[i].obj1 || ''), obj2Id: String(issues[i].obj2 || ''),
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
try { out.drcRuleName = await eda.pcb_Drc.getCurrentRuleConfigurationName(); } catch (e) { out.drcRuleName = ''; }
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


def _backup_project_for_slotfix(case: Path) -> str | None:
    """槽区绕行会改写走线；跑之前把工程目录复制到 .tmp，回退异常时可用于人工恢复。"""
    src = _declared_project(case)
    if src is None or not src.exists():
        return None
    repo = Path(__file__).resolve().parents[2]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = repo / ".tmp" / f"slotfix-backup-{case.name}-{stamp}"
    if dest.exists():
        dest = repo / ".tmp" / f"slotfix-backup-{case.name}-{stamp}-{int(time.time() * 1000) % 1000}"
    try:
        shutil.copytree(src, dest)
    except OSError:
        return None
    return str(dest)


def _inner_pours(case: Path) -> list[dict]:
    """可选内层覆铜配置：eda.json 的 innerPour（对象或数组）。"""
    config = case / "eda.json"
    if not config.exists():
        return []
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    raw = data.get("innerPour") if isinstance(data, dict) else None
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        net = str(item.get("net") or "").strip()
        layers = item.get("layers", item.get("layer"))
        if isinstance(layers, (int, str)):
            layers = [layers]
        if not isinstance(layers, list):
            continue
        clean: list[int] = []
        for l in layers:
            try:
                lid = int(l)
            except (TypeError, ValueError):
                continue
            if 1 <= lid <= 46 and lid not in clean:
                clean.append(lid)
        if net and clean:
            entry = {
                "net": net,
                "layers": clean,
                "fill": str(item.get("fill") or "solid"),
                "name": str(item.get("name") or f"wb_pour_{net}"),
            }
            rect = item.get("rect")
            if isinstance(rect, (list, tuple)) and len(rect) == 4:
                try:
                    vals = [float(v) for v in rect]
                except (TypeError, ValueError):
                    vals = []
                if len(vals) == 4 and vals[2] > 0 and vals[3] > 0:
                    entry["rect"] = vals
            out.append(entry)
    return out


def _pour_js(pours: list[dict], board_mm: tuple[float, float]) -> str:
    width_mil = round(float(board_mm[0]) * MM_TO_MIL, 1)
    height_mil = round(float(board_mm[1]) * MM_TO_MIL, 1)
    return (
        POUR_JS
        .replace("__POURS__", json.dumps(pours, ensure_ascii=False))
        .replace("__BOARD_W__", repr(width_mil))
        .replace("__BOARD_H__", repr(height_mil))
    )


def _slotfix_js(board_mm: tuple[float, float]) -> str:
    """槽区绕行脚本需要板框尺寸做边界避让（板框由 prepare 重画在 0..W × 0..H）。"""
    width_mil = round(float(board_mm[0]) * MM_TO_MIL, 1)
    height_mil = round(float(board_mm[1]) * MM_TO_MIL, 1)
    return (
        SLOTFIX_JS
        .replace("__BOARD_W__", repr(width_mil))
        .replace("__BOARD_H__", repr(height_mil))
    )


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
    differential_pairs: list[dict] | None = None,
    fixed_placement: dict | None = None,
    mounting_holes: list[dict] | None = None,
) -> dict:
    """文档树没就绪时重试一次：这是竞态，不是错误，重试比加长超时更靠谱。"""
    import time

    last_error: Exception | None = None
    for attempt in range(2):
        try:
            return run_invoke(session, _prepare_js(size, gap, order, via_pads, edge_refs, layout_plan, layers, differential_pairs, fixed_placement, mounting_holes), timeout_ms=timeout_ms)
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
    """可选铜层数：eda.json 的 layers/copperLayers，或 ir.json 的 board_layers，仅接受 2..6。"""
    value = None
    config = case / "eda.json"
    if config.exists():
        try:
            data = json.loads(config.read_text(encoding="utf-8"))
            value = data.get("layers", data.get("copperLayers"))
        except (OSError, json.JSONDecodeError):
            value = None
    if value is None:
        ir_path = case / "ir.json"
        if ir_path.exists():
            try:
                value = IR.load(ir_path).board_layers
            except Exception:  # noqa: BLE001
                value = None
    if value is None:
        return None
    try:
        layers = int(value)
        return layers if 2 <= layers <= 6 else None
    except (TypeError, ValueError):
        return None


def _differential_pairs(case: Path, design: dict | None = None) -> list[dict]:
    """读取 IR 的差分对与 eda.json 的 diffPairRules/stackupModel，生成给 EDA/布线器的配置。"""
    ir_path = case / "ir.json"
    if not ir_path.exists():
        return []
    try:
        ir = IR.load(ir_path)
    except Exception:  # noqa: BLE001
        return []
    if not ir.differential_pairs:
        return []
    if design is None:
        try:
            design = imp_mod.design(case)
        except Exception:  # noqa: BLE001
            design = None
    designed = {str(item.get("name")): item for item in (design or {}).get("pairs", [])}
    cfg: dict = {}
    eda_path = case / "eda.json"
    if eda_path.exists():
        try:
            raw = json.loads(eda_path.read_text(encoding="utf-8"))
            if isinstance(raw.get("diffPairRules"), dict):
                cfg = raw["diffPairRules"]
        except (OSError, json.JSONDecodeError):
            cfg = {}

    def _num(value, default: float) -> float:
        try:
            number = float(value)
            return number if number > 0 else default
        except (TypeError, ValueError):
            return default

    default_width = _num(cfg.get("widthMil"), 6.0)
    default_gap = _num(cfg.get("gapMil"), 6.0)
    default_guard = _num(cfg.get("guardMil"), 12.0)
    out: list[dict] = []
    for pair in ir.differential_pairs:
        sol = designed.get(pair.name) or {}
        out.append({
            "name": pair.name,
            "positive": pair.positive_net,
            "negative": pair.negative_net,
            "impedanceOhm": pair.impedance_ohm,
            "width": _num(sol.get("widthMil"), _num(pair.width_mil, default_width)),
            "gap": _num(sol.get("gapMil"), _num(pair.gap_mil, default_gap)),
            "guard": _num(pair.guard_mil, default_guard),
        })
    return out


def _pair_classes(case: Path, design: dict | None = None) -> list[dict]:
    return [
        {"name": p["name"], "pairs": [p["name"]], "width": p["width"], "gap": p["gap"], "guard": p["guard"]}
        for p in _differential_pairs(case, design)
    ]


def _diff_net_classes(case: Path, design: dict | None = None) -> list[dict]:
    """按阻抗设计线宽把差分对网络编成布线器 net class。

    实测 pairClasses.width 未作用于极速自动布线器（走线仍是默认 10mil），
    改由 classes 显式给出线宽后走线确实变为设计线宽（焊盘/过孔附近仍可能颈缩）。
    """
    groups: dict[float, list[str]] = {}
    for p in _differential_pairs(case, design):
        try:
            width = float(p.get("width") or 0)
        except (TypeError, ValueError):
            width = 0.0
        if width <= 0:
            continue
        nets = groups.setdefault(width, [])
        for net in (p.get("positive"), p.get("negative")):
            if net and str(net) not in nets:
                nets.append(str(net))
    out: list[dict] = []
    for idx, (width, nets) in enumerate(sorted(groups.items(), key=lambda kv: -kv[0]), start=1):
        if nets:
            out.append({"name": f"DIFF_{idx}", "nets": nets, "width": width, "priority": 15})
    return out


def _tune_config(case: Path) -> dict:
    """读取 eda.json 的 lengthTune 配置：enabled / physicalFix / targetResidualMil。默认全开。"""
    cfg: dict = {"enabled": True, "physicalFix": True, "targetResidualMil": 2.0}
    config = case / "eda.json"
    if not config.exists():
        return cfg
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return cfg
    raw = data.get("lengthTune") if isinstance(data, dict) else None
    if raw is False:
        cfg["enabled"] = False
        cfg["physicalFix"] = False
    elif isinstance(raw, dict):
        if raw.get("enabled") is False:
            cfg["enabled"] = False
        if raw.get("physicalFix") is False:
            cfg["physicalFix"] = False
        target = raw.get("targetResidualMil")
        if isinstance(target, (int, float)) and target > 0:
            cfg["targetResidualMil"] = float(target)
    return cfg


def _route_rules(case: Path) -> dict:
    """eda.json 的 routeRules（传给极速引擎 engineConfig.rules，值单位 mil）。"""
    config = case / "eda.json"
    if not config.exists():
        return {}
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    value = data.get("routeRules") if isinstance(data, dict) else None
    return value if isinstance(value, dict) else {}


def _pair_engine_options(case: Path) -> dict:
    """eda.json 的 diffPairEngine（传给极速引擎 engineConfig.pair，例如 skew/twist）。"""
    config = case / "eda.json"
    if not config.exists():
        return {}
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    value = data.get("diffPairEngine") if isinstance(data, dict) else None
    return value if isinstance(value, dict) else {}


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
                    entry_ref = {"ref": str(item["ref"]), "side": str(item.get("side") or "")}
                    if isinstance(item.get("rotation"), (int, float)):
                        entry_ref["rotation"] = float(item["rotation"])
                    out.append(entry_ref)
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
    try:
        ir_edges = compute_edge_layout(case)
    except Exception:  # noqa: BLE001 - IR 驱动贴边失败不影响显式配置
        ir_edges = []
    for item in ir_edges:
        ref = str(item.get("ref") or "")
        if ref and ref not in existing:
            out.append(item)
            existing.add(ref)
    return out


def _mounting_holes(case: Path) -> list[dict]:
    # eda.json mountingHoles 与 IR mounting_holes 合并；IR 未给坐标时由布局规划器自动排布到板角。
    try:
        return compute_mounting_holes(case)
    except Exception:  # noqa: BLE001 - 配置异常时回退空列表，不阻断主流程
        return []


def _fixed_placement(case: Path) -> dict:
    # eda.json 的 fixedPlacement：{ref: {xMm, yMm, rotation?}}，mm 坐标、板左下角原点、器件外框中心。
    config = case / "eda.json"
    if not config.exists():
        return {}
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    raw = data.get("fixedPlacement") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for ref, item in raw.items():
        if not isinstance(item, dict):
            continue
        try:
            x_mm = float(item.get("xMm"))
            y_mm = float(item.get("yMm"))
        except (TypeError, ValueError):
            continue
        entry: dict = {"xMm": x_mm, "yMm": y_mm}
        rot = item.get("rotation")
        if isinstance(rot, (int, float)):
            entry["rotation"] = float(rot)
        out[str(ref)] = entry
    return out


def _prepare_js(
    board_mm: tuple[float, float],
    gap: int | None = None,
    order: list[str] | None = None,
    via_pads: list[str] | None = None,
    edge_refs: list[str] | None = None,
    layout_plan: dict | None = None,
    layers: int | None = None,
    differential_pairs: list[dict] | None = None,
    fixed_placement: dict | None = None,
    mounting_holes: list[dict] | None = None,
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
        .replace("__DIFF_PAIRS__", json.dumps(differential_pairs or [], ensure_ascii=False))
        .replace("__FIXED_PLACEMENT__", json.dumps(fixed_placement or {}, ensure_ascii=False))
        .replace("__MOUNTING_HOLES__", json.dumps(mounting_holes or [], ensure_ascii=False))
    )


def _route_watchdog(case: Path) -> dict:
    """读取 eda.json routeWatchdog（timeoutMs/stallMs）；默认墙钟超时 780s、停滞检测关闭。"""
    cfg = {"timeoutMs": 780000, "stallMs": 0}
    config = case / "eda.json"
    if not config.exists():
        return cfg
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return cfg
    raw = data.get("routeWatchdog") if isinstance(data, dict) else None
    if isinstance(raw, dict):
        for key, out_key in (("timeoutMs", "timeoutMs"), ("stallMs", "stallMs")):
            value = raw.get(key)
            if isinstance(value, (int, float)) and value > 0:
                cfg[out_key] = int(value)
        if cfg["stallMs"] > cfg["timeoutMs"]:
            cfg["stallMs"] = cfg["timeoutMs"]
    return cfg


def _route_js(nets: list[str], pair_classes: list[dict] | None = None, pair_options: dict | None = None,
              route_rules: dict | None = None, diff_classes: list[dict] | None = None,
              watchdog: dict | None = None) -> str:
    classes = [
        {"name": "PWR", "nets": [n for n in nets if n != "GND"], "width": 12, "priority": 20},
        {"name": "GND", "nets": ["GND"] if "GND" in nets else [], "width": 12, "priority": 10},
    ]
    classes.extend(diff_classes or [])
    classes = [c for c in classes if c["nets"]]
    wd = watchdog or {}
    timeout_ms = int(wd.get("timeoutMs") or 780000)
    stall_ms = int(wd.get("stallMs") or 0)
    return (ROUTE_JS
            .replace("__CLASSES__", json.dumps(classes, ensure_ascii=False))
            .replace("__PAIR_CLASSES__", json.dumps(pair_classes or [], ensure_ascii=False))
            .replace("__PAIR_OPTIONS__", json.dumps(pair_options or {}, ensure_ascii=False))
            .replace("__ROUTE_RULES__", json.dumps(route_rules or {}, ensure_ascii=False))
            .replace("__ROUTE_TIMEOUT_MS__", str(max(1, timeout_ms)))
            .replace("__ROUTE_STALL_MS__", str(max(0, stall_ms))))


def _stitch_js(via_pads: list[str], nets: list[str], pair_classes: list[dict] | None = None,
               pair_options: dict | None = None, route_rules: dict | None = None,
               diff_classes: list[dict] | None = None) -> str:
    classes = [
        {"name": "PWR", "nets": [n for n in nets if n != "GND"], "width": 12, "priority": 20},
        {"name": "GND", "nets": ["GND"] if "GND" in nets else [], "width": 12, "priority": 10},
    ]
    classes.extend(diff_classes or [])
    classes = [c for c in classes if c["nets"]]
    return (VIA_STITCH_JS
            .replace("__VIA_PADS__", json.dumps(via_pads, ensure_ascii=False))
            .replace("__CLASSES__", json.dumps(classes, ensure_ascii=False))
            .replace("__PAIR_CLASSES__", json.dumps(pair_classes or [], ensure_ascii=False))
            .replace("__PAIR_OPTIONS__", json.dumps(pair_options or {}, ensure_ascii=False))
            .replace("__ROUTE_RULES__", json.dumps(route_rules or {}, ensure_ascii=False)))


def _tune_js(board_mm: tuple[float, float], pairs: list[dict], cfg: dict) -> str:
    width_mil = round(board_mm[0] * MM_TO_MIL, 1)
    height_mil = round(board_mm[1] * MM_TO_MIL, 1)
    pair_list = [
        {"name": p.get("name", ""), "positive": p.get("positive", ""), "negative": p.get("negative", "")}
        for p in pairs
    ]
    return (
        TUNE_JS
        .replace("__TUNE_BOARD_W__", repr(width_mil))
        .replace("__TUNE_BOARD_H__", repr(height_mil))
        .replace("__TUNE_ENABLED__", "true" if cfg.get("enabled", True) else "false")
        .replace("__TUNE_PHYS__", "true" if cfg.get("physicalFix", True) else "false")
        .replace("__TUNE_TARGET__", repr(float(cfg.get("targetResidualMil", 2.0))))
        .replace("__TUNE_PAIRS__", json.dumps(pair_list, ensure_ascii=False))
    )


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
    try:
        impedance_design = imp_mod.design(case)
    except Exception:  # noqa: BLE001
        impedance_design = None
    differential_pairs = _differential_pairs(case, impedance_design)
    pair_classes = _pair_classes(case, impedance_design)
    diff_classes = _diff_net_classes(case, impedance_design)
    pair_options = _pair_engine_options(case)
    route_rules = _route_rules(case)
    layout_plan = build_layout_plan(case, enabled_override=layout_rules)

    prepared = _prepare_with_retry(
        session, size, timeout_ms, gap_mil, _module_order(case), _via_pads(case), _edge_refs(case),
        layout_plan, copper_layers, differential_pairs, _fixed_placement(case), _mounting_holes(case),
    )
    stages.append(StageResult("prepare", True, prepared))
    precheck = prepared.get("layoutPrecheck") if isinstance(prepared.get("layoutPrecheck"), dict) else None
    if precheck is not None and precheck.get("ok") is False:
        raise RuntimeError(
            "LAYOUT_PRECHECK：布局预检未通过，已阻止进入布线"
            f"（overlaps={precheck.get('overlaps')} outOfBoard={precheck.get('outOfBoard')} "
            f"fanoutBlocked={precheck.get('fanoutBlocked')} edgeErrors={precheck.get('edgeErrors')} "
            f"holeErrors={precheck.get('holeErrors')}）"
        )

    nets = power_nets(case)
    route_watchdog = _route_watchdog(case)
    routed = run_invoke(
        session,
        _route_js(nets, pair_classes, pair_options, route_rules, diff_classes, route_watchdog),
        timeout_ms=timeout_ms,
    )
    stages.append(StageResult("route", True, routed))
    if routed.get("watchdog"):
        wd = routed.get("watchdog") if isinstance(routed.get("watchdog"), dict) else {}
        raise RuntimeError(
            "ROUTE_WATCHDOG：自动布线超时/停滞已取消"
            f"（timedOut={bool(wd.get('timedOut'))} stalled={bool(wd.get('stalled'))} "
            f"elapsedMs={wd.get('elapsedMs')} progress={wd.get('progress')} lastLog={routed.get('lastLog', '')!r}）"
        )

    # 中心焊盘打过孔 + KEEP 补布。
    # 必须放在布线之后：REMOVE 模式会把刚放的过孔一起清掉。
    via_pads = _via_pads(case)
    if via_pads:
        stitched = run_invoke(
            session, _stitch_js(via_pads, nets, pair_classes, pair_options, route_rules, diff_classes),
            timeout_ms=timeout_ms,
        )
        stages.append(StageResult("stitch", True, stitched))
        routed = {
            **routed,
            "ratlines": stitched.get("ratlines", routed.get("ratlines")),
            "tracks": stitched.get("tracks", routed.get("tracks")),
            "vias": stitched.get("vias", routed.get("vias")),
            "viaPads": stitched.get("viaPads"),
        }

    # 槽区绕行（实验，--slot-fix 显式开启）：EDA 自动布线器不避让槽区（Slot Region）。
    # 按 DRC 的 Track/Slot Region id 定位越线走线，生成绕槽候选并做分层焊盘/过孔/走线碰撞检查；
    # 改完若未同时减少穿槽且不新增违例会自动回退。跑之前先把工程目录备份到 .tmp。
    if slot_fix:
        slot_backup = _backup_project_for_slotfix(case)
        slot_fixed = run_invoke(session, _slotfix_js(size), timeout_ms=timeout_ms) or {}
        if slot_backup:
            slot_fixed["backupDir"] = slot_backup
        if slot_fixed.get("revertUncertain"):
            slot_fixed["restoreHint"] = (
                "槽区绕行回退后 DRC/走线数与基线不一致，可从 backupDir 恢复工程目录（先关闭当前会话再覆盖）"
            )
        stages.append(StageResult("slotfix", True, slot_fixed))
    else:
        slot_fixed = {"skipped": "disabled（槽区绕行默认关闭，见 docs/probes/LAYER-PROBE-G4-1.md）"}

    # 物理 DRC 修复 + 差分对等长（自研 U 形凸起）：单次保存后做最终 DRC，未改善则整体回退
    tune_cfg = _tune_config(case)
    if (tune_cfg.get("enabled", True) and differential_pairs) or tune_cfg.get("physicalFix", True):
        tuned = run_invoke(session, _tune_js(size, differential_pairs, tune_cfg), timeout_ms=timeout_ms) or {}
        stages.append(StageResult("tune", True, tuned))
    else:
        tuned = {"skipped": "disabled（eda.json lengthTune.enabled=false）"}

    # 可选内层覆铜平面：先建覆铜边框并保存，再重建填充（不保存直接 rebuild 会返回空）
    inner_pours = _inner_pours(case)
    if inner_pours:
        poured = run_invoke(session, _pour_js(inner_pours, size), timeout_ms=timeout_ms) or {}
        stages.append(StageResult("pour", True, poured))
    else:
        poured = {"skipped": "未配置 eda.json innerPour"}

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
        "routeWatchdog": route_watchdog,
        "routeJob": {"jobId": routed.get("jobId"), "progress": routed.get("progress"), "lastLog": routed.get("lastLog")},
        "drc": finished.get("drc"),
        "drcByType": finished.get("drcByType"),
        "slotRegions": prepared.get("slotRegions") or [],
        "slotViolations": finished.get("slotViolations") or [],
        "files": finished.get("files"),
        "gapMil": gap_mil,
        "layers": prepared.get("copperLayers") or copper_layers,
        "enabledCopperLayers": prepared.get("enabledCopperLayers") or [],
        "stackup": prepared.get("stackup"),
        "differentialPairs": prepared.get("differentialPairs") or [],
        "differentialPairResults": prepared.get("diffPairResults") or [],
        "pairClasses": pair_classes,
        "impedanceDesign": impedance_design,
        "pairEngineOptions": pair_options,
        "routeRules": route_rules,
        "slotFix": slot_fixed,
        "drcTune": tuned,
        "physicalFix": tuned.get("physicalFix"),
        "lengthTune": tuned.get("lengthTune"),
        "pairTrackWidths": tuned.get("pairTrackWidths"),
        "innerPour": poured,
        "layoutPlan": layout_plan.get("summary"),
        "layoutRules": prepared.get("layoutRules"),
        "fixedPlacement": prepared.get("fixedPlacement"),
        "obstacleAvoid": prepared.get("obstacleAvoid"),
        "layoutPrecheck": prepared.get("layoutPrecheck"),
        "mountingHoles": prepared.get("mountingHoles") or [],
        "drcRuleName": finished.get("drcRuleName") or "",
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
