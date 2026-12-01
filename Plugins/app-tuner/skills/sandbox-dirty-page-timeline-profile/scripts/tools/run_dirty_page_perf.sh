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
#   ALLOW_GLOBAL_CLEANUP  默认 0。=1 时额外删除 API 密钥可见的全部既有沙箱
#                （仅独占基准机时使用；基线获取失败时即使 =1 也不清理）
#
# 说明:
#   bench_snapshot_dirty.py 单次调用只测一个脏页档位（-d MB），内部自建沙箱、
#   注入 /dev/shm 脏页、打快照、暖机恢复 + 计时恢复，并在结束时自清理
#   （沙箱 kill + 快照删除）。为拿到逐轮数据，本脚本对每个档位的每个测量轮
#   单独调用一次 "-d MB -n 1 --no-header"（10 列输出，见 dirty_page_lib.sh 的
#   parse_bench_row）；bench 非零退出或无
#   可解析数据行即判定该轮失败：不计入成功轮、不写 raw、计入 errors。
#   "vmm 证据缺失"（dirty_MB_avg == -1）单独计入 summary.missing_dirty_evidence
#   告警计数，该轮仍按成功计，不算 errors。
#
# 清理语义（评审约定，SKILL.md 同步说明）:
#   1. 只删除"本轮逐轮记录到的 created-ID"——每轮调用 bench 前后各取一次
#      沙箱清单做差集，差集里的 ID 记入 evidence/created-sandboxes-<case>.txt，
#      case 结束后仅对这些记录在案的 ID 做删除；归属不明的（清单获取失败、
#      case 结束时才出现的）一律保留并报告，绝不按"可见即删"兜底。
#   2. 清单获取失败（curl 超时/网络错误）≠ 清单为空：获取失败时跳过本轮
#      created-ID 记录并在结束时报告"可能有未清理残留，未删（归属不明）"。
#   3. bench 自身正常结束时已自清理（沙箱 kill + 快照删除），本脚本的
#      created-ID 清理只兜 bench 崩溃/中断的底。
#   每组用例向 run.log 写 SNAPSHOT_DIRTY_BEGIN/END 时间窗口标记与每轮
#   SNAPSHOT_DIRTY_ROUND 标记，供 analyze_dirty_page_profile.mjs 按窗口把
#   组件日志关联到对应档位。

set -uo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=dirty_page_lib.sh
source "$script_dir/dirty_page_lib.sh"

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

# 依赖前置检查：缺失时立刻给出可定位的错误，而不是在逐轮
# raw 附加/清单解析处逐条静默失败
for _dep in jq curl; do
  if ! command -v "$_dep" >/dev/null 2>&1; then
    printf 'error: %s is required by this runner (sandbox listing/parsing)\n' "$_dep" >&2
    exit 2
  fi
done

# API 密钥经 0600 临时配置文件传给 curl，避免出现在进程 argv
# （同机用户可经 ps / /proc/<pid>/cmdline 读取 argv）
curl_cfg=$(mktemp)
chmod 600 "$curl_cfg"
trap 'rm -f "$curl_cfg"' EXIT
printf 'header = "Authorization: Bearer %s"\n' "$API_KEY" >"$curl_cfg"

log() {
  printf '%s %s\n' "$(date -Is)" "$*" | tee -a "$WORKDIR/run.log"
}

# list_sandbox_ids: 成功时 stdout 为 ID 列表（可为空），失败时返回非 0。
# 用返回码区分"清单为空"与"获取失败"——清理路径依赖该区分。
# 注意不用 jq -e：空数组时 -e 会因"无输出"返回 4，把合法的空清单误判为失败。
list_sandbox_ids() {
  local out
  if ! out=$(curl -fsS --max-time 15 -K "$curl_cfg" "$API_URL/sandboxes" 2>/dev/null); then
    return 1
  fi
  # 非数组/坏 JSON → error() 非零退出 = 获取失败；空数组 → 无输出、退出 0。
  # 三个候选字段全缺的元素跳过（// empty），不输出 "null" 伪 ID。
  printf '%s' "$out" | jq -r 'if type == "array" then .[]? | (.sandboxID // .sandbox_id // .id // empty) else error("not an array") end' 2>/dev/null
}

list_sandbox_ids_sorted() {
  local ids
  ids=$(list_sandbox_ids) || return 1
  [[ -n "$ids" ]] || return 0
  printf '%s\n' "$ids" | sort -u
}

delete_sandbox_ids() { # stdin: 每行一个沙箱 ID
  xargs -r -P 20 -I{} curl -fsS --max-time 60 -o /dev/null \
    -X DELETE -K "$curl_cfg" "$API_URL/sandboxes/{}" 2>/dev/null || true
}

# cleanup_recorded_sandboxes: $1 = created-ID 记录文件。
# 只删除记录在案的 ID（本轮逐轮 before/after 差集），重试至清空或达上限；
# 残留 ID 保留并报告，绝不扩大删除范围。
cleanup_recorded_sandboxes() {
  local record_file=$1 round recorded remaining ids
  [[ -s "$record_file" ]] || return 0
  recorded=$(sort -u "$record_file" | grep -v '^$' || true)
  [[ -n "$recorded" ]] || return 0
  for round in $(seq 1 10); do
    printf '%s\n' "$recorded" | delete_sandbox_ids
    remaining=""
    if ids=$(list_sandbox_ids_sorted); then
      remaining=$(comm -12 <(printf '%s\n' "$recorded") <(printf '%s\n' "$ids") || true)
    else
      remaining="$recorded"
    fi
    [[ -n "$remaining" ]] || return 0
    sleep 2
  done
  log "  WARNING: recorded sandbox(es) could not be deleted (left untouched):"
  printf '%s\n' "$remaining" | tee -a "$EVIDENCE_DIR/undeleted-sandboxes.txt" >&2
}

# report_unknown_sandboxes: $1 = case 开始时的基线 ID 列表（可空）。
# case 结束时出现、且不在 created-ID 记录中的沙箱 = 归属不明（可能是并发
# 外部任务所建）——保留资源并报告，不删除。
report_unknown_sandboxes() {
  local baseline=$1 ids unknown
  ids=$(list_sandbox_ids_sorted) || { log "  WARNING: final sandbox listing failed; unknown leftovers not verified"; return 0; }
  [[ -n "$ids" ]] || return 0
  unknown=$ids
  [[ -n "$baseline" ]] && unknown=$(comm -13 <(printf '%s\n' "$baseline" | sort -u) <(printf '%s\n' "$ids"))
  [[ -n "$unknown" ]] || return 0
  log "  WARNING: $(printf '%s\n' "$unknown" | wc -l) new sandbox(es) visible to this API key were NOT created in any recorded round;"
  log "  left untouched (could belong to concurrent tasks):"
  printf '%s\n' "$unknown" | tee -a "$EVIDENCE_DIR/unknown-new-sandboxes.txt" >&2
}

run_one_round() {
  # $1=dirty_mb; 成功时输出 "dirty_mb snap_ms create_ms"（dirty_mb 可为 -1），
  # 失败返回非 0
  local dirty=$1 out parsed
  if ! out=$(CUBE_API_URL="$API_URL" CUBE_API_KEY="$API_KEY" CUBE_TEMPLATE_ID="$TEMPLATE_ID" \
    "${PYTHON_BIN}" "$BENCH_SCRIPT" -d "$dirty" -n 1 --no-header 2>/dev/null); then
    return 1
  fi
  parsed=$(printf '%s' "$out" | parse_bench_row) || return 1
  # snap/create 必须是非负数值；dirty_mb 允许 -1（vmm.log 证据缺失的降级标记）
  local dirty_mb snap create
  read -r dirty_mb snap create <<<"$parsed"
  [[ "$snap" =~ ^[0-9]+(\.[0-9]+)?$ ]] || return 1
  [[ "$create" =~ ^[0-9]+(\.[0-9]+)?$ ]] || return 1
  printf '%s %s %s\n' "$dirty_mb" "$snap" "$create"
}

FAILED=0
mapfile -t cases < <(printf '%s\n' "$CASE_MATRIX" | sed '/^[[:space:]]*$/d')

# 重名档位 fail-fast：raw/summary 与分析器窗口表都按档位名键控，重名会让
# 前一次执行的统计被静默覆盖/清零。配置错误必须在跑任何档位前拦截，
# 不留半执行状态。
duplicate_names=$(printf '%s\n' "$CASE_MATRIX" | sed '/^[[:space:]]*$/d' | find_duplicate_case_names)
if [[ -n "$duplicate_names" ]]; then
  log "invalid CASE_MATRIX: duplicate case name(s): $(printf '%s ' $duplicate_names)"
  log "raw/summary files and analyzer windows are keyed by case name; duplicates silently overwrite earlier runs"
  exit 2
fi

for case_line in "${cases[@]}"; do
  read -r name dirty rounds <<<"$case_line"
  dirty=${dirty:-}; rounds=${rounds:-}
  # 档位参数校验：非法参数的档位标为失败（FAILED++），不采样、不清理
  if ! is_valid_case_name "${name:-}"; then
    log "invalid case name '${name:-}' (must be a single filename-safe token), marking case failed"
    FAILED=$((FAILED + 1))
    continue
  fi
  if ! is_valid_case_args "$dirty" "$rounds"; then
    log "invalid case args for $name (dirty_mb '${dirty:-}' must be a non-negative integer, rounds '${rounds:-}' must be a positive integer), marking case failed"
    FAILED=$((FAILED + 1))
    continue
  fi
  log "SNAPSHOT_DIRTY_BEGIN name=${name} dirty_mb=${dirty} rounds=${rounds}"

  baseline_sandboxes=""
  if ids=$(list_sandbox_ids_sorted); then
    baseline_sandboxes=$ids
    if [[ -n "$baseline_sandboxes" ]]; then
      printf '%s\n' "$baseline_sandboxes" >"$EVIDENCE_DIR/pre-existing-sandboxes-${name}.txt"
      if [[ "$ALLOW_GLOBAL_CLEANUP" == "1" ]]; then
        log "  ALLOW_GLOBAL_CLEANUP=1: deleting $(printf '%s\n' "$baseline_sandboxes" | wc -l) pre-existing sandbox(es) visible to this API key"
        printf '%s\n' "$baseline_sandboxes" | delete_sandbox_ids
      else
        log "  WARNING: $(printf '%s\n' "$baseline_sandboxes" | wc -l) pre-existing sandbox(es) visible to this API key are left untouched (set ALLOW_GLOBAL_CLEANUP=1 to remove them)"
      fi
    fi
  else
    # 基线获取失败 ≠ 基线为空：不执行任何按基线推断的清理/报告，
    # 本 case 仍可测量，但结束时无法核对残留，显式记录该事实。
    log "  WARNING: initial sandbox listing failed; baseline unknown for $name (created-ID recording still active)"
    printf 'initial listing failed\n' >>"$EVIDENCE_DIR/baseline-listing-failures-${name}.txt"
  fi

  created_record="$EVIDENCE_DIR/created-sandboxes-${name}.txt"
  : >"$created_record"

  raw_file="$LATENCY_DIR/$name.json"
  summary_file="$LATENCY_DIR/$name.summary.json"
  rm -f "$raw_file" "$summary_file"
  raw_json='{"case":"'"$name"'","dirty_mb":'"$dirty"',"rounds":'"$rounds"',"raw":[]}'

  snap_values=""; create_values=""; dirty_values=""; seq=0
  missing_evidence=0
  for i in $(seq 1 "$rounds"); do
    round_before=""
    round_before_ok=0
    if round_before=$(list_sandbox_ids_sorted); then
      round_before_ok=1
    else
      log "  round $i: pre-round sandbox listing failed; cannot record created IDs for this round"
      printf 'round %s listing failed\n' "$i" >>"$EVIDENCE_DIR/baseline-listing-failures-${name}.txt"
    fi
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
      missing_evidence=$((missing_evidence + 1))
      log "  round $i: vmm.log dirty-bytes evidence missing for $name (dirty_MB_avg=-1, counted as warning)"
    fi
    # 记录本轮 bench 创建的沙箱 ID（bench 正常时自清理，此记录仅兜崩溃的底）
    if [[ $round_before_ok -eq 1 ]]; then
      if round_after=$(list_sandbox_ids_sorted); then
        round_created=$(comm -13 <(printf '%s\n' "$round_before" | sort -u) \
                              <(printf '%s\n' "$round_after") || true)
        [[ -n "$round_created" ]] && printf '%s\n' "$round_created" >>"$created_record"
      else
        log "  round $i: post-round sandbox listing failed; created IDs for this round unrecorded"
        printf 'round %s post-listing failed\n' "$i" >>"$EVIDENCE_DIR/baseline-listing-failures-${name}.txt"
      fi
    fi
    # dirty_mb 经环境变量传入 jq（env.DMB|tonumber）：-1 之类带符号值不经过
    # jq 选项解析，避免被误认为选项；其余恒为非负数值的字段用 --argjson
    new_raw=$(printf '%s' "$raw_json" | \
      env DMB="$dirty_mb" jq --argjson seq "$seq" --argjson write "$dirty" \
         --argjson snap "$snap" --argjson create "$create" \
         '.raw += [{"seq":$seq,"write_mb":$write,"dirty_mb":(env.DMB|tonumber),"snap_ms":$snap,"create_ms":$create}]' 2>/dev/null || true)
    if [[ -n "$new_raw" ]] && printf '%s' "$new_raw" | jq -e . >/dev/null 2>&1; then
      raw_json=$new_raw
    else
      log "  round $i: failed to append raw record for $name, keeping previous raw data"
    fi
    sleep 1
  done

  cleanup_recorded_sandboxes "$created_record"
  report_unknown_sandboxes "$baseline_sandboxes"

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
  printf '"successful":%s,"errors":%s,"missing_dirty_evidence":%s,"success_rate":%s,"total_time_s":%s,"throughput_snap_s":%s,' \
    "$successful" "$errors" "$missing_evidence" "$success_rate" "$total_time_s" "$throughput_snap_s" \
    >>"$summary_file"
  printf '"snap_ms":%s,"create_ms":%s,"dirty_mb_measured":%s}\n' \
    "$snap_stats" "$create_stats" "$dirty_stats" \
    >>"$summary_file"

  log "SNAPSHOT_DIRTY_END name=${name} successful=${successful} errors=${errors}"
done

exit "$FAILED"
