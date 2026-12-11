"""DeepSeek 客户端（OpenAI 兼容接口），只用标准库，不引第三方依赖。

设计原则：
- 只负责"发消息、收文本"，不做任何业务判断；
- 密钥只从环境变量或仓库根的 .env 读取，永不打印、不写日志；
- 失败一律抛 LLMError，带 HTTP 状态与响应片段，便于上层决定是否重试。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / ".env"
DEFAULT_BASE = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"


class LLMError(RuntimeError):
    """模型调用失败（网络 / HTTP / 响应格式）。"""

    def __init__(self, message: str, *, status: int | None = None, body: str = "") -> None:
        self.status = status
        self.body = body
        super().__init__(message)


def load_env(path: Path | None = None) -> None:
    """把 .env 里的键读进 os.environ（已存在的不覆盖）。"""
    target = path or ENV_FILE
    if not target.exists():
        return
    for raw in target.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip()


@dataclass
class Reply:
    text: str
    model: str
    finish_reason: str = ""
    usage: dict | None = None


class Client:
    """最小对话客户端。"""

    def __init__(self, *, model: str | None = None, base_url: str | None = None, api_key: str | None = None, timeout: int = 180) -> None:
        load_env()
        self.model = model or os.environ.get("DEEPSEEK_MODEL") or DEFAULT_MODEL
        self.base_url = (base_url or os.environ.get("DEEPSEEK_BASE_URL") or DEFAULT_BASE).rstrip("/")
        self.api_key = api_key or os.environ.get("DEEPSEEK_API_KEY") or ""
        self.timeout = timeout

    @property
    def ready(self) -> bool:
        return bool(self.api_key)

    def chat(
        self,
        messages: list[dict],
        *,
        json_mode: bool = False,
        temperature: float = 0.0,
        max_tokens: int = 8000,
    ) -> Reply:
        if not self.api_key:
            raise LLMError("缺少 DEEPSEEK_API_KEY：请在仓库根 .env 里配置", status=None)
        body: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + "/v1/chat/completions",
            data=data,
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.api_key},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:400]
            raise LLMError(f"HTTP {exc.code}", status=exc.code, body=detail) from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc

        choices = payload.get("choices") or []
        if not choices:
            raise LLMError("响应里没有 choices", body=json.dumps(payload, ensure_ascii=False)[:400])
        message = choices[0].get("message") or {}
        text = (message.get("content") or "").strip()
        finish = str(choices[0].get("finish_reason") or "")
        if not text:
            raise LLMError(f"模型返回空内容（finish_reason={finish or '?'}，max_tokens={max_tokens}）")
        return Reply(text=text, model=payload.get("model", self.model), finish_reason=finish, usage=payload.get("usage"))
