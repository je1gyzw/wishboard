# usb-hub-4l（SL2.1A 四口 USB2.0 HUB，4 层验证工程）

## 当前状态（2026-12-12）

| 步骤 | 结果 |
| --- | --- |
| 规格 `spec.json` | 6 条验收项（A5=4 层、A6=90Ω 差分） |
| 器件清单 | 41 个（主控 1、USB-C 1、USB-A 4、USBLC6 5、SMF5.0CA 5、PTC 5、阻容 18、晶振 1） |
| 映射 `map` | **41/41 命中**立创库 |
| 建工程 + 摆放 `place` | **41/41 成功**，PCB uuid `b80d2e2a89d95738` |
| 网表 | **已写并核对 149/149**（26 网络），引脚编号全部从符号读回 |
| 4 层 | **成立**：启用铜层 2→4（Top/Bottom/Inner1/Inner2） |
| 布线 | **602 走线 / 98 过孔 / 0 飞线**，且**用上了内层**：layer1=261、layer2=26、Inner1(15)=114、Inner2(16)=101 |
| Gerber | **12 个层文件，含 `Gerber_InnerLayer1.G1` 与 `Gerber_InnerLayer2.G2`** → 4 个铜层成立 |
| DRC | **读数不稳定**，见下 |

## DRC = 2 条（客户端实测，已定性）

**客户端点「检查DRC」结果：2 条**，与 CLI 连读一致。规则 `copperThickness1oz`，类型 `Track-Slot Region`。

两条的具体位置与层（CLI 取到的原始数据）：

| # | 规则 | 对象 | 层 | 位置 |
| --- | --- | --- | --- | --- |
| 1 | `copperThickness1oz` | Track ↔ Slot Region | **15（Inner1）** + 12（多层） | (3375.3, 243.5) |
| 2 | `copperThickness1oz` | Track ↔ Slot Region | **16（Inner2）** + 12（多层） | (3384.1, 248.4) |

**原因：两条内层走线穿过了 USB-C 区域的挖槽区**（槽是通孔，任何层穿过都非法）。
板框从 95×45 放大到 100×48 仍复现，说明与布局密度无关，是路由器不避让槽区。

> 根因在工具侧：`pcb.py` 的路由器只避让焊盘/走线，**不知道槽区（Slot Region）的存在**，
> 而 API 里也没有槽区查询接口（`doc api --search Slot` 无匹配）。修法要么加 keepout，
> 要么从焊盘形状反推槽区几何。已记进 DEV-PLAN-V2 作为 G4-2 的遗留项。

## 网络表要点（按符号引脚实测）

- SL2.1A：1 DM4 / 2 DP4 / 3 DM3 / 4 DP3 / 5 DM2 / 6 DP2 / 7 DM1 / 8 DP1 / 9 DM / 10 DP / 11 VDD5 / 12 GND / 13 VDD33 / 14 VDD18 / 15 XOUT / 16 XIN
- USB-C1 的 DP1/DN1（4/5）与 DP2/DN2（12/13）在板上并接，USB2.0 只用一对；SBU1/SBU2/EH 悬空（打了不连接标记）
- 每口：`U1.DPx/DMx → USBx.D+/D- → Dx(I/O1, I/O2)`，`Dx.5 → VBUSx`、`Dx.2 → GND`
- 电源：`VIN5V`（USB-C VBUS）→ `F1` → `VCC5V` → `F2~F5` → `VBUS1~VBUS4`

## 与原始设计的差异

- 4 个 M3 安装孔（SCREW1~4）没进 IR：流水线不生成安装孔，需客户端手工放
- 晶振负载电容 C16/C17 = 18pF（按 12pF 负载估算，原设计未给值）
- F1 用 `mSMD200`（Ihold 2A）承担输入侧保护
- 90Ω 差分阻抗未做，A6 未通过