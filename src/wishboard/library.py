"""立创系统库检索：把 IR 里的通用器件名查成真实库器件。

一次 invoke 批量查多个名字，避免每个器件一次往返。
只做检索与字段整理，不做匹配决策（决策在 mapping.py，可离线单测）。
"""

from __future__ import annotations

import json

from .eda import run_invoke

SEARCH_JS = """
const SYS = await eda.lib_LibrariesList.getSystemLibraryUuid();
const QUERIES = __QUERIES__;
const LIMIT = __LIMIT__;
const CONC = __CONC__;
const out = {};
let next = 0;
async function one(q) {
  try {
    const rows = await eda.lib_Device.search(q, SYS) || [];
    out[q] = rows.slice(0, LIMIT).map(function (d) {
      return {
        name: d.name,
        footprint: d.footprintName,
        symbol: d.symbolName,
        uuid: d.uuid,
        libraryUuid: d.libraryUuid,
        supplierPart: (d.otherProperty && (d.otherProperty['Supplier Part'] || d.otherProperty['LCSC Part'])) || null,
        description: d.description || null,
      };
    });
  } catch (e) { out[q] = { error: String(e && e.message || e).slice(0, 120) }; }
}
async function worker() {
  while (true) {
    const i = next++;
    if (i >= QUERIES.length) break;
    await one(QUERIES[i]);
  }
}
const n = Math.max(1, Math.min(CONC, QUERIES.length));
await Promise.all(Array.from({ length: n }, function () { return worker(); }));
return out;
"""


def search_batch(queries: list[str], session: str | None = None, *, limit: int = 5,
                 concurrency: int = 4, timeout_ms: int = 300_000) -> dict:
    """并行查询多个器件名（JS worker 池并发调用 eda.lib_Device.search）；返回 {查询词: [候选器件...]}。"""
    unique = sorted({q.strip() for q in queries if q and q.strip()})
    if not unique:
        return {}
    code = (SEARCH_JS.replace("__QUERIES__", json.dumps(unique, ensure_ascii=False))
            .replace("__LIMIT__", str(limit)).replace("__CONC__", str(max(1, int(concurrency)))))
    return run_invoke(session, code, timeout_ms=timeout_ms) or {}
