"""原理图排版：按模块分组摆放器件、加中文模块说明、设置图纸尺寸、清旧标签重落。

设计原则与别的模块一致：能算的都算出来、有验收断言（EDA 自带的 checkComponentOverlaps）。
坐标单位与 EDA 原理图一致：0.1 英寸（10mil）。A4 = 1170 x 825。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from .eda import run_invoke
from .ir import IR

SHEETS = {"A4": (1170, 825), "A3": (1654, 1169), "A2": (2338, 1654), "A1": (3311, 2339)}
MARGIN = 45          # 图纸边距（含图框）
TITLE_H = 55         # 模块标题占用高度
GAP = 70             # 器件间距（28 太小：相邻器件的引脚/网标会叠在一起被误连，实测 6 处名字不符）
BLOCK_GAP = 40       # 模块间距


def _auto_modules(ir: IR) -> list[dict]:
    """没有 schematic.json 时的兜底分组：按位号前缀粗略分块。"""
    ic, conn, res, cap, other = [], [], [], [], []
    for c in ir.components:
        ref = c.ref
        if ref.startswith("U"):
            ic.append(ref)
        elif ref[:1] in ("J", "D") or ref.startswith(("USB", "SD", "SW", "BZ", "Y", "DS", "F")):
            conn.append(ref)
        elif ref.startswith("R"):
            res.append(ref)
        elif ref.startswith("C"):
            cap.append(ref)
        else:
            other.append(ref)
    mods = []
    if ic:
        mods.append({"name": "主控与芯片", "refs": ic})
    if conn:
        mods.append({"name": "接口与器件", "refs": conn})
    if res:
        mods.append({"name": "电阻", "refs": res})
    if cap:
        mods.append({"name": "电容", "refs": cap})
    if other:
        mods.append({"name": "其它", "refs": other})
    return mods


def load_modules(case: Path, ir: IR) -> list[dict]:
    path = case / "schematic.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        mods = [m for m in (data.get("modules") or []) if m.get("refs")]
        if mods:
            known = {c.ref for c in ir.components}
            used = set()
            out = []
            for m in mods:
                refs = [r for r in m["refs"] if r in known and r not in used]
                if refs:
                    used.update(refs)
                    out.append({"name": str(m.get("name") or "模块"), "refs": refs, "note": str(m.get("note") or "")})
            rest = sorted(known - used)
            if rest:
                out.append({"name": "未分组", "refs": rest})
            return out
    return _auto_modules(ir)


def _pack_block(sizes: dict[str, tuple[float, float]], refs: list[str], max_w: float) -> tuple[float, float, dict]:
    """把一个模块的器件按行排布；返回 (块宽, 块高, {ref: (dx, dy)})，坐标相对块左上角、y 向下为正。"""
    x = 0.0
    y = float(TITLE_H)
    row_h = 0.0
    w_used = 0.0
    pos = {}
    for ref in refs:
        w, h = sizes[ref]
        if x > 0 and x + w > max_w:
            y += row_h + GAP
            x = 0.0
            row_h = 0.0
        pos[ref] = (x, y)
        x += w + GAP
        row_h = max(row_h, h)
        w_used = max(w_used, x - GAP)
    total_h = y + row_h
    return w_used, total_h, pos


def plan_layout(irs: IR, modules: list[dict], sizes: dict[str, tuple[float, float]], sheet: str | None) -> dict:
    """在给定图纸上把模块块排进去；放不下就升级图纸（A4→A3→A2→A1）。"""
    order = ["A4", "A3", "A2", "A1"]
    start = order.index(sheet) if sheet in order else 0
    for sheet_name in order[start:]:
        W, H = SHEETS[sheet_name]
        usable_w = W - 2 * MARGIN
        usable_h = H - 2 * MARGIN
        cols = 2 if len(modules) > 3 else 1
        block_max_w = usable_w / cols - BLOCK_GAP
        blocks = []
        ok = True
        cur_x = MARGIN
        cur_y = MARGIN
        col_h = 0.0
        in_col = 0
        for mod in modules:
            bw, bh, pos = _pack_block(sizes, mod["refs"], block_max_w)
            if bh > usable_h:
                ok = False
                break
            if cur_y > MARGIN and cur_y + bh > H - MARGIN:
                cur_x += usable_w / cols
                cur_y = MARGIN
                in_col = 0
            if cur_x + bw > W - MARGIN:
                ok = False
                break
            blocks.append({"name": mod["name"], "x": cur_x, "y": cur_y, "w": bw, "h": bh, "pos": pos, "note": mod.get("note", "")})
            cur_y += bh + BLOCK_GAP
            in_col += 1
        if ok:
            return {"sheet": sheet_name, "W": W, "H": H, "blocks": blocks}
    raise ValueError("模块太多，一张图纸放不下")


LIST_JS = """
var info = null;
for (var wi = 0; wi < 25; wi++) { info = await eda.dmt_Project.getCurrentProjectInfo(); if (info && info.uuid) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("w" + Math.random(), 1000, r); }); }
var schs = [], pages = [];
for (var si = 0; si < 25; si++) { schs = await eda.dmt_Schematic.getAllSchematicsInfo() || []; pages = await eda.dmt_Schematic.getAllSchematicPagesInfo() || []; if (schs.length && pages.length) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("s" + Math.random(), 1000, r); }); }
if (!pages.length) throw new Error("NO_PAGE");
const identity = { projectId: info.uuid, schematicName: schs[0].name, pageName: pages[0].name };
const out = { page: pages[0].name, comps: {}, texts: [], labels: [] };
const refs = __REFS__;
for (const ref of refs) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...identity, designator: ref });
  if (!g.ok) { out.comps[ref] = { err: g.error && g.error.code }; continue; }
  const pid = g.value.primitiveId;
  const bb = await eda.sch_Primitive.getPrimitivesBBox([pid]);
  out.comps[ref] = { pid: pid, x: g.value.x, y: g.value.y, bb: bb };
}
try { const els = await eda.sch_Document.getElementsInRegion({ ...identity, region: { minX: -100000, minY: -100000, maxX: 100000, maxY: 100000 }, types: ["Text", "NetLabel"] }); for (const e of (els.value || [])) { if (e.type === "Text") out.texts.push({ id: e.primitiveId, text: e.text }); else if (e.type === "NetLabel") out.labels.push({ id: e.primitiveId, net: e.net }); } } catch (e) { out.elErr = String((e && e.message) || e).slice(0, 80); }
return out;
"""

APPLY_JS = """
var info = null;
for (var wi = 0; wi < 25; wi++) { info = await eda.dmt_Project.getCurrentProjectInfo(); if (info && info.uuid) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("w" + Math.random(), 1000, r); }); }
var schs = [], pages = [];
for (var si = 0; si < 25; si++) { schs = await eda.dmt_Schematic.getAllSchematicsInfo() || []; pages = await eda.dmt_Schematic.getAllSchematicPagesInfo() || []; if (schs.length && pages.length) break; await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("s" + Math.random(), 1000, r); }); }
const identity = { projectId: info.uuid, schematicName: schs[0].name, pageName: pages[0].name };
const out = { moved: 0, failed: [], texts: 0, cleanedLabels: 0, cleanedTexts: 0, sheet: null };
const clean = __CLEAN__;
if (clean) {
  const ids = __LABEL_IDS__;
  for (const lid of ids) { try { const r = await eda.sch_SourcePrimitiveAttribute.removeNetLabel({ ...identity, primitiveId: lid }); if (r.ok) out.cleanedLabels++; } catch (e) {} }
  const tids = __TEXT_IDS__;
  for (const tid of tids) { try { await eda.sch_PrimitiveText.delete(tid); out.cleanedTexts++; } catch (e) {} }
}
await eda.dmt_EditorControl.openDocument(pages[0].uuid);
await eda.dmt_EditorControl.waitForDocumentReady(pages[0].uuid, 30000);
const sheet = __SHEET__;
if (sheet) {
  try { const ok = await eda.dmt_Schematic.modifySchematicPageTitleBlock({ showTitleBlock: true, titleBlockData: { Size: sheet } }); out.sheet = ok; } catch (e) { out.sheetErr = String((e && e.message) || e).slice(0, 100); }
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer("sh", 1500, r); });
}
const moves = __MOVES__;
for (const m of moves) {
  const r = await eda.sch_SourcePrimitiveComponent.update({ ...identity, primitiveId: m.pid, x: m.x, y: m.y });
  if (r.ok) out.moved++; else out.failed.push({ ref: m.ref, err: r.error && r.error.code });
}
const texts = __TEXTS__;
for (const t of texts) {
  const r = await eda.sch_SourcePrimitiveText.add({ ...identity, text: t.text, x: t.x, y: t.y });
  if (r.ok) out.texts++;
}
try { await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 20000 }); } catch (e) {}
try { await eda.sch_SourceDocument.waitForPersistReady({ projectId: info.uuid, timeoutMs: 60000 }); } catch (e) {}
return out;
"""

OVERLAP_JS = """
var out = {};
try { const r = await eda.sch_Document.checkComponentOverlaps(); out.overlaps = (r.overlaps || []).length; out.unchecked = (r.uncheckedComponents || []).length; } catch (e) { out.err = String((e && e.message) || e).slice(0, 120); }
return out;
"""


def run(case_dir: str | Path, session: str, *, sheet: str | None = None, clean: bool = True) -> dict:
    case = Path(case_dir).resolve()
    ir = IR.load(case / "ir.json")
    modules = load_modules(case, ir)
    refs = [c.ref for c in ir.components]
    listed = run_invoke(session, LIST_JS.replace("__REFS__", json.dumps(refs)), timeout_ms=300_000) or {}
    comps = listed.get("comps") or {}
    missing = [r for r in refs if not comps.get(r) or "pid" not in comps[r]]
    if missing:
        raise ValueError("这些位号在原理图里读不到：" + "、".join(missing[:10]))
    sizes = {}
    for r in refs:
        bb = comps[r].get("bb") or {}
        sizes[r] = (max(float(bb.get("maxX", 0)) - float(bb.get("minX", 0)), 40.0), max(float(bb.get("maxY", 0)) - float(bb.get("minY", 0)), 30.0))
    plan = plan_layout(ir, modules, sizes, sheet)
    if plan["sheet"] != sheet and sheet:
        raise ValueError(f"指定图纸 {sheet} 放不下")
    moves, texts = [], []
    for block in plan["blocks"]:
        title = block["name"] + (("  —— " + block["note"]) if block.get("note") else "")
        texts.append({"text": title, "x": block["x"], "y": plan["H"] - block["y"] + 18})
        for ref in modules[[m["name"] for m in modules].index(block["name"])]["refs"]:
            if ref not in block["pos"]:
                continue
            dx, dy = block["pos"][ref]
            w, h = sizes[ref]
            bx = block["x"] + dx
            by = block["y"] + dy
            tx = bx + w / 2
            ty = plan["H"] - (by + h / 2)
            c = comps[ref]
            bb = c.get("bb") or {}
            cx = (float(bb.get("minX", 0)) + float(bb.get("maxX", 0))) / 2
            cy = (float(bb.get("minY", 0)) + float(bb.get("maxY", 0))) / 2
            moves.append({"ref": ref, "pid": c["pid"], "x": round(tx - (cx - float(c["x"])), 1), "y": round(ty - (cy - float(c["y"])), 1)})
    js = (APPLY_JS
          .replace("__CLEAN__", "true" if clean else "false")
          .replace("__LABEL_IDS__", json.dumps([l["id"] for l in listed.get("labels") or []]))
          .replace("__TEXT_IDS__", json.dumps([t["id"] for t in listed.get("texts") or []]))
          .replace("__SHEET__", json.dumps(plan["sheet"]))
          .replace("__MOVES__", json.dumps(moves, ensure_ascii=False))
          .replace("__TEXTS__", json.dumps(texts, ensure_ascii=False)))
    applied = run_invoke(session, js, timeout_ms=600_000) or {}
    overlap = run_invoke(session, OVERLAP_JS, timeout_ms=120_000) or {}
    report = {"case": case.name, "sheet": plan["sheet"], "blocks": len(plan["blocks"]), "moved": applied.get("moved"),
              "failed": applied.get("failed"), "texts": applied.get("texts"), "cleanedLabels": applied.get("cleanedLabels"),
              "cleanedTexts": applied.get("cleanedTexts"), "overlaps": overlap.get("overlaps"), "unchecked": overlap.get("unchecked"),
              "sheetSet": applied.get("sheet"), "sheetErr": applied.get("sheetErr"), "err": applied.get("sheetErr") or overlap.get("err")}
    report["pass"] = bool(applied.get("moved") == len(moves) and not report["failed"] and report["overlaps"] == 0)
    (case / "out").mkdir(parents=True, exist_ok=True)
    (case / "out" / "schlayout-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report
