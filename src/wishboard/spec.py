"""规格层：一句愿望 -> 可验收的结构化规格。

原则：模型只负责填字段，缺什么必须空着并进 missing，由调用方决定"反问"还是中止。
这里不做任何猜测补全 —— 猜出来的规格会让后面整条链路跑偏。
"""

from __future__ import annotations

import json
from pathlib import Path

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class Acceptance(BaseModel):
    """一条可验收的要求：必须是能被量出来或看出来的句子。"""

    id: str
    statement: str
    metric: str | None = None
    target: str | None = None
    verify_by: str = "manual"  # manual / automated / simulation

    @field_validator("id")
    @classmethod
    def _id_shape(cls, value: str) -> str:
        if not value or not value.startswith("A"):
            raise ValueError("验收项 id 必须以 A 开头，例如 A1")
        return value


class DiffRequirement(BaseModel):
    name: str
    positive_net: str
    negative_net: str
    impedance_ohm: float | None = None


class WishSpec(BaseModel):
    """愿望的结构化结果。字段为空表示"还没问清"，不是默认值。"""

    title: str
    summary: str
    functions: list[str] = Field(default_factory=list)
    interfaces: list[str] = Field(default_factory=list)
    budget_cny: float | None = None
    board_mm: tuple[float, float] | None = None
    board_layers: int | None = None
    board_thickness_mm: float | None = None
    differential_pairs: list[DiffRequirement] = Field(default_factory=list)
    interface_sides: dict[str, Literal["top", "bottom", "left", "right"]] = Field(default_factory=dict)
    mounting_holes: int | None = None
    mounting_hole_mm: float | None = None
    mounting_hole_pad_mm: float | None = None
    acceptance: list[Acceptance] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)

    @field_validator("interface_sides", mode="before")
    @classmethod
    def _interface_sides_normalize(cls, value):
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ValueError("interface_sides 必须是 {接口关键词: top|bottom|left|right} 对象")
        out: dict[str, str] = {}
        for key, side in value.items():
            name = str(key).strip()
            pos = str(side).strip().lower()
            if not name:
                continue
            if pos not in ("top", "bottom", "left", "right"):
                raise ValueError(f"interface_sides[{name}] 方向无效：{side}")
            out[name] = pos
        return out

    @field_validator("mounting_holes")
    @classmethod
    def _mounting_count(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if not (0 <= value <= 16):
            raise ValueError("mounting_holes 数量需在 0..16")
        return value

    @field_validator("mounting_hole_mm", "mounting_hole_pad_mm")
    @classmethod
    def _mounting_size(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if value <= 0:
            raise ValueError("安装孔尺寸必须为正")
        return value

    @field_validator("board_mm")
    @classmethod
    def _board_positive(cls, value: tuple[float, float] | None) -> tuple[float, float] | None:
        if value is None:
            return None
        width, height = value
        if width <= 0 or height <= 0:
            raise ValueError("板框尺寸必须为正")
        return value

    @field_validator("acceptance")
    @classmethod
    def _acceptance_ids_unique(cls, value: list[Acceptance]) -> list[Acceptance]:
        seen = [item.id for item in value]
        duplicated = {item for item in seen if seen.count(item) > 1}
        if duplicated:
            raise ValueError(f"验收项 id 重复：{sorted(duplicated)}")
        return value

    @property
    def complete(self) -> bool:
        """没有缺项、且至少有一条可验收要求。"""
        return not self.missing and bool(self.acceptance)

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        return target

    @classmethod
    def load(cls, path: str | Path) -> WishSpec:
        return cls.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))
