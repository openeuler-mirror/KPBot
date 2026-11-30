import fcntl
import json
import os
import threading
import time
from pathlib import Path

try:
    import kperf  # libkperf python binding; unavailable -> probe disabled, never break serving
except Exception:  # pragma: no cover - depends on deployment
    kperf = None

DEFAULT_OUT_DIR = os.path.join(os.path.expanduser("~"), ".cache", "vllm_topdown")

# Raw PMU event codes for the Kunpeng 920G TopDown L1 method.
TOPDOWN92_EVENTS = {
    "CPU_CYCLES": "r0011",
    "INST_RETIRED": "r0008",
    "IF_FETCH_BUBBLE": "r1f21",
    "INST_SPEC": "r001b",
}

_ACTIVE_PROBE = None


def _open_nofollow(path, flags, mode=0o644):
    """打开文件时拒绝跟随符号链接（共享输出目录防截断/覆写任意文件）。"""
    flags |= getattr(os, "O_CLOEXEC", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    return os.open(path, flags | nofollow, mode)


class KperfTopDownProbe:
    """COUNTING-mode kperf probe with explicit begin()/end() windows."""

    def __init__(self, out_dir=None, events=None):
        self.out_dir = Path(
            out_dir or os.environ.get("VLLM_ASCEND_TOPDOWN_DIR", DEFAULT_OUT_DIR)
        )
        env_events = os.environ.get("VLLM_ASCEND_TOPDOWN_EVENTS")
        if events:
            self.events = list(events)
        elif env_events:
            self.events = [e.strip() for e in env_events.split(",") if e.strip()]
        else:
            self.events = list(TOPDOWN92_EVENTS.values())
        self.tag = f"pid{os.getpid()}"
        self.pd = -1
        self._lock = threading.Lock()
        self._fd = None
        self._idx = 0
        # 启动 warmup 请求产生的窗口被丢弃(all 模式默认 2; decode16 模式默认 0)
        self._skip = int(os.environ.get("VLLM_ASCEND_TOPDOWN_SKIP", "2"))
        self._skipped = 0
        self._begin_ts = None
        self._window_num_tokens = None
        self._io_error = False
        self.session = os.environ.get("VLLM_ASCEND_TOPDOWN_SESSION") or None
        self._session_reused = False

    @classmethod
    def from_env(cls):
        """Create+start the probe unless disabled. Returns None on failure."""
        global _ACTIVE_PROBE
        if os.environ.get("VLLM_ASCEND_TOPDOWN", "1") == "0":
            return None
        if _ACTIVE_PROBE is not None:
            return _ACTIVE_PROBE
        mode = os.environ.get("VLLM_ASCEND_TOPDOWN_MODE", "all").strip().lower()
        probe = None
        try:
            if mode == "decode16":
                from vllm_ascend.worker.kperf_topdown_decode16 import (
                    KperfTopDownDecode16Probe,
                )
                probe = KperfTopDownDecode16Probe()
            else:
                probe = cls()
            probe.start()
        except Exception as exc:  # never break the serving process
            # 兜底清理：确保失败时已 enable 的 perf 计数器被关闭，避免残留“存在税”。
            if probe is not None:
                try:
                    probe.stop()
                except Exception:
                    pass
            print(f"[kperf-topdown] disabled: {exc}", flush=True)
            return None
        print(
            f"[kperf-topdown] enabled: pid={os.getpid()} mode={mode} "
            f"events={probe.events} out={probe.out_dir}",
            flush=True,
        )
        _ACTIVE_PROBE = probe
        return probe

    # ---- lifecycle -----------------------------------------------------
    def start(self):
        if kperf is None:
            raise RuntimeError("libkperf/python binding not available")
        # 先完成所有可能失败的 I/O（mkdir / .session / JSONL），再开 PMU 计数器。
        # 否则一旦后续 I/O 失败，已 enable 的 perf 事件会残留在进程全部线程上，
        # 使 serving 在日志显示 "disabled" 的情况下仍全程承担 ~20ms/step 存在税。
        self.out_dir.mkdir(parents=True, exist_ok=True)
        if not self.session:
            self.session = self._session_from_dir()
            if self._session_reused:
                print(
                    "[kperf-topdown] WARN: 复用已有 .session，同一输出目录的多次采集"
                    "将被视为同一批次；如需按批次区分请为每次采集显式设置 "
                    "VLLM_ASCEND_TOPDOWN_SESSION（或清理输出目录后重采）",
                    flush=True,
                )
        jsonl = self.out_dir / f"topdown_{self.tag}.jsonl"
        # O_NOFOLLOW：共享目录里被预置同名符号链接时拒绝跟随，避免写穿任意文件。
        self._fd = os.fdopen(
            _open_nofollow(jsonl, os.O_WRONLY | os.O_CREAT | os.O_TRUNC), "w", buffering=1)
        kwargs = {"evtList": self.events, "pidList": [os.getpid()]}
        if hasattr(kperf, "EvtAttr"):  # older libkperf has no grouping API
            kwargs["evtAttr"] = [kperf.EvtAttr(groupId=1) for _ in self.events]
        try:
            self.pd = kperf.open(kperf.PmuTaskType.COUNTING, kperf.PmuAttr(**kwargs))
            if self.pd == -1:
                raise RuntimeError(f"kperf.open failed: {kperf.error()}")
            kperf.enable(self.pd)
            self._drain()  # drop anything counted before the first window
        except Exception:
            # open 成功但 enable/_drain 失败：必须 close（disable 不够）释放 perf fd；
            # 同时关闭已打开的 JSONL，避免 fd 泄漏。
            self._cleanup_pmu_locked()
            if self._fd is not None:
                try:
                    self._fd.close()
                except Exception:
                    pass
                self._fd = None
            raise
        return self

    def _cleanup_pmu_locked(self):
        """关闭 PMU/perf fd（调用方需保证并发安全；启动期与错误路径使用）。"""
        if self.pd == -1 or kperf is None:
            return
        try:
            kperf.disable(self.pd)
        except Exception:
            pass
        try:
            kperf.close(self.pd)
        except Exception:
            pass
        self.pd = -1

    def _session_from_dir(self) -> str:
        """All ranks sharing an output dir share one capture-session id.

        用 flock 串行化“读-若空则写”：避免多 rank 并发启动时读到尚未写入的
        0 字节 .session 而各自回退到进程私有 id（含 pid），导致 parse --all
        把同批其它 rank 当成旧 session 丢弃。
        """
        path = self.out_dir / ".session"
        session = time.strftime("%Y%m%d-%H%M%S") + "-%d" % os.getpid()
        # O_NOFOLLOW：`.session` 若被预置为符号链接，open 直接失败(ELLOP)，回退到本进程
        # 私有 session，绝不跟随链接去 truncate/write 目标文件（防共享目录数据破坏）。
        try:
            fd = _open_nofollow(path, os.O_RDWR | os.O_CREAT)
        except OSError:
            return session
        try:
            st = os.fstat(fd)
            # 只认本用户拥有的普通文件；他人预置的普通文件不采纳、也不截断覆写。
            if st.st_uid != os.getuid():
                return session
            fcntl.flock(fd, fcntl.LOCK_EX)
            os.lseek(fd, 0, os.SEEK_SET)
            data = os.read(fd, 4096).decode("utf-8", "replace").strip()
            if data:
                self._session_reused = True
                return data
            os.lseek(fd, 0, os.SEEK_SET)
            os.truncate(fd, 0)
            os.write(fd, (session + "\n").encode("utf-8"))
            return session
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(fd)

    def _drain(self) -> dict:
        """Read current window and reset counters (COUNTING mode resets)."""
        counts: dict = {}
        data = kperf.read(self.pd)
        for d in data.iter:
            counts[d.evt] = counts.get(d.evt, 0) + d.count
        return counts

    # ---- window --------------------------------------------------------
    def begin(self, num_tokens=None):
        """Start a window: discard counts accumulated so far."""
        if self.pd == -1:
            return
        with self._lock:
            try:
                self._drain()
            except Exception as exc:  # never break the serving request
                self._disable_locked("begin", exc)
                return
            self._begin_ts = time.perf_counter()
            self._window_num_tokens = num_tokens

    def end(self, phase: str = "forward", num_tokens=None):
        """Close the window and append one JSONL record."""
        if self.pd == -1:
            return
        with self._lock:
            try:
                counts = self._drain()
                if num_tokens is None:
                    num_tokens = self._window_num_tokens
                self._window_num_tokens = None
                self._write_record(phase, num_tokens, counts)
            except Exception as exc:  # e.g. ENOSPC on JSONL write: disable, do not raise
                self._disable_locked("end", exc)

    def _disable_locked(self, where, exc):
        """Disable the probe after a read/write error; caller holds the lock."""
        if not self._io_error:
            self._io_error = True
            print(f"[kperf-topdown] disabled after {where} error: {exc}", flush=True)
        if self._fd is not None:
            try:
                self._fd.close()
            except Exception:
                pass
            self._fd = None
        # perf 事件必须 close 释放 fd；仅 disable 仍会保留存在税（overhead-findings.md）。
        self._cleanup_pmu_locked()

    def _write_record(self, phase, num_tokens, counts):
        """Warmup-skip + JSONL append. Caller must hold ``self._lock``."""
        if self._skipped < self._skip:
            self._skipped += 1
            if self._skipped == self._skip:
                print(
                    f"[kperf-topdown] dropped {self._skip} warmup window(s), "
                    f"recording from now on",
                    flush=True,
                )
            return
        elapsed_ms = None
        if self._begin_ts is not None:
            elapsed_ms = (time.perf_counter() - self._begin_ts) * 1000.0
            self._begin_ts = None
        rec = {
            "idx": self._idx,
            "session": self.session,
            "phase": phase,
            "num_tokens": num_tokens,
            "elapsed_ms": elapsed_ms,
            "counts": counts,
        }
        self._idx += 1
        self._fd.write(json.dumps(rec) + "\n")

    def stop(self):
        if self.pd != -1:
            kperf.disable(self.pd)
            kperf.close(self.pd)
            self.pd = -1
        if self._fd:
            self._fd.close()
            self._fd = None
