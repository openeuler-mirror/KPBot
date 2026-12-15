#!/usr/bin/env bash
# spe_aggr.sh — ARM SPE 采样事件聚合（arm_spe perf script 输入）
#
# 用法: bash scripts/spe_aggr.sh <perf-script 输出文件> [进程名|topN] [topN]
#   采集: perf record -e arm_spe/period=65536/ -- <bench> && perf script > spe.txt
#         （默认间隔采样 20s 约 14GB 数据，务必加 period）
#   第二参数为纯数字时视为 topN（"spe_aggr.sh spe.txt 15"）；
#   否则视为进程名（"spe_aggr.sh spe.txt mybench 20"），缺省自动探测
#   （取样本行最多的 comm，按 comm 字段精确匹配，不做前缀匹配）。
#
# 输出（详见 SKILL.md / scripts/README.md）:
#   1. 事件类型全集统计（l1d-access/l1d-miss/llc-access/llc-miss/tlb-access/
#      tlb-miss/branch-miss/memory 等——token 形态沿用 perf script 的事件列，
#      连字符形如 branch-miss）
#   2. l1d/llc/tlb/branch-miss 按函数样本计数 TopN（用户态，过滤内核帧）
#   3. 全事件按函数样本计数 TopN（用户态）
#   注意: SPE 样本按操作量加权，不是时间占比——时间分布须用 cycles 采样交叉验证
#
# 退出码: 0 = 成功；1 = 无有效样本（目标进程零样本行/文件无可解析事件行）；
#         2 = 参数错误（缺参数/文件不存在）

set -u
SF="${1:-}"; PROC=""; TOPN="${3:-15}"
# 第二参数兼容（$2 为纯数字时视为 topN，否则视为进程名）
if [ -n "${2:-}" ]; then
  case "$2" in
    ''|*[!0-9]*) PROC="$2" ;;
    *) TOPN="$2" ;;
  esac
fi
[ -z "$SF" ] || [ ! -f "$SF" ] && { echo "用法: spe_aggr.sh <perf-script 输出> [进程名|topN] [topN]" >&2; exit 2; }
case "$TOPN" in
  ''|*[!0-9]*|0) echo "参数错误: topN 须为正整数（>=1），收到 '$TOPN'" >&2; exit 2 ;;
esac

# comm 字段精确匹配（perf script 布局第一列固定为 comm；前缀匹配会把
# mybench-helper 等无关进程混入统计）
match_proc() { awk -v p="$PROC" '$1 == p'; }

if [ -z "$PROC" ]; then
  PROC=$(awk 'NF>0 {print $1}' "$SF" | sort | uniq -c | sort -rn | head -1 | awk '{print $2}')
  if [ -z "$PROC" ]; then
    echo "错误: 输入文件无可解析的样本行，无法自动探测进程" >&2
    exit 1
  fi
fi

# 有效样本行计数（同一条 awk 管道，避免判定与统计两套口径）
if ! match_proc < "$SF" | grep -q .; then
  echo "错误: 无属于进程 '$PROC' 的样本行（进程名按 comm 字段精确匹配）——检查 -p 进程名或重新采样" >&2
  exit 1
fi

echo "进程: $PROC  输入: $SF  topN: $TOPN"

CENSUS=$(match_proc < "$SF" | awk '{for(i=1;i<=NF;i++) if($i ~ /^[a-z][a-z0-9-]*:$/) {print $i; break}}' | tr -d ':' | sort | uniq -c | sort -rn)
if [ -z "$CENSUS" ]; then
  echo "错误: 进程 '$PROC' 的样本行中无可解析的事件 token（perf script 事件列缺失）——检查输入是否为 perf script 输出" >&2
  exit 1
fi
echo ""
echo "=== 事件类型全集 ==="
printf '%s\n' "$CENSUS"
for ev in l1d-miss llc-miss tlb-miss branch-miss; do
  echo ""
  echo "=== ${ev} Top${TOPN}（按函数样本计数，用户态）==="
  match_proc < "$SF" | grep -v kernel.kallsyms | grep -F "$ev" | \
    awk -v e="$ev:" '{for(i=1;i<=NF;i++) if($i==e) {fn=$(i+2); print fn; break}}' | \
    sort | uniq -c | sort -rn | head -"$TOPN"
done
echo ""
echo "=== 全事件按函数样本计数 Top${TOPN}（用户态）==="
match_proc < "$SF" | grep -v kernel.kallsyms | \
  awk '{for(i=1;i<=NF;i++) if($i ~ /^[a-z][a-z0-9-]*:$/) {fn=$(i+2); print fn; break}}' | \
  sort | uniq -c | sort -rn | head -"$TOPN"
exit 0
