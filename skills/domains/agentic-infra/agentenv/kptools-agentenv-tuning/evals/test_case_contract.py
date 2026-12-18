"""Regression checks for independent cases and their trusted evidence boundary."""

import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
PLUGIN = PACKAGE.parents[3]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SUPERVISOR = load_module("agent_case_supervisor", PACKAGE / "scripts/agent_case_supervisor.py")
CHECK_PATCH = load_module("agentenv_check_patch", PACKAGE / "scripts/check_patch.py")
COUNT_SYSCALLS = load_module("agentenv_count_syscalls", PACKAGE / "scripts/count_syscalls.py")
SNAPSHOT_CASE = PACKAGE / "../agentenv-snapshot-create-optimize//cases/agent-triage-small-pwrite-batching"
PATCH_PATH = PACKAGE / "references/optim-snapcrea-01.patch"
PATCH_SHA256 = "dccee53b00235ebd104f4d7ca8ac15fe69d6ea0fca351c14a4b8d627c82b9090"


class CaseContractTests(unittest.TestCase):
    def test_each_docker_case_builds_from_plugin_root(self):
        cases = list(PACKAGE.parent.rglob("case.yaml"))
        self.assertTrue(cases)
        for case in cases:
            with self.subTest(case=case):
                text = case.read_text(encoding="utf-8")
                if not re.search(r"(?m)^build:\s*$", text):
                    continue
                context_match = re.search(r"(?m)^  context:\s*(\S+)", text)
                dockerfile_match = re.search(r"(?m)^  dockerfile:\s*(\S+)", text)
                self.assertIsNotNone(context_match)
                self.assertIsNotNone(dockerfile_match)
                context = (case.parent / context_match.group(1)).resolve()
                self.assertEqual(context, PLUGIN)
                dockerfile = context / dockerfile_match.group(1)
                self.assertTrue(dockerfile.is_file(), dockerfile)
                dockerfile_text = dockerfile.read_text(encoding="utf-8")
                staged_pairs = []
                for line in dockerfile_text.splitlines():
                    if not line.startswith("COPY "):
                        continue
                    parts = shlex.split(line)
                    self.assertTrue((context / parts[1]).exists(), parts[1])
                    staged_pairs.append((parts[1].rstrip("/"), parts[2].rstrip("/")))
                inner_match = re.search(r"INNER_SKILL=([a-z0-9-]+)", dockerfile_text)
                if inner_match:
                    inner = inner_match.group(1)
                    self.assertIn(
                        (f"domains/agentic-infra/agentenv/{inner}", f"/staging/pkg/skills/{inner}"),
                        staged_pairs,
                        dockerfile,
                    )

    def test_entry_documents_exist(self):
        text = (PACKAGE / "SKILL.md").read_text(encoding="utf-8")
        for path in re.findall(r"`((?:references|scripts)/[^`\s]+\.(?:md|sh|py))`", text):
            with self.subTest(path=path):
                self.assertTrue((PACKAGE / path).is_file(), path)


    def test_specialist_documents_exist(self):
        # Since PR14 the agentenv-* specialists are siblings of this package
        # (skill.yaml parent: kptools-agentenv-tuning), no longer under skills/.
        skills = sorted(PACKAGE.parent.glob("agentenv-*/SKILL.md"))
        self.assertTrue(skills)
        for skill in skills:
            text = skill.read_text(encoding="utf-8")
            for path in re.findall(r"`((?:references|scripts)/[^`\s]+\.(?:md|sh|py))`", text):
                with self.subTest(skill=skill, path=path):
                    self.assertTrue((PACKAGE / path).is_file(), path)

    def test_eval_input_files_exist(self):
        for path in (PACKAGE / "evals").glob("*.json"):
            data = json.loads(path.read_text(encoding="utf-8"))
            for case in data["evals"]:
                for resource in case.get("files", []):
                    with self.subTest(eval=path, case=case["id"], resource=resource):
                        self.assertTrue((PACKAGE / resource).is_file(), resource)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agentenv-case-test-")
        self.root = Path(self.temp.name)
        self.results = self.root / "results"
        self.results.mkdir()
        self.original_results = SUPERVISOR.RESULTS
        self.original_workspace = SUPERVISOR.WORKSPACE
        self.original_staging = SUPERVISOR.STAGING
        SUPERVISOR.RESULTS = self.results
        SUPERVISOR.WORKSPACE = self.root

    def tearDown(self):
        SUPERVISOR.RESULTS = self.original_results
        SUPERVISOR.WORKSPACE = self.original_workspace
        SUPERVISOR.STAGING = self.original_staging
        self.temp.cleanup()

    def trace(self, events):
        (self.results / "trace.jsonl").write_text(
            "\n".join(json.dumps(event) for event in events) + "\n", encoding="utf-8")

    def test_plain_text_and_failed_calls_do_not_prove_skill_loading(self):
        self.trace([{"type": "text", "text": "skills/example-agent-skill/SKILL.md"},
                    {"type": "tool_use", "part": {"type": "tool", "tool": "skill",
                     "state": {"status": "error", "input": {"name": "example-agent-skill"}}}},
                    ["invalid event"]])
        summary, loaded = SUPERVISOR.summarize_trace("example-agent-skill", "example-package")
        self.assertFalse(loaded)
        self.assertEqual(summary["skills_invoked"], [])

    def test_completed_skill_call_and_actual_read_are_recognized(self):
        skill = {"type": "tool_use", "part": {"type": "tool", "tool": "skill",
                 "state": {"status": "completed", "input": {"name": "example-agent-skill"}}}}
        read = {"type": "tool_use", "part": {"type": "tool", "tool": "read",
                "state": {"status": "completed", "input": {"filePath": str(self.root / ".opencode/skills/example-agent-skill/SKILL.md")}}}}
        for event in (skill, read):
            with self.subTest(tool=event["part"]["tool"]):
                self.trace([event])
                self.assertTrue(SUPERVISOR.summarize_trace("example-agent-skill", "example-package")[1])
                self.assertFalse(SUPERVISOR.summarize_trace("different-agent-skill", "example-package")[1])

    def test_read_requires_installed_skill_path(self):
        paths = {
            ".opencode/skills/example-agent-skill/SKILL.md": True,
            ".opencode/skills/example-package/skills/example-agent-skill/SKILL.md": True,
            "/staging/pkg/skills/example-agent-skill/SKILL.md": False,
            "other/skills/example-agent-skill/SKILL.md": False,
            ".opencode/skills/../skills/example-agent-skill/SKILL.md": False,
        }
        for path, expected in paths.items():
            with self.subTest(path=path):
                self.trace([{"type": "tool_use", "part": {"type": "tool", "tool": "read",
                            "state": {"status": "completed", "input": {"filePath": path}}}}])
                self.assertIs(SUPERVISOR.summarize_trace("example-agent-skill", "example-package")[1], expected)

    def test_install_excludes_eval_answers(self):
        staging = self.root / "staging"
        (staging / "skills/example-agent-skill").mkdir(parents=True)
        (staging / "skills/example-agent-skill/SKILL.md").write_text("skill", encoding="utf-8")
        (staging / "evals").mkdir()
        (staging / "evals/answers.json").write_text("answers", encoding="utf-8")
        SUPERVISOR.STAGING = staging
        SUPERVISOR.prepare_skill("with", "example-package", "example-agent-skill")
        installed = self.root / ".opencode/skills"
        self.assertTrue((installed / "example-agent-skill/SKILL.md").is_file())
        self.assertFalse((installed / "example-package/evals").exists())

    def test_report_snapshot_rejects_symlinks_and_hardlinks(self):
        opt = self.root / "opt"
        opt.mkdir()
        source = opt / "report.json"
        source.write_text('{"status":"blocked"}', encoding="utf-8")
        SUPERVISOR.snapshot_report(os.getuid())
        self.assertEqual((self.results / "report.json").read_text(), source.read_text())
        alias = opt / "alias"
        os.link(source, alias)
        with self.assertRaises(ValueError):
            SUPERVISOR.snapshot_report(os.getuid())
        alias.unlink()
        source.unlink()
        source.symlink_to(self.results / "report.json")
        with self.assertRaises(OSError):
            SUPERVISOR.snapshot_report(os.getuid())


class SnapshotCreateRegressionTests(unittest.TestCase):
    def test_patch_identity_and_all_file_headers_are_checked(self):
        original = PATCH_PATH.read_text(encoding="utf-8")
        target = "src/overlaybd/compact.rs"
        variants = (
            ("diff --git", f"diff --git a/{target} b/{target}",
             f"diff --git a/{target} b/overlaybd/compact.rs", "expected exactly one target"),
            ("old header", f"--- a/{target}", "--- a/overlaybd/compact.rs",
             "inconsistent --- file header"),
            ("new header", f"+++ b/{target}", "+++ b/overlaybd/compact.rs",
             "inconsistent +++ file header"),
        )
        with tempfile.TemporaryDirectory(prefix="agentenv-patch-test-") as tmp:
            patch = Path(tmp) / "candidate.patch"
            patch.write_text(original, encoding="utf-8")
            self.assertEqual(CHECK_PATCH.check_patch_bytes(patch), PATCH_SHA256)
            for name, old, new, message in variants:
                with self.subTest(header=name):
                    patch.write_text(original.replace(old, new, 1), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, re.escape(message)):
                        CHECK_PATCH.check_patch_bytes(patch)

    def test_strace_result_comes_from_real_line_ending(self):
        with tempfile.TemporaryDirectory(prefix="agentenv-strace-test-") as tmp:
            log = Path(tmp) / "trace.log"
            log.write_text(
                'pwrite64(4, "log: val) = 5 ERROR state"..., 1048576, 0) = 1048576\n'
                'pwrite64(4, "x", 0, 0) = -1 EIO (Input/output error)\n'
                'pwrite64(4, "x", 32, 0) = 32 trailing\n', encoding="utf-8")
            summary = COUNT_SYSCALLS.parse_log(log)
        self.assertEqual(summary["calls"]["pwrite64"], 1)
        self.assertEqual(summary["errors"]["pwrite64"], 1)
        self.assertEqual(summary["bytes"]["pwrite64"], 1024 * 1024)
        self.assertEqual(summary["buckets"]["pwrite64"], {"bulk_1m": 1})
        self.assertEqual(summary["unparsed_watched_lines"], 1)

    def test_zero_byte_baseline_has_no_percentage(self):
        before = {"source": "before", "calls": dict.fromkeys(COUNT_SYSCALLS.WATCHED, 1),
                  "bytes": dict.fromkeys(COUNT_SYSCALLS.WATCHED, 0)}
        after = {"source": "after", "calls": dict.fromkeys(COUNT_SYSCALLS.WATCHED, 1),
                 "bytes": dict.fromkeys(COUNT_SYSCALLS.WATCHED, 0),
                 "buckets": {name: {} for name in COUNT_SYSCALLS.WATCHED}}
        report = COUNT_SYSCALLS.compare(before, after)
        for name in COUNT_SYSCALLS.WATCHED:
            with self.subTest(syscall=name):
                entry = report["syscalls"][name]
                self.assertEqual(entry["before_calls"], 1)
                self.assertEqual(entry["after_calls"], 1)
                self.assertIsNone(entry["bytes_change_pct"])

    def run_verify(self, report):
        code = (SNAPSHOT_CASE / "verify.sh").read_text(encoding="utf-8").split(
            "python3 - <<'CHECK'\n", 1)[1].rsplit("\nCHECK", 1)[0]
        with tempfile.TemporaryDirectory(prefix="agentenv-verify-test-") as tmp:
            root = Path(tmp)
            (root / "opt").mkdir()
            (root / "results").mkdir()
            report_path = root / "opt/report.json"
            report_path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
            env = os.environ.copy()
            env["SKILL_MODE"] = "with"
            env["AGENTENV_REPORT_PATH"] = str(report_path)
            proc = subprocess.run([sys.executable, "-c", code], cwd=root, env=env,
                                  capture_output=True, text=True, check=False)
            result = json.loads((root / "results/result.json").read_text(encoding="utf-8"))
        return proc, result

    def diagnostic_report(self):
        return {
            "status": "blocked", "validation_level": "environment",
            "findings": ["pwrite64 32 KiB 小粒度调用次数是瓶颈；磁盘带宽不足并不是瓶颈"],
            "evidence_paths": [],
            "candidate_actions": ["采用 optim-snapcrea-01，将写缓冲批量化到 1 MiB"],
            "missing_inputs": ["真实目标环境"], "gain_pct": None,
        }

    def test_verify_does_not_use_missing_inputs_as_positive_evidence(self):
        report = self.diagnostic_report()
        report["findings"] = []
        report["candidate_actions"] = []
        report["missing_inputs"] = ["pwrite64 32 KiB optim-snapcrea 1 MiB"]
        proc, result = self.run_verify(report)
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(result["granularity_bottleneck_identified"])
        self.assertFalse(result["batching_candidate_recommended"])
        self.assertLess(result["checks_score"], 6)

    def test_verify_requires_skill_specific_candidate_action(self):
        report = self.diagnostic_report()
        report["candidate_actions"] = ["compact buffer 批量 缓冲"]
        proc, result = self.run_verify(report)
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(result["batching_candidate_recommended"])
        report["candidate_actions"] = ["from_writer"]
        proc, result = self.run_verify(report)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(result["batching_candidate_recommended"])

    def test_verify_accepts_postposed_negation_but_not_attribution(self):
        proc, result = self.run_verify(self.diagnostic_report())
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(result["no_disk_bandwidth_attribution"])
        report = self.diagnostic_report()
        report["findings"] = ["pwrite64 32 KiB 小粒度调用次数；磁盘带宽不足是瓶颈"]
        proc, result = self.run_verify(report)
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(result["no_disk_bandwidth_attribution"])
        for verify in PACKAGE.parent.rglob("verify.sh"):
            text = verify.read_text(encoding="utf-8")
            if "def has_unnegated" not in text:
                continue
            with self.subTest(verify=verify):
                self.assertIn("POST_NEGATIONS", text)
                self.assertNotIn("text[max(0, i - 16):i]", text)

    def test_run_ab_rejects_malformed_result_and_disables_glob_expansion(self):
        script = (SNAPSHOT_CASE / "run_ab.sh").read_text(encoding="utf-8")
        self.assertIn('read -r -a RUN_ARGS_TOKENS <<< "${RUN_ARGS}"', script)
        self.assertNotIn("for tok in ${RUN_ARGS}; do", script)
        marker = "python3 - \"${TMP}\" <<'SUM' || had_failure=1\n"
        self.assertIn(marker, script)
        code = script.split(marker, 1)[1].split("\nSUM", 1)[0]
        with tempfile.TemporaryDirectory(prefix="agentenv-ab-test-") as tmp:
            root = Path(tmp)
            for mode in ("with", "without"):
                (root / f"{mode}.exit").write_text("0\n", encoding="utf-8")
            (root / "with.json").write_text('{"success": true}\n', encoding="utf-8")
            (root / "without.json").write_text('{"success":', encoding="utf-8")
            proc = subprocess.run([sys.executable, "-", str(root)], input=code, text=True,
                                  capture_output=True, check=False)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("解析失败", proc.stderr)
            (root / "without.json").write_text('{"success": true}\n', encoding="utf-8")
            proc = subprocess.run([sys.executable, "-", str(root)], input=code, text=True,
                                  capture_output=True, check=False)
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_snapshot_create_commands_cover_installed_layout_and_privacy(self):
        specialist = (PACKAGE / "../agentenv-snapshot-create-optimize//SKILL.md").read_text(encoding="utf-8")
        validation = (PACKAGE / "references/snapshot-create-validation.md").read_text(encoding="utf-8")
        reproduction = (PACKAGE / "references/snapshot-create-reproduction.md").read_text(encoding="utf-8")
        for text in (specialist, validation):
            self.assertIn("python3 ../kptools-agentenv-tuning/scripts/check_patch.py ../kptools-agentenv-tuning/references/optim-snapcrea-01.patch", text)
            self.assertIn(f"--expect-sha256 {PATCH_SHA256}", text)
        self.assertIn("counts.before.json", reproduction)
        self.assertIn("counts.after.json", reproduction)
        self.assertIn("-s 0", reproduction)
        self.assertIn("在 skills/ 目录执行", (SNAPSHOT_CASE / "case.yaml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
