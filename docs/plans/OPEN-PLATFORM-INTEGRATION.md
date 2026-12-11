# 接入嘉立创开放平台（选型层 / 报价）· 方案

> 来源：open.jlc.com 公告《Skill 上线，让 AI 一句话调用 API 接口》、扩展文档、扩展广场。
> 本机已装 `jlc-openapi-cli@0.2.0`（111 个接口可离线列出），但**没有任何密钥**。

## 一、现状：选型层是空的

`cases/practice-555/parts.json` 里每行都是 `lcsc: C000000`、`unit_price_cny: null`，
价格表只能人工填。评审要求"价格可核、替代料"，这一层现在是占位。

## 二、开放平台刚好补上

| 我们的缺口 | 对应接口 |
| --- | --- |
| 真实料号 / 库存 / 阶梯价 | `POST /lcsc/openapi/product/get/price/by/code`（立创商城商品价格查询） |
| 型号批量搜索（选型） | `POST /lcsc/openapi/bom/search` |
| BOM 一键配单 | `POST /lcsc/openapi/bom/submit` + `/lcsc/openapi/bom/result` |
| 元器件信息（封装/品牌） | `POST /smtOpenApi/smtComponent/selectComponentInfoByCodes` |
| **这块板打样多少钱** | `POST /pcb/onlinePrice/get`（在线计价） |

最后一条对演示特别有用："40×30 双面 5 片，多少钱" 能直接算出来，不用人肉去下单页。

## 三、卡在哪（只能你做）

1. 打开 open.jlc.com 控制台 → 创建应用 → **开通业务线**（立创商城 / SMT / PCB 分别要勾）；
2. 拿到 AppID / AccessKey / SecretKey；
3. 本机执行（交互输入，**不要贴到对话里**）：

```powershell
jlc-openapi-cli init
```

写入 `~/.jlc-openapi-config.json`，签名在本机完成。

> 已知坑（你经验包里记过）：应用审核通过 ≠ 商城接口已授权，
> `product/get/price/by/code` 可能仍 403「接口权限不足」——那是业务线没勾，不是密钥错。

## 四、拿到密钥后我做什么

| 步骤 | 产出 |
| --- | --- |
| `wishboard parts <case>` | 读 `parts.json` 的器件名 → `bom/search` 匹配 → 回填真实 C 号、封装、库存、阶梯价 |
| 价格合并 | 优先用接口价，写进 `prices.json` 并记录抓取时间与来源，供 `status` 核账 |
| `wishboard quote <case>` | 调 `/pcb/onlinePrice/get`，报"这块板 N 片多少钱" |
| 降级 | 无密钥 / 403 / 超时：保持现在的行为（标"无法自动判定"），**不伪造价格** |

## 五、扩展（.eext）这件事

扩展广场 `jlc-ext.com` 是"工具生态赛道"的形态：把工具做成编辑器内插件（`.eext`，
高级 → 扩展管理器导入）。WishBoard 报的是 **AI Agent 赛道**，扩展不是必需；
但发布一个扩展对"社区影响力"有帮助，属于赛后或有余量时再做，优先级低于 M3 的案例。

---

## 六、技能包已到手（2026-12-11 晚），请求体不用再猜

用户提供了官方技能包 zip（24 个文件：`references/` 下 19 份接口文档 + `scripts/jlc.js` + `SKILL.md`）。
下面是**文档里写的真实请求体**，与之前靠错误信息试探的结论对照：

| 接口 | 真实 body | 之前我猜的 | 差异 |
| --- | --- | --- | --- |
| `/lcsc/openapi/product/get/price/by/code` | `{"productCodeList":["C1001","C1002"]}` | `{"openPubPriceReqVO":{"productCodeList":[...]}}` | **不用套壳**，文档示例是平铺的 |
| `/lcsc/openapi/bom/search` | `{"querys":["smt","未知"]}` | `{"querys":[...]}` | 一致（querys 是字符串数组） |

价格响应结构（文档给的）：

```json
{"code":200,"successful":true,"data":[{"productId":100123,"productCode":"C12345",
  "priceList":[{"startStep":1,"originPrice":10.50,"discountedPrice":8.80},
               {"startStep":10,"originPrice":9.80,"discountedPrice":8.20}]}]}
```

BOM 型号搜索响应里对选型有用的是：`productCode`(C 号) / `productModel`(型号) / `standard`(封装) /
`gdStockNum`(广东仓库存) / `priceList`(阶梯价) / `brandName`。

**另一个重要发现**：技能包 SKILL.md 里写明 BOM 配单 `bom/submit` **当前平台额度未配置（实测 429）**，
需要联系开放平台开通。所以 `parts` 的第一版先做 **型号搜索 + 价格**，BOM 配单等额度。

### 剩下的实现顺序（等审核通过）

1. `wishboard parts <case>`：`bom/search` 按器件名匹配 → 回填 C 号/封装/库存/阶梯价，写 `sourcing.json`；
2. `wishboard quote <case>`：`pcb/onlinePrice/get`（57 字段，文档在 `references/pcb/066_onlinePrice.txt`）；
3. 失败降级不变：401/403/429 一律标"无法自动判定"，不伪造。
