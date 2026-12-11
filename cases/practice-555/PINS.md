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

## 连线实测（2026-12-11）

| 做法 | 结果 |
| --- | --- |
| `sch_SourcePrimitiveComponent.addNetFlag({type:'Power'/'Ground'})` | **放置返回 ok，但网表里是空网络**——没有建立连接。改成 `'POWER'`/`'GROUND'` 直接报「不支持的网络符号类型」。 |
| `sch_SourcePrimitiveAttribute.addNetLabel({net,x,y,rotation})` | 可用，落点取引脚连接点即连通。 |

**两个必须知道的坑**：

1. **标签文字会压到邻居引脚上**，被并进别人的导线组，报「网络名冲突：目标名称 X 与已连接导线组不一致」。
   - 水平间距 175 单位 + 长网络名（`U1_TIMING`）时必炸；
   - 对策：网络名缩短到 ≤5 字符、器件横向间距 ≥240、标签按引脚所在边定方向（左侧 `rotation=180`、右侧 `0`）。
2. **位号是全工程唯一的**，不是每页唯一：新建页再放同名位号会报 `DUPLICATE_DESIGNATOR`，必须先删旧器件。

### 本轮结果

- 27 器件、20 个网络、75 个标签 + 1 个 No-Connect，全部落图；
- 逐引脚比对：**76 个端点全部一致，未连 0、名字不符 0、悬空脚被误连 0**；
- 脚本：`tools/render_wiring.py`（IR → 连线 JS）、`tools/verify_netlist.py`（网表 vs IR 逐引脚比对，退出码即结论）。

### 已知未解决（不影响电气正确性）

- 三颗 LED 在图上只显示器件名 `KO-0805`，不显示 `D1/D2/D3`。属性里 `Designator` 确实是 `D1`，是符号模板里位号字段被隐藏/重叠，源码接口层没有找到改显示的办法。
- USB-C 16P 符号引脚非常密，逐脚标签会与引脚名叠字；电气正确，纯观感问题。
