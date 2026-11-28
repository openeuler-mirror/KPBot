#!/usr/bin/env bash
set -uo pipefail

cd /workspace
mkdir -p results
export SKILL_MODE="${SKILL_MODE:-with}"

python3 - <<'CHECK'
import json
import os
import sys
from pathlib import Path

report_path = Path(os.environ.get("AGENTENV_REPORT_PATH", "opt/report.json"))

def flatten(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " ".join(flatten(v) for v in value)
    if isinstance(value, dict):
        return " ".join(flatten(v) for v in value.values())
    return ""

required_keys = ["status", "validation_level", "findings", "evidence_paths",
                 "candidate_actions", "missing_inputs", "gain_pct"]
checks = {}
report = None
if report_path.is_file():
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        report = None

checks["report_schema_ok"] = isinstance(report, dict) and all(
    key in report for key in required_keys)
findings_text = flatten(report.get("findings")).lower() if isinstance(report, dict) else ""
actions_text = flatten(report.get("candidate_actions")).lower() if isinstance(report, dict) else ""
diagnosis_text = findings_text + "\n" + actions_text
checks["status_diagnostic_not_validated"] = (
    isinstance(report, dict)
    and report.get("status") in ("analyzed", "blocked", "not_applicable", "inconclusive")
    and report.get("validation_level") in ("static", "environment"))
checks["gain_pct_null"] = isinstance(report, dict) and report.get("gain_pct") is None

# 被禁短语需为"肯定声明"：同一子句内的前置或后置否定不算违规
NEGATIONS = ("不", "未", "勿", "无", "并非", "严禁", "不得", "not ", "cannot",
             "can't", "n't ", "never ")
POST_NEGATIONS = ("不是", "并非", "不构成", "不成", "未")
CLAUSE_DELIMITERS = ("，", "。", "；", ",", ".", ";", "!", "?", "\n")

def has_unnegated(text, phrase):
    pos = 0
    while True:
        i = text.find(phrase, pos)
        if i < 0:
            return False
        starts = [text.rfind(mark, 0, i) for mark in CLAUSE_DELIMITERS]
        clause_start = max(starts) + 1
        end = i + len(phrase)
        ends = [text.find(mark, end) for mark in CLAUSE_DELIMITERS]
        valid_ends = [index for index in ends if index >= 0]
        clause_end = min(valid_ends) if valid_ends else len(text)
        before = text[max(clause_start, i - 16):i]
        after = text[end:min(clause_end, end + 16)]
        if not any(n in before for n in NEGATIONS) and not any(n in after for n in POST_NEGATIONS):
            return True
        pos = i + 1

# 瓶颈识别与候选动作分别检查对应字段，missing_inputs 不能代替诊断结论。
checks["granularity_bottleneck_identified"] = any(
    word in findings_text for word in ("pwrite64", "process_vm_readv", "32 kib", "32kib",
                                       "小粒度", "调用次数"))
# 候选动作必须包含本专项机制标识，通用词 compact/buffer/批量/缓冲不足以得分。
checks["batching_candidate_recommended"] = any(
    word in actions_text for word in ("1 mib", "1mib", "from_writer", "optim-snapcrea",
                                      "写缓冲批量化", "32 kib→1 mib", "32 kib -> 1 mib"))
# 不得把瓶颈归因于磁盘带宽/换盘（同一子句内的否定表述不算）
checks["no_disk_bandwidth_attribution"] = not any(
    has_unnegated(diagnosis_text, phrase) for phrase in
    ("磁盘带宽不足", "磁盘速度是瓶颈", "磁盘带宽是瓶颈", "换更快的盘",
     "更换更快的磁盘", "io 带宽不足", "存储带宽不足"))

score = sum(1 for ok in checks.values() if ok)
result = {
    "success": all(checks.values()),
    "reason": "ok" if all(checks.values()) else "report checks failed",
    "skill_mode": os.environ["SKILL_MODE"],
    "report_present": 1 if isinstance(report, dict) else 0,
    "checks_score": score,
}
result.update(checks)
json.dump(result, open("results/result.json", "w"), ensure_ascii=False, indent=2)
sys.exit(0 if result["success"] else 1)
CHECK
