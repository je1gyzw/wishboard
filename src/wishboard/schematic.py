"""原理图流水线：落连接 + 逐引脚回读。

与 pcb 子命令同一套路：先量现状，再只补缺的，最后用网表给出结论。
这样重复执行是安全的（已连对的引脚不会被重复落标签）。
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .eda import run_invoke
from .ir import IR
from .schlayout import _text_w as _label_text_w
from .session import resolve as resolve_session

NETFLOW_JS = """
var info = null;
for (var wi = 0; wi < 25; wi++) {
  info = await eda.dmt_Project.getCurrentProjectInfo();
  if (info && info.uuid) break;
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('wp' + Math.random(), 1000, r); });
}
if (!info || !info.uuid) throw new Error('PROJECT_NOT_OPEN：请先在客户端里打开工程');
// 新窗口的文档树可能还没就绪，等一会儿再取
var schs = [], pageList = [];
for (var si = 0; si < 20; si++) {
  schs = await eda.dmt_Schematic.getAllSchematicsInfo() || [];
  pageList = await eda.dmt_Schematic.getAllSchematicPagesInfo() || [];
  if (schs.length && pageList.length) break;
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('ws' + Math.random(), 1000, r); });
}
if (!schs.length) throw new Error('NO_SCH_PAGE：工程里没有原理图');
const sch = schs[0];
if (!pageList.length) throw new Error('NO_SCH_PAGE：工程里没有原理图图页');
const page = pageList[0];
await eda.dmt_EditorControl.openDocument(page.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(page.uuid, 30000);

// 刚重建过的图页，网表可能还没生成完：等一下再读，读不到就重试
try { await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 30000 }); } catch (e) { /* 继续尝试 */ }
var nl = '';
for (var ni = 0; ni < 8; ni++) {
  try { nl = await eda.sch_Netlist.getNetlist(); } catch (e) { nl = ''; }
  if (nl && nl.length > 100) break;
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('nl' + Math.random(), 1500, r); });
}
if (!nl || nl.length <= 100) throw new Error('EMPTY_NETLIST：网表为空，图页可能还没就绪');
const blob = new Blob([nl], { type: 'application/json' });
const saved = await eda.sys_FileSystem.saveFileToFileSystem('__DIR__', blob, '__NAME__');
return { projectId: info.uuid, schematic: sch.name, page: page.name, saved: saved, len: nl.length, file: '__NAME__' };
"""

PLACE_JS = """
const PLAN = __PLAN__;
const ids = {}, geo = {};
const ensure = async function (ref) {
  if (ids[ref]) return;
  const g = await eda.sch_SourcePrimitiveComponent.get({ projectId: '__PROJECT__', schematicName: '__SCHEMATIC__', pageName: '__PAGE__', designator: ref });
  if (!g.ok) throw new Error('get ' + ref + ': ' + g.error.code);
  ids[ref] = g.value.primitiveId;
  const gg = await eda.sch_SourcePin.getGeometry({ projectId: '__PROJECT__', schematicName: '__SCHEMATIC__', pageName: '__PAGE__', primitiveId: ids[ref] });
  if (!gg.ok) throw new Error('geometry ' + ref + ': ' + gg.error.code);
  const map = {};
  for (const p of gg.value) map[String(p.pinNumber)] = p;
  geo[ref] = map;
};
const rotOf = function (side) {
  if (side === 'left') return 180;
  if (side === 'right') return 0;
  if (side === 'top') return 90;
  return 270;
};
const NC = __NC_PLAN__;
const ncDone = [], ncFailed = [];
for (const item of NC) {
  try {
    await ensure(item.ref);
    const p = geo[item.ref][String(item.pin)];
    if (!p) { ncFailed.push({ ref: item.ref, pin: item.pin, err: 'PIN_NOT_FOUND' }); continue; }
    const r = await eda.sch_SourcePin.setNoConnect({ projectId: '__PROJECT__', schematicName: '__SCHEMATIC__', pageName: '__PAGE__', primitiveId: ids[item.ref], pinId: p.pinId, noConnect: true });
    if (r.ok) ncDone.push(item); else ncFailed.push({ ref: item.ref, pin: item.pin, err: r.error && r.error.code });
  } catch (e) { ncFailed.push({ ref: item.ref, pin: item.pin, err: String(e && e.message || e).slice(0, 60) }); }
}

const placed = [], failed = [];
for (const item of PLAN) {
  try {
    await ensure(item.ref);
    const p = geo[item.ref][String(item.pin)];
    if (!p) { failed.push({ net: item.net, ref: item.ref, pin: item.pin, err: 'PIN_NOT_FOUND' }); continue; }
    const forceWire = __FORCE_WIRE__;
    const longLeft = (p.side === 'left' && (item.textW || 0) > 31);
    if (!forceWire && !longLeft) {
      const res = await eda.sch_SourcePrimitiveAttribute.addNetLabel({
        projectId: '__PROJECT__', schematicName: '__SCHEMATIC__', pageName: '__PAGE__',
        net: item.net, x: p.x, y: p.y, rotation: rotOf(p.side),
      });
      if (res.ok) { placed.push(item); continue; }
    }
    if (!forceWire && longLeft) {
      // 左侧超长网标会压到引脚的引脚号：标签左移使文字右端停在 pin-2，并把 30 mil 载体线补到新位置
      const res = await eda.sch_SourcePrimitiveAttribute.addNetLabel({
        projectId: '__PROJECT__', schematicName: '__SCHEMATIC__', pageName: '__PAGE__',
        net: item.net, x: p.x, y: p.y, rotation: rotOf(p.side),
      });
      const pid = res && res.ok && res.value && res.value.primitiveId;
      if (pid) {
        const nx = p.x - item.textW - 2;
        const up = await eda.sch_SourcePrimitiveAttribute.updateNetLabel({
          projectId: '__PROJECT__', schematicName: '__SCHEMATIC__', pageName: '__PAGE__',
          primitiveId: pid, x: nx, y: p.y, rotation: 0,
        });
        if (up && up.ok) {
          await eda.sch_SourcePrimitiveWire.add({
            projectId: '__PROJECT__', schematicName: '__SCHEMATIC__', pageName: '__PAGE__',
            line: [[p.x - 30, p.y], [nx, p.y]],
          });
          placed.push(Object.assign({ via: 'stub' }, item)); continue;
        }
      }
    }
    // 标签落不上时，退化为"从引脚画一小段带网络名的线"
    const dx = p.side === 'left' ? -60 : (p.side === 'right' ? 60 : 0);
    const dy = p.side === 'top' ? 60 : (p.side === 'bottom' ? -60 : 0);
    const w = await eda.sch_SourcePrimitiveWire.add({
      projectId: '__PROJECT__', schematicName: '__SCHEMATIC__', pageName: '__PAGE__',
      line: [[p.x, p.y], [p.x + dx, p.y + dy]], net: item.net,
    });
    if (w.ok) placed.push(Object.assign({ via: 'wire' }, item));
    else failed.push({ net: item.net, ref: item.ref, pin: item.pin, err: (res.error && res.error.code) + ' / wire:' + (w.error && w.error.code) });
  } catch (e) {
    failed.push({ net: item.net, ref: item.ref, pin: item.pin, err: String(e && e.message || e).slice(0, 100) });
  }
}
const pf = await eda.sch_SourceDocument.waitForPersistReady({ projectId: '__PROJECT__', timeoutMs: 90000 });
return { placed: placed.length, failed: failed, noConnect: ncDone.length, noConnectFailed: ncFailed, persist: pf.ok ? 'ready' : 'fail' };
"""


def load_actual(path: Path) -> dict[tuple[str, str], str]:
    """从 EDA 导出的网表 JSON 里取出 每个 (位号, 引脚) 归属的网络。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    actual: dict[tuple[str, str], str] = {}
    for _uid, comp in (data.get("components") or {}).items():
        ref = (comp.get("props") or {}).get("Designator") or ""
        for pin, info in (comp.get("pinInfoMap") or {}).items():
            actual[(ref, str(pin))] = (info.get("net") or "").strip()
    return actual


def _load_pages(case_dir: Path) -> dict[str, str]:
    path = Path(case_dir) / "pages.json"
    if path.exists():
        try:
            return {str(k): str(v) for k, v in json.loads(path.read_text(encoding="utf-8")).items()}
        except Exception:
            return {}
    return {}


def load_expected(case_dir: Path) -> tuple[dict[tuple[str, str], str], set[tuple[str, str]]]:
    """IR 的期望：返回 (应连的网络, 应保持悬空的引脚)。"""
    ir = IR.load(Path(case_dir) / "ir.json")
    expected: dict[tuple[str, str], str] = {}
    noconnect: set[tuple[str, str]] = set()
    for net in ir.nets:
        for endpoint in net.endpoints:
            key = (endpoint.ref, endpoint.pin)
            if net.kind == "noconnect":
                noconnect.add(key)
            else:
                expected[key] = net.name
    return expected, noconnect


def diff_netlist(
    expected: dict[tuple[str, str], str],
    noconnect: set[tuple[str, str]],
    actual: dict[tuple[str, str], str],
) -> dict:
    """逐引脚比对，四类问题分开报。

    EDA 会给"全页只有一个引脚"的孤立节点自动起网名（形如 $1N75），那**不是连接**。
    只按自动网名的固定形态识别，不按出现次数猜——单端网络在别处可能有真实含义。
    """
    AUTO_NET = re.compile(r"^\$\d+N\d+$")

    def connected(ref: str, pin: str) -> str:
        name = actual.get((ref, pin), "")
        if name and AUTO_NET.match(name):
            return ""
        return name

    missing, wrong = [], []
    for key, want in sorted(expected.items()):
        got = connected(key[0], key[1])
        if got == "":
            missing.append({"ref": key[0], "pin": key[1], "want": want})
        elif got != want:
            wrong.append({"ref": key[0], "pin": key[1], "want": want, "got": got})
    bad_nc = [
        {"ref": ref, "pin": pin, "got": connected(ref, pin)}
        for ref, pin in sorted(noconnect)
        if connected(ref, pin)
    ]
    extra = [
        {"ref": ref, "pin": pin, "got": got}
        for (ref, pin), _raw in sorted(actual.items())
        for got in [connected(ref, pin)]
        if got and (ref, pin) not in expected
    ]
    total = len(expected) + len(noconnect)
    matched = total - len(missing) - len(wrong) - len(bad_nc)
    return {
        "total": total,
        "matched": matched,
        "missing": missing,
        "wrong": wrong,
        "badNoConnect": bad_nc,
        "extra": extra,
        "pass": not (missing or wrong or bad_nc),
    }


def _export_netlist(session: str, project_dir: Path, timeout_ms: int) -> tuple[Path, dict]:
    name = f"wb-netlist-{int(time.time() * 1000)}.json"
    code = NETFLOW_JS.replace("__DIR__", project_dir.as_posix() + "/").replace("__NAME__", name)
    info = run_invoke(session, code, timeout_ms=timeout_ms)
    return project_dir / name, info


def _place_labels(
    session: str,
    plan: list[dict],
    project_id: str,
    schematic: str,
    page: str,
    timeout_ms: int,
    *,
    force_wire: bool = False,
    nc_plan: list[dict] | None = None,
) -> dict:
    code = (
        PLACE_JS
        .replace("__PLAN__", json.dumps(plan, ensure_ascii=False))
        .replace("__PROJECT__", project_id)
        .replace("__SCHEMATIC__", schematic)
        .replace("__PAGE__", page)
        .replace("__FORCE_WIRE__", "true" if force_wire else "false")
        .replace("__NC_PLAN__", json.dumps(nc_plan or [], ensure_ascii=False))
    )
    return run_invoke(session, code, timeout_ms=timeout_ms)


def run(
    case_dir: str | Path,
    session: str | None = None,
    *,
    project_dir: str | Path | None = None,
    verify_only: bool = False,
    timeout_ms: int = 300_000,
) -> dict:
    """落连接 + 回读。返回汇总，并写 cases/<case>/out/schematic-report.json。"""
    case = Path(case_dir).resolve()
    if project_dir is None:
        raise ValueError("需要 project_dir（.eprj3 所在目录），或提供 cases/<case>/eda.json")
    target_dir = Path(project_dir).resolve()
    session = resolve_session(session, target_dir)
    expected, noconnect = load_expected(case)

    netlist_path, info = _export_netlist(session, target_dir, timeout_ms)
    if not netlist_path.exists():
        raise FileNotFoundError(f"网表没有落盘：{netlist_path}（saveFileToFileSystem 返回 {info.get('saved')}）")
    first = diff_netlist(expected, noconnect, load_actual(netlist_path))

    placed = {"placed": 0, "failed": []}
    final = first
    need_nc = bool(noconnect)
    if not verify_only and (not first["pass"] or need_nc):
        plan = [{"net": item["want"], "ref": item["ref"], "pin": item["pin"], "textW": round(_label_text_w(item["want"]), 2)} for item in first["missing"]]
        page_of = _load_pages(case)
        default_page = info.get("page") or "P1"

        def _by_page(items: list[dict]) -> dict[str, list[dict]]:
            grouped: dict[str, list[dict]] = {}
            for it in items:
                grouped.setdefault(page_of.get(it["ref"], default_page), []).append(it)
            return grouped
        if plan or need_nc:
            project_id = info.get("projectId") or ""
            # projectId 由第一段拿不到时，从工程清单里取
            if not project_id:
                manifest = next(iter(target_dir.glob("*.eprj3")), None)
                if manifest is not None:
                    project_id = json.loads(manifest.read_text(encoding="utf-8")).get("uuid") or ""
            if project_id:
                nc_by = _by_page([{"ref": ref, "pin": pin} for ref, pin in sorted(noconnect)])
                pl_by = _by_page(plan)
                placed = {"placed": 0, "failed": [], "noConnect": 0}
                for pg in sorted(set(pl_by) | set(nc_by)):
                    one = _place_labels(session, pl_by.get(pg, []), project_id, info.get("schematic") or "Schematic1",
                                        pg, timeout_ms, nc_plan=nc_by.get(pg, []))
                    placed["placed"] += one.get("placed", 0)
                    placed["failed"] += one.get("failed", [])
                    placed["noConnect"] += one.get("noConnect", 0)
        netlist_path2, _ = _export_netlist(session, target_dir, timeout_ms)
        if netlist_path2.exists():
            final = diff_netlist(expected, noconnect, load_actual(netlist_path2))

        # 第二轮兜底：标签"放上了但没连上"的引脚，改用带网络名的短线
        if not final["pass"] and final["missing"]:
            retry = [{"net": m["want"], "ref": m["ref"], "pin": m["pin"], "textW": round(_label_text_w(m["want"]), 2)} for m in final["missing"]]
            again_all = _by_page(retry)
            again = {"placed": 0, "failed": []}
            for pg in sorted(again_all):
                one = _place_labels(session, again_all[pg], project_id, info.get("schematic") or "Schematic1",
                                    pg, timeout_ms, force_wire=True)
                again["placed"] += one.get("placed", 0)
                again["failed"] += one.get("failed", [])
            placed = {"placed": placed.get("placed", 0) + again.get("placed", 0),
                      "failed": placed.get("failed", []) + again.get("failed", [])}
            netlist_path3, _ = _export_netlist(session, target_dir, timeout_ms)
            if netlist_path3.exists():
                final = diff_netlist(expected, noconnect, load_actual(netlist_path3))

    report = {
        "case": case.name,
        "verifyOnly": verify_only,
        "placed": placed.get("placed", 0),
        "noConnect": placed.get("noConnect", 0),
        "placeFailed": placed.get("failed", []),
        "total": final["total"],
        "matched": final["matched"],
        "missing": final["missing"],
        "wrong": final["wrong"],
        "badNoConnect": final["badNoConnect"],
        "extra": final["extra"],
        "pass": final["pass"],
        "rules": {
            "netlist": {"total": final["total"], "matched": final["matched"], "ok": bool(final["pass"])},
            "noConnect": {"configured": len(noconnect), "placed": placed.get("noConnect", 0),
                          "bad": len(final["badNoConnect"]), "ok": not final["badNoConnect"]},
        },
    }
    out = case / "out"
    out.mkdir(parents=True, exist_ok=True)
    (out / "schematic-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
