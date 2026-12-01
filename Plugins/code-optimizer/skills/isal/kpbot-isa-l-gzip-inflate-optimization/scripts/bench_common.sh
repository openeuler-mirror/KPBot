#!/usr/bin/env bash
# Shared helpers for the two igzip inflate benchmark drivers of this skill:
# bench_inflate_ab.sh and bench_inflate_multistream.sh `source` this file.
# It is a library, not a program: do not run it on its own.
#
# Provided: die, need_value, find_igzip_perf, find_lib, libisal_loaded,
# check_arm, check_igzip_args, hash_stream, check_compressed_stream,
# cpu_in_list, check_cores. `need_value` calls the driver's own `usage`.
# The driver runs under `set -euo pipefail`.

die() {
  echo "ERROR: $*" >&2
  exit 3
}

need_value() {
  if [ "$#" -lt 2 ]; then
    echo "ERROR: option $1 requires a value" >&2
    usage >&2
    exit 2
  fi
}

find_igzip_perf() {
  local d="$1"
  local b
  for b in "$d/igzip/.libs/igzip_perf" "$d/igzip/igzip_perf" "$d/bin/igzip_perf" "$d/igzip_perf"; do
    [ -x "$b" ] && { printf '%s\n' "$b"; return 0; }
  done
  return 1
}

find_lib() {
  local d="$1"
  local c
  for c in "$d/.libs" "$d/lib" "$d/lib64" "$d"; do
    compgen -G "$c/libisal.so*" >/dev/null 2>&1 && { printf '%s\n' "$c"; return 0; }
  done
  return 1
}

libisal_loaded() {
  # Print the canonical path of the libisal that $1 loads with LD_LIBRARY_PATH=$2,
  # or nothing when ldd cannot tell.
  local p
  p="$(LD_LIBRARY_PATH="$2${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" ldd "$1" 2>/dev/null | awk '/libisal/{print $3; exit}')"
  if [ -n "$p" ] && [ "$p" != "not found" ] && [ -e "$p" ]; then
    readlink -f "$p"
  fi
  return 0
}

check_arm() {
  # check_arm NAME LIBDIR LOADED: the arm must load the library that LIBDIR
  # provides. A DT_RPATH entry can override LD_LIBRARY_PATH and send an arm to
  # some other build; that would make the A/B test the wrong code.
  if [ -z "$3" ]; then
    die "cannot tell which libisal the $1 arm loads (ldd printed no libisal line for its binary)"
  fi
  case "$3" in
    "$(readlink -f "$2")"/*) ;;
    *) die "$1 arm would load $3, which is not under $2 (DT_RPATH/RUNPATH or a stale link?)" ;;
  esac
}

check_igzip_args() {
  # igzip_perf prints one rate line per (compression level, inflate mode), and
  # the drivers record exactly one rate per run. So require exactly one inflate
  # mode (-t/-s/-u) and at most one level (-l/-f/-z). Short options may be
  # clustered ("-ts" counts as two modes, "-tl1" as one mode and one level).
  # Any "-x..." token is inspected letter by letter; option values ("1", "0")
  # do not start with "-" and are skipped.
  #
  # -i, -o and -c are refused: the script sets -i itself and -o to keep the
  # compressed stream, and -c replaces the "MB/s" figures the script reads
  # with cycles/byte, so every run would come out NA.
  local n_mode=0 n_level=0 arg letters
  for arg in "$@"; do
    case "$arg" in
      --*|-) continue ;;
      -[!-]*)
        letters="${arg#-}"
        case "$letters" in
          *i*) die "--igzip-args must not contain -i; the script sets -i <duration>" ;;
          *o*) die "--igzip-args must not contain -o; the script sets -o <file> to keep the compressed stream" ;;
          *c*) die "--igzip-args must not contain -c; it makes igzip_perf print cycles/byte instead of MB/s, so no rate could be read" ;;
        esac
        n_mode=$((n_mode + $(printf '%s' "$letters" | tr -cd 'tsu' | wc -c)))
        n_level=$((n_level + $(printf '%s' "$letters" | tr -cd 'lfz' | wc -c)))
        ;;
    esac
  done
  if [ "$n_mode" -ne 1 ]; then
    die "--igzip-args: use exactly one inflate mode (-t/-s/-u), found $n_mode; each mode prints its own rate line and only one is recorded per run"
  fi
  if [ "$n_level" -gt 1 ]; then
    die "--igzip-args: use at most one compression level (-l/-f/-z), found $n_level; each level prints its own rate line and only one is recorded per run"
  fi
}

hash_stream() {
  # Print a hash of file $1 (sha256 when available). Returns 1 if it cannot.
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" 2>/dev/null | awk '{print $1}'
  else
    cksum "$1" 2>/dev/null | awk '{print $1"-"$2}'
  fi
}

check_compressed_stream() {
  # check_compressed_stream RAWLOG FILECOL HASHCOL
  # Each arm compresses the input with its own build before inflating it. If
  # the two builds produced different compressed bytes, they inflated different
  # data and the ratio says nothing about inflate. So every row of one input
  # file must carry one and the same hash. Rows with hash NA are ignored: a
  # successful run that wrote no stream is already rejected by the driver.
  local bad f
  bad="$(awk -F'\t' -v fc="$2" -v hc="$3" '$1 !~ /^#/ && $hc != "NA" {
      if (!($fc in h)) h[$fc] = $hc
      else if (h[$fc] != $hc) bad[$fc] = 1
    } END { for (f in bad) print f }' "$1")"
  if [ -n "$bad" ]; then
    echo "ERROR: baseline and candidate produced different compressed bytes, so they inflated different data:" >&2
    while IFS= read -r f; do
      if [ -n "$f" ]; then
        echo "         $f" >&2
      fi
    done <<< "$bad"
    exit 4
  fi
}

cpu_in_list() {
  # Is CPU $1 in a cpulist such as "0-3,8,10-19" ($2)?
  local part
  local -a ranges
  IFS=, read -r -a ranges <<< "$2"
  for part in "${ranges[@]}"; do
    case "$part" in
      "$1") return 0 ;;
      *-*)
        if [ "$1" -ge "${part%-*}" ] && [ "$1" -le "${part#*-}" ]; then
          return 0
        fi
        ;;
    esac
  done
  return 1
}

check_cores() {
  # Validate the CPU list used for one-stream-per-core pinning. Every CPU must
  # exist, be listed once, lie inside this process's affinity mask, and no two
  # may be SMT siblings of one physical core; otherwise "N streams" would
  # quietly mean fewer cores. SYS_CPU_ROOT and CPU_AFFINITY_LIST override the
  # sysfs path and the affinity list (as printed by `taskset -pc $$`), for
  # testing on hosts without /sys.
  local root affinity c pkg core key
  local seen_cpu=" " seen_core=" "
  if [ "$#" -eq 0 ]; then
    die "--cores is empty"
  fi
  root="${SYS_CPU_ROOT:-/sys/devices/system/cpu}"
  affinity="${CPU_AFFINITY_LIST:-$(taskset -pc $$ 2>/dev/null | sed -n 's/.*: //p')}"
  for c in "$@"; do
    case "$c" in ''|*[!0-9]*) die "--cores contains non-integer: $c" ;; esac
    if [ ! -d "$root/cpu$c" ]; then
      die "CPU $c not present"
    fi
    case "$seen_cpu" in
      *" $c "*) die "--cores lists CPU $c more than once" ;;
    esac
    seen_cpu="$seen_cpu$c "
    if [ -n "$affinity" ] && ! cpu_in_list "$c" "$affinity"; then
      die "CPU $c is outside the affinity mask of this process ($affinity); start inside the allowed cpuset or drop that CPU"
    fi
    pkg="$(cat "$root/cpu$c/topology/physical_package_id" 2>/dev/null || echo "?")"
    core="$(cat "$root/cpu$c/topology/core_id" 2>/dev/null || echo "?")"
    if [ "$pkg" != "?" ] && [ "$core" != "?" ]; then
      key="$pkg:$core"
      case "$seen_core" in
        *" $key "*) die "--cores lists CPU $c together with another CPU of physical core $key (SMT siblings); use one CPU per physical core" ;;
      esac
      seen_core="$seen_core$key "
    fi
  done
}
