#!/usr/bin/env python3
"""Bounded NUMA-local lmbench bw_mem rd/wr benchmark.

By default this performs read-only discovery and writes a preflight report.
The workload runs only with --execute. Python standard library only.
"""

import argparse
import datetime
import glob
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time

SCHEMA_VERSION = 1
SIZE_RE = re.compile(r"^([1-9][0-9]*)([kmg]?)$")
ALLOW_SYNTHETIC_SYSFS_EXECUTE = False
NUMBER_RE = re.compile(
    r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
)
RESULT_RE = re.compile(
    r"^\s*(" + NUMBER_RE.pattern + r")\s+(" + NUMBER_RE.pattern + r")\s*$"
)
NODE_CPU_RE = re.compile(r"^node\s+([0-9]+)\s+cpus:\s*(.*?)\s*$")


class BenchmarkError(Exception):
    """A preflight, execution, or parse failure with actionable evidence."""


class BenchmarkTerminated(Exception):
    def __init__(self, signum):
        self.signum = signum
        super().__init__(signal.Signals(signum).name)


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def parse_cpu_list(text):
    """Parse a Linux cpulist into a set, rejecting malformed or reversed ranges."""
    cpus = set()
    text = text.strip()
    if not text:
        return cpus
    for item in text.split(","):
        item = item.strip()
        match = re.fullmatch(r"([0-9]+)(?:-([0-9]+))?", item)
        if not match:
            raise BenchmarkError("invalid CPU list: {!r}".format(text))
        first = int(match.group(1))
        last = int(match.group(2) or first)
        if last < first:
            raise BenchmarkError("reversed CPU range in {!r}".format(text))
        if last - first > 1048576:
            raise BenchmarkError("CPU range is unreasonably large: {!r}".format(item))
        cpus.update(range(first, last + 1))
    return cpus


def format_cpu_list(cpus):
    """Return the canonical kernel-style representation of a CPU set."""
    values = sorted(set(cpus))
    if not values:
        return ""
    ranges = []
    start = previous = values[0]
    for cpu in values[1:]:
        if cpu == previous + 1:
            previous = cpu
            continue
        ranges.append(str(start) if start == previous else "{}-{}".format(start, previous))
        start = previous = cpu
    ranges.append(str(start) if start == previous else "{}-{}".format(start, previous))
    return ",".join(ranges)


def parse_size(text, option="size"):
    """Parse bw_mem's integer k/m/g suffix using binary multipliers."""
    match = SIZE_RE.fullmatch(text.strip())
    if not match:
        raise BenchmarkError(
            "{} must be a positive integer with optional k/m/g suffix: {!r}".format(
                option, text
            )
        )
    multiplier = {"": 1, "k": 1024, "m": 1024 ** 2, "g": 1024 ** 3}[
        match.group(2)
    ]
    return int(match.group(1)) * multiplier


def read_text(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError as error:
        raise BenchmarkError("cannot read {}: {}".format(path, error)) from error


def topology_from_sysfs(node, sysfs_root, explicit_cpus=None):
    """Resolve target-node CPUs from sysfs, online CPUs, and process affinity."""
    sysfs_root = Path(sysfs_root)
    node_dir = sysfs_root / "devices/system/node/node{}".format(node)
    node_cpu_path = node_dir / "cpulist"
    online_path = sysfs_root / "devices/system/cpu/online"
    if not node_dir.is_dir():
        raise BenchmarkError("NUMA node {} does not exist under {}".format(node, node_dir))
    node_cpus = parse_cpu_list(read_text(node_cpu_path))
    online_cpus = parse_cpu_list(read_text(online_path))
    if not node_cpus:
        raise BenchmarkError("NUMA node {} has no CPUs in {}".format(node, node_cpu_path))
    try:
        allowed_cpus = set(os.sched_getaffinity(0))
    except (AttributeError, OSError) as error:
        raise BenchmarkError("cannot determine the process CPU affinity: {}".format(error)) from error
    usable = node_cpus & online_cpus & allowed_cpus
    if explicit_cpus is not None:
        if not explicit_cpus.strip():
            raise BenchmarkError("--cpus was explicitly provided but empty; refusing to expand to the full node")
        requested = parse_cpu_list(explicit_cpus)
        outside = requested - usable
        if outside:
            raise BenchmarkError(
                "--cpus contains CPUs outside the target node's online/allowed set: {}".format(
                    format_cpu_list(outside)
                )
            )
        usable = requested
    if not usable:
        raise BenchmarkError(
            "NUMA node {} has no usable CPUs after online/affinity intersection".format(node)
        )
    meminfo_path = node_dir / "meminfo"
    meminfo = parse_node_meminfo(read_text(meminfo_path))
    return {
        "node": node,
        "node_cpus": format_cpu_list(node_cpus),
        "online_cpus": format_cpu_list(online_cpus),
        "allowed_cpus": format_cpu_list(allowed_cpus),
        "usable_cpus": format_cpu_list(usable),
        "usable_cpu_count": len(usable),
        "sources": {
            "node_cpulist": str(node_cpu_path),
            "online": str(online_path),
            "meminfo": str(meminfo_path),
            "affinity": "os.sched_getaffinity(0)",
        },
        "memory": meminfo,
    }


def parse_node_meminfo(text):
    """Read conservative per-node memory figures; MemFree is intentionally not MemAvailable."""
    values = {}
    pattern = re.compile(r"^Node\s+[0-9]+\s+(MemTotal|MemFree):\s+([0-9]+)\s+kB\s*$", re.M)
    for key, value in pattern.findall(text):
        values[key] = int(value) * 1024
    missing = {"MemTotal", "MemFree"} - set(values)
    if missing:
        raise BenchmarkError("target node meminfo lacks {}".format(", ".join(sorted(missing))))
    if values["MemTotal"] <= 0 or values["MemFree"] < 0:
        raise BenchmarkError("target node meminfo contains invalid memory values")
    return {
        "total_bytes": values["MemTotal"],
        "free_bytes": values["MemFree"],
        "free_semantics": "MemFree (conservative; reclaimable cache is not added)",
    }


def parse_numactl_hardware(text):
    nodes = {}
    for line in text.splitlines():
        match = NODE_CPU_RE.match(line.strip())
        if match:
            # numactl -H prints space-separated CPU IDs, unlike sysfs cpulist.
            tokens = match.group(2).split()
            if any(not token.isdigit() for token in tokens):
                raise BenchmarkError("invalid numactl -H CPU row: {!r}".format(line))
            # Memory-only NUMA nodes legitimately have an empty CPU set.
            nodes[int(match.group(1))] = {int(token) for token in tokens}
    return nodes


def crosscheck_numactl(topology, hardware_text):
    nodes = parse_numactl_hardware(hardware_text)
    node = topology["node"]
    if node not in nodes:
        raise BenchmarkError("numactl -H does not report a CPU row for target node {}".format(node))
    reported = nodes[node]
    node_cpus = parse_cpu_list(topology["node_cpus"])
    online = parse_cpu_list(topology["online_cpus"])
    allowed_variants = {
        "node_cpulist": node_cpus,
        "node_cpulist_intersect_online": node_cpus & online,
    }
    for basis, expected in allowed_variants.items():
        if reported == expected:
            topology["numactl_crosscheck"] = {
                "status": "matched",
                "basis": basis,
                "reported_cpus": format_cpu_list(reported),
            }
            return
    raise BenchmarkError(
        "numactl -H/sysfs CPU mismatch for node {}: numactl={}, sysfs={}, online-intersection={}".format(
            node,
            format_cpu_list(reported),
            format_cpu_list(node_cpus),
            format_cpu_list(node_cpus & online),
        )
    )


def _valid_executable(path):
    try:
        resolved = Path(path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not resolved.is_file() or not os.access(str(resolved), os.X_OK):
        return None
    return resolved


def _package_file_candidates(command):
    tool = shutil.which(command[0])
    if not tool:
        return []
    try:
        completed = subprocess.run(
            [tool] + command[1:],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if completed.returncode != 0:
        return []
    return [line.strip() for line in completed.stdout.splitlines() if line.strip().endswith("/bw_mem")]


def discover_bw_mem(explicit=None):
    """Fail on ambiguity instead of silently selecting a different lmbench build."""
    evidence = {"explicit": explicit, "candidates": [], "controlled_patterns": []}
    if explicit:
        resolved = _valid_executable(explicit)
        if resolved is None:
            raise BenchmarkError("--bw-mem is not an executable regular file: {}".format(explicit))
        evidence["candidates"] = [{"source": "explicit", "path": str(resolved)}]
        return resolved, evidence

    found = {}
    path_candidate = shutil.which("bw_mem")
    if path_candidate:
        resolved = _valid_executable(path_candidate)
        if resolved:
            found[str(resolved)] = "PATH"
    for command in (("rpm", "-ql", "lmbench"), ("dpkg", "-L", "lmbench")):
        for candidate in _package_file_candidates(command):
            resolved = _valid_executable(candidate)
            if resolved:
                found.setdefault(str(resolved), command[0])
    patterns = [
        "/opt/lmbench/bin/bw_mem",
        "/opt/lmbench/bin/*/bw_mem",
        "/usr/bin/bw_mem",
        "/usr/local/bin/bw_mem",
        "/usr/local/lmbench/bin/bw_mem",
        "/usr/local/lmbench/bin/*/bw_mem",
        "/usr/lib/lmbench/bin/bw_mem",
        "/usr/lib/lmbench/bin/*/bw_mem",
        "/usr/lib64/lmbench/bin/bw_mem",
        "/usr/lib64/lmbench/bin/*/bw_mem",
    ]
    evidence["controlled_patterns"] = patterns
    for pattern in patterns:
        for candidate in glob.glob(pattern):
            resolved = _valid_executable(candidate)
            if resolved:
                found.setdefault(str(resolved), "controlled-search")
    evidence["candidates"] = [
        {"source": source, "path": path} for path, source in sorted(found.items())
    ]
    if not found:
        raise BenchmarkError(
            "bw_mem was not found in PATH, rpm/dpkg file lists, or controlled lmbench paths; "
            "install lmbench with separate authorization or pass --bw-mem"
        )
    if len(found) > 1:
        raise BenchmarkError(
            "multiple distinct bw_mem executables found; pass --bw-mem explicitly: {}".format(
                ", ".join(sorted(found))
            )
        )
    return Path(next(iter(found))), evidence


def parse_result_output(stdout_text, stderr_text, size_bytes):
    """Require one native two-column result and infer its MB basis from the size column."""
    candidates = []
    for stream_name, text in (("stdout", stdout_text), ("stderr", stderr_text)):
        for line_number, line in enumerate(text.splitlines(), 1):
            match = RESULT_RE.fullmatch(line)
            if match:
                candidates.append((stream_name, line_number, line.strip(), match.groups()))
    if len(candidates) != 1:
        raise BenchmarkError(
            "expected exactly one native two-column result across stdout/stderr; found {}".format(
                len(candidates)
            )
        )
    stream_name, line_number, raw_line, tokens = candidates[0]
    try:
        raw_size = float(tokens[0])
        native_bandwidth = float(tokens[1])
    except ValueError as error:
        raise BenchmarkError("native result contains invalid numbers") from error
    if not all(math.isfinite(value) for value in (raw_size, native_bandwidth)):
        raise BenchmarkError("native result contains a non-finite number")
    if raw_size <= 0 or native_bandwidth <= 0:
        raise BenchmarkError("native result size and bandwidth must both be positive")

    size_decimals = len(tokens[0].partition(".")[2].split("e")[0].split("E")[0])
    rounding_tolerance = 0.51 * (10 ** -size_decimals)
    bases = {
        "decimal_MB": 1000 ** 2,
        "binary_MiB": 1024 ** 2,
    }
    matches = []
    for basis, divisor in bases.items():
        expected = size_bytes / divisor
        if abs(raw_size - expected) <= rounding_tolerance + expected * 1e-9:
            matches.append((basis, divisor))
    if len(matches) != 1:
        raise BenchmarkError(
            "cannot infer a unique MB unit basis from size token {!r} and input {} bytes; "
            "use a larger unambiguous working set and inspect the native output".format(
                tokens[0], size_bytes
            )
        )
    basis, divisor = matches[0]
    return {
        "stream": stream_name,
        "line_number": line_number,
        "raw_line": raw_line,
        "size_token": tokens[0],
        "bandwidth_token": tokens[1],
        "native_size_value": raw_size,
        "native_bandwidth_value": native_bandwidth,
        "native_bandwidth_label": "MB/s" if basis == "decimal_MB" else "MiB/s",
        "unit_basis": basis,
        "unit_bytes": divisor,
        "gb_per_s": native_bandwidth * divisor / 1000 ** 3,
        "gib_per_s": native_bandwidth * divisor / 1024 ** 3,
        "parallelism_already_aggregated": True,
    }


def run_capture(command, timeout=30):
    """Run a read-only probe with a finite timeout."""
    try:
        completed = subprocess.run(
            list(map(str, command)),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return {
            "returncode": completed.returncode,
            "timed_out": False,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
        }
    except subprocess.TimeoutExpired as error:
        stdout = error.stdout or ""
        stderr = error.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        return {
            "returncode": None,
            "timed_out": True,
            "stdout": stdout,
            "stderr": stderr,
        }
    except OSError as error:
        raise BenchmarkError("cannot execute {}: {}".format(command[0], error)) from error


def run_workload(command, stdout_path, stderr_path, timeout):
    """Run only this benchmark in a new process group; kill the whole group on timeout."""
    started = time.monotonic_ns()
    with stdout_path.open("x", encoding="utf-8") as stdout_file, stderr_path.open(
        "x", encoding="utf-8"
    ) as stderr_file:
        process = None

        def reap_after_kill():
            if process is None:
                return None
            try:
                return process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                return None

        try:
            process = subprocess.Popen(
                list(map(str, command)),
                stdin=subprocess.DEVNULL,
                stdout=stdout_file,
                stderr=stderr_file,
                start_new_session=True,
            )
            timed_out = False
            returncode = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            returncode = reap_after_kill()
        except BaseException:
            # Cover the startup gap after Popen returns but before wait begins.
            # Once wait has reaped the leader, its numeric PID must not be reused
            # as a signal target.
            if process is not None and process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            reap_after_kill()
            raise
    return {
        "returncode": returncode,
        "timed_out": timed_out,
        "wall_time_ms": (time.monotonic_ns() - started) / 1000000,
    }


def prepare_output(path):
    path = Path(path).expanduser()
    if not str(path) or path == Path(path.anchor):
        raise BenchmarkError("a non-root output directory is required")
    try:
        if path.exists() or path.is_symlink():
            raise BenchmarkError("output path already exists; refusing to overwrite: {}".format(path))
        path.mkdir(parents=True, exist_ok=False)
        (path / "logs").mkdir()
    except OSError as error:
        raise BenchmarkError("cannot create output directory {}: {}".format(path, error)) from error
    return path.resolve()


def write_json(path, data):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(str(temporary), str(path))


def save_probe(output, name, probe):
    for stream in ("stdout", "stderr"):
        value = probe.get(stream, "")
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="replace")
        (output / "logs" / "{}.{}.log".format(name, stream)).write_text(
            value, encoding="utf-8"
        )


def format_bytes(value):
    return "{:.2f} GiB".format(value / 1024 ** 3)


def render_summary(result):
    lines = ["# NUMA lmbench 内存带宽预检与实测报告", ""]
    status = result["status"]
    target = result.get("target") or {}
    config = result.get("config") or {}
    node = result.get("node")
    lines.append("- 状态：`{}`".format(status))
    lines.append("- 目标：NUMA node {}".format(node))
    if target:
        lines.append("- 节点 CPU 集合：`{}`".format(target.get("node_cpus", "unknown")))
        lines.append("- 本次可用 CPU 集合：`{}`".format(target.get("usable_cpus", "unknown")))
    if config:
        lines.append(
            "- 配置：P={}，size={}（每进程 {} 字节），N={}，独立轮次={}，操作={}".format(
                config.get("parallelism"),
                config.get("size"),
                config.get("size_bytes"),
                config.get("repetitions"),
                config.get("rounds"),
                ",".join(config.get("operations", [])),
            )
        )
    lines.append("")
    if status == "ready":
        lines.append("预检通过，**未执行压测**；只有显式添加 `--execute` 才会产生负载。")
        memory = result.get("memory_check") or {}
        if memory:
            lines.append(
                "预计 rd/wr 主 buffer 合计至少 {}；目标节点当前 MemFree 为 {}，保留门限为 {}。".format(
                    format_bytes(memory["estimated_buffer_bytes"]),
                    format_bytes(memory["free_bytes"]),
                    format_bytes(memory["reserve_bytes"]),
                )
            )
    elif status == "running":
        lines.append("预检已通过，压测正在执行；当前报告不是最终结果，请等待完成后再读取带宽结论。")
    elif status == "success":
        summary = result["summary"]
        phrases = []
        labels = {"wr": "写", "rd": "读"}
        for operation in config["operations"]:
            item = summary[operation]
            phrases.append(
                "{}带宽观测上限为 **{:.2f} GB/s**".format(
                    labels[operation], item["observed_max_gb_per_s"]
                )
            )
        lines.append(
            "经本次配置实测，NUMA node {}（CPU 集合 `{}`）的 {}。".format(
                node, target["usable_cpus"], "，".join(phrases)
            )
        )
        lines.append("")
        lines.append(
            "这里的“上限”仅是本次并行度、工作集、重复次数和独立轮次范围内的最大观测值；"
            "不是硬件理论峰值，也不能仅凭带宽判断内存硬件是否故障。"
        )
        for operation in config["operations"]:
            item = summary[operation]
            bases = sorted({run["result"]["unit_basis"] for run in result["runs"] if run["operation"] == operation})
            lines.append(
                "- {}：{} 轮有效值 {}；原始单位口径 {}。".format(
                    labels[operation],
                    len(item["round_gb_per_s"]),
                    ", ".join("{:.2f}" for _ in item["round_gb_per_s"]).format(*item["round_gb_per_s"]),
                    ", ".join(bases),
                )
            )
    else:
        lines.append("本次未形成成功带宽结论；请根据错误和原始日志补齐证据，不要使用部分值作为上限。")
    if result.get("planned_commands"):
        lines.extend(["", "## 拟授权完整命令", ""])
        for operation, item in result["planned_commands"].items():
            lines.append("- {}：`{}`".format(operation, item["display"]))
    if result.get("errors"):
        lines.extend(["", "## 错误", ""])
        lines.extend("- {}".format(error) for error in result["errors"])
    if result.get("warnings"):
        lines.extend(["", "## 注意事项", ""])
        lines.extend("- {}".format(warning) for warning in result["warnings"])
    lines.extend(
        [
            "",
            "## 证据边界",
            "",
            "`bw_mem rd/wr` 测量软件可见的数据移动带宽；`numactl` 绑定不是对所有页面 NUMA 本地性的独立验证。"
            "原始 stdout/stderr、完整 argv、返回码和换算口径见 `result.json` 与 `logs/`。",
            "",
        ]
    )
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "Exit codes: 0=ready/success; 1=preflight/workload/parse failure; "
            "2=argument/output error or collision; 3=unknown (reserved); 130=interrupted; 129/143=SIGHUP/SIGTERM."
        ),
    )
    parser.add_argument("--node", type=int, required=True, help="target NUMA node ID, not a CPU range")
    parser.add_argument("--cpus", help="optional subset of the target node's online/allowed CPUs")
    parser.add_argument("--parallelism", type=int, help="bw_mem -P processes; default: usable CPU count")
    parser.add_argument("--size", default="64m", help="per-process working set, binary k/m/g (default: 64m)")
    parser.add_argument("--repetitions", type=int, default=5, help="bw_mem -N internal repetitions (default: 5)")
    parser.add_argument("--rounds", type=int, default=1, help="independent executions per operation (default: 1)")
    parser.add_argument("--operations", default="wr,rd", help="comma-separated wr/rd operations (default: wr,rd)")
    parser.add_argument("--timeout", type=int, default=300, help="seconds per bw_mem process, 1-3600")
    parser.add_argument("--memory-reserve", default="1g", help="node MemFree headroom, binary k/m/g (default: 1g)")
    parser.add_argument("--bw-mem", help="explicit bw_mem executable; recommended when discovery is ambiguous")
    parser.add_argument("--numactl", help="explicit numactl executable")
    parser.add_argument("--output", required=True, help="new output directory; existing content is never overwritten")
    parser.add_argument("--execute", action="store_true", help="explicit authorization to run the bounded workload")
    parser.add_argument("--sysfs-root", default="/sys", help=argparse.SUPPRESS)
    return parser


def _validate_arguments(parser, args):
    if args.cpus is not None and not args.cpus.strip():
        parser.error("--cpus must not be empty when explicitly provided")
    if args.execute and Path(args.sysfs_root) != Path("/sys") and not ALLOW_SYNTHETIC_SYSFS_EXECUTE:
        parser.error("--execute requires real /sys MemFree; synthetic --sysfs-root is test-only")
    if args.node < 0 or args.node > 1024:
        parser.error("--node must be in 0..1024")
    if args.parallelism is not None and not 1 <= args.parallelism <= 1024:
        parser.error("--parallelism must be in 1..1024")
    if not 1 <= args.repetitions <= 100:
        parser.error("--repetitions must be in 1..100")
    if not 1 <= args.rounds <= 10:
        parser.error("--rounds must be in 1..10")
    if not 1 <= args.timeout <= 3600:
        parser.error("--timeout must be in 1..3600")
    operations = args.operations.split(",")
    if not operations or any(item not in ("rd", "wr") for item in operations):
        parser.error("--operations accepts only rd, wr, or wr,rd without duplicates")
    if len(set(operations)) != len(operations):
        parser.error("--operations must not contain duplicates")
    try:
        args.size_bytes = parse_size(args.size, "--size")
        args.reserve_bytes = parse_size(args.memory_reserve, "--memory-reserve")
    except BenchmarkError as error:
        parser.error(str(error))
    if not 1024 ** 2 <= args.size_bytes <= 16 * 1024 ** 3:
        parser.error("--size must be between 1m and 16g per process")
    if args.reserve_bytes > 64 * 1024 ** 3:
        parser.error("--memory-reserve must not exceed 64g")
    args.operations = operations


def _resolve_numactl(explicit):
    candidate = explicit or shutil.which("numactl")
    if not candidate:
        raise BenchmarkError("numactl was not found; install it with separate authorization")
    resolved = _valid_executable(candidate)
    if resolved is None:
        raise BenchmarkError("numactl is not an executable regular file: {}".format(candidate))
    return resolved


def _write_report(output, result):
    write_json(output / "result.json", result)
    (output / "summary.md").write_text(render_summary(result), encoding="utf-8")


def _finish_success(result):
    grouped = {operation: [] for operation in result["config"]["operations"]}
    for run in result["runs"]:
        grouped[run["operation"]].append(run["result"])
    summary = {}
    for operation, values in grouped.items():
        if len(values) != result["config"]["rounds"]:
            raise BenchmarkError("internal result count mismatch for {}".format(operation))
        if len({value["unit_basis"] for value in values}) != 1:
            raise BenchmarkError("unit basis changed between rounds for {}".format(operation))
        gb_values = [value["gb_per_s"] for value in values]
        summary[operation] = {
            "round_gb_per_s": gb_values,
            "observed_max_gb_per_s": max(gb_values),
            "observed_min_gb_per_s": min(gb_values),
            "unit_basis": values[0]["unit_basis"],
            "native_bandwidth_values": [value["native_bandwidth_value"] for value in values],
            "native_bandwidth_label": values[0]["native_bandwidth_label"],
            "semantics": "maximum of independent rounds; -P is already aggregated by bw_mem",
        }
    result["summary"] = summary
    result["status"] = "success"


def refresh_memory_gate(topology, estimated, reserve):
    meminfo_path = Path(topology["sources"]["meminfo"])
    fresh = parse_node_meminfo(read_text(meminfo_path))
    topology["memory"] = fresh
    check = {"estimated_buffer_bytes": estimated, "free_bytes": fresh["free_bytes"],
             "reserve_bytes": reserve, "required_plus_reserve_bytes": estimated + reserve,
             "formula": "P * per-process size + reserve <= target-node MemFree",
             "sampled_before_each_round": True}
    if estimated + reserve > fresh["free_bytes"]:
        raise BenchmarkError("insufficient target-node MemFree: need P*size+reserve={} bytes, free={} bytes; reduce --parallelism/--size or free memory".format(estimated + reserve, fresh["free_bytes"]))
    return check


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    _validate_arguments(parser, args)
    try:
        output = prepare_output(args.output)
    except BenchmarkError as error:
        print("error: {}".format(error), file=sys.stderr)
        return 2

    result = {
        "schema_version": SCHEMA_VERSION,
        "skill": "kptools-numa-lmbench-bandwidth",
        "started_at": utc_now(),
        "mode": "execute" if args.execute else "preflight",
        "status": "running",
        "node": args.node,
        "config": {
            "operations": args.operations,
            "size": args.size,
            "size_bytes": args.size_bytes,
            "repetitions": args.repetitions,
            "rounds": args.rounds,
            "timeout_seconds": args.timeout,
            "parallelism": args.parallelism,
            "memory_reserve": args.memory_reserve,
            "reserve_bytes": args.reserve_bytes,
        },
        "warnings": [
            "Per-process buffers are a lower-bound estimate; runtime overhead is not included.",
            "numactl binding is requested and recorded, but all-page NUMA locality is not independently verified.",
        ],
        "errors": [],
        "runs": [],
        "summary": None,
    }
    exit_code = 1
    def terminated(signum, frame):
        raise BenchmarkTerminated(signum)
    for signum in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(signum, terminated)
    try:
        topology = topology_from_sysfs(args.node, Path(args.sysfs_root), args.cpus)
        result["target"] = topology
        parallelism = args.parallelism or topology["usable_cpu_count"]
        if not 1 <= parallelism <= 1024:
            raise BenchmarkError("default parallelism is outside 1..1024; pass --parallelism explicitly")
        if parallelism > topology["usable_cpu_count"]:
            raise BenchmarkError(
                "parallelism {} exceeds selected usable CPUs {}; reduce -P or select more CPUs".format(
                    parallelism, topology["usable_cpu_count"]
                )
            )
        result["config"]["parallelism"] = parallelism

        numactl = _resolve_numactl(args.numactl)
        result["tools"] = {"numactl": str(numactl)}
        hardware = run_capture([numactl, "-H"])
        save_probe(output, "numactl-hardware", hardware)
        result["numactl_hardware"] = {
            "returncode": hardware["returncode"],
            "timed_out": hardware["timed_out"],
            "stdout_log": "logs/numactl-hardware.stdout.log",
            "stderr_log": "logs/numactl-hardware.stderr.log",
        }
        if hardware["timed_out"] or hardware["returncode"] != 0:
            raise BenchmarkError("numactl -H failed or timed out; see its saved stdout/stderr")
        crosscheck_numactl(topology, hardware["stdout"])

        bw_mem, discovery = discover_bw_mem(args.bw_mem)
        result["tools"]["bw_mem"] = str(bw_mem)
        result["discovery"] = discovery
        estimated = parallelism * args.size_bytes
        result["memory_check"] = refresh_memory_gate(topology, estimated, args.reserve_bytes)

        commands = {
            operation: [
                str(numactl),
                "-C",
                topology["usable_cpus"],
                "-m",
                str(args.node),
                str(bw_mem),
                "-P",
                str(parallelism),
                "-N",
                str(args.repetitions),
                args.size,
                operation,
            ]
            for operation in args.operations
        }
        result["planned_commands"] = {
            operation: {"argv": command, "display": shlex.join(command)}
            for operation, command in commands.items()
        }
        result["status"] = "ready"
        _write_report(output, result)
        if not args.execute:
            print("Preflight passed; no workload executed. Report: {}".format(output / "summary.md"))
            return 0

        usage = run_capture([bw_mem], timeout=10)
        save_probe(output, "bw-mem-usage", usage)
        usage_text = usage["stdout"] + usage["stderr"]
        if isinstance(usage_text, bytes):
            usage_text = usage_text.decode("utf-8", errors="replace")
        result["bw_mem_interface"] = {
            "returncode": usage["returncode"],
            "timed_out": usage["timed_out"],
            "stdout_log": "logs/bw-mem-usage.stdout.log",
            "stderr_log": "logs/bw-mem-usage.stderr.log",
        }
        required_usage_tokens = ("bw_mem", "-P", "-N", "size", "what")
        if usage["timed_out"] or not all(token in usage_text for token in required_usage_tokens):
            raise BenchmarkError(
                "bw_mem did not expose the expected -P/-N/size/what usage interface; "
                "check architecture, installation, and saved probe output"
            )


        result["status"] = "running"
        _write_report(output, result)
        stop = False
        for operation in args.operations:
            if stop:
                break
            for round_number in range(1, args.rounds + 1):
                run = {
                    "operation": operation,
                    "round": round_number,
                    "command": {
                        "argv": commands[operation],
                        "display": shlex.join(commands[operation]),
                    },
                    "stdout_log": "logs/{}-round-{}.stdout.log".format(operation, round_number),
                    "stderr_log": "logs/{}-round-{}.stderr.log".format(operation, round_number),
                }
                result["memory_check"] = refresh_memory_gate(topology, estimated, args.reserve_bytes)
                run["memory_check"] = dict(result["memory_check"])
                result["runs"].append(run)
                stdout_path = output / run["stdout_log"]
                stderr_path = output / run["stderr_log"]
                execution = run_workload(commands[operation], stdout_path, stderr_path, args.timeout)
                run.update(execution)
                if execution["timed_out"] or execution["returncode"] != 0:
                    result["errors"].append(
                        "{} round {} failed: returncode={}, timed_out={}".format(
                            operation, round_number, execution["returncode"], execution["timed_out"]
                        )
                    )
                    result["status"] = "failed"
                    stop = True
                    _write_report(output, result)
                    break
                try:
                    run["result"] = parse_result_output(
                        stdout_path.read_text(encoding="utf-8", errors="replace"),
                        stderr_path.read_text(encoding="utf-8", errors="replace"),
                        args.size_bytes,
                    )
                except BenchmarkError as error:
                    result["errors"].append("{} round {} parse failed: {}".format(operation, round_number, error))
                    result["status"] = "failed"
                    stop = True
                    _write_report(output, result)
                    break
                _write_report(output, result)
        if result["errors"]:
            result["status"] = "failed"
        else:
            _finish_success(result)
        exit_code = 0 if result["status"] == "success" else 1
    except BenchmarkTerminated as error:
        result["errors"].append("interrupted by {}; the current benchmark process group was killed".format(error))
        result["status"] = "failed"
        exit_code = 128 + error.signum
    except KeyboardInterrupt:
        result["errors"].append("interrupted; the current benchmark process group was killed")
        result["status"] = "failed"
        exit_code = 130
    except BenchmarkError as error:
        result["errors"].append(str(error))
        result["status"] = "failed"
        exit_code = 1
    except OSError as error:
        result["errors"].append("local output or execution error: {}".format(error))
        result["status"] = "failed"
        exit_code = 2
    finally:
        result["finished_at"] = utc_now()
        _write_report(output, result)
    print("Report: {}".format(output / "summary.md"))
    for error in result["errors"]:
        print("error: {}".format(error), file=sys.stderr)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
