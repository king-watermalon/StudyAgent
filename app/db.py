"""SQLite 数据访问层：schema、连接、查询与写入。

两张表：
- assignments  课程作业（教师预置的"教学管理系统"数据，Agent 只读）
- tasks        用户待办任务（沿用实验一 StudyTask 的字段设计，Agent 可写）
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS assignments (
    assignment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    course        TEXT NOT NULL,
    title         TEXT NOT NULL,
    due_at        TEXT NOT NULL,              -- YYYY-MM-DD
    status        TEXT NOT NULL DEFAULT '未提交',  -- 未提交 / 已提交
    description   TEXT DEFAULT '',
    teacher       TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    course      TEXT NOT NULL,
    description TEXT DEFAULT '',
    due_at      TEXT NOT NULL,                -- YYYY-MM-DD
    priority    TEXT NOT NULL DEFAULT '中',    -- 高 / 中 / 低
    status      TEXT NOT NULL DEFAULT '待完成', -- 待完成 / 进行中 / 已完成
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    origin      TEXT NOT NULL DEFAULT 'manual' -- manual / agent
);

CREATE INDEX IF NOT EXISTS idx_assignments_due ON assignments(due_at);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
"""

ASSIGNMENT_FIELDS = ("assignment_id", "course", "title", "due_at", "status", "description", "teacher")
TASK_FIELDS = (
    "task_id", "title", "course", "description", "due_at",
    "priority", "status", "created_at", "updated_at", "origin",
)


def connect(db_path: Path | str, create: bool = False, check_same_thread: bool = True) -> sqlite3.Connection:
    """建立连接。

    check_same_thread：Web 端一个会话的 ToolRegistry 会长期持有一个连接，
    而 Flask 的每个请求都在新线程里执行，因此必须传 False 才能跨请求复用。
    跨线程复用要求调用方自行串行化（app/web.py 用全局 _lock 包住 agent.chat）。
    """
    db_path = Path(db_path)
    if create:
        db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def fetch_assignments(
    conn: sqlite3.Connection,
    course: str | None = None,
    due_before: str | None = None,
    due_after: str | None = None,
    status: str | None = None,
) -> list[dict]:
    sql = "SELECT * FROM assignments WHERE 1=1"
    params: list = []
    if course:
        sql += " AND course LIKE ?"
        params.append(f"%{course}%")
    if due_before:
        sql += " AND due_at <= ?"
        params.append(due_before)
    if due_after:
        sql += " AND due_at >= ?"
        params.append(due_after)
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY due_at ASC, assignment_id ASC"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def fetch_tasks(
    conn: sqlite3.Connection,
    status: str | None = None,
    course: str | None = None,
    priority: str | None = None,
) -> list[dict]:
    sql = "SELECT * FROM tasks WHERE 1=1"
    params: list = []
    if status:
        sql += " AND status = ?"
        params.append(status)
    if course:
        sql += " AND course LIKE ?"
        params.append(f"%{course}%")
    if priority:
        sql += " AND priority = ?"
        params.append(priority)
    sql += " ORDER BY due_at ASC, task_id ASC"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def find_duplicate_task(
    conn: sqlite3.Connection, title: str, course: str, due_at: str
) -> dict | None:
    """同标题 + 同课程 + 同截止日，且未完成/进行中 → 视为重复。"""
    row = conn.execute(
        "SELECT * FROM tasks WHERE title = ? AND course = ? AND due_at = ?"
        " AND status != '已完成' LIMIT 1",
        (title.strip(), course.strip(), due_at),
    ).fetchone()
    return dict(row) if row else None


def insert_task(
    conn: sqlite3.Connection,
    title: str,
    course: str,
    due_at: str,
    priority: str,
    description: str = "",
    created_at: str = "",
) -> int:
    cur = conn.execute(
        "INSERT INTO tasks (title, course, description, due_at, priority, status,"
        " created_at, updated_at, origin) VALUES (?, ?, ?, ?, ?, '待完成', ?, ?, 'agent')",
        (title, course, description, due_at, priority, created_at, created_at),
    )
    conn.commit()
    return int(cur.lastrowid)


def get_task(conn: sqlite3.Connection, task_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    return dict(row) if row else None


def count_tasks(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])


def dump_state(conn: sqlite3.Connection) -> str:
    """用于评估脚本的数据库快照。"""
    rows = conn.execute("SELECT task_id, title, course, due_at, priority, status FROM tasks")
    return "\n".join(
        f"#{r['task_id']}|{r['course']}|{r['title']}|{r['due_at']}|{r['priority']}|{r['status']}"
        for r in rows
    )
