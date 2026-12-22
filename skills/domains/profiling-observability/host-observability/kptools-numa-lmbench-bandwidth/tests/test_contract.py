#!/usr/bin/env python3
"""Offline contract tests with synthetic sysfs and fake numactl/bw_mem."""

import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_numa_bandwidth.py"
CLI = ROOT = SCRIPT.parents[1]
CLI = CLI / "tests" / "fake_numa_cli.py"
SPEC = importlib.util.spec_from_file_location("numa_bandwidth", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

FAKE_NUMACTL = r"""#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys
root = Path(__file__).resolve().parent
config = json.loads((root / "fake-config.json").read_text())
args = sys.argv[1:]
with (root / "numactl-calls.jsonl").open("a") as stream:
    stream.write(json.dumps(args) + "\n")
if args == ["-H"]:
    print(config["hardware"])
    raise SystemExit(config.get("hardware_returncode", 0))
while len(args) >= 2 and args[0] in ("-C", "-m"):
    args = args[2:]
if not args:
    raise SystemExit(2)
os.execv(args[0], args)
"""

FAKE_BW_MEM = r"""#!/usr/bin/env python3
import json
import os
from pathlib import Path
import signal
import sys
import time
root = Path(__file__).resolve().parent
config = json.loads((root / "fake-config.json").read_text())
args = sys.argv[1:]
if not args:
    with (root / "probe-calls.jsonl").open("a") as stream:
        stream.write(json.dumps(args) + "\n")
    print("Usage: bw_mem [-P <parallelism>] [-W <warmup>] [-N <repetitions>] <size> what", file=sys.stderr)
    raise SystemExit(1)
with (root / "workload-calls.jsonl").open("a") as stream:
    stream.write(json.dumps(args) + "\n")
operation = args[-1]
calls = [json.loads(line) for line in (root / "workload-calls.jsonl").read_text().splitlines()]
index = len([call for call in calls if call[-1] == operation]) - 1
if config.get("sleep_seconds"):
    if config.get("spawn_child") and os.fork() == 0:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        Path(config["child_pid_file"]).write_text(str(os.getpid()))
        while True:
            time.sleep(60)
    if config.get("spawn_child"):
        time.sleep(0.1)
    time.sleep(config["sleep_seconds"])
failures = config.get("fail", {})
if operation in failures and failures[operation] == index:
    print("simulated workload failure", file=sys.stderr)
    raise SystemExit(9)
malformed = config.get("malformed", {})
if operation in malformed and malformed[operation] == index:
    print("native format changed", file=sys.stderr)
    raise SystemExit(0)
multi = config.get("multiple", {})
basis = config.get("unit_basis", "decimal_MB")
size = 64 * 1024 ** 2
raw_size = size / (1000 ** 2 if basis == "decimal_MB" else 1024 ** 2)
size_token = config.get("size_token", "{:.2f}".format(raw_size))
bandwidth = config.get("bandwidth", {"wr": [1234.56], "rd": [2345.67]})
values = bandwidth[operation]
value = values[min(index, len(values) - 1)]
print("diagnostic stdout is not a result")
print("{} {:.2f}".format(size_token, value), file=sys.stderr)
if operation in multi and multi[operation] == index:
    print("{} {:.2f}".format(size_token, value + 1), file=sys.stderr)
"""


class NumaBandwidthContractTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.sysfs = self.root / "sysfs"
        self.numactl = self.root / "numactl"
        self.bw_mem = self.root / "bw_mem"
        self.cpus = sorted(os.sched_getaffinity(0))[:4]
        if not self.cpus:
            self.skipTest("no allowed CPUs")
        self.cpulist = MODULE.format_cpu_list(self.cpus)
        self.config = {
            "hardware": "available: 1 nodes (0)\nnode 0 cpus: {}\nnode 0 size: 1048576 MB\n".format(
                " ".join(map(str, self.cpus))
            ),
            "bandwidth": {"wr": [1234.56], "rd": [2345.67]},
        }
        self.fake_tools()
        self.make_sysfs()

    def fake_tools(self, **changes):
        self.config.update(changes)
        (self.root / "fake-config.json").write_text(json.dumps(self.config), encoding="utf-8")
        self.numactl.write_text(FAKE_NUMACTL, encoding="utf-8")
        self.numactl.chmod(0o700)
        self.bw_mem.write_text(FAKE_BW_MEM, encoding="utf-8")
        self.bw_mem.chmod(0o700)

    def make_sysfs(self, node_cpus=None, online=None, free_kib=536870912):
        node_cpus = node_cpus or self.cpulist
        online = online or self.cpulist
        node = self.sysfs / "devices/system/node/node0"
        node.mkdir(parents=True, exist_ok=True)
        (node / "cpulist").write_text(node_cpus + "\n", encoding="utf-8")
        online_path = self.sysfs / "devices/system/cpu/online"
        online_path.parent.mkdir(parents=True, exist_ok=True)
        online_path.write_text(online + "\n", encoding="utf-8")
        (node / "meminfo").write_text(
            "Node 0 MemTotal: 1073741824 kB\nNode 0 MemFree: {} kB\n".format(free_kib),
            encoding="utf-8",
        )

    def invoke(self, output, extra=(), execute=False, bounded=True, popen=False):
        command = [
            sys.executable,
            str(CLI),
            "--node",
            "0",
            "--numactl",
            str(self.numactl),
            "--bw-mem",
            str(self.bw_mem),
            "--sysfs-root",
            str(self.sysfs),
            "--output",
            str(output),
        ]
        if bounded:
            command += ["--parallelism", str(len(self.cpus)), "--timeout", "1"]
        if execute:
            command.append("--execute")
        command += list(map(str, extra))
        if popen:
            return subprocess.Popen(command, cwd=self.root, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True)
        return subprocess.run(command, cwd=self.root, capture_output=True, text=True,
                              timeout=10, check=False)

    def result(self, output):
        return json.loads((output / "result.json").read_text(encoding="utf-8"))

    def workload_calls(self):
        path = self.root / "workload-calls.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def probe_calls(self):
        path = self.root / "probe-calls.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()]

    def test_cpu_list_round_trip_and_malformed_ranges(self):
        cpus = MODULE.parse_cpu_list("0-3,8,10-12")
        self.assertEqual(MODULE.format_cpu_list(cpus), "0-3,8,10-12")
        for invalid in ("", "1--2", "3-1", "a", "1,,"):
            if invalid == "":
                self.assertEqual(MODULE.parse_cpu_list(invalid), set())
            else:
                with self.subTest(invalid=invalid), self.assertRaises(MODULE.BenchmarkError):
                    MODULE.parse_cpu_list(invalid)

    def test_sysfs_intersects_online_and_process_affinity(self):
        node1 = self.sysfs / "devices/system/node/node1"
        node1.mkdir(parents=True)
        (node1 / "cpulist").write_text("0-3,8,10-12\n")
        (node1 / "meminfo").write_text(
            "Node 1 MemTotal: 1024 kB\nNode 1 MemFree: 512 kB\n"
        )
        (self.sysfs / "devices/system/cpu/online").write_text("0-1,8,10-11\n")
        with mock.patch.object(MODULE.os, "sched_getaffinity", return_value={1, 8, 11}):
            topology = MODULE.topology_from_sysfs(1, self.sysfs)
        self.assertEqual(topology["usable_cpus"], "1,8,11")
        self.assertEqual(topology["node_cpus"], "0-3,8,10-12")

    def test_explicit_cpu_subset_must_belong_to_node(self):
        output = self.root / "outside-cpus"
        completed = self.invoke(output, extra=["--cpus", "1048575"])
        self.assertEqual(completed.returncode, 1)
        self.assertIn("outside the target node", self.result(output)["errors"][0])
        self.assertEqual(self.workload_calls(), [])

    def test_decimal_result_is_not_multiplied_by_parallelism(self):
        output = self.root / "success"
        completed = self.invoke(output, execute=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = self.result(output)
        self.assertEqual(result["status"], "success")
        self.assertAlmostEqual(result["summary"]["wr"]["observed_max_gb_per_s"], 1.23456)
        self.assertAlmostEqual(result["summary"]["rd"]["observed_max_gb_per_s"], 2.34567)
        self.assertEqual(result["runs"][0]["result"]["stream"], "stderr")
        self.assertTrue(result["runs"][0]["result"]["parallelism_already_aggregated"])
        summary = (output / "summary.md").read_text()
        self.assertIn("写带宽观测上限为 **1.23 GB/s**", summary)
        self.assertIn("读带宽观测上限为 **2.35 GB/s**", summary)

    def test_binary_mib_basis_converts_to_decimal_gb(self):
        parsed = MODULE.parse_result_output("", "64.00 1024.00\n", 64 * 1024 ** 2)
        self.assertEqual(parsed["unit_basis"], "binary_MiB")
        self.assertEqual(parsed["native_bandwidth_label"], "MiB/s")
        self.assertAlmostEqual(parsed["gib_per_s"], 1.0)
        self.assertAlmostEqual(parsed["gb_per_s"], 1.073741824)

    def test_strict_parser_rejects_multiple_missing_zero_and_ambiguous_results(self):
        invalid = [
            ("", "", "missing"),
            ("64.00 10.0\n64.00 11.0\n", "", "multiple"),
            ("", "64.00 0.0\n", "zero"),
            ("", "65.00 10.0\n", "ambiguous"),
            ("", "64.00 NaN\n", "non-finite"),
        ]
        for stdout, stderr, name in invalid:
            with self.subTest(name=name), self.assertRaises(MODULE.BenchmarkError):
                MODULE.parse_result_output(stdout, stderr, 64 * 1024 ** 2)

    def test_preflight_is_default_and_runs_no_workload(self):
        output = self.root / "preflight"
        completed = self.invoke(output)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = self.result(output)
        self.assertEqual(result["status"], "ready")
        self.assertIsNone(result["summary"])
        self.assertEqual(self.workload_calls(), [])
        self.assertIn("未执行压测", (output / "summary.md").read_text())
        for operation in ("wr", "rd"):
            argv = result["planned_commands"][operation]["argv"]
            self.assertEqual(argv[argv.index("-C") + 1], self.cpulist)
            self.assertEqual(argv[argv.index("-m") + 1], "0")
            self.assertEqual(argv[-1], operation)

    def test_default_parallelism_uses_selected_cpu_count(self):
        output = self.root / "default-p"
        completed = self.invoke(output, bounded=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(self.result(output)["config"]["parallelism"], len(self.cpus))

    def test_independent_rounds_report_maximum_and_keep_all_values(self):
        self.fake_tools(bandwidth={"wr": [1000.0, 1400.0], "rd": [2000.0, 1800.0]})
        output = self.root / "rounds"
        completed = self.invoke(output, execute=True, extra=["--rounds", "2"])
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = self.result(output)
        self.assertEqual(result["summary"]["wr"]["round_gb_per_s"], [1.0, 1.4])
        self.assertEqual(result["summary"]["wr"]["observed_max_gb_per_s"], 1.4)
        self.assertEqual(result["summary"]["rd"]["observed_max_gb_per_s"], 2.0)
        self.assertEqual(len(self.workload_calls()), 4)

    def test_memory_gate_blocks_before_any_workload(self):
        node = self.sysfs / "devices/system/node/node0"
        (node / "meminfo").write_text(
            "Node 0 MemTotal: 1048576 kB\nNode 0 MemFree: 1024 kB\n"
        )
        output = self.root / "low-memory"
        completed = self.invoke(output, execute=True)
        self.assertEqual(completed.returncode, 1)
        self.assertIn("insufficient target-node MemFree", self.result(output)["errors"][0])
        self.assertEqual(self.workload_calls(), [])

    def test_parallelism_cannot_oversubscribe_selected_cpus(self):
        output = self.root / "too-many-processes"
        completed = self.invoke(output, bounded=False, extra=["--parallelism", len(self.cpus) + 1])
        self.assertEqual(completed.returncode, 1)
        self.assertIn("exceeds selected usable CPUs", self.result(output)["errors"][0])
        self.assertEqual(self.workload_calls(), [])

    def test_numactl_sysfs_mismatch_fails_closed(self):
        self.fake_tools(hardware="available: 1 nodes (0)\nnode 0 cpus: 1048575\n")
        output = self.root / "topology-mismatch"
        completed = self.invoke(output, execute=True)
        self.assertEqual(completed.returncode, 1)
        self.assertIn("CPU mismatch", self.result(output)["errors"][0])
        self.assertEqual(self.workload_calls(), [])

    def test_zero_exit_without_native_result_is_failure(self):
        self.fake_tools(malformed={"wr": 0})
        output = self.root / "malformed"
        completed = self.invoke(output, execute=True)
        self.assertEqual(completed.returncode, 1)
        result = self.result(output)
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["summary"])
        self.assertIn("expected exactly one", result["errors"][0])
        self.assertEqual(len(self.workload_calls()), 1)

    def test_multiple_native_rows_fail_instead_of_choosing_one(self):
        self.fake_tools(multiple={"wr": 0})
        output = self.root / "multiple"
        completed = self.invoke(output, execute=True)
        self.assertEqual(completed.returncode, 1)
        self.assertIn("found 2", self.result(output)["errors"][0])
        self.assertIsNone(self.result(output)["summary"])

    def test_second_operation_failure_preserves_partial_evidence_without_summary(self):
        self.fake_tools(fail={"rd": 0})
        output = self.root / "partial"
        completed = self.invoke(output, execute=True)
        self.assertEqual(completed.returncode, 1)
        result = self.result(output)
        self.assertEqual(len(result["runs"]), 2)
        self.assertEqual(result["runs"][0]["result"]["unit_basis"], "decimal_MB")
        self.assertEqual(result["runs"][1]["returncode"], 9)
        self.assertIsNone(result["summary"])
        self.assertFalse(any("observed_max_gb_per_s" in line for line in (output / "summary.md").read_text().splitlines()))

    def test_output_collision_preserves_existing_file_and_runs_nothing(self):
        output = self.root / "existing"
        output.mkdir()
        sentinel = output / "keep.txt"
        sentinel.write_text("do not overwrite")
        completed = self.invoke(output, execute=True)
        self.assertEqual(completed.returncode, 2)
        self.assertEqual(sentinel.read_text(), "do not overwrite")
        self.assertEqual(self.workload_calls(), [])

    def test_argument_bounds_fail_before_output_or_tools(self):
        cases = [
            ("--repetitions", "0"),
            ("--rounds", "11"),
            ("--parallelism", "0"),
            ("--size", "0"),
            ("--size", "17g"),
            ("--timeout", "0"),
            ("--operations", "cp"),
            ("--operations", "rd,rd"),
            ("--node", "-1"),
        ]
        for index, arguments in enumerate(cases):
            output = self.root / "invalid-{}".format(index)
            with self.subTest(arguments=arguments):
                completed = self.invoke(output, extra=arguments)
                self.assertEqual(completed.returncode, 2)
                self.assertFalse(output.exists())
        self.assertEqual(self.workload_calls(), [])

    def test_help_documents_exit_codes(self):
        completed = subprocess.run(
            [sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, timeout=5
        )
        self.assertEqual(completed.returncode, 0)
        self.assertIn("0=ready/success", completed.stdout)
        self.assertIn("130=interrupted", completed.stdout)

    def test_explicit_bw_mem_must_be_executable(self):
        self.bw_mem.chmod(0o600)
        output = self.root / "not-executable"
        completed = self.invoke(output)
        self.assertEqual(completed.returncode, 1)
        self.assertIn("not an executable", self.result(output)["errors"][0])

    def test_discovery_uses_path_and_deduplicates_controlled_match(self):
        with mock.patch.object(MODULE.shutil, "which", side_effect=lambda name: str(self.bw_mem) if name == "bw_mem" else None), \
             mock.patch.object(MODULE, "_package_file_candidates", return_value=[str(self.bw_mem)]), \
             mock.patch.object(MODULE.glob, "glob", return_value=[str(self.bw_mem)]):
            discovered, evidence = MODULE.discover_bw_mem()
        self.assertEqual(discovered, self.bw_mem.resolve())
        self.assertEqual(len({item["path"] for item in evidence["candidates"]}), 1)

    def test_discovery_rejects_multiple_distinct_binaries(self):
        other = self.root / "other-bw-mem"
        other.write_text(FAKE_BW_MEM)
        other.chmod(0o700)
        with mock.patch.object(MODULE.shutil, "which", return_value=None), \
             mock.patch.object(MODULE, "_package_file_candidates", return_value=[]), \
             mock.patch.object(MODULE.glob, "glob", side_effect=[[str(self.bw_mem), str(other)]] + [[] for _ in range(20)]):
            with self.assertRaisesRegex(MODULE.BenchmarkError, "multiple distinct"):
                MODULE.discover_bw_mem()

    def test_missing_binary_has_install_and_explicit_path_guidance(self):
        with mock.patch.object(MODULE.shutil, "which", return_value=None), \
             mock.patch.object(MODULE, "_package_file_candidates", return_value=[]), \
             mock.patch.object(MODULE.glob, "glob", return_value=[]):
            with self.assertRaisesRegex(MODULE.BenchmarkError, "install lmbench.*--bw-mem"):
                MODULE.discover_bw_mem()

    def test_numactl_probe_failure_saves_logs_and_blocks_workload(self):
        self.fake_tools(hardware_returncode=3)
        output = self.root / "hardware-failed"
        completed = self.invoke(output, execute=True)
        self.assertEqual(completed.returncode, 1)
        self.assertTrue((output / "logs/numactl-hardware.stdout.log").is_file())
        self.assertEqual(self.workload_calls(), [])

    def test_usage_interface_mismatch_blocks_workload(self):
        self.bw_mem.write_text("#!/bin/sh\nexit 0\n")
        self.bw_mem.chmod(0o700)
        output = self.root / "bad-usage"
        completed = self.invoke(output, execute=True)
        self.assertEqual(completed.returncode, 1)
        self.assertIn("usage interface", self.result(output)["errors"][0])
        self.assertEqual(self.workload_calls(), [])

    def test_timeout_kills_entire_new_process_group(self):
        child_pid_path = self.root / "child.pid"
        self.fake_tools(
            sleep_seconds=30,
            spawn_child=True,
            child_pid_file=str(child_pid_path),
        )
        output = self.root / "timeout"
        completed = self.invoke(output, execute=True)
        self.assertEqual(completed.returncode, 1)
        self.assertTrue(self.result(output)["runs"][0]["timed_out"])
        self.assertTrue(child_pid_path.exists())
        child_pid = int(child_pid_path.read_text())
        time.sleep(0.1)
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            return
        # A killed child can briefly remain a zombie until the test process reaps it.
        stat = Path("/proc/{}/stat".format(child_pid))
        if stat.exists():
            self.assertEqual(stat.read_text().split()[2], "Z")
        else:
            self.fail("timeout child survived SIGKILL")

    def test_single_rd_operation_does_not_run_wr(self):
        output = self.root / "rd-only"
        completed = self.invoke(output, execute=True, extra=["--operations", "rd"])
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = self.result(output)
        self.assertEqual(list(result["summary"]), ["rd"])
        self.assertEqual([call[-1] for call in self.workload_calls()], ["rd"])
        self.assertEqual(self.probe_calls(), [[]])

    def test_uppercase_size_suffixes_fail_instead_of_changing_bw_mem_units(self):
        for token in ("64K", "64M", "64G"):
            with self.subTest(token=token), self.assertRaises(MODULE.BenchmarkError):
                MODULE.parse_size(token)
        self.assertEqual(MODULE.parse_size("64m"), 64 * 1024 ** 2)

    def test_non_target_memory_only_node_is_allowed_but_target_stays_strict(self):
        nodes = MODULE.parse_numactl_hardware("node 0 cpus:\nnode 1 cpus: 0 1\n")
        self.assertEqual(nodes[0], set())
        self.assertEqual(nodes[1], {0, 1})
        self.make_sysfs(node_cpus=" ")
        with self.assertRaises(MODULE.BenchmarkError):
            MODULE.topology_from_sysfs(0, self.sysfs, None)

    def test_explicit_empty_cpus_and_synthetic_execute_fail_closed(self):
        output = self.root / "empty-cpus"
        completed = self.invoke(output, execute=True, extra=["--cpus", ""])
        self.assertNotEqual(completed.returncode, 0)
        self.assertFalse(output.exists())
        self.assertEqual(self.workload_calls(), [])
        command = [sys.executable, str(SCRIPT), "--node", "0", "--numactl", str(self.numactl), "--bw-mem", str(self.bw_mem), "--sysfs-root", str(self.sysfs), "--output", str(self.root / "real-cli-guard"), "--execute"]
        real = subprocess.run(command, capture_output=True, text=True, timeout=10)
        self.assertEqual(real.returncode, 2)
        self.assertIn("real /sys", real.stderr)

    def test_manifest_preflight_summary_and_access_stride_contract(self):
        output = self.root / "summary-commands"
        completed = self.invoke(output)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        summary = (output / "summary.md").read_text(encoding="utf-8")
        self.assertIn("拟授权完整命令", summary)
        self.assertIn("bw_mem", summary)
        manifest = (ROOT / "skill.yaml").read_text(encoding="utf-8")
        for needle in ("id: kptools-numa-lmbench-bandwidth", "type: tool", "layer: tune", "visibility: internal"):
            self.assertIn(needle, manifest)
        self.assertEqual(self.probe_calls(), [])
        self.assertIn("预检只解析并记录 `bw_mem` 路径，不执行该程序", (ROOT / "SKILL.md").read_text(encoding="utf-8"))
        skill_text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotRegex(skill_text, r"(?m)^\s+domain:")
        self.assertIn("domain: profiling-observability", (ROOT / "skill.yaml").read_text(encoding="utf-8"))
        case = (ROOT / "cases" / "contract" / "case.yaml").read_text(encoding="utf-8")
        self.assertEqual(case.count("file: cases/contract/results/result.json"), 3)
        self.assertNotIn("file: results/result.json", case)
        local_gitignore = ROOT / ".gitignore"
        if local_gitignore.is_file():
            self.assertIn("cases/contract/results/", local_gitignore.read_text(encoding="utf-8"))
        else:
            repo_root = next((p for p in ROOT.parents if (p / ".gitignore").is_file()), None)
            self.assertIsNotNone(repo_root, "missing repository root .gitignore covering cases/*/results/")
            root_ignores = (repo_root / ".gitignore").read_text(encoding="utf-8")
            self.assertIn("skills/domains/*/*/*/cases/*/results/", root_ignores)
            self.assertIn("skills/domains/*/*/*/results/", root_ignores)
        semantics = (ROOT / "references" / "semantics.md").read_text(encoding="utf-8")
        self.assertGreaterEqual(semantics.count("4 字节访问、16 字节跨步"), 2)
        self.assertIn("上游文件头的“32 byte stride”注释与代码不符", semantics)
        evals = json.loads((ROOT / "evals" / "evals.json").read_text(encoding="utf-8"))
        expected = next(item["expected_output"] for item in evals["evals"] if item["id"] == "NUMABW-E08")
        self.assertIn("4 字节访问、16 字节跨步", expected)
        self.assertIn("上游文件头的“32 byte stride”注释与代码不符", expected)
        self.assertNotIn("32-byte stride", expected)

    def test_each_round_rereads_real_memfree_and_blocks_reduced_headroom(self):
        topology = MODULE.topology_from_sysfs(0, self.sysfs)
        estimated = len(self.cpus) * 64 * 1024 ** 2
        check = MODULE.refresh_memory_gate(topology, estimated, 1024 ** 3)
        self.assertTrue(check["sampled_before_each_round"])
        self.make_sysfs(free_kib=1)
        with self.assertRaisesRegex(MODULE.BenchmarkError, "MemFree"):
            MODULE.refresh_memory_gate(topology, estimated, 1024 ** 3)

    def test_sigterm_kills_workload_group_and_writes_failed_report(self):
        child_pid_path = self.root / "sigterm-child.pid"
        self.fake_tools(sleep_seconds=30, spawn_child=True, child_pid_file=str(child_pid_path))
        output = self.root / "sigterm"
        process = self.invoke(output, execute=True, popen=True)
        try:
            deadline = time.monotonic() + 10
            while not child_pid_path.exists():
                if process.poll() is not None:
                    stdout, stderr = process.communicate()
                    self.fail("压测启动前进程已退出（returncode={}）：{}".format(process.returncode, stderr))
                self.assertLess(time.monotonic(), deadline, "等待压测子进程启动超过 10 秒")
                time.sleep(0.05)
            process.send_signal(__import__("signal").SIGTERM)
            stdout, stderr = process.communicate(timeout=10)
        finally:
            if process.poll() is None:
                process.send_signal(__import__("signal").SIGTERM)
                try:
                    process.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate(timeout=10)
        self.assertEqual(process.returncode, 143, stderr)
        result = self.result(output)
        self.assertEqual(result["status"], "failed")
        self.assertTrue(child_pid_path.exists())
        child_pid = int(child_pid_path.read_text())
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            return
        stat = Path("/proc/{}/stat".format(child_pid))
        if stat.exists():
            self.assertEqual(stat.read_text().split()[2], "Z")

    def test_startup_interrupt_after_popen_still_reaps_the_whole_group(self):
        import linecache

        child_pid_path = self.root / "startup-child.pid"
        child_code = (
            "import subprocess,time; "
            "p=subprocess.Popen(['sleep','30']); "
            "open(%r,'w').write(str(p.pid)); time.sleep(30)" % str(child_pid_path)
        )
        real_popen = subprocess.Popen
        created = []

        def popen_after_descendant_is_ready(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            created.append(process)
            deadline = time.monotonic() + 10
            while not child_pid_path.exists():
                if process.poll() is not None:
                    self.fail("压测进程在写出后代 PID 前已退出")
                self.assertLess(time.monotonic(), deadline, "等待启动后代超过 10 秒")
                time.sleep(0.01)
            return process

        def interrupt_before_legacy_try(frame, event, argument):
            if frame.f_code is MODULE.run_workload.__code__ and event == "line":
                source = linecache.getline(frame.f_code.co_filename, frame.f_lineno).strip()
                if source == "timed_out = False":
                    sys.settrace(None)
                    raise KeyboardInterrupt
            return interrupt_before_legacy_try

        try:
            with mock.patch.object(MODULE.subprocess, "Popen", side_effect=popen_after_descendant_is_ready):
                sys.settrace(interrupt_before_legacy_try)
                with self.assertRaises(KeyboardInterrupt):
                    MODULE.run_workload(
                        [sys.executable, "-c", child_code],
                        self.root / "startup.stdout", self.root / "startup.stderr", 30,
                    )
        finally:
            sys.settrace(None)
            if created and created[0].poll() is None:
                os.killpg(created[0].pid, signal.SIGKILL)
                created[0].wait(timeout=10)

        self.assertEqual(len(created), 1)
        self.assertIsNotNone(created[0].returncode)
        child_pid = int(child_pid_path.read_text())
        deadline = time.monotonic() + 5
        while True:
            try:
                os.kill(child_pid, 0)
                data = Path("/proc/{}/stat".format(child_pid)).read_text()
            except (ProcessLookupError, FileNotFoundError):
                break
            state = data[data.rfind(")") + 2:].split()[0]
            if state == "Z":
                break
            self.assertLess(time.monotonic(), deadline, "启动窗口中断后后代仍存活")
            time.sleep(0.01)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    test_result = unittest.TextTestRunner(verbosity=2).run(suite)
    results = Path(__file__).resolve().parents[1] / "cases" / "contract" / "results"
    results.mkdir(parents=True, exist_ok=True)
    report = {
        "success": test_result.wasSuccessful(),
        "tests": test_result.testsRun,
        "failures": len(test_result.failures),
        "errors": len(test_result.errors),
        "requires_live_numa": False,
        "uses_synthetic_sysfs_and_fake_tools": True,
        "semantic_checks": [
            "dynamic node/online/affinity CPU intersection and numactl cross-check",
            "PATH/package/controlled discovery and ambiguity rejection",
            "decimal MB and binary MiB inference without a second -P multiplication",
            "stderr parsing, unique native row, positive finite values and zero-exit rejection",
            "default preflight, bounded rounds/arguments and target-node MemFree gate",
            "exclusive output preservation and failed/partial results without a success summary",
            "timeout and script-signal process-group cleanup including SIGTERM-ignoring descendants",
        ],
    }
    (results / "result.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    sys.exit(0 if test_result.wasSuccessful() else 1)
