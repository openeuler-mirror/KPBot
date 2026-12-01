import os
import time

from vllm_ascend.worker.kperf_topdown import KperfTopDownProbe


class KperfTopDownDecode16Probe(KperfTopDownProbe):
    """Read-interval gated probe: records only num_tokens == decode_tokens.

    Selected via VLLM_ASCEND_TOPDOWN_MODE=decode16.
    VLLM_ASCEND_TOPDOWN_DECODE_TOK=<n> (default 16): gate token count.
    VLLM_ASCEND_TOPDOWN_SAMPLE_EVERY=<n> (default 16): measure only every
    n-th decode window; set to 1 for v2 (all windows) behaviour.
    """

    def __init__(self, out_dir=None, events=None):
        super().__init__(out_dir=out_dir, events=events)
        self.decode_tokens = int(
            os.environ.get("VLLM_ASCEND_TOPDOWN_DECODE_TOK", "16"))
        self.sample_every = max(1, int(
            os.environ.get("VLLM_ASCEND_TOPDOWN_SAMPLE_EVERY", "16")))
        # warmup 请求极小(num_tokens 1..8)永不命中门控, 故默认不丢窗
        if os.environ.get("VLLM_ASCEND_TOPDOWN_SKIP") is None:
            self._skip = 0
        self._decode_seen = 0   # decode windows seen since probe start
        self._window_open = False

    def start(self):
        # Base start(): kperf.open + kperf.enable, counters stay enabled forever.
        return super().start()

    # ---- window --------------------------------------------------------
    def _reset_window_state(self):
        self._window_open = False
        self._begin_ts = None
        self._window_num_tokens = None

    def begin(self, num_tokens=None):
        """Open a window only for sampled decode steps; all others: no-op."""
        if self.pd == -1 or num_tokens != self.decode_tokens:
            return
        with self._lock:
            self._decode_seen += 1
            if self._decode_seen % self.sample_every != 0:
                return  # not a sampled window: zero PMU calls
            # 与基类 begin() 一致：PMU 读失败只禁用探针，绝不把异常抛进请求路径。
            try:
                self._drain()  # read(): discard everything before this window
            except Exception as exc:
                self._reset_window_state()
                self._disable_locked("begin", exc)
                return
            self._begin_ts = time.perf_counter()
            self._window_num_tokens = num_tokens
            self._window_open = True

    def end(self, phase: str = "forward", num_tokens=None):
        """Close an open decode window; without one: no-op."""
        if self.pd == -1 or not self._window_open:
            return
        with self._lock:
            # 与基类 end() 一致：读/写盘失败（如 JSONL ENOSPC）时禁用探针，不抛出；
            # 同时复位窗口状态，避免遗留半开窗口影响下一次 end()。
            try:
                counts = self._drain()  # read(): counts of exactly this window
                if num_tokens is None:
                    num_tokens = self._window_num_tokens
                # 不能先 _reset_window_state()：那会清掉 _begin_ts，导致 _write_record
                # 算出 elapsed_ms=None（decode16 默认模式每窗耗时恒 null）。
                # 只清窗口/令牌状态，保留 _begin_ts 交给 _write_record 计算并清除。
                self._window_open = False
                self._window_num_tokens = None
                self._write_record(phase, num_tokens, counts)
            except Exception as exc:
                self._reset_window_state()
                self._disable_locked("end", exc)
