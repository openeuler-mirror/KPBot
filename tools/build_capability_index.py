#!/usr/bin/env python3
"""Generate catalog/capabilities.json from catalog/skills.json and skill manifests.

Implements the capability index specification in docs/governance/skill-manifest-schema.md §5
and the P1-1 capability query contract required by kpbot-rsi-optimizer:

  - Every skill registered in catalog/skills.json gets a normalized capability record
    containing: id, package, requires_installed, kind, skill_type, entry, skill_uri,
    domain, subdomain, layer, platforms, tags, when, needs, returns, execution, source_ref.
  - Explicit `capabilities` and `supervisor` contracts declared in a skill's skill.yaml
    (e.g., rocksdb-*) are preserved verbatim and indexed in `capability_map`.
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

COLLECT_HINTS = (
    "collect",
    "collector",
    "profil",
    "perf",
    "ebpf",
    "snoop",
    "trace",
    "nmon",
    "py-spy",
    "arthas",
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
    lines = fm_raw.splitlines()
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0 and ":" in line:
            k, _, v = line.partition(":")
            current_key = k.strip()
            val = v.strip()
            if val in (">", "|", ">-", "|-"):
                fm[current_key] = ""
            else:
                fm[current_key] = val.strip("\"'")
        elif indent > 0 and current_key in fm:
            piece = line.strip()
            fm[current_key] = (fm[current_key] + " " + piece).strip() if fm[current_key] else piece
    return fm, body


def _parse_yaml_stdlib(text: str) -> dict[str, Any]:
    """Pure-stdlib nested YAML subset parser supporting mappings, block lists, flow collections, and block scalars."""
    raw_lines = text.splitlines()

    def _strip_inline_comment(line: str) -> str:
        quote: str | None = None
        for idx, ch in enumerate(line):
            if quote:
                if ch == quote:
                    quote = None
                continue
            if ch in ("'", '"'):
                quote = ch
            elif ch == "#" and (idx == 0 or line[idx - 1] in (" ", "\t")):
                return line[:idx]
        return line

    def _scalar(val: str) -> Any:
        s = val.strip()
        if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
            return s[1:-1]
        low = s.lower()
        if low == "true":
            return True
        if low == "false":
            return False
        if low in ("null", "~", ""):
            return None
        if re.fullmatch(r"-?\d+", s):
            return int(s)
        if re.fullmatch(r"-?\d+\.\d+", s):
            return float(s)
        return s

    def _split_top(inner: str) -> list[str]:
        parts: list[str] = []
        buf: list[str] = []
        depth = 0
        quote: str | None = None
        for ch in inner:
            if quote:
                buf.append(ch)
                if ch == quote:
                    quote = None
                continue
            if ch in ("'", '"'):
                quote = ch
                buf.append(ch)
            elif ch in "[{":
                depth += 1
                buf.append(ch)
            elif ch in "]}":
                depth -= 1
                buf.append(ch)
            elif ch == "," and depth == 0:
                parts.append("".join(buf))
                buf = []
            else:
                buf.append(ch)
        if buf:
            parts.append("".join(buf))
        return [p for p in parts if p.strip()]

    def _flow(val: str) -> Any:
        s = val.strip()
        if s.startswith("[") and s.endswith("]"):
            return [_flow(p) for p in _split_top(s[1:-1])]
        if s.startswith("{") and s.endswith("}"):
            out: dict[str, Any] = {}
            for p in _split_top(s[1:-1]):
                if ":" in p:
                    k, _, v = p.partition(":")
                    out[str(_scalar(k))] = _flow(v)
            return out
        return _scalar(s)

    # Preprocess keeping (indent, stripped_line, raw_line) for non-blank non-comment lines
    entries: list[tuple[int, str, str]] = []
    idx = 0
    while idx < len(raw_lines):
        raw = raw_lines[idx]
        no_comment = _strip_inline_comment(raw).rstrip()
        if no_comment.strip():
            indent = len(no_comment) - len(no_comment.lstrip(" "))
            entries.append((indent, no_comment.strip(), raw))
        idx += 1

    def _parse_block(pos: int, base_indent: int) -> tuple[Any, int]:
        container: Any = None
        while pos < len(entries):
            indent, body, _ = entries[pos]
            if indent < base_indent:
                break
            if indent > base_indent:
                pos += 1
                continue
            if body == "-" or body.startswith("- "):
                if container is None:
                    container = []
                if not isinstance(container, list):
                    break
                item_text = body[2:].strip() if body.startswith("- ") else ""
                if not item_text:
                    pos += 1
                    if pos < len(entries) and entries[pos][0] > indent:
                        child, pos = _parse_block(pos, entries[pos][0])
                        container.append(child)
                    else:
                        container.append(None)
                    continue
                if ":" in item_text and not item_text.startswith(("[", "{", "'", '"')):
                    k, _, v = item_text.partition(":")
                    k = str(_scalar(k))
                    v = v.strip()
                    item_dict: dict[str, Any] = {}
                    pos += 1
                    if v in (">", "|", ">-", "|-"):
                        scalar_lines: list[str] = []
                        while pos < len(entries) and entries[pos][0] > indent:
                            scalar_lines.append(entries[pos][1])
                            pos += 1
                        item_dict[k] = ("\n" if v.startswith("|") else " ").join(scalar_lines).strip()
                    elif v:
                        item_dict[k] = _flow(v)
                    else:
                        if pos < len(entries) and entries[pos][0] > indent + 2:
                            child, pos = _parse_block(pos, entries[pos][0])
                            item_dict[k] = child
                        else:
                            item_dict[k] = None
                    # Sibling keys of this list-item mapping at indent >= indent + 2
                    if pos < len(entries) and entries[pos][0] > indent and not entries[pos][1].startswith("- "):
                        child_indent = entries[pos][0]
                        sibling_map, pos = _parse_block(pos, child_indent)
                        if isinstance(sibling_map, dict):
                            item_dict.update(sibling_map)
                    container.append(item_dict)
                else:
                    container.append(_flow(item_text))
                    pos += 1
                continue

            if ":" not in body:
                pos += 1
                continue
            if container is None:
                container = {}
            if not isinstance(container, dict):
                break
            key, _, rest = body.partition(":")
            key = str(_scalar(key))
            rest = rest.strip()
            pos += 1
            if rest in (">", "|", ">-", "|-"):
                scalar_lines = []
                while pos < len(entries) and entries[pos][0] > indent:
                    scalar_lines.append(entries[pos][1])
                    pos += 1
                container[key] = ("\n" if rest.startswith("|") else " ").join(scalar_lines).strip()
            elif rest:
                container[key] = _flow(rest)
            else:
                if pos < len(entries) and entries[pos][0] > indent:
                    child, pos = _parse_block(pos, entries[pos][0])
                    container[key] = child
                else:
                    container[key] = None
        return container, pos

    parsed, _ = _parse_block(0, 0)
    return parsed if isinstance(parsed, dict) else {}


def parse_structured_yaml(yaml_path: Path, force_stdlib: bool = False) -> dict[str, Any]:
    """Lightweight parser for skill.yaml including nested supervisor/capabilities blocks."""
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
    elif any(h in hay for h in COLLECT_HINTS) and not any(h in hay for h in CODE_MUTATE_HINTS):
        mode = "collect"
    elif layer == "optimize" or any(h in hay for h in CODE_MUTATE_HINTS):
        mode = "mutate_code" if not any(h in hay for h in READONLY_HINTS) or "apply" in skill_id else "readonly"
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
        # Concise summary sentence from description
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
    skills_doc = json.loads((repo / "catalog" / "skills.json").read_text(encoding="utf-8"))
    packages_doc = json.loads((repo / "catalog" / "packages.json").read_text(encoding="utf-8"))
    packages = packages_doc.get("packages", {})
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
        "schema_version": 1,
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
    parser.add_argument("--check", action="store_true", help="Exit 1 if catalog/capabilities.json is stale")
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
            print(f"{out_path} does not exist; run python3 tools/build_capability_index.py", file=sys.stderr)
            return 1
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
