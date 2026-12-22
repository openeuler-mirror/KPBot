#!/usr/bin/env python3
"""Manage isolated Git worktree slots, stateful config/OS/HW snapshots, and exclusive Kunpeng physical core / NUMA leases."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from typing import Any


KUNPENG_PARTS = {
    "0xd01": "Kunpeng-920 (TSV110)",
    "0xd02": "Kunpeng-920-Lite",
    "0xd03": "Kunpeng-0xd03",
    "0xd06": "Kunpeng-0xd06",
}


CRYPTO_FEATURE_FLAGS = ("aes", "pmull", "sha1", "sha2", "sha512", "sha3", "sm3", "sm4")
FEATURE_TO_ISA_TAGS: tuple[tuple[str, str], ...] = (
    ("sve", "sve"),
    ("sve2", "sve2"),
    ("sme", "sme"),
    ("atomics", "lse"),
    ("aes", "aes"),
    ("pmull", "pmull"),
    ("sha1", "sha1"),
    ("sha2", "sha2"),
    ("sha512", "sha512"),
    ("sha3", "sha3"),
    ("sm3", "sm3"),
    ("sm4", "sm4"),
    ("svebitperm", "sve2-bitperm"),
    ("sveaes", "sve2-aes"),
    ("svepmull", "sve2-pmull"),
    ("svesha3", "sve2-sha3"),
    ("svesm4", "sve2-sm4"),
    ("crc32", "crc32"),
    ("asimddp", "dotprod"),
    ("dotprod", "dotprod"),
    ("bf16", "bf16"),
    ("i8mm", "i8mm"),
)


def extract_isa_from_features(arch: str, features: list[str]) -> list[str]:
    """Normalize `/proc/cpuinfo` Features tokens into canonical Kunpeng/ARM64 ISA tags."""
    feat_set = {f.strip().lower() for f in features if f.strip()}
    isa: list[str] = []
    if arch in ("aarch64", "arm64"):
        isa.append("neon")
    if any(cf in feat_set for cf in CRYPTO_FEATURE_FLAGS):
        isa.append("ce")
    for flag, tag in FEATURE_TO_ISA_TAGS:
        if flag in feat_set and tag not in isa:
            isa.append(tag)
    return isa


def resolve_run_dir(run_dir_arg: Path | str, project_hint: Path | None = None) -> Path:
    """Resolve explicit `--run-dir` or `auto`/`latest` via `<project>/.kpbot/evo-runs/latest.json`."""
    raw = str(run_dir_arg).strip()
    if raw.lower() in ("auto", "latest"):
        anchors: list[Path] = []
        if project_hint is not None:
            p_res = Path(project_hint).resolve()
            anchors.extend([p_res, *p_res.parents])
        cwd = Path.cwd().resolve()
        anchors.extend([cwd, *cwd.parents])
        seen: set[Path] = set()
        for base in anchors:
            if base in seen:
                continue
            seen.add(base)
            ptr = base / ".kpbot" / "evo-runs" / "latest.json"
            if ptr.is_file():
                doc = json.loads(ptr.read_text(encoding="utf-8"))
                target = Path(str(doc["run_dir"])).resolve()
                if target.is_dir():
                    return target
        raise FileNotFoundError(
            "cannot resolve --run-dir auto: no .kpbot/evo-runs/latest.json found in current or parent directories"
        )
    return Path(raw).resolve()


def detect_machine_fingerprint() -> dict[str, Any]:
    """Collect CPU implementer/part, ISA features, and NUMA topology without external deps."""
    arch = platform.machine().lower()
    os_name = platform.system().lower()
    cpu_implementer = None
    cpu_part = None
    features: list[str] = []
    numa_nodes: dict[str, str] = {}

    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        text = cpuinfo.read_text(encoding="utf-8", errors="replace")
        m_impl = re.search(r"^CPU implementer\s*:\s*(0x[0-9a-fA-F]+)", text, re.M)
        m_part = re.search(r"^CPU part\s*:\s*(0x[0-9a-fA-F]+)", text, re.M)
        m_feat = re.search(r"^(?:Features|flags)\s*:\s*(.+)$", text, re.M)
        if m_impl:
            cpu_implementer = m_impl.group(1).lower()
        if m_part:
            cpu_part = m_part.group(1).lower()
        if m_feat:
            features = sorted(set(m_feat.group(1).strip().lower().split()))

    sys_nodes = Path("/sys/devices/system/node")
    if sys_nodes.is_dir():
        for node_dir in sorted(sys_nodes.glob("node[0-9]*")):
            cpulist = node_dir / "cpulist"
            if cpulist.is_file():
                numa_nodes[node_dir.name] = cpulist.read_text(encoding="utf-8").strip()

    isa = extract_isa_from_features(arch, features)

    cpu_count = os.cpu_count() or 1
    is_kunpeng = cpu_implementer == "0x48" or (cpu_part in KUNPENG_PARTS)
    return {
        "os": os_name,
        "arch": "aarch64" if arch in ("aarch64", "arm64") else arch,
        "cpu_count": cpu_count,
        "cpu_implementer": cpu_implementer,
        "cpu_part": cpu_part,
        "kunpeng_model": KUNPENG_PARTS.get(cpu_part or "", "generic-arm64" if arch in ("aarch64", "arm64") else arch),
        "is_kunpeng": is_kunpeng,
        "isa": isa,
        "numa_nodes": numa_nodes or {"node0": f"0-{max(0, cpu_count - 1)}"},
        "loadavg_1m": round(os.getloadavg()[0], 3) if hasattr(os, "getloadavg") else None,
    }


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def parse_core_range(spec: str) -> list[int]:
    cores: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo_s, hi_s = part.split("-", 1)
            lo, hi = int(lo_s), int(hi_s)
            if lo < 0 or hi < lo:
                raise ValueError(f"invalid core range: {part}")
            cores.update(range(lo, hi + 1))
        else:
            val = int(part)
            if val < 0:
                raise ValueError(f"invalid core index: {val}")
            cores.add(val)
    if not cores:
        raise ValueError("empty core specification")
    return sorted(cores)


def _select_numa_for_cores(cores: list[int], numa_nodes: dict[str, str]) -> str | None:
    req = set(cores)
    for node_name, cpulist in numa_nodes.items():
        try:
            node_cores = set(parse_core_range(cpulist))
        except ValueError:
            continue
        if req.issubset(node_cores):
            return node_name.replace("node", "")
    return None


class ExclusiveLease:
    """File-locked physical core lease ensuring zero benchmark contention across slots and concurrent runs."""

    def __init__(self, lease_dir: Path, host_lease_dir: Path | None = None) -> None:
        self.lease_dir = Path(lease_dir).resolve()
        self.lease_dir.mkdir(parents=True, exist_ok=True)
        self.lock_file = self.lease_dir / "hardware_lease.lock"
        self.state_file = self.lease_dir / "hardware_lease.json"
        if host_lease_dir is not None:
            self.host_lease_dir = Path(host_lease_dir).resolve()
        else:
            env_dir = os.environ.get("KPBOT_EVO_HOST_LEASE_DIR")
            self.host_lease_dir = (
                Path(env_dir).resolve()
                if env_dir
                else (Path(tempfile.gettempdir()) / "kpbot-evo-host-leases").resolve()
            )
        self.host_lease_dir.mkdir(parents=True, exist_ok=True)
        self._fd: int | None = None
        self._host_fds: list[int] = []

    def _acquire_lock_file(self, path: Path, deadline: float, label: str) -> int:
        fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return fd
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"timed out waiting for exclusive lease ({label})")
                    time.sleep(0.05)
        except Exception:
            os.close(fd)
            raise

    def acquire(
        self,
        owner: str,
        cores: str,
        timeout_sec: float = 300.0,
        ttl_sec: int = 1800,
        stateful: bool = False,
    ) -> dict[str, Any]:
        parsed_cores = parse_core_range(cores)
        deadline = time.monotonic() + max(0.1, timeout_sec)
        host_lock_names = [f"core_{c}.lock" for c in sorted(set(parsed_cores))]
        if stateful:
            host_lock_names.append("stateful_host.lock")

        acquired_host_fds: list[int] = []
        fd: int | None = None
        try:
            for lname in host_lock_names:
                acquired_host_fds.append(self._acquire_lock_file(self.host_lease_dir / lname, deadline, f"host:{lname}"))
            fd = self._acquire_lock_file(self.lock_file, deadline, cores)

            now = time.time()
            if self.state_file.is_file():
                try:
                    cur = json.loads(self.state_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    cur = {}
                holder_pid = int(cur.get("pid") or 0)
                expires_at = float(cur.get("expires_at") or 0)
                if cur.get("active") and holder_pid != os.getpid() and _pid_alive(holder_pid) and now < expires_at:
                    raise RuntimeError(
                        f"lease actively held by owner={cur.get('owner')} pid={holder_pid} cores={cur.get('cores')}"
                    )

            hw = detect_machine_fingerprint()
            numa_id = _select_numa_for_cores(parsed_cores, hw.get("numa_nodes") or {})
            record = {
                "active": True,
                "owner": owner,
                "pid": os.getpid(),
                "cores": cores,
                "core_list": parsed_cores,
                "stateful": bool(stateful),
                "host_lease_dir": str(self.host_lease_dir),
                "numa_node": numa_id,
                "acquired_at": now,
                "expires_at": now + ttl_sec,
                "loadavg_at_acquire": hw.get("loadavg_1m"),
            }
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp.replace(self.state_file)
            self._fd = fd
            self._host_fds = acquired_host_fds
            return record
        except Exception:
            if fd is not None:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
                os.close(fd)
            for hfd in reversed(acquired_host_fds):
                try:
                    fcntl.flock(hfd, fcntl.LOCK_UN)
                except OSError:
                    pass
                os.close(hfd)
            raise

    def release(self, owner: str | None = None) -> dict[str, Any]:
        record: dict[str, Any] = {"active": False, "released_at": time.time()}
        if self.state_file.is_file():
            try:
                cur = json.loads(self.state_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cur = {}
            if owner and cur.get("active") and cur.get("owner") not in (owner, None):
                holder_pid = int(cur.get("pid") or 0)
                if _pid_alive(holder_pid):
                    raise RuntimeError(f"cannot release lease owned by {cur.get('owner')} (pid {holder_pid})")
            cur["active"] = False
            cur["released_at"] = time.time()
            record = cur
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp.replace(self.state_file)
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None
        for hfd in reversed(self._host_fds):
            try:
                fcntl.flock(hfd, fcntl.LOCK_UN)
            finally:
                os.close(hfd)
        self._host_fds = []
        return record


def run_owned_command(
    command: str,
    cwd: Path,
    cores: str | None = None,
    numa_node: str | None = None,
    timeout_sec: int = 600,
    env_overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Execute command in its own process group with optional taskset/numactl pinning and clean kill on timeout."""
    wrapped_cmd = command
    pin_prefix: list[str] = []
    if platform.system().lower() == "linux" and cores:
        if numa_node is not None and shutil.which("numactl"):
            pin_prefix = ["numactl", f"--physcpubind={cores}", f"--membind={numa_node}"]
        elif shutil.which("taskset"):
            pin_prefix = ["taskset", "-c", cores]

    env = dict(os.environ)
    if env_overrides:
        env.update(env_overrides)

    shell_argv = [*pin_prefix, "bash", "-lc", wrapped_cmd] if pin_prefix else ["bash", "-lc", wrapped_cmd]
    started = time.monotonic()
    proc = subprocess.Popen(
        shell_argv,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            time.sleep(0.2)
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            try:
                proc.kill()
            except OSError:
                pass
        stdout, stderr = proc.communicate()

    elapsed = round(time.monotonic() - started, 4)
    return {
        "command": command,
        "pinned_with": " ".join(pin_prefix) if pin_prefix else None,
        "exit_code": -124 if timed_out else proc.returncode,
        "timed_out": timed_out,
        "duration_sec": elapsed,
        "stdout": stdout,
        "stderr": stderr,
    }


def _archive_slot_evidence(slot_path: Path, run_dir: Path) -> list[str]:
    """Preserve any `.evo_*`, `tier2*`, `tier3*`, or `*.patch` evidence before removing/resetting a slot worktree."""
    if not slot_path.is_dir():
        return []
    candidates: list[Path] = []
    for sub in (slot_path, slot_path / ".evo_student"):
        if not sub.is_dir():
            continue
        for p in sorted(sub.iterdir()):
            if not p.is_file():
                continue
            if (
                p.name.startswith((".evo_", "tier2", "tier3"))
                or p.suffix == ".patch"
                or (p.suffix == ".json" and ("tier" in p.name or "audit" in p.name or "eval" in p.name))
            ):
                candidates.append(p)
    if not candidates:
        return []

    stamp = int(time.time() * 1000)
    arch_dir = Path(run_dir).resolve() / "artifacts" / f"archived_{slot_path.name}_{stamp}"
    arch_dir.mkdir(parents=True, exist_ok=True)
    archived: list[str] = []
    for src in candidates:
        rel_tag = f"student_{src.name}" if src.parent.name == ".evo_student" else src.name
        dst = arch_dir / rel_tag
        shutil.copy2(src, dst)
        archived.append(str(dst))
    return archived


def prepare_worktree_slots(
    repo_root: Path,
    run_dir: Path,
    parent_sha: str,
    slots: int = 2,
    prefix: str = "slot",
    force: bool = False,
) -> list[dict[str, Any]]:
    """Create clean detached git worktrees anchored at parent_sha without destroying active slots unless force=True."""
    if slots < 1 or slots > 8:
        raise ValueError("slots must be between 1 and 8")
    clean_prefix = re.sub(r"[^A-Za-z0-9_.-]+", "_", prefix.strip()) or "slot"
    repo_root = Path(repo_root).resolve()
    run_dir_res = Path(run_dir).resolve()
    wt_root = run_dir_res / "worktrees"
    wt_root.mkdir(parents=True, exist_ok=True)
    created: list[dict[str, Any]] = []

    next_idx = 0
    for count in range(slots):
        if force:
            idx = count
            slot_id = f"{clean_prefix}_{idx}"
            slot_path = wt_root / slot_id
            archived_files: list[str] = []
            if slot_path.exists():
                archived_files = _archive_slot_evidence(slot_path, run_dir_res)
                subprocess.run(
                    ["git", "-C", str(repo_root), "worktree", "remove", "--force", str(slot_path)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if slot_path.exists():
                    shutil.rmtree(slot_path)
        else:
            archived_files = []
            while (wt_root / f"{clean_prefix}_{next_idx}").exists():
                next_idx += 1
            slot_id = f"{clean_prefix}_{next_idx}"
            slot_path = wt_root / slot_id
            next_idx += 1

        res = subprocess.run(
            ["git", "-C", str(repo_root), "worktree", "add", "--detach", str(slot_path), parent_sha],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"failed to create worktree {slot_id}: {res.stderr.strip()}")
        entry: dict[str, Any] = {"slot_id": slot_id, "path": str(slot_path), "parent_sha": parent_sha}
        if archived_files:
            entry["archived_evidence"] = archived_files
        created.append(entry)
    return created


def cleanup_worktree_slots(repo_root: Path, run_dir: Path) -> list[str]:
    repo_root = Path(repo_root).resolve()
    run_dir_res = Path(run_dir).resolve()
    wt_root = run_dir_res / "worktrees"
    removed: list[str] = []
    if not wt_root.is_dir():
        return removed
    for slot_path in sorted(p for p in wt_root.iterdir() if p.is_dir()):
        _archive_slot_evidence(slot_path, run_dir_res)
        subprocess.run(
            ["git", "-C", str(repo_root), "worktree", "remove", "--force", str(slot_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if slot_path.exists():
            shutil.rmtree(slot_path)
        removed.append(slot_path.name)
    subprocess.run(["git", "-C", str(repo_root), "worktree", "prune"], capture_output=True, check=False)
    return removed


def _read_sysctl(key: str) -> str | None:
    proc_path = Path("/proc/sys") / key.replace(".", "/")
    if proc_path.is_file():
        return proc_path.read_text(encoding="utf-8", errors="replace").strip()
    if shutil.which("sysctl"):
        res = subprocess.run(["sysctl", "-n", key], capture_output=True, text=True, check=False)
        if res.returncode == 0:
            return res.stdout.strip()
    return None


def capture_state_snapshot(
    run_dir: Path,
    snapshot_id: str,
    spec: dict[str, Any],
    allow_shell_cmds: bool = False,
) -> dict[str, Any]:
    """Capture transactional config/OS/HW/env snapshot before applying stateful tuning candidates."""
    snap_root = Path(run_dir).resolve() / "snapshots"
    files_backup_dir = snap_root / f"{snapshot_id}_files"
    files_backup_dir.mkdir(parents=True, exist_ok=True)

    captured_files: list[dict[str, Any]] = []
    for idx, f_str in enumerate(spec.get("files") or []):
        fp = Path(f_str).resolve()
        entry: dict[str, Any] = {"path": str(fp), "exists": fp.is_file()}
        if fp.is_file():
            raw = fp.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            b_path = files_backup_dir / f"{idx}_{fp.name}.bak"
            b_path.write_bytes(raw)
            entry.update({"sha256": sha, "mode": fp.stat().st_mode & 0o777, "backup_path": str(b_path)})
        captured_files.append(entry)

    captured_sysctls: dict[str, str | None] = {}
    for key in spec.get("sysctls") or []:
        captured_sysctls[str(key)] = _read_sysctl(str(key))

    captured_sysfs: dict[str, str | None] = {}
    for sp_str in spec.get("sysfs") or []:
        sp = Path(sp_str)
        captured_sysfs[str(sp)] = sp.read_text(encoding="utf-8", errors="replace").strip() if sp.is_file() else None

    captured_probes: list[dict[str, Any]] = []
    for probe in spec.get("probes") or []:
        if not allow_shell_cmds:
            raise PermissionError("snapshot spec contains shell probes; pass --allow-shell-cmds after reviewing spec")
        name = str(probe["name"])
        cmd = str(probe["read_cmd"])
        res = subprocess.run(["/bin/sh", "-c", cmd], capture_output=True, text=True, check=False, timeout=30)
        captured_probes.append(
            {
                "name": name,
                "read_cmd": cmd,
                "value": res.stdout.strip(),
                "exit_code": res.returncode,
                "restore_cmd": probe.get("restore_cmd"),
            }
        )

    canonical = json.dumps(
        {
            "files": [{"path": f["path"], "exists": f["exists"], "sha256": f.get("sha256")} for f in captured_files],
            "sysctls": captured_sysctls,
            "sysfs": captured_sysfs,
            "probes": [{"name": p["name"], "value": p["value"]} for p in captured_probes],
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    snap_sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    doc = {
        "schema_version": 1,
        "snapshot_id": snapshot_id,
        "snapshot_sha256": snap_sha,
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "files": captured_files,
        "sysctls": captured_sysctls,
        "sysfs": captured_sysfs,
        "probes": captured_probes,
        "rollback_cmds": list(spec.get("rollback_cmds") or []),
    }
    snap_file = snap_root / f"{snapshot_id}.json"
    snap_file.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    doc["snapshot_path"] = str(snap_file)
    return doc


def restore_and_verify_snapshot(
    snapshot_path: Path,
    verify_only: bool = False,
    allow_shell_cmds: bool = False,
) -> dict[str, Any]:
    """Atomically roll back config/OS/HW mutations and verify zero state drift against captured snapshot."""
    doc = json.loads(Path(snapshot_path).read_text(encoding="utf-8"))
    actions_run: list[str] = []
    errors: list[str] = []

    if not verify_only:
        for f in doc.get("files") or []:
            fp = Path(f["path"])
            if f.get("exists"):
                b_path = Path(f["backup_path"])
                fp.parent.mkdir(parents=True, exist_ok=True)
                tmp = fp.with_suffix(fp.suffix + ".evo_restore_tmp")
                shutil.copy2(b_path, tmp)
                if "mode" in f:
                    os.chmod(tmp, int(f["mode"]))
                tmp.replace(fp)
                actions_run.append(f"restored_file:{fp}")
            elif fp.exists():
                fp.unlink()
                actions_run.append(f"removed_new_file:{fp}")

        for key, expected in (doc.get("sysctls") or {}).items():
            if expected is not None and _read_sysctl(key) != expected:
                res = subprocess.run(["sysctl", "-w", f"{key}={expected}"], capture_output=True, text=True, check=False)
                if res.returncode != 0:
                    errors.append(f"sysctl restore failed for {key}: {res.stderr.strip()}")
                else:
                    actions_run.append(f"restored_sysctl:{key}")

        for sp_str, expected in (doc.get("sysfs") or {}).items():
            sp = Path(sp_str)
            if expected is not None and sp.is_file():
                cur = sp.read_text(encoding="utf-8", errors="replace").strip()
                # Handle sysfs bracketed selectors like "[always] madvise never" -> write selected token
                target_val = expected
                m_sel = re.search(r"\[([^\]]+)\]", expected)
                if m_sel:
                    target_val = m_sel.group(1)
                if cur != expected:
                    try:
                        sp.write_text(target_val + "\n", encoding="utf-8")
                        actions_run.append(f"restored_sysfs:{sp}")
                    except OSError as exc:
                        errors.append(f"sysfs restore failed for {sp}: {exc}")

        for probe in doc.get("probes") or []:
            if probe.get("restore_cmd"):
                if not allow_shell_cmds:
                    errors.append(f"probe restore_cmd blocked without --allow-shell-cmds ({probe['name']})")
                    continue
                res = subprocess.run(["/bin/sh", "-c", str(probe["restore_cmd"])], capture_output=True, text=True, check=False, timeout=60)
                if res.returncode != 0:
                    errors.append(f"probe restore_cmd failed ({probe['name']}): {res.stderr.strip()}")
                else:
                    actions_run.append(f"probe_restore:{probe['name']}")

        for cmd in doc.get("rollback_cmds") or []:
            if not allow_shell_cmds:
                errors.append(f"rollback_cmd blocked without --allow-shell-cmds ({cmd})")
                continue
            res = subprocess.run(["/bin/sh", "-c", str(cmd)], capture_output=True, text=True, check=False, timeout=120)
            if res.returncode != 0:
                errors.append(f"rollback_cmd failed ({cmd}): {res.stderr.strip()}")
            else:
                actions_run.append(f"rollback_cmd:{cmd}")

    # Zero-drift readback verification
    drifts: list[dict[str, Any]] = []
    for f in doc.get("files") or []:
        fp = Path(f["path"])
        if f.get("exists"):
            if not fp.is_file():
                drifts.append({"kind": "file", "target": str(fp), "expected": f.get("sha256"), "actual": "MISSING"})
            else:
                cur_sha = hashlib.sha256(fp.read_bytes()).hexdigest()
                if cur_sha != f.get("sha256"):
                    drifts.append({"kind": "file", "target": str(fp), "expected": f.get("sha256"), "actual": cur_sha})
        elif fp.exists():
            drifts.append({"kind": "file", "target": str(fp), "expected": "ABSENT", "actual": "EXISTS"})

    for key, expected in (doc.get("sysctls") or {}).items():
        if expected is not None:
            cur = _read_sysctl(key)
            if cur != expected:
                drifts.append({"kind": "sysctl", "target": key, "expected": expected, "actual": cur})

    for sp_str, expected in (doc.get("sysfs") or {}).items():
        if expected is not None:
            sp = Path(sp_str)
            cur = sp.read_text(encoding="utf-8", errors="replace").strip() if sp.is_file() else None
            if cur != expected:
                drifts.append({"kind": "sysfs", "target": sp_str, "expected": expected, "actual": cur})

    for probe in doc.get("probes") or []:
        if not allow_shell_cmds:
            errors.append(f"probe read_cmd verification blocked without --allow-shell-cmds ({probe['name']})")
            continue
        res = subprocess.run(["/bin/sh", "-c", str(probe["read_cmd"])], capture_output=True, text=True, check=False, timeout=30)
        cur_val = res.stdout.strip()
        if cur_val != probe.get("value"):
            drifts.append({"kind": "probe", "target": probe["name"], "expected": probe.get("value"), "actual": cur_val})

    return {
        "snapshot_id": doc.get("snapshot_id"),
        "snapshot_sha256": doc.get("snapshot_sha256"),
        "verify_only": verify_only,
        "actions_run": actions_run,
        "errors": errors,
        "drift_free": len(drifts) == 0 and len(errors) == 0,
        "drift_count": len(drifts),
        "drifts": drifts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="subcmd", required=True)

    sub.add_parser("fingerprint", help="Print JSON hardware/Kunpeng/NUMA fingerprint")

    p_prep = sub.add_parser("prepare-slots", help="Create detached git worktrees for concurrent candidate slots")
    p_prep.add_argument("--repo", required=True, type=Path)
    p_prep.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")
    p_prep.add_argument("--parent-sha", required=True)
    p_prep.add_argument("--slots", type=int, default=2)
    p_prep.add_argument("--prefix", default="slot", help="Worktree directory prefix (e.g. r1_explore, r1_student)")
    p_prep.add_argument("--force", action="store_true", help="Archive evidence and recreate existing prefix_0..N-1 slots instead of allocating next unused indices")

    p_clean = sub.add_parser("cleanup-slots", help="Remove temporary slot worktrees")
    p_clean.add_argument("--repo", required=True, type=Path)
    p_clean.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")

    p_run = sub.add_parser("run-exclusive", help="Acquire exclusive physical core lease and run a command")
    p_run.add_argument("--lease-dir", required=True, type=Path)
    p_run.add_argument("--owner", required=True)
    p_run.add_argument("--cores", default="0")
    p_run.add_argument("--cwd", type=Path, default=Path("."))
    p_run.add_argument("--timeout", type=int, default=600)
    p_run.add_argument("--cmd", required=True)

    p_snap = sub.add_parser("capture-snapshot", help="Capture config/OS/HW state snapshot for transactional tuning")
    p_snap.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")
    p_snap.add_argument("--snapshot-id", required=True)
    p_snap.add_argument("--spec-json", type=Path, help="Optional JSON spec listing files, sysctls, sysfs, probes, rollback_cmds")
    p_snap.add_argument("--file", action="append", default=[], help="Config file path to back up and track")
    p_snap.add_argument("--sysctl", action="append", default=[], help="Kernel sysctl key to snapshot")
    p_snap.add_argument("--sysfs", action="append", default=[], help="Sysfs/procfs knob path to snapshot")
    p_snap.add_argument("--rollback-cmd", action="append", default=[], help="Command to run during snapshot restore")
    p_snap.add_argument("--allow-shell-cmds", action="store_true", help="Explicitly authorize shell probe/rollback commands from reviewed spec")

    p_rest = sub.add_parser("restore-snapshot", help="Restore a captured snapshot and verify zero state drift")
    p_rest.add_argument("--snapshot", required=True, type=Path)
    p_rest.add_argument("--verify-only", action="store_true", help="Only check for drift without mutating state")
    p_rest.add_argument("--allow-shell-cmds", action="store_true", help="Explicitly authorize shell probe/rollback commands from snapshot")

    args = parser.parse_args(argv)
    try:
        if args.subcmd == "fingerprint":
            print(json.dumps(detect_machine_fingerprint(), ensure_ascii=False, indent=2))
            return 0
        if args.subcmd == "prepare-slots":
            rdir = resolve_run_dir(args.run_dir, project_hint=args.repo)
            slots = prepare_worktree_slots(
                args.repo, rdir, args.parent_sha, args.slots, prefix=args.prefix, force=args.force
            )
            print(json.dumps({"slots": slots}, ensure_ascii=False, indent=2))
            return 0
        if args.subcmd == "cleanup-slots":
            rdir = resolve_run_dir(args.run_dir, project_hint=args.repo)
            removed = cleanup_worktree_slots(args.repo, rdir)
            print(json.dumps({"removed": removed}, ensure_ascii=False, indent=2))
            return 0
        if args.subcmd == "capture-snapshot":
            rdir = resolve_run_dir(args.run_dir)
            spec: dict[str, Any] = {}
            if args.spec_json and args.spec_json.is_file():
                spec = json.loads(args.spec_json.read_text(encoding="utf-8"))
            spec.setdefault("files", []).extend(args.file)
            spec.setdefault("sysctls", []).extend(args.sysctl)
            spec.setdefault("sysfs", []).extend(args.sysfs)
            spec.setdefault("rollback_cmds", []).extend(args.rollback_cmd)
            snap = capture_state_snapshot(rdir, args.snapshot_id, spec, allow_shell_cmds=args.allow_shell_cmds)
            print(json.dumps(snap, ensure_ascii=False, indent=2))
            return 0
        if args.subcmd == "restore-snapshot":
            rep = restore_and_verify_snapshot(
                args.snapshot, verify_only=args.verify_only, allow_shell_cmds=args.allow_shell_cmds
            )
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0 if rep["drift_free"] else 2
        if args.subcmd == "run-exclusive":
            lease = ExclusiveLease(args.lease_dir)
            rec = lease.acquire(owner=args.owner, cores=args.cores)
            try:
                result = run_owned_command(
                    command=args.cmd,
                    cwd=args.cwd,
                    cores=args.cores,
                    numa_node=rec.get("numa_node"),
                    timeout_sec=args.timeout,
                )
            finally:
                lease.release(owner=args.owner)
            print(json.dumps({"lease": rec, "execution": result}, ensure_ascii=False, indent=2))
            return 0 if result["exit_code"] == 0 else 1
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
