# G4-1 探测记录：4 层板能不能做（2026-12-12）

## 目的

DEV-PLAN-V2 把 4 层作为正式阶段。这一步只回答一个问题：**CLI 侧有没有能力把一块板设成 4 层、
并在内层铺出铜**。不涉及布线质量，也不涉及模型。

## 环境

- 嘉立创EDA 专业版 **V4.1.126**，运行模式 HALF_OFFLINE
- 工程：`car-taillight`（PCB uuid `7467ca862081df74`），2 层，100×75mm，49 器件，当前 DRC 0
- 探测走 `lceda-pro invoke`，先 `openDocument` + `waitForDocumentReady` 激活 PCB 再调用

## 做了什么

1. 读基线：`pcb_Layer.getStackup()` 的铜层（`kind === 'copper'`）；
2. 依次调用 `pcb_Layer.setTheNumberOfCopperLayers(6 / 4 / 2)`，每次等 4 秒再回读叠层；
3. 另跑一轮：设 4 层 → `pcb_Document.save()` → 回读 → 关闭文档 → 重开 → 再回读；
4. 内层覆铜：`pcb_MathPolygon.createPolygon(['R',2000,2000,600,400,0,0])`（**await**）→
   `pcb_PrimitivePour.create({net:'GND', layer:15, complexPolygon:poly})` →
   `rebuildCopperRegionsByLayer(15)` / `rebuildAllCopperRegions()`；
5. 每一步都读 `pcb_Drc.checkDetailed` 的条数。

## 结果

| 操作 | 返回值 | 回读铜层 | 结论 |
| --- | --- | --- | --- |
| `setTheNumberOfCopperLayers(6)` | `true` | Top / Bottom | 未生效 |
| `setTheNumberOfCopperLayers(4)` | `true` | Top / Bottom | 未生效 |
| `setTheNumberOfCopperLayers(2)` | `true` | Top / Bottom | 未生效 |
| 设 4 层 + `save()` + 重开文档 | `true` | Top / Bottom | 仍未生效 |
| `create({net:'GND', layer:15, ...})` | 抛错 | — | `Cannot read properties of undefined (reading 'getSource')` |
| `rebuildCopperRegionsByLayer(15)` | `[]`（0 个） | — | 无覆铜可重建 |
| `rebuildAllCopperRegions()` | `[]`（0 个） | — | 同上 |
| DRC | 0 | — | 探测没有污染现有板 |

叠层细节（2 层时）：铜层 `Top Layer`(1.379 mil) / `Bottom Layer`(1.378 mil)，介质 `Dielectric1` FR4 59.449 mil，
整板厚 62.994 mil。设 4 层后这份数字**一个都没变**。

另外确认：`dmt_Pcb.createPcb(boardName)` 只接受板名，**不能在建板时指定层数**；
`pcb_Layer.getAllLayers()` 返回的是 32 个内层占位符（id 15–46），**不能**用来判断当前是几层——
必须读 `getStackup()` 的 `kind === 'copper'`。

## 结论（G4-1 不通过）

在本机这一版客户端上：

1. **层数设置接口是空操作**——返回 `true` 但叠层不变，保存与重开都不改变；
2. **内层覆铜建不出来**（`create` 直接抛错），两层板上的覆铜重建也返回 0 个；
3. 因此 4 层、6 层都无法由流水线落地。

## 对现有板的影响

探测在同一块工程上做的，结束后回读确认没有被改坏：

| 项 | 探测后回读 |
| --- | --- |
| 覆铜 | 0 个（探针覆铜已删除） |
| 铜层 | Top / Bottom（仍是 2 层） |
| 过孔 | 158 |
| 飞线 | 0 |
| DRC | 0 |
| 走线 | 620（流水线计数为 810；EDA 保存时会合并共线短段，口径差异见 README） |

## 补充验证：全新工程上同样不生效

为排除「旧板状态导致」的可能，另建了全新工程 `usb-hub-4l`（PCB uuid `b80d2e2a89d95738`，
空板、只摆器件未布线）再测一次：

| 操作 | 返回 | 回读铜层 |
| --- | --- | --- |
| `setTheNumberOfCopperLayers(4)` | `true` | Top / Bottom |
| 紧接 `pcb_Document.save()` 后回读 | — | Top / Bottom，总厚 62.99 mil 不变 |

两块不同状态的板（有走线的 car-taillight、全新的 usb-hub-4l）表现一致，
说明**不是工程状态问题，是接口在本版本不生效**。

## 限制与未验证

- 结论只对 **V4.1.126 + HALF_OFFLINE** 成立；换版本或换模式没有验证，不能外推；
- 没试过 GUI 里手工设层：如果客户端界面的"板层设置"能把板改成 4 层，那么流水线**可能**能在
  已经 4 层的板上正常布局布线（这一点尚未验证，是下一步最经济的验证路径）；
- 覆铜那步的失败可能只是 `complexPolygon` 参数形状不对（`createPolygon` 返回的对象带 `polygon` 字段、
  没有 `getSource`），也就是说**这一条还不能断言"内层覆铜永远不行"**，只能说按文档写法没成功。

## 下一步（按代价从低到高）

1. 在客户端界面手工把 car-taillight 改成 4 层，再跑一次 `wishboard pcb`，看布线是否用上内层——
   成本一次点击，能立刻分清"接口空操作"还是"层数本来就得靠界面"；
2. 查清 `complexPolygon` 的正确构造方式（读 `PCB_MathPolygon` 的类型定义），再验一次内层铺铜；
3. 升级客户端版本后重跑本探测。