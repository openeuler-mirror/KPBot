#!/usr/bin/env bash
# kptools-kvc-roce-counter-poll 脚本自检：本地（Git Bash）或目标机（Linux）上均可跑
# 用法: bash selftest.sh [基目录]（缺省 mktemp 生成）
# 覆盖: mock hccn_tool 驱动 stat 轮询 / 窗口标记 / check 校验 / fast 并行 / 守卫退出码 / -1 哨兵
#       （mock 故意不提供 tx_err 字段 → 验证 -1 哨兵路径）
# 通过 = PASS 全绿；FAIL>0 时退出码非 0
set -u
SCRIPTS=$(cd "$(dirname "$0")" && pwd)
BASE=${1:-$(mktemp -d "${TMPDIR:-/tmp}/kvc_roce_selftest.XXXXXX")}
PASS=0
FAIL=0
ok()  { echo "[PASS] $1"; PASS=$((PASS+1)); }
bad() { echo "[FAIL] $1"; FAIL=$((FAIL+1)); }

for c in awk date grep sed seq sleep timeout mktemp; do
  command -v "$c" >/dev/null 2>&1 || { echo "MISSING tool: $c"; exit 2; }
done
echo "selftest base: $BASE"

# ---------- mock hccn_tool：按调用次数递增的合成计数器 ----------
MOCK="$BASE/mockbin"
MOCKSTATE="$BASE/mockstate"
mkdir -p "$MOCK" "$MOCKSTATE"
cat > "$MOCK/hccn_tool" <<'EOF'
#!/usr/bin/env bash
chip=0
while [ $# -gt 0 ]; do
  case "$1" in -i) chip=$2; shift 2 ;; *) shift ;; esac
done
ST="$MOCKSTATE/chip$chip.n"
n=$(cat "$ST" 2>/dev/null); n=$((n+1)); echo "$n" > "$ST"
oct=$((1000000 + chip * 1000 + n * 4096))
printf '%s\n' \
  "rc : 0" \
  "net_card_up : 1" \
  "roce_tx_oct_num : $oct" \
  "roce_rx_oct_num : $((oct + 111))" \
  "roce_tx_pkt_num : $((100 + chip + n))" \
  "roce_rx_pkt_num : $((107 + chip + n))" \
  "roce_tx_pfc_pkt_num : 0" \
  "roce_rx_pfc_pkt_num : 0" \
  "roce_rx_err_pkt_num : 0"
EOF
chmod +x "$MOCK/hccn_tool"
export MOCKSTATE

# ---------- T1: stat 轮询 + 窗口标记 + check ----------
O1="$BASE/roce_t1"
PATH="$MOCK:$PATH" bash "$SCRIPTS/poll_roce_stat.sh" 0,1 0.3 "$O1" hccn_tool >/dev/null 2>"$BASE/t1.err" &
T1PID=$!
sleep 1.0
bash "$SCRIPTS/mark_window.sh" "$O1" t1 start >/dev/null
# 窗口给足时长：Windows/MSYS 下进程 spawn 慢（每次采样数百 ms），短窗会撞上"窗口内 0 行"
sleep 3.0
bash "$SCRIPTS/mark_window.sh" "$O1" t1 end >/dev/null
sleep 0.8
kill "$(cat "$O1/poll.pids")" 2>/dev/null
kill "$T1PID" 2>/dev/null
wait "$T1PID" 2>/dev/null

for c in 0 1; do
  f="$O1/chip$c.csv"
  if [ -f "$f" ]; then ok "T1 chip$c.csv 存在"; else bad "T1 chip$c.csv 缺失"; fi
  sed -n '2p' "$f" | grep -q '^epoch_s,tx_oct,rx_oct,tx_pkt,rx_pkt,tx_pfc,rx_pfc,tx_err,rx_err$' \
    && ok "T1 chip$c 列头正确" || bad "T1 chip$c 列头错误"
  rows=$(grep -c '^[0-9]' "$f" || true)
  [ "${rows:-0}" -ge 2 ] && ok "T1 chip$c 采样>=2 (rows=$rows)" || bad "T1 chip$c rows=${rows:-0}"
  awk -F, '/^[0-9]/{if(NF!=9)b=1}END{exit b?1:0}' "$f" && ok "T1 chip$c 数据行 9 列" || bad "T1 chip$c 列数!=9"
  awk -F, '/^[0-9]/{if(g&&$1+0<=l+0)b=1;l=$1;g=1}END{exit b?1:0}' "$f" && ok "T1 chip$c epoch 单调" || bad "T1 chip$c epoch 非单调"
  awk -F, '/^[0-9]/{if(g&&$2+0<=p+0)b=1;p=$2;g=1}END{exit b?1:0}' "$f" && ok "T1 chip$c tx_oct 递增" || bad "T1 chip$c tx_oct 不递增"
  awk -F, '/^[0-9]/{if($8!="-1")b=1}END{exit b?1:0}' "$f" && ok "T1 chip$c tx_err=-1 哨兵（mock 未提供该字段）" || bad "T1 chip$c tx_err 应为 -1"
  awk -F, '/^[0-9]/{if($9+0!=0)b=1}END{exit b?1:0}' "$f" && ok "T1 chip$c rx_err=0" || bad "T1 chip$c rx_err!=0"
  grep -q '^# WINDOW,t1,start,' "$f" && grep -q '^# WINDOW,t1,end,' "$f" \
    && ok "T1 chip$c start/end marker 齐全" || bad "T1 chip$c marker 缺失"
  [ -f "$O1/chip$c.stat.sample" ] && ok "T1 chip$c stat.sample 存在" || bad "T1 chip$c stat.sample 缺失"
done
bash "$SCRIPTS/check_roce.sh" "$O1" >"$BASE/t1.check" 2>&1
if [ $? -eq 0 ]; then ok "T1 check_roce rc=0"; else bad "T1 check_roce rc!=0"; sed 's/^/    /' "$BASE/t1.check"; fi

# ---------- T2: fast 并行（0-1 范围展开 + 每 chip 独立进程） ----------
O2="$BASE/roce_t2"
PATH="$MOCK:$PATH" bash "$SCRIPTS/fast_stat_poll.sh" 0-1 0.2 "$O2" hccn_tool >/dev/null 2>"$BASE/t2.err" &
T2PID=$!
sleep 3.0
kill $(cat "$O2/fast_stat.pids") 2>/dev/null
kill "$T2PID" 2>/dev/null
sleep 0.4
np=$(wc -l < "$O2/fast_stat.pids" 2>/dev/null || echo 0)
[ "${np:-0}" -eq 2 ] && ok "T2 fast 每 chip 独立进程 (pids=$np)" || bad "T2 pids=${np:-0}（期望 2）"
for c in 0 1; do
  f="$O2/chip$c.csv"
  if [ ! -f "$f" ]; then bad "T2 chip$c.csv 缺失"; continue; fi
  grep -q '^# poll_roce_stat mode=fast_stat ' "$f" && ok "T2 chip$c header mode=fast_stat" || bad "T2 chip$c mode 标记错误"
  rows=$(grep -c '^[0-9]' "$f" || true)
  [ "${rows:-0}" -ge 2 ] && ok "T2 chip$c rows=$rows" || bad "T2 chip$c rows=${rows:-0}"
  awk -F, '/^[0-9]/{if(NF!=9)b=1}END{exit b?1:0}' "$f" && ok "T2 chip$c 数据行 9 列" || bad "T2 chip$c 列数!=9"
  awk -F, '/^[0-9]/{if(g&&$1+0<=l+0)b=1;l=$1;g=1}END{exit b?1:0}' "$f" && ok "T2 chip$c epoch 单调" || bad "T2 chip$c epoch 非单调"
done

# ---------- T3: 守卫退出码 ----------
bash "$SCRIPTS/poll_roce_stat.sh" 0 1 "$BASE/t3o" /no/such/hccn_tool >/dev/null 2>&1
[ $? -eq 2 ] && ok "T3 hccn_tool 缺失 rc=2" || bad "T3 hccn_tool 缺失 rc!=2"
bash "$SCRIPTS/mark_window.sh" "$BASE/emptydir" lab start >/dev/null 2>&1
[ $? -eq 2 ] && ok "T3 mark 空目录 rc=2" || bad "T3 mark 空目录 rc!=2"
bash "$SCRIPTS/mark_window.sh" "$O1" "bad,label" start >/dev/null 2>&1
[ $? -eq 3 ] && ok "T3 label 含逗号 rc=3" || bad "T3 label 含逗号 rc!=3"
bash "$SCRIPTS/mark_window.sh" "$O1" t1 middle >/dev/null 2>&1
[ $? -eq 3 ] && ok "T3 phase 非法 rc=3" || bad "T3 phase 非法 rc!=3"
bash "$SCRIPTS/poll_roce_stat.sh" x 1 "$BASE/t3o" >/dev/null 2>&1
[ $? -eq 3 ] && ok "T3 chips 非法 rc=3" || bad "T3 chips 非法 rc!=3"
bash "$SCRIPTS/poll_roce_stat.sh" 0 abc "$BASE/t3o" >/dev/null 2>&1
[ $? -eq 3 ] && ok "T3 interval 非数值 rc=3（防 awk 恒真热循环）" || bad "T3 interval 非数值 rc!=3"
bash "$SCRIPTS/poll_roce_stat.sh" 0 0 "$BASE/t3o" >/dev/null 2>&1
[ $? -eq 3 ] && ok "T3 interval=0 rc=3" || bad "T3 interval=0 rc!=3"
bash "$SCRIPTS/poll_roce_stat.sh" 15-0 1 "$BASE/t3o" >/dev/null 2>&1
[ $? -eq 3 ] && ok "T3 反向区间 15-0 rc=3（防 seq 静默空转）" || bad "T3 反向区间 rc!=3"
bash "$SCRIPTS/fast_stat_poll.sh" 15-0 1 "$BASE/t3o" /no/such/hccn_tool >/dev/null 2>&1
[ $? -eq 3 ] && ok "T3 fast 反向区间 rc=3" || bad "T3 fast 反向区间 rc!=3"
# 复用已有 CSV 的目录拒绝写入（防跨轮次混存）
bash "$SCRIPTS/poll_roce_stat.sh" 0 1 "$O1" hccn_tool >/dev/null 2>&1
[ $? -eq 2 ] && ok "T3 复用已有 CSV 目录 rc=2" || bad "T3 复用已有 CSV 目录 rc!=2"

# ---------- T4: check_roce 抓错（err≠0 与缺 marker 均 FAIL） ----------
O4="$BASE/roce_t4"
mkdir -p "$O4"
{ echo "# poll_roce_stat mode=stat start=2026-11-28 10:00:00 interval=1s chips=0 script=poll_roce_stat.sh ver=1"
  echo "epoch_s,tx_oct,rx_oct,tx_pkt,rx_pkt,tx_pfc,rx_pfc,tx_err,rx_err"
  echo "# WINDOW,t4,start,100.000"
  echo "101.000,2000,2100,20,21,0,0,0,3"
  echo "# WINDOW,t4,end,102.000"
} > "$O4/chip0.csv"
bash "$SCRIPTS/check_roce.sh" "$O4" >"$BASE/t4.check" 2>&1
[ $? -eq 1 ] && ok "T4 err≠0 判 FAIL rc=1" || { bad "T4 err≠0 期望 rc=1"; sed 's/^/    /' "$BASE/t4.check"; }
{ echo "# poll_roce_stat mode=stat start=x interval=1s chips=0 script=poll_roce_stat.sh ver=1"
  echo "epoch_s,tx_oct,rx_oct,tx_pkt,rx_pkt,tx_pfc,rx_pfc,tx_err,rx_err"
  echo "1.0,1,1,1,1,0,0,0,0"
} > "$O4/chip1.csv"
bash "$SCRIPTS/check_roce.sh" "$O4" >"$BASE/t4b.check" 2>&1
grep -q '缺 start 窗口标记' "$BASE/t4b.check" && ok "T4 缺 marker 判 FAIL" || bad "T4 缺 marker 未报"

# ---------- T4c: 整窗全 -1 判 FAIL（假绿反例：字段完全未匹配不得当有效数据） ----------
O4C="$BASE/roce_t4c"
mkdir -p "$O4C"
{ echo "# poll_roce_stat mode=stat start=2026-11-28 10:00:00 interval=1s chips=0 script=poll_roce_stat.sh ver=1"
  echo "epoch_s,tx_oct,rx_oct,tx_pkt,rx_pkt,tx_pfc,rx_pfc,tx_err,rx_err"
  echo "# WINDOW,t4c,start,100.000"
  echo "101.000,-1,-1,-1,-1,-1,-1,-1,-1"
  echo "102.000,-1,-1,-1,-1,-1,-1,-1,-1"
  echo "# WINDOW,t4c,end,103.000"
} > "$O4C/chip0.csv"
bash "$SCRIPTS/check_roce.sh" "$O4C" >"$BASE/t4c.check" 2>&1
rc4c=$?
[ "$rc4c" -eq 1 ] && ok "T4c 整窗全 -1 判 FAIL rc=1" || { bad "T4c 期望 rc=1（实际 $rc4c）"; sed 's/^/    /' "$BASE/t4c.check"; }
grep -q '全为 -1' "$BASE/t4c.check" && ok "T4c FAIL 文案点名全 -1" || bad "T4c FAIL 文案未点名全 -1"

echo
echo "==== selftest 结果: PASS=$PASS FAIL=$FAIL base=$BASE ===="
[ $FAIL -eq 0 ]
