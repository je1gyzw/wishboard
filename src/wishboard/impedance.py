"""差分阻抗设计估算：给定叠层模型求 100Ω 差分微带线宽/间距。

重要：EDA 无阻抗求解/校验接口；这里是基于 Hammerstad 单端微带公式 +
边耦合差分近似式的设计阶段计算，结果依赖 eda.json 的 stackupModel 参数，
必须由板厂按实际叠层复核/管控，不能当作实测阻抗。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from .ir import IR

DEFAULT_TOLERANCE = 5.0


def microstrip_diff_impedance(width_mil: float, gap_mil: float, height_mil: float, er: float, copper_mil: float) -> float:
    """近似计算外层差分微带线差分阻抗（Ω）。"""
    if width_mil <= 0 or gap_mil <= 0 or height_mil <= 0 or er <= 0 or copper_mil <= 0:
        raise ValueError("线宽/间距/介质厚度/Er/铜厚必须为正")
    z0 = 87.0 / math.sqrt(er + 1.41) * math.log(5.98 * height_mil / (0.8 * width_mil + copper_mil))
    return 2.0 * z0 * (1.0 - 0.48 * math.exp(-0.96 * gap_mil / height_mil))


def solve_diff_width(
    target_ohm: float,
    *,
    height_mil: float,
    er: float,
    copper_mil: float,
    gap_mil: float,
    width_min_mil: float = 4.0,
    width_max_mil: float = 40.0,
    tolerance_ohm: float = 0.5,
) -> tuple[float, float]:
    """在给定间距/叠层下二分求满足目标阻抗的线宽，返回 (宽度, 实际估算阻抗)。"""
    lo, hi = float(width_min_mil), float(width_max_mil)
    z_lo = microstrip_diff_impedance(lo, gap_mil, height_mil, er, copper_mil)
    z_hi = microstrip_diff_impedance(hi, gap_mil, height_mil, er, copper_mil)
    if not (min(z_lo, z_hi) - tolerance_ohm <= target_ohm <= max(z_lo, z_hi) + tolerance_ohm):
        raise ValueError(f"线宽范围 {lo}..{hi} mil 无法达到 {target_ohm}Ω（约 {z_lo:.1f}..{z_hi:.1f}Ω）")
    # 阻抗随线宽增大而减小
    for _ in range(80):
        mid = (lo + hi) / 2.0
        z = microstrip_diff_impedance(mid, gap_mil, height_mil, er, copper_mil)
        if abs(z - target_ohm) <= tolerance_ohm:
            return round(mid, 3), round(z, 3)
        if z > target_ohm:
            lo = mid
        else:
            hi = mid
    mid = (lo + hi) / 2.0
    return round(mid, 3), round(microstrip_diff_impedance(mid, gap_mil, height_mil, er, copper_mil), 3)


def _stackup_model(case: Path) -> dict | None:
    config = case / "eda.json"
    if not config.exists():
        return None
    try:
        raw = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    model = raw.get("stackupModel") if isinstance(raw, dict) else None
    if not isinstance(model, dict):
        return None
    try:
        height = float(model.get("dielectricHeightMil"))
        er = float(model.get("er"))
        copper = float(model.get("copperThicknessMil"))
        gap = float(model.get("gapMil"))
    except (TypeError, ValueError):
        return None
    if min(height, er, copper, gap) <= 0:
        return None
    out = dict(model)
    out.update({
        "dielectricHeightMil": height,
        "er": er,
        "copperThicknessMil": copper,
        "gapMil": gap,
        "defaultTargetOhm": float(model.get("defaultTargetOhm") or 100.0),
        "toleranceOhm": float(model.get("toleranceOhm") or DEFAULT_TOLERANCE),
    })
    return out


def design(case_dir: str | Path) -> dict | None:
    """读取 eda.json stackupModel 与 IR differential_pairs，给出每对线宽/间距与估算阻抗。"""
    case = Path(case_dir).resolve()
    model = _stackup_model(case)
    if model is None:
        return None
    ir_path = case / "ir.json"
    if not ir_path.exists():
        return None
    try:
        ir = IR.load(ir_path)
    except Exception:  # noqa: BLE001
        return None
    cache: dict[tuple[float, float | None, float], tuple[float, float]] = {}
    pairs: list[dict] = []
    for pair in ir.differential_pairs:
        target = float(pair.impedance_ohm or model["defaultTargetOhm"])
        if pair.width_mil and pair.gap_mil:
            width = float(pair.width_mil)
            gap = float(pair.gap_mil)
            z = microstrip_diff_impedance(width, gap, model["dielectricHeightMil"], model["er"], model["copperThicknessMil"])
        else:
            gap = float(pair.gap_mil or model["gapMil"])
            key = (target, pair.gap_mil, gap)
            if key not in cache:
                cache[key] = solve_diff_width(
                    target, height_mil=model["dielectricHeightMil"], er=model["er"],
                    copper_mil=model["copperThicknessMil"], gap_mil=gap,
                    width_min_mil=float(model.get("widthMinMil") or 4.0),
                    width_max_mil=float(model.get("widthMaxMil") or 40.0),
                )
            width, z = cache[key]
            if pair.width_mil:
                width = float(pair.width_mil)
                z = microstrip_diff_impedance(width, gap, model["dielectricHeightMil"], model["er"], model["copperThicknessMil"])
        pairs.append({
            "name": pair.name,
            "positive": pair.positive_net,
            "negative": pair.negative_net,
            "targetOhm": target,
            "widthMil": round(width, 3),
            "gapMil": round(gap, 3),
            "estimatedOhm": round(z, 3),
            "withinTolerance": abs(z - target) <= model["toleranceOhm"],
        })
    return {
        "model": {
            "name": str(model.get("name") or "custom"),
            "dielectricHeightMil": model["dielectricHeightMil"],
            "er": model["er"],
            "copperThicknessMil": model["copperThicknessMil"],
            "gapMil": model["gapMil"],
            "toleranceOhm": model["toleranceOhm"],
        },
        "formula": "Hammerstad microstrip + edge-coupled differential approximation",
        "pairs": pairs,
        "note": "设计阶段估算；需由板厂按实际叠层复核与阻抗测试，非 EDA 求解/实测",
    }
