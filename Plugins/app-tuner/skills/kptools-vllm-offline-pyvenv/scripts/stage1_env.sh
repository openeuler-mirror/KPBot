#!/usr/bin/env bash
# stage1_env.sh —— Python 环境精简（conda-pack venv + 删包 + 包内裁剪 + finder 重定向）
# 用法：B=/path/to/slim_bundle M=/path/to/conda/env VLLM_SRC=... VLLM_ASC_SRC=... bash stage1_env.sh
set -uo pipefail

B=${B:?请用 B 指定精简目标树}
M=${M:-/path/to/conda/env}
VLLM_SRC=${VLLM_SRC:-/path/to/vllm}
VLLM_ASC_SRC=${VLLM_ASC_SRC:-/path/to/vllm-ascend}
PYVER=${PYVER:-}
DROP_PKGS=${DROP_PKGS:-"pip cmake llvmlite numba nvidia openai openai_harmony pandas"}
APP_PROC_PATTERN=${APP_PROC_PATTERN:-}

if [ -n "$APP_PROC_PATTERN" ]; then
  pgrep -f "$APP_PROC_PATTERN" >/dev/null 2>&1 && { echo "FATAL: 有基准在跑（匹配 $APP_PROC_PATTERN）"; exit 1; }
else
  echo "WARN: 未设置 APP_PROC_PATTERN，跳过'基准是否在跑'检查"
fi
[ -x "$M/bin/python3" ] || { echo "FATAL: 母环境不在: $M"; exit 1; }

echo "== [1] conda-pack 化（目标机无需 conda）=="
# 需要 conda-pack >= 0.7（提供 --ignore-editable-packages）。母环境含 vllm 的 editable
# 安装，默认 conda pack 会因 editable 包直接失败；这里显式忽略，finder 由本脚本重定向。
PACK_ARCHIVE=$(mktemp "${TMPDIR:-/tmp}/env_pack.XXXXXX.tar.gz") || exit 1
rm -f "$PACK_ARCHIVE"
NEW="$B/venv.new.$$"
OLD="$B/venv.prev.$$"
VENV_REPLACED=0
STAGE1_OK=0
rollback_venv() {
  # 仅在已替换新 venv（或旧 venv 已挪走且目标缺失）时回滚，避免误删未动过的原环境。
  if [ "${VENV_REPLACED:-0}" -eq 1 ] || { [ -d "$OLD" ] && [ ! -d "$B/venv" ]; }; then
    rm -rf "$B/venv"
    [ -d "$OLD" ] && mv "$OLD" "$B/venv"
    VENV_REPLACED=0
  fi
}
# 任意失败路径统一回滚并清理临时/全量备份，避免半新半旧与 venv.prev.<pid> 残留。
cleanup() {
  rm -f "$PACK_ARCHIVE"
  rm -rf "$NEW"
  if [ "${STAGE1_OK:-0}" -ne 1 ]; then
    rollback_venv
    [ -d "$OLD" ] && rm -rf "$OLD"
  fi
}
trap cleanup EXIT
rm -rf "$NEW"
mkdir -p "$NEW"
conda pack -p "$M" --ignore-editable-packages -o "$PACK_ARCHIVE" \
  || { echo "FATAL: conda pack 失败（M=$M；需 conda-pack>=0.7 支持 --ignore-editable-packages）"; exit 1; }
tar -xzf "$PACK_ARCHIVE" -C "$NEW" || { echo "FATAL: 解包 conda-pack 归档失败"; exit 1; }
# conda-pack 把原前缀写成占位符，conda-unpack 以自身所在目录推导环境前缀
# （prefix = dirname(dirname(realpath(__file__)))）。因此必须先把解包目录移动到
# 最终位置 $B/venv（前缀 = $B/venv），再执行 conda-unpack，否则 bin/ 脚本 shebang
# 与 conda-meta 的 prefix 会写成临时目录 $B/venv.new.<pid>，rename 后全部失效。
[ -x "$NEW/bin/conda-unpack" ] || { echo "FATAL: 缺少 $NEW/bin/conda-unpack"; exit 1; }
# 新环境就位后才替换旧 venv；旧环境保留为 $OLD 直到 STAGE1_DONE，便于回滚。
if [ -d "$B/venv" ]; then
  rm -rf "$OLD"
  mv "$B/venv" "$OLD" || { echo "FATAL: 备份旧 venv 失败"; exit 1; }
fi
mv "$NEW" "$B/venv" || { echo "FATAL: 替换 venv 失败"; exit 1; }
VENV_REPLACED=1
"$B/venv/bin/conda-unpack" || { echo "FATAL: conda-unpack 失败（前缀未修正）"; exit 1; }
"$B/venv/bin/python3" --version || { echo "FATAL: 解包后的 python 不可用"; exit 1; }
# 恢复/替换完成，后续步骤作用在新 venv 上；成功后删除旧环境。
rm -f "$PACK_ARCHIVE"
PYVER=${PYVER:-$("$B/venv/bin/python3" -c 'import sys; print("%d.%d" % sys.version_info[:2])')}
echo "venv python: $("$B/venv/bin/python3" --version 2>&1)，site-packages python${PYVER}"

echo "== [2] 删整包（按 import 闭包，实绩 267->259 项）=="
# PYVER/DROP_PKGS 会直接拼进 rm -rf 目标，先做白名单校验，拒绝 ../ 等越界删除向量。
case "$PYVER" in
  ''|*[!0-9.]*|*.*.*|.*|*.) echo "FATAL: 非法 PYVER: '$PYVER'（仅允许 X.Y）"; exit 1 ;;
esac
for p in $DROP_PKGS; do
  case "$p" in
    ''|*[!A-Za-z0-9_.+-]*) echo "FATAL: 非法 DROP_PKGS 项: '$p'（禁止路径分隔符/..）"; exit 1 ;;
  esac
done
SP="$B/venv/lib/python${PYVER}/site-packages"
SP_REAL=$(realpath -m "$SP")
VENV_REAL=$(realpath -m "$B/venv")
case "$SP_REAL" in
  "$VENV_REAL"/*) ;;
  *) echo "FATAL: site-packages 越出 venv: $SP_REAL" >&2; exit 1 ;;
esac
for p in $DROP_PKGS; do
  rm -rf "$SP/$p" "$SP/"${p}-*.dist-info
done

echo "== [3] 包内裁剪 =="
find "$SP" -maxdepth 3 -type d \( -name tests -o -name test \) -exec rm -rf {} + 2>/dev/null || true
find "$SP" -maxdepth 3 -type d -name cmake -exec rm -rf {} + 2>/dev/null || true
find "$SP" -name '*.a' -not -path '*/torch/*' -not -path '*/torch_npu/*' -delete 2>/dev/null || true

echo "== [4] finder 重定向（两个都要改）=="
sed -i "s|$VLLM_ASC_SRC|$B/env_src/vllm-ascend|g" "$SP"/__editable___vllm_ascend_*_finder.py
sed -i "s|$VLLM_SRC|$B/env_src/vllm|g"           "$SP"/__editable___vllm_*_empty_finder.py
grep -a -m1 'MAPPING: dict' "$SP"/__editable__*finder.py
echo "== [4.1] finder 映射与导入校验 =="
for pat in "$SP"/__editable___vllm_ascend_*_finder.py "$SP"/__editable___vllm_*_empty_finder.py; do
  [ -e "$pat" ] || { echo "FATAL: 缺少 finder: $pat"; exit 1; }
  grep -aq "$B/env_src" "$pat" || { echo "FATAL: finder 未指向 $B/env_src: $pat"; exit 1; }
done
if [ -d "$B/env_src/vllm" ] && [ -d "$B/env_src/vllm-ascend" ]; then
  # 门禁必须真实验证 finder：**不带 PYTHONPATH**（否则路径查找会绕过 .pth finder），
  # 且校验 __file__ 落在 $B/env_src 下。区分三类：ImportError=缺件(FATAL)；
  # 无 CANN 的 torch_npu RuntimeError=预期 WARN；其余异常/非 0 退出=真实故障(FATAL)。
  B_ENV_SRC="$B/env_src" PYTHONPATH= "$B/venv/bin/python3" - <<'PYEOF'
import os
import sys

want = os.path.realpath(os.environ["B_ENV_SRC"])

def fail(code, msg):
    print(msg)
    sys.exit(code)

try:
    import vllm
    import vllm_ascend
except ImportError as e:
    fail(3, "IMPORT_MISSING %r" % (e,))
except RuntimeError as e:
    s = str(e)
    if "torch_npu" in s or "CANN" in s or "ASCEND" in s.upper():
        print("IMPORT_WARN (无 CANN 的 torch_npu RuntimeError，预期)", repr(e))
        sys.exit(0)
    fail(4, "IMPORT_UNEXPECTED_RUNTIME %r" % (e,))
except Exception as e:
    fail(4, "IMPORT_UNEXPECTED %s: %r" % (type(e).__name__, e))
for mod in (vllm, vllm_ascend):
    path = os.path.realpath(getattr(mod, "__file__", "") or "")
    if not path.startswith(want + os.sep):
        fail(4, "IMPORT_OUTSIDE_ENV_SRC %s -> %s" % (mod.__name__, path))
print("IMPORT_OK", vllm.__file__, vllm_ascend.__file__)
PYEOF
  import_rc=$?
  if [ ${import_rc} -eq 3 ]; then
    echo "FATAL: 解包后 vllm/vllm_ascend 导入缺失（ImportError）——回滚 venv"
    exit 1
  elif [ ${import_rc} -ne 0 ]; then
    echo "FATAL: 解包后导入校验异常（rc=${import_rc}，见上方 IMPORT_UNEXPECTED/OUTSIDE）——回滚 venv"
    exit 1
  fi
else
  echo "FATAL: env_src 尚未生成（$B/env_src/{vllm,vllm-ascend}）——必须先执行配套 skill kptools-vllm-offline-env-src（stage3_misc.sh，同批 PR #551），否则 finder 指向空目录"
  exit 1
fi

echo "== [5] 泄漏终检（应无输出）=="
shopt -s nullglob
leak_files=("$SP"/__editable__* "$SP"/*.pth)
shopt -u nullglob
if [ ${#leak_files[@]} -eq 0 ]; then
  echo "WARN: 未找到 __editable__* / *.pth，泄漏检查无输入"
else
  leak_err=$(mktemp)
  leak_out=$(grep -al "$VLLM_ASC_SRC\|$VLLM_SRC\|$M" "${leak_files[@]}" 2>"$leak_err")
  rc=$?
  if [ ${rc} -eq 0 ]; then
    echo "$leak_out"
    rm -f "$leak_err"
    echo "FATAL: 仍有外部绝对路径残留"
    exit 1
  elif [ ${rc} -eq 1 ]; then
    rm -f "$leak_err"
    echo "(无泄漏)"
  else
    echo "FATAL: 泄漏检查失败: $(cat "$leak_err")"
    rm -f "$leak_err"
    exit 1
  fi
fi
# bin/ shebang 与 conda-meta/*.json 的 prefix 必须指向 $B/venv（conda-unpack 顺序正确）。
# 若误在临时目录执行 conda-unpack，这里会命中 $B/venv.new.<pid> / $B/venv.prev.<pid>。
bad_prefix=$(grep -rIl "$B/venv\.new\.\|$B/venv\.prev\.\|$M/" "$B/venv/bin" "$B/venv/conda-meta" 2>/dev/null)
if [ -n "$bad_prefix" ]; then
  echo "$bad_prefix"
  echo "FATAL: venv bin/ 或 conda-meta/ 前缀错位（conda-unpack 未在最终目录执行）"
  exit 1
fi
STAGE1_OK=1
rm -rf "$OLD"
echo STAGE1_DONE
