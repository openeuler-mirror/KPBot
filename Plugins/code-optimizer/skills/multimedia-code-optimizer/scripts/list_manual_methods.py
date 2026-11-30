#!/usr/bin/env python3
"""列出 summary/manual/ 与 summary/user/ 里的 manual 经验条目。

manual 经验由用户维护，没有固定的 patterns 目录。本脚本把每个 Markdown 文件里的
每个一级标题算作一条经验；空文件跳过；没有一级标题的非空文件按整文件算一条。
这样 optimize 模式匹配 manual、以及“manual 无提升先问用户”时，条数和标题是稳定的，
不靠模型目测。

用法:
    python3 list_manual_methods.py [--skill-root /path/to/skill]

输出（JSON，pretty-printed）:
    {"success": true, "count": 1,
     "methods": [{"title": "...", "path": "summary/manual/NEON_NEON/summary.md",
                  "line": 1, "section": "manual"}],
     "files": ["summary/manual/NEON_NEON/summary.md"],
     "error_message": ""}

退出码: 0 正常（count=0 也算正常）；1 路径不是技能目录或文件读不了。
"""

import argparse
import json
import os
import re
import sys

SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
H1_RE = re.compile(r"^#\s+(.+?)\s*$")
FENCE_RE = re.compile(r"^\s*```")


def collect(root):
    """返回 (methods, files, error_message)。"""
    methods = []
    files = []
    for section in ("manual", "user"):
        base = os.path.join(root, "summary", section)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for name in sorted(filenames):
                if not name.endswith(".md"):
                    continue
                path = os.path.join(dirpath, name)
                try:
                    with open(path, "r", encoding="utf-8", errors="replace") as handle:
                        text = handle.read()
                except OSError as exc:
                    return None, None, "cannot read %s: %s" % (path, exc)
                if not text.strip():
                    continue
                rel = os.path.relpath(path, root).replace(os.sep, "/")
                files.append(rel)

                entries = []
                in_fence = False
                for lineno, line in enumerate(text.splitlines(), 1):
                    if FENCE_RE.match(line):
                        in_fence = not in_fence
                        continue
                    if in_fence:
                        continue
                    match = H1_RE.match(line)
                    if match:
                        entries.append((match.group(1).strip(), lineno))
                if not entries:
                    first = next((line.strip().lstrip("#").strip()
                                  for line in text.splitlines() if line.strip()),
                                 name)
                    entries = [(first or name, 1)]
                for title, lineno in entries:
                    methods.append({"title": title, "path": rel,
                                    "line": lineno, "section": section})
    return methods, files, ""


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--skill-root",
                        default=SKILL_ROOT,
                        help="技能根目录（默认取本脚本上一级目录）")
    args = parser.parse_args(argv)

    root = os.path.realpath(os.path.expanduser(args.skill_root))
    if not os.path.isfile(os.path.join(root, "SKILL.md")):
        print(json.dumps({"success": False, "count": 0, "methods": [],
                          "files": [],
                          "error_message": "not a skill directory: %s" % root},
                         ensure_ascii=False, indent=2))
        return 1

    methods, files, error = collect(root)
    if error:
        print(json.dumps({"success": False, "count": 0, "methods": [],
                          "files": [], "error_message": error},
                         ensure_ascii=False, indent=2))
        return 1

    print(json.dumps({"success": True,
                      "count": len(methods),
                      "methods": methods,
                      "files": files,
                      "error_message": ""},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
