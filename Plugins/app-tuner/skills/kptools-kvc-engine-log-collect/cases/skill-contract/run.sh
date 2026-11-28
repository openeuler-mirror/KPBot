#!/bin/bash
# Tier-A case runner: skill-contract checks for kptools-kvc-engine-log-collect.
# 静态契约（frontmatter/资源完整性）+ 功能契约（scripts/selftest.sh 全绿）+ 工作区卫生，
# 断言后写 results/result.json；退出码 0 仅当全部检查通过。
#
# Usage: bash cases/skill-contract/run.sh   (from anywhere)

set -u
CASE_DIR="$(cd "$(dirname "$0")" && pwd)"
SKILL_DIR="$(cd "$CASE_DIR/../.." && pwd)"
RESULTS_DIR="$CASE_DIR/results"
mkdir -p "$RESULTS_DIR"
TMP_BASE="$(mktemp -d 2>/dev/null || echo "${TMPDIR:-/tmp}/kvc-contract-$$")"
mkdir -p "$TMP_BASE/selftest"

log() { echo "[case] $*"; }

if command -v python3 >/dev/null 2>&1 && python3 -c "pass" >/dev/null 2>&1; then PY=python3
elif command -v python >/dev/null 2>&1 && python -c "pass" >/dev/null 2>&1; then PY=python
else
  echo "[case] 错误：找不到可用的 python3/python（注意 Windows 商店 stub 会通过 which 但无法执行）" >&2
  exit 1
fi

# ---------------- 0) snapshot workspace state（自测前；只对比自测新增的脏文件） ----------------
snap_status() {
  if command -v git >/dev/null 2>&1 && git -C "$SKILL_DIR" rev-parse --git-dir >/dev/null 2>&1; then
    git -C "$SKILL_DIR" status --porcelain 2>/dev/null
  else
    echo ""
  fi
}
BEFORE="$(snap_status)"

# ---------------- 1) 静态契约：触发 frontmatter + 资源完整性 ----------------
"$PY" - "$SKILL_DIR" > "$TMP_BASE/static.txt" <<'PYEOF'
import re
import sys
from pathlib import Path

skill_dir = Path(sys.argv[1])
report = []

def check(name, cond):
    report.append(("ok" if cond else "bad", name))

text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", text, re.DOTALL)
check("frontmatter-parse", bool(m))
if m:
    fm = m.group(1)
    nm = re.search(r"^name:\s*(\S+)", fm, re.M)
    ds = re.search(r"^description:\s*(.+)", fm, re.M | re.S)
    name = nm.group(1) if nm else ""
    desc = ds.group(1).strip() if ds else ""
    check("frontmatter-name-is-kptools-kvc-engine-log-collect", name == "kptools-kvc-engine-log-collect")
    check("name-matches-directory", name == skill_dir.name)
    check("description-present", len(desc) >= 80)
    for kw in ("KVC", "mooncake", "回传", "收集", "kptools-tpsplit-log-analysis", "kptools-tpsplit-log-trace"):
        check("description-contains-" + kw.replace("/", "-"), kw in desc)
check("skillmd-within-500-lines", len(text.splitlines()) <= 500)

scripts = ["poll_offload.sh", "poll_diskstats.sh", "wait_settle.sh", "collect_pack.sh", "selftest.sh"]
for s in scripts:
    check("script-exists-" + s.replace(".sh", ""), (skill_dir / "scripts" / s).is_file())

crlf_free = True
shebang_ok = True
for s in scripts:
    path = skill_dir / "scripts" / s
    if not path.is_file():
        continue
    raw = path.read_bytes()
    if b"\r" in raw:
        crlf_free = False
    first = raw.splitlines()[0] if raw else b""
    if not first.startswith(b"#!/") or b"bash" not in first:
        shebang_ok = False
check("scripts-lf-line-endings", crlf_free)
check("scripts-bash-shebang", shebang_ok)
check("skillmd-references-scripts-dir", "scripts/" in text)

for status, name in report:
    print(f"{status} {name}")
PYEOF

STATIC_PASS=$(grep -c '^ok ' "$TMP_BASE/static.txt" || true)
STATIC_FAIL=$(grep -c '^bad ' "$TMP_BASE/static.txt" || true)
# 静态检查必须真的跑过：python 探活失败/静默退出会让 static.txt 为空，绝不能当作 0/0 通过
STATIC_TOTAL=$(wc -l < "$TMP_BASE/static.txt")
if [ "${STATIC_TOTAL:-0}" -lt 1 ]; then
  log "bad static-checks-produced-no-output（python 或 SKILL.md 读取异常）"
  STATIC_FAIL=$((STATIC_FAIL+1))
fi
while IFS=' ' read -r status cname; do
  log "$status $cname"
done < "$TMP_BASE/static.txt"

# ---------------- 2) 功能契约：scripts/selftest.sh 全绿（产物只写临时目录） ----------------
SELFTEST_OUT="$(bash "$SKILL_DIR/scripts/selftest.sh" "$SKILL_DIR/scripts" "$TMP_BASE/selftest" 2>&1)"
SELFTEST_RC=$?
RAN="$(printf '%s\n' "$SELFTEST_OUT" | grep -c '^\[PASS\]' || true)"
FAILED="$(printf '%s\n' "$SELFTEST_OUT" | grep -c '^\[FAIL\]' || true)"
# case.yaml 声明的 "PASS >= 20" 必须真实断言（P3 检视意见）：自检项被静默删减时，
# 只要剩余项全 PASS 且 rc=0 也不得通过——防契约断言与实现脱节的假绿
if [ "$SELFTEST_RC" -eq 0 ] && [ "${FAILED:-1}" -eq 0 ]; then
  if [ "${RAN:-0}" -ge 20 ]; then
    log "ok selftest-all-green (pass=${RAN:-0} fail=${FAILED:-0} rc=$SELFTEST_RC)"
    FUNC_PASS=1; FUNC_FAIL=0
  else
    log "bad selftest-min-checks (pass=${RAN:-0} < 20——自检项疑似被静默删减)"
    FUNC_PASS=0; FUNC_FAIL=1
  fi
else
  log "bad selftest-all-green (pass=${RAN:-0} fail=${FAILED:-0} rc=$SELFTEST_RC)"
  FUNC_PASS=0; FUNC_FAIL=1
fi

# ---------------- 3) 工作区卫生（git status 前后一致） ----------------
AFTER="$(snap_status)"
WORKSPACE_CLEAN="True"
[ "$BEFORE" != "$AFTER" ] && WORKSPACE_CLEAN="False"
log "$([ "$WORKSPACE_CLEAN" = "True" ] && echo ok || echo bad) workspace-clean (before/after status 一致)"
if [ "$WORKSPACE_CLEAN" = "True" ]; then CLEAN_PASS=1; CLEAN_FAIL=0; else CLEAN_PASS=0; CLEAN_FAIL=1; fi

# ---------------- 4) result.json ----------------
PASS=$((STATIC_PASS + FUNC_PASS + CLEAN_PASS))
FAIL=$((STATIC_FAIL + FUNC_FAIL + CLEAN_FAIL))
"$PY" - "$RESULTS_DIR/result.json" "$PASS" "$FAIL" "$STATIC_PASS" "$STATIC_FAIL" "$FUNC_PASS" "$FUNC_FAIL" "$WORKSPACE_CLEAN" <<'PYEOF'
import json
import sys

out = sys.argv[1]
passed, failures = int(sys.argv[2]), int(sys.argv[3])
static_pass, static_fail = int(sys.argv[4]), int(sys.argv[5])
func_pass, func_fail = int(sys.argv[6]), int(sys.argv[7])
workspace_clean = sys.argv[8] == "True"
result = {
    "success": failures == 0 and passed > 0,
    "checks_ran": passed + failures,
    "passed": passed,
    "failures": failures,
    "workspace_clean": workspace_clean,
    "groups": {
        "static-contract": {"passed": static_pass, "failures": static_fail},
        "selftest": {"passed": func_pass, "failures": func_fail},
        "workspace": {"passed": int(workspace_clean), "failures": int(not workspace_clean)},
    },
}
json.dump(result, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("[case] wrote %s: %s" % (out, result))
PYEOF

log "RESULT: PASS=$PASS FAIL=$FAIL"
if [ ! -s "$RESULTS_DIR/result.json" ]; then
  log "bad result-json-written（result.json 缺失或为空）"
  exit 1
fi
if [ "$FAIL" -eq 0 ] && [ "$PASS" -gt 0 ]; then exit 0; fi
exit 1
