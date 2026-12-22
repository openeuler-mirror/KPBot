#!/usr/bin/env python3
"""Shared target & hardware resource lease guard for Kunpeng RSI optimization runs.

Generalizes EAT's shared-GPU guard to Kunpeng service & code optimization topologies:
  1. Hardware & NUMA inspection (`inspect`):
     - Detects CPU architecture, core count, ARM CPU part ID.
     - Parses NUMA topology (`numactl -H` or `/sys/devices/system/node/node*`), explicitly
       flagging memoryless NUMA nodes (`size_mb == 0` with CPUs present) so CPU affinity
       and memory binding are never conflated.
     - Detects Ascend NPUs (`npu-smi info`), NVIDIA GPUs (`nvidia-smi`), AMD GPUs (`rocm-smi`).
  2. Target Exclusive / Shared-Read Window Lease (`acquire`, `release`, `status`, `run-locked`):
     - Enforces P0-1 & P0-3 single-coordinator rule: mutations, benchmarks, and official
       Harness evaluations on a shared target instance acquire an OS-backed file lock (`fcntl`)
       plus an auditable lease receipt (`<lock_dir>/<target_id>.lease.json`).
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run_probe(cmd: list[str], timeout_sec: float = 5.0) -> tuple[int, str]:
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec)
        return cp.returncode, (cp.stdout or "").strip()
    except Exception:
        return 127, ""


def inspect_numa_topology() -> dict[str, Any]:
    nodes: list[dict[str, Any]] = []
    memoryless_cpu_nodes: list[int] = []

    sys_node_root = Path("/sys/devices/system/node")
    if sys_node_root.is_dir():
        for nd in sorted(sys_node_root.glob("node[0-9]*"), key=lambda p: int(p.name[4:])):
            nid = int(nd.name[4:])
            cpulist = ""
            mem_mb: int | None = None
            try:
                if (nd / "cpulist").is_file():
                    cpulist = (nd / "cpulist").read_text(encoding="utf-8").strip()
                if (nd / "meminfo").is_file():
                    for line in (nd / "meminfo").read_text(encoding="utf-8").splitlines():
                        m = re.search(r"MemTotal:\s+(\d+)\s+kB", line)
                        if m:
                            mem_mb = int(m.group(1)) // 1024
                            break
            except OSError:
                pass
            is_memoryless = bool(cpulist) and (mem_mb is not None and mem_mb == 0)
            if is_memoryless:
                memoryless_cpu_nodes.append(nid)
            nodes.append(
                {
                    "node_id": nid,
                    "cpulist": cpulist,
                    "mem_total_mb": mem_mb,
                    "memoryless_with_cpus": is_memoryless,
                }
            )
    elif shutil.which("numactl"):
        rc, out = _run_probe(["numactl", "-H"])
        if rc == 0 and out:
            cpus_by_node: dict[int, str] = {}
            mem_by_node: dict[int, int] = {}
            for line in out.splitlines():
                mc = re.match(r"node\s+(\d+)\s+cpus:\s*(.*)", line)
                if mc:
                    cpus_by_node[int(mc.group(1))] = mc.group(2).strip()
                ms = re.match(r"node\s+(\d+)\s+size:\s*(\d+)\s*MB", line)
                if ms:
                    mem_by_node[int(ms.group(1))] = int(ms.group(2))
            for nid in sorted(set(cpus_by_node) | set(mem_by_node)):
                cpulist = cpus_by_node.get(nid, "")
                mem_mb = mem_by_node.get(nid)
                is_memoryless = bool(cpulist) and (mem_mb is not None and mem_mb == 0)
                if is_memoryless:
                    memoryless_cpu_nodes.append(nid)
                nodes.append(
                    {
                        "node_id": nid,
                        "cpulist": cpulist,
                        "mem_total_mb": mem_mb,
                        "memoryless_with_cpus": is_memoryless,
                    }
                )

    return {
        "node_count": len(nodes),
        "nodes": nodes,
        "memoryless_cpu_nodes": memoryless_cpu_nodes,
        "binding_advisory": (
            f"Detected memoryless CPU NUMA node(s) {memoryless_cpu_nodes}: separate CPU affinity from memory binding (avoid cpuset-mems on 0-MB nodes)."
            if memoryless_cpu_nodes
            else "All detected NUMA nodes carry local memory (or single-node topology)."
        ),
    }


def inspect_accelerators() -> dict[str, Any]:
    acc: dict[str, Any] = {"ascend_npu": [], "nvidia_gpu": [], "amd_gpu": []}
    if shutil.which("npu-smi"):
        rc, out = _run_probe(["npu-smi", "info", "-l"])
        if rc == 0 and out:
            for m in re.finditer(r"NPU ID\s*:\s*(\d+)", out):
                acc["ascend_npu"].append({"id": int(m.group(1))})
    if shutil.which("nvidia-smi"):
        rc, out = _run_probe(
            ["nvidia-smi", "--query-gpu=index,name,memory.used,utilization.gpu", "--format=csv,noheader,nounits"]
        )
        if rc == 0 and out:
            for line in out.splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 4 and parts[0].isdigit():
                    acc["nvidia_gpu"].append(
                        {
                            "id": int(parts[0]),
                            "name": parts[1],
                            "memory_used_mb": int(parts[2]) if parts[2].isdigit() else parts[2],
                            "util_pct": int(parts[3]) if parts[3].isdigit() else parts[3],
                        }
                    )
    if shutil.which("rocm-smi"):
        rc, out = _run_probe(["rocm-smi", "--showuse", "--json"])
        if rc == 0 and out:
            try:
                parsed = json.loads(out)
                for k, v in sorted(parsed.items()):
                    if k.startswith("card"):
                        acc["amd_gpu"].append({"id": k, "info": v})
            except Exception:
                pass
    return acc


def inspect_perf_capabilities() -> dict[str, Any]:
    paranoid: int | None = None
    p_file = Path("/proc/sys/kernel/perf_event_paranoid")
    if p_file.is_file():
        try:
            paranoid = int(p_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            paranoid = None
    perf_bin = shutil.which("perf")
    spe_devices = sorted(p.name for p in Path("/sys/bus/event_source/devices").glob("arm_spe_*")) if Path("/sys/bus/event_source/devices").is_dir() else []
    if paranoid is not None and paranoid >= 2:
        advisory = (
            f"perf_event_paranoid={paranoid} (>=2): system-wide perf (-a/-C) requires root/CAP_PERFMON; "
            "use per-process profiling (`perf stat/record -- <cmd>` or `-p <pid>`)."
        )
    elif paranoid is not None:
        advisory = f"perf_event_paranoid={paranoid}: per-process and CPU-scoped perf available."
    else:
        advisory = "Non-Linux or /proc/sys/kernel/perf_event_paranoid unavailable."
    return {
        "perf_bin": perf_bin,
        "perf_event_paranoid": paranoid,
        "system_wide_perf_likely_blocked": bool(paranoid is not None and paranoid >= 2 and getattr(os, "geteuid", lambda: 1)() != 0),
        "arm_spe_devices": spe_devices,
        "perf_scope_advisory": advisory,
    }


def _read_proc_cpu_ticks() -> dict[int, tuple[int, int]]:
    stat_path = Path("/proc/stat")
    if not stat_path.is_file():
        return {}
    out: dict[int, tuple[int, int]] = {}
    try:
        for line in stat_path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"^cpu(\d+)\s+(.+)$", line)
            if not m:
                continue
            cid = int(m.group(1))
            parts = [int(x) for x in m.group(2).split()[:8] if x.isdigit()]
            if len(parts) >= 4:
                idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
                total = sum(parts)
                out[cid] = (idle, total)
    except OSError:
        return {}
    return out


def _expand_cpulist(cpulist: str) -> set[int]:
    cpus: set[int] = set()
    for seg in cpulist.split(","):
        seg = seg.strip()
        if not seg:
            continue
        if "-" in seg:
            a, _, b = seg.partition("-")
            if a.isdigit() and b.isdigit():
                cpus.update(range(int(a), int(b) + 1))
        elif seg.isdigit():
            cpus.add(int(seg))
    return cpus


def recommend_idle_pin_core(numa_info: dict[str, Any]) -> dict[str, Any]:
    """Sample /proc/stat over 50ms to recommend a low-utilization CPU core (preferring non-zero core on memory-carrying NUMA node)."""
    t1 = _read_proc_cpu_ticks()
    if not t1:
        return {"recommended_pin_core": None, "sample_method": "unavailable"}
    time.sleep(0.05)
    t2 = _read_proc_cpu_ticks()

    mem_node_cpus: set[int] = set()
    for n in numa_info.get("nodes") or []:
        if not n.get("memoryless_with_cpus") and n.get("cpulist"):
            mem_node_cpus |= _expand_cpulist(str(n["cpulist"]))

    candidates: list[tuple[float, int, int]] = []
    busy_cores: list[int] = []
    for cid, (idle1, tot1) in t1.items():
        if cid not in t2:
            continue
        idle2, tot2 = t2[cid]
        dt = tot2 - tot1
        di = idle2 - idle1
        util = 0.0 if dt <= 0 else max(0.0, min(100.0, (1.0 - di / dt) * 100.0))
        if util >= 50.0:
            busy_cores.append(cid)
        # Prefer: lowest util, on memory-carrying NUMA node, non-zero core (avoid IRQ-heavy core 0)
        in_mem_rank = 0 if (not mem_node_cpus or cid in mem_node_cpus) else 1
        zero_rank = 1 if cid == 0 else 0
        candidates.append((round(util, 1), in_mem_rank, zero_rank * 100000 + cid))

    if not candidates:
        return {"recommended_pin_core": None, "sample_method": "proc_stat_empty"}
    candidates.sort()
    best_util, _, encoded_cid = candidates[0]
    best_core = encoded_cid % 100000
    return {
        "recommended_pin_core": best_core,
        "recommended_core_util_pct": best_util,
        "busy_cores_over_50pct": sorted(busy_cores)[:16],
        "sample_method": "proc_stat_50ms",
    }


def inspect_host(workdir: Path | None = None) -> dict[str, Any]:
    cpu_part = None
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        try:
            for line in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
                if "CPU part" in line and ":" in line:
                    cpu_part = line.partition(":")[2].strip()
                    break
        except OSError:
            pass

    target_dir = (workdir or Path.cwd()).resolve()
    free_gb = None
    try:
        usage = shutil.disk_usage(target_dir)
        free_gb = round(usage.free / (1024**3), 2)
    except OSError:
        pass

    numa = inspect_numa_topology()
    perf_caps = inspect_perf_capabilities()
    pin_info = recommend_idle_pin_core(numa)

    return {
        "timestamp": now_iso(),
        "hostname": platform.node(),
        "system": platform.system(),
        "machine": platform.machine(),
        "cpu_cores": os.cpu_count() or 1,
        "arm_cpu_part": cpu_part,
        "numa": numa,
        "accelerators": inspect_accelerators(),
        "perf": perf_caps,
        "pin_core_recommendation": pin_info,
        "workdir": str(target_dir),
        "workdir_free_gb": free_gb,
    }


def _sanitize_target_id(target_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", target_id.strip()) or "default_target"


def resolve_shared_lock_dir(
    project_dir: Path | None = None,
    run_dir: Path | None = None,
    explicit_lock_dir: Path | None = None,
) -> Path:
    """Resolve target-scoped lock directory shared across runs (supports KPBOT_RSI_LOCK_DIR override)."""
    if explicit_lock_dir is not None:
        return explicit_lock_dir.resolve()
    env_dir = os.environ.get("KPBOT_RSI_LOCK_DIR")
    if env_dir and env_dir.strip():
        return Path(env_dir.strip()).expanduser().resolve()
    if project_dir is not None:
        return (project_dir.resolve() / ".kpbot" / "rsi" / "locks")
    if run_dir is not None:
        return (run_dir.resolve() / "locks")
    return Path.cwd() / ".kpbot" / "rsi" / "locks"


class TargetLease:
    """File-lock + JSON metadata lease coordinating shared target experiments and official evals."""

    def __init__(
        self,
        lock_dir: Path,
        target_id: str = "default_target",
        owner: str = "harness",
        mode: str = "exclusive",
        ttl_seconds: int = 3600,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.lock_dir = lock_dir
        self.target_id = _sanitize_target_id(target_id)
        self.owner = owner
        self.mode = mode if mode in ("exclusive", "shared_read") else "exclusive"
        self.ttl_seconds = ttl_seconds
        self.metadata = metadata or {}
        self.lock_path = self.lock_dir / f"{self.target_id}.lock"
        self.lease_path = self.lock_dir / f"{self.target_id}.lease.json"
        self._fd: int | None = None

    def acquire(self, timeout_seconds: float = 30.0) -> dict[str, Any]:
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        flag = fcntl.LOCK_EX if self.mode == "exclusive" else fcntl.LOCK_SH
        deadline = time.monotonic() + max(timeout_seconds, 0.0)
        while True:
            try:
                fcntl.flock(fd, flag | fcntl.LOCK_NB)
                self._fd = fd
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    os.close(fd)
                    holder = self.read_current_lease()
                    ttl_note = ""
                    if isinstance(holder, dict) and holder.get("expires_epoch") is not None:
                        if float(holder["expires_epoch"]) < time.time():
                            ttl_note = " [TTL_EXPIRED: holder process may be hung]"
                    raise TimeoutError(
                        f"Timed out acquiring {self.mode} lease on '{self.target_id}' after {timeout_seconds}s{ttl_note}; current holder: {holder}"
                    )
                time.sleep(0.1)

        receipt = {
            "target_id": self.target_id,
            "owner": self.owner,
            "mode": self.mode,
            "pid": os.getpid(),
            "acquired_at": now_iso(),
            "expires_epoch": round(time.time() + self.ttl_seconds, 3),
            "metadata": self.metadata,
        }
        if self.mode == "exclusive":
            self.lease_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return receipt

    def release(self) -> None:
        if self._fd is not None:
            try:
                if self.mode == "exclusive" and self.lease_path.is_file():
                    self.lease_path.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None

    def read_current_lease(self) -> dict[str, Any] | None:
        if not self.lease_path.is_file():
            return None
        try:
            return json.loads(self.lease_path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def inspect_lease(self, cleanup_stale: bool = False) -> dict[str, Any]:
        """Inspect flock state and evaluate lease TTL expiration explicitly."""
        cur = self.read_current_lease()
        active = False
        if self.lock_path.is_file():
            fd = os.open(str(self.lock_path), os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(fd, fcntl.LOCK_UN)
            except BlockingIOError:
                active = True
            finally:
                os.close(fd)

        now_ts = time.time()
        expires_epoch = float(cur["expires_epoch"]) if isinstance(cur, dict) and cur.get("expires_epoch") is not None else None
        remaining_s = round(expires_epoch - now_ts, 3) if expires_epoch is not None else None
        ttl_expired = bool(expires_epoch is not None and expires_epoch < now_ts)

        if active and ttl_expired:
            status = "active_ttl_expired"
        elif active:
            status = "active"
        elif cur is not None:
            status = "stale_unlocked"
            if cleanup_stale:
                self.lease_path.unlink(missing_ok=True)
                cur = None
                status = "unlocked"
        else:
            status = "unlocked"

        return {
            "target_id": self.target_id,
            "lock_dir": str(self.lock_dir),
            "locked": active,
            "status": status,
            "ttl_expired": ttl_expired,
            "remaining_seconds": remaining_s,
            "lease": cur,
        }

    def __enter__(self) -> dict[str, Any]:
        return self.acquire()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect", help="Inspect host CPU, NUMA (including memoryless nodes), and accelerators")
    p_ins.add_argument("--workdir", type=Path, default=None)

    p_st = sub.add_parser("lease-status", help="Inspect current lease state for a target")
    p_st.add_argument("--lock-dir", type=Path, required=True)
    p_st.add_argument("--target-id", default="default_target")

    p_run = sub.add_parser("run-locked", help="Execute a command under an exclusive or shared_read target lease")
    p_run.add_argument("--lock-dir", type=Path, required=True)
    p_run.add_argument("--target-id", default="default_target")
    p_run.add_argument("--owner", default="agent")
    p_run.add_argument("--mode", choices=("exclusive", "shared_read"), default="exclusive")
    p_run.add_argument("--timeout", type=float, default=60.0, help="Max seconds to wait for lease")
    p_run.add_argument("command", nargs=argparse.REMAINDER, help="Command after '--'")

    args = parser.parse_args(argv)

    if args.cmd == "inspect":
        sys.stdout.write(json.dumps(inspect_host(args.workdir), ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "lease-status":
        lease = TargetLease(args.lock_dir, args.target_id)
        sys.stdout.write(json.dumps(lease.inspect_lease(cleanup_stale=False), ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "run-locked":
        cmd = list(args.command)
        if cmd and cmd[0] == "--":
            cmd = cmd[1:]
        if not cmd:
            print("run-locked requires a command after '--'", file=sys.stderr)
            return 64
        lease = TargetLease(args.lock_dir, args.target_id, owner=args.owner, mode=args.mode)
        try:
            lease.acquire(timeout_seconds=args.timeout)
        except TimeoutError as exc:
            print(json.dumps({"ok": False, "error": "lease_timeout", "message": str(exc)}), file=sys.stderr)
            return 75
        try:
            cp = subprocess.run(cmd)
            return cp.returncode
        finally:
            lease.release()

    return 64


if __name__ == "__main__":
    sys.exit(main())
