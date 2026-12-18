#!/usr/bin/env bash
# stage3_misc.sh —— env_src / cann-9.1.0 / model 元数据 / root_cache
# 用法：B=... VLLM_SRC=... VLLM_ASC_SRC=... CANN910=... TRITON_CACHE=... MODEL_SRC=... bash stage3_misc.sh
set -uo pipefail

B=${B:?请设置 B}
CANN910=${CANN910:-/path/to/cann-9.1.0}
VLLM_SRC=${VLLM_SRC:-/path/to/vllm}
VLLM_ASC_SRC=${VLLM_ASC_SRC:-/path/to/vllm-ascend}
TRITON_CACHE=${TRITON_CACHE:?请用 TRITON_CACHE 指定一次成功运行后的 triton 缓存目录}
MODEL_SRC=${MODEL_SRC:?请设置 MODEL_SRC}

[ -d "$VLLM_SRC" ]     || { echo "FATAL: VLLM_SRC 不存在: $VLLM_SRC"; exit 1; }
[ -d "$VLLM_ASC_SRC" ] || { echo "FATAL: VLLM_ASC_SRC 不存在: $VLLM_ASC_SRC"; exit 1; }
[ -f "$CANN910/python/site-packages/acl.so" ] || { echo "FATAL: acl.so 不存在: $CANN910/python/site-packages/acl.so"; exit 1; }
[ -d "$TRITON_CACHE" ] || { echo "FATAL: TRITON_CACHE 不存在: $TRITON_CACHE"; exit 1; }
[ -d "$MODEL_SRC" ]    || { echo "FATAL: MODEL_SRC 不存在: $MODEL_SRC"; exit 1; }

echo "== [1] env_src（editable 源码承接，去 .git/tests）=="
mkdir -p "$B/env_src"
# env_src 必须落在目标树内，且不能被软链接带出树外（否则 --delete 会清理链接目标）。
B_REAL=$(realpath -m "$B")
ENVSRC_REAL=$(realpath -m "$B/env_src")
case "$ENVSRC_REAL" in
  "$B_REAL"/*) ;;
  *) echo "FATAL: env_src 越出目标树: $ENVSRC_REAL" >&2; exit 1 ;;
esac
marker="$B/env_src/.kptools-env-src-managed"
# vllm 与 vllm-ascend 两个目录都要做“无标记非空目录拒绝清理”与软链接检查。
for sub in vllm vllm-ascend; do
  d="$B/env_src/$sub"
  if [ -L "$d" ]; then
    echo "FATAL: $d 是软链接，拒绝 --delete 到链接目标" >&2; exit 1
  fi
  if [ -d "$d" ] && [ -n "$(ls -A "$d" 2>/dev/null)" ] && [ ! -f "$marker" ]; then
    echo "FATAL: $d 已存在且无本工具标记，拒绝 --delete 清理；确认可覆盖后手动删除或补标记" >&2
    exit 1
  fi
done
: > "$marker"
mkdir -p "$B/env_src/vllm" "$B/env_src/vllm-ascend"
# --delete --delete-excluded：复用 B 时清掉源树已删除/被排除的旧模块，避免 finder 加载陈旧代码。
rsync -a --delete --delete-excluded --exclude '.git' --exclude 'tests' --exclude 'test' \
      "$VLLM_SRC/"     "$B/env_src/vllm/" \
  || { echo "FATAL: rsync VLLM_SRC 失败"; exit 1; }
rsync -a --delete --delete-excluded --exclude '.git' --exclude 'tests' \
      "$VLLM_ASC_SRC/" "$B/env_src/vllm-ascend/" \
  || { echo "FATAL: rsync VLLM_ASC_SRC 失败"; exit 1; }
# 不可删：vllm_ascend/_cann_ops_custom/（运行时按路径 dlopen 的 vendored 自定义算子库，均需保留）

echo "== [2] cann-9.1.0（只留 acl.so）=="
mkdir -p "$B/cann-9.1.0/cann-9.1.0/python/site-packages"
cp -f "$CANN910/python/site-packages/acl.so" "$B/cann-9.1.0/cann-9.1.0/python/site-packages/" \
  || { echo "FATAL: 拷贝 acl.so 失败"; exit 1; }

echo "== [3] model 元数据（仅元数据，不要权重；解析缓存快照软链接）=="
MODEL_DST="$B/model/$(basename "$MODEL_SRC")"
mkdir -p "$MODEL_DST"
# -L：缓存快照里 config/tokenizer 常是指向 blob 的符号链接，必须复制实体，离开源机后可解析。
rsync -aL --exclude '*.safetensors' --exclude '*.bin' --exclude '*.pt' \
      "$MODEL_SRC/" "$MODEL_DST/" \
  || { echo "FATAL: rsync MODEL_SRC 失败"; exit 1; }
if find "$MODEL_DST" -xtype l -print -quit 2>/dev/null | grep -q .; then
  echo "FATAL: 目标 model 目录仍有断链" >&2; exit 1
fi

echo "== [4] root_cache（以一次成功运行后的 TRITON_CACHE 为准）=="
mkdir -p "$B/root_cache"
B_REAL=$(realpath -m "$B")
ROOT_REAL=$(realpath -m "$B/root_cache")
case "$ROOT_REAL" in
  "$B_REAL"/*) ;;
  *) echo "FATAL: root_cache 越出目标树: $ROOT_REAL" >&2; exit 1 ;;
esac
if [ -L "$B/root_cache/triton" ]; then
  echo "FATAL: $B/root_cache/triton 是软链接，拒绝 --delete 到链接目标" >&2; exit 1
fi
mkdir -p "$B/root_cache/triton"
TRITON_REAL=$(realpath -m "$B/root_cache/triton")
case "$TRITON_REAL" in
  "$ROOT_REAL"/*) ;;
  *) echo "FATAL: root_cache/triton 越界: $TRITON_REAL" >&2; exit 1 ;;
esac
rsync -a --delete --exclude 'lock' "$TRITON_CACHE/" "$B/root_cache/triton/" \
  || { echo "FATAL: rsync TRITON_CACHE 失败"; exit 1; }
src_cache="$TRITON_CACHE/cache"
[ -d "$src_cache" ] || src_cache="$TRITON_CACHE"
dst_cache="$B/root_cache/triton/cache"
[ -d "$dst_cache" ] || dst_cache="$B/root_cache/triton"
src_keys=$(ls "$src_cache" 2>/dev/null | grep -av '^lock$' | wc -l)
dst_keys=$(ls "$dst_cache" 2>/dev/null | grep -av '^lock$' | wc -l)
echo "root_cache 条目: 源=$src_keys 目标=$dst_keys"
[ "$src_keys" -gt 0 ] || { echo "FATAL: 源 TRITON_CACHE 为空，无法作为验收基准"; exit 1; }
[ "$src_keys" -eq "$dst_keys" ] || { echo "FATAL: root_cache 条目数与源不一致"; exit 1; }

echo "== [5] 验收 =="
src_ops=$(find "$VLLM_ASC_SRC" -path '*_cann_ops_custom*' -name '*.so' 2>/dev/null | wc -l)
dst_ops=$(find "$B/env_src/vllm-ascend" -path '*_cann_ops_custom*' -name '*.so' 2>/dev/null | wc -l)
echo "_cann_ops_custom so: 源=$src_ops 目标=$dst_ops"
[ "$src_ops" -eq "$dst_ops" ] || { echo "FATAL: _cann_ops_custom so 数量不一致"; exit 1; }
[ -f "$B/cann-9.1.0/cann-9.1.0/python/site-packages/acl.so" ] \
  || { echo "FATAL: 目标树缺少 acl.so"; exit 1; }
if find "$B/env_src" \( -name .git -o -name tests -o -name test \) -print -quit 2>/dev/null | grep -q .; then
  echo "FATAL: env_src 仍有 .git/tests 残留"; exit 1
fi
echo STAGE3_DONE
