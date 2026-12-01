#!/usr/bin/env bash
# build_helpers.sh — build the two helper shared objects from source.
#
#   bash build_helpers.sh                 # build libstart_stop.so only
#   bash build_helpers.sh --client        # also build libroi_classify.so (needs DR)
#
# PREFERRED PATH: copy the field-proven libroi_classify.so + libstart_stop.so
# from the internal build. Only build here if they are unavailable.
#
# Env:
#   CC          compiler        (default: gcc)
#   OUT_DIR     output dir      (default: ../build, i.e. <skill>/build)
#   DR_ROOT     DynamoRIO source/build root (required for --client)
#   DR_INCLUDE  extra -I flags to append (optional)
set -euo pipefail

SDIR="$(cd "$(dirname "$0")" && pwd)"
OUT="${OUT_DIR:-$SDIR/../build}"
CC="${CC:-gcc}"
mkdir -p "$OUT"

echo "[build] CC=$CC OUT=$OUT"
# libstart_stop.so 封装 libdynamorio.so 导出的 dr_app_*。它必须满足二者之一：
#   (a) 链接 libdynamorio（产生 DT_NEEDED，dlopen 时由 loader 解析）；或
#   (b) 由 dr_capture_hook.py 先用 RTLD_GLOBAL 预加载 libdynamorio.so。
# LD_LIBRARY_PATH 只影响 DT_NEEDED/dlopen-by-name 的搜索，不能把未链接的库注入全局
# 作用域。DR_ROOT 可用时这里直接链接，最稳。
DR_LINK=""
if [ -n "${DR_ROOT:-}" ]; then
  for d in "$DR_ROOT/build/lib64/release" "$DR_ROOT/build/lib/release"; do
    if [ -d "$d" ] && [ -e "$d/libdynamorio.so" ]; then
      DR_LINK="-L$d -Wl,-rpath,$d -ldynamorio"
      break
    fi
  done
  if [ -z "$DR_LINK" ]; then
    echo "[build] WARN: DR_ROOT 下未找到 libdynamorio.so，改为不链接（Python 侧 RTLD_GLOBAL 预加载）" >&2
  fi
else
  echo "[build] WARN: 未设 DR_ROOT，libstart_stop.so 的 dr_app_* 保持未定义；加载时依赖 dr_capture_hook.py 预加载 libdynamorio.so（LD_LIBRARY_PATH 需含 DR lib 目录）" >&2
fi
# shellcheck disable=SC2086
"$CC" -shared -fPIC -O2 $DR_LINK -o "$OUT/libstart_stop.so" "$SDIR/libstart_stop.c"
echo "[build] $OUT/libstart_stop.so"

# 自检：DR_ROOT 提供时必须真的有 DT_NEEDED(libdynamorio)，否则兜底路径会在 dlopen 时失败。
if command -v readelf >/dev/null 2>&1; then
  if readelf -d "$OUT/libstart_stop.so" 2>/dev/null | grep -q 'libdynamorio'; then
    echo "[build] libstart_stop.so linked to libdynamorio (DT_NEEDED)"
  elif [ -n "$DR_LINK" ]; then
    echo "[build] FATAL: DR_ROOT 已提供但 libstart_stop.so 仍无 DT_NEEDED(libdynamorio)" >&2
    exit 1
  else
    echo "[build] NOTE: libstart_stop.so 未链接 libdynamorio，加载时由 dr_capture_hook.py RTLD_GLOBAL 预加载" >&2
  fi
fi

# Marker encodings must match the client; warn if tooling is available.
if command -v objdump >/dev/null 2>&1; then
  if objdump -d "$OUT/libstart_stop.so" 2>/dev/null | grep -qi 'aa040084'; then
    echo "[build] marker 0xAA040084 present"
  else
    echo "[build] WARN: marker 0xAA040084 not found in disassembly" >&2
  fi
fi

if [ "${1:-}" = "--client" ]; then
  : "${DR_ROOT:?set DR_ROOT to the DynamoRIO source/build root for --client}"
  INC=""
  for d in \
      "$DR_ROOT/ext/include" \
      "$DR_ROOT/build/include" \
      "$DR_ROOT/core/lib/include" \
      "$DR_ROOT/ext/drmgr" \
      "$DR_ROOT/ext/drreg" \
      "$DR_ROOT/core" ; do
    [ -d "$d" ] && INC="$INC -I$d"
  done
  INC="$INC ${DR_INCLUDE:-}"
  # shellcheck disable=SC2086
  "$CC" -shared -fPIC -O2 -DLINUX -DARM_64 -DUNIX $INC \
      -o "$OUT/libroi_classify.so" "$SDIR/roi_classify_client.c"
  echo "[build] $OUT/libroi_classify.so (REFERENCE build; verify bb events with a probe)"
fi

echo "[build] done"
