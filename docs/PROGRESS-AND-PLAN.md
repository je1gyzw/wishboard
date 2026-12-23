# Agent 进度与下一阶段计划（2026-12-23）

> 工作分支：`branch1`（不提交 `main`）。所有"通过"均附可复核证据；未做/受限项单独列出。

## 1. 当前进度总览

### 1.1 本轮新增（2026-12-23，提交链 `5fdf5d3` → `9af55be` → 本次提交）

| 能力 | 实现 | 真实环境验证 | 证据 |
| --- | --- | --- | --- |
| 槽区自动绕行 `--slot-fix` | `src/wishboard/pcb.py`：按 DRC `obj1/obj2` 定位；SMD 焊盘按铜层遮挡、通孔/槽孔/过孔/同层走线/槽区包围盒障碍；同层受阻且两端有同网过孔时可换启用铜层；失败自动回退；运行前备份工程到 `.tmp/slotfix-backup-*` | 环境监测 4 层板：完整 `wishboard pcb --slot-fix` 端到端副本运行，5 条 `Track-Slot Region` → 0，**0 飞线 / 0 DRC / 577 走线 / 61 过孔**，四份制造文件齐全；基线已同步并 `verify` **10/10**；同步后重开基线工程实时只读 DRC 探测 issues=0 / slot=0 | `cases/env-monitor-verify/out/pcb-report.json`、`cases/env-monitor-verify/out/verify-report.json`、`docs/probes/SLOTFIX-VERIFY-COPY.json` |
| 槽区回退与持久化 | 改后校验"穿槽减少且非槽 DRC 不增加"，否则回退；记录 `revertUncertain` 与 `restoreHint` | 强制 `out.kept=false`：DRC 5→0→5、走线 528→538→528、`revertUncertain=false`；重开工程复查 issues 0 | `docs/probes/SLOTFIX-VERIFY-COPY.json` |
| 槽区报告明细 | `FINISH_JS` 的 `slotViolations` 增加 `obj1Id`/`obj2Id` | 单测覆盖 | `tests/test_pcb_layout.py` |
| 备用图页复用加固 | `place.py` 保守预估（单页 ≥18 器件，最多 2 个）；`AUTO_SPLIT_JS` 传入 `__USED__` 排除已用页名，并用 `getAllPrimitiveId("part")` 确认备用页为空 | 自动拆页工程副本实测各页器件数：主控与电源 21 / SPARE_1 17 / SPARE_2 0 / SPARE_3 0（再次拆页会跳过非空 SPARE_1） | `README.md`、`docs/ACCEPTANCE.md` R4、`tests/test_place_spares.py` |
| 编排器槽区自动修复 | `orchestrator.py`：PCB 阶段汇总 `slotDrc`/`slotViolations`/`slotFixApplied`；`run --auto-fix` 检测到槽区 DRC（`drcByType` 或 `slotViolations`）时自动以 `slot_fix=True` 重试一次，再考虑回退布局规则 | 单测覆盖（含旧报告只有 `drcByType` 的情况、二次重试顺序与上限） | `tests/test_orchestrator.py::test_auto_fix_pcb_enables_slot_fix_on_slot_drc` |
| 单命令 `run` 真机回归 | `run --auto-fix` 自动阶段串联 | real-verify2 副本：group→repair→layout→schematic→pcb→verify 全通过，`verify` 10/10，约 81s | `docs/probes/RUN-VERIFY-REAL2-COPY.json` |

### 1.2 之前已完成的基线能力

- 固件 `firmware/env-monitor/`（STM32F103 裸机编译通过，I2C 修正）；
- 环境监测原理图（P0/P1/P2 规则、自动拆页/电源树、并行搜索/摆放、经验记忆）/ 4 层 PCB；
- 统一编排 `run` + 统一验证 `verify`；MCP 14 工具结构化返回；改版 v2（修订链/引脚锁/恢复）；
- PCB 智能布局规则、经验闭环、规则开关、`run --auto-fix`；
- 电气预检（I2C 上拉/去耦/电源地命名）；
- 真实工程：`design/wb-real-verify2`（27 器件/82 端点，10/10）；`design/wb-env-verify`（38 器件/189 端点，4 层 240×180，约 0 飞线/577 走线/61 过孔/DRC 0，10/10）；`design/wb-autosplit-verify2`（自动拆页两页通过）。

## 2. 当前未完成 / 已知边界（不可宣称已完成）

| 项 | 现状 | 下一步 |
| --- | --- | --- |
| 多组连续自动拆页 | 真机只触发了 1→2 页（复用 SPARE_1）；多组连续拆页（SPARE_1→SPARE_2→…）仅由空页探测与静态逻辑覆盖，未真机触发；首轮 `autoPagination.triggered=true` 报告被重跑覆盖 | 新建 3 组以上拆页案例或参数化图纸/分组，保留首轮报告 |
| `run --auto-fix` 槽区真实二次重试 | `pcb --slot-fix` 已端到端真机通过；auto-fix 触发逻辑由单测覆盖，尚未在环境监测副本上真实执行"失败→自动启用 slot_fix→通过"两次 PCB 重布。当前只要报告含槽区 DRC 就会触发一次重试（即使同时有飞线/其他 DRC），最多额外跑一次 PCB，其他问题仍在时最终仍失败 | 在副本上跑 `run --case <copy> --from pcb --to verify --auto-fix`，确认 `autoFix.applied` 与最终 10/10 |
| 从 plan/map/place 起的全从零单命令 `run` | real-verify2 副本已从 group 跑到 verify 通过；plan（模型）与 map/place 从零串联未真机重跑 | 选一个小案例在副本上跑完整 `run`，保留 `run-report.json` |
| practice-555 / esp12f-core4l 规则开关矩阵 | 两案例现有 PCB 报告均 0 DRC，但本轮未重跑 rules on/off 对照 | 在副本上分别跑规则开/关两轮，记录飞线/走线/过孔/DRC 对比 |
| 槽区避障算法边界 | 只处理 `Track-Slot Region`；焊盘用圆近似；未避让板边/keepout；换层要求两端已有同网过孔；不自动加过孔；不重新检查飞线；Via/Pad/Hole-Slot Region 未自动绕行 | 见 §3 Phase N2 |
| 6 层 / 内层覆铜 / 安装孔 | `layers` 支持 2..6，4 层已真实验证；6 层、内层覆铜受 EDA API 限制未完成；安装孔未自动生成 | 6 层 G6-1 接口探测后再做案例 |
| 开放平台 parts/quote、客户端 ERC、固件/硬件打板 | 权限/接口/约定原因暂缓 | 按原计划 |

## 3. 下一阶段规划（建议按 N1 → N4 推进）

### Phase N1 · 补齐验证闭环（优先，纯验证/小改动）

**Gate N1-1 多组自动拆页真机**
- 方案：新增更大规模或更小图纸配置的案例（3+ 组模块），`sparePages ≥ 4`；
- 通过标准：真机拆成 3+ 页，依次复用 `SPARE_1/2/3`，非空页被跳过；首次 `autoPagination.triggered=true` 报告单独留存（另存 `out/schlayout-auto-split-first.json` 或提交前备份）；
- 证据：`cases/<new>/out/schlayout-report.json`、`pages.json`、`schematic.json`。

**Gate N1-2 槽区 auto-fix 真实二次重试**
- 在 `cases/env-monitor-verify` 副本上从头跑 `wishboard run --auto-fix --from pcb --to verify`；
- 通过标准：第一次 PCB 失败（槽区 DRC），`autoFix.applied` 出现 `enable-slot-fix`，第二次 PCB `slot_fix=True` 后 0 飞线/0 DRC，最终 `verify` 10/10；
- 证据：副本 `out/run-report.json`（可用 `docs/probes/` 留档）。

**Gate N1-3 规则开关矩阵 + 全从零 run**
- 在副本上跑 `practice-555`、`esp12f-core4l` 的 `pcb`（规则开/关各一次），记录对比表；
- 选一个小案例在副本上从 `plan` 或 `map` 起跑完整 `run`，保留 `run-report.json`（plan 需模型网络/额度允许时）。

### Phase N2 · 槽区与布局能力增强

- 精确焊盘形状（RECT/OVAL 距离）替代当前圆近似，减少误跳过候选；
- 加入板框边界/keepout/禁止布线区障碍，确保绕行候选不出板；
- 必要时自动加换层过孔并复检飞线与 DRC；
- 覆盖 `Via-Slot Region`、`Pad-Slot Region`、`Hole-Slot Region` 等其他槽区规则；
- Gate：在 `usb-hub-4l` 与 `env-monitor-verify` 副本上 0 槽区 DRC、无新增 DRC/飞线，并保留回退测试。

### Phase N3 · 难度阶梯与平台化

- 6 层：先探 `pcb_Layer`/叠层接口与内层覆铜，通过 G6-1 再做单案例 G6-2；
- 内层覆铜/电源平面、安装孔生成（保持"做不到就如实写"）；
- 开放平台 parts/quote 权限通过后再接入；客户端 ERC 仍由确定性预检替代。

### Phase N4 · 交付与演示

- 一键验收脚本/证据索引（把 `docs/ACCEPTANCE.md` 每条指向可复现命令/文件）；
- 用最终基线工程生成演示截图/视频（含正常流程与一次异常回退）；
- 新机器按 README 从零复现一次，更新 `README.md` 与受限项；
- 固件/硬件打板按约定暂缓，待后续阶段单独立项。

## 4. 风险与约束

- 每次提交前必须跑全量 `pytest tests -q` 与 `python tools/check_secrets.py --all`；
- 不提交 `design/usb-hub-4l` 既有脏改动与未跟踪图片；不向 `main` 提交；
- 禁止 `Remove-Item`/永久删除，临时产物放 `.tmp/`，用 `mavis-trash` 或移动处理；
- 所有真机验证优先在独立副本上跑，避免把跟踪中的基线工程写到一半；同步回基线前先验证副本通过。

## 5. N1–N3 执行结果（2026-12-23 第二轮）

| Gate | 结果 | 证据 |
| --- | --- | --- |
| N1-1 多组自动拆页 | 通过：62 器件/10 模块合成案例真机拆成 3 页（10/18/34），依次复用 `SPARE_1`/`SPARE_2`，各页图内/重叠 0；首轮 triggered=true 报告已留存；修正测试案例域后重跑 pass=true | `docs/probes/AUTOSPLIT-MULTI-VERIFY.json`、`AUTOSPLIT-MULTI-FIRST.json`、`AUTOSPLIT-MULTI-SECOND.json` |
| N1-2 槽区 auto-fix 真实二次重试 | 通过：修复前环境监测副本 `run --from pcb --to verify --auto-fix` 自动 `enable-slot-fix`，第二次 PCB 0/0，verify 10/10 | `docs/probes/RUN-ENV-SLOTFIX-AUTOFIX.json` |
| N1-3 规则矩阵 | 部分通过：practice-555 规则开启初次越界失败，加 `row-overflow` 回退后 0/0 pass；规则关闭 0/0 pass；esp12f 规则开启 0/0 pass，关闭 1 条 `Track-Slot Region` DRC | `docs/probes/RULES-MATRIX-AND-MAP-RUN.json` |
| N1-3 从 map 起 `run` | 受限：map 阶段 8 个唯一 part 均 0 候选、27 器件未匹配（当前 headless 会话库检索不可用），需在线/带库会话重跑；group→verify 与 pcb→verify auto-fix 已真机通过 | 同上 |
| N2 槽区/布局增强 | 通过（边界除外）：精确 RECT/OVAL 焊盘、板框边界、通孔锚点、受控自动过孔与逐项回退、未支持槽区类型上报；环境监测 5→0 DRC；practice 越界回退修复 | `docs/probes/SLOTFIX-N2-VERIFY.json`、`docs/probes/RULES-MATRIX-AND-MAP-RUN.json` |
| N3 六层 / 内层覆铜 | 部分通过：G6-1 6 层启用=6；G6-2 `esp12f-core4l` 6 层 0 飞线/0 DRC，Gerber 含 GTL/GBL/G1~G4；`real-verify2` 6 层有 1 条内层穿槽未过 0 DRC。内层覆铜需先 save 再 rebuild，仅小矩形(800×600) 重建出 Poured；`innerPour` 局部矩形真机 pass+pouredCount=1，整板大覆铜返回 0 | `docs/probes/SIX-LAYER-VERIFY-2026-12-23.json` |

### 第二轮后仍未完成 / 后续优先级

1. **N4 交付**：一键验收脚本、演示截图/视频、新机器按 README 从零复现。
2. **N1 残余**：在线/带库会话重跑从 `map`（及 `place`）起的完整 `run`；验证 `plan` 真机。
3. **N2 残余**：自动过孔分支真机触发验证；`Via/Pad/Hole-Slot Region` 自动处理；keepout API 不存在，保持人工/布线前留空；6 层 `real-verify2` 1 条内层穿槽的可行绕行（更大候选或改布局）；`usb-hub-4l` 副本槽区回归。
4. **N3 残余**：内层整板/大区域覆铜重建返回 0 的根因/替代（如拼接小区域或直接 Poured 创建）；`real-verify2` 6 层 0 DRC；G6-3 第二案例 6 层；安装孔（无独立 Hole API，可评估用焊盘/过孔替代）；阻抗控制不做。
5. 既有边界：6 层以上、开放平台 parts/quote、客户端 ERC、固件/硬件打板（按约定暂缓）。
