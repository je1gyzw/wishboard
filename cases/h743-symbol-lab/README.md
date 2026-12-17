# h743-symbol-lab：原理图符号标识测试工程

用于实测嘉立创 EDA 专业版「放置」菜单里各类网络标识、端口、跨页连接、测试点、短接、差分对、总线等符号的适用场景。
基于飞控 h743 网表复制改造：**94 个元件**（原 89 个 + 5 个测试点 TP1~TP5），4 页中文图页，只画原理图，不做 PCB 布局布线。

- 图页：主控与电源 / 传感器与接口 / 通信与交互 / 排母引出与外围
- 工程：`design/h743-symbol-lab/h743-symbol-lab.eprj3`
- 输出：`out/sch-p1-mcu-power.png`、`out/sch-p2-sensor-io.png`、`out/sch-p3-comm.png`、`out/sch-p4-headers.png`

## 符号使用建议与本次实测

| 类型 | 本次数量 / 用法 | 什么时候合适 | 实测要点（本工程） |
| --- | --- | --- | --- |
| 网络标签 NetLabel | 258 个；同页局部网络、密脚芯片引脚、符号放不下时的兜底 | 同页内短距离连接、引脚太密不适合放长符号时；优先于长导线 | EDA 会自动生成 30 mil 载体线；左侧引脚长网名（如 `USB_DP_IN`）默认会压到引脚号，需要把标签左移到 `pin.x - 文字宽 - 6` 并补一段载体线。 |
| 电源标识 Power | 46 个；V33 / V5 / V9 / V33_IMU / VBAT_RAW / BEC5_SW 等 | 全局电源轨，同名网络跨页自动相连 | `createNetFlag('Power', net, x, y, rot, mirror)` 引脚锚点在 (x,y)，默认向 +y；网络按名称全局合并。 |
| 接地标识 Ground | 41 个；数字地 / 普通地脚 | 常规地脚，适合全板统一地网络时大量使用 | 符号名可隐藏（本次 GND 名隐藏），保留接地图形即可；实际网络名由传入的 net 决定。 |
| 模拟地 AnalogGround | 1 个；C11.2（AGND） | 模拟/基准/传感器退耦地，需要与数字地在图上区分时 | 图形与普通地不同，便于审图区分；本项目最终所有地脚在网表中统一为 AGND。 |
| 保护地 ProtectGround | 1 个；USB-C1.17（最终网络名设为 AGND） | 接口外壳 / 屏蔽 / 保护地，通常单独命名后单点接到系统地 | 符号类型不会自动改网络名，网络名仍需显式给；实测设为 PGND 时该脚在网表中是独立网络，链式短接没有自动把它并入，最后改为 AGND 才与 IR 一致。 |
| 跨页连接标识 Off-Page Connector（In / Out / BI） | 24 个（In 12、Out 3、BI 9）；U1 跨页信号、晶振/电阻/测试点跨页互连 | 多页原理图，尤其需要标明信号方向（输入/输出/双向）时 | 引脚必须接到导线才算进网表：直接压在元件引脚上不生效，沿该符号引脚补 3 mil 短线后才连通；默认 Name 文字会压在符号或引脚号上，需用属性 `setState_X/Y` 移到符号外侧（对齐方式 2=左对齐、8=右对齐）；自动设计号 Uxx 已隐藏。 |
| 网络端口 NetPort（IN / OUT / BI） | 9 个（IN 3、OUT 3、BI 3）；U1 的 UART3、SPI_MISO、SD_CS、PWM8，R15/R17/R25 反馈/CC2，J9.5 NRST | 板级接口/排母/对外信号，想在图上直接看出方向；比跨页标识更适合高可见度接口 | 直接放在引脚端点即可连通；IN 默认向 -x、OUT 向 +x，长度约 31、高约 11；在 10 mil 间距的密脚上相邻放置会拥挤，应优先放间距大的引脚或退回 NetLabel。 |
| 测试点 Test Point | 5 个 TP1~TP5（SWDIO、SWCLK、NRST、V33、AGND） | 调试/烧录/探针测量点，量产 ICT 或首板调试 | 器件 `5010_C2906765`（封装 `TESTPOINT-TH_BD3.2`）1 脚，网表连接正常；属于实际器件，会进 BOM/PCB。 |
| 短接标识 ShortCircuitFlag / Short-Symbol | 2 个短接标识组成 GND-AGND-PGND 单点短接示意链（P1） | 同一块板上需要分开命名、单点连接的网络：AGND/DGND/PGND、电流采样开尔文接点、跳线式网络桥 | 两脚特殊符号，引脚在中心 ±10；`createShortCircuitFlag` 与 `Short-Symbol` 器件等效、无 Designator；单对实测可合并不同网络（GND+AGND→AGND，AA/BB→AA，CC/DD→CC）。**注意**：三条地链串联时第二段没有按预期把 PGND 并进主地，建议每条短接只桥接两个明确网络并回读网表确认。 |
| 差分对标识 Differential-Pairs-Flag | 1 个，Name = `USB_DP/USB_DM`，放在 USB 区域右上 | 标识差分对，提醒 Layout 按差分规则处理 | 0 引脚，仅图形注释；实测网表 `differentialPair` 与 `differentialPairGroups` 都保持为空，不改变电气连接，差分规则需在 PCB 规则里设置。 |
| 总线 Bus | 1 条，`PWM[1..10]`，放在排母区域顶部 | 一组同类信号成束走线/分组管理，如 PWM[1..10]、D[0..7] | 图形总线；实测网表 `netClass` 出现 `PWM[1:10]` 且包含 PWM1~PWM10（TrackPhysics 为空），不新增引脚连接；用 `sch_PrimitiveBus.create` 创建，打开对应页才生效。 |
| 非连接标记 NoConnect | 71 个未用引脚标绿叉 | 芯片未用/保留引脚，避免悬空检查告警和误连 | `setNoConnect` 生效；网表中这些引脚保持空网络，与 IR 的 noconnect 集合一致。 |

## 电气验证

- IR 端点 **451** 个（380 个连接端点 + 71 个 noconnect）。
- 从 EDA 导出网表后运行 `python tools/verify_netlist.py .tmp/lab-netlist.json cases/h743-symbol-lab/ir.json`：
  **网表一致 451 / 451，未连 0，名字不符 0，悬空脚被误连 0，多出 0**。
- 94 个元件；网表 83 个有引脚网络、71 个空脚；全板地网络最终统一为 **AGND**。
- 详细统计见 `out/symbol-report.json`。

## 复现步骤（核心）

1. `wishboard place cases/h743-symbol-lab --session <id>` 建工程并摆放 94 个器件（本工程使用 `--session` 指定的新工程会话）。
2. 设置 `WB_NO_DIRECT_WIRES=1` 运行 `wishboard layout cases/h743-symbol-lab --session <id>`，只做模块排版、不画模块内直连导线。
3. 用符号规划脚本按引脚位置批量放置 NetFlag / NetPort / Off-Page / NetLabel / NoConnect，并放置测试点、差分对标识、总线和接地短接链。
4. 左侧超长网标左移补载体线；跨页标识外移 3 mil 补连接线，并按对齐方式把 Name 属性移到符号外侧。
5. 导出网表用 `tools/verify_netlist.py` 校验，导出四页 PNG 复查布局。

> 说明：本工程页名中文是通过关闭服务后修改 `.eprj3` 的 `profile.sheets[].title` 与对应 `.esch2` 文件名得到的（`modifySchematicPageName` 实测总返回 false）；默认模板自带的空 PCB/面板目录未做任何布线。
