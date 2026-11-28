#!/bin/bash
# Tier-A case runner: skill-contract checks for kptools-kvc-concurrency-analyzer.
# 静态契约（frontmatter/资源完整性）+ 功能契约（scripts/test_regression.py 全绿，
# python -B 不落字节码）+ 工作区卫生，断言后写 results/result.json；
# 退出码 0 仅当全部检查通过。
#
# Usage: bash cases/skill-contract/run.sh   (from anywhere)

set -u
CASE_DIR="$(cd "$(dirname "$0")" && pwd)"
SKILL_DIR="$(cd "$CASE_DIR/../.." && pwd)"
RESULTS_DIR="$CASE_DIR/results"
mkdir -p "$RESULTS_DIR"
TMP_BASE="$(mktemp -d 2>/dev/null || echo "${TMPDIR:-/tmp}/kvc-conc-contract-$$")"
mkdir -p "$TMP_BASE"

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
    # description 块感知捕获（检视意见）：不得用 re.S 让 (.+) 吞掉 license/
    # compatibility/metadata 整块——六项 description-contains-* 与长度检查
    # 必须绑定 description 正文本身，触发词漂移到别处要能查出
    def frontmatter_description(fm_text):
        lines = fm_text.splitlines()
        desc_lines = []
        in_desc = False
        for ln in lines:
            if in_desc:
                if ln and ln[0] not in (" ", "\t"):
                    break
                desc_lines.append(ln.strip())
            else:
                dm = re.match(r"^description:(?:[ \t]*(.*))?$", ln)
                if dm:
                    in_desc = True
                    inline = (dm.group(1) or "").strip()
                    if inline and inline not in (">", "|", ">-", "|-", ">+", "|+"):
                        desc_lines.append(inline)
                    # 块指示符（> 等）：内容在后续缩进行
        return "\n".join(desc_lines).strip()
    desc = frontmatter_description(fm)
    name = nm.group(1) if nm else ""
    check("frontmatter-name-is-kptools-kvc-concurrency-analyzer", name == "kptools-kvc-concurrency-analyzer")
    check("name-matches-directory", name == skill_dir.name)
    check("description-present", len(desc) >= 80)
    for kw in ("KVC", "并发", "带宽敏感", "时延敏感", "封顶", "kptools-kvc-engine-log-collect"):
        check("description-contains-" + kw, kw in desc)
check("skillmd-within-500-lines", len(text.splitlines()) <= 500)

scripts = ["analyze_concurrency.py", "gen_synth_data.py", "test_regression.py"]
for s in scripts:
    check("script-exists-" + s.replace(".py", ""), (skill_dir / "scripts" / s).is_file())

crlf_free = True
compilable = True
for s in scripts:
    path = skill_dir / "scripts" / s
    if not path.is_file():
        continue
    raw = path.read_bytes()
    if b"\r" in raw:
        crlf_free = False
    try:  # 内存编译，不落 __pycache__，不改工作区
        compile(raw.decode("utf-8"), str(path), "exec")
    except (SyntaxError, UnicodeDecodeError):
        compilable = False
check("scripts-lf-line-endings", crlf_free)
check("scripts-python-compilable", compilable)
check("skillmd-references-scripts-dir", "scripts/" in text)
check("skillmd-references-input-format", "references/input-format.md" in text)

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

# ---------------- 2) 功能契约：scripts/test_regression.py 全绿（-B 不落字节码；产物只写系统临时目录） ----------------
REGR_OUT="$("$PY" -B "$SKILL_DIR/scripts/test_regression.py" 2>&1)"
REGR_RC=$?
if [ "$REGR_RC" -eq 0 ] && printf '%s' "$REGR_OUT" | grep -q "ALL REGRESSION CHECKS PASSED"; then
  log "ok regression-suite-all-green (rc=$REGR_RC)"
  FUNC_PASS=1; FUNC_FAIL=0
else
  log "bad regression-suite-all-green (rc=$REGR_RC)"
  printf '%s\n' "$REGR_OUT" | tail -5 | while IFS= read -r line; do log "  | $line"; done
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
        "regression-suite": {"passed": func_pass, "failures": func_fail},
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
