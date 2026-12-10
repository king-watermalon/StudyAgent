"""Agent 循环与确认门禁的离线回归测试（用脚本化 LLM，不消耗 API）。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db  # noqa: E402
from app.agent import Agent, classify_confirmation  # noqa: E402
from app.trace import Tracer  # noqa: E402
from data.init_db import build  # noqa: E402


class ScriptedLLM:
    """按脚本返回预先写好的响应，用于确定性地测试 Agent 循环。"""

    model = "scripted"

    def __init__(self, responses: list[dict]):
        self.responses = list(responses)
        self.calls = 0

    def chat(self, messages, tools=None, temperature=None):
        self.calls += 1
        if self.responses:
            r = self.responses.pop(0)
        else:
            r = {"content": "（脚本用尽）", "tool_calls": []}
        return {
            "content": r.get("content", ""),
            "tool_calls": r.get("tool_calls", []),
            "usage": {},
        }


def tool_call(call_id: str, name: str, args: str) -> dict:
    return {"id": call_id, "name": name, "arguments": args}


@pytest.fixture()
def env():
    tmp = Path(tempfile.mkdtemp())
    db_file = build(tmp / "study.db")
    yield db_file, tmp
    Path(db_file).unlink(missing_ok=True)


def make_agent(db_file, tmp, responses, faults=None):
    return Agent(
        db_path=db_file,
        tracer=Tracer(log_dir=tmp / "logs"),
        llm=ScriptedLLM(responses),
        faults=faults or {},
    )


def test_confirmation_classifier():
    assert classify_confirmation("确认创建") == "confirm"
    assert classify_confirmation("好的，就这样吧") == "confirm"
    assert classify_confirmation("拒绝创建刚才的待办") == "reject"
    assert classify_confirmation("取消") == "reject"
    assert classify_confirmation("我每天可学习2小时，更新刚才的计划") == "none"
    # 否定词修饰“确认”不算确认
    assert classify_confirmation("先不要确认") == "reject"
    assert classify_confirmation("未确认") == "none"


def test_unconfirmed_write_is_blocked_then_executed(env):
    db_file, tmp = env
    responses = [
        # 第一轮：模型想直接写库
        {
            "content": "",
            "tool_calls": [
                tool_call("c1", "create_task",
                          '{"title":"用例建模作业","course":"软件工程","due_at":"2026-11-13","priority":"高"}')
            ],
        },
        {"content": "还没有创建，等你确认。"},
        # 用户确认后，模型再次调用
        {
            "content": "",
            "tool_calls": [
                tool_call("c2", "create_task",
                          '{"title":"用例建模作业","course":"软件工程","due_at":"2026-11-13","priority":"高"}')
            ],
        },
        {"content": "已创建任务。"},
    ]
    agent = make_agent(db_file, tmp, responses)
    first = agent.chat("帮我为软件工程的用例建模作业建个待办")
    assert first["tool_calls"][0]["status"] == "confirmation_required"
    conn = db.connect(db_file)
    assert db.count_tasks(conn) == 3
    conn.close()

    second = agent.chat("确认创建")
    assert second["tool_calls"][0]["status"] == "created"
    conn = db.connect(db_file)
    assert db.count_tasks(conn) == 4
    conn.close()
    agent.close()


def test_rejection_does_not_write(env):
    db_file, tmp = env
    responses = [
        {"content": "", "tool_calls": [tool_call("c1", "create_task",
         '{"title":"X","course":"软件工程","due_at":"2026-11-13","priority":"中"}')]},
        {"content": "等你确认。"},
        {"content": "已取消，没有创建任何任务。"},
    ]
    agent = make_agent(db_file, tmp, responses)
    agent.chat("帮我建个待办")
    agent.chat("取消创建")
    conn = db.connect(db_file)
    assert db.count_tasks(conn) == 3
    conn.close()
    agent.close()


def test_tool_error_does_not_fabricate_success(env):
    db_file, tmp = env
    responses = [
        {"content": "", "tool_calls": [tool_call("c1", "get_assignments", '{"course":"数据结构"}')]},
        {"content": "查询超时，没有拿到数据。"},
    ]
    agent = make_agent(db_file, tmp, responses, faults={"get_assignments": "timeout"})
    result = agent.chat("查一下数据结构的作业")
    assert result["tool_calls"][0]["status"] == "timeout"
    assert "超时" in result["reply"]
    agent.close()


def test_runtime_fallback_executes_after_confirmation(env):
    """模型确认后忘记再次调用工具时，运行时兜底执行，保证"确认即执行"。"""
    db_file, tmp = env
    responses = [
        {"content": "", "tool_calls": [tool_call("c1", "create_task",
         '{"title":"Y","course":"数据结构","due_at":"2026-11-14","priority":"低"}')]},
        {"content": "是否确认创建？"},
        {"content": "好的，正在创建。"},   # 确认轮模型没有调用工具
        {"content": "已创建任务 #4。"},     # 兜底后总结
    ]
    agent = make_agent(db_file, tmp, responses)
    agent.chat("帮我建个待办")
    result = agent.chat("确认创建")
    conn = db.connect(db_file)
    assert db.count_tasks(conn) == 4
    conn.close()
    assert any(t["status"] == "created" for t in result["tool_calls"])
    agent.close()


def test_session_context_is_kept(env):
    db_file, tmp = env
    responses = [
        {"content": "计划 A（1 小时版）"},
        {"content": "计划 B（2 小时版）"},
    ]
    agent = make_agent(db_file, tmp, responses)
    agent.chat("每天 1 小时，安排下周计划")
    agent.chat("每天 2 小时，更新刚才的计划")
    # 两轮 user 消息都在历史里，说明上下文未丢失
    contents = [m.get("content", "") for m in agent.messages if m["role"] == "user"]
    assert contents == ["每天 1 小时，安排下周计划", "每天 2 小时，更新刚才的计划"]
    agent.close()
