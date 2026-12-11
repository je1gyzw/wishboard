# practice-555：锂电池供电的 555 呼吸灯板

赛事「报名前必做」的 CLI 练习板。目标不是漂亮，而是**用 CLI 把一块能打样的板从网表走到工程**，并把过程中踩到的坑记下来。

## 电路

\`\`\`
Type-C  ──VBUS──┬── TP4056 ── BAT ──┬── 拨动开关 ── VCC ── 双 555 呼吸电路
  │CC1/CC2→5.1k→GND                   │
  └── C4 10uF / C5 100nF              └── PH2.0 电池座
\`\`\`

| 块 | 器件 | 关键取值 | 依据 |
| --- | --- | --- | --- |
| 输入 | J1 USB-C 16P，R9/R10 | CC 各 5.1k 下拉 | Sink 端向 Source 申请 5V/500mA |
| 充电 | U3 TP4056 | PROG=1.2k 约 1A | 数据手册 Ibat = 1200V / Rprog |
| 指示 | D2 红 / D3 绿，R11/R12 | 1k | CHRG/STDBY 开漏，低有效 |
| 慢振荡 | U1 TLC555，R1/R2/C1 | 100k / 100k / 10uF | T ≈ 0.693·(R1+2R2)·C ≈ 2.1s |
| 积分 | R3 / C2 | 10k / 10uF | 方波转三角波，送到 U2 的 CONT |
| PWM | U2 TLC555，R5/R6/C3 | 10k / 1k / 100nF | f ≈ 1.2kHz，占空比随 CONT 电压变化 |
| 负载 | D1 + R7 | 220R | 3.7V 下约 8mA |

## 明确不做（限制）

- **电池保护电路不在本板**：假设使用自带保护板的电芯。原因见 \`docs/CLI-PRACTICE-555.md\` 的踩坑记录（DW01A + FS8205A 的引脚映射需要按实测符号确认，练习板不拿它冒险）。
- 不做升压：TLC555 在 2–15V 工作，3.7V 直接供电；换 NE555 时需要 4.5V 以上，此时必须升压。
- 不做快充协商、不做电流表。

## 产物

\`\`\`
spec.json    规格与验收点
parts.json   BOM（料号待选型）
ir.json      网表 IR（27 器件 / 20 网络 / 72 端点）
\`\`\`

重新生成：

\`\`\`powershell
.\\.venv\\Scripts\\python.exe tools\\build_practice_555.py
.\\.venv\\Scripts\\python.exe -m pytest tests\\test_practice_case.py
\`\`\`
