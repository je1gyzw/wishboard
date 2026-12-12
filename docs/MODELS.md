# 模型接入记录

> 赛事要求：使用模型的作品须提供可复现的运行记录，至少验证一家厂商；
> 每家须注明**模型名称及版本**，并附测试样例、预期结果及运行命令。

## 已实测通过的厂商

| 厂商 | 模型名 | 接口 | 接入方式 | 验证日期 |
| --- | --- | --- | --- | --- |
| DeepSeek | `deepseek-flash`（API 返回 `model: deepseek-flash`） | `https://api.deepseek.com`，OpenAI 兼容 `/v1/chat/completions` | `src/wishboard/llm.py`，仅用标准库 `urllib`，无第三方 SDK | 2026-12-12 |

密钥只从仓库根 `.env` 的 `DEEPSEEK_API_KEY` 读取，不入库（`.gitignore` 已忽略 `.env*`）。

## 运行命令

```powershell
.\.venv\Scripts\wishboard.exe plan "做一个锂电池供电的 555 呼吸灯板，要能 Type-C 充电" --out cases/llm-555
```

## 测试样例与预期结果

| 输入 | 预期 | 实测（2026-12-12） |
| --- | --- | --- |
| 上述愿望 | 产出 `spec.json` + `ir.json`；规格含验收项；缺信息进 `missing` 不脑补；IR 必须过 `IR.check()` | ✅ 验收项 5 条；`missing` 列出电池型号/容量、LED 数量颜色、板框、Type-C 形式、充电电流、指示与欠压阈值、成本上限；IR 27 器件 / 34 网络 / 89 端点，自检通过 |
| 同上 | 模型首次输出不合法时必须自我修复 | ✅ 规格重试 0 次、IR 重试 1 次（首次 IR 未过自检，回喂错误后修好） |
| 故意给非法 JSON | 抛 `LLMError`，不产出半成品文件 | ✅ 见 `tests/test_spec_agent.py` |

## 可复现的两段式流程

1. **愿望 → 规格**：模型输出 JSON → `WishSpec`（pydantic）校验，不合格把错误回喂重试，最多 3 次；
2. **规格 → IR**：模型输出 JSON → `IR` 校验 + `IR.check()` 结构与电气自检，不合格回喂重试，最多 4 次。

**模型只产出 JSON，是否成立由确定性代码判定**——这样"模型胡说"会被挡在落图之前。

## 已知限制

- 映射层**已完成**（`wishboard map`）：通用名走别名表 + 封装拼接，再按封装族/脚数校验；car-taillight 48/48、llm-555 27/27 命中真实库器件。此处原写"尚未映射、不能落图"，2026-12-12 按实测更正。
- 模型被截断（`finish_reason=length`）时自动倍投 `max_tokens`（8000 → 16000）。
- 单次生成约 2 次模型调用，耗时与费用随愿望复杂度上升。
