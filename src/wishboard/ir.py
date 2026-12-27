"""设计层：IR（中间表示）。

IR 是"要画成什么"的唯一事实来源：器件清单 + 网络表 + 板框。
模型只产出 IR，由确定性代码把它翻译成 CLI 调用 —— 这样每一步都能断言、能回放、能定位到引脚。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

NetKind = Literal["signal", "power", "ground", "noconnect"]
EdgeSide = Literal["top", "bottom", "left", "right"]


@dataclass(frozen=True)
class Issue:
    """一条具体的问题：说清是哪张网、哪个位号、哪个引脚。"""

    code: str
    message: str
    where: str = ""

    def __str__(self) -> str:
        suffix = f" [{self.where}]" if self.where else ""
        return f"{self.code}: {self.message}{suffix}"


class IrError(ValueError):
    """IR 自检不通过。一次带出全部问题，不要只报第一条。"""

    def __init__(self, issues: list[Issue]) -> None:
        self.issues = issues
        joined = "\n".join(f"  - {issue}" for issue in issues)
        super().__init__(f"IR 自检失败（{len(issues)} 项）：\n{joined}")


class Component(BaseModel):
    ref: str
    part: str
    footprint: str
    lcsc: str | None = None
    value: str | None = None
    note: str | None = None
    edge: EdgeSide | None = None
    rotation: float | None = None

    @field_validator("ref", "part", "footprint")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("不能为空")
        return value.strip()


class Endpoint(BaseModel):
    ref: str
    pin: str


class Net(BaseModel):
    name: str
    endpoints: list[Endpoint] = Field(default_factory=list)
    kind: NetKind = "signal"


class DifferentialPair(BaseModel):
    """差分对声明：网络名必须存在于 nets 中。"""

    name: str
    positive_net: str
    negative_net: str
    impedance_ohm: float | None = None
    width_mil: float | None = None
    gap_mil: float | None = None
    guard_mil: float | None = None
    note: str | None = None


class MountingHole(BaseModel):
    """机械安装孔声明；未给坐标时由布局规划器在板角自动落位并避让器件。"""

    hole_mm: float = 3.2
    pad_mm: float = 5.8
    x_mm: float | None = None
    y_mm: float | None = None
    net: str | None = None
    pad_number: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> "MountingHole":
        if self.hole_mm <= 0 or self.pad_mm <= 0:
            raise ValueError("安装孔孔径/焊环直径必须为正")
        if self.pad_mm <= self.hole_mm:
            raise ValueError("安装孔焊环直径必须大于孔径")
        if (self.x_mm is None) != (self.y_mm is None):
            raise ValueError("安装孔坐标 x_mm 与 y_mm 必须同时给出或同时省略")
        return self


class IR(BaseModel):
    project: str
    board_mm: tuple[float, float]
    components: list[Component] = Field(default_factory=list)
    nets: list[Net] = Field(default_factory=list)
    board_layers: int | None = None
    board_thickness_mm: float | None = None
    differential_pairs: list[DifferentialPair] = Field(default_factory=list)
    mounting_holes: list[MountingHole] = Field(default_factory=list)

    @field_validator("board_mm")
    @classmethod
    def _board_positive(cls, value: tuple[float, float]) -> tuple[float, float]:
        width, height = value
        if width <= 0 or height <= 0:
            raise ValueError("板框尺寸必须为正")
        return value

    def check(self) -> list[Issue]:
        """结构性自检：不联网、不需要 EDA，纯逻辑就能判的部分。"""
        issues: list[Issue] = []
        refs = [item.ref for item in self.components]

        duplicated_refs = {ref for ref in refs if refs.count(ref) > 1}
        for ref in sorted(duplicated_refs):
            issues.append(Issue("DUPLICATE_REF", f"位号重复：{ref}", ref))

        known = set(refs)
        net_names = [net.name for net in self.nets]
        duplicated_nets = {name for name in net_names if net_names.count(name) > 1}
        for name in sorted(duplicated_nets):
            issues.append(Issue("DUPLICATE_NET", f"网络名重复：{name}", name))

        for net in self.nets:
            pins = [(endpoint.ref, endpoint.pin) for endpoint in net.endpoints]
            for ref, pin in pins:
                if ref not in known:
                    issues.append(
                        Issue("UNKNOWN_REF", f"网络 {net.name} 引用了不存在的器件 {ref}", f"{net.name}/{ref}.{pin}")
                    )
            duplicated_pins = {pin for pin in pins if pins.count(pin) > 1}
            for ref, pin in sorted(duplicated_pins):
                issues.append(
                    Issue("DUPLICATE_PIN", f"同一引脚在网络 {net.name} 里出现多次", f"{net.name}/{ref}.{pin}")
                )

            if net.kind == "noconnect":
                if len(pins) != 1:
                    issues.append(
                        Issue("NC_ARITY", f"悬空标记必须且只能有 1 个端点，实际 {len(pins)} 个", net.name)
                    )
            elif len(pins) < 2:
                issues.append(
                    Issue("NET_ARITY", f"网络 {net.name} 只有 {len(pins)} 个端点，单端网络无法连通", net.name)
                )

        for net in self.nets:
            if net.kind in ("power", "ground") and len(net.endpoints) < 2:
                issues.append(
                    Issue("POWER_ARITY", f"电源/地网络 {net.name} 至少要有 2 个端点", net.name)
                )

        # 同一引脚出现在两条网络里：单看每条网都合法，但合起来是矛盾网表
        seen: dict[tuple[str, str], str] = {}
        for net in self.nets:
            for endpoint in net.endpoints:
                key = (endpoint.ref, endpoint.pin)
                if key in seen and seen[key] != net.name:
                    issues.append(
                        Issue(
                            "PIN_IN_MULTIPLE_NETS",
                            f"同一引脚同时属于 {seen[key]} 和 {net.name}",
                            f"{endpoint.ref}.{endpoint.pin}",
                        )
                    )
                seen.setdefault(key, net.name)

        connected_refs = {endpoint.ref for net in self.nets for endpoint in net.endpoints}
        for item in self.components:
            if item.ref not in connected_refs:
                issues.append(Issue("ORPHAN_COMPONENT", "器件没有接到任何网络（真悬空请显式标 noconnect）", item.ref))

        if self.board_layers is not None and not (2 <= self.board_layers <= 6):
            issues.append(Issue("BOARD_LAYERS", f"铜层数 {self.board_layers} 超出支持范围 2..6", "board_layers"))
        if self.board_thickness_mm is not None and not (0.4 <= self.board_thickness_mm <= 5.0):
            issues.append(Issue("BOARD_THICKNESS", f"板厚 {self.board_thickness_mm} mm 不合理", "board_thickness_mm"))

        net_map = {net.name: net for net in self.nets}
        hole_numbers: set[str] = set()
        width_mm, height_mm = self.board_mm
        for idx, hole in enumerate(self.mounting_holes, start=1):
            number = str(hole.pad_number or f"MH{idx}")
            if number in hole_numbers:
                issues.append(Issue("MOUNTING_HOLE_DUPLICATE", f"安装孔编号重复：{number}", number))
            hole_numbers.add(number)
            if hole.x_mm is not None and hole.y_mm is not None:
                if not (0 <= hole.x_mm <= width_mm and 0 <= hole.y_mm <= height_mm):
                    issues.append(Issue("MOUNTING_HOLE_OUT_OF_BOARD", f"安装孔 {number} 坐标超出板框", number))
            if hole.net and hole.net not in net_map:
                issues.append(Issue("MOUNTING_HOLE_NET", f"安装孔 {number} 引用了不存在的网络 {hole.net}", number))
        pair_names: set[str] = set()
        used_pair_nets: dict[str, str] = {}
        for pair in self.differential_pairs:
            if not pair.name.strip():
                issues.append(Issue("DIFF_PAIR_NAME", "差分对名不能为空", "differential_pairs"))
            if pair.name in pair_names:
                issues.append(Issue("DIFF_PAIR_DUPLICATE", f"差分对名重复：{pair.name}", pair.name))
            pair_names.add(pair.name)
            if pair.positive_net == pair.negative_net:
                issues.append(Issue("DIFF_PAIR_SAME_NET", f"差分对 {pair.name} 正负网络相同", pair.name))
            for side, net_name in (("P", pair.positive_net), ("N", pair.negative_net)):
                net = net_map.get(net_name)
                if net is None:
                    issues.append(Issue("DIFF_PAIR_UNKNOWN_NET", f"差分对 {pair.name} 引用了不存在的网络 {net_name}", pair.name))
                    continue
                if net.kind != "signal":
                    issues.append(Issue("DIFF_PAIR_NET_KIND", f"差分对 {pair.name} 的网络 {net_name} 不是 signal 类型", pair.name))
                if net_name in used_pair_nets:
                    issues.append(Issue("DIFF_PAIR_NET_REUSED", f"网络 {net_name} 同时属于差分对 {used_pair_nets[net_name]} 和 {pair.name}", pair.name))
                else:
                    used_pair_nets[net_name] = pair.name
                if net_name == pair.positive_net and len(net.endpoints) < 2:
                    issues.append(Issue("DIFF_PAIR_ARITY", f"差分网络 {net_name} 端点不足", pair.name))

        return issues

    def assert_valid(self) -> None:
        issues = self.check()
        if issues:
            raise IrError(issues)

    def stats(self) -> dict[str, int]:
        return {
            "components": len(self.components),
            "nets": len(self.nets),
            "endpoints": sum(len(net.endpoints) for net in self.nets),
            "power_nets": sum(1 for net in self.nets if net.kind in ("power", "ground")),
        }

    def pins_of(self, ref: str) -> list[str]:
        return sorted({e.pin for net in self.nets for e in net.endpoints if e.ref == ref})

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        return target

    @classmethod
    def load(cls, path: str | Path) -> IR:
        return cls.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))
