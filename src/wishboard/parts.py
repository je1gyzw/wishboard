"""选型层：BOM 的表示与自检。

价格是外部市场数据，工具不猜：没有就是 None，由人提供 prices.json 后合并。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

LCSC_PATTERN = re.compile(r"^C\d+$")


class BomRow(BaseModel):
    ref: str
    lcsc: str
    name: str
    footprint: str
    qty: int = 1
    unit_price_cny: float | None = None
    note: str | None = None

    @field_validator("lcsc")
    @classmethod
    def _lcsc_shape(cls, value: str) -> str:
        if not LCSC_PATTERN.match(value):
            raise ValueError(f"料号应形如 C12345，实际是 {value!r}")
        return value

    @field_validator("qty")
    @classmethod
    def _qty_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("数量至少为 1")
        return value


class Bom(BaseModel):
    rows: list[BomRow] = Field(default_factory=list)

    @field_validator("rows")
    @classmethod
    def _refs_unique(cls, value: list[BomRow]) -> list[BomRow]:
        seen = [row.ref for row in value]
        duplicated = {ref for ref in seen if seen.count(ref) > 1}
        if duplicated:
            raise ValueError(f"位号重复：{sorted(duplicated)}")
        return value

    @property
    def refs(self) -> set[str]:
        return {row.ref for row in self.rows}

    @property
    def total_qty(self) -> int:
        return sum(row.qty for row in self.rows)

    def total_price(self) -> float | None:
        """所有行都有单价时返回总价，否则 None（不拿缺价当 0）。"""
        if any(row.unit_price_cny is None for row in self.rows):
            return None
        return round(sum((row.unit_price_cny or 0.0) * row.qty for row in self.rows), 4)

    def missing_price(self) -> list[str]:
        return [row.lcsc for row in self.rows if row.unit_price_cny is None]

    def with_prices(self, prices: dict[str, float]) -> Bom:
        """用人工提供的价格表补齐单价；表里没有的保持 None。"""
        rows = [
            row.model_copy(update={"unit_price_cny": prices[row.lcsc]})
            if row.unit_price_cny is None and row.lcsc in prices
            else row
            for row in self.rows
        ]
        return Bom(rows=rows)

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        return target

    @classmethod
    def load(cls, path: str | Path) -> Bom:
        return cls.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))


def load_prices(path: str | Path) -> dict[str, float]:
    """读人工维护的价格表，形如 {"C165948": 0.12}。文件不存在就是空表。"""
    file = Path(path)
    if not file.exists():
        return {}
    raw = json.loads(file.read_text(encoding="utf-8"))
    return {str(k): float(v) for k, v in raw.items()}
