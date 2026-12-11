"""PCB 流水线：导入变更 → 布局 → 布线 → DRC → 导出制造文件。

三段式：prepare / route / finish。每段是一次独立 invoke，失败能定位到具体阶段，
不会出现"跑了两分钟最后告诉你失败了但不知道在哪一步"。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .eda import run_invoke
from .ir import IR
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
// 窗口刚打开时 getCurrentProjectInfo 可能还是空，先等一会儿
// 实测窗口刚打开时文档树要 10s 以上才就绪，等短了就会拿到 undefined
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
if (pcbs.length > 1) {
  var names = [];
  for (var pk = 0; pk < pcbs.length; pk++) { if (pcbs[pk]) names.push(pcbs[pk].name); }
  throw new Error('MULTI_PCB：工程里有 ' + pcbs.length + ' 块 PCB（' + names.join('、') + '），请先清理');
}
const pcb = pcbs[0];
try {
  var schList = await eda.dmt_Schematic.getAllSchematicsInfo();
  out.sourceSchematic = (schList || []).filter(Boolean).map(function (s) { return s.name; }).join(',');
} catch (e) { out.sourceSchematic = '(读取失败)'; }
await eda.dmt_EditorControl.openDocument(pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000);
out.imported = await eda.pcb_Document.importChanges(null, true);
await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('wb' + Math.random(), 2000, r); });

var lines = await eda.pcb_PrimitiveLine.getAllPrimitiveId() || [];
for (var i = 0; i < lines.length; i++) { await eda.pcb_PrimitiveLine.delete(lines[i]); }
var vias = await eda.pcb_PrimitiveVia.getAllPrimitiveId() || [];
for (var j = 0; j < vias.length; j++) { await eda.pcb_PrimitiveVia.delete(vias[j]); }
await eda.pcb_Document.clearRouting();

const W = __BOARD_W__;
const H = __BOARD_H__;

// 板框：11 = Board Outline Layer。
// getPrimitiveBoardLine() 在 4.1.126 上即使有板框也返回 undefined，
// 靠它判断"有没有"会每次叠一层，所以改成"先清后画"。
try {
  var olds = await eda.pcb_PrimitivePolyline.getAllPrimitiveId() || [];
  for (var oi = 0; oi < olds.length; oi++) { await eda.pcb_PrimitivePolyline.delete(olds[oi]); }
} catch (e) { /* 没有折线时忽略 */ }
const poly = eda.pcb_MathPolygon.createPolygon([0, 0, 'L', W, 0, W, H, 0, H, 0, 0]);
await eda.pcb_PrimitivePolyline.create('', 11, poly, 10, true);
const ids = await eda.pcb_PrimitiveComponent.getAllPrimitiveId() || [];
const comps = [];
for (const id of ids) {
  const c = await eda.pcb_PrimitiveComponent.get(id);
  if (!c) continue;

  // 优先用器件整体包围盒（含丝印/本体/装配外框）。
  // 只用焊盘盒子会让继电器、端子、排针这类"本体远大于焊盘"的器件互相压。
  var compBox = null;
  try {
    var cb = await eda.pcb_Primitive.getPrimitivesBBox([id]);
    if (cb && isFinite(cb.minX) && isFinite(cb.maxX)) compBox = cb;
  } catch (e) { /* 退化为焊盘包围盒 */ }
  if (compBox) {
    // 锚点不等于包围盒中心：记录偏移，摆放时按"盒心"对齐，否则本体照样会压
    comps.push({
      id: id, ref: c.designator, anchorX: c.x, anchorY: c.y,
      ox: (compBox.minX + compBox.maxX) / 2 - c.x,
      oy: (compBox.minY + compBox.maxY) / 2 - c.y,
      w: Math.max(compBox.maxX - compBox.minX, 80),
      h: Math.max(compBox.maxY - compBox.minY, 60),
      boxed: -1,
    });
    continue;
  }

  const pads = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(id) || [];
  var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  var boxed = 0;
  for (const p of pads) {
    var pid = String(p.primitiveId || p || '');
    if (pid) {
      // 必须用焊盘的包围盒算，不能只用焊盘中心：
      // 只取中心会让电阻/电容/排针的高度算成 0，被兜底成 40 mil，器件就会叠在一起。
      try {
        var bb = await eda.pcb_Primitive.getPrimitivesBBox([pid]);
        if (bb && isFinite(bb.minX) && isFinite(bb.maxX)) {
          boxed++;
          if (bb.minX < minX) minX = bb.minX;
          if (bb.maxX > maxX) maxX = bb.maxX;
          if (bb.minY < minY) minY = bb.minY;
          if (bb.maxY > maxY) maxY = bb.maxY;
          continue;
        }
      } catch (e) { /* 拿不到包围盒就退回中心点 */ }
    }
    var px = +p.x, py = +p.y;
    if (!isFinite(px) || !isFinite(py)) continue;
    if (px < minX) minX = px;
    if (px > maxX) maxX = px;
    if (py < minY) minY = py;
    if (py > maxY) maxY = py;
  }
  if (!isFinite(minX)) { minX = c.x - 60; maxX = c.x + 60; minY = c.y - 60; maxY = c.y + 60; }
  comps.push({
    id: id, ref: c.designator, anchorX: c.x, anchorY: c.y,
    ox: (minX + maxX) / 2 - c.x, oy: (minY + maxY) / 2 - c.y,
    w: Math.max(maxX - minX, 80), h: Math.max(maxY - minY, 60), boxed: boxed,
  });
}

// 占板率：器件包围盒总面积 / 板面积，用来判断板子是不是开得过大
var usedArea = 0;
for (var ua = 0; ua < comps.length; ua++) usedArea += comps[ua].w * comps[ua].h;
out.utilization = Math.round(usedArea / (W * H) * 1000) / 10;

// 按功能模块排序：同一模块的器件在布局里挨在一起（modules.json 由 wishboard group 生成）
var ORDER = __ORDER__;
var orderIndex = {};
for (var oi2 = 0; oi2 < ORDER.length; oi2++) orderIndex[ORDER[oi2]] = oi2;
const prio = ['J1', 'J2', 'U3', 'U1', 'U2', 'SW1'];
comps.sort(function (a, b) {
  var oa = orderIndex[a.ref], ob = orderIndex[b.ref];
  var hasA = typeof oa === 'number', hasB = typeof ob === 'number';
  if (hasA && hasB && oa !== ob) return oa - ob;
  if (hasA !== hasB) return hasA ? -1 : 1;
  var pa = prio.indexOf(a.ref), pb = prio.indexOf(b.ref);
  if (pa !== pb) return (pa < 0 ? 99 : pa) - (pb < 0 ? 99 : pb);
  return (b.w * b.h) - (a.w * a.h);
});

// 网格均分：把板面切成 cols x rows 的格子，每个器件占一格并居中。
// 之前是"货架式"紧贴左下角，板子加大只会让空白更多，器件还是挤在一起。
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
var gridBottom = __MARGIN__ + cellH * rows;
var gridFits = (cellW >= maxW && cellH >= maxH);
out.grid = { used: gridFits, cols: cols, rows: rows, cellW: Math.round(cellW), cellH: Math.round(cellH), maxW: Math.round(maxW), maxH: Math.round(maxH) };

var gridBottom;
if (gridFits) {
  // 板子够大：均匀铺开，避免"挤一角、空一片"
  for (var gi = 0; gi < comps.length; gi++) {
    var gcol = gi % cols, grow = Math.floor(gi / cols);
    var gc = comps[gi];
    await eda.pcb_PrimitiveComponent.modify(gc.id, {
      x: __MARGIN__ + cellW * (gcol + 0.5) - gc.ox,
      y: __MARGIN__ + cellH * (grow + 0.5) - gc.oy,
    });
  }
  gridBottom = __MARGIN__ + cellH * rows;
} else {
  // 板面给不出统一格子（有大件）时：先分行，再把空余横向/纵向均匀摊开，
  // 而不是紧贴左下角堆——"挤在一角、大片空白"就是这么来的。
  var rowsData = [];
  var curRow = [], curW = 0, curH = 0;
  for (var si = 0; si < comps.length; si++) {
    var sc = comps[si];
    if (curRow.length && curW + sc.w + __GAP__ + __MARGIN__ > W) {
      rowsData.push({ items: curRow, width: curW, height: curH });
      curRow = []; curW = 0; curH = 0;
    }
    curRow.push(sc);
    curW += sc.w + __GAP__;
    if (sc.h > curH) curH = sc.h;
  }
  if (curRow.length) rowsData.push({ items: curRow, width: curW, height: curH });

  var totalH = 0;
  for (var ri = 0; ri < rowsData.length; ri++) totalH += rowsData[ri].height;
  var freeY = INNER_H - totalH - __GAP__ * (rowsData.length - 1);
  // 行距不做上限：上限会让器件挤在中间一条带，四周留下大片空白
  // 不设上限：空余就是要摊开，否则器件挤在下面、上面留白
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
      await eda.pcb_PrimitiveComponent.modify(it2.id, { x: xCursor + it2.w / 2 - it2.ox, y: yCursor + rd.height / 2 - it2.oy });
      xCursor += it2.w + gapX;
    }
    yCursor += rd.height + gapY;
  }
  gridBottom = yCursor - gapY;
  out.justified = { rows: rowsData.length, gapY: Math.round(gapY), lastRowCount: rowsData[rowsData.length - 1].items.length };
}
await eda.pcb_Document.save();
out.projectId = projectId;
out.pcbUuid = pcb.uuid;
out.pcbName = pcb.name;
out.components = comps.length;
out.usedHeight = Math.round(gridBottom);
out.boardW = W;
return out;
"""

ROUTE_JS = """
const out = {};
const job = await eda.pcb_Document.startAutoRouting({
  optimization: EPCB_AutoRoutingOptimization.ULTRA_FAST,
  existingPrimitiveMode: EPCB_AutoRoutingExistingPrimitiveMode.REMOVE,
  engineConfig: {
    layers: [{ id: 1, dir: 'V' }, { id: 2, dir: 'H' }],
    classes: __CLASSES__,
  },
});
var status = null;
for (var i = 0; i < 150; i++) {
  status = await eda.pcb_Document.getAutoJobStatus(job.jobId);
  var st = String((status && (status.state || status.status)) || '');
  if (/done|finish|complete|success|fail|error|cancel/i.test(st)) break;
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('wr' + Math.random(), 3000, r); });
}
out.state = status && status.state;
out.progress = status && status.progress;
await eda.pcb_Document.save();
var total = 0, page = 1;
for (;;) {
  var rl = await eda.pcb_Document.getRatlines({ page: page, pageSize: 200 });
  var items = (rl && rl.items) || [];
  total += items.length;
  if (items.length < 200) break;
  page += 1;
}
out.ratlines = total;
out.tracks = (await eda.pcb_PrimitiveLine.getAllPrimitiveId() || []).length;
out.vias = (await eda.pcb_PrimitiveVia.getAllPrimitiveId() || []).length;
return out;
"""

FINISH_JS = """
const out = {};
const DIR = '__OUTDIR__';
out.drcBanned = false;
var detail = await eda.pcb_Drc.checkDetailed({});
var issues = (detail && (detail.issues || detail.violations)) || [];
out.drc = issues.length;
var by = {};
for (var i = 0; i < issues.length; i++) {
  var k = String(issues[i].obj1Type || '') + '-' + String(issues[i].obj2Type || '');
  by[k] = (by[k] || 0) + 1;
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
    if actual != declared:
        raise ValueError(
            f"会话 {session[:8]}… 打开的是 {actual.name}，不是本案例的 {declared.name}。"
            f"请在客户端切换到 {declared.name} 后重试。"
        )


def _prepare_with_retry(session: str, size: tuple[float, float], timeout_ms: int, gap: int | None = None, order: list[str] | None = None) -> dict:
    """文档树没就绪时重试一次：这是竞态，不是错误，重试比加长超时更靠谱。"""
    import time

    last_error: Exception | None = None
    for attempt in range(2):
        try:
            return run_invoke(session, _prepare_js(size, gap, order), timeout_ms=timeout_ms)
        except Exception as exc:  # noqa: BLE001
            text = str(exc)
            transient = any(k in text for k in ("PROJECT_NOT_OPEN", "NO_PCB", "reading 'map'", "MULTI_PCB"))
            last_error = exc
            if attempt == 0 and transient:
                time.sleep(8)
                continue
            raise
    raise last_error  # pragma: no cover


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


def _prepare_js(board_mm: tuple[float, float], gap: int | None = None, order: list[str] | None = None) -> str:
    width_mil = round(board_mm[0] * MM_TO_MIL, 1)
    height_mil = round(board_mm[1] * MM_TO_MIL, 1)
    return (
        PREPARE_JS
        .replace("__BOARD_W__", repr(width_mil))
        .replace("__BOARD_H__", repr(height_mil))
        .replace("__MARGIN__", str(MARGIN_MIL))
        .replace("__GAP__", str(gap if gap is not None else GAP_MIL))
        .replace("__ORDER__", json.dumps(order or [], ensure_ascii=False))
    )


def _route_js(nets: list[str]) -> str:
    classes = [
        {"name": "PWR", "nets": [n for n in nets if n not in ("GND",)], "width": 12, "priority": 20},
        {"name": "GND", "nets": ["GND"] if "GND" in nets else [], "width": 12, "priority": 10},
    ]
    classes = [c for c in classes if c["nets"]]
    return ROUTE_JS.replace("__CLASSES__", json.dumps(classes, ensure_ascii=False))


def _finish_js(out_dir: Path) -> str:
    return FINISH_JS.replace("__OUTDIR__", out_dir.as_posix() + "/")


def run(
    case_dir: str | Path,
    session: str | None = None,
    *,
    board_mm: tuple[float, float] | None = None,
    out_dir: str | Path | None = None,
    timeout_ms: int = 900_000,
) -> dict:
    """跑完整条 PCB 链路，返回汇总（也写进 case_dir/out/pcb-report.json）。"""
    case = Path(case_dir).resolve()
    size = board_mm or board_from_ir(case)
    target = Path(out_dir) if out_dir else case / "out"
    target.mkdir(parents=True, exist_ok=True)
    session = resolve_session(session, _declared_project(case))
    _assert_project_matches(case, session)

    stages: list[StageResult] = []

    prepared = _prepare_with_retry(session, size, timeout_ms, _case_gap(case), _module_order(case))
    stages.append(StageResult("prepare", True, prepared))

    routed = run_invoke(session, _route_js(power_nets(case)), timeout_ms=timeout_ms)
    stages.append(StageResult("route", True, routed))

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
        "files": finished.get("files"),
        "stages": [{"name": s.name, "ok": s.ok} for s in stages],
    }
    report["pass"] = report["ratlines"] == 0 and report["drc"] == 0
    (case / "out").mkdir(parents=True, exist_ok=True)
    (case / "out" / "pcb-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report
