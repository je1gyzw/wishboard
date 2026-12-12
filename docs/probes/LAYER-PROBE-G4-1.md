# G4-1 探测记录：4 层板能不能做（2026-12-12，已更正）

> **重要更正**：本文件初版结论是「不通过」，那是**错的**。错在判据：我用 `getStackup()` 数铜层，
> 而它反映的是「物理叠层配置」，不随层数设置更新。正确判据是 `pcb_Layer.getAllLayers()` 的
> `layerStatus`（1=启用，0=未启用）。更正后的结论见下。

## 结论

**`pcb_Layer.setTheNumberOfCopperLayers(4)` 是生效的**，4 层板可以建出来。

## 证据（对照两块板）

| 板 | Top | Bottom | Inner1 | Inner2 | Inner3 | 启用铜层数 |
| --- | --- | --- | --- | --- | --- | --- |
| `practice-555`（2 层） | 1 | 1 | **0** | **0** | 0 | **2** |
| `usb-hub-4l`（设 4 层后） | 1 | 1 | **1** | **1** | 0 | **4** |

（数字是 `getAllLayers()` 里每个层的 `layerStatus`；`countEnabled` 统计 `type=SIGNAL` 且 `layerStatus=1` 的层数）

客户端界面也印证：usb-hub-4l 的图层面板多出「内层 → 15 内层1 / 16 内层2」两项。

## 我为什么先判错

1. 用 `getStackup()` 统计 `kind === 'copper'` 的条目，设 4 层前后都只返回 Top/Bottom——于是判成"空操作"；
2. `getAllLayers()` 会返回 Inner1…Inner32 共 32 个内层对象，**不能靠它有没有 Inner 判断层数**，
   必须看 `layerStatus`；两张表我都看错了一次。

教训：判据要能被对照实验证伪。这次是拿 practice-555（确定 2 层）做对照才翻案的。

## 内层能不能放铜、Gerber 出不出内层（已验证）

两件事都验证通过了：

1. **内层可以放铜**：`pcb_PrimitiveLine.create(net, layer, startX, startY, endX, endY, lineWidth, lock)`
   是**位置参数**（对象参数会报「坐标必须是有限数值」），用 `layer=15` 建了一条 10mil 走线，
   返回 `getState_Layer() = 15`，落盘成功。
2. **Gerber 会出内层**，但有条件：

| 导出时机 | 层文件 |
| --- | --- |
| 内层无铜（刚设完 4 层） | 7 个：GTL / GBL / GTO / GBO / GTS / GBS / GKO，**没有内层** |
| 内层放了一条线后 | 8 个：多出 **Gerber_InnerLayer1.G1** |

也就是说：**空内层会被 Gerber 导出跳过**，不是「不支持内层」。第一版"Gerber 只有 2 层"的观察
同样是因为内层没铜，不能当成层数没生效的证据。

探针走线已删除（`linesLeft = 0`），板子回到干净状态。

## G4-2 进展：内层确实被用上了

在 4 层的 usb-hub-4l 上跑 `wishboard pcb`（41 器件、149 端点）：

| 项 | 结果 |
| --- | --- |
| 走线 / 过孔 | 602 / 98 |
| 飞线 | **0** |
| 按层统计走线 | layer1=261、layer2=26、**Inner1(15)=114、Inner2(16)=101** |
| DRC | 读数不稳定：连读 3 次=2 条（`copperThickness1oz`），单读/预热读=0 条 |

结论：**4 层布线这条链是通的**，内层被真正用上（215 段落在内层）。
**G4-2 判定：未通过。** 客户端点「检查DRC」为 **2 条**，与 CLI 连读一致：规则 `copperThickness1oz`、类型 `Track-Slot Region`，
两条内层走线（Inner1 @(3375,243)、Inner2 @(3384,248)）穿过 USB-C 区域的挖槽区。槽是通孔，任何层穿越都非法。
详细记录见 `cases/usb-hub-4l/NOTES.md`。

## 还没验证的

| 项 | 状态 |
| --- | --- |
| 布线是否使用内层 | **未验证**：需要在 4 层的 usb-hub-4l 上跑一次 `wishboard pcb`，看走线/过孔是否落在 Inner1/Inner2 |
| Gerber 是否含 4 个铜层 | **未验证**：导 Gerber 后数层文件（.GTL/.GBL + 两个内层） |
| 内层覆铜 | **未验证**：`pcb_PrimitivePour.create` 报 `reading 'getSource'`，怀疑是 `complexPolygon` 参数形状问题，不是能力缺失 |
| 6 层 | **未验证**：同一接口给 6 应同理生效，但要另跑一次探测确认 |
| 阻抗控制 | 未做，也不能声称 |

## 环境

- 嘉立创EDA 专业版 **V4.1.126**，HALF_OFFLINE
- 触发原因：DEV-PLAN-V2 要把 6 层排进来，先确认 4 层这条路通不通

## 与旧探测记录的关系

初版里"设层 + save + 重开仍 2 层"的观察是真实的，但**解读错了**——那个观察只说明 `getStackup()` 没变，
不说明铜层没启用。原始数据保留在本文件的历史版本里（`git log -p docs/probes/LAYER-PROBE-G4-1.md`）。