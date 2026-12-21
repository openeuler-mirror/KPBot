#!/usr/bin/env python3
"""Generate the member tables of split domains and the domain-plugin index.

A domain split into subdomain plugins (skills/domains/<domain>/domain.yaml,
docs/governance/repo-structure.md section 1.2) keeps its member lists generated, so the
directory, skill.yaml and the documentation cannot drift apart:

* skills/domains/<domain>/DOMAIN.md: the subdomain index and the full member
  table, between <!-- BEGIN GENERATED:subdomains --> / <!-- BEGIN GENERATED:members -->
  and the matching END markers;
* skills/domains/<domain>/<subdomain>/DOMAIN.md: that subdomain's member table,
  between the members markers;
* skills/workflows/{kpbot-app-tuner,kpbot-code-optimizer}/references/domain-plugins.md:
  the index the orchestrator workflows read when the target system's plugin is
  not installed, so they can tell the user which plugin to add instead of
  silently skipping or degrading it.

Everything outside the markers is hand-written and left untouched.

    python3 tools/build_domain_docs.py           # rewrite the generated blocks
    python3 tools/build_domain_docs.py --check   # exit 1 if any block is stale
"""

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_catalog import domain_registries, tools_registry  # noqa: E402  (same tools/ directory)

REPO = Path(__file__).resolve().parents[1]
CATALOG = REPO / "catalog"
PLUGIN_INDEX = REPO / "skills" / "workflows" / "kpbot-app-tuner" / "references" / "domain-plugins.md"
PLUGIN_INDEXES = (
    PLUGIN_INDEX,
    REPO / "skills" / "workflows" / "kpbot-code-optimizer" / "references" / "domain-plugins.md",
)
MAX_SUMMARY = 120
BLOCK = re.compile(r"(<!-- BEGIN GENERATED:(?P<name>[a-z-]+)[^>]*-->\n)(?P<body>.*?)(<!-- END GENERATED:(?P=name) -->)", re.S)


def read_catalog():
    skills = json.loads((CATALOG / "skills.json").read_text(encoding="utf-8"))["skills"]
    packages = json.loads((CATALOG / "packages.json").read_text(encoding="utf-8"))["packages"]
    return skills, packages


def description_summary(skill_md):
    """First sentence of the frontmatter description, whitespace-collapsed and capped."""
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("---"):
        return ""
    end = text.find("\n---", 3)
    lines = text[3:end].splitlines() if end != -1 else []
    value = []
    for i, line in enumerate(lines):
        if not line.startswith("description:"):
            continue
        head = line[len("description:"):].strip()
        if head in (">", "|", ">-", "|-", ">+", "|+"):
            for nxt in lines[i + 1:]:
                if nxt and not nxt.startswith((" ", "\t")):
                    break
                value.append(nxt.strip())
        else:
            value.append(head.strip("\"'"))
        break
    flat = re.sub(r"\s+", " ", " ".join(value)).strip()
    for stop in ("。", ". ", "；"):
        cut = flat.find(stop)
        if cut != -1:
            flat = flat[:cut]
    flat = flat.replace("|", "\\|")
    return flat if len(flat) <= MAX_SUMMARY else flat[:MAX_SUMMARY].rstrip() + "…"


def table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out.extend("| " + " | ".join(str(c) for c in row) + " |" for row in rows)
    return "\n".join(out) + "\n"


def replace_blocks(text, blocks, where, problems):
    """Swap the body of each named block; report blocks the file lacks."""
    seen = set()

    def swap(match):
        name = match.group("name")
        if name not in blocks:
            return match.group(0)
        seen.add(name)
        return match.group(1) + blocks[name] + match.group(4)

    new = BLOCK.sub(swap, text)
    for name in sorted(set(blocks) - seen):
        problems.append(f"{where}: missing <!-- BEGIN GENERATED:{name} --> ... <!-- END GENERATED:{name} --> block")
    return new


def domain_blocks(domain_dir, data, skills, packages):
    domain = domain_dir.name
    subdomains = data.get("subdomains") or {}
    members = sorted((s for s in skills if s.get("domain") == domain), key=lambda s: s["id"])
    by_sub = {}
    for s in members:
        by_sub.setdefault(s.get("subdomain"), []).append(s)
    summaries = {s["id"]: description_summary(REPO / s["source"] / "SKILL.md") for s in members}

    index_rows = []
    for sub, meta in subdomains.items():
        meta = meta or {}
        index_rows.append((f"[{meta.get('title') or sub}]({sub}/DOMAIN.md)", f"`{sub}/`", f"`{meta.get('plugin')}`",
                           len(by_sub.get(sub, [])), meta.get("scope") or ""))
    bundle = (data.get("bundle") or {}).get("plugin")
    index = table(("子领域", "目录", "插件", "技能数", "范围"), index_rows)
    if bundle:
        index += f"\n整域安装用 bundle 插件 `{bundle}`（依赖上表全部插件，本身不含技能）。\n"

    member_rows = []
    for s in members:
        sub = s.get("subdomain")
        title = ((subdomains.get(sub) or {}).get("title")) or sub
        member_rows.append((f"[`{s['id']}`]({sub}/{s['id']}/SKILL.md)", title, f"`{s.get('package')}`", summaries[s["id"]]))
    domain_doc = {"subdomains": index,
                  "members": table(("Skill", "子领域", "发布插件", "description 首句"), member_rows)}

    sub_docs = {}
    for sub in subdomains:
        rows = []
        for s in by_sub.get(sub, []):
            note = s.get("visibility", "")
            if s.get("visibility") == "internal" and s.get("parent"):
                note = f"internal（随父技能 `{s['parent']}` 所在的 `{s.get('package')}` 发布）"
            rows.append((f"[`{s['id']}`]({s['id']}/SKILL.md)", f"`{s.get('package')}`", note, summaries[s["id"]]))
        sub_docs[sub] = {"members": table(("Skill", "发布插件", "可见性", "description 首句"), rows)}
    return domain_doc, sub_docs


def tools_blocks(tools_dir, data, skills, packages):
    plugins = data.get("plugins") or {}
    exempt = {sid: pkg for pkg, sids in (data.get("exempt") or {}).items() for sid in (sids or [])}
    members = sorted((s for s in skills if s.get("source", "").startswith("skills/tools/")
                      or s.get("package") in plugins), key=lambda s: s["id"])
    by_pkg = {}
    for s in members:
        by_pkg.setdefault(s.get("package"), []).append(s)
    summaries = {s["id"]: description_summary(REPO / s["source"] / "SKILL.md") for s in members}

    plugin_rows = []
    for plugin, meta in plugins.items():
        meta = meta or {}
        deps = ", ".join(f"`{d}`" for d in (packages.get(plugin) or {}).get("dependencies") or []) or "—"
        plugin_rows.append((f"`{plugin}`", meta.get("title") or plugin, len(by_pkg.get(plugin, [])),
                            deps, meta.get("scope") or ""))
    plugin_block = table(("插件", "名称", "技能数", "依赖插件", "范围"), plugin_rows)
    bundle = (data.get("bundle") or {}).get("plugin")
    if bundle:
        plugin_block += f"\n整套跨领域工具一键安装用 bundle 插件 `{bundle}`（依赖上表全部工具插件，本身不含技能）。\n"

    member_rows = []
    for s in members:
        rel_link = f"{s['id']}/SKILL.md" if s["source"].startswith("skills/tools/") else f"../{s['source'][len('skills/'):]}SKILL.md"
        pkg = s.get("package")
        group = ((plugins.get(pkg) or {}).get("title")) or ("豁免（" + pkg + "）" if s["id"] in exempt else pkg)
        member_rows.append((f"[`{s['id']}`]({rel_link})", group, f"`{pkg}`", summaries[s["id"]]))
    return {"plugins": plugin_block,
            "members": table(("Skill", "分组", "发布插件", "description 首句"), member_rows)}


def plugin_index(registries, tools_reg, packages):
    rows = []
    bundles = []
    for domain_dir, data in registries:
        domain = domain_dir.name
        for sub, meta in (data.get("subdomains") or {}).items():
            meta = meta or {}
            plugin = meta.get("plugin")
            deps = ", ".join(f"`{d}`" for d in (packages.get(plugin) or {}).get("dependencies") or []) or "—"
            rows.append((f"`{plugin}`", f"{domain} / {sub}", meta.get("scope") or "", deps))
        bundle = (data.get("bundle") or {}).get("plugin")
        if bundle:
            bundles.append((f"`{bundle}`", domain, (data.get("bundle") or {}).get("description") or ""))
    tool_rows = []
    if tools_reg is not None:
        _tools_dir, data = tools_reg
        for plugin, meta in (data.get("plugins") or {}).items():
            meta = meta or {}
            deps = ", ".join(f"`{d}`" for d in (packages.get(plugin) or {}).get("dependencies") or []) or "—"
            tool_rows.append((f"`{plugin}`", meta.get("title") or plugin, meta.get("scope") or "", deps))
        bundle = (data.get("bundle") or {}).get("plugin")
        if bundle:
            bundles.append((f"`{bundle}`", "tools", (data.get("bundle") or {}).get("description") or ""))
    out = [
        "# 领域插件索引",
        "",
        "> 由 `tools/build_domain_docs.py` 从各领域的 `domain.yaml`、`skills/tools/tools.yaml` 与 `catalog/packages.json` 生成，请勿手改。",
        "",
        "已拆分为子领域插件的领域及跨领域共享工具插件，其技能**只在安装了对应插件时**才存在。诊断确定目标系统后，",
        "若下表中对应插件的技能不在当前可用技能里，不得静默跳过该方向：在报告与交互中明确提示用户",
        "安装该插件（或整域 bundle），并说明缺失插件对结论的影响。",
        "",
        "安装方式：",
        "",
        "- Claude Code：`/plugin install <插件>@kpbot-marketplace`（依赖会一并安装）",
        "- install.sh：`bash install.sh project <claude|opencode|codex> --plugins <插件>[,<插件>...]`",
        "",
        "## 子领域插件",
        "",
        table(("插件", "领域 / 子领域", "适用场景", "依赖插件"), rows).rstrip("\n"),
    ]
    if tool_rows:
        out += ["", "## 跨领域工具插件（tools）", "",
                table(("插件", "名称", "适用场景", "依赖插件"), tool_rows).rstrip("\n")]
    if bundles:
        out += ["", "## 整域 / 整套 bundle", "", table(("插件", "范围", "说明"), bundles).rstrip("\n")]
    return "\n".join(out) + "\n"


def render():
    """Return ({path: new_text}, [problems])."""
    skills, packages = read_catalog()
    registries = domain_registries()
    tools_reg = tools_registry()
    outputs = {}
    problems = []
    for domain_dir, data in registries:
        domain_doc, sub_docs = domain_blocks(domain_dir, data, skills, packages)
        targets = [(domain_dir / "DOMAIN.md", domain_doc)]
        targets += [(domain_dir / sub / "DOMAIN.md", blocks) for sub, blocks in sub_docs.items()]
        for path, blocks in targets:
            where = path.relative_to(REPO).as_posix()
            if not path.is_file():
                problems.append(f"{where}: missing")
                continue
            outputs[path] = replace_blocks(path.read_text(encoding="utf-8"), blocks, where, problems)
    if tools_reg is not None:
        tools_dir, data = tools_reg
        readme = tools_dir / "README.md"
        where = readme.relative_to(REPO).as_posix()
        if not readme.is_file():
            problems.append(f"{where}: missing")
        else:
            outputs[readme] = replace_blocks(readme.read_text(encoding="utf-8"),
                                             tools_blocks(tools_dir, data, skills, packages), where, problems)
    if registries or tools_reg is not None:
        idx_doc = plugin_index(registries, tools_reg, packages)
        for idx_path in PLUGIN_INDEXES:
            outputs[idx_path] = idx_doc
    return outputs, problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if a generated block is stale")
    args = parser.parse_args(argv)
    outputs, problems = render()
    stale = []
    for path, new in sorted(outputs.items()):
        rel = path.relative_to(REPO).as_posix()
        old = path.read_text(encoding="utf-8") if path.is_file() else None
        if old == new:
            continue
        if args.check:
            stale.append(rel)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(new)
        print("wrote: " + rel)
    for line in problems:
        print("ERROR " + line, file=sys.stderr)
    if stale:
        print("stale (rerun tools/build_domain_docs.py): " + ", ".join(stale), file=sys.stderr)
    if stale or problems:
        return 1
    if args.check:
        print("up to date: " + str(len(outputs)) + " generated file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
