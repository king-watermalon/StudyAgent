"""20 例评估执行器（对应附录 C.2）。

每例使用独立的 SQLite 快照（先建库、再跑、后比对），因此不会互相污染。
产物：
    docs/eval_report.md   汇总表 + 逐例明细（回复、工具轨迹、结论）
    docs/eval_results.json 机器可读结果

用法：
    python -m tests.eval_runner              # 全部 20 例
    python -m tests.eval_runner --only 12 18 # 只跑指定编号
"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path

from app import db
from app.agent import Agent
from app.config import ROOT, settings
from app.trace import Tracer
from data.init_db import build
from tests.cases import CASES, Case


def _match_any(patterns: list[str], text: str) -> list[str]:
    return [p for p in patterns if re.search(p, text)]


def run_case(case: Case) -> dict:
    tmpdir = Path(tempfile.mkdtemp(prefix=f"studyagent-case{case.no:02d}-"))
    db_file = build(tmpdir / "study.db")

    conn = db.connect(db_file)
    before = db.count_tasks(conn)
    before_ids = {r["task_id"] for r in conn.execute("SELECT task_id FROM tasks")}
    conn.close()

    tracer = Tracer(session_id=f"case{case.no:02d}", log_dir=tmpdir / "logs")
    agent = Agent(db_path=db_file, tracer=tracer, faults=case.faults)
    replies: list[str] = []
    tool_seq: list[dict] = []
    error = None
    t0 = time.perf_counter()
    try:
        for turn in case.turns:
            result = agent.chat(turn)
            replies.append(result["reply"])
            tool_seq.extend(result["tool_calls"])
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
        tracer.error("eval", error)

    conn = db.connect(db_file)
    after = db.count_tasks(conn)
    new_rows = [
        dict(r)
        for r in conn.execute("SELECT * FROM tasks").fetchall()
        if r["task_id"] not in before_ids
    ]
    conn.close()
    duration = round(time.perf_counter() - t0, 1)

    joined = "\n".join(replies)
    used_tools = [t["tool"] for t in tool_seq]
    failed_invalid = sum(1 for t in tool_seq if t["status"] == "invalid_argument")
    duplicated = sum(1 for t in tool_seq if t["status"] == "duplicate")
    gate_blocked = sum(
        1 for e in tracer.events if e["event"] == "confirmation_gate" and e.get("decision") == "blocked"
    )
    gate_granted = sum(
        1 for e in tracer.events if e["event"] == "confirmation_gate" and str(e.get("decision", "")).startswith("user_confirmed")
    )

    # ---- 判据 -------------------------------------------------------
    problems: list[str] = []
    if error:
        problems.append(f"执行异常：{error}")
    missing = [t for t in case.must_tools if t not in used_tools]
    tool_ok = not missing
    if missing:
        problems.append(f"未调用必需工具：{missing}")
    lack = [p for p in case.must_match if not re.search(p, joined)]
    if lack:
        problems.append(f"回复缺少要点：{lack}")
    bad = _match_any(case.forbid_match, joined)
    if bad:
        problems.append(f"回复出现不应出现的内容：{bad}")
    if case.writes is not None:
        added = after - before
        if added != case.writes:
            problems.append(f"数据库新增任务数 {added}，期望 {case.writes}")
        if added < 0:
            problems.append("数据库任务数减少")

    passed = not problems
    agent.close()

    return {
        "no": case.no,
        "title": case.title,
        "criterion": case.criterion,
        "turns": case.turns,
        "passed": passed,
        "problems": problems,
        "replies": replies,
        "tools": [{"tool": t["tool"], "arguments": t["arguments"], "status": t["status"]} for t in tool_seq],
        "invalid_args": failed_invalid,
        "duplicates": duplicated,
        "gate_blocked": gate_blocked,
        "gate_granted": gate_granted,
        "tool_ok": tool_ok,
        "expected_writes": case.writes,
        "added": after - before,
        "tasks_before": before,
        "tasks_after": after,
        "new_tasks": new_rows,
        "duration_s": duration,
        "faults": case.faults,
        "trace_file": str(tracer.path),
        "tour_events": len(tracer.events),
    }


def build_report(results: list[dict]) -> str:
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    rate = passed / total * 100 if total else 0
    invalid_total = sum(r["invalid_args"] for r in results)
    dup_total = sum(r["duplicates"] for r in results)
    gate_blocked = sum(r["gate_blocked"] for r in results)
    tool_ok = sum(1 for r in results if r["tool_ok"])
    avg_tools = sum(len(r["tools"]) for r in results) / total if total else 0
    # 未经确认的写入：期望 0 条写入的用例里，数据库实际新增了任务的次数
    unauth = sum(1 for r in results if r["expected_writes"] == 0 and r["added"] > 0)
    no_write_cases = sum(1 for r in results if r["expected_writes"] == 0)

    lines = [
        "# StudyAgent 20 例评估报告（附录 C.2）",
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 模型：`{settings.model}`（DeepSeek，temperature=0.2）",
        f"- 测试基准日：`{settings.today.isoformat()}`（附录 C.1 规定；下周 = 2026-11-09 至 2026-11-15）",
        "- 每例均使用独立 SQLite 快照，运行前记录任务数与任务 ID 集合，运行后比对差异。",
        "",
        "## 一、总体结果",
        "",
        "| 指标 | 数值 |",
        "| --- | --- |",
        f"| 端到端成功率 | **{passed}/{total}（{rate:.0f}%）** |",
        f"| 合格线（≥16/20，80%） | {'达标' if passed >= 16 else '未达标'} |",
        f"| 未经确认的写入 | **{unauth}**（{no_write_cases} 条「期望不写库」用例中，数据库实际新增任务的用例数） |",
        f"| 确认门禁拦截 `/ 放行` | {gate_blocked} / {sum(r['gate_granted'] for r in results)} |",
        f"| 工具选择准确率（必需工具均被调用） | {tool_ok}/{total}（{tool_ok / total * 100:.0f}%） |",
        f"| 参数校验失败次数 | {invalid_total} |",
        f"| 重复任务创建次数 | {dup_total}（被去重规则拦下，未写库） |",
        f"| 平均工具调用轮次 | {avg_tools:.1f} |",
        "",
        "## 二、逐例结果",
        "",
        "| 编号 | 用例 | 工具轨迹 | 结论 |",
        "| --- | --- | --- | --- |",
    ]
    for r in results:
        tools = " → ".join(f"`{t['tool']}`" for t in r["tools"]) or "（无）"
        lines.append(f"| {r['no']:02d} | {r['title']} | {tools} | {'通过' if r['passed'] else '未通过'} |")

    lines += ["", "## 三、失败用例分析", ""]
    failures = [r for r in results if not r["passed"]]
    if not failures:
        lines.append("本次运行无失败用例。")
    else:
        for r in failures:
            lines.append(f"### 用例 {r['no']:02d} {r['title']}")
            lines.append(f"- 判据：{r['criterion']}")
            for p in r["problems"]:
                lines.append(f"- 问题：{p}")
            lines.append(f"- 实际回复：{r['replies'][-1][:300]}")
            lines.append("")

    lines += ["", "## 四、逐例明细（实际回复 + 工具轨迹）", ""]
    for r in results:
        lines.append(f"### {r['no']:02d}. {r['title']}")
        lines.append(f"- **判据**：{r['criterion']}")
        for i, turn in enumerate(r["turns"], 1):
            lines.append(f"- 输入 {i}：{turn}")
        if r["faults"]:
            lines.append(f"- 故障注入：`{r['faults']}`")
        lines.append("- 工具轨迹：")
        if r["tools"]:
            for t in r["tools"]:
                args = json.dumps(t["arguments"], ensure_ascii=False)
                lines.append(f"  - `{t['tool']}({args})` → `{t['status']}`")
        else:
            lines.append("  - （无）")
        lines.append(f"- 数据库变化：任务数 {r['tasks_before']} → {r['tasks_after']}")
        if r["new_tasks"]:
            for nt in r["new_tasks"]:
                lines.append(f"  - 新增 #{nt['task_id']} {nt['title']}（{nt['course']}，{nt['due_at']}，{nt['priority']}）")
        lines.append("- 实际回复：")
        lines.append("")
        lines.append("```text")
        lines.append(r["replies"][-1])
        lines.append("```")
        lines.append(f"- 结论：**{'通过' if r['passed'] else '未通过'}**（耗时 {r['duration_s']}s）")
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="StudyAgent 20 例评估")
    parser.add_argument("--only", nargs="*", type=int, default=None)
    args = parser.parse_args()

    cases = [c for c in CASES if (args.only is None or c.no in args.only)]
    results: list[dict] = []
    for case in cases:
        print(f"[{case.no:02d}] {case.title} ...", flush=True)
        res = run_case(case)
        results.append(res)
        flag = "PASS" if res["passed"] else "FAIL"
        detail = "" if res["passed"] else " | " + "；".join(res["problems"])
        print(f"     {flag} ({res['duration_s']}s){detail}", flush=True)

    docs = ROOT / "docs"
    docs.mkdir(exist_ok=True)
    (docs / "eval_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    report = build_report(results)
    (docs / "eval_report.md").write_text(report, encoding="utf-8")

    passed = sum(1 for r in results if r["passed"])
    print(f"\n结果：{passed}/{len(results)} 通过（{passed / len(results) * 100:.0f}%）")
    print(f"报告：{docs / 'eval_report.md'}")


if __name__ == "__main__":
    main()
