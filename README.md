# WishBoard（许愿板）

> 一句话到一块能下厂的板。
> **#嘉立创EDA AI生态热身赛** · AI Agent 赛道

输入一句产品构想，Agent 拆解功能指标、选型、生成**可编辑**的原理图与 PCB，导出 BOM / Gerber / 贴片坐标 / 网表；需求变更时在**原工程上增量改版**，锁住已确认的设计约束并复验受影响的指标。

> 状态：**工作区新建（2026-12-11）**。代码与案例正在按开发计划推进，本文随进度更新；未实现的能力不会写进这里。

## 环境要求

- Windows 10/11（本项目在 Windows 上开发与验证）
- Python 3.13+
- git
- 嘉立创EDA 专业版桌面客户端 >= 4.1.70（CLI 能力自该版本起提供）

## 安装

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

## 运行

```powershell
.\.venv\Scripts\wishboard.exe version    # 版本
.\.venv\Scripts\wishboard.exe doctor     # 探测 Python / git / 嘉立创EDA CLI，缺什么直接说
.\.venv\Scripts\python.exe -m pytest     # 单测
```

## 目录

```
src/wishboard/   包本体
tests/           单测
design/          嘉立创EDA 工程（.eprj3）
docs/            架构、案例、验收表、开发计划
```

## 模型

计划接入 **DeepSeek**（API 模型 id `deepseek-flash`），模型名与版本随验收表一并记录。密钥走环境变量，不入库。

## 合规与原创

- 本项目代码自赛事立项后新写，未使用任何既有项目代码；
- 原理图 / PCB / BOM 由本项目脚本读写 `.eprj3` 生成，过程与产物可复现；
- 第三方数据（器件库、价格）来自立创商城公开接口，仅用于选型参考。

## License

MIT。
