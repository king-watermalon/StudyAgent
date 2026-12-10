"""命令行对话入口（用于调试与无界面环境演示）。

    python -m app.cli
    python -m app.cli --fault get_assignments=timeout
    python -m app.cli --once "查看我已有的全部待办"
"""

from __future__ import annotations

import argparse

from .agent import Agent
from .config import settings
from .trace import Tracer


def render_tools(tool_calls: list[dict]) -> str:
    if not tool_calls:
        return "  （无工具调用）"
    lines = []
    for tc in tool_calls:
        lines.append(f"  → {tc['tool']}({tc['arguments']}) [{tc['status']}]")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="StudyAgent 命令行")
    parser.add_argument("--once", default=None, help="只执行一次查询")
    parser.add_argument("--fault", action="append", default=[], help="故障注入，如 get_assignments=timeout")
    args = parser.parse_args()

    faults = {}
    for item in args.fault:
        if "=" in item:
            k, v = item.split("=", 1)
            faults[k.strip()] = v.strip()

    tracer = Tracer()
    agent = Agent(tracer=tracer, faults=faults)
    print(f"StudyAgent · 模型 {settings.model} · 基准日 {settings.today.isoformat()}")
    print(f"轨迹文件：{tracer.path}\n")

    if args.once:
        result = agent.chat(args.once)
        print(result["reply"])
        print("\n[工具轨迹]")
        print(render_tools(result["tool_calls"]))
        return

    while True:
        try:
            text = input("你> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见")
            break
        if text in ("/exit", "/quit"):
            break
        if not text:
            continue
        result = agent.chat(text)
        print(f"\nAgent> {result['reply']}")
        print("[工具轨迹]")
        print(render_tools(result["tool_calls"]))
        if result["pending"]:
            print(f"[待确认] {[p['args']['title'] for p in result['pending']]} —— 回复“确认创建”才会写入\n")
        else:
            print()


if __name__ == "__main__":
    main()
