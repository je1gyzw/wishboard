# ESP-HDMI-Bridge 四边接口布局版（50×40mm 横向）

> 工程：`design/esp-hdmi-bridge-4edge/esp-hdmi-bridge-4edge.eprj3`（独立新建工程）；案例：`cases/esp-hdmi-bridge-4edge/`。本案例与 `cases/esp-hdmi-bridge/` 共用同一套 24 器件 / 30 网络 / 129 端点原理图，只改变 PCB 布局策略：参考开源工程把 4 个接口连接器分别放在板子四边，方便外部插拔。

## 1. 布局说明

- 板框：**50mm × 40mm**（横向，沿用 40×50mm 同尺寸），4 层，1.6mm 目标。
- 四边连接器（`eda.json.fixedPlacement` 显式坐标 + 旋转，坐标单位为 mm、原点为板左下角、取器件外框中心）：
  - 左：**J2 HDMI-A**（旋转 -90°，开口朝左），中心 (8.25, 20.0)
  - 右：**J1 MIPI-DSI FPC 15P**（旋转 -90°，开口朝右），中心 (45.2, 20.0)
  - 上：**J3 5V 2P 排针**（0°），中心 (33.5, 35.39)
  - 下：**J4 I2C 4P 排针**（0°），中心 (22.0, 4.53)
- 主芯片 **U1 LT8912B** 居中并旋转 -90°：HDMI 引脚朝左对准 J2、MIPI-DSI 引脚朝上，左侧和上方特意留出扇出通道；去耦电容改放到 U1 下方两排和电源区，不再堵住引脚出口；Y1 晶振与 C10/C11 靠近 U1 右侧晶振脚，R1/R2 靠近 J4，R3/R4/C12 分布在 U1 周边。
- 板角 4 个 **M3 安装孔**（孔径 3.2mm、焊环 5.8mm、金属化独立焊盘，坐标 (4,35.5)/(46,35.5)/(4,4.5)/(46,4.5) mm），通过 `eda.json.mountingHoles` 生成；为避让安装孔，U3/C2/U2/C1/J3 略作平移并重新布线。
- 该案例在 `eda.json` 中关闭自动网格/聚类（`layoutRules.enabled=false`），由 `fixedPlacement` 精确落位；`src/wishboard/pcb.py` 的 PREPARE 阶段新增固定摆位覆盖支持。

## 2. 流程与结果

- `place`：新建工程 `esp-hdmi-bridge-4edge`，24/24 器件落位；`layout` 3 页全部通过（重叠 0、压标题栏 0）；`schematic` **129/129** 一致。
- `pcb`：`prepare` 应用 24 个固定坐标/旋转（`fixedPlacement` 0 错误）→ `route`（DIFF net class 8.5mil 线宽）→ `tune` → `finish`：
  - 布线结果：**0 飞线 / 0 DRC**，704 走线、65 过孔；
  - DRC 变化：`tune` 起点 6 条（6 条差分长度）→ 终点 **0**；
  - 差分等长（容差 10mil）：6 对加 U 形凸起调整到残差 1.99–2.01mil（DSI Clock 161.11→1.99、D0 51.55→1.99、D1 63.39→1.99、D2 71.51→1.99、D3 164.93→1.99、HDMI D0 11.41→2.01）；HDMI Clock 6.52、HDMI D1 9.78、HDMI D2 9.21 容差内；
  - 实际差分线宽：8.5mil×226 段 + 5mil×65 段（焊盘/过孔颈缩）；本版物理修复阶段无 Hole-Hole/Track-Via 需处理；
  - 四份制造文件齐全（Gerber 16 条目、BOM、PickAndPlace、Netlist）。
- `verify`：**10/10** 通过。

## 3. 与参考开源布局的对应与差异

- 对应：四边接口（HDMI 左、MIPI-DSI 右、排针上/下）、主芯片居中、去耦围绕芯片与电源区布置。
- 差异：参考图板角有 4 个 GND 安装孔，本版已补 4 个 M3 安装孔（独立金属化焊环，未接网络；如需机壳接地可后续连接）；本版为 50×40mm 横向，未额外加 I2S/LVDS 连接器（本工程功能仍是 MIPI-DSI→HDMI 转接板，仅 J3/J4 排针）。
- 100Ω 阻抗说明同原案例：`stackupModel` 为假设四层 1.6mm 设计参数（线宽 8.5mil/间距 6mil ≈ 99.72Ω，需板厂按实际叠层复核），不是 EDA 求解或实测；实际布线存在 5mil 颈缩段。详情见 `cases/esp-hdmi-bridge/README.md` 第 4 节。

## 4. 打板前复核

详见 `DESIGN-REVIEW.md`：已核对板框/层数/钻孔/连接器方向/关键网络，并列出打板与贴片前仍需人工确认的事项（无源器件 BOM 缺 LCSC 料号与耐压规格、板厂叠层与 100Ω 阻抗复核、DRC 规则集名称、LT8912B 参考设计细节/ESD/测试点等）。

## 5. 证据

`out/pcb-report.json`（`fixedPlacement`/`impedanceDesign`/`pairTrackWidths`/`lengthTune`/`drcTune`）、`out/verify-report.json`、`out/schematic-report.json`、`out/schlayout-report.json`、`out/Gerber.zip`、`out/BOM.csv`、`out/PickAndPlace.csv`、`out/Netlist.net`。
