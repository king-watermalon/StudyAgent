"""轻量 Web 聊天界面（Flask）：对话 + 工具轨迹 + 确认按钮 + 故障注入开关。"""

from __future__ import annotations

import threading
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from . import db
from .agent import Agent
from .config import settings, today
from .tools import TOOL_SCHEMAS
from .trace import Tracer

ROOT = Path(__file__).resolve().parent.parent

app = Flask(__name__, template_folder=str(ROOT / "templates"), static_folder=str(ROOT / "static"))
app.json.ensure_ascii = False

_lock = threading.Lock()
_state: dict = {"agent": None, "faults": {}}


def get_agent() -> Agent:
    if _state["agent"] is None:
        _state["agent"] = Agent(db_path=settings.db_path, tracer=Tracer(), faults=_state["faults"])
    return _state["agent"]


def _snapshot() -> dict:
    """界面所需的完整状态快照。两个接口共用同一结构，避免前端拿到残缺的 state。"""
    conn = db.connect(settings.db_path)
    try:
        assignments = db.fetch_assignments(conn)
        tasks = db.fetch_tasks(conn)
    finally:
        conn.close()
    return {
        "today": today().isoformat(),
        "model": settings.model,
        "has_api_key": bool(settings.api_key),
        "assignments": assignments,
        "tasks": tasks,
        "tools": [
            {"name": t["function"]["name"], "description": t["function"]["description"]}
            for t in TOOL_SCHEMAS
        ],
    }


@app.get("/")
def index():
    return render_template("index.html", model=settings.model, today=today().isoformat())


@app.get("/api/state")
def api_state():
    data = _snapshot()
    agent = _state["agent"]
    data["faults"] = _state["faults"]
    if agent:
        data["message_count"] = len(agent.messages)
        data["pending"] = agent.registry.pending
    return jsonify(data)


@app.post("/api/chat")
def api_chat():
    payload = request.get_json(silent=True) or {}
    message = (payload.get("message") or "").strip()
    if not message:
        return jsonify({"error": "消息不能为空"}), 400
    with _lock:
        agent = get_agent()
        try:
            result = agent.chat(message)
        except Exception as exc:  # noqa: BLE001
            agent.tracer.error("chat", f"{type(exc).__name__}: {exc}")
            return jsonify({"error": f"{type(exc).__name__}: {exc}", "reply": "", "tool_calls": []}), 500
        result["state"] = _snapshot()
    return jsonify(result)


@app.post("/api/reset")
def api_reset():
    with _lock:
        agent = _state.get("agent")
        if agent:
            agent.reset()
        else:
            _state["agent"] = Agent(db_path=settings.db_path, tracer=Tracer(), faults=_state["faults"])
    return jsonify({"ok": True})


@app.post("/api/faults")
def api_faults():
    payload = request.get_json(silent=True) or {}
    faults = {}
    for name in ("get_assignments", "get_tasks", "create_task"):
        kind = payload.get(name)
        if kind in ("timeout", "error"):
            faults[name] = kind
    with _lock:
        _state["faults"] = faults
        if _state["agent"]:
            _state["agent"].registry.faults = dict(faults)
    return jsonify({"faults": _state["faults"]})


@app.post("/api/db/reset")
def api_db_reset():
    from data.init_db import build

    with _lock:
        if _state["agent"]:
            _state["agent"].close()
            _state["agent"] = None
        build(settings.db_path)
    return jsonify({"ok": True})


@app.get("/api/trace")
def api_trace():
    agent = _state.get("agent")
    return jsonify({"events": agent.tracer.events if agent else []})


def main() -> None:
    app.run(host="127.0.0.1", port=5000, debug=False)


if __name__ == "__main__":
    main()
