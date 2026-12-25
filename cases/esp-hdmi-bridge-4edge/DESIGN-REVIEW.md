# 打板前设计复核 · ESP-HDMI-Bridge 四边接口布局版

> 复核对象：`cases/esp-hdmi-bridge-4edge/` / `design/esp-hdmi-bridge-4edge/esp-hdmi-bridge-4edge.eprj3`
> 复核日期：2026-12-25；对应结果提交见仓库历史（`verify` 10/10、0 飞线 / 0 DRC）。

## 1. 已修正并验证

| 项 | 复核结果 |
| --- | --- |
| 板框与层数 | Gerber `GKO` 外形 50×40mm；4 铜层 Gerber `GTL/GBL/G1/G2` + 阻焊/钢网/丝印/钻孔齐全 |
| 四边接口 | J2 HDMI 左（-90°，开口朝左）、J1 MIPI-DSI 右（-90°，开口朝右）、J3 5V 排针上、J4 I2C 排针下；原理图 129/129、PCB 0 飞线 |
| **安装孔（本次补齐）** | 板角新增 4 个 M3 安装孔：坐标 (4, 35.5)、(46, 35.5)、(4, 4.5)、(46, 4.5) mm；孔径 3.2mm、焊环 5.8mm、金属化；钻带出现 `T05C3.20000` ×4。为避免干涉，U3/C2/U2/C1/J3 略作平移。当前焊环未接网络（机械安装用，不新增飞线） |
| DRC | EDA 最终 DRC = **0**（`tune` 起点 6 条差分长度 → 0）；飞线 0；走线 704、过孔 65；`verify` **10/10** |
| 差分等长 | 6 对加 U 形凸起至残差 1.99–2.01mil（DSI Clock/D0/D1/D2/D3、HDMI D0）；HDMI Clock 6.52、HDMI D1 9.78、HDMI D2 9.21 均在 10mil 容差内 |
| 差分线宽 | 8.5mil×226 段 + 5mil×65 段（焊盘/过孔颈缩）；9 对差分对已创建/回读 |
| 电气网络 | 已核对 IR：DSI 5 对到 U1.1–12；HDMI 4 对到 U1.21–31；HPD U1.14–J2.19；I2C U1.61/62–J4.3/4 且 R1/R2 1.8k 上拉到 VCC_1V8；RESET_N U1.64 经 R3 10k 上拉 1.8V；R6K U1.13 经 R4 6.2k 到 GND；LPF U1.35 经 C12 2.2nF 到 GND；25MHz 晶振 U1.53/54 + C10/C11 27pF；电源链 VBUS_5V(J3)→AMS1117-3.3(U2)→AMS1117-1.8(U3)→VCC_1V8(U1 单 1.8V 供电)；去耦 C1–C12 位号与网络对应 |
| 器件料号核对 | U1 LT8912B C9900260771；U2 AMS1117-3.3 C2891839；U3 **EVVO AMS1117-1.8-EV C28642129**（SOT-223 1.8V/1A 芯片，非评估板）；Y1 C7275110；J1 C2944179；J2 C9900010149；J3 C9900011425；J4 C9900008616 |

## 2. 打板 / 贴片前仍需确认（未自动解决）

1. **无源器件 BOM 缺制造商/供应商料号**：BOM 中 C1–C12、R1–R4（8 行共 14 个位号）`Manufacturer Part`/`Supplier Part` 为空，只有值+0805 封装。贴片下单前需补 LCSC 料号，并明确：
   - C1 10uF：建议 ≥16V X5R/X7R 0805（5V 输入）；C3/C7 22uF：≥10V X5R 0805；C2/C4/C5/C6/C8/C9 100nF：≥16V X7R 0805；C10/C11 27pF：C0G/NP0 50V；C12 2.2nF：C0G/X7R 50V；R1/R2 1.8k、R3 10k、R4 6.2k：1% 0805。
2. **叠层与 100Ω 阻抗需板厂确认**：当前 `impedanceDesign` 基于假设 `stackupModel`（四层 1.6mm、h=8.28mil、Er=4.3、铜厚 1.38mil、间距 6mil）估算 8.5mil ≈99.72Ω；EDA 只读叠层当前为默认 4 层介质参数（总厚 1.694mm，不可配置）。实际布线还有 5mil 颈缩段，制板时需板厂按真实叠层复核线宽/间距并做阻抗管控/测试条。
3. **DRC 规则集名称**：当前 PCB 规则配置显示为 `JLCPCB Capability(Two Layers Board)`。尝试 API 切换到 `JLCPCB Capability(Multiple Layers Board)` 未生效（系统配置只读/覆写返回无效果）。对比两套规则：多层规则仅放宽内层 0.5oz 间距与最小线宽/过孔下限，外层 1oz 间距 0.152mm、孔距 0.3mm、过孔 0.5/0.3mm 等关键值与两层规则相同或更严；建议在客户端手动切到多层规则或在打板说明中确认按 4 层能力生产。
4. **原理图级参考设计复核建议**（对照 LT8912B 官方 datasheet/参考原理图最终确认）：
   - HPD 为 HDMI 座 5V 信号直接进 U1.14，请确认该脚 5V 耐受/是否需电平或保护；
   - U1 的 VCC_1V8 共 9 个电源脚，现由 C7(22uF)+C8/C9(2×100nF) 去耦，量产建议按电源脚分布再评估局部 100nF；
   - 5V 输入无防反接/保险丝，HDMI/MIPI/I2C 无 ESD/TVS 保护，无测试点（可按产品定位选配）；DDC/CEC 按 LT8912B 能力保持未接。
5. **机械确认**：M3 螺丝头直径若大于 5.8mm 焊环，需确认与 U3/J3 等器件的机械间隙；另请核对 J1 FPC 排线插入方向/翻盖空间、J2 HDMI 插头外露长度、J3/J4 插头高度（建议在 EDA 3D/装配视图或打印 1:1 纸样复核）。安装孔当前未接 GND，如需机壳接地可后续连接。
6. 参考开源版有 I2S/LVDS 连接器，本工程按当前需求仅保留 5V 与 I2C 排针；若需音频/LVDS 输出需改原理图与器件。

## 3. 复核证据

- `out/pcb-report.json`（`pass=true`、`drc=0`、`ratlines=0`、`mountingHoles` 4 项、`drcRuleName`、`lengthTune`、`pairTrackWidths`）
- `out/verify-report.json`（10/10）
- `out/Gerber.zip`（16 条目；钻带含 3.2mm×4 安装孔）
- `out/BOM.csv`、`out/PickAndPlace.csv`、`out/Netlist.net`
