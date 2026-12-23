# ESP-HDMI-Bridge（ESP32-P4 MIPI-DSI → HDMI 转接板）

> 工程：`design/esp-hdmi-bridge/esp-hdmi-bridge.eprj3`；本案例由 WishBoard 流程从需求生成并落地（`plan → map → place → repair → layout → schematic → pcb → verify`）。

## 1. 已确认范围与设计假设

用户确认：
- **仅转接板**，板上不集成 ESP32-P4；通过 MIPI-DSI FPC 15P 连接器接收 ESP32-P4 的 MIPI-DSI 信号；
- 供电：**5V 2P 排针输入 + 板载 3.3V/1.8V LDO**；
- PCB：**40mm × 50mm，1.6mm，4 层**；
- MIPI/LVDS/HDMI 为差分信号，差分走线，**100Ω 阻抗管控目标**。

本案例采用的默认选择（`plan` 的 missing 列表中未确认项）：
- 连接器：MIPI-DSI `FH41-15S-0.5SH`（15P 0.5mm FPC，标准 4 data + 1 clock 引脚顺序）；HDMI-A `HDMI-A`（19P SMD）；电源 `XH2.54-2PIN-直针`；I2C 1.8V 配置排针 `XH2.54_4P_直插`（1=VCC_1V8, 2=GND, 3=SDA, 4=SCL）。
- 桥接芯片：`LT8912B`（QFN-64）；参考 Lontium/Toradex 参考设计：**LT8912B 为单一 1.8V 供电**，所有 VDD/VCCA 引脚接 `VCC_1V8`；`+5V → U2 AMS1117-3.3 → VCC_3V3 → U3 AMS1117-1.8 → VCC_1V8`（3.3V 作为 1.8V LDO 前级）。
- 外围：25MHz 3225 晶振 `HY25MSMD3225JB1R30`（18pF 负载，C10/C11=27pF）；I2C 1.8V 上拉 R1/R2=1.8k；RESET_N 10k 上拉到 1.8V；R6K 引脚 6.2k 到 GND；LPF 2.2nF 到 GND；HDMI HPD 接 U1.14；HDMI +5V 接 `VBUS_5V`；HDMI 屏蔽/地接 GND；未接 HDMI DDC/CEC（LT8912B 无 DDC）。
- 未加 ESD 保护器件与测试点（按简约转接板方案）。

## 2. 器件与网表

- 24 器件 / 30 网络 / 129 端点；真实库映射 **24/24**。
- 主要器件：U1 LT8912B、J1 FH41-15S-0.5SH、J2 HDMI-A、J3 XH2.54-2P、J4 XH2.54-4P、U2 AMS1117-3.3、U3 AMS1117-1.8-EV、Y1 25MHz 3225、R1–R4、C1–C12。
- 9 个差分对（IR 声明 + EDA `createDifferentialPair` 创建/回读）：

| 差分对 | 正网络 | 负网络 | 目标 |
| --- | --- | --- | --- |
| MIPI-DSI Clock | DSI_CLKP | DSI_CLKN | 100Ω |
| MIPI-DSI Data Lane 0..3 | DSI_D0P..D3P | DSI_D0N..D3N | 100Ω |
| HDMI TMDS Clock | HDMI_TMDS_CLKP | HDMI_TMDS_CLKN | 100Ω |
| HDMI TMDS Data 0..2 | HDMI_TMDS_D0P..D2P | HDMI_TMDS_D0N..D2N | 100Ω |

## 3. 流程结果

- `schematic`：**129/129** 端点一致，0 未连/0 错名；原理图排版 3 页（P1 电源 12 器件、MIPI输入与桥接 8 器件、HDMI输出与配置 4 器件），重叠 0、压标题栏 0、`pass=true`。
- `pcb`（第三次运行，`eda.json` 当前配置）：
  - 铜层：`layers=4` 生效，启用铜层 `[1,2,15,16]`；
  - 叠层：`getStackup().totalThickness = 62.993 mil = 1.600 mm`（EDA 只读，无设置 API）；
  - 差分对：9 对全部创建并回读；布线引擎传 `pairClasses`（width 6mil / gap 6mil / guard 12mil）与 `pair={skew:8,twist:true}`；
  - 布线：**0 飞线**、721 走线、58 过孔；四份制造文件已导出（Gerber 16 条目）；
  - **DRC 9 条**：7 条 EDA `differentialPair` 规则（差分对内长度偏差超过默认 0.254mm 容差：DSI 5 对偏差约 56–190mil，HDMI D0/D1 约 13mil）、1 条 `Hole-Hole`、1 条 `Track-Via`；当前 EDA 极速自动布线器未提供自动蛇形等长能力，调整 `pair.skew/twist` 与 `routeRules.holeToHole=50` 后仍未消除。
- `verify`：**9/10**（仅 `pcb` 因 DRC 9 失败；其余 IR/映射/I2C 上拉/去耦/电源地/工程/原理图/排版/制造文件全部通过）。
- 证据：`out/pcb-report.json`、`out/verify-report.json`、`out/schematic-report.json`、`out/schlayout-report.json`、`out/Gerber.zip`、`out/BOM.csv`、`out/PickAndPlace.csv`、`out/Netlist.net`。

## 4. 100Ω 阻抗与差分走线说明（重要）

- 已记录 9 个差分对及 100Ω 目标，并在 EDA 建立差分对、按 pairClasses 布线；
- 但当前 EDA API **没有阻抗求解/校验接口**，也读不到板厂叠层介质参数用于精确计算；`width=6mil/gap=6mil` 只是占位设计规则，**不是经板厂叠层核算的 100Ω 解**，需按实际四层板叠层（如 JLC04161H-7628 等）重新计算线宽/间距并做等长/等距确认；
- 自动布线器未自动完成差分蛇形等长，导致 7 条 `differentialPair` 长度 DRC；需人工在客户端做等长修线或在后续版本实现蛇形等长/更严格的布线约束。
- 规格 `spec.json` 中 A2（层数/板厚）、A3（100Ω 差分阻抗）、A7/A9 等标为 `manual/simulation`，无法自动验收；本案例未宣称阻抗已管控通过。

## 5. 已知待确认/改进项

- HDMI DDC/CEC 未连接（LT8912B 无 DDC；若需 EDID/DDC，需外加电平转换与 EEPROM）；HDMI 5V 直接取自输入 5V；
- I2C 为 1.8V 电平，外部主控需 1.8V 兼容或加电平转换；
- 未加 ESD/浪涌保护、测试点、安装孔；
- 40×50mm 板上布局利用率约 38%，J3/J4 未贴边（避免与 U3 冲突）；如需全部连接器贴边，可进一步优化布局或增大板框；
- `plan` 生成的 `missing` 列表仍保留在 `spec.json` 中，后续可按用户确认逐项收敛。
