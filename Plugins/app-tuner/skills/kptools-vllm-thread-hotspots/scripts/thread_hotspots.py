#!/usr/bin/env python3
"""Extract vLLM focus-thread hotspots from a perf.data file.

perf record captures samples from every thread that runs on the sampled CPUs
(or in the sampled process).  This tool discovers the TIDs of the requested
threads, filters perf report to those TIDs, and recalculates percentages
relative to the filtered samples.

Outputs:
  hotspot_functions.txt  perf report --sort symbol, no call graph
  hotspot_libs.txt       perf report --sort dso, no call graph
  flamegraph.svg         optional, generated from the unfiltered perf.data
  manifest.json          discovery, matching, commands and degradations
"""

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

SCHEMA_VERSION = 1
SKILL = "kptools-vllm-thread-hotspots"

DEFAULT_THREADS = [
    "vllm",
    "vllm_enginecor",
    "vllm_dpcoordin",
    "vllm_worker*",
    "acl_thread",
    "release_thread",
    "rt_recycle*",
]


def normalize_comm(name):
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def validate_patterns(patterns):
    """Only a trailing '*' is supported; reject other wildcard positions."""
    bad = [p for p in patterns if "*" in p[:-1]]
    return bad


def match_comm(pattern, comm):
    raw = pattern.strip()
    prefix = raw.endswith("*")
    needle = normalize_comm(raw[:-1] if prefix else raw)
    haystack = normalize_comm(comm)
    if not needle:
        return False
    return haystack.startswith(needle) if prefix else haystack == needle


def run(cmd, **kwargs):
    return subprocess.run(cmd, capture_output=True, encoding="utf-8",
                          errors="replace", **kwargs)


def discover(perf_data, pid_filter=None):
    """Stream ``perf script`` output instead of buffering it in memory.

    ``perf script -F comm,pid,tid`` prints the comm first (right aligned) and
    the pid/tid pair as a single ``<pid>/<tid>`` token afterwards.  The order
    of the -F list does not change that layout, so parse from the right.
    """
    cmd = ["perf", "script", "-i", str(perf_data), "-F", "comm,pid,tid"]
    comm_to_tids = {}
    comm_counts = {}
    with tempfile.TemporaryFile("w+t", encoding="utf-8") as errf:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=errf, encoding="utf-8",
                                errors="replace")
        assert proc.stdout is not None
        for line in proc.stdout:
            stripped = line.rstrip("\n")
            if not stripped.strip():
                continue
            try:
                comm, pidtid = stripped.rsplit(None, 1)
            except ValueError:
                continue
            if "/" not in pidtid:
                continue
            pid_s, tid_s = pidtid.split("/", 1)
            if not pid_s.isdigit() or not tid_s.isdigit():
                continue
            if pid_filter is not None and int(pid_s) != pid_filter:
                continue
            comm = comm.strip()
            comm_to_tids.setdefault(comm, set()).add(int(tid_s))
            comm_counts[comm] = comm_counts.get(comm, 0) + 1
        proc.wait()
        if proc.returncode != 0:
            errf.seek(0)
            return None, errf.read().strip() or "perf script 失败", cmd
    return (comm_to_tids, comm_counts), None, cmd


def match_threads(requested, comm_to_tids):
    matched = {}
    unmatched = []
    for pattern in requested:
        tids = set()
        comms = []
        for comm, discovered in comm_to_tids.items():
            if match_comm(pattern, comm):
                tids.update(discovered)
                comms.append(comm)
        if tids:
            matched[pattern] = {"tids": sorted(tids), "comms": sorted(comms)}
        else:
            unmatched.append(pattern)
    all_tids = sorted({tid for info in matched.values() for tid in info["tids"]})
    return matched, unmatched, all_tids


def report_cmd(perf_data, tids, sort_key):
    return [
        "perf", "report", "-i", str(perf_data),
        "--tid", ",".join(str(tid) for tid in tids),
        "-g", "none", "--no-children",
        "--percentage", "relative",
        "--sort", sort_key,
        "--stdio",
    ]


def write_report(cmd, out_path):
    proc = run(cmd)
    if proc.returncode != 0:
        return False, proc.stderr.strip() or proc.stdout.strip(), cmd
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(proc.stdout, encoding="utf-8")
    return True, "", cmd


def script_cmd(path):
    if path.suffix == ".pl" and shutil.which("perl"):
        return ["perl", str(path)]
    return [str(path)]


def make_flamegraph(perf_data, flamegraph_dir, out_path):
    stackcollapse = Path(flamegraph_dir) / "stackcollapse-perf.pl"
    flamegraph = Path(flamegraph_dir) / "flamegraph.pl"
    if not stackcollapse.is_file() or not flamegraph.is_file():
        return False, f"FlameGraph 目录缺少 stackcollapse-perf.pl / flamegraph.pl: {flamegraph_dir}"

    def run_step(cmd, stdin=None, stdout=None):
        return subprocess.run(cmd, stdin=stdin, stdout=stdout,
                              stderr=subprocess.PIPE, encoding="utf-8",
                              errors="replace")

    with tempfile.TemporaryFile("w+t", encoding="utf-8") as raw:
        p1 = run_step(["perf", "script", "-i", str(perf_data)], stdout=raw)
        if p1.returncode != 0:
            return False, f"perf script 失败: {p1.stderr.strip()}"
        raw.seek(0)
        with tempfile.TemporaryFile("w+t", encoding="utf-8") as collapsed:
            p2 = run_step(script_cmd(stackcollapse), stdin=raw, stdout=collapsed)
            if p2.returncode != 0:
                return False, f"stackcollapse-perf.pl 失败: {p2.stderr.strip()}"
            collapsed.seek(0)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with out_path.open("w", encoding="utf-8") as out:
                p3 = run_step(script_cmd(flamegraph), stdin=collapsed, stdout=out)
            if p3.returncode != 0:
                try:
                    out_path.unlink()
                except OSError:
                    pass
                return False, f"flamegraph.pl 失败: {p3.stderr.strip()}"
    return True, ""

def write_manifest(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Extract vLLM focus-thread hotspots from perf.data"
    )
    parser.add_argument("perf_data", help="perf.data captured with call stacks (-g)")
    parser.add_argument("-o", "--out-dir", default=None, help="output dir (default: <perf.data dir>/thread-hotspots)")
    parser.add_argument("--threads", default=",".join(DEFAULT_THREADS),
                        help="comma-separated thread name patterns; * is a prefix wildcard")
    parser.add_argument("--tid", default=None, help="explicit comma-separated TIDs (skip name matching)")
    parser.add_argument("--pid", type=int, default=None, help="only discover threads from this PID")
    parser.add_argument("--flamegraph-dir", default=None,
                        help="FlameGraph dir containing stackcollapse-perf.pl and flamegraph.pl")
    args = parser.parse_args(argv)

    perf_data = Path(args.perf_data)
    if not perf_data.is_file():
        print(f"ERROR: perf.data not found: {perf_data}", file=sys.stderr)
        return 2
    if not shutil.which("perf"):
        print("ERROR: perf not installed", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir) if args.out_dir else perf_data.parent / "thread-hotspots"
    if out_dir.is_symlink():
        print(f"ERROR: 输出目录是符号链接，拒绝写入: {out_dir}", file=sys.stderr)
        return 2
    if out_dir.exists() and not out_dir.is_dir():
        print(f"ERROR: 输出路径已存在且不是目录: {out_dir}", file=sys.stderr)
        return 2
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in ("hotspot_functions.txt", "hotspot_libs.txt", "flamegraph.svg"):
        try:
            (out_dir / stale).unlink()
        except FileNotFoundError:
            pass
    manifest_path = out_dir / "manifest.json"
    requested = [x.strip() for x in args.threads.split(",") if x.strip()]
    bad_patterns = validate_patterns(requested)
    if bad_patterns:
        print("ERROR: '*' 仅支持作为后缀通配: " + ", ".join(bad_patterns), file=sys.stderr)
        return 2
    degradations = []

    discovered, discover_err, discover_cmd = discover(perf_data, args.pid)
    if discovered is None:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "skill": SKILL,
            "status": "failed",
            "perf_data": str(perf_data),
            "requested_threads": requested,
            "error": discover_err,
            "command": shlex.join(discover_cmd),
        }
        write_manifest(manifest_path, payload)
        print(f"ERROR: perf script failed: {discover_err}", file=sys.stderr)
        return 2

    comm_to_tids, comm_counts = discovered
    mixed = sorted(
        tid for tids in comm_to_tids.values() for tid in tids
        if sum(1 for vals in comm_to_tids.values() if tid in vals) > 1
    )
    if mixed:
        degradations.append(
            "同一 TID 在录制期间对应多个 comm（TID 复用或线程改名），样本可能混合: "
            + ",".join(str(t) for t in mixed))
    if args.tid:
        try:
            explicit = sorted({int(x) for x in args.tid.split(",") if x.strip()})
        except ValueError:
            print("ERROR: --tid must be a comma-separated integer list", file=sys.stderr)
            return 2
        discovered_tids = {tid for vals in comm_to_tids.values() for tid in vals}
        valid = [tid for tid in explicit if tid in discovered_tids]
        missing = [tid for tid in explicit if tid not in discovered_tids]
        if not valid:
            payload = {
                "schema_version": SCHEMA_VERSION,
                "skill": SKILL,
                "status": "failed",
                "perf_data": str(perf_data),
                "requested_threads": requested,
                "requested_tids": explicit,
                "discovered_comms": {k: sorted(v) for k, v in sorted(comm_to_tids.items())},
                "error": "指定的 TID 均不在 perf.data 样本中",
                "command": shlex.join(discover_cmd),
            }
            write_manifest(manifest_path, payload)
            print("ERROR: --tid 指定的 TID 均不在 perf.data 样本中: "
                  + ",".join(str(t) for t in explicit), file=sys.stderr)
            print("已发现的 comm/tid：", file=sys.stderr)
            for comm, tids_found in sorted(comm_to_tids.items()):
                print(f"  {comm}: {','.join(str(t) for t in sorted(tids_found))}", file=sys.stderr)
            return 3
        if missing:
            degradations.append("--tid 中不存在于样本的 TID: " + ",".join(str(t) for t in missing))
        matched = {"explicit": {"tids": valid, "comms": []}}
        unmatched = []
        tids = valid
    else:
        matched, unmatched, tids = match_threads(requested, comm_to_tids)

    payload = {
        "schema_version": SCHEMA_VERSION,
        "skill": SKILL,
        "status": "ok",
        "perf_data": str(perf_data),
        "out_dir": str(out_dir),
        "requested_threads": requested,
        "matched": matched,
        "unmatched_threads": unmatched,
        "tids": tids,
        "discovered_comms": {k: sorted(v) for k, v in sorted(comm_to_tids.items())},
        "discover_command": shlex.join(discover_cmd),
        "outputs": {},
        "commands": {},
        "degradations": degradations,
    }

    if not tids:
        payload["status"] = "failed"
        payload["error"] = "没有匹配到目标线程"
        write_manifest(manifest_path, payload)
        print("ERROR: 没有匹配到目标线程。已发现的 comm/tid：", file=sys.stderr)
        for comm, tids_found in sorted(comm_to_tids.items()):
            print(f"  {comm}: {','.join(str(t) for t in sorted(tids_found))}", file=sys.stderr)
        print("提示：用 --threads 指定线程名（支持 * 前缀通配），或 --tid 直接指定 TID", file=sys.stderr)
        return 3

    if unmatched:
        degradations.append("未匹配的线程模式: " + ", ".join(unmatched))

    functions_path = out_dir / "hotspot_functions.txt"
    libs_path = out_dir / "hotspot_libs.txt"
    for key, sort_key, out_path in (
        ("functions", "symbol", functions_path),
        ("libs", "dso", libs_path),
    ):
        cmd = report_cmd(perf_data, tids, sort_key)
        ok, err, used_cmd = write_report(cmd, out_path)
        if not ok:
            first_err = err
            # Only fall back when perf itself rejects the option, not on every
            # failure (corrupt data, ENOSPC, symbol errors, ...).
            if re.search(r"unknown option|invalid option|unrecognized option|Usage:", err, re.I):
                fallback = [part for part in cmd if part not in ("--percentage", "relative")]
                ok, err, used_cmd = write_report(fallback, out_path)
                if ok:
                    degradations.append(
                        f"{key}: perf 不支持 --percentage relative，已回退为默认占比"
                        f"（原始错误: {first_err}）")
            else:
                degradations.append(f"{key}: perf report 失败: {first_err}")
                err = first_err
        payload["commands"][key] = shlex.join(used_cmd)
        if ok:
            payload["outputs"][key] = str(out_path)
        else:
            payload["status"] = "partial" if payload["status"] == "ok" else payload["status"]
            if not any(d.startswith(f"{key}: perf report 失败") for d in degradations):
                degradations.append(f"{key}: perf report 失败: {err}")

    if args.flamegraph_dir:
        svg_path = out_dir / "flamegraph.svg"
        ok, err = make_flamegraph(perf_data, args.flamegraph_dir, svg_path)
        if ok:
            payload["outputs"]["flamegraph"] = str(svg_path)
        else:
            degradations.append(f"flamegraph: {err}")
    else:
        degradations.append("flamegraph: 未指定 --flamegraph-dir，跳过（火焰图不过滤线程）")

    write_manifest(manifest_path, payload)
    for key in ("functions", "libs"):
        if payload["outputs"].get(key):
            print(f"{key}: {payload['outputs'][key]}")
    if payload["outputs"].get("flamegraph"):
        print(f"flamegraph: {payload['outputs']['flamegraph']}")
    print(f"manifest: {manifest_path}")
    print(f"matched TIDs: {','.join(str(t) for t in tids)}")
    return 0 if payload["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
