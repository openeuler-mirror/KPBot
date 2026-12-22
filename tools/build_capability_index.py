#!/usr/bin/env python3
"""Generate catalog/capabilities.json from catalog/skills.json and skill manifests.

Implements the capability index specification in docs/governance/skill-manifest-schema.md §5
(for kpbot-rsi-optimizer) and extends it with adaptive asset-reachability metadata
(`adaptive` block) required by `kpbot-adaptive-optimizer`:

  - Every skill registered in catalog/skills.json gets a normalized capability record
    containing: id, package, requires_installed, kind, skill_type, entry, skill_uri,
    domain, subdomain, layer, platforms, tags, when, needs, returns, execution,
    adaptive, source_ref.
  - `adaptive` declares:
      * phase_roles: subset of ["probe", "diagnose", "plan", "act", "verify"]
      * requires_assets: subset of ["source", "build", "binary", "runtime", "telemetry", "benchmark"]
      * optional_assets: assets that enrich output when present
      * provides: normalized artifact/evidence outputs
      * offline_capable: whether the skill can run with zero live runtime access
      * relay_scriptable: whether the skill can emit a standalone handoff script for manual_relay zones
      * degrades_to: ordered fallback skill IDs when required assets are absent
  - Explicit `adaptive`, `capabilities`, and `supervisor` contracts in a skill's
    skill.yaml are preserved and take precedence over heuristics.
  - `source_ref` is a deterministic content digest (`sha256:<16-hex>`) over SKILL.md
    and skill.yaml so `--check` is byte-idempotent across runs.

Usage:
    python3 tools/build_capability_index.py              # write catalog/capabilities.json
    python3 tools/build_capability_index.py --check      # exit 1 if stale
    python3 tools/build_capability_index.py --jsonl OUT  # export JSONL records
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
CATALOG = REPO / "catalog"
CAPABILITIES_PATH = CATALOG / "capabilities.json"

FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.S)
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_+-]{1,30}|[\u4e00-\u9fff]{2,8}")

VALID_ASSETS = ("source", "build", "binary", "runtime", "telemetry", "benchmark")
VALID_PHASE_ROLES = ("probe", "diagnose", "plan", "act", "verify")

COLLECT_HINTS = (
    "collect",
    "collector",
    "profil",
    "perf stat",
    "perf record",
    "perf-collect",
    "kperf",
    "ebpf",
    "snoop",
    "trace",
    "nmon",
    "py-spy",
    "arthas",
    "capture",
    "采样",
    "采集",
    "火焰图",
    "抓取",
)
READONLY_HINTS = (
    "query",
    "knowledge",
    "advisor",
    "review",
    "audit",
    "diagnos",
    "analysis",
    "parse",
    "parsing",
    "visualize",
    "report",
    "forensics",
    "只读",
    "查询",
    "解读",
    "排查",
    "归因",
)
CONFIG_MUTATE_HINTS = (
    "deploy",
    "install",
    "tuning",
    "tuner",
    "affinity",
    "bios",
    "sysctl",
    "parameter",
    "switch",
    "expansion",
    "部署",
    "安装",
    "调优",
    "绑核",
    "参数",
    "扩容",
)
CODE_MUTATE_HINTS = (
    "vectoriz",
    "codegen",
    "patch",
    "refactor",
    "eliminat",
    "unroll",
    "prefetch",
    "inline",
    "asm",
    "kernel-optimize",
    "graph-optimize",
    "apply-",
    "fix-code",
    "向量化",
    "补丁",
    "改写",
    "源码",
    "算子优化",
    "图优化",
)
SUBTASK_HINTS = (
    "spawn_subagent",
    "subagent",
    "Task(",
    "子代理",
    "多阶段流水线",
    "主编排",
)

OFFLINE_TELEMETRY_HINTS = (
    "flamegraph",
    "topdown",
    "perf-report",
    "parsing",
    "advisor",
    "spe-event-aggregation",
    "离线",
    "火焰图解析",
    "解读",
)
BINARY_HINTS = (
    "binary",
    "disassembl",
    "objdump",
    "elf",
    "instruction-attribution",
    "register-pressure",
    "反汇编",
    "二进制",
)
VERIFY_HINTS = (
    "verify",
    "acceptance",
    "ab-protocol",
    "ab-test",
    "ab-trial",
    "anti-fake-speedup",
    "adversarial-review",
    "验收",
    "对拍",
    "评审",
)
PLAN_HINTS = (
    "decide",
    "quantify",
    "selection",
    "advisor",
    "compiler-flag",
    "compiler-optimization",
    "strategy",
    "决策",
    "选型",
    "编译选项",
)
PROBE_HINTS = (
    "onboarding",
    "baseline",
    "gather-context",
    "use-analysis",
    "environment-check",
    "摸底",
    "基线",
    "体检",
)

# High-precision curated adaptive contracts for core cross-scenario KPBot skills.
ADAPTIVE_OVERRIDES: dict[str, dict[str, Any]] = {
    "flamegraph-parsing": {
        "phase_roles": ["diagnose"],
        "requires_assets": ["telemetry"],
        "optional_assets": ["source"],
        "provides": ["hotspot_report", "callstack_breakdown"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": [],
    },
    "flamegraph-libopt": {
        "phase_roles": ["diagnose", "plan"],
        "requires_assets": ["telemetry"],
        "optional_assets": ["source", "binary"],
        "provides": ["hotspot_report", "lib_optimization_candidates"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": ["flamegraph-parsing"],
    },
    "topdown-analysis-advisor": {
        "phase_roles": ["diagnose"],
        "requires_assets": ["telemetry"],
        "optional_assets": ["runtime"],
        "provides": ["microarch_diagnosis", "bottleneck_classification"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": [],
    },
    "topdown-quality-diagnosis": {
        "phase_roles": ["diagnose"],
        "requires_assets": ["telemetry"],
        "optional_assets": ["runtime"],
        "provides": ["telemetry_quality_audit", "recollect_hints"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": [],
    },
    "kptools-perf-report": {
        "phase_roles": ["diagnose"],
        "requires_assets": ["telemetry"],
        "optional_assets": ["binary", "source"],
        "provides": ["hotspot_report"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": ["flamegraph-parsing"],
    },
    "kptools-perf-collect": {
        "phase_roles": ["diagnose"],
        "requires_assets": ["runtime"],
        "optional_assets": ["binary"],
        "provides": ["telemetry_bundle", "hotspot_report"],
        "offline_capable": False,
        "relay_scriptable": True,
        "degrades_to": ["flamegraph-parsing", "kptools-perf-report"],
    },
    "kptools-kperf-topdown-capture": {
        "phase_roles": ["diagnose"],
        "requires_assets": ["runtime"],
        "optional_assets": [],
        "provides": ["topdown_metrics", "telemetry_bundle"],
        "offline_capable": False,
        "relay_scriptable": True,
        "degrades_to": ["topdown-analysis-advisor"],
    },
    "kunpeng-pmu-event-remap": {
        "phase_roles": ["diagnose"],
        "requires_assets": [],
        "optional_assets": ["runtime", "telemetry"],
        "provides": ["pmu_event_mapping"],
        "offline_capable": True,
        "relay_scriptable": True,
        "degrades_to": [],
    },
    "arm-spe-analysis": {
        "phase_roles": ["diagnose"],
        "requires_assets": ["runtime"],
        "optional_assets": ["binary", "telemetry"],
        "provides": ["memory_latency_profile", "microarch_diagnosis"],
        "offline_capable": False,
        "relay_scriptable": True,
        "degrades_to": ["spe-event-aggregation", "topdown-analysis-advisor"],
    },
    "spe-event-aggregation": {
        "phase_roles": ["diagnose"],
        "requires_assets": ["telemetry"],
        "optional_assets": ["binary"],
        "provides": ["memory_latency_profile"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": [],
    },
    "use-analysis": {
        "phase_roles": ["probe", "diagnose"],
        "requires_assets": ["runtime"],
        "optional_assets": ["telemetry"],
        "provides": ["system_bottleneck_map", "resource_headroom"],
        "offline_capable": False,
        "relay_scriptable": True,
        "degrades_to": ["topdown-analysis-advisor"],
    },
    "opt-onboarding-and-baseline": {
        "phase_roles": ["probe"],
        "requires_assets": ["runtime"],
        "optional_assets": ["source", "benchmark"],
        "provides": ["environment_baseline", "machine_fingerprint"],
        "offline_capable": False,
        "relay_scriptable": True,
        "degrades_to": ["gather-context"],
    },
    "gather-context": {
        "phase_roles": ["probe"],
        "requires_assets": ["source"],
        "optional_assets": ["build"],
        "provides": ["project_context", "build_fingerprint"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": [],
    },
    "binary-compile-forensics": {
        "phase_roles": ["probe", "diagnose", "verify"],
        "requires_assets": ["binary"],
        "optional_assets": ["source", "runtime"],
        "provides": ["compile_fingerprint", "disassembly_audit"],
        "offline_capable": True,
        "relay_scriptable": True,
        "degrades_to": ["compiler-flag-tuning"],
    },
    "opt-instruction-attribution": {
        "phase_roles": ["diagnose"],
        "requires_assets": ["binary"],
        "optional_assets": ["telemetry", "source"],
        "provides": ["instruction_attribution"],
        "offline_capable": True,
        "relay_scriptable": True,
        "degrades_to": ["kunpeng-microarch"],
    },
    "register-pressure-analysis": {
        "phase_roles": ["diagnose", "verify"],
        "requires_assets": ["binary"],
        "optional_assets": ["source"],
        "provides": ["register_spill_audit"],
        "offline_capable": True,
        "relay_scriptable": True,
        "degrades_to": ["kunpeng-microarch"],
    },
    "kunpeng-microarch": {
        "phase_roles": ["diagnose", "plan"],
        "requires_assets": [],
        "optional_assets": ["source", "binary", "telemetry"],
        "provides": ["microarch_guidance"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": [],
    },
    "arm-instructions-query": {
        "phase_roles": ["diagnose", "plan"],
        "requires_assets": [],
        "optional_assets": ["binary", "source"],
        "provides": ["isa_reference"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": [],
    },
    "analyze-hotspot": {
        "phase_roles": ["diagnose"],
        "requires_assets": ["source"],
        "optional_assets": ["telemetry", "binary"],
        "provides": ["source_hotspot_analysis"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": ["flamegraph-parsing"],
    },
    "analyze-caller-context": {
        "phase_roles": ["diagnose"],
        "requires_assets": ["source"],
        "optional_assets": ["telemetry"],
        "provides": ["callgraph_context"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": [],
    },
    "decide-optimization": {
        "phase_roles": ["plan"],
        "requires_assets": ["source"],
        "optional_assets": ["telemetry", "binary"],
        "provides": ["optimization_plan"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": ["opt-quantify-and-decide"],
    },
    "opt-quantify-and-decide": {
        "phase_roles": ["plan"],
        "requires_assets": [],
        "optional_assets": ["source", "telemetry", "runtime"],
        "provides": ["prioritized_optimization_plan"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": [],
    },
    "performance-library-selection": {
        "phase_roles": ["plan"],
        "requires_assets": [],
        "optional_assets": ["source", "telemetry"],
        "provides": ["library_recommendation"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": [],
    },
    "compiler-flag-tuning": {
        "phase_roles": ["plan", "act"],
        "requires_assets": [],
        "optional_assets": ["source", "build", "binary"],
        "provides": ["compiler_flags_plan"],
        "offline_capable": True,
        "relay_scriptable": True,
        "degrades_to": [],
    },
    "compiler-optimization": {
        "phase_roles": ["plan", "act"],
        "requires_assets": ["source"],
        "optional_assets": ["build", "binary"],
        "provides": ["compiler_optimization_plan"],
        "offline_capable": True,
        "relay_scriptable": True,
        "degrades_to": ["compiler-flag-tuning"],
    },
    "allocator-ab-trial": {
        "phase_roles": ["plan", "act", "verify"],
        "requires_assets": ["runtime"],
        "optional_assets": ["benchmark", "telemetry"],
        "provides": ["allocator_tuning_result"],
        "offline_capable": False,
        "relay_scriptable": True,
        "degrades_to": ["opt-quantify-and-decide"],
    },
    "apply-optimization": {
        "phase_roles": ["act"],
        "requires_assets": ["source"],
        "optional_assets": ["build"],
        "provides": ["code_patch"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": ["opt-quantify-and-decide"],
    },
    "apply-generic-optimization": {
        "phase_roles": ["act"],
        "requires_assets": ["source"],
        "optional_assets": ["build"],
        "provides": ["code_patch"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": [],
    },
    "apply-vectorization": {
        "phase_roles": ["act"],
        "requires_assets": ["source"],
        "optional_assets": ["build", "binary"],
        "provides": ["simd_code_patch"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": [],
    },
    "alternating-ab-protocol": {
        "phase_roles": ["verify"],
        "requires_assets": ["runtime", "benchmark"],
        "optional_assets": ["binary"],
        "provides": ["ab_verdict"],
        "offline_capable": False,
        "relay_scriptable": True,
        "degrades_to": ["binary-compile-forensics", "adversarial-review"],
    },
    "opt-acceptance-gate": {
        "phase_roles": ["verify"],
        "requires_assets": ["benchmark"],
        "optional_assets": ["runtime", "telemetry"],
        "provides": ["acceptance_verdict"],
        "offline_capable": True,
        "relay_scriptable": True,
        "degrades_to": ["adversarial-review"],
    },
    "opt-anti-fake-speedup": {
        "phase_roles": ["verify"],
        "requires_assets": [],
        "optional_assets": ["source", "benchmark", "telemetry"],
        "provides": ["validity_audit"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": ["adversarial-review"],
    },
    "verify-optimization": {
        "phase_roles": ["verify"],
        "requires_assets": ["source", "build", "benchmark"],
        "optional_assets": ["runtime"],
        "provides": ["verification_report"],
        "offline_capable": False,
        "relay_scriptable": True,
        "degrades_to": ["binary-compile-forensics", "adversarial-review"],
    },
    "adversarial-review": {
        "phase_roles": ["verify"],
        "requires_assets": [],
        "optional_assets": ["source", "telemetry", "binary"],
        "provides": ["adversarial_audit"],
        "offline_capable": True,
        "relay_scriptable": False,
        "degrades_to": [],
    },
    "kpbot-adaptive-optimizer": {
        "phase_roles": ["probe", "diagnose", "plan", "act", "verify"],
        "requires_assets": [],
        "optional_assets": ["source", "build", "binary", "runtime", "telemetry", "benchmark"],
        "provides": ["adaptive_workflow_plan", "evidence_ledger", "deliverable_report"],
        "offline_capable": True,
        "relay_scriptable": True,
        "degrades_to": [],
    },
}

STOP_TAGS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "when",
    "use",
    "using",
    "used",
    "skill",
    "skills",
    "kpbot",
    "使用",
    "用于",
    "支持",
    "提供",
    "进行",
    "通过",
    "以及",
    "或者",
    "可以",
    "需要",
    "场景",
    "适用于",
    "技能",
}


def parse_frontmatter_and_body(skill_md: Path) -> tuple[dict[str, str], str]:
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    fm_raw, body = m.group(1), text[m.end() :]
    fm: dict[str, str] = {}
    current_key: str | None = None
    for line in fm_raw.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0 and ":" in line:
            k, _, v = line.partition(":")
            current_key = k.strip()
            val = v.strip()
            fm[current_key] = "" if val in (">", "|", ">-", "|-") else val.strip("\"'")
        elif indent > 0 and current_key in fm:
            piece = line.strip()
            fm[current_key] = (fm[current_key] + " " + piece).strip() if fm[current_key] else piece
    return fm, body


def _parse_yaml_scalar(val: str) -> Any:
    val = val.strip()
    if val == "" or val.lower() in ("null", "~"):
        return None
    if val.lower() == "true":
        return True
    if val.lower() == "false":
        return False
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return val[1:-1]
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_yaml_scalar(x) for x in inner.split(",") if x.strip()]
    if val.startswith("{") and val.endswith("}"):
        inner = val[1:-1].strip()
        if not inner:
            return {}
        out: dict[str, Any] = {}
        for part in inner.split(","):
            if ":" in part:
                k, _, v = part.partition(":")
                out[k.strip().strip("\"'")] = _parse_yaml_scalar(v)
        return out
    try:
        return int(val)
    except ValueError:
        pass
    try:
        return float(val)
    except ValueError:
        return val


def _strip_yaml_comment(line: str) -> str:
    in_sq = False
    in_dq = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        elif ch == "#" and not in_sq and not in_dq and (idx == 0 or line[idx - 1].isspace()):
            return line[:idx].rstrip()
    return line.rstrip()


def _parse_yaml_stdlib(text: str) -> dict[str, Any]:
    """Pure-stdlib subset YAML parser supporting nested dicts, lists, and lists of dicts."""
    tokens: list[tuple[int, str]] = []
    for raw in text.splitlines():
        cleaned = _strip_yaml_comment(raw)
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        tokens.append((indent, cleaned.strip()))

    def parse_block(idx: int, min_indent: int) -> tuple[Any, int]:
        if idx >= len(tokens):
            return {}, idx
        first_indent, first_text = tokens[idx]
        if first_indent < min_indent:
            return {}, idx
        if first_text.startswith("- ") or first_text == "-":
            return parse_list(idx, first_indent)
        return parse_dict(idx, first_indent)

    def parse_list(idx: int, list_indent: int) -> tuple[list[Any], int]:
        items: list[Any] = []
        while idx < len(tokens):
            ind, txt = tokens[idx]
            if ind < list_indent:
                break
            if ind > list_indent:
                break
            if not (txt.startswith("- ") or txt == "-"):
                break
            rest = txt[2:].strip() if txt.startswith("- ") else ""
            idx += 1
            if not rest:
                if idx < len(tokens) and tokens[idx][0] > list_indent:
                    val, idx = parse_block(idx, tokens[idx][0])
                    items.append(val)
                else:
                    items.append(None)
                continue
            # Check if inline mapping item `- key: val`
            if ":" in rest and not (rest.startswith('"') or rest.startswith("'")):
                k, _, v = rest.partition(":")
                k = k.strip().strip("\"'")
                v_s = v.strip()
                item_dict: dict[str, Any] = {}
                if v_s in (">", "|", ">-", "|-"):
                    lines_buf: list[str] = []
                    while idx < len(tokens) and tokens[idx][0] > list_indent:
                        lines_buf.append(tokens[idx][1])
                        idx += 1
                    item_dict[k] = " ".join(lines_buf).strip()
                elif v_s == "":
                    if idx < len(tokens) and tokens[idx][0] > list_indent + 2:
                        val, idx = parse_block(idx, tokens[idx][0])
                        item_dict[k] = val
                    else:
                        item_dict[k] = None
                else:
                    item_dict[k] = _parse_yaml_scalar(v_s)
                # Merge sibling keys indented under `- key: val`
                if idx < len(tokens) and tokens[idx][0] > list_indent:
                    sub_indent = tokens[idx][0]
                    if not (tokens[idx][1].startswith("- ") or tokens[idx][1] == "-"):
                        more, idx = parse_dict(idx, sub_indent)
                        item_dict.update(more)
                items.append(item_dict)
            else:
                items.append(_parse_yaml_scalar(rest))
        return items, idx

    def parse_dict(idx: int, dict_indent: int) -> tuple[dict[str, Any], int]:
        mapping: dict[str, Any] = {}
        while idx < len(tokens):
            ind, txt = tokens[idx]
            if ind < dict_indent:
                break
            if ind > dict_indent or txt.startswith("- "):
                break
            if ":" not in txt:
                idx += 1
                continue
            k, _, v = txt.partition(":")
            k = k.strip().strip("\"'")
            v_s = v.strip()
            idx += 1
            if v_s in (">", "|", ">-", "|-"):
                lines_buf: list[str] = []
                while idx < len(tokens) and tokens[idx][0] > dict_indent:
                    lines_buf.append(tokens[idx][1])
                    idx += 1
                mapping[k] = " ".join(lines_buf).strip()
            elif v_s == "":
                if idx < len(tokens) and tokens[idx][0] > dict_indent:
                    val, idx = parse_block(idx, tokens[idx][0])
                    mapping[k] = val
                elif idx < len(tokens) and tokens[idx][0] == dict_indent and (tokens[idx][1].startswith("- ") or tokens[idx][1] == "-"):
                    val, idx = parse_list(idx, dict_indent)
                    mapping[k] = val
                else:
                    mapping[k] = None
            else:
                mapping[k] = _parse_yaml_scalar(v_s)
        return mapping, idx

    parsed, _ = parse_block(0, 0)
    return parsed if isinstance(parsed, dict) else {}


def parse_structured_yaml(yaml_path: Path, force_stdlib: bool = False) -> dict[str, Any]:
    """Parse skill.yaml including nested adaptive/supervisor/capabilities blocks (PyYAML + full stdlib fallback)."""
    if not yaml_path.is_file():
        return {}
    text = yaml_path.read_text(encoding="utf-8", errors="replace")
    if not force_stdlib:
        try:
            import yaml  # type: ignore

            loaded = yaml.safe_load(text)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return _parse_yaml_stdlib(text)


def compute_source_ref(skill_md: Path, skill_yaml: Path) -> str:
    h = hashlib.sha256()
    if skill_md.is_file():
        h.update(b"SKILL.md\0")
        h.update(skill_md.read_bytes())
    if skill_yaml.is_file():
        h.update(b"\0skill.yaml\0")
        h.update(skill_yaml.read_bytes())
    return f"sha256:{h.hexdigest()[:16]}"


def infer_execution_traits(
    skill_id: str,
    skill_type: str,
    layer: str,
    description: str,
    body: str,
    supervisor_cfg: dict[str, Any] | None,
) -> dict[str, Any]:
    hay = f"{skill_id} {description}".lower()
    spawns_subtasks = skill_type == "workflow" or any(h.lower() in body.lower() for h in SUBTASK_HINTS)

    sup_action = str((supervisor_cfg or {}).get("action") or "").lower()
    if skill_type == "knowledge":
        mode = "readonly"
    elif skill_type == "workflow":
        mode = "orchestrate"
    elif sup_action in ("diagnose", "analyze", "query"):
        mode = "collect" if any(h in hay for h in COLLECT_HINTS) else "readonly"
    elif any(h in hay for h in COLLECT_HINTS) and not any(h in hay for h in CODE_MUTATE_HINTS) and layer != "optimize":
        mode = "collect"
    elif layer == "optimize" or any(h in hay for h in CODE_MUTATE_HINTS):
        if any(k in skill_id for k in ("collect", "capture", "profile", "profiler")):
            mode = "collect"
        else:
            mode = "mutate_code" if not any(h in hay for h in READONLY_HINTS) or "apply" in skill_id or "optimization" in skill_id else "readonly"
    elif layer == "tune" and any(h in hay for h in CONFIG_MUTATE_HINTS):
        mode = "mutate_config"
    elif any(h in hay for h in READONLY_HINTS):
        mode = "readonly"
    elif layer == "both":
        mode = "mutate_code"
    else:
        mode = "collect" if layer == "tune" else "readonly"

    readonly = mode == "readonly"
    supports_readonly = (
        readonly
        or mode == "collect"
        or any(
            k in (hay + " " + body[:1200].lower())
            for k in ("diagnos", "analy", "inspect", "check", "排查", "诊断", "分析", "检查", "核对", "定位", "瓶颈")
        )
    ) and not any(x in skill_id for x in ("install", "deploy", "expansion", "apply-", "fix-code", "switch"))
    collects_live = mode in ("collect", "orchestrate") or any(h in hay for h in COLLECT_HINTS)
    mutates_env = mode == "mutate_config" or (mode == "orchestrate" and layer in ("tune", "both"))
    mutates_src = mode == "mutate_code" or (mode == "orchestrate" and layer in ("optimize", "both"))

    return {
        "mode": mode,
        "readonly": readonly,
        "supports_readonly": supports_readonly,
        "collects_live": collects_live,
        "mutates_environment": mutates_env,
        "mutates_source": mutates_src,
        "spawns_subtasks": spawns_subtasks,
    }


def _dedupe_valid(values: list[str], allowed: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    for v in values:
        if v in allowed and v not in out:
            out.append(v)
    return out


def infer_adaptive_contract(
    skill_id: str,
    skill_type: str,
    layer: str,
    description: str,
    execution: dict[str, Any],
    yaml_adaptive: dict[str, Any] | None,
) -> dict[str, Any]:
    """Derive adaptive asset-reachability metadata for dynamic workflow composition."""
    if skill_id in ADAPTIVE_OVERRIDES:
        base = dict(ADAPTIVE_OVERRIDES[skill_id])
    else:
        hay = f"{skill_id} {description}".lower()
        mode = execution["mode"]

        # 1. phase_roles
        roles: list[str] = []
        if any(h in hay for h in PROBE_HINTS):
            roles.append("probe")
        if any(h in hay for h in VERIFY_HINTS):
            roles.append("verify")
        if any(h in hay for h in PLAN_HINTS):
            roles.append("plan")
        if mode in ("collect", "readonly") and not roles:
            roles.append("diagnose")
        elif mode == "mutate_config":
            roles.append("act")
        elif mode == "mutate_code":
            roles.append("act")
        elif mode == "orchestrate":
            roles = ["probe", "diagnose", "plan", "act", "verify"]
        if not roles:
            roles = ["diagnose"]

        # 2. requires_assets & optional_assets
        req: list[str] = []
        opt: list[str] = []
        is_offline_telemetry = any(h in hay for h in OFFLINE_TELEMETRY_HINTS) and "collect" not in skill_id and "capture" not in skill_id
        is_binary = any(h in hay for h in BINARY_HINTS)

        if skill_type == "knowledge":
            req = []
            opt = ["source", "telemetry", "binary"]
        elif is_offline_telemetry:
            req = ["telemetry"]
            opt = ["source", "binary"]
        elif is_binary and mode == "readonly":
            req = ["binary"]
            opt = ["source", "telemetry"]
        elif mode == "collect":
            req = ["runtime"]
            opt = ["telemetry", "binary"]
        elif mode == "mutate_config":
            req = ["runtime"]
            opt = ["benchmark", "telemetry"]
        elif mode == "mutate_code":
            req = ["source"]
            opt = ["build", "telemetry", "benchmark"]
        elif "verify" in roles:
            if "review" in skill_id or "audit" in skill_id:
                req = []
                opt = ["source", "telemetry", "binary"]
            else:
                req = ["runtime", "benchmark"]
                opt = ["binary", "source"]
        elif mode == "orchestrate":
            if layer == "optimize":
                req = ["source", "build"]
                opt = ["runtime", "benchmark", "telemetry"]
            elif layer == "tune":
                req = ["runtime"]
                opt = ["telemetry", "benchmark"]
            else:
                req = ["runtime"]
                opt = ["source", "build", "telemetry", "benchmark"]
        else:
            # Generic readonly analysis skill
            if layer == "optimize":
                req = ["source"]
                opt = ["telemetry", "binary"]
            elif layer == "tune":
                req = ["telemetry"]
                opt = ["runtime"]
            else:
                req = []
                opt = ["source", "telemetry", "runtime"]

        # 3. provides
        provides: list[str] = []
        if "probe" in roles:
            provides.append("environment_baseline" if "runtime" in req else "project_context")
        if "diagnose" in roles:
            provides.append("telemetry_bundle" if mode == "collect" else "diagnostic_findings")
        if "plan" in roles:
            provides.append("optimization_plan")
        if "act" in roles:
            provides.append("code_patch" if mode == "mutate_code" else "config_patch")
        if "verify" in roles:
            provides.append("verification_verdict")
        if not provides:
            provides = ["domain_guidance"]

        offline_capable = "runtime" not in req and not (mode == "collect" and not is_offline_telemetry)
        relay_scriptable = (
            "runtime" in req
            or "build" in req
            or "benchmark" in req
            or mode in ("collect", "mutate_config")
        )
        degrades_to: list[str] = []
        if "verify" in roles and "runtime" in req:
            degrades_to = ["binary-compile-forensics", "adversarial-review"]
        elif mode == "collect":
            degrades_to = ["flamegraph-parsing", "topdown-analysis-advisor"]

        base = {
            "phase_roles": _dedupe_valid(roles, VALID_PHASE_ROLES),
            "requires_assets": _dedupe_valid(req, VALID_ASSETS),
            "optional_assets": _dedupe_valid([a for a in opt if a not in req], VALID_ASSETS),
            "provides": provides,
            "offline_capable": offline_capable,
            "relay_scriptable": relay_scriptable,
            "degrades_to": degrades_to,
        }

    # Explicit skill.yaml `adaptive:` overrides take precedence
    if isinstance(yaml_adaptive, dict):
        for key in ("phase_roles", "requires_assets", "optional_assets", "provides", "degrades_to"):
            if isinstance(yaml_adaptive.get(key), list):
                vals = [str(x) for x in yaml_adaptive[key]]
                if key == "phase_roles":
                    vals = _dedupe_valid(vals, VALID_PHASE_ROLES)
                elif key in ("requires_assets", "optional_assets"):
                    vals = _dedupe_valid(vals, VALID_ASSETS)
                base[key] = vals
        for key in ("offline_capable", "relay_scriptable"):
            if isinstance(yaml_adaptive.get(key), bool):
                base[key] = yaml_adaptive[key]

    return base


def extract_tags(
    skill_entry: dict[str, Any],
    pkg_keywords: list[str],
    description: str,
    capabilities_decl: list[dict[str, Any]],
) -> list[str]:
    tags: list[str] = []

    def add(tok: str) -> None:
        t = tok.strip().lower()
        if t and len(t) >= 2 and t not in STOP_TAGS and t not in tags:
            tags.append(t)

    for part in skill_entry["id"].split("-"):
        add(part)
    for field in ("domain", "subdomain", "layer", "type", "package"):
        val = skill_entry.get(field)
        if isinstance(val, str):
            add(val)
    for cap in capabilities_decl:
        cap_id = cap.get("id")
        if isinstance(cap_id, str):
            add(cap_id)
            for seg in cap_id.split("."):
                add(seg)
    for kw in pkg_keywords[:10]:
        add(str(kw))

    for m in TOKEN_RE.finditer(description.lower()):
        tok = m.group(0)
        if len(tags) >= 28:
            break
        add(tok)
    return tags


def extract_needs_and_returns(
    skill_entry: dict[str, Any],
    yaml_data: dict[str, Any],
    description: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    sup = yaml_data.get("supervisor") if isinstance(yaml_data.get("supervisor"), dict) else {}
    sup_inputs = sup.get("inputs") if isinstance(sup.get("inputs"), list) else []
    sup_outputs = sup.get("outputs") if isinstance(sup.get("outputs"), list) else []
    caps = yaml_data.get("capabilities") if isinstance(yaml_data.get("capabilities"), list) else []

    needs: dict[str, Any] = {
        "requires_skills": list(skill_entry.get("requires") or []),
        "suggests_skills": list(skill_entry.get("suggests") or []),
    }
    if sup_inputs:
        needs["contracts"] = [
            {
                "name": item.get("name"),
                "contract": item.get("contract"),
                "required": bool(item.get("required", False)),
            }
            for item in sup_inputs
            if isinstance(item, dict)
        ]

    returns: dict[str, Any] = {}
    if sup_outputs:
        returns["contracts"] = [
            {
                "name": item.get("name"),
                "contract": item.get("contract"),
                "path": item.get("path"),
            }
            for item in sup_outputs
            if isinstance(item, dict)
        ]
    if caps:
        returns["capabilities"] = [
            {"id": c.get("id"), "contract": c.get("contract")}
            for c in caps
            if isinstance(c, dict) and c.get("id")
        ]
    if not returns:
        first_clause = re.split(r"[。；;!！\n]", description.strip())[0].strip()
        returns["summary"] = first_clause[:160]
    return needs, returns


def load_package_keywords(repo: Path, packages: dict[str, Any]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for pkg_name, pkg_info in packages.items():
        src = pkg_info.get("source")
        if not src:
            continue
        pjson = repo / src / ".claude-plugin" / "plugin.json"
        if pjson.is_file():
            try:
                data = json.loads(pjson.read_text(encoding="utf-8"))
                kws = data.get("keywords")
                if isinstance(kws, list):
                    out[pkg_name] = [str(x) for x in kws]
            except Exception:
                pass
    return out


def build_index(repo: Path = REPO) -> dict[str, Any]:
    tools_dir = str(Path(__file__).resolve().parent)
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import catalog_select

    skills_list, packages = catalog_select.read_catalog(repo)
    skills_doc = {"skills": skills_list}
    pkg_keywords = load_package_keywords(repo, packages)

    entries: list[dict[str, Any]] = []
    capability_map: dict[str, list[dict[str, Any]]] = {}

    for s in sorted(skills_doc.get("skills", []), key=lambda item: item["id"]):
        sid = s["id"]
        skill_dir = repo / s["source"]
        skill_md = skill_dir / "SKILL.md"
        skill_yaml = skill_dir / "skill.yaml"

        fm, body = parse_frontmatter_and_body(skill_md) if skill_md.is_file() else ({}, "")
        yaml_data = parse_structured_yaml(skill_yaml)
        description = (fm.get("description") or yaml_data.get("description") or "").strip()

        visibility = s.get("visibility") or "public"
        parent = s.get("parent")
        skill_type = s.get("type") or "tool"
        if skill_type == "workflow":
            kind = "workflow"
        elif visibility == "internal" and parent:
            kind = "subskill"
        else:
            kind = "skill"

        requires_installed: list[str] = [sid]
        if parent and parent not in requires_installed:
            requires_installed.append(parent)
        for req in s.get("requires") or []:
            if req not in requires_installed:
                requires_installed.append(req)

        sup_cfg = yaml_data.get("supervisor") if isinstance(yaml_data.get("supervisor"), dict) else None
        adaptive_cfg = yaml_data.get("adaptive") if isinstance(yaml_data.get("adaptive"), dict) else None
        caps_decl = (
            [c for c in yaml_data.get("capabilities", []) if isinstance(c, dict)]
            if isinstance(yaml_data.get("capabilities"), list)
            else []
        )

        needs, returns = extract_needs_and_returns(s, yaml_data, description)
        execution = infer_execution_traits(
            sid,
            skill_type,
            s.get("layer") or "both",
            description,
            body,
            sup_cfg,
        )
        adaptive = infer_adaptive_contract(
            sid,
            skill_type,
            s.get("layer") or "both",
            description,
            execution,
            adaptive_cfg,
        )
        source_ref = compute_source_ref(skill_md, skill_yaml)

        record: dict[str, Any] = {
            "id": sid,
            "package": s["package"],
            "requires_installed": requires_installed,
            "kind": kind,
            "skill_type": skill_type,
            "visibility": visibility,
            "entry": f"{sid}/SKILL.md",
            "skill_uri": f"skill://{sid}",
            "domain": s.get("domain"),
            "layer": s.get("layer"),
            "platforms": list(s.get("platforms") or []),
            "tags": extract_tags(s, pkg_keywords.get(s["package"], []), description, caps_decl),
            "when": description[:260],
            "needs": needs,
            "returns": returns,
            "execution": execution,
            "adaptive": adaptive,
            "source_ref": source_ref,
        }
        if s.get("subdomain"):
            record["subdomain"] = s["subdomain"]
        if parent:
            record["parent"] = parent
        if yaml_data.get("entrypoint"):
            record["script_entrypoint"] = f"{sid}/{yaml_data['entrypoint']}"

        entries.append(record)

        for cap in caps_decl:
            cap_id = cap.get("id")
            if isinstance(cap_id, str) and cap_id:
                capability_map.setdefault(cap_id, []).append(
                    {
                        "skill_id": sid,
                        "package": s["package"],
                        "contract": cap.get("contract"),
                        "entry": record["entry"],
                        "source_ref": source_ref,
                    }
                )

    for cap_id in capability_map:
        capability_map[cap_id].sort(key=lambda item: item["skill_id"])

    return {
        "schema_version": 2,
        "generated_from": "catalog/skills.json",
        "skill_count": len(entries),
        "capability_map": dict(sorted(capability_map.items())),
        "skills": entries,
    }


def dump_json(doc: dict[str, Any]) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def dump_jsonl(doc: dict[str, Any]) -> str:
    return "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in doc.get("skills", []))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=REPO, help="KPBot repository root")
    parser.add_argument("--check", action="store_true", help="Exit 1 if existing catalog/capabilities.json is stale")
    parser.add_argument(
        "--require-files",
        action="store_true",
        help="With --check, also fail if catalog/capabilities.json is missing on disk",
    )
    parser.add_argument("--jsonl", type=Path, default=None, help="Optional output path for JSONL capability list")
    args = parser.parse_args(argv)

    repo = args.repo.resolve()
    out_path = repo / "catalog" / "capabilities.json"
    doc = build_index(repo)
    rendered = dump_json(doc)

    if args.jsonl is not None:
        args.jsonl.parent.mkdir(parents=True, exist_ok=True)
        args.jsonl.write_text(dump_jsonl(doc), encoding="utf-8")

    if args.check:
        if not out_path.is_file():
            if args.require_files:
                print(f"{out_path} does not exist; run python3 tools/build_capability_index.py", file=sys.stderr)
                return 1
            print("derived capabilities index not materialized on disk; in-memory build clean")
            return 0
        current = out_path.read_text(encoding="utf-8")
        if current != rendered:
            print(f"{out_path} is stale; rerun python3 tools/build_capability_index.py", file=sys.stderr)
            return 1
        return 0

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
