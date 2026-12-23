"""把 devices.json 里的库器件放进 EDA 工程。

一条命令做完：建工程（若还没有）→ 建原理图/PCB/板子 → 按网格摆放器件 → 落盘。
摆位只保证"不与图纸边界冲突、互不重叠"的粗排；精细布局由后续步骤负责。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from .eda import run_invoke
from .ir import IR

PLACE_JS = """
const NAME = '__NAME__';
const DESC = '__DESC__';
const COLS = __COLS__;
const X0 = 120, DX = 260, Y0 = 760, DY = 200;
const DEVICES = __DEVICES__;
const PAGE_ORDER = __PAGE_ORDER__;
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
const schName = schs[0].name;
const schUuid = schs[0].uuid;
var firstPage = page.name;
var pageUuids = [page.uuid];
var actualNames = [page.name];
// 先按默认页名建好所有页（P2/P3...）；改名放到器件全部摆完之后，避免 add 用新名找不到页
for (let pi = 1; pi < PAGE_ORDER.length; pi++) {
  try {
    const puid = await eda.dmt_Schematic.createSchematicPage(schUuid);
    await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('c' + pi, 1500, r); });
    var pname = null;
    for (let k = 0; k < 20; k++) {
      for (const pp of (await eda.dmt_Schematic.getAllSchematicPagesInfo() || [])) { if (pp.uuid === puid) pname = pp.name; }
      if (pname) break;
      await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('cp' + pi + '_' + k, 700, r); });
    }
    if (!puid || !pname) throw new Error('PAGE_CREATE_NO_NAME at ' + pi);
    pageUuids.push(puid); actualNames.push(pname);
  } catch (e) { out.pageErr = String((e && e.message) || e).slice(0, 80); }
}
const actualOf = {};
for (let pi = 0; pi < PAGE_ORDER.length; pi++) { if (actualNames[pi]) actualOf[PAGE_ORDER[pi]] = actualNames[pi]; }
const identity = { projectId: uuid, schematicName: schName, pageName: page.name };

// 2) 摆放（用默认页名）
for (var k = 0; k < DEVICES.length; k++) {
  var d = DEVICES[k];
  var col = k % COLS, row = Math.floor(k / COLS);
  var props = {};
  if (d.value) props.Value = String(d.value);
  var lib = d.libraryUuid || SYS;
  var pageName = actualOf[d.page] || actualNames[0];
  var idn = { projectId: identity.projectId, schematicName: identity.schematicName, pageName: pageName };
  var res = await eda.sch_SourcePrimitiveComponent.add({
    ...idn, libraryUuid: lib, name: d.device,
    x: X0 + col * DX, y: Y0 - row * DY, designator: d.ref, properties: props,
  });
  if (res.ok) out.placed++; else out.failed.push({ ref: d.ref, device: d.device, err: res.error && res.error.code, msg: (res.error && res.error.message || '').slice(0, 80) });
}

// 3) 全部摆完后再把默认页名改成显示名
for (let pi = 0; pi < PAGE_ORDER.length && pi < pageUuids.length; pi++) {
  if (actualNames[pi] !== PAGE_ORDER[pi]) {
    try { await eda.dmt_Schematic.modifySchematicPageName(pageUuids[pi], PAGE_ORDER[pi]); await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('rn' + pi, 600, r); }); } catch (e) { out.renameErr = String((e && e.message) || e).slice(0, 80); }
  }
}
await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('rfin', 800, r); });
const pf = await eda.sch_SourceDocument.waitForPersistReady({ projectId: uuid, timeoutMs: 90000 });
out.projectId = uuid;
out.schematicName = identity.schematicName;
out.pageName = PAGE_ORDER[0] || page.name;
out.pages = PAGE_ORDER.slice();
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


def _page_map(case: Path, ir: IR) -> dict[str, str]:
    path = case / 'schematic.json'
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            disp = {}
            for item in (data.get('pages') or []):
                if isinstance(item, dict) and item.get('page'):
                    disp[str(item['page'])] = str(item.get('name') or item['page'])
            m = {}
            for mod in (data.get('modules') or []):
                raw = str(mod.get('page') or 'P1')
                pg = disp.get(raw, raw)
                for r in (mod.get('refs') or []):
                    m[str(r)] = pg
            return m
        except Exception:
            return {}
    return {}


def spare_pages_for(case: Path, ir: IR, page_names: list[str]) -> list[str]:
    """估算并返回新建工程时要预建的备用图页名（SPARE_1..）。

    EDA 在本地重开工程后 createSchematicPage 可能返回空，而 place 新建工程阶段建页可用；
    预建备用页让自动拆页在重开工程时也能通过改名复用空页。
    可在 eda.json/schematic.json 用 sparePages 显式指定数量。
    """
    if not page_names:
        return []
    explicit = None
    for fname in ("eda.json", "schematic.json"):
        path = case / fname
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        value = data.get("sparePages") if isinstance(data, dict) else None
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
            explicit = int(value)
            break
    if explicit is None:
        # 多页案例不需要；单页新工程保守预估备用页，避免留下大量空页。
        # 器件很多时可再通过 eda.json/schematic.json 的 sparePages 显式加大。
        if len(page_names) == 1 and len(ir.components) >= 18:
            explicit = min(2, max(1, math.ceil(len(ir.components) / 30.0) - 1))
        else:
            explicit = 0
    out: list[str] = []
    used = set(page_names)
    idx = 1
    while len(out) < explicit and idx <= 20:
        name = f"SPARE_{idx}"
        if name not in used:
            out.append(name)
            used.add(name)
        idx += 1
    return out


def _relocate_project(project: str, session: str) -> dict:
    """createProject 落在客户端当前工作目录（多会话共享）；核对 design/<project>，不在就找回来并重开。"""
    import shutil as _sh
    import subprocess
    from .eda import find_cli
    repo = Path(__file__).resolve().parents[2]
    want = repo / "design" / project
    if (want / f"{project}.eprj3").exists():
        return {"relocated": False, "projectDir": str(want)}
    if want.exists():
        # 目标目录存在但没有 eprj3（上一次失败留下的空壳）：先挪到旁边，避免 shutil.move 嵌成两层
        import time as _t
        stale = want.parent / (want.name + ".stale-" + str(int(_t.time())))
        try:
            want.rename(stale)
        except OSError as exc:
            raise RuntimeError(
                f"design/{project} 已存在但不是工程（空壳），且被其他进程占用无法挪走（{exc}）。"
                "先关掉占用该目录的窗口或执行 lceda-pro stop，再重试 place。"
            ) from exc
    found = None
    try:
        for d in repo.parent.iterdir():
            if d.is_dir() and (d / project / f"{project}.eprj3").exists():
                found = d / project
                break
    except OSError:
        pass
    if found is None:
        return {"relocated": False, "projectDir": None, "warn": f"未找到 {project} 的工程文件夹"}
    cli = find_cli()
    if cli:
        try:
            subprocess.run([cli, "session", "abort", "--session", session], capture_output=True, text=True, timeout=60)
        except Exception:
            pass
    want.parent.mkdir(parents=True, exist_ok=True)
    _sh.move(str(found), str(want))
    new_session = None
    if cli:
        try:
            done = subprocess.run([cli, "open", "--path", str(want / f"{project}.eprj3")], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
            raw = (done.stdout or "") + (done.stderr or "")
            j = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
            new_session = (j.get("value") or {}).get("sessionId")
        except Exception:
            pass
    return {"relocated": True, "movedFrom": str(found), "projectDir": str(want), "session": new_session}


def place(case_dir: str | Path, session: str, *, cols: int = 6, timeout_ms: int = 900_000) -> dict:
    case = Path(case_dir).resolve()
    ir, devices = _load(case)
    page_map = _page_map(case, ir)
    page_names = []
    for c in ir.components:
        pg = page_map.get(c.ref, 'P1')
        if pg not in page_names: page_names.append(pg)
    spares = spare_pages_for(case, ir, page_names)
    page_order_all = list(page_names) + spares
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
            "page": page_map.get(comp.ref, page_names[0] if page_names else "P1"),
        })
    if missing:
        raise ValueError(f"这些位号没有可用器件：{'、'.join(missing)}（先跑 wishboard map）")

    code = (PLACE_JS
            .replace("__NAME__", ir.project)
            .replace("__DESC__", f"由 WishBoard 生成：{ir.project}")
            .replace("__COLS__", str(cols))
            .replace("__DEVICES__", json.dumps(payload, ensure_ascii=False))
            .replace("__PAGE_ORDER__", json.dumps(page_order_all, ensure_ascii=False)))
    result = run_invoke(session, code, timeout_ms=timeout_ms)

    eda_config = case / "eda.json"
    if result.get("projectId"):
        eda_config.write_text(json.dumps({
            "eprj3": f"design/{ir.project}/{ir.project}.eprj3",
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if page_names:
        (case / "pages.json").write_text(json.dumps({c.ref: page_map.get(c.ref, "P1") for c in ir.components}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    relocate = _relocate_project(ir.project, session)
    report = {
        "case": case.name,
        "relocate": relocate,
        "session": (relocate.get("session") or session),
        "projectName": ir.project,
        "projectId": result.get("projectId"),
        "schematic": result.get("schematicName"),
        "page": result.get("pageName"),
        "placed": result.get("placed"),
        "failed": result.get("failed"),
        "persist": result.get("persist"),
        "sparePages": spares,
    }
    report["pass"] = bool(result.get("placed")) and not (result.get("failed") or [])
    (case / "out").mkdir(parents=True, exist_ok=True)
    (case / "out" / "place-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
