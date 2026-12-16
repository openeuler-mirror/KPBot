#!/usr/bin/env bash

# detect_isa_features.sh --target 自测。
# 覆盖：目标平台能力矩阵定位（同级安装布局 / 源码树布局）、各平台能力位、--require 退出码、
# 未知平台报错，以及能力矩阵缺失时的显式报错与本机探测回退。
# 依赖：bash、python3。

set -uo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
detect="$script_dir/detect_isa_features.sh"
tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT

passed=0
failed=0

pass() { echo "  [PASS] $1"; passed=$((passed + 1)); }
fail() { echo "  [FAIL] $1"; failed=$((failed + 1)); }

assert_contains() {
  local haystack="$1" needle="$2" message="$3"
  if [[ "$haystack" == *"$needle"* ]]; then
    pass "$message"
  else
    fail "$message (缺: $needle)"
  fi
}

assert_exit_code() {
  local expected="$1" actual="$2" message="$3"
  if [[ "$actual" -eq "$expected" ]]; then
    pass "$message"
  else
    fail "$message (期望 $expected 实际 $actual)"
  fi
}

# assert_target <platform> <item> <true|false> <message>
# 断言 --target 生效（source=target-profile）且指定能力位与能力矩阵一致。
assert_target() {
  local platform="$1" item="$2" expected="$3" message="$4" out rc
  out="$(bash "$detect" --target "$platform" --json 2>"$tmp_dir/stderr.log")"
  rc=$?
  if [[ "$rc" -ne 0 ]]; then
    fail "$message (脚本退出码 $rc: $(cat "$tmp_dir/stderr.log"))"
    return
  fi
  assert_contains "$out" '"source":"target-profile"' "$message: source=target-profile"
  assert_contains "$out" "\"$item\":$expected" "$message: $item=$expected"
}

echo "== --target 读取能力矩阵 =="
assert_target 0xd01 neon true "0xd01 支持 NEON"
assert_target 0xd01 sve false "0xd01 不支持 SVE"
assert_target 0xd01 dotprod false "0xd01 不支持 DotProd"
assert_target 0xd03 sve true "0xd03 支持 SVE"
assert_target 0xd03 dotprod true "0xd03 支持 DotProd"
assert_target 0xd03 sme false "0xd03 不支持 SME"
assert_target 0xd06 sve true "0xd06 支持 SVE"
assert_target 0xd06 bf16 true "0xd06 支持 BF16"
assert_target 0xd06 i8mm true "0xd06 支持 I8MM"

echo "== --target --require 退出码 =="
bash "$detect" --target 0xd01 --require sve >/dev/null 2>&1
assert_exit_code 3 "$?" "0xd01 --require sve 应拒绝 (exit 3)"
bash "$detect" --target 0xd06 --require sve >/dev/null 2>&1
assert_exit_code 0 "$?" "0xd06 --require sve 应通过 (exit 0)"

echo "== 未知目标平台 =="
out="$(bash "$detect" --target 0xd99 --json 2>"$tmp_dir/stderr.log")"
rc=$?
assert_exit_code 1 "$rc" "未知平台 0xd99 应报错 (exit 1)"
assert_contains "$(cat "$tmp_dir/stderr.log")" "未知目标平台" "未知平台 0xd99 输出显式错误"

echo "== 不带 --target 时保持本机探测 =="
out="$(bash "$detect" --json 2>/dev/null)"
rc=$?
assert_exit_code 0 "$rc" "--json 不带 --target 应成功 (exit 0)"
if [[ "$out" == *'"source":"target-profile"'* ]]; then
  fail "不带 --target 不应使用 target-profile"
else
  pass "不带 --target 不应使用 target-profile"
fi

echo "== 能力矩阵缺失时显式报错 =="
# 把脚本单独复制到一个没有 kunpeng-microarch 同级/上级目录的位置，模拟未随本技能安装能力矩阵。
mkdir -p "$tmp_dir/isolated/scripts"
cp "$detect" "$tmp_dir/isolated/scripts/detect_isa_features.sh"
out="$(bash "$tmp_dir/isolated/scripts/detect_isa_features.sh" --target 0xd03 --json 2>"$tmp_dir/stderr.log")"
rc=$?
assert_exit_code 1 "$rc" "矩阵缺失时 --target 应失败 (exit 1)"
assert_contains "$(cat "$tmp_dir/stderr.log")" "未找到目标平台能力矩阵" "矩阵缺失时输出显式错误"
assert_contains "$out" '"source":"' "矩阵缺失时仍输出本机探测 JSON"
if [[ "$out" == *'"source":"target-profile"'* ]]; then
  fail "矩阵缺失时不应伪装成 target-profile"
else
  pass "矩阵缺失时不应伪装成 target-profile"
fi
bash "$tmp_dir/isolated/scripts/detect_isa_features.sh" --target 0xd03 --require sve >/dev/null 2>&1
assert_exit_code 1 "$?" "矩阵缺失时 --require 应以 exit 1 结束而不是误报支持/不支持"
bash "$tmp_dir/isolated/scripts/detect_isa_features.sh" --json >/dev/null 2>"$tmp_dir/stderr.log"
assert_exit_code 0 "$?" "矩阵缺失不影响不带 --target 的本机探测 (exit 0)"
if [[ -s "$tmp_dir/stderr.log" ]]; then
  fail "矩阵缺失且不带 --target 时不应报错: $(cat "$tmp_dir/stderr.log")"
else
  pass "矩阵缺失且不带 --target 时不应报错"
fi

echo
echo "结果: $passed 通过, $failed 失败"
[[ "$failed" -eq 0 ]]
