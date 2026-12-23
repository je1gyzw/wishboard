# PCB 布局 v3 评估：2D 功能区块布局

## 现状（v2）

- `pcb_layout.py` 按信号网络耦合划分功能区（clusters），输出 `clusterOrder`；
- `PREPARE_JS` 按功能区块连续排序后，使用整板网格/分行打包；
- 去耦/显式 near 目标与热源分离在打包后做二次避障移动；
- 真实验证：`cases/real-verify2` 规则开启/关闭均 0 飞线 / 0 DRC；`cases/env-monitor-verify` 0 飞线、5 条槽区 DRC。

## 2D 区块布局候选方案

| 方案 | 做法 | 优点 | 风险 |
| --- | --- | --- | --- |
| A. 现有聚类排序 + 行列打包（当前） | 簇内连续，按整板行列摆放 | 实现简单、可预测、已验证 | 功能区之间可能跨行/跨列不直观 |
| B. 按簇切分板面区域，簇内单独打包 | 按簇数量把板面分成条带/网格，各簇独立 grid/row | 分区更清晰、便于热源/接口分区 | 区域利用率下降；槽区/边缘避让需重做；需要新的真实 DRC 回归 |
| C. 2D bin packing + 连接代价优化 | 矩形装箱 + 共享网络中心距离代价 | 面积/线长理论更优 | 计算复杂，可能引入新的重叠/DRC 风险，调试成本高 |

## 评估结论

- v2 的聚类排序 + 打包已通过真实工程验证；直接替换为 B/C 风险大且缺少真实回归预算。
- 建议先把“区域提示”作为可选配置（例如 `layoutRules.regions: [{"name":"power","side":"left"}]}），在现有打包器上约束功能区首选位置；保留 fallback 到当前行为。
- 热源/禁布距离目前已由 `thermalSensitive/heatSources/separationRules` 覆盖；矩形禁布区（`keepoutZones`）留待与 EDA keepout API 或更完整 2D 区块打包一起实现。

## 验收建议

1. 新方案必须在 `real-verify2` 与 `env-monitor-verify` 上规则开/关对照，DRC/飞线不劣于 v2；
2. 输出面积利用率、走线数、过孔数、耗时四项指标；
3. 保留 `layoutRules.enabled=false` 与等价 `--no-layout-rules` 回退路径。
