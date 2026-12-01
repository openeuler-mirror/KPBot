#!/usr/bin/env bash
#
# run_microbench.sh — interface-microbench-suite runner skeleton
#
# 从 test.sh 的串行 5 bench × 5 轮调用与 5 个基准的参数抽象而来：不含任何真实二进制路径，
# 全部参数化；任何一轮缺失/非数字/非正数即中止（fail-closed），绝不用 0 或跳过补齐。
# 本脚本只负责采集与校验；基线与优化后的对比口径、噪声判定见 SKILL.md 与
# references/03-baseline-numbers-and-pitfalls.md。
#
set -u

PROG="${0##*/}"
BENCHES=(bufferevent_readcb bufferevent_writecb evbuffer_add evbuffer_drain evbuffer_readln)
ROUNDS=5
DURATION=3
WARMUP=1
BINDIR=""
OUTFILE=""
CPUS=""
NUMA_NODE=""
DRY_RUN=0
PREFIX=()

usage() {
	cat <<EOF
usage: ${PROG} -b <bench-bin-dir> [options]

串行运行 interface-microbench-suite 的 5 个基准，每个基准默认 5 轮，每轮一个独立进程，
按 ns/op 汇总 median/min/max/CV。任一轮失败即中止（fail-closed）。

required:
  -b DIR     bench_kvrocks_* 可执行文件所在目录，例如 build/bin
options:
  -d SEC     每轮时长，传给基准的 -d（默认 3，与 test.sh 一致）
  -r N       统计轮数（默认 5）
  -w N       预热轮数，结果丢弃（默认 1；0 表示不预热）
  -c CPUS    CPU 核清单，如 0-3 或 0,1,2,3（默认不绑定；与 -N 同用时改用
             numactl --physcpubind="$CPUS" --membind=<NODE>）
  -N NODE    NUMA 节点号（默认不绑定；与 -c 同用时校验核清单属于该节点）
  -o FILE    CSV 输出文件（默认 microbench-<时间戳>.csv）
  -n         仅打印将要执行的命令，不运行（dry-run）
  -h, --help 显示本帮助

exit:
  0  全部基准的统计轮均成功
  2  用法或环境错误（缺参数、缺二进制、taskset/numactl 不可用）
  3  采集失败（某轮退出码非 0、输出无法解析为正的 ns/op，或运行前后
     环境快照不一致：所绑核集 governor 变化 / min-max 频率偏差 >1% 即作废重采）

输出：stdout 为每基准汇总行与 CSV 路径；CSV 写入 -o 指定文件。不绑定核/NUMA 时给出警告，
不中止（适合快速自查）。环境快照（lscpu/governor/频率/日期）在采集前、采集后各打印一次到
stderr；按实际绑定核集逐核取 governor 与 scaling_cur_freq，全部所绑核 governor 一致且
min/max 频率偏差 ≤1% 才放行（未绑定核集时取全部在线 CPU 作参考、频率门限 5%；无 cpufreq
接口时退回 /proc/cpuinfo 且不参与硬判定）；不满足以 exit 3 作废本轮（编译器版本/commit/sha256
仍需人工补录）。
EOF
}

die() {
	printf '%s: %s\n' "$PROG" "$*" >&2
	exit 2
}

warn() {
	printf '%s: warning: %s\n' "$PROG" "$*" >&2
}

is_uint() {
	case "$1" in
	'' | *[!0-9]*) return 1 ;;
	*) return 0 ;;
	esac
}

# 从基准 stdout 中解析 ns/op：要求恰好一行完整匹配
#   bench=<name> ns_per_op=<正数>
# 用法: parse_ns "<bench 名>" "<bench stdout 全文>"
parse_ns() {
	local bench="$1" text="$2" ns count
	count=$(printf '%s\n' "$text" | grep -c "^bench=${bench} ns_per_op=[0-9][0-9]*\.[0-9][0-9]*\$" || true)
	[ "$count" -eq 1 ] || return 1
	ns=$(printf '%s\n' "$text" | sed -n "s/^bench=${bench} ns_per_op=\([0-9][0-9]*\.[0-9][0-9]*\)$/\1/p")
	awk -v v="$ns" 'BEGIN { exit !(v + 0 > 0) }' || return 1
	printf '%s\n' "$ns"
}

# 输出单个 CSV 字段：含逗号或双引号时按 RFC4180 加引号并转义双引号。
csv_field() {
	local v="$1"
	case "$v" in
	*[,\"]*)
		v=$(printf '%s' "$v" | sed 's/"/""/g')
		v="\"$v\""
		;;
	esac
	printf '%s' "$v"
}

# 打印单个基准的汇总：bench=<name> n=<n> median_ns=<v> min_ns=<v> max_ns=<v> cv_pct=<v>
# CV = 样本标准差（n-1）/ 均值 × 100，与 SKILL.md 的报告口径一致。
# 用法: print_stats <bench> <v1> <v2> ...
print_stats() {
	local bench="$1"
	shift
	printf '%s\n' "$@" | awk -v b="$bench" '
		{ v[NR] = $1; s += $1 }
		END {
			n = NR
			if (n == 0) { printf "bench=%s n=0\n", b; exit 1 }
			m = s / n
			for (i = 1; i <= n; i++) { d = v[i] - m; ss += d * d }
			sd = (n > 1) ? sqrt(ss / (n - 1)) : 0
			for (i = 1; i <= n; i++)
				for (j = i + 1; j <= n; j++)
					if (v[j] < v[i]) { t = v[i]; v[i] = v[j]; v[j] = t }
			med = (n % 2) ? v[(n + 1) / 2] : (v[n / 2] + v[n / 2 + 1]) / 2
			cv = (m > 0) ? sd / m * 100 : 0
			printf "bench=%s n=%d median_ns=%.2f min_ns=%.2f max_ns=%.2f cv_pct=%.2f\n",
			       b, n, med, v[1], v[n], cv
		}'
}

print_env_snapshot() {
	printf '== env snapshot ==\n' >&2
	date '+time=%Y-%m-%dT%H:%M:%S%z' >&2
	if command -v lscpu >/dev/null 2>&1; then
		lscpu | sed -n -e 's/^Architecture:[[:space:]]*/arch=/p' \
			-e 's/^Model name:[[:space:]]*/model=/p' \
			-e 's/^NUMA node(s):[[:space:]]*/numa_nodes=/p' \
			-e 's/^CPU(s):[[:space:]]*/cpus=/p' >&2
	fi
	for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
		[ -r "$g" ] || continue
		printf 'governor=%s\n' "$(cat "$g")" >&2
		break
	done
	if [ -r /proc/cpuinfo ]; then
		printf 'cpu_mhz_now=%s\n' \
			"$(awk -F: '/cpu MHz/ { gsub(/[ \t]/, "", $2); print $2; exit }' /proc/cpuinfo)" >&2
	fi
	printf 'uname=%s cores=%s node=%s\n' "$(uname -sm)" "${CPUS:-unbound}" "${NUMA_NODE:-unbound}" >&2
}

# 把 -c 的核清单写法（如 32-47、0,1,2、0-3,8）展开成逐行 CPU 编号。
expand_cpu_spec() {
	local spec="$1" part a b i
	local -a parts out=()
	IFS=',' read -r -a parts <<< "$spec"
	for part in "${parts[@]}"; do
		part="${part//[[:space:]]/}"
		[ -n "$part" ] || continue
		if [[ "$part" == *-* ]]; then
			a="${part%%-*}"; b="${part##*-}"
			is_uint "$a" && is_uint "$b" || continue
			for ((i = a; i <= b; i++)); do out+=("$i"); done
		else
			is_uint "$part" && out+=("$part")
		fi
	done
	printf '%s\n' "${out[@]}"
}

# 可比较的环境指纹：按实际绑定核集逐核取 governor 与 scaling_cur_freq（运行前/后各一次）。
# 未绑定核集时取全部在线 CPU 作参考，并标注 mhz_ref=bound|proc 供判定区分。
env_fingerprint() {
	local mode govs mhz_list mhz_ref
	local -a cores
	if [ -n "$CPUS" ]; then
		mode="bound:${CPUS}"
		mapfile -t cores < <(expand_cpu_spec "$CPUS")
	else
		mode="unbound"
		mapfile -t cores < <(seq 0 "$(( $(nproc) - 1 ))")
	fi
	local -a gov_seen=() mhz_seen=()
	local c f gov mhz
	for c in "${cores[@]}"; do
		f="/sys/devices/system/cpu/cpu${c}/cpufreq"
		[ -r "$f/scaling_governor" ] || continue
		gov="$(cat "$f/scaling_governor")"
		gov_seen+=("$gov")
		if [ -r "$f/scaling_cur_freq" ]; then
			mhz="$(cat "$f/scaling_cur_freq")"
			mhz_seen+=("$((mhz / 1000))")
		fi
	done
	if [ "${#gov_seen[@]}" -gt 0 ]; then
		govs="$(printf '%s\n' "${gov_seen[@]}" | sort -u | paste -sd, -)"
	else
		govs="unknown"
	fi
	if [ "${#mhz_seen[@]}" -gt 0 ]; then
		mhz_list="$(printf '%s\n' "${mhz_seen[@]}" | sort -n \
			| awk 'NR == 1 { min = $1 } { max = $1 } END { print min "/" max }')"
		mhz_ref="bound"
	else
		# 无 cpufreq 接口（如部分虚拟机）时退回 /proc/cpuinfo，只作参考、不参与硬判定。
		mhz_list="$(awk -F: '/cpu MHz/ { gsub(/[ \t]/, "", $2); print $2; exit }' /proc/cpuinfo 2>/dev/null || echo 0)"
		mhz_list="${mhz_list:-0}"
		mhz_list="${mhz_list}/${mhz_list}"
		mhz_ref="proc"
	fi
	printf 'mode=%s\ngovernors=%s\ncpu_mhz=%s\nmhz_ref=%s\n' \
		"$mode" "$govs" "$mhz_list" "$mhz_ref"
}

# 频率偏差是否超过容差（默认 1%；以两次读数的均值为分母）。
# 返回 0 表示发生漂移，1 表示未漂移。
env_mhz_drifted() {
	awk -v a="$1" -v b="$2" -v tol="${3:-0.01}" 'BEGIN {
		if (a <= 0 || b <= 0) exit 1
		d = (a > b) ? a - b : b - a
		exit (d / ((a + b) / 2) > tol) ? 0 : 1
	}'
}

# 比较运行前后指纹；返回 0 表示检测到漂移（stdout 给出原因），1 表示无漂移。
# 绑定核集时按 1% 门限比较 governor 与 min/max 频率；未绑定时频率按 5% 参考门限。
env_drift_reason() {
	local before="$1" after="$2"
	local bmode amode bgov agov bref aref bmhz amhz bmin bmax amin amax tol
	bmode="$(printf '%s\n' "$before" | sed -n 's/^mode=//p')"
	amode="$(printf '%s\n' "$after" | sed -n 's/^mode=//p')"
	[ "$bmode" = "$amode" ] || { printf '采集前后绑核模式变化：%s -> %s' "$bmode" "$amode"; return 0; }
	bgov="$(printf '%s\n' "$before" | sed -n 's/^governors=//p')"
	agov="$(printf '%s\n' "$after" | sed -n 's/^governors=//p')"
	[ "$bgov" = "$agov" ] || { printf 'governor 变化：%s -> %s' "$bgov" "$agov"; return 0; }
	bref="$(printf '%s\n' "$before" | sed -n 's/^mhz_ref=//p')"
	aref="$(printf '%s\n' "$after" | sed -n 's/^mhz_ref=//p')"
	[ "$bref" = "$aref" ] || { printf '频率读数来源变化：%s -> %s' "$bref" "$aref"; return 0; }
	[ "$bref" = "bound" ] || return 1
	bmhz="$(printf '%s\n' "$before" | sed -n 's/^cpu_mhz=//p')"
	amhz="$(printf '%s\n' "$after" | sed -n 's/^cpu_mhz=//p')"
	bmin="${bmhz%%/*}"; bmax="${bmhz##*/}"
	amin="${amhz%%/*}"; amax="${amhz##*/}"
	case "$bmode" in
	unbound) tol=0.05 ;;
	*) tol=0.01 ;;
	esac
	if env_mhz_drifted "$bmin" "$amin" "$tol" || env_mhz_drifted "$bmax" "$amax" "$tol"; then
		printf 'cpu_mhz(min/max) %s/%s -> %s/%s（门限 %s%%）' \
			"$bmin" "$bmax" "$amin" "$amax" "$(awk -v t="$tol" 'BEGIN { print t * 100 }')"
		return 0
	fi
	return 1
}

# 执行一个基准（带可选 taskset/numactl 前缀）。stdout 返回给调用方，stderr 单独落文件，
# 避免把诊断行里的 ns_per_op 数值误当成基准结果。
run_bench() {
	local bin="$1"
	if [ "${#PREFIX[@]}" -gt 0 ]; then
		"${PREFIX[@]}" "$bin" -d "$DURATION" 2>"$BENCH_STDERR"
	else
		"$bin" -d "$DURATION" 2>"$BENCH_STDERR"
	fi
}

main() {
	if [ "${1:-}" = "--help" ]; then
		usage
		exit 0
	fi

	while getopts 'b:d:r:w:c:N:o:nh' opt; do
		case "$opt" in
		b) BINDIR="$OPTARG" ;;
		d) DURATION="$OPTARG" ;;
		r) ROUNDS="$OPTARG" ;;
		w) WARMUP="$OPTARG" ;;
		c) CPUS="$OPTARG" ;;
		N) NUMA_NODE="$OPTARG" ;;
		o) OUTFILE="$OPTARG" ;;
		n) DRY_RUN=1 ;;
		h) usage; exit 0 ;;
		*) usage; exit 2 ;;
		esac
	done

	[ -n "$BINDIR" ] || { usage; die "missing required -b <bench-bin-dir>"; }
	is_uint "$DURATION" || die "-d must be a non-negative integer, got: $DURATION"
	is_uint "$ROUNDS" || die "-r must be a non-negative integer, got: $ROUNDS"
	is_uint "$WARMUP" || die "-w must be a non-negative integer, got: $WARMUP"
	[ "$DURATION" -ge 1 ] || die "-d must be >= 1（基准在 ops=0 且 duration=0 时报用法错误）"
	[ "$ROUNDS" -ge 1 ] || die "-r must be >= 1"

	local b
	if [ -n "$CPUS" ] && [ -n "$NUMA_NODE" ]; then
		command -v numactl >/dev/null 2>&1 || die "numactl not found but -N was given"
		numactl --physcpubind="$CPUS" --membind="$NUMA_NODE" true 2>/dev/null \
			|| die "-c/$CPUS 与 -N/$NUMA_NODE 不相容（核不在该节点或被拒绝）"
		PREFIX+=(numactl --physcpubind="$CPUS" --membind="$NUMA_NODE")
	elif [ -n "$CPUS" ]; then
		command -v taskset >/dev/null 2>&1 || die "taskset not found but -c was given"
		taskset -c "$CPUS" true 2>/dev/null || die "invalid -c CPU list: $CPUS"
		PREFIX+=(taskset -c "$CPUS")
	elif [ -n "$NUMA_NODE" ]; then
		command -v numactl >/dev/null 2>&1 || die "numactl not found but -N was given"
		PREFIX+=(numactl --cpunodebind="$NUMA_NODE" --membind="$NUMA_NODE")
	fi

	[ -d "$BINDIR" ] || die "bench dir not found: $BINDIR"
	local missing=()
	for b in "${BENCHES[@]}"; do
		[ -x "$BINDIR/bench_kvrocks_$b" ] || missing+=("$BINDIR/bench_kvrocks_$b")
	done
	if [ "${#missing[@]}" -gt 0 ]; then
		printf '%s: missing executables:\n' "$PROG" >&2
		printf '  %s\n' "${missing[@]}" >&2
		exit 2
	fi

	[ -n "$OUTFILE" ] || OUTFILE="microbench-$(date +%Y%m%d-%H%M%S)-$$.csv"
	[ -n "$CPUS" ] || warn "CPU affinity not set (-c); results are for same-session relative comparison only"
	[ -n "$NUMA_NODE" ] || warn "NUMA binding not set (-N); record it manually if the machine is multi-node"
	BENCH_STDERR="$(mktemp)" || die "cannot create temp file"
	trap 'rm -f "$BENCH_STDERR"' EXIT
	# 独占创建输出文件：已存在则拒绝，避免 > 截断旧结果；默认名带 PID 防同秒撞名。
	if ! (set -o noclobber; printf '%s\n' 'bench,round,kind,ns_per_op,duration_s,cores,node,binary,timestamp' >"$OUTFILE") 2>/dev/null; then
		die "refusing to overwrite existing output: $OUTFILE（换一个 -o 或先删除旧文件）"
	fi

	if [ "$DRY_RUN" -eq 1 ]; then
		printf 'csv=%s rounds=%s warmup=%s duration=%s\n' "$OUTFILE" "$ROUNDS" "$WARMUP" "$DURATION"
		local -a cmd
		for b in "${BENCHES[@]}"; do
			cmd=("${PREFIX[@]}" "$BINDIR/bench_kvrocks_$b" -d "$DURATION")
			if [ "${#PREFIX[@]}" -eq 0 ]; then
				printf '%s -d %s\n' "$BINDIR/bench_kvrocks_$b" "$DURATION"
			else
				printf '%s\n' "${cmd[*]}"
			fi
		done
		exit 0
	fi

	print_env_snapshot
	local env_before env_after
	env_before="$(env_fingerprint)"
	printf 'env_before:\n%s\n' "$env_before" >&2

	local total_rounds=$((WARMUP + ROUNDS))
	local round kind out rc ns
	for b in "${BENCHES[@]}"; do
		local values=()
		for ((round = 1; round <= total_rounds; round++)); do
			kind=measure
			[ "$round" -le "$WARMUP" ] && kind=warmup
			out=$(run_bench "$BINDIR/bench_kvrocks_$b")
			rc=$?
			if [ "$rc" -ne 0 ]; then
				printf '%s: FAIL bench=%s round=%d rc=%d\n' "$PROG" "$b" "$round" "$rc" >&2
				tail -n 5 "$BENCH_STDERR" >&2
				exit 3
			fi
			if ! ns=$(parse_ns "$b" "$out"); then
				printf '%s: FAIL bench=%s round=%d: 需要 stdout 上恰好一行 "bench=%s ns_per_op=<正数>"（stderr 不参与解析）\n' "$PROG" "$b" "$round" "$b" >&2
				printf '%s\n' "$out" | tail -n 5 >&2
				tail -n 5 "$BENCH_STDERR" >&2
				exit 3
			fi
			printf '%s,%d,%s,%s,%s,%s,%s,%s,%s\n' \
				"$(csv_field "$b")" "$round" "$(csv_field "$kind")" "$ns" "$DURATION" \
				"$(csv_field "${CPUS:-unbound}")" "$(csv_field "${NUMA_NODE:-unbound}")" \
				"$(csv_field "$BINDIR/bench_kvrocks_$b")" \
				"$(csv_field "$(date '+%Y-%m-%dT%H:%M:%S%z')")" >>"$OUTFILE" || die "cannot write $OUTFILE"
			if [ "$kind" = measure ]; then values+=("$ns"); fi
		done
		print_stats "$b" "${values[@]}"
	done

	print_env_snapshot
	env_after="$(env_fingerprint)"
	printf 'env_after:\n%s\n' "$env_after" >&2
	local drift
	if drift="$(env_drift_reason "$env_before" "$env_after")"; then
		printf '%s: FAIL 环境漂移：%s；本轮数据作废重采\n' "$PROG" "$drift" >&2
		exit 3
	fi

	printf 'csv=%s\n' "$OUTFILE"
}

# 允许 source 本文件做单元测试时不自动执行 main。
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
	main "$@"
fi
