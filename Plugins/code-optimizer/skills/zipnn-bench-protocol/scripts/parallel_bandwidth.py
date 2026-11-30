#!/usr/bin/env python3
"""ZipNN 整机并发带宽：每核一个绑定 worker，同步窗口聚合带宽（GB/s）。

用途：单核口径回答"一个核多快"，本脚本回答"整机能到多少"，并暴露
扩展效率问题（SMT 兄弟核争用、NUMA 跨节点、内存带宽饱和、线程不均衡）。

聚合口径（重要）：各 worker 独立启动、独立预热会让测量窗口互相错开，
"把各自最快一轮相加"会高估聚合带宽。本脚本用 Barrier 让所有 worker 在
同一时刻进入计时段，聚合带宽 = 窗口内总字节数 / 窗口实际墙钟耗时
（取各 worker 墙钟的最大值作为公共窗口）。每核峰值另列，不与聚合混用。

内存前置：worker 数 × 每 worker 数据量 × 副本系数 = 峰值驻留。副本系数按
实际分配计：父进程持有 1 份负载，每个子进程 spawn 反序列化得 1 份、
compress 前再克隆 1 份（因为 compress 会原地重排输入），即 1 + 2×workers。
默认每 worker 切片到 64MB；预估超过 --mem-budget-gb（默认 64GB）直接拒绝
执行并给出可用的 --per-worker-mb 上限。

用法：
  python3 parallel_bandwidth.py --cpus 0-15 --data kv_e4m3.pt --dtype e4m3
  python3 parallel_bandwidth.py --cpus all-physical --data kv.pt --per-worker-mb 32
  python3 parallel_bandwidth.py --cpus 0,2,4,6 --synthetic 64 --dtype bf16 --json agg.json

退出码：0 = 全部 worker 成功；1 = 有 worker 失败或超时；2 = 参数/环境错误。
"""
import argparse
import json
import multiprocessing as mp
import os
import queue
import statistics
import sys
import time

MB = 1024 * 1024
# 峰值驻留副本系数：父进程 1 份 + 每 worker 2 份（spawn 反序列化 + compress 前克隆）
COPY_FACTOR_PARENT = 1
COPY_FACTOR_PER_WORKER = 2


def die(msg, code=2):
    print(f"[parallel_bandwidth] ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def read_siblings(cpu):
    path = f"/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list"
    try:
        with open(path) as f:
            spec = f.read().strip()
    except OSError:
        return [cpu]
    out = []
    for part in spec.split(","):
        if "-" in part:
            lo, hi = part.split("-")
            out.extend(range(int(lo), int(hi) + 1))
        elif part.isdigit():
            out.append(int(part))
    return out or [cpu]


def online_cpus():
    try:
        return sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return list(range(os.cpu_count() or 1))


def expand_cpu_spec(spec):
    """'all' / 'all-physical' / '0-15' / '0,2,4' / '0-3,8' → 排序去重 CPU 列表。

    所有分支的返回值都保证落在当前 affinity 掩码内：all-physical 的兄弟核组
    来自 sysfs，可能包含掩码外的 CPU（鲲鹏机器兄弟核是间隔编号，如 cpu0 的
    兄弟是 cpu192；在 taskset -c 192 下 min(group)=0 就不可用），因此必须
    先与掩码取交集再选代表核。
    """
    spec = str(spec).strip()
    avail = set(online_cpus())
    if not avail:
        die("当前进程 affinity 掩码为空，无法选核")
    if spec in ("all", "*"):
        return sorted(avail)
    if spec in ("all-physical", "physical"):
        seen, out = set(), []
        for cpu in sorted(avail):
            group = tuple(sorted(read_siblings(cpu)))
            if group in seen:
                continue
            seen.add(group)
            # 只从"掩码内"的兄弟核里选代表，否则会选出不可绑定的 CPU
            usable = [c for c in group if c in avail]
            if not usable:
                continue
            out.append(min(usable))
        if not out:
            die("当前 affinity 掩码下无法覆盖任何物理核，请放开 taskset 或改用 --cpus 列表")
        return sorted(out)
    out = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = part.split("-", 1)
            if not (lo.isdigit() and hi.isdigit()):
                die(f"无法解析 CPU 范围：{part}")
            out.update(range(int(lo), int(hi) + 1))
        elif part.isdigit():
            out.add(int(part))
        else:
            die(f"无法解析 CPU 规格：{part}")
    if not out:
        die(f"CPU 规格为空：{spec}")
    missing = sorted(out - avail)
    if missing:
        die(f"CPU {missing} 不在可用集合内（affinity/online）：{sorted(avail)[:8]}...")
    return sorted(out)


def smt_conflicts(cpus):
    """返回同一物理核上被同时占用的兄弟核对（争用会压低单 worker 带宽）。"""
    groups = {}
    for cpu in cpus:
        groups.setdefault(tuple(sorted(read_siblings(cpu))), []).append(cpu)
    return [g for g in groups.values() if len(g) > 1]


def worker(cpu, args, payload_spec, barrier, result_q):
    """单个核的测量体。任何失败都必须投递结果并 abort barrier，否则父进程会挂死。"""

    def fail(msg):
        try:
            result_q.put({"ok": False, "cpu": cpu, "error": msg})
        except Exception:                              # noqa: BLE001
            pass
        try:
            barrier.abort()                            # 释放其他 worker
        except Exception:                              # noqa: BLE001
            pass

    # 绑核必须在 try 内：目标 CPU 不在掩码内时 sched_setaffinity 抛 OSError，
    # 若发生在 try 之外，子进程直接死亡且不投递结果 → 父进程在 q.get() 永久阻塞。
    try:
        os.sched_setaffinity(0, {cpu})
    except OSError as exc:
        return fail(f"sched_setaffinity({cpu}) 失败：{exc}（CPU 不在 affinity 掩码内或已 offline）")

    try:
        import torch
        torch.set_num_threads(1)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from bench_zipnn import make_zipnn, verify_lossless

        kind, source, dtype_str = payload_spec
        # source 是 spawn 反序列化出来的本进程副本；compress 会原地重排输入，
        # 因此压缩用一份克隆，source 本身留作无损参照（不再多克隆一份）。
        original = source
        work = source.clone() if kind == "torch" else bytes(source)
        nbytes = len(work) if kind == "byte" else work.nelement() * work.element_size()
        size_mb = nbytes / MB
        z = make_zipnn(kind, dtype_str, args.threads)

        # ---- 准备阶段（不计时）：各自压缩 + 预热，完成后在 barrier 汇合 ----
        t0 = time.perf_counter()
        compressed = z.compress(work)
        comp_t = time.perf_counter() - t0
        # compress 是否原地改写了输入（BF16/FP16/FP32 会，FP8 不会）
        mutated = (not torch.equal(work, original)) if kind == "torch" else None
        del work                                        # 立刻释放克隆，降低峰值驻留
        lossless = verify_lossless(kind, original, z.decompress(compressed), dtype_str)

        dec_times = []
        barrier.wait(timeout=args.barrier_timeout)      # 同步：所有 worker 同时进入计时段

        # ---- 计时段（同步窗口）----
        w0 = time.perf_counter()
        for _ in range(args.iterations):
            t1 = time.perf_counter()
            decoded = z.decompress(compressed)
            dec_times.append(time.perf_counter() - t1)
            del decoded
        w1 = time.perf_counter()

        result_q.put({
            "ok": True, "cpu": cpu, "dtype": dtype_str, "size_mb": round(size_mb, 3),
            "ratio": round(nbytes / len(compressed), 4) if len(compressed) else None,
            "comp_mb_s": round(size_mb / comp_t, 2) if comp_t else None,
            # 同步窗口口径：窗口内总字节 / 窗口墙钟
            "window_bytes": nbytes * args.iterations,
            "window_s": round(w1 - w0, 6),
            "win_dec_mb_s": round(nbytes * args.iterations / MB / (w1 - w0), 2) if w1 > w0 else None,
            # 每核峰值（各自最快一轮），仅用于离散度观察，不可相加当聚合带宽
            "dec_mb_s_peak": round(size_mb / min(dec_times), 2) if dec_times else None,
            "dec_mb_s_avg": round(size_mb / statistics.fmean(dec_times), 2) if dec_times else None,
            "lossless": lossless,
            "input_mutated_inplace": mutated,
        })
    except Exception as exc:                             # noqa: BLE001 - worker 边界
        fail(f"{type(exc).__name__}: {exc}")


def build_payload(args):
    """加载一次负载并按 --per-worker-mb 切片；返回 (kind, payload, dtype_str, nbytes)。"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from bench_zipnn import load_payload
    ns = argparse.Namespace(**vars(args))
    ns.max_bytes = args.max_bytes
    kind, payload, dtype_str, nbytes = load_payload(ns)
    limit = int(args.per_worker_mb * MB) if args.per_worker_mb else 0
    if limit and nbytes > limit:
        if kind == "torch":
            # 张量切片按元素计，必须换算，否则实际驻留会是预期的 element_size 倍
            elem = payload.element_size()
            keep = (limit // elem) * elem
            payload = payload[: keep // elem]
        else:
            keep = limit
            payload = payload[:keep]
        nbytes = keep
        print(f"[parallel_bandwidth] 每 worker 切片至 {nbytes / MB:.1f} MB"
              f"（--per-worker-mb {args.per_worker_mb}）")
    return kind, payload, dtype_str, nbytes


def main():
    ap = argparse.ArgumentParser(
        description="ZipNN 每核绑定并发聚合带宽（同步窗口口径）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("--cpus", required=True,
                    help="CPU 规格：all / all-physical / 0-15 / 0,2,4 / 0-3,8")
    ap.add_argument("--data", help=".pt 张量或 .bin 原始字节流")
    ap.add_argument("--dtype", help=".bin 必填；.pt 可自动识别")
    ap.add_argument("--synthetic", type=float, metavar="MB", help="合成负载（结论无效）")
    ap.add_argument("--max-bytes", type=int, help="只读取 .bin 前 N 字节")
    ap.add_argument("--per-worker-mb", type=float, default=64.0,
                    help="每 worker 数据切片上限（MB）；0 = 不切片")
    ap.add_argument("--iterations", "-n", type=int, default=3)
    ap.add_argument("--threads", type=int, default=1,
                    help="每 worker 的 ZipNN 线程数（并发口径应为 1）")
    ap.add_argument("--mem-budget-gb", type=float, default=64.0,
                    help="峰值驻留预算（GB），超出则拒绝执行")
    ap.add_argument("--barrier-timeout", type=float, default=600.0,
                    help="worker 同步与结果等待超时（秒）")
    ap.add_argument("--json", metavar="PATH")
    args = ap.parse_args()

    cpus = expand_cpu_spec(args.cpus)
    if args.threads != 1:
        print(f"[parallel_bandwidth] WARN: threads={args.threads} 且每 worker 绑单核，"
              "线程会互相争用同一核；整机并发口径应为 --threads 1", file=sys.stderr)
    conflicts = smt_conflicts(cpus)
    if conflicts:
        print(f"[parallel_bandwidth] WARN: {len(conflicts)} 组 SMT 兄弟核被同时占用"
              f"（如 {conflicts[0]}），单 worker 带宽会被压低；要测物理核聚合请用 "
              "--cpus all-physical", file=sys.stderr)

    kind, payload, dtype_str, nbytes = build_payload(args)
    # 峰值驻留按实际副本数估算，不是 1 份/worker
    copies = COPY_FACTOR_PARENT + COPY_FACTOR_PER_WORKER * len(cpus)
    est_gb = copies * nbytes / 1024 ** 3
    print("=" * 76)
    print(f"ZipNN parallel bandwidth | workers={len(cpus)} | dtype={dtype_str} | "
          f"per-worker={nbytes / MB:.1f} MB | iterations={args.iterations}")
    print(f"预计峰值驻留≈{est_gb:.1f} GB（副本系数 {copies} = 父进程 {COPY_FACTOR_PARENT}"
          f" + 每 worker {COPY_FACTOR_PER_WORKER}×{len(cpus)}：spawn 反序列化 + compress 前克隆）")
    print(f"cpus: {cpus if len(cpus) <= 24 else str(cpus[:24])[:-1] + ', ...]'}")
    print("=" * 76)
    if est_gb > args.mem_budget_gb:
        per_worker_max = (args.mem_budget_gb * 1024 ** 3 / copies) / MB
        die(f"预计峰值驻留 {est_gb:.1f} GB 超过预算 {args.mem_budget_gb:.0f} GB；"
            f"当前配置下 --per-worker-mb 需 ≤ {per_worker_max:.1f}，"
            f"或减少 worker 数（--cpus）")

    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    barrier = ctx.Barrier(len(cpus))
    spec = (kind, payload, dtype_str)
    procs = [ctx.Process(target=worker, args=(c, args, spec, barrier, q)) for c in cpus]
    for p in procs:
        p.start()

    # 带超时收集：任何子进程异常退出（OOM killer、非 Exception 路径）都不会
    # 让父进程永久阻塞在 q.get()
    results, deadline = [], time.monotonic() + args.barrier_timeout
    for _ in procs:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            results.append(q.get(timeout=remaining))
        except queue.Empty:
            break
    for p in procs:
        p.join(timeout=max(0.0, deadline - time.monotonic()))
    reported = {r.get("cpu") for r in results}
    for p, cpu in zip(procs, cpus):
        if cpu not in reported:
            results.append({
                "ok": False, "cpu": cpu,
                "error": f"worker 未返回结果（exitcode={p.exitcode}, "
                         f"alive={p.is_alive()}）；超时或被信号杀死",
            })
            if p.is_alive():
                p.terminate()

    ok = [r for r in results if r.get("ok")]
    bad = [r for r in results if not r.get("ok")]
    for r in sorted(ok, key=lambda x: x["cpu"]):
        print(f"  cpu{r['cpu']:<4} ratio={r['ratio']}  comp={r['comp_mb_s']:>8} MB/s  "
              f"win_dec={r['win_dec_mb_s']:>8} MB/s  peak={r['dec_mb_s_peak']:>8} MB/s  "
              f"lossless={r['lossless']}")
    for r in sorted(bad, key=lambda x: x.get("cpu", -1)):
        print(f"  cpu{r.get('cpu'):<4} FAILED: {r['error']}", file=sys.stderr)

    summary = {
        "workers": len(cpus), "ok": len(ok), "failed": len(bad),
        "dtype": dtype_str, "per_worker_mb": round(nbytes / MB, 3),
        "smt_conflicts": conflicts, "threads": args.threads,
        "mem_estimate_gb": round(est_gb, 2), "mem_copies": copies,
        "errors": [r["error"] for r in bad],
    }
    if ok:
        # 聚合带宽 = 同步窗口内总字节 / 公共窗口墙钟（各 worker 墙钟的最大值）
        total_bytes = sum(r["window_bytes"] for r in ok)
        window_s = max(r["window_s"] for r in ok)
        agg_dec = total_bytes / MB / window_s if window_s > 0 else None
        tot_c = sum(r["comp_mb_s"] for r in ok if r["comp_mb_s"])
        win = [r["win_dec_mb_s"] for r in ok if r["win_dec_mb_s"]]
        peak = [r["dec_mb_s_peak"] for r in ok if r["dec_mb_s_peak"]]
        summary.update({
            # 压缩仍是各自独立窗口（压缩在 barrier 之前完成），标注为"非同步、仅供量级参考"
            "total_comp_gb_s_unsynced": round(tot_c / 1024, 3),
            "total_dec_gb_s": round(agg_dec / 1024, 3) if agg_dec else None,
            "window_s": round(window_s, 6),
            "per_worker_win_dec_median": round(statistics.median(win), 2) if win else None,
            "per_worker_peak_median": round(statistics.median(peak), 2) if peak else None,
            "per_worker_peak_min": round(min(peak), 2) if peak else None,
            "per_worker_peak_max": round(max(peak), 2) if peak else None,
            "dec_imbalance": round(max(peak) / min(peak), 3) if peak and min(peak) > 0 else None,
            "lossless_all": all(r["lossless"] for r in ok),
            "ratios": sorted({r["ratio"] for r in ok}),
        })
        print("-" * 76)
        print(f"  聚合解压带宽（同步窗口）= {summary['total_dec_gb_s']} GB/s "
              f"| 窗口 {window_s:.3f}s | workers={len(ok)}/{len(cpus)}")
        print(f"  压缩带宽（各 worker 独立窗口，不可相加当聚合值）= "
              f"{summary['total_comp_gb_s_unsynced']} GB/s")
        if peak:
            print(f"  每核峰值解压 median={summary['per_worker_peak_median']} "
                  f"min={summary['per_worker_peak_min']} max={summary['per_worker_peak_max']} MB/s "
                  f"imbalance={summary['dec_imbalance']}x")
            print("  判读：imbalance 明显 >1 或 median 远低于单核基线 → 存在争用"
                  "（SMT 兄弟核 / NUMA 跨节点 / 内存带宽饱和），先排除争用再谈扩展性")
        if len(summary["ratios"]) > 1:
            print("  WARN: worker 间压缩率不一致 —— 数据切片或实现存在非确定性", file=sys.stderr)
        if not summary["lossless_all"]:
            print("  WARN: 存在无损校验失败的 worker，带宽数字不可用", file=sys.stderr)
    if args.json:
        with open(args.json, "w") as f:
            json.dump({"summary": summary, "workers": sorted(ok, key=lambda x: x["cpu"])},
                      f, indent=2, ensure_ascii=False)
        print(f"  json = {args.json}")
    sys.exit(0 if not bad and ok else 1)


if __name__ == "__main__":
    main()
