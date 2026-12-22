#!/usr/bin/env python3
"""Workspace & three-state asset reachability prober for kpbot-adaptive-optimizer.

Builds a normalized `context_manifest.json` capturing:
  - Six core assets (`source`, `build`, `binary`, `runtime`, `telemetry`, `benchmark`),
    each with a three-state reachability (`direct`, `manual_relay`, `absent`),
    optional zone/access qualifier, and detected paths/fingerprints.
  - Domain hints inferred from workspace source/build files and problem statement.
  - Scenario archetype classification (`S1_OFFLINE_TELEMETRY`, `S2_SOURCE_ONLY`,
    `S3_RUNTIME_BLACKBOX`, `S4_SOURCE_RUNTIME_NO_BUILD`, `S5_ISOLATED_RELAY`,
    `S0_FULL_DIRECT`, `CUSTOM_PARTIAL`).
  - Deliverable tier (`Tier-A`, `Tier-A-Relay`, `Tier-B`, `Tier-B-DualTrack`,
    `Tier-C`, `Tier-D`) and optional heavyweight workflow delegation hint.
"""

from __future__ import annotations

import os
import platform
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ASSET_KEYS = ("source", "build", "binary", "runtime", "telemetry", "benchmark")
REACHABILITY_STATES = ("direct", "manual_relay", "absent")
INTERACTION_MODES = ("interactive", "guided-pipeline")

SOURCE_EXTS = {
    ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp",
    ".rs", ".go", ".java", ".py", ".kt", ".scala",
}
BUILD_FILES = {
    "CMakeLists.txt", "Makefile", "meson.build", "BUILD", "BUILD.bazel",
    "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "setup.py", "pyproject.toml",
}
TELEMETRY_HINTS = (
    "flamegraph", "flame", "topdown", "perf.data", "perf_report",
    "folded", "stacks", "spe", "pmu", "profile",
)
TELEMETRY_EXTS = {".svg", ".folded", ".csv", ".perf", ".data"}
BINARY_EXTS = {".so", ".a", ".elf", ".out", ".jar"}

DOMAIN_FINGERPRINTS: dict[str, tuple[str, ...]] = {
    "protobuf": ("protobuf", "mapmergefrom", "tcparser", ".proto"),
    "rocksdb": ("rocksdb", "lsm_tree", "compaction", "sstable"),
    "dpdk": ("dpdk", "rte_eth", "rte_pktmbuf", "l3fwd", "rte_ring"),
    "vllm": ("vllm", "ttft", "prefill_decode", "kvcache", "pagedattention"),
    "tensorflow": ("tensorflow", "tf_session", "tf_serving"),
    "onnxruntime": ("onnxruntime", "ort", "kdnn"),
    "faiss": ("faiss", "ivfpq", "hnsw", "ann", "vectordb", "vector_search"),
    "vsag": ("vsag", "rabitq", "hgraph"),
    "mysql": ("mysql", "innodb", "mariadb"),
    "ceph": ("ceph", "rados", "bluestore", "ceph-osd"),
    "clickhouse": ("clickhouse", "mergetree"),
    "redis": ("redis", "valkey"),
    "golang": ("go.mod", "golang", "pprof", "goroutine"),
    "rust": ("cargo.toml", "rustc"),
    "java": ("pom.xml", "build.gradle", "jvm", "arthas", "jfr"),
    "simd": ("neon", "sve", "simd", "vectoriz", "brgemm", "gemm"),
    "hashmap": ("hashmap", "flat_hash_map", "robin_hood", "hash_table"),
    "folly": ("folly", "sharedpromise"),
    "openzl": ("openzl", "zs_huf", "huffman", "openzl_fse"),
    "memory": ("jemalloc", "tcmalloc", "malloc", "allocator", "numa", "cache miss", "llc"),
}


def parse_asset_spec(spec: str | None) -> dict[str, Any] | None:
    """Parse `<state>` or `<state>:<zone_or_access>` into normalized asset dict."""
    if not spec:
        return None
    raw = spec.strip()
    if ":" in raw:
        state_part, qual = raw.split(":", 1)
        state = state_part.strip().lower()
        qual = qual.strip()
    else:
        state = raw.lower()
        qual = ""
    if state not in REACHABILITY_STATES:
        raise ValueError(f"Invalid asset reachability state {state!r}; expected one of {REACHABILITY_STATES}")
    record: dict[str, Any] = {"state": state}
    if qual:
        if state == "manual_relay":
            record["zone"] = qual
        else:
            record["access"] = qual
    return record


def _kw_match(kw: str, text: str) -> bool:
    if len(kw) <= 3 and kw.isascii() and kw.isalnum():
        return re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text) is not None
    return kw in text


def scan_workspace(workdir: Path | None, offline_files: list[str] | None = None) -> dict[str, Any]:
    """Lightweight read-only scan of workdir (max depth 2) and explicit offline files."""
    detected: dict[str, Any] = {
        "source_files": [],
        "build_files": [],
        "binary_files": [],
        "telemetry_files": [],
        "languages": set(),
        "domain_hits": set(),
    }

    if offline_files:
        for item in offline_files:
            p = Path(item).expanduser()
            detected["telemetry_files"].append(str(p))
            low = p.name.lower()
            for domain, kws in DOMAIN_FINGERPRINTS.items():
                if any(_kw_match(kw, low) for kw in kws):
                    detected["domain_hits"].add(domain)

    if workdir and workdir.is_dir():
        root = workdir.resolve()
        for current, dirs, files in os.walk(root):
            rel = Path(current).relative_to(root)
            depth = 0 if str(rel) == "." else len(rel.parts)
            # Prune hidden/build/vendor directories
            dirs[:] = [
                d for d in sorted(dirs)
                if not d.startswith(".") and d not in ("node_modules", "__pycache__", "build", "target", "dist", "venv")
            ]
            if depth > 2:
                dirs[:] = []
                continue
            for fname in sorted(files):
                fpath = Path(current) / fname
                low = fname.lower()
                ext = fpath.suffix.lower()
                if fname in BUILD_FILES:
                    detected["build_files"].append(str(fpath))
                    if fname == "go.mod":
                        detected["languages"].add("go")
                        detected["domain_hits"].add("golang")
                    elif fname == "Cargo.toml":
                        detected["languages"].add("rust")
                        detected["domain_hits"].add("rust")
                    elif fname in ("pom.xml", "build.gradle"):
                        detected["languages"].add("java")
                        detected["domain_hits"].add("java")
                    elif fname in ("CMakeLists.txt", "Makefile", "meson.build"):
                        detected["languages"].add("c_cpp")
                if ext in SOURCE_EXTS and len(detected["source_files"]) < 30:
                    detected["source_files"].append(str(fpath))
                    if ext in (".c", ".cc", ".cpp", ".cxx", ".h", ".hpp"):
                        detected["languages"].add("c_cpp")
                    elif ext == ".go":
                        detected["languages"].add("go")
                    elif ext == ".rs":
                        detected["languages"].add("rust")
                    elif ext == ".java":
                        detected["languages"].add("java")
                    elif ext == ".py":
                        detected["languages"].add("python")
                if ext in BINARY_EXTS and len(detected["binary_files"]) < 20:
                    detected["binary_files"].append(str(fpath))
                if (
                    any(h in low for h in TELEMETRY_HINTS)
                    or (ext in TELEMETRY_EXTS and any(h in str(rel).lower() + "/" + low for h in ("flame", "perf", "topdown", "profile", "spe")))
                ):
                    if str(fpath) not in detected["telemetry_files"] and len(detected["telemetry_files"]) < 20:
                        detected["telemetry_files"].append(str(fpath))
                for domain, kws in DOMAIN_FINGERPRINTS.items():
                    if any(_kw_match(kw, low) for kw in kws):
                        detected["domain_hits"].add(domain)

    return {
        "source_files": detected["source_files"],
        "build_files": detected["build_files"],
        "binary_files": detected["binary_files"],
        "telemetry_files": detected["telemetry_files"],
        "languages": sorted(detected["languages"]),
        "domain_hits": sorted(detected["domain_hits"]),
    }


def extract_problem_domains(problem: str, explicit_domains: list[str] | None = None) -> list[str]:
    low = (problem or "").lower()
    hits: list[str] = []
    for d in explicit_domains or []:
        t = d.strip().lower()
        if t and t not in hits:
            hits.append(t)
    for domain, kws in DOMAIN_FINGERPRINTS.items():
        if any(_kw_match(kw, low) for kw in kws) and domain not in hits:
            hits.append(domain)
    if re.search(r"flamegraph|火焰图", low) and "flamegraph" not in hits:
        hits.append("flamegraph")
    if re.search(r"topdown|top-down|backend bound|frontend bound|retiring", low) and "topdown" not in hits:
        hits.append("topdown")
    return hits


def classify_scenario_and_tier(assets: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Determine canonical scenario archetype (S0-S5), deliverable tier, and delegation hint."""
    states = {k: assets[k]["state"] for k in ASSET_KEYS}
    has_relay = any(v == "manual_relay" for v in states.values())

    src = states["source"]
    bld = states["build"]
    bin_s = states["binary"]
    rt = states["runtime"]
    tel = states["telemetry"]
    bmk = states["benchmark"]

    # 1. Scenario archetype
    if has_relay:
        archetype = "S5_ISOLATED_RELAY"
    elif src == "direct" and bld == "direct" and rt == "direct" and bmk == "direct":
        archetype = "S0_FULL_DIRECT"
    elif tel == "direct" and src == "absent" and rt == "absent" and bld == "absent":
        archetype = "S1_OFFLINE_TELEMETRY"
    elif src == "direct" and rt == "absent":
        archetype = "S2_SOURCE_ONLY"
    elif rt == "direct" and src == "absent":
        archetype = "S3_RUNTIME_BLACKBOX"
    elif src == "direct" and rt == "direct" and bld == "absent":
        archetype = "S4_SOURCE_RUNTIME_NO_BUILD"
    else:
        archetype = "CUSTOM_PARTIAL"

    # 2. Deliverable tier
    if src != "absent" and bld != "absent" and rt != "absent" and bmk != "absent":
        tier = "Tier-A-Relay" if has_relay else "Tier-A"
        max_confidence = "L1_MEASURED"
    elif archetype == "S4_SOURCE_RUNTIME_NO_BUILD":
        tier = "Tier-B-DualTrack"
        max_confidence = "L1_MEASURED (Track-A) / L3_INFERRED (Track-B)"
    elif rt != "absent" and (src == "absent" or bld == "absent"):
        if assets["runtime"].get("access") == "readonly":
            tier = "Tier-D"
            max_confidence = "L3_INFERRED"
        else:
            tier = "Tier-B"
            max_confidence = "L1_MEASURED" if bmk != "absent" else "L3_INFERRED"
    elif src != "absent" or bin_s != "absent":
        tier = "Tier-C"
        max_confidence = "L2_STATIC_PROVEN" if (bld != "absent" or bin_s != "absent") else "L3_INFERRED"
    else:
        tier = "Tier-D"
        max_confidence = "L3_INFERRED"

    # 3. Heavyweight workflow delegation candidate when everything is direct
    delegation: dict[str, Any] | None = None
    if archetype == "S0_FULL_DIRECT":
        delegation = {
            "recommended_skill": "kpbot-code-optimizer-workflow",
            "alternative_skill": "kpbot-app-tuner",
            "reason": "六维核心资产全部直连可用，可直接委托给成熟全闭环流水线，也可继续按自定义动态 DAG 探索。",
        }
    elif archetype == "S3_RUNTIME_BLACKBOX" and bmk == "direct" and assets["runtime"].get("access") != "readonly":
        delegation = {
            "recommended_skill": "kpbot-app-tuner",
            "alternative_skill": None,
            "reason": "运行环境与压测均可直连且无源码改造需求，可选择委托给 kpbot-app-tuner 或按本工作流原子编排。",
        }

    return {
        "scenario_archetype": archetype,
        "deliverable_tier": tier,
        "max_confidence": max_confidence,
        "delegation_candidate": delegation,
    }


def build_context_manifest(
    *,
    run_id: str,
    workdir: Path | None,
    interaction_mode: str,
    problem: str,
    asset_overrides: dict[str, str | None],
    offline_files: list[str] | None = None,
    explicit_domains: list[str] | None = None,
) -> dict[str, Any]:
    """Probe workspace and combine with explicit three-state overrides to emit context_manifest."""
    if interaction_mode not in INTERACTION_MODES:
        raise ValueError(f"Invalid interaction_mode {interaction_mode!r}; expected one of {INTERACTION_MODES}")

    scan = scan_workspace(workdir, offline_files=offline_files)
    assets: dict[str, dict[str, Any]] = {}

    # Default auto-inferred states when caller did not explicitly override
    inferred_defaults: dict[str, dict[str, Any]] = {
        "source": {
            "state": "direct" if scan["source_files"] else "absent",
            "access": "writable" if scan["source_files"] else "none",
            "paths": scan["source_files"][:10],
        },
        "build": {
            "state": "direct" if scan["build_files"] else "absent",
            "paths": scan["build_files"][:5],
        },
        "binary": {
            "state": "direct" if scan["binary_files"] else "absent",
            "paths": scan["binary_files"][:5],
        },
        "runtime": {
            "state": "absent",
        },
        "telemetry": {
            "state": "direct" if scan["telemetry_files"] else "absent",
            "access": "offline_files" if scan["telemetry_files"] else "none",
            "paths": scan["telemetry_files"][:10],
        },
        "benchmark": {
            "state": "absent",
        },
    }

    for key in ASSET_KEYS:
        parsed = parse_asset_spec(asset_overrides.get(key))
        if parsed is not None:
            merged = dict(inferred_defaults[key])
            merged.update(parsed)
            if parsed["state"] == "absent":
                merged["paths"] = []
                merged.pop("zone", None)
                merged["access"] = "none"
            elif parsed["state"] == "manual_relay":
                merged.setdefault("zone", f"{key}-zone")
            elif key == "telemetry" and parsed["state"] == "direct":
                if not merged.get("paths") and asset_overrides.get("runtime") and str(asset_overrides.get("runtime")).startswith("direct"):
                    merged["access"] = "live_collect"
                elif not merged.get("access") or merged.get("access") == "none":
                    merged["access"] = "offline_files" if scan["telemetry_files"] else "live_collect"
            assets[key] = merged
        else:
            assets[key] = inferred_defaults[key]

    # If runtime is direct and telemetry was not explicitly marked absent, live collection is available
    if asset_overrides.get("telemetry") is None and assets["runtime"]["state"] == "direct" and assets["telemetry"]["state"] == "absent":
        assets["telemetry"] = {"state": "direct", "access": "live_collect", "paths": []}
    # If runtime is manual_relay and telemetry was omitted, inherit manual_relay on same zone
    if asset_overrides.get("telemetry") is None and assets["runtime"]["state"] == "manual_relay" and assets["telemetry"]["state"] == "absent":
        assets["telemetry"] = {
            "state": "manual_relay",
            "zone": assets["runtime"].get("zone", "runtime-zone"),
            "access": "live_collect",
            "paths": [],
        }

    domain_hints = sorted(set(scan["domain_hits"]) | set(extract_problem_domains(problem, explicit_domains)))
    classification = classify_scenario_and_tier(assets)

    return {
        "schema_version": "1.0",
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "workdir": str(workdir.resolve()) if workdir else None,
        "host_arch": platform.machine(),
        "interaction_mode": interaction_mode,
        "problem_statement": problem,
        "languages": scan["languages"],
        "domain_hints": domain_hints,
        "assets": assets,
        **classification,
    }
