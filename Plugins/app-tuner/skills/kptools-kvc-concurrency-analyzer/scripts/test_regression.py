# -*- coding: utf-8 -*-
"""kptools-kvc-concurrency-analyzer 回归自检：改动 analyze_concurrency.py 后必跑。

夹具（gen_synth_data.py 生成或手工构造）：
  clean：公式成立 + 不劣化 + 封顶 conc32 + 双口径 1.10
  dirty：注入传输量漂移(conc16 x1.25) / 固定项膨胀(conc32 x3) / 斜率漂移(conc64 x0.75)
         → 必须检出且判定不可比/劣化，禁止给"成立"结论
  probe-degenerate：每档仅 2 行（拟合必然失败）→ 公式必须判"不可判定"，
         禁止空列表 0 偏差空洞通过一致性检查（检视 P2）
  probe-invalid-lines：混入 size_mb=0 / 负值 / cost_ms=0 行 → 跳过不崩溃，
         计数入 warnings（检视 P3）
  probe-finegrained：细粒度档序 4,6,8,10 平台后 → 封顶必须判出（检视 P3，
         旧"并发翻倍"前置在此档序永不触发）
  probe-mixed-keys：conc4 缺 keys + conc8 有 keys → 池化 per-key 必须同源配对，
         错位 zip 的斜率/分界失真必须消除（检视 P2）
  probe-streams-none：streams=None 档 + 封顶路径 → 渲染期 TypeError 必须消除
         （检视 P3，与 --max-streams 路径同款 None 过滤）
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import analyze_concurrency as ac  # noqa: E402
import gen_synth_data as gd  # noqa: E402

CLEAN_PARAMS = dict(levels="4,8,16,32,64", util="0.90,0.96,0.98,0.995,0.995",
                    active_ranks="3,5,7,8,8")
DIRTY_ARGS = ["--drift-slope", "conc64=0.75",
              "--drift-volume", "conc16=1.25",
              "--drift-fixed", "conc32=3"]


class OptsWithDefaults:
    def __init__(self, **kw):
        self.bw_tol = 0.10
        self.stable_tol = 0.10
        self.degrade_tol = 1.10
        self.volume_tol = 0.05
        self.cap_growth = 0.03
        self.mb_per_token = None
        self.max_streams = None
        for k, v in kw.items():
            setattr(self, k, v)


def gen(root, dirty=False):
    args = ["x", root]
    for k, v in CLEAN_PARAMS.items():
        args += [f"--{k.replace('_', '-')}", v]
    if dirty:
        args += DIRTY_ARGS
    sys.argv = args
    gd.main()
    sys.argv = ["x"]


def run_clean(tmp):
    root = os.path.join(tmp, "clean")
    gen(root, dirty=False)
    levels, cross = ac.analyze(root, OptsWithDefaults())
    lvs = list(levels.values())

    def check(cond, msg):
        if not cond:
            raise AssertionError("clean: " + msg)

    f = cross["formula"]
    check(f["holds"] and f["verdict"] == "成立", f"公式应成立，实际 {f['verdict']}")
    check(f["bw_spread"] <= 0.06, f"带宽重合度过差: {f['bw_spread']:.3f}")
    for lv in lvs:
        check(12.5 <= lv["fit_bw"] <= 14.5, f"{lv['name']} 拟合带宽 {lv['fit_bw']}")
        check(4.0 <= lv["fit_fixed"] <= 7.5, f"{lv['name']} 固定项 {lv['fit_fixed']}")
        check(0.84 <= lv["perkey_slope"] <= 0.97, f"{lv['name']} 每 key 斜率 {lv['perkey_slope']}")
        check(0.95 <= lv["perkey_med"] <= 1.12, f"{lv['name']} 每 key 中位 {lv['perkey_med']}")
        check(1.06 <= lv["dual_ratio"] <= 1.14, f"{lv['name']} 双口径 {lv['dual_ratio']}")
    check(cross["volume"]["constant"], "传输量应恒定")
    check(not cross["degradation"]["degraded"], "不应检出劣化")
    pr = cross["degradation"]["primary"]
    check(pr is not None and pr["ratio"] <= 1.05, f"主桶跨档比 {pr and pr['ratio']}")

    tp = cross["throughput"]
    check(tp["capped"] and tp["cap_level"] == "conc32",
          f"应封顶于 conc32，实际 cap={tp['cap_level']}")
    aggs = tp["agg"]
    check(aggs[0] < 35 and 75 <= aggs[-1] <= 95, f"聚合吞吐 {aggs}")
    streams = [lv["streams"] for lv in lvs]
    for s, lo, hi in zip(streams, (2.2, 4.0, 5.8, 6.6, 6.6), (2.9, 5.0, 6.8, 7.7, 7.7)):
        check(lo <= s <= hi, f"在传流数 {s}")
    b = cross["boundary"]
    check(b and 5.3 <= b["keys"] <= 7.4, f"分界 keys {b and b['keys']}")
    check(b and 64 <= b["mb"] <= 90, f"分界 MB {b and b['mb']}")
    # 陷阱防护：在传流数 ≠ 聚合 ÷ 并发
    conc4 = lvs[0]
    check(abs(conc4["streams"] - conc4["agg"] / 11.6) < 0.5,
          f"streams 语义错误: {conc4['streams']}")
    check(abs(conc4["streams"] - conc4["agg"] / 4) > 2.5,
          "streams 退化成 聚合÷并发（陷阱）")
    return root


def run_dirty(tmp):
    root = os.path.join(tmp, "dirty")
    gen(root, dirty=True)
    levels, cross = ac.analyze(root, OptsWithDefaults())
    lvs = list(levels.values())

    def check(cond, msg):
        if not cond:
            raise AssertionError("dirty: " + msg)

    f = cross["formula"]
    check(not f["holds"], "公式必须不成立/不可比（脏数据）")
    check(f["verdict"] in ("不可比", "不成立"), f"判定 {f['verdict']}")
    check(not cross["volume"]["constant"], "传输量漂移必须检出")
    attr = "\n".join(f["attribution"])
    check("传输量未恒定" in attr, "归因必须含传输量未恒定")
    check("conc16" in attr, "归因必须指向 conc16（传输量漂移档）")
    check("conc64" in attr and "斜率漂移" in attr, "归因必须指出 conc64 斜率漂移")
    check(cross["degradation"]["degraded"], "劣化必须检出")
    check("conc32" in attr and "固定项" in attr, "归因必须含 conc32 固定项膨胀")
    # 脏数据下报告仍可渲染，且结论含"先归因"字样
    md = ac.render_md(root, levels, cross, OptsWithDefaults())
    check("先归因" in md or "先修扫参设计" in md, "结论必须先归因，不直接给管道结论")
    # 措辞锚定完整短语"公式判定：成立"——"不成立/不可比/不可判定"均不含该子串，
    # 不得用 `or True` 中性化本条守护（脏数据下报告不得给成立结论）
    check("公式判定：成立" not in md,
          "脏数据下报告不得输出『公式判定：成立』")
    return root


def run_cli_smoke(tmp, clean_root):
    out = os.path.join(tmp, "cli_report.md")
    proc = subprocess.run(
        [sys.executable, os.path.join(HERE, "analyze_concurrency.py"),
         clean_root, "-o", out],
        capture_output=True, text=True, encoding="utf-8")
    if proc.returncode != 0:
        raise AssertionError(f"CLI 退出码 {proc.returncode}: {proc.stderr[-500:]}")
    if not os.path.exists(out):
        raise AssertionError("CLI 未落盘报告")
    with open(out, encoding="utf-8") as fh:
        md = fh.read()
    for sec in ("公式验证", "单条不劣化", "聚合吞吐", "两工作区分界", "双口径", "结论"):
        if sec not in md:
            raise AssertionError(f"报告缺章节: {sec}")


def write_level(root, name, lines):
    d = os.path.join(root, name)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "m_store_get.log"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def run_probe_degenerate(tmp):
    """P2 探针：每档仅 2 行 → 拟合失败 → 必须判'不可判定'，禁止空洞通过。"""
    def check(cond, msg):
        if not cond:
            raise AssertionError("degenerate: " + msg)

    root = os.path.join(tmp, "degenerate")
    rows = [f"[KVC][M_STORE_GET] ts={i} rank={i} keys={10 + i} "
            f"size_mb={100.0 + i * 50} cost_ms={20.0 + i * 10}" for i in range(2)]
    write_level(root, "conc4", rows)
    write_level(root, "conc8", rows)
    levels, cross = ac.analyze(root, OptsWithDefaults())
    f = cross["formula"]
    check(f["verdict"] == "不可判定", f"应判不可判定，实际 {f['verdict']}")
    check(not f["holds"], "不可判定时 holds 必须为 False")
    check(not f["fits_complete"], "fits_complete 必须为 False（拟合不全）")
    check(f["bw_spread"] is None, "空拟合列表偏差必须是 None 而非 0")
    check(any("拟合失败" in a or "数据不足" in a for a in f["attribution"]),
          "归因必须点名拟合失败/数据不足")
    md = ac.render_md(root, levels, cross, OptsWithDefaults())
    check("不可判定" in md, "报告必须写明不可判定")
    check("公式判定：成立" not in md, "退化数据禁止输出'公式判定：成立'")


def run_probe_invalid_lines(tmp):
    """P3 探针：size_mb=0 / 负值 / cost_ms=0 行 → 跳过、计数入 warnings、不崩溃。"""
    def check(cond, msg):
        if not cond:
            raise AssertionError("invalid-lines: " + msg)

    root = os.path.join(tmp, "invalid")
    rows = []
    for i in range(6):
        rows.append(f"[KVC][M_STORE_GET] ts={i} rank={i} keys={5 + i} "
                    f"size_mb={80.0 + i * 30} cost_ms={15.0 + i * 3}")
    rows.append("[KVC][M_STORE_GET] ts=9 rank=0 keys=3 size_mb=0 cost_ms=5.0")
    rows.append("[KVC][M_STORE_GET] ts=10 rank=1 keys=3 size_mb=-5.0 cost_ms=5.0")
    rows.append("[KVC][M_STORE_GET] ts=11 rank=2 keys=3 size_mb=90.0 cost_ms=0")
    write_level(root, "conc4", rows)
    write_level(root, "conc8", rows)
    levels, cross = ac.analyze(root, OptsWithDefaults())  # 不得抛 ValueError
    for lv in levels.values():
        check(lv["n"] == 6, f"{lv['name']} 有效行应为 6，实际 {lv['n']}")
    warn = "\n".join(cross["warnings"])
    check("跳过" in warn and "非法打点" in warn, f"warnings 必须记录跳过行: {warn}")
    md = ac.render_md(root, levels, cross, OptsWithDefaults())
    check("跳过" in md, "报告必须显示跳过提示")


def run_probe_finegrained(tmp):
    """P3 探针：细粒度档序 4,6,8,10 平台后必须判出封顶（旧翻倍前置永不触发）。"""
    def check(cond, msg):
        if not cond:
            raise AssertionError("finegrained: " + msg)

    root = os.path.join(tmp, "finegrained")
    sys.argv = ["x", root, "--levels", "4,6,8,10",
                "--active-ranks", "3,5,7,7",
                "--util", "0.90,0.96,0.995,0.995"]
    gd.main()
    sys.argv = ["x"]
    _, cross = ac.analyze(root, OptsWithDefaults())
    tp = cross["throughput"]
    check(tp["capped"], f"细粒度档序平台后必须判封顶（growth={tp['growth']}）")
    check(tp["cap_level"] == "conc8",
          f"应封顶于 conc8（其后 conc8→10 增长 <3%），实际 {tp['cap_level']}")


def run_probe_mixed_keys(tmp):
    """P2 探针（检视意见）：conc4 缺 keys、conc8 有 keys（真斜率 0.889 ms/key、
    12 MB/key）→ 池化 per-key 必须同源配对——修复前 all_keys 与 all_costs 长度
    不等、zip 把 conc4 的 cost 配到 conc8 的 keys 上（两档 cost 序列不同时斜率
    静默失真），分界随之失真。"""
    def check(cond, msg):
        if not cond:
            raise AssertionError("mixed-keys: " + msg)

    root = os.path.join(tmp, "mixed_keys")
    # conc4 缺 keys，cost 序列与 conc8 刻意不同（5j+2），错位配对时斜率会变成 ~5
    rows4 = [f"[KVC][M_STORE_GET] ts={i} rank={i} "
             f"size_mb={100.0 + i * 10} cost_ms={5.0 * i + 2.0}"
             for i in range(30)]
    write_level(root, "conc4", rows4)   # 缺 keys 字段（目录按 conc 升序排在前面）
    # conc8 有 keys：0.889 ms/key、12 MB/key（cost = 0.889*keys + 1.0）
    rows8 = [f"[KVC][M_STORE_GET] ts={100 + i} rank={i} keys={i + 1} "
             f"size_mb={12.0 * (i + 1)} cost_ms={0.889 * (i + 1) + 1.0}"
             for i in range(30)]
    write_level(root, "conc8", rows8)
    levels, cross = ac.analyze(root, OptsWithDefaults())
    pooled, b = cross["pooled"], cross["boundary"]
    check(pooled.get("perkey_slope") is not None
          and abs(pooled["perkey_slope"] - 0.889) / 0.889 < 0.05,
          f"池化每 key 斜率应 ≈0.889（同源配对，错位配对会得到 ~5.0），"
          f"实际 {pooled.get('perkey_slope')}")
    check(b is not None and abs(b["perkey_mb_med"] - 12.0) < 0.01,
          f"perkey_mb_med 应 ≈12 MB/key，实际 {b and b['perkey_mb_med']}")
    warn = "\n".join(cross["warnings"])
    check("池化 per-key 拟合只用含 keys 字段的 30/60 行" in warn,
          f"缺 keys 行剔除必须进 warnings，实际: {warn}")
    md = ac.render_md(root, levels, cross, OptsWithDefaults())
    check("两工作区分界" in md, "mixed-keys 报告应完整渲染")


def run_probe_streams_none_guard(tmp):
    """P3 探针（检视意见）：封顶结论路径 max(streams) 带 None 过滤（与
    --max-streams 路径对齐），streams=None 的档不得在渲染期 TypeError 杀死整报告。"""
    def check(cond, msg):
        if not cond:
            raise AssertionError("streams-none: " + msg)

    root = os.path.join(tmp, "streams_none")
    sys.argv = ["x", root, "--levels", "4,8", "--active-ranks", "3,5",
                "--util", "0.90,0.995"]
    gd.main()
    sys.argv = ["x"]
    levels, cross = ac.analyze(root, OptsWithDefaults())
    cross["throughput"]["capped"] = True          # 强制走封顶结论路径
    cross["throughput"]["cap_level"] = "conc4"
    first = next(iter(levels.values()))
    first["streams"] = None                      # 注入无 streams 档
    md = ac.render_md(root, levels, cross, OptsWithDefaults())  # 不得抛 TypeError
    check("在传流数峰值" in md, "封顶结论行必须存在")
    peak_line = [ln for ln in md.splitlines() if "在传流数峰值" in ln][0]
    check("-" in peak_line, f"全档 streams=None 时峰值应输出'-'，实际: {peak_line}")


def main():
    with tempfile.TemporaryDirectory(prefix="kvc_regr_") as tmp:
        clean_root = run_clean(tmp)
        run_dirty(tmp)
        run_cli_smoke(tmp, clean_root)
        run_probe_degenerate(tmp)
        run_probe_invalid_lines(tmp)
        run_probe_finegrained(tmp)
        run_probe_mixed_keys(tmp)
        run_probe_streams_none_guard(tmp)
    print("ALL REGRESSION CHECKS PASSED")


if __name__ == "__main__":
    main()
