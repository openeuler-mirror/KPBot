#!/usr/bin/env python3
"""Tier-A checks for the optimize mode's manual-consult gate.

Covers:
  - optimize.md 5.6.1: trigger conditions, two options, no recommended default,
    one retry budget, outcome mapping, and the section order (5.6 -> 5.6.1 -> 5.7).
  - SKILL.md / verification-gates.md / workspace-layout.md carry the same contract.
  - assets/templates/function-record.json exposes manual_methods and manual_gate.
  - scripts/list_manual_methods.py: H1 counting, fence exclusion, empty files,
    manual/user recursion, no-H1 fallback, relative paths, bad root error.
  - scripts/render_report.py: renders the manual section only when asked.

Stdlib only. Writes results/result.json; exits non-zero on any failure.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]
RESULTS = Path(__file__).resolve().parent / "results" / "result.json"
PY = sys.executable

failures = []
checks = 0


def check(condition, message):
    global checks
    checks += 1
    if not condition:
        failures.append(message)


def run(args, cwd=None):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True)


def section(text, title):
    marker = "## " + title
    start = text.find(marker)
    if start < 0:
        return ""
    nxt = text.find("\n## ", start + len(marker))
    return text[start:] if nxt < 0 else text[start:nxt]


def main():
    skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    optimize = (SKILL_DIR / "references/modes/optimize.md").read_text(encoding="utf-8")
    gates = (SKILL_DIR / "references/modes/optimize/verification-gates.md").read_text(
        encoding="utf-8")
    layout = (SKILL_DIR / "references/modes/optimize/workspace-layout.md").read_text(
        encoding="utf-8")

    # ---------------------------------------------------------------- optimize.md
    gate_title = "**5.6.1 manual 匹配但自测无提升：先问用户**"
    check(gate_title in optimize, "optimize.md 缺少 5.6.1 manual 咨询门")
    perf = optimize.find("**5.6 性能门控**")
    gate = optimize.find(gate_title)
    writeback = optimize.find("**5.7 写回与小节**")
    check(perf >= 0 and gate > perf and writeback > gate,
          "5.6.1 必须位于性能门控之后、5.7 写回之前")

    gate_sec = optimize[gate:writeback] if 0 <= gate < writeback else ""
    for phrase, why in [
        ("ask_user_question", "必须用提问工具咨询用户"),
        ("按 manual 经验继续优化", "缺少“按 manual 继续”选项"),
        ("跳过该函数", "缺少“跳过该函数”选项"),
        ("不要把“跳过”或“继续”标成推荐", "选项不得标成推荐/默认"),
        ("matched_count", "记录匹配条数"),
        ("不计入“2 种手法”预算", "manual 重做不计入两种手法预算"),
        ("user_skipped", "跳过后的 outcome 语义"),
        ("still_not_faster", "重做后仍无提升的 outcome 语义"),
        ("correctness_failed", "重做后正确性失败的 outcome 语义"),
        ("不消耗", "重做轮测量失败不消耗重做预算"),
        ("blocked", "测量失败无法修复时按 blocked 收口"),
        ("不得把测量失败写成", "测量失败不得被记成 still_not_faster"),
    ]:
        check(phrase in gate_sec, "5.6.1 缺少: %s（%s）" % (phrase, why))

    check("reference.manual_methods" in optimize, "optimize.md 未引用 manual_methods")
    check("list_manual_methods.py" in optimize, "optimize.md 未要求枚举 manual 条目")
    check("同一个函数在同一次调用里只问一次" in optimize, "缺少“每函数只问一次”约束")
    check("不要因为漏记而绕过咨询门" in gate_sec,
          "缺少“manual_methods 漏记要先补记”的防绕过约束")
    check("manual_gate" in optimize, "输出契约缺少 manual_gate")

    # ---------------------------------------------------------------- 其他文档
    check("manual 无提升先问用户" in skill, "SKILL.md 缺少 manual 咨询规则")
    check("manual 匹配但无提升：先问用户" in gates,
          "verification-gates.md 缺少 manual 分支")
    check("user_skipped" in gates, "verification-gates.md 缺少 user_skipped")
    check("blocked" in gates,
          "verification-gates.md 缺少测量失败的 blocked 收口")
    check("不消耗" in gates,
          "verification-gates.md 未写明重做轮测量失败不消耗重做预算")
    check("不能直接回滚" in gates, "verification-gates.md 未禁止直接回滚")
    check("manual_gate" in layout and "manual_methods" in layout,
          "workspace-layout.md 缺少 manual 字段")

    # 5.6.1 的 outcome 枚举必须在 optimize.md 输出节与 workspace-layout.md 间逐值一致
    def outcome_enum(text):
        m = re.search(r"`outcome`\s*取([^；]*)", text)
        return set(re.findall(r"`([a-z_]+)`", m.group(1))) if m else set()

    doc_enum, layout_enum = outcome_enum(optimize), outcome_enum(layout)
    check(doc_enum and doc_enum == layout_enum,
          "optimize.md 输出节 outcome 枚举与 workspace-layout.md 不一致: %r vs %r"
          % (sorted(doc_enum), sorted(layout_enum)))
    check("blocked" in doc_enum,
          "optimize.md 输出节 outcome 枚举缺少 blocked")

    # ---------------------------------------------------------------- record 模板
    record = json.loads((SKILL_DIR / "assets/templates/function-record.json")
                        .read_text(encoding="utf-8"))
    check(isinstance(record.get("reference", {}).get("manual_methods"), list),
          "function-record.json 缺少 reference.manual_methods")
    gate_tpl = record.get("manual_gate") or {}
    check(gate_tpl.get("asked") is True, "function-record.json 缺少 manual_gate.asked")
    check(gate_tpl.get("decision") in ("retry", "skip"),
          "manual_gate.decision 取值必须是 retry/skip")
    check(gate_tpl.get("outcome") in ("verified", "still_not_faster",
                                      "correctness_failed", "user_skipped",
                                      "blocked"),
          "manual_gate.outcome 取值不在约定 enum 内")

    # ------------------------------------------------- list_manual_methods（合成）
    with tempfile.TemporaryDirectory(prefix="manual-list-") as tmp:
        root = Path(tmp) / "skill"
        (root / "summary" / "manual" / "sub").mkdir(parents=True)
        (root / "summary" / "user").mkdir(parents=True)
        (root / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
        (root / "summary" / "manual" / "a.md").write_text(
            "# 方法一\n\n```c\n# 这不是一级标题方法\n```\n\n# 方法二\n",
            encoding="utf-8")
        (root / "summary" / "manual" / "empty.md").write_text("", encoding="utf-8")
        (root / "summary" / "manual" / "sub" / "b.md").write_text(
            "# 方法三\n", encoding="utf-8")
        (root / "summary" / "user" / "c.md").write_text(
            "用户手写：没有一级标题\n", encoding="utf-8")

        proc = run([PY, str(SKILL_DIR / "scripts/list_manual_methods.py"),
                    "--skill-root", str(root)])
        check(proc.returncode == 0, "list_manual_methods 合成样例失败: %s" % proc.stderr)
        try:
            data = json.loads(proc.stdout)
        except ValueError:
            data = {}
            failures.append("list_manual_methods 输出不是 JSON")
        titles = [m.get("title") for m in data.get("methods", [])]
        check(data.get("count") == 4,
              "manual 条数应为 4（2+0+1+1），实际 %r" % data.get("count"))
        check("方法一" in titles and "方法二" in titles and "方法三" in titles,
              "manual 标题提取不完整: %r" % titles)
        check("这不是一级标题方法" not in titles, "代码围栏里的 # 被当成方法")
        check(any(t.startswith("用户手写") for t in titles), "无一级标题的文件未回退成一条")
        check(all(str(m.get("path", "")).startswith("summary/")
                  and not str(m.get("path", "")).startswith("/")
                  for m in data.get("methods", [])),
              "manual 路径必须是技能根相对路径")
        check(len(data.get("files", [])) == 3, "空文件不应计入 files")
        check(data.get("success") is True, "list_manual_methods success 应为 true")

        bad = run([PY, str(SKILL_DIR / "scripts/list_manual_methods.py"),
                   "--skill-root", str(Path(tmp) / "not-a-skill")])
        check(bad.returncode == 1, "非技能目录应返回 1")
        try:
            bad_json = json.loads(bad.stdout)
        except ValueError:
            bad_json = {}
        check(bad_json.get("success") is False, "非技能目录应输出 success=false")

    # 真实方法库：条数与 methods 长度一致，至少 1 条
    real = run([PY, str(SKILL_DIR / "scripts/list_manual_methods.py"),
                "--skill-root", str(SKILL_DIR)])
    try:
        real_data = json.loads(real.stdout)
    except ValueError:
        real_data = {}
    check(real.returncode == 0 and real_data.get("success") is True,
          "真实 manual 方法库枚举失败")
    check(real_data.get("count") == len(real_data.get("methods", [])),
          "count 与 methods 长度不一致")
    check(real_data.get("count", 0) >= 1, "真实 manual 方法库应至少有一条经验")

    # ------------------------------------------------------- render_report 报告段
    with tempfile.TemporaryDirectory(prefix="manual-report-") as tmp:
        ws = Path(tmp) / "ws"
        (ws / "process" / "fn_gate").mkdir(parents=True)
        (ws / "process" / "fn_plain").mkdir(parents=True)
        (ws / "other").mkdir()

        (ws / "process" / "fn_gate" / "record.json").write_text(json.dumps({
            "schema": 1,
            "function": "fn_gate",
            "status": "rejected",
            "reference": {
                "summary_files_read": ["summary/manual/NEON_NEON/summary.md"],
                "matched_methods": ["vextq 替换 vcombine"],
                "manual_methods": [{
                    "title": "通道的前后换位可用vextq_s16替换vcombine_s16",
                    "path": "summary/manual/NEON_NEON/summary.md",
                    "used": True,
                }],
            },
            "analysis": {"chosen_technique": "vextq_s16 替换 vcombine_s16"},
            "correctness": {"verdict": "pass"},
            "performance": {"speedup": 1.003, "verdict": "not_faster"},
            "manual_gate": {
                "asked": True,
                "matched_count": 1,
                "speedup_before": 1.003,
                "decision": "skip",
                "outcome": "user_skipped",
                "reason": "用户认为不值得继续",
            },
            "reject_reason": "manual 经验自测无提升，用户选择跳过（1 条）",
        }, ensure_ascii=False), encoding="utf-8")
        (ws / "process" / "fn_plain" / "record.json").write_text(json.dumps({
            "schema": 1,
            "function": "fn_plain",
            "status": "verified",
            "correctness": {"verdict": "pass"},
            "performance": {"speedup": 1.5, "verdict": "faster"},
        }, ensure_ascii=False), encoding="utf-8")
        (ws / "process" / "fn_retry").mkdir(parents=True)
        (ws / "process" / "fn_retry" / "record.json").write_text(json.dumps({
            "schema": 1,
            "function": "fn_retry",
            "status": "correct_only",
            "reference": {
                "summary_files_read": ["summary/manual/NEON_NEON/summary.md"],
                "matched_methods": ["vextq 替换 vcombine"],
                "manual_methods": [{
                    "title": "通道的前后换位可用vextq_s16替换vcombine_s16",
                    "path": "summary/manual/NEON_NEON/summary.md",
                    "used": True,
                }],
            },
            "analysis": {"chosen_technique": "vextq_s16 替换 vcombine_s16"},
            "correctness": {"verdict": "pass"},
            "performance": {"speedup": 1.006, "verdict": "not_faster"},
            "manual_gate": {
                "asked": True,
                "matched_count": 1,
                "speedup_before": 1.002,
                "decision": "retry",
                "speedup_after": 1.006,
                "outcome": "still_not_faster",
                "reason": "",
            },
        }, ensure_ascii=False), encoding="utf-8")
        (ws / "process" / "fn_blocked").mkdir(parents=True)
        (ws / "process" / "fn_blocked" / "record.json").write_text(json.dumps({
            "schema": 1,
            "function": "fn_blocked",
            "status": "unverified",
            "reference": {
                "summary_files_read": ["summary/manual/NEON_NEON/summary.md"],
                "matched_methods": ["vextq 替换 vcombine"],
                "manual_methods": [{
                    "title": "通道的前后换位可用vextq_s16替换vcombine_s16",
                    "path": "summary/manual/NEON_NEON/summary.md",
                    "used": True,
                }],
            },
            "analysis": {"chosen_technique": "vextq_s16 替换 vcombine_s16"},
            "correctness": {"verdict": "pass"},
            "performance": {"speedup": 0.0, "verdict": "insufficient_measurements"},
            "manual_gate": {
                "asked": True,
                "matched_count": 1,
                "speedup_before": 1.002,
                "decision": "retry",
                "speedup_after": 0.0,
                "outcome": "blocked",
                "reason": "重做轮 insufficient_measurements，夹具修不好",
            },
        }, ensure_ascii=False), encoding="utf-8")

        proc = run([PY, str(SKILL_DIR / "scripts/render_report.py"),
                    "--workspace", str(ws)])
        check(proc.returncode == 0, "render_report 失败: %s" % proc.stderr)
        report_path = ws / "simd_optimization_report.md"
        check(report_path.is_file(), "报告未生成")
        if report_path.is_file():
            report = report_path.read_text(encoding="utf-8")
            manual_sec = section(report, "manual 经验咨询")
            check(manual_sec != "", "触发 manual_gate 时报告缺少咨询段")
            check("fn_gate" in manual_sec, "咨询段缺少触发函数")
            check("fn_plain" not in manual_sec, "未触发的函数不应出现在咨询段")
            check("通道的前后换位可用vextq_s16替换vcombine_s16" in manual_sec,
                  "咨询段缺少 manual 条目标题")
            check("用户选择跳过" in manual_sec, "咨询段缺少用户选择")
            check("按 manual 继续" in manual_sec,
                  "咨询段缺少 retry 的“按 manual 继续”")
            check("重做后仍无提升" in manual_sec,
                  "咨询段缺少 still_not_faster 的“重做后仍无提升”")
            check("1.01x" in manual_sec and "1.00x" in manual_sec,
                  "咨询段缺少重做前后的加速比")
            check("测量失败，未能收口" in manual_sec,
                  "咨询段缺少 blocked 的“测量失败，未能收口”")
            check("夹具修不好" in manual_sec,
                  "咨询段缺少 blocked 的 reason 说明")

    with tempfile.TemporaryDirectory(prefix="manual-report-none-") as tmp:
        ws = Path(tmp) / "ws"
        (ws / "process" / "fn").mkdir(parents=True)
        (ws / "other").mkdir()
        (ws / "process" / "fn" / "record.json").write_text(json.dumps({
            "function": "fn", "status": "verified",
            "correctness": {"verdict": "pass"},
            "performance": {"speedup": 1.2, "verdict": "faster"},
        }), encoding="utf-8")
        proc = run([PY, str(SKILL_DIR / "scripts/render_report.py"),
                    "--workspace", str(ws)])
        check(proc.returncode == 0, "render_report 无 gate 样例失败")
        report = (ws / "simd_optimization_report.md").read_text(encoding="utf-8")
        check("## manual 经验咨询" not in report,
              "没有触发 manual_gate 时不应生成咨询段")

    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    result = {
        "success": not failures,
        "checks_ran": checks,
        "checks_failures": len(failures),
        "failure_details": failures,
    }
    RESULTS.write_text(json.dumps(result, indent=2, ensure_ascii=False),
                       encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
