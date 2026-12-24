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
- `pcb`（最终运行，2026-12-24）：
  - 铜层：`layers=4` 生效，启用铜层 `[1,2,15,16]`；`getStackup()` 只读，当前保存叠层总厚 1.694mm（默认 4 层介质参数，无设置 API）；
  - 差分对：9 对全部创建并回读；`impedanceDesign` 基于 `eda.json.stackupModel`（h=8.28mil、Er=4.3、铜厚 1.38mil、间距 6mil）估算 100Ω 线宽 8.5mil（99.72Ω，误差在 ±5Ω 内，需板厂复核）；
  - 布线：因 EDA 极速引擎忽略 `pairClasses.width`，改用 DIFF net class 按 8.5mil 布线；实际线宽统计 **8.5mil×204 段 + 5mil×64 段**（焊盘/过孔附近颈缩；间距未单独测量，pairClasses 传 gap 6mil/guard 12mil）；
  - `tune` 物理修复：EP 热焊盘旁独立 GND 过孔 (1221.62,850.98) 与封装内 EP 过孔 Hole-Hole 违例，删除会断连，故移至同网走线/EP 铜皮上的 (1197.62,835.98) 并把尺寸提高到 20/12mil（满足 Via Size 0.5/0.3mm 下限），飞线保持 0；
  - `tune` 差分等长：按 EDA 规则容差 10mil、目标残差 2mil 在较短网络直段加 U 形凸起（焊盘用 EDA 实际 bbox 避让；加完统一重跑 DRC，未满足“DRC 降低且不新增非差分违例/飞线”则整体回退）。9 对结果（残差 mil）：DSI Clock 33.76→2.00、D0 52.18→2.00、D1 76.03→2.01、D2 5.94（容差内）、D3 77.13→1.99、HDMI Clock 9.80（容差内）、HDMI D0 10.88→2.00（2 凸起）、HDMI D1 11.44→2.00、HDMI D2 3.20（容差内）；
  - 最终：**0 飞线 / 0 DRC**、689 走线、59 过孔；四份制造文件已导出（Gerber 16 条目）；`tune` 起点 DRC 8（6 条差分长度 + 2 条 Hole-Hole）→ 终点 0。
- `verify`：**10/10** 全部通过（PCB 检查含 4 层、板厚读回 1.694mm 与目标 1.6mm 在 ±0.2mm 内、9 对差分对、阻抗设计估算 9 对 8.5mil/6mil + 实际线宽统计、差分等长 9 对最大残差 9.80mil/容差 10mil、物理修复移动过孔 1，且标注“需板厂复核”）。
- 证据：`out/pcb-report.json`（`stackup`/`differentialPairs`/`impedanceDesign`/`pairTrackWidths`/`lengthTune`/`physicalFix`/`drcTune`）、`out/verify-report.json`、`out/schematic-report.json`、`out/schlayout-report.json`、`out/Gerber.zip`、`out/BOM.csv`、`out/PickAndPlace.csv`、`out/Netlist.net`。

## 4. 100Ω 阻抗与差分走线说明（重要）

- `src/wishboard/impedance.py` 基于 Hammerstad 单端微带公式 + 边耦合差分近似式计算差分阻抗，并由 `eda.json.stackupModel` 参数化求线宽：本案例假设四层 1.6mm 的 7628 半固化片（h=8.28mil、Er=4.3、铜厚 1.38mil、间距 6mil）→ **线宽 8.5mil，估算 99.72Ω**（容差 ±5Ω 内）。
- 该结果是**设计阶段估算**：EDA 无阻抗求解/校验 API；`pcb_Layer.getStackup()` 只读且当前返回默认四层介质（Dielectric1 FR4 59.449mil、Dielectric2/3 PP 0.465mil，总厚 1.694mm），无法在工程里配置真实板厂叠层。因此必须以板厂实际叠层复核线宽/间距并做阻抗测试，**本案例未宣称 100Ω 已实测/量产验证通过**。
- 布线实际线宽为 8.5mil×204 段 + 5mil×64 段（焊盘/过孔处颈缩），不是全段 8.5mil；间距未单独测量（仅向布线器传 `pairClasses` gap 6mil/guard 12mil 并由 EDA DRC 判 0）。若要严格阻抗管控，需在客户端/板厂做叠层与线宽补偿确认。
- 差分等长由 `pcb` 的 `tune` 阶段自动完成（U 形凸起 + DRC 验收/回退），本次把 6 对超容差网络降到残差 ≤2.01mil，其余 3 对在 10mil 容差内；该算法为平面内绕行凸起，仅适用于直段有可用空间的单端调整，密集区域可能回退（日志见 `drcTune`）。
- 规格 `spec.json` 中 A2（层数/板厚）、A3（100Ω 差分阻抗）、A7/A9 等仍标为 `manual/simulation`，不自动宣称验收通过。

## 5. 已知待确认/改进项

- HDMI DDC/CEC 未连接（LT8912B 无 DDC；若需 EDID/DDC，需外加电平转换与 EEPROM）；HDMI 5V 直接取自输入 5V；
- I2C 为 1.8V 电平，外部主控需 1.8V 兼容或加电平转换；
- 未加 ESD/浪涌保护、测试点、安装孔；
- 40×50mm 板上布局利用率约 38%，J3/J4 未贴边（避免与 U3 冲突）；如需全部连接器贴边，可进一步优化布局或增大板框；
- `plan` 生成的 `missing` 列表仍保留在 `spec.json` 中，后续可按用户确认逐项收敛。
