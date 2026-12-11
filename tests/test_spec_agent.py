import json

import pytest

from wishboard import spec_agent
from wishboard.llm import Reply


class FakeClient:
    def __init__(self, replies, model="fake-model"):
        self.replies = list(replies)
        self.model = model
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append(list(messages))
        return Reply(text=self.replies.pop(0), model=self.model)


VALID_SPEC = {
    "title": "555 呼吸灯",
    "summary": "锂电池供电的 555 呼吸灯",
    "functions": ["Type-C 充电", "呼吸灯"],
    "interfaces": ["USB-C"],
    "budget_cny": None,
    "board_mm": None,
    "acceptance": [
        {"id": "A1", "statement": "插上 USB-C 能充电", "verify_by": "manual"},
        {"id": "A2", "statement": "呼吸周期约 2 秒", "verify_by": "manual"},
        {"id": "A3", "statement": "充电时红灯亮", "verify_by": "manual"},
    ],
    "missing": ["电池容量"],
}

VALID_IR = {
    "project": "llm-555",
    "board_mm": [40, 30],
    "components": [
        {"ref": "R1", "part": "RES", "footprint": "R0805", "value": "1k"},
        {"ref": "D1", "part": "LED", "footprint": "LED0805", "value": None},
    ],
    "nets": [
        {"name": "VCC", "kind": "power", "endpoints": [{"ref": "R1", "pin": "1"}, {"ref": "D1", "pin": "1"}]},
        {"name": "GND", "kind": "ground", "endpoints": [{"ref": "R1", "pin": "2"}, {"ref": "D1", "pin": "2"}]},
    ],
}

BAD_IR = json.loads(json.dumps(VALID_IR))
BAD_IR["nets"] = [
    {"name": "VCC", "kind": "power", "endpoints": [{"ref": "R1", "pin": "1"}]},
    {"name": "GND", "kind": "ground", "endpoints": [{"ref": "R1", "pin": "2"}, {"ref": "D1", "pin": "2"}]},
]


def test_extract_json_tolerates_fence_and_prose():
    fence = chr(96) * 3
    text = "好的，结果如下：\n" + fence + "json\n{\"a\": 1}\n" + fence
    assert spec_agent._extract_json(text) == {"a": 1}


def test_extract_json_rejects_non_json():
    with pytest.raises(ValueError):
        spec_agent._extract_json("这里没有 JSON")


def test_wish_to_spec_ok():
    client = FakeClient([json.dumps(VALID_SPEC, ensure_ascii=False)])
    spec, errors = spec_agent.wish_to_spec("做个 555 呼吸灯", client)
    assert spec.title == "555 呼吸灯"
    assert spec.missing == ["电池容量"]
    assert errors == []


def test_wish_to_spec_retries_on_bad_payload():
    client = FakeClient([
        json.dumps({"title": "x"}),  # 缺 summary 等必填字段
        json.dumps(VALID_SPEC, ensure_ascii=False),
    ])
    spec, errors = spec_agent.wish_to_spec("做个 555 呼吸灯", client)
    assert spec.title == "555 呼吸灯"
    assert len(errors) == 1
    # 第二次请求里应带上一次的错误反馈
    assert any("不符合 schema" in m.get("content", "") for m in client.calls[1])


def test_spec_to_ir_retries_on_invalid_ir():
    client = FakeClient([json.dumps(BAD_IR), json.dumps(VALID_IR)])
    from wishboard.llm import Client

    spec, _ = spec_agent.wish_to_spec("wx", FakeClient([json.dumps(VALID_SPEC, ensure_ascii=False)]))
    ir, errors = spec_agent.spec_to_ir(spec, client)
    assert ir.stats()["components"] == 2
    assert len(errors) == 1
    assert "IR 自检不通过" in client.calls[1][-1]["content"]


def test_plan_writes_files(tmp_path):
    client = FakeClient([json.dumps(VALID_SPEC, ensure_ascii=False), json.dumps(VALID_IR)])
    report = spec_agent.plan("做个 555 呼吸灯", client=client, out_dir=tmp_path)
    assert report["model"] == "fake-model"
    assert (tmp_path / "spec.json").exists()
    assert (tmp_path / "ir.json").exists()
    saved = json.loads((tmp_path / "ir.json").read_text(encoding="utf-8"))
    assert len(saved["components"]) == 2


def test_plan_raises_when_model_keeps_failing():
    from wishboard.llm import LLMError

    client = FakeClient(["{}", "{}", "{}"])
    with pytest.raises(LLMError):
        spec_agent.plan("x", client=client)
