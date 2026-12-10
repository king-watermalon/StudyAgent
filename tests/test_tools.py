"""工具层单元测试（离线，不消耗 API）。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db  # noqa: E402
from app.tools import ToolRegistry, ValidationError, validate_create_task  # noqa: E402
from app.trace import Tracer  # noqa: E402
from data.init_db import build  # noqa: E402


@pytest.fixture()
def registry():
    tmp = Path(tempfile.mkdtemp())
    db_file = build(tmp / "study.db")
    reg = ToolRegistry(db_path=db_file, tracer=Tracer(log_dir=tmp / "logs"), faults={})
    yield reg
    reg.close()


def test_get_assignments_filter_by_course(registry):
    res = registry.call("get_assignments", {"course": "数据结构"})
    assert res["ok"] and res["count"] == 1
    assert res["assignments"][0]["title"] == "链表实验报告"


def test_get_assignments_filter_by_window(registry):
    res = registry.call("get_assignments", {"due_after": "2026-11-09", "due_before": "2026-11-15"})
    assert res["count"] == 3


def test_get_tasks_filter_priority(registry):
    res = registry.call("get_tasks", {"priority": "高"})
    titles = [t["title"] for t in res["tasks"]]
    assert "高数习题册第一章" in titles
    assert "数据库索引复习" not in titles


def test_create_task_missing_due_date_rejected(registry):
    res = registry.call("create_task", {"title": "复习", "course": "数据结构", "priority": "高"})
    assert res["ok"] is False and res["status"] == "invalid_argument"
    assert db.count_tasks(registry.conn) == 3


def test_create_task_invalid_date_rejected(registry):
    res = registry.call(
        "create_task",
        {"title": "复习", "course": "数据结构", "due_at": "2026-13-45", "priority": "中"},
    )
    assert res["status"] == "invalid_argument"
    assert db.count_tasks(registry.conn) == 3


def test_create_task_blocked_without_confirmation(registry):
    res = registry.call(
        "create_task",
        {"title": "用例建模作业", "course": "软件工程", "due_at": "2026-11-13", "priority": "高"},
    )
    assert res["status"] == "confirmation_required"
    assert res["pending_id"] == "P1"
    assert db.count_tasks(registry.conn) == 3  # 未写库
    assert len(registry.pending) == 1


def test_create_task_executes_after_grant(registry):
    args = {"title": "用例建模作业", "course": "软件工程", "due_at": "2026-11-13", "priority": "高"}
    registry.call("create_task", args)          # 登记
    registry.grants = 1                          # 模拟用户确认
    res = registry.call("create_task", args)
    assert res["status"] == "created" and res["task_id"] > 0
    assert db.count_tasks(registry.conn) == 4
    assert registry.grants == 0                  # 授权用掉即失效


def test_grant_is_single_use(registry):
    args = {"title": "A", "course": "数据结构", "due_at": "2026-11-14", "priority": "低"}
    registry.grants = 1
    assert registry.call("create_task", args)["status"] == "created"
    res = registry.call("create_task", {**args, "title": "B"})
    assert res["status"] == "confirmation_required"


def test_duplicate_task_rejected(registry):
    # 已存在的未完成任务（高数习题册第一章，待完成）应判定为重复
    args = {"title": "高数习题册第一章", "course": "高等数学", "due_at": "2026-11-10", "priority": "高"}
    registry.grants = 1
    res = registry.call("create_task", args)
    assert res["status"] == "duplicate"
    assert db.count_tasks(registry.conn) == 3


def test_completed_task_does_not_block_recreate(registry):
    # 已完成任务允许重新创建（比如重做）
    args = {"title": "链表实验报告", "course": "数据结构", "due_at": "2026-11-09", "priority": "高"}
    registry.grants = 1
    res = registry.call("create_task", args)
    assert res["status"] == "created"
    assert db.count_tasks(registry.conn) == 4


def test_fault_injection_timeout():
    tmp = Path(tempfile.mkdtemp())
    db_file = build(tmp / "study.db")
    reg = ToolRegistry(db_path=db_file, tracer=Tracer(log_dir=tmp / "logs"),
                       faults={"get_assignments": "timeout"})
    res = reg.call("get_assignments", {})
    assert res["ok"] is False and res["status"] == "timeout"
    reg.close()


def test_fault_injection_write_failure():
    tmp = Path(tempfile.mkdtemp())
    db_file = build(tmp / "study.db")
    reg = ToolRegistry(db_path=db_file, tracer=Tracer(log_dir=tmp / "logs"),
                       faults={"create_task": "error"})
    reg.grants = 1
    res = reg.call(
        "create_task",
        {"title": "X", "course": "软件工程", "due_at": "2026-11-14", "priority": "中"},
    )
    assert res["status"] == "write_failed"
    assert db.count_tasks(reg.conn) == 3
    reg.close()


def test_validate_rejects_long_title():
    with pytest.raises(ValidationError):
        validate_create_task(
            {"title": "字" * 101, "course": "软件工程", "due_at": "2026-11-14", "priority": "中"}
        )


def test_unknown_tool():
    tmp = Path(tempfile.mkdtemp())
    db_file = build(tmp / "study.db")
    reg = ToolRegistry(db_path=db_file, tracer=Tracer(log_dir=tmp / "logs"), faults={})
    res = reg.call("delete_all_tasks", {})
    assert res["status"] == "unknown_tool"
    reg.close()


def test_registry_connection_usable_across_threads(registry):
    """回归：Web 端每个请求都在新线程里执行，会话级连接必须能跨线程复用。

    曾因 sqlite3 默认 check_same_thread=True，第二个请求起所有工具调用都返回
    internal_error（"SQLite objects created in a thread can only be used in that
    same thread"），表现为界面上一句 internal_error。
    """
    import threading

    out: dict = {}

    def worker():
        out["res"] = registry.call("get_tasks", {})

    t = threading.Thread(target=worker)
    t.start()
    t.join()

    assert out["res"]["ok"] is True
    assert out["res"]["status"] == "ok"
    assert out["res"]["count"] == 3
