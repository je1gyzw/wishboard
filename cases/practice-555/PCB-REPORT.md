# 练习板 PCB 结果（2026-12-11）

板子：`design/WishBoard-Practice555`，板框 **40×30 mm**，双层，27 器件。

## 数字

| 项 | 结果 |
| --- | --- |
| 板框层 | 11（Board Outline），用 `pcb_PrimitivePolyline` 画闭合矩形 |
| 器件 | 27/27 从原理图导入并布局 |
| 布线 | 463 段走线、64 个过孔，**飞线 0** |
| DRC | **5 条**，全部是 Track ↔ Slot Region（走线穿过 Type-C 的槽孔区） |
| 导出 | Gerber.zip（15 个条目：2 铜层 + 丝印/阻焊/钢网 + 板框 + 2 个钻孔文件）、BOM.csv、PickAndPlace.csv、Netlist.net |

## 怎么走到这的（三轮）

1. **按点布局** → 38 条 DRC。全是 Track ↔ SMD Pad 间距 0：USB-C 封装宽 439 mil，被旁边的电容压住。
2. **按电气分区重排**（150 mil 间距）→ 飞线 0，但 DRC 涨到 79，其中 24 条 SMD Pad ↔ SMD Pad 距离 0 —— 还是压件。
3. **按焊盘真实包围盒做矩形排布** → 飞线 0、DRC 5。

关键教训：**布局必须用封装的真实包围盒**，不能按器件中心点估。Type-C 16P 实测 439×241 mil（约 11×6 mm），按点排必然压件。

## 剩下的 5 条

走线穿过 Type-C 的 plated slot（槽孔）区域。这是**自动布线器不认 Slot Region 造成的**，和你 L1 那块板的
`Slot Region to Track` 属于同一类。处理方式只有两条：

- 手工改道这 5 段（GUI 里最快）；
- 或在 J1 周�围布留白，让布线器绕开（需要单独给 J1 做 fanout）。

本板不追求 DRC 0 —— 这是练习件，目的是把 CLI 链路跑通并记录能力边界。
