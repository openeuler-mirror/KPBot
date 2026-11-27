#!/usr/bin/env bash
# kvc-engine-log-collect 脚本自检：本地（Git Bash）或目标机（Linux）上均可跑
# 用法: bash selftest.sh <脚本目录> <临时基目录>
# 通过 = 各脚本语法/退出码/输出格式/manifest 生成全部符合预期；FAIL>0 时退出码非 0
set -u
SCRIPTS=${1:?usage: selftest.sh <scripts_dir> <base_dir>}
BASE=${2:?base_dir missing}
# Windows 盘符路径（C:/x）会被 GNU tar 误判为远程主机，统一转 MSYS 路径；Linux 无 cygpath 自动跳过
if command -v cygpath >/dev/null 2>&1; then
  SCRIPTS=$(cygpath -u "$SCRIPTS" 2>/dev/null || echo "$SCRIPTS")
  BASE=$(cygpath -u "$BASE" 2>/dev/null || echo "$BASE")
fi
PASS=0
FAIL=0
ok()  { echo "[PASS] $1"; PASS=$((PASS+1)); }
bad() { echo "[FAIL] $1"; FAIL=$((FAIL+1)); }

for c in md5sum stat tar paste awk sed find du grep timeout seq; do
  command -v "$c" >/dev/null 2>&1 || { echo "MISSING tool: $c"; exit 2; }
done
PY=""
if command -v python >/dev/null 2>&1 && python -c "pass" >/dev/null 2>&1; then PY=python
elif command -v python3 >/dev/null 2>&1 && python3 -c "pass" >/dev/null 2>&1; then PY=python3
fi

# ---------- TEST 1: P 侧正常打包（时间窗覆盖） ----------
STAGE="$BASE/kvc_stage"
rm -rf "$STAGE"; mkdir -p "$STAGE"
{ for i in $(seq 1 50); do echo "INFO scheduler step=$i noise"; done
  echo "[TTFT_KVXFER] put seg=1 t=0.1ms"
  echo "[TTFT_KVXFER] put seg=2 t=0.2ms"
  echo "[TTFT_DEBUG] m_store_get nkeys=3 t=0.05ms"
  echo "[TTFT][BREAKDOWN] total=123ms"
  echo "INFO Delaying free of blocks"
  for i in $(seq 1 50); do echo "INFO more noise $i"; done
} > "$STAGE/prefill.log"
printf '%s\n' "pool watermark high" "LRU evict batch=100" "SSD storage put 655.86GiB" > "$STAGE/mooncake_master.log"
echo "# poll_offload start 2026-11-27 14:00:00 dir=/data/offload interval=10s" > "$STAGE/offload_watch.log"
echo "2026-11-27 14:00:10 files=100 bytes=1000000" >> "$STAGE/offload_watch.log"
echo "2026-11-27 14:29:50 files=105 bytes=1050000" >> "$STAGE/offload_watch.log"
echo "# poll_diskstats start 2026-11-27 14:00:05 dev=sda interval=1s" > "$STAGE/diskstats_sda.log"
echo "2026-11-27 14:00:06 8 0 sda 123 0 456 0 789 0 911 0" >> "$STAGE/diskstats_sda.log"
echo "2026-11-27 14:29:59 8 0 sda 223 0 456 0 889 0 911 0" >> "$STAGE/diskstats_sda.log"
echo "2026-11-27 14:05:00 2026-11-27 14:25:00" > "$STAGE/test_window"

bash "$SCRIPTS/collect_pack.sh" s1 p102 P "$STAGE" r1 >/dev/null 2>"$BASE/t1.err"
RC=$?
if [ $RC -eq 0 ] && [ -f "$BASE/kvc_s1_p102.tar.gz" ]; then ok "T1 P 侧打包 rc=0"; else bad "T1 rc=$RC"; sed 's/^/    /' "$BASE/t1.err"; fi

if [ -n "$PY" ]; then
  if "$PY" -m json.tool "$STAGE/manifest_r1.json" >/dev/null 2>&1; then ok "T1 manifest JSON 合法"; else bad "T1 manifest JSON 非法"; fi
else
  grep -q '"files"' "$STAGE/manifest_r1.json" && ok "T1 manifest 存在" || bad "T1 manifest 缺失"
fi

F="$STAGE/log/r1/prefill/prefill.filtered.log"
grep -q 'TTFT_KVXFER' "$F" && grep -q 'm_store_get' "$F" && grep -q 'BREAKDOWN' "$F" && grep -q 'Delaying free' "$F" \
  && ok "T1 过滤含四类打点（含 Delaying free）" || bad "T1 过滤丢打点"
[ "$(grep -c 'noise' "$F")" = "0" ] && ok "T1 noise 已滤除" || bad "T1 noise 泄漏"
grep -q '"prefill_orig"' "$STAGE/manifest_r1.json" && ok "T1 原始件哈希入 manifest" || bad "T1 缺 prefill_orig"
grep -q '"offload_watch_interval_s": 10' "$STAGE/manifest_r1.json" && ok "T1 轮询间隔自动提取" || bad "T1 轮询间隔提取失败"
if [ -n "$PY" ]; then
  if "$PY" - "$STAGE/manifest_r1.json" <<'PYEOF'
import json, sys
m = json.load(open(sys.argv[1], encoding='utf-8'))
assert m["coverage"]["window"] == ["2026-11-27 14:05:00", "2026-11-27 14:25:00"], "window split wrong"
assert m["coverage"]["warnings"] == [], "covered window should have no warnings"
PYEOF
  then ok "T1 时间窗解析正确且无告警"; else bad "T1 时间窗解析/告警误报"; fi
fi
tar -tzf "$BASE/kvc_s1_p102.tar.gz" | grep -q '^manifest_r1.json' \
  && ok "T1 manifest 位于归档根（与 log/ 平级）" || bad "T1 manifest 不在归档根"

# ---------- TEST 2: r2 轮次累积 + 覆盖告警（不挡打包） ----------
echo "2026-11-27 15:00:00 2026-11-27 15:30:00" > "$STAGE/test_window"   # 轮询日志(14:00-14:29) 不含该窗
bash "$SCRIPTS/collect_pack.sh" s1 p102 P "$STAGE" r2 >"$BASE/t2.out" 2>"$BASE/t2.err"
RC=$?
[ $RC -eq 0 ] && ok "T2 覆盖告警不挡打包 rc=0" || { bad "T2 rc=$RC"; sed 's/^/    /' "$BASE/t2.err"; }
grep -q 'WARN' "$BASE/t2.err" && ok "T2 stderr 有 WARN" || bad "T2 无 WARN"
TL=$(tar -tzf "$BASE/kvc_s1_p102.tar.gz")
echo "$TL" | grep -q 'manifest_r1.json' && echo "$TL" | grep -q 'manifest_r2.json' \
  && ok "T2 多轮 manifest 并存同一包" || bad "T2 manifest 缺失"
if [ -n "$PY" ]; then
  if "$PY" - "$STAGE/manifest_r2.json" <<'PYEOF'
import json, sys
m = json.load(open(sys.argv[1], encoding='utf-8'))
assert m["coverage"]["warnings"], "coverage warnings empty"
PYEOF
  then ok "T2 manifest warnings 非空"; else bad "T2 warnings 空"; fi
fi

# ---------- TEST 3: 缺类硬失败（rc=3，不产新包） ----------
rm "$STAGE/mooncake_master.log"
bash "$SCRIPTS/collect_pack.sh" s1 p102 P "$STAGE" r3 >/dev/null 2>"$BASE/t3.err"
RC=$?
[ $RC -eq 3 ] && ok "T3 缺类 rc=3" || bad "T3 rc=$RC（期望 3）"
grep -q 'missing/empty' "$BASE/t3.err" && ok "T3 报错含 missing/empty" || bad "T3 错误信息不对"

# ---------- TEST 4: wait_settle 静默判定（静态日志） ----------
bash "$SCRIPTS/wait_settle.sh" "$STAGE/prefill.log" 2 1 'TTFT_KVXFER' 10 >/dev/null 2>&1
[ $? -eq 0 ] && ok "T4 静默判定 rc=0" || bad "T4 rc!=0"

# ---------- TEST 5: wait_settle 持续驱逐超时（rc=3） ----------
GROW="$BASE/grow.log"; : > "$GROW"
( while true; do echo "LRU evict batch=$RANDOM" >> "$GROW"; sleep 1; done ) &
GPID=$!
bash "$SCRIPTS/wait_settle.sh" "$GROW" 3 1 'evict' 4 >/dev/null 2>&1
RC=$?
kill "$GPID" 2>/dev/null
[ $RC -eq 3 ] && ok "T5 持续驱逐超时 rc=3" || bad "T5 rc=$RC（期望 3）"

# ---------- TEST 6: poll_offload 实采 ----------
rm -rf "$BASE/offload_dir"; mkdir -p "$BASE/offload_dir"; echo x > "$BASE/offload_dir/f1"
timeout 3 bash "$SCRIPTS/poll_offload.sh" "$BASE/offload_dir" 1 "$BASE/ow_test.log" >/dev/null 2>&1
L=$(grep -c 'files=' "$BASE/ow_test.log" || true)
[ "${L:-0}" -ge 2 ] && ok "T6 offload 轮询 >=2 采样" || bad "T6 采样数=${L:-0}"

# ---------- TEST 7: poll_diskstats（有 /proc/diskstats 则实采，否则验参数守卫） ----------
if [ -r /proc/diskstats ]; then
  DEV=$(awk '$3 ~ /^(sd|nvme|vd)[a-z0-9]*$/ {print $3; exit}' /proc/diskstats)
  if [ -n "$DEV" ]; then
    timeout 3 bash "$SCRIPTS/poll_diskstats.sh" "$DEV" 1 "$BASE/ds_test.log" >/dev/null 2>&1
    L=$(grep -c "$DEV" "$BASE/ds_test.log" || true)
    [ "${L:-0}" -ge 2 ] && ok "T7 diskstats 实采 >=2 行 ($DEV)" || bad "T7 采样数=${L:-0}"
  else
    echo "[SKIP] T7 无 sd/nvme/vd 设备"
  fi
else
  bash "$SCRIPTS/poll_diskstats.sh" sda 1 "$BASE/ds_test.log" >/dev/null 2>&1
  [ $? -eq 2 ] && ok "T7 设备守卫 rc=2" || bad "T7 rc!=2"
fi

# ---------- TEST 8: D 侧打包 ----------
STAGE_D="$BASE/kvc_stage_d"
rm -rf "$STAGE_D"; mkdir -p "$STAGE_D"
printf '%s\n' "[TTFT_KVXFER] get seg=1" "NPU load 1.2GB" "ttft=45ms" > "$STAGE_D/decode.log"
cp "$BASE/kvc_stage/offload_watch.log" "$STAGE_D/"
cp "$BASE/kvc_stage/diskstats_sda.log" "$STAGE_D/"
bash "$SCRIPTS/collect_pack.sh" s1 d102 D "$STAGE_D" r1 >/dev/null 2>"$BASE/t8.err"
RC=$?
[ $RC -eq 0 ] && ok "T8 D 侧打包 rc=0" || { bad "T8 rc=$RC"; sed 's/^/    /' "$BASE/t8.err"; }
tar -tzf "$BASE/kvc_s1_d102.tar.gz" | grep -q 'log/r1/decode/decode.log' \
  && ok "T8 包内含 decode" || bad "T8 缺 decode"

# ---------- TEST 9: wait_settle 日志中途消失 fail-closed（rc=2，不得静默 SETTLED） ----------
# 修复前：grep 读不到文件（轮转/删除）被 ${CUR:-0} 当作"0 条匹配"，0==LAST 持续累计
# 静默秒后输出 SETTLED rc=0——最该报警的场景反而提前放行（P3 检视意见）
VAN="$BASE/vanish.log"; echo "LRU evict batch=1" > "$VAN"
bash "$SCRIPTS/wait_settle.sh" "$VAN" 3 1 'evict' 10 >"$BASE/t9.out" 2>"$BASE/t9.err" &
WSPID=$!
sleep 1.5
rm -f "$VAN"
wait "$WSPID"; RC=$?
[ $RC -eq 2 ] && ok "T9 日志中途消失 fail-closed rc=2" || bad "T9 rc=$RC（期望 2，不得 SETTLED）"
grep -q 'vanished' "$BASE/t9.err" && ok "T9 stderr 报 log vanished" || bad "T9 缺 vanished 报警"

echo
echo "==== selftest 结果: PASS=$PASS FAIL=$FAIL ===="
[ $FAIL -eq 0 ]
