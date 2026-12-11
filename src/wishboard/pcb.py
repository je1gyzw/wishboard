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
GAP_MIL = 60


@dataclass
class StageResult:
    name: str
    ok: bool
    data: dict = field(default_factory=dict)
    note: str = ""


PREPARE_JS = """
const out = {};
// 窗口刚打开时 getCurrentProjectInfo 可能还是空，先等一会儿
var info = null;
for (var wi = 0; wi < 10; wi++) {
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
for (var pi = 0; pi < 10; pi++) {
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
  const pads = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(id) || [];
  var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const p of pads) {
    var px = +p.x, py = +p.y;
    if (!isFinite(px) || !isFinite(py)) continue;
    if (px < minX) minX = px;
    if (px > maxX) maxX = px;
    if (py < minY) minY = py;
    if (py > maxY) maxY = py;
  }
  if (!isFinite(minX)) { minX = c.x - 40; maxX = c.x + 40; minY = c.y - 40; maxY = c.y + 40; }
  comps.push({ id: id, ref: c.designator, w: Math.max(maxX - minX, 60) + __GAP__, h: Math.max(maxY - minY, 40) + __GAP__ });
}

const prio = ['J1', 'J2', 'U3', 'U1', 'U2', 'SW1'];
comps.sort(function (a, b) {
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
    await eda.pcb_PrimitiveComponent.modify(comps[gi].id, {
      x: __MARGIN__ + cellW * (gcol + 0.5),
      y: __MARGIN__ + cellH * (grow + 0.5),
    });
  }
  gridBottom = __MARGIN__ + cellH * rows;
} else {
  // 板子紧张：退回货架式紧凑排布，格子装不下还硬铺只会互相压
  var sx = __MARGIN__, sy = __MARGIN__, rowH2 = 0;
  for (var si = 0; si < comps.length; si++) {
    var sc = comps[si];
    if (sx + sc.w + __MARGIN__ > W) { sx = __MARGIN__; sy += rowH2 + __GAP__; rowH2 = 0; }
    await eda.pcb_PrimitiveComponent.modify(sc.id, { x: sx + sc.w / 2, y: sy + sc.h / 2 });
    sx += sc.w + __GAP__;
    if (sc.h > rowH2) rowH2 = sc.h;
  }
  gridBottom = sy + rowH2;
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


def _prepare_js(board_mm: tuple[float, float]) -> str:
    width_mil = round(board_mm[0] * MM_TO_MIL, 1)
    height_mil = round(board_mm[1] * MM_TO_MIL, 1)
    return (
        PREPARE_JS
        .replace("__BOARD_W__", repr(width_mil))
        .replace("__BOARD_H__", repr(height_mil))
        .replace("__MARGIN__", str(MARGIN_MIL))
        .replace("__GAP__", str(GAP_MIL))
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

    prepared = run_invoke(session, _prepare_js(size), timeout_ms=timeout_ms)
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
        "boardMm": list(size),
        "components": prepared.get("components"),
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
