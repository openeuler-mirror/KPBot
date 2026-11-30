#!/usr/bin/env bash
# 窗口起止标记（差分对账唯一依据）：向 <目录> 下全部 chip CSV 追加 marker 行
# 用法: bash mark_window.sh <目录> <标签> <start|end>
# marker 行: "# WINDOW,<标签>,<start|end>,<epoch>"（# 前缀不破坏 CSV 解析，可 grep）
# stdout 回显该行（供编排侧记录）；标签含逗号/目录无 chip CSV 均报错退出
set -u
DIR=${1:?usage: mark_window.sh <outdir> <label> <start|end>}
LABEL=${2:?label missing}
PHASE=${3:?phase must be start|end}
case "$PHASE" in start|end) ;; *) echo "ERROR: phase must be start|end" >&2; exit 3 ;; esac
case "$LABEL" in *","*) echo "ERROR: label must not contain comma: $LABEL" >&2; exit 3 ;; esac
ls "$DIR"/chip*.csv >/dev/null 2>&1 || { echo "ERROR: no chip*.csv in $DIR" >&2; exit 2; }
MARK="# WINDOW,$LABEL,$PHASE,$(date +%s.%3N)"
for f in "$DIR"/chip*.csv; do echo "$MARK" >> "$f"; done
echo "$MARK"
