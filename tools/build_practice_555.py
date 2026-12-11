"""生成练习案例 practice-555 的 spec / parts / ir。

电路：锂电池供电 + Type-C 充电的 555 呼吸灯
- 充电：TP4056 线性充电，PROG=1.2k 约 1A，Type-C 两个 CC 各 5.1k 下拉
- 电池：自带保护板的电芯（本板不做 DW01+8205 保护电路，见 limits）
- 呼吸：U1 慢速振荡 -> RC 积分成三角波 -> 送到 U2 的 CONT(pin5) 调占空比，U2 快速 PWM 驱动 LED

用法：python tools/build_practice_555.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wishboard.ir import Component, Endpoint, IR, Net  # noqa: E402
from wishboard.parts import Bom, BomRow  # noqa: E402
from wishboard.spec import Acceptance, WishSpec  # noqa: E402

OUT = ROOT / "cases" / "practice-555"

# ref: (器件名, 封装, 值)
PARTS: dict[str, tuple[str, str, str]] = {
    "J1": ("USB-C-16P", "USB-C-SMD-16P", "Type-C 母座"),
    "J2": ("BAT-CONN-2P", "PH2.0-2P", "锂电池接口"),
    "SW1": ("SW-SPDT", "SW-SPDT-SMD", "电源开关"),
    "U1": ("TLC555", "SOP-8", "低功耗 CMOS 555（慢速振荡）"),
    "U2": ("TLC555", "SOP-8", "低功耗 CMOS 555（PWM 驱动）"),
    "U3": ("TP4056", "SOP-8-EP", "单节锂电线性充电"),
    "R1": ("RES", "R0805", "100k"),
    "R2": ("RES", "R0805", "100k"),
    "R3": ("RES", "R0805", "10k"),
    "R5": ("RES", "R0805", "10k"),
    "R6": ("RES", "R0805", "1k"),
    "R7": ("RES", "R0805", "220R"),
    "R8": ("RES", "R0805", "1.2k"),
    "R9": ("RES", "R0805", "5.1k"),
    "R10": ("RES", "R0805", "5.1k"),
    "R11": ("RES", "R0805", "1k"),
    "R12": ("RES", "R0805", "1k"),
    "C1": ("CAP", "C0805", "10uF/16V"),
    "C2": ("CAP", "C0805", "10uF/16V"),
    "C3": ("CAP", "C0805", "100nF"),
    "C4": ("CAP", "C0805", "10uF/16V"),
    "C5": ("CAP", "C0805", "100nF"),
    "C6": ("CAP", "C0805", "10uF/16V"),
    "C7": ("CAP", "C0805", "100nF"),
    "D1": ("LED", "LED0805", "呼吸灯（暖白）"),
    "D2": ("LED", "LED0805", "充电指示（红）"),
    "D3": ("LED", "LED0805", "充满指示（绿）"),
}

# 网络名: (类型, [端点...])
NETS: dict[str, tuple[str, list[tuple[str, str]]]] = {
    # USB-C 16P 的 VBUS/GND 是复合焊盘名（A4B9/B4A9、A1B12/B1A12），CC 是 A5/B5
    "VBUS": ("power", [("J1", "A4B9"), ("J1", "B4A9"), ("U3", "4"), ("U3", "8"), ("C4", "1"), ("C5", "1"),
                       ("R11", "1"), ("R12", "1")]),
    "GND": ("ground", [("J1", "A1B12"), ("J1", "B1A12"), ("J2", "2"), ("U3", "1"), ("U3", "3"), ("U3", "9"),
                       ("C4", "2"), ("C5", "2"), ("C6", "2"), ("C1", "2"), ("C2", "2"), ("C3", "2"), ("C7", "2"),
                       ("D1", "1"), ("R8", "2"), ("R9", "2"), ("R10", "2")]),
    "CC1_SINK": ("signal", [("J1", "A5"), ("R9", "1")]),
    "CC2_SINK": ("signal", [("J1", "B5"), ("R10", "1")]),
    "BAT_P": ("power", [("J2", "1"), ("U3", "5"), ("C6", "1"), ("SW1", "2")]),
    "VCC": ("power", [("SW1", "1"), ("U1", "4"), ("U1", "8"), ("U2", "4"), ("U2", "8"), ("R1", "1"), ("R5", "1")]),
    "PROG": ("signal", [("U3", "2"), ("R8", "1")]),
    # 符号实测：LED 的 pin1 = K（阴极），pin2 = A（阳极）
    "CHRG_LED_A": ("signal", [("R11", "2"), ("D2", "2")]),
    "CHRG": ("signal", [("D2", "1"), ("U3", "7")]),
    "STDBY_LED_A": ("signal", [("R12", "2"), ("D3", "2")]),
    "STDBY": ("signal", [("D3", "1"), ("U3", "6")]),
    "U1_DISCH": ("signal", [("U1", "7"), ("R1", "2"), ("R2", "1")]),
    "U1_TIMING": ("signal", [("U1", "2"), ("U1", "6"), ("R2", "2"), ("C1", "1")]),
    "U1_CONT": ("signal", [("U1", "5"), ("C7", "1")]),
    "U1_OUT": ("signal", [("U1", "3"), ("R3", "1")]),
    "RAMP": ("signal", [("R3", "2"), ("C2", "1"), ("U2", "5")]),
    "U2_DISCH": ("signal", [("U2", "7"), ("R5", "2"), ("R6", "1")]),
    "U2_TIMING": ("signal", [("U2", "2"), ("U2", "6"), ("R6", "2"), ("C3", "1")]),
    "U2_OUT": ("signal", [("U2", "3"), ("R7", "1")]),
    "LED_A": ("signal", [("R7", "2"), ("D1", "2")]),
    "NC_SW1_3": ("noconnect", [("SW1", "3")]),
}


def build_ir() -> IR:
    components = [
        Component(ref=ref, part=part, footprint=footprint, value=value)
        for ref, (part, footprint, value) in PARTS.items()
    ]
    nets = [
        Net(name=name, kind=kind, endpoints=[Endpoint(ref=ref, pin=pin) for ref, pin in endpoints])
        for name, (kind, endpoints) in NETS.items()
    ]
    return IR(project="practice-555", board_mm=(40.0, 30.0), components=components, nets=nets)


def build_spec() -> WishSpec:
    return WishSpec(
        title="锂电池供电的 555 呼吸灯板",
        summary="Type-C 充电、单节锂电供电的双 555 呼吸灯练习板",
        functions=[
            "Type-C 5V 输入，5.1k CC 下拉申请 5V/500mA",
            "TP4056 恒流恒压给单节锂电充电，PROG=1.2k 约 1A",
            "开关机：拨动开关切断 555 供电",
            "双 555 呼吸：慢速振荡经 RC 积分调制快速 PWM 占空比",
            "充电中/充满两颗指示 LED",
        ],
        interfaces=["USB-C (充电输入)", "PH2.0 锂电池接口"],
        budget_cny=15.0,
        board_mm=(40.0, 30.0),
        acceptance=[
            Acceptance(id="A1", statement="插 Type-C 后 CHRG 红灯亮，充满后 STDBY 绿灯亮", verify_by="manual"),
            Acceptance(id="A2", statement="电池电压 3.7V 时 VCC 测到电池电压（开关闭合）", metric="VCC", target="3.0-4.2V", verify_by="manual"),
            Acceptance(id="A3", statement="开关闭合后呼吸灯以约 0.5Hz 周期渐亮渐暗", metric="呼吸周期", target="1.5-3.0s", verify_by="manual"),
            Acceptance(id="A4", statement="U1 输出方波频率落在 0.4-0.7Hz", metric="f_U1", target="0.4-0.7Hz", verify_by="simulation"),
            Acceptance(id="A5", statement="U2 PWM 频率落在 1-2kHz", metric="f_U2", target="1-2kHz", verify_by="simulation"),
        ],
        missing=[],
    )


def build_bom() -> Bom:
    qty: dict[str, int] = {}
    for ref in PARTS:
        key = ref.rstrip("0123456789")
        qty[key] = qty.get(key, 0) + 1
    rows = []
    for ref, (part, footprint, value) in PARTS.items():
        rows.append(BomRow(ref=ref, lcsc="C000000", name=f"{part} {value}", footprint=footprint, qty=1,
                           note="料号待选型步骤确认"))
    return Bom(rows=rows)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    ir = build_ir()
    issues = ir.check()
    if issues:
        print(f"IR 自检失败（{len(issues)} 项）：")
        for issue in issues:
            print("  -", issue)
        return 1
    ir.save(OUT / "ir.json")
    build_spec().save(OUT / "spec.json")
    build_bom().save(OUT / "parts.json")
    print("IR 自检通过：", ir.stats())
    print("已写出：", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
