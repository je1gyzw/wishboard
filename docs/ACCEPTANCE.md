# 验收表与证据索引

> 原则：每条“通过”都指向可复核的文件、命令或真实工程；未验证/受限项单独列出，不写成已完成。

## 1. 软件能力验收

| 编号 | 验收项 | 证据 | 状态 |
| --- | --- | --- | --- |
| S1 | 统一编排 run：阶段串联、自动续跑、dry-run、异常重试、有界 auto-fix | `tests/test_orchestrator.py`（全绿）、`src/wishboard/orchestrator.py`、`cases/env-monitor/out/run-report.json` 由运行生成 | 通过（单测/模拟阶段；全链路真机 run 见 R3 备注） |
| S2 | 统一验证 verify：10 项检查（IR/映射/I2C 上拉/去耦/电源地/工程/逐引脚/排版/PCB/制造文件） | `cases/env-monitor/out/verify-report.json`（10/10）、`cases/real-verify2/out/verify-report.json`（10/10）、`tests/test_verify.py` | 通过 |
| S3 | 电气预检确定性规则 | `tests/test_verify.py::test_verify_electrical_prechecks_detect_issues`、`src/wishboard/verify.py` | 通过 |
| S4 | MCP 工具面：14 工具 + structuredContent 信封 | `tests/test_mcp.py`、`tests/test_mcp_stdio.py`（真实子进程 stdio 握手/tools list/tools call） | 通过 |
| S5 | 改版 v2：修订链、锁继承、引脚级锁、unlock、恢复任意版本 | `tests/test_revise.py`、`src/wishboard/revise.py`、`tests/test_experience.py` | 通过 |
| S6 | PCB 智能布局：聚类/去耦就近/可选连接器贴边/热源安全距离/铜层配置 | `tests/test_pcb_layout.py`、`README.md`、真实工程 R1/R2 | 通过 |
| S7 | PCB 经验闭环：`experience/pcb.json` 记录与建议 | `tests/test_experience.py`、`tests/test_pcb_layout.py::test_experience_suggestions_fill_only_missing_rules` | 通过 |
| S8 | 多页 repair：跨 3 页查询 38 器件引脚 | `tests/test_repair.py::test_pins_js_scans_all_schematic_pages`、`cases/env-monitor-verify/out/repair-report.json` | 通过（真实工程） |
| S9 | 自动拆页可靠性：增量落盘、等待缩短、超时 300s | `tests/test_schlayout_split.py`、`src/wishboard/schlayout.py` | 代码/单测通过；真机多页拆页回归受阻（见第 3 节） |
| S10 | 槽区探测与违例报告：slotRegions / slotViolations / verify 人工修正步骤 | `tests/test_pcb_layout.py`、`tests/test_verify.py`、`src/wishboard/pcb.py`、`src/wishboard/verify.py` | 通过（单测；真实 R2 报告为加入槽区明细前生成） |
| S10 | 排版无经验种子越界保护 | `tests/test_schlayout_split.py::test_plan_fits_sheet_rejects_overflow`、`src/wishboard/schlayout.py` | 通过（单测） |

## 2. 真实嘉立创EDA工程验证

### R1 · 555 呼吸灯验证工程

- 工程：`design/wb-real-verify2/wb-real-verify2.eprj3`
- 案例：`cases/real-verify2/`（60×45 mm，27 器件 / 23 网络 / 82 端点）
- 结果：
  - `map` 27/27 → `place` 27/27 → `repair` 10 条引脚重映射 → `layout` 7 模块 / 重叠 0 → `schematic` **82/82** → `pcb` → `verify` **10/10**
  - 规则开启：0 飞线 / **0 DRC** / 325 走线 / 52 过孔；`clusters=5`，`near 3/3/0`
  - `--no-layout-rules`：0 飞线 / 0 DRC / 314 走线 / 60 过孔
- 证据：`cases/real-verify2/out/verify-report.json`、`out/pcb-report.json`、`out/Gerber.zip`

### R2 · 环境监测验证工程（新工程，不动原 env-monitor）

- 工程：`design/wb-env-verify/wb-env-verify.eprj3`
- 案例：`cases/env-monitor-verify/`（240×180 mm，4 层，38 器件 / 73 网络 / 189 端点）
- 结果：
  - `place` 38/38 → `repair` 38 器件 0 未解析 → `layout` 3 页全通过 → `schematic` **189/189** → `pcb` 0 飞线 / 577 走线 / 61 过孔 / **DRC 5** → `verify` **9/10**
  - `layoutRules`：`clusters=5`，`near 19/19` 落位（fallback 0），热源 separation 4/4 alreadyOk
  - 2 层 200×140 对照：13 飞线 / 24 DRC；启用 4 层配置后飞线清零
  - 未通过项：5 条 `Track-Slot Region`（EDA 自动布线器不避让槽区；`--slot-fix` 实测失败回退；新版本 verify 已支持基于 `slotViolations` 输出坐标/图层与人工修正步骤，R2 现有报告为加入该明细前生成）
- 证据：`cases/env-monitor-verify/out/verify-report.json`、`out/pcb-report.json`、`out/schlayout-report.json`、`out/schematic-report.json`

### R3 · 原 env-monitor 案例（已有手工 PCB）

- `wishboard verify cases/env-monitor`：**10/10 通过**（189/189、3 页排版、PCB 0 飞线 / 0 DRC / 408 走线 / 65 过孔、制造文件完整）
- 证据：`cases/env-monitor/out/verify-report.json`

## 3. 尚未验证 / 受限项

| 项 | 现状 |
| --- | --- |
| 槽区自动避让 / DRC 0（环境监测） | 自动布线器不避让槽区；`--slot-fix` 实测仍失败回退；已提供槽区探测、违例坐标/图层与人工指引 |
| 自动拆页真实多页回归 | 已完成增量落盘与等待/超时优化并单测通过；真机回归在独立工程触发自动拆页时 `createSchematicPage` 返回空（`CREATE_FAIL`）：已实测 headless/可见窗口、新会话、`waitForReady`（ready）、打开文档、传入 uuid/name/对象、offline 与 half_offline 模式、重新 openProject 均返回空；仅在 `place` 新建工程阶段建页成功。错误提示已改为可操作说明；后续可在 `place` 阶段预建页或客户端手动建页后重试。临时工程已清理 |
| 全链路 `run` 单命令真机回归 | 各阶段均已在真实工程逐步验证；`run` 的编排/auto-fix 由模拟阶段测试覆盖 |
| MCP 外部宿主（Claude/Cursor）人工联调 | 已通过真实子进程 stdio 测试；尚未在第三方宿主 GUI 中演示 |
| 热源/禁布规则真实移动案例 | 真实环境工程 separation 4/4 为 alreadyOk（未触发移动）；移动路径由单测/JS 逻辑覆盖 |
| 2D 功能区块布局 | 已评估（见 `docs/plans/PCB-LAYOUT-V3.md`），暂未替换现有聚类排序 + 兜底打包 |
| 6 层 / 内层覆铜 / 安装孔 | `layers` 配置支持 2..6（4 层真实验证通过）；6 层与内层覆铜受 EDA API 限制未完成实测；安装孔未自动生成 |
| 客户端 ERC 自动读取 | CLI `sch_Drc.check` 不支持；由 `verify` 确定性电气预检部分替代 |
| 开放平台选型/报价 | 依赖接口权限审核，当前未接入 `parts`/`quote` |
| 固件 / 硬件打板 | 按约定本阶段暂缓 |
