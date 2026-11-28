#!/usr/bin/env bash
# kptools-ebpf-runqlat 自测：静态断言 + 参数负向 + 环境 OK 时真实冒烟
# 环境不满足（非 root / 无 bcc）冒烟 SKIP，整体仍可跑
set -uo pipefail
S="$(cd "$(dirname "$0")/../.." && pwd)"
PASS=0; FAIL=0; SKIP=0
ok()   { PASS=$((PASS+1)); echo "PASS: $*"; }
bad()  { FAIL=$((FAIL+1)); echo "FAIL: $*" >&2; }
skip() { SKIP=$((SKIP+1)); echo "SKIP: $*" >&2; }

[ -s "$S/SKILL.md" ] && ok "SKILL.md 存在" || bad "SKILL.md 缺失"
bash -n "$S/scripts/collect.sh" 2>/dev/null && ok "collect.sh 语法" || bad "collect.sh 语法错误"
grep -q 'PYTHONUNBUFFERED' "$S/scripts/collect.sh" && ok "UNBUFFERED 纪律" || bad "缺 PYTHONUNBUFFERED"
grep -q 'timeout' "$S/scripts/collect.sh" && ok "timeout 兜底" || bad "缺 timeout"
grep -qE '\[\[ "\$DURATION" =~ \^' "$S/scripts/collect.sh" && ok "-d 数值校验" || bad "缺 -d 校验"
grep -q 'manifest.json 缺失' "$S/scripts/collect.sh" && ok "manifest fail-closed" || bad "manifest 无 fail-closed"
for e in evals.json eval_queries.json; do
    python3 -c "import json;json.load(open('$S/evals/$e'))" 2>/dev/null && ok "$e 有效" || bad "$e 无效"
done
bash "$S/scripts/collect.sh" -d 8s >/dev/null 2>&1; [ $? -eq 3 ] && ok "拒绝 -d 8s" || bad "未拒绝 -d 8s"


if [ "$(id -u)" -eq 0 ] && [ -x /usr/share/bcc/tools/runqlat ]; then
    W=$(mktemp -d /tmp/ebpf-runqlat-test.XXXXXX); trap 'rm -rf "$W"' EXIT
    if bash "$S/scripts/collect.sh" -d 5 -o "$W/out" >"$W/log" 2>&1 \
       && [ -s "$W/out/manifest.json" ]; then
    ok "冒烟（manifest 产出）"
else
    bad "冒烟失败"; tail -3 "$W/log" >&2
fi
    # -p 过滤冒烟（bcc runqlat：-p PID；评审曾误映射无参开关 -P 致 argparse 退出）
    if bash "$S/scripts/collect.sh" -p 1 -d 5 -o "$W/out2" >"$W/log2" 2>&1 \
       && [ -s "$W/out2/manifest.json" ]; then
    ok "冒烟 -p PID 过滤（小写 -p 映射正确）"
else
    bad "冒烟 -p 失败"; tail -3 "$W/log2" >&2
fi
else
    skip "冒烟：需要 root + bcc-tools"
fi

echo "== 结果: PASS=$PASS FAIL=$FAIL SKIP=$SKIP =="
[ "$FAIL" -eq 0 ] && exit 0
exit 1
