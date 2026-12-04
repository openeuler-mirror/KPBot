#!/usr/bin/env python3
"""A small YAML subset parser for Plugins/platform/*.yaml.

Standard library only (the test suite does not depend on PyYAML). Supports the
forms the platform adapter files use:

* nested mappings by indentation (2 spaces per level)
* block lists ("- item") and flow lists ("[a, b]")
* flow mappings ("{k: v, k2: v2}") and "{}"
* scalars: true/false/null/~ (and quoted strings left as-is)
* full-line comments; a "#" after a value ends the line

Not supported: anchors, multi-line strings, multi-document, complex keys.
"""

import re

_COMMENT = re.compile(r"(^|\s)#.*$")
_BOOL = {"true": True, "false": False}
_NULL = {"null": None, "~": None, "": None}


def _scalar(text):
    value = text.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    if value.lower() in _BOOL:
        return _BOOL[value.lower()]
    if value in _NULL:
        return None
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    return value


def _split_top(text, sep=","):
    """Split on sep outside quotes and brackets."""
    out, depth, quote, buf = [], 0, None, []
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        if ch == sep and depth == 0:
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if buf:
        out.append("".join(buf))
    return [p for p in out if p.strip()]


def _flow(text):
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        return [_flow(p) for p in _split_top(text[1:-1])]
    if text.startswith("{") and text.endswith("}"):
        result = {}
        for part in _split_top(text[1:-1]):
            if ":" not in part:
                continue
            key, _, value = part.partition(":")
            result[_scalar(key)] = _flow(value)
        return result
    return _scalar(text)


def _strip_comment(line):
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def parse(text):
    """Parse the YAML subset into Python objects."""
    lines = []
    for raw in text.splitlines():
        stripped = _strip_comment(raw).rstrip()
        if stripped.strip():
            lines.append(stripped)

    def block(index, indent):
        """Parse a mapping or list at lines[index] with the given indent."""
        result = None
        while index < len(lines):
            line = lines[index]
            pad = len(line) - len(line.lstrip())
            if pad < indent:
                break
            if pad > indent:
                raise ValueError(f"unexpected indent: {line!r}")
            body = line.strip()
            if body.startswith("- "):
                if result is None:
                    result = []
                if not isinstance(result, list):
                    raise ValueError(f"mixed list and mapping at {line!r}")
                item_text = body[2:].strip()
                if ":" in item_text and not item_text.startswith(("[", "{", "\"", "'")):
                    # "- key: value": a mapping item, possibly with nested keys following
                    first = item_text
                    result.append({})
                    key, _, value = first.partition(":")
                    result[-1][key.strip()] = _flow(value) if value.strip() else None
                    # nested keys of this item are indented by 2 more than the dash
                    index += 1
                    while index < len(lines):
                        nxt = lines[index]
                        npad = len(nxt) - len(nxt.lstrip())
                        if npad < indent + 2 or nxt.strip().startswith("- "):
                            break
                        k2, _, v2 = nxt.strip().partition(":")
                        result[-1][k2.strip()] = _flow(v2) if v2.strip() else None
                        index += 1
                    continue
                result.append(_flow(item_text))
                index += 1
                continue
            if ":" not in body:
                raise ValueError(f"expected key: value at {line!r}")
            if result is None:
                result = {}
            if not isinstance(result, dict):
                raise ValueError(f"mixed mapping and list at {line!r}")
            key, _, value = body.partition(":")
            key = key.strip().strip("\"'")
            value = value.strip()
            index += 1
            if value:
                result[key] = _flow(value)
                continue
            # nested block (or empty)
            if index < len(lines):
                npad = len(lines[index]) - len(lines[index].lstrip())
                if npad > indent:
                    child, index = block(index, npad)
                    result[key] = child
                    continue
            result[key] = None
        return result, index

    data, _ = block(0, 0)
    return data


def load(path):
    from pathlib import Path
    return parse(Path(path).read_text(encoding="utf-8"))


if __name__ == "__main__":
    import sys
    import json
    print(json.dumps(load(sys.argv[1]), ensure_ascii=False, indent=2))
