"""Structural guards for apply-optimization's SKILL.md.

These were added while the skill's opencode overlay was converged (!588, !595): the
task tracking became prose, and a review found the routing table pointing each
strategy at the wrong step and a reference to a step that does not exist. They
protect the skill text itself, so they outlive the overlay work.
"""

import re
import unittest
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import render_skills as rs  # noqa: E402

PLATFORMS = rs.load_platforms()
# One token shape for both sides: a dotted reference such as "步骤 5.0" is its own token,
# so it no longer passes as "步骤 5" when no "### 步骤 5.0" heading exists.
STEP_TOKEN = r"[0-9]+[a-z]?(?:\.[0-9]+)?"
STEP_HEADING = re.compile(r"^### 步骤 (" + STEP_TOKEN + r")：", re.M)
STEP_REFERENCE = re.compile(r"步骤 (" + STEP_TOKEN + r")")


def text():
    return (rs.all_skill_dirs()["apply-optimization"] / "SKILL.md").read_text(encoding="utf-8")


class ApplyOptimizationStructure(unittest.TestCase):
    def test_keeps_its_task_sequence(self):
        t = text()
        updates = ["将“策略路由”标记为进行中", "将“执行优化”标记为进行中", "将“编译验证”标记为进行中", "将“输出结果”标记为进行中"]
        positions = [t.index(u) for u in updates]
        self.assertEqual(positions, sorted(positions))
        # 策略路由 and 输出结果 are completed once. 执行优化 appears twice: step 5 on the success
        # path, and step 6's conditional completion for the failure path that skips step 5.
        # 编译验证 is completed only in step 6, and only when step 5 ran.
        for task, times in (("策略路由", 1), ("执行优化", 2), ("编译验证", 1), ("输出结果", 1)):
            self.assertEqual(t.count(f"将“{task}”标记为完成"), times, task)
        self.assertIn("步骤 5 未执行时（从失败分支直接到达这里），先将“执行优化”标记为完成", t)
        self.assertIn("步骤 5 已执行时它已经标记过，不要重复", t)
        self.assertIn("步骤 5 已执行时，将“编译验证”标记为完成", t)
        # a failure path jumps to step 6 without running step 5: compile verification stays not started there
        self.assertIn("从失败分支直接到达这里时，它尚未开始，不要标记为完成", t)
        # the task tracking itself is prose that names no tool, so it is identical on every platform
        self.assertIn("使用宿主提供的任务工具", rs.render_skill_md(t, PLATFORMS["opencode"], False))

    def test_routes_each_strategy_to_its_own_step(self):
        # the routing table names a step per strategy; each must be the step whose heading names that strategy
        t = text()
        headings = {m.group(2): m.group(1) for m in re.finditer(r"^### (步骤 1[a-z])：.*?（([a-z-]+) 策略）", t, re.M)}
        routes = re.findall(r"^- `\"([a-z-]+)\"` → 进入(步骤 1[a-z])（", t, re.M)
        self.assertGreater(len(routes), 10)
        for strategy, step in routes:
            if strategy in headings:  # throughput-enhancement and bulk-memory-opt are titled by their own words
                self.assertEqual(step, headings[strategy], strategy)

    def test_only_references_existing_steps(self):
        t = text()
        headings = set(STEP_HEADING.findall(t))
        referenced = set(STEP_REFERENCE.findall(t))
        self.assertTrue(referenced <= headings, sorted(referenced - headings))

    def test_step_reference_guard_rejects_dotted_references(self):
        # the guard above must fail on the wording it was added for: a dotted step reference
        t = "### 步骤 5：轻量快速验证\n- 编译成功 → **必须继续做汇编验证**（见步骤 5.0）"
        headings = set(STEP_HEADING.findall(t))
        referenced = set(STEP_REFERENCE.findall(t))
        # the heading's own token is in both sets; the dotted reference is the one that has no heading
        self.assertEqual(referenced - headings, {"5.0"})
        self.assertFalse(referenced <= headings)
        # whole tokens otherwise: 步骤 10 and 步骤 1b are not truncated or split
        self.assertEqual(set(STEP_REFERENCE.findall("见步骤 10 与步骤 1b")), {"10", "1b"})
        # a real dotted heading is still a valid target
        self.assertEqual(set(STEP_HEADING.findall("### 步骤 5.0：汇编验证")), {"5.0"})


if __name__ == "__main__":
    unittest.main()
