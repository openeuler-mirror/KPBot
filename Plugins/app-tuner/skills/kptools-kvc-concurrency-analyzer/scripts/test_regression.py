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
         （检视 P3，与 --max-streams 路径同款 None 过滤；全档 None 时兜底
         分支必须真实执行且峰值段精确为 '-'——ggboom2 突变验证）
  probe-low-r2：cost 与 size 无关的高离散数据（R²≈0）→ 公式判不可判定、
         分界推导暂停（检视：R² 接近零仍宣告成立并算分界）
  probe-no-pair：基线主桶在其他档均不足 3 条 → 不劣化结论标不可判定，
         不得用基线除以自身得 1.00（检视）
  probe-dual-partial：load_kv 漏收一半条目 → 按 (ts, rank) 配对后开销比
         仍 ≈1.10，覆盖缺口可见（检视：Σ 相除误报负开销）
  probe-plateau：10→10.1→20 GB/s → 只报局部平台、不作全局封顶结论（检视）
  probe-zero-window：各档单条记录 + --max-streams → max() 空序列不抛错、
         峰值计算跳过并注明（检视）
  probe-mixed-calibers：conc4=m_store_get、conc8=load_kv → 逐档显示来源、
         判不可比、跨档判定暂停（检视）
  probe-gen-overwrite：生成器指向已有捕获日志默认拒绝（--force 覆盖）、
         正常输出落 SYNTHETIC_DATA.txt 合成标记（检视）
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
        self.r2_tol = 0.5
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
    # 不可比（传输量漂移）时不得追加封顶结论或"继续加并发"建议（检视意见）
    concl_txt = md.split("## 6")[1]
    check("封顶与继续加并发的收益判断暂缓" in concl_txt,
          "不可比时封顶/加并发判断必须暂缓")
    check("聚合吞吐封顶于" not in concl_txt, "不可比时不得输出封顶结论")
    check("继续加并发仍有收益空间" not in concl_txt, "不可比时不得建议继续加并发")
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


def write_level(root, name, lines, fname="m_store_get.log"):
    d = os.path.join(root, name)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, fname), "w", encoding="utf-8") as f:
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
    rows.append("[KVC][M_STORE_GET] ts=12 rank=3 keys=-3 size_mb=90.0 cost_ms=5.0")
    write_level(root, "conc4", rows)
    write_level(root, "conc8", rows)
    levels, cross = ac.analyze(root, OptsWithDefaults())  # 不得抛 ValueError
    for lv in levels.values():
        check(lv["n"] == 6, f"{lv['name']} 有效行应为 6，实际 {lv['n']}")
    warn = "\n".join(cross["warnings"])
    check("跳过" in warn and "非法打点" in warn, f"warnings 必须记录跳过行: {warn}")
    check("keys ≤ 0" in warn, f"负 keys 跳过必须进 warnings（检视意见：负值喂假绿）: {warn}")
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
    # 核心断言：池化 per-key 同源配对（错位配对会得到 ~5.0）
    check(pooled.get("perkey_slope") is not None
          and abs(pooled["perkey_slope"] - 0.889) / 0.889 < 0.05,
          f"池化每 key 斜率应 ≈0.889（同源配对，错位配对会得到 ~5.0），"
          f"实际 {pooled.get('perkey_slope')}")
    # 本构造的池化固定项为负（conc4 截距 -48 与 conc8 混合）——符号护栏
    # 应把分界标记为不适用，而不是渲染负值分界（检视意见 R5）
    check(b is not None and b.get("inapplicable"),
          f"负池化固定项时分界应标记不适用（模型不收敛为两段式），实际 {b}")
    warn = "\n".join(cross["warnings"])
    check("池化 per-key 拟合只用含 keys 字段的 30/60 行" in warn,
          f"缺 keys 行剔除必须进 warnings，实际: {warn}")
    md = ac.render_md(root, levels, cross, OptsWithDefaults())
    check("两工作区分界" in md, "mixed-keys 报告应完整渲染")
    check("分界不适用" in md, "负固定项分界必须降级呈现")


def run_probe_streams_none_guard(tmp):
    """P3 探针（检视意见）：封顶结论路径 max(streams) 带 None 过滤（与
    --max-streams 路径对齐），streams=None 的档不得在渲染期 TypeError 杀死整报告；
    全档 None 时兜底分支必须真实执行并输出 '-'（ggboom2 突变验证：原断言
    '-' in peak_line 被 bullet 前缀 '- ' 恒真命中，兜底分支从未被覆盖）。"""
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
    # 场景 A：单档 None（TypeError 路径守护：max() 不得与 None 比较）
    first["streams"] = None
    md = ac.render_md(root, levels, cross, OptsWithDefaults())  # 不得抛 TypeError
    check("在传流数峰值" in md, "封顶结论行必须存在")
    # 场景 B：全档 None（兜底分支必须真实走到，且峰值段精确等于 '-'）
    for lv in levels.values():
        lv["streams"] = None
    md = ac.render_md(root, levels, cross, OptsWithDefaults())  # 不得抛 TypeError
    peak_line = [ln for ln in md.splitlines() if "在传流数峰值" in ln][0]
    peak_seg = peak_line.split("在传流数峰值 ")[1].split(" ——")[0].strip()
    check(peak_seg == "-",
          f"全档 streams=None 时峰值段应精确为'-'，实际 {peak_seg!r}（整行：{peak_line!r}）")


def run_probe_low_r2(tmp):
    """P2/P3 探针（检视意见）：两档同一批高度离散数据（cost 与 size 无关）时
    拟合参数可完全一致但 R²≈0——跨档一致性检查前先看拟合优度，公式判不可判定、
    分界推导暂停，不得宣告成立并算分界。"""
    def check(cond, msg):
        if not cond:
            raise AssertionError("low-r2: " + msg)

    import random as _random
    root = os.path.join(tmp, "low_r2")
    rng = _random.Random(7)
    for name in ("conc4", "conc8"):
        rows = [f"[KVC][M_STORE_GET] ts={i * 0.1:.6f} rank={i % 4} keys={i + 1} "
                f"size_mb={100.0 + i * 50} cost_ms={rng.uniform(1.0, 500.0):.3f}"
                for i in range(60)]
        write_level(root, name, rows)
    levels, cross = ac.analyze(root, OptsWithDefaults())
    f = cross["formula"]
    check(f["verdict"] == "不可判定", f"R²≈0 应判不可判定，实际 {f['verdict']}")
    check(f["r2_low"], "r2_low 必须点名低拟合优度档")
    check(any("拟合优度" in a for a in f["attribution"]),
          "归因必须点名拟合优度不足")
    check(cross["boundary"] is None, "低 R² 时分界推导必须暂停（boundary=None）")
    md = ac.render_md(root, levels, cross, OptsWithDefaults())
    check("分界暂停推导" in md or "无法计算分界" in md, "报告必须呈现分界暂停")


def run_probe_no_pair(tmp):
    """P2 探针（检视意见）：基线主桶有 5 条、其他档该桶都不足 3 条时，基线除以
    自身恒得 1.00——须至少一个更高档有可比样本，缺档列出、结论标不可判定。"""
    def check(cond, msg):
        if not cond:
            raise AssertionError("no-pair: " + msg)

    root = os.path.join(tmp, "no_pair")
    rows4 = [f"[KVC][M_STORE_GET] ts={i * 0.5:.6f} rank={i % 4} keys={i + 1} "
             f"size_mb={100.0 + i} cost_ms={10.0 + i * 0.1}" for i in range(10)]
    rows8 = [f"[KVC][M_STORE_GET] ts={i * 0.5:.6f} rank={i % 4} keys={i + 1} "
             f"size_mb={900.0 + i * 7} cost_ms={20.0 + i * 0.2}" for i in range(10)]
    write_level(root, "conc4", rows4)
    write_level(root, "conc8", rows8)
    levels, cross = ac.analyze(root, OptsWithDefaults())
    deg = cross["degradation"]
    check(not deg["any_paired"], "无可比样本时 any_paired 必须为 False")
    check(deg["primary"] is None, "无配对桶时 primary 必须为 None")
    md = ac.render_md(root, levels, cross, OptsWithDefaults())
    check("单条不劣化检验不可判定" in md, "缺配对桶时结论必须标不可判定")
    check("排除时延/同步在单条层面的主导" not in md,
          "不得宣布不劣化（基线除以自身恒得 1.00 是假结论）")


def run_probe_dual_partial(tmp):
    """P3 探针（检视意见）：load_kv 漏收一半等耗时条目时，两批 Σ 直接相除得
    0.55 之类的负调度开销——按 (ts, rank) 配对后只用可比样本，并报告覆盖缺口。"""
    def check(cond, msg):
        if not cond:
            raise AssertionError("dual-partial: " + msg)

    root = os.path.join(tmp, "dual_partial")
    sys.argv = ["x", root, "--levels", "4,8", "--active-ranks", "3,5",
                "--util", "0.90,0.995"]
    gd.main()
    sys.argv = ["x"]
    # conc8 漏收一半 load_kv 条目（模拟上层打点丢行）
    lk_path = os.path.join(root, "conc8", "load_kv.log")
    with open(lk_path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    with open(lk_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines[::2]) + "\n")
    levels, cross = ac.analyze(root, OptsWithDefaults())
    lv8 = levels["conc8"]
    check(lv8["dual_paired"] is not None and lv8["dual_paired"] < len(lv8["rows"]),
          f"漏收条目必须表现为配对缺口，实际 paired={lv8['dual_paired']}")
    check(1.06 <= lv8["dual_ratio"] <= 1.14,
          f"配对耗时比应 ≈1.10（Σ 相除会得 ~0.55），实际 {lv8['dual_ratio']}")
    md = ac.render_md(root, levels, cross, OptsWithDefaults())
    check("配对覆盖缺口" in md and "未配对" in md, "报告必须呈现配对覆盖缺口")


def run_probe_plateau(tmp):
    """P3 探针（检视意见）：吞吐 10→10.1→20 GB/s 时，第一段低于阈值即 break
    会漏看其后接近翻倍的提升——封顶须核对候选档之后全部档位，恢复增长只报局部平台。
    构造保证公式成立（同请求集跨档复用、仅时间线不同 → agg 由窗口决定），
    使局部平台判定可通过"公式成立才给封顶结论"的门控（检视意见 R4 后续）。"""
    def check(cond, msg):
        if not cond:
            raise AssertionError("plateau: " + msg)

    root = os.path.join(tmp, "plateau")
    n_rows = 60
    base = []
    for i in range(n_rows):
        keys = i + 1
        size = keys * 34.0            # 每 key 34 MB 恒定
        cost = size / 13.5 + 0.0057  # 仿射：R²≈1，跨档拟合一致
        base.append((keys, size, cost))
    total_gb = sum(s for _, s, _ in base) / 1024.0
    # 同请求集 + 同耗时，仅窗口不同：agg = total ÷ window → 10 : 10.1 : 20
    for name, agg_target in (("conc4", 10.0), ("conc8", 10.1), ("conc16", 20.0)):
        window = total_gb / agg_target
        rows = [f"[KVC][M_STORE_GET] ts={i * (window / n_rows):.6f} rank={i % 4} "
                f"keys={base[i][0]} size_mb={base[i][1]:.2f} cost_ms={base[i][2]:.3f}"
                for i in range(n_rows)]
        write_level(root, name, rows)
    levels, cross = ac.analyze(root, OptsWithDefaults())
    tp = cross["throughput"]
    check(cross["formula"]["holds"],
          f"构造数据应公式成立（否则封顶判定被门控暂缓）：{cross['formula']['verdict']}")
    check(not tp["capped"], "10→10.1→20 不得判全局封顶")
    check(tp["plateau_start"] == "conc4",
          f"应识别局部平台起于 conc4，实际 {tp['plateau_start']}")
    md = ac.render_md(root, levels, cross, OptsWithDefaults())
    check("局部平台" in md and "不作全局封顶结论" in md, "报告必须只报局部平台")
    check("**封顶判定：聚合吞吐封顶于" not in md, "不得输出全局封顶判定")
    # 公式不成立场景：封顶结论必须暂缓（检视意见：§3/§6 不得自相矛盾）
    cross["formula"]["holds"] = False
    md2 = ac.render_md(root, levels, cross, OptsWithDefaults())
    check("封顶判定暂缓" in md2, "公式未成立时 §3 封顶判定必须暂缓")
    concl2 = md2.split("## 6")[1]
    check("封顶与继续加并发的收益判断暂缓" in concl2, "公式未成立时 §6 必须暂缓")
    check("聚合吞吐封顶于" not in concl2 and "继续加并发仍有收益空间" not in concl2,
          "公式未成立时 §6 不得输出封顶结论/加并发建议")


def run_probe_zero_window(tmp):
    """P3 探视意见探针：各档只有一条记录时窗口为零、streams 全为 None/0——
    --max-streams 下 max() 空序列不得抛错，无可用流数时跳过峰值计算并注明。"""
    def check(cond, msg):
        if not cond:
            raise AssertionError("zero-window: " + msg)

    root = os.path.join(tmp, "zero_window")
    for name in ("conc4", "conc8"):
        write_level(root, name, [
            "[KVC][M_STORE_GET] ts=1.0 rank=0 keys=5 size_mb=100.0 cost_ms=10.0"])
    levels, cross = ac.analyze(root, OptsWithDefaults(max_streams=16.0))
    check("streams_util" not in cross["throughput"],
          "无可用流数时必须跳过利用率计算（不得 max() 空序列）")
    check(all(lv["streams"] is None for lv in levels.values()),
          "零窗口档 streams 必须为 None 而非误导性的 0")
    md = ac.render_md(root, levels, cross, OptsWithDefaults(max_streams=16.0))
    check("无有效窗口" in md, "报告必须注明零窗口档")
    check("利用率计算跳过" in md, "峰值利用率跳过必须可见")


def run_probe_mixed_calibers(tmp):
    """P2 探针（检视意见）：conc4 用 m_store_get、conc8 仅 load_kv 时，两档
    分别是传输耗时与含上层调度的耗时——口径不一致不得作跨档判定，逐档显示来源。"""
    def check(cond, msg):
        if not cond:
            raise AssertionError("mixed-calibers: " + msg)

    root = os.path.join(tmp, "mixed_calibers")
    rows4 = [f"[KVC][M_STORE_GET] ts={i * 0.5:.6f} rank={i % 4} keys={i + 1} "
             f"size_mb={100.0 + i * 40} cost_ms={15.0 + i}" for i in range(40)]
    rows8 = [f"[KVC][LOAD_KV] ts={i * 0.5:.6f} rank={i % 5} keys={i + 1} "
             f"size_mb={100.0 + i * 40} cost_ms={16.5 + i}" for i in range(40)]
    write_level(root, "conc4", rows4)
    write_level(root, "conc8", rows8, fname="load_kv.log")
    levels, cross = ac.analyze(root, OptsWithDefaults())
    check(cross["caliber_mixed"], "口径混用必须被识别")
    check(cross["formula"]["verdict"] == "不可比",
          f"口径混用应判不可比，实际 {cross['formula']['verdict']}")
    md = ac.render_md(root, levels, cross, OptsWithDefaults())
    check("各档不一致" in md and "跨档判定暂停" in md, "§0 必须逐档点名口径不一致")
    check("conc4=m_store_get" in md and "conc8=load_kv" in md,
          "逐档显示数据来源（§0/§1）")


def run_probe_gen_overwrite_guard(tmp):
    """P3 探针（检视意见）：生成器与真实采集同名，输出指向已有扫参结果时默认
    拒绝覆盖并提示 --force；正常输出须落合成标记 SYNTHETIC_DATA.txt。"""
    def check(cond, msg):
        if not cond:
            raise AssertionError("gen-overwrite: " + msg)

    root = os.path.join(tmp, "gen_guard")
    sys.argv = ["x", root, "--levels", "4", "--active-ranks", "3", "--util", "0.9"]
    gd.main()
    sys.argv = ["x"]
    check(os.path.isfile(os.path.join(root, "SYNTHETIC_DATA.txt")),
          "生成目录必须落合成标记 SYNTHETIC_DATA.txt")
    # 再次生成同一目录：已有 m_store_get.log 必须被拒绝
    proc = subprocess.run(
        [sys.executable, os.path.join(HERE, "gen_synth_data.py"), root,
         "--levels", "4", "--active-ranks", "3", "--util", "0.9"],
        capture_output=True, text=True, encoding="utf-8", timeout=60)
    check(proc.returncode != 0, "已有捕获日志的目录默认必须拒绝覆盖")
    check("refusing to overwrite" in (proc.stderr + proc.stdout),
          "拒绝信息必须说明覆盖目标")
    # --force 允许覆盖
    proc = subprocess.run(
        [sys.executable, os.path.join(HERE, "gen_synth_data.py"), root,
         "--levels", "4", "--active-ranks", "3", "--util", "0.9", "--force"],
        capture_output=True, text=True, encoding="utf-8", timeout=60)
    check(proc.returncode == 0, "--force 应允许覆盖")


def run_probe_negative_boundary(tmp):
    """P3 探针（检视意见）：负截距是线性拟合常态（非脏数据），此时分界 =
    固定项 ÷ 每 key 斜率为负——不得渲染「分界 ≈ -39.9 keys ≈ -16 MB」垃圾结论，
    §4 降级"分界不适用"、§6 不输出两工作区区间。"""
    def check(cond, msg):
        if not cond:
            raise AssertionError("neg-boundary: " + msg)

    root = os.path.join(tmp, "neg_boundary")
    for name in ("conc4", "conc8"):
        rows = [f"[KVC][M_STORE_GET] ts={i * 0.5:.6f} rank={i % 4} keys={i + 1} "
                 f"size_mb={(i + 1) * 20.0:.2f} cost_ms={0.5 * (i + 1) * 20.0 - 8:.3f}"
                for i in range(60)]
        write_level(root, name, rows)
    levels, cross = ac.analyze(root, OptsWithDefaults())
    check(cross["formula"]["holds"],
          f"构造数据应公式成立（负截距不影响公式本身），实际 {cross['formula']['verdict']}")
    b = cross["boundary"]
    check(b is not None and b.get("inapplicable"),
          f"负固定项分界应标记不适用，实际 {b}")
    md = ac.render_md(root, levels, cross, OptsWithDefaults())
    check("分界不适用" in md, "§4 必须降级为分界不适用")
    check("分界 = 固定项" not in md, "不得渲染分界公式行（负值分界）")
    check("大批量区（单条 > -" not in md, "不得出现负值区间边界")
    concl_txt = md.split("## 6")[1]
    check("带宽敏感还是时延敏感" not in concl_txt,
          "§6 不得基于不适用分界输出两工作区结论")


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
        run_probe_low_r2(tmp)
        run_probe_no_pair(tmp)
        run_probe_dual_partial(tmp)
        run_probe_plateau(tmp)
        run_probe_zero_window(tmp)
        run_probe_mixed_calibers(tmp)
        run_probe_gen_overwrite_guard(tmp)
        run_probe_negative_boundary(tmp)
    print("ALL REGRESSION CHECKS PASSED")


if __name__ == "__main__":
    main()
