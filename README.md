# WishBoard（许愿板）

> 一句话到一块能下厂的板。
> **#嘉立创EDA AI生态热身赛** · AI Agent 赛道

输入一句产品构想，Agent 拆解功能指标、选型、生成**可编辑**的原理图与 PCB，导出 BOM / Gerber / 贴片坐标 / 网表。

四条链路——愿望→规格→IR、IR→库器件、IR→原理图、IR→PCB——都已在本机实测跑通，每一步都有可回读的断言和报告，证据见下面的案例表。

> 状态：**4 个案例端到端全绿（2026-12-12）**，52 次提交已推送公开仓库。
> 本文只写已经跑通的能力；计划中但尚未实现的集中在下一节，**不混进功能描述**。

## 能力边界（已实现 / 未实现）

已实现并且有实测记录：

| 能力 | 命令 | 实测证据 |
| --- | --- | --- |
| 愿望 → 规格 → IR | `plan` | llm-555，27 器件 / 34 网络 / 89 端点，模型输出未过自检时回喂修好 |
| IR 器件 → 立创库器件 | `map` | car-taillight 48/48、llm-555 27/27 |
| 建工程 + 摆放器件 | `place` | car-taillight 48/48 无失败 |
| 引脚名修正 IR 引脚号 | `repair` | llm-555 的 USB-C 引脚 1–6 → A4/A9/B4/B9 等；env-monitor-verify 三页工程 38 器件跨页查询通过 |
| 按网表聚功能块 | `group` | 案例 `modules.json` |
| 原理图落连接 + 逐引脚核对 | `schematic` | 4 案例 82/82、136/136、94/94、208/208 |
| 原理图排版（分模块/中文说明/模块框/直连导线/多页/重叠验收） | `layout` | esp12f-core4l 与 usb-hub-4l：重叠 0/0、重落标签后逐引脚仍全一致（79/79、149/149）；多页：hub-mp 两页 149/149、h743-fc-sch 四页 89 器件 12 模块 389/389（四页间距均 55、压标题栏 0） |
| PCB 布局/布线/DRC/四份制造文件 | `pcb` | 4 案例 0 飞线 / DRC 0，Gerber+BOM+坐标+网表 |
| PCB 智能布局规则（网表聚类功能区 + 去耦/显式 near 就近 + 可选连接器自动贴边 + 热源安全距离 + 网格兜底） | `pcb` | 真实工程 `cases/real-verify2` / `design/wb-real-verify2`（60×45，27 器件）：规则开启 0 飞线 / 0 DRC / 325 走线 / 52 过孔（near 3/3/3 落位、clusters=5）；`--no-layout-rules` 对照 0 飞线 / 0 DRC / 314 走线 / 60 过孔；`verify` 10/10 |
| 增量改版 v2（改值/换料号/增删器件/改网络 + 锁约束/引脚锁/修订链继承与回溯 + 影响报告） | `revise` | car-taillight REV-01（改值 + 收板）、REV-02（加 J2 排针并接到 VCC/GND）；改版后原理图 210/210、PCB 0 飞线 / DRC 0；临时案例验证 REV-01→REV-02 链继承、引脚锁拦截、unlock 释放、restore 回到任一版本/base（tests/test_revise.py） |
| 开放平台透传 | `openapi` | 列接口、看字段、试调用（业务接口受审核限制，见下） |
| MCP 服务端 | `mcp` | 14 个工具，stdio 方式，统一 structuredContent 信封 |

**尚未实现 / 受限**，列在这里而不是写进功能描述：

| 项 | 实际情况 |
| --- | --- |
| **4 层 / 6 层板** | 层数**可以设**（1/2 层、4 层、6 层均实测；6 层启用铜层回读=6），内层**能放铜**，Gerber 内层有铜时会出 `G1..G4`。`esp12f-core4l` 6 层实测 0 飞线/0 DRC，Gerber 含 GTL/GBL/G1~G4；`real-verify2` 6 层仍有 1 条内层穿槽未过 0 DRC。内层覆铜：需先保存再重建，**仅小矩形区域能重建出填充**，整板/大区域 rebuild 返回 0；作为实验性 `innerPour` 配置提供。**还没做**：可靠的整板内层电源/地平面；阻抗/等长已具备设计阶段估算与后处理（见上一行与 R6），但 EDA 无阻抗求解/实测、只读叠层不可配置 |
| 接口贴边朝外 | `eda.json` 的 `edgeRefs` 可让接口类器件贴到指定板边（`{"ref":"USB-C1","side":"top"}`），不写 `side` 时按"本体超出焊盘最多的一侧"自动判——**对称封装判不准**，需要显式指定。实测：esp12f-core4l 的 Type-C 可放到上边缘且 DRC 仍是 0 |
| 差分对阻抗设计估算/等长/物理 DRC 修复 | `pcb` | 见 R6：`stackupModel` 参数化估算 100Ω 解（8.5mil/6mil，约 99.72Ω，需板厂复核）；以 DIFF net class 按设计线宽布线；自研 U 形凸起等长（按 EDA 规则容差 10mil，目标残差 2mil，最终 DRC 验收后保留否则整体回退）；物理 DRC 修复（同网独立过孔移位/删冗余、Track-Via 走线外推）。ESP-HDMI-Bridge 真机：DRC 8→0、0 飞线、9 对残差全部 ≤10mil（6 对调整到 ≤2.01mil）、verify 10/10 |
| 显式摆位 fixedPlacement / 四边接口布局 + 安装孔 | `pcb` | `eda.json.fixedPlacement` 按 mm 坐标+旋转精确摆位、`mountingHoles` 生成机械安装孔焊盘；新工程 `esp-hdmi-bridge-4edge`（50×40 横向）：HDMI 左、MIPI-DSI 右、5V 排针上、I2C 排针下 + 4 个板角 M3 安装孔，**0 飞线 / 0 DRC / 704 走线 / 65 过孔**、9 对差分等长全部 ≤10mil（6 对调至 ≤2.01mil）、`verify` **10/10**；打板前复核见 `cases/esp-hdmi-bridge-4edge/DESIGN-REVIEW.md` |
| IR 驱动自动四边布局 + 布线看门狗 | `ir/spec/pcb` | spec 新增 `interface_sides`/`mounting_holes`；IR 支持 `Component.edge`/`Component.rotation`/`mounting_holes`；`layoutRules.autoEdgeLayout` 可自动分配连接器四边并按封装关键词旋转（HDMI/FPC/排针），差分主 IC 自动居中 + 扇出 keepout halo + 障碍/安装孔冲突重排；`routeWatchdog` 支持墙钟超时取消并记录 jobId/progress/lastLog 诊断。单测 `tests/test_agent_layout_driven.py`；临时副本端到端自动布局验证 **0 飞线 / 0 DRC / 754 走线 / 77 过孔**（`docs/probes/AUTO-LAYOUT-4EDGE.json`），现有四边案例仍保留 `fixedPlacement` 作为确定性基线 |
| 打板前自动复核 `review` | `review` | 把人工复核清单变成结构化检查：BOM 缺料号/耐压规格（给无源器件选型建议）、叠层/100Ω 阻抗假设与颈缩、DRC 规则集与板层匹配、Gerber/钻孔/安装孔完整性、高引脚 IC 去耦、HPD 直连、ESD/测试点等；输出 `out/review-report.json`（阻断/可自动修复/需用户决策），`--fix` 可按 stackupModel 重算并写回 `impedanceDesign`。四边案例实测：阻断 2（无源 BOM 缺 LCSC 料号、100Ω 假设叠层待板厂确认）、警告 4、提示 5；制造文件与 4 个安装孔核对通过 |
| 布局预检与回归矩阵 | `pcb/metrics` | PREPARE 末尾输出 `layoutPrecheck`（器件重叠/越界/扇出通道阻塞/贴边或安装孔错误），未通过时在布线前直接报 `LAYOUT_PRECHECK` 并给出明细；`tools/regression_matrix.py` 汇总各案例 verify/DRC/自动布局/复核指标写入 `docs/probes/REGRESSION-MATRIX.json`（当前 16 案例：5 个 verify 10/10、11 个 DRC0） |
| 槽区（Slot Region）避让 | 自动布线器不避让槽区；布线前留空仍是最稳妥方案（放大布局间距与板框后 usb-hub-4l 穿槽 2→1→0）。事后改线 `--slot-fix` 按 DRC 对象 id 分层避障：精确 RECT/OVAL 焊盘、板框边界、通孔锚点、受控自动过孔与逐项回退；真实 env-monitor 工程副本 5 条槽区违例全部消除且整板 DRC 0；默认仍关闭（实验项，显式开启且会先备份工程目录到 .tmp）。仅自动绕行 `Track-Slot Region`，无 keepout API，其他槽区类型上报未支持。详见 `cases/usb-hub-4l/NOTES.md`、`docs/ACCEPTANCE.md` |
| 立创开放平台元器件/MRO 业务接口 | 审核未通过，`parts` / `quote` 返回 403；只保留透传命令 |
| 安装孔 | 流水线不生成，出 Gerber 前需在客户端手放 |
| ERC 自动检查 | CLI 侧 `sch_Drc.check` 报 `doctype(0) not support check sch drc`，只能人工在客户端点 |

## 环境要求

- Windows 10/11（本项目在 Windows 上开发与验证）
- Python 3.13+
- git
- 嘉立创EDA 专业版桌面客户端 >= 4.1.70（CLI 能力自该版本起提供）

## 安装

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

## 运行

```powershell
.\.venv\Scripts\wishboard.exe version    # 版本
.\.venv\Scripts\wishboard.exe doctor     # 探测 Python / git / 嘉立创EDA CLI，缺什么直接说
.\.venv\Scripts\python.exe -m pytest     # 单测
```

### PCB 流水线

```powershell
.\\.venv\\Scripts\\wishboard.exe pcb cases/practice-555          # 会话自动发现
.\\.venv\\Scripts\\wishboard.exe pcb cases/practice-555 -s <id>    # 也可显式指定
```

> 会话自动发现：优先匹配 `eda.json` 里工程路径的**用户窗口**，其次任意活着的会话；
> 都找不到时明确告诉你"先在客户端打开工程"。

一条命令跑完 **导入变更 → 布局 → 布线 → DRC → 导出**，产出 `cases/<案例>/out/` 下的
Gerber / BOM / 贴片坐标 / 网表，并写一份 `pcb-report.json`。退出码：0 = 0 飞线且 0 DRC。

- 板框默认取 `ir.json` 的 `board_mm`，可用 `--board 40x30` 覆盖；
- 布局按**焊盘真实包围盒**排布（按器件中心点估会压件）；
- 电源/地网络自动加宽到 12 mil；
- 实测：练习板 27 器件 / 383 走线 / 84 过孔 / 0 飞线 / DRC 0（走线为流水线计数；EDA 保存时会合并共线短段，回读数可能更少，见下文 llm-555 的 375 → 298）。
- **导出要用 CLI 打开的窗口**：用户自己在客户端开的窗口里 `saveFileToFileSystem` 返回 `false`（实测纯文本也写不进去），四份文件会显示 FAIL。用 `lceda-pro open --path <工程>.eprj3` 打开的窗口才能正常落盘。
- **铜层数**：`eda.json` 的 `layers`（或 `copperLayers`，2..6）会在准备阶段调用 `pcb_Layer.setTheNumberOfCopperLayers` 设置层数，`pcb-report.json` 记录实际 `layers`；不写则保持工程原层数。

#### PCB 智能布局规则（`layoutRules`）

`src/wishboard/pcb_layout.py` 在调用 EDA 前根据 `ir.json` 与案例配置计算布局计划，`PREPARE_JS` 拿着器件真实包围盒执行：

- **网表聚类**：按信号网络（排除电源/地/悬空）的共享连接度聚成连续功能区，区内用原有连接器优先/面积降序排序，避免全板散排；`modules.json` 的 `useModules` 顺序仍可在区内生效。
- **去耦/显式 near 就近**：`schematic.json` 的 `near` 规则、`eda.json` 的 `layoutRules.decapTargets`，以及自动识别的纯去耦电容（只接 power/ground 的 C*）会分配到目标器件所在簇，并在目标四周按 `decapGapMil` 起逐级找不重叠空位摆放；找不到空位自动回退原网格位置，不制造重叠。自动去耦目标只选 `U*/IC*/LCD*` 等 IC/模块位号，不会把电容挂到连接器/开关上。
- **连接器自动贴边（可选）**：`autoEdgeConnectors` 默认 **false**；显式设 true 后自动识别 `J*/P*/CN*/CON*/HDR*` 位号并加入 `edgeRefs`（显式 `edgeRefs` 优先，`USB-C1/LCD1` 等不匹配），`connectorSides: {"J1":"left"}` 可指定朝向。实测把带槽孔的 USB-C 自动贴边可能让自动布线穿槽导致 DRC 增加，因此默认关闭，按案例显式开启并复验。
- **排序**：连接器（`J*/P*/CN*...`）始终排在最前（保持原有槽区安全位置），其余器件按功能区聚类连续摆放，避免聚类把连接器挤到布线不利的位置。
- **热源/安全距离**：`thermalSensitive` × `heatSources` 生成 `thermalMinDistanceMil` 最小间距约束；`separationRules` 支持任意 `{"refs":[...],"from":[...],"minMil":N}`。JS 在摆放后若距离不足，会在热源四周寻找满足间距且不重叠的空位；无空位则回退原位置并计入 fallback。
- **槽区探测、违例报告与自动绕行**：PCB prepare 从 `hole='SLOT'` 焊盘记录 `slotRegions`；finish 收集 DRC 详情里的槽区违例写入 `slotViolations`（对象/规则/坐标/图层/对象 id）；`verify` 的 PCB 检查会标注其中槽区条数，并在 `nextActions` 给出具体坐标/层与绕槽/换层/留禁布带的人工修正步骤。`--slot-fix`（实验，默认关闭）读取 DRC 的 Track/Slot Region id，按铜层区分 SMD 焊盘并把通孔/槽孔/过孔/同层走线当障碍生成绕槽候选；同层受阻且两端有同网过孔时允许换到空闲铜层绕槽；改后若未同时减少穿槽且不新增违例会自动回退，运行前把工程目录备份到 `.tmp/slotfix-backup-*`。`wishboard run --auto-fix` 在 PCB 因槽区 DRC 失败时会自动启用一次 `slot_fix=True` 重试（`drcByType` 或 `slotViolations` 均可识别）。
- **兜底与回退**：原有网格/分行排布、`edgeRefs` 贴边朝外逻辑保持不变；`layoutRules.enabled=false` 可整体关闭规则，`cluster=false` 只保留去耦就近。智能聚类顺序在紧凑板上导致行高溢出时会自动回退到模块顺序/面积排序，报告 `layoutRules.fallback="row-overflow"`（practice-555 实测由 19 飞线/41 DRC 恢复为 0/0）。
- **内层覆铜（实验，可选）**：`eda.json` 的 `innerPour`（对象或数组）如 `{"net":"GND","layers":[15],"fill":"solid","rect":[400,400,800,600]}`；`rect` 为可选覆铜区域 [x,y,w,h]（mil），不写则用整板内缩 12mil。脚本会先清理旧的 `wb_pour_*` 边框，建边框后先保存再 `rebuildAllCopperRegions`；当前 EDA 版本仅小区域能重建出填充，报告写 `innerPour.pouredCount`。
- 报告 `out/pcb-report.json` 新增 `layoutPlan`（簇数/就近目标数/间距约束数）与 `layoutRules`（JS 回传的 near planned/placed/fallback、separation planned/alreadyOk/moved/fallback 与 fallback 明细）。
- 案例配置示例（所有键可省略）：

```json
{
  "gapMil": 80,
  "layoutRules": {
    "enabled": true,
    "cluster": true,
    "decapNear": true,
    "clusterMaxParts": 14,
    "decapGapMil": 40,
    "decapClearMil": 30,
    "decapMaxOffsetMil": 240,
    "decapTargets": {"C5": "U2"},
    "autoEdgeConnectors": true,
    "connectorSides": {"J1": "left"},
    "thermalSensitive": ["U2", "U3"],
    "heatSources": ["U7"],
    "thermalMinDistanceMil": 400,
    "separationRules": [{"refs": ["U4"], "from": ["U7"], "minMil": 600}]
  }
}
```

- **布局经验闭环**：规则启用且案例带 `eda.json` 的 PCB 运行会把结果写到 `experience/pcb.json`（案例、位号集合、板框、`gapMil`、规则配置、簇数、`near` planned/placed/fallback、走线/过孔/飞线/DRC、pass）；失败记录也会保留但不作为推荐来源。`WB_NO_EXPERIENCE=1`、`--no-layout-rules` 或 `layout_rules=False` 不写记录。
- **规则建议**：下次 `build_layout_plan` 对相似案例（位号 Jaccard ≥ 0.5）取最近通过记录，只补齐 `eda.json` 未显式配置的规则键；`gapMil` / `boardMm` 只作为 `layoutPlan.experience.hintedGapMil/hintedBoardMm` 提示，不自动覆盖。建议来源、实际应用键写入 `out/pcb-report.json` 的 `layoutPlan.experience`。
- **查看与对照**：`wishboard experience --kind pcb`（或 MCP `wishboard_experience {kind:"pcb"}`）查看 PCB 经验；`wishboard pcb --no-layout-rules`（或 MCP `layoutRules:false`）本次强制关闭规则用于开关对照。
- **真实工程验证（2026-12-23）**：在真实嘉立创EDA 4.1.126 上创建 `design/wb-real-verify2/wb-real-verify2.eprj3`（案例 `cases/real-verify2`，60×45mm，27 器件 / 82 端点）：
  - `map` 27/27 → `place` 27/27 → `repair` 10 条引脚修正（Type-C 16P 符号引脚按名修正）→ `layout` 7 模块 / 重叠 0 / 图内 true → `schematic` 82/82（补连 79）→ `pcb` → `verify` 10/10；
  - 规则开启：`clusters=5`、`near planned/placed/fallback=3/3/0`（C4→U3、C5→U3、C6→U3 全部落位）、0 飞线、DRC 0、325 走线 / 52 过孔；
  - `--no-layout-rules` 对照：0 飞线、DRC 0、314 走线 / 60 过孔；
  - 实测教训：最初“去耦挂连接器 + 连接器自动贴边默认开”在真机上产生 7 条 DRC（USB-C 槽区 Track/Via/Hole-Slot Region），据此修正自动去耦只挂 IC、自动贴边默认关闭、连接器优先排序后恢复 0 DRC。
- **真实环境监测工程验证（2026-12-23）**：真实工程 `design/wb-env-verify/wb-env-verify.eprj3` / 案例 `cases/env-monitor-verify`（38 器件 / 73 网络 / 189 端点，240×180 mm，4 层）：
  - `repair` 跨 3 页查询 38 器件通过（修复原只查第 1 页的 bug，0 未解析）→ `layout` 3 页全通过（主控与电源 15 器件、传感与显示 17、触摸彩屏 6，重叠 0、压标题栏 0）→ `schematic` 189/189（补连 141）；
  - `pcb` 初始基线：2 层 200×140 时 13 飞线 / 24 DRC；改为 `layers=4`、240×180 后 **0 飞线 / 577 走线 / 61 过孔 / DRC 5**（5 条 `Track-Slot Region`）；`layoutRules`：clusters=5、near 19/19 落位（fallback 0）、heat separation 4/4 alreadyOk；
  - 槽区自动绕行：在工程副本端到端运行完整 `wishboard pcb --slot-fix`，5 条槽区违例全部消除（CC1 换到空闲内层、VBUS_5V 换层、其余同层绕行），整板 **0 飞线 / 0 DRC**、四份制造文件齐全；已把修复后的工程与制造文件/报告同步回基线并重跑 `verify`，基线 `verify` **10/10**；
  - 补充验证（证据 `docs/probes/SLOTFIX-VERIFY-COPY.json`）：重开工程复查 DRC 0；强制触发回退时 DRC 5→0→5、走线数恢复；`run --auto-fix` 的槽区自动重试由 `tests/test_orchestrator.py::test_auto_fix_pcb_enables_slot_fix_on_slot_drc` 覆盖。
- **N1–N3 第二轮真机验证（2026-12-23，证据见 `docs/probes/`）**：
  - N1-2：修复前环境监测副本 `wishboard run --from pcb --to verify --auto-fix` 触发 `enable-slot-fix` 二次重试后 0 飞线/0 DRC、`verify` 10/10（`RUN-ENV-SLOTFIX-AUTOFIX.json`）；
  - N1-1：62 器件/10 模块合成案例真机拆成 3 页并依次复用 `SPARE_1`/`SPARE_2`，首轮 triggered=true 报告留存，修正测试案例域后重跑 pass=true（`AUTOSPLIT-MULTI-VERIFY.json`）；
  - N1-3：practice-555 规则开启越界回退后 pass=true（0/0），规则关闭 pass=true；esp12f 规则开启 pass=true、关闭 1 条槽区 DRC；从 `map` 起 `run` 因 headless 会话库检索 0 候选在 map 失败（`RULES-MATRIX-AND-MAP-RUN.json`）；
  - N2：槽区脚本精确焊盘/板框/通孔锚点/自动过孔与回退升级，环境监测副本 5→0 DRC（`SLOTFIX-N2-VERIFY.json`）；
  - N3：6 层 `esp12f-core4l` 0 飞线/0 DRC + 6 铜层 Gerber；`real-verify2` 6 层 1 条穿槽未过；内层覆铜仅小矩形可重建，`innerPour` 局部覆铜真机 pouredCount=1（`SIX-LAYER-VERIFY-2026-12-23.json`）。
- **新工程尝试：ESP-HDMI-Bridge（2026-12-23，ESP32-P4 MIPI-DSI→HDMI 转接板）**：用户确认仅转接板（MIPI-DSI FPC 15P + LT8912B + HDMI-A）+ 5V 2P 排针 + 3.3V/1.8V LDO，40×50mm / 1.6mm / 4 层 / 差分 100Ω 目标。`plan`（DeepSeek `deepseek-flash`）生成规格与初版 IR，按真实库与参考设计校正为 24 器件/30 网络/129 端点/9 差分对；`map` 24/24、`place` 24/24、`layout` 3 页通过、`schematic` 129/129；`pcb` 启用 4 层、9 个差分对创建/回读，按阻抗设计解 8.5mil 建 DIFF net class 布线、U 形凸起等长 6 对调整到残差 ≤2.01mil（其余 3 对容差内，最大 9.80mil/容差 10mil）、物理 DRC 修复（EP 旁独立 GND 过孔移位），最终 **0 飞线 / 0 DRC / 689 走线 / 59 过孔 / 制造文件齐全**，`verify` **10/10**。100Ω 为基于假设叠层 `stackupModel`（h=8.28mil、Er=4.3、铜厚 1.38mil，线宽 8.5mil/间距 6mil ≈99.72Ω）的设计估算，非 EDA 求解/板厂实测；EDA 只读叠层读回 1.694mm（默认 4 层介质参数，不可配置），布线实际线宽 8.5mil×204 段 + 5mil×64 段（焊盘/过孔颈缩），均需板厂复核；详情见 `cases/esp-hdmi-bridge/README.md` 与 `docs/ACCEPTANCE.md` R6。
- 已知边界：近邻/热源分离只做目标/热源四周矩形空位搜索（不做全板重排）；热源/禁布规则（`thermalSensitive`/`separationRules`）已单测覆盖但真实工程未配置验证。
- **自动拆页可靠性**：每成功拆出一页就立即写 `schematic.json`/`pages.json`（避免项目已迁页但案例配置仍是旧页的半状态，失败后可重跑续做）；缩短 `AUTO_SPLIT_JS` 内的轮询等待降低 invoke 耗时；单次拆页 invoke 超时提升到 300s。
- **备用图页（sparePages）**：实测本地重开工程后 `createSchematicPage` 可能返回空；`place` 新建工程阶段对单页工程按器件数保守预建 `SPARE_1..` 空页（也可用 `eda.json`/`schematic.json` 的 `sparePages` 指定数量），`AUTO_SPLIT_JS` 优先复用并改名备用页，同时排除本次已用页名并检查备用页器件数为 0，避免改名失败后把多组器件塞进同一页。真实回归 `cases/auto-split-verify2`：预建 3 个备用页 → 自动拆成“主控与电源”(21 器件) + `SPARE_1`(17 器件) 两页、配置落盘、两页排版均通过；副本实测空页检测返回 主控与电源 21 / `SPARE_1` 17 / `SPARE_2` 0 / `SPARE_3` 0。
- 布局经验记录同时包含 `autoEdgeConnectors` / `thermalMinDistanceMil` 与 `separation` moved/fallback 统计。

### 统一编排（run）与验收（verify）

```powershell
# 新案例：一句话需求 → plan → map → group → place → repair → layout → schematic → pcb → verify
.\\.venv\\Scripts\\wishboard.exe run "做一个锂电池供电的 555 呼吸灯板，要能 Type-C 充电" --case cases/llm-555 --session <id>

# 已有案例断点续跑：自动根据已有产物选择起点（已有工程的案例会跳过 place，避免重复建工程）
.\\.venv\\Scripts\\wishboard.exe run --case cases/env-monitor --session <id>

# 只跑部分阶段 / 只展示阶段计划
.\\.venv\\Scripts\\wishboard.exe run --case cases/env-monitor --from schematic --to pcb --session <id>
.\\.venv\\Scripts\\wishboard.exe run "测试板" --case cases/demo --dry-run

# 统一验收：IR 结构、映射、电气预检（I2C 上拉/去耦/电源地）、工程文件、逐引脚网表、排版规则、PCB DRC、制造文件
.\\.venv\\Scripts\\wishboard.exe verify cases/env-monitor
```

- `run` 复用各阶段已有函数，不复制 EDA 逻辑；阶段失败即停，并写 `cases/<案例>/out/run-report.json`
  （每阶段状态/耗时/摘要/错误/nextActions，verify 报告内嵌）。
- 阶段异常时可用 `--retries 1..3` 重试；`plan` 与 `place` 不自动重试（`place` 会新建工程，避免重复工程）。
- `--auto-fix`（默认关闭）启用有界自愈：`schematic` 失败后幂等重跑一次；`pcb` 在智能布局规则启用时失败，自动回退 `layout_rules=False`（传统布局）重试一次；每个策略最多用一次，每次尝试写入 `run-report.json` 的 `stages[*].autoFixes` 与顶层 `autoFix.applied`，仍不通过则安全停止。MCP `wishboard_run` 对应参数 `autoFix`。
- `verify` 只读已落盘报告与产物，不调用 EDA；通过口径：10 项检查全通过（IR 结构 / 器件映射 / I2C 上拉 / 去耦覆盖 / 电源地命名 / 工程文件 / 原理图逐引脚 / 排版规则 / PCB DRC / 制造文件），
  结果写 `out/verify-report.json`，退出码 0/1。
  - 电气预检为确定性规则：IR 自检已覆盖单端信号、同一引脚多网络、悬空器件；I2C 网络（名称含独立 SDA/SCL 词元）要求有电阻上拉到 power 网络；`U*/IC*/LCD*` 器件使用的每路 power 网络要求至少有一颗 `C*` 电容跨接到 ground；power/ground 网络 kind 与命名不得矛盾。

### 增量改版 v2（修订链 + 引脚锁）

```powershell
# 应用修订并写回 ir.json：备份 before/after 快照并追加到 revisions/chain.json
.\\.venv\\Scripts\\wishboard.exe revise cases/<案例> revisions/REV-01.json --write

# 查看修订链 / 恢复到指定版本（不加 --write 只预览）
.\\.venv\\Scripts\\wishboard.exe revise cases/<案例> --history
.\\.venv\\Scripts\\wishboard.exe revise cases/<案例> --restore REV-01 --write
.\\.venv\\Scripts\\wishboard.exe revise cases/<案例> --restore base --write
```

- 修订文件支持 `locked.pins`（`"REF.PIN"` 列表，例如 `["U1.14"]`）：锁定该引脚所属网络，不允许被 trim/extend/drop/新网络占用或删除其所在器件；但同器件的参数值/料号改版不受影响。格式错误或引脚在原 IR 不存在会被拒绝。
- 修订链继承：写回后的有效锁（`locked.refs/nets/pins/board_mm`）存入 `revisions/chain.json` 并自动继承到后续修订；`unlock` 可显式释放继承锁（当前修订新写的锁仍生效）。
- 链完整性：`chain.json` 记录每个版本的 before/after 快照、SHA-256、统计、生效锁与是否偏离上一版快照（`drift` 提示手工改过 `ir.json`）；重复修订号写回会被拒绝。
- `--restore <REV-id|base>` 将 `ir.json` 恢复到该修订的 after 快照或最初 before 快照，并同步当前生效锁；MCP `wishboard_revise` 同样支持 `history` / `restore` 参数。

### 原理图流水线

```powershell
.\\.venv\\Scripts\\wishboard.exe schematic cases/practice-555 --session <id>
```

按 `ir.json` 补齐网络连接，再**逐引脚回读**与 IR 比对。幂等：已连对的引脚不会重复落标签。

- 先读网表算差集，只补缺的那几个引脚；
- 标签落不上（与已有导线组冲突）时，自动退化成"从引脚画一小段带网络名的线"；
- `--verify-only` 只比对不改动；
- 退出码：0 = 逐引脚一致（含悬空脚没被误连）。

实测：练习板 82 端点，正常回读 82/82；把 R1 挪开 80 mil 制造断连后，命令补了 2 个引脚；
放回原位再跑，补连 0、仍 82/82（幂等）。

### MCP 服务（给外部 Agent 用）

```powershell
.\\.venv\\Scripts\\wishboard.exe mcp      # stdio 方式启动
```

在 MCP 宿主里配置：

```json
{"mcpServers": {"wishboard": {"command": "E:\\\\项目二\\\\.venv\\\\Scripts\\\\wishboard.exe", "args": ["mcp"]}}}
```

暴露 14 个工具：

- 原有：`wishboard_doctor` / `wishboard_schematic` / `wishboard_pcb` / `wishboard_openapi`（保留原 content 文本与 isError 语义）；
- 编排与验收：`wishboard_run` / `wishboard_verify`；
- 单阶段：`wishboard_plan` / `wishboard_map` / `wishboard_group` / `wishboard_place` / `wishboard_repair` / `wishboard_layout` / `wishboard_revise` / `wishboard_experience`。

所有工具结果都带 `structuredContent` 统一信封：`ok / tool / stage / failures / artifacts / nextActions / report`。
工具抛异常时不抛给宿主，而是回 `isError: true` 加原因文本与 error 信封；新工具的业务失败也置 `isError: true`，外部 Agent 可直接按 `ok / failures / nextActions` 决定重试或修正。

### 愿望 → IR（模型接入）

```powershell
.\\.venv\\Scripts\\wishboard.exe plan "做一个锂电池供电的 555 呼吸灯板，要能 Type-C 充电" --out cases/llm-555
```

一句话愿望 → `spec.json`（规格，缺信息进 `missing` 不脑补）→ `ir.json`（器件+网络）。

**模型只产出 JSON，是否成立由确定性代码判定**：规格过 pydantic、IR 过 `IR.check()`，
不合格把错误回喂给模型重试（实测 IR 修好过一次）。

实测（`deepseek-flash`）：27 器件 / 34 网络 / 89 端点，含 TP4056 + DW01A + FS8205A 电池保护。
模型记录见 [docs/MODELS.md](docs/MODELS.md)。

## 隐私与密钥

- 模型密钥放在仓库根的 `.env`（已由 `.gitignore` 忽略），**不进版本库**；
- 提交前自检：`python tools/check_secrets.py`（只查暂存区）或 `--all`（查全部被跟踪文件），命中会打印文件名与行号，**不打印密钥值**；
- 提交身份使用 `je1gyzw <je1gyzw@users.noreply.github.com>`，不含真实邮箱；
- 2026-12-12 审计：36 次提交的完整历史、远端 `main` 的 141 个文件里**未发现密钥值、`.env`、本机绝对路径或真实邮箱**。

### IR 器件 → 立创库器件

```powershell
.\\.venv\\Scripts\\wishboard.exe map cases/llm-555
```

把 `ir.json` 里的通用器件名（`RES` / `CAP` / `USB-C-16P`…）映射到立创系统库的真实器件，写 `devices.json`。

- **一次批量检索**（不是每颗器件一次往返）；
- 通用名走别名表 + 封装拼接（`RES` → `RES-0805` → `Res_0805`）；
- **封装兼容性校验**：封装族或脚数不符直接拒绝（`SOIC-8` 不会匹配 `TSSOP-14`）；
- 匹配不上**不静默跳过**，给出候选并让命令以非 0 退出；
- 多颗不同器件落到同一型号时给提示（语义可能丢失）。

实测：`TLC555→TLC555M/TR(SOP-8)`、`TP4056`、`DW01A-JSM`、`FS8205A`、`TYPE-C16P`、`SS12D00G3`、`Res_0805`、`CAP_0805`，**27/27 匹配**。

### 端到端：一句话 → 一块板（实测跑通）

```powershell
wishboard plan  "做一个锂电池供电的 555 呼吸灯板，要能 Type-C 充电" --out cases/llm-555
wishboard map   cases/llm-555
wishboard place cases/llm-555 --session <id>
wishboard repair cases/llm-555 --session <id>
wishboard schematic cases/llm-555
wishboard pcb   cases/llm-555 --board 60x45
```

实测结果（`deepseek-flash`，2026-12-12）：

| 阶段 | 结果 |
| --- | --- |
| 愿望 → 规格 | 5 条验收项；缺项主动列出（电池型号、LED 颜色、板框、充电电流等），未编造 |
| 规格 → IR | 27 器件 / 34 网络 / 89 端点；首次未过自检，回喂错误后修好 |
| 器件映射 | 27/27 匹配到立创系统库（TLC555M/TR、TP4056、DW01A-JSM、FS8205A、TYPE-C16P、SS12D00G3…） |
| 建工程 + 摆放 | 27/27 放置成功 |
| **引脚重映射** | 模型把 USB-C 引脚编成 1–6，按引脚名修正为 A4/A9/B4/B9（VBUS）、A1/A12/B1/B12（GND）、A5/B5（CC） |
| 原理图回读 | **94/94 逐引脚一致** |
| PCB | 60×45：**375 走线（回读 298）/ 78 过孔 / 0 飞线 / DRC 0**，四份制造文件导出 |

**两处真实发现**（不是脚本 bug，是模型的能力边界）：

1. **模型编不出连接器引脚号**——它不知道我们选的具体符号，所以给了 `1..6`。`wishboard repair` 按"引脚名 == 网络名"确定性修正，不猜。
2. **模型给的板框偏小**——它选 40×30，27 器件布不通（14 飞线 / 26 DRC）；扩到 60×45 后 0/0。

**已知缺陷（如实披露，未修）**：

| 缺陷 | 事实 | 影响 |
| --- | --- | --- |
| ~~`U2.9` 无网络~~ **已修** | 经符号引脚名核实 9 号脚名为 `EP`；`repair` 已按「EP 且无网络 → 并入 GND」规则修复 | 修后端点 93→94，原理图 **94/94** 一致，PCB 仍 0 飞线 / DRC 0 |
| 9 个无网络焊盘 | `J1.A6/A7/A8`（DP1/DN1/SBU1）、`J1.B6/B7/B8`（DP2/DN2/SBU2）、`J1.13/14`（SHELL）、`SW1.3`（SPDT 第三掷）——均按符号引脚名核对 | 全部是设计上就不用的脚，属于正常 |
| ~~图上 X 标记~~ **已定位并修复** | `getPrimitivesInRegion` 枚举 y≈1400 的"空白带"抓到 **67 段零长度走线**（当时 364 段中占 18%，如 `(754,1402)→(754,1402)`），渲染成小 X。清理后重新导出 Gerber 复核：`GTL` D01=200 + `GBL` D01=98 = **298**，与回读走线数 298 一致。（报告里的 375 是保存前计数：EDA 保存时会合并共线短段，统计以回读为准。清理前那次 D01=364 是历史测量。） | 已并入流水线：布线后先删零长线再跑 DRC，重跑 `zeroLength=0`、0 飞线、DRC 0；**清理后重新渲染确认图上已无 X**（`cases/llm-555/out/pcb-llm-v2.png`，旧图 `pcb-llm.png` 保留作对照） |

> 说明：本仓库的"0 飞线 / DRC 0"指**有网络的焊盘全部连通**（EDA 自身两项检查均通过）。
> 我另外写过的手工几何脚本给出"89–90 段走线两端不落焊盘"，两个口径互相矛盾，
> 说明脚本的坐标/容差假设有误，**该数字不作为结论**，也不据此改板。

### 案例：汽车尾灯控制器（纯 74LS 数字逻辑，双面板）

按课程任务书做的一块尾灯演示板：左 3 右 3 共 6 只灯，正向全灭、右/左流水、刹车全闪，数码管显示 0~3。
**不用单片机**，全部由 555 + 74LS160/138/47/00/08 实现，设计说明见
[cases/car-taillight/DESIGN.md](cases/car-taillight/DESIGN.md)。

```powershell
wishboard map       cases/car-taillight --session <id>   # 48 器件全匹配立创库
wishboard place     cases/car-taillight --session <id>
wishboard schematic cases/car-taillight --session <id>   # 208 端点逐引脚核对
wishboard pcb       cases/car-taillight --session <id> --board 100x80
```

实测：映射 48/48、摆放 48/48、原理图 **210/210**、PCB **100×75 / 810 走线 / 158 过孔 / 0 飞线 / DRC 0**（REV-02 加排针后的读数；REV-01 时 208 端点 / 852 / 185，最初 100×80 / 827 / 176），
Gerber / BOM / 贴片坐标 / 网表全部导出，工程源文件（`.esch2` / `.epcb2`）已落盘可继续编辑。

### 案例状态（2026-12-12 复核，当前代码）

| 案例 | 来源 | 原理图逐引脚 | PCB | ERC |
| --- | --- | --- | --- | --- |
| `cases/practice-555` | 手写 IR | 82/82 | 40×30，383 走线 / 84 过孔 / **0 飞线 / DRC 0** | **0 / 0**（客户端实测） |
| `cases/stm32-lock` | 手写 IR | 136/136 | 60×45，438 走线 / 84 过孔 / **0 飞线 / DRC 0** | **0 / 0**（客户端实测） |
| `cases/llm-555` | **AI 生成**（deepseek-flash） | 94/94 | 60×45，298 走线（回读）/ 78 过孔 / **0 飞线 / DRC 0** | **0 / 0**（客户端实测） |
| `cases/car-taillight` | 手写 IR（按课程任务书） | 210/210 | 100×75（REV-02），810 走线 / 158 过孔 / **0 飞线 / DRC 0** | **0 / 0**（REV-02 后客户端实测） |
| `cases/usb-hub-4l` | 手写 IR（按项目说明） | 149/149 | **4 层** 120×60，614 走线 / 106 过孔 / **0 飞线 / DRC 0**；Gerber 含 G1/G2 | **0 / 0**（客户端实测） |
| `cases/esp12f-core4l` | 手写 IR（按需求） | 79/79 | **4 层** 80×55，253 走线 / 41 过孔 / **0 飞线 / DRC 0**；Gerber 含 G1/G2 | **未验证** |

> 原理图列均为当前代码重跑读数，且**幂等**：stm32-lock 首次跑落了 98 个标签，复核时「本次补连」为 0、
> 仍 136/136；practice-555 复核同样补连 0、82/82。说明图上连接已完整，命令没有重复落标签。原始报告在 `cases/<案例>/out/schematic-report.json`、
> `pcb-report.json`（含 `projectName` 与 `pcbUuid`，可对上具体哪块板）。

> **ERC：四个案例全部为 0 错误 / 0 警告**，2026-12-12 在客户端界面逐个点「检查DRC」读得。
> 这个数字**不是流水线自动取得的**：本机 CLI 侧执行 `sch_Drc.check` 会报
> `SCH_DrcUtil: doctype(0) not support check sch drc`（`waitForDocumentReady` 返回 `false`，
> 图页未被激活），所以只能人工看图取值，此处如实记录来源。
> 换句话说：ERC 这一列是人工核对的结论，不是 CI 断言；流水线目前的硬指标是「逐引脚网表一致 + 0 飞线 + PCB DRC 0」。

## 目录

```
src/wishboard/   包本体
tests/           单测
design/          嘉立创EDA 工程（.eprj3）
docs/            架构、案例、验收表、开发计划
```

## 模型

已接入 **DeepSeek**（API 返回 `model: deepseek-flash`，OpenAI 兼容接口，仅用标准库 `urllib`）。
运行命令、测试样例与预期结果见 [docs/MODELS.md](docs/MODELS.md)。密钥只从仓库根 `.env` 读取，不入库。

## 合规与原创

- 本项目代码自赛事立项后新写，未使用任何既有项目代码；
- 原理图 / PCB / BOM 由本项目脚本读写 `.eprj3` 生成，过程与产物可复现；
- 第三方数据（器件库、价格）来自立创商城公开接口，仅用于选型参考。

## License

MIT。
