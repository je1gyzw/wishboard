"""增量改版：在一份已有 IR 上做受控变更，并给出影响报告。

设计原则和别的模块一致——**能算的都用确定性代码算，不猜**：

1. 改版写成一份声明式的修订文件（`revisions/REV-xx.json`），可 diff、可回放；
2. `locked` 里列出的约束（位号的型号/参数、网络的端点集合、板框）一旦被改动就**整体拒绝**，
   不做"部分应用"；
3. 应用前先算影响：哪些网络受影响、哪些指标必须重新验证、BOM 与板框怎么变；
4. 只有显式 `--write` 才落盘，且先备份旧 `ir.json`。

v1 支持的变更：改参数（Value）、换料号（replace）、改板框。增删器件需要同时改网络，
留给 v2（见 docs/plans/DEV-PLAN-V2.md）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from .eda import run_invoke
from .ir import IR


class Locked(BaseModel):
    """不许动的部分。空列表表示不锁。"""

    refs: list[str] = Field(default_factory=list)
    nets: list[str] = Field(default_factory=list)
    board_mm: bool = False


class PartChange(BaseModel):
    """换料号：给出目标器件在库里的名称与所属库。"""

    name: str
    library_uuid: str = ""
    footprint: str | None = None


class Revision(BaseModel):
    id: str
    reason: str
    values: dict[str, str] = Field(default_factory=dict)
    parts: dict[str, PartChange] = Field(default_factory=dict)
    board_mm: tuple[float, float] | None = None
    locked: Locked = Field(default_factory=Locked)

    @field_validator("id")
    @classmethod
    def _id_shape(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("修订号不能为空")
        return text

    @field_validator("board_mm")
    @classmethod
    def _positive(cls, value: tuple[float, float] | None) -> tuple[float, float] | None:
        if value is None:
            return None
        if value[0] <= 0 or value[1] <= 0:
            raise ValueError("板框尺寸必须为正")
        return value


class RevisionError(ValueError):
    """修订不能应用（越界、锁冲突、自检失败）。"""


@dataclass
class Impact:
    id: str
    reason: str
    values: list[dict] = field(default_factory=list)
    parts: list[dict] = field(default_factory=list)
    board: dict | None = None
    locked_violations: list[str] = field(default_factory=list)
    needs_reverify: list[str] = field(default_factory=list)
    nets_changed: list[dict] = field(default_factory=list)
    stats_before: dict = field(default_factory=dict)
    stats_after: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.locked_violations

    def as_dict(self) -> dict:
        return {
            "revision": self.id,
            "reason": self.reason,
            "valuesChanged": self.values,
            "partsChanged": self.parts,
            "board": self.board,
            "netsChanged": self.nets_changed,
            "lockedViolations": self.locked_violations,
            "needsReverify": self.needs_reverify,
            "statsBefore": self.stats_before,
            "statsAfter": self.stats_after,
            "pass": self.ok,
        }


def load_revision(path: str | Path) -> Revision:
    return Revision.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))


def _endpoints(ir: IR) -> dict[str, set[tuple[str, str]]]:
    return {net.name: {(e.ref, e.pin) for e in net.endpoints} for net in ir.nets}


def apply_revision(ir: IR, rev: Revision) -> tuple[IR, Impact]:
    """把修订应用到内存里的 IR，返回 (新 IR, 影响报告)。不落盘。"""
    data = ir.model_dump()
    components = {c["ref"]: c for c in data["components"]}
    impact = Impact(id=rev.id, reason=rev.reason, stats_before=ir.stats())
    nets_before = _endpoints(ir)

    locked_refs = set(rev.locked.refs)
    for ref, value in rev.values.items():
        if ref not in components:
            raise RevisionError(f"改参数失败：IR 里没有器件 {ref}")
        old = components[ref].get("value") or ""
        if ref in locked_refs:
            impact.locked_violations.append(f"{ref} 在 locked.refs 里，不允许改参数（{old} → {value}）")
            continue
        components[ref]["value"] = value
        impact.values.append({"ref": ref, "from": old, "to": value})

    for ref, change in rev.parts.items():
        if ref not in components:
            raise RevisionError(f"换料号失败：IR 里没有器件 {ref}")
        old_part = components[ref]["part"]
        if ref in locked_refs:
            impact.locked_violations.append(f"{ref} 在 locked.refs 里，不允许换料号（{old_part} → {change.name}）")
            continue
        components[ref]["part"] = change.name
        if change.footprint:
            components[ref]["footprint"] = change.footprint
        impact.parts.append({"ref": ref, "from": old_part, "to": change.name})

    if rev.board_mm and tuple(rev.board_mm) != tuple(ir.board_mm):
        if rev.locked.board_mm:
            impact.locked_violations.append(
                f"板框在 locked 里，不允许改（{ir.board_mm} → {tuple(rev.board_mm)}）"
            )
        else:
            impact.board = {"from": list(ir.board_mm), "to": list(rev.board_mm)}
            data["board_mm"] = list(rev.board_mm)

    new_ir = IR.model_validate(data)

    # 锁网络：端点集合变了就拒绝
    nets_after = _endpoints(new_ir)
    for name in rev.locked.nets:
        if name not in nets_before:
            raise RevisionError(f"locked.nets 里的 {name} 在原 IR 里不存在")
        if nets_before[name] != nets_after.get(name, set()):
            impact.locked_violations.append(f"网络 {name} 的端点集合被改动，但它被锁定")
    for name in sorted(set(nets_before) | set(nets_after)):
        before, after = nets_before.get(name, set()), nets_after.get(name, set())
        if before != after:
            impact.nets_changed.append(
                {"net": name, "added": sorted(after - before), "removed": sorted(before - after)}
            )

    issues = new_ir.check()
    if issues:
        raise RevisionError("改版后的 IR 自检不通过：\n" + "\n".join(f"  - {i}" for i in issues))

    impact.stats_after = new_ir.stats()
    if impact.values or impact.parts:
        impact.needs_reverify.append("BOM：参数/型号变了，必须重新导出并核对")
    if impact.board:
        impact.needs_reverify.append("PCB：板框变了，必须重新布局、布线并跑 DRC")
    if impact.nets_changed:
        impact.needs_reverify.append("原理图：网络变了，必须重新逐引脚核对")
    if not impact.needs_reverify:
        impact.needs_reverify.append("无：本次改版没有改动参数/型号/板框/网络")
    return new_ir, impact


SYNC_JS = """
const ITEMS = __ITEMS__;
const RESERVED = ['Symbol','SymbolName','Device','DeviceName','Devices','Footprint','FootprintName','Footprints','Unique ID'];
const out = { done: [], failed: [] };
for (const item of ITEMS) {
  try {
    const g = await eda.sch_SourcePrimitiveComponent.get({ ...ID, designator: item.ref });
    if (!g.ok) { out.failed.push({ ref: item.ref, err: 'GET_' + (g.error && g.error.code) }); continue; }
    if (item.kind === 'part') {
      const r = await eda.sch_SourcePrimitiveComponent.replace({
        ...ID, primitiveId: g.value.primitiveId, libraryUuid: item.libraryUuid, name: item.name,
      });
      if (r.ok) out.done.push({ ref: item.ref, kind: 'part', to: item.name });
      else out.failed.push({ ref: item.ref, err: 'REPLACE_' + (r.error && r.error.code) });
      continue;
    }
    const props = Object.assign({}, (g.value && g.value.properties) || {});
    for (const key of RESERVED) delete props[key];
    props['Value'] = item.value;
    const r = await eda.sch_SourcePrimitiveComponent.update({ ...ID, primitiveId: g.value.primitiveId, properties: props });
    if (r.ok) out.done.push({ ref: item.ref, kind: 'value', to: item.value });
    else out.failed.push({ ref: item.ref, err: 'UPDATE_' + (r.error && r.error.code) });
  } catch (e) {
    out.failed.push({ ref: item.ref, err: String((e && e.message) || e).slice(0, 80) });
  }
}
try {
  const pf = await eda.sch_SourceDocument.waitForPersistReady({ projectId: ID.projectId, timeoutMs: 90000 });
  out.persist = pf.ok ? 'ready' : 'fail';
} catch (e) { out.persist = 'unknown'; }
return out;
"""


def sync_to_eda(ir: IR, rev: Revision, session: str, *, timeout_ms: int = 300_000) -> dict:
    """把改参数/换料号写回已打开的工程（板框由 `pcb --board` 生效）。"""
    items: list[dict] = [{"ref": ref, "kind": "value", "value": value} for ref, value in rev.values.items()]
    for ref, change in rev.parts.items():
        if not change.library_uuid:
            raise RevisionError(f"{ref} 换料号需要 library_uuid，否则无法指定目标库")
        items.append(
            {"ref": ref, "kind": "part", "name": change.name, "libraryUuid": change.library_uuid}
        )
    if not items:
        return {"done": [], "failed": [], "persist": "skip"}

    identity_js = """
var info = null;
for (var i = 0; i < 20; i++) {
  info = await eda.dmt_Project.getCurrentProjectInfo();
  if (info && info.uuid) break;
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('w' + Math.random(), 1000, r); });
}
var schs = [], pages = [];
for (var j = 0; j < 20; j++) {
  schs = await eda.dmt_Schematic.getAllSchematicsInfo() || [];
  pages = await eda.dmt_Schematic.getAllSchematicPagesInfo() || [];
  if (schs.length && pages.length) break;
  await new Promise(function (r) { eda.sys_Timer.setTimeoutTimer('s' + Math.random(), 1000, r); });
}
"""
    code = (
        identity_js
        + "const ID = { projectId: info.uuid, schematicName: schs[0].name, pageName: pages[0].name };\n"
        + SYNC_JS.replace("__ITEMS__", json.dumps(items, ensure_ascii=False))
    )
    return run_invoke(session, code, timeout_ms=timeout_ms) or {}


def run(
    case_dir: str | Path,
    revision_path: str | Path,
    *,
    write: bool = False,
    session: str | None = None,
) -> dict:
    """读取修订、算影响、（可选）写回 IR 与 EDA、落影响报告。"""
    case = Path(case_dir).resolve()
    ir_path = case / "ir.json"
    ir = IR.load(ir_path)
    rev = load_revision(revision_path)
    new_ir, impact = apply_revision(ir, rev)

    sync = None
    if impact.ok and session:
        sync = sync_to_eda(new_ir, rev, session)

    if impact.ok and write:
        backup_dir = case / "revisions"
        backup_dir.mkdir(parents=True, exist_ok=True)
        (backup_dir / f"{rev.id}-ir-before.json").write_text(
            ir.model_dump_json(indent=2), encoding="utf-8"
        )
        ir_path.write_text(new_ir.model_dump_json(indent=2), encoding="utf-8")

    report = impact.as_dict()
    report["written"] = bool(write and impact.ok)
    if sync is not None:
        report["edaSync"] = sync
    (case / "out").mkdir(parents=True, exist_ok=True)
    (case / "out" / "revise-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return report
