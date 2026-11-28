#!/bin/bash
# Tier-A case runner: contract + static + stub-driven checks for the
# zipnn-bench-protocol scripts. Writes results/result.json; exit 0 only if
# every group is failure-free.
#
# Groups:
#   static  bash -n / ast.parse, torch.load pinned to weights_only=True,
#           no personal paths or private IPs, no absolute default data paths,
#           synthetic mode never a default
#   unit    test_scripts.py (unittest; numpy/torch parts skip when absent)
#   loop    loop_bench.sh driven by a stub bench_zipnn.py: round looping,
#           JSON aggregation, ABBA ordering, variant tree verification,
#           argument error paths
#
# Usage: bash cases/script-contract/run.sh   (from anywhere)

set -u
CASE_DIR="$(cd "$(dirname "$0")" && pwd)"
SKILL_DIR="$(cd "$CASE_DIR/../.." && pwd)"
SCRIPTS="$SKILL_DIR/scripts"
RESULTS_DIR="$CASE_DIR/results"
mkdir -p "$RESULTS_DIR"
TMP="$(mktemp -d)"
trap '[ "${BASH_SUBSHELL:-0}" -eq 0 ] && rm -rf "$TMP"' EXIT

declare -i STATIC_RAN=0 STATIC_FAIL=0 UNIT_RAN=0 UNIT_FAIL=0 LOOP_RAN=0 LOOP_FAIL=0
FAIL_DETAILS=()

log() { echo "[case] $*"; }

check() {  # check <group> <desc> <rc>
    local group="$1" desc="$2" rc="$3"
    case "$group" in
        static) STATIC_RAN+=1; [ "$rc" -ne 0 ] && STATIC_FAIL+=1 ;;
        unit)   UNIT_RAN+=1;   [ "$rc" -ne 0 ] && UNIT_FAIL+=1 ;;
        loop)   LOOP_RAN+=1;   [ "$rc" -ne 0 ] && LOOP_FAIL+=1 ;;
    esac
    if [ "$rc" -ne 0 ]; then
        log "FAIL: $desc"
        FAIL_DETAILS+=("$group: $desc")
    else
        log "ok: $desc"
    fi
}

PY_SCRIPTS=(bench_zipnn.py prepare_data.py parallel_bandwidth.py lat_breakdown.py)

# ---------------- static ----------------
bash -n "$SCRIPTS/loop_bench.sh"; check static "loop_bench.sh syntax" $?

for f in "${PY_SCRIPTS[@]}"; do
    python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" "$SCRIPTS/$f" 2>/dev/null
    check static "$f parses" $?
done

# torch.load 必须固定 weights_only=True（.pt 是 pickle，任意对象反序列化风险）
if grep -n "torch\.load(" "$SCRIPTS"/*.py | grep -qv "weights_only=True"; then
    check static "torch.load pinned to weights_only=True" 1
else
    check static "torch.load pinned to weights_only=True" 0
fi

# 不得内置个人路径 / 私网地址 / 绝对默认数据路径（只扫源码，不扫 __pycache__）
if grep -REn "/home/[A-Za-z0-9_.-]+|\b(192\.168|10\.[0-9]{1,3}|172\.(1[6-9]|2[0-9]|3[01]))\.[0-9]{1,3}\.[0-9]{1,3}\b" \
        "$SCRIPTS"/*.py "$SCRIPTS"/*.sh >/dev/null; then
    check static "scripts free of personal paths and private IPs" 1
else
    check static "scripts free of personal paths and private IPs" 0
fi
if grep -REn 'default="/|default='"'"'/' "$SCRIPTS"/*.py >/dev/null; then
    check static "no absolute-path argparse defaults" 1
else
    check static "no absolute-path argparse defaults" 0
fi

# 合成负载必须是显式选择，不能是默认值
if grep -REn 'add_argument\("--synthetic"[^)]*default=' "$SCRIPTS"/*.py >/dev/null; then
    check static "--synthetic has no default (must be opt-in)" 1
else
    check static "--synthetic has no default (must be opt-in)" 0
fi

# 单核口径纪律：绑核与线程数必须都被脚本**实际处理**。
# 不用子串存在性 grep —— "sched_setaffinity"/"threads" 出现在注释或 --help 文本里
# 也能命中，删掉 pin() 调用或 WARN 分支后检查照样绿（断言恒真型假绿）。
# 改为 AST 锚定：main() 里真有 pin() 调用、pin() 里真有 try/die、
# main() 里真有 threads!=1 与单核掩码的判定分支。
python3 - "$SCRIPTS/bench_zipnn.py" <<'PYCHK'
import ast, sys
tree = ast.parse(open(sys.argv[1]).read())
funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
bad = []

main, pin = funcs.get("main"), funcs.get("pin")
if main is None or pin is None:
    print("missing main()/pin()", file=sys.stderr); sys.exit(1)

# 1) main() 必须真的调用 pin(...)（不是被注释掉）
if not any(isinstance(n, ast.Call) and getattr(n.func, "id", None) == "pin"
           for n in ast.walk(main)):
    bad.append("main() does not call pin()")

# 2) main() 必须有 threads!=1 与单核掩码的判定（双约束 WARN 的实际逻辑）
src_main = ast.dump(main)
compares = [n for n in ast.walk(main) if isinstance(n, ast.Compare)]
has_threads_guard = any(
    any(isinstance(op, ast.NotEq) for op in c.ops)
    and any("threads" in ast.dump(l) for l in [c.left])
    for c in compares)
if not has_threads_guard:
    bad.append("main() has no threads != 1 guard")
if "n_allowed" not in src_main and "sched_getaffinity" not in src_main:
    bad.append("main() does not inspect the affinity mask")

# 3) pin() 必须 try 住绑核并 die(2)，且捕获 OSError/ValueError/OverflowError
tries = [n for n in ast.walk(pin) if isinstance(n, ast.Try)]
caught = set()
dies = 0
for tr in tries:
    for h in tr.handlers:
        if h.type is not None:
            names = h.type.elts if isinstance(h.type, ast.Tuple) else [h.type]
            for name in names:
                caught.add(getattr(name, "id", None) or getattr(name, "attr", None))
        dies += sum(1 for n in ast.walk(h)
                    if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "die")
if "sched_setaffinity" not in ast.dump(pin):
    bad.append("pin() does not call sched_setaffinity")
if not tries or dies == 0:
    bad.append("pin() does not wrap setaffinity in try/die")
for exc in ("OSError", "ValueError", "OverflowError"):
    if exc not in caught:
        bad.append(f"pin() does not catch {exc}")

if bad:
    print("[case] bench_zipnn pinning/threads discipline: " + "; ".join(bad), file=sys.stderr)
sys.exit(1 if bad else 0)
PYCHK
check static "bench_zipnn.py actually pins and enforces the threads caliber (AST-anchored)" $?

# ---- 评审修复的静态看护（防止后续改动把已修的口径改回去）----
# #12 聚合平均带宽必须是 MB/s，不能是 size_mb / fmean([size_mb/t])（那是秒）
if grep -q "fmean(\[size_mb / t for t in dec_times\])" "$SCRIPTS/parallel_bandwidth.py"; then
    check static "parallel_bandwidth dec_mb_s_avg is a rate, not seconds (#12)" 1
else
    check static "parallel_bandwidth dec_mb_s_avg is a rate, not seconds (#12)" 0
fi
grep -q "fmean(dec_times)" "$SCRIPTS/parallel_bandwidth.py"
check static "parallel_bandwidth averages durations then divides (#12)" $?

# #19 lat_breakdown 的等效带宽必须与其余脚本同为 MiB 口径
if grep -q "len(src) \* 1000 / p50" "$SCRIPTS/lat_breakdown.py"; then
    check static "lat_breakdown equivalent bandwidth uses MiB, not decimal (#19)" 1
else
    check static "lat_breakdown equivalent bandwidth uses MiB, not decimal (#19)" 0
fi

# #18 合成负载必须按 itemsize 换算元素数并真正转换到目标 dtype
grep -q "// tdt.itemsize" "$SCRIPTS/lat_breakdown.py" && \
    grep -q "torch.randn(n, dtype=torch.float32).to(tdt)" "$SCRIPTS/lat_breakdown.py"
check static "lat_breakdown synthetic honors --dtype and itemsize (#18)" $?
if grep -q ".to(torch.float32)$" "$SCRIPTS/lat_breakdown.py"; then
    check static "lat_breakdown has no no-op dtype conversion (#18)" 1
else
    check static "lat_breakdown has no no-op dtype conversion (#18)" 0
fi

# #24 整型是 ZipNN 0.5.4 运行时死路径，不得在任何脚本里冒充可用负载
if grep -REn '"(uint8|int8)": *\(' "$SCRIPTS/prepare_data.py" >/dev/null; then
    check static "prepare_data DISPATCH free of integer dtypes (#24)" 1
else
    check static "prepare_data DISPATCH free of integer dtypes (#24)" 0
fi
grep -q "RUNTIME_UNSUPPORTED" "$SCRIPTS/bench_zipnn.py"
check static "bench_zipnn explicitly rejects runtime-dead dtypes (#24)" $?

# #10 无损门禁必须逐字节（uint8 视图），不得对浮点张量直接 torch.equal
if grep -qE "return bool\(torch.equal\(original, decoded\)\)" "$SCRIPTS/bench_zipnn.py"; then
    check static "verify_lossless compares bytes, not float values (#10)" 1
else
    check static "verify_lossless compares bytes, not float values (#10)" 0
fi
grep -q "view(torch.uint8)" "$SCRIPTS/bench_zipnn.py"
check static "verify_lossless uses a uint8 view (#10)" $?

# #5 worker 的绑核必须在 try 内，且父进程收集结果必须带超时
python3 - "$SCRIPTS/parallel_bandwidth.py" <<'PYCHK'
import re, sys
src = open(sys.argv[1]).read()
body = src[src.index("def worker("):]
body = body[:body.index("\ndef ", 10)]
ok = True
# sched_setaffinity 之后必须紧跟 try（同一函数内、setaffinity 不在 try 之外裸奔）
m = re.search(r"try:\s*\n\s*os\.sched_setaffinity", body)
if not m:
    ok = False
if "barrier.abort()" not in body:
    ok = False
if "q.get(timeout=" not in src or "is_alive()" not in src:
    ok = False
sys.exit(0 if ok else 1)
PYCHK
check static "worker pins inside try, aborts barrier, parent collects with timeout (#5)" $?

# #6 all-physical 必须与 affinity 掩码取交集
grep -q "usable = \[c for c in group if c in avail\]" "$SCRIPTS/parallel_bandwidth.py"
check static "all-physical intersects the affinity mask (#6)" $?

# #11 聚合带宽必须来自同步窗口，不是各 worker 峰值相加
grep -q "barrier.wait(timeout=" "$SCRIPTS/parallel_bandwidth.py" && \
    grep -q "window_bytes" "$SCRIPTS/parallel_bandwidth.py" && \
    grep -q "max(r\[.window_s.\] for r in ok)" "$SCRIPTS/parallel_bandwidth.py"
check static "aggregate bandwidth uses a synchronized window (#11)" $?

# #15 type=0 回退必须按「流×块」粒度统计
grep -q "type0_fallback_blocks" "$SCRIPTS/prepare_data.py" && \
    grep -q "fb_per_stream" "$SCRIPTS/prepare_data.py"
check static "prepare_data counts type=0 fallback per stream-block (#15)" $?

# SKILL.md 文档完整性：frontmatter name 与目录一致、references 链接可解析、无孤儿分册
python3 - "$SKILL_DIR" <<'PYEOF'
import re, sys
from pathlib import Path
skill = Path(sys.argv[1])
text = (skill / "SKILL.md").read_text(encoding="utf-8")
bad = []
fm = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
if not fm:
    bad.append("no frontmatter")
else:
    m = re.search(r"^name:\s*(\S+)", fm.group(1), re.MULTILINE)
    if not m or m.group(1) != skill.name:
        bad.append(f"frontmatter name {m.group(1) if m else None!r} != dir {skill.name!r}")
    if "不适用" not in fm.group(1):
        bad.append("description lacks 不适用 boundary")
refs = {p.name for p in (skill / "references").glob("*.md")}
linked = {t.split("/")[-1] for t in re.findall(r"\]\((references/[^)]+)\)", text)}
bad += [f"broken link: {n}" for n in linked - refs]
bad += [f"orphan doc: {n}" for n in refs - linked]
for script in sorted(p.name for p in (skill / "scripts").iterdir()
                     if p.suffix in (".py", ".sh")):
    if f"scripts/{script}" not in text:
        bad.append(f"script not documented in SKILL.md: {script}")
if bad:
    print("[case] SKILL.md integrity: " + "; ".join(bad), file=sys.stderr)
sys.exit(1 if bad else 0)
PYEOF
check static "SKILL.md frontmatter/reference links/script inventory consistent" $?

# ---------------- unit ----------------
UNIT_JSON="$TMP/unit.json"
(
  cd "$CASE_DIR" || exit 1
  python3 - "$UNIT_JSON" <<'PYEOF'
import json, sys, unittest
out = sys.argv[1]
loader = unittest.TestLoader()
suite = loader.discover(start_dir=".", pattern="test_scripts.py")
runner = unittest.TextTestRunner(verbosity=1, stream=sys.stderr)
res = runner.run(suite)
json.dump({
    "ran": res.testsRun,
    "failures": len(res.failures),
    "errors": len(res.errors),
    "skipped": len(res.skipped),
    "details": [str(f[0]) for f in res.failures + res.errors],
}, open(out, "w"))
sys.exit(0 if res.wasSuccessful() else 1)
PYEOF
)
unit_rc=$?
if [ -f "$UNIT_JSON" ]; then
    RAN=$(python3 -c "import json;print(json.load(open('$UNIT_JSON'))['ran'])")
    BAD=$(python3 -c "import json;d=json.load(open('$UNIT_JSON'));print(d['failures']+d['errors'])")
    SKIP=$(python3 -c "import json;print(json.load(open('$UNIT_JSON'))['skipped'])")
    log "unit: ran=$RAN failures+errors=$BAD skipped=$SKIP"
    UNIT_RAN+="$RAN"; UNIT_FAIL+="$BAD"
    if [ "$BAD" -ne 0 ]; then
        python3 -c "import json;[print('[case]   - '+x) for x in json.load(open('$UNIT_JSON'))['details']]"
        FAIL_DETAILS+=("unit: $BAD test failure(s)/error(s)")
    fi
    [ "$RAN" -ge 25 ] || { FAIL_DETAILS+=("unit: only $RAN tests ran (<25)"); UNIT_FAIL+=1; }
else
    log "FAIL: unit tests produced no result"
    UNIT_RAN+=1; UNIT_FAIL+=1
    FAIL_DETAILS+=("unit: no result json")
fi
[ "$unit_rc" -eq 0 ] || true   # 明细已按计数记录

# ---------------- loop_bench.sh (stub driven) ----------------
STUB="$TMP/stub"
mkdir -p "$STUB/scripts"
cat > "$STUB/scripts/bench_zipnn.py" <<'PYEOF'
#!/usr/bin/env python3
"""Stub bench_zipnn.py: emits canned JSON so loop_bench.sh can be tested
without torch/zipnn. Records invocation order via $ORDER_LOG when set.

Env knobs:
  ORDER_LOG        append the --tag of each invocation (ABBA order assertions)
  STUB_FAIL_ROUND  round number whose lossless check fails (writes JSON, exit 1)
  STUB_CORE_PATH   override env.zipnn_core to simulate two trees sharing one
                   installed C extension (the classic A/B false positive)
"""
import argparse, json, os, sys
ap = argparse.ArgumentParser()
ap.add_argument("--tag"); ap.add_argument("--json")
ap.add_argument("--data"); ap.add_argument("--threads"); ap.add_argument("--cpu")
ap.add_argument("-n", "--iterations"); ap.add_argument("--synthetic")
ap.add_argument("--dtype"); ap.add_argument("--noise-band")
ap.add_argument("--unknown-ok", action="store_true")
args, _extra = ap.parse_known_args()
if os.environ.get("ORDER_LOG"):
    with open(os.environ["ORDER_LOG"], "a") as fh:
        fh.write((args.tag or "?") + "\n")
tag = args.tag or "round1"
import re as _re
if "base" in tag:
    base = 500.0
elif "opt" in tag:
    base = 600.0
else:
    # 单配置模式按轮号缩放，使"汇总读入陈旧轮次"能被中位数区分出来
    _m = _re.search(r"round(\d+)", tag)
    base = 100.0 * int(_m.group(1)) if _m else 500.0
# 计时进程自己记录模块来源：只检查 zipnn 包装层不够，两棵树共用同一个
# 已安装 zipnn_core 时 A/B 比的是同一份 C 扩展。桩按 PYTHONPATH 下文件是否
# 真实存在来上报，缺失即上报导入错误（与 bench_zipnn._module_provenance 同语义）
tree = (os.environ.get("PYTHONPATH") or "").split(":")[0] or "/stub-tree"
_pkg = os.path.join(tree, "zipnn", "__init__.py")
_shared = os.environ.get("STUB_CORE_PATH")
# STUB_CORE_PATH 模拟"两棵树都加载同一个已安装的 zipnn_core"：该路径按原样上报
# （现实中它确实存在，只是不在 variant 树下），不做存在性检查
_core = _shared or os.path.join(tree, "zipnn_core.so")
env = {"zipnn": _pkg if os.path.isfile(_pkg) else None,
       "zipnn_core": _core if (_shared or os.path.isfile(_core)) else None}
for _mod in ("zipnn", "zipnn_core"):
    if env[_mod] is None:
        env[_mod + "_import_error"] = "No module named '%s' under %s" % (_mod, tree)
        del env[_mod]
res = {"tag": tag, "dtype": "float8_e4m3fn", "ratio": 1.172, "lossless": True,
       "compress_mb_s": base, "decompress_mb_s_median": base * 1.5,
       "decompress_mb_s_avg": base * 1.5, "decompress_mb_s_peak": base * 1.6,
       "spread_pct": 1.0, "decidable": True, "env": env}
fail_round = os.environ.get("STUB_FAIL_ROUND")
if fail_round and fail_round in tag.split("_")[0]:
    res["lossless"] = False
if args.json:
    json.dump(res, open(args.json, "w"))
print(f"  ratio          = {res['ratio']}x")
print(f"  compress       = {res['compress_mb_s']} MB/s")
print(f"  decompress avg = {res['decompress_mb_s_avg']} MB/s")
print(f"  spread         = {res['spread_pct']}%")
print(f"  lossless       = {res['lossless']}")
if res["lossless"] is False:
    print("[bench_zipnn] ERROR: 无损校验失败：数据不一致，吞吐数字无意义", file=sys.stderr)
    sys.exit(1)
sys.exit(0)
PYEOF
chmod +x "$STUB/scripts/bench_zipnn.py"

OUT1="$TMP/out_single"
ORDER1="$TMP/order_single.txt"
ORDER_LOG="$ORDER1" bash "$SCRIPTS/loop_bench.sh" -r 3 -o "$OUT1" -s "$STUB" \
    -- --data fake.pt --threads 1 > "$TMP/single.log" 2>&1
check loop "single-config 3 rounds exit 0" $?
[ "$(ls "$OUT1"/round*.json 2>/dev/null | wc -l)" -eq 3 ]
check loop "single-config wrote 3 round JSONs" $?
grep -q "median=" "$TMP/single.log"
check loop "single-config prints min/median/max summary" $?
[ "$(wc -l < "$ORDER1")" -eq 3 ]
check loop "single-config invoked bench 3 times" $?

# A/B 模式：两个 variant 树，各带一个可 import 的 zipnn 包
for v in A B; do
    mkdir -p "$TMP/tree$v/zipnn"
    echo "" > "$TMP/tree$v/zipnn/__init__.py"
    echo "" > "$TMP/tree$v/zipnn_core.so"      # 每棵树各自的 C 扩展
done
OUT2="$TMP/out_ab"
ORDER2="$TMP/order_ab.txt"
ORDER_LOG="$ORDER2" bash "$SCRIPTS/loop_bench.sh" -r 3 -o "$OUT2" -s "$STUB" \
    --variant "base:$TMP/treeA" --variant "opt:$TMP/treeB" \
    -- --data fake.pt --threads 1 > "$TMP/ab.log" 2>&1
check loop "A/B mode exit 0" $?
EXPECTED=$'round1_base\nround1_opt\nround2_opt\nround2_base\nround3_base\nround3_opt'
ACTUAL="$(cat "$ORDER2" 2>/dev/null)"
[ "$ACTUAL" = "$EXPECTED" ]
check loop "A/B mode uses ABBA balanced order" $?
grep -q "配对比值" "$TMP/ab.log"
check loop "A/B mode reports paired ratio" $?
grep -q "zipnn=$TMP/treeA/zipnn/__init__.py" "$TMP/ab.log" && \
    grep -q "zipnn_core=$TMP/treeA/zipnn_core.so" "$TMP/ab.log"
check loop "A/B mode verifies provenance of BOTH zipnn and zipnn_core" $?
[ "$(ls "$OUT2"/round*_base.json 2>/dev/null | wc -l)" -eq 3 ] && \
    [ "$(ls "$OUT2"/round*_opt.json 2>/dev/null | wc -l)" -eq 3 ]
check loop "A/B mode wrote per-variant JSONs" $?
grep -q "median=1.2000" "$TMP/ab.log"
check loop "A/B paired ratio computed from stub values (600*1.5/500*1.5=1.2)" $?

# variant 树不含 zipnn 时必须 WARN 并置非零退出（A/B 无效不能被静默接受）
mkdir -p "$TMP/empty_tree"
OUT3="$TMP/out_bad"
bash "$SCRIPTS/loop_bench.sh" -r 1 -o "$OUT3" -s "$STUB" \
    --variant "base:$TMP/treeA" --variant "opt:$TMP/empty_tree" \
    -- --data fake.pt > "$TMP/bad.log" 2>&1
rc=$?
[ "$rc" -ne 0 ] && grep -q "A/B 无效" "$TMP/bad.log"
check loop "A/B rejects a variant tree that does not provide zipnn" $?

# #13 两棵树共用同一个已安装 zipnn_core → 必须判 A/B 无效（最常见的假阳性）
OUT_SHARED="$TMP/out_shared_core"
STUB_CORE_PATH="/usr/lib64/python3.11/site-packages/zipnn_core.so" \
    bash "$SCRIPTS/loop_bench.sh" -r 1 -o "$OUT_SHARED" -s "$STUB" \
    --variant "base:$TMP/treeA" --variant "opt:$TMP/treeB" \
    -- --data fake.pt > "$TMP/shared.log" 2>&1
rc=$?
[ "$rc" -ne 0 ] && grep -q "zipnn_core=/usr/lib64" "$TMP/shared.log" && grep -q "A/B 无效" "$TMP/shared.log"
check loop "A/B detects two trees sharing one installed zipnn_core" $?

# #4 无损校验失败必须是硬门禁：非零退出 + 失败轮次排除出汇总
OUT_LL="$TMP/out_lossless"
STUB_FAIL_ROUND=round2 bash "$SCRIPTS/loop_bench.sh" -r 3 -o "$OUT_LL" -s "$STUB" \
    -- --data fake.pt > "$TMP/lossless.log" 2>&1
rc=$?
[ "$rc" -ne 0 ] && grep -q "无损校验失败轮次：\['round2'\]" "$TMP/lossless.log" && \
    grep -q "n=2/3" "$TMP/lossless.log"
check loop "lossless failure is a hard gate (exit!=0, round excluded)" $?

# #4 附：A/B 模式下无损失败轮次不得参与配对比值
OUT_ABLL="$TMP/out_ab_lossless"
STUB_FAIL_ROUND=round2 bash "$SCRIPTS/loop_bench.sh" -r 3 -o "$OUT_ABLL" -s "$STUB" \
    --variant "base:$TMP/treeA" --variant "opt:$TMP/treeB" \
    -- --data fake.pt > "$TMP/ab_lossless.log" 2>&1
rc=$?
[ "$rc" -ne 0 ] && grep -q "n=2，已排除无损失败轮次" "$TMP/ab_lossless.log"
check loop "A/B paired ratio excludes lossless-failed rounds" $?

# #14 复用 -o 目录时不得读入上一次运行的陈旧轮次
OUT_REUSE="$TMP/out_reuse"
bash "$SCRIPTS/loop_bench.sh" -r 3 -o "$OUT_REUSE" -s "$STUB" -- --data fake.pt > /dev/null 2>&1
bash "$SCRIPTS/loop_bench.sh" -r 2 -o "$OUT_REUSE" -s "$STUB" -- --data fake.pt > "$TMP/reuse.log" 2>&1
rc=$?
# 桩按轮号给带宽（round1=100/round2=200/round3=300）；若读入陈旧 round3，
# compress 中位数会是 200 而不是 150
[ "$rc" -eq 0 ] && grep -q "n=2/2" "$TMP/reuse.log" && grep -q "median=  150.00" "$TMP/reuse.log"
check loop "reused -o dir aggregates only this run's rounds" $?

# 参数错误路径
bash "$SCRIPTS/loop_bench.sh" -r 1 -o "$TMP/o4" -s "$STUB" --variant "only:$TMP/treeA" \
    -- --data x > /dev/null 2>&1
[ $? -eq 2 ]
check loop "rejects a single --variant" $?
# #3 三个及以上 variant 必须报错，不得静默降级为单配置
bash "$SCRIPTS/loop_bench.sh" -r 1 -o "$TMP/o7" -s "$STUB" \
    --variant "a:$TMP/treeA" --variant "b:$TMP/treeB" --variant "c:$TMP/treeA" \
    -- --data x > "$TMP/v3.log" 2>&1
rc=$?
[ "$rc" -eq 2 ] && grep -q "只接受 0 个（单配置）或 2 个" "$TMP/v3.log"
check loop "rejects 3+ --variant instead of silently degrading" $?
bash "$SCRIPTS/loop_bench.sh" -r abc -o "$TMP/o5" -s "$STUB" -- --data x > /dev/null 2>&1
[ $? -eq 2 ]
check loop "rejects non-numeric -r" $?
bash "$SCRIPTS/loop_bench.sh" -r 1 -o "$TMP/o6" -s "$TMP/nonexistent" -- --data x > /dev/null 2>&1
[ $? -eq 2 ]
check loop "rejects missing skill dir" $?
bash "$SCRIPTS/loop_bench.sh" --bogus > /dev/null 2>&1
[ $? -eq 2 ]
check loop "rejects unknown option" $?

# ---------------- result.json ----------------
TOTAL_FAIL=$((STATIC_FAIL + UNIT_FAIL + LOOP_FAIL))
python3 - "$RESULTS_DIR/result.json" "$STATIC_RAN" "$STATIC_FAIL" "$UNIT_RAN" "$UNIT_FAIL" \
    "$LOOP_RAN" "$LOOP_FAIL" "$TOTAL_FAIL" "$(printf '%s|' "${FAIL_DETAILS[@]:-}")" <<'PYEOF'
import json, sys
path, sr, sf, ur, uf, lr, lf, tf, details = sys.argv[1:10]
out = {
    "success": int(tf) == 0,
    "failures": int(tf),
    "static_ran": int(sr), "static_failures": int(sf),
    "unit_ran": int(ur), "unit_failures": int(uf),
    "loop_ran": int(lr), "loop_failures": int(lf),
    "failure_details": [d for d in details.split("|") if d],
}
json.dump(out, open(path, "w"), indent=2, ensure_ascii=False)
print(json.dumps(out, indent=2, ensure_ascii=False))
PYEOF

[ "$TOTAL_FAIL" -eq 0 ] || exit 1
exit 0
