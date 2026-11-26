#!/usr/bin/env bash
# run_dirty_page_perf.sh - 脏页快照基准执行器：逐档位逐轮驱动 bench_snapshot_dirty.py
#
# 输入（环境变量）:
#   WORKDIR      必填，结果目录（将创建 dirty-page-latency/ 与 evidence/）
#   TEMPLATE_ID  必填，沙箱模板 ID
#   API_URL      默认 http://127.0.0.1:3000
#   API_KEY      必填，CubeSandbox API 密钥（只经环境变量传递给 bench，
#                不进入进程 argv，也不写入任何结果文件）
#   BENCH_SCRIPT 必填，bench_snapshot_dirty.py 路径
#   PYTHON_BIN   默认 python3（需已安装 cubesandbox SDK）
#   CASE_MATRIX  默认三档脏页用例，每行: name dirty_mb rounds
#   ALLOW_GLOBAL_CLEANUP  默认 0。=1 时额外删除 API 密钥可见的全部遗留沙箱
#                （仅独占基准机时使用）
#
# 说明:
#   bench_snapshot_dirty.py 单次调用只测一个脏页档位（-d MB），内部自建沙箱、
#   注入 /dev/shm 脏页、打快照、暖机恢复 + 计时恢复，并在结束时自清理
#   （沙箱 kill + 快照删除）。为拿到逐轮数据，本脚本对每个档位的每个测量轮
#   单独调用一次 "-d MB -n 1 --no-header"，从 stdout 取最后一条可解析的数据行
#   （write_MB dirty_MB_avg snap_avg snap_min snap_p95 snap_max create_avg
#    create_min create_p95 create_max），-n 1 时 snap_avg/create_avg 即该轮
#   的单轮 wall；dirty_MB_avg 为 vmm.log 实测脏页字节换算的 MiB（日志缺失时
#   为 -1，视为无效样本并告警）。bench 非零退出或找不到可解析数据行即判定该轮
#   失败：不计入成功轮、不写 raw、计入 errors 并使 bench_exit 非零。
#   本脚本额外做基线差集清理兜底：删除本次基准新建且未被 bench 自清理的沙箱；
#   既有遗留沙箱默认仅告警不删除，除非 ALLOW_GLOBAL_CLEANUP=1。
#   每组用例向 run.log 写 SNAPSHOT_DIRTY_BEGIN/END 时间窗口标记与每轮
#   SNAPSHOT_DIRTY_ROUND 标记，供 analyze_dirty_page_profile.mjs 按窗口把组件
#   日志关联到对应档位、并把 vmm 快照周期与轮次按顺序对齐。

set -uo pipefail

WORKDIR=${WORKDIR:?set WORKDIR to the dirty-page result directory}
TEMPLATE_ID=${TEMPLATE_ID:?set TEMPLATE_ID to the benchmark template ID}
API_URL=${API_URL:-http://127.0.0.1:3000}
API_KEY=${API_KEY:?set API_KEY to the CubeSandbox API key}
BENCH_SCRIPT=${BENCH_SCRIPT:?set BENCH_SCRIPT to bench_snapshot_dirty.py path}
PYTHON_BIN=${PYTHON_BIN:-python3}
CASE_MATRIX=${CASE_MATRIX:-$'profile-dp-d10-n3 10 3\nprofile-dp-d100-n3 100 3\nprofile-dp-d1024-n3 1024 3'}
ALLOW_GLOBAL_CLEANUP=${ALLOW_GLOBAL_CLEANUP:-0}

LATENCY_DIR="$WORKDIR/dirty-page-latency"
EVIDENCE_DIR="$WORKDIR/evidence"
mkdir -p "$LATENCY_DIR" "$EVIDENCE_DIR"

# API 密钥经 0600 临时配置文件传给 curl，避免出现在进程 argv
# （同机用户可经 ps / /proc/<pid>/cmdline 读取 argv）
curl_cfg=$(mktemp)
chmod 600 "$curl_cfg"
trap 'rm -f "$curl_cfg"' EXIT
printf 'header = "Authorization: Bearer %s"\n' "$API_KEY" >"$curl_cfg"

log() {
  printf '%s %s\n' "$(date -Is)" "$*" | tee -a "$WORKDIR/run.log"
}

list_sandbox_ids() {
  curl -fsS --max-time 15 -K "$curl_cfg" "$API_URL/sandboxes" 2>/dev/null |
    jq -r '.[]? | .sandboxID // .sandbox_id // .id' 2>/dev/null || true
}

delete_sandbox_ids() { # stdin: 每行一个沙箱 ID
  xargs -r -P 20 -I{} curl -fsS --max-time 60 -o /dev/null \
    -X DELETE -K "$curl_cfg" "$API_URL/sandboxes/{}" 2>/dev/null || true
}

snapshot_baseline_sandboxes() {
  local ids
  ids=$(list_sandbox_ids | sort -u | grep -v '^$' || true)
  printf '%s' "$ids"
}

cleanup_created_sandboxes() { # $1 = case 开始时的基线 ID 列表（可空）
  local baseline=$1 current created round
  for round in $(seq 1 10); do
    current=$(list_sandbox_ids | sort -u | grep -v '^$' || true)
    [[ -n "$current" ]] || return 0
    if [[ -n "$baseline" ]]; then
      created=$(comm -13 <(printf '%s\n' "$baseline" | sort -u) <(printf '%s\n' "$current"))
    else
      created=$current
    fi
    [[ -n "$created" ]] || return 0
    printf '%s\n' "$created" | delete_sandbox_ids
    sleep 2
  done
  current=$(list_sandbox_ids | sort -u | grep -v '^$' || true)
  if [[ -n "$current" ]]; then
    log "  WARNING: sandbox(es) created by this benchmark were not fully deleted:"
    printf '%s\n' "$current" | tee -a "$EVIDENCE_DIR/undeleted-sandboxes.txt" >&2
  fi
}

stats() {
  # stdin: 每行一个数值; 输出 JSON 字符串 {min,avg,p50,p95,max}
  local values
  values=$(grep -E '^-?[0-9]+(\.[0-9]+)?$' || true)
  [ -n "$values" ] || { printf '{"min":null,"avg":null,"p50":null,"p95":null,"max":null}\n'; return; }
  local sorted
  sorted=$(printf '%s\n' "$values" | sort -n)
  local n avg min max
  n=$(printf '%s\n' "$sorted" | wc -l)
  avg=$(printf '%s\n' "$sorted" | awk '{s+=$1} END{printf "%.3f", s/NR}')
  min=$(printf '%s\n' "$sorted" | head -1)
  max=$(printf '%s\n' "$sorted" | tail -1)
  local p50 p95
  p50=$(printf '%s\n' "$sorted" | awk -v n="$n" 'NR==int(n*0.50+0.999999){print; exit}')
  p95=$(printf '%s\n' "$sorted" | awk -v n="$n" 'NR==int(n*0.95+0.999999){print; exit}')
  printf '{"min":%s,"avg":%s,"p50":%s,"p95":%s,"max":%s}\n' \
    "$min" "$avg" "${p50:-$min}" "${p95:-$max}" "$max"
}

run_one_round() {
  # $1=dirty_mb; 成功时输出 "dirty_mb snap_ms create_ms"，失败返回非 0
  local dirty=$1 out row dirty_mb snap create
  if ! out=$(CUBE_API_URL="$API_URL" CUBE_API_KEY="$API_KEY" CUBE_TEMPLATE_ID="$TEMPLATE_ID" \
    "${PYTHON_BIN}" "$BENCH_SCRIPT" -d "$dirty" -n 1 --no-header 2>/dev/null); then
    return 1
  fi
  # 10 列: write_MB dirty_MB_avg snap_avg snap_min snap_p95 snap_max
  #        create_avg create_min create_p95 create_max；-n 1 时 *_avg 即单轮值。
  # 取最后一条 $2/$3/$7 均为纯数值的数据行（跳过告警/进度行）。
  row=$(printf '%s' "$out" | awk \
    'NF>=10 && $2 ~ /^[0-9]+([.][0-9]+)?$/ && $3 ~ /^[0-9]+([.][0-9]+)?$/ && $7 ~ /^[0-9]+([.][0-9]+)?$/ {line=$0} END {if (line != "") print line}')
  dirty_mb=$(printf '%s' "$row" | awk '{print $2}')
  snap=$(printf '%s' "$row" | awk '{print $3}')
  create=$(printf '%s' "$row" | awk '{print $7}')
  [[ "$snap" =~ ^[0-9]+(\.[0-9]+)?$ ]] || return 1
  [[ "$create" =~ ^[0-9]+(\.[0-9]+)?$ ]] || return 1
  # dirty_MB_avg 为 -1 表示 vmm.log 不可用或无匹配行（实测字节缺失）
  if [[ "$dirty_mb" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
    printf '%s %s %s\n' "$dirty_mb" "$snap" "$create"
  else
    printf '%s %s %s\n' -1 "$snap" "$create"
  fi
}

is_valid_case_name() {
  # 用例名参与构造输出路径，必须是单个文件名安全 token（不含 / 等目录分量）
  [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]
}

FAILED=0
mapfile -t cases < <(printf '%s\n' "$CASE_MATRIX" | sed '/^[[:space:]]*$/d')
for case_line in "${cases[@]}"; do
  read -r name dirty rounds <<<"$case_line"
  dirty=${dirty:-10}; rounds=${rounds:-3}
  if ! is_valid_case_name "$name"; then
    log "invalid case name '$name' (must be a single filename-safe token), skipping"
    FAILED=$((FAILED + 1))
    continue
  fi
  log "SNAPSHOT_DIRTY_BEGIN name=${name} dirty_mb=${dirty} rounds=${rounds}"

  baseline_sandboxes=$(snapshot_baseline_sandboxes)
  if [[ -n "$baseline_sandboxes" ]]; then
    leftover_count=$(printf '%s\n' "$baseline_sandboxes" | wc -l)
    printf '%s\n' "$baseline_sandboxes" >"$EVIDENCE_DIR/pre-existing-sandboxes-${name}.txt"
    if [[ "$ALLOW_GLOBAL_CLEANUP" == "1" ]]; then
      log "  ALLOW_GLOBAL_CLEANUP=1: deleting ${leftover_count} pre-existing sandbox(es) visible to this API key"
      printf '%s\n' "$baseline_sandboxes" | delete_sandbox_ids
    else
      log "  WARNING: ${leftover_count} pre-existing sandbox(es) visible to this API key are left untouched (set ALLOW_GLOBAL_CLEANUP=1 to remove them)"
    fi
  fi

  raw_file="$LATENCY_DIR/$name.json"
  summary_file="$LATENCY_DIR/$name.summary.json"
  rm -f "$raw_file" "$summary_file"
  raw_json='{"case":"'"$name"'","dirty_mb":'"$dirty"',"rounds":'"$rounds"',"raw":[]}'

  snap_values=""; create_values=""; dirty_values=""; seq=0
  for i in $(seq 1 "$rounds"); do
    if ! out=$(run_one_round "$dirty"); then
      log "  round $i failed for $name (bench exited non-zero or produced no parseable data row)"
      sleep 1
      continue
    fi
    read -r dirty_mb snap create <<<"$out"
    if ! [[ "$snap" =~ ^[0-9]+(\.[0-9]+)?$ && "$create" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
      log "  round $i failed for $name (non-numeric snap/create values)"
      sleep 1
      continue
    fi
    seq=$((seq + 1))
    log "SNAPSHOT_DIRTY_ROUND name=${name} seq=${seq} dirty_mb_measured=${dirty_mb} snap_ms=${snap} create_ms=${create}"
    printf -v snap_values '%s\n%s' "$snap_values" "$snap"
    printf -v create_values '%s\n%s' "$create_values" "$create"
    if [[ "$dirty_mb" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
      printf -v dirty_values '%s\n%s' "$dirty_values" "$dirty_mb"
    else
      log "  round $i: vmm.log dirty-bytes evidence missing for $name (dirty_MB_avg=-1)"
    fi
    new_raw=$(printf '%s' "$raw_json" | \
      jq --argjson seq "$seq" --argjson write "$dirty" --argjson dmb "$dirty_mb" \
         --argjson snap "$snap" --argjson create "$create" \
         '.raw += [{"seq":$seq,"write_mb":$write,"dirty_mb":$dmb,"snap_ms":$snap,"create_ms":$create}]' 2>/dev/null || true)
    if [[ -n "$new_raw" ]] && printf '%s' "$new_raw" | jq -e . >/dev/null 2>&1; then
      raw_json=$new_raw
    else
      log "  round $i: failed to append raw record for $name, keeping previous raw data"
    fi
    sleep 1
  done

  cleanup_created_sandboxes "$baseline_sandboxes"

  successful=$seq
  errors=$((rounds - successful))
  # 有效吞吐 = 成功快照数 / 测量总耗时（快照 wall 之和）
  total_time_s=$(printf '%s\n' "$snap_values" | grep -E '^[0-9]' | \
    awk '{s+=$1} END {if (NR==0) printf "0.000"; else printf "%.3f", s/1000}')
  throughput_snap_s=$(printf '%s\n' "$total_time_s" | \
    awk -v ok="$successful" '{if ($1>0) printf "%.3f", ok/$1; else printf "0.000"}')
  snap_stats=$(printf '%s\n' "$snap_values" | stats)
  create_stats=$(printf '%s\n' "$create_values" | stats)
  dirty_stats=$(printf '%s\n' "$dirty_values" | stats)
  bench_exit=0
  if (( errors > 0 )); then bench_exit=1; FAILED=$((FAILED + 1)); fi

  success_rate=$(awk -v ok="$successful" -v total="$rounds" \
    'BEGIN { printf "%.3f", (total>0 ? ok/total : 0) }')

  printf '%s\n' "$raw_json" >"$raw_file"
  printf '{"case":"%s","dirty_mb":%s,"rounds":%s,"bench_exit":%s,' \
    "$name" "$dirty" "$rounds" "$bench_exit" \
    >"$summary_file"
  printf '"successful":%s,"errors":%s,"success_rate":%s,"total_time_s":%s,"throughput_snap_s":%s,' \
    "$successful" "$errors" "$success_rate" "$total_time_s" "$throughput_snap_s" \
    >>"$summary_file"
  printf '"snap_ms":%s,"create_ms":%s,"dirty_mb_measured":%s}\n' \
    "$snap_stats" "$create_stats" "$dirty_stats" \
    >>"$summary_file"

  log "SNAPSHOT_DIRTY_END name=${name} successful=${successful} errors=${errors}"
done

exit "$FAILED"
