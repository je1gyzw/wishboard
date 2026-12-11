# 实测引脚表（逐引脚回读，2026-12-11）

来源：器件落图后用 `sch_SourcePrimitiveComponent.get({designator})` 回读真实符号引脚，与 `ir.json` 逐项比对。
客户端 JLCEDA Pro 4.1.126，系统库 `0819f05c4eef4c71ace90d822a990e87`。

## 选用器件

| IR 位号 | 库器件 | 符号 | 封装 |
| --- | --- | --- | --- |
| J1 | `USB3.1TYPE-C16P` | USB3.1TYPE-C16P | USB-C-SMD_TYPE-C-16PIN |
| J2 | `PH2.0-2P` | PH2.0-2P_C9900095162 | CONN-TH_2P-P2.00 |
| SW1 | `SS12D00G2` | SS12D00G2 | SW-TH_SS12D00G2 |
| U1/U2 | `TLC555QDRG4` | TLC555QDRG4 | SOIC-8 |
| U3 | `TP4056` | TP4056_C9900002169 | ESOP-8（带 EP） |
| R | `Res_0805` | 电阻 | R0805 |
| C | `CAP_0805` | Capacitance | C0805 |
| D | `KO-0805_C9900066563` | KO-0805 | LED0805-RD |

## 回读出来的引脚（关键部分）

| 器件 | 引脚 |
| --- | --- |
| J1 | `A4B9`/`B4A9`=VBUS，`A1B12`/`B1A12`=GND，`A5`=CC1，`B5`=CC2，`A6/A7`=DP1/DN1，`B6/B7`=DP2/DN2，`A8/B8`=SBU，8/9/10/11=EP |
| U1/U2 | 1=GND，2=TRIG，3=OUT，4=RESET，5=CONT，6=THRES，7=DISCH，8=VDD |
| U3 | 1=TEMP，2=PROG，3=GND，4=VCC，5=BAT，6=STDBY，7=CHRG，8=CE，9=EP |
| D1/D2/D3 | **1=K（阴极）**，**2=A（阳极）** |
| J2 | 1、2 |
| SW1 | 1、2、3 |

## 回读抓到的两个真实错误（已修正 IR）

1. **LED 极性反了**：IR 最初按 `1=A / 2=K` 写，而库符号是 `1=K / 2=A`。照原 IR 落图，三颗 LED 全部反接，CHRG/STDBY 指示和呼吸灯都不会亮。修正后 `D1.1`/`D2.1`/`D3.1` 作为阴极接 GND 或开漏引脚。
2. **USB-C 的电源脚是复合焊盘名**：不是 `VBUS`/`GND` 这种逻辑名，而是 `A4B9`+`B4A9`（VBUS）、`A1B12`+`B1A12`（GND）。按逻辑名写会找不到引脚。

另有两处按实测调整：TP4056 的 `9`(EP) 必须接地；拨动开关用 `2` 作公共端（BAT+ 进 `2`，`1` 出 VCC），`3` 挂 noconnect。
