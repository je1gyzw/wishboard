# 验收表与证据索引

> 原则：每条“通过”都指向可复核的文件、命令或真实工程；未验证/受限项单独列出，不写成已完成。

## 1. 软件能力验收

| 编号 | 验收项 | 证据 | 状态 |
| --- | --- | --- | --- |
| S1 | 统一编排 run：阶段串联、自动续跑、dry-run、异常重试、有界 auto-fix（含槽区自动启用 `slot_fix`） | `tests/test_orchestrator.py`（全绿）、`src/wishboard/orchestrator.py`、`docs/probes/RUN-VERIFY-REAL2-COPY.json` | 通过（单测/模拟阶段；真实单命令 `run --auto-fix` 在 real-verify2 副本自动执行 group→repair→layout→schematic→pcb→verify 并通过 10/10；从 plan/map/place 起的全从零真机单命令与槽区 auto-fix 真实二次重试尚未跑） |
| S2 | 统一验证 verify：10 项检查（IR/映射/I2C 上拉/去耦/电源地/工程/逐引脚/排版/PCB/制造文件） | `cases/env-monitor/out/verify-report.json`（10/10）、`cases/real-verify2/out/verify-report.json`（10/10）、`cases/env-monitor-verify/out/verify-report.json`（10/10）、`tests/test_verify.py` | 通过 |
| S3 | 电气预检确定性规则 | `tests/test_verify.py::test_verify_electrical_prechecks_detect_issues`、`src/wishboard/verify.py` | 通过 |
| S4 | MCP 工具面：14 工具 + structuredContent 信封 | `tests/test_mcp.py`、`tests/test_mcp_stdio.py`（真实子进程 stdio 握手/tools list/tools call） | 通过 |
| S5 | 改版 v2：修订链、锁继承、引脚级锁、unlock、恢复任意版本 | `tests/test_revise.py`、`src/wishboard/revise.py`、`tests/test_experience.py` | 通过 |
| S6 | PCB 智能布局：聚类/去耦就近/可选连接器贴边/热源安全距离/铜层配置 | `tests/test_pcb_layout.py`、`README.md`、真实工程 R1/R2 | 通过 |
| S7 | PCB 经验闭环：`experience/pcb.json` 记录与建议 | `tests/test_experience.py`、`tests/test_pcb_layout.py::test_experience_suggestions_fill_only_missing_rules` | 通过 |
| S8 | 多页 repair：跨 3 页查询 38 器件引脚 | `tests/test_repair.py::test_pins_js_scans_all_schematic_pages`、`cases/env-monitor-verify/out/repair-report.json` | 通过（真实工程） |
| S9 | 自动拆页可靠性：增量落盘、等待缩短、超时 300s、备用图页复用（已用页排除 + 空页检测） | `tests/test_schlayout_split.py`、`tests/test_place_spares.py`、`src/wishboard/schlayout.py`、`src/wishboard/place.py`、真实 R4 | 通过（R4 单次真实拆页结果已落盘；首轮触发报告被后续重跑覆盖未留存；空页检测真机探测通过；多组连续拆页待更多案例触发） |
| S10 | 槽区探测、违例报告与自动绕行：slotRegions / slotViolations / verify 人工步骤 / `--slot-fix` 分层避障与回退 / `run --auto-fix` 槽区 retry | `tests/test_pcb_layout.py`、`tests/test_verify.py`、`tests/test_orchestrator.py::test_auto_fix_pcb_enables_slot_fix_on_slot_drc`、`src/wishboard/pcb.py`、`src/wishboard/orchestrator.py`、`docs/probes/SLOTFIX-VERIFY-COPY.json`、真实 R2 | 通过（单测；真实工程副本端到端 `pcb --slot-fix` 5→0、DRC 0、verify 10/10，已同步回基线 R2 并重跑 verify 10/10；重开/强制回退验证通过） |
| S11 | 排版无经验种子越界保护 | `tests/test_schlayout_split.py::test_plan_fits_sheet_rejects_overflow`、`src/wishboard/schlayout.py` | 通过（单测） |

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
  - 加固后验证（工程副本）：`AUTO_SPLIT_JS` 选择备用页时排除已用页名并调用 `getAllPrimitiveId("part")` 检查空页；副本实测各页器件数为 主控与电源 21 / `SPARE_1` 17 / `SPARE_2` 0 / `SPARE_3` 0，即再次拆页会跳过非空 `SPARE_1` 而选用 `SPARE_2`；多组连续拆页尚未在真机触发（当前案例拆为 2 页即满足排版）。
- 证据：`cases/auto-split-verify2/out/schlayout-report.json`、`cases/auto-split-verify2/schematic.json`、`pages.json`

## 3. 尚未验证 / 受限项

| 项 | 现状 |
| --- | --- |
| 槽区自动避让 / DRC 0（环境监测） | 基线 `design/wb-env-verify` 已应用槽区自动绕行结果，`pcb` 0 飞线 / 0 DRC、`verify` 10/10（见 R2）。限制：`--slot-fix` 仍默认关闭但 `run --auto-fix` 会在 PCB 出现槽区 DRC 时自动启用一次；目前绕行算法只处理 `Track-Slot Region`，焊盘按圆近似且未覆盖板边/keepout 障碍；换层仅在两端已有同网过孔且叠层可读时启用，不自动加过孔、不重新检查飞线；其他槽区规则类型（Via/Pad/Hole-Slot Region）尚未自动绕行 |
| 自动拆页真实多页回归 | 已通过备用图页方案解决（见 R4）：`place` 保守预建 `SPARE_n`，自动拆页复用前排除已用页名并检查空页、增量落盘；直接 `createSchematicPage` 在本地重开工程仍返回空（已实测 headless/可见/ready/offline/half_offline/openProject 均失败），若备用页未预建则仍会明确报 `CREATE_FAIL` 并提示手动建页；多组连续拆页待真实多页案例触发 |
| 全链路 `run` 单命令真机回归 | 已在 real-verify2 副本上真机验证 `run --auto-fix` 自动执行 group→repair→layout→schematic→pcb→verify 并 10/10（见 R1）；从 plan/map/place 起的全从零单命令尚未重跑；槽区 auto-fix 的真实二次重试仅由单测覆盖（`pcb --slot-fix` 本身已在 R2 副本端到端真机通过）；practice-555/esp12f 的 layoutRules 开关矩阵尚未重跑 |
| MCP 外部宿主（Claude/Cursor）人工联调 | 已通过真实子进程 stdio 测试；尚未在第三方宿主 GUI 中演示 |
| 热源/禁布规则真实移动案例 | 真实环境工程 separation 4/4 为 alreadyOk（未触发移动）；移动路径由单测/JS 逻辑覆盖 |
| 2D 功能区块布局 | 已评估（见 `docs/plans/PCB-LAYOUT-V3.md`），暂未替换现有聚类排序 + 兜底打包 |
| 6 层 / 内层覆铜 / 安装孔 | `layers` 配置支持 2..6（4 层真实验证通过）；6 层与内层覆铜受 EDA API 限制未完成实测；安装孔未自动生成 |
| 客户端 ERC 自动读取 | CLI `sch_Drc.check` 不支持；由 `verify` 确定性电气预检部分替代 |
| 开放平台选型/报价 | 依赖接口权限审核，当前未接入 `parts`/`quote` |
| 固件 / 硬件打板 | 按约定本阶段暂缓 |
