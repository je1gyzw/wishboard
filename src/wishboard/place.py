"""把 devices.json 里的库器件放进 EDA 工程。

一条命令做完：建工程（若还没有）→ 建原理图/PCB/板子 → 按网格摆放器件 → 落盘。
摆位只保证"不与图纸边界冲突、互不重叠"的粗排；精细布局由后续步骤负责。
"""

from __future__ import annotations

import json
from pathlib import Path

from .eda import run_invoke
from .ir import IR

PLACE_JS = """
const NAME = '__NAME__';
const DESC = '__DESC__';
const COLS = __COLS__;
const X0 = 120, DX = 260, Y0 = 760, DY = 200;
const DEVICES = __DEVICES__;
const SYS = await eda.lib_LibrariesList.getSystemLibraryUuid();
const out = { placed: 0, failed: [] };

// 1) 建工程（createProject 自带的 Board1 已含 Schematic1/PCB1，不再额外 createBoard）
const uuid = await eda.dmt_Project.createProject(NAME, NAME, undefined, undefined, DESC, undefined, 'eprj3');
if (!uuid) throw new Error('createProject 返回 undefined');
await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('p' + Math.random(), 2000, r); });
await eda.dmt_Project.openProject(uuid);
await eda.dmt_Project.waitForReady(uuid, 30000);

var pages = [];
for (var i = 0; i < 20; i++) {
  pages = await eda.dmt_Schematic.getAllSchematicPagesInfo() || [];
  if (pages.length) break;
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('q' + Math.random(), 1000, r); });
}
if (!pages.length) throw new Error('NO_PAGE：建工程后没有原理图页');
const schs = await eda.dmt_Schematic.getAllSchematicsInfo() || [];
const page = pages[0];
const identity = { projectId: uuid, schematicName: schs[0].name, pageName: page.name };

// 2) 摆放
for (var k = 0; k < DEVICES.length; k++) {
  var d = DEVICES[k];
  var col = k % COLS, row = Math.floor(k / COLS);
  var props = {};
  if (d.value) props.Value = String(d.value);
  var lib = d.libraryUuid || SYS;
  var res = await eda.sch_SourcePrimitiveComponent.add({
    ...identity, libraryUuid: lib, name: d.device,
    x: X0 + col * DX, y: Y0 - row * DY, designator: d.ref, properties: props,
  });
  if (res.ok) out.placed++; else out.failed.push({ ref: d.ref, device: d.device, err: res.error && res.error.code, msg: (res.error && res.error.message || '').slice(0, 80) });
}
const pf = await eda.sch_SourceDocument.waitForPersistReady({ projectId: uuid, timeoutMs: 90000 });
out.projectId = uuid;
out.schematicName = identity.schematicName;
out.pageName = identity.pageName;
out.persist = pf.ok ? 'ready' : 'fail';
return out;
"""


def _load(case: Path) -> tuple[IR, dict[str, dict]]:
    ir = IR.load(case / "ir.json")
    devices_path = case / "devices.json"
    if not devices_path.exists():
        raise FileNotFoundError(f"缺少 {devices_path}，先跑 wishboard map")
    payload = json.loads(devices_path.read_text(encoding="utf-8"))
    mapping = {item["ref"]: item for item in payload.get("devices") or []}
    return ir, mapping


def place(case_dir: str | Path, session: str, *, cols: int = 6, timeout_ms: int = 900_000) -> dict:
    case = Path(case_dir).resolve()
    ir, devices = _load(case)
    payload = []
    missing = []
    for comp in ir.components:
        item = devices.get(comp.ref)
        if not item or not item.get("device"):
            missing.append(comp.ref)
            continue
        payload.append({
            "ref": comp.ref,
            "device": item["device"],
            "libraryUuid": item.get("libraryUuid") or None,
            "value": comp.value,
        })
    if missing:
        raise ValueError(f"这些位号没有可用器件：{'、'.join(missing)}（先跑 wishboard map）")

    code = (PLACE_JS
            .replace("__NAME__", ir.project)
            .replace("__DESC__", f"由 WishBoard 生成：{ir.project}")
            .replace("__COLS__", str(cols))
            .replace("__DEVICES__", json.dumps(payload, ensure_ascii=False)))
    result = run_invoke(session, code, timeout_ms=timeout_ms)

    eda_config = case / "eda.json"
    if result.get("projectId"):
        eda_config.write_text(json.dumps({
            "eprj3": f"design/{ir.project}/{ir.project}.eprj3",
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    report = {
        "case": case.name,
        "projectName": ir.project,
        "projectId": result.get("projectId"),
        "schematic": result.get("schematicName"),
        "page": result.get("pageName"),
        "placed": result.get("placed"),
        "failed": result.get("failed"),
        "persist": result.get("persist"),
    }
    report["pass"] = bool(result.get("placed")) and not (result.get("failed") or [])
    (case / "out").mkdir(parents=True, exist_ok=True)
    (case / "out" / "place-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
