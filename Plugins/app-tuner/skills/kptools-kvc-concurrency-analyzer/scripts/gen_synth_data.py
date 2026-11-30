# -*- coding: utf-8 -*-
"""kptools-kvc-concurrency-analyzer 合成数据生成器（演示 / 回归测试 / 口径演示用）。

按仿射两段式管道模型生成多并发档 get 打点序列：

    单条耗时 = 传输量 / 有效带宽 + 固定项 + 噪声

生成目录结构（v0 推断格式，详见 references/input-format.md）：

    OUT_DIR/
      conc4/ m_store_get.log + load_kv.log
      conc8/ ...
      ...

时间线模型：每档有 A 个活跃 rank 队列，同 rank 严格串行（每卡同时 1 流），
队列内按利用率 u 插入空闲间隙；同一请求集（同 keys/同 size 基准）跨档复用，
唯一变量 = 客户端并发（通过 A 与 u 表达）。

违规注入（负样本测试）：
  --drift-slope  conc64=0.75   # 该档带宽 x0.75（拥塞：斜率漂移）
  --drift-volume conc16=1.25   # 该档传输量 x1.25（扫参未控制恒定）
  --drift-fixed  conc32=3      # 该档固定项 x3（时延劣化）
"""
import argparse
import math
import os
import random
import sys


def parse_kv_drift(spec):
    """'conc64=0.75,conc32=3' -> {'conc64': 0.75, 'conc32': 3.0}"""
    out = {}
    if not spec:
        return out
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise SystemExit(f"drift 规格非法（应为 LEVEL=mult）: {part}")
        k, v = part.split("=", 1)
        out[k.strip()] = float(v)
    return out


def build_request_set(total_gb, mb_per_key, seed):
    """同一请求集：跨档复用同一 (keys, size) 列表（基准 size 含 ±3% 请求级抖动）。"""
    rng = random.Random(seed)
    # key 数分布：55% 大桶(46-52) / 20% 中(18-30) / 15% 小(6-15) / 10% 极小(1-5)
    reqs = []
    total_mb = total_gb * 1024.0
    acc = 0.0
    while acc < total_mb:
        r = rng.random()
        if r < 0.55:
            keys = rng.randint(46, 52)
        elif r < 0.75:
            keys = rng.randint(18, 30)
        elif r < 0.90:
            keys = rng.randint(6, 15)
        else:
            keys = rng.randint(1, 5)
        size = keys * mb_per_key * rng.uniform(0.97, 1.03)
        reqs.append((keys, size))
        acc += size
    # 截尾到最后不超 total 的 0.5%：保持总量接近目标
    while acc > total_mb * 1.005 and reqs:
        keys, size = reqs.pop()
        acc -= size
    return reqs


def gen_level(reqs, level_name, level_seed, bw, fixed_ms, active_ranks,
              util, dual_ratio, cost_noise, size_noise,
              slope_mult=1.0, volume_mult=1.0, fixed_mult=1.0):
    """生成一个并发档的 (rank, keys, size_mb, cost_ms, ts) 列表，ts 为完成时刻（秒）。"""
    rng = random.Random(level_seed)
    # 检视意见（P2）：--bw 声明单位是 GB/s，但除法需要 MB/ms——此前按 GB/s 数值
    # 直接除 size_mb，生成耗时对应 bw MB/ms，拟合回 GB/s 会系统性低 2.4%
    # （20 生成 → 拟合 19.51/19.53，正是 input-format.md 否定的"1 MB/ms 记作
    # 1 GB/s"）。先换算：1 GB/s = 1024/1000 MB/ms
    bw_l = bw * (1024.0 / 1000.0) * slope_mult
    fixed_l = fixed_ms * fixed_mult
    n = len(reqs)
    # 轮转分配到活跃 rank
    rank_reqs = {r: [] for r in range(active_ranks)}
    for i, (keys, size_base) in enumerate(reqs):
        rank_reqs[i % active_ranks].append((keys, size_base))
    # 每 rank 串行 + 空闲间隙，ts = 完成时刻
    rows = []
    for rank, items in rank_reqs.items():
        # 该 rank 的平均耗时 -> 间隙均值 = (1-u)/u * mean_cost
        costs_est = [s * volume_mult / bw_l + fixed_l for _, s in items]
        mean_cost = sum(costs_est) / len(costs_est) if costs_est else 0.0
        gap_mean = (1.0 - util) / util * mean_cost if util > 0 else 0.0
        t = rng.uniform(0.0, 5.0)  # 起始微抖动
        for keys, size_base in items:
            size = size_base * volume_mult * rng.uniform(1 - size_noise, 1 + size_noise)
            cost = size / bw_l + fixed_l
            cost *= rng.uniform(1 - cost_noise, 1 + cost_noise)
            cost += rng.uniform(-0.3, 0.3)
            t += cost
            rows.append((rank, keys, size, cost, t / 1000.0))  # ms -> s
            if gap_mean > 0:
                t += rng.expovariate(1.0 / gap_mean) if gap_mean > 0 else 0.0
    rows.sort(key=lambda x: x[4])
    return rows, n


def fmt_line(marker, rank, keys, size, cost, ts):
    return (f"[KVC][{marker}] ts={ts:.6f} rank={rank} keys={keys} "
            f"size_mb={size:.2f} cost_ms={cost:.3f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out_dir")
    ap.add_argument("--levels", default="4,8,16,32,64",
                     help="并发档（逗号分隔），目录名 conc<N>")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--total-gb", type=float, default=675.0)
    ap.add_argument("--bw", type=float, default=13.5, help="有效带宽 GB/s")
    ap.add_argument("--fixed-ms", type=float, default=5.7, help="固定项 ms")
    ap.add_argument("--mb-per-key", type=float, default=12.19)
    ap.add_argument("--dual-ratio", type=float, default=1.10)
    ap.add_argument("--ranks", type=int, default=8, help="结构 rank 总数")
    ap.add_argument("--active-ranks", default="3,5,7,8,8",
                    help="各档活跃 rank 数（逗号分隔，与 levels 对应）")
    ap.add_argument("--util", default="0.90,0.96,0.98,0.995,0.995",
                    help="各档 rank 利用率（逗号分隔）")
    ap.add_argument("--cost-noise", type=float, default=0.03)
    ap.add_argument("--size-noise", type=float, default=0.005,
                    help="档内每条 size 相对基准的抖动（跨档总量仍近似恒定）")
    ap.add_argument("--drift-slope", default="", help="如 conc64=0.75")
    ap.add_argument("--drift-volume", default="", help="如 conc16=1.25")
    ap.add_argument("--drift-fixed", default="", help="如 conc32=3,conc64=3")
    ap.add_argument("--force", action="store_true",
                    help="允许覆盖已存在的打点日志（默认拒绝——目录名/文件名与真实采集相同，"
                         "误指到真实扫参结果会静默截断替换原始数据）")
    args = ap.parse_args()

    levels = [int(x) for x in args.levels.split(",")]
    active = [int(x) for x in args.active_ranks.split(",")]
    utils = [float(x) for x in args.util.split(",")]
    if not (len(levels) == len(active) == len(utils)):
        raise SystemExit("levels / active-ranks / util 数量不一致")
    drift_slope = parse_kv_drift(args.drift_slope)
    drift_volume = parse_kv_drift(args.drift_volume)
    drift_fixed = parse_kv_drift(args.drift_fixed)

    reqs = build_request_set(args.total_gb, args.mb_per_key, args.seed)
    total_mb = sum(s for _, s in reqs) / 1024.0

    # 写入前检查全部目标（检视意见）：输出目录/文件名与真实采集一致，指向已有
    # 扫参结果时会截断替换原始 m_store_get.log / load_kv.log——默认拒绝覆盖
    existing = []
    for lv in levels:
        d = os.path.join(args.out_dir, f"conc{lv}")
        for fn in ("m_store_get.log", "load_kv.log"):
            if os.path.isfile(os.path.join(d, fn)):
                existing.append(f"conc{lv}/{fn}")
    if existing and not args.force:
        raise SystemExit(
            "refusing to overwrite existing capture logs (default): "
            + ", ".join(existing)
            + " —— 输出目录疑似真实扫参结果；确认要覆盖请加 --force，"
              "或换一个空目录输出")
    os.makedirs(args.out_dir, exist_ok=True)
    # 合成标记：下游/操作者可凭此区分合成数据与真实采集（检视意见）
    marker = os.path.join(args.out_dir, "SYNTHETIC_DATA.txt")
    with open(marker, "w", encoding="utf-8") as f:
        f.write("本目录由 gen_synth_data.py 生成的合成数据，非真实采集。\n"
                f"生成参数: levels={args.levels} seed={args.seed} "
                f"bw={args.bw} fixed_ms={args.fixed_ms} "
                f"mb_per_key={args.mb_per_key}\n")

    for idx, lv in enumerate(levels):
        name = f"conc{lv}"
        a = min(active[idx], args.ranks)
        slope_m = drift_slope.get(name, 1.0)
        volume_m = drift_volume.get(name, 1.0)
        fixed_m = drift_fixed.get(name, 1.0)
        rows, _ = gen_level(
            reqs, name, args.seed * 1000 + lv, args.bw, args.fixed_ms,
            a, utils[idx], args.dual_ratio, args.cost_noise, args.size_noise,
            slope_mult=slope_m, volume_mult=volume_m, fixed_mult=fixed_m)
        d = os.path.join(args.out_dir, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "m_store_get.log"), "w", encoding="utf-8") as f:
            for rank, keys, size, cost, ts in rows:
                f.write(fmt_line("M_STORE_GET", rank, keys, size, cost, ts) + "\n")
        with open(os.path.join(d, "load_kv.log"), "w", encoding="utf-8") as f:
            rng = random.Random(args.seed * 2000 + lv)
            for rank, keys, size, cost, ts in rows:
                lk_cost = cost * args.dual_ratio * rng.uniform(0.98, 1.02)
                f.write(fmt_line("LOAD_KV", rank, keys, size, lk_cost, ts) + "\n")
        vol = sum(r[2] for r in rows) / 1024.0
        print(f"{name}: n={len(rows)} total={vol:.1f}GB "
              f"active_ranks={a} util={utils[idx]:.2f} "
              f"slope_x={slope_m} volume_x={volume_m} fixed_x={fixed_m}")

    print(f"请求集（基准）: n={len(reqs)} total={total_mb:.1f}GB "
          f"mb_per_key={args.mb_per_key} bw={args.bw}GB/s fixed={args.fixed_ms}ms")
    print(f"输出目录: {os.path.abspath(args.out_dir)}")


if __name__ == "__main__":
    main()
