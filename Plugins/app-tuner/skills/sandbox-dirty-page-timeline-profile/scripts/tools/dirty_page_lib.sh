#!/usr/bin/env bash
# dirty_page_lib.sh - run_dirty_page_perf.sh 的纯逻辑函数库
# 可独立 source 做单元测试（tier-A 用例 cases/runner-pure-logic）；
# 不产生副作用、不访问网络、不读写文件系统（stdin/stdout 除外）。

# stats: stdin 每行一个数值（容忍空行/脏行，跳过非数值），输出 JSON {min,avg,p50,p95,max}；
# 无有效数值时输出全 null（上游在全部轮次失败时依赖该契约，Excel 端统一兜底 n/a）。
stats() {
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

# parse_bench_row: stdin 为 bench_snapshot_dirty.py 的 stdout；
# 输出 "dirty_mb snap_ms create_ms"（空输出 = 无可解析数据行）。
# 10 列: write_MB dirty_MB_avg snap_avg snap_min snap_p95 snap_max
#        create_avg create_min create_p95 create_max；-n 1 时 *_avg 即单轮值。
# 取最后一条可解析数据行：
#   $3 (snap) / $7 (create) 必须是非负数值（耗时不可能为负）；
#   $2 (dirty_MB_avg) 允许 -1——bench 约定 vmm.log 证据缺失时输出 -1，
#   该轮仍按成功计，只是没有实测脏页字节（见 run_dirty_page_perf.sh 降级分支）。
parse_bench_row() {
  local row dirty snap create
  row=$(grep -E '^[[:space:]]*[-0-9]' | awk \
    'NF>=10 && $2 ~ /^-?[0-9]+([.][0-9]+)?$/ && $3 ~ /^[0-9]+([.][0-9]+)?$/ && $7 ~ /^[0-9]+([.][0-9]+)?$/ {line=$0} END {if (line != "") print line}')
  [ -n "$row" ] || return 1
  dirty=$(printf '%s' "$row" | awk '{print $2}')
  snap=$(printf '%s' "$row" | awk '{print $3}')
  create=$(printf '%s' "$row" | awk '{print $7}')
  printf '%s %s %s\n' "$dirty" "$snap" "$create"
}

# is_valid_case_name: 用例名参与构造输出路径，必须是单个文件名安全 token
is_valid_case_name() {
  [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]
}

# is_valid_case_args: 档位参数校验。$1=dirty_mb $2=rounds；rounds=0 是
# "没有任何测量"的静默成功档位，必须拒绝（评审意见：无有效轮次的档位标失败）。
is_valid_case_args() {
  local dirty=$1 rounds=$2
  [[ "$dirty" =~ ^[0-9]+$ ]] || return 1
  [[ "$rounds" =~ ^[1-9][0-9]*$ ]] || return 1
  return 0
}

# find_duplicate_case_names: stdin 为 CASE_MATRIX 行（每行 name dirty rounds）；
# stdout 输出出现次数 > 1 的档位名（去重）。raw/summary 文件按名字键控，
# 分析器窗口表按名字关联——重名会让前一次执行的统计被静默覆盖，必须在上游拒绝。
find_duplicate_case_names() {
  awk 'NF {print $1}' | sort | uniq -d
}
