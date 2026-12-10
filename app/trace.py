"""执行轨迹记录：把 LLM 请求、工具调用、工具结果、确认动作写入 JSONL。

要求（4.2 P3-F08）：记录模型工具调用、工具输入/输出、时间及错误。
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import ROOT

LOG_DIR = ROOT / "logs"


class Tracer:
    """一次会话一条轨迹。同时保留内存副本，供 Web 界面展示。"""

    def __init__(self, session_id: str | None = None, log_dir: Path | None = None):
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self.log_dir = log_dir or LOG_DIR
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.log_dir / f"trace-{self.session_id}.jsonl"
        self.events: list[dict[str, Any]] = []
        self._t0 = time.perf_counter()

    def log(self, kind: str, **payload: Any) -> dict[str, Any]:
        evt = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "elapsed_ms": int((time.perf_counter() - self._t0) * 1000),
            "session": self.session_id,
            "event": kind,
            **payload,
        }
        self.events.append(evt)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(evt, ensure_ascii=False) + "\n")
        return evt

    # 语义化快捷方法 --------------------------------------------------
    def user(self, text: str) -> None:
        self.log("user_message", content=text)

    def assistant(self, text: str) -> None:
        self.log("assistant_message", content=text)

    def llm_request(self, model: str, messages: list, tools: list) -> None:
        self.log("llm_request", model=model, message_count=len(messages), tools=[t["function"]["name"] for t in tools])

    def llm_response(self, content: str | None, tool_calls: list[dict], usage: dict | None) -> None:
        self.log("llm_response", content=content or "", tool_calls=tool_calls, usage=usage or {})

    def tool_call(self, name: str, args: dict, call_id: str = "") -> None:
        self.log("tool_call", tool=name, arguments=args, call_id=call_id)

    def tool_result(self, name: str, result: dict, duration_ms: int, error: str | None = None) -> None:
        self.log("tool_result", tool=name, result=result, duration_ms=duration_ms, error=error)

    def gate(self, decision: str, **payload: Any) -> None:
        self.log("confirmation_gate", decision=decision, **payload)

    def error(self, where: str, message: str) -> None:
        self.log("error", where=where, message=message)

    # 导出 ------------------------------------------------------------
    def tool_trajectory(self) -> list[dict[str, Any]]:
        """按顺序提取工具调用序列（工具名 + 参数 + 结果摘要）。"""
        out = []
        for evt in self.events:
            if evt["event"] == "tool_call":
                out.append({"tool": evt["tool"], "arguments": evt["arguments"]})
            elif evt["event"] == "tool_result" and out:
                out[-1]["result_status"] = evt["result"].get("status") or (
                    "ok" if evt["result"].get("ok") else "error"
                )
        return out

    def to_markdown(self) -> str:
        lines = [f"### 轨迹 {self.session_id}", "", "| 序号 | 事件 | 内容 |", "| --- | --- | --- |"]
        for i, evt in enumerate(self.events, 1):
            kind = evt["event"]
            if kind == "tool_call":
                body = f"`{evt['tool']}({json.dumps(evt['arguments'], ensure_ascii=False)})`"
            elif kind == "tool_result":
                body = f"返回 `{evt['result'].get('status', 'ok')}`，耗时 {evt['duration_ms']}ms"
            elif kind == "confirmation_gate":
                body = f"门禁判定：**{evt['decision']}**"
            else:
                body = str(evt.get("content", ""))[:120].replace("|", "\\|")
            lines.append(f"| {i} | {kind} | {body} |")
        return "\n".join(lines)
