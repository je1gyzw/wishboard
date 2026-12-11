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
const out = {};
for (const q of QUERIES) {
  try {
    const rows = await eda.lib_Device.search(q, SYS) || [];
    out[q] = rows.slice(0, LIMIT).map(function (d) {
      var dev = null;
      try { dev = d.symbol ? d.symbol.displayTitle : null; } catch (e) {}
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
return out;
"""


def search_batch(queries: list[str], session: str | None = None, *, limit: int = 5, timeout_ms: int = 300_000) -> dict:
    """返回 {查询词: [候选器件...]}；失败的查询给 {"error": ...}。"""
    unique = sorted({q.strip() for q in queries if q and q.strip()})
    if not unique:
        return {}
    code = SEARCH_JS.replace("__QUERIES__", json.dumps(unique, ensure_ascii=False)).replace("__LIMIT__", str(limit))
    return run_invoke(session, code, timeout_ms=timeout_ms) or {}
