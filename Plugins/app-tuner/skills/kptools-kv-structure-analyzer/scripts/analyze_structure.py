# -*- coding: utf-8 -*-
"""KVC KV 传输应用层结构还原：从引擎打点还原 get→key→token 层级并做闭环对账。

输入：prefill.log（kvc-engine-log-collect 产物，v0 推断格式，详见 references/input-format.md）
，五类 marker：

    [KVC][M_STORE_GET]    ts= rank= req= keys= size_mb= cost_ms=
    [KVC][LOOKUP]         ts= rank= req= key_tokens= key_bytes= nkeys=
    [KVC][NEED_TO_LOAD]   ts= rank= req= tokens=
    [KVC][GET_TOKEN_LEN]  ts= rank= req= token_len_chunk= get_token_len=
    [KVC][DELAYING_FREE]  ts= req= blocks= tokens=

输出：Markdown 结构闭环对账报告（stdout + 默认落盘 kvc_structure_report.md）。

分析项（全部脚本计算，禁止手算）：
  1. 层级还原：get → keys → key(块) → token → 帧 四级数字
  2. nkeys 分布（众数/均值/直方图）+ get_token_len 全量性
  3. 每 token 字节数两栈口径（m_store_get / lookup）+ 恒定性 + 本地分配粒度识别
  4. rank 等量对账：每 rank Σkeys 恒等、跨 rank need 模式、Σnkeys 精确闭环 → 复制/分片判定
  5. block 对账：Delaying free blocks vs ceil(实测 tokens ÷ 块大小) 逐长度档 ✓/✗
  6. connector 聚合：本地档/传输档 token 比 == 字节比（4:1 类聚合）
  7. 总量闭环：结构闭环对账表（推导列 + 实测列 + ✓/✗）+ 帧估算 + 块填充开销
  8. 结论（方向口径注必附：复制/分片行为不可跨方向外推）
"""
import argparse
import glob
import math
import os
import re
import sys
from collections import Counter, defaultdict

LINE_KV_RE = re.compile(r"(\w+)=(-?\d+(?:\.\d+)?)")
MARKER_RE = re.compile(
    r"\[KVC\]\[(M_STORE_GET|LOOKUP|NEED_TO_LOAD|GET_TOKEN_LEN|DELAYING_FREE)\]")
MIB = 1024.0 * 1024.0

DIRECTION_NOTE = (
    "**方向口径注（必附）**：拉取方打点（存储池→P）与被测 P→D P2P 段是两个传输段："
    "批量量级可佐证，复制/分片行为不可跨方向外推。锚例：池→P 实证全量复制，"
    "P→D 实测每 rank 字节 < 复制预期 → 疑分片，两条路径行为不一致。"
    "跨方向引用本报告结论必须标注\"推断\"。")


def median(vals):
    s = sorted(vals)
    n = len(s)
    if n == 0:
        return None
    if n % 2:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) / 2.0


def mean(vals):
    return sum(vals) / len(vals) if vals else None


def fmt(v, spec=".2f"):
    return ("{:" + spec + "}").format(v) if v is not None else "-"


def fmt_bytes(v):
    """字节主展示 + 十进制单位括注（锚例口径 11.2 MB = 128 × 87.75 KB 为十进制）。"""
    if v is None:
        return "-"
    if v >= 1e9:
        return f"{v:,.0f} B（{v / 1e9:.2f} GB）"
    if v >= 1e6:
        return f"{v:,.0f} B（{v / 1e6:.2f} MB）"
    return f"{v:,.0f} B（{v / 1e3:.2f} KB）"


def max_rel_dev(vals, center):
    if not vals or center in (None, 0):
        return 0.0
    return max(abs(v - center) / abs(center) for v in vals)


# ---------- 输入解析 ----------

def parse_log(path, rows):
    counts = Counter()
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = MARKER_RE.search(line)
            if not m:
                continue
            kv = {k: float(v) for k, v in LINE_KV_RE.findall(line)}
            marker = m.group(1)
            counts[marker] += 1
            if marker == "M_STORE_GET":
                # keys<=0 / size_mb<=0 属"字段齐全但值非法"的脏输入：走与缺字段相同的
                # 跳过路径，否则 per-key 口径样本除零、size_mb=0 使众数 get 字节为
                # None 并在渲染层格式化崩溃（SKILL.md §4.1 降级契约）
                if "ts" not in kv or "rank" not in kv or "keys" not in kv \
                        or "size_mb" not in kv:
                    counts[marker] -= 1
                    rows["_skipped"]["get_missing"] += 1
                    continue
                if kv["keys"] <= 0 or kv["size_mb"] <= 0:
                    counts[marker] -= 1
                    rows["_skipped"]["get_invalid"] += 1
                    continue
                rows["gets"].append({
                    "ts": kv["ts"], "rank": int(kv["rank"]),
                    "req": int(kv["req"]) if "req" in kv else None,
                    "keys": int(kv["keys"]), "size_mb": kv["size_mb"],
                    "cost_ms": kv.get("cost_ms"),
                })
            elif marker == "LOOKUP":
                # key_bytes<=0 / nkeys<=0 同属"值非法"（检视意见：key_bytes=0 使
                # per_tok_b 为 falsy→gap None 渲染崩溃；负值拿到假健康结论；
                # nkeys 对消可使口径 B 静默消失且谎称"无 LOOKUP 行"）
                if "key_tokens" not in kv or "key_bytes" not in kv \
                        or "nkeys" not in kv:
                    counts[marker] -= 1
                    rows["_skipped"]["lookup_missing"] += 1
                    continue
                if kv["key_tokens"] <= 0 or kv["key_bytes"] <= 0 \
                        or kv["nkeys"] <= 0:
                    counts[marker] -= 1
                    rows["_skipped"]["lookup_invalid"] += 1
                    continue
                rows["lookups"].append({
                    "ts": kv.get("ts"), "rank": int(kv["rank"]) if "rank" in kv else None,
                    "req": int(kv["req"]) if "req" in kv else None,
                    "key_tokens": int(kv["key_tokens"]),
                    "key_bytes": kv["key_bytes"], "nkeys": int(kv["nkeys"]),
                })
            elif marker == "NEED_TO_LOAD":
                if "rank" not in kv or "req" not in kv or "tokens" not in kv:
                    counts[marker] -= 1
                    rows["_skipped"]["need_missing"] += 1
                    continue
                rows["needs"].append({
                    "ts": kv.get("ts"), "rank": int(kv["rank"]),
                    "req": int(kv["req"]), "tokens": int(kv["tokens"]),
                })
            elif marker == "GET_TOKEN_LEN":
                if "token_len_chunk" not in kv or "get_token_len" not in kv:
                    counts[marker] -= 1
                    rows["_skipped"]["gtl_missing"] += 1
                    continue
                rows["gtls"].append({
                    "ts": kv.get("ts"),
                    "rank": int(kv["rank"]) if "rank" in kv else None,
                    "req": int(kv["req"]) if "req" in kv else None,
                    "chunk": int(kv["token_len_chunk"]),
                    "gtl": int(kv["get_token_len"]),
                })
            elif marker == "DELAYING_FREE":
                if "blocks" not in kv or "tokens" not in kv:
                    counts[marker] -= 1
                    rows["_skipped"]["df_missing"] += 1
                    continue
                rows["dfrees"].append({
                    "ts": kv.get("ts"), "req": int(kv["req"]) if "req" in kv else None,
                    "blocks": int(kv["blocks"]), "tokens": int(kv["tokens"]),
                })
    return counts


def load_inputs(path):
    rows = {"gets": [], "lookups": [], "needs": [], "gtls": [], "dfrees": [],
            "_skipped": Counter()}
    files = []
    if os.path.isdir(path):
        files = sorted(glob.glob(os.path.join(path, "*.log")))
    else:
        files = [path]
    if not files:
        raise SystemExit(f"输入不存在或目录下无 .log：{path}")
    counts_total = Counter()
    for fp in files:
        c = parse_log(fp, rows)
        counts_total.update(c)
    return files, rows, counts_total


# ---------- 分析 ----------

def analyze(rows, files, opts):
    res = {"degraded": []}
    gets, lookups, needs, gtls, dfrees = (
        rows["gets"], rows["lookups"], rows["needs"], rows["gtls"], rows["dfrees"])

    # ---- 0. 概览 ----
    ranks_seen = sorted({g["rank"] for g in gets})
    reqs_all = {g["req"] for g in gets if g["req"] is not None} | \
               {n["req"] for n in needs} | {d["req"] for d in dfrees if d["req"] is not None}
    res["overview"] = {
        "files": files, "counts": {"gets": len(gets), "lookups": len(lookups),
                                   "needs": len(needs), "gtls": len(gtls),
                                   "dfrees": len(dfrees)},
        "ranks": ranks_seen, "n_ranks": len(ranks_seen),
        "reqs": reqs_all, "n_reqs": len(reqs_all),
    }
    if not gets:
        raise SystemExit("输入中无有效 [KVC][M_STORE_GET] 行——结构分析的主口径缺失，无法继续")

    # 传输块 token 数：LOOKUP 最大档优先，--block-size 兜底
    classes = defaultdict(lambda: {"nkeys_total": 0, "key_bytes_samples": [],
                                    "n_lines": 0})
    for lk in lookups:
        c = classes[lk["key_tokens"]]
        c["nkeys_total"] += lk["nkeys"]
        c["key_bytes_samples"].append(lk["key_bytes"])
        c["n_lines"] += 1
    if classes:
        block_tokens = max(classes)
    else:
        block_tokens = opts.block_size
        if lookups:
            res["degraded"].append("LOOKUP 行全部无效（key_tokens<=0，已跳过）："
                                   f"传输块大小取 --block-size ({opts.block_size})，"
                                   "每 token 字节只剩口径 A 单栈，无本地分配粒度档识别")
        else:
            res["degraded"].append("LOOKUP 缺失：传输块大小取 --block-size "
                                   f"({opts.block_size})，每 token 字节只剩口径 A 单栈，"
                                   "无本地分配粒度档识别")
    res["block_tokens"] = block_tokens
    for kind, note in (
            ("get_missing", "M_STORE_GET 行缺 ts/rank/keys/size_mb 字段"),
            ("get_invalid", "M_STORE_GET 行 keys<=0 或 size_mb<=0"),
            ("lookup_missing", "LOOKUP 行缺 key_tokens/key_bytes/nkeys 字段"),
            ("lookup_invalid", "LOOKUP 行 key_tokens/key_bytes/nkeys<=0"),
            ("need_missing", "NEED_TO_LOAD 行缺 rank/req/tokens 字段"),
            ("gtl_missing", "GET_TOKEN_LEN 行缺 token_len_chunk/get_token_len 字段"),
            ("df_missing", "DELAYING_FREE 行缺 blocks/tokens 字段")):
        n = rows["_skipped"].get(kind, 0)
        if n:
            res["degraded"].append(
                f"{n} 条{note}（{'缺字段' if kind.endswith('_missing') else '值非法'}），"
                "已按跳过路径剔除，不参与对账")

    # ---- 1. 层级还原 ----
    n_gets = len(gets)
    sum_keys = sum(g["keys"] for g in gets)
    sum_size_mb = sum(g["size_mb"] for g in gets)
    sum_size_bytes = sum_size_mb * MIB
    per_key_a = sum_size_bytes / sum_keys if sum_keys else None
    per_tok_a = per_key_a / block_tokens if (per_key_a and block_tokens) else None
    nkeys_vals = [g["keys"] for g in gets]
    nkeys_counter = Counter(nkeys_vals)
    nkeys_mode = nkeys_counter.most_common(1)[0][0] if nkeys_counter else None
    mode_keys_per_get_bytes = nkeys_mode * per_key_a if (nkeys_mode and per_key_a) else None
    hier = {
        "n_gets": n_gets, "sum_keys": sum_keys, "sum_size_mb": sum_size_mb,
        "sum_size_bytes": sum_size_bytes, "per_key_a": per_key_a,
        "per_tok_a": per_tok_a, "block_tokens": block_tokens,
        "nkeys_mode": nkeys_mode,
        "mode_get_bytes": mode_keys_per_get_bytes,
        "mode_get_frames": mode_keys_per_get_bytes / opts.frame_bytes
                           if mode_keys_per_get_bytes else None,
        "total_frames": sum_size_bytes / opts.frame_bytes,
    }
    res["hierarchy"] = hier

    # ---- 2. nkeys 分布 + get_token_len 全量性 ----
    top_hist = nkeys_counter.most_common(6)
    gtl_full = sum(1 for t in gtls if t["gtl"] == t["chunk"])
    gtl = None
    if gtls:
        # 打点覆盖率：全量结论只对"全部 GET 都有可关联打点"成立（P2 检视意见：
        # 100 次 GET 只有 1 条 GTL 且整段时，不得据此写"每次整段拉取"）
        coverage = len(gtls) / n_gets if n_gets else None
        gtl = {"n": len(gtls), "full": gtl_full,
               "ratio": gtl_full / len(gtls),
               "gets_total": n_gets, "coverage": coverage,
               "distinct": Counter(t["gtl"] for t in gtls).most_common(3)}
        if coverage is not None and coverage < 1.0:
            res["degraded"].append(
                f"GET_TOKEN_LEN 打点覆盖不全：{len(gtls)}/{n_gets} 次 get"
                f"（{coverage:.0%}），未观测 {n_gets - len(gtls)} 次——"
                "全量性结论只覆盖已观测部分，不得外推为每次整段拉取")
    else:
        res["degraded"].append("GET_TOKEN_LEN 缺失：全量性检查跳过")
    res["nkeys"] = {
        "mean": mean(nkeys_vals), "median": median(nkeys_vals),
        "min": min(nkeys_vals), "max": max(nkeys_vals),
        "hist": top_hist, "gtl": gtl,
    }

    # ---- 3. 每 token 字节数（两栈口径）----
    cal = {"classes": {}}
    if lookups:
        sum_lb = sum(lk["key_bytes"] * lk["nkeys"] for lk in lookups)
        sum_lt = sum(lk["key_tokens"] * lk["nkeys"] for lk in lookups)
        per_tok_b = sum_lb / sum_lt if sum_lt else None
        per_tok_b_samples = [lk["key_bytes"] / lk["key_tokens"] for lk in lookups]
        b_med = median(per_tok_b_samples)
        cal["per_tok_b"] = per_tok_b
        cal["b_const_dev"] = max_rel_dev(per_tok_b_samples, b_med)
        cal["b_const"] = cal["b_const_dev"] <= opts.constancy_tol
    else:
        per_tok_b = None
        cal["per_tok_b"] = None
        cal["b_const_dev"] = None
        cal["b_const"] = None
    per_key_a_samples = [g["size_mb"] * MIB / g["keys"] for g in gets]
    a_med = median(per_key_a_samples)
    cal["a_const_dev"] = max_rel_dev(per_key_a_samples, a_med)
    cal["a_const"] = cal["a_const_dev"] <= opts.constancy_tol
    if per_tok_a and per_tok_b:
        cal["gap"] = per_tok_b / per_tok_a - 1.0
    else:
        cal["gap"] = None

    # 档识别：传输档 vs 本地分配粒度档
    class_infos = []
    transfer_per_key = None
    if classes:
        transfer_tok = max(classes)
        tcls = classes[transfer_tok]
        transfer_per_key = median(tcls["key_bytes_samples"])
        for tok, c in sorted(classes.items()):
            per_key = median(c["key_bytes_samples"])
            info = {"key_tokens": tok, "nkeys_total": c["nkeys_total"],
                    "n_lines": c["n_lines"], "per_key": per_key,
                    "per_tok": per_key / tok if tok else None}
            if tok < transfer_tok:
                info["token_ratio"] = transfer_tok / tok
                info["byte_ratio"] = transfer_per_key / per_key if per_key else None
                info["per_tok_aligned"] = (
                    info["per_tok"] is not None and transfer_per_key / transfer_tok
                    and abs(info["per_tok"] - transfer_per_key / transfer_tok)
                    <= opts.constancy_tol * max(info["per_tok"], 1e-9))
                info["is_local_grain"] = bool(info["per_tok_aligned"])
            else:
                info["token_ratio"] = None
                info["byte_ratio"] = None
                info["per_tok_aligned"] = None
                info["is_local_grain"] = False
            class_infos.append(info)
    cal["classes"] = class_infos
    cal["transfer_key_tokens"] = max(classes) if classes else None
    res["calibers"] = cal

    # ---- 4. rank 等量对账 ----
    rank_map = defaultdict(lambda: {"n_gets": 0, "keys": 0, "size_mb": 0.0})
    for g in gets:
        r = rank_map[g["rank"]]
        r["n_gets"] += 1
        r["keys"] += g["keys"]
        r["size_mb"] += g["size_mb"]
    rank_keys = {rk: v["keys"] for rk, v in rank_map.items()}
    rank_equal = len(set(rank_keys.values())) == 1 if rank_keys else None

    # 每 req 跨 rank need 模式
    need_by_req = defaultdict(dict)
    for nd in needs:
        need_by_req[nd["req"]][nd["rank"]] = nd["tokens"]
    df_by_req = {d["req"]: d["tokens"] for d in dfrees if d["req"] is not None}
    pat = {"identical": 0, "identical_infer": 0, "complementary": 0,
           "other": 0, "multi": 0}
    for req, rmap in need_by_req.items():
        if len(rmap) < 2:
            continue
        pat["multi"] += 1
        toks = list(rmap.values())
        df_tok = df_by_req.get(req)
        if df_tok is not None:
            # 有实测 prompt 参照时按参照判别：每 rank 都要全量 → 复制；
            # Σ rank ≈ 全量（各 rank 互补分片，token 计数可以恰好相等）→ 分片
            if all(t == df_tok for t in toks):
                pat["identical"] += 1
            elif abs(sum(toks) - df_tok) / max(df_tok, 1) <= 0.02:
                pat["complementary"] += 1
            else:
                pat["other"] += 1
        else:
            # 无实测 prompt 参照："各 rank tokens 相同"同样兼容等分分片
            # （每 rank need = 全量 ÷ rank 数，闭环同样精确成立），相同≠全量，
            # 只记推断、不进复制/分片定性（SKILL.md §5.3 三态纪律）
            if len(set(toks)) == 1:
                pat["identical_infer"] += 1
            else:
                pat["other"] += 1
    if any(nd["req"] not in df_by_req for nd in needs
           if nd["req"] in need_by_req and len(need_by_req[nd["req"]]) >= 2):
        res["degraded"].append(
            "存在缺 DELAYING_FREE 实测参照的 multi-rank 请求：各 rank tokens "
            "相同在该形态下只记推断（identical_infer），不参与复制/分片定性")

    # Σnkeys 闭环（期望 = Σ_(rank,req) ceil(need ÷ block)）
    expected = None
    expected_src = None
    if needs:
        expected = sum(math.ceil(nd["tokens"] / block_tokens) for nd in needs)
        expected_src = "need_to_load"
    elif dfrees:
        n_ranks = len(ranks_seen) or 1
        expected = sum(math.ceil(d["tokens"] / block_tokens) for d in dfrees) * n_ranks
        expected_src = f"delaying_free × {n_ranks} rank（推断）"
    observed = sum_keys
    closure_ok = (expected is not None and observed == expected)
    closure_diff = observed - expected if expected is not None else None

    # 分组对账：逐 (rank,req) 实测 vs 期望——Σ 级闭环相等但组内分布错位
    # （如各应取 2、实取 1+3，Σ 恰好抵消）在总量检查下不可见，存在错组即暂停定性
    mismatch = []
    n_gets_no_req = sum(1 for g in gets if g["req"] is None)
    if needs:
        get_keys_map = defaultdict(int)
        for g in gets:
            if g["req"] is not None:
                get_keys_map[(g["rank"], g["req"])] += g["keys"]
        need_map = {(nd["rank"], nd["req"]): math.ceil(nd["tokens"] / block_tokens)
                    for nd in needs}
        for key in set(get_keys_map) | set(need_map):
            obs_k = get_keys_map.get(key, 0)
            exp_k = need_map.get(key, 0)
            if obs_k != exp_k:
                mismatch.append((key[0], key[1], obs_k, exp_k, obs_k - exp_k))
        mismatch.sort(key=lambda t: -abs(t[4]))
        if n_gets_no_req:
            res["degraded"].append(
                f"{n_gets_no_req} 条 GET 缺 req 字段，(rank,req) 分组对账覆盖不全"
                "——组级差异仅供参考，仅 Σ 级闭环参与判定")

    # 判定
    verdict = None
    verdict_evidence = []
    if expected is None:
        verdict = "证据不足"
        verdict_evidence.append("缺 NEED_TO_LOAD 与 DELAYING_FREE，无闭环参照")
    elif not closure_ok:
        verdict = "证据不足（闭环失败）"
    elif mismatch and not n_gets_no_req:
        # Σ 恰好相等掩盖了组内错位：存在 (rank,req) 级差异即暂停定性
        verdict = "证据不足（分组对账失败）"
        verdict_evidence.append(
            f"{len(mismatch)} 个 (rank,req) 组实测与期望不一致（Σnkeys 总量恰好"
            "抵消组内错位，见归因表）——复制/分片定性暂停")
    else:
        if pat["multi"] >= 1 and (pat["identical"] + pat["complementary"]) >= 0.8 * pat["multi"]:
            if pat["identical"] > 0 and pat["complementary"] > 0:
                # 实测请求呈现两种模式：分别报告支持率与数量，不按多数票归并
                verdict = "混合模式（复制形态、分片形态并存）"
                verdict_evidence.append(
                    f"复制形态 {pat['identical']}/{pat['multi']}"
                    f"（{pat['identical'] / pat['multi']:.0%}）、分片形态 "
                    f"{pat['complementary']}/{pat['multi']}"
                    f"（{pat['complementary'] / pat['multi']:.0%}）——两种模式均有"
                    "实测支持，分别报告各自数量，不归并成单一形态")
            elif pat["identical"] >= pat["complementary"]:
                verdict = "复制（每 rank 拉全量）"
                verdict_evidence.append(
                    f"复制形态支持率 {pat['identical']}/{pat['multi']}"
                    f"（{pat['identical'] / pat['multi']:.0%}），无分片形态实测支持")
            else:
                verdict = "分片（合计一份）"
                verdict_evidence.append(
                    f"分片形态支持率 {pat['complementary']}/{pat['multi']}"
                    f"（{pat['complementary'] / pat['multi']:.0%}），无复制形态实测支持")
            if pat["identical_infer"]:
                verdict_evidence.append(
                    f"{pat['identical_infer']} 个 multi-rank 请求缺 DELAYING_FREE "
                    "实测参照（相同模式仅记推断，未计入上述定性）")
        elif pat["multi"] >= 1 and pat["identical"] == 0 \
                and pat["complementary"] == 0 \
                and pat["identical_infer"] >= 0.8 * pat["multi"]:
            # 全部 multi-rank 请求都无实测参照：相同（identical_infer）在数学上
            # 同样兼容等分分片（每 rank need = 全量 ÷ rank 数，Σnkeys 闭环同样
            # 精确成立），闭环不可区分两种形态——不给复制定性（三态纪律）
            verdict = "证据不足（缺实测 prompt 参照，相同≠全量）"
            verdict_evidence.append(
                f"{pat['identical_infer']} 个 multi-rank 请求各 rank tokens 相同但无 "
                "DELAYING_FREE 实测 tokens 参照——等分分片与复制在该形态下不可区分")
        elif dfrees and pat["multi"] == 0:
            full = sum(math.ceil(d["tokens"] / block_tokens) for d in dfrees)
            rk_med = median(list(rank_keys.values()))
            ratio = rk_med / full if full else None
            if len(rank_keys) < 2:
                # 单 rank 视角：输入看不到其他 rank 的行为，数值对账保留、
                # 结构判定证据不足（缺跨 rank 证据，不可判复制/分片）
                verdict = "证据不足（单 rank 视角，缺跨 rank 行为证据）"
                verdict_evidence.append(
                    f"仅观测到 {len(rank_keys)} 个 rank 的 GET 且无跨 rank "
                    "NEED_TO_LOAD 模式——该 rank 的数值对账（block 对账/Σ 比值）"
                    "见表，复制/分片不可判")
            elif ratio is not None and 0.98 <= ratio <= 1.02:
                verdict = "复制（每 rank 拉全量；delaying_free 推断）"
            elif ratio is not None and len(rank_keys) > 1 \
                    and 0.9 / len(rank_keys) <= ratio <= 1.1 / len(rank_keys):
                verdict = "分片（合计一份；delaying_free 推断）"
            else:
                verdict = "证据不足"
        elif pat["multi"] >= 1:
            verdict = "混合/待查"
            verdict_evidence.append(
                f"多 rank need 模式不一致：相同 {pat['identical']} / 相同-仅推断"
                f"（缺 df 参照）{pat['identical_infer']} / 互补 "
                f"{pat['complementary']} / 其他 {pat['other']}（multi-rank 请求 "
                f"{pat['multi']} 个）")
        else:
            # needs 在场使 Σ 闭环可算且精确，但无 multi-rank 请求、也无
            # DELAYING_FREE 时四个分支全不命中——verdict 不得停在 None
            # （单 rank 正常采集即中此形态），数值对账保留、结构判定不适用
            verdict = "证据不足（无跨 rank need 参照，复制/分片判定不适用）"
            verdict_evidence.append(
                "每个请求仅单 rank 的 NEED_TO_LOAD、无 DELAYING_FREE——Σnkeys "
                "数值对账成立，但缺跨 rank 行为证据，复制/分片判定不适用")
    res["rank_recon"] = {
        "rank_map": dict(sorted(rank_map.items())),
        "rank_equal": rank_equal,
        "pattern": pat,
        "expected": expected, "expected_src": expected_src,
        "observed": observed, "closure_ok": closure_ok,
        "closure_diff": closure_diff, "mismatch": mismatch[:10],
        "verdict": verdict, "verdict_evidence": verdict_evidence,
    }

    # ---- 5. block 对账 ----
    # --nominal 逐项校验正整数（检视意见）：非数字项 int(float()) 直接 ValueError
    # 崩溃、0 档在"名义 vs 实测"参考表 med/bucket 除零——与 --block-size 同法拒绝
    nominals = None
    if opts.nominal:
        nominals = []
        for item in opts.nominal.split(","):
            item = item.strip()
            if not item:
                continue
            try:
                val = int(float(item))
            except ValueError:
                raise SystemExit(f"--nominal 含非数字项 '{item}'（应为正整数逗号分隔，"
                                 "如 1024,4096,16384,32768；仅进参考表，禁止用于对账）")
            if val <= 0:
                raise SystemExit(f"--nominal 含非正数项 {val}（必须为正整数；"
                                 "0 档会使名义 vs 实测参考表除零）")
            nominals.append(val)
        nominals.sort()
    blk_rows = []
    n_ok = 0
    for d in dfrees:
        exp_b = math.ceil(d["tokens"] / block_tokens)
        ok = d["blocks"] == exp_b
        n_ok += 1 if ok else 0
        if nominals:
            bucket = next((nm for nm in nominals if d["tokens"] <= nm), f">{max(nominals)}")
        else:
            bucket = d["tokens"]
        blk_rows.append({"req": d["req"], "tokens": d["tokens"],
                         "blocks": d["blocks"], "expected": exp_b,
                         "ok": ok, "bucket": bucket})
    bucket_agg = defaultdict(lambda: {"n": 0, "ok": 0, "tokens": [], "blocks": 0,
                                      "expected": 0})
    for r in blk_rows:
        b = bucket_agg[r["bucket"]]
        b["n"] += 1
        b["ok"] += 1 if r["ok"] else 0
        b["tokens"].append(r["tokens"])
        b["blocks"] += r["blocks"]
        b["expected"] += r["expected"]
    res["block_recon"] = {
        "rows": blk_rows, "n_ok": n_ok, "n_total": len(blk_rows),
        "buckets": dict(sorted(bucket_agg.items(),
                               key=lambda kv: (str(type(kv[0])), kv[0]))),
        "nominals": nominals,
    }

    # ---- 6. 块填充开销 ----
    padding = None
    pad_pct = None
    if needs:
        padding = sum(math.ceil(nd["tokens"] / block_tokens) * block_tokens
                      - nd["tokens"] for nd in needs)
        total_need_tok = sum(nd["tokens"] for nd in needs)
        pad_pct = padding / total_need_tok if total_need_tok else None
    res["padding"] = {"tokens": padding, "pct": pad_pct}

    # ---- 7. 结构闭环对账表 ----
    table = []

    def add_row(item, derived, measured, ok):
        table.append({"item": item, "derived": derived, "measured": measured, "ok": ok})

    if expected is not None:
        add_row("Σnkeys 总量闭环", f"{expected}（{expected_src}）",
                f"{observed}", "✓" if closure_ok else
                f"✗（差 {closure_diff}）")
    else:
        add_row("Σnkeys 总量闭环", "缺参照", f"{observed}", "—（降级）")
    if needs:
        if mismatch:
            add_row("逐 (rank,req) 分组对账", "各组实测 == ⌈need÷块⌉",
                    f"{len(mismatch)} 组不一致（Σ 恰好抵消掩盖错位）",
                    "✗（定性暂停）")
        elif n_gets_no_req:
            add_row("逐 (rank,req) 分组对账", "各组实测 == ⌈need÷块⌉",
                    f"覆盖不全（{n_gets_no_req} 条 GET 缺 req）", "—（降级）")
        else:
            add_row("逐 (rank,req) 分组对账", "各组实测 == ⌈need÷块⌉",
                    "全部组一致", "✓")
    add_row("每 rank Σkeys 恒等", f"{len(rank_keys)} rank 全恒等" if rank_equal
            else "各 rank 相等", "各 rank Σkeys 唯一值数 = "
            f"{len(set(rank_keys.values()))}", "✓" if rank_equal else "✗")
    if gtl:
        if (gtl.get("coverage") or 0) == 1.0:
            add_row("get_token_len 全量性（整段拉取）", "100%",
                    f"{gtl['ratio']:.1%}（{gtl['full']}/{gtl['n']}）",
                    "✓" if gtl["ratio"] == 1.0 else "✗")
        elif gtl["ratio"] == 1.0:
            add_row("get_token_len 全量性（整段拉取）", "100% 且打点全覆盖",
                    f"观测内 {gtl['ratio']:.1%}（{gtl['full']}/{gtl['n']}），"
                    f"覆盖率 {gtl['n']}/{gtl['gets_total']}（{gtl['coverage']:.0%}），"
                    f"未观测 {gtl['gets_total'] - gtl['n']} 次", "—（降级：打点覆盖不全）")
        else:
            add_row("get_token_len 全量性（整段拉取）", "100% 且打点全覆盖",
                    f"{gtl['ratio']:.1%}（{gtl['full']}/{gtl['n']}），"
                    f"覆盖率 {gtl['coverage']:.0%}", "✗")
    else:
        add_row("get_token_len 全量性", "100%", "无 GET_TOKEN_LEN 行", "—（降级）")
    add_row("每 token 字节恒定（口径 A 传输栈）", f"±{opts.constancy_tol:.0%}",
            f"最大偏离 {cal['a_const_dev']:.1%}", "✓" if cal["a_const"] else "✗")
    if cal["per_tok_b"] is not None:
        add_row("每 token 字节恒定（口径 B 元数据栈）", f"±{opts.constancy_tol:.0%}",
                f"最大偏离 {cal['b_const_dev']:.1%}", "✓" if cal["b_const"] else "✗")
    else:
        add_row("每 token 字节恒定（口径 B）", "—", "无 LOOKUP 行", "—（降级）")
    if cal["gap"] is not None:
        add_row("两栈口径差", "口径差非故障（两栈口径差 ~9% 属锚例形态，"
                "各自恒定即健康，无固定上限判定）", f"{cal['gap']:+.1%}",
                "口径差（参考）")
    if class_infos:
        locals_ = [c for c in class_infos if c["is_local_grain"]]
        if locals_:
            c = locals_[0]
            add_row("connector 聚合比恒定（本地档 → 传输档）",
                    f"token 比 {c['token_ratio']:.1f}:1",
                    f"字节比 {c['byte_ratio']:.2f}:1",
                    "✓" if abs(c["token_ratio"] - c["byte_ratio"]) <= 0.02 else "✗")
    if blk_rows:
        add_row("block 对账（Delaying free）",
                f"全部 {len(blk_rows)} 条 = ⌈tokens÷{block_tokens}⌉",
                f"{res['block_recon']['n_ok']}/{len(blk_rows)} 条通过",
                "✓" if res["block_recon"]["n_ok"] == len(blk_rows) else "✗")
    if padding is not None and pad_pct is not None:
        add_row("块填充开销", "≥ 0 且 ≤ 5%",
                f"{padding} token（{pad_pct:.1%}）",
                "✓" if 0 <= pad_pct <= 0.05 else "✗")
    elif padding is not None:
        add_row("块填充开销", "≥ 0 且 ≤ 5%",
                "Σneed tokens = 0，占比不可算", "—（降级）")
    res["closure_table"] = table
    return res


# ---------- 报告渲染 ----------

def render_md(res, files, opts):
    ov = res["overview"]
    hier = res["hierarchy"]
    nk = res["nkeys"]
    cal = res["calibers"]
    rr = res["rank_recon"]
    br = res["block_recon"]
    bt = res["block_tokens"]
    L = []
    L.append("# KVC KV 传输结构闭环对账报告\n")
    L.append(f"- 输入：{len(files)} 个文件（{', '.join(os.path.basename(f) for f in files)}）")
    L.append(f"- 行数：M_STORE_GET {ov['counts']['gets']} / LOOKUP "
             f"{ov['counts']['lookups']} / NEED_TO_LOAD {ov['counts']['needs']} / "
             f"GET_TOKEN_LEN {ov['counts']['gtls']} / DELAYING_FREE "
             f"{ov['counts']['dfrees']}")
    L.append(f"- rank 数：{ov['n_ranks']}；请求粒度：{ov['n_reqs']} 个 req")
    L.append(f"- 传输块大小：{bt} token/key（"
             f"{'LOOKUP 最大档' if cal['classes'] else '--block-size 参数'}）")
    if res["degraded"]:
        for d in res["degraded"]:
            L.append(f"- ⚠️ 降级：{d}")
    L.append("")

    # 1 层级还原
    L.append(f"## 1. 层级还原（get → keys → token → 帧）\n")
    L.append(f"- 一次 get（众数）：**{hier['nkeys_mode']} keys** ≈ "
             f"{fmt_bytes(hier['mode_get_bytes'])} ≈ "
             f"{fmt(hier['mode_get_frames'], ',.0f')} 个 "
             f"{opts.frame_bytes//1024}KB 帧")
    L.append(f"- 1 个 key（传输档）= {bt} token × {fmt_bytes(hier['per_tok_a'])}/token"
             f" = {fmt_bytes(hier['per_key_a'])}/key")
    L.append(f"- 全量：{hier['n_gets']} 次 get，Σ {hier['sum_keys']:,} keys，"
             f"Σ {hier['sum_size_mb'] / 1024:.1f} GiB（{hier['total_frames']:,.0f} 帧）")
    L.append("")

    # 2 nkeys
    L.append("## 2. nkeys 分布与 get_token_len 全量性\n")
    L.append(f"- 众数 **{hier['nkeys_mode']}** / 均值 "
             f"{nk['mean']:.1f} / 中位 {nk['median']:.0f} / 范围 "
             f"[{nk['min']}, {nk['max']}]（单位 keys/get）")
    L.append("| nkeys | 条数 | 占比 |")
    L.append("| --- | --- | --- |")
    for val, cnt in nk["hist"]:
        L.append(f"| {val} | {cnt} | {cnt / hier['n_gets']:.1%} |")
    L.append("")
    gtl = nk["gtl"]
    if gtl:
        cov = gtl.get("coverage")
        if gtl["ratio"] == 1.0 and cov == 1.0:
            verdict_txt = "**每次整段拉取**（get_token_len 恒等于 token_len_chunk）"
        elif gtl["ratio"] == 1.0:
            verdict_txt = (f"观测内全量，但打点覆盖 {gtl['n']}/{gtl['gets_total']}"
                           f"（{cov:.0%}），未观测 {gtl['gets_total'] - gtl['n']} 次 get"
                           "——未知部分不计入全量结论")
        else:
            verdict_txt = f"存在截短 get：全量占比 {gtl['ratio']:.1%}"
        L.append(f"- get_token_len 全量性：{gtl['full']}/{gtl['n']} 行整段 → {verdict_txt}")
        L.append(f"- get_token_len 取值分布（top）：{', '.join(f'{v}×{c}' for v, c in gtl['distinct'])}")
    L.append("")

    # 3 每 token 字节数
    L.append("## 3. 每 token 字节数（两栈口径分开说）\n")
    L.append(f"- 口径 A（传输栈 m_store_get）：{fmt_bytes(hier['per_tok_a'])}"
             f"/token，恒定性 {'✓' if cal['a_const'] else '✗'}"
             f"（最大偏离 {cal['a_const_dev']:.1%}）")
    if cal["per_tok_b"] is not None:
        L.append(f"- 口径 B（元数据栈 lookup）：{fmt_bytes(cal['per_tok_b'])}"
                 f"/token，恒定性 {'✓' if cal['b_const'] else '✗'}"
                 f"（最大偏离 {cal['b_const_dev']:.1%}）")
        L.append(f"- 两栈口径差：{cal['gap']:+.1%}——口径差不是传输膨胀/缩小，"
                 "各自恒定即健康，禁止平均/混算")
    else:
        L.append("- 口径 B（元数据栈 lookup）：无 LOOKUP 行，单口径降级")
    if cal["classes"]:
        L.append("")
        L.append("| key_tokens 档 | nkeys 合计 | 每 key 字节 | 每 token 字节 | 判定 |")
        L.append("| --- | --- | --- | --- | --- |")
        for c in cal["classes"]:
            if c["is_local_grain"]:
                judge = f"本地分配粒度（{c['token_ratio']:.0f}:1 聚合到传输档，不是传输变体）"
            elif c["token_ratio"] is not None:
                judge = "档存在但每 token 字节与传输档不一致（待查）"
            else:
                judge = "传输档"
            L.append(f"| {c['key_tokens']} | {c['nkeys_total']:,} | "
                     f"{fmt_bytes(c['per_key'])} | {fmt_bytes(c['per_tok'])} | {judge} |")
    L.append("")

    # 4 rank 等量对账
    L.append("## 4. rank 等量对账（复制 vs 分片判定）\n")
    L.append("| rank | gets | Σkeys | Σsize(MiB) |")
    L.append("| --- | --- | --- | --- |")
    for rk, v in rr["rank_map"].items():
        L.append(f"| {rk} | {v['n_gets']} | {v['keys']:,} | {v['size_mb']:.0f} |")
    L.append("")
    pat = rr["pattern"]
    if pat["multi"]:
        L.append(f"- 跨 rank need 模式（{pat['multi']} 个 multi-rank 请求）："
                 f"各 rank tokens 相同 {pat['identical']}（→ 复制形态）；"
                 f"相同-仅推断（缺 DELAYING_FREE 参照，相同≠全量）"
                 f"{pat['identical_infer']}；"
                 f"互补（Σ ≈ 实测 prompt）{pat['complementary']}（→ 分片形态）；"
                 f"其他 {pat['other']}")
    if rr["expected"] is not None:
        if rr["closure_ok"] and not rr["mismatch"]:
            closure_txt = "**精确闭环**"
        elif rr["closure_ok"]:
            closure_txt = "**Σ 精确闭环，但分组对账失败**（组内错位被 Σ 抵消）"
        else:
            closure_txt = f"**闭环失败**（差 {rr['closure_diff']:+,}）"
        L.append(f"- Σnkeys 闭环：实测 {rr['observed']:,} vs 推导 {rr['expected']:,}"
                 f"（{rr['expected_src']}）→ {closure_txt}")
        if rr["mismatch"]:
            L.append("  - 分组归因（top 10，rank/req/实测/推导/差值）：")
            for rk, req, obs_k, exp_k, diff in rr["mismatch"]:
                L.append(f"    - rank {rk} req {req}：{obs_k} vs {exp_k}（差 {diff:+d}）")
    else:
        L.append("- Σnkeys 闭环：缺 NEED_TO_LOAD 与 DELAYING_FREE，无参照")
    L.append(f"- **判定：{rr['verdict']}**")
    for e in rr["verdict_evidence"]:
        L.append(f"  - {e}")
    L.append("  - 判别依据是跨 rank need 模式 + 闭环，不是单一\"每 rank keys 恒等\""
             "——分片时每 rank keys 也可以恒等。")
    L.append("")

    # 5 block 对账
    L.append("## 5. block 对账（Delaying free）\n")
    if br["n_total"]:
        L.append("| 长度档 | 请求数 | 实测 tokens(中位) | Σblocks 实测 | Σblocks 推导 | 通过 |")
        L.append("| --- | --- | --- | --- | --- | --- |")
        for bucket, b in br["buckets"].items():
            if b["ok"] == b["n"]:
                passed = "✓"
            else:
                passed = f"✗（{b['ok']}/{b['n']} 条通过）"
            L.append(f"| {bucket} | {b['n']} | {median(b['tokens']):,.0f} "
                     f"| {b['blocks']:,} | {b['expected']:,} | {passed} |")
        L.append("")
        L.append(f"- 逐条对账：blocks == ⌈实测 tokens ÷ {bt}⌉ 通过 "
                 f"{br['n_ok']}/{br['n_total']}")
        if br["nominals"]:
            L.append("- 名义 vs 实测（对账只用实测；名义长度进本表仅作参考）：")
            for bucket, b in br["buckets"].items():
                if isinstance(bucket, int):
                    med = median(b["tokens"])
                    L.append(f"  - 名义 {bucket}：实测中位 {med:,.0f}"
                             f"（{med / bucket - 1:+.1%}）")
    else:
        L.append("（无 DELAYING_FREE 行，block 对账降级）")
    L.append("")

    # 6 总量闭环对账表
    L.append("## 6. 结构闭环对账表（推导列 + 实测列 + ✓/✗）\n")
    L.append("| 项 | 推导 | 实测 | 闭环 |")
    L.append("| --- | --- | --- | --- |")
    for row in res["closure_table"]:
        L.append(f"| {row['item']} | {row['derived']} | {row['measured']} | {row['ok']} |")
    L.append("")
    pad = res["padding"]
    if pad["tokens"] is not None:
        if pad["pct"] is not None:
            L.append(f"- 块填充开销：Σ⌈need÷{bt}⌉×{bt} − Σneed tokens = "
                     f"{pad['tokens']:,} token（{pad['pct']:.1%}）——块对齐的固有尾部放大")
        else:
            L.append("- 块填充开销：Σneed tokens = 0，占比不可计算（降级：对账表已标注，"
                     "不参与 ✓/✗ 判定）")
    L.append(f"- 帧估算：Σ {hier['sum_size_mb'] / 1024:.1f} GiB ÷ "
             f"{opts.frame_bytes} B/帧 = {hier['total_frames']:,.0f} 帧")
    L.append("")

    # 7 结论
    L.append("## 7. 结论\n")
    # 每 token 字节结论文案：用已算出的恒定性判定，哪个口径超限点名哪个
    if cal["per_tok_b"] is None:
        calib_concl = "（单口径降级）"
    else:
        viol = []
        if not cal["a_const"]:
            viol.append(f"传输栈恒定性超限（最大偏离 {cal['a_const_dev']:.1%}）")
        if not cal["b_const"]:
            viol.append(f"元数据栈恒定性超限（最大偏离 {cal['b_const_dev']:.1%}）")
        if viol:
            calib_concl = (f"（口径差 {cal['gap']:+.1%}；{'；'.join(viol)}"
                           "——恒定性失败须先归因，口径差本身非故障）")
        else:
            calib_concl = f"（口径差 {cal['gap']:+.1%}，各自恒定）"
    if nk["gtl"]:
        gtl_concl = f"get_token_len 全量性 {nk['gtl']['ratio']:.0%}"
        if (nk["gtl"].get("coverage") or 0) < 1.0:
            gtl_concl += (f"（打点覆盖 {nk['gtl']['n']}/{nk['gtl']['gets_total']}，"
                          f"未观测 {nk['gtl']['gets_total'] - nk['gtl']['n']} 次）")
        gtl_concl += "。"
    else:
        gtl_concl = "get_token_len 缺失。"
    concl = [
        f"- 层级：1 get（众数 {hier['nkeys_mode']} keys）→ 1 key = {bt} token "
        f"× {fmt_bytes(hier['per_tok_a'])}/token = {fmt_bytes(hier['per_key_a'])}"
        f"→ 单 get ≈ {fmt(hier['mode_get_frames'], ',.0f')} 个 "
        f"{opts.frame_bytes // 1024}KB 帧。",
        f"- nkeys：众数 {hier['nkeys_mode']} / 均值 {nk['mean']:.1f}；" + gtl_concl,
        f"- 每 token 字节：传输栈 {fmt_bytes(hier['per_tok_a'])}"
        + (f" / 元数据栈 {fmt_bytes(cal['per_tok_b'])}{calib_concl}"
           if cal["per_tok_b"] is not None else calib_concl) + "。",
        f"- rank 对账判定：**{rr['verdict']}**（Σnkeys "
        + (f"精确闭环 {rr['observed']:,}" if rr["closure_ok"] else "闭环失败")
        + ("，分组对账失败" if rr["mismatch"] else "") + "）。",
    ]
    if br["n_total"]:
        concl.append(f"- block 对账：{br['n_ok']}/{br['n_total']} 条通过"
                     f"（blocks == ⌈实测 tokens ÷ {bt}⌉）。")
    for c in concl:
        L.append(c)
    L.append("")
    L.append("## 8. 方向口径注（必附）\n")
    L.append(DIRECTION_NOTE)
    L.append("")
    return "\n".join(L)


# ---------- 主入口 ----------

def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="prefill.log 或其目录（同节点同轮产物）")
    ap.add_argument("-o", "--out", default="kvc_structure_report.md")
    ap.add_argument("--block-size", type=int, default=128,
                    help="传输块 token 数（缺 LOOKUP 时的兜底；须有结构侧证据）")
    ap.add_argument("--frame-bytes", type=int, default=4096)
    ap.add_argument("--nominal", default="",
                    help="名义长度档（逗号分隔，如 1024,4096,16384,32768；仅进参考表，"
                         "禁止用于对账）")
    ap.add_argument("--constancy-tol", type=float, default=0.05)
    args = ap.parse_args()

    if args.block_size < 1:
        raise SystemExit("--block-size 必须 >= 1（除零防护）")
    if args.frame_bytes < 1:
        raise SystemExit("--frame-bytes 必须 >= 1（除零防护）")

    files, rows, _counts = load_inputs(args.input)
    res = analyze(rows, files, args)
    md = render_md(res, files, args)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(md)
    print(md)
    print(f"\n[report written] {os.path.abspath(args.out)}", file=sys.stderr)


if __name__ == "__main__":
    main()
