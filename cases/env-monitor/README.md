# env-monitor（STM32F103C8T6 桌面级多功能空气质量监测仪）

## 当前状态（2026-12-22）：原理图 + 4 层 PCB 已完成

| 步骤 | 结果 |
| --- | --- |
| 规格 `spec.json` | 桌面级空气质量监测仪：PM2.5、CO2、VOC、O3、温湿度 + 2.8 寸彩色触摸屏（实时数据/历史曲线），USB-C 5V 供电，170×120 mm 板框，4 层 |
| 器件清单 | **38 个**（主控系统板 1、传感器 5、显示屏 1、LDO 1、USB-C 1、蜂鸣器+驱动 2、LED+电阻 12、电容 15） |
| 映射 `map` | **38/38 命中**立创库，无警告 |
| 原理图 | 三页中文页名：`主控与电源`、`传感与显示`、`触摸彩屏`；8 个功能模块；摆放 38/38、重叠 0；网表逐引脚校验 **189/189**（44 个 NC）；标题栏字段齐全、模块框不压标题栏、near 19/19、wiring（电源/地直连 0）、流向/信号域/接地/网标/版本/notes/系统框图校验全部通过 |
| PCB | **4 层**（铜层 1/2/15/16），170×120 mm；手工模块化布局 38/38（板外 0、包围盒重叠 0、不同网焊盘重叠 0） |
| 布线 | 自动布线 + 槽区手工修正：**408 段走线 / 65 个过孔 / 0 飞线 / DRC 0** |
| 制造文件 | `Gerber.zip`（含 GTL、GBL、G1、G2、丝印、阻焊、钢网、板框、钻孔）、`BOM.csv`、`PickAndPlace.csv`、`Netlist.net`，见 `out/pcb-report.json` |

## 选型

| 位号 | 器件 | 作用 |
| --- | --- | --- |
| U1 | LCKFB-DKX-STM32F103C8T6（立创·地阔星系统板） | 主控模块（40 脚卡板封装，底板承载） |
| U2 | SCD41-D-R2 | CO2 浓度（I2C，400–5000 ppm） |
| U3 | BME688 | VOC / IAQ（I2C） |
| U4 | SHT40-AD1P-R2 | 温度、湿度（I2C） |
| U5 | ZMOD4510AI2R | O3 / NO2（I2C） |
| U6 | ZPH01 | PM2.5 粉尘（UART 9600 bps） |
| U7 | AMS1117-3.3 | 5V → 3.3V 稳压 |
| LCD1 | HS280S010B | 2.8 寸 320×240 彩色触摸屏（ST7789V，SPI + 触摸 SPI） |
| USB-C1 | TYPE-C-16PIN | 5V 供电输入 |
| Q1 / BZ1 | S8550 + 3V 有源蜂鸣器 | 超限声音提醒 |
| LED1 / R11 | KO-0805 + 1kΩ | 电源指示 |
| R1–R11 / C1–C15 | 0805 阻容 | CC 识别、I2C 上拉、复位/去耦/滤波、限流 |

## 设计连接要点

- **供电**：USB-C 的 VBUS_5V → AMS1117-3.3 → VCC_3V3；U1 系统板只接 VCC_3V3/GND（5V 脚悬空，避免与板上稳压冲突）；CC1/CC2 各 5.1k 下拉到 GND。
- **I2C1**：PB6/PB7，R3/R4 4.7k 上拉到 3.3V，挂 U2/U3/U4/U5。
- **PM2.5**：ZPH01 5V 供电，MOD 接 GND；TXD/RXD 经 R6/R7 1kΩ 接 PB11/PB10（USART3）。
- **显示与触摸**：LCD SPI1（PA4/PA5/PA6/PA7，控制 PB0/PB1）；触摸 SPI2（PB12/PB13/PB14/PB15，PB9 中断）。
- **蜂鸣器**：PA8 → R8 1kΩ → Q1 基极（R9 10kΩ 上拉），Q1 驱动 BZ1。

## 原理图

- 三页：`sch/Schematic1/主控与电源.esch2`、`传感与显示.esch2`、`触摸彩屏.esch2`，中文页名。
- 模块化中文分区框 + 标题；按功能模块组织：P1 电源入口与 USB-C / 3.3V 转换与滤波 / 主控核心板 / 声光提示；P2 CO2 与 VOC 传感 / 温湿度与 O3 传感 / PM2.5 检测；P3 2.8 寸触摸彩屏。同页按 `flow` 列优先左→右、同列上→下排布。
- 标题栏信息（`schematic.json` → `titleBlock`）：公司=env-monitor 项目组、绘制=je1gyzw、审阅=自检、版本=V1.0、物料编码=ENV-MON-001；排版开始前写入三页并回读校验。
- 就近约束（`schematic.json` → `near`）：C1–C15 去耦电容就近所属芯片电源脚，R5/R6/R7/R10 就近对应信号脚，共 19 项全部通过（阈值见配置）。
- 全图元检查：器件、模块框、文字、导线均不出 A4 图框、不压标题栏（`titleBlockHits=0`）；器件重叠 0；未用引脚 44/44 已放非连接标识（`badNoConnect=[]`）。
- P1 质量规则：
  - **信号域**：模块标 `domain`（power/analog/digital/mixed），同页同域连续；地网络检查 `GND` 单地通过（多地域时须有 0Ω/磁珠等跨接器件并说明回流）；网标命名 lint 29/29 合法。
  - **注意事项 notes**：3 条（USB-C 受电识别、CO2/VOC 远离热源与 ZPH01 5V、触摸屏 I2C 上拉）自动放入空白区并避让模块框/图例/标题栏。
  - **系统框图/电源树**：多页自动在 P1 空白处生成，含各页模块流向、`VBUS_5V(5V) → U7(AMS1117-3.3) → VCC_3V3(3.3V)` 电源树、负载与地网络信息；支持 `schematic.json` 的 `powerTree` 显式覆盖，自动推断会按网络电压排序并优先识别 AMS1117 等稳压器件。
  - **自动拆页**：单页模块用连接驱动排布器放不下时，按 `flow` 连续边界递归拆组（`split_module_groups`），自动调用 EDA 创建新页/改名、迁移器件、写入标题栏并保存回 `schematic.json`/`pages.json`；`WB_NO_AUTO_PAGINATE=1` 可关闭。env-monitor 当前三页均放得下，未触发拆页（报告 `autoPagination.triggered=false`）。
  - **版本管理**：`spec.json` 的 `version=V1.0` 与标题栏 `Version` 回读一致；`revisions/` 存在时报告修订列表。
  - **连线规则（新，符合原理图规范）**：电源/地、跨模块、多分支网络一律用同名网络标签（`labelOnlyNets: VCC_3V3/GND/VBUS_5V`）；只有同模块、2 端点、路径短（≤max(80mil, 1.6×曼哈顿距离) 且 ≤150mil）、拐弯 ≤2、两引脚相向顺信号流的信号才用直导线。env-monitor 结果：**电源/地直连 0**；仅 P1 `CC2`（85mil/2 弯）与 P2 `ZPH_TX`（48mil/2 弯）两段直连，P3 全部网标；网表 189/189（本次补连 141 个网标）。
  - **导线校验**：直连导线计划=创建，失败 0；`wiring` 规则逐网记录 kind/长度/拐弯数并纳入 pass；EDA 自动结点 + 网表 189/189 一致。
- 导出预览：`out/sch-p1-main-power.png`、`out/sch-p2-sensors-display.png`、`out/sch-p3-touch-display.png`；布局与规则报告 `out/schlayout-report.json`（含 `rules`、`titleBlock`、`near`、`flow`、`notes`、`wireCheck`、`blockDiagram` 等）；网表校验 `out/schematic-report.json`（189/189，含 `rules`）。

## P2 工程效率

- **并行搜索**：`library.search_batch` 改为 JS worker 池并发调用 `eda.lib_Device.search`（默认 `concurrency=4`，可调）；env-monitor 映射仍 38/38。
- **并行摆放**：`schlayout._plan_page_connections` 用 `ProcessPoolExecutor` 按模块并行评估宽度候选（`WB_NO_PARALLEL=1` 可关闭；单模块页退回串行）。env-monitor 重跑 P1/P2 报告 `parallel=true`、P3 单模块串行；排版 `pass=true`，几何与 PNG 与串行结果一致。
- **启动/停止加速**：`eda.run_invoke` 小脚本走 `lceda-pro invoke --code` 内联、大脚本走 stdin，去掉每次临时文件；新增 `wishboard open-project`（同路径活会话直接复用，实测二次调用 `reused=true`）与 `wishboard stop-service`。
- **经验循环记忆**：新增 `src/wishboard/experience.py` 与 `experience/layout.json`；每次排版记录页位号集合/模块/gap/cols/caps/pass/near/导线数，下次对相似页面按 Jaccard 相似度取通过记录的 cap 宽作为候选种子；`wishboard experience [--search U1,C1]` 可查看/检索。

## PCB 设计说明

- **板层选择**：4 层（顶/底信号 + 2、15 内层），170×120 mm。4 层已布通且 DRC 0，不需要上 6 层。
- **布局**：`wishboard pcb` 自动布局会把 21 个器件排到板外，因此改用 `.tmp/env_place.py` 手工分区摆放：LCD1 左侧、ZPH01 右上、U1 右下、USB-C1 底部、传感器与阻容分布在中间与周边。检查结果：0 器件出板、0 包围盒重叠、0 不同网焊盘重叠。
- **布线**：启用 4 个信号层后调用自动布线（PWR/GND 线宽 12 mil），完成时 551 段/64 过孔/0 飞线；保存后共线合并为 408 段，另新增 1 个 LCD_CS 换层过孔，最终 65 个过孔。
- **槽区 DRC 处理（3 → 0）**：
  1. `CC2`（层 15 水平段）：y 154.373 → 146.373（下移 8 mil）；
  2. `CC1`（层 15 水平段）：y 205.554 → 213.554（上移 8 mil）；
  3. `LCD_CS`：原层 1 水平段在 y=865 与 LCD1 槽区（bbox 2006.58..2125.69, 869.97..989.08）过近，且上方同层被 LCD_MISO(y≈841)、TOUCH_SCK(y≈824) 挡住无法平移；改为在 (1950,865) 引出到过孔 (1950,900) 换到 **2 层**，沿 y=847 越过槽上方，接回原有 (2238.43,865) 到 15 层的过孔。
- **最终核验**：DRC 0 条；飞线 0；零长线 0；Gerber 包含顶/底/内层 1/内层 2 铜层与 PTH/NPTH 钻孔文件。

## 输出文件（`cases/env-monitor/out/`）

| 文件 | 说明 |
| --- | --- |
| `Gerber.zip` | 4 层 Gerber + 钻孔 + 飞针测试文件 |
| `BOM.csv` | 物料清单（38 个位号） |
| `PickAndPlace.csv` | 坐标贴片文件（mm） |
| `Netlist.net` | PCB 网表 |
| `pcb-report.json` | PCB 最终报告（板层、走线/过孔/飞线/DRC、槽区修正） |
| `pcb-preview.png` | 终版 PCB 预览图（由导出几何渲染：L1 红、L2 绿、L15 蓝、L16 紫） |
| `sch-p1-main-power.png` / `sch-p2-sensors-display.png` / `sch-p3-touch-display.png` | 三页原理图预览 |
| `schlayout-report.json` / `schematic-report.json` / `place-report.json` | 排版规则（标题栏/越界/流向/near）与网表校验报告 |

## 说明与限制

- 本轮是**硬件原理图 + PCB**交付，不含固件代码。
- 过孔/走线为 EDA 自动布线 + 少量槽区手工修正；未做阻抗控制与 6 层方案（4 层已满足）。
- **未铺铜**：当前四层只走线，未添加内层整面地平面/覆铜（如需更低地阻抗可在后续加 GND 覆铜并重跑 DRC）。
- 制造文件编码：`BOM.csv`、`PickAndPlace.csv` 为 EDA 原生 UTF-16（Excel 可直接打开），`Netlist.net` 为 UTF-8 JSON。
- 手工布局脚本与布线/收尾脚本在本地 `.tmp/`（不入库）；工程本体在 `design/env-monitor/env-monitor.eprj3`。
- 自动拆页已接入并用临时超页工程做过端到端回归：首次运行自动拆成 4 页、迁移 38 器件、各页标题栏全部通过；修复经验种子导致的 near 组合问题（组合评分优先 `nearFail=0` 候选）后各页规则全绿。`WB_NO_AUTO_PAGINATE=1` 可关闭；需工程存在 `devices.json` 且器件可重新添加。env-monitor 三页本身放得下，未触发拆页。
