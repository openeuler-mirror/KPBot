# -*- coding: utf-8 -*-
"""kptools-kv-structure-analyzer 回归自检：改动 analyze_structure.py 后必跑。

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
        self.caliber_gap_tol = 0.05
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


def run_degenerate_inputs(tmp):
    """P3 检视意见回归：字段齐全、格式合法但值非法的脏输入不得崩溃（走降级/跳过）。"""
    path = os.path.join(tmp, "degenerate_prefill.log")
    lines = [
        "[KVC][M_STORE_GET] ts=1.000000 rank=0 req=1 keys=2 size_mb=21.41 cost_ms=1.0",   # 合法
        "[KVC][M_STORE_GET] ts=1.000100 rank=0 req=2 keys=0 size_mb=0.00 cost_ms=0.1",    # keys=0 -> 跳过
        "[KVC][M_STORE_GET] ts=1.000150 rank=0 req=3 keys=5 size_mb=0.00 cost_ms=0.2",    # size_mb=0 -> 跳过（值非法，P3 检视意见）
        "[KVC][LOOKUP] ts=1.000200 rank=0 req=1 key_tokens=128 key_bytes=12189696 nkeys=2",  # 合法
        "[KVC][LOOKUP] ts=1.000300 rank=0 req=1 key_tokens=0 key_bytes=100 nkeys=1",     # key_tokens=0 -> 跳过
        "[KVC][NEED_TO_LOAD] ts=1.000400 rank=0 req=1 tokens=0",                          # tokens=0 -> 保留（闭环归因用）
        "[KVC][DELAYING_FREE] ts=1.000500 req=1 blocks=0 tokens=0",                       # blocks=0 合法对账
        "[KVC][GET_TOKEN_LEN] ts=1.000000 rank=0 req=1 token_len_chunk=256 get_token_len=256",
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
        f"keys<=0 与 size_mb<=0 的 GET、key_tokens<=0 的 LOOKUP 应被跳过，实际 {ov}")
    chk("size_mb<=0" in md, "size_mb=0 跳过应在降级注明中可见（keys<=0 或 size_mb<=0）")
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
    print("ALL REGRESSION CHECKS PASSED")


if __name__ == "__main__":
    main()
