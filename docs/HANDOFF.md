# 项目二交接文档（HANDOFF）

> 写给下一位接手者（人或 Agent）。读完这份就能继续干。最后更新：2026-12-15（HEAD 见 `git log`；本轮多页/中文页名/389/389 实测见 §12）。

## 1. 这是什么

- **WishBoard（许愿板）**：输入一句话产品构想 → 拆解规格 → 选型 → 生成可编辑的原理图与 PCB → 导出 BOM / Gerber / 贴片坐标 / 网表。
- 参加「嘉立创EDA AI生态热身赛 · AI Agent 赛道」，截止 **2027-02-12**。
- 工作区：`E:\项目二`（独立 git 仓库，远端 `github.com:je1gyzw/wishboard.git`，分支 `main`）。
- **不要碰 `E:\项目一`**（上一个项目，只读参考过）。

## 2. 运行环境与命令

| 项 | 值 |
| --- | --- |
| 嘉立创EDA 专业版 | V4.1.126，路径 `E:/lceda-pro/lceda-pro.exe`，模式 HALF_OFFLINE |
| Python | `E:\项目二\.venv\Scripts\python.exe`（3.13）→ CLI 入口 `wishboard.exe` |
| 单测 | `.\.venv\Scripts\python.exe -m pytest tests -q` → **100 项全绿** |
| 模型密钥 | 仓库根 `.env`（gitignore，不进库）：`DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL=deepseek-flash` |
| 提交身份 | `git -c user.name=je1gyzw -c user.email=je1gyzw@users.noreply.github.com commit ...` |
| 密钥自检 | `python tools/check_secrets.py --all`（提交前必跑，只打印位置不打印值） |

### EDA 命令行要点

```powershell
& 'E:/lceda-pro/lceda-pro.exe' session list | Out-String               # 看窗口（path / origin / title）
& 'E:/lceda-pro/lceda-pro.exe' open --path 'E:/项目二/design/<工程>/<工程>.eprj3'   # 用 CLI 窗口打开工程（可写盘、双向同步）
& 'E:/lceda-pro/lceda-pro.exe' session abort --session <id>            # 杀掉窗口（含卡死的）
& 'E:/lceda-pro/lceda-pro.exe' invoke --session <id> --code-file <js> --timeout <毫秒>   # 注意是毫秒！
& 'E:/lceda-pro/lceda-pro.exe' doc api --class-name <类名> / --method-name <方法>      # 查 API
```

- PowerShell 里要 `| Out-String` 才能拿到输出；含中文路径用正斜杠。
- **不要把 `| Out-String` 用在要观察进度的长任务上**——会缓冲到结束才出。要看进度就重定向到文件或 `Tee-Object`。

### wishboard 子命令

`version` `doctor` `plan`（愿望→规格→IR）`map`（IR→库器件）`place`（建工程+摆器件）`revise`（增量改版）`repair`（按引脚名修引脚号）`group` `schematic`（落网标+逐引脚核对）`pcb`（布局→布线→DRC→四份制造文件）`openapi` `mcp`

## 3. 案例清单与实测状态（README 有同一张表）

| 案例 | 来源 | 原理图逐引脚 | PCB | ERC |
| --- | --- | --- | --- | --- |
| `cases/practice-555` | 手写 IR | 82/82 | 40×30，383 走线/84 过孔/0 飞线/DRC 0 | 0/0（客户端实测） |
| `cases/stm32-lock` | 手写 IR | 136/136 | 60×45，438/84/0/0 | 0/0（客户端实测） |
| `cases/llm-555` | **AI 生成**（deepseek-flash） | 94/94 | 60×45，298(回读)/78/0/0 | 0/0（客户端实测） |
| `cases/car-taillight` | 手写 IR（汽车尾灯） | 210/210 | 100×75，810/158/0/0 | 0/0（REV-02 后客户端实测） |
| `cases/usb-hub-4l` | 手写 IR（SL2.1A 四口 HUB，**4 层**） | 149/149 | 120×60，614/106/0/0；Gerber 含 G1/G2 | 0/0（客户端实测） |
| `cases/esp12f-core4l` | 手写 IR（ESP-12F 最小系统，**4 层**） | 79/79 | 80×55，261/40/0/0；Gerber 含 G1/G2 | **未验证** |
| `cases/h743-fc` | 手写 IR（STM32H743 飞控） | **389/389** | **未布通**（见 §6） | **未验证** |

- 每个案例：`spec.json`（验收项）、`ir.json`（器件+网络）、`eda.json`（工程路径/gapMil/edgeRefs）、`NOTES.md` 或 `DESIGN.md`、`out/`（报告与制造文件）、`revisions/`（改版记录，car-taillight 有 REV-01/REV-02）。
- 工程在 `design/<工程名>/`（`.eprj3` + 已落盘的 `sch/Schematic1/P1.esch2`、`pcb/PCB1.epcb2`）。
- `cases/llm-555/out/pcb-llm.png`、`pcb-llm-v2.png` 是清理零长线前后对照图。

## 4. 必须知道的 EDA 行为与踩坑（都是实测，别再踩）

### 窗口与会话
- **一个工程同时只开一个窗口**。你的 GUI 窗口（`origin: user`，`path: null`）与 CLI 窗口同时开同一工程会互相覆盖。
  要接管就先 `session abort` 旧的，再 `open --path`。
- **GUI 窗口写不了盘**：`saveFileToFileSystem` 返回 `false`（连纯文本都不行）。必须用 `open --path` 开的 CLI 窗口。
- 新窗口文档树有 10 秒级竞态：要 `waitForDocumentReady` + 1 秒重试循环（`place`/`schematic`/`pcb` 内部已处理）。
- 会话会因客户端重启失效（`SESSION_NOT_FOUND`），重开即可。

### 原理图/PCB 数据
- `place` 用 `createProject` 建工程，工程自带 `Board1`（含 `Schematic1`/`PCB1`），不要再 `createBoard`。
- **`place` 成功后会重写 `eda.json`，只剩 `eprj3`**——`gapMil` / `edgeRefs` / `viaPads` 要在 place 之后再写回去。
- EDA 会把网络名**转大写**（`SEG_a` → `SEG_A`）。IR 里就写大写。
- EDA 给孤立引脚自动起网名 `$1Nxx`；`schematic` 的 diff 已把这种名字当「未连接」。
- IR 的 `pin` 用符号引脚编号/名：普通器件是数字；USB-C 是 `A4`/`B9` 这类；**BGA 是球名 `K10`/`H1`**。
- `saveFileToFileSystem` 不能覆盖已有文件（返回 false）：导出前先删旧的（`pcb` 已做）。
- 走线统计两套口径：流水线计数（保存前）比 EDA 回读大（EDA 保存会合并共线短段：llm-555 375→298）。文档里写明两套。

### 自动布线器（`startAutoRouting`，ULTRA_FAST 引擎）
- 作业生命周期与 invoke 解耦：**invoke 超时会丢弃结果但作业还在跑**，可能之后自己完成并提交几何（h743 第一次就是这样：40 分钟超时后重开板子有 2004 段线）。
- 因此别用一个 invoke 死等；正确做法是「发起作业拿 jobId → 另起调用轮询 `getAutoJobStatus` → 完成后 `pcb_Document.save()` 回收」。
- 作业占着画布时调 `getRatlines` 会抛「无相关订阅」，要包 try/catch。
- **槽区（Slot Region）不避让**：Type-C 槽孔会让走线穿槽 → DRC `Track-Slot Region`。
  有效解法是**布线前留空**：放大 `gapMil` 与板框（usb-hub-4l：gap 70/120/160 + 板 100×48/110×55/120×60 → 穿槽 2/1/0）。
  `--slot-fix`（事后改线）实测会把板子改坏（DRC 2→3 / 37 / 248），已默认关闭、无可行折线时拒改。EDA 会在走线相交处原生分割线段，删改无法复原。
- `prepare` 阶段原来逐焊盘取包围盒极慢（BGA-100 上百次 await），已改成 `getPrimitivesBBox(pids)` 批量；单独计时 prepare **15.1 秒**（89 器件）。
- 接口器件贴边朝外：`eda.json` 的 `edgeRefs`，写法 `{"ref":"USB-C1","side":"top"}` 或字符串（自动判方向）。
  **对称封装自动判向不可靠**（Type-C 左右余量 40.16/39.77 → 判成 left），必须显式 `side`；贴边内缩 60 mil（10 mil 会 `Board Outline-TH Pad`）。

### 4 层 / 层数
- 设 4 层：`pcb_Layer.setTheNumberOfCopperLayers(4)`（**没有 CLI 命令，需自己 invoke 一次**；`place` 之后立刻做）。
- 判是否生效看 `pcb_Layer.getAllLayers()` 里 `type==='SIGNAL' && layerStatus==='1'` 的个数（4）；**不要看 `getStackup()`**（它不随层数设置更新，曾因此误判「4 层不可用」）。
- Gerber 会跳过空内层：内层有铜才出现 `Gerber_InnerLayer1.G1`；内层放铜用 `pcb_PrimitiveLine.create(net, layer, x1,y1,x2,y2,w,lock)` **位置参数**（对象参数会报坐标非有限）。
- 内层覆铜 `pcb_PrimitivePour.create` 仍报 `reading 'getSource'`（疑参数形状），未验证，别声称能铺铜。

### DRC 读数
- 同一块板 DRC 读数会抖（预热前 0 条、之后 356 条；或反之）。**结论以稳定读数或用户在客户端点「检查DRC」为准**，并把来源写清。
- 客户端实测值（用户给的口径）都记在 README 案例表「ERC」列，标注了「客户端实测」。CLI 的 `sch_Drc.check` 报 `doctype(0) not support check sch drc`，取不到 ERC。

## 5. 近期已落地的新能力（代码层）

- `src/wishboard/revise.py` + `wishboard revise`：增量改版（改值/换料号/增删器件/改网络 + `locked` 锁约束 + 影响报告 + `--write` 备份写回 + `--sync` 写回 EDA）。car-taillight 有 REV-01（改值+收板）、REV-02（加 J2 排针）。
  - 改值写进工程的证据：`P1.esch2` 里 `390R` 出现 6 次、`bom.csv` R1~R6=390R。
  - 焊盘/器件属性整表覆盖；字段名是 `metallization`（不是 `metal`）。
- `pcb.py`：`edgeRefs` 贴边、批量化 bbox、路由轮询 700 次、`getRatlines` try/catch、`slotfix` 默认关、`--slot-fix` 开关、报告里 `routeState` / `edgePlacement`。
- `tests/test_schematic.py`：`run()` 测试必须把 `ir.json` 复制到 tmp 再跑（曾把真实 `cases/practice-555/out/schematic-report.json` 写脏——那是案例报告的幽灵回退根源）。
- `tools/check_secrets.py`：`--all` 查全部被跟踪文件。

## 6. 卡住的地方：`h743-fc`（STM32H743 飞控）

当前进度：规格（7 条验收）/ **89 器件 89/89 映射** / 摆放 89/89 / 4 层已设 / 网表 116 网络 389 端点 / 原理图 **389/389**。
**卡在布线**（`cases/h743-fc/NOTES.md` 有全部实测）：

| 配置 | 等待 | 结果 |
| --- | --- | --- |
| 70×70 / gap140 | 40 分钟（超时后作业自行完成） | 2004 走线/176 过孔/176 飞线/**DRC 921**（含 `SMD Pad-SMD Pad` 重叠）→ 不可用 |
| 120×110 / gap160（两段式） | 50 分钟 | **0 走线 / 0 过孔** |

结论：EDA ULTRA_FAST 自动布线器在 89 器件 + BGA-100（0.8mm）+ 389 端点 + 4 层上不可用。
三选项（等用户定）：① 主控换 **LQFP-100 的 STM32H743VIT6**（0.5mm 外露脚，要重做器件/网表/摆放）；② 缩小布线范围先验证；③ 如实记为「到原理图 389/389，PCB 不可达」。

## 7. 其他未完成 / 待办

- `cases/esp12f-core4l` 的 ERC **未验证**（需用户在客户端点「检查DRC」）。
- **安装孔**：流水线不生成（usb-hub/car-taillight/esp12f 都需手工补；spec 已写「需客户端手工补」）。
- **6 层**：未探测（4 层已通：G4-1 通过）。
- **阻抗控制**（USB 90Ω）：没做，不声称。
- **内层覆铜**：未解决（见 §4）。
- 开放平台 **`parts`/`quote` 仍 403**（审核未过）；`openapi` 只有透传。
- **验收表 `docs/ACCEPTANCE.md`**、**演示视频 + `docs/VIDEO-SCRIPT.md`**：都还没做（官方提交要求）。
- `docs/plans/DEV-PLAN-V2.md` 是现行计划（4 层→6 层阶梯）；`DEV-PLAN.md` 是 v1 历史记录。

## 8. 工作约定（务必遵守）

1. **只写跑出来的事**。文档、README、`NOTES.md`、`commit message` 和回复里的每个数字都要有工具输出支撑；犯错就立即改文档并新增一次更正的 commit，别改写历史。
2. 提交用**显式路径** `git add <file>...`（别 `git add -A`）；提交前跑 `python tools/check_secrets.py --all`。
3. 提交信息用 `-F .git/COMMIT_MSG_<n>`（新文件名；已存在的文件要先读才能写）。
4. 长任务用 `run_in_background: true`，靠完成通知回收；别反复轮询同一 task（有守卫）。
5. 每次改动后跑 `pytest`；动 `pcb.py`/`schematic.py` 要跑全量。
6. 别把「推断」说成「实测」——本项目多次因判据选错翻案（4 层、DRC、prepare 归因）。
7. 改文档后记得提交并 push（远端 `main`）。

## 9. 快速续接

```powershell
cd E:\项目二
git log --oneline -8
& '.\.venv\Scripts\python.exe' -m pytest tests -q
& '.\.venv\Scripts\wishboard.exe' doctor
& 'E:/lceda-pro/lceda-pro.exe' session list | Out-String
# 继续 h743-fc（先看 NOTES.md 的阻塞记录），或按用户指示：换 LQFP-100 / 缩范围 / 收尾
```

## 10. 文档索引

- `README.md`：能力边界（已实现/未实现）、案例表、各流水线实测。
- `cases/<案例>/NOTES.md` 或 `DESIGN.md`：第一手实测记录与坑。
- `docs/probes/LAYER-PROBE-G4-1.md`：4 层与内层/Gerber 的探测。
- `docs/plans/DEV-PLAN-V2.md`：现行计划；`DEV-PLAN.md`：v1；`OPEN-PLATFORM-INTEGRATION.md`、`LEARN-FROM-OPEN-SOURCE.md`、`docs/MODELS.md`。
- `cases/h743-fc/NOTES.md`：飞控当前阻塞与顾问审阅修正记录。

## 11. 2026-12-14 夜间新增：原理图排版 `layout`（cc46eac）

h743-fc 的 PCB 布线**已暂停**（列为下一阶段目标，见 `cases/h743-fc/NOTES.md`）。当前优先做原理图可读性。

新命令：`wishboard layout cases/<case> --session <id> [--sheet A4|A3|A2|A1] [--keep-labels]`

- 分组：读 `cases/<case>/schematic.json` 的 `modules: [{name, refs, note}]`（中文模块名+说明）；没有就按位号前缀自动兜底
- 摆放：用 EDA 的真实符号包围盒（`sch_Primitive.getPrimitivesBBox`）按行排布，`GAP=70`（28 时相邻引脚/网标相叠，实测 6 处误连）
- 图纸尺寸：`modifySchematicPageTitleBlock` 的 `Size`（A4=1170×825，单位 10mil），自动在 A4/A3/A2/A1 里选
- 会**清掉旧网标与旧文字**再移动器件、写模块标题；**摆完必须再跑一次 `wishboard schematic`** 重落标签
- 验收：`sch_Document.checkComponentOverlaps()` 的 overlaps 与 unchecked 都为 0
- 实测：esp12f-core4l（A4，5 块，重叠 0，重落标签 79/79）、usb-hub-4l（A4，5 块，重叠 0，149/149）
- **还没做**：分页（`dmt_Schematic.createSchematicPage` 已确认存在，未接入）；模块间画分隔框；
  端口/网络标号风格；A3/A2 分支未实测。

相关 API：`sch_SourcePrimitiveComponent.update`（x/y/rotation/mirror）、`sch_Primitive.getPrimitivesBBox`、
`SCH_PrimitiveText.delete`、`sch_SourcePrimitiveText.add`（无样式参数）、`sch_Document.getElementsInRegion`（NetLabel/Text）、
`sch_Document.checkComponentOverlaps`。

## 12. 2026-12-15：多页原理图与 h743-fc-sch 389/389（4e750c8）

- 新增多页能力：`place` 读 `schematic.json` 的 `pages[]` 与 `modules[].page` 建页（`createSchematicPage` + 轮询等页名，拿不到抛 `PAGE_CREATE_NO_NAME`），**先按默认页名（P1/P2…）摆完器件，最后统一改名**；写 `cases/<case>/pages.json`（ref→页名）；`schematic.py` 按 `pages.json` 分页落标签；`schlayout.py` 多页循环（`__PAGE__`）。
- `layout` 新增模块矩形框 + 中文标题（`sch_SourcePrimitiveRectangle.add`）、模块内 2 端点信号网直连（stub+L 型正交避让）、`TB_RESERVE=200`/`TB_X0=560` 标题栏保留带 + `titleBlockHits` 检查。
- 验证工程 `hub-mp`（usb-hub-4l 的两页版，149/149）与 `h743-fc-sch`（飞控 4 页：89 器件 / 12 模块 / 389 端点）。
- **间距坑（实测）**：A4 下某页器件多时 `gap` 会被自适应的列数压小（P3 曾压到 45）；gap 45 时对向两引脚只隔 26 mil 且同 y，`addNetLabel` 会互相抢引脚（h743-fc-sch 3 处：U11.5 / U5.21 / U5.3 名字不符）。“±25 摘旧标签再重贴”会误摘邻脚（380→382/389），已回退。**正确修法：调模块分页**——把「晶振与负载」从 P3 挪到 P2 后，四页 gap 全为 55（P1 17 件/2 列、P2 20 件/3 列、P3 20 件/2 列、P4 32 件/3 列），layout 全 pass（重叠 0、压标题栏 0），schematic **389/389**（350 补连、0 未连、0 名字不符、0 误连）。
- **页名**：`modifySchematicPageName` 之前在 h743-fc-sch 上连续返回 false（原因未查明）；2026-12-15 重开工程后再试，同一调用成功且落盘——四页中文页名为 主控与电源 / 传感器与接口 / 通信与交互 / 排母引出与外围（`.esch2` 文件名同步改为中文）。改完重跑 `schematic` 仍是 389/389（补连 0、未连 0、名字不符 0、误连 0）。案例侧 `schematic.json` 的 `pages[].name` 与 `pages.json` 已同步为中文。**重开回读验证**（保存→`session abort`→`open --path`）：四页中文名全在，重跑 `schematic` 仍 389/389。注意：磁盘上 `h743-fc-sch.eprj3` 清单第 4 页 `title` 字段仍是旧值 `P4`（前三页是新名）——以 `.esch2` 文件名/内容与重开回读为准，清单字段未跟随更新（原因未查明）。
- **`place` 落盘坑（实测）**：`createProject` 仍落在客户端共享的当前工作目录（`E:\画PCB\h743-fc-sch`）；`_relocate_project` 因 `design/h743-fc-sch` 空壳目录被客户端进程占用（当作 cwd）→ 改名/移动都失败 WinError 183。处理：`lceda-pro stop` 停客户端 → 用 mavis-trash 删空壳 → `Move-Item` 把新工程挪回 `design/h743-fc-sch` → `open --path` 得新会话（`place-report.json` 的 session 字段已改为新会话 c45b2b98…，projectId 改为回读到的真实值 e03148c8…）。`place.py` 的 `_relocate_project` 已加报错：空壳目录挪不走时抛 `RuntimeError` 提示先关窗口/`lceda-pro stop`，不再静默落到 WinError 183。
- **导出 PNG 目视检查（2026-12-15）**：用 `eda.sch_ManufactureData.getExportDocumentFile(名, 'PNG', {theme:'Black on White',lineWidth:'Always 1px'}, 'Current Schematic Page')` 逐页导出并阅读，四张图存 `cases/h743-fc-sch/out/sch-p1-mcu-power.png`、`sch-p2-sensor-io.png`、`sch-p3-comm.png`、`sch-p4-headers.png`（各 ~540–640 KB，2362×1672）。整体：模块框+中文标题正常、元件不重叠、不压标题栏、页名/页码正确。
- **目视发现的遗留视觉问题（电气已验证 389/389，仅网标文字排版）**：同模块内横向相邻器件的**对向引脚**上的网标文字会互相压字（gap=55 时对向引脚间距约 36 mil，两个网标文字宽度相加超了）。实例（均放大裁剪复核过）：P3 的 U5(MAX7456) 右 pin21/3/24 与 U6(TJA1050) 左 pin1/4/3（`V5` 与 `CAN_TX`/`CAN_RX`、`V5` 与 `GND` 叠字）；P3 LDO 模块 U11.5/U12.1 之间 `V33` 与 `V5` 叠字；P2 U3(BMI270) 右引脚与 U4(DPS310) 左引脚网标叠字；P2 USB-C1 右引脚的 `USB_DP_IN/DM_IN` 与 U13(USBLC6) 左引脚号/网标叠字；P2 R22–R23、R23–R24 相邻端网标叠字（如 `USB_DP`+`USB_DM_IN`）；P4 分压模块 R2–R6（`GND`+`VBAT_RAW`）、R7–R8、R8–R9（`CURRSIGN`+`GND`）相邻端叠字。**已修（2026-12-15，见下条）。**
- **修对向引脚网标叠字（`schlayout.py`）**：先实测 EDA 的 NetLabel 包围盒拟合出文字宽度模型（`_GLYPH_W` + 常数，width ≈ Σ 每字符宽 − 3.335，最大残差 1.2 mil；单位 mil），并量出锚点规律——右侧引脚文字从 `pin.x + 10` 起向右排、左侧引脚从 `pin.x − 30` 起向右排、字高 8。据此在 `_pack_block` 里对同行相邻器件按 `_gap_need` 加大间距（对向引脚的 y 相差 < 8 才算对撞：要求 `(10+w右) + 30 + 6 mil 余量`，再换算回包围盒间距），必要时换行；直连导线的障碍物里加入「别人的网标文字占位」（1 mil 余量），避免导线从网标文字上穿过。新增单测 `tests/test_schlayout.py`（5 项）。
- **修复后实测（h743-fc-sch）**：四页 gap 变为 P1 55 / P2 45 / P3 55 / P4 45（P2、P4 因行内加距换行后需降到 45 才放得下 A4），layout 全 pass（重叠 0、压标题栏 0、全在图内）；schematic **389/389**（补连 350、未连 0、名字不符 0、误连 0）。用真实 NetLabel 包围盒两两比对：**四页叠字对 0/0/0/0**（修前 43 对；106+71+61+113 个水平网标）。导出 PNG 已覆盖更新并目视复核。
- **直连导线（叠字修复那一版）**：3 条（P1 `BEC5_BOOT`、P3 `OSD_RST`/`BUZZER`），曾遗留“端点器件包围盒不做障碍 → `OSD_RST` 导线横穿 U5 符号”。
- **2026-12-15 晚：原理图正交走线器（`_route_two` 重写）**：
  - Hanan 坐标网格（候选 x/y = 引脚、块边界、所有障碍扩边、已有导线端点）+ Dijkstra（折弯罚 5 mil，状态带方向）。引脚侧向由 `side` 决定（left/right/top/bottom），起点不许回访、终点可以从任意方向进入；引脚坐标精确入网格。
  - 障碍：同模块**所有**器件包围盒（含端点自身，上下再各扩：下 12 / 上 2，避开 `RT9013-33GB` 这类型号文字）、其他引脚的 8×8 小盒、其他网标的完整占位（文字 + 自带 30 mil 水平引线；左右按 `pin±10/30` 实测锚点算，水平再留 3+1 mil）、已布直连导线的线段（`_seg2_hit`）。右侧端点若首段后向上拐且 L < 2×字宽+6 会切到导线自动网标（EDA 把导线网标放在首段中点），用“禁上拐带”挡掉。
  - 结果（h743-fc-sch）：**8 条直连导线**：P1 `BEC5_BOOT`、`BEC9_BOOT`；P2 `CC1`、`CC2`；P3 `OSD_RST`、`BUZZER_BASE`、`BUZZER`、`LDO_EN`（= 全部 8 个「同模块同页 2 端点 signal 网」）；layout 四页全 pass（gap P1/P3=55、P2/P4=45，重叠 0、压标题栏 0、全在图内）；schematic **389/389**（补连 340、未连 0、名字不符 0、误连 0）。
  - 程序化检查（用 EDA 回读的真实几何）：直连导线段 **compHits 0 / labelHits 0 / 与其他网标引线交叉 0**（eps 1 mil）；真实 NetLabel 包围盒两两叠字 **0/0/0/0**；放大裁剪目视复核通过（P1 BEC 区、P2 USB 区、P3 LDO/蜂鸣器/OSD 区）。
  - 单测：`tests/test_schlayout.py` 增到 8 项（宽度模型、间距、换行、绕器件盒、直线、绕已有导线）。
  - **还没做**：① 同模块内的**多端点** signal 网（h743-fc-sch 有 7 个：`BEC5_SW`/`BEC5_FB`/`BEC9_SW`/`BEC9_FB`/`BUZZER_DRV` 各 3 端点，`USB_DP_IN`/`USB_DM_IN` 各 5 端点）仍用网标——下一步要做链式/星形多端走线（共享引脚处汇合，注意同网导线不重叠）；② EDA 对左侧网标固定从 pin−30 起排，超长名（如 `USB_DM_IN`）仍会压到自己引脚的引脚号；③ EDA 自动给直连导线生成的网标文字位置随首段长度变（首段中点起排），本题已用禁上拐带规避切字，但未处理文字超出模块框的情况。
- **2026-12-15 夜间：居中排布 + 多端链式走线 + 左长网标/框内收边（abf1c9a 之后）**：
  - **居中排布**（`_pack_block_centered`）：每模块把非 R/C 的“大件”按行排在中间，R/C 小件按与它们在 IR 里的连接引脚（目标 x = 所连大件引脚平均 x；连到引脚上半区→放上方，否则下方）分组排序后放上/下方，小件行按目标 x 左右对齐；某页全居中放不下时自动回退旧排法（P3 仍回退）。离线实测各页是否走居中：**只有 P1 的 BEC 模块**成功用居中排布（P1 主控只有一大件，无小件可分，走旧排法）；**P2 与 P3 的居中 `plan_layout` 都抛 `ValueError(A4 放不下这些模块)` → 整页回退旧排法**；P4 三块分别为全接插件 / 全电阻 / 全电容，没有“大件+小件”可分，走旧排法。四页全 pass（gap P1 35 / P2 45 / P3 55 / P4 45）。
  - **间距模型修正**：`_label_blocks` 改为按“槽位”坐标算（器件包围盒居中放进 `sizes` 槽位，引脚 y 偏移要加 `(slot_h - bb_h)/2`），否则高度差大的相邻器件（如 R13/U7）会把对向网标判错导致叠字。
  - **多端链式走线**：同模块同页、端点 ≥2 的 signal 网不再限 2 端点；按 IR 顺序 / 反序 / 每种起点的最近邻贪心生成候选链序，依次 `_route_two` 相邻端点，在中间端点的引脚处汇合（同网导线只允许公共端点相触或共线首尾相接，不允许重叠/十字穿越；`_wire_conflict`）。结果：P1 `BEC5_FB`（3 端点）与 P2 `USB_DM_IN`（5 端点）成功用链式导线连通。
  - **本轮直连结果**：8 个网 / 12 段导线：P1 `BEC5_BOOT`、`BEC5_FB`、`BEC9_BOOT`；P3 `OSD_RST`、`BUZZER_BASE`、`BUZZER`；P2 `USB_DM_IN`、`CC2`。schematic **389/389**（补连 336、未连 0、名字不符 0、误连 0）；layout 四页 pass（重叠 0、压标题栏 0）。
  - **左长网标不再压引脚号**：实测 EDA 的 `addNetLabel` 左侧标签固定从 pin−30 起排、文字向右排，超长名（`_text_w > 31`）会压到自己的引脚号。`schematic.py` 对这类引脚改为：先 `addNetLabel`，再 `updateNetLabel(rotation:0, x=pin.x-w-2)` 把文字左移到 `[pin-w-2, pin-2]`，再用无网络名的短导线把小段载体线从 pin−30 补到新位置（阈值 31：`V33_IMU` 29.3 / `SBUS_IN` 30.0 不触发，`OSD_RST` 33.1、`USB_DM_IN` 40.5 等才触发）。**踩坑**：`updateNetLabel` 传 `rotation:180` 会把文字放到 `[x-w,x]×[y-8,y]`（跑偏且旋转 180，检查脚本按水平标签统计会漏），必须传 `rotation:0`。案例侧（h743）`_gap_need`/`label_boxes` 同步按 `[pin-w-2, pin]` 占位；未查证其它工程是否有其它锚点差异。
  - **模块框收边**：按每个器件网标占位算块内 min/max x，若超出框（如 MCU U1 左长标签越框）就把该块内容右移并加宽模块框（`plan["blocks"]` 后处理；P1 主控块变宽/右移后标签全在框内）。其它页未越框。
  - **自动网标占位**：给直连导线生成的自动网标（EDA 放首段中点）也加进 `auto_labels` 障碍，后布的导线必须避开先前导线的网标文字；新布导线若其自动网标会压到已有导线/已有自动网标/同网其它链段则放弃该链序（回退为网标）。
  - **校验**：`.tmp/check-all.py` 按回读的真实 NetLabel 包围盒（含 rot/dx/dy）与真实导线检查：四页 **compHits 0 / labelHits 0 / 与其他网导线交叉 0**；真实网标包围盒（含 rot90，按 dx/dy 的真实 bbox）两两叠字 **0/0/0/0**；对回读的模块矩形框（`Rectangle` 的 `getPrimitivesBBox`）逐标签做越界检查，四页 **越界 0**；PNG 已重新导出并目视复核 P1/P2/P3（P1 主控标签在框内；P3 的长名 `OSD_VOUT`/`OSD_VSYNC`/`OSD_HSYNC` 已左移、不压引脚号，OSD_RST/BUZZER 直连导线自动网标在框内）。
  - 单测 `tests/test_schlayout.py` 增到 10 项；全量 **110 项通过**；密钥自检通过。