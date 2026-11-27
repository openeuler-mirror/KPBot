# -*- coding: utf-8 -*-
"""KVC 传输并发弹性分析：仿射两段式管道『单条耗时 = 传输量 ÷ 有效带宽 + 固定项』验证与解读。

输入：多并发档 get 打点序列目录（kvc-engine-log-collect 产物，v0 推断格式）：

    ROOT/
      conc4/  m_store_get.log + load_kv.log
      conc8/  ...
      ...

输出：Markdown 报告（stdout + 默认落盘 kvc_concurrency_report.md）。

分析项（全部脚本计算，禁止手算）：
  1. 各档独立仿射拟合（size—cost）：斜率带宽 / 固定项 / R²；keys—cost：每 key 斜率
  2. 跨档斜率重合 + 每 key 耗时中位数稳定 → 公式成立判定（先验证再用）
  3. 同传输量桶 p50 跨档对比 → 单条不劣化检验
  4. Σ传输量 ÷ load 窗口 → 聚合吞吐曲线 + 封顶点
  5. 隐含在传流数 = 聚合 ÷ 单条 p50 带宽（不是 ÷ 并发数）
  6. 两工作区分界 = 固定项 ÷ 每 key 斜率
  7. 双口径自洽：Σ load_kv ÷ Σ m_store_get（调度开销）
  8. 传输量恒定检查（扫参控制变量护住，不恒定则斜率不可比）
"""
import argparse
import glob
import math
import os
import re
import sys

LEVEL_DIR_RE = re.compile(r"^(?:conc|c)[\-_]?(\d+)$", re.IGNORECASE)
LINE_KV_RE = re.compile(r"(\w+)=(-?\d+(?:\.\d+)?)")
MARKER_RE = re.compile(r"\[KVC\]\[(M_STORE_GET|LOAD_KV)\]")

GB = 1024.0  # MB per GB（与采集口径一致，二进制 MB）


# ---------- 基础统计 ----------

def median(vals):
    s = sorted(vals)
    n = len(s)
    if n == 0:
        return None
    if n % 2:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) / 2.0


def linfit(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
    ss_tot = sum((y - my) ** 2 for y in ys)
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0
    return slope, intercept, r2


def robust_fit(xs, ys):
    """最小二乘 + 一轮 3σ 残差剔除重拟合（抗脏点）。"""
    fit = linfit(xs, ys)
    if fit is None:
        return None
    slope, intercept, r2 = fit
    n = len(xs)
    if n >= 30:
        resid = [y - (slope * x + intercept) for x, y in zip(xs, ys)]
        sigma = math.sqrt(sum(r * r for r in resid) / n)
        if sigma > 0:
            keep = [(x, y) for x, y, r in zip(xs, ys, resid) if abs(r) <= 3 * sigma]
            if 0 < len(keep) < n and len(keep) >= 10:
                fit2 = linfit([x for x, _ in keep], [y for _, y in keep])
                if fit2:
                    return (*fit2, len(keep))
    return slope, intercept, r2, n


def rel_dev(vals, center):
    """各值相对中心值的最大偏差（比例）。

    空列表/无中心返回 None——调用方必须把 None 视为"无有效数据"（不可判
    一致性），否则全档拟合失败时会空洞通过一致性检查（先验证再解读的护栏
    恰恰在这种时刻失效）。
    """
    if not vals or center is None or center == 0:
        return None, None
    dev = max(abs(v - center) / abs(center) for v in vals)
    return dev, max(vals) - min(vals)


# ---------- 输入解析 ----------

def parse_log_file(path):
    """解析打点行。size_mb/cost_ms 必须为正（log 桶与带宽除法的前提），
    非法行跳过并计数（返回 (rows, skipped)），不让单行脏数据杀死全分析。"""
    rows = []
    skipped = 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            kv = {k: float(v) for k, v in LINE_KV_RE.findall(line)}
            if "ts" not in kv or "size_mb" not in kv or "cost_ms" not in kv:
                continue
            if not (kv["size_mb"] > 0 and kv["cost_ms"] > 0):
                skipped += 1
                continue
            rows.append({
                "ts": kv["ts"],
                "size_mb": kv["size_mb"],
                "cost_ms": kv["cost_ms"],
                "keys": kv.get("keys"),
                "rank": kv.get("rank"),
            })
    return rows, skipped


def discover_caliber_files(level_dir):
    """返回 {'m_store_get': path, 'load_kv': path}（缺则 None）。"""
    out = {"m_store_get": None, "load_kv": None}
    for path in sorted(glob.glob(os.path.join(level_dir, "*.log"))):
        base = os.path.basename(path).lower()
        if base.startswith("m_store_get"):
            out["m_store_get"] = path
        elif base.startswith("load_kv"):
            out["load_kv"] = path
    if out["m_store_get"] is None or out["load_kv"] is None:
        # 回退：按行内 marker 判别
        for path in sorted(glob.glob(os.path.join(level_dir, "*.log"))):
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    head = "".join(next(f, "") for _ in range(200))
            except OSError:
                continue
            m = MARKER_RE.search(head)
            if m:
                key = m.group(1).lower()
                if out[key] is None:
                    out[key] = path
    return out


def load_root(root):
    levels = {}
    for entry in sorted(os.listdir(root)):
        full = os.path.join(root, entry)
        if not os.path.isdir(full):
            continue
        m = LEVEL_DIR_RE.match(entry)
        if not m:
            continue
        files = discover_caliber_files(full)
        rows_primary = []
        rows_lk = []
        skipped = 0
        if files["m_store_get"]:
            rows_primary, sk = parse_log_file(files["m_store_get"])
            skipped += sk
        if files["load_kv"]:
            rows_lk, sk = parse_log_file(files["load_kv"])
            skipped += sk
        # 双口径都没有 .log：跳过该档
        if not rows_primary and not rows_lk:
            continue
        primary = rows_primary if rows_primary else rows_lk
        levels[entry] = {
            "conc": int(m.group(1)),
            "rows": primary,
            "rows_lk": rows_lk if rows_primary else None,  # 无主口径时 lk 已作主口径
            "primary_name": "m_store_get" if rows_primary else "load_kv",
            "skipped": skipped,
        }
    return dict(sorted(levels.items(), key=lambda kv: kv[1]["conc"]))


# ---------- 单档分析 ----------

def analyze_level(name, info):
    rows = info["rows"]
    rows_lk = info["rows_lk"]
    n = len(rows)
    ts = [r["ts"] for r in rows]
    window_s = (max(ts) - min(ts)) if n >= 2 else 0.0
    total_gb = sum(r["size_mb"] for r in rows) / GB
    agg = total_gb / window_s if window_s > 0 else 0.0

    sizes = [r["size_mb"] for r in rows]
    costs = [r["cost_ms"] for r in rows]
    fit = robust_fit(sizes, costs)
    bw = fixed = r2 = None
    n_fit = n
    if fit:
        slope, intercept, r2, n_fit = fit
        bw = 1.0 / slope if slope > 0 else None  # ms/MB -> GB/s
        fixed = intercept

    has_keys = all(r["keys"] not in (None, 0) for r in rows) and n > 0
    perkey_slope = perkey_fixed = perkey_med = None
    if has_keys:
        keys = [r["keys"] for r in rows]
        kfit = robust_fit(keys, costs)
        if kfit:
            perkey_slope, perkey_fixed, _, _ = kfit
        perkey_med = median([c / k for c, k in zip(costs, keys)])

    p50_bw = median([s / c for s, c in zip(sizes, costs) if c > 0])
    streams = agg / p50_bw if p50_bw else None

    # rank 利用率（结构证据：活跃 rank 数 × 每卡 1 流）
    ranks = None
    active_ranks = None
    if all(r["rank"] is not None for r in rows) and n > 0 and window_s > 0:
        by_rank = {}
        for r in rows:
            by_rank.setdefault(int(r["rank"]), []).append(r["cost_ms"])
        ranks = sorted((rk, sum(cs) / 1000.0 / window_s) for rk, cs in by_rank.items())
        active_ranks = sum(1 for _, u in ranks if u >= 0.05)

    # 双口径
    dual_ratio = dual_count_ratio = None
    if rows_lk:
        sum_lk = sum(r["cost_ms"] for r in rows_lk)
        sum_msg = sum(costs)
        if sum_msg > 0:
            dual_ratio = sum_lk / sum_msg
        dual_count_ratio = len(rows_lk) / n if n else None

    return {
        "name": name, "conc": info["conc"], "n": n, "n_fit": n_fit,
        "total_gb": total_gb, "window_s": window_s, "agg": agg,
        "fit_bw": bw, "fit_fixed": fixed, "fit_r2": r2,
        "perkey_slope": perkey_slope, "perkey_fixed": perkey_fixed,
        "perkey_med": perkey_med, "p50_single_bw": p50_bw, "streams": streams,
        "ranks": ranks, "active_ranks": active_ranks,
        "dual_ratio": dual_ratio, "dual_count_ratio": dual_count_ratio,
        "rows": rows, "primary_name": info["primary_name"],
    }


# ---------- 跨档分析 ----------

def bucket_key(size_mb):
    """10% 对数桶：同请求集跨档可比。"""
    return int(round(math.log(size_mb) / math.log(1.1)))


def analyze_cross(levels, opts):
    res = {"warnings": []}
    names = [lv["name"] for lv in levels.values()]
    concs = [lv["conc"] for lv in levels.values()]
    if len(levels) < 2:
        res["warnings"].append("仅 1 个并发档，跨档对比无意义（扫参需 ≥2 档）")

    # --- 传输量恒定（控制变量） ---
    totals = [lv["total_gb"] for lv in levels.values()]
    mean_gb = sum(totals) / len(totals) if totals else 0
    vol_spread = max(abs(t - mean_gb) / mean_gb for t in totals) if mean_gb else 0
    res["volume"] = {"levels_gb": totals, "mean_gb": mean_gb,
                     "spread": vol_spread, "constant": vol_spread <= opts.volume_tol}

    # --- 斜率重合 / 固定项稳定 / 每 key 中位稳定 ---
    # 一致性只对"全部档位都拟合成功"的数据下结论：任一档缺拟合 → 判
    # "不可判定"（空列表偏差按 None 处理，绝不当作 0 偏差空洞通过）。
    n_levels = len(levels)
    bws = [lv["fit_bw"] for lv in levels.values() if lv["fit_bw"]]
    bw_med = median(bws)
    bw_dev, _ = rel_dev(bws, bw_med)
    fixeds = [lv["fit_fixed"] for lv in levels.values() if lv["fit_fixed"]]
    fixed_med = median(fixeds)
    fixed_dev, _ = rel_dev(fixeds, fixed_med)
    pk_meds = [lv["perkey_med"] for lv in levels.values() if lv["perkey_med"]]
    pk_med = median(pk_meds)
    pk_dev, _ = rel_dev(pk_meds, pk_med)
    fit_missing = [lv["name"] for lv in levels.values()
                   if not (lv["fit_bw"] and lv["fit_fixed"])]
    has_keys_any = bool(pk_meds)
    pk_missing = [lv["name"] for lv in levels.values() if lv["perkey_med"] is None] \
        if has_keys_any else []
    fits_complete = (n_levels >= 2 and not fit_missing and not pk_missing)
    res["formula"] = {
        "bw_list": bws, "bw_median": bw_med, "bw_spread": bw_dev,
        "bw_consistent": bw_dev is not None and bw_dev <= opts.bw_tol,
        "fixed_list": fixeds, "fixed_median": fixed_med, "fixed_spread": fixed_dev,
        "fixed_consistent": fixed_dev is not None and fixed_dev <= opts.stable_tol,
        "pk_list": pk_meds, "pk_median": pk_med, "pk_spread": pk_dev,
        "pk_consistent": pk_dev is not None and pk_dev <= opts.stable_tol,
        "fit_missing": fit_missing, "pk_missing": pk_missing,
        "fits_complete": fits_complete, "pk_required": has_keys_any,
    }

    # --- 公式判定（先验证再用；传输量不恒定则不可比；拟合不全则不可判定） ---
    f = res["formula"]
    attribution = []
    if not res["volume"]["constant"]:
        worst_i = max(range(len(totals)), key=lambda i: abs(totals[i] - mean_gb))
        attribution.append(
            f"传输量未恒定：{names[worst_i]} Σ={totals[worst_i]:.1f} GB，"
            f"偏离均值 {abs(totals[worst_i] - mean_gb) / mean_gb:.1%}（阈值 {opts.volume_tol:.0%}）"
            f"——未控制变量的扫参，斜率/斜率带宽不可比，先修扫参设计")
    if not fits_complete:
        if fit_missing:
            attribution.append(
                f"拟合失败/数据不足：{', '.join(fit_missing)} 档未能完成仿射拟合"
                "（有效行数 <3 或 size 无差异）——先补数据或修打点，公式验证不可判定")
        if pk_missing:
            attribution.append(
                f"每 key 中位缺失：{', '.join(pk_missing)} 档缺 keys 字段——"
                "第三支柱（每 key 耗时稳定）无法验证，公式验证不可判定")
        if n_levels < 2:
            attribution.append("并发档 <2，跨档一致性无从谈起——公式验证不可判定")
    for lv in levels.values():
        if lv["fit_bw"] and bw_med and abs(lv["fit_bw"] - bw_med) / bw_med > opts.bw_tol:
            attribution.append(
                f"{lv['name']} 拟合带宽 {lv['fit_bw']:.2f} GB/s，"
                f"偏离中位 {abs(lv['fit_bw'] - bw_med) / bw_med:.1%}"
                f"（阈值 {opts.bw_tol:.0%}）→ 斜率漂移"
                f"（{'低于' if lv['fit_bw'] < bw_med else '高于'}中位，"
                f"{'高档拥塞/带宽退化' if lv['fit_bw'] < bw_med else '低档未吃满带宽'}）")
        if lv["fit_fixed"] and fixed_med and abs(lv["fit_fixed"] - fixed_med) / fixed_med > opts.stable_tol:
            attribution.append(
                f"{lv['name']} 固定项 {lv['fit_fixed']:.2f} ms，"
                f"偏离中位 {abs(lv['fit_fixed'] - fixed_med) / fixed_med:.1%}"
                f"（阈值 {opts.stable_tol:.0%}）→ 固定项膨胀（调度/同步耦合）")
        if lv["perkey_med"] and pk_med and abs(lv["perkey_med"] - pk_med) / pk_med > opts.stable_tol:
            attribution.append(
                f"{lv['name']} 每 key 耗时中位 {lv['perkey_med']:.3f} ms，"
                f"偏离中位 {abs(lv['perkey_med'] - pk_med) / pk_med:.1%}"
                f"（阈值 {opts.stable_tol:.0%}）→ 固定项膨胀/调度耦合")
    f["attribution"] = attribution
    if not res["volume"]["constant"]:
        f["holds"] = False
        f["verdict"] = "不可比"
    elif not fits_complete:
        f["holds"] = False
        f["verdict"] = "不可判定"
    elif f["bw_consistent"] and f["fixed_consistent"] \
            and (f["pk_consistent"] or not has_keys_any):
        f["holds"] = True
        f["verdict"] = "成立"
    else:
        f["holds"] = False
        f["verdict"] = "不成立"

    # --- 池化拟合 + 两工作区分界 ---
    # 池化 per-key 必须同源配对：keys 与 cost 若各自无条件汇集，任一行缺 keys 时
    # zip 会把别的行的 cost 配到这行的 keys 上，斜率/分界静默失真——缺 keys 的行
    # 整行剔除、同源配对，并在 warnings 注明降级（与单档 has_keys 同语义）
    all_rows = [r for lv in levels.values() for r in lv["rows"]]
    all_sizes = [r["size_mb"] for r in all_rows]
    all_costs = [r["cost_ms"] for r in all_rows]
    keys_rows = [r for r in all_rows if r["keys"]]
    if keys_rows and len(keys_rows) < len(all_rows):
        res["warnings"].append(
            f"池化 per-key 拟合只用含 keys 字段的 {len(keys_rows)}/{len(all_rows)} 行"
            "（缺 keys 的行不参与每 key 斜率与两工作区分界）")
    pooled = {}
    pfit = robust_fit(all_sizes, all_costs)
    if pfit:
        slope, intercept, r2, n_used = pfit
        pooled = {"bw": 1.0 / slope if slope > 0 else None,
                  "fixed": intercept, "r2": r2, "n": n_used}
    if keys_rows:
        kfit = robust_fit([r["keys"] for r in keys_rows],
                          [r["cost_ms"] for r in keys_rows])
        if kfit:
            pooled["perkey_slope"] = kfit[0]
            pooled["perkey_fixed"] = kfit[1]
    res["pooled"] = pooled

    boundary = None
    if pooled.get("fixed") and pooled.get("perkey_slope"):
        b_keys = pooled["fixed"] / pooled["perkey_slope"]
        perkey_mb_med = median([r["size_mb"] / r["keys"] for r in keys_rows]) \
            if keys_rows else None
        b_mb = b_keys * perkey_mb_med if perkey_mb_med else None
        boundary = {"keys": b_keys, "mb": b_mb, "perkey_mb_med": perkey_mb_med,
                    "fixed_ms": pooled["fixed"], "perkey_slope": pooled["perkey_slope"],
                    "tokens": b_mb / opts.mb_per_token if (b_mb and opts.mb_per_token) else None}
    res["boundary"] = boundary

    # --- 单条不劣化（同传输量桶 p50 跨档） ---
    base = levels[names[0]]
    buckets_map = {}
    for r in base["rows"]:
        buckets_map.setdefault(bucket_key(r["size_mb"]), []).append(r["size_mb"])
    major = {bk for bk, ss in buckets_map.items() if len(ss) >= 5
             and len(ss) >= 0.05 * base["n"]}
    table = []
    degraded_buckets = []
    for bk in sorted(major, key=lambda b: -len(buckets_map[b])):
        per_level = {}
        for lv in levels.values():
            costs_b = [r["cost_ms"] for r in lv["rows"] if bucket_key(r["size_mb"]) == bk]
            if len(costs_b) >= 3:
                per_level[lv["name"]] = median(costs_b)
        if base["name"] not in per_level:
            continue
        base_p50 = per_level[base["name"]]
        ratio = max(per_level.values()) / base_p50 if base_p50 else None
        row = {"bucket": bk,
               "size_mb_med": median(buckets_map[bk]),
               "n_base": len(buckets_map[bk]),
               "share": len(buckets_map[bk]) / base["n"],
               "p50": per_level, "ratio": ratio,
               "degraded": bool(ratio and ratio > opts.degrade_tol)}
        table.append(row)
        if row["degraded"]:
            degraded_buckets.append(row)
        if len(table) >= 5:
            break
    res["degradation"] = {
        "buckets": table,
        "primary": table[0] if table else None,
        "degraded": bool(degraded_buckets),
        "degraded_buckets": degraded_buckets,
    }

    # --- 聚合吞吐曲线 / 封顶 / 在传流数 ---
    # 封顶判据：并发升高而聚合吞吐增长 < 阈值（百分比）即封顶于前一档。
    # 不设"并发翻倍"前置——细粒度档序（如 4→6→8→10）下翻倍条件永不满足，
    # 会把已平台的曲线误报成"未封顶仍在爬升"。
    aggs = [lv["agg"] for lv in levels.values()]
    growth = [None] + [aggs[i] / aggs[i - 1] - 1 if aggs[i - 1] else None
                       for i in range(1, len(aggs))]
    cap_level = None
    capped = False
    for i in range(1, len(levels)):
        if growth[i] is not None and growth[i] < opts.cap_growth \
                and concs[i] > concs[i - 1]:
            cap_level = names[i - 1]
            capped = True
            break
    res["throughput"] = {"agg": aggs, "growth": growth, "cap_level": cap_level,
                         "capped": capped}
    if opts.max_streams:
        max_streams = max(lv["streams"] for lv in levels.values() if lv["streams"])
        res["throughput"]["streams_util"] = max_streams / opts.max_streams

    return res


# ---------- 报告渲染 ----------

def fmt(v, spec=".2f"):
    return ("{:" + spec + "}").format(v) if v is not None else "-"


def render_md(root, levels, cross, opts):
    L = []
    names = [lv["name"] for lv in levels.values()]
    primary = next(iter(levels.values()))["primary_name"]
    dual_avail = any(lv["rows_lk"] for lv in levels.values())

    L.append("# KVC 传输并发弹性分析报告\n")
    L.append(f"- 输入根目录：`{root}`")
    L.append(f"- 并发档：{', '.join(names)}（共 {len(names)} 档，升序）")
    L.append(f"- 主口径：{primary}（传输器）；" +
             ("对照口径：load_kv（上层）" if dual_avail else "对照口径：缺失（无双口径自洽）"))
    L.append(f"- 判定阈值：斜率重合 ±{opts.bw_tol:.0%}，每 key 中位稳定 ±{opts.stable_tol:.0%}，"
             f"不劣化 {opts.degrade_tol:.2f}，传输量恒定 ±{opts.volume_tol:.0%}，封顶增长 <{opts.cap_growth:.0%}")
    L.append("")

    # 1 公式验证
    L.append("## 1. 公式验证（单条耗时 = 传输量 ÷ 有效带宽 + 固定项）\n")
    L.append("| 并发档 | n | 拟合带宽(GB/s) | 固定项(ms) | R² | 每 key 斜率(ms/key) | 每 key 耗时中位(ms) |")
    L.append("| --- | --- | --- | --- | --- | --- | --- |")
    for lv in levels.values():
        L.append(f"| {lv['name']} | {lv['n']} | {fmt(lv['fit_bw'])} | {fmt(lv['fit_fixed'], '.2f')} "
                  f"| {fmt(lv['fit_r2'], '.4f')} | {fmt(lv['perkey_slope'], '.3f')} "
                  f"| {fmt(lv['perkey_med'], '.3f')} |")
    f = cross["formula"]

    def _spread_txt(x):
        return f"{x:.1%}" if x is not None else "无有效拟合"

    L.append("")
    L.append(f"- 跨档斜率带宽重合：中位 {fmt(f['bw_median'])} GB/s，最大偏移 {_spread_txt(f['bw_spread'])}"
             f"（阈值 ±{opts.bw_tol:.0%}）→ {'重合' if f['bw_consistent'] else '漂移/无数据'}")
    if f.get("fixed_median"):
        L.append(f"- 跨档固定项一致：中位 {fmt(f['fixed_median'], '.2f')} ms，最大偏移 {_spread_txt(f['fixed_spread'])}"
                 f"（阈值 ±{opts.stable_tol:.0%}）→ {'稳定' if f['fixed_consistent'] else '膨胀/无数据'}")
    if f.get("pk_median"):
        L.append(f"- 每 key 耗时中位数：中位 {f['pk_median']:.3f} ms，最大偏移 {_spread_txt(f['pk_spread'])}"
                 f"（阈值 ±{opts.stable_tol:.0%}）→ {'稳定' if f['pk_consistent'] else '不稳定'}")
    L.append("")
    if f["holds"]:
        p = cross["pooled"]
        L.append(f"**公式判定：成立** —— 单条耗时 ≈ 传输量 ÷ {fmt(p.get('bw'))} GB/s + "
                 f"{fmt(p.get('fixed'), '.2f')} ms，各并发档一致，可进入两段式管道解读。")
    elif f["verdict"] == "不可判定":
        L.append("**公式判定：不可判定** —— 存在档位拟合失败/数据不足（先补数据或修打点），"
                 "两段式解读暂缓：")
        for a in f["attribution"]:
            L.append(f"  - {a}")
    else:
        L.append(f"**公式判定：{f['verdict']}** —— 存在耦合，先归因再下结论：")
        for a in f["attribution"]:
            L.append(f"  - {a}")
    L.append("")

    # 2 单条不劣化
    L.append("## 2. 单条不劣化检验（同传输量桶 p50 跨档对比）\n")
    deg = cross["degradation"]
    if deg["buckets"]:
        hdr = "| 传输量桶(中位 MB) | 占比 | " + " | ".join(names) + " | 最大/最低档 |"
        L.append(hdr)
        L.append("| --- | --- | " + " | ".join(["---"] * (len(names) + 1)) + " |")
        for row in deg["buckets"]:
            cells = [fmt(row["p50"].get(n), '.1f') for n in names]
            L.append(f"| ~{row['size_mb_med']:.0f} MB | {row['share']:.0%} | "
                     + " | ".join(cells) + f" | {fmt(row['ratio'], '.2f')} |")
        L.append("")
        pr = deg["primary"]
        if pr:
            L.append(f"主桶 ~{pr['size_mb_med']:.0f} MB（占比 {pr['share']:.0%}）："
                     f"p50 最大/最低档 = {fmt(pr['ratio'], '.2f')}（阈值 {opts.degrade_tol:.2f}）"
                     f"→ {'不劣化' if not pr['degraded'] else '劣化'}")
        if deg["degraded"]:
            for row in deg["degraded_buckets"]:
                worst = max(row["p50"], key=row["p50"].get)
                L.append(f"**劣化桶**：~{row['size_mb_med']:.0f} MB 在 {worst} 档 p50 = "
                         f"{row['p50'][worst]:.1f} ms（最大/最低档 {fmt(row['ratio'], '.2f')}）"
                         f"→ 并发升高引入排队/同步/调度耦合")
        else:
            L.append("并发升高后固定传输量条目耗时不变 → **排除时延/同步在单条层面的主导**（管道弹性成立）。")
    else:
        L.append("（无可比桶：跨档传输量桶未对齐——请求集不同，本检验失效）")
    L.append("")

    # 3 聚合吞吐
    L.append("## 3. 聚合吞吐曲线与封顶\n")
    L.append("| 并发档 | Σ传输量(GB) | load 窗口(s) | 聚合吞吐(GB/s) | 增长 | 隐含在传流数 | 活跃 rank 数 | rank 平均利用率 |")
    L.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for i, lv in enumerate(levels.values()):
        g = cross["throughput"]["growth"][i]
        busy = [u for _, u in (lv["ranks"] or []) if u >= 0.05]
        L.append(f"| {lv['name']} | {lv['total_gb']:.1f} | {lv['window_s']:.1f} "
                 f"| {fmt(lv['agg'])} | {fmt(g, '+.1%') if g is not None else '-'} "
                 f"| {fmt(lv['streams'])} | {lv['active_ranks'] or '-'} "
                 f"| {fmt(sum(busy) / len(busy), '.0%') if busy else '-'} |")
    L.append("")
    L.append("注：在传流数 = 聚合吞吐 ÷ 单条 p50 带宽 —— **不是 ÷ 并发数**"
             "（并发数 ≠ 同时在传的流数，单 rank get 严格串行、每卡同时 1 流）。")
    tp = cross["throughput"]
    L.append("")
    if tp["capped"]:
        L.append(f"**封顶判定：聚合吞吐封顶于 {tp['cap_level']}** —— 其后并发升高而增长 "
                 f"<{opts.cap_growth:.0%}，再加客户端并发无聚合收益。")
    else:
        last_g = tp["growth"][-1] if tp["growth"] else None
        if last_g is not None:
            L.append(f"未封顶：最后一档增长 {last_g:+.1%}，仍在爬升（还有结构余量或未到带宽墙）。")
    if "streams_util" in tp:
        L.append(f"在传流数峰值 ÷ 结构上限（--max-streams {opts.max_streams}）= "
                 f"{tp['streams_util']:.0%}。")
    L.append("")

    # 4 两工作区分界
    L.append("## 4. 两工作区分界\n")
    b = cross["boundary"]
    if b:
        toks = f" ≈ {b['tokens']:.0f} token" if b["tokens"] else ""
        L.append(f"分界 = 固定项 {fmt(b['fixed_ms'], '.2f')} ms ÷ 每 key 斜率 "
                 f"{fmt(b['perkey_slope'], '.3f')} ms/key ≈ **{b['keys']:.1f} keys**"
                 + (f" ≈ **{b['mb']:.0f} MB**{toks}" if b["mb"] else ""))
        L.append("")
        L.append(f"- 大批量区（单条 > {b['mb']:.0f} MB / > {b['keys']:.1f} keys）："
                 "传输量主导 → **带宽敏感**（拥塞/带宽墙问题，收益来自提带宽、加流数）")
        L.append(f"- 小批量区（单条 < {b['mb']:.0f} MB / < {b['keys']:.1f} keys）："
                 "固定开销主导 → **固定项敏感**（提带宽无效，收益来自减固定项/批合并/流水）")
        pr = cross["degradation"]["primary"]
        if pr and cross["pooled"].get("fixed"):
            share = cross["pooled"]["fixed"] / pr["p50"][names[0]]
            L.append(f"- 固定项在主桶条目中仅占 {share:.0%}"
                     f"（{cross['pooled']['fixed']:.1f} / {pr['p50'][names[0]]:.1f} ms）"
                     "——大批量区里固定项不构成『时延敏感』证据，两工作区分开说话。")
        if not cross["formula"]["holds"]:
            L.append("- ⚠️ 公式未验证成立，以上分界仅供参考（先归因漂移）。")
    else:
        L.append("（缺少 keys 字段或拟合失败，无法计算分界）")
    L.append("")

    # 5 双口径
    L.append("## 5. 双口径自洽（上层 load_kv Σ ÷ 传输器 m_store_get Σ）\n")
    duals = [(lv["name"], lv["dual_ratio"], lv["dual_count_ratio"])
             for lv in levels.values() if lv["dual_ratio"]]
    if duals:
        L.append("| 并发档 | Σ耗时比 | 条目数比 |")
        L.append("| --- | --- | --- |")
        for nm, r, c in duals:
            L.append(f"| {nm} | {r:.3f} | {fmt(c, '.3f')} |")
        vals = [r for _, r, _ in duals]
        med = median(vals)
        L.append("")
        L.append(f"均值/中位 ≈ {med:.3f} → 上层调度开销 ≈ {(med - 1):.0%}，"
                 f"各档{'稳定' if (max(vals) - min(vals)) / med < 0.05 else '漂移'}。")
    else:
        L.append("（load_kv 对照口径缺失，跳过双口径自洽）")
    L.append("")

    # 6 结论
    L.append("## 6. 结论（分区说话）\n")
    concl = []
    verdict = cross["formula"]["verdict"]
    if cross["formula"]["holds"]:
        concl.append(f"管道为仿射两段式（{fmt(cross['pooled'].get('bw'))} GB/s + "
                     f"{fmt(cross['pooled'].get('fixed'), '.2f')} ms），公式成立。")
        if not cross["degradation"]["degraded"]:
            concl.append(f"并发 {names[0]}→{names[-1]} 单条不劣化 → 是『管道×并发』弹性，"
                         "不是时延/同步主导。")
        else:
            concl.append("但存在劣化桶（见 §2）——并发升高引入耦合，见归因。")
    elif verdict == "不可判定":
        concl.append("公式不可判定：存在档位拟合失败/数据不足（见 §1 点名档位）——"
                     "先补数据或修打点，两工作区与封顶结论暂缓。")
    else:
        concl.append(f"公式{verdict}：先归因（见 §1 归因表）"
                     "——存在排队/拥塞/调度耦合，两工作区与封顶结论暂缓。")
    if tp["capped"]:
        # 与 --max-streams 路径同款 None 过滤：streams 可为 None 的档不参与
        # max()（float 与 None 比较抛 TypeError，单档坏数据不得在渲染期杀死整报告）
        streams_vals = [lv["streams"] for lv in levels.values()
                        if lv["streams"] is not None]
        peak_txt = fmt(max(streams_vals)) if streams_vals else "-"
        concl.append(f"聚合吞吐封顶于 {tp['cap_level']}；在传流数峰值 "
                      f"{peak_txt} —— "
                      "与结构上限（活跃 rank × 每卡 1 流）对齐后再判断余量"
                      "（结构上限需结构侧证据确认，rank 利用率表可佐证）。")
    elif len(levels) >= 2:
        concl.append("聚合吞吐未封顶，继续加并发仍有收益空间。")
    if b and cross["formula"]["holds"]:
        toks = f" ≈ {b['tokens']:.0f} token" if b["tokens"] else ""
        concl.append(f"带宽敏感还是时延敏感：**大批量区（> {b['mb']:.0f} MB{toks}）带宽敏感；"
                     f"小批量区（< {b['mb']:.0f} MB）固定项主导**——两工作区分开说话。")
    vol = cross["volume"]
    if not vol["constant"]:
        concl.append("⚠️ 传输量未恒定：本轮扫参的斜率不可比，结论回退为『先修扫参设计』"
                    "（同请求集、同命中率、总量恒定，唯一变量 = 并发）。")
    for c in concl:
        L.append(f"- {c}")
    if cross["warnings"]:
        L.append("")
        for w in cross["warnings"]:
            L.append(f"- ⚠️ {w}")
    L.append("")
    return "\n".join(L)


# ---------- 主入口 ----------

def analyze(root, opts):
    levels = load_root(root)
    if not levels:
        raise SystemExit(f"未在 {root} 下解析到任何并发档（conc<N>/ 子目录 + get 打点 .log）")
    skipped_total = {}
    for name, info in levels.items():
        levels[name] = analyze_level(name, info)
        levels[name]["rows_lk"] = info["rows_lk"]
        if info.get("skipped"):
            skipped_total[name] = info["skipped"]
    cross = analyze_cross({k: v for k, v in levels.items()}, opts)
    for name, cnt in skipped_total.items():
        cross["warnings"].append(
            f"{name} 跳过 {cnt} 行非法打点（size_mb/cost_ms ≤ 0），不参与任何统计")
    return levels, cross


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", help="扫参采集根目录（含 conc<N>/ 子目录）")
    ap.add_argument("-o", "--out", default="kvc_concurrency_report.md")
    ap.add_argument("--bw-tol", type=float, default=0.10)
    ap.add_argument("--stable-tol", type=float, default=0.10)
    ap.add_argument("--degrade-tol", type=float, default=1.10)
    ap.add_argument("--volume-tol", type=float, default=0.05)
    ap.add_argument("--cap-growth", type=float, default=0.03)
    ap.add_argument("--mb-per-token", type=float, default=None)
    ap.add_argument("--max-streams", type=float, default=None)
    args = ap.parse_args()

    levels, cross = analyze(args.root, args)
    md = render_md(args.root, levels, cross, args)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(md)
    print(md)
    print(f"\n[report written] {os.path.abspath(args.out)}", file=sys.stderr)


if __name__ == "__main__":
    main()
