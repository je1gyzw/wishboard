"""按引脚名修正 IR：模型编不出的引脚号，用符号里的真实引脚名对上。

规则（确定性，不猜）：
1. 只处理"IR 里的引脚在器件上不存在"的端点；
2. 在器件的引脚里找 **引脚名 == 网络名** 的那些脚（如 VBUS → 名为 VBUS 的 A4/A9/B4/B9）；
3. 找不到同名的，再用"网络名与引脚名互相包含"兜底（长度 ≥ 2）；
4. 仍然找不到就报"未解析"，绝不生成新引脚。

修复结果写回 ir.json（原文件留档为 ir.raw.json），并输出 changes 便于核对。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .eda import run_invoke
from .ir import IR

PINS_JS = """
const REFS = __REFS__;
const out = {};
var schs = [], pages = [];
for (var i = 0; i < 20; i++) {
  schs = await eda.dmt_Schematic.getAllSchematicsInfo() || [];
  pages = await eda.dmt_Schematic.getAllSchematicPagesInfo() || [];
  if (schs.length && pages.length) break;
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('w' + Math.random(), 1000, r); });
}
if (!schs.length) throw new Error('NO_SCH_PAGE');
var info = null;
for (var wi = 0; wi < 20; wi++) {
  info = await eda.dmt_Project.getCurrentProjectInfo();
  if (info && info.uuid) break;
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('p' + Math.random(), 1000, r); });
}
if (!info || !info.uuid) throw new Error('PROJECT_NOT_OPEN');
const base = { projectId: info.uuid, schematicName: schs[0].name };
for (var k = 0; k < REFS.length; k++) {
  var ref = REFS[k];
  var found = false;
  var lastErr = null;
  for (var pi = 0; pi < pages.length; pi++) {
    try {
      const g = await eda.sch_SourcePrimitiveComponent.get({ ...base, pageName: pages[pi].name, designator: ref });
      if (!g.ok) { lastErr = (g.error && g.error.code) || 'GET_FAIL'; continue; }
      out[ref] = (g.value.pins || []).map(function (p) {
        return { number: String(p.pinNumber), name: String(p.pinName || '') };
      });
      found = true;
      break;
    } catch (e) { lastErr = String(e && e.message || e).slice(0, 80); }
  }
  if (!found) out[ref] = { error: lastErr || 'NOT_FOUND' };
}
return out;
"""


def _norm(text: str) -> str:
    return re.sub(r"[^0-9a-z]", "", (text or "").lower())


EP_PIN_NAMES = {"ep", "epad", "epadl", "thermalpad"}


def attach_ep(ir_data: dict, pins_by_ref: dict) -> tuple[list[dict], list[dict]]:
    """把名为 EP/EPAD 且没有网络的引脚并入 GND。返回 (变更, 未解析)。

    引脚名只能取符号里的 pinName；PCB 焊盘的 padName 实测为空，不能用作依据。
    没有 GND 网络时**不新建网络**，直接报未解析。
    """
    changes: list[dict] = []
    unresolved: list[dict] = []
    gnd = next((n for n in ir_data["nets"] if n["kind"] == "ground"), None)
    used = {(e["ref"], str(e["pin"])) for n in ir_data["nets"] for e in n["endpoints"]}

    for comp in ir_data["components"]:
        ref = comp["ref"]
        pins = pins_by_ref.get(ref) or []
        if isinstance(pins, dict):
            continue
        for pin in pins:
            if _norm(pin.get("name", "")) not in EP_PIN_NAMES:
                continue
            number = str(pin.get("number"))
            if (ref, number) in used:
                continue
            if gnd is None:
                unresolved.append({"ref": ref, "pin": number, "reason": "NO_GND_NET"})
                continue
            gnd["endpoints"].append({"ref": ref, "pin": number})
            used.add((ref, number))
            changes.append({"net": "GND", "ref": ref, "from": None, "to": [number], "by": "pinName==EP"})
    return changes, unresolved


def device_pins(session: str, refs: list[str], *, timeout_ms: int = 300_000) -> dict:
    return run_invoke(session, PINS_JS.replace("__REFS__", json.dumps(refs)), timeout_ms=timeout_ms) or {}


def repair(ir: IR, pins_by_ref: dict) -> tuple[IR, list[dict], list[dict]]:
    """返回 (新 IR, 变更列表, 未解析列表)。"""
    data = json.loads(ir.model_dump_json())
    changes: list[dict] = []
    unresolved: list[dict] = []

    for net in data["nets"]:
        if net["kind"] == "noconnect":
            continue
        net_key = _norm(net["name"])
        new_endpoints = []
        for endpoint in net["endpoints"]:
            ref, pin = endpoint["ref"], str(endpoint["pin"])
            pins = pins_by_ref.get(ref) or []
            if isinstance(pins, dict) or not pins:
                new_endpoints.append(endpoint)
                unresolved.append({"net": net["name"], "ref": ref, "pin": pin, "reason": "NO_PIN_INFO"})
                continue
            numbers = {str(p.get("number")) for p in pins}
            if pin in numbers:
                new_endpoints.append(endpoint)
                continue

            exact = [p for p in pins if _norm(p.get("name", "")) == net_key and net_key]
            loose = [] if exact else [p for p in pins
                                      if len(_norm(p.get("name", ""))) >= 2 and net_key
                                      and (_norm(p.get("name", "")) in net_key or net_key in _norm(p.get("name", "")))]
            picked = exact or loose
            if picked:
                for item in picked:
                    new_endpoints.append({"ref": ref, "pin": str(item["number"])})
                changes.append({
                    "net": net["name"], "ref": ref, "from": pin,
                    "to": [str(p["number"]) for p in picked],
                    "by": "pinName==netName" if exact else "pinName~netName",
                })
            else:
                new_endpoints.append(endpoint)
                unresolved.append({"net": net["name"], "ref": ref, "pin": pin, "reason": "NO_NAME_MATCH",
                                   "pinNames": [p.get("name") for p in pins][:8]})

        deduped, seen = [], set()
        for endpoint in new_endpoints:
            key = (endpoint["ref"], str(endpoint["pin"]))
            if key in seen:
                continue
            seen.add(key)
            deduped.append(endpoint)
        net["endpoints"] = deduped

    # 第二步：EP/散热焊盘并入 GND（同样是确定性规则）
    ep_changes, ep_unresolved = attach_ep(data, pins_by_ref)
    changes.extend(ep_changes)
    unresolved.extend(ep_unresolved)

    fixed = IR.model_validate(data)
    fixed.assert_valid()
    return fixed, changes, unresolved


def run(case_dir: str | Path, session: str, *, timeout_ms: int = 300_000) -> dict:
    case = Path(case_dir).resolve()
    ir_path = case / "ir.json"
    ir = IR.load(ir_path)
    refs = [c.ref for c in ir.components]
    pins = device_pins(session, refs, timeout_ms=timeout_ms)

    absent = [r for r, v in pins.items() if isinstance(v, dict) or not v]
    fixed, changes, unresolved = repair(ir, pins)

    raw_path = case / "ir.raw.json"
    if not raw_path.exists():
        raw_path.write_text(ir_path.read_text(encoding="utf-8"), encoding="utf-8")
    fixed.save(ir_path)

    report = {
        "case": case.name,
        "refs": len(refs),
        "pinsMissing": absent,
        "changes": changes,
        "unresolved": unresolved,
        "stats": fixed.stats(),
        "pass": not unresolved,
    }
    (case / "out").mkdir(parents=True, exist_ok=True)
    (case / "out" / "repair-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
