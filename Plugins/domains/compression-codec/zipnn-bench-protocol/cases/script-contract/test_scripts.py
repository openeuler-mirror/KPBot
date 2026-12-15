#!/usr/bin/env python3
"""Tier-A unit tests for the zipnn-bench-protocol scripts.

Runs without torch / zipnn / numpy where possible: pure-logic contracts are
always exercised, numpy-dependent tests skip when numpy is missing, and
end-to-end CLI tests that need torch skip when torch is missing.

Covered:
  bench_zipnn.py        dtype alias normalization, byte-path lossless check,
                        CLI failure modes (missing data / .bin without dtype)
  prepare_data.py       entropy math, reorder16/reorder32 bit formulas against a
                        reference implementation, plane-split round-trip,
                        DISPATCH contract, stream_stats on known distributions
  parallel_bandwidth.py CPU spec expansion, SMT sibling conflict detection,
                        memory guard arithmetic
  lat_breakdown.py      percentile helper, num_buf=1 header parsing contract
"""
import importlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parent
SKILL_DIR = CASE_DIR.parents[1]
SCRIPTS = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))

def _importable(name):
    """真实导入判定：find_spec 对"文件存在但 import 就抛错"的包会误判为可用。"""
    try:
        __import__(name)
        return True
    except Exception:                                    # noqa: BLE001
        return False


HAVE_NUMPY = _importable("numpy")
HAVE_TORCH = _importable("torch")

bench_zipnn = importlib.import_module("bench_zipnn")
lat_breakdown = importlib.import_module("lat_breakdown")
parallel_bandwidth = importlib.import_module("parallel_bandwidth")
if HAVE_NUMPY:
    import numpy as np
    prepare_data = importlib.import_module("prepare_data")


def run_cli(script, args, expect_code):
    proc = subprocess.run([sys.executable, str(SCRIPTS / script), *args],
                          capture_output=True, text=True, timeout=120)
    return proc


class TestBenchZipnnContract(unittest.TestCase):
    def test_dtype_aliases(self):
        cases = {
            "bf16": "bfloat16", "bfloat16": "bfloat16", "torch.bfloat16": "bfloat16",
            "fp16": "float16", "half": "half", "fp32": "float32", "float32": "float32",
            "e4m3": "float8_e4m3fn", "fp8_e4m3": "float8_e4m3fn",
            "float8_e4m3fn": "float8_e4m3fn",
            "e5m2": "float8_e5m2", "fp8_e5m2": "float8_e5m2",
            "E4M3": "float8_e4m3fn",
        }
        for given, want in cases.items():
            self.assertEqual(bench_zipnn.normalize_dtype(given), want, given)
        self.assertIsNone(bench_zipnn.normalize_dtype(None))

    def test_unknown_dtype_exits_2(self):
        with self.assertRaises(SystemExit) as ctx:
            bench_zipnn.normalize_dtype("float4")
        self.assertEqual(ctx.exception.code, 2)

    def test_integer_dtypes_are_runtime_dead_paths(self):
        """ZipNN v0.5.4 对非浮点 dtype 一律 raise ValueError（zipnn.py:816-835），
        因此 uint8/int8 必须在 normalize 层就以退出码 2 拒绝，而不是宣称支持。"""
        for bad in ("uint8", "int8", "torch.uint8"):
            with self.assertRaises(SystemExit, msg=bad) as ctx:
                bench_zipnn.normalize_dtype(bad)
            self.assertEqual(ctx.exception.code, 2)
        self.assertNotIn("uint8", bench_zipnn.SUPPORTED_DTYPES)
        self.assertNotIn("int8", bench_zipnn.SUPPORTED_DTYPES)
        self.assertIn("bfloat16", bench_zipnn.SUPPORTED_DTYPES)

    def test_verify_lossless_byte_path(self):
        """byte 路径不得依赖 torch（tier-A 环境可能没有 torch）。"""
        self.assertTrue(bench_zipnn.verify_lossless("byte", b"abc", b"abc", "bfloat16"))
        self.assertTrue(bench_zipnn.verify_lossless("byte", b"abc", bytearray(b"abc"), "bfloat16"))
        self.assertFalse(bench_zipnn.verify_lossless("byte", b"abc", b"abd", "bfloat16"))
        self.assertFalse(bench_zipnn.verify_lossless("byte", b"abc", b"ab", "bfloat16"))

    @unittest.skipUnless(HAVE_TORCH, "torch not installed")
    def test_verify_lossless_is_bit_exact_not_numeric(self):
        """无损门禁是位精确：torch.equal 按数值比较会放过 +0.0/−0.0 的位差异，
        也会让位模式相同的 NaN 往返判定为失败。"""
        import torch
        pos = torch.tensor([0.0], dtype=torch.float32)
        neg = torch.tensor([-0.0], dtype=torch.float32)
        self.assertTrue(torch.equal(pos, neg), "前提：torch.equal 认为 +0.0 == −0.0")
        self.assertFalse(bench_zipnn.verify_lossless("torch", pos, neg, "float32"),
                         "+0.0 与 −0.0 位模式不同，逐字节比较必须判失败")
        nan1 = torch.tensor([float("nan")], dtype=torch.float32)
        nan2 = torch.tensor([float("nan")], dtype=torch.float32)
        self.assertFalse(torch.equal(nan1, nan2), "前提：torch.equal 认为 NaN != NaN")
        self.assertTrue(bench_zipnn.verify_lossless("torch", nan1, nan2, "float32"),
                        "位模式相同的 NaN 往返必须判通过")
        self.assertFalse(bench_zipnn.verify_lossless("torch", pos, torch.tensor([1.0]), "float32"))

    def test_cpus_allowed_is_string(self):
        self.assertIsInstance(bench_zipnn.cpus_allowed(), str)

    def test_cli_requires_data_or_synthetic(self):
        proc = run_cli("bench_zipnn.py", ["--threads", "1"], 2)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("ERROR", proc.stderr)

    def test_cli_missing_data_file(self):
        proc = run_cli("bench_zipnn.py", ["--data", "/nonexistent/x.pt"], 2)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("不存在", proc.stderr)

    def test_cli_bin_requires_dtype(self):
        with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as fh:
            fh.write(b"\x00" * 64)
            path = fh.name
        try:
            proc = run_cli("bench_zipnn.py", ["--data", path], 2)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("--dtype", proc.stderr)
        finally:
            os.unlink(path)

    def test_cli_invalid_cpu_exits_2_not_1(self):
        """退出码契约：1 = 数据不一致、2 = 参数/环境错误。绑核失败若以未捕获
        异常逃出会以 1 退出，被上层读成"无损校验失败"，把环境问题伪装成数据损坏。
        pin() 在 torch 导入之前执行，因此本测试无需 torch。"""
        for bad in ("-1", "999999", "99999999", "4294967296"):
            proc = run_cli("bench_zipnn.py",
                           ["--synthetic", "1", "--dtype", "e4m3",
                            "--cpu", bad, "--threads", "1", "-n", "1"], 2)
            self.assertEqual(proc.returncode, 2, f"--cpu {bad}: {proc.stderr[-200:]}")
            self.assertIn("ERROR", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)

    def test_cli_invalid_cpu_exits_2_lat_breakdown(self):
        proc = run_cli("lat_breakdown.py",
                       ["--synthetic", "1", "--dtype", "e4m3", "--cpu", "-1",
                        "--steps", "hot", "--iters-hot", "5"], 2)
        self.assertEqual(proc.returncode, 2, proc.stderr[-200:])
        self.assertNotIn("Traceback", proc.stderr)

    def test_cli_help(self):
        proc = run_cli("bench_zipnn.py", ["--help"], 0)
        self.assertEqual(proc.returncode, 0)
        for flag in ("--data", "--threads", "--cpu", "--noise-band", "--json", "--synthetic"):
            self.assertIn(flag, proc.stdout)


@unittest.skipUnless(HAVE_NUMPY, "numpy not installed")
class TestPrepareDataMath(unittest.TestCase):
    def test_entropy_known_distributions(self):
        uniform = np.ones(256, dtype=np.int64)
        self.assertAlmostEqual(prepare_data.entropy_from_counts(uniform), 8.0, places=6)
        single = np.zeros(256, dtype=np.int64)
        single[7] = 1000
        self.assertAlmostEqual(prepare_data.entropy_from_counts(single), 0.0, places=6)
        two = np.zeros(256, dtype=np.int64)
        two[0] = two[1] = 500
        self.assertAlmostEqual(prepare_data.entropy_from_counts(two), 1.0, places=6)
        empty = np.zeros(256, dtype=np.int64)
        self.assertEqual(prepare_data.entropy_from_counts(empty), 0.0)

    def test_topk_coverage(self):
        counts = np.zeros(256, dtype=np.int64)
        counts[0] = 90
        counts[1] = 10
        self.assertAlmostEqual(prepare_data.topk_coverage(counts, k=1), 90.0, places=6)
        self.assertAlmostEqual(prepare_data.topk_coverage(counts, k=16), 100.0, places=6)

    def test_reorder16_matches_c_formula(self):
        """csrc/data_manipulation_dtype16.c: sign=(u>>8)&0x800080, exp=(u<<1)&0xFF00FF00,
        mant=u&0x7F007F (uint32 arithmetic, i.e. mod 2^32)."""
        rng = np.random.default_rng(0)
        u = rng.integers(0, 1 << 32, size=4096, dtype=np.uint64).astype(np.uint32)
        sign = (u >> np.uint32(8)) & np.uint32(0x800080)
        exp = (u << np.uint32(1)) & np.uint32(0xFF00FF00)
        mant = u & np.uint32(0x7F007F)
        np.testing.assert_array_equal(prepare_data.reorder16(u), exp | sign | mant)

    def test_pitfalls_bit_evidence_table_direction(self):
        """measurement-pitfalls.md 的位级证据表必须与 reorder16 方向一致。

        该表曾把「原始」与「compress 后」两列写反，而因为"低字节保留"的叙述
        在反向下也恰好成立而没被发现。这里直接解析文档表格并逐行过公式回放，
        使文档与代码互为约束：任一方向翻转都会失败。
        """
        doc = (SKILL_DIR / "references" / "measurement-pitfalls.md").read_text(
            encoding="utf-8")
        rows = re.findall(
            r"^\|\s*`(0x[0-9a-fA-F]{4})`\s*\|\s*`(0x[0-9a-fA-F]{4})`\s*\|",
            doc, re.MULTILINE)
        self.assertGreaterEqual(len(rows), 3, "位级证据表至少应有 3 行样本")
        for orig, mutated in rows:
            o, m = int(orig, 16), int(mutated, 16)
            got = int(prepare_data.reorder16(np.array([o], dtype=np.uint32))[0])
            self.assertEqual(
                got, m,
                f"表中 {orig} → {mutated} 与 reorder16 不符（实算 {got:#06x}）；"
                f"两列可能写反（反向校验：F({mutated})={int(prepare_data.reorder16(np.array([m], dtype=np.uint32))[0]):#06x}）")

    def test_reorder32_matches_c_formula(self):
        rng = np.random.default_rng(1)
        u = rng.integers(0, 1 << 32, size=4096, dtype=np.uint64).astype(np.uint32)
        sign = (u >> np.uint32(8)) & np.uint32(0x800000)
        exp = (u << np.uint32(1)) & np.uint32(0xFF000000)
        mant = u & np.uint32(0x7FFFFF)
        np.testing.assert_array_equal(prepare_data.reorder32(u), exp | sign | mant)

    def test_split_chunk_single_stream_is_identity(self):
        b = np.arange(64, dtype=np.uint8)
        out = prepare_data.split_chunk(b, 1, 1, 1)
        self.assertEqual(len(out), 1)
        np.testing.assert_array_equal(out[0], b)

    def test_split_chunk_planes_reassemble(self):
        """偶/奇（或四路）平面分流必须能无损交织回去。"""
        rng = np.random.default_rng(2)
        b = rng.integers(0, 256, size=1024, dtype=np.uint8)
        for num_buf, elem, bit_reorder in ((2, 2, 0), (4, 4, 0), (2, 2, 1), (4, 4, 1)):
            planes = prepare_data.split_chunk(b, num_buf, bit_reorder, elem)
            self.assertEqual(len(planes), num_buf)
            merged = np.empty(sum(p.size for p in planes), dtype=np.uint8)
            for s, p in enumerate(planes):
                merged[s::num_buf] = p
            if bit_reorder:
                words = prepare_data.reorder16(b.view("<u4")) if elem == 2 \
                    else prepare_data.reorder32(b.view("<u4"))
                np.testing.assert_array_equal(merged, words.view(np.uint8))
            else:
                np.testing.assert_array_equal(merged, b)

    def test_dispatch_contract(self):
        """与 zipnn/zipnn.py 的 compress_torch_numpy_byte 分派一致。"""
        expect = {
            "float8_e4m3fn": (1, 10, 1, 1),
            "float8_e5m2": (1, 10, 1, 1),
            "bfloat16": (2, 10, 1, 2),
            "float16": (2, 10, 0, 2),
            "float32": (4, 220, 1, 4),
        }
        for dtype, want in expect.items():
            self.assertEqual(prepare_data.DISPATCH[dtype], want, dtype)

    def test_stream_stats_constant_and_uniform(self):
        const = np.zeros(256 * 1024, dtype=np.uint8)
        rows, est, stats = prepare_data.stream_stats(
            const, "float8_e4m3fn", 128 * 1024, 0.95, 16)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]["global_entropy_bits"], 0.0, places=6)
        self.assertEqual(est, 0.0)
        self.assertEqual(stats["chunks"], 2)
        self.assertEqual(stats["stream_blocks"], 2)
        self.assertEqual(stats["fallback_stream_blocks"], 0,
                         "常值数据估算为 0 字节，远低于阈值 → 不应回退 type=0")

        rng = np.random.default_rng(3)
        noise = rng.integers(0, 256, size=256 * 1024, dtype=np.uint8).astype(np.uint8)
        rows, est, stats = prepare_data.stream_stats(
            noise, "float8_e4m3fn", 128 * 1024, 0.95, 16)
        self.assertGreater(rows[0]["global_entropy_bits"], 7.9)
        self.assertGreater(est, noise.size * 0.98)
        self.assertEqual(stats["fallback_stream_blocks"], 2,
                         "均匀随机数据压不动 → 全部「流×块」单元应判为 type=0 回退")

    def test_stream_stats_bf16_two_streams(self):
        rng = np.random.default_rng(4)
        b = rng.integers(0, 256, size=512 * 1024, dtype=np.uint8).astype(np.uint8)
        rows, est, stats = prepare_data.stream_stats(
            b, "bfloat16", 256 * 1024, 0.95, 16)
        self.assertEqual([r["stream"] for r in rows], ["byte0", "byte1"])
        self.assertEqual(sum(r["bytes"] for r in rows), b.size)
        self.assertGreater(est, 0)
        self.assertEqual(stats["chunks"], 2)
        self.assertEqual(stats["stream_blocks"], 4, "2 块 × 2 流 = 4 个判定单元")

    def test_fallback_is_per_stream_not_per_chunk(self):
        """C 侧 compChunksType[b][chunk] 是「流×块」粒度。一条流接近随机、
        另一条高度可压时，按整块合计会漏报随机流的回退。

        用 float16（bit_reorder=0）构造，避免 bf16 的位重排把符号位挪进低字节
        而改变平面的熵——那会让"近随机平面"实际只有 7 bit 熵而测不出回退。
        """
        rng = np.random.default_rng(5)
        n = 512 * 1024
        b = np.zeros(n, dtype=np.uint8)
        b[0::2] = rng.integers(0, 256, size=n // 2, dtype=np.uint8)   # byte0 近随机
        b[1::2] = 0x40                                                 # byte1 常值
        rows, est, stats = prepare_data.stream_stats(b, "float16", 256 * 1024, 0.95, 16)
        by_name = {r["stream"]: r for r in rows}
        self.assertEqual(by_name["byte0"]["type0_fallback_blocks"], stats["chunks"],
                         "近随机流应每块都回退")
        self.assertEqual(by_name["byte1"]["type0_fallback_blocks"], 0,
                         "常值流不应回退")
        self.assertEqual(stats["fallback_stream_blocks"], stats["chunks"])
        self.assertEqual(stats["chunks_with_any_fallback"], stats["chunks"])
        # 回退流的成本按原始大小计入，因此估算不会小于随机流本身的大小
        self.assertGreaterEqual(est, n // 2)

    def test_stream_stats_rejects_multidim(self):
        """多维输入会让 u8[i:i+chunk] 切到第 0 维而不是扁平字节流，
        画像静默退化成单块全局统计（且 hist256 对多维直接抛错）。"""
        a = np.zeros((64, 4096), dtype=np.uint8)
        self.assertEqual(a.ndim, 2)
        with self.assertRaises(ValueError) as ctx:
            prepare_data.stream_stats(a, "float8_e4m3fn", 128 * 1024, 0.95, 16)
        self.assertIn("ndim", str(ctx.exception))
        # 展平后必须正常工作，且块数按扁平字节数计算
        rows, est, stats = prepare_data.stream_stats(
            a.reshape(-1), "float8_e4m3fn", 128 * 1024, 0.95, 16)
        self.assertEqual(stats["chunks"], (64 * 4096) // (128 * 1024))
        self.assertEqual(len(rows), 1)

    @unittest.skipUnless(HAVE_TORCH, "torch not installed")
    def test_load_bytes_flattens_multidim_tensor(self):
        """KV Cache 形态的多维 .pt 是本 skill 的目标负载，必须展平成一维。"""
        import torch
        import tempfile
        t2d = torch.zeros(4096, 4096, dtype=torch.uint8).view(torch.float8_e4m3fn)
        with tempfile.NamedTemporaryFile(suffix=".pt", delete=False) as fh:
            path = fh.name
        try:
            torch.save(t2d, path)
            u8, dtype_str, kind = prepare_data.load_bytes(path, None)
            self.assertEqual(u8.ndim, 1, "load_bytes 必须返回一维数组")
            self.assertEqual(u8.size, 4096 * 4096)
            self.assertEqual(dtype_str, "float8_e4m3fn")
            rows, est, stats = prepare_data.stream_stats(
                u8, dtype_str, 128 * 1024, 0.95, 16)
            self.assertEqual(stats["chunks"], 128, "块数必须按扁平字节数算，不是第 0 维")
        finally:
            os.unlink(path)

    def test_uint8_not_in_dispatch(self):
        """整型是 ZipNN v0.5.4 运行时死路径，不得出现在分派表里冒充可用负载。"""
        self.assertNotIn("uint8", prepare_data.DISPATCH)
        self.assertNotIn("int8", prepare_data.DISPATCH)
        self.assertNotIn("uint8", prepare_data.ALIASES)
        for dtype in ("float8_e4m3fn", "float8_e5m2", "bfloat16", "float16", "float32"):
            self.assertIn(dtype, prepare_data.DISPATCH)

    def test_cli_bin_requires_dtype(self):
        with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as fh:
            fh.write(bytes(4096))
            path = fh.name
        try:
            proc = run_cli("prepare_data.py", [path, "--no-slice"], 2)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("--dtype", proc.stderr)
        finally:
            os.unlink(path)


class TestParallelBandwidthContract(unittest.TestCase):
    """CPU 规格展开必须与本机 affinity 解耦：tier-A 用例可能跑在容器或
    taskset 受限环境里，直接依赖 sched_getaffinity 会让"纯逻辑"测试假红。"""

    def setUp(self):
        self._real_online = parallel_bandwidth.online_cpus
        self._real_siblings = parallel_bandwidth.read_siblings
        # 固定一台假机器：8 个逻辑核，兄弟核间隔编号（0,4）(1,5)... 如鲲鹏
        parallel_bandwidth.online_cpus = lambda: [0, 1, 2, 3, 4, 5, 6, 7]
        parallel_bandwidth.read_siblings = lambda cpu: [cpu, cpu + 4] if cpu < 4 else [cpu - 4, cpu]

    def tearDown(self):
        parallel_bandwidth.online_cpus = self._real_online
        parallel_bandwidth.read_siblings = self._real_siblings

    def test_expand_cpu_spec_ranges_and_lists(self):
        self.assertEqual(parallel_bandwidth.expand_cpu_spec("0-3"), [0, 1, 2, 3])
        self.assertEqual(parallel_bandwidth.expand_cpu_spec("0,2,4"), [0, 2, 4])
        self.assertEqual(parallel_bandwidth.expand_cpu_spec("0-2,6"), [0, 1, 2, 6])
        self.assertEqual(parallel_bandwidth.expand_cpu_spec("4,4,2"), [2, 4])

    def test_expand_cpu_spec_all(self):
        self.assertEqual(parallel_bandwidth.expand_cpu_spec("all"), [0, 1, 2, 3, 4, 5, 6, 7])

    def test_expand_cpu_spec_all_physical_no_siblings(self):
        phys = parallel_bandwidth.expand_cpu_spec("all-physical")
        self.assertEqual(phys, [0, 1, 2, 3])
        self.assertEqual(parallel_bandwidth.smt_conflicts(phys), [],
                         "all-physical 不应包含同一物理核的两个兄弟线程")

    def test_all_physical_stays_inside_affinity_mask(self):
        """兄弟核组来自 sysfs，可能包含掩码外的 CPU；必须取交集后再选代表核，
        否则 taskset -c 4 下会选出 cpu0（不可绑定）→ worker 绑核失败。"""
        parallel_bandwidth.online_cpus = lambda: [4, 5, 6, 7]      # 掩码只放开后半
        phys = parallel_bandwidth.expand_cpu_spec("all-physical")
        self.assertEqual(phys, [4, 5, 6, 7])
        self.assertTrue(all(c in {4, 5, 6, 7} for c in phys))

    def test_all_physical_dies_when_mask_covers_no_core(self):
        parallel_bandwidth.online_cpus = lambda: []
        with self.assertRaises(SystemExit):
            parallel_bandwidth.expand_cpu_spec("all-physical")

    def test_expand_cpu_spec_invalid(self):
        for bad in ("x", "0-x", "", "0-"):
            with self.assertRaises(SystemExit, msg=bad):
                parallel_bandwidth.expand_cpu_spec(bad)

    def test_expand_cpu_spec_unavailable_cpu(self):
        with self.assertRaises(SystemExit):
            parallel_bandwidth.expand_cpu_spec("999999")

    def test_memory_estimate_counts_all_copies(self):
        """驻留估算必须按实际副本数，只算 1 份/worker 会让护栏形同虚设。

        实际副本：父进程持有 1 份负载；每个子进程 spawn 反序列化得 1 份、
        compress 前再克隆 1 份（compress 会原地重排输入）→ 1 + 2×workers。
        worker 内已通过 original 复用 source、compress 后立即 del 克隆，
        把每 worker 从 3 份压到 2 份（评审指出的原始实现是 3 份）。
        """
        self.assertEqual(parallel_bandwidth.COPY_FACTOR_PARENT, 1)
        self.assertEqual(parallel_bandwidth.COPY_FACTOR_PER_WORKER, 2)
        workers, nbytes = 192, 64 * 1024 * 1024
        copies = (parallel_bandwidth.COPY_FACTOR_PARENT
                  + parallel_bandwidth.COPY_FACTOR_PER_WORKER * workers)
        self.assertEqual(copies, 385)
        est_gb = copies * nbytes / 1024 ** 3
        naive_gb = workers * nbytes / 1024 ** 3
        self.assertAlmostEqual(est_gb, 24.0625, places=3)   # 385 × 64MiB
        self.assertAlmostEqual(naive_gb, 12.0, places=3)    # 旧的漏算口径
        self.assertAlmostEqual(est_gb / naive_gb, copies / workers, places=6)
        self.assertGreater(est_gb / naive_gb, 1.9)
        # 原始实现（每 worker 3 份）会到 36GiB，护栏 64GB 下两者都放行，
        # 但 --per-worker-mb 256 时旧口径 48GiB 放行、实际 147GiB → 必然 OOM
        old_impl_gb = 3 * workers * 256 * 1024 * 1024 / 1024 ** 3
        new_impl_gb = (1 + 2 * workers) * 256 * 1024 * 1024 / 1024 ** 3
        self.assertAlmostEqual(old_impl_gb, 144.0, places=3)
        self.assertGreater(old_impl_gb, 64)
        self.assertGreater(new_impl_gb, 64)

    def test_smt_conflicts_detection(self):
        real = parallel_bandwidth.read_siblings
        try:
            parallel_bandwidth.read_siblings = lambda cpu: [0, 1] if cpu in (0, 1) else [cpu]
            self.assertEqual(parallel_bandwidth.smt_conflicts([0, 1, 2]), [[0, 1]])
            self.assertEqual(parallel_bandwidth.smt_conflicts([0, 2]), [])
        finally:
            parallel_bandwidth.read_siblings = real

    def test_read_siblings_returns_ints(self):
        if not os.path.isdir("/sys/devices/system/cpu/cpu0/topology"):
            self.skipTest("no cpu topology sysfs")
        sib = parallel_bandwidth.read_siblings(0)
        self.assertIn(0, sib)
        self.assertTrue(all(isinstance(x, int) for x in sib))


class TestLatBreakdownContract(unittest.TestCase):
    def test_pstats_percentiles(self):
        data = list(range(1, 101))            # 1..100 ns
        p50, p90 = lat_breakdown.pstats(data)
        self.assertEqual(p50, 51)             # s[n//2] with n=100
        self.assertEqual(p90, 91)             # s[int(n*0.9)]
        p50, p90 = lat_breakdown.pstats([5])
        self.assertEqual((p50, p90), (5, 5))

    def test_parse_header_numbuf1(self):
        header = bytearray(32)
        header[5] = 10                        # byte_reorder
        header[6] = 1                         # bit_reorder
        header[14] = 18                       # log2(chunk) = 18 → 256KB → capped 128KB
        orig_len = 4736
        header[16:24] = orig_len.to_bytes(8, "little")
        payload = bytes(range(20))
        stream = bytes(header) + payload
        got = lat_breakdown.parse_header_numbuf1(stream)
        self.assertEqual(bytes(got[0]), payload)
        self.assertEqual(got[1], 1)           # num_buf
        self.assertEqual(got[2], 1)           # bit_reorder
        self.assertEqual(got[3], 10)          # byte_reorder
        self.assertEqual(got[4], 128 * 1024)  # FP8 128KB 上限生效
        self.assertEqual(got[5], orig_len)

    def test_parse_header_chunk_below_cap(self):
        header = bytearray(32)
        header[14] = 16                       # 64KB < 128KB → 不收紧
        header[16:24] = (1024).to_bytes(8, "little")
        got = lat_breakdown.parse_header_numbuf1(bytes(header) + b"x")
        self.assertEqual(got[4], 64 * 1024)

    def test_cli_requires_data(self):
        if not HAVE_TORCH:
            self.skipTest("torch not installed")
        proc = run_cli("lat_breakdown.py", ["--steps", "hot"], 2)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("ERROR", proc.stderr)


@unittest.skipUnless(HAVE_TORCH and HAVE_NUMPY, "torch/numpy not installed")
class TestEndToEndSynthetic(unittest.TestCase):
    """可选：本机装了 torch + zipnn 时的端到端冒烟（tier A 环境会 skip）。"""

    def test_bench_synthetic_roundtrip(self):
        try:
            import zipnn  # noqa: F401
        except ImportError:
            self.skipTest("zipnn not installed")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "r.json"
            proc = run_cli("bench_zipnn.py", ["--synthetic", "4", "--dtype", "bf16",
                                              "--threads", "1", "-n", "1",
                                              "--json", str(out)], 0)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            import json
            data = json.loads(out.read_text())
            self.assertTrue(data["lossless"])
            self.assertEqual(data["dtype"], "bfloat16")
            self.assertGreater(data["ratio"], 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
