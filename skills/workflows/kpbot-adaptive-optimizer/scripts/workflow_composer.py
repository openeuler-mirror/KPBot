#!/usr/bin/env python3
"""Three-state capability filter, dynamic DAG workflow composer, and HTML visualizer.

Consumes `context_manifest.json` and `catalog/capabilities.json` to:
  1. Classify KPBot skills into `runnable_direct`, `runnable_relay`,
     `blocked_missing_asset`, and `action_blocked`.
  2. Synthesize a scenario-tailored, dependency-ordered dynamic workflow DAG
     covering S0-S5 (including S4 dual-track split, S5 zone-boundary relay
     checkpoints, verification degradation, and domain-specialist injection).
  3. Render both Markdown summary and standalone interactive HTML DAG view.
"""

from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from asset_probe import ASSET_KEYS
from relay_bundle import _default_expected_outputs

TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_.+-]{1,32}|[\u4e00-\u9fff]{2,8}")

# Curated domain -> high-signal specialist skills (prefer exact verified IDs in catalog)
DOMAIN_SKILL_HINTS: dict[str, dict[str, list[str]]] = {
    "protobuf": {"optimize": ["protobuf-optimization", "go-protobuf-fixed-slice-bulk-copy"], "tune": []},
    "rocksdb": {"optimize": ["rocksdb-tcmalloc-optimization"], "tune": ["rocksdb-workflow-baseline"]},
    "dpdk": {"optimize": ["dpdk-optimization"], "tune": []},
    "hashmap": {"optimize": ["hashmap-optimization"], "tune": []},
    "folly": {"optimize": ["folly-future-optimization"], "tune": []},
    "openzl": {"optimize": ["openzl-compression-tuning"], "tune": []},
    "vsag": {"optimize": ["vsag-rabitq-optimization"], "tune": []},
    "faiss": {"optimize": ["faiss-optimize"], "tune": ["faiss-perf-profile"]},
    "vllm": {"optimize": ["vllm-fastokens-segment-cache-migration"], "tune": ["kptools-vllm-thread-hotspots"]},
    "ceph": {"optimize": [], "tune": ["ceph-optimization"]},
    "mysql": {"optimize": [], "tune": ["mysql-performance-optimization", "mysql-hotspot-analysis"]},
    "simd": {"optimize": ["apply-vectorization", "brgemm-optimization"], "tune": []},
    "memory": {"optimize": [], "tune": ["allocator-ab-trial", "kptools-numa-lmbench-bandwidth"]},
}


def find_capabilities_path(explicit: Path | None = None) -> Path | None:
    if explicit is not None:
        return explicit.resolve()
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "catalog" / "capabilities.json"
        if candidate.is_file():
            return candidate
    bundled = here.parents[1] / "references" / "capabilities.json"
    if bundled.is_file():
        return bundled
    return None


# Adaptive asset-only overrides kept in lockstep with tools/build_capability_index.py
# (never overrides execution.mode / spawns_subtasks so workflow/orchestrate filtering never drifts).
LIVE_SCAN_ADAPTIVE_OVERRIDES: dict[str, dict[str, Any]] = {
    "flamegraph-parsing": {"phase_roles": ["diagnose"], "requires_assets": ["telemetry"], "optional_assets": ["source"], "provides": ["hotspot_report", "callstack_breakdown"], "offline_capable": True, "relay_scriptable": False, "degrades_to": []},
    "flamegraph-libopt": {"phase_roles": ["diagnose", "plan"], "requires_assets": ["telemetry"], "optional_assets": ["source", "binary"], "provides": ["hotspot_report", "lib_optimization_candidates"], "offline_capable": True, "relay_scriptable": False, "degrades_to": ["flamegraph-parsing"]},
    "topdown-analysis-advisor": {"phase_roles": ["diagnose"], "requires_assets": ["telemetry"], "optional_assets": ["runtime"], "provides": ["microarch_diagnosis", "bottleneck_classification"], "offline_capable": True, "relay_scriptable": False, "degrades_to": []},
    "topdown-quality-diagnosis": {"phase_roles": ["diagnose"], "requires_assets": ["telemetry"], "optional_assets": ["runtime"], "provides": ["telemetry_quality_audit", "recollect_hints"], "offline_capable": True, "relay_scriptable": False, "degrades_to": []},
    "kptools-perf-report": {"phase_roles": ["diagnose"], "requires_assets": ["telemetry"], "optional_assets": ["binary", "source"], "provides": ["hotspot_report"], "offline_capable": True, "relay_scriptable": False, "degrades_to": ["flamegraph-parsing"]},
    "kptools-perf-collect": {"phase_roles": ["diagnose"], "requires_assets": ["runtime"], "optional_assets": ["binary"], "provides": ["telemetry_bundle", "hotspot_report"], "offline_capable": False, "relay_scriptable": True, "degrades_to": ["flamegraph-parsing", "kptools-perf-report"]},
    "kptools-kperf-topdown-capture": {"phase_roles": ["diagnose"], "requires_assets": ["runtime"], "optional_assets": [], "provides": ["topdown_metrics", "telemetry_bundle"], "offline_capable": False, "relay_scriptable": True, "degrades_to": ["topdown-analysis-advisor"]},
    "kunpeng-pmu-event-remap": {"phase_roles": ["diagnose"], "requires_assets": [], "optional_assets": ["runtime", "telemetry"], "provides": ["pmu_event_mapping"], "offline_capable": True, "relay_scriptable": True, "degrades_to": []},
    "arm-spe-analysis": {"phase_roles": ["diagnose"], "requires_assets": ["runtime"], "optional_assets": ["binary", "telemetry"], "provides": ["memory_latency_profile", "microarch_diagnosis"], "offline_capable": False, "relay_scriptable": True, "degrades_to": ["spe-event-aggregation", "topdown-analysis-advisor"]},
    "spe-event-aggregation": {"phase_roles": ["diagnose"], "requires_assets": ["telemetry"], "optional_assets": ["binary"], "provides": ["memory_latency_profile"], "offline_capable": True, "relay_scriptable": False, "degrades_to": []},
    "use-analysis": {"phase_roles": ["probe", "diagnose"], "requires_assets": ["runtime"], "optional_assets": ["telemetry"], "provides": ["system_bottleneck_map", "resource_headroom"], "offline_capable": False, "relay_scriptable": True, "degrades_to": ["topdown-analysis-advisor"]},
    "opt-onboarding-and-baseline": {"phase_roles": ["probe"], "requires_assets": ["runtime"], "optional_assets": ["source", "benchmark"], "provides": ["environment_baseline", "machine_fingerprint"], "offline_capable": False, "relay_scriptable": True, "degrades_to": ["gather-context"]},
    "gather-context": {"phase_roles": ["probe"], "requires_assets": ["source"], "optional_assets": ["build"], "provides": ["project_context", "build_fingerprint"], "offline_capable": True, "relay_scriptable": False, "degrades_to": []},
    "binary-compile-forensics": {"phase_roles": ["probe", "diagnose", "verify"], "requires_assets": ["binary"], "optional_assets": ["source", "runtime"], "provides": ["compile_fingerprint", "disassembly_audit"], "offline_capable": True, "relay_scriptable": True, "degrades_to": ["compiler-flag-tuning"]},
    "opt-instruction-attribution": {"phase_roles": ["diagnose"], "requires_assets": ["binary"], "optional_assets": ["telemetry", "source"], "provides": ["instruction_attribution"], "offline_capable": True, "relay_scriptable": True, "degrades_to": ["kunpeng-microarch"]},
    "register-pressure-analysis": {"phase_roles": ["diagnose", "verify"], "requires_assets": ["binary"], "optional_assets": ["source"], "provides": ["register_spill_audit"], "offline_capable": True, "relay_scriptable": True, "degrades_to": ["kunpeng-microarch"]},
    "kunpeng-microarch": {"phase_roles": ["diagnose", "plan"], "requires_assets": [], "optional_assets": ["source", "binary", "telemetry"], "provides": ["microarch_guidance"], "offline_capable": True, "relay_scriptable": False, "degrades_to": []},
    "arm-instructions-query": {"phase_roles": ["diagnose", "plan"], "requires_assets": [], "optional_assets": ["binary", "source"], "provides": ["isa_reference"], "offline_capable": True, "relay_scriptable": False, "degrades_to": []},
    "analyze-hotspot": {"phase_roles": ["diagnose"], "requires_assets": ["source"], "optional_assets": ["telemetry", "binary"], "provides": ["source_hotspot_analysis"], "offline_capable": True, "relay_scriptable": False, "degrades_to": ["flamegraph-parsing"]},
    "analyze-caller-context": {"phase_roles": ["diagnose"], "requires_assets": ["source"], "optional_assets": ["telemetry"], "provides": ["callgraph_context"], "offline_capable": True, "relay_scriptable": False, "degrades_to": []},
    "decide-optimization": {"phase_roles": ["plan"], "requires_assets": ["source"], "optional_assets": ["telemetry", "binary"], "provides": ["optimization_plan"], "offline_capable": True, "relay_scriptable": False, "degrades_to": ["opt-quantify-and-decide"]},
    "opt-quantify-and-decide": {"phase_roles": ["plan"], "requires_assets": [], "optional_assets": ["source", "telemetry", "runtime"], "provides": ["prioritized_optimization_plan"], "offline_capable": True, "relay_scriptable": False, "degrades_to": []},
    "performance-library-selection": {"phase_roles": ["plan"], "requires_assets": [], "optional_assets": ["source", "telemetry"], "provides": ["library_recommendation"], "offline_capable": True, "relay_scriptable": False, "degrades_to": []},
    "compiler-flag-tuning": {"phase_roles": ["plan", "act"], "requires_assets": [], "optional_assets": ["source", "build", "binary"], "provides": ["compiler_flags_plan"], "offline_capable": True, "relay_scriptable": True, "degrades_to": []},
    "compiler-optimization": {"phase_roles": ["plan", "act"], "requires_assets": ["source"], "optional_assets": ["build", "binary"], "provides": ["compiler_optimization_plan"], "offline_capable": True, "relay_scriptable": True, "degrades_to": ["compiler-flag-tuning"]},
    "allocator-ab-trial": {"phase_roles": ["plan", "act", "verify"], "requires_assets": ["runtime"], "optional_assets": ["benchmark", "telemetry"], "provides": ["allocator_tuning_result"], "offline_capable": False, "relay_scriptable": True, "degrades_to": ["opt-quantify-and-decide"]},
    "apply-optimization": {"phase_roles": ["act"], "requires_assets": ["source"], "optional_assets": ["build"], "provides": ["code_patch"], "offline_capable": True, "relay_scriptable": False, "degrades_to": ["opt-quantify-and-decide"]},
    "apply-generic-optimization": {"phase_roles": ["act"], "requires_assets": ["source"], "optional_assets": ["build"], "provides": ["code_patch"], "offline_capable": True, "relay_scriptable": False, "degrades_to": []},
    "apply-vectorization": {"phase_roles": ["act"], "requires_assets": ["source"], "optional_assets": ["build", "binary"], "provides": ["simd_code_patch"], "offline_capable": True, "relay_scriptable": False, "degrades_to": []},
    "alternating-ab-protocol": {"phase_roles": ["verify"], "requires_assets": ["runtime", "benchmark"], "optional_assets": ["binary"], "provides": ["ab_verdict"], "offline_capable": False, "relay_scriptable": True, "degrades_to": ["binary-compile-forensics", "adversarial-review"]},
    "opt-acceptance-gate": {"phase_roles": ["verify"], "requires_assets": ["benchmark"], "optional_assets": ["runtime", "telemetry"], "provides": ["acceptance_verdict"], "offline_capable": True, "relay_scriptable": True, "degrades_to": ["adversarial-review"]},
    "opt-anti-fake-speedup": {"phase_roles": ["verify"], "requires_assets": [], "optional_assets": ["source", "benchmark", "telemetry"], "provides": ["validity_audit"], "offline_capable": True, "relay_scriptable": False, "degrades_to": ["adversarial-review"]},
    "verify-optimization": {"phase_roles": ["verify"], "requires_assets": ["source", "build", "benchmark"], "optional_assets": ["runtime"], "provides": ["verification_report"], "offline_capable": False, "relay_scriptable": True, "degrades_to": ["binary-compile-forensics", "adversarial-review"]},
    "adversarial-review": {"phase_roles": ["verify"], "requires_assets": [], "optional_assets": ["source", "telemetry", "binary"], "provides": ["adversarial_audit"], "offline_capable": True, "relay_scriptable": False, "degrades_to": []},
    "kpbot-adaptive-optimizer": {"phase_roles": ["probe", "diagnose", "plan", "act", "verify"], "requires_assets": [], "optional_assets": ["source", "build", "binary", "runtime", "telemetry", "benchmark"], "provides": ["adaptive_workflow_plan", "evidence_ledger", "deliverable_report"], "offline_capable": True, "relay_scriptable": True, "degrades_to": []},
}

_LS_VALID_ASSETS = ("source", "build", "binary", "runtime", "telemetry", "benchmark")
_LS_VALID_ROLES = ("probe", "diagnose", "plan", "act", "verify")
_LS_COLLECT_HINTS = ("collect", "collector", "profil", "perf stat", "perf record", "perf-collect", "kperf", "ebpf", "snoop", "trace", "nmon", "py-spy", "arthas", "capture", "采样", "采集", "火焰图", "抓取")
_LS_READONLY_HINTS = ("query", "knowledge", "advisor", "review", "audit", "diagnos", "analysis", "parse", "parsing", "visualize", "report", "forensics", "只读", "查询", "解读", "排查", "归因")
_LS_CONFIG_MUTATE_HINTS = ("deploy", "install", "tuning", "tuner", "affinity", "bios", "sysctl", "parameter", "switch", "expansion", "部署", "安装", "调优", "绑核", "参数", "扩容")
_LS_CODE_MUTATE_HINTS = ("vectoriz", "codegen", "patch", "refactor", "eliminat", "unroll", "prefetch", "inline", "asm", "kernel-optimize", "graph-optimize", "apply-", "fix-code", "向量化", "补丁", "改写", "源码", "算子优化", "图优化")
_LS_SUBTASK_HINTS = ("spawn_subagent", "subagent", "Task(", "子代理", "多阶段流水线", "主编排")
_LS_OFFLINE_TELEMETRY_HINTS = ("flamegraph", "topdown", "perf-report", "parsing", "advisor", "spe-event-aggregation", "离线", "火焰图解析", "解读")
_LS_BINARY_HINTS = ("binary", "disassembl", "objdump", "elf", "instruction-attribution", "register-pressure", "反汇编", "二进制")
_LS_VERIFY_HINTS = ("verify", "acceptance", "ab-protocol", "ab-test", "ab-trial", "anti-fake-speedup", "adversarial-review", "验收", "对拍", "评审")
_LS_PLAN_HINTS = ("decide", "quantify", "selection", "advisor", "compiler-flag", "compiler-optimization", "strategy", "决策", "选型", "编译选项")
_LS_PROBE_HINTS = ("onboarding", "baseline", "gather-context", "use-analysis", "environment-check", "摸底", "基线", "体检")


def _parse_frontmatter_and_body(text: str) -> tuple[dict[str, str], str]:
    """Parse YAML frontmatter preserving block scalars (`>`, `|`, `>-`, `|-`) and indented continuations."""
    fm_re = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.S)
    m = fm_re.match(text)
    if not m:
        return {}, text
    fm: dict[str, str] = {}
    current_key: str | None = None
    for line in m.group(1).splitlines():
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
    return fm, text[m.end() :]


def _parse_simple_yaml(yaml_path: Path) -> dict[str, Any]:
    """Pure-stdlib reader for skill.yaml top-level fields and nested `adaptive:`/`supervisor:` blocks."""
    if not yaml_path.is_file():
        return {}
    text = yaml_path.read_text(encoding="utf-8", errors="replace")
    try:
        import yaml  # type: ignore

        loaded = yaml.safe_load(text)
        if isinstance(loaded, dict):
            return loaded
    except Exception:
        pass

    def scalar(val: str) -> Any:
        v = val.strip()
        if v == "" or v.lower() in ("null", "~"):
            return None
        if v.lower() == "true":
            return True
        if v.lower() == "false":
            return False
        if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
            return v[1:-1]
        if v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            return [scalar(x) for x in inner.split(",") if x.strip()] if inner else []
        return v

    result: dict[str, Any] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent == 0 and ":" in stripped:
            k, _, rest = stripped.partition(":")
            k = k.strip().strip("\"'")
            rest = rest.strip()
            i += 1
            if rest in (">", "|", ">-", "|-"):
                buf: list[str] = []
                while i < len(lines) and (not lines[i].strip() or (len(lines[i]) - len(lines[i].lstrip(" "))) > 0):
                    if lines[i].strip():
                        buf.append(lines[i].strip())
                    i += 1
                result[k] = " ".join(buf)
            elif rest == "":
                nested_dict: dict[str, Any] = {}
                nested_list: list[Any] = []
                while i < len(lines):
                    sub = lines[i]
                    sub_s = sub.strip()
                    if not sub_s or sub_s.startswith("#"):
                        i += 1
                        continue
                    sub_ind = len(sub) - len(sub.lstrip(" "))
                    if sub_ind == 0:
                        break
                    if sub_s.startswith("- "):
                        nested_list.append(scalar(sub_s[2:]))
                    elif ":" in sub_s:
                        sk, _, sv = sub_s.partition(":")
                        sk = sk.strip().strip("\"'")
                        sv = sv.strip()
                        if sv == "":
                            sub_items: list[Any] = []
                            j = i + 1
                            while j < len(lines):
                                ss = lines[j].strip()
                                if not ss or ss.startswith("#"):
                                    j += 1
                                    continue
                                if (len(lines[j]) - len(lines[j].lstrip(" "))) <= sub_ind:
                                    break
                                if ss.startswith("- "):
                                    sub_items.append(scalar(ss[2:]))
                                j += 1
                            nested_dict[sk] = sub_items
                            i = j
                            continue
                        nested_dict[sk] = scalar(sv)
                    i += 1
                if nested_dict:
                    result[k] = nested_dict
                elif nested_list:
                    result[k] = nested_list
                else:
                    result[k] = None
            else:
                result[k] = scalar(rest)
        else:
            i += 1
    return result


def _ls_dedupe_valid(values: list[str], allowed: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    for v in values:
        if v in allowed and v not in out:
            out.append(v)
    return out


def _infer_live_execution(
    skill_id: str,
    skill_type: str,
    layer: str,
    description: str,
    body: str,
    supervisor_cfg: dict[str, Any] | None,
) -> dict[str, Any]:
    """Mirror tools/build_capability_index.py:infer_execution_traits identically."""
    hay = f"{skill_id} {description}".lower()
    spawns_subtasks = skill_type == "workflow" or any(h.lower() in body.lower() for h in _LS_SUBTASK_HINTS)

    sup_action = str((supervisor_cfg or {}).get("action") or "").lower()
    if skill_type == "knowledge":
        mode = "readonly"
    elif skill_type == "workflow":
        mode = "orchestrate"
    elif sup_action in ("diagnose", "analyze", "query"):
        mode = "collect" if any(h in hay for h in _LS_COLLECT_HINTS) else "readonly"
    elif any(h in hay for h in _LS_COLLECT_HINTS) and not any(h in hay for h in _LS_CODE_MUTATE_HINTS) and layer != "optimize":
        mode = "collect"
    elif layer == "optimize" or any(h in hay for h in _LS_CODE_MUTATE_HINTS):
        if any(k in skill_id for k in ("collect", "capture", "profile", "profiler")):
            mode = "collect"
        else:
            mode = "mutate_code" if not any(h in hay for h in _LS_READONLY_HINTS) or "apply" in skill_id or "optimization" in skill_id else "readonly"
    elif layer == "tune" and any(h in hay for h in _LS_CONFIG_MUTATE_HINTS):
        mode = "mutate_config"
    elif any(h in hay for h in _LS_READONLY_HINTS):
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
    collects_live = mode in ("collect", "orchestrate") or any(h in hay for h in _LS_COLLECT_HINTS)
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


def _infer_live_adaptive(
    skill_id: str,
    skill_type: str,
    layer: str,
    description: str,
    execution: dict[str, Any],
    yaml_adaptive: dict[str, Any] | None,
    has_skill_yaml: bool,
) -> dict[str, Any]:
    """Mirror tools/build_capability_index.py:infer_adaptive_contract, fail-closed when skill.yaml is absent."""
    if skill_id in LIVE_SCAN_ADAPTIVE_OVERRIDES:
        base = dict(LIVE_SCAN_ADAPTIVE_OVERRIDES[skill_id])
    elif not has_skill_yaml:
        # Fail-closed for unknown user skills lacking skill.yaml metadata
        base = {
            "phase_roles": ["diagnose"],
            "requires_assets": ["source", "runtime"],
            "optional_assets": [],
            "provides": ["installed_skill_output"],
            "offline_capable": False,
            "relay_scriptable": False,
            "degrades_to": [],
            "inferred_unknown": True,
        }
    else:
        hay = f"{skill_id} {description}".lower()
        mode = execution["mode"]

        roles: list[str] = []
        if any(h in hay for h in _LS_PROBE_HINTS):
            roles.append("probe")
        if any(h in hay for h in _LS_VERIFY_HINTS):
            roles.append("verify")
        if any(h in hay for h in _LS_PLAN_HINTS):
            roles.append("plan")
        if mode in ("collect", "readonly") and not roles:
            roles.append("diagnose")
        elif mode in ("mutate_config", "mutate_code"):
            roles.append("act")
        elif mode == "orchestrate":
            roles = ["probe", "diagnose", "plan", "act", "verify"]
        if not roles:
            roles = ["diagnose"]

        req: list[str] = []
        opt: list[str] = []
        is_offline_telemetry = any(h in hay for h in _LS_OFFLINE_TELEMETRY_HINTS) and "collect" not in skill_id and "capture" not in skill_id
        is_binary = any(h in hay for h in _LS_BINARY_HINTS)

        if skill_type == "knowledge":
            req, opt = [], ["source", "telemetry", "binary"]
        elif is_offline_telemetry:
            req, opt = ["telemetry"], ["source", "binary"]
        elif is_binary and mode == "readonly":
            req, opt = ["binary"], ["source", "telemetry"]
        elif mode == "collect":
            req, opt = ["runtime"], ["telemetry", "binary"]
        elif mode == "mutate_config":
            req, opt = ["runtime"], ["benchmark", "telemetry"]
        elif mode == "mutate_code":
            req, opt = ["source"], ["build", "telemetry", "benchmark"]
        elif "verify" in roles:
            if "review" in skill_id or "audit" in skill_id:
                req, opt = [], ["source", "telemetry", "binary"]
            else:
                req, opt = ["runtime", "benchmark"], ["binary", "source"]
        elif mode == "orchestrate":
            if layer == "optimize":
                req, opt = ["source", "build"], ["runtime", "benchmark", "telemetry"]
            elif layer == "tune":
                req, opt = ["runtime"], ["telemetry", "benchmark"]
            else:
                req, opt = ["runtime"], ["source", "build", "telemetry", "benchmark"]
        else:
            if layer == "optimize":
                req, opt = ["source"], ["telemetry", "binary"]
            elif layer == "tune":
                req, opt = ["telemetry"], ["runtime"]
            else:
                req, opt = [], ["source", "telemetry", "runtime"]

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
        relay_scriptable = "runtime" in req or "build" in req or "benchmark" in req or mode in ("collect", "mutate_config")
        degrades_to: list[str] = []
        if "verify" in roles and "runtime" in req:
            degrades_to = ["binary-compile-forensics", "adversarial-review"]
        elif mode == "collect":
            degrades_to = ["flamegraph-parsing", "topdown-analysis-advisor"]

        base = {
            "phase_roles": _ls_dedupe_valid(roles, _LS_VALID_ROLES),
            "requires_assets": _ls_dedupe_valid(req, _LS_VALID_ASSETS),
            "optional_assets": _ls_dedupe_valid([a for a in opt if a not in req], _LS_VALID_ASSETS),
            "provides": provides,
            "offline_capable": offline_capable,
            "relay_scriptable": relay_scriptable,
            "degrades_to": degrades_to,
        }

    if isinstance(yaml_adaptive, dict):
        for key in ("phase_roles", "requires_assets", "optional_assets", "provides", "degrades_to"):
            if isinstance(yaml_adaptive.get(key), list):
                vals = [str(x) for x in yaml_adaptive[key]]
                if key == "phase_roles":
                    vals = _ls_dedupe_valid(vals, _LS_VALID_ROLES)
                elif key in ("requires_assets", "optional_assets"):
                    vals = _ls_dedupe_valid(vals, _LS_VALID_ASSETS)
                base[key] = vals
                if key == "requires_assets":
                    base.pop("inferred_unknown", None)
        for key in ("offline_capable", "relay_scriptable"):
            if isinstance(yaml_adaptive.get(key), bool):
                base[key] = yaml_adaptive[key]

    return base


def _live_scan_installed_skills(skills_root: Path) -> dict[str, Any]:
    """Standalone fail-closed fallback aligned with tools/build_capability_index.py rules."""
    entries: list[dict[str, Any]] = []
    if not skills_root.is_dir():
        return {"schema_version": 2, "generated_from": "live_scan", "capability_source": "live_scan", "skill_count": 0, "skills": []}

    for child in sorted(skills_root.iterdir()):
        if not child.is_dir():
            continue
        skill_md = child / "SKILL.md"
        if not skill_md.is_file():
            continue
        sid = child.name
        text = skill_md.read_text(encoding="utf-8", errors="replace")
        fm, body = _parse_frontmatter_and_body(text)
        skill_yaml_path = child / "skill.yaml"
        has_skill_yaml = skill_yaml_path.is_file()
        yaml_data = _parse_simple_yaml(skill_yaml_path) if has_skill_yaml else {}
        desc = (fm.get("description") or str(yaml_data.get("description") or "")).strip()
        skill_type = str(yaml_data.get("type") or "tool").lower()
        layer = str(yaml_data.get("layer") or "both").lower()
        domain = str(yaml_data.get("domain") or "installed")
        subdomain = yaml_data.get("subdomain")
        sup_cfg = yaml_data.get("supervisor") if isinstance(yaml_data.get("supervisor"), dict) else None
        yaml_adaptive = yaml_data.get("adaptive") if isinstance(yaml_data.get("adaptive"), dict) else None

        execution = _infer_live_execution(sid, skill_type, layer, desc, body, sup_cfg)
        adaptive = _infer_live_adaptive(sid, skill_type, layer, desc, execution, yaml_adaptive, has_skill_yaml)

        record: dict[str, Any] = {
            "id": sid,
            "package": str(yaml_data.get("package") or "installed"),
            "skill_uri": f"skill://{sid}",
            "domain": domain,
            "layer": layer,
            "tags": sorted(_tokenize(f"{sid} {domain} {subdomain or ''} {desc}"))[:28],
            "when": desc[:260],
            "execution": execution,
            "adaptive": adaptive,
            "source_ref": "live-scan",
        }
        if subdomain:
            record["subdomain"] = str(subdomain)
        entries.append(record)

    return {
        "schema_version": 2,
        "generated_from": str(skills_root),
        "capability_source": "live_scan",
        "skill_count": len(entries),
        "skills": entries,
    }


_MEM_CAPABILITIES_CACHE: dict[Path, dict[str, Any]] = {}


def _derive_repo_capabilities(repo_root: Path) -> dict[str, Any] | None:
    """In a clean KPBot source checkout without materialized catalog/capabilities.json,
    derive the full capability index in memory via tools/build_capability_index.py."""
    builder_path = repo_root / "tools" / "build_capability_index.py"
    if not builder_path.is_file() or not (repo_root / "skills").is_dir():
        return None
    cached = _MEM_CAPABILITIES_CACHE.get(repo_root)
    if cached is not None:
        return cached
    import importlib.util
    import sys

    tools_dir = str(repo_root / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    spec = importlib.util.spec_from_file_location("_kpbot_build_capability_index", builder_path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    doc = mod.build_index(repo_root)
    doc.setdefault("capability_source", "catalog")
    _MEM_CAPABILITIES_CACHE[repo_root] = doc
    return doc


def load_capabilities(path: Path | None = None) -> dict[str, Any]:
    cap_path = find_capabilities_path(path)
    if cap_path is not None:
        doc = json.loads(cap_path.read_text(encoding="utf-8"))
        doc.setdefault("capability_source", "catalog")
        return doc
    if path is None:
        # Clean source checkout: scripts/ -> kpbot-adaptive-optimizer/ -> workflows/ -> skills/ -> <repo_root>/
        here = Path(__file__).resolve()
        if len(here.parents) > 4:
            derived = _derive_repo_capabilities(here.parents[4])
            if derived is not None:
                return derived
    # Standalone project installation: scripts/ -> kpbot-adaptive-optimizer/ -> <skills_root>/
    skills_root = Path(__file__).resolve().parents[2]
    return _live_scan_installed_skills(skills_root)


def _tokenize(text: str) -> set[str]:
    out: set[str] = set()
    for m in TOKEN_RE.finditer((text or "").lower()):
        tok = m.group(0)
        out.add(tok)
        if "-" in tok:
            out.update(p for p in tok.split("-") if len(p) >= 2)
    return out


def classify_capabilities(
    capabilities_doc: dict[str, Any],
    manifest: dict[str, Any],
) -> dict[str, Any]:
    """Three-state hard filter & relevance scorer over all catalog skills."""
    assets = manifest["assets"]
    states = {k: assets[k]["state"] for k in ASSET_KEYS}
    query_tokens = _tokenize(manifest.get("problem_statement", ""))
    for hint in manifest.get("domain_hints", []):
        query_tokens.update(_tokenize(hint))
    for lang in manifest.get("languages", []):
        query_tokens.update(_tokenize(lang))

    buckets: dict[str, list[dict[str, Any]]] = {
        "runnable_direct": [],
        "runnable_relay": [],
        "blocked_missing_asset": [],
        "action_blocked": [],
    }
    by_id: dict[str, dict[str, Any]] = {}

    for rec in capabilities_doc.get("skills", []):
        sid = rec["id"]
        if sid == "kpbot-adaptive-optimizer":
            continue
        adaptive = rec.get("adaptive") or {}
        execution = rec.get("execution") or {}
        req_assets = list(adaptive.get("requires_assets") or [])

        # Relevance score
        skill_tokens = set(rec.get("tags") or []) | _tokenize(sid) | _tokenize(rec.get("when", ""))
        overlap = query_tokens & skill_tokens
        score = len(overlap) * 2
        if rec.get("domain") in manifest.get("domain_hints", []):
            score += 4
        if rec.get("subdomain") in manifest.get("domain_hints", []):
            score += 5

        missing = [a for a in req_assets if states.get(a, "absent") == "absent"]
        relay_assets = [a for a in req_assets if states.get(a) == "manual_relay"]

        status: str
        reason: str
        relay_zones: list[str] = []

        if missing:
            status = "blocked_missing_asset"
            reason = f"missing assets: {', '.join(missing)}"
        elif assets["runtime"].get("access") == "readonly" and execution.get("mutates_environment"):
            status = "action_blocked"
            reason = "runtime is readonly; mutating environment is disallowed"
        elif assets["source"].get("access") == "readonly" and execution.get("mutates_source"):
            status = "action_blocked"
            reason = "source is readonly; mutating source is disallowed"
        elif relay_assets:
            if adaptive.get("relay_scriptable", False) or any(
                r in ("probe", "diagnose", "verify") for r in (adaptive.get("phase_roles") or [])
            ):
                status = "runnable_relay"
                relay_zones = sorted({assets[a].get("zone", f"{a}-zone") for a in relay_assets})
                reason = f"requires manual relay in zone(s): {', '.join(relay_zones)}"
            else:
                status = "blocked_missing_asset"
                reason = f"requires direct access to {', '.join(relay_assets)} (not relay-scriptable)"
        else:
            status = "runnable_direct"
            reason = "all required assets directly reachable"

        item = {
            "id": sid,
            "package": rec.get("package"),
            "skill_uri": rec.get("skill_uri", f"skill://{sid}"),
            "layer": rec.get("layer"),
            "domain": rec.get("domain"),
            "phase_roles": adaptive.get("phase_roles") or ["diagnose"],
            "requires_assets": req_assets,
            "provides": adaptive.get("provides") or [],
            "offline_capable": bool(adaptive.get("offline_capable", False)),
            "relay_scriptable": bool(adaptive.get("relay_scriptable", False)),
            "degrades_to": adaptive.get("degrades_to") or [],
            "execution_mode": execution.get("mode", "readonly"),
            "source_ref": rec.get("source_ref"),
            "when": rec.get("when", ""),
            "status": status,
            "reason": reason,
            "missing_assets": missing,
            "relay_zones": relay_zones,
            "score": score,
        }
        buckets[status].append(item)
        by_id[sid] = item

    for k in buckets:
        buckets[k].sort(key=lambda x: (-x["score"], x["id"]))

    return {
        "summary": {k: len(v) for k, v in buckets.items()},
        "buckets": buckets,
        "by_id": by_id,
    }


def _language_compatible(skill_id: str, manifest: dict[str, Any]) -> bool:
    langs = set(manifest.get("languages") or []) | set(manifest.get("domain_hints") or [])
    if skill_id.startswith("go-") and langs and not ({"go", "golang"} & langs):
        return False
    if skill_id.startswith("rust-") and langs and "rust" not in langs:
        return False
    return True


def _pick_domain_specialists(
    classified: dict[str, Any],
    manifest: dict[str, Any],
    *,
    allow_code_mutate: bool,
    allow_config_mutate: bool,
    limit: int = 2,
) -> list[dict[str, Any]]:
    """Select high-confidence domain specialist skills matching manifest domain_hints."""
    by_id = classified["by_id"]
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()

    # 1. Curated domain hints first
    for domain in manifest.get("domain_hints", []):
        mapping = DOMAIN_SKILL_HINTS.get(domain)
        if not mapping:
            continue
        candidates: list[str] = []
        if allow_code_mutate:
            candidates.extend(mapping.get("optimize", []))
        if allow_config_mutate:
            candidates.extend(mapping.get("tune", []))
        for sid in candidates:
            if not _language_compatible(sid, manifest):
                continue
            item = by_id.get(sid)
            if item and item["status"] in ("runnable_direct", "runnable_relay") and sid not in seen:
                seen.add(sid)
                selected.append(item)
                if len(selected) >= limit:
                    return selected

    # 2. Fallback: high-scoring domain skills from runnable_direct
    core_generic = {
        "flamegraph-parsing", "topdown-analysis-advisor", "topdown-quality-diagnosis",
        "kptools-perf-collect", "kptools-kperf-topdown-capture", "opt-onboarding-and-baseline",
        "use-analysis", "gather-context", "analyze-hotspot", "analyze-caller-context",
        "decide-optimization", "opt-quantify-and-decide", "apply-optimization",
        "binary-compile-forensics", "alternating-ab-protocol", "opt-acceptance-gate",
        "adversarial-review", "allocator-ab-trial", "compiler-flag-tuning",
    }
    for item in classified["buckets"]["runnable_direct"]:
        if item["score"] < 4 or item["id"] in core_generic or item["id"] in seen:
            continue
        if item["execution_mode"] == "mutate_code" and not allow_code_mutate:
            continue
        if item["execution_mode"] == "mutate_config" and not allow_config_mutate:
            continue
        if item["execution_mode"] == "orchestrate":
            continue
        seen.add(item["id"])
        selected.append(item)
        if len(selected) >= limit:
            break
    return selected


def _make_node(
    node_id: str,
    phase: str,
    title: str,
    skill_id: str,
    *,
    execution_mode: str = "direct",
    zone: str = "local",
    depends_on: list[str] | None = None,
    track: str = "main",
    target_confidence: str = "L3_INFERRED",
    degraded_from: str | None = None,
    rationale: str = "",
    node_type: str = "skill",
    relay_kind: str | None = None,
    covered_skills: list[str] | None = None,
    expected_outputs: list[dict[str, Any]] | None = None,
    by_id: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    rec = (by_id or {}).get(skill_id)
    node: dict[str, Any] = {
        "id": node_id,
        "node_type": node_type,
        "phase": phase,
        "title": title,
        "skill_id": skill_id,
        "skill_uri": rec["skill_uri"] if rec else f"skill://{skill_id}",
        "source_ref": rec.get("source_ref") if rec else None,
        "execution_mode": execution_mode,
        "zone": zone,
        "track": track,
        "depends_on": list(depends_on or []),
        "target_confidence": target_confidence,
        "degraded_from": degraded_from,
        "rationale": rationale,
        "status": "pending",
    }
    if node_type == "relay_checkpoint":
        node["relay_kind"] = relay_kind or "custom"
        node["covered_skills"] = list(covered_skills or [])
        node["expected_outputs"] = expected_outputs or _default_expected_outputs(node["relay_kind"])
    return node


def _build_missing_asset_advisory(manifest: dict[str, Any]) -> list[dict[str, str]]:
    assets = manifest["assets"]
    advisories: list[dict[str, str]] = []
    if assets["runtime"]["state"] == "absent":
        advisories.append({
            "missing_asset": "runtime",
            "unlocks": "实时 PMU/Top-Down/火焰图采集与系统配置调优（Tier-B）",
            "minimal_action": "提供目标机只读采集输出（如 perf stat -d / perf record 折叠栈）或开通 SSH / manual_relay 摆渡",
        })
    if assets["build"]["state"] == "absent":
        advisories.append({
            "missing_asset": "build",
            "unlocks": "源码补丁重编与二进制反汇编门控（Tier-C L2 / Tier-A）",
            "minimal_action": "提供独立编译机 manual_relay 摆渡，或本地配置 aarch64 交叉编译链",
        })
    if assets["source"]["state"] == "absent":
        advisories.append({
            "missing_asset": "source",
            "unlocks": "热点源码行级白盒归因与算子/数据结构改造（Tier-A）",
            "minimal_action": "提供热点模块只读源码片段或完整仓库路径",
        })
    if assets["benchmark"]["state"] == "absent":
        advisories.append({
            "missing_asset": "benchmark",
            "unlocks": "交替 AB/BA 实测统计裁决（L1_MEASURED 置信度）",
            "minimal_action": "提供可复现的压测命令或单函数 Microbenchmark",
        })
    return advisories


def compose_workflow(
    manifest: dict[str, Any],
    capabilities_doc: dict[str, Any],
    *,
    preserved_nodes: dict[str, dict[str, Any]] | None = None,
    replan_reason: str | None = None,
) -> dict[str, Any]:
    """Synthesize a tailored dynamic workflow DAG from manifest + capabilities."""
    classified = classify_capabilities(capabilities_doc, manifest)
    by_id = classified["by_id"]
    assets = manifest["assets"]
    archetype = manifest["scenario_archetype"]
    tier = manifest["deliverable_tier"]

    nodes: list[dict[str, Any]] = []
    degradations: list[dict[str, str]] = []

    if archetype == "S1_OFFLINE_TELEMETRY":
        # Pure offline flamegraph + Top-Down diagnosis
        nodes.append(_make_node(
            "n1_probe_telemetry", "probe", "离线观测文件体检与采样质量审计",
            "topdown-quality-diagnosis",
            target_confidence="L3_INFERRED",
            rationale="验证离线火焰图与 Top-Down 数据完整性和可信度，识别缺失指标。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n2_diagnose_flamegraph", "diagnose", "离线火焰图热点与调用栈解析",
            "flamegraph-parsing",
            depends_on=["n1_probe_telemetry"],
            target_confidence="L3_INFERRED",
            rationale="提取 Top 热点函数、调用栈占比及系统/用户态时间分布。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n3_diagnose_topdown", "diagnose", "Top-Down 微架构瓶颈归因",
            "topdown-analysis-advisor",
            depends_on=["n1_probe_telemetry"],
            target_confidence="L3_INFERRED",
            rationale="定位 Frontend/Backend/Bad-Speculation/Retiring 与 Memory/Core Bound 主矛盾。",
            by_id=by_id,
        ))
        plan_deps = ["n2_diagnose_flamegraph", "n3_diagnose_topdown"]
        specs = _pick_domain_specialists(classified, manifest, allow_code_mutate=False, allow_config_mutate=False, limit=1)
        for idx, sp in enumerate(specs, 1):
            nid = f"n3d_domain_{idx}"
            nodes.append(_make_node(
                nid, "diagnose", f"领域专项离线诊断 ({sp['id']})", sp["id"],
                depends_on=["n2_diagnose_flamegraph"],
                target_confidence="L3_INFERRED",
                rationale=f"命中领域线索 {manifest.get('domain_hints')}，补充领域专项机理分析。",
                by_id=by_id,
            ))
            plan_deps.append(nid)
        nodes.append(_make_node(
            "n4_plan_recommendations", "plan", "根因假设树、调优清单与最小补采方案",
            "opt-quantify-and-decide",
            depends_on=plan_deps,
            target_confidence="L3_INFERRED",
            rationale="按收益/风险排序输出可执行调优建议，并反推最小补采命令单。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n5_verify_adversarial", "verify", "反方对抗评审（防无实测过度推断）",
            "adversarial-review",
            depends_on=["n4_plan_recommendations"],
            target_confidence="L3_INFERRED",
            degraded_from="alternating-ab-protocol",
            rationale="因无运行环境与压测基准，验证阶段强制降级为对抗评审以排查归因盲区。",
            by_id=by_id,
        ))
        degradations.append({
            "slot": "verify",
            "original": "alternating-ab-protocol",
            "fallback": "adversarial-review",
            "reason": "runtime 与 benchmark 缺失，降级为离线对抗评审并标注 L3_INFERRED",
        })

    elif archetype == "S2_SOURCE_ONLY":
        # Source code only, no live runtime
        has_build_or_bin = assets["build"]["state"] == "direct" or assets["binary"]["state"] == "direct"
        nodes.append(_make_node(
            "n1_probe_source", "probe", "源码结构、依赖与构建选项指纹摸底",
            "gather-context",
            target_confidence="L3_INFERRED",
            rationale="扫描源码目录、语言生态与现有编译参数，锁定待审核心模块。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n2_diagnose_hotspot", "diagnose", "静态热点路径、访存与并发反模式分析",
            "analyze-hotspot",
            depends_on=["n1_probe_source"],
            target_confidence="L3_INFERRED",
            rationale="无实机采样时基于控制流、循环嵌套、锁粒度与数据结构做白盒瓶颈定位。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n3_diagnose_caller", "diagnose", "调用链与边界契约分析",
            "analyze-caller-context",
            depends_on=["n2_diagnose_hotspot"],
            target_confidence="L3_INFERRED",
            rationale="核实热函数上下游不变量，避免静态重构破坏正确性。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n4_plan_source", "plan", "源码与编译优化方案决策",
            "decide-optimization",
            depends_on=["n3_diagnose_caller"],
            target_confidence="L3_INFERRED",
            rationale="结合鲲鹏微架构特征确定算法/数据结构/SIMD/编译选项改造优先级。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n4b_plan_compiler", "plan", "鲲鹏编译选项与向量化策略建议",
            "compiler-flag-tuning",
            depends_on=["n1_probe_source"],
            target_confidence="L3_INFERRED",
            rationale="补充 `-mcpu`/`-O3`/LTO/PGO 等编译层收益建议。",
            by_id=by_id,
        ))
        specs = _pick_domain_specialists(classified, manifest, allow_code_mutate=True, allow_config_mutate=False, limit=1)
        act_skill = specs[0]["id"] if specs else "apply-optimization"
        nodes.append(_make_node(
            "n5_act_patch", "act", f"生成源码优化补丁 ({act_skill})",
            act_skill,
            depends_on=["n4_plan_source", "n4b_plan_compiler"],
            target_confidence="L2_STATIC_PROVEN" if has_build_or_bin else "L3_INFERRED",
            rationale="产出最小侵入源码补丁与预期指令/复杂度改善说明。",
            by_id=by_id,
        ))
        verify_deps = ["n5_act_patch"]
        if has_build_or_bin:
            nodes.append(_make_node(
                "n6a_verify_disasm", "verify", "本地构建与二进制反汇编静态审计",
                "binary-compile-forensics",
                depends_on=["n5_act_patch"],
                target_confidence="L2_STATIC_PROVEN",
                degraded_from="alternating-ab-protocol",
                rationale="有本地构建/二进制制品，静态核验指令生成、向量化与栈帧 Spill。",
                by_id=by_id,
            ))
            verify_deps.append("n6a_verify_disasm")
        nodes.append(_make_node(
            "n6b_verify_adversarial", "verify", "补丁正确性与性能假设对抗评审",
            "adversarial-review",
            depends_on=verify_deps,
            target_confidence="L2_STATIC_PROVEN" if has_build_or_bin else "L3_INFERRED",
            degraded_from="alternating-ab-protocol",
            rationale="无实机压测环境，通过反方评审校验潜在退化风险并输出实机验收手册。",
            by_id=by_id,
        ))
        degradations.append({
            "slot": "verify",
            "original": "alternating-ab-protocol",
            "fallback": "binary-compile-forensics + adversarial-review" if has_build_or_bin else "adversarial-review",
            "reason": "runtime 与 benchmark 缺失，验证槽位降级为静态审计/对抗评审",
        })

    elif archetype == "S3_RUNTIME_BLACKBOX":
        # Live runtime environment, no source code
        readonly_rt = assets["runtime"].get("access") == "readonly"
        has_bench = assets["benchmark"]["state"] == "direct"
        has_bin = assets["binary"]["state"] == "direct"
        nodes.append(_make_node(
            "n1_probe_baseline", "probe", "运行环境摸底与基线指纹锁定",
            "opt-onboarding-and-baseline",
            target_confidence="L1_MEASURED",
            rationale="采集硬件型号、NUMA 拓扑、OS/内核参数及当前服务基线状态。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n2_probe_use", "probe", "USE 系统资源瓶颈与容量上界分析",
            "use-analysis",
            depends_on=["n1_probe_baseline"],
            target_confidence="L1_MEASURED",
            rationale="排查 CPU/内存/IO/网络饱和度与错误计数，确定主瓶颈子系统。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n3_diagnose_perf", "diagnose", "实机 perf 热点采样与火焰图生成",
            "kptools-perf-collect",
            depends_on=["n2_probe_use"],
            target_confidence="L1_MEASURED",
            rationale="无源码场景下通过实时采样定位热符号、内核态开销与库函数热点。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n4_diagnose_topdown", "diagnose", "实机 Top-Down 微架构指标采集",
            "kptools-kperf-topdown-capture",
            depends_on=["n2_probe_use"],
            target_confidence="L1_MEASURED",
            rationale="获取硬件 PMU Top-Down 分布以识别访存/前端/后端瓶颈。",
            by_id=by_id,
        ))
        plan_deps = ["n3_diagnose_perf", "n4_diagnose_topdown"]
        if has_bin:
            nodes.append(_make_node(
                "n4b_diagnose_binary", "diagnose", "黑盒二进制编译指纹与反汇编取证",
                "binary-compile-forensics",
                depends_on=["n3_diagnose_perf"],
                target_confidence="L2_STATIC_PROVEN",
                rationale="核查黑盒二进制是否缺失 `-mcpu`/LSE/SIMD 优化或链接旧版基础库。",
                by_id=by_id,
            ))
            plan_deps.append("n4b_diagnose_binary")
        nodes.append(_make_node(
            "n5_plan_tune", "plan", "非改码系统与运行时调优方案决策",
            "opt-quantify-and-decide",
            depends_on=plan_deps,
            target_confidence="L3_INFERRED",
            rationale="在禁止改码约束下，规划内核参数、NUMA 绑核、内存分配器与运行时配置改动。",
            by_id=by_id,
        ))
        verify_deps = ["n5_plan_tune"]
        if not readonly_rt:
            specs = _pick_domain_specialists(classified, manifest, allow_code_mutate=False, allow_config_mutate=True, limit=1)
            act_skill = specs[0]["id"] if specs else "allocator-ab-trial"
            nodes.append(_make_node(
                "n6_act_config_tune", "act", f"执行系统/运行时配置调优 ({act_skill})",
                act_skill,
                depends_on=["n5_plan_tune"],
                target_confidence="L1_MEASURED" if has_bench else "L3_INFERRED",
                rationale="应用可回滚的系统参数、绑核策略或内存分配器配置变更。",
                by_id=by_id,
            ))
            verify_deps = ["n6_act_config_tune"]
        else:
            degradations.append({
                "slot": "act",
                "original": "config-mutation",
                "fallback": "readonly-tuning-checklist",
                "reason": "runtime 为 readonly，跳过在线变更，改为输出带回滚命令的变更脚本清单",
            })

        if has_bench and not readonly_rt:
            nodes.append(_make_node(
                "n7_verify_ab", "verify", "同机交替 AB/BA 压测与验收门控",
                "alternating-ab-protocol",
                depends_on=verify_deps,
                target_confidence="L1_MEASURED",
                rationale="执行交替对照测速并结合 opt-acceptance-gate 裁决净收益与护栏。",
                by_id=by_id,
            ))
        else:
            nodes.append(_make_node(
                "n7_verify_adversarial", "verify", "调优方案风险与回滚对抗评审",
                "adversarial-review",
                depends_on=verify_deps,
                target_confidence="L3_INFERRED",
                degraded_from="alternating-ab-protocol",
                rationale="因缺少压测基准或仅只读权限，验证降级为对抗评审并输出上线验证步骤。",
                by_id=by_id,
            ))
            degradations.append({
                "slot": "verify",
                "original": "alternating-ab-protocol",
                "fallback": "adversarial-review",
                "reason": "缺少可写压测闭环，验证降级为对抗评审",
            })

    elif archetype == "S4_SOURCE_RUNTIME_NO_BUILD":
        # Source + live runtime, NO build toolchain -> white-box diagnosis + Dual-Track!
        has_bench = assets["benchmark"]["state"] == "direct"
        readonly_rt = assets["runtime"].get("access") == "readonly"
        nodes.append(_make_node(
            "n1_probe_dual", "probe", "运行基线与源码上下文联合摸底",
            "opt-onboarding-and-baseline",
            target_confidence="L1_MEASURED",
            rationale="同时建立目标机硬件/运行基线与源码结构指纹。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n2_diagnose_live_perf", "diagnose", "实机热点与 Top-Down 采集",
            "kptools-perf-collect",
            depends_on=["n1_probe_dual"],
            target_confidence="L1_MEASURED",
            rationale="在运行环境抓取真实业务热点符号与调用栈。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n3_diagnose_whitebox", "diagnose", "实机热点映射至源码行白盒归因",
            "analyze-hotspot",
            depends_on=["n2_diagnose_live_perf"],
            target_confidence="L2_STATIC_PROVEN",
            rationale="将实机火焰图/PMU 热点精确对照源码逻辑，区分“运行时配置可解”与“必须改码重编”两类根因。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n4_plan_dualtrack", "plan", "双轨分流决策（A轨当场调参 vs B轨源码补丁）",
            "opt-quantify-and-decide",
            depends_on=["n3_diagnose_whitebox"],
            target_confidence="L3_INFERRED",
            rationale="因缺少编译环境，拆分为当场可落地的 A 轨非编译态调优与交外部编译的 B 轨源码补丁。",
            by_id=by_id,
        ))
        # Track A: Immediate runtime/config tuning
        if not readonly_rt:
            tune_specs = _pick_domain_specialists(classified, manifest, allow_code_mutate=False, allow_config_mutate=True, limit=1)
            track_a_skill = tune_specs[0]["id"] if tune_specs else "allocator-ab-trial"
            nodes.append(_make_node(
                "n5a_act_runtime_tune", "act", f"[A轨] 非编译态运行参数/分配器/亲和性调优 ({track_a_skill})",
                track_a_skill,
                depends_on=["n4_plan_dualtrack"],
                track="A_runtime_tune",
                target_confidence="L1_MEASURED" if has_bench else "L3_INFERRED",
                rationale="利用白盒理解的配置项、线程/内存参数或 LD_PRELOAD，无需重编即可立见实效。",
                by_id=by_id,
            ))
            nodes.append(_make_node(
                "n6a_verify_runtime", "verify", "[A轨] 实机前后对照/AB 实测验收",
                "alternating-ab-protocol" if has_bench else "use-analysis",
                depends_on=["n5a_act_runtime_tune"],
                track="A_runtime_tune",
                target_confidence="L1_MEASURED",
                rationale="在运行环境实测验收 A 轨收益与护栏，形成 L1_MEASURED 闭环。",
                by_id=by_id,
            ))
        # Track B: Source patch package for external build
        code_specs = _pick_domain_specialists(classified, manifest, allow_code_mutate=True, allow_config_mutate=False, limit=1)
        track_b_skill = code_specs[0]["id"] if code_specs else "apply-optimization"
        nodes.append(_make_node(
            "n5b_act_source_patch", "act", f"[B轨] 生成精准源码补丁包 ({track_b_skill})",
            track_b_skill,
            depends_on=["n4_plan_dualtrack"],
            track="B_source_patch",
            target_confidence="L3_INFERRED",
            rationale="针对必须修改源码的根因，输出最小侵入 git diff 补丁及编译参数建议。",
            by_id=by_id,
        ))
        nodes.append(_make_node(
            "n6b_verify_patch_review", "verify", "[B轨] 源码补丁对抗评审与外部编译验证包",
            "adversarial-review",
            depends_on=["n5b_act_source_patch"],
            track="B_source_patch",
            target_confidence="L3_INFERRED",
            degraded_from="verify-optimization",
            rationale="因缺少编译环境无法本地构建测试，B 轨降级为对抗评审并附外部编译机验证步骤。",
            by_id=by_id,
        ))
        degradations.append({
            "slot": "track_B_verify",
            "original": "verify-optimization",
            "fallback": "adversarial-review",
            "reason": "缺少 build 编译环境；A 轨当场实测闭环，B 轨源码补丁降级为对抗评审 + 外部编译交付包",
        })

    elif archetype == "S5_ISOLATED_RELAY":
        # Split-plane isolated environments -> Segment Partitioning with RELAY_CHECKPOINTs
        prev_ids: list[str] = []

        # Segment 0: Local source probe (if source is direct)
        if assets["source"]["state"] == "direct":
            nodes.append(_make_node(
                "n1_probe_local_source", "probe", "[Seg-0 本地] 源码指纹与采集方案规划",
                "gather-context",
                zone="local",
                target_confidence="L3_INFERRED",
                rationale="在本地先识别代码结构与关键热点符号，定制最小隔离采集清单。",
                by_id=by_id,
            ))
            prev_ids = ["n1_probe_local_source"]

        # Relay 1: Collect from isolated runtime / telemetry zone
        if assets["runtime"]["state"] == "manual_relay" or assets["telemetry"]["state"] == "manual_relay":
            rt_zone = assets["runtime"].get("zone") or assets["telemetry"].get("zone") or "runtime-zone"
            nodes.append(_make_node(
                "relay_01_collect", "diagnose", f"[人工摆渡-采集] 在 {rt_zone} 执行基线与性能采集",
                "kptools-perf-collect",
                execution_mode="manual_relay",
                zone=rt_zone,
                depends_on=prev_ids,
                target_confidence="L1_MEASURED",
                rationale="运行环境与本地物理隔离，打包自包含采集脚本由人工带至目标区运行并回传结果。",
                node_type="relay_checkpoint",
                relay_kind="collect",
                covered_skills=["opt-onboarding-and-baseline", "kptools-perf-collect", "kptools-kperf-topdown-capture"],
                by_id=by_id,
            ))
            prev_ids = ["relay_01_collect"]
        elif assets["telemetry"]["state"] == "direct":
            nodes.append(_make_node(
                "n2_diagnose_direct_tel", "diagnose", "[本地] 已有观测数据热点解析",
                "flamegraph-parsing",
                depends_on=prev_ids,
                target_confidence="L3_INFERRED",
                rationale="直接解析本地已获取的火焰图/Top-Down 观测数据。",
                by_id=by_id,
            ))
            prev_ids = ["n2_diagnose_direct_tel"]

        # Segment 1: Local white-box diagnosis + plan + patch
        if assets["source"]["state"] == "direct":
            nodes.append(_make_node(
                "n3_diagnose_whitebox", "diagnose", "[Seg-1 本地] 结合回传证据进行源码白盒归因",
                "analyze-hotspot",
                depends_on=prev_ids,
                target_confidence="L2_STATIC_PROVEN",
                rationale="将隔离运行区回传的热点/Top-Down 证据映射到源码函数与热循环。",
                by_id=by_id,
            ))
            nodes.append(_make_node(
                "n4_plan_opt", "plan", "[Seg-1 本地] 制定源码与构建优化方案",
                "decide-optimization",
                depends_on=["n3_diagnose_whitebox"],
                target_confidence="L3_INFERRED",
                rationale="结合微架构归因确定本轮最小侵入改动方案。",
                by_id=by_id,
            ))
            specs = _pick_domain_specialists(classified, manifest, allow_code_mutate=True, allow_config_mutate=False, limit=1)
            act_skill = specs[0]["id"] if specs else "apply-optimization"
            nodes.append(_make_node(
                "n5_act_patch", "act", f"[Seg-1 本地] 生成源码补丁 ({act_skill})",
                act_skill,
                depends_on=["n4_plan_opt"],
                target_confidence="L3_INFERRED",
                rationale="在本地源码树生成补丁并准备打包至隔离编译区。",
                by_id=by_id,
            ))
            prev_ids = ["n5_act_patch"]
        else:
            nodes.append(_make_node(
                "n4_plan_tune_local", "plan", "[Seg-1 本地] 基于回传数据生成系统/配置调优包",
                "opt-quantify-and-decide",
                depends_on=prev_ids,
                target_confidence="L3_INFERRED",
                rationale="无源码时基于隔离区采集数据规划可回滚的配置调优脚本。",
                by_id=by_id,
            ))
            prev_ids = ["n4_plan_tune_local"]

        # Relay 2: Build & disassemble in isolated build zone
        if assets["build"]["state"] == "manual_relay":
            bld_zone = assets["build"].get("zone", "build-zone")
            nodes.append(_make_node(
                "relay_02_build", "act", f"[人工摆渡-编译] 在 {bld_zone} 应用补丁、编译并导出反汇编",
                "compiler-flag-tuning",
                execution_mode="manual_relay",
                zone=bld_zone,
                depends_on=prev_ids,
                target_confidence="L2_STATIC_PROVEN",
                rationale="编译环境物理隔离，打包补丁与构建/反汇编导出脚本交由人工在编译区执行。",
                node_type="relay_checkpoint",
                relay_kind="build",
                covered_skills=["compiler-flag-tuning", "binary-compile-forensics"],
                by_id=by_id,
            ))
            nodes.append(_make_node(
                "n6_audit_static_local", "verify", "[Seg-2 本地] 回传反汇编与构建日志静态核验",
                "binary-compile-forensics",
                depends_on=["relay_02_build"],
                target_confidence="L2_STATIC_PROVEN",
                rationale="部署压测前先在本地核验指令生成与编译参数，拦截无效改动减少跨区空跑。",
                by_id=by_id,
            ))
            prev_ids = ["n6_audit_static_local"]

        # Relay 3: Deploy & run alternating A/B verification in isolated runtime/benchmark zone
        if assets["benchmark"]["state"] == "manual_relay" or assets["runtime"]["state"] == "manual_relay":
            ver_zone = assets["benchmark"].get("zone") or assets["runtime"].get("zone") or "runtime-zone"
            nodes.append(_make_node(
                "relay_03_verify", "verify", f"[人工摆渡-验收] 在 {ver_zone} 部署并执行交替 AB 压测",
                "alternating-ab-protocol",
                execution_mode="manual_relay",
                zone=ver_zone,
                depends_on=prev_ids,
                target_confidence="L1_MEASURED",
                rationale="打包部署、正确性校验、交替 AB 测速与一键回滚脚本，交由人工在压测区运行回传。",
                node_type="relay_checkpoint",
                relay_kind="verify",
                covered_skills=["alternating-ab-protocol", "opt-acceptance-gate"],
                by_id=by_id,
            ))
            nodes.append(_make_node(
                "n7_adjudicate_local", "verify", "[Seg-3 本地] 统计裁决与本轮收口",
                "opt-acceptance-gate",
                depends_on=["relay_03_verify"],
                target_confidence="L1_MEASURED",
                rationale="基于回传的交替 AB 压测日志做统计显著性裁决与收益定级。",
                by_id=by_id,
            ))
        else:
            nodes.append(_make_node(
                "n7_verify_adversarial", "verify", "[本地] 对抗评审收口",
                "adversarial-review",
                depends_on=prev_ids,
                target_confidence="L2_STATIC_PROVEN" if assets["build"]["state"] != "absent" else "L3_INFERRED",
                degraded_from="alternating-ab-protocol",
                rationale="缺少压测验证手段，降级为对抗评审。",
                by_id=by_id,
            ))
            degradations.append({
                "slot": "verify",
                "original": "alternating-ab-protocol",
                "fallback": "adversarial-review",
                "reason": "benchmark 缺失，降级为对抗评审",
            })

    else:
        # S0_FULL_DIRECT or CUSTOM_PARTIAL: assemble dynamically from available direct assets
        prev: list[str] = []
        if assets["runtime"]["state"] == "direct":
            nodes.append(_make_node(
                "n1_probe_env", "probe", "环境与硬件基线摸底", "opt-onboarding-and-baseline",
                target_confidence="L1_MEASURED", rationale="锁定运行环境与基线指标。", by_id=by_id,
            ))
            prev.append("n1_probe_env")
        if assets["source"]["state"] == "direct":
            nodes.append(_make_node(
                "n1b_probe_src", "probe", "源码上下文与构建指纹摸底", "gather-context",
                target_confidence="L3_INFERRED", rationale="摸底源码目录与编译配置。", by_id=by_id,
            ))
            prev.append("n1b_probe_src")
        if not prev and assets["binary"]["state"] == "direct":
            nodes.append(_make_node(
                "n1c_probe_bin", "probe", "二进制制品编译与符号指纹取证", "binary-compile-forensics",
                target_confidence="L2_STATIC_PROVEN", rationale="仅有二进制制品时先做编译指纹与热点反汇编取证。", by_id=by_id,
            ))
            prev.append("n1c_probe_bin")

        diag_ids: list[str] = []
        if assets["runtime"]["state"] == "direct":
            nodes.append(_make_node(
                "n2a_diag_perf", "diagnose", "实机热点采集与分析", "kptools-perf-collect",
                depends_on=prev, target_confidence="L1_MEASURED", rationale="采集运行热点。", by_id=by_id,
            ))
            diag_ids.append("n2a_diag_perf")
        elif assets["telemetry"]["state"] == "direct":
            nodes.append(_make_node(
                "n2a_diag_offline", "diagnose", "离线火焰图与 Top-Down 解析", "flamegraph-parsing",
                depends_on=prev, target_confidence="L3_INFERRED", rationale="解析离线观测文件。", by_id=by_id,
            ))
            diag_ids.append("n2a_diag_offline")
        if assets["source"]["state"] == "direct":
            nodes.append(_make_node(
                "n2b_diag_src", "diagnose", "源码热点与调用链诊断", "analyze-hotspot",
                depends_on=diag_ids or prev, target_confidence="L2_STATIC_PROVEN", rationale="定位源码级性能瓶颈。", by_id=by_id,
            ))
            diag_ids.append("n2b_diag_src")

        nodes.append(_make_node(
            "n3_plan", "plan", "优化方案与收益优先级决策",
            "decide-optimization" if assets["source"]["state"] == "direct" else "opt-quantify-and-decide",
            depends_on=diag_ids or prev,
            target_confidence="L3_INFERRED",
            rationale="综合当前全部证据排序优化方向。",
            by_id=by_id,
        ))
        act_deps = ["n3_plan"]
        if assets["source"]["state"] == "direct" and assets["source"].get("access") != "readonly":
            specs = _pick_domain_specialists(classified, manifest, allow_code_mutate=True, allow_config_mutate=False, limit=1)
            act_skill = specs[0]["id"] if specs else "apply-optimization"
            nodes.append(_make_node(
                "n4_act", "act", f"实施优化改动 ({act_skill})", act_skill,
                depends_on=["n3_plan"], target_confidence="L1_MEASURED" if assets["benchmark"]["state"] == "direct" else "L3_INFERRED",
                rationale="按决策方案实施代码优化。", by_id=by_id,
            ))
            act_deps = ["n4_act"]

        if assets["runtime"]["state"] == "direct" and assets["benchmark"]["state"] == "direct":
            nodes.append(_make_node(
                "n5_verify_ab", "verify", "交替 AB 压测与验收门控", "alternating-ab-protocol",
                depends_on=act_deps, target_confidence="L1_MEASURED",
                rationale="执行完整交替 AB 测速并按 opt-acceptance-gate 验收。", by_id=by_id,
            ))
        else:
            nodes.append(_make_node(
                "n5_verify_review", "verify", "静态核验与对抗评审", "adversarial-review",
                depends_on=act_deps, target_confidence="L2_STATIC_PROVEN" if assets["binary"]["state"] == "direct" else "L3_INFERRED",
                degraded_from="alternating-ab-protocol",
                rationale="缺少完整实机压测闭环，降级为对抗评审。", by_id=by_id,
            ))
            degradations.append({
                "slot": "verify",
                "original": "alternating-ab-protocol",
                "fallback": "adversarial-review",
                "reason": "缺少完整运行+压测闭环，验证降级为对抗评审",
            })

    # Preserve previously completed node statuses on replan
    if preserved_nodes:
        for node in nodes:
            old = preserved_nodes.get(node["id"])
            if old and old.get("status") == "completed":
                node["status"] = "completed"
                node["completed_at"] = old.get("completed_at")

    # Group contiguous segments for clarity
    segments: list[dict[str, Any]] = []
    seg_idx = 0
    current_seg: dict[str, Any] | None = None
    for node in nodes:
        mode = node["execution_mode"]
        zone = node["zone"]
        if current_seg is None or current_seg["mode"] != mode or current_seg["zone"] != zone:
            current_seg = {
                "segment_id": f"seg_{seg_idx}",
                "mode": mode,
                "zone": zone,
                "node_ids": [node["id"]],
            }
            segments.append(current_seg)
            seg_idx += 1
        else:
            current_seg["node_ids"].append(node["id"])

    return {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run_id": manifest["run_id"],
        "scenario_archetype": archetype,
        "deliverable_tier": tier,
        "interaction_mode": manifest["interaction_mode"],
        "capability_source": capabilities_doc.get("capability_source", "catalog"),
        "replan_reason": replan_reason,
        "delegation_candidate": manifest.get("delegation_candidate"),
        "capability_filter_summary": classified["summary"],
        "top_runnable_direct": [
            {"id": x["id"], "phase_roles": x["phase_roles"], "score": x["score"]}
            for x in classified["buckets"]["runnable_direct"][:15]
        ],
        "top_runnable_relay": [
            {"id": x["id"], "relay_zones": x["relay_zones"], "score": x["score"]}
            for x in classified["buckets"]["runnable_relay"][:10]
        ],
        "nodes": nodes,
        "segments": segments,
        "degradations": degradations,
        "missing_asset_advisories": _build_missing_asset_advisory(manifest),
    }


def render_workflow_markdown(workflow: dict[str, Any], manifest: dict[str, Any]) -> str:
    lines = [
        f"# 动态性能优化工作流规划（`{workflow['run_id']}`）",
        "",
        f"- **场景原型**：`{workflow['scenario_archetype']}`",
        f"- **交付上限**：`{workflow['deliverable_tier']}`（最高置信度：`{manifest.get('max_confidence')}`）",
        f"- **交互模式**：`{workflow['interaction_mode']}`",
        f"- **能力索引来源**：`{workflow.get('capability_source', 'catalog')}`",
        f"- **问题目标**：{manifest.get('problem_statement') or '（未指定）'}",
        f"- **领域线索**：`{', '.join(manifest.get('domain_hints') or []) or '通用'}`",
        f"- **能力筛选统计**：`direct={workflow['capability_filter_summary'].get('runnable_direct', 0)}`, "
        f"`relay={workflow['capability_filter_summary'].get('runnable_relay', 0)}`, "
        f"`missing_asset={workflow['capability_filter_summary'].get('blocked_missing_asset', 0)}`, "
        f"`action_blocked={workflow['capability_filter_summary'].get('action_blocked', 0)}`",
        "",
    ]
    if workflow.get("capability_source") == "live_scan":
        lines.extend([
            "> **提示（`live_scan` 独立安装回退模式）**：当前工作目录未找到 `catalog/capabilities.json`，已自动扫描同级已安装技能的 `SKILL.md` 与 `skill.yaml` 并按 fail-closed 策略执行三态资产过滤（无法确认零资产只读的未知技能默认拦截）。",
            "",
        ])
    if workflow.get("delegation_candidate"):
        dc = workflow["delegation_candidate"]
        lines.extend([
            f"> **委托提示**：{dc['reason']}（推荐：`{dc['recommended_skill']}`）",
            "",
        ])

    lines.extend([
        "## 执行拓扑节点清单",
        "",
        "| 节点 ID | Phase | 轨道 | 方式 / 区域 | Skill | 依赖 | 目标置信度 | 状态 |",
        "|---|---|---|---|---|---|---|---|",
    ])
    for n in workflow["nodes"]:
        deps = ", ".join(n["depends_on"]) or "-"
        mode_zone = f"{n['execution_mode']}@{n['zone']}"
        lines.append(
            f"| `{n['id']}` | `{n['phase']}` | `{n['track']}` | `{mode_zone}` | `{n['skill_id']}` | `{deps}` | `{n['target_confidence']}` | `{n['status']}` |"
        )

    if workflow.get("degradations"):
        lines.extend(["", "## 缺失资产降级说明", ""])
        for d in workflow["degradations"]:
            lines.append(f"- **{d['slot']}**：原 `{d['original']}` → 降级为 `{d['fallback']}`（{d['reason']}）")

    if workflow.get("missing_asset_advisories"):
        lines.extend(["", "## 补齐资产升级指引", ""])
        for a in workflow["missing_asset_advisories"]:
            lines.append(f"- 补齐 **`{a['missing_asset']}`** 可解锁：{a['unlocks']}（最小动作：{a['minimal_action']}）")
    lines.append("")
    return "\n".join(lines)


def render_workflow_html(workflow: dict[str, Any], manifest: dict[str, Any], state: dict[str, Any] | None = None) -> str:
    """Render a standalone interactive HTML topology visualizer for the dynamic DAG."""
    nodes = workflow["nodes"]
    # Compute simple topological layer coordinates for SVG boxes
    depth_map: dict[str, int] = {}
    for n in nodes:
        d = 0
        for dep in n["depends_on"]:
            d = max(d, depth_map.get(dep, 0) + 1)
        depth_map[n["id"]] = d

    by_layer: dict[int, list[dict[str, Any]]] = {}
    for n in nodes:
        by_layer.setdefault(depth_map[n["id"]], []).append(n)

    box_w, box_h = 220, 88
    gap_x, gap_y = 64, 34
    pad_x, pad_y = 40, 44

    coords: dict[str, tuple[int, int]] = {}
    max_rows = max((len(v) for v in by_layer.values()), default=1)
    max_cols = max(by_layer.keys(), default=0) + 1
    svg_w = max(860, pad_x * 2 + max_cols * box_w + max(0, max_cols - 1) * gap_x)
    svg_h = max(320, pad_y * 2 + max_rows * box_h + max(0, max_rows - 1) * gap_y)

    for col, col_nodes in sorted(by_layer.items()):
        total_h = len(col_nodes) * box_h + (len(col_nodes) - 1) * gap_y
        start_y = (svg_h - total_h) // 2
        for row, n in enumerate(col_nodes):
            x = pad_x + col * (box_w + gap_x)
            y = start_y + row * (box_h + gap_y)
            coords[n["id"]] = (x, y)

    edges_svg: list[str] = []
    for n in nodes:
        tx, ty = coords[n["id"]]
        for dep in n["depends_on"]:
            if dep not in coords:
                continue
            sx, sy = coords[dep]
            x1, y1 = sx + box_w, sy + box_h // 2
            x2, y2 = tx, ty + box_h // 2
            mx = (x1 + x2) // 2
            stroke = "#d97706" if n["execution_mode"] == "manual_relay" else "#64748b"
            dash = ' stroke-dasharray="6,4"' if n["execution_mode"] == "manual_relay" else ""
            edges_svg.append(
                f'<path d="M {x1} {y1} L {mx} {y1} L {mx} {y2} L {x2} {y2}" fill="none" stroke="{stroke}" stroke-width="2"{dash} marker-end="url(#arrow)" />'
            )

    nodes_svg: list[str] = []
    for n in nodes:
        x, y = coords[n["id"]]
        is_relay = n["execution_mode"] == "manual_relay"
        is_degraded = bool(n.get("degraded_from"))
        if is_relay:
            fill, stroke, badge = "#fffbeb", "#d97706", "RELAY"
        elif is_degraded:
            fill, stroke, badge = "#f1f5f9", "#475569", "DEGRADED"
        elif n.get("track") == "A_runtime_tune":
            fill, stroke, badge = "#ecfdf5", "#059669", "TRACK-A"
        elif n.get("track") == "B_source_patch":
            fill, stroke, badge = "#f5f3ff", "#7c3aed", "TRACK-B"
        else:
            fill, stroke, badge = "#ecfdf5", "#10b981", "DIRECT"

        title_esc = html.escape(n["title"][:24] + ("…" if len(n["title"]) > 24 else ""))
        skill_esc = html.escape(n["skill_id"])
        meta_esc = html.escape(f"{n['phase']} · {badge} · {n['status']}")
        nodes_svg.append(
            f'<g class="node" data-id="{html.escape(n["id"])}" style="cursor:pointer">'
            f'<rect x="{x}" y="{y}" width="{box_w}" height="{box_h}" rx="12" fill="{fill}" stroke="{stroke}" stroke-width="2" />'
            f'<text x="{x+12}" y="{y+22}" font-size="11" font-weight="700" fill="{stroke}">{meta_esc}</text>'
            f'<text x="{x+12}" y="{y+46}" font-size="13" font-weight="600" fill="#0f172a">{title_esc}</text>'
            f'<text x="{x+12}" y="{y+68}" font-size="11" fill="#475569">{skill_esc}</text>'
            f"</g>"
        )

    payload_json = json.dumps({"workflow": workflow, "manifest": manifest, "state": state}, ensure_ascii=False).replace("</", "<\\/")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>KPBot Adaptive Optimizer - {html.escape(workflow['run_id'])}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 0; background: #f8fafc; color: #0f172a; }}
  header {{ background: #0f172a; color: #fff; padding: 16px 24px; display: flex; justify-content: space-between; align-items: center; }}
  .pills span {{ display: inline-block; background: #1e293b; border: 1px solid #334155; border-radius: 999px; padding: 4px 12px; font-size: 12px; margin-left: 8px; }}
  main {{ display: grid; grid-template-columns: 1fr 340px; gap: 16px; padding: 16px 24px; }}
  .canvas-card, .detail-card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 16px; box-shadow: 0 1px 2px rgba(0,0,0,0.04); }}
  .canvas-wrap {{ overflow-x: auto; }}
  .legend {{ display: flex; gap: 14px; font-size: 12px; margin-bottom: 10px; color: #475569; }}
  .dot {{ display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 4px; vertical-align: middle; }}
  pre {{ background: #f1f5f9; padding: 10px; border-radius: 8px; font-size: 12px; overflow: auto; white-space: pre-wrap; }}
</style>
</head>
<body>
<header>
  <div><strong>KPBot Adaptive Optimizer</strong> — 动态生成工作流拓扑</div>
  <div class="pills">
    <span>{html.escape(workflow['scenario_archetype'])}</span>
    <span>{html.escape(workflow['deliverable_tier'])}</span>
    <span>mode: {html.escape(workflow['interaction_mode'])}</span>
  </div>
</header>
<main>
  <div class="canvas-card">
    <div class="legend">
      <span><i class="dot" style="background:#10b981"></i>Agent 直跑 (direct)</span>
      <span><i class="dot" style="background:#d97706"></i>人工摆渡断点 (manual_relay)</span>
      <span><i class="dot" style="background:#475569"></i>缺资产降级替代</span>
      <span><i class="dot" style="background:#7c3aed"></i>S4 B轨源码补丁</span>
    </div>
    <div class="canvas-wrap">
      <svg width="{svg_w}" height="{svg_h}" viewBox="0 0 {svg_w} {svg_h}">
        <defs>
          <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" fill="#64748b" />
          </marker>
        </defs>
        {''.join(edges_svg)}
        {''.join(nodes_svg)}
      </svg>
    </div>
  </div>
  <div class="detail-card">
    <h3 style="margin-top:0">节点契约透视</h3>
    <div id="detail">点击左侧任意节点查看 Skill 契约、置信度与降级/摆渡详情。</div>
  </div>
</main>
<script>
const DATA = {payload_json};
const byId = Object.fromEntries(DATA.workflow.nodes.map(n => [n.id, n]));
document.querySelectorAll('.node').forEach(el => {{
  el.addEventListener('click', () => {{
    const n = byId[el.dataset.id];
    const box = document.getElementById('detail');
    box.textContent = '';

    const pTitle = document.createElement('p');
    const strongTitle = document.createElement('strong');
    strongTitle.textContent = String(n.title || '');
    pTitle.appendChild(strongTitle);
    box.appendChild(pTitle);

    const pMeta = document.createElement('p');
    const cUri = document.createElement('code');
    cUri.textContent = String(n.skill_uri || '');
    const cZone = document.createElement('code');
    cZone.textContent = `${{n.execution_mode || ''}}@${{n.zone || ''}}`;
    pMeta.appendChild(cUri);
    pMeta.appendChild(document.createTextNode(' · '));
    pMeta.appendChild(cZone);
    box.appendChild(pMeta);

    const pConf = document.createElement('p');
    pConf.appendChild(document.createTextNode('目标置信度：'));
    const strongConf = document.createElement('strong');
    strongConf.textContent = String(n.target_confidence || '');
    pConf.appendChild(strongConf);
    box.appendChild(pConf);

    const pRat = document.createElement('p');
    pRat.textContent = String(n.rationale || '');
    box.appendChild(pRat);

    const pre = document.createElement('pre');
    pre.textContent = JSON.stringify(n, null, 2);
    box.appendChild(pre);
  }});
}});
</script>
</body>
</html>
"""
