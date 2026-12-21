#!/bin/bash
# Tier-A case runner: skill-contract checks for kptools-kvc-packet-size-analyzer.
# 运行 unittest 契约套件（触发契约/资源完整性/改名对齐/回归全绿/工作区卫生），
# 汇总写 results/result.json；退出码 0 仅当全部检查通过。
#
# Usage: bash cases/skill-contract/run.sh   (from anywhere)
#
# 本技能带脚本与回归套件，安装/发现注册面由仓库 tests/platforms/test_codex_install.py 的
# 计数回归守护。计数快照按仓库协议（docs/platforms/codex.md「验证」节）维护：在候选合并树
# 上实测更新 tests/fixtures/codex-skill-counts.json，并同步在 docs/platforms/codex.md 补计数
# 段落（fixture 与 docs 成对更新；同批多 PR 时后合入者在新基线重测——!499 先例）。

set -u
CASE_DIR="$(cd "$(dirname "$0")" && pwd)"
SKILL_DIR="$(cd "$CASE_DIR/../.." && pwd)"
RESULTS_DIR="$CASE_DIR/results"
mkdir -p "$RESULTS_DIR"

log() { echo "[case] $*"; }

# 探测可用解释器：须能真正执行（Windows 应用商店的 python 别名占位会被拒绝）
PY=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1 && "$cand" -c "import sys" >/dev/null 2>&1; then
    PY="$cand"
    break
  fi
done
[ -z "$PY" ] && { log "no usable python interpreter found"; exit 1; }

# ---------------- contract tests (python unittest) ----------------
OUT="$("$PY" "$CASE_DIR/test_skill_contract.py" 2>&1)"
RC=$?
echo "$OUT"
UNIT_RAN="$(echo "$OUT" | sed -n 's/^Ran \([0-9][0-9]*\) tests.*/\1/p' | tail -1)"
[ -z "$UNIT_RAN" ] && UNIT_RAN=0
UNIT_FAIL=0
[ "$RC" -ne 0 ] && UNIT_FAIL=1
log "contract: ran=$UNIT_RAN rc=$RC"

# ---------------- result.json ----------------
"$PY" - "$RESULTS_DIR/result.json" "$UNIT_RAN" "$UNIT_FAIL" <<'PYEOF'
import json
import sys

out, unit_ran, unit_fail = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
result = {
    "success": unit_fail == 0 and unit_ran > 0,
    "checks_ran": unit_ran,
    "failures": unit_fail,
    "groups": {
        "contract": {"ran": unit_ran, "failures": unit_fail},
    },
}
json.dump(result, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("[case] wrote %s: %s" % (out, result))
PYEOF

# 路径作为参数传入而非内嵌进 -c 代码：Windows 下 Git Bash 会把 MSYS 路径参数
# 自动转换为本机路径，原生 python.exe 才能打开；Linux 下行为不变。
SUCCESS="$("$PY" -c 'import json,sys;print(json.load(open(sys.argv[1]))["success"])' "$RESULTS_DIR/result.json")"
[ "$SUCCESS" = "True" ] && exit 0 || exit 1
