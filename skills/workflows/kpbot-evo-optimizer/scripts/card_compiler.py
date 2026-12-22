#!/usr/bin/env python3
"""Validate, polarity-check, and SHA-sign <=100-line Kunpeng Strategy Cards."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

from strategy_query import parse_card_frontmatter


MAX_CARD_LINES = 100
REQUIRED_HEADINGS = (
    "## When to use",
    "## Why it works",
    "## Before and after",
    "## How to verify",
)
NEGATION_PREFIX_RE = re.compile(r"(?:禁止|严禁|切勿|不要|不得|避免|不可|do\s+not|never|avoid|forbid)", re.I)


def _normalize_for_phrase_match(s: str) -> str:
    """Normalize horizontal whitespace, inline code backticks, and optional CJK<->ASCII spacing."""
    out = s.replace("`", "")
    out = re.sub(r"[ \t]+", " ", out)
    out = re.sub(r"(?<=[\u4e00-\u9fff]) +(?=[A-Za-z0-9_+/-])", "", out)
    out = re.sub(r"(?<=[A-Za-z0-9_+/-]) +(?=[\u4e00-\u9fff])", "", out)
    return out.strip()


def validate_strategy_card(text: str, max_lines: int = MAX_CARD_LINES) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    lines = text.splitlines()
    if len(lines) > max_lines:
        errors.append(f"card length {len(lines)} lines exceeds {max_lines}-line distillation budget")

    meta, body, _ = parse_card_frontmatter(text)
    if not meta:
        errors.append("missing YAML frontmatter")
        return {"valid": False, "errors": errors, "warnings": warnings, "meta": {}}

    for req_key in ("schema_version", "id", "kind", "domain", "topics", "scope"):
        if req_key not in meta or meta[req_key] in (None, "", [], {}):
            errors.append(f"missing required frontmatter field: {req_key}")

    if "topics" in meta and meta["topics"] is not None:
        if not isinstance(meta["topics"], list) or not all(str(x).strip() for x in meta["topics"]):
            errors.append(f"frontmatter field 'topics' must be a non-empty YAML list, got {type(meta['topics']).__name__}")

    if "aliases" in meta and meta["aliases"] is not None and not isinstance(meta["aliases"], list):
        errors.append(f"frontmatter field 'aliases' must be a YAML list, got {type(meta['aliases']).__name__}")

    if "scope" in meta and meta["scope"] is not None:
        if not isinstance(meta["scope"], dict):
            errors.append(f"frontmatter field 'scope' must be a mapping, got {type(meta['scope']).__name__}")
        else:
            for scope_list_key in ("cpu_part", "isa", "compiler", "lang", "surface"):
                s_val = meta["scope"].get(scope_list_key)
                if s_val is not None and not isinstance(s_val, list):
                    errors.append(
                        f"frontmatter field 'scope.{scope_list_key}' must be a YAML list, got {type(s_val).__name__}"
                    )

    if meta.get("kind") not in ("strategy-card", "counterexample-card"):
        errors.append(f"invalid kind: {meta.get('kind')!r} (expected 'strategy-card' or 'counterexample-card')")

    cid = str(meta.get("id") or "")
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)+", cid):
        errors.append(f"card id {cid!r} must be kebab-case with >=2 segments")

    for heading in REQUIRED_HEADINGS:
        if heading not in body:
            errors.append(f"missing required section: {heading}")

    for sub_bullet in ("Match", "Check", "Skip"):
        if not re.search(rf"\*\*{sub_bullet}\b", body):
            errors.append(f"'## When to use' must include '**{sub_bullet}**' clause")

    # Polarity anti-inversion checks (prevents negating recommended actions or leaving counterexamples unguarded)
    raw_polarity = meta.get("polarity_assertions")
    if raw_polarity is not None and not isinstance(raw_polarity, dict):
        errors.append(f"frontmatter field 'polarity_assertions' must be a mapping, got {type(raw_polarity).__name__}")
        polarity: dict[str, Any] = {}
    else:
        polarity = raw_polarity or {}

    raw_rec = polarity.get("must_recommend")
    raw_forbid = polarity.get("must_forbid")
    if raw_rec is not None and not isinstance(raw_rec, list):
        errors.append(f"polarity_assertions.must_recommend must be a YAML list, got {type(raw_rec).__name__}")
        must_rec: list[Any] = []
    else:
        must_rec = raw_rec or []

    if raw_forbid is not None and not isinstance(raw_forbid, list):
        errors.append(f"polarity_assertions.must_forbid must be a YAML list, got {type(raw_forbid).__name__}")
        must_forbid: list[Any] = []
    else:
        must_forbid = raw_forbid or []

    if not must_rec or not must_forbid:
        warnings.append("polarity_assertions should specify both must_recommend and must_forbid")

    norm_body = _normalize_for_phrase_match(body)
    for phrase in must_rec:
        phrase_s = str(phrase).strip()
        norm_p = _normalize_for_phrase_match(phrase_s)
        if not norm_p:
            continue
        if norm_p not in norm_body:
            errors.append(f"polarity must_recommend phrase missing from card body: {phrase_s!r}")
        else:
            for line in body.splitlines():
                norm_line = _normalize_for_phrase_match(line)
                if norm_p in norm_line and "Skip" not in line and "must_forbid" not in line:
                    idx = norm_line.find(norm_p)
                    prefix = norm_line[max(0, idx - 12) : idx]
                    if NEGATION_PREFIX_RE.search(prefix):
                        errors.append(
                            f"polarity inversion detected: recommended phrase {phrase_s!r} is negated in {line.strip()!r}"
                        )

    for phrase in must_forbid:
        phrase_s = str(phrase).strip()
        norm_p = _normalize_for_phrase_match(phrase_s)
        if not norm_p:
            continue
        if norm_p not in norm_body:
            errors.append(f"polarity must_forbid counterexample phrase missing from card body: {phrase_s!r}")
        else:
            guarded = False
            for line in body.splitlines():
                norm_line = _normalize_for_phrase_match(line)
                if norm_p in norm_line and (
                    NEGATION_PREFIX_RE.search(line)
                    or "Skip" in line
                    or "Counterexample" in line
                    or "反例" in line
                    or "Before:" in line
                    or "// Before" in line
                ):
                    guarded = True
                    break
            if not guarded:
                errors.append(
                    f"polarity inversion detected: forbidden phrase {phrase_s!r} appears as an unguarded recommendation"
                )

    body_sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return {
        "valid": len(errors) == 0,
        "line_count": len(lines),
        "body_sha256": body_sha,
        "errors": errors,
        "warnings": warnings,
        "meta": meta,
    }


def stamp_card_sha256(text: str, body_sha256: str) -> str:
    if "source_sha256:" in text:
        return re.sub(r"source_sha256:\s*[\"']?[0-9a-fA-F<>a-zA-Z_-]*[\"']?", f'source_sha256: "{body_sha256}"', text, count=1)
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--card", required=True, type=Path, help="Input draft strategy-card.md")
    parser.add_argument("--out", type=Path, help="Optional output path with stamped source_sha256")
    parser.add_argument("--max-lines", type=int, default=MAX_CARD_LINES)
    args = parser.parse_args(argv)

    if not args.card.is_file():
        print(f"error: card file not found: {args.card}", file=sys.stderr)
        return 1

    raw = args.card.read_text(encoding="utf-8")
    check = validate_strategy_card(raw, max_lines=args.max_lines)
    if check["valid"] and args.out:
        stamped = stamp_card_sha256(raw, check["body_sha256"])
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(stamped, encoding="utf-8")
        check["written_to"] = str(args.out)

    print(json.dumps(check, ensure_ascii=False, indent=2))
    return 0 if check["valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
