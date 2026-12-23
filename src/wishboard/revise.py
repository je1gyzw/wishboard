"""增量改版：在一份已有 IR 上做受控变更，并给出影响报告。

设计原则和别的模块一致——**能算的都用确定性代码算，不猜**：

1. 改版写成一份声明式的修订文件（`revisions/REV-xx.json`），可 diff、可回放；
2. `locked` 里列出的约束（位号的型号/参数、网络的端点集合、板框）一旦被改动就**整体拒绝**，
   不做"部分应用"；
3. 应用前先算影响：哪些网络受影响、哪些指标必须重新验证；
4. 只有显式 `--write` 才落盘，且先备份旧 `ir.json`。

支持两类变更（v1 + v2）：

- **器件**：改参数（Value）、换料号（replace）、增加器件、删除器件；
- **连接**：新增网络、给网络加/减端点、整条删除网络；板框改尺寸。

删器件会自动把它的端点从各网络里摘掉；如果摘完某条网只剩 1 个端点，
会让自检失败——这时要求显式 `nets.drop` 或 `nets.extend`，不替你猜。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from .eda import run_invoke
from .ir import Component, IR


class EndpointPatch(BaseModel):
    ref: str
    pin: str


class NewNet(BaseModel):
    name: str
    kind: str = "signal"
    endpoints: list[EndpointPatch] = Field(default_factory=list)


class NetOps(BaseModel):
    """网络操作。add=新网络；extend=加端点；trim=减端点；drop=整条删除。"""

    add: list[NewNet] = Field(default_factory=list)
    extend: dict[str, list[EndpointPatch]] = Field(default_factory=dict)
    trim: dict[str, list[EndpointPatch]] = Field(default_factory=dict)
    drop: list[str] = Field(default_factory=list)


class Locked(BaseModel):
    """不许动的部分。空列表表示不锁。

    refs/nets 是原有器件与整网锁；pins 是引脚级锁，格式 "REF.PIN"（例如 "U1.14"），
    只保护该引脚的归属网络不被增删改，不影响同器件的参数值修改。
    """

    refs: list[str] = Field(default_factory=list)
    nets: list[str] = Field(default_factory=list)
    pins: list[str] = Field(default_factory=list)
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
    add: list[Component] = Field(default_factory=list)
    remove: list[str] = Field(default_factory=list)
    nets: NetOps = Field(default_factory=NetOps)
    board_mm: tuple[float, float] | None = None
    locked: Locked = Field(default_factory=Locked)
    unlock: Locked = Field(default_factory=Locked)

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
    added: list[dict] = field(default_factory=list)
    removed: list[dict] = field(default_factory=list)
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
            "componentsAdded": self.added,
            "componentsRemoved": self.removed,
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


def _dedupe(items) -> list:
    out = []
    for item in items:
        if item not in out:
            out.append(item)
    return out


def merge_locked(inherited: Locked, current: Locked | None = None, unlock: Locked | None = None) -> Locked:
    """计算修订链上的有效锁：继承锁先按 unlock 释放，再并入本次修订新增的锁。

    unlock 只释放继承来的约束；当前修订自己写的 locked 仍然生效。
    """
    current = current or Locked()
    unlock = unlock or Locked()
    unlocked_refs = set(unlock.refs)
    unlocked_nets = set(unlock.nets)
    unlocked_pins = set(unlock.pins)
    refs = [r for r in inherited.refs if r not in unlocked_refs]
    nets = [n for n in inherited.nets if n not in unlocked_nets]
    pins = [p for p in inherited.pins if p not in unlocked_pins]
    board = bool(inherited.board_mm and not unlock.board_mm)
    return Locked(
        refs=_dedupe(refs + list(current.refs)),
        nets=_dedupe(nets + list(current.nets)),
        pins=_dedupe(pins + list(current.pins)),
        board_mm=bool(board or current.board_mm),
    )


def parse_pin_locks(items: list[str]) -> list[tuple[str, str]]:
    """解析 locked.pins：每项必须是 REF.PIN，格式不对直接拒绝。"""
    out: list[tuple[str, str]] = []
    for raw in items:
        text = str(raw).strip()
        if "." not in text:
            raise RevisionError(f"locked.pins 格式应为 REF.PIN，收到 {raw!r}")
        ref_text, pin_text = text.split(".", 1)
        ref_text, pin_text = ref_text.strip(), pin_text.strip()
        if not ref_text or not pin_text:
            raise RevisionError(f"locked.pins 格式应为 REF.PIN，收到 {raw!r}")
        key = (ref_text, pin_text)
        if key not in out:
            out.append(key)
    return out


def _endpoints(ir: IR) -> dict[str, set[tuple[str, str]]]:
    return {net.name: {(e.ref, e.pin) for e in net.endpoints} for net in ir.nets}


def apply_revision(ir: IR, rev: Revision) -> tuple[IR, Impact]:
    """把修订应用到内存里的 IR，返回 (新 IR, 影响报告)。不落盘。"""
    data = ir.model_dump()
    components: dict[str, dict] = {c["ref"]: c for c in data["components"]}
    nets_by_name: dict[str, dict] = {n["name"]: n for n in data["nets"]}
    impact = Impact(id=rev.id, reason=rev.reason, stats_before=ir.stats())
    nets_before = _endpoints(ir)
    locked_refs = set(rev.locked.refs)
    locked_nets = set(rev.locked.nets)
    locked_pins = parse_pin_locks(rev.locked.pins)
    endpoints_before_all = {(e.ref, e.pin) for net in ir.nets for e in net.endpoints}
    for pin_ref, pin_num in locked_pins:
        if (pin_ref, pin_num) not in endpoints_before_all:
            raise RevisionError(f"locked.pins 里的 {pin_ref}.{pin_num} 在原 IR 里不存在")
    locked_pin_refs = {pin_ref for pin_ref, _pin_num in locked_pins}

    # 1) 改参数
    for ref, value in rev.values.items():
        if ref not in components:
            raise RevisionError(f"改参数失败：IR 里没有器件 {ref}")
        old = components[ref].get("value") or ""
        if ref in locked_refs:
            impact.locked_violations.append(f"{ref} 在 locked.refs 里，不允许改参数（{old} → {value}）")
            continue
        components[ref]["value"] = value
        impact.values.append({"ref": ref, "from": old, "to": value})

    # 2) 换料号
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

    # 3) 删器件：先把它的端点从所有网络里摘掉
    for ref in rev.remove:
        if ref not in components:
            raise RevisionError(f"删器件失败：IR 里没有器件 {ref}")
        if ref in locked_refs:
            impact.locked_violations.append(f"{ref} 在 locked.refs 里，不允许删除")
            continue
        if ref in locked_pin_refs:
            pin_list = "、".join(f"{r}.{p}" for r, p in locked_pins if r == ref)
            impact.locked_violations.append(f"{ref} 上有锁定引脚（{pin_list}），不允许删除")
            continue
        dropped = components.pop(ref)
        impact.removed.append(
            {"ref": ref, "part": dropped["part"], "value": dropped.get("value") or ""}
        )
        for net in data["nets"]:
            net["endpoints"] = [e for e in net["endpoints"] if e["ref"] != ref]

    # 4) 增器件
    for comp in rev.add:
        if comp.ref in components:
            raise RevisionError(f"增器件失败：位号 {comp.ref} 已存在")
        components[comp.ref] = comp.model_dump()
        impact.added.append(
            {"ref": comp.ref, "part": comp.part, "footprint": comp.footprint, "value": comp.value or ""}
        )

    # 5) 网络操作

    for name, items in rev.nets.trim.items():
        net = nets_by_name.get(name)
        if net is None:
            raise RevisionError(f"减端点失败：IR 里没有网络 {name}")
        if name in locked_nets:
            impact.locked_violations.append(f"网络 {name} 被锁定，不允许减端点")
            continue
        have = {(e["ref"], e["pin"]) for e in net["endpoints"]}
        for item in items:
            if (item.ref, item.pin) not in have:
                raise RevisionError(f"减端点失败：{name} 里没有 {item.ref}.{item.pin}")
        locked_hits = [(item.ref, item.pin) for item in items if (item.ref, item.pin) in locked_pins]
        if locked_hits:
            for pin_ref, pin_num in locked_hits:
                impact.locked_violations.append(f"引脚 {pin_ref}.{pin_num} 被锁定，不允许从网络 {name} 减端点")
            continue
        cut = {(item.ref, item.pin) for item in items}
        net["endpoints"] = [e for e in net["endpoints"] if (e["ref"], e["pin"]) not in cut]

    for name, items in rev.nets.extend.items():
        net = nets_by_name.get(name)
        if net is None:
            raise RevisionError(f"加端点失败：IR 里没有网络 {name}")
        if name in locked_nets:
            impact.locked_violations.append(f"网络 {name} 被锁定，不允许加端点")
            continue
        have = {(e["ref"], e["pin"]) for e in net["endpoints"]}
        locked_hits = []
        for item in items:
            if (item.ref, item.pin) in have:
                continue
            if item.ref not in components:
                raise RevisionError(f"加端点失败：{name} 引用了不存在的器件 {item.ref}")
            if (item.ref, item.pin) in locked_pins:
                locked_hits.append((item.ref, item.pin))
        if locked_hits:
            for pin_ref, pin_num in locked_hits:
                impact.locked_violations.append(f"引脚 {pin_ref}.{pin_num} 被锁定，不允许加入网络 {name}")
            continue
        for item in items:
            if (item.ref, item.pin) in have:
                continue
            net["endpoints"].append({"ref": item.ref, "pin": item.pin})

    for new_net in rev.nets.add:
        if new_net.name in nets_by_name:
            raise RevisionError(f"加网络失败：网络名 {new_net.name} 已存在")
        locked_hits = [(e.ref, e.pin) for e in new_net.endpoints if (e.ref, e.pin) in locked_pins]
        if locked_hits:
            for pin_ref, pin_num in locked_hits:
                impact.locked_violations.append(f"引脚 {pin_ref}.{pin_num} 被锁定，不允许加入新网络 {new_net.name}")
            continue
        created = {
            "name": new_net.name,
            "kind": new_net.kind,
            "endpoints": [e.model_dump() for e in new_net.endpoints],
        }
        data["nets"].append(created)
        nets_by_name[new_net.name] = created

    # 整条删网络放在最后：先让 trim/extend 有机会把端点调整好，再判断这条网该不该留
    for name in rev.nets.drop:
        if name not in nets_by_name:
            raise RevisionError(f"删网络失败：IR 里没有网络 {name}")
        if name in locked_nets:
            impact.locked_violations.append(f"网络 {name} 被锁定，不允许整条删除")
            continue
        locked_hits = [
            (e["ref"], e["pin"]) for e in nets_by_name[name]["endpoints"]
            if (e["ref"], e["pin"]) in locked_pins
        ]
        if locked_hits:
            for pin_ref, pin_num in locked_hits:
                impact.locked_violations.append(f"引脚 {pin_ref}.{pin_num} 在网络 {name} 里被锁定，不允许整条删除该网络")
            continue
        data["nets"].remove(nets_by_name.pop(name))

    data["components"] = list(components.values())

    # 6) 板框
    if rev.board_mm and tuple(rev.board_mm) != tuple(ir.board_mm):
        if rev.locked.board_mm:
            impact.locked_violations.append(
                f"板框在 locked 里，不允许改（{ir.board_mm} → {tuple(rev.board_mm)}）"
            )
        else:
            impact.board = {"from": list(ir.board_mm), "to": list(rev.board_mm)}
            data["board_mm"] = list(rev.board_mm)

    new_ir = IR.model_validate(data)

    # 7) 锁网络与引脚：端点集合/引脚归属变了就拒绝
    nets_after = _endpoints(new_ir)
    for name in locked_nets:
        if name not in nets_before:
            raise RevisionError(f"locked.nets 里的 {name} 在原 IR 里不存在")
        if nets_before[name] != nets_after.get(name, set()):
            impact.locked_violations.append(f"网络 {name} 的端点集合被改动，但它被锁定")
    pin_net_before = {(e.ref, e.pin): net.name for net in ir.nets for e in net.endpoints}
    pin_net_after = {(e.ref, e.pin): net.name for net in new_ir.nets for e in net.endpoints}
    for pin_ref, pin_num in locked_pins:
        before_net = pin_net_before.get((pin_ref, pin_num))
        after_net = pin_net_after.get((pin_ref, pin_num))
        if before_net != after_net:
            impact.locked_violations.append(
                f"引脚 {pin_ref}.{pin_num} 被锁定，连接从 {before_net or '未连接'} 变为 {after_net or '未连接'}"
            )
    for name in sorted(set(nets_before) | set(nets_after)):
        before, after = nets_before.get(name, set()), nets_after.get(name, set())
        if before != after:
            impact.nets_changed.append(
                {"net": name, "added": sorted(after - before), "removed": sorted(before - after)}
            )

    issues = new_ir.check()
    if issues:
        lines = []
        for issue in issues:
            line = str(issue)
            if issue.code == "NET_ARITY":
                line += "（删器件后剩下的单端点网络，请用 nets.drop 删掉或用 nets.extend 补端点）"
            lines.append(f"  - {line}")
        raise RevisionError("改版后的 IR 自检不通过：\n" + "\n".join(lines))

    impact.stats_after = new_ir.stats()
    if impact.values or impact.parts:
        impact.needs_reverify.append("BOM：参数/型号变了，必须重新导出并核对")
    if impact.added or impact.removed:
        impact.needs_reverify.append("原理图与 PCB：器件增减了，必须重新落连接、重排重布")
    if impact.board:
        impact.needs_reverify.append("PCB：板框变了，必须重新布局、布线并跑 DRC")
    if impact.nets_changed:
        impact.needs_reverify.append("原理图：网络变了，必须重新逐引脚核对")
    if not impact.needs_reverify:
        impact.needs_reverify.append("无：本次改版没有改动参数/型号/器件/板框/网络")
    return new_ir, impact


def stale_pins(old_ir: IR, new_ir: IR) -> list[dict]:
    """器件还在、但原来有网络现在没了的引脚——这些位置上的旧网标要摘掉。"""
    before = {(e.ref, e.pin) for net in old_ir.nets for e in net.endpoints}
    after = {(e.ref, e.pin) for net in new_ir.nets for e in net.endpoints}
    alive = {c.ref for c in new_ir.components}
    return [{"ref": ref, "pin": pin} for ref, pin in sorted(before - after) if ref in alive]


SYNC_JS = """
const ITEMS = __ITEMS__;
const RESERVED = ['Symbol','SymbolName','Device','DeviceName','Devices','Footprint','FootprintName','Footprints','Unique ID'];
const out = { done: [], failed: [], labelsRemoved: 0 };
const SYS = await eda.lib_LibrariesList.getSystemLibraryUuid();

const compOf = async function (ref) {
  const g = await eda.sch_SourcePrimitiveComponent.get({ ...ID, designator: ref });
  return g.ok ? g.value : null;
};

// 摘掉某个引脚上的网标：取离该引脚最近的那一个，避免误摘相邻引脚的标签
const dropLabelOnPin = async function (ref, pinNumber) {
  const comp = await compOf(ref);
  if (!comp) return false;
  const geo = await eda.sch_SourcePin.getGeometry({ ...ID, primitiveId: comp.primitiveId });
  if (!geo.ok) return false;
  const pin = (geo.value || []).find(function (p) { return String(p.pinNumber) === String(pinNumber); });
  if (!pin) return false;
  const labels = await eda.sch_Document.getElementsInRegion({
    ...ID,
    region: { minX: pin.x - 45, minY: pin.y - 45, maxX: pin.x + 45, maxY: pin.y + 45 },
    types: ['NetLabel'],
  });
  if (!labels.ok) return false;
  var best = null, bestD = Infinity, tie = false;
  for (const lab of labels.value) {
    if (!lab.net) continue;
    const d = Math.hypot(lab.x - pin.x, lab.y - pin.y);
    if (d < bestD - 0.001) { best = lab; bestD = d; tie = false; }
    else if (Math.abs(d - bestD) <= 0.001) { tie = true; }
  }
  if (!best || tie) return false;
  const r = await eda.sch_SourcePrimitiveAttribute.removeNetLabel({ ...ID, primitiveId: best.primitiveId });
  if (r.ok) out.labelsRemoved += 1;
  return r.ok;
};

for (const item of ITEMS) {
  try {
    if (item.kind === 'unlabel') {
      const ok = await dropLabelOnPin(item.ref, item.pin);
      out.done.push({ ref: item.ref, kind: 'unlabel', pin: item.pin, ok: ok });
      continue;
    }
    if (item.kind === 'remove') {
      const comp = await compOf(item.ref);
      if (!comp) { out.failed.push({ ref: item.ref, err: 'NOT_FOUND' }); continue; }
      const r = await eda.sch_SourcePrimitiveComponent.remove({ ...ID, primitiveId: comp.primitiveId });
      if (r.ok) out.done.push({ ref: item.ref, kind: 'remove' });
      else out.failed.push({ ref: item.ref, err: 'REMOVE_' + (r.error && r.error.code) });
      continue;
    }
    if (item.kind === 'add') {
      const props = {};
      if (item.value) props.Value = String(item.value);
      const r = await eda.sch_SourcePrimitiveComponent.add({
        ...ID, libraryUuid: item.libraryUuid || SYS, name: item.name || item.ref,
        x: item.x, y: item.y, designator: item.ref, properties: props,
      });
      if (r.ok) out.done.push({ ref: item.ref, kind: 'add', device: item.name });
      else out.failed.push({ ref: item.ref, err: 'ADD_' + (r.error && r.error.code) });
      continue;
    }
    const comp = await compOf(item.ref);
    if (!comp) { out.failed.push({ ref: item.ref, err: 'NOT_FOUND' }); continue; }
    if (item.kind === 'part') {
      const r = await eda.sch_SourcePrimitiveComponent.replace({
        ...ID, primitiveId: comp.primitiveId, libraryUuid: item.libraryUuid, name: item.name,
      });
      if (r.ok) out.done.push({ ref: item.ref, kind: 'part', to: item.name });
      else out.failed.push({ ref: item.ref, err: 'REPLACE_' + (r.error && r.error.code) });
      continue;
    }
    const props = Object.assign({}, (comp && comp.properties) || {});
    for (const key of RESERVED) delete props[key];
    props['Value'] = item.value;
    const r = await eda.sch_SourcePrimitiveComponent.update({ ...ID, primitiveId: comp.primitiveId, properties: props });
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


IDENTITY_JS = """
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
const ID = { projectId: info.uuid, schematicName: schs[0].name, pageName: pages[0].name };
"""


def _resolve_added(case: Path, rev: Revision, session: str | None) -> dict[str, dict]:
    """新增器件要落到库器件：先查 devices.json，没有再按器件名检索。"""
    resolved: dict[str, dict] = {}
    devices_path = case / "devices.json"
    if devices_path.exists():
        payload = json.loads(devices_path.read_text(encoding="utf-8"))
        for item in payload.get("devices") or []:
            if item.get("device"):
                resolved[item["ref"]] = {
                    "device": item["device"],
                    "libraryUuid": item.get("libraryUuid") or "",
                }
    missing = [comp for comp in rev.add if comp.ref not in resolved]
    if not missing:
        return resolved

    from .library import search_batch
    from .mapping import best_match

    found = search_batch(sorted({comp.part for comp in missing}), session, limit=5) or {}
    for comp in missing:
        rows = found.get(comp.part)
        if not isinstance(rows, list):
            rows = []
        best = best_match(comp.part, rows)
        if best.device:
            resolved[comp.ref] = {"device": best.device, "libraryUuid": best.library_uuid or ""}
    return resolved


def sync_to_eda(
    rev: Revision,
    session: str,
    *,
    case: Path | None = None,
    stale: list[dict] | None = None,
    timeout_ms: int = 300_000,
) -> dict:
    """把改参数/换料号/增删器件/摘旧网标写回已打开的工程（板框由 pcb --board 生效）。

    顺序有讲究：先摘旧网标，再删器件，最后加器件与改属性——反过来会在删掉的器件上找标签。
    """
    items: list[dict] = []
    for item in stale or []:
        items.append({"ref": item["ref"], "pin": item["pin"], "kind": "unlabel"})
    for ref in rev.remove:
        items.append({"ref": ref, "kind": "remove"})

    added = _resolve_added(case, rev, session) if (rev.add and case) else {}
    for index, comp in enumerate(rev.add):
        target = added.get(comp.ref)
        if not target:
            items.append(
                {"ref": comp.ref, "kind": "add", "name": comp.part, "libraryUuid": "", "value": comp.value}
            )
            continue
        items.append({
            "ref": comp.ref,
            "kind": "add",
            "name": target["device"],
            "libraryUuid": target.get("libraryUuid") or "",
            "value": comp.value,
            "x": 200 + index * 220,
            "y": 1000,
        })
    for ref, change in rev.parts.items():
        if not change.library_uuid:
            raise RevisionError(f"{ref} 换料号需要 library_uuid，否则无法指定目标库")
        items.append({"ref": ref, "kind": "part", "name": change.name, "libraryUuid": change.library_uuid})
    for ref, value in rev.values.items():
        items.append({"ref": ref, "kind": "value", "value": value})
    if not items:
        return {"done": [], "failed": [], "persist": "skip"}

    code = IDENTITY_JS + SYNC_JS.replace("__ITEMS__", json.dumps(items, ensure_ascii=False))
    return run_invoke(session, code, timeout_ms=timeout_ms) or {}


CHAIN_VERSION = 1


def chain_path(case_dir: str | Path) -> Path:
    return Path(case_dir) / "revisions" / "chain.json"


def _sha256_ir(ir: IR) -> str:
    return hashlib.sha256(ir.model_dump_json().encode("utf-8")).hexdigest()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _empty_locked() -> dict:
    return Locked().model_dump()


def load_chain(case_dir: str | Path) -> dict:
    """读取修订链清单；没有 chain.json 时返回以 base 为当前版本的空链。"""
    case = Path(case_dir)
    path = chain_path(case)
    if not path.exists():
        return {
            "version": CHAIN_VERSION,
            "current": "base",
            "entries": [],
            "locked": _empty_locked(),
            "currentSha256": "",
            "baseSha256": "",
            "restores": [],
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RevisionError(f"修订链文件损坏（{path.name}）：{exc}") from exc
    if not isinstance(data, dict):
        raise RevisionError(f"修订链文件损坏（{path.name}）：顶层不是对象")
    data.setdefault("version", CHAIN_VERSION)
    data.setdefault("current", "base")
    entries = data.setdefault("entries", [])
    if not isinstance(entries, list):
        raise RevisionError(f"修订链文件损坏（{path.name}）：entries 不是数组")
    try:
        data["locked"] = Locked.model_validate(data.get("locked") or {}).model_dump()
    except Exception as exc:  # noqa: BLE001
        raise RevisionError(f"修订链锁配置损坏：{exc}") from exc
    data.setdefault("currentSha256", "")
    data.setdefault("baseSha256", "")
    data.setdefault("restores", [])
    return data


def save_chain(case_dir: str | Path, chain: dict) -> Path:
    path = chain_path(case_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    chain["version"] = CHAIN_VERSION
    path.write_text(json.dumps(chain, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _locked_for_current(chain: dict) -> Locked:
    current = str(chain.get("current") or "base")
    if current == "base":
        return Locked()
    for entry in reversed(chain.get("entries") or []):
        if str(entry.get("id")) == current:
            try:
                return Locked.model_validate(entry.get("locked") or {})
            except Exception:  # noqa: BLE001
                break
    try:
        return Locked.model_validate(chain.get("locked") or {})
    except Exception:  # noqa: BLE001
        return Locked()


def _snapshot_path(case: Path, raw: str) -> Path:
    path = Path(str(raw))
    return path if path.is_absolute() else case / path


def chain_history(case_dir: str | Path) -> dict:
    """返回修订链历史（只读），并标注每个版本的快照是否存在。"""
    case = Path(case_dir).resolve()
    path = chain_path(case)
    chain = load_chain(case)
    entries = []
    for entry in chain.get("entries") or []:
        item = dict(entry)
        for key, flag in (("beforeSnapshot", "beforeExists"), ("afterSnapshot", "afterExists")):
            raw = str(entry.get(key) or "")
            item[flag] = bool(raw) and _snapshot_path(case, raw).exists()
        entries.append(item)
    return {
        "case": case.name,
        "exists": path.exists(),
        "chainFile": str(path),
        "current": chain.get("current") or "base",
        "locked": chain.get("locked") or _empty_locked(),
        "entries": entries,
        "restores": chain.get("restores") or [],
        "pass": True,
    }


def restore_revision(case_dir: str | Path, target: str, *, write: bool = False) -> dict:
    """恢复到修订链中的某个版本：target 为修订号（恢复到该版 after 快照）或 base（恢复到最初 before 快照）。"""
    case = Path(case_dir).resolve()
    chain = load_chain(case)
    entries = chain.get("entries") or []
    if not entries:
        raise RevisionError("还没有修订链记录，无法恢复；先用 revise --write 应用至少一次修订")
    target = str(target).strip()
    if target == "base":
        snapshot = str(entries[0].get("beforeSnapshot") or "")
        locked = Locked()
    else:
        entry = next((item for item in entries if str(item.get("id")) == target), None)
        if entry is None:
            raise RevisionError(f"修订链里没有版本 {target}")
        snapshot = str(entry.get("afterSnapshot") or "")
        locked = Locked.model_validate(entry.get("locked") or {})
    if not snapshot:
        raise RevisionError(f"版本 {target} 没有可用的快照路径")
    snap_path = _snapshot_path(case, snapshot)
    if not snap_path.exists():
        raise RevisionError(f"版本 {target} 的快照不存在：{snapshot}")
    restored = IR.load(snap_path)
    restored.assert_valid()
    current_before = chain.get("current") or "base"
    restored_sha = _sha256_ir(restored)
    report = {
        "case": case.name,
        "action": "restore",
        "target": target,
        "currentBefore": current_before,
        "snapshot": snapshot,
        "stats": restored.stats(),
        "locked": locked.model_dump(),
        "written": False,
        "pass": True,
    }
    if write:
        ir_path = case / "ir.json"
        ir_path.write_text(restored.model_dump_json(indent=2), encoding="utf-8")
        chain["current"] = target
        chain["locked"] = locked.model_dump()
        chain["currentSha256"] = restored_sha
        chain["updatedAt"] = _now_iso()
        restores = chain.setdefault("restores", [])
        if isinstance(restores, list):
            restores.append({
                "at": chain["updatedAt"], "from": current_before,
                "to": target, "snapshot": snapshot,
            })
        save_chain(case, chain)
        report["written"] = True
        report["currentAfter"] = target
    else:
        report["currentAfter"] = current_before
    report["chainFile"] = str(chain_path(case))
    return report


def run(
    case_dir: str | Path,
    revision_path: str | Path,
    *,
    write: bool = False,
    session: str | None = None,
) -> dict:
    """读取修订、算影响、继承修订链锁、（可选）写回 IR/EDA 并记录修订链。"""
    case = Path(case_dir).resolve()
    ir_path = case / "ir.json"
    ir = IR.load(ir_path)
    rev = load_revision(revision_path)
    chain = load_chain(case)
    entries = chain.get("entries") or []
    chain_existed = chain_path(case).exists()

    if write and any(str(entry.get("id")) == rev.id for entry in entries):
        raise RevisionError(f"修订号 {rev.id} 已在修订链中，请使用新的修订号")

    inherited = _locked_for_current(chain)
    effective = merge_locked(inherited, rev.locked, rev.unlock)
    current_sha = _sha256_ir(ir)
    expected_sha = str(chain.get("currentSha256") or "")
    drift = bool(expected_sha and current_sha != expected_sha)

    effective_rev = rev.model_copy(update={"locked": effective})
    new_ir, impact = apply_revision(ir, effective_rev)

    sync = None
    if impact.ok and session:
        sync = sync_to_eda(rev, session, case=case, stale=stale_pins(ir, new_ir))

    chain_info = {
        "file": str(chain_path(case)),
        "existed": chain_existed,
        "currentBefore": chain.get("current") or "base",
        "inheritedLocked": inherited.model_dump(),
        "effectiveLocked": effective.model_dump(),
        "unlocked": rev.unlock.model_dump(),
        "drift": drift,
        "driftNote": "当前 ir.json 与修订链上一版本快照不一致（可能被手工编辑过）" if drift else "",
        "nextSeq": len(entries) + 1,
        "applied": False,
        "entries": len(entries),
    }

    if impact.ok and write:
        backup_dir = case / "revisions"
        backup_dir.mkdir(parents=True, exist_ok=True)
        before_name = f"{rev.id}-ir-before.json"
        after_name = f"{rev.id}-ir-after.json"
        (backup_dir / before_name).write_text(ir.model_dump_json(indent=2), encoding="utf-8")
        (backup_dir / after_name).write_text(new_ir.model_dump_json(indent=2), encoding="utf-8")
        ir_path.write_text(new_ir.model_dump_json(indent=2), encoding="utf-8")
        rev_path = Path(revision_path)
        try:
            revision_ref = str(rev_path.resolve().relative_to(case))
        except Exception:  # noqa: BLE001
            revision_ref = str(rev_path)
        seq = len(entries) + 1
        entry = {
            "seq": seq,
            "id": rev.id,
            "reason": rev.reason,
            "appliedAt": _now_iso(),
            "base": chain.get("current") or "base",
            "revision": revision_ref,
            "beforeSnapshot": f"revisions/{before_name}",
            "afterSnapshot": f"revisions/{after_name}",
            "beforeSha256": current_sha,
            "afterSha256": _sha256_ir(new_ir),
            "locked": effective.model_dump(),
            "stats": new_ir.stats(),
            "needsReverify": impact.needs_reverify,
            "drift": drift,
        }
        entries.append(entry)
        chain["entries"] = entries
        chain["current"] = rev.id
        chain["locked"] = effective.model_dump()
        chain["currentSha256"] = entry["afterSha256"]
        if not chain.get("baseSha256"):
            chain["baseSha256"] = current_sha
        chain["updatedAt"] = entry["appliedAt"]
        save_chain(case, chain)
        chain_info.update({"applied": True, "seq": seq, "entry": entry, "entries": len(entries)})

    report = impact.as_dict()
    report["written"] = bool(write and impact.ok)
    report["lockedInherited"] = inherited.model_dump()
    report["lockedEffective"] = effective.model_dump()
    report["unlocked"] = rev.unlock.model_dump()
    report["chain"] = chain_info
    if sync is not None:
        report["edaSync"] = sync
    (case / "out").mkdir(parents=True, exist_ok=True)
    (case / "out" / "revise-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return report
