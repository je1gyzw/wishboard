"""IR 器件名 → 库器件。决策逻辑与网络分离，便于离线单测。

匹配顺序（都要求"名字里包含查询词"或"查询词包含名字"，再按相似度排序）：
1. 归一化完全相等；
2. 前缀/包含匹配，按长度差与字面相似度打分；
3. 都不行就判为未匹配，并把最近的 3 个候选一起报出来——**不静默跳过**。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .ir import IR
from .library import search_batch


# 通用名 → 库里常见的通用器件名（可编辑；匹配不到时按封装再拼一次）
ALIASES = {
    "RES": ["Res_0805"],
    "CAP": ["CAP_0805"],
    "CONN-2P": ["PH2.0-2P"],
    "CONN-4P": ["XH2.54_4P_直插"],
    "USB-C-16P": ["TYPE-C16P"],
    "SW-SPDT": ["SS12D00"],
    "LED-RED": ["LED-0805"],
    "LED-GREEN": ["LED-0805"],
    "LED-WHITE": ["LED-0805"],
}

STOPWORDS = ("电阻", "电容", "芯片", "贴片", "connector", "resistor", "capacitor")


def normalize(text: str) -> str:
    """去掉常见前缀噪声与分隔符，便于比较。"""
    value = (text or "").lower().strip()
    value = re.sub(r"[\s_\-/]+", "", value)
    for word in STOPWORDS:
        value = value.replace(word, "")
    return value


def score(query: str, candidate: str) -> float:
    """0..1 的相似度；完全相等给 1.0。"""
    q, c = normalize(query), normalize(candidate)
    if not q or not c:
        return 0.0
    if q == c:
        return 1.0
    if c.startswith(q) or q.startswith(c):
        return 0.85 - abs(len(c) - len(q)) * 0.01
    if q in c or c in q:
        return 0.7 - abs(len(c) - len(q)) * 0.01
    # 字符重叠比例（粗粒度，够用就好）
    common = len(set(q) & set(c))
    return round(0.5 * common / max(len(set(q)), 1), 2)


@dataclass
class Resolution:
    ref: str
    part: str
    device: str | None = None
    footprint: str | None = None
    uuid: str | None = None
    library_uuid: str | None = None
    confidence: float = 0.0
    candidates: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.device) and self.confidence >= 0.7

    def as_dict(self) -> dict:
        return {
            "ref": self.ref, "part": self.part, "device": self.device, "footprint": self.footprint,
            "uuid": self.uuid, "libraryUuid": self.library_uuid, "confidence": round(self.confidence, 2),
            "candidates": self.candidates, "rejected": self.rejected, "ok": self.ok,
        }


FAMILY_PATTERNS = (
    (r"tssop", "tssop"),
    (r"ssop|soic|sop", "sop"),
    (r"qfn", "qfn"),
    (r"dfn", "dfn"),
    (r"sot", "sot"),
    (r"dip", "dip"),
    (r"bga", "bga"),
    (r"0805", "0805"),
    (r"0603", "0603"),
    (r"0402", "0402"),
    (r"usb", "usb"),
    (r"led", "led"),
)


def footprint_family(fp: str | None) -> str | None:
    """把封装名归到一个粗粒度族；认不出就返回 None（表示无法判断）。"""
    value = (fp or "").lower()
    for pattern, family in FAMILY_PATTERNS:
        if re.search(pattern, value):
            return family
    return None


def pin_count(fp: str | None) -> int | None:
    """从封装名里抽脚数，如 SOIC-8 / SOT-23-6 / TSSOP-14。"""
    value = (fp or "").lower()
    match = re.search(r"(?:soic|sop|tssop|ssop|qfn|sot|dip|bga|dfn)[-_a-z]*?[-_ ]?(\d{1,3})\b", value)
    if match:
        return int(match.group(1))
    match = re.search(r"[-_ ](\d{1,3})(?:$|[-_ ])", value)
    return int(match.group(1)) if match else None


def footprint_ok(ir_fp: str | None, lib_fp: str | None) -> bool | None:
    """True 兼容 / False 不兼容 / None 无法判断（不因此拒绝）。"""
    ir_fam, lib_fam = footprint_family(ir_fp), footprint_family(lib_fp)
    if ir_fam and lib_fam and ir_fam != lib_fam:
        return False
    ir_pins, lib_pins = pin_count(ir_fp), pin_count(lib_fp)
    if ir_pins and lib_pins and ir_pins != lib_pins:
        return False
    if ir_fam is None and ir_pins is None:
        return None
    return True


def query_variants(part: str, footprint: str | None) -> list[tuple[str, float]]:
    """为一个器件名生成若干检索词与"命中即高分"的加成。"""
    variants: list[tuple[str, float]] = []
    generic = part.upper() in ALIASES
    for alias in ALIASES.get(part.upper(), []):
        # 通用名（RES/CAP/SW-SPDT…）只认别名命中的具体器件；
        # 否则像 SWSPDT 这种"同名词"会把旋转编码器当成拨动开关。
        variants.append((alias, 1.0 if generic else 0.95))
    fp = (footprint or "").strip()
    if fp:
        variants.append((f"{part}-{fp}", 0.85))
        variants.append((f"{part} {fp}", 0.6))
    variants.append((part, -0.5 if generic else 0.0))
    seen, unique = set(), []
    for query, bonus in variants:
        key = query.lower()
        if key not in seen:
            seen.add(key)
            unique.append((query, bonus))
    return unique


def _effective(part: str, name: str, bonus: float) -> float:
    """别名/封装拼接命中，直接给对应置信度；否则按字面相似度。"""
    base = score(part, name)
    if bonus >= 0.85:
        return bonus
    return min(0.99, base + bonus * 0.3)


def best_match(part: str, candidates: list[dict], *, threshold: float = 0.7, bonus: float = 0.0) -> Resolution:
    scored = []
    for item in candidates or []:
        name = str(item.get("name") or "")
        scored.append((_effective(part, name, bonus), item))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    top = [str(item.get("name")) for _, item in scored[:3]]
    if scored and scored[0][0] >= threshold:
        _, best = scored[0]
        return Resolution(ref="", part=part, device=str(best.get("name")), footprint=str(best.get("footprint") or ""),
                          uuid=str(best.get("uuid") or ""), confidence=scored[0][0], candidates=top)
    return Resolution(ref="", part=part, confidence=scored[0][0] if scored else 0.0, candidates=top)


def resolve(ir: IR, *, session: str | None = None, search: dict | None = None, limit: int = 5) -> tuple[list[Resolution], dict]:
    """把 IR 的每个 part 匹配到库器件；search 可注入（单测用），否则走真机检索。"""
    variants: dict[str, list[tuple[str, float]]] = {
        comp.part: query_variants(comp.part, comp.footprint) for comp in ir.components
    }
    if search is None:
        queries = sorted({q for pairs in variants.values() for q, _ in pairs})
        search = search_batch(queries, session, limit=limit)
    results: list[Resolution] = []
    for comp in ir.components:
        scored: list[tuple[float, dict]] = []
        rejected: list[str] = []
        for query, bonus in variants[comp.part]:
            rows = search.get(query) or []
            if isinstance(rows, dict):
                continue
            for item in rows:
                name = str(item.get("name") or "")
                compat = footprint_ok(comp.footprint, str(item.get("footprint") or ""))
                if compat is False:
                    rejected.append(f"{name}({item.get('footprint')})")
                    continue
                scored.append((_effective(comp.part, name, bonus), item))
        if not scored:
            res = best_match(comp.part, [])
        else:
            scored.sort(key=lambda pair: pair[0], reverse=True)
            top = [str(item.get("name")) for _, item in scored[:3]]
            best_score, best = scored[0]
            if best_score >= 0.7:
                res = Resolution(ref="", part=comp.part, device=str(best.get("name")),
                                 footprint=str(best.get("footprint") or ""), uuid=str(best.get("uuid") or ""),
                                 library_uuid=str(best.get("libraryUuid") or ""), confidence=best_score, candidates=top)
            else:
                res = Resolution(ref="", part=comp.part, confidence=best_score, candidates=top)
                res.rejected = rejected[:3]
        res.ref = comp.ref
        results.append(res)
    summary = {
        "parts": len({c.part for c in ir.components}),
        "components": len(ir.components),
        "matched": sum(1 for r in results if r.ok),
        "unmatched": [
            {"ref": r.ref, "part": r.part, "confidence": round(r.confidence, 2),
             "candidates": r.candidates, "rejected": r.rejected}
            for r in results if not r.ok
        ],
    }
    # 同一器件被多种不同 part 命中：语义可能丢失（如三色 LED 落到同一型号）
    by_device: dict[str, set[str]] = {}
    for res in results:
        if res.device:
            by_device.setdefault(res.device, set()).add(res.part)
    warnings = [
        {"device": device, "parts": sorted(parts)}
        for device, parts in by_device.items() if len(parts) > 1
    ]
    summary["warnings"] = warnings
    summary["pass"] = not summary["unmatched"]
    return results, summary


def save(results: list[Resolution], summary: dict, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"summary": summary, "devices": [r.as_dict() for r in results]}
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target
