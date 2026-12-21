# h743-fc（STM32H743 双 IMU 飞控）

## 当前状态（2026-12-14）：只做到器件映射

| 步骤 | 结果 |
| --- | --- |
| 规格 `spec.json` | 7 条验收项（双 BEC、双 LDO、双 IMU、OSD、TF、全接口引出、4 层） |
| 器件清单 | **61 个**（主控 1、IMU 2、气压计 1、OSD 1、CAN 1、反相器 2、BEC 2、LDO 2、电感 2、蜂鸣器+驱动 2、Type-C 1、TF 1、排母 7、阻容 36） |
| 映射 `map` | **61/61 命中**立创库 |
| 建工程 / 摆放 / 网表 / 布线 | **未开始** |

## 与原始需求的差异（如实记录）

- **续流二极管 D1/D2 删了**：TPS54302 是同步降压，不需要外部续流二极管（原清单里我误加的）
- 电感用 `APSWPA4030S4R7MTF`（4.7µH / 2A / Isat 2.9A）：5V 轨够用；**9V/2A 轨的余量偏紧**，批量前建议换更大饱和电流的电感
- RT9013 用 `RT9013-33GB`（3.3V/500mA）×2：U11 给主控、U12 给 IMU 独立供电，对应需求的两路 LDO
- BEC 用 `TPS54302DDCR`（3A 同步降压）×2，反馈分压按 5V（R14/R15）与 9V（R16/R17）配置
- 气压计先放 DPS310；需求里说可换 SPL06/BMP280 —— 换料走 `revise` 的 `parts` 即可（同封装位）

## 已知风险（下一步前先知道）

1. **BGA-100（0.8mm 间距）** 的扇出与布线是本项目第一次遇到，流水线的间距/槽区经验未必够；
2. 61 个器件、至少 5 个接口器件（Type-C、TF 座、排母、蜂鸣器），按经验需要多轮调 gap/板框；
3. 需求里有 13 路 PWM、7 路 UART 等，网表端点会很多（估计 300+ 端点），需要逐引脚从符号读回；
4. 若布线布不通或 DRC 过不了，会如实记录，不会写成通过。
## 2026-12-14 顾问审阅后的修正与进展

顾问审阅结论是 FAIL，指出的硬伤已全部处理：

| # | 问题 | 处理 |
| --- | --- | --- |
| 1 | BEC 反馈分压算错（Vref=0.596V，10k/3.3k→2.4V、10k/1.2k→5.6V） | R15 改 **1.37k**（4.95V）、R17 改 **0.71k**（8.99V）；补 BOOT 自举电容 C17/C18、VIN 输入电容 C19/C20 |
| 2 | 无电池输入接口 | 补 **J8 = XT30PW-M36** |
| 3 | 排母不够（原 52 脚，信号需 39 脚 + 电源） | 加 J10/J11 两组 1×8；共 1×8 ×7（J1~J5、J10、J11 = 56 脚）+ 1×6 ×3（J6、J7、J9 = 18 脚）= **74 脚** |
| 4 | 主控缺 SWD / HSE 晶振 / VCAP / 去耦不足 | 补 J9(SWD)、Y1 + R26/R27、C21/C22(VCAP×2)、C24~C30 七颗 100nF |
| 5 | 电流采样空壳（R8=3.3k 不是采样电阻） | 补 **R21 = 3mΩ 合金采样电阻**；MAX7456 的 27MHz 晶振与 75Ω 耦合仍缺（见 missing） |
| 6 | spec 表述矛盾 | functions 改为「U12 独立供 IMU」；U9 value 改 **5V/2.5A**；interfaces 改实际排母数 |
| 7 | 建议项 | 补 USB 的 CC 5.1k×2、D+/D- 22Ω 串阻、USBLC6 ESD（U13） |

器件从 61 增到 **89**（新加 XT30、SWD、2 组排母、ESD、晶振、10 颗电容、5 颗电阻等），
重新映射 **89/89 命中**。

## 阶段二进展（2026-12-14）

| 步骤 | 结果 |
| --- | --- |
| 建工程 + 摆放 `place` | **89/89 成功** |
| 4 层 | **已设**：启用铜层 Top/Bottom/Inner1/Inner2 |
| 引脚导出 | 89 个器件全部读出，写入 `.tmp/h743-pins.json` |
| **U1 引脚是球号** | BGA-100 的引脚号是 **K10 / K9 / H1…** 这种球名，不是 1~100 —— 网表必须按球名写 |
| 网表 / 原理图 / 布线 | **未开始** |

## 仍缺 / 未验证（顾问指出后尚未解决）

- MAX7456 的 **27MHz 晶振**与 **75Ω 视频耦合**还没选型
- HSE 晶振 Y1 用库内 3225 封装，**具体频率未确认**
- MAX7456 在 5V 供电时 3.3V 逻辑电平兼容性未查证
- RT9013 压差功耗（5V→3.3V 500mA ≈ 0.68W）散热未核
- 4 层板的 0.8mm BGA 扇出没有白名单（viaPads 仅认 eda.json 指定）
- gapMil=140、edgeRefs（USB-C1=bottom、SD1=left）已写回 eda.json，但**还没跑 pcb 验证**
## 网表统计（2026-12-14 核对）

| 项 | 数量 |
| --- | --- |
| 网络总数 | 116 |
| signal | 76 |
| power | 6（VBAT、VBAT_RAW、V5、V9、V33、V33_IMU） |
| ground | 1（GND） |
| noconnect | **33** |
| 端点 | 389（原理图逐引脚 389/389 一致） |

> 更正：提交 `e1f5749` 的说明里写“noconnect 34 个”是笔误，实际按 `ir.json` 统计为 **33**。
## 阶段三（2026-12-14）：网表与原理图

| 步骤 | 结果 |
| --- | --- |
| 网表 `ir.json` | **116 网络 / 389 端点**，IR 自检 0 问题；U1 引脚按 BGA 球名（K10/K9/H1…） |
| 原理图 `schematic` | **389/389 逐引脚一致**，本次补连 356，未连 0，名字不符 0 |
| 布线 `pcb` | 见下方（首次运行结果） |

网表要点：

- 电源 6 个 power 网络（VBAT / VBAT_RAW / V5 / V9 / V33 / V33_IMU）+ GND
- 双 IMU 与气压计共用 I2C1；TF 与 OSD 共用 SPI2（片选分开）；CAN 用 PD0/PD1；SBUS 走 U7 反相进 USART2_RX
- U8（第二颗 74LVC1G04）明确定义为蜂鸣器驱动缓冲，不再悬空
- 33 个 noconnect 标记（含 MAX7456 CLKIN 等未定项）

首次 PCB 运行：**未完成/待补**（运行中或需调参，详见后续记录）。
## 2026-12-14 19:20 准备阶段的性能修复

- 现象：`pcb` 在 900 秒超时被掐断；随后探板发现 89 器件 / 0 走线 / 0 过孔。
- 修复：`PREPARE_JS` 里每个器件的焊盘包围盒原来是**逐个 await 取**（BGA-100 一个器件上百次往返），
  改成 `getPrimitivesBBox(pids)` **一次批量**，失败再退回逐个。
- 实测：补丁后**单独计时 prepare = 15.1 秒**（89 组件、15 行、gapY 140）；
  **补丁前的 prepare 耗时未知**，900 秒超时落在哪一阶段也**未知**（未单独计时对比过）。
- 之后整条 `pcb` 已重跑，布线阶段（EDA 自动布线器）仍在跑/待观察：
  截至 500 秒时板子仍是 0 走线，尚不能判定是慢还是卡住；等命令返回看 `out.state` / `progress` 再定性。
## 2026-12-14 20:20 首次布线结果不可用 → 放大板框重来

| 项 | 实测 |
| --- | --- |
| 布线作业 | 40 分钟 invoke 超时，但作业在超时后**自行完成并提交了几何**（重开工程后板上有线） |
| 70×70 / gap 140 结果 | **2004 走线 / 176 过孔 / 176 飞线 / DRC 921 条** |
| DRC 类型（前 12） | `Track-SMD Pad`、**`SMD Pad-SMD Pad`**、`SMD Pad-Via`、`Track-TH Pad`、`Track-Hole`、`Track-Slot Region`、`SMD Pad-Slot Region`、`Via-Slot Region` |
| 判定 | **不可用**：有焊盘重叠（布局太挤），飞线 176 条未布通 |

处理：板框放大到 **120×110**，gap 提到 **160**，只跑 prepare 验证布局：
- prepare = **82.0 秒**（89 组件、9 行、gapY 160）
- 布线前 DRC 基线探测一次 invoke 跑了 240 秒**超时未返回**（DRC 计算量本身也很大），
  所以「放大后布局是否已无焊盘重叠」**尚无数字**，要等下一次带更长超时的 DRC 探测。

下一步：① 用长超时拿到 120×110 的布线前 DRC 基线；② 基线干净再重跑一次布线（预留 40 分钟以上）；
③ 若仍不收敛，就缩小范围（例如先把 BGA 扇出/关键网络单独处理）或换 LQFP-100 的 STM32H743VIT6 型号。
## 2026-12-14 21:20 两次布线尝试的结论

| 配置 | 等待 | 结果 |
| --- | --- | --- |
| 70×70 / gap 140 / 4 层 | 40 分钟（invoke 超时后作业自行完成并提交） | 2004 走线 / 176 过孔 / **176 飞线 / DRC 921 条**（含 `SMD Pad-SMD Pad` 焊盘重叠）→ 不可用 |
| 120×110 / gap 160 / 4 层（两段式：发作业→轮询→回收） | 50 分钟 | **0 走线 / 0 过孔**，作业无产出 |

结论：**EDA 自带的自动布线器（ULTRA_FAST 引擎）在这块板上不可用**——89 器件、BGA-100（0.8mm）、389 端点、4 层。
第一次是挤到焊盘重叠，放大板子后干脆不出线。本流水线的 `pcb` 步骤无法把 h743-fc 布通。

后续可选方向（待定）：
1. **换封装**：主控改用 LQFP-100 的 STM32H743VIT6（0.5mm、引脚外露），对自动布线器友好得多；
2. 缩小范围：例如先只布关键网络或分区布；
3. 如实记录为已知限制：本案例交付到「规格 + 89 器件 + 4 层 + 网表 + 原理图 389/389」，PCB 布线标为**不可达**。

另：DRC 读数在这块板上也不稳定（同配置下先后读到 356 条 / 0 条），读之前需预热多次，结论只以稳定读数或客户端实测为准。
## 2026-12-14 22:35 决定：PCB 布线挂起，列为下一阶段目标

用户决定：**暂停本案例的 PCB 布线**，优先级转到「原理图排版质量」（分模块、不重叠、不出图框、可改图纸尺寸、可多页、带中文模块说明）。
布线问题与两次实测记录保留在本文档，待新阶段再处理（三选项：换 LQFP-100 的 STM32H743VIT6 / 缩小布线范围 / 如实收尾）。

## 2026-12-21 22:20 再次尝试 PCB 布线：4 层 + GND 内电层 + 分批布线，得到 DRC 0 的部分布线板

本轮从当前 `design/h743-fc`（89 器件、449 焊盘、83 个有焊盘网络、120.2×110.2 mm 板框、4 个启用信号层 1/2/15/16、0 走线 0 过孔）继续。
布局复核：**不同网络焊盘包围盒重叠 0 处**（`.tmp/analyze_fc_geom.py`）。

### 失败/超时的整板自动布线尝试

| 尝试 | 配置 | 实测 |
| --- | --- | --- |
| A：4 信号层 | ULTRA_FAST，layers 1/2/15/16，clearance 6 / padClearance 6 / width 6 / via 24/12，PWR/GND 加宽，rounds 6、pfPasses 6 | 首遍 46.5s，日志列出 45 个网络 first pass 未闭合；之后 20 分钟停留在 progress 20%，无新日志，手动 `cancelAutoJob` 取消（几何丢弃） |
| B：Inner1 做 GND 平面 | layers 1/2/16 signal + layer 15 plane GND，pours layer15 GND，cluster []、clusterTries 0 | 首遍 25.3s，33 个网络 open；360~529s 出现 `pf early stop at pass 24 overlaps 19 best 51`（A/B 两次时间略有差异）；之后 15+ 分钟无新日志，取消 |
| C：整板 1 次 | 同 B，直接跑全部网络 | 未再重复，耗时不可控 |

### 分批布线（成功写出部分结果）

保持 B 的 4 层/GND 平面配置，`existingPrimitiveMode: KEEP`，用 `skipNets` 每次只布一小批网络（`.tmp/fc_batch_route.py`）：

| 批次 | 结果 |
| --- | --- |
| 先布非 U1 的 28 个网络（skipNets=U1 的 55 个网络） | **30s 内 completed**：写入 655 段导线、158 个过孔、GND 层15 铺铜 1 个；保存后回读 ratlines=106 |
| 第1批 U1 网络 I2C_SDA/I2C_SCL/SPI_SCK/SPI_MOSI/SPI_MISO/SWDIO/SWCLK/NRST | 18s completed：lines 863 / vias 194 / ratlines 85 |
| 第2批 PWM1~PWM8 | 9s completed：lines 918 / vias 205 / ratlines 82（部分网络成功，PWM1/2/3/4/8 仍有飞线） |
| 第3批 PWM9/PWM10/LED_PWM/SERVO1/SERVO2 | 45s completed：lines 959 / vias 209 / ratlines 81（仅 SERVO1 飞线减少） |
| 第4~6批 UART*/USB_DP/USB_DM | completed 但**无线新增**（日志：sealed precheck、net open、open UART...） |
| V33 单网络 | 135s completed：lines 1097 / vias 230 / ratlines 56（V33 飞线从 30 降到 5） |
| 单个重试 PWM1/CAN_RX/BOOT0/USB_DP/I2C_SCL/SWCLK | 9s completed 但均无新增导线 |

### 当前板子状态（已保存）

- `design/h743-fc/pcb/PCB1.epcb2`：**1097 段导线、230 个过孔、GND 内层（层15）铺铜 1 个、剩余 56 条飞线**。
- **DRC：0 条**（`.tmp/fc_drc.js` 两次 checkDetailed，42.9s；未连通飞线不计入 DRC 违规）。
- 剩余 56 条飞线集中在 U1 BGA 信号脚（以及 V33 5 条）：
  `V33(5)`、PWM1/2/3/4/8(各1)、PWM9/10(各1)、LED_PWM、SERVO2、I2C_SCL、SWCLK、UART1/2/3/4/6/7/8 的 RX/TX（多数各1）、USB_DP/USB_DM、OSC_IN/OSC_OUT(各2)、SD_CS/SD_CD(2)、SPI 相关、CAN_RX/TX、BOOT0、NRST?（NRST 部分已连，实际以飞线表为准）、RSSI_ADC/CURR_ADC/VBAT_ADC、ICM_INT/BMI_INT/BUZZER_CTRL/OSD_CS 等。
- 现象/判断：前几批 U1 信号走线在 BGA 顶层形成阻挡；后续批次日志出现 `sealed precheck: .J2(UART2_TX) .K7(UART3_RX)`、`net ... open after first pass`，单网络重试也失败。该 BGA 焊盘 12.6 mil、pitch 31.5 mil（0.8mm），板默认 via 外径 0.61mm/最小 0.5mm，无法在焊盘间放 via，只能靠顶层通道逃线；这是剩余网络无法自动布通的主要物理限制（需要重新规划 BGA 扇出/换 LQFP-100/放宽 via 规则或接受部分布线）。
- 备份/现场脚本：
  - 布线前干净工程备份：`.tmp/h743-fc-before-route/`
  - 当前部分布线工程备份：`.tmp/h743-fc-partial-1097/`
  - 脚本：`.tmp/fc_start4.js`、`fc_start5.js`、`fc_start6.js`、`fc_start7.js`、`fc_batch_route.py`、`fc_ratlines.js`、`fc_drc.js`、`probe_fc_pcb.js`、`export-geom2.js`、`.tmp/h743-geom.json`
- 另：`h743-fc-sch` 的四页最新原理图版本（89 器件、446/446）对应的 `design/h743-fc-sch/pcb/PCB1.epcb2` 仍是空白模板；本次改的是 `design/h743-fc` 原工程 PCB。

### 下一步可选

1. 用户接受当前**部分布线**（DRC 0、56 飞线）作为阶段成果，或继续手工布剩余网络；
2. 改 U1 为 LQFP-100 的 STM32H743VIT6（需重建器件/网表/摆放，自动布线更友好）；
3. 修改 BGA 封装/扇出策略（更小 via/HDI 或手工扇出）后重试自动布线；
4. 把 `h743-fc-sch` 的最新网表同步到 PCB 工程后再做最终布线。
