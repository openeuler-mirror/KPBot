# -*- coding: utf-8 -*-
"""kptools-kvc-structure-analyzer 回归自检：改动 analyze_structure.py 后必跑。

夹具（gen_synth_logs.py 生成，锚例量级对齐）：
  clean(replication)：精确闭环 99,840 = 3,120×32、每 rank 恒等、众数 49、
                      两栈口径差 ~8.5% 各自恒定、block 对账全 ✓、本地粒度档 4:1、
                      判定"复制"
  sharding          ：各 rank need 互补（Σ = 实测 prompt）→ 判定"分片"，闭环仍精确
  dirty             ：break-closure（闭环失败+归因）/ break-blocks（block ✗）/
                      jitter-caliber（口径 B 恒定性失败）→ 必须检出，禁止给干净结论
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import analyze_structure as az  # noqa: E402
import gen_synth_logs as gd  # noqa: E402


class OptsWithDefaults:
    def __init__(self, **kw):
        self.block_size = 128
        self.frame_bytes = 4096
        self.nominal = "1024,4096,16384,32768"
        self.constancy_tol = 0.05
        for k, v in kw.items():
            setattr(self, k, v)


def gen(path, extra=()):
    sys.argv = ["x", path] + list(extra)
    gd.main()
    sys.argv = ["x"]


def load_and_analyze(path, **opt_overrides):
    files, rows, _ = az.load_inputs(path)
    res = az.analyze(rows, files, OptsWithDefaults(**opt_overrides))
    return res, az.render_md(res, files, OptsWithDefaults(**opt_overrides))


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def run_clean(tmp):
    path = os.path.join(tmp, "clean_prefill.log")
    gen(path)
    res, md = load_and_analyze(path)
    hier, cal, rr = res["hierarchy"], res["calibers"], res["rank_recon"]

    # 闭环：32 rank × 3,120 keys = 99,840 精确
    check(rr["expected"] == 99840 and rr["observed"] == 99840,
          f"闭环数值错误: exp={rr['expected']} obs={rr['observed']}")
    check(rr["closure_ok"] and rr["closure_diff"] == 0, "闭环应精确（差 0）")
    check(rr["verdict"].startswith("复制"), f"判定应为复制，实际 {rr['verdict']}")
    check(rr["pattern"]["identical"] == 42 and rr["pattern"]["multi"] == 42,
          f"need 模式应 42 个请求全部相同，实际 {rr['pattern']}")
    # 每 rank 恒等
    check(rr["rank_equal"], "每 rank Σkeys 应恒等")
    per_rank = {rk: v["keys"] for rk, v in rr["rank_map"].items()}
    check(len(per_rank) == 32 and all(v == 3120 for v in per_rank.values()),
          f"每 rank Σkeys 应全为 3120，实际 {set(per_rank.values())}")
    # nkeys 分布
    check(hier["nkeys_mode"] == 49, f"众数应为 49，实际 {hier['nkeys_mode']}")
    check(abs(res["nkeys"]["mean"] - 34.667) < 0.05,
          f"均值应 ~34.67，实际 {res['nkeys']['mean']}")
    check(hier["n_gets"] == 2880, f"get 数应 2880，实际 {hier['n_gets']}")
    # 每 token 字节两栈口径
    check(abs(hier["per_tok_a"] - 87750.0) / 87750.0 < 0.005,
          f"口径 A 每 token 应 87750B，实际 {hier['per_tok_a']}")
    check(abs(cal["per_tok_b"] - 95232.0) / 95232.0 < 0.005,
          f"口径 B 每 token 应 95232B，实际 {cal['per_tok_b']}")
    check(0.07 <= cal["gap"] <= 0.10, f"口径差应 ~8.5%，实际 {cal['gap']}")
    check(cal["a_const"] and cal["b_const"], "两栈各自恒定性应通过")
    # 本地分配粒度档
    locals_ = [c for c in cal["classes"] if c["is_local_grain"]]
    check(len(locals_) == 1 and locals_[0]["key_tokens"] == 32,
          f"应识别出 32-token 本地粒度档，实际 {locals_}")
    if locals_:
        c = locals_[0]
        check(abs(c["token_ratio"] - 4.0) < 1e-9 and abs(c["byte_ratio"] - 4.0) < 0.01,
              f"聚合比应 4:1（token 与字节一致），实际 {c['token_ratio']}/{c['byte_ratio']}")
    # get_token_len 全量性
    check(res["nkeys"]["gtl"]["ratio"] == 1.0, "get_token_len 全量性应 100%")
    check(res["nkeys"]["gtl"]["coverage"] == 1.0, "clean 打点覆盖率应 100%")
    # block 对账全过，锚例档值
    br = res["block_recon"]
    check(br["n_total"] == 42 and br["n_ok"] == 42,
          f"block 对账应 42/42，实际 {br['n_ok']}/{br['n_total']}")
    b1024 = br["buckets"][1024]
    b16384 = br["buckets"][16384]
    check(b1024["expected"] == 8 * 7 and b16384["expected"] == 12 * 109,
          f"长度档 block 期望应 56/1308（1K→7、16K→109），实际 "
          f"{b1024['expected']}/{b16384['expected']}")
    # 块填充开销
    check(0 <= res["padding"]["pct"] <= 0.05,
          f"块填充应 0~5%，实际 {res['padding']['pct']}")
    # 报告结构 + 方向口径注
    for sec in ("层级还原", "nkeys 分布", "每 token 字节数", "rank 等量对账",
                "block 对账", "结构闭环对账表", "结论", "方向口径注"):
        check(sec in md, f"报告缺章节: {sec}")
    check("不可跨方向外推" in md, "方向口径注缺关键句")
    per_tok_line = [ln for ln in md.split("## 7. 结论")[1].splitlines()
                    if "每 token 字节" in ln][0]
    check("各自恒定" in per_tok_line, "clean §7 两栈恒定时应写各自恒定")
    return path


def run_sharding(tmp):
    path = os.path.join(tmp, "shard_prefill.log")
    gen(path, ["--mode", "sharding"])
    res, md = load_and_analyze(path)
    rr = res["rank_recon"]
    check(rr["closure_ok"], f"分片模式闭环应精确，实际差 {rr['closure_diff']}")
    check(rr["verdict"].startswith("分片"), f"判定应为分片，实际 {rr['verdict']}")
    check(rr["pattern"]["complementary"] == 42 and rr["pattern"]["identical"] == 0,
          f"need 模式应 42 个全部互补，实际 {rr['pattern']}")
    check("分片" in md, "报告应含分片判定")
    # 分片下 block 对账仍以整请求计（blocks = ceil(整请求 tokens/128)）
    check(res["block_recon"]["n_ok"] == 42, "分片模式 block 对账应全过")


def run_break_closure(tmp):
    path = os.path.join(tmp, "brk_c_prefill.log")
    gen(path, ["--break-closure", "0.3"])
    res, md = load_and_analyze(path)
    rr = res["rank_recon"]
    check(not rr["closure_ok"], "闭环失败必须检出")
    check(rr["closure_diff"] < 0, "丢 get 注入应为负差值")
    check(rr["verdict"].startswith("证据不足"), f"闭环失败不给判定，实际 {rr['verdict']}")
    check(rr["mismatch"], "闭环失败必须有归因表")
    check(all(m[0] == 0 for m in rr["mismatch"]),
          f"归因应全部指向 rank 0，实际 {set(m[0] for m in rr['mismatch'])}")
    check(not rr["rank_equal"], "rank 0 丢行后每 rank Σkeys 不应恒等")
    check("闭环失败" in md, "报告必须呈现闭环失败")


def run_break_blocks(tmp):
    path = os.path.join(tmp, "brk_b_prefill.log")
    gen(path, ["--break-blocks", "3"])
    res, md = load_and_analyze(path)
    br = res["block_recon"]
    check(br["n_ok"] == 39 and br["n_total"] == 42,
          f"block 对账应 39/42，实际 {br['n_ok']}/{br['n_total']}")
    check("✗" in md, "报告必须呈现 ✗ 行")
    # block 破坏不影响 rank 闭环判定
    check(res["rank_recon"]["verdict"].startswith("复制"), "block 破坏不影响闭环判定")


def run_jitter_caliber(tmp):
    path = os.path.join(tmp, "jit_prefill.log")
    gen(path, ["--jitter-caliber"])
    res, md = load_and_analyze(path)
    cal = res["calibers"]
    check(cal["b_const"] is False and cal["b_const_dev"] > 0.05,
          f"口径 B 恒定性失败必须检出，实际 dev={cal['b_const_dev']}")
    check(cal["a_const"], "口径 A 应仍恒定（注入只砸 lookup）")
    check("✗" in md, "报告必须呈现口径 B 恒定性 ✗")
    # 检视意见回归：§7 结论须用已算出的 a_const/b_const，点名超限口径，
    # 不得只要有口径 B 就写"各自恒定"
    per_tok_line = [ln for ln in md.split("## 7. 结论")[1].splitlines()
                    if "每 token 字节" in ln][0]
    check("元数据栈恒定性超限" in per_tok_line,
          f"§7 应点名元数据栈恒定性超限，实际 {per_tok_line}")
    check("各自恒定" not in per_tok_line,
          f"口径 B 超限时 §7 不得写各自恒定，实际 {per_tok_line}")


def run_cli_smoke(tmp, clean_path):
    out = os.path.join(tmp, "cli_report.md")
    proc = subprocess.run(
        [sys.executable, os.path.join(HERE, "analyze_structure.py"),
         clean_path, "-o", out, "--nominal", "1024,4096,16384,32768"],
        capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise AssertionError(f"CLI 退出码 {proc.returncode}: {proc.stderr[-500:]}")
    with open(out, encoding="utf-8") as fh:
        md = fh.read()
    for sec in ("层级还原", "nkeys 分布", "每 token 字节数", "rank 等量对账",
                "block 对账", "结构闭环对账表", "结论", "方向口径注"):
        if sec not in md:
            raise AssertionError(f"CLI 报告缺章节: {sec}")


def run_no_df_equal_split(tmp):
    """P2 检视意见回归：缺 DELAYING_FREE 实测参照时，"各 rank tokens 相同"
    同样兼容等分分片（每 rank need = 全量/rank 数，闭环同样精确成立），
    不得判复制——相同≠全量，应判证据不足。"""
    path = os.path.join(tmp, "nodf_equal_split.log")
    lines = []
    # 4 rank 等分分片：全量 10000 token，每 rank need 2500（= 全量/4）
    for rank in range(4):
        lines.append(f"[KVC][NEED_TO_LOAD] ts=1.0 rank={rank} req=1 tokens=2500")
        lines.append(f"[KVC][M_STORE_GET] ts=1.1 rank={rank} req=1 keys=20 "
                     "size_mb=2.20 cost_ms=1.0")
    # 注意：无任何 DELAYING_FREE 行
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    res, md = load_and_analyze(path)
    rr = res["rank_recon"]
    # Σ⌈2500/128⌉×4 = 20×4 = 80 == Σkeys 80：闭环精确（这正是闭环无区分力的实证）
    check(rr["closure_ok"] and rr["observed"] == 80,
          f"等分分片闭环应精确（80==80），实际 {rr['observed']} vs {rr['expected']}")
    check(rr["pattern"]["identical"] == 0 and rr["pattern"]["identical_infer"] == 1
          and rr["pattern"]["multi"] == 1,
          f"无 df 参照的相同模式应记 identical_infer 而非 identical，实际 {rr['pattern']}")
    check(not rr["verdict"].startswith("复制"),
          f"缺 df 参照不得判复制（等分分片同样满足相同+精确闭环），实际 {rr['verdict']}")
    check("证据不足" in rr["verdict"] and "相同" in rr["verdict"],
          f"判定应为证据不足（缺实测 prompt 参照，相同≠全量），实际 {rr['verdict']}")
    check("相同-仅推断" in md and "缺 DELAYING_FREE 实测参照" in md,
          "报告应呈现推断语义与降级注明，而非复制定性")


def run_single_rank_needs_no_df(tmp):
    """检视意见回归：needs 在场、闭环精确，但每个请求仅单 rank 的 need 行且无
    DELAYING_FREE 时，判定链不得停在 None——判"证据不足（无跨 rank need
    参照）"，数值对账保留。"""
    path = os.path.join(tmp, "single_rank_needs.log")
    lines = [
        "[KVC][NEED_TO_LOAD] ts=1.0 rank=0 req=1 tokens=256",
        "[KVC][M_STORE_GET] ts=1.1 rank=0 req=1 keys=2 size_mb=22.4 cost_ms=2.0",
        "[KVC][NEED_TO_LOAD] ts=2.0 rank=0 req=2 tokens=128",
        "[KVC][M_STORE_GET] ts=2.1 rank=0 req=2 keys=1 size_mb=11.2 cost_ms=1.0",
    ]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    res, md = load_and_analyze(path)
    rr = res["rank_recon"]
    check(rr["closure_ok"] and rr["observed"] == 3,
          f"单 rank needs 闭环应精确（2+1=3），实际 {rr['observed']} vs {rr['expected']}")
    check(rr["verdict"] is not None, "verdict 不得为 None（判定链必须有尾分支）")
    check("无跨 rank need 参照" in rr["verdict"],
          f"应判证据不足（无跨 rank need 参照），实际 {rr['verdict']}")
    check("判定：None" not in md and "None" not in md.split("## 5")[0].split("## 1")[1],
          "报告不得出现 None 字面量")
    check(rr["pattern"]["multi"] == 0, "单 rank needs 不构成 multi-rank 请求")


def run_degenerate_inputs(tmp):
    """P3 检视意见回归：字段齐全、格式合法但值非法的脏输入不得崩溃（走降级/跳过）。"""
    path = os.path.join(tmp, "degenerate_prefill.log")
    lines = [
        "[KVC][M_STORE_GET] ts=1.000000 rank=0 req=1 keys=2 size_mb=21.41 cost_ms=1.0",   # 合法
        "[KVC][M_STORE_GET] ts=1.000100 rank=0 req=2 keys=0 size_mb=0.00 cost_ms=0.1",    # keys=0 -> 跳过
        "[KVC][M_STORE_GET] ts=1.000150 rank=0 req=3 keys=5 size_mb=0.00 cost_ms=0.2",    # size_mb=0 -> 跳过（值非法，P3 检视意见）
        "[KVC][M_STORE_GET] ts=1.000160 req=9 keys=3 size_mb=5.0 cost_ms=0.3",            # 缺 rank -> 跳过（缺字段）
        "[KVC][LOOKUP] ts=1.000200 rank=0 req=1 key_tokens=128 key_bytes=12189696 nkeys=2",  # 合法
        "[KVC][LOOKUP] ts=1.000300 rank=0 req=1 key_tokens=0 key_bytes=100 nkeys=1",     # key_tokens=0 -> 跳过
        "[KVC][LOOKUP] ts=1.000350 rank=0 req=1 key_tokens=128 key_bytes=0 nkeys=2",     # key_bytes=0 -> 跳过（渲染层 gap 崩溃源头）
        "[KVC][LOOKUP] ts=1.000360 rank=0 req=1 key_tokens=128 key_bytes=12189696 nkeys=-49",  # nkeys 负值对消 -> 跳过
        "[KVC][LOOKUP] ts=1.000370 rank=0 req=1 nkeys=1",                                 # 缺字段 -> 跳过
        "[KVC][NEED_TO_LOAD] ts=1.000400 rank=0 req=1 tokens=0",                          # tokens=0 -> 保留（闭环归因用）
        "[KVC][NEED_TO_LOAD] ts=1.000410 rank=0 req=2",                                   # 缺 tokens -> 跳过（缺字段注明）
        "[KVC][GET_TOKEN_LEN] ts=1.000000 rank=0 req=1 token_len_chunk=256 get_token_len=256",
        "[KVC][GET_TOKEN_LEN] ts=1.000010 rank=0 req=1 token_len_chunk=256",              # 缺 get_token_len -> 跳过并注明
        "[KVC][DELAYING_FREE] ts=1.000500 req=1 blocks=0 tokens=0",                       # blocks=0 合法对账
        "[KVC][DELAYING_FREE] ts=1.000510 req=2 tokens=10",                               # 缺 blocks -> 跳过并注明
    ]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    # 不得抛异常（修复前：LOOKUP key_tokens=0 -> ZeroDivision；need tokens 全 0 -> 格式化 None -> TypeError）
    files, rws, _ = az.load_inputs(path)
    res = az.analyze(rws, files, OptsWithDefaults())
    md = az.render_md(res, files, OptsWithDefaults())

    def chk(cond, msg):
        if not cond:
            raise AssertionError("degenerate: " + msg)

    ov = res["overview"]["counts"]
    chk(ov["gets"] == 1 and ov["lookups"] == 1,
        f"缺字段/值非法的 GET 与 LOOKUP 应被跳过，实际 {ov}")
    chk(ov["needs"] == 1 and ov["gtls"] == 1 and ov["dfrees"] == 1,
        f"缺字段行应被跳过且计数递减，实际 {ov}")
    chk("size_mb<=0" in md, "size_mb=0 跳过应在降级注明中可见（keys<=0 或 size_mb<=0）")
    chk("缺 ts/rank/keys/size_mb 字段（缺字段）" in md,
        "缺字段跳过必须与值非法区分注明（GET）")
    chk("key_bytes/nkeys<=0" in md,
        "LOOKUP key_bytes=0 / nkeys 负值必须按值非法跳过并注明（渲染层 gap 崩溃/口径 B 静默消失的源头）")
    chk("缺 key_tokens/key_bytes/nkeys 字段（缺字段）" in md, "LOOKUP 缺字段须注明")
    chk("缺 rank/req/tokens 字段（缺字段）" in md, "NEED_TO_LOAD 缺字段须注明")
    chk("缺 token_len_chunk/get_token_len 字段（缺字段）" in md, "GET_TOKEN_LEN 缺字段须注明")
    chk("缺 blocks/tokens 字段（缺字段）" in md, "DELAYING_FREE 缺字段须注明")
    chk(ov["needs"] == 1, "tokens=0 的 NEED_TO_LOAD 应保留（闭环归因用）")
    chk(res["rank_recon"]["expected"] == 0 and not res["rank_recon"]["closure_ok"],
        "零 token need 应产生闭环失败（归因）而非崩溃")
    chk("块填充开销" in md and "Σneed tokens = 0" in md,
        "Σneed=0 时块填充应降级标注而非格式化 None 崩溃")
    chk("已按跳过路径剔除" in md, "被跳过的非法行应在降级注明中可见")
    chk("结构闭环对账表" in md and "方向口径注" in md, "报告应完整渲染")

    # CLI 参数除零防护：--block-size 0 / --frame-bytes 0 应被参数门槛拒绝
    for flag in ("--block-size", "--frame-bytes"):
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "analyze_structure.py"),
             path, flag, "0", "-o", os.path.join(tmp, "bad.md")],
            capture_output=True, text=True, encoding="utf-8")
        if proc.returncode == 0:
            raise AssertionError(f"degenerate: {flag}=0 应被拒绝（除零防护）")


def run_mixed_modes(tmp):
    """检视意见回归：复制形态与分片形态各有实测支持时，分别报告两种模式的
    支持率与数量、判混合模式，不按多数票（更不按相等票优先复制）归并单一形态。"""
    path = os.path.join(tmp, "mixed_mode_prefill.log")
    lines = []
    # req1：复制形态（各 rank need 相同 == df tokens）
    for rank in (0, 1):
        lines.append(f"[KVC][NEED_TO_LOAD] ts=1.0 rank={rank} req=1 tokens=256")
        lines.append(f"[KVC][M_STORE_GET] ts=1.1 rank={rank} req=1 keys=2 "
                     "size_mb=22.4 cost_ms=2.0")
    lines.append("[KVC][DELAYING_FREE] ts=1.2 req=1 blocks=2 tokens=256")
    # req2：分片形态（互补，Σ rank need == df tokens）
    lines.append("[KVC][NEED_TO_LOAD] ts=1.3 rank=0 req=2 tokens=250")
    lines.append("[KVC][M_STORE_GET] ts=1.4 rank=0 req=2 keys=2 size_mb=22.4 cost_ms=2.0")
    lines.append("[KVC][NEED_TO_LOAD] ts=1.3 rank=1 req=2 tokens=262")
    lines.append("[KVC][M_STORE_GET] ts=1.4 rank=1 req=2 keys=3 size_mb=33.6 cost_ms=3.0")
    lines.append("[KVC][DELAYING_FREE] ts=1.5 req=2 blocks=4 tokens=512")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    res, md = load_and_analyze(path)
    rr = res["rank_recon"]
    check(rr["closure_ok"], f"混合两请求应精确闭环，实际差 {rr['closure_diff']}")
    check(rr["pattern"]["identical"] == 1 and rr["pattern"]["complementary"] == 1,
          f"两形态应各 1 票，实际 {rr['pattern']}")
    check(rr["verdict"].startswith("混合模式"),
          f"两形态并存应判混合模式，实际 {rr['verdict']}")
    check("复制形态 1/2" in md and "分片形态 1/2" in md,
          "报告应分别呈现两种模式的支持率与数量")


def run_group_misallocation(tmp):
    """检视意见回归：Σ 恰好抵消的组内错位（应取 2+2、实取 1+3）不得静默通过
    总量闭环判复制——逐 (rank,req) 分组对账失败即暂停定性并归因。"""
    path = os.path.join(tmp, "group_mis_prefill.log")
    lines = [
        "[KVC][NEED_TO_LOAD] ts=1.0 rank=0 req=1 tokens=256",
        "[KVC][NEED_TO_LOAD] ts=1.0 rank=1 req=1 tokens=256",
        # 组内错位：rank0 实取 1、rank1 实取 3，Σ = 4 == 期望 2+2
        "[KVC][M_STORE_GET] ts=1.1 rank=0 req=1 keys=1 size_mb=11.2 cost_ms=1.0",
        "[KVC][M_STORE_GET] ts=1.2 rank=1 req=1 keys=3 size_mb=33.6 cost_ms=3.0",
        "[KVC][DELAYING_FREE] ts=1.5 req=1 blocks=2 tokens=256",
    ]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    res, md = load_and_analyze(path)
    rr = res["rank_recon"]
    check(rr["closure_ok"] and rr["observed"] == 4,
          "Σ 级闭环应恰好通过（4==4，错位被 Σ 抵消的形态）")
    check(len(rr["mismatch"]) == 2,
          f"(rank,req) 分组对账应列出 2 组不一致，实际 {rr['mismatch']}")
    check("分组对账失败" in rr["verdict"],
          f"组内错位应判证据不足（分组对账失败），实际 {rr['verdict']}")
    check(not rr["verdict"].startswith("复制"), "组内错位不得判复制")
    check("分组归因" in md and "Σ 精确闭环，但分组对账失败" in md,
          "报告应呈现分组失败与归因表")


def run_single_rank_no_needs(tmp):
    """检视意见回归：单 rank GET + 该请求 DELAYING_FREE、缺 NEED_TO_LOAD 时，
    数值对账保留，结构判定证据不足（缺跨 rank 行为证据），不判复制。"""
    path = os.path.join(tmp, "single_rank_prefill.log")
    lines = [
        "[KVC][M_STORE_GET] ts=1.0 rank=0 req=1 keys=2 size_mb=22.4 cost_ms=2.0",
        "[KVC][DELAYING_FREE] ts=1.5 req=1 blocks=2 tokens=256",
    ]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    res, md = load_and_analyze(path)
    rr = res["rank_recon"]
    check(rr["closure_ok"] and rr["observed"] == 2,
          "单 rank Σ 对账（delaying_free × 1 rank）应通过")
    check(rr["verdict"].startswith("证据不足") and "单 rank" in rr["verdict"],
          f"单 rank 视角应判证据不足，实际 {rr['verdict']}")
    check("block 对账" in md, "该 rank 的数值对账（block 对账）应保留呈现")


def run_gtl_partial_coverage(tmp):
    """检视意见回归：GET_TOKEN_LEN 打点覆盖不全（2 次 GET、1 条打点）时，
    观测内全量不得外推为"每次整段拉取"，全量性降级标注已观测/未观测量。"""
    path = os.path.join(tmp, "gtl_partial_prefill.log")
    lines = [
        "[KVC][M_STORE_GET] ts=1.0 rank=0 req=1 keys=1 size_mb=11.2 cost_ms=1.0",
        "[KVC][M_STORE_GET] ts=1.1 rank=0 req=2 keys=1 size_mb=11.2 cost_ms=1.0",
        "[KVC][GET_TOKEN_LEN] ts=1.0 rank=0 req=1 token_len_chunk=128 get_token_len=128",
    ]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    res, md = load_and_analyze(path)
    gtl = res["nkeys"]["gtl"]
    check(gtl and gtl["ratio"] == 1.0 and abs(gtl["coverage"] - 0.5) < 1e-9,
          f"观测内全量但覆盖率应 1/2，实际 {gtl}")
    check("**每次整段拉取**" not in md, "覆盖不全不得给全量结论")
    check("未观测 1 次 get" in md, "报告应标注未观测数量")
    check("降级：打点覆盖不全" in md, "对账表应降级标注覆盖率")
    check("打点覆盖 1/2" in md, "结论应呈现覆盖率")


def run_gen_param_guard(tmp):
    """检视意见回归：--max-keys-per-get<=0 必须在进入生成循环前被拒绝
    （0 使 chunk_keys 死循环、负数使剩余 key 数不减反增）。"""
    for bad in ("0", "-3"):
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "gen_synth_logs.py"),
             os.path.join(tmp, f"bad_gen_{bad.replace('-', 'n')}.log"),
             "--max-keys-per-get", bad],
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        check(proc.returncode != 0, f"--max-keys-per-get {bad} 应被拒绝")
        check("max-keys-per-get" in (proc.stderr + proc.stdout),
              f"拒绝信息应点名参数，实际 {(proc.stderr + proc.stdout)[-200:]}")


def run_nominal_guard(tmp):
    """检视意见回归：--nominal 非数字/非正数项必须在解析期被拒绝（非数字项
    int(float()) ValueError 崩溃、0 档名义 vs 实测参考表除零），报错点名参数。"""
    path = os.path.join(tmp, "nominal_guard.log")
    lines = [
        "[KVC][M_STORE_GET] ts=1.0 rank=0 req=1 keys=2 size_mb=22.4 cost_ms=2.0",
        "[KVC][DELAYING_FREE] ts=1.5 req=1 blocks=2 tokens=256",
    ]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    for bad, desc in (("abc", "非数字项"), ("0,1024", "非正数项"),
                      ("1024,-4096", "负数项")):
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "analyze_structure.py"), path,
             "--nominal", bad, "-o", os.path.join(tmp, "nom_guard_out.md")],
            capture_output=True, text=True, encoding="utf-8", timeout=60)
        check(proc.returncode != 0, f"--nominal {bad}（{desc}）应被拒绝")
        check("--nominal" in (proc.stderr + proc.stdout),
              f"拒绝信息应点名 --nominal（{desc}），"
              f"实际 {(proc.stderr + proc.stdout)[-150:]}")


def main():
    with tempfile.TemporaryDirectory(prefix="kvc_struct_regr_") as tmp:
        clean_path = run_clean(tmp)
        run_sharding(tmp)
        run_break_closure(tmp)
        run_break_blocks(tmp)
        run_jitter_caliber(tmp)
        run_cli_smoke(tmp, clean_path)
        run_degenerate_inputs(tmp)
        run_no_df_equal_split(tmp)
        run_single_rank_needs_no_df(tmp)
        run_mixed_modes(tmp)
        run_group_misallocation(tmp)
        run_single_rank_no_needs(tmp)
        run_gtl_partial_coverage(tmp)
        run_gen_param_guard(tmp)
        run_nominal_guard(tmp)
    print("ALL REGRESSION CHECKS PASSED")


if __name__ == "__main__":
    main()
