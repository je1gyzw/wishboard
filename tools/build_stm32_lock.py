"""STM32F030F4P6 电子密码锁（课设级）。

功能：4 键输入 + OLED(I2C, 软件模拟) 显示 + 继电器开锁 + 密码存内置 Flash + CH340 串口通信。
引脚按 2026-12-11 在 4.1.126 上实测的符号写，不是照 datasheet 猜的。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wishboard.ir import Component, Endpoint, IR, Net  # noqa: E402
from wishboard.parts import Bom, BomRow  # noqa: E402
from wishboard.spec import Acceptance, WishSpec  # noqa: E402

OUT = ROOT / "cases" / "stm32-lock"

PARTS: dict[str, tuple[str, str, str]] = {
    "J1": ("TYPE-C16P", "USB-C-SMD_C9900295942", "USB-C 供电与串口"),
    "U1": ("STM32F030F4P6", "TSSOP-20", "主控"),
    "U2": ("CH340C", "SOP-16", "USB 转串口"),
    "U3": ("AMS1117-3.3", "SOT-223", "3.3V LDO"),
    "K1": ("SRD-05VDC-SL-C", "RELAY-TH_SRD-XXVDC-XL-C", "5V 继电器"),
    "Q1": ("S8050", "SOT-23", "继电器驱动"),
    "D1": ("1N4148", "SOD-123", "续流二极管"),
    "J2": ("XH2.54_4P_直插", "CONN-TH_4P-P2.50", "OLED 接口"),
    "J3": ("XH2.54_4P_直插", "CONN-TH_4P-P2.50", "SWD 调试口"),
    "J4": ("KF2EDGK-5.08-2P", "CONN-TH_2P-P5.08", "锁体接线端子"),
    "SW1": ("TS24C351006B", "SW-SMD_TS24C351006B", "按键 1"),
    "SW2": ("TS24C351006B", "SW-SMD_TS24C351006B", "按键 2"),
    "SW3": ("TS24C351006B", "SW-SMD_TS24C351006B", "按键 3"),
    "SW4": ("TS24C351006B", "SW-SMD_TS24C351006B", "按键 4"),
    "LED1": ("KO-0805_C9900066563", "LED0805-RD", "电源指示"),
    "R1": ("Res_0805", "R0805", "5.1k CC1"),
    "R2": ("Res_0805", "R0805", "5.1k CC2"),
    "R3": ("Res_0805", "R0805", "10k BOOT0 下拉"),
    "R4": ("Res_0805", "R0805", "10k NRST 上拉"),
    "R5": ("Res_0805", "R0805", "1k 基极电阻"),
    "R6": ("Res_0805", "R0805", "4.7k SCL 上拉"),
    "R7": ("Res_0805", "R0805", "4.7k SDA 上拉"),
    "R8": ("Res_0805", "R0805", "1k LED 限流"),
    "C1": ("CAP_0805", "C0805", "10uF 输入"),
    "C2": ("CAP_0805", "C0805", "10uF 输出"),
    "C3": ("CAP_0805", "C0805", "100nF 输出"),
    "C4": ("CAP_0805", "C0805", "100nF CH340 V3"),
    "C5": ("CAP_0805", "C0805", "100nF NRST"),
    "C6": ("CAP_0805", "C0805", "100nF VDD 去耦"),
}

# 网络名刻意压到 <=5 字符：原理图标签是水平文本，长了会压到相邻引脚
NETS: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "VBUS": ("power", [("J1", "A4"), ("J1", "A9"), ("J1", "B4"), ("J1", "B9"), ("C1", "1"),
                       ("U3", "3"), ("U2", "16"), ("K1", "2"), ("D1", "1")]),
    "GND": ("ground", [("J1", "A1"), ("J1", "A12"), ("J1", "B1"), ("J1", "B12"), ("C1", "2"),
                       ("U3", "1"), ("C2", "2"), ("C3", "2"), ("C4", "2"), ("C5", "2"), ("C6", "2"),
                       ("U1", "15"), ("U2", "1"), ("Q1", "2"), ("J2", "2"), ("J3", "4"),
                       ("SW1", "3"), ("SW2", "3"), ("SW3", "3"), ("SW4", "3"),
                       ("R1", "2"), ("R2", "2"), ("R3", "2"), ("LED1", "1")]),
    "V33": ("power", [("U3", "2"), ("U3", "4"), ("C2", "1"), ("C3", "1"), ("C6", "1"),
                      ("U1", "16"), ("U1", "5"), ("R4", "2"), ("R6", "1"), ("R7", "1"),
                      ("R8", "1"), ("J2", "1"), ("J3", "1")]),
    "CC1": ("signal", [("J1", "A5"), ("R1", "1")]),
    "CC2": ("signal", [("J1", "B5"), ("R2", "1")]),
    "UDP": ("signal", [("J1", "A6"), ("J1", "B6"), ("U2", "5")]),
    "UDM": ("signal", [("J1", "A7"), ("J1", "B7"), ("U2", "6")]),
    "UTX": ("signal", [("U1", "17"), ("U2", "3")]),
    "URX": ("signal", [("U1", "18"), ("U2", "2")]),
    "V3U": ("signal", [("U2", "4"), ("C4", "1")]),
    "SCL": ("signal", [("U1", "11"), ("J2", "3"), ("R6", "2")]),
    "SDA": ("signal", [("U1", "12"), ("J2", "4"), ("R7", "2")]),
    "K1": ("signal", [("U1", "6"), ("SW1", "1")]),
    "K2": ("signal", [("U1", "7"), ("SW2", "1")]),
    "K3": ("signal", [("U1", "8"), ("SW3", "1")]),
    "K4": ("signal", [("U1", "9"), ("SW4", "1")]),
    "RLY": ("signal", [("U1", "10"), ("R5", "1")]),
    "QB": ("signal", [("R5", "2"), ("Q1", "1")]),
    "COIL": ("signal", [("Q1", "3"), ("K1", "1"), ("D1", "2")]),
    "COM": ("signal", [("K1", "3"), ("J4", "1")]),
    "NO": ("signal", [("K1", "4"), ("J4", "2")]),
    "BOOT": ("signal", [("U1", "1"), ("R3", "1")]),
    "RST": ("signal", [("U1", "4"), ("R4", "1"), ("C5", "1")]),
    "SWD": ("signal", [("U1", "19"), ("J3", "2")]),
    "SWC": ("signal", [("U1", "20"), ("J3", "3")]),
    "LEDA": ("signal", [("R8", "2"), ("LED1", "2")]),
}


# 明确声明"这颗器件的这些脚不用"，落图时打 No-Connect，PCB 才不会报 No Connection
UNUSED: dict[str, list[str]] = {
    "J1": ["A8", "B8", "13", "14"],              # SBU1/SBU2/SHELL x2
    "U1": ["2", "3", "13", "14"],                # PF0/PF1/PA7/PB1
    "U2": ["7", "8", "9", "10", "11", "12", "13", "14", "15"],  # CH340 未用的握手/调制脚
    "K1": ["5"],                                  # 继电器常闭触点不用
    # 3 在按键中心（被本体挡住，布线够不到）；4/5/6/7 是四个互相重叠的安装脚，
    # 这里用 4 作 GND，代价是与未用的 6 有一处封装固有重叠（DRC 会报，电性无害）
    # 注意：这个封装的引脚定义库里没有 datasheet，3/4/5/6/7 到底哪两个是一极未经验证。
    # 这里保持原始设计（GND 在 3），代价是该脚在封装中心、走线进不去 → 板上有 4 条 GND 飞线未通。
    "SW1": ["2", "4", "5", "6", "7"],
    "SW2": ["2", "4", "5", "6", "7"],
    "SW3": ["2", "4", "5", "6", "7"],
    "SW4": ["2", "4", "5", "6", "7"],
}


def build_ir() -> IR:
    components = [Component(ref=ref, part=part, footprint=fp, value=val) for ref, (part, fp, val) in PARTS.items()]
    nets = [Net(name=name, kind=kind, endpoints=[Endpoint(ref=r, pin=p) for r, p in eps])
            for name, (kind, eps) in NETS.items()]
    for ref, pins in UNUSED.items():
        for pin in pins:
            nets.append(Net(name=f"NC_{ref}_{pin}", kind="noconnect", endpoints=[Endpoint(ref=ref, pin=pin)]))
    return IR(project="stm32-lock", board_mm=(60.0, 45.0), components=components, nets=nets)


def build_spec() -> WishSpec:
    return WishSpec(
        title="基于 STM32F030F4P6 的电子密码锁",
        summary="4 键输入、OLED 显示、继电器开锁、密码存内置 Flash、CH340 串口通信",
        functions=[
            "4 个独立按键输入密码",
            "0.96 寸 I2C OLED 显示提示与状态",
            "继电器控制锁体通断（NO 触点串在锁体回路）",
            "密码存 STM32 内置 Flash，掉电不丢",
            "CH340C 转 USB 串口，可上位机改密码/看日志",
            "Type-C 5V 供电，AMS1117-3.3 稳压",
        ],
        interfaces=["USB-C（供电+串口）", "XH2.54-4P OLED", "XH2.54-4P SWD", "KF5.08-2P 锁体"],
        budget_cny=25.0,
        board_mm=(80.0, 60.0),
        acceptance=[
            Acceptance(id="A1", statement="上电后 OLED 显示待输入界面", verify_by="manual"),
            Acceptance(id="A2", statement="输入正确密码后继电器吸合，锁体导通", verify_by="manual"),
            Acceptance(id="A3", statement="断电 10 秒后重新上电，密码仍为修改后的值", verify_by="manual"),
            Acceptance(id="A4", statement="上位机通过串口可读到按键日志", verify_by="manual"),
            Acceptance(id="A5", statement="连续输错 3 次锁定 30 秒", verify_by="manual"),
        ],
        missing=[],
    )


def build_bom() -> Bom:
    return Bom(rows=[BomRow(ref=ref, lcsc="C000000", name=f"{part} {val}", footprint=fp, qty=1, note="料号待选型确认")
                     for ref, (part, fp, val) in PARTS.items()])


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
    (OUT / "eda.json").write_text(
        '{\n  "eprj3": "design/WishBoard-Lock/WishBoard-Lock.eprj3"\n}\n', encoding="utf-8"
    )
    print("IR 自检通过：", ir.stats())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
