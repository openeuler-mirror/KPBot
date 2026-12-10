#!/usr/bin/env bash
# Print a minimal SMBIOS memory-device inventory without saving raw DMI data.
set -uo pipefail
export LC_ALL=C

trap 'printf "\n错误：采集中断，未生成完整结论。\n" >&2; exit 130' INT

if (( $# != 0 )); then
    printf '用法：bash scripts/show_memory_dimms.sh（不接受参数）\n' >&2
    exit 2
fi

for tool in sudo awk; do
    if ! command -v "${tool}" >/dev/null 2>&1; then
        printf '错误：未找到 %s。请先准备只读采集依赖；本工具不会自动安装软件。\n' "${tool}" >&2
        exit 1
    fi
done

# Keep the reviewed dmidecode + awk pipeline as the collection core. Only a
# positive numeric Size denotes an installed device. Parse and summarize in the
# same awk process: rendered table cells are never split a second time.
table="$(
    sudo -n dmidecode -t memory | awk -v RS= -F'\n' '
function value(line) { sub(/^[^:]*:[ \t]*/, "", line); return line }
function trim(v) { gsub(/^[[:space:]]+|[[:space:]]+$/, "", v); return v }
function unknown(v) { v=tolower(trim(v)); return v == "" || v == "unknown" }
function cell(v) {
    gsub(/\033\[[0-9;]*[[:alpha:]]/, "", v)
    gsub(/[[:cntrl:]]/, "", v)
    gsub(/\342\200\213/, "", v); gsub(/\342\200\214/, "", v); gsub(/\342\200\215/, "", v)
    gsub(/\357\273\277/, "", v)
    gsub(/\\/, "\\\\", v); gsub(/`/, "\\`", v); gsub(/\|/, "\\|", v)
    if (length(v) > 160) v = substr(v, 1, 160) "..."
    return v
}
BEGIN { print ""; print "|id|Bank Locator             |Type|Size |Speed    |Configured Memory Speed|" }
{
    delete data
    for (i=1; i<=NF; i++) {
        gsub(/^\t|\t$/, "", $i)
        if ($i ~ /^Bank Locator:/) data["bank"] = value($i)
        if ($i ~ /^Type:/) data["type"] = value($i)
        if ($i ~ /^Size: [1-9][0-9]*/) data["size"] = value($i)
        if ($i ~ /^Speed:/) data["speed"] = value($i)
        if ($i ~ /^Configured Memory Speed:/) data["conf_speed"] = value($i)
        if ($i ~ /^Configured Clock Speed:/) data["conf_speed"] = value($i)
    }
    if (data["size"] != "") {
        count++
        id[count] = sprintf("%02d", count)
        bank[count] = data["bank"]
        speed[count] = data["speed"]
        configured[count] = data["conf_speed"]
        printf "|%s|%s|%s|%s|%s|%s|\n", id[count], cell(data["bank"]), cell(data["type"]), cell(data["size"]), cell(data["speed"]), cell(data["conf_speed"])
    }
}
END {
    if (count == 0) {
        printf "\n[未知] 证据不足：未识别到 Size 为正数且非 0 的有效 Memory Device 记录；不能据此断定物理机器有 0 根内存。请检查 DMI 数据完整性或改用获授权的硬件盘点方式。\n"
        exit 0
    }
    printf "\n内存条数量：%d 根（按 SMBIOS 中 Size 为正数且非 0 的记录统计，不含空槽）。\n", count
    for (i=1; i<=count; i++) {
        if (unknown(speed[i]) || unknown(configured[i])) unknown_count++
        else if (trim(speed[i]) != trim(configured[i])) {
            mismatch_count++
            mismatch_id[mismatch_count] = i
        } else match_count++
    }
    if (mismatch_count > 0) {
        printf "[警告] 发现 %d 根内存条的 Speed 与 Configured Memory Speed 不一致，请核对 BIOS/固件配置和性能测试预期：\n", mismatch_count
        for (i=1; i<=mismatch_count; i++) {
            row=mismatch_id[i]
            printf "  - id=%s，Bank Locator=%s，Speed=%s，Configured Memory Speed=%s\n", id[row], cell(bank[row]), cell(speed[row]), cell(configured[row])
        }
    }
    if (unknown_count > 0) printf "[注意] %d 根内存条的 Speed 或 Configured Memory Speed 为 Unknown／缺失，无法判断二者是否一致。\n", unknown_count
    if (match_count > 0) {
        if (mismatch_count == 0 && unknown_count == 0) printf "[一致] 全部 %d 根内存条的两个速率字段一致；仍需与本次性能测试的预期速率核对。\n", match_count
        else printf "[信息] 其余可比较记录中有 %d 根内存条的两个速率字段一致。\n", match_count
    }
    printf "说明：以上速率均为 SMBIOS/dmidecode 原值，未进行 MT/s 与 MHz 换算；表格中的 \\| 表示字段原始竖线；字段一致不代表配置符合测试预期。\n"
}'
)"
status=$?
if (( status != 0 )); then
    printf '错误：内存信息采集失败（管道退出码 %d）。请检查 sudo 权限、dmidecode 是否已安装以及 DMI 数据是否可访问；未生成数量或速率结论。\n' "${status}" >&2
    exit 1
fi
printf '%s\n' "${table}"
if [[ "${table}" == *"[未知] 证据不足"* ]]; then
    exit 3
fi
