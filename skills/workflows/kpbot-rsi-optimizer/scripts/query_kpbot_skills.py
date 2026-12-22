#!/usr/bin/env python3
"""Environment-aware KPBot skill capability lookup and verification for RSI Supervisor (P1-1).

Given the current iteration's diagnostic/optimization problem, available evidence,
expected deliverables, and allowed execution actions, this tool:
  1. Loads the capability index (`catalog/capabilities.json` or `.jsonl`, falling back
     to live `<skills_root>/*/SKILL.md` scanning on standalone deployed machines).
  2. Verifies each matched candidate against the target environment's `kpbot-manifest.json`
     (`installed_skills` / `installed_plugins`) AND physical `<skills_root>/<id>/SKILL.md`
     existence, parent-package integrity, action-mode permissions, and live content SHA-256.
  3. Categorizes candidates strictly into:
       - `loadable`: installed, entrypoint & parent verified, action permitted -> safe to put in Role Prompt.
       - `not_installed`: exists in catalog, but plugin/skill is not installed -> surfaces install command hint.
       - `entry_missing`: listed in manifest (or parent missing), broken entrypoint -> blocks recommendation.
       - `action_blocked`: requires disallowed mutation (e.g., mutate_code under readonly mode).
     And flags `spawns_subtasks: true` entries with budget/window coordination requirements.

Querying this tool is strictly read-only and never executes any skill.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.S)
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_.+-]{1,32}|[\u4e00-\u9fff]{2,8}")
CJK_SEQ_RE = re.compile(r"[\u4e00-\u9fff]{3,}")

STOPWORDS = {
    # English generic fillers
    "the", "and", "for", "with", "from", "that", "this", "into", "onto", "over", "under",
    "about", "using", "based", "check", "file", "files", "code", "data", "run", "running",
    "test", "tests", "make", "use", "used", "need", "find", "show", "list", "work", "time",
    "high", "low", "fast", "slow", "best", "more", "less", "only", "also", "when", "where",
    "what", "which", "how", "why", "can", "are", "was", "were", "has", "have", "had", "not",
    "but", "all", "any", "one", "two", "out", "new", "old", "per", "via", "its", "our",
    "optimization", "optimize", "performance", "analysis", "analyze", "issue", "problem",
    "baseline", "current", "target", "round", "iteration", "report", "result", "results",
    # Chinese generic fillers
    "优化", "性能", "分析", "问题", "方法", "测试", "数据", "运行", "当前", "进行", "通过",
    "使用", "相关", "需要", "可以", "系统", "检查", "结果", "定位", "排查", "提升", "改善",
}

ECOSYSTEM_PREFIXES: dict[str, tuple[str, ...]] = {
    "go": ("go-", "golang-", "goroutine-"),
    "llm": ("llm-", "vllm-", "sglang-", "mindie-", "deepseek-", "qwen-", "llama-"),
    "java": ("java-", "jvm-", "jdk-", "tomcat-", "spring-"),
    "rust": ("rust-", "cargo-"),
    "python": ("python-", "py-", "pytorch-", "torch-"),
    "ceph": ("ceph-", "rbd-", "osd-"),
    "db": ("mysql-", "postgres-", "postgresql-", "opengauss-", "redis-", "mongodb-", "rocksdb-"),
    "bigdata": ("spark-", "flink-", "hadoop-", "hive-", "kafka-", "clickhouse-"),
    "tf": ("tf-", "tensorflow-"),
    "ascend": ("ascend-", "kptools-ascend-", "npu-", "cann-", "hccl-"),
}

ECOSYSTEM_KEYWORDS: dict[str, set[str]] = {
    "go": {"go", "golang", "goroutine", "goprofile"},
    "llm": {"llm", "vllm", "sglang", "mindie", "kvcache", "prefill", "decode", "token", "transformer", "attention"},
    "java": {"java", "jvm", "jdk", "gc", "g1gc", "zgc", "tomcat", "spring", "jfr"},
    "rust": {"rust", "cargo", "rustc"},
    "python": {"python", "pytorch", "torch", "gil", "cpython", "numpy"},
    "ceph": {"ceph", "rbd", "osd", "bluestore", "rados"},
    "db": {"mysql", "postgres", "postgresql", "opengauss", "redis", "mongodb", "rocksdb", "sql", "innodb", "oltp"},
    "bigdata": {"spark", "flink", "hadoop", "hive", "kafka", "clickhouse"},
    "tf": {"tf", "tensorflow", "nhwc", "nchw"},
    "ascend": {"ascend", "npu", "cann", "hccl", "aicpu", "aicore", "torch_npu", "mindstudio"},
}

NATIVE_LANG_HINTS = {"c", "cpp", "c++", "asm", "aarch64", "arm64", "sve", "sve2", "neon", "simd"}
NATIVE_BOOST_TOKENS = {"simd", "sve", "sve2", "neon", "vector", "compiler", "gcc", "bisheng", "perf", "spe", "assembly", "microarch", "kunpeng"}

ACTION_MODES = ("readonly", "collect", "mutate_config", "mutate_code", "orchestrate")
DEFAULT_ALLOWED_MAP = {
    "readonly_diagnose": {"readonly", "collect"},
    "repo_isolated_opt": {"readonly", "collect", "mutate_code", "orchestrate"},
    "target_config_tune": {"readonly", "collect", "mutate_config", "orchestrate"},
    "full_service_opt": {"readonly", "collect", "mutate_config", "mutate_code", "orchestrate"},
    "all": set(ACTION_MODES),
}


def tokenize_query(text: str) -> list[str]:
    tokens: list[str] = []

    def add(t: str) -> None:
        t = t.strip().lower()
        if len(t) >= 2 and t not in STOPWORDS and t not in tokens:
            tokens.append(t)

    lowered = text.lower()
    for m in TOKEN_RE.finditer(lowered):
        tok = m.group(0)
        add(tok)
        if "-" in tok:
            for part in tok.split("-"):
                add(part)
    # Add 2-char bigrams for CJK sequences so compound Chinese phrases match cleanly
    for seq_m in CJK_SEQ_RE.finditer(lowered):
        seq = seq_m.group(0)
        for idx in range(len(seq) - 1):
            add(seq[idx : idx + 2])
    return tokens


def infer_project_languages(project_dir: Path | None) -> list[str]:
    """Lightweight language detection from repo markers and bounded file scan."""
    if project_dir is None or not _safe_is_dir(project_dir):
        return []
    langs: set[str] = set()
    if _safe_is_file(project_dir / "go.mod"):
        langs.add("go")
    if _safe_is_file(project_dir / "Cargo.toml"):
        langs.add("rust")
    if _safe_is_file(project_dir / "pom.xml") or _safe_is_file(project_dir / "build.gradle"):
        langs.add("java")
    if _safe_is_file(project_dir / "pyproject.toml") or _safe_is_file(project_dir / "setup.py"):
        langs.add("python")

    ext_map = {
        ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp",
        ".s": "asm", ".asm": "asm", ".go": "go", ".rs": "rust", ".py": "python", ".java": "java",
    }
    skip = {".git", ".kpbot", ".work", ".claude", ".opencode", ".agents", "node_modules", "target", "build", "dist", "__pycache__"}
    seen = 0

    def _walk(cur: Path, depth: int) -> None:
        nonlocal seen
        if depth > 2 or seen >= 120:
            return
        try:
            items = sorted(cur.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for entry in items:
            if seen >= 120:
                break
            if entry.name in skip or entry.is_symlink():
                continue
            if entry.is_file():
                seen += 1
                lang = ext_map.get(entry.suffix.lower())
                if lang:
                    langs.add(lang)
            elif entry.is_dir() and depth < 2:
                _walk(entry, depth + 1)

    _walk(project_dir, 0)
    return sorted(langs)


def _skill_ecosystems(rec: dict[str, Any]) -> set[str]:
    sid = str(rec.get("id") or "").lower()
    dom = f"{rec.get('domain') or ''} {rec.get('subdomain') or ''}".lower()
    out: set[str] = set()
    for eco, prefixes in ECOSYSTEM_PREFIXES.items():
        if any(sid.startswith(p) for p in prefixes):
            out.add(eco)
        elif any(p.rstrip("-") in dom.split() for p in prefixes):
            out.add(eco)
    return out


def compute_skill_md_ref(skill_md: Path, skill_yaml: Path | None = None) -> str:
    h = hashlib.sha256()
    h.update(b"SKILL.md\0")
    h.update(skill_md.read_bytes())
    if skill_yaml is not None and skill_yaml.is_file():
        h.update(b"\0skill.yaml\0")
        h.update(skill_yaml.read_bytes())
    return f"sha256:{h.hexdigest()[:16]}"


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _safe_is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def discover_environment(
    project_dir: Path,
    platform: str | None,
    explicit_manifest: Path | None,
    explicit_skills_root: Path | None,
) -> tuple[Path | None, Path | None, dict[str, Any] | None]:
    if explicit_manifest is not None or explicit_skills_root is not None:
        manifest_data = None
        if explicit_manifest and _safe_is_file(explicit_manifest):
            manifest_data = json.loads(explicit_manifest.read_text(encoding="utf-8"))
        skills_root = explicit_skills_root
        if skills_root is None and explicit_manifest is not None:
            skills_root = explicit_manifest.parent / "skills"
        return explicit_manifest, skills_root, manifest_data

    home = Path(os.environ.get("HOME") or str(Path.home()))
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or str(home / ".config"))
    candidates_by_platform = {
        "claude": [project_dir / ".claude", home / ".claude"],
        "opencode": [project_dir / ".opencode", xdg / "opencode", project_dir / ".claude", home / ".claude"],
        "codex": [project_dir / ".agents", home / ".agents"],
        "dsh": [project_dir / ".dsh", Path(os.environ.get("DSH_HOME", str(home / ".dsh")))],
        "trae": [project_dir / ".trae", home / ".trae-cn"],
        "workbuddy": [project_dir / ".codebuddy", home / ".codebuddy"],
    }
    search_roots: list[Path] = []
    if platform and platform in candidates_by_platform:
        search_roots.extend(candidates_by_platform[platform])
    else:
        for roots in candidates_by_platform.values():
            for r in roots:
                if r not in search_roots:
                    search_roots.append(r)

    for cfg_root in search_roots:
        mpath = cfg_root / "kpbot-manifest.json"
        sroot = cfg_root / "skills"
        if _safe_is_file(mpath):
            try:
                mdata = json.loads(mpath.read_text(encoding="utf-8"))
            except Exception:
                mdata = None
            return mpath, sroot, mdata
        try:
            if _safe_is_dir(sroot) and any(sroot.glob("*/SKILL.md")):
                return None, sroot, None
        except OSError:
            continue

    return None, None, None


def _parse_frontmatter_description(text: str) -> str:
    m = FRONTMATTER_RE.match(text)
    if not m:
        return ""
    desc_parts: list[str] = []
    in_desc = False
    for line in m.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0 and ":" in line:
            k, _, v = line.partition(":")
            if k.strip() == "description":
                in_desc = True
                val = v.strip()
                if val not in (">", "|", ">-", "|-", ""):
                    desc_parts.append(val.strip("\"'"))
            else:
                in_desc = False
        elif indent > 0 and in_desc:
            desc_parts.append(line.strip())
    return " ".join(desc_parts).strip()


def _parse_simple_skill_yaml(skill_yaml: Path) -> dict[str, Any]:
    if not _safe_is_file(skill_yaml):
        return {}
    out: dict[str, Any] = {}
    cur_list_key: str | None = None
    for raw in skill_yaml.read_text(encoding="utf-8", errors="replace").splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        if indent == 0 and ":" in s:
            k, _, v = s.partition(":")
            k, v = k.strip(), v.strip()
            cur_list_key = None
            if v == "":
                out[k] = []
                cur_list_key = k
            elif v.startswith("[") and v.endswith("]"):
                inner = v[1:-1].strip()
                out[k] = [x.strip().strip("\"'") for x in inner.split(",") if x.strip()] if inner else []
            else:
                val = v.strip("\"'")
                out[k] = None if val.lower() in ("null", "~") else val
        elif indent > 0 and cur_list_key and s.startswith("- "):
            out[cur_list_key].append(s[2:].strip().strip("\"'"))
    return out


def scan_live_skills_root(skills_root: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if not skills_root or not _safe_is_dir(skills_root):
        return records
    for child in sorted(skills_root.iterdir(), key=lambda p: p.name):
        if not _safe_is_dir(child):
            continue
        smd = child / "SKILL.md"
        if not _safe_is_file(smd):
            continue
        text = smd.read_text(encoding="utf-8", errors="replace")
        desc = _parse_frontmatter_description(text)
        syaml = _parse_simple_skill_yaml(child / "skill.yaml")
        sid = child.name
        skill_type = str(syaml.get("type") or ("workflow" if "spawn_subagent" in text else "tool"))
        vis = str(syaml.get("visibility") or "public")
        parent = syaml.get("parent")
        layer = str(syaml.get("layer") or "both")
        pkg = str(syaml.get("package") or "installed-local")
        reqs = list(syaml.get("requires") or []) if isinstance(syaml.get("requires"), list) else []
        sugs = list(syaml.get("suggests") or []) if isinstance(syaml.get("suggests"), list) else []

        if skill_type == "workflow":
            kind = "workflow"
        elif vis == "internal" and parent:
            kind = "subskill"
        else:
            kind = "skill"

        hay = f"{sid} {desc}".lower()
        spawns = skill_type == "workflow" or "spawn_subagent" in text or "Task(" in text
        if skill_type == "knowledge":
            mode = "readonly"
        elif skill_type == "workflow":
            mode = "orchestrate"
        elif any(k in hay for k in ("collect", "perf", "ebpf", "use-analysis", "采样", "采集")):
            mode = "collect"
        elif any(k in hay for k in ("vectoriz", "apply-", "codegen", "补丁", "向量化", "算子优化", "图优化")):
            mode = "mutate_code"
        elif layer == "tune" and any(k in hay for k in ("tuning", "deploy", "install", "调优", "部署", "参数")):
            mode = "mutate_config"
        else:
            mode = "readonly"

        supports_ro = (
            mode in ("readonly", "collect")
            or any(k in (hay + " " + text[:1200].lower()) for k in ("diagnos", "analy", "check", "排查", "诊断", "分析", "检查", "核对", "瓶颈"))
        ) and not any(x in sid for x in ("install", "deploy", "expansion", "apply-", "fix-code", "switch"))

        req_inst = [sid] + ([str(parent)] if parent else []) + [str(r) for r in reqs if str(r) not in (sid, parent)]
        records.append(
            {
                "id": sid,
                "package": pkg,
                "requires_installed": req_inst,
                "kind": kind,
                "skill_type": skill_type,
                "visibility": vis,
                "parent": parent,
                "entry": f"{sid}/SKILL.md",
                "skill_uri": f"skill://{sid}",
                "domain": syaml.get("domain"),
                "subdomain": syaml.get("subdomain"),
                "layer": layer,
                "platforms": syaml.get("platforms") if isinstance(syaml.get("platforms"), list) else [],
                "tags": tokenize_query(f"{sid} {syaml.get('domain') or ''} {desc}")[:28],
                "when": desc[:260],
                "needs": {"requires_skills": reqs, "suggests_skills": sugs},
                "returns": {"summary": desc[:160]},
                "execution": {
                    "mode": mode,
                    "readonly": mode == "readonly",
                    "supports_readonly": supports_ro,
                    "collects_live": mode == "collect",
                    "mutates_environment": mode == "mutate_config",
                    "mutates_source": mode == "mutate_code",
                    "spawns_subtasks": spawns,
                },
                "source_ref": compute_skill_md_ref(smd, child / "skill.yaml"),
            }
        )
    return records


_MEM_CAPABILITIES_CACHE: dict[Path, list[dict[str, Any]]] = {}


def _derive_repo_capabilities(repo_root: Path) -> list[dict[str, Any]] | None:
    builder_path = repo_root / "tools" / "build_capability_index.py"
    if not builder_path.is_file() or not (repo_root / "skills").is_dir():
        return None
    cached = _MEM_CAPABILITIES_CACHE.get(repo_root)
    if cached is not None:
        return cached
    import importlib.util

    tools_dir = str(repo_root / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    spec = importlib.util.spec_from_file_location("_kpbot_build_capability_index", builder_path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    doc = mod.build_index(repo_root)
    rows = list(doc.get("skills", []))
    _MEM_CAPABILITIES_CACHE[repo_root] = rows
    return rows


def load_capability_records(catalog_path: Path | None, skills_root: Path | None) -> tuple[list[dict[str, Any]], str]:
    default_candidates: list[Path] = []
    if catalog_path:
        default_candidates.append(catalog_path)
    else:
        # Check relative to this script inside KPBot repo: skills/workflows/kpbot-rsi-optimizer/scripts -> repo/catalog
        here = Path(__file__).resolve()
        if len(here.parents) > 4:
            repo_guess = here.parents[4] / "catalog" / "capabilities.json"
            default_candidates.append(repo_guess)

    for cand in default_candidates:
        if cand.is_file():
            if cand.suffix == ".jsonl":
                rows = [
                    json.loads(line)
                    for line in cand.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                return rows, str(cand)
            doc = json.loads(cand.read_text(encoding="utf-8"))
            return list(doc.get("skills", [])), str(cand)

    if catalog_path is None:
        here = Path(__file__).resolve()
        if len(here.parents) > 4:
            repo_root = here.parents[4]
            derived = _derive_repo_capabilities(repo_root)
            if derived is not None:
                return derived, f"in_memory:{repo_root}"

    if skills_root and skills_root.is_dir():
        return scan_live_skills_root(skills_root), f"live_scan:{skills_root}"
    return [], "none"


def parse_allowed_actions(spec: str) -> set[str]:
    spec = spec.strip()
    if spec in DEFAULT_ALLOWED_MAP:
        return set(DEFAULT_ALLOWED_MAP[spec])
    out: set[str] = set()
    for item in spec.split(","):
        k = item.strip()
        if k in DEFAULT_ALLOWED_MAP:
            out |= DEFAULT_ALLOWED_MAP[k]
        elif k in ACTION_MODES:
            out.add(k)
    return out or {"readonly", "collect"}


def score_candidate(
    rec: dict[str, Any],
    problem_tokens: list[str],
    evidence_tokens: list[str],
    output_tokens: list[str],
    platform: str | None,
    languages: list[str] | None = None,
) -> tuple[float, list[str]]:
    if platform and rec.get("platforms") and platform not in rec["platforms"]:
        return 0.0, []
    # Do not self-recommend the outer RSI orchestrator itself
    if rec["id"] == "kpbot-rsi-optimizer":
        return 0.0, []

    sid = rec["id"].lower()
    tags_set = {str(t).lower() for t in rec.get("tags") or []}
    when_low = str(rec.get("when") or "").lower()
    dom_low = f"{rec.get('domain') or ''} {rec.get('subdomain') or ''}".lower()
    ret_low = json.dumps(rec.get("returns") or {}, ensure_ascii=False).lower()

    score = 0.0
    matched: list[str] = []

    for tok in problem_tokens:
        hit = False
        if tok == sid or f"-{tok}-" in f"-{sid}-":
            score += 5.0
            hit = True
        elif tok in sid and len(tok) >= 3:
            score += 3.5
            hit = True
        if tok in tags_set:
            score += 2.5
            hit = True
        if tok in dom_low and len(tok) >= 3:
            score += 2.0
            hit = True
        if tok in when_low:
            score += 1.5
            hit = True
        if hit and tok not in matched:
            matched.append(tok)

    for tok in evidence_tokens:
        if tok in when_low or tok in tags_set:
            score += 0.8
            if tok not in matched:
                matched.append(tok)

    for tok in output_tokens:
        if tok in ret_low or tok in when_low:
            score += 1.0
            if tok not in matched:
                matched.append(tok)

    if score > 0.0:
        # Ecosystem mismatch penalty: prevent unrelated language/domain skills (e.g. go-cacheline, llm-cache)
        # from matching generic technical terms like 'cache' when neither the query nor repo mentions that ecosystem.
        all_q_tokens = set(problem_tokens) | set(evidence_tokens) | set(output_tokens)
        lang_set = {l.strip().lower() for l in (languages or []) if l and l.strip()}
        skill_ecos = _skill_ecosystems(rec)
        if skill_ecos:
            query_mentions_eco = any(
                (eco in lang_set) or bool(all_q_tokens & ECOSYSTEM_KEYWORDS.get(eco, set()))
                for eco in skill_ecos
            )
            if not query_mentions_eco:
                score *= 0.2

        # Native C/C++/asm boost when repo/query targets native Kunpeng code
        if (lang_set & NATIVE_LANG_HINTS) or (all_q_tokens & NATIVE_LANG_HINTS):
            skill_hay = f"{sid} {dom_low} {when_low}"
            if any(nt in skill_hay for nt in NATIVE_BOOST_TOKENS):
                score += 1.2

    # Prefer focused atomic tools/subskills over giant top-level router monoliths when score ties
    if rec.get("kind") in ("skill", "subskill") and score > 0.0:
        score += 0.3

    return round(score, 3), matched[:10]


def verify_candidate(
    rec: dict[str, Any],
    manifest_data: dict[str, Any] | None,
    skills_root: Path | None,
    allowed_actions: set[str],
    platform: str | None,
) -> dict[str, Any]:
    sid = rec["id"]
    entry_rel = rec.get("entry") or f"{sid}/SKILL.md"
    parent = rec.get("parent")
    pkg = rec.get("package") or "unknown"
    exec_info = rec.get("execution") or {}
    exec_mode = exec_info.get("mode") or "readonly"

    installed_set: set[str] | None = None
    installed_plugins: set[str] | None = None
    if manifest_data is not None:
        if isinstance(manifest_data.get("installed_skills"), list):
            installed_set = {str(x) for x in manifest_data["installed_skills"]}
        if isinstance(manifest_data.get("installed_plugins"), list):
            installed_plugins = {str(x) for x in manifest_data["installed_plugins"]}

    conditions_to_verify: list[str] = []
    warnings: list[str] = []
    live_ref = rec.get("source_ref")
    resolved_path: str | None = None

    # 1. Check manifest & parent installation
    in_manifest = True
    parent_ok = True
    if installed_set is not None:
        in_manifest = sid in installed_set
        if parent:
            parent_ok = parent in installed_set

    # 2. Check physical entrypoint in skills_root
    entry_exists = False
    parent_entry_exists = True
    if skills_root is not None:
        entry_file = skills_root / entry_rel
        # Detect broken symlinks explicitly: Path.is_file() is False on broken symlinks
        entry_exists = entry_file.is_file()
        if entry_exists:
            resolved_path = str(entry_file)
            live_ref = compute_skill_md_ref(entry_file, entry_file.parent / "skill.yaml")
            if rec.get("source_ref") and live_ref != rec["source_ref"]:
                only_skill_md_ref = compute_skill_md_ref(entry_file, None)
                if only_skill_md_ref != rec["source_ref"]:
                    warnings.append(
                        f"installed content digest ({live_ref}) differs from catalog ({rec['source_ref']})"
                    )
        if parent:
            parent_entry_exists = (skills_root / parent / "SKILL.md").is_file()
    elif manifest_data is None:
        # Neither manifest nor skills_root found -> catalog-only dry lookup
        in_manifest = False

    # Determine status strictly
    if installed_set is not None and in_manifest and skills_root is not None and not entry_exists:
        status = "entry_missing"
        reason = f"listed in kpbot-manifest.json, but entrypoint '{entry_rel}' is missing or broken under {skills_root}"
    elif parent and ((installed_set is not None and not parent_ok) or (skills_root is not None and entry_exists and not parent_entry_exists)):
        status = "entry_missing"
        reason = f"internal subskill requires parent '{parent}' (package '{pkg}'), which is uninstalled or missing"
    elif (installed_set is not None and not in_manifest) or (skills_root is not None and not entry_exists) or (installed_set is None and skills_root is None):
        status = "not_installed"
        tool_hint = platform or (manifest_data or {}).get("tool") or "claude"
        reason = f"package '{pkg}' is not installed in current environment; install via `kpbot install project {tool_hint} --plugins {pkg}`"
    elif exec_mode not in allowed_actions:
        if "readonly" in allowed_actions and exec_info.get("supports_readonly"):
            status = "loadable"
            reason = "installed and verified (restricted to read-only inspection steps)"
            conditions_to_verify.append(
                f"action policy restricts '{sid}' (mode={exec_mode}) to read-only diagnosis/inspection commands only; do NOT execute mutations"
            )
        else:
            status = "action_blocked"
            reason = f"skill execution mode '{exec_mode}' is outside current round allowed_actions={sorted(allowed_actions)}"
    else:
        status = "loadable"
        reason = "installed and entrypoint verified"

    # Populate runtime conditions to verify on target
    for req_skill in (rec.get("needs") or {}).get("requires_skills") or []:
        if installed_set is not None and req_skill not in installed_set:
            status = "entry_missing" if status == "loadable" else status
            reason = f"required companion skill '{req_skill}' is not installed"
        else:
            conditions_to_verify.append(f"companion skill '{req_skill}' available")

    if exec_info.get("collects_live"):
        conditions_to_verify.append("verify target host tool permissions and aligned sampling window before live collection")
    if exec_info.get("mutates_environment"):
        conditions_to_verify.append("record reversible reverse_cmds (string array) in candidate_manifest.json before mutating target config")
    if exec_info.get("spawns_subtasks"):
        warnings.append(
            "spawns_subtasks=true: multi-stage workflow creates sub-tasks; declare explicit budget and exclusive target window under a single execution owner"
        )
        conditions_to_verify.append("budget & exclusive target window allocated for nested workflow subtasks")
    if installed_plugins is not None and pkg not in installed_plugins and pkg != "installed-local" and status == "loadable":
        warnings.append(f"skill directory present but owning package '{pkg}' not listed in installed_plugins")

    return {
        "id": sid,
        "package": pkg,
        "kind": rec.get("kind"),
        "entry": entry_rel,
        "skill_uri": rec.get("skill_uri") or f"skill://{sid}",
        "resolved_path": resolved_path,
        "status": status,
        "status_reason": reason,
        "execution": exec_info,
        "source_ref": live_ref,
        "catalog_source_ref": rec.get("source_ref"),
        "when": rec.get("when"),
        "needs": rec.get("needs"),
        "returns": rec.get("returns"),
        "conditions_to_verify": conditions_to_verify,
        "warnings": warnings,
    }


def query_skills(
    problem: str,
    evidence: str = "",
    target_output: str = "",
    allowed_actions_spec: str = "full_service_opt",
    platform: str | None = None,
    project_dir: Path | None = None,
    manifest_path: Path | None = None,
    skills_root: Path | None = None,
    catalog_path: Path | None = None,
    languages: list[str] | None = None,
    top_k: int = 6,
    min_score: float = 2.5,
) -> dict[str, Any]:
    proj = (project_dir or Path.cwd()).resolve()
    mpath, sroot, mdata = discover_environment(proj, platform, manifest_path, skills_root)
    eff_platform = platform or (mdata or {}).get("tool")
    eff_languages = (
        [l.strip().lower() for l in languages if l and l.strip()]
        if languages
        else infer_project_languages(proj if project_dir is not None else None)
    )
    records, index_source = load_capability_records(catalog_path, sroot)
    allowed_actions = parse_allowed_actions(allowed_actions_spec)

    p_toks = tokenize_query(problem)
    e_toks = tokenize_query(evidence)
    o_toks = tokenize_query(target_output)

    scored: list[tuple[float, list[str], dict[str, Any]]] = []
    for rec in records:
        sc, hits = score_candidate(rec, p_toks, e_toks, o_toks, eff_platform, languages=eff_languages)
        if sc >= min_score:
            scored.append((sc, hits, rec))
    scored.sort(key=lambda item: (-item[0], item[2]["id"]))

    loadable: list[dict[str, Any]] = []
    unavailable: list[dict[str, Any]] = []

    for sc, hits, rec in scored[: max(top_k * 3, 15)]:
        verified = verify_candidate(rec, mdata, sroot, allowed_actions, eff_platform)
        verified["relevance_score"] = sc
        verified["matched_terms"] = hits
        verified["recommendation_reason"] = (
            f"matched [{', '.join(hits[:6])}] ({rec.get('kind')}, mode={verified['execution'].get('mode')})"
        )
        if verified["status"] == "loadable":
            if len(loadable) < top_k:
                loadable.append(verified)
        else:
            if len(unavailable) < top_k:
                unavailable.append(verified)

    if loadable:
        overall_status = "ok"
    elif unavailable:
        overall_status = "matched_but_unavailable"
    else:
        overall_status = "no_suitable_skill"

    return {
        "status": overall_status,
        "query": {
            "problem": problem,
            "evidence": evidence,
            "target_output": target_output,
            "allowed_actions": sorted(allowed_actions),
            "platform": eff_platform,
            "languages": eff_languages,
        },
        "environment": {
            "index_source": index_source,
            "manifest_path": str(mpath) if mpath else None,
            "skills_root": str(sroot) if sroot else None,
            "total_indexed_skills": len(records),
        },
        "recommended_loadable": loadable,
        "unavailable_candidates": unavailable,
        "fallback_guidance": (
            "No loadable KPBot skill matched; instruct the role to use verified system/profiler primitives directly and record raw commands + digests."
            if not loadable
            else None
        ),
    }


def format_for_role_prompt(result: dict[str, Any]) -> str:
    lines = ["### Recommended KPBot Skills (Environment-Verified)"]
    rec_list = result.get("recommended_loadable") or []
    if not rec_list:
        lines.append(f"- **Status**: `{result['status']}` — {result.get('fallback_guidance') or 'No loadable skill available.'}")
    for item in rec_list:
        lines.append(
            f"- **`{item['id']}`** (`{item['skill_uri']}`, entry: `{item['entry']}`, ref: `{item['source_ref']}`)"
        )
        lines.append(f"  - **Why**: {item['recommendation_reason']} — {item.get('when', '')[:160]}")
        if item.get("conditions_to_verify"):
            lines.append(f"  - **Verify on target**: {'; '.join(item['conditions_to_verify'])}")
        for w in item.get("warnings") or []:
            lines.append(f"  - **Constraint**: {w}")
    unavail = result.get("unavailable_candidates") or []
    if unavail:
        lines.append("\n### Unavailable / Blocked Candidates (Do NOT load directly)")
        for item in unavail[:3]:
            lines.append(f"- `{item['id']}` (`{item['status']}`): {item['status_reason']}")
    lines.append(
        "\n> **Skill Receipt Requirement**: In your final report, include a `## Skill Usage Receipt` listing each recommended skill, whether it was `used`, `switched`, or `skipped`, the exact `source_ref`, and target evidence paths."
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--problem", required=True, help="Diagnostic question or bottleneck clue for this round")
    parser.add_argument("--evidence", default="", help="Existing evidence or artifacts available")
    parser.add_argument("--target-output", default="", help="Expected artifact or deliverable")
    parser.add_argument(
        "--allowed-actions",
        default="full_service_opt",
        help="Action policy preset (readonly_diagnose|repo_isolated_opt|target_config_tune|full_service_opt|all) or comma-separated modes",
    )
    parser.add_argument("--platform", default=None, help="Target platform (claude|opencode|codex|dsh|trae|workbuddy)")
    parser.add_argument("--project-dir", type=Path, default=None, help="Project directory for environment discovery")
    parser.add_argument("--manifest", type=Path, default=None, help="Explicit kpbot-manifest.json path")
    parser.add_argument("--skills-root", type=Path, default=None, help="Explicit installed skills root directory")
    parser.add_argument("--catalog", type=Path, default=None, help="Explicit capabilities.json or .jsonl path")
    parser.add_argument("--lang", default="", help="Comma-separated target language hints (e.g. c,asm,cpp,python,go,java,rust); auto-inferred from --project-dir if omitted")
    parser.add_argument("--top-k", type=int, default=5, help="Max loadable recommendations to return")
    parser.add_argument("--min-score", type=float, default=2.5, help="Minimum relevance threshold")
    parser.add_argument("--format", choices=("json", "jsonl", "prompt"), default="json", help="Output format")
    args = parser.parse_args(argv)

    lang_list = [x.strip() for x in args.lang.split(",") if x.strip()] or None
    res = query_skills(
        problem=args.problem,
        evidence=args.evidence,
        target_output=args.target_output,
        allowed_actions_spec=args.allowed_actions,
        platform=args.platform,
        project_dir=args.project_dir,
        manifest_path=args.manifest,
        skills_root=args.skills_root,
        catalog_path=args.catalog,
        languages=lang_list,
        top_k=args.top_k,
        min_score=args.min_score,
    )

    if args.format == "prompt":
        sys.stdout.write(format_for_role_prompt(res))
    elif args.format == "jsonl":
        for item in res["recommended_loadable"] + res["unavailable_candidates"]:
            sys.stdout.write(json.dumps(item, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
