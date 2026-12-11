"""把 ir.json 翻译成 EDA 连线脚本（invoke 用的 JS）。

- 一律用网络标签（实测 addNetFlag 在 4.1.126 上放置成功但不建立连接）
- 标签方向按引脚所在边决定，文字朝器件外侧延伸，避免压住符号
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IR = ROOT / "cases" / "practice-555" / "ir.json"
OUT = ROOT / ".agent-tmp" / "wiring.js"

PROJECT_ID = "b3b43597bb06648a5f23bcad30a6e65f06ee433c603ed833b5c4d320bd52dda9"
SCHEMATIC = "Schematic1"
PAGE = "P1"


def main() -> int:
    ir = json.loads(IR.read_text(encoding="utf-8"))
    plan = [
        {"net": net["name"], "pins": [[e["ref"], e["pin"]] for e in net["endpoints"]]}
        for net in ir["nets"]
        if net["kind"] != "noconnect"
    ]

    js = f"""const identity = {{ projectId: '{PROJECT_ID}', schematicName: '{SCHEMATIC}', pageName: '{PAGE}' }};
const PLAN = {json.dumps(plan, ensure_ascii=False)};

const ids = {{}}, geo = {{}};
const ensure = async (ref) => {{
  if (ids[ref]) return;
  const g = await eda.sch_SourcePrimitiveComponent.get({{ ...identity, designator: ref }});
  if (!g.ok) throw new Error('get ' + ref + ': ' + g.error.code);
  ids[ref] = g.value.primitiveId;
  const gg = await eda.sch_SourcePin.getGeometry({{ ...identity, primitiveId: ids[ref] }});
  if (!gg.ok) throw new Error('geometry ' + ref + ': ' + gg.error.code);
  const map = {{}};
  for (const p of gg.value) map[String(p.pinNumber)] = p;
  geo[ref] = map;
}};

// 左侧引脚：文字朝左（180）；右侧：朝右（0）；上下：竖直
const rotOf = (side) => {{
  if (side === 'left') return 180;
  if (side === 'right') return 0;
  if (side === 'top') return 90;
  return 270;
}};

const placed = [], failed = [];
for (const item of PLAN) {{
  for (const [ref, pin] of item.pins) {{
    try {{
      await ensure(ref);
      const p = geo[ref][String(pin)];
      if (!p) {{ failed.push({{ net: item.net, ref, pin, err: 'PIN_NOT_FOUND' }}); continue; }}
      const res = await eda.sch_SourcePrimitiveAttribute.addNetLabel({{
        ...identity, net: item.net, x: p.x, y: p.y, rotation: rotOf(p.side),
      }});
      if (res.ok) placed.push({{ net: item.net, ref, pin }});
      else failed.push({{ net: item.net, ref, pin, err: res.error && res.error.code, msg: res.error && res.error.message }});
    }} catch (e) {{
      failed.push({{ net: item.net, ref, pin, err: String(e && e.message || e) }});
    }}
  }}
}}
const persist = await eda.sch_SourceDocument.waitForPersistReady({{ projectId: identity.projectId, timeoutMs: 90000 }});
return {{ placed: placed.length, failed, persist: persist.ok ? 'ready' : 'fail' }};
"""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(js, encoding="utf-8")
    print(f"网络 {len(plan)} 个，端点 {sum(len(p['pins']) for p in plan)} 个 -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
