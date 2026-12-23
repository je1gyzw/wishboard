# 验收表与证据索引

> 原则：每条“通过”都指向可复核的文件、命令或真实工程；未验证/受限项单独列出，不写成已完成。

## 1. 软件能力验收

| 编号 | 验收项 | 证据 | 状态 |
| --- | --- | --- | --- |
| S1 | 统一编排 run：阶段串联、自动续跑、dry-run、异常重试、有界 auto-fix（含槽区自动启用 `slot_fix`） | `tests/test_orchestrator.py`（全绿）、`src/wishboard/orchestrator.py`、`docs/probes/RUN-VERIFY-REAL2-COPY.json`、`docs/probes/RUN-ENV-SLOTFIX-AUTOFIX.json` | 通过（真实单命令 `run --auto-fix` 在 real-verify2 副本 group→verify 10/10；在修复前环境监测副本 `--from pcb --to verify --auto-fix` 触发 `enable-slot-fix` 重试并通过 10/10；从 map 起跑因当前 headless 会话库检索 0 候选失败，见 R5） |
| S2 | 统一验证 verify：10 项检查（IR/映射/I2C 上拉/去耦/电源地/工程/逐引脚/排版/PCB/制造文件） | `cases/env-monitor/out/verify-report.json`（10/10）、`cases/real-verify2/out/verify-report.json`（10/10）、`cases/env-monitor-verify/out/verify-report.json`（10/10）、`tests/test_verify.py` | 通过 |
| S3 | 电气预检确定性规则 | `tests/test_verify.py::test_verify_electrical_prechecks_detect_issues`、`src/wishboard/verify.py` | 通过 |
| S4 | MCP 工具面：14 工具 + structuredContent 信封 | `tests/test_mcp.py`、`tests/test_mcp_stdio.py`（真实子进程 stdio 握手/tools list/tools call） | 通过 |
| S5 | 改版 v2：修订链、锁继承、引脚级锁、unlock、恢复任意版本 | `tests/test_revise.py`、`src/wishboard/revise.py`、`tests/test_experience.py` | 通过 |
| S6 | PCB 智能布局：聚类/去耦就近/可选连接器贴边/热源安全距离/铜层配置 | `tests/test_pcb_layout.py`、`README.md`、真实工程 R1/R2 | 通过 |
| S7 | PCB 经验闭环：`experience/pcb.json` 记录与建议 | `tests/test_experience.py`、`tests/test_pcb_layout.py::test_experience_suggestions_fill_only_missing_rules` | 通过 |
| S8 | 多页 repair：跨 3 页查询 38 器件引脚 | `tests/test_repair.py::test_pins_js_scans_all_schematic_pages`、`cases/env-monitor-verify/out/repair-report.json` | 通过（真实工程） |
| S9 | 自动拆页可靠性：增量落盘、等待缩短、超时 300s、备用图页复用（已用页排除 + 空页检测） | `tests/test_schlayout_split.py`、`tests/test_place_spares.py`、`src/wishboard/schlayout.py`、`src/wishboard/place.py`、真实 R4、`docs/probes/AUTOSPLIT-MULTI-VERIFY.json` | 通过（R4 单次真实拆页；R5 多组真机拆成 3 页并依次复用 SPARE_1/SPARE_2；首轮 triggered=true 报告已单独留存；修正测试案例域后重跑 pass=true） |
| S10 | 槽区探测、违例报告与自动绕行：slotRegions / slotViolations / verify 人工步骤 / `--slot-fix` 精确焊盘/板框/换层绕行与回退 / `run --auto-fix` 槽区 retry | `tests/test_pcb_layout.py`、`tests/test_verify.py`、`tests/test_orchestrator.py::test_auto_fix_pcb_enables_slot_fix_on_slot_drc`、`src/wishboard/pcb.py`、`src/wishboard/orchestrator.py`、`docs/probes/SLOTFIX-VERIFY-COPY.json`、`docs/probes/SLOTFIX-N2-VERIFY.json`、真实 R2/R5 | 通过（单测；N2 精确 RECT/OVAL 焊盘、板框边界、通孔锚点、受控自动过孔与逐项回退、未支持槽区类型上报；环境监测副本 5→0 DRC；`run --auto-fix` 真实二次重试 10/10） |
| S11 | 排版无经验种子越界保护 | `tests/test_schlayout_split.py::test_plan_fits_sheet_rejects_overflow`、`src/wishboard/schlayout.py` | 通过（单测） |
| S12 | 布局规则越界回退 + 6 层/内层覆铜（实验）：`row-overflow` 回退、`layers=6`、`innerPour` 局部矩形覆铜 | `tests/test_pcb_layout.py::test_prepare_js_has_layout_overflow_fallback`、`test_inner_pours_config_and_pour_js`、`docs/probes/RULES-MATRIX-AND-MAP-RUN.json`、`docs/probes/SIX-LAYER-VERIFY-2026-12-23.json` | 通过（practice-555 规则开启回退后 0 飞线/0 DRC；esp12f 6 层 0 飞线/0 DRC 且 Gerber 含 G1~G4；局部矩形内层覆铜 pouredCount=1；整板大覆铜仍返回 0） |
| S13 | 差分对/叠层/层数元数据与实现：IR/WishSpec `board_layers` / `board_thickness_mm` / `differential_pairs`；PCB 创建 EDA 差分对 + `pairClasses` + 叠层读回；verify 检查层数/板厚/差分对；库检索冷启动重试 | `tests/test_ir.py`、`tests/test_pcb_layout.py::test_differential_pairs_config_route_and_layer_fallback`、`tests/test_verify.py::test_check_pcb_verifies_layers_stackup_and_diff_pairs`、`tests/test_library.py`、`cases/esp-hdmi-bridge/out/pcb-report.json` | 通过（单测；新工程真机：4 层启用、叠层读回 1.600mm、9 个差分对创建/回读、0 飞线；**100Ω 阻抗无求解接口，仅记录目标未验证**；差分长度 DRC 9 条未清零，见 R6） |

## 2. 真实嘉立创EDA工程验证

### R1 · 555 呼吸灯验证工程

- 工程：`design/wb-real-verify2/wb-real-verify2.eprj3`
- 案例：`cases/real-verify2/`（60×45 mm，27 器件 / 23 网络 / 82 端点）
- 结果：
  - `map` 27/27 → `place` 27/27 → `repair` 10 条引脚重映射 → `layout` 7 模块 / 重叠 0 → `schematic` **82/82** → `pcb` → `verify` **10/10**
  - 规则开启：0 飞线 / **0 DRC** / 325 走线 / 52 过孔；`clusters=5`，`near 3/3/0`
  - `--no-layout-rules`：0 飞线 / 0 DRC / 314 走线 / 60 过孔
  - 单命令回归（案例与工程副本 `.tmp/run-real2`，不改仓库基线）：`wishboard run --auto-fix` 自动执行 group→repair→layout→schematic→pcb→verify，全部通过、`verify` **10/10**（pcb 0 飞线 / 0 DRC / 325 走线 / 52 过孔），耗时约 81s；证据 `docs/probes/RUN-VERIFY-REAL2-COPY.json`
- 证据：`cases/real-verify2/out/verify-report.json`、`out/pcb-report.json`、`out/Gerber.zip`、`docs/probes/RUN-VERIFY-REAL2-COPY.json`

### R2 · 环境监测验证工程（新工程，不动原 env-monitor）

- 工程：`design/wb-env-verify/wb-env-verify.eprj3`
- 案例：`cases/env-monitor-verify/`（240×180 mm，4 层，38 器件 / 73 网络 / 189 端点）
- 结果：
  - `place` 38/38 → `repair` 38 器件 0 未解析 → `layout` 3 页全通过 → `schematic` **189/189**
  - 初始基线 `pcb`：0 飞线 / 577 走线 / 61 过孔 / **DRC 5**（5 条 `Track-Slot Region`，EDA 自动布线器不避让槽区）；对应 `verify` 9/10
  - 槽区自动绕行后（先在工程副本端到端运行完整 `wishboard pcb --slot-fix`，再把修复后的工程与制造文件/报告同步回基线并重跑 `verify`）：**0 飞线 / 577 走线 / 61 过孔 / DRC 0**，`slotFix` 5 条全部绕行（CC1 由 15 层换到 16 层、VBUS_5V 换层、VCC_3V3/GND/MCU_USART3_RX 同层绕行），四份制造文件齐全；基线 `verify` **10/10**
  - `layoutRules`：`clusters=5`，`near 19/19` 落位（fallback 0），热源 separation 4/4 alreadyOk；2 层 200×140 对照：13 飞线 / 24 DRC，启用 4 层配置后飞线清零
  - 补充验证（最早在工程副本 `.tmp/probe-slotfix-evidence` 上单跑槽区阶段，证据 `docs/probes/SLOTFIX-VERIFY-COPY.json`）：重开工程复查 issues 0 / slot 0；强制 `out.kept=false` 回退验证 DRC 5→0→5、走线 528→538→528、`revertUncertain=false`
  - 说明：当前 `out/pcb-report.json` 的 `slotFix.backupDir`/`sessionId` 来自上述副本运行，工程与制造文件已同步回基线；同步后重新打开基线工程做实时只读 `pcb_Drc.checkDetailed` 复核：`issues=0 / slot=0`；基线工程 `design/wb-env-verify` 已不再是 5 条违例状态
- 证据：`cases/env-monitor-verify/out/verify-report.json`（10/10）、`out/pcb-report.json`（`slotFix.kept=true`、`remaining=0`）、`out/schlayout-report.json`、`out/schematic-report.json`、`docs/probes/SLOTFIX-VERIFY-COPY.json`

### R3 · 原 env-monitor 案例（已有手工 PCB）

- `wishboard verify cases/env-monitor`：**10/10 通过**（189/189、3 页排版、PCB 0 飞线 / 0 DRC / 408 走线 / 65 过孔、制造文件完整）
- 证据：`cases/env-monitor/out/verify-report.json`

### R4 · 自动拆页真机回归工程

- 工程：`design/wb-autosplit-verify2/wb-autosplit-verify2.eprj3`
- 案例：`cases/auto-split-verify2/`（38 器件，8 个模块全部放在单页以强制触发自动拆页）
- 配置：`sparePages: 3`，`place` 在新建工程阶段预建 `SPARE_1/2/3` 备用页
- 结果：
  - 首次 layout 触发自动拆页：复用 `SPARE_1`，将 8 个模块拆成“主控与电源”(21 器件 / 4 模块) 与 `SPARE_1`(17 器件 / 4 模块) 两页，`schematic.json`/`pages.json` 立即落盘（首轮 `autoPagination.triggered=true` 报告已被后续重跑覆盖，未单独留存）；
  - 当前 `out/schlayout-report.json` 是修正该测试案例的域顺序/关闭系统框图后的重跑：`autoPagination.triggered=false`（两页已存在），两页均在图内、重叠 0、压标题栏 0、**报告通过**，页内实际器件数 21 / 17；
  - 说明：EDA 本地重开工程后 `createSchematicPage` 返回空的问题由预建备用页方案绕过；备用页共用名保留 `SPARE_1`（改名接口在重开工程上未生效）。
  - 加固后验证（工程副本）：`AUTO_SPLIT_JS` 选择备用页时排除已用页名并调用 `getAllPrimitiveId("part")` 检查空页；副本实测各页器件数为 主控与电源 21 / `SPARE_1` 17 / `SPARE_2` 0 / `SPARE_3` 0，即再次拆页会跳过非空 `SPARE_1` 而选用 `SPARE_2`；多组连续拆页真机验证见 R5。
- 证据：`cases/auto-split-verify2/out/schlayout-report.json`、`cases/auto-split-verify2/schematic.json`、`pages.json`

### R5 · N1–N3 真机验收（2026-12-23 第二轮）

- **N1-1 多组自动拆页**：合成案例（62 器件 / 10 模块 / `sparePages=5`，新工程 `wb-autosplit-verify3`）真机 place 62/62，layout 首次 `autoPagination.triggered=true`，拆成 3 页：主控与电源 10 器件、`SPARE_1` 18 器件、`SPARE_2` 34 器件，两次复用分别得到 `reusedSpare=SPARE_1`、`SPARE_2`，三页 `insideSheet=true` / 重叠 0 / 压标题栏 0；首轮整体失败仅因测试案例域配置（`passive` 非法、`analog` 被 mixed 隔开），修正测试案例域后重跑 layout `pass=true`。证据 `docs/probes/AUTOSPLIT-MULTI-VERIFY.json`、`AUTOSPLIT-MULTI-FIRST.json`、`AUTOSPLIT-MULTI-SECOND.json`。
- **N1-2 槽区 auto-fix 真实二次重试**：从 `9af55be` 恢复修复前环境监测工程副本，运行 `wishboard run --from pcb --to verify --auto-fix`：第一次 PCB 槽区 DRC 失败后自动 `enable-slot-fix`，第二次 PCB `slotFix.kept=true`、0 飞线/0 DRC，`verify` **10/10**；证据 `docs/probes/RUN-ENV-SLOTFIX-AUTOFIX.json`。
- **N1-3 规则矩阵与 run**：`practice-555` 规则开启初次因聚类顺序行高溢出越界（19 飞线 / 41 DRC），加入 `row-overflow` 回退后规则开启 **pass=true**（0 飞线/0 DRC/377 走线/75 过孔）；规则关闭 pass=true（0/0/379/65）。`esp12f-core4l` 规则开启 pass=true（0 飞线/0 DRC/259 走线/43 过孔），规则关闭 0 飞线/1 条 `Track-Slot Region` DRC。从 `map` 起的 `run` 在 map 阶段失败（8 个唯一 part 均 0 候选、27 器件未匹配），当前 headless 会话库检索环境不可用，需在线/带库会话重跑。证据 `docs/probes/RULES-MATRIX-AND-MAP-RUN.json`。
- **N2 槽区算法增强**：精确 RECT/OVAL 焊盘、板框边界、通孔焊盘锚点、受控自动过孔与逐项回退、未支持槽区类型上报；在修复前环境监测副本 5 条 `Track-Slot Region` 上复验 5→0 DRC（`viasAdded=0`、`unsupported={}`）。证据 `docs/probes/SLOTFIX-N2-VERIFY.json`。
- **N3 六层/内层覆铜**：`setTheNumberOfCopperLayers(6)` 回读启用铜层=6（Top/Bottom/Inner1-4）；`esp12f-core4l` 副本 6 层完整 pcb **pass=true**（0 飞线/0 DRC/263 走线/37 过孔，Gerber 19 条目含 GTL/GBL/G1~G4 共 6 个铜层）。内层覆铜：创建边框并保存后按层重建，小矩形(800×600) 可得到 1 个 Poured；整板/中等大覆铜重建返回 0；流水线 `innerPour` 局部矩形真机 pass=true（`pouredCount=1`），整板配置 pouredCount=0。`real-verify2` 6 层副本 0 飞线/292 走线/52 过孔，但留 1 条内层 `Track-Slot Region` DRC，槽区脚本在该紧凑板无干净候选。证据 `docs/probes/SIX-LAYER-VERIFY-2026-12-23.json`。

### R6 · ESP-HDMI-Bridge 新工程（2026-12-23）

- 需求：ESP32-P4 的 MIPI-DSI 转 HDMI 转接板（LT8912B），40×50mm、1.6mm、4 层，MIPI/LVDS/HDMI 差分 100Ω 目标。
- 用户确认：仅转接板（MIPI-DSI FPC 15P + LT8912B + HDMI-A，不含 ESP32-P4）；5V 2P 排针 + 板载 3.3V/1.8V LDO。
- 案例/工程：`cases/esp-hdmi-bridge/`、`design/esp-hdmi-bridge/esp-hdmi-bridge.eprj3`。
- 流程结果：
  - `plan`（DeepSeek `deepseek-flash`）：生成规格（9 条验收项 + 11 条 missing）与初版 IR；人工按真实库器件与 LT8912B 参考设计校正为 24 器件 / 30 网络 / 129 端点 / 9 差分对；
  - `map` **24/24** 命中真实库（LT8912B、HDMI-A、FH41-15S-0.5SH、AMS1117-3.3、AMS1117-1.8-EV、HY25MSMD3225JB1R30、XH2.54-2P/4P、Res_0805/CAP_0805）；
  - `place` 24/24、`repair` 0 未解析、`layout` 自动拆页 3 页并全部通过、`schematic` **129/129**；
  - `pcb`：启用铜层 `[1,2,15,16]`，`getStackup.totalThickness = 62.993mil = 1.600mm`（只读接口）；9 个差分对全部创建并回读；`pairClasses` width 6mil / gap 6mil / guard 12mil；**0 飞线** / 721 走线 / 58 过孔 / 四份制造文件齐全；**DRC 9 条**（7 条 `differentialPair` 长度容差、1 条 `Hole-Hole`、1 条 `Track-Via`）；
  - 尝试参数：`pair={skew:8,twist:true}`、`routeRules.holeToHole=50` 后仍未消除长度 DRC；EDA 极速引擎不会自动蛇形等长；
  - `verify`：**9/10**（仅 `pcb` 失败；其余全通过）。
- 100Ω 阻抗：无 EDA 阻抗求解/校验 API，且无板厂叠层介质参数；线宽/间距为占位规则，**未验证 100Ω 阻抗管控**；规格 A2/A3/A7/A9 标为 manual/simulation。
- 证据：`cases/esp-hdmi-bridge/README.md`、`out/pcb-report.json`（含 `stackup`/`differentialPairs`/`pairClasses`/`differentialPairResults`）、`out/verify-report.json`、`out/schematic-report.json`、`out/schlayout-report.json`、`out/Gerber.zip`。

## 3. 尚未验证 / 受限项

| 项 | 现状 |
| --- | --- |
| 槽区自动避让 / DRC 0（环境监测） | 基线 `design/wb-env-verify` 已应用槽区自动绕行结果，`pcb` 0 飞线 / 0 DRC、`verify` 10/10（见 R2）。N2 已支持精确 RECT/OVAL 焊盘、板框边界（0..W/H 矩形）、通孔焊盘锚点、受控自动过孔（仅在端点不压 SMD 焊盘时允许，改后仍做总 DRC 校验并回退）、逐项回退；未支持类型在 `slotFix.skipped/unsupported` 上报。限制：仍只自动绕行 `Track-Slot Region`；无 keepout API；自动过孔分支未在真机触发（环境监测两端已有同网过孔）；不重新检查飞线；6 层 real-verify2 副本的 1 条穿槽未找到无新增违例候选 |
| 自动拆页真实多页回归 | 已通过备用图页方案解决（见 R4/R5）：`place` 保守预建 `SPARE_n`，自动拆页复用前排除已用页名并检查空页、增量落盘；多组真机拆成 3 页并依次复用 `SPARE_1/SPARE_2`（R5）；直接 `createSchematicPage` 在本地重开工程仍返回空（已实测 headless/可见/ready/offline/half_offline/openProject 均失败），若备用页未预建则仍会明确报 `CREATE_FAIL` 并提示手动建页 |
| 全链路 `run` 单命令真机回归 | 已在 real-verify2 副本真机验证 group→verify 10/10；在环境监测修复前副本真机验证 `--from pcb --to verify --auto-fix` 的槽区二次重试 10/10（R5）；从 `map` 起的 `run` 因当前 headless 会话库检索 0 候选在 map 阶段失败（需在线/带库会话重跑）；`practice-555`/`esp12f-core4l` 规则矩阵已跑（R5） |
| MCP 外部宿主（Claude/Cursor）人工联调 | 已通过真实子进程 stdio 测试；尚未在第三方宿主 GUI 中演示 |
| 热源/禁布规则真实移动案例 | 真实环境工程 separation 4/4 为 alreadyOk（未触发移动）；移动路径由单测/JS 逻辑覆盖 |
| 2D 功能区块布局 | 已评估（见 `docs/plans/PCB-LAYOUT-V3.md`），暂未替换现有聚类排序 + 兜底打包 |
| 6 层 / 内层覆铜 / 安装孔 | 6 层：G6-1 回读启用铜层=6；G6-2 `esp12f-core4l` 6 层 0 飞线/0 DRC，Gerber 含 GTL/GBL/G1~G4；`real-verify2` 6 层 0 飞线但 1 条内层穿槽未过 0 DRC。内层覆铜：需先 save 再 rebuild；仅小矩形(800×600)重建出 1 个 Poured，整板/中等大覆铜返回 0，作为实验性 `innerPour` 局部覆铜能力提供。安装孔：未找到独立 Hole API，未自动生成 |
| 100Ω 差分阻抗 / 差分等长 | EDA 无阻抗求解/校验 API，无法按叠层介质计算 100Ω；当前仅记录 100Ω 目标、按 pairClasses 布线，线宽/间距为占位值。极速自动布线器不会自动蛇形等长，ESP-HDMI-Bridge 9 对中 7 对超过默认 0.254mm 长度容差；可人工修线或后续实现等长/蛇形算法。另 EDA DRC 规则配置名为“JLCPCB Capability(Two Layers Board)”（只读查询），规则切换未做 |
| 客户端 ERC 自动读取 | CLI `sch_Drc.check` 不支持；由 `verify` 确定性电气预检部分替代 |
| 开放平台选型/报价 | 依赖接口权限审核，当前未接入 `parts`/`quote` |
| 固件 / 硬件打板 | 按约定本阶段暂缓 |
