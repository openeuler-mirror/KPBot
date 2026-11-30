#!/usr/bin/env bash
# stage2_cann.sh —— 依据 loaded_libs.txt 收敛：libflat 扁平 + opp 保结构 + 配套 + 空壳骨架
# 用法：SRC_CANN=/path/to/cann B=/path/to/slim_bundle LIST=/tmp/loaded_libs.txt bash stage2_cann.sh
set -uo pipefail

B=${B:?请用 B 指定精简目标树}
B=$(realpath -m -- "$B"); B=${B%/}
SRC_CANN=${SRC_CANN:?请用 SRC_CANN 指定 CANN 源树}
SRC_CANN=$(realpath -e -- "$SRC_CANN" 2>/dev/null) || { echo "FATAL: SRC_CANN 不存在: ${SRC_CANN}"; exit 1; }
SRC_CANN=${SRC_CANN%/}
C93=$(realpath -m -- "${C93:-"$B/cann-9.3.0/cann-9.3.0"}"); C93=${C93%/}
LIST=${LIST:-/tmp/loaded_libs.txt}

[ -s "$LIST" ] || { echo "FATAL: 先跑 capture_maps.sh 生成 $LIST"; exit 1; }
echo "清单: $(wc -l < "$LIST") 个 so"

AARCH="$SRC_CANN/aarch64-linux"
LIB64="$AARCH/lib64"
OPP="$SRC_CANN/opp"
TARGET_LIBFLAT="$C93/aarch64-linux/libflat"
TARGET_LIB64="$C93/aarch64-linux/lib64"

mapfile -t ALL < "$LIST"
libflat_entries=()
lib64_entries=()
opp_entries=()
other_entries=()
for so in "${ALL[@]}"; do
  [ -z "$so" ] && continue
  # 规范化后再分桶；来源于 /proc/PID/maps 的清单天然含大量 SRC_CANN 之外的系统库
  # （ld-linux/libc/libstdc++ 等）与 venv/torch 库，这些不是错误，归入 other 桶。
  # 规范化同时消除 ".."：realpath 后若越出 SRC_CANN 则**不拷贝**（安全），仅记 other。
  if [ ! -e "$so" ]; then
    other_entries+=("$so"); continue
  fi
  rp=$(realpath -e -- "$so" 2>/dev/null) || { other_entries+=("$so"); continue; }
  case "$rp" in
    "$SRC_CANN"/*) : ;;
    *) other_entries+=("$rp"); continue ;;
  esac
  [ -f "$rp" ] || { other_entries+=("$rp"); continue; }
  case "$rp" in
    "$OPP"/*) opp_entries+=("$rp") ;;
    "$LIB64"/*) lib64_entries+=("$rp") ;;
    "$AARCH"/*) libflat_entries+=("$rp") ;;
    *) other_entries+=("$rp") ;;
  esac
done

echo "== [1] libflat 扁平（按 soname 搜索的 aarch64-linux 库）=="
mkdir -p "$TARGET_LIBFLAT"
# lib64 的库也进 libflat（soname 搜索），但目录侧用符号链接，避免双份落盘。
for so in "${libflat_entries[@]}" "${lib64_entries[@]}"; do
  dest="$TARGET_LIBFLAT/$(basename "$so")"
  if [ -e "$dest" ]; then
    # 同名库来自不同目录：内容相同可去重，内容不同必须显式失败，避免后 copy 静默覆盖。
    cmp -s "$so" "$dest" || {
      echo "FATAL: libflat 同名不同内容冲突: $dest <- $so" >&2
      exit 1
    }
  else
    cp -Lf "$so" "$dest" || { echo "FATAL: 拷贝失败 $so"; exit 1; }
  fi
done
echo "libflat: $(find "$TARGET_LIBFLAT" -maxdepth 1 -name '*.so*' | wc -l) 个, $(du -sm "$TARGET_LIBFLAT" | cut -f1)MB"

if [ ${#lib64_entries[@]} -gt 0 ]; then
  mkdir -p "$TARGET_LIB64"
  for so in "${lib64_entries[@]}"; do
    base=$(basename "$so")
    ln -sfn "../libflat/$base" "$TARGET_LIB64/$base" \
      || { echo "FATAL: 建立 lib64 链接失败 $so"; exit 1; }
  done
  echo "lib64: ${#lib64_entries[@]} 个符号链接 → ../libflat（不双份落盘）"
fi

echo "== [2] opp 保结构（按路径 dlopen 的算子，层级不能动）=="
for so in "${opp_entries[@]}"; do
  rel=${so#"$SRC_CANN"/}
  dest="$C93/$rel"
  destdir=$(dirname "$dest")
  mkdir -p "$destdir"
  # 目标父目录必须解析到 $C93 之内，防止清单里的残留路径分量越界写文件。
  rd=$(realpath -m -- "$destdir")
  case "$rd" in
    "$C93"/*) : ;;
    *) echo "FATAL: opp 目标越出包树: $dest -> $rd" >&2; exit 1 ;;
  esac
  cp -Lf "$so" "$dest" || { echo "FATAL: opp 拷贝失败 $so"; exit 1; }
done
echo "opp: $(du -sm "$C93/opp" 2>/dev/null | cut -f1)MB"

echo "== [3] 配套（编译期/绝对路径引用）=="
rsync -a "$SRC_CANN/aarch64-linux/bin/" "$C93/aarch64-linux/bin/" || { echo "FATAL: rsync bin 失败"; exit 1; }
rsync -a "$SRC_CANN/tools/" "$C93/tools/" || { echo "FATAL: rsync tools 失败"; exit 1; }

echo "== [3.1] 清单对账 =="
echo "total=${#ALL[@]} libflat=${#libflat_entries[@]} lib64=${#lib64_entries[@]} opp=${#opp_entries[@]} other=${#other_entries[@]}"
if [ ${#other_entries[@]} -gt 0 ]; then
  echo "WARN: ${#other_entries[@]} 个条目未落入 libflat/lib64/opp 桶（未静默丢弃）："
  printf '  %s\n' "${other_entries[@]}" | head -10
fi

echo "== [4] 空壳骨架（保路径删内容）=="
for d in share runtime python compiler pkg_inc include devlib conf lib64; do mkdir -p "$C93/$d"; done
cp -a "$SRC_CANN/share/info" "$C93/share/" 2>/dev/null || true   # version.info 元数据

echo "== [5] md5 校验（清单驱动，覆盖全部实际热库）=="
# 按实际清单逐项比对 libflat 目标与源树同名文件的 md5，而不是硬编码 7 个库名：
#  - 源侧不存在（版本差异/已删除）→ SKIP（不误杀合法精简结果）
#  - 源存在但目标缺失 → MISS（真实失败）
#  - md5 不一致 → DIFF（真实失败）
fail=0
miss=0
checked=0
for so in "${libflat_entries[@]}" "${lib64_entries[@]}"; do
  base=$(basename "$so")
  dest="$TARGET_LIBFLAT/$base"
  m1=$(md5sum "$dest" 2>/dev/null | cut -d' ' -f1)
  m2=$(md5sum "$so" 2>/dev/null | cut -d' ' -f1)
  if [ -z "$m2" ]; then
    echo "SKIP  $base（源侧已不存在，跳过）"; continue
  fi
  if [ -z "$m1" ]; then
    echo "MISS  $base（源存在但目标缺失）"; miss=$((miss + 1)); continue
  fi
  checked=$((checked + 1))
  if [ "$m1" != "$m2" ]; then
    echo "DIFF  $base !!"; fail=$((fail + 1))
  fi
done
# 可选抽样：MD5_SPOT="liba.so libb.so" 覆盖默认空名单（不再硬编码）。
for lib in ${MD5_SPOT:-}; do
  m1=$(md5sum "$TARGET_LIBFLAT/$lib" 2>/dev/null | cut -d' ' -f1)
  m2=$(md5sum "$LIB64/$lib" 2>/dev/null | cut -d' ' -f1)
  [ -z "$m2" ] && m2=$(md5sum "$AARCH/lib/$lib" 2>/dev/null | cut -d' ' -f1)
  [ -z "$m2" ] && { echo "SKIP  $lib（源侧不存在）"; continue; }
  [ -z "$m1" ] && { echo "MISS  $lib（源存在但目标缺失）"; miss=$((miss + 1)); continue; }
  checked=$((checked + 1))
  [ "$m1" = "$m2" ] || { echo "DIFF  $lib !!"; fail=$((fail + 1)); }
done
echo "md5 校验: checked=${checked} DIFF=${fail} MISS=${miss}"
if [ ${fail} -gt 0 ] || [ ${miss} -gt 0 ]; then
  echo "FATAL: md5 校验未通过（DIFF=${fail} MISS=${miss}）"
  exit 1
fi

echo "== [6] 断链检查 =="
bad=$(find "$C93" -xtype l 2>/dev/null | head -3)
if [ -n "$bad" ]; then echo "断链: $bad"; exit 1; fi
echo "(无断链)"
echo STAGE2_DONE
