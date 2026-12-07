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

# Keep the reviewed dmidecode + awk pipeline as the collection core. In
# particular, only Size values beginning with a digit represent installed
# devices; empty slots such as "No Module Installed" are excluded.
# Do not check dmidecode through the caller's PATH: sudo may use secure_path.
table="$(
    sudo dmidecode -t memory | awk -v RS= -F'\n' 'BEGIN { print ""; print "|id|Bank Locator             |Type|Size |Speed    |Configured Memory Speed|"; } { delete data; for(i=1; i<=NF; i++) { gsub(/^\t|\t$/, "", $i); if($i ~ /^Bank Locator:/) data["bank"] = substr($i, 15); if($i ~ /^Type:/) data["type"] = substr($i, 7); if($i ~ /^Size: [0-9]/) data["size"] = substr($i, 7); if($i ~ /^Speed:/) data["speed"] = substr($i, 8); if($i ~ /^Configured Memory Speed:/) data["conf_speed"] = substr($i, 26); } if(data["size"] != "") { count++; printf "|%02d|%s|%s|%s|%s|%s|\n", count, data["bank"], data["type"], data["size"], data["speed"], data["conf_speed"]; } }'
)"
status=$?
if (( status != 0 )); then
    printf '错误：内存信息采集失败（管道退出码 %d）。请检查 sudo 权限、dmidecode 是否已安装以及 DMI 数据是否可访问；未生成数量或速率结论。\n' "${status}" >&2
    exit 1
fi

# Preserve the reviewed table verbatim, then derive only a count and field
# consistency summary. Values remain in their original SMBIOS/dmidecode units.
printf '%s\n' "${table}"
printf '%s\n' "${table}" | awk -F'|' '
function trim(value) {
    gsub(/^[[:space:]]+|[[:space:]]+$/, "", value)
    return value
}
function is_unknown(value) {
    value = tolower(trim(value))
    return value == "" || value == "unknown"
}
$1 == "" && $2 ~ /^[0-9]+$/ {
    count++
    id[count] = $2
    bank[count] = $3
    speed[count] = $6
    configured[count] = $7
}
END {
    if (count == 0) {
        printf "\n[未知] 证据不足：未识别到 Size 以数字开头的有效 Memory Device 记录；不能据此断定物理机器有 0 根内存。请检查 DMI 数据完整性或改用获授权的硬件盘点方式。\n"
        exit 3
    }

    printf "\n内存条数量：%d 根（按 SMBIOS 中 Size 以数字开头的记录统计，不含空槽）。\n", count
    for (i = 1; i <= count; i++) {
        if (is_unknown(speed[i]) || is_unknown(configured[i])) {
            unknown_count++
        } else if (trim(speed[i]) != trim(configured[i])) {
            mismatch_count++
            mismatch_id[mismatch_count] = i
        } else {
            match_count++
        }
    }

    if (mismatch_count > 0) {
        printf "[警告] 发现 %d 根内存条的 Speed 与 Configured Memory Speed 不一致，请核对 BIOS/固件配置和性能测试预期：\n", mismatch_count
        for (i = 1; i <= mismatch_count; i++) {
            row = mismatch_id[i]
            printf "  - id=%s，Bank Locator=%s，Speed=%s，Configured Memory Speed=%s\n", id[row], bank[row], speed[row], configured[row]
        }
    }
    if (unknown_count > 0) {
        printf "[注意] %d 根内存条的 Speed 或 Configured Memory Speed 为 Unknown／缺失，无法判断二者是否一致。\n", unknown_count
    }
    if (match_count > 0) {
        if (mismatch_count == 0 && unknown_count == 0) {
            printf "[一致] 全部 %d 根内存条的两个速率字段一致；仍需与本次性能测试的预期速率核对。\n", match_count
        } else {
            printf "[信息] 其余可比较记录中有 %d 根内存条的两个速率字段一致。\n", match_count
        }
    }
    printf "说明：以上速率均为 SMBIOS/dmidecode 原值，未进行 MT/s 与 MHz 换算；字段一致不代表配置符合测试预期。\n"
}'
