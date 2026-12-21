#!/usr/bin/env python3
"""Render platform-neutral skill sources into dist/<platform>/.

Reads skills/platform/<platform>.yaml (see docs/platforms/platform-adapters.md section 3)
and applies exactly four whitelisted transformations to a skill directory:

  1. neutral tool names -> the platform's tool names (tools map); a mapping whose
     value is null leaves the neutral name in place, because the platform has no
     such tool and the body has to degrade to prose. Only lines outside fenced
     code blocks tagged with a programming language are touched, so an identifier
     such as read_file inside a script is left alone.
  2. the placeholder ${SKILL_DIR} -> paths.SKILL_DIR, on every line. A following slash
     goes with it: a value of X turns ${SKILL_DIR}/x into X/x; an empty value (the
     platform resolves paths relative to SKILL.md) turns ${SKILL_DIR}/x into x. A bare
     ${SKILL_DIR} (no slash) becomes the value, or "." when the value is empty, because
     the placeholder means "this skill's directory".
  3. paths.rewrite: literal from -> to replacements, applied after the placeholder
     (codex rewrites .claude/skills/ to .agents/skills/, as its installer does)
  4. frontmatter: the keys in frontmatter.strip are removed from SKILL.md, and
     frontmatter.inject.internal_visibility is added when skill.yaml says
     visibility: internal; agents/*.md lose agents.strip_frontmatter

Nothing else is touched. dist/ is not committed.

    python3 tools/render_skills.py                       # pilot skills, all platforms -> dist/
    python3 tools/render_skills.py --skill <id> [...]    # chosen skills, every platform
    python3 tools/render_skills.py --all                 # per platform, the skills that platform installs
    python3 tools/render_skills.py --platform claude     # chosen platforms
    python3 tools/render_skills.py --check               # re-render and verify (see below)
    python3 tools/render_skills.py --audit               # list platform-specific wording left in sources
    python3 tools/render_skills.py --installed-root <dir> --platform opencode --skill <id> [--skill <id> ...]
                                                            # render the named installed skills in place

In --installed-root mode only the named --skill directories are touched: never
the whole tree, which may hold skills the installer does not own. Symbolic-link
directories are skipped and reported, each skill is rendered independently, and
the exit code is 1 when any named skill could not be rendered.

--check renders into a temporary directory and verifies, for each skill and
platform: every differing body line is explained token by token as one of the
transformations 1 to 3; the frontmatter differs only by stripped keys and injected
lines (all other lines identical and in order); and when dist/<platform>/<id>/
exists, its whole tree (SKILL.md, agents/, every other file) equals the fresh
rendering, with no extra or missing file.
--audit reports, per skill, the platform tool names and install paths that still
occur in the main source (for tracking remaining neutral-wording cleanup in main
sources; all legacy OpenCode overlays have already been converged).
"""

import argparse
import difflib
import re
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import catalog_select  # noqa: E402
import platform_yaml  # noqa: E402

PLATFORM_DIR = REPO / "skills" / "platform"
DIST = REPO / "dist"
PILOT_SKILLS = ("apply-optimization", "arm-instructions-query", "compiler-flag-tuning")
SKILL_DIR_TOKEN = "$" + "{SKILL_DIR}"
LANG_FENCES = {"python", "py", "bash", "sh", "shell", "zsh", "json", "yaml", "yml",
               "javascript", "js", "typescript", "ts", "c", "cpp", "rust", "go", "java", "toml"}
TOKEN = re.compile("SKILL_DIR_PLACEHOLDER|[A-Za-z_][A-Za-z0-9_]*|[ ]+|.")
KEY = re.compile("([A-Za-z0-9_.-]+):")
FENCE = re.compile("(" + chr(96) * 3 + "|~~~)(.*)$")
EOL = chr(10)


class RenderError(ValueError):
    pass


# ---------------------------------------------------------------- platforms

def load_platforms(names=None):
    """Return {platform_id: parsed yaml} for skills/platform/*.yaml."""
    platforms = {}
    for path in sorted(PLATFORM_DIR.glob("*.yaml")):
        data = platform_yaml.load(path)
        if not isinstance(data, dict) or data.get("id") != path.stem:
            raise RenderError(f"{path.relative_to(REPO).as_posix()}: id must be {path.stem}")
        for key in ("tools", "paths", "frontmatter"):
            if not isinstance(data.get(key), dict):
                raise RenderError(f"{path.relative_to(REPO).as_posix()}: missing mapping {key}")
        for rule in data["paths"].get("rewrite") or []:
            if not isinstance(rule, dict) or "from" not in rule or "to" not in rule:
                raise RenderError(f"{path.relative_to(REPO).as_posix()}: bad paths.rewrite rule")
        platforms[path.stem] = data
    if names:
        missing = [n for n in names if n not in platforms]
        if missing:
            raise RenderError("unknown platform: " + ", ".join(missing))
        platforms = {n: platforms[n] for n in names}
    return platforms


def tool_map(platform):
    """{neutral name: platform name} for the mappings that have a value."""
    return {k: v for k, v in platform["tools"].items()
            if isinstance(v, str) and v and v != k}


def rewrite_rules(platform):
    return [(r["from"], r["to"]) for r in platform["paths"].get("rewrite") or []]


# ---------------------------------------------------------------- body

def fence_language(line):
    """'', a language tag, or None when the line does not open or close a fence."""
    match = FENCE.match(line.lstrip())
    if not match:
        return None
    return match.group(2).strip().split(" ")[0].lower()


def prose_lines(text):
    """Line numbers in which neutral tool names are replaced: outside fenced
    blocks, excluding fence lines themselves and blocks tagged with a language."""
    out, skip = [], False
    for number, line in enumerate(text.splitlines(), 1):
        tag = fence_language(line)
        if tag is not None:
            skip = (tag in LANG_FENCES) if not skip else False
            continue
        if not skip:
            out.append(number)
    return out


def replace_skill_dir(line, skill_dir):
    if skill_dir:
        value = skill_dir.rstrip("/")
        line = line.replace(SKILL_DIR_TOKEN + "/", value + "/")
        line = line.replace(SKILL_DIR_TOKEN, value)
    else:
        line = line.replace(SKILL_DIR_TOKEN + "/", "")
        line = line.replace(SKILL_DIR_TOKEN, ".")
    return line


def render_body_line(line, platform, replace_tools=True):
    """Every line: the placeholder and paths.rewrite. Prose lines: tool names too."""
    if replace_tools:
        tools = tool_map(platform)
        if tools:
            names = "|".join(sorted(tools, key=len, reverse=True))
            line = re.sub("(?<![A-Za-z0-9_])(" + names + ")(?![A-Za-z0-9_])",
                          lambda m: tools[m.group(0)], line)
    line = replace_skill_dir(line, platform["paths"].get("SKILL_DIR") or "")
    for source, target in rewrite_rules(platform):
        line = line.replace(source, target)
    return line


def render_body(text, platform):
    out = []
    replaced = set(prose_lines(text))
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        body = line.rstrip(chr(13) + EOL)
        out.append(render_body_line(body, platform, number in replaced) + line[len(body):])
    return "".join(out)


# ---------------------------------------------------------------- frontmatter

def split_frontmatter(text):
    """(frontmatter lines without the --- fences, body) or (None, text)."""
    if not text.startswith("---"):
        return None, text
    lines = text.splitlines(keepends=True)
    for index in range(1, len(lines)):
        if lines[index].rstrip(chr(13) + EOL) == "---":
            return lines[1:index], "".join(lines[index + 1:])
    raise RenderError("frontmatter is not closed")


def line_end(text):
    return chr(13) + EOL if chr(13) + EOL in text else EOL


def format_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, dict):
        raise RenderError("use injection_lines for nested values")
    return str(value)


def injection_lines(key, value, indent=0):
    """YAML lines for one injected mapping: scalars as 'key: value', nested
    mappings as a 'key:' line followed by indented children (opencode's
    metadata / opencode/autoinvoke is documented in that nested form)."""
    pad = " " * indent
    if not isinstance(value, dict):
        return [f"{pad}{key}: {format_value(value)}"]
    out = [f"{pad}{key}:"]
    for child, child_value in value.items():
        out += injection_lines(child, child_value, indent + 2)
    return out


def strip_keys(lines, keys):
    """Drop top-level 'key:' lines together with their indented continuation lines."""
    out, skipping = [], False
    for line in lines:
        body = line.rstrip(chr(13) + EOL)
        if body[:1] in (" ", chr(9)):
            if not skipping:
                out.append(line)
            continue
        match = KEY.match(body)
        skipping = bool(keys) and bool(match) and match.group(1) in keys
        if not skipping:
            out.append(line)
    return out


def injected_lines(platform, internal):
    inject = ((platform.get("frontmatter") or {}).get("inject") or {}).get("internal_visibility") if internal else None
    out = []
    for key, value in (inject or {}).items():
        out += [line + EOL for line in injection_lines(key, value)]
    return out


def render_frontmatter(lines, platform, internal):
    out = strip_keys(lines, set((platform.get("frontmatter") or {}).get("strip") or []))
    extra = injected_lines(platform, internal)
    if extra:
        if out and not out[-1].endswith(EOL):
            out[-1] += EOL
        out += extra
    return out


def render_skill_md(text, platform, internal):
    lines, body = split_frontmatter(text)
    rendered = render_body(body, platform)
    if lines is None:
        return rendered
    end = line_end(text)
    return "---" + end + "".join(render_frontmatter(lines, platform, internal)) + "---" + end + rendered


def render_agent_md(text, platform):
    keys = set((platform.get("agents") or {}).get("strip_frontmatter") or [])
    lines, body = split_frontmatter(text)
    if lines is None or not keys:
        return text
    end = line_end(text)
    return "---" + end + "".join(strip_keys(lines, keys)) + "---" + end + body


def is_internal(skill_dir):
    manifest = skill_dir / "skill.yaml"
    return manifest.is_file() and platform_yaml.load(manifest).get("visibility") == "internal"


# ---------------------------------------------------------------- skills

def all_skill_dirs():
    """{skill id: source directory} over every skill selected by any declared platform."""
    found = {}
    platform_ids = sorted(p.stem for p in PLATFORM_DIR.glob("*.yaml")) if PLATFORM_DIR.is_dir() else []
    for tool in (platform_ids or ("claude", "opencode", "codex", "dsh")):
        for row in catalog_select.load(tool, REPO):
            found.setdefault(row[0], row[1])
    return found


def skills_for_platform(platform_id, explicit=None):
    """Explicit skill ids are rendered for every platform. Otherwise the skills
    the catalog selects for this platform: what that platform's installer installs
    (trae and workbuddy are registered in the catalog but have no installer yet)."""
    if explicit:
        found = all_skill_dirs()
        missing = [s for s in explicit if s not in found]
        if missing:
            raise RenderError("unknown skill: " + ", ".join(missing))
        return {s: found[s] for s in explicit}
    return {row[0]: row[1] for row in catalog_select.load(platform_id, REPO)}


def pilot_skills():
    return skills_for_platform("claude", list(PILOT_SKILLS))


def render_skill(skill_dir, platform, out_dir):
    """Copy skill_dir to out_dir, rendering SKILL.md and agents/*.md."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    shutil.copytree(skill_dir, out_dir, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "results"))
    render_in_place(out_dir, platform)
    return out_dir / "SKILL.md"


def render_in_place(skill_dir, platform):
    """Render SKILL.md and agents/*.md inside skill_dir itself (used on installed trees)."""
    targets = [skill_dir / "SKILL.md"]
    agents_dir = skill_dir / ((platform.get("agents") or {}).get("subagent_dir") or "agents")
    if agents_dir.is_dir():
        targets += sorted(agents_dir.glob("*.md"))
    for path in targets:
        text = path.read_bytes().decode("utf-8")
        if path.name == "SKILL.md":
            rendered = render_skill_md(text, platform, is_internal(skill_dir))
        else:
            rendered = render_agent_md(text, platform)
        path.write_bytes(rendered.encode("utf-8"))
    return targets


def render(skills_by_platform, platforms, dist_dir):
    """skills_by_platform: {platform id: {skill id: dir}}. Returns the SKILL.md paths written."""
    written = []
    for platform_id, skills in skills_by_platform.items():
        for skill_id, skill_dir in skills.items():
            written.append(render_skill(skill_dir, platforms[platform_id], dist_dir / platform_id / skill_id))
    return written


# ---------------------------------------------------------------- checking

def tokenize(text):
    """Tokens for diffing; the placeholder is one token so a path substitution is one edit."""
    return [SKILL_DIR_TOKEN if t == "SKILL_DIR_PLACEHOLDER" else t
            for t in TOKEN.findall(text.replace(SKILL_DIR_TOKEN, "SKILL_DIR_PLACEHOLDER"))]


def offsets(tokens):
    out, at = [0], 0
    for token in tokens:
        at += len(token)
        out.append(at)
    return out


def explain_line(source, rendered, platform):
    """The whitelisted substitutions turning source into rendered, or None."""
    tools = tool_map(platform)
    value = platform["paths"].get("SKILL_DIR") or ""
    before_tokens, after_tokens = tokenize(source), tokenize(rendered)
    before_at, after_at = offsets(before_tokens), offsets(after_tokens)
    edits = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, before_tokens, after_tokens, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        before, after = before_tokens[i1:i2], after_tokens[j1:j2]
        joined = "".join(after)
        # What the placeholder may become depends on the platform's value: a non-empty
        # value must appear; only an empty value may collapse to "" or ".".
        bare_ok = (value,) if value else ("", ".")
        slash_ok = (value.rstrip("/") + "/",) if value else ("",)
        if before == [SKILL_DIR_TOKEN] and joined in bare_ok:
            edits.append((SKILL_DIR_TOKEN, joined))
        elif before == [SKILL_DIR_TOKEN, "/"] and joined in slash_ok:
            edits.append((SKILL_DIR_TOKEN + "/", joined))
        elif len(before) == 1 and len(after) == 1 and tools.get(before[0]) == after[0]:
            edits.append((before[0], after[0]))
        elif any(_inside_rewrite(source, rendered, before_at[i1], before_at[i2], after_at[j1], rule)
                 for rule in rewrite_rules(platform)):
            edits.append(("rewrite", joined))
        else:
            return None
    return edits


def _inside_rewrite(source, rendered, start, end, rendered_start, rule):
    """The changed span [start, end) of source lies inside one occurrence of
    rule[0], and the rendered line carries rule[1] at the matching position."""
    origin, target = rule
    at = source.find(origin)
    while at != -1:
        if at <= start and end <= at + len(origin):
            return rendered[rendered_start - (start - at):][:len(target)] == target
        at = source.find(origin, at + 1)
    return False


def explain_frontmatter(source_text, rendered_text, platform, internal):
    """Problems with the frontmatter: removed keys outside strip, lines that are
    not the expected injection, or any other change in order or content."""
    source_lines, _ = split_frontmatter(source_text)
    rendered_lines, _ = split_frontmatter(rendered_text)
    if source_lines is None or rendered_lines is None:
        return [] if source_lines is None and rendered_lines is None else ["frontmatter presence changed"]
    strip = set((platform.get("frontmatter") or {}).get("strip") or [])
    expected = [l.rstrip(chr(13) + EOL) for l in strip_keys(source_lines, strip)]
    extra = [l.rstrip(chr(13) + EOL) for l in injected_lines(platform, internal)]
    actual = [l.rstrip(chr(13) + EOL) for l in rendered_lines]
    if actual[:len(expected)] == expected and actual[len(expected):] == extra:
        return []
    removed = sorted({KEY.match(l).group(1) for l in source_lines if KEY.match(l) and not l[:1].isspace()}
                     - {KEY.match(l).group(1) for l in rendered_lines if KEY.match(l) and not l[:1].isspace()})
    problems = ["frontmatter differs beyond strip and inject"]
    problems += [f"key removed but not in frontmatter.strip: {key}" for key in removed if key not in strip]
    return problems


def explain_diff(source_text, rendered_text, platform, internal=False):
    """(edits, unexplained): body lines token by token, plus the frontmatter rules."""
    _, source_body = split_frontmatter(source_text)
    _, rendered_body = split_frontmatter(rendered_text)
    source_lines, rendered_lines = source_body.splitlines(), rendered_body.splitlines()
    edits, unexplained = [], list(explain_frontmatter(source_text, rendered_text, platform, internal))
    if len(source_lines) != len(rendered_lines):
        return [], unexplained + [f"line count changed: {len(source_lines)} -> {len(rendered_lines)}"]
    for index, (a, b) in enumerate(zip(source_lines, rendered_lines), 1):
        if a == b:
            continue
        found = explain_line(a, b, platform)
        if found is None:
            unexplained.append(f"body line {index}: {a!r} -> {b!r}")
        else:
            edits.extend(found)
    return edits, unexplained


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def check(skills_by_platform, platforms, dist_dir=DIST):
    """Render to a temp dir, explain every diff, and compare whole trees with dist_dir."""
    problems, total, compared = [], 0, 0
    with tempfile.TemporaryDirectory(prefix="kpbot-render-") as tmp:
        fresh = Path(tmp)
        for platform_id, skills in skills_by_platform.items():
            platform = platforms[platform_id]
            for skill_id, skill_dir in skills.items():
                out_dir = fresh / platform_id / skill_id
                out = render_skill(skill_dir, platform, out_dir)
                source = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
                rendered = out.read_text(encoding="utf-8")
                edits, unexplained = explain_diff(source, rendered, platform, is_internal(skill_dir))
                total += len(edits)
                problems += [f"{platform_id}/{skill_id}: {item}" for item in unexplained]
                if SKILL_DIR_TOKEN in rendered:
                    problems.append(f"{platform_id}/{skill_id}: {SKILL_DIR_TOKEN} left in the output")
                existing = dist_dir / platform_id / skill_id
                if existing.is_dir():  # a dist tree without SKILL.md is compared, and reported, too
                    compared += 1
                    fresh_tree, dist_tree = tree(out_dir), tree(existing)
                    for path in sorted(set(fresh_tree) | set(dist_tree)):
                        if path not in dist_tree:
                            problems.append(f"{platform_id}/{skill_id}: dist/ is missing {path}")
                        elif path not in fresh_tree:
                            problems.append(f"{platform_id}/{skill_id}: dist/ has an extra file {path}")
                        elif fresh_tree[path] != dist_tree[path]:
                            problems.append(f"{platform_id}/{skill_id}: dist/{path} is stale, re-run the renderer")
    return problems, total, compared


def audit(skills_by_platform, platforms):
    """Platform-specific wording still present in the main sources."""
    findings = []
    for platform_id, skills in skills_by_platform.items():
        platform = platforms[platform_id]
        for skill_id, skill_dir in skills.items():
            text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
            prose = EOL.join(text.splitlines()[n - 1] for n in prose_lines(text))
            for neutral, name in sorted(tool_map(platform).items()):
                hits = len(re.findall("(?<![A-Za-z0-9_])" + re.escape(name) + "(?![A-Za-z0-9_])", prose))
                if hits:
                    findings.append((skill_id, platform_id, name, neutral, hits))
            value = platform["paths"].get("SKILL_DIR") or ""
            if value and value in text:
                findings.append((skill_id, platform_id, value, SKILL_DIR_TOKEN, text.count(value)))
    return findings


# ---------------------------------------------------------------- cli

def main(argv=None):
    # A path with characters the console cannot encode (an emoji on a GBK Windows
    # terminal) must not turn a successful render into a crash.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="backslashreplace")
            except (ValueError, OSError):
                pass
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--skill", action="append", help="skill id to render on every platform (repeatable)")
    parser.add_argument("--all", action="store_true", help="every skill the platform installs")
    parser.add_argument("--platform", action="append", help="platform id (repeatable)")
    parser.add_argument("--dist", type=Path, default=DIST)
    parser.add_argument("--installed-root", type=Path,
                        help="render the --skill directories under DIR in place for one --platform "
                             "(what installers call; never the whole tree, which may hold user skills)")
    parser.add_argument("--check", action="store_true", help="verify instead of writing")
    parser.add_argument("--audit", action="store_true", help="report platform-specific wording in sources")
    args = parser.parse_args(argv)
    try:
        if args.installed_root:
            if not args.platform or len(args.platform) != 1:
                raise RenderError("--installed-root needs exactly one --platform")
            platform = load_platforms(args.platform)[args.platform[0]]
            if not args.installed_root.is_dir():
                raise RenderError(f"{args.installed_root} is not a directory")
            if not args.skill:
                raise RenderError("--installed-root renders only named skills; pass --skill for each one")
            failed = []
            for skill_id in args.skill:
                skill_dir = args.installed_root / skill_id
                # A symlinked directory is somebody else's tree (for example a user's own
                # repository); writing through it would edit files the installer does not own.
                if skill_dir.is_symlink():
                    failed.append(f"{skill_id}: skipped, the directory is a symbolic link")
                elif not (skill_dir / "SKILL.md").is_file():
                    failed.append(f"{skill_id}: no SKILL.md under {args.installed_root}")
                else:
                    try:
                        render_in_place(skill_dir, platform)
                    except (RenderError, UnicodeDecodeError, OSError) as error:
                        failed.append(f"{skill_id}: {error}")
            print(f"rendered {len(args.skill) - len(failed)} of {len(args.skill)} installed skill "
                  f"director(y/ies) under {args.installed_root} for {args.platform[0]}")
            for item in failed:
                print("  " + item, file=sys.stderr)
            return 1 if failed else 0
        platforms = load_platforms(args.platform)
        explicit = args.skill or (None if args.all else list(PILOT_SKILLS))
        skills_by_platform = {pid: skills_for_platform(pid, explicit) for pid in platforms}
        count = sum(len(s) for s in skills_by_platform.values())
        if args.audit:
            for skill_id, platform_id, name, neutral, hits in audit(skills_by_platform, platforms):
                print(f"{skill_id}: {platform_id} writes {name!r} for {neutral!r}: {hits} in the main source")
            return 0
        if args.check:
            problems, edits, compared = check(skills_by_platform, platforms, args.dist)
            scope = ", ".join(f"{pid} {len(s)}" for pid, s in skills_by_platform.items())
            print(f"{scope}: {edits} whitelisted edit(s), {compared} dist tree(s) compared")
            for problem in problems:
                print("  " + problem)
            return 1 if problems else 0
        written = render(skills_by_platform, platforms, args.dist)
        scope = ", ".join(f"{pid} {len(s)}" for pid, s in skills_by_platform.items())
        print(f"rendered {count} skill directories ({scope}) into {args.dist}; {len(written)} SKILL.md written")
    except (RenderError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
