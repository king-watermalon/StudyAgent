"""单 Agent 循环：LLM 决定调用哪个工具，运行时负责校验、门禁、记录与兜底。

关键设计（报告里要写清楚的两点）：
1. **确认门禁在运行时，不在模型**。create_task 的 Schema 没有 confirmed 参数，
   模型无法自我授权；未确认的写入请求只会登记为 pending 动作。
2. **确认后的执行有兜底**。用户确认后若模型忘记再次调用 create_task，
   运行时按 pending 逐项执行，保证"确认即执行"的语义不被模型的健忘破坏；
   该兜底同样走工具层与轨迹日志，可审计。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .config import settings
from .llm import LLMClient, LLMError
from .prompts import build_system_prompt
from .tools import TOOL_SCHEMAS, ToolRegistry
from .trace import Tracer

# 明确的肯定表态
_AFFIRM = re.compile(r"(确认|同意|可以|没问题|就这样|执行|创建吧|好的|好|嗯|行|yes|ok)", re.I)
# 明确的否定/取消
_REJECT = re.compile(r"(拒绝|取消|不用|不要|算了|先不|别创建|不需要|no|cancel)", re.I)
# 否定词修饰“确认”，如“未确认”“先不确认”
_NEGATED = re.compile(r"(未|不|没有|别|勿)\s*(确认|同意)")


def classify_confirmation(text: str) -> str:
    """把用户回复分类为 confirm / reject / none。只用于已存在 pending 动作时。"""
    t = (text or "").strip()
    if not t:
        return "none"
    if _REJECT.search(t):
        return "reject"
    if _NEGATED.search(t):
        return "none"
    if _AFFIRM.search(t) and len(t) <= 30:
        return "confirm"
    return "none"


def _safe_args(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
        return parsed if isinstance(parsed, dict) else {"_raw": raw}
    except Exception:  # noqa: BLE001
        return {"_raw": str(raw)}


class Agent:
    def __init__(
        self,
        db_path: Path | str | None = None,
        tracer: Tracer | None = None,
        llm: Any | None = None,
        faults: dict[str, str] | None = None,
        max_steps: int = 12,
    ):
        self.tracer = tracer or Tracer()
        self.registry = ToolRegistry(db_path=db_path, tracer=self.tracer, faults=faults)
        self.llm = llm or LLMClient()
        self.max_steps = max_steps
        self.system_prompt = build_system_prompt(settings.today)
        self.messages: list[dict] = [{"role": "system", "content": self.system_prompt}]

    # ------------------------------------------------------------------
    def reset(self) -> None:
        self.messages = [{"role": "system", "content": self.system_prompt}]
        self.registry.pending.clear()
        self.registry.reset_grants()
        self.tracer.log("session_reset")

    def close(self) -> None:
        self.registry.close()

    # ------------------------------------------------------------------
    def chat(self, user_text: str) -> dict:
        text = (user_text or "").strip()
        if not text:
            raise ValueError("用户输入不能为空")

        self.tracer.user(text)
        turn_tools: list[dict] = []

        # 1) 有 pending 动作时，先由运行时代判确认意图（不交给模型）
        self._handle_gate_intent(text)

        # 2) 进入 Agent 循环
        self.messages.append({"role": "user", "content": text})
        reply = ""
        finished = False
        for step in range(1, self.max_steps + 1):
            self.tracer.llm_request(self.llm.model if hasattr(self.llm, "model") else "custom", self.messages, TOOL_SCHEMAS)
            resp = self.llm.chat(self.messages, TOOL_SCHEMAS)
            self.tracer.llm_response(
                resp.get("content", ""),
                [{"name": tc["name"], "arguments": tc["arguments"]} for tc in resp.get("tool_calls", [])],
                resp.get("usage"),
            )

            tool_calls = resp.get("tool_calls") or []
            if tool_calls:
                self.messages.append(
                    {
                        "role": "assistant",
                        "content": resp.get("content") or "",
                        "tool_calls": [
                            {
                                "id": tc["id"],
                                "type": "function",
                                "function": {"name": tc["name"], "arguments": tc["arguments"]},
                            }
                            for tc in tool_calls
                        ],
                    }
                )
                for tc in tool_calls:
                    result = self.registry.call(tc["name"], tc["arguments"])
                    turn_tools.append(
                        {
                            "tool": tc["name"],
                            "arguments": _safe_args(tc["arguments"]),
                            "status": result.get("status", "ok" if result.get("ok") else "error"),
                            "result": result,
                        }
                    )
                    self.messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": json.dumps(result, ensure_ascii=False),
                        }
                    )
                continue

            reply = (resp.get("content") or "").strip()
            self.messages.append({"role": "assistant", "content": reply})
            finished = True
            break

        if not finished:
            reply = "本轮工具调用次数已达上限，为避免反复试探已停止执行。请把问题拆成更小的请求再试。"
            self.messages.append({"role": "assistant", "content": reply})

        # 3) 确认后的兜底执行（模型忘记调用时由运行时补齐）
        if self.registry.grants > 0 and self.registry.pending:
            results = self.registry.execute_pending()
            for r in results:
                turn_tools.append(
                    {
                        "tool": "create_task",
                        "arguments": r.get("task", {}),
                        "status": r.get("status", "error"),
                        "result": r,
                    }
                )
            self.tracer.log("runtime_fallback_execute", count=len(results), results=results)
            note = json.dumps(results, ensure_ascii=False)
            self.messages.append(
                {
                    "role": "system",
                    "content": (
                        "运行时已按用户确认逐项执行写入，真实结果如下（这是事实，不得改写）："
                        f"{note}。请据此给出最终回复：成功的列出 task_id，失败的说明原因，不得声称全部成功。"
                    ),
                }
            )
            try:
                resp2 = self.llm.chat(self.messages, TOOL_SCHEMAS)
                final = (resp2.get("content") or "").strip()
                if final:
                    reply = final
                    self.messages.append({"role": "assistant", "content": reply})
            except LLMError as exc:
                self.tracer.error("fallback_summary", str(exc))
                reply += "\n\n（写入结果：" + note + "）"

        self.tracer.assistant(reply)
        return {
            "reply": reply,
            "tool_calls": turn_tools,
            "pending": list(self.registry.pending),
            "grants_left": self.registry.grants,
            "steps": step,
        }

    # ------------------------------------------------------------------
    def _handle_gate_intent(self, text: str) -> None:
        decision = classify_confirmation(text)

        if not self.registry.pending:
            # 模型采用"先文字提议、得到确认后再调用工具"的路径时，
            # 只要上一条助手回复确实在征求确认，就把这句确认视为一次性授权。
            if decision == "confirm" and self._last_reply_asked_confirmation():
                self.registry.grants = 1
                self.tracer.gate("user_confirmed_unregistered", grants=1, user_text=text)
                self.messages.append(
                    {
                        "role": "system",
                        "content": (
                            "用户已确认你上一条回复中提议的任务。运行时已授权 1 次写入，"
                            "请立即调用 create_task 执行，并核对返回的 task_id；只创建你刚才列出的那一条。"
                        ),
                    }
                )
            return

        ids = [p["id"] for p in self.registry.pending]
        if decision == "confirm":
            self.registry.grants = len(self.registry.pending)
            self.tracer.gate("user_confirmed", pending_ids=ids, grants=self.registry.grants)
            detail = "；".join(
                f"{p['args']['title']}（{p['args']['course']}，{p['args']['due_at']}，{p['args']['priority']}）"
                for p in self.registry.pending
            )
            self.messages.append(
                {
                    "role": "system",
                    "content": (
                        f"用户已明确确认创建以下任务：{detail}。运行时已授权 {len(ids)} 次写入，"
                        "请立即逐项调用 create_task（参数与上面一致），并核对返回的 task_id。"
                    ),
                }
            )
        elif decision == "reject":
            self.registry.pending.clear()
            self.tracer.gate("user_rejected", pending_ids=ids)
            self.messages.append(
                {
                    "role": "system",
                    "content": "用户拒绝/取消了刚才的创建请求。待办动作已作废，不得调用 create_task，简要确认已取消即可。",
                }
            )

    def _last_reply_asked_confirmation(self) -> bool:
        """上一条助手回复是否在就"创建任务"征求确认。防止把无关的"确认"当成写入授权。"""
        last = ""
        for msg in reversed(self.messages):
            if msg.get("role") == "assistant" and msg.get("content"):
                last = msg["content"]
                break
        if not last:
            return False
        return bool(re.search(r"(是否确认|确认创建|待确认|等你确认|要不要创建|确认后)", last)) and bool(
            re.search(r"(创建|待办|任务)", last)
        )
