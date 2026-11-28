#!/usr/bin/env python3
"""ZipNN 单次基准：压缩率 + 压缩/解压吞吐 + 无损门禁（可复现口径）。

测量口径（与 ZipNN 官方 tests/test_decompress_throughput.py 一致）：
  压缩 1 次 → 预热 1 次解压 → N 次解压迭代（逐次计时）→ 无损校验。

口径要点（改动会使数字与既有基线不可比）：
  * 吞吐单位标记为 MB/s，实际按 MiB（1024^2）计算 —— 与既有基线记录一致；
  * 压缩率 = 原始字节 / 压缩字节（十进制），与吞吐口径分开记录；
  * 解压报 avg / median / peak(=最快一次) / min，并给出离散度 spread%，
    spread 超过 --noise-band 时结论标记为不可判定；
  * threads 与绑核是两个独立约束：--cpu 只绑核不会减少 ZipNN 内部线程数，
    单核口径必须同时给 --threads 1，否则脚本 WARN（多 worker 挤一个核）。

用法：
  # 真实 .pt 张量（FP8/BF16/FP32 自动识别 dtype）
  python3 bench_zipnn.py --data kv_e4m3.pt --cpu 0 --threads 1 -n 5 --json r.json
  # 原始字节流（必须显式 --dtype）
  python3 bench_zipnn.py --data kv.bin --dtype bfloat16 --threads 1
  # 无数据自测（合成张量，仅验证脚本与链路，不得用于结论）
  python3 bench_zipnn.py --synthetic 64 --dtype bfloat16 --threads 1

退出码：0 = 无损校验通过（或 --no-verify）；1 = 数据不一致；2 = 参数/环境错误。
"""
import argparse
import gc
import json
import os
import platform
import statistics
import sys
import time

MB = 1024 * 1024

# --dtype / .pt 自动识别结果 → ZipNN bytearray_dtype 字符串
DTYPE_ALIASES = {
    "bf16": "bfloat16", "bfloat16": "bfloat16",
    "fp16": "float16", "float16": "float16", "half": "half",
    "fp32": "float32", "float32": "float32", "float": "float",
    "e4m3": "float8_e4m3fn", "fp8_e4m3": "float8_e4m3fn",
    "float8_e4m3fn": "float8_e4m3fn",
    "e5m2": "float8_e5m2", "fp8_e5m2": "float8_e5m2",
    "float8_e5m2": "float8_e5m2",
    # 整型别名保留在表里只为给出准确报错，不是可用负载（见 RUNTIME_UNSUPPORTED）
    "uint8": "uint8", "int8": "int8",
}

# ZipNN v0.5.4 的 compress_torch_numpy_byte（zipnn/zipnn.py:816-835）对非浮点
# dtype 一律 raise ValueError：唯一有分支的 uint32+numpy 自身也先 raise。
# 因此整型是**运行时死路径**——静态自比对测不出来，只有真跑一次才暴露。
RUNTIME_UNSUPPORTED = {
    "uint8": "ZipNN v0.5.4 对非浮点 bytearray_dtype 抛 ValueError（zipnn.py:816-835 只有 uint32+numpy 分支，且该分支自身也先 raise）",
    "int8": "ZipNN v0.5.4 对非浮点 bytearray_dtype 抛 ValueError（同 uint8）",
}


def die(msg, code=2):
    print(f"[bench_zipnn] ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def cpus_allowed():
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("Cpus_allowed_list"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return "unknown"


def pin(cpu):
    """绑定到指定 CPU。任何失败都必须 die(2)（参数/环境错误）。

    退出码契约（见模块 docstring）：0 = 无损通过、1 = 数据不一致、2 = 参数/环境
    错误。绑核失败若以未捕获异常逃出，Python 会以 1 退出，被上层（loop_bench、
    CI、agent）读成"无损校验失败"，把环境问题伪装成数据损坏。
    sched_setaffinity 会按入参抛三种异常：掩码外/offline → OSError(EINVAL)、
    负数 → ValueError、超过 CPU 编号上限 → OverflowError，三者都要接住。
    """
    if cpu is None:
        return
    if not hasattr(os, "sched_setaffinity"):
        die("--cpu 需要 os.sched_setaffinity（Linux）；或改用外部 taskset -c <cpu>")
    try:
        avail = os.sched_getaffinity(0)
    except (AttributeError, OSError):
        avail = None
    if avail is not None and cpu not in avail:
        die(f"--cpu {cpu} 不在当前 affinity 掩码内（可用：{sorted(avail)[:8]}"
            f"{'...' if len(avail) > 8 else ''}）；请放开 taskset 或改用掩码内的核")
    try:
        os.sched_setaffinity(0, {cpu})
    except (OSError, ValueError, OverflowError) as exc:
        die(f"--cpu {cpu} 绑定失败（{type(exc).__name__}: {exc}）；"
            "该 CPU 可能非法、不在 affinity 掩码内或已 offline")


def normalize_dtype(name):
    if name is None:
        return None
    key = str(name).lower().replace("torch.", "")
    if key not in DTYPE_ALIASES:
        die(f"未知 dtype {name!r}；支持：{', '.join(sorted(SUPPORTED_DTYPES))}")
    mapped = DTYPE_ALIASES[key]
    if mapped in RUNTIME_UNSUPPORTED:
        die(f"dtype {name!r} 在 ZipNN v0.5.4 是运行时死路径：{RUNTIME_UNSUPPORTED[mapped]}。"
            f"请改用浮点 dtype：{', '.join(sorted(SUPPORTED_DTYPES))}")
    return mapped


SUPPORTED_DTYPES = {v for v in DTYPE_ALIASES.values() if v not in RUNTIME_UNSUPPORTED}


def torch_dtype_of(name):
    import torch
    return {
        "bfloat16": torch.bfloat16, "float16": torch.float16, "half": torch.half,
        "float32": torch.float32, "float": torch.float32,
        "float8_e4m3fn": torch.float8_e4m3fn, "float8_e5m2": torch.float8_e5m2,
    }[name]


def load_payload(args):
    """返回 (kind, payload, dtype_str, nbytes)。kind ∈ {torch, byte}。"""
    import torch
    if args.synthetic:
        dtype_str = normalize_dtype(args.dtype) or "bfloat16"
        n = int(args.synthetic * MB) // torch_dtype_of(dtype_str).itemsize
        torch.manual_seed(1234)      # 固定种子：多轮/多变体间负载完全一致，压缩率可比
        t = torch.randn(n, dtype=torch.float32).to(torch_dtype_of(dtype_str))
        print("[bench_zipnn] WARN: 合成数据仅用于链路自测，均匀/正态分布对熵编码"
              "是最坏输入，不得据此下压缩率或吞吐结论", file=sys.stderr)
        return "torch", t, dtype_str, t.nelement() * t.element_size()

    if not args.data:
        die("需要 --data <.pt|.bin> 或 --synthetic <MB>")
    if not os.path.isfile(args.data):
        die(f"数据文件不存在：{args.data}")

    if args.data.endswith(".pt"):
        if tuple(int(x) for x in torch.__version__.split(".")[:2]) < (2, 6):
            die("torch < 2.6 的 torch.load 默认 weights_only=False（pickle 任意对象"
                "反序列化风险），请升级 torch 或改用 --data <.bin>")
        t = torch.load(args.data, map_location="cpu", weights_only=True)
        if not hasattr(t, "dtype"):
            die(".pt 内容不是张量；本脚本只处理纯张量负载")
        dtype_str = normalize_dtype(args.dtype) or normalize_dtype(str(t.dtype))
        return "torch", t, dtype_str, t.nelement() * t.element_size()

    dtype_str = normalize_dtype(args.dtype)
    if not dtype_str:
        die(".bin 原始字节流必须显式指定 --dtype（无法从文件推断）")
    with open(args.data, "rb") as f:
        raw = f.read(args.max_bytes) if args.max_bytes else f.read()
    return "byte", raw, dtype_str, len(raw)


def _module_provenance(torch_version):
    """记录**本计时进程内**实际加载的 zipnn / zipnn_core 来源。

    A/B 对比最常见的假阳性是两棵源码树加载了同一个已安装的 zipnn_core
    （C 扩展才是被测对象），在另一个进程里 `import zipnn` 检查路径发现不了
    这一点，必须在真正计时的进程里记录两个模块的 __file__。
    """
    env = {
        "arch": platform.machine(), "python": sys.version.split()[0],
        "torch": torch_version, "node": platform.node(),
    }
    for mod in ("zipnn", "zipnn_core"):
        try:
            m = __import__(mod)
            env[mod] = getattr(m, "__file__", None)
        except ImportError as exc:
            env[f"{mod}_import_error"] = str(exc)
    return env


def make_zipnn(kind, dtype_str, threads):
    from zipnn import ZipNN
    if kind == "torch":
        return ZipNN(method="huffman", input_format="torch", threads=threads)
    return ZipNN(method="huffman", input_format="byte",
                 bytearray_dtype=dtype_str, threads=threads)


def verify_lossless(kind, original, decoded, dtype_str):
    """无损门禁：**逐字节**比较，不做数值比较。

    不能对浮点张量直接用 torch.equal：它按数值比较，会放过 +0.0 与 −0.0 的位差异
    （无损压缩必须位精确），也会让位模式完全相同的 NaN 往返判定为失败
    （NaN != NaN）。因此统一取连续 uint8 视图后比较原始字节。
    """
    if kind != "torch":
        return bytes(original) == bytes(decoded)
    import torch

    def as_bytes(x):
        if isinstance(x, torch.Tensor):
            return x.contiguous().view(torch.uint8)
        return torch.frombuffer(bytearray(x), dtype=torch.uint8)

    o, d = as_bytes(original), as_bytes(decoded)
    if o.numel() != d.numel():
        return False
    return bool(torch.equal(o, d))


def main():
    ap = argparse.ArgumentParser(
        description="ZipNN 压缩率 + 吞吐 + 无损门禁基准",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("--data", help="负载：.pt 张量或 .bin 原始字节流")
    ap.add_argument("--dtype", help="bf16/fp16/fp32/e4m3/e5m2（.bin 必填，.pt 可自动识别）")
    ap.add_argument("--synthetic", type=float, metavar="MB",
                    help="无数据自测：合成该大小的张量（结论无效，仅验证链路）")
    ap.add_argument("--max-bytes", type=int, help="只读取 .bin 的前 N 字节")
    ap.add_argument("--iterations", "-n", type=int, default=5, help="解压迭代次数")
    ap.add_argument("--threads", type=int, default=1, help="ZipNN 内部线程数")
    ap.add_argument("--cpu", type=int, help="绑定到该 CPU（sched_setaffinity）")
    ap.add_argument("--scenario", choices=("both", "compress", "decompress"),
                    default="both")
    ap.add_argument("--noise-band", type=float, default=5.0,
                    help="离散度判定阈值（%%）；spread 超过则标记不可判定")
    ap.add_argument("--no-verify", action="store_true", help="跳过无损校验（不建议）")
    ap.add_argument("--json", metavar="PATH", help="结果写入 JSON")
    ap.add_argument("--tag", help="结果标签（如 baseline / opt-lazy-copy）")
    args = ap.parse_args()

    # 参数与数据校验先于 torch 导入：这些失败路径必须在没有 torch 的 tier-A
    # 环境里同样可达，否则用例只能测到 "需要 torch" 而测不到真正的校验分支。
    if not args.data and not args.synthetic:
        die("需要 --data <.pt|.bin> 或 --synthetic <MB>")
    if args.dtype:
        normalize_dtype(args.dtype)          # 早失败：未知 dtype / 运行时死路径 dtype
    if args.data:
        if not os.path.isfile(args.data):
            die(f"数据文件不存在：{args.data}")
        if args.data.endswith(".bin") and not normalize_dtype(args.dtype):
            die(".bin 原始字节流必须显式指定 --dtype（无法从文件推断）")

    pin(args.cpu)
    try:
        import torch
        torch.set_num_threads(1)
    except ImportError:
        die("需要 torch（ZipNN 的 torch 输入格式依赖）")

    allowed = cpus_allowed()
    n_allowed = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else -1
    warnings = []
    if args.threads != 1 and n_allowed == 1:
        warnings.append(
            f"threads={args.threads} 但只允许 {n_allowed} 个 CPU："
            f"{args.threads} 个 worker 会挤在同一个核上，数据不可解释。"
            "单核口径必须 --threads 1；多核口径必须放开 affinity。")
    if args.threads == 1 and n_allowed > 1 and args.cpu is None:
        warnings.append("threads=1 但未绑核：调度迁移会引入波动，建议 --cpu <物理核> 或外部 taskset")

    kind, payload, dtype_str, nbytes = load_payload(args)
    size_mb = nbytes / MB
    z = make_zipnn(kind, dtype_str, args.threads)

    print("=" * 72)
    print(f"ZipNN bench | dtype={dtype_str} | {size_mb:.1f} MB | threads={args.threads}"
          f" | Cpus_allowed_list={allowed} | tag={args.tag or '-'}")
    print("=" * 72)
    for w in warnings:
        print(f"[bench_zipnn] WARN: {w}", file=sys.stderr)

    result = {
        "tag": args.tag, "dtype": dtype_str, "input_kind": kind,
        "data": args.data, "synthetic": bool(args.synthetic),
        "size_bytes": nbytes, "size_mb": round(size_mb, 3),
        "threads": args.threads, "cpus_allowed": allowed,
        "iterations": args.iterations, "warnings": warnings,
        "env": _module_provenance(torch.__version__),
    }

    original = payload.clone() if kind == "torch" else bytes(payload)

    t0 = time.perf_counter()
    compressed = z.compress(payload)
    compress_time = time.perf_counter() - t0

    # compress() 对 BF16/FP16/FP32 的 torch 输入存在原地位重排
    # （csrc/data_manipulation_dtype16.c:68 / dtype32.c:224 直接改 src），
    # 因此无损参照必须在 compress 之前取，且同一张量对象不得二次压缩。
    mutated = None
    if kind == "torch":
        mutated = not torch.equal(original, payload)
        result["input_mutated_inplace"] = mutated
        if mutated:
            warnings.append(
                "compress() 原地修改了输入张量（bit/byte reorder 直接作用于 src）。"
                "本脚本已在 compress 前克隆参照，结果有效；但复用同一张量对象二次压缩"
                "会同时破坏压缩率与数据正确性，自定义 harness 必须每次重新克隆。")
            print(f"[bench_zipnn] WARN: {warnings[-1]}", file=sys.stderr)

    comp_bytes = len(compressed)
    result.update({
        "compressed_bytes": comp_bytes,
        "ratio": round(nbytes / comp_bytes, 4) if comp_bytes else None,
        "compress_s": round(compress_time, 6),
        "compress_mb_s": round(size_mb / compress_time, 2) if compress_time else None,
    })
    print(f"  ratio          = {result['ratio']}x  ({nbytes} -> {comp_bytes} B)")
    if args.scenario in ("both", "compress"):
        print(f"  compress       = {result['compress_mb_s']} MB/s  ({compress_time:.3f}s)")

    if args.scenario in ("both", "decompress"):
        gc.collect()
        z.decompress(compressed)          # 预热，冷启动不计入
        gc.collect()
        times = []
        for i in range(args.iterations):
            gc.collect()
            t0 = time.perf_counter()
            decoded = z.decompress(compressed)
            dt = time.perf_counter() - t0
            times.append(dt)
            print(f"  decompress[{i + 1}] = {dt:.4f}s  ({size_mb / dt:.1f} MB/s)")
            if i == 0 and not args.no_verify:
                ok = verify_lossless(kind, original, decoded, dtype_str)
                result["lossless"] = ok
                print(f"  lossless       = {ok}")
                if not ok:
                    result["spread_pct"] = None
                    _emit(result, args)
                    die("无损校验失败：数据不一致，吞吐数字无意义", code=1)
            del decoded
        mbps = [size_mb / t for t in times]
        spread = (max(mbps) - min(mbps)) / statistics.median(mbps) * 100 if mbps else 0.0
        result.update({
            "decompress_s": [round(t, 6) for t in times],
            "decompress_mb_s_avg": round(statistics.fmean(mbps), 2),
            "decompress_mb_s_median": round(statistics.median(mbps), 2),
            "decompress_mb_s_peak": round(max(mbps), 2),
            "decompress_mb_s_min": round(min(mbps), 2),
            "spread_pct": round(spread, 2),
            "decidable": bool(spread <= args.noise_band),
        })
        print(f"  decompress avg = {result['decompress_mb_s_avg']} MB/s | "
              f"median = {result['decompress_mb_s_median']} | peak = {result['decompress_mb_s_peak']}")
        print(f"  spread         = {result['spread_pct']}% "
              f"(noise band {args.noise_band}% → {'可判定' if result['decidable'] else '不可判定'})")
    if args.no_verify:
        result["lossless"] = None
        print("[bench_zipnn] WARN: 已跳过无损校验，结果不得用于优化结论", file=sys.stderr)

    _emit(result, args)
    sys.exit(0)


def _emit(result, args):
    if args.json:
        with open(args.json, "w") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        print(f"  json           = {args.json}")


if __name__ == "__main__":
    main()
