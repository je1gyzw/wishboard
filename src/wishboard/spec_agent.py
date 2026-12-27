"""愿望 → 规格 → IR。

模型只负责产出 JSON，**是否成立由确定性代码判定**：
规格过 pydantic、IR 过 IR.check()，不合格就把错误原样回喂给模型重试。
这样"模型胡说"会被挡住，而不是把错误带到原理图/PCB。
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from .ir import IR, IrError
from .llm import Client, LLMError
from .spec import WishSpec

FENCE = chr(96) * 3
TRUNCATED_HINT = "finish_reason=length"


def _chat_with_budget(client: Client, messages: list[dict], *, budget: int = 8000, retries: int = 2):
    """模型被截断时（推理 token 吃满预算）自动倍投重试。"""
    current = budget
    last: LLMError | None = None
    for _ in range(retries + 1):
        try:
            return client.chat(messages, json_mode=True, max_tokens=current)
        except LLMError as exc:
            last = exc
            if TRUNCATED_HINT in str(exc):
                current *= 2
                continue
            raise
    raise last  # pragma: no cover

SPEC_SYSTEM = """你是硬件需求分析师。把用户的一句话愿望拆成结构化规格。

只输出一个 JSON 对象，字段：
- title: 产品名（中文，简短）
- summary: 一句话说明
- functions: 字符串数组，每条是一个可验证的功能
- interfaces: 字符串数组，如 "USB-C 供电"、"I2C OLED"
- budget_cny: 数字或 null（不确定就 null，不要编）
- board_mm: [宽, 高] 数字数组或 null（不确定就 null）
- board_layers: 铜层数（如 4）或 null
- board_thickness_mm: 板厚 mm（如 1.6）或 null
- differential_pairs: 数组，每项 {"name":"差分对名","positive_net":"P网络","negative_net":"N网络","impedance_ohm":数字或null}；用户没提差分对就给空数组
- interface_sides: 对象，把用户要求的接口摆放方向写成 {"接口关键词":"top|bottom|left|right"}（如 {"HDMI":"left","MIPI":"right","电源":"top","I2C":"bottom"}）；用户没提四边/贴边布局就给 {}
- mounting_holes: 安装孔数量整数或 null（用户说“四角安装孔/4个M3孔”等才填，不确定就 null）
- mounting_hole_mm: 安装孔孔径 mm 或 null；mounting_hole_pad_mm: 焊环直径 mm 或 null
- acceptance: 数组，每项 {"id":"A1","statement":"可验证的验收句","metric":字符串或null,"target":字符串或null,"verify_by":"manual|automated|simulation"}
- missing: 字符串数组，列出必须问用户才能定的信息（没有就给空数组）

规则：
1. 不许编造用户没说的指标、价格、尺寸；不确定就放 missing。
2. acceptance 至少 3 条，必须是能被量出来或看出来的句子。
3. 只输出 JSON，不要解释、不要 Markdown 代码块。"""

IR_SYSTEM = """你是硬件设计工程师。把结构化规格翻译成 IR（中间表示），由确定性代码落图。

只输出一个 JSON 对象，字段：
- project: 工程名（英文、短横线）
- board_mm: [宽, 高]，单位 mm
- board_layers: 铜层数（2..6）或 null
- board_thickness_mm: 板厚 mm 或 null
- components: 数组，每项 {"ref":"U1","part":"器件名","footprint":"封装名","value":"阻值/容值或null","edge":"top|bottom|left|right或null","rotation":数字或null}；edge 只给需要贴板边的接口/连接器（按规格 interface_sides 匹配到的器件），其余为 null；rotation 非必要不填
- nets: 数组，每项 {"name":"网络名","kind":"signal|power|ground|noconnect","endpoints":[{"ref":"U1","pin":"1"}]}
- differential_pairs: 数组（没有就给空数组），每项 {"name":"差分对名","positive_net":"P网络名","negative_net":"N网络名","impedance_ohm":数字或null,"width_mil":数字或null,"gap_mil":数字或null}
- mounting_holes: 数组（没有就给空数组），每项 {"hole_mm":孔径mm或null（null用默认3.2）,"pad_mm":焊环mm或null（null用默认5.8）,"x_mm":数字或null,"y_mm":数字或null,"net":网络名或null,"pad_number":字符串或null}；规格给了安装孔数量就输出对应数量（坐标未知时 x_mm/y_mm 填 null，由布局器自动放板角），不要编造具体坐标

规则（违反会被打回重做）：
1. 每个元件必须有唯一的 ref 与 part、footprint。
2. 除 noconnect 外，每条网络至少 2 个端点；电源/地必须标 power/ground。
3. 一个引脚只能属于一条网络。
4. 引脚号用器件常见编号（芯片用数字，连接器用 1..n），不确定就选一种并保持一致。
5. 差分对的正/负网络必须在 nets 中存在且 kind 为 signal；同一网络不要出现在多个差分对里。
6. 用户/规格给的板框、层数、板厚、差分/阻抗、接口朝向与安装孔要求要原样带到字段里，不确定的不要编。
7. 不要输出原理图/PCB 的坐标；布局由后续流程负责。
8. 只输出 JSON，不要解释。"""


def _extract_json(text: str) -> dict:
    """容忍模型在 JSON 外面包了代码块或解释。"""
    stripped = text.strip()
    if stripped.startswith(FENCE):
        lines = [ln for ln in stripped.splitlines() if not ln.strip().startswith(FENCE)]
        stripped = "\n".join(lines).strip()
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("响应里找不到 JSON 对象")
    return json.loads(stripped[start:end + 1])


def wish_to_spec(wish: str, client: Client | None = None, *, attempts: int = 3) -> tuple[WishSpec, list[str]]:
    """返回 (规格, 每次尝试的错误记录)。"""
    client = client or Client()
    messages = [
        {"role": "system", "content": SPEC_SYSTEM},
        {"role": "user", "content": wish},
    ]
    errors: list[str] = []
    for _ in range(attempts):
        reply = _chat_with_budget(client, messages)
        try:
            spec = WishSpec.model_validate(_extract_json(reply.text))
        except (ValueError, ValidationError) as exc:
            errors.append(str(exc)[:400])
            messages.append({"role": "assistant", "content": reply.text})
            messages.append({"role": "user", "content": f"上一条不符合 schema：{exc}\n请只输出修正后的 JSON。"})
            continue
        return spec, errors
    raise LLMError("规格生成失败：" + ("；".join(errors) if errors else "未知原因"))


def spec_to_ir(spec: WishSpec, client: Client | None = None, *, attempts: int = 4) -> tuple[IR, list[str]]:
    """返回 (IR, 每次尝试的错误记录)。IR 必须过 IR.check() 才算成立。"""
    client = client or Client()
    payload = spec.model_dump_json(indent=2)
    messages = [
        {"role": "system", "content": IR_SYSTEM},
        {"role": "user", "content": "规格如下：\n" + payload},
    ]
    errors: list[str] = []
    for _ in range(attempts):
        reply = _chat_with_budget(client, messages)
        problem = ""
        try:
            ir = IR.model_validate(_extract_json(reply.text))
            ir.assert_valid()
            return ir, errors
        except (ValueError, ValidationError) as exc:
            problem = str(exc)[:400]
        except IrError as exc:
            problem = str(exc)[:800]
        errors.append(problem)
        messages.append({"role": "assistant", "content": reply.text})
        messages.append({"role": "user", "content": f"上一条 IR 自检不通过：\n{problem}\n请只输出修正后的 JSON。"})
    raise LLMError("IR 生成失败：" + ("；".join(errors[-2:]) if errors else "未知原因"))


def plan(wish: str, *, client: Client | None = None, out_dir: str | Path | None = None) -> dict:
    """一句愿望 → spec.json + ir.json（可选落盘），返回汇总。"""
    client = client or Client()
    spec, spec_errors = wish_to_spec(wish, client)
    ir, ir_errors = spec_to_ir(spec, client)
    if out_dir is not None:
        target = Path(out_dir)
        target.mkdir(parents=True, exist_ok=True)
        spec.save(target / "spec.json")
        ir.save(target / "ir.json")
    return {
        "wish": wish,
        "model": client.model,
        "title": spec.title,
        "missing": spec.missing,
        "acceptance": len(spec.acceptance),
        "specRetries": len(spec_errors),
        "irRetries": len(ir_errors),
        "stats": ir.stats(),
    }
