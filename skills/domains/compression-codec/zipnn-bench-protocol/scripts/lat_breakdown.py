#!/usr/bin/env python3
"""ZipNN 小载荷解压时延分解：端到端 p50/p90 → 分层 → 尺寸曲线 → 冷态阶梯。

吞吐基准（数百 MB 循环）会把固定成本摊薄到不可见。小批量场景（几 KB～几百 KB
每次调用）必须单独分解，否则会把优化预算投到只占三成时间的内核上。

四个步骤（--steps 可选择）：
  hot       端到端热态 p50/p90（流常驻 L1/L2），逐次 perf_counter_ns
  py_vs_c   分层：全链路 decompress vs 直调 zipnn_core.combine_dtype（绕过 Python 层）
  sizes     尺寸扫描 + 线性拟合 latency = fixed + slope × 压缩字节
  cold      缓存态阶梯：热态 / 输入冷（4MB 冲刷 → 流退到 L3）/ 全冷（64MB 冲刷 → DRAM）

采样口径（影响结果解读）：
  * 取 p50/p90 而非均值：尾部受调度噪声影响，中位数才是稳态；
  * 冷态冲刷同时会冲掉代码路径与 TLB，故冷-热差是"数据 + 代码 + TLB"的混合上界；
  * 脚本会绑定 --cpu 指定核；被测机器需空闲，否则 p50/p90 被邻居污染。

适用范围：num_buf == 1 的路径（FP8 E4M3/E5M2）。py_vs_c 与 sizes 需要复刻
header 解析直调 C 入口，多流 dtype（BF16/FP32）的 header 布局不同，本脚本直接报错
而不是给出错误的分层数字；多流场景只用 hot 与 cold 两步。

用法：
  python3 lat_breakdown.py --data kv_e4m3.pt --size 4736 --cpu 12
  python3 lat_breakdown.py --synthetic 4 --dtype e4m3 --steps hot,sizes
  python3 lat_breakdown.py --data kv_e5m2.pt --no-cold --json lat.json

退出码：0 = 完成所选步骤；1 = 无损校验失败；2 = 参数/环境错误。
"""
import argparse
import json
import os
import sys
import time

MB = 1024 * 1024


def die(msg, code=2):
    print(f"[lat_breakdown] ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def parse_args():
    ap = argparse.ArgumentParser(
        description="ZipNN 小载荷解压时延分解",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("--data", help="FP8 负载（.pt 或 .bin）")
    ap.add_argument("--dtype", help="e4m3/e5m2（.bin 必填，.pt 可自动识别）")
    ap.add_argument("--synthetic", type=float, metavar="MB",
                    help="无数据自测：合成该大小负载（时延量级可参考，压缩率无意义）")
    ap.add_argument("--size", type=int, default=4736, help="被测原始字节数")
    ap.add_argument("--cpu", type=int, help="绑定核（测量与负载同核）")
    ap.add_argument("--iters-hot", type=int, default=20000)
    ap.add_argument("--iters-in-cold", type=int, default=1500,
                    help="每轮含 4MB 冲刷，次数不宜多")
    ap.add_argument("--iters-all-cold", type=int, default=400,
                    help="每轮含 64MB 冲刷，次数不宜多")
    ap.add_argument("--steps", default="hot,py_vs_c,sizes,cold",
                    help="逗号分隔：hot,py_vs_c,sizes,cold")
    ap.add_argument("--no-cold", action="store_true", help="等价于从 --steps 去掉 cold")
    ap.add_argument("--json", metavar="PATH")
    return ap.parse_args()


def pstats(ns_list):
    s = sorted(ns_list)
    n = len(s)
    return s[n // 2], s[min(int(n * 0.9), n - 1)]


def bench(fn, iters, flush=None):
    """逐次计时；flush 非 None 时每轮先调用 flush() 构造冷态。"""
    out = []
    for _ in range(iters):
        if flush is not None:
            flush()
        t0 = time.perf_counter_ns()
        fn()
        out.append(time.perf_counter_ns() - t0)
    p50, p90 = pstats(out)
    return p50, p90, out


def load_source(args):
    """返回 (raw_bytes, dtype_str)。"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from bench_zipnn import DTYPE_ALIASES, normalize_dtype
    import torch
    if args.synthetic:
        from bench_zipnn import torch_dtype_of
        dtype_str = normalize_dtype(args.dtype) or "float8_e4m3fn"
        tdt = torch_dtype_of(dtype_str)
        torch.manual_seed(1234)
        # --synthetic 的单位是 MB **字节**，元素数必须除以 itemsize；
        # 且必须真的转换到目标 dtype，否则 Huffman 看到的符号分布与声明的 dtype 无关
        n = int(args.synthetic * MB) // tdt.itemsize
        t = torch.randn(n, dtype=torch.float32).to(tdt)
        raw = t.view(torch.uint8).numpy().tobytes()
        print(f"[lat_breakdown] WARN: 合成负载（{dtype_str}, {len(raw) / MB:.1f} MB），"
              "时延量级可参考，压缩率与熵无意义", file=sys.stderr)
        return raw, dtype_str
    if not args.data:
        die("需要 --data <.pt|.bin> 或 --synthetic <MB>")
    if not os.path.isfile(args.data):
        die(f"数据文件不存在：{args.data}")
    if args.data.endswith(".pt"):
        if tuple(int(x) for x in torch.__version__.split(".")[:2]) < (2, 6):
            die("torch < 2.6 的 torch.load 默认 weights_only=False（pickle 风险）")
        t = torch.load(args.data, map_location="cpu", weights_only=True)
        dtype_str = normalize_dtype(args.dtype) or normalize_dtype(str(t.dtype))
        return t.contiguous().view(torch.uint8).numpy().tobytes(), dtype_str
    dtype_str = normalize_dtype(args.dtype)
    if not dtype_str:
        die(".bin 输入必须显式 --dtype")
    with open(args.data, "rb") as f:
        return f.read(), dtype_str


def parse_header_numbuf1(c):
    """复刻 zipnn.decompress_bin 对单流（num_buf=1）的 header 解析。

    返回直调 zipnn_core.combine_dtype 所需的参数。header 布局见 zipnn/zipnn.py
    的 32B header 注释：[5]=byte_reorder、[6]=bit_reorder、[14]=log2(chunk)、
    [16:24]=original_len。
    """
    mv = memoryview(c)
    return (mv[32:],                        # meta + data（去掉 32B header）
            1,                              # num_buf
            mv[6],                          # bit_reorder
            mv[5],                          # byte_reorder
            min(128 * 1024, 2 ** mv[14]),   # compression_chunk（FP8 受 128KB 上限）
            int.from_bytes(mv[16:24], "little"))


def main():
    args = parse_args()

    # 参数校验先于 torch 导入：这些失败路径在没有 torch 的环境里也必须给出
    # 干净的退出码 2，而不是 ImportError 栈（退出码 1）。
    steps = {s.strip() for s in args.steps.split(",") if s.strip()}
    if args.no_cold:
        steps.discard("cold")
    unknown = steps - {"hot", "py_vs_c", "sizes", "cold"}
    if unknown:
        die(f"未知 step：{sorted(unknown)}")
    if not args.data and not args.synthetic:
        die("需要 --data <.pt|.bin> 或 --synthetic <MB>")
    if args.data and not os.path.isfile(args.data):
        die(f"数据文件不存在：{args.data}")
    if args.size <= 0:
        die("--size 需为正整数")

    if args.cpu is not None:
        if not hasattr(os, "sched_setaffinity"):
            die("--cpu 需要 os.sched_setaffinity（Linux）")
        # 绑核失败必须 die(2)：未捕获异常会以 1 退出，被上层读成"无损失败"。
        # sched_setaffinity 按入参分别抛 OSError / ValueError / OverflowError。
        try:
            avail = os.sched_getaffinity(0)
        except (AttributeError, OSError):
            avail = None
        if avail is not None and args.cpu not in avail:
            die(f"--cpu {args.cpu} 不在当前 affinity 掩码内（可用：{sorted(avail)[:8]}"
                f"{'...' if len(avail) > 8 else ''}）")
        try:
            os.sched_setaffinity(0, {args.cpu})
        except (OSError, ValueError, OverflowError) as exc:
            die(f"--cpu {args.cpu} 绑定失败（{type(exc).__name__}: {exc}）；"
                "该 CPU 可能非法、不在 affinity 掩码内或已 offline")
    try:
        import torch
        torch.set_num_threads(1)
    except ImportError:
        die("需要 torch（负载构造与 zipnn 的 torch 输入格式依赖）")

    raw, dtype_str = load_source(args)
    if args.size > len(raw):
        die(f"--size {args.size} 超过负载大小 {len(raw)}")
    src = raw[:args.size]

    from zipnn import ZipNN
    z = ZipNN(method="huffman", input_format="byte",
              bytearray_dtype=dtype_str, threads=1)
    c = z.compress(src)
    decoded = z.decompress(c)
    if bytes(decoded) != src:
        die("无损校验失败：时延数字无意义", code=1)

    multi_stream = dtype_str not in ("float8_e4m3fn", "float8_e5m2")
    if multi_stream and (steps & {"py_vs_c", "sizes"}):
        die(f"dtype={dtype_str} 是多流路径（num_buf>1），py_vs_c/sizes 的 header 直调"
            "未实现；请只用 --steps hot,cold，或换 FP8 负载")

    out = {
        "dtype": dtype_str, "orig_bytes": len(src), "comp_bytes": len(c),
        "ratio": round(len(src) / len(c), 4), "cpu": args.cpu,
        "cpus_allowed": None, "steps": sorted(steps),
    }
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("Cpus_allowed_list"):
                    out["cpus_allowed"] = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass

    print("=" * 78)
    print(f"ZipNN 小载荷解压时延分解 | orig={len(src)}B comp={len(c)}B "
          f"ratio={out['ratio']}x | dtype={dtype_str} | cpu={args.cpu} "
          f"| allowed={out['cpus_allowed']}")
    print("=" * 78)

    if "hot" in steps:
        p50, p90, _ = bench(lambda: z.decompress(c), args.iters_hot)
        out["hot_p50_us"] = round(p50 / 1000, 3)
        out["hot_p90_us"] = round(p90 / 1000, 3)
        # 与 bench_zipnn.py / parallel_bandwidth.py 同口径：MB/s 实为 MiB/s（1024^2）
        out["hot_equiv_mb_s"] = round(len(src) / MB / (p50 / 1e9), 1)
        print(f"\n[1] 端到端热态（流在 L1/L2, n={args.iters_hot}）:")
        print(f"    p50 = {p50 / 1000:8.2f} us   p90 = {p90 / 1000:8.2f} us"
              f"   等效带宽 {out['hot_equiv_mb_s']} MB/s（按原始字节）")

    zipnn_core = None
    if steps & {"py_vs_c", "sizes"}:
        import zipnn_core as _zc
        zipnn_core = _zc

    if "py_vs_c" in steps:
        payload, num_buf, br, byr, chunk, orig_len = parse_header_numbuf1(c)
        if orig_len != len(src):
            die(f"header 解析出的 original_len={orig_len} 与负载 {len(src)} 不符；"
                "header 布局可能已变，分层数字不可信")
        p_all, _, _ = bench(lambda: z.decompress(c), args.iters_hot)
        p_c, _, _ = bench(lambda: zipnn_core.combine_dtype(
            payload, num_buf, br, byr, chunk, orig_len, 1), args.iters_hot)
        out.update({"full_p50_us": round(p_all / 1000, 3),
                    "c_only_p50_us": round(p_c / 1000, 3),
                    "python_layer_us": round((p_all - p_c) / 1000, 3)})
        print("\n[2] 分层（直调 combine_dtype 绕过 Python 层）:")
        print(f"    全链路 p50 = {p_all / 1000:8.2f} us")
        print(f"    仅 C 层 p50 = {p_c / 1000:7.2f} us")
        print(f"    Python 层  = {(p_all - p_c) / 1000:8.2f} us "
              f"({(p_all - p_c) / p_all * 100:.1f}% of 端到端)")
        print("    判读：C 层截距的主体是 pthread create+join（threads=1 也会起线程）；"
              "占比高时杠杆是去线程化/线程池，不是内核")

    if "sizes" in steps:
        import numpy as np
        sizes = [256, 512, 1 << 10, 2 << 10, 4 << 10, 8 << 10,
                 16 << 10, 32 << 10, 64 << 10, 128 << 10, 256 << 10, 384 << 10]
        sizes = [s for s in sizes if s <= len(raw)]
        print("\n[3] 尺寸曲线（拟合 latency = 固定 + 斜率 × 压缩字节）:")
        print(f"    {'orig B':>9}{'comp B':>9}{'全链路us':>11}{'仅C层us':>10}{'Python us':>11}")
        comps, tall, tc = [], [], []
        iters = max(2000, args.iters_hot // 4)
        for n_orig in sizes:
            s = raw[:n_orig]
            cc = z.compress(s)
            pl, nb, br2, byr2, ch, ol = parse_header_numbuf1(cc)
            t1, _, _ = bench(lambda cc=cc: z.decompress(cc), iters)
            t2, _, _ = bench(lambda pl=pl, nb=nb, br2=br2, byr2=byr2, ch=ch, ol=ol:
                             zipnn_core.combine_dtype(pl, nb, br2, byr2, ch, ol, 1), iters)
            comps.append(len(cc))
            tall.append(t1)
            tc.append(t2)
            print(f"    {n_orig:>9}{len(cc):>9}{t1 / 1000:>11.2f}{t2 / 1000:>10.2f}"
                  f"{(t1 - t2) / 1000:>11.2f}")
        comp = np.array(comps, float)
        ta = np.array(tall, float)
        tcv = np.array(tc, float)
        b2, a2 = np.polyfit(comp, ta, 1)
        b1, a1 = np.polyfit(comp, tcv, 1)
        out["size_fit"] = {
            "full": {"fixed_us": round(a2 / 1000, 3), "ns_per_kb_comp": round(b2 * 1024, 1)},
            "c_only": {"fixed_us": round(a1 / 1000, 3), "ns_per_kb_comp": round(b1 * 1024, 1)},
            "points": [{"orig": s, "comp": cb, "full_us": round(t / 1000, 3),
                        "c_us": round(u / 1000, 3)}
                       for s, cb, t, u in zip(sizes, comps, tall, tc)],
        }
        print(f"    C 层拟合:   {a1 / 1000:7.2f} us + {b1 * 1024:6.0f} ns/KB(comp)")
        print(f"    全链路拟合: {a2 / 1000:7.2f} us + {b2 * 1024:6.0f} ns/KB(comp)")
        print("    判读：fixed 是每次调用都要付的机制成本（线程创建/调用边界/分配），"
              "slope 才是内核效率；小载荷下 fixed 主导")

    if "cold" in steps:
        flush_l2 = bytearray(4 << 20)
        flush_l3 = bytearray(64 << 20)
        print("\n[4] 缓存状态分档:")
        p50h, _, _ = bench(lambda: z.decompress(c), min(args.iters_hot, 5000))
        p50i, _, _ = bench(lambda: z.decompress(c), args.iters_in_cold,
                           flush=lambda: sum(flush_l2))
        p50a, _, _ = bench(lambda: z.decompress(c), args.iters_all_cold,
                           flush=lambda: sum(flush_l3))
        out["cold"] = {
            "hot_p50_us": round(p50h / 1000, 3),
            "input_cold_p50_us": round(p50i / 1000, 3),
            "all_cold_p50_us": round(p50a / 1000, 3),
            "input_cold_delta_us": round((p50i - p50h) / 1000, 3),
            "all_cold_delta_us": round((p50a - p50h) / 1000, 3),
        }
        print(f"    全热   p50 = {p50h / 1000:8.2f} us   （流在 L1/L2）")
        print(f"    输入冷 p50 = {p50i / 1000:8.2f} us   （冲 4MB → 流退到 L3）"
              f"   +{(p50i - p50h) / 1000:.1f} us")
        print(f"    全冷   p50 = {p50a / 1000:8.2f} us   （冲 64MB → 流退到 DRAM）"
              f"   +{(p50a - p50h) / 1000:.1f} us")
        print("    注：冷-热差含数据搬运 + 代码路径/TLB 重取，为混合上界")

    print("=" * 78)
    if args.json:
        with open(args.json, "w") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
        print(f"  json = {args.json}")
    sys.exit(0)


if __name__ == "__main__":
    main()
