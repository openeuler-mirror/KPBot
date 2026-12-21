#!/usr/bin/env python3
"""Decoupled strategy-card hybrid retriever with domain routing, Kunpeng scope filtering, and counterexample pairing.

Gracefully degrades to an empty result list when no external strategy content pack is installed,
matching openPangu-aoa's framework/content decoupling contract.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
from typing import Any


TOKEN_RE = re.compile(r"[a-z0-9_+#.-]{2,}|[\u4e00-\u9fff]")


def tokenize_hybrid(text: str) -> list[str]:
    """Extract ASCII technical symbols (intrinsics/flags/PMU) plus CJK unigrams & bigrams for symptom recall."""
    low = text.lower()
    raw = TOKEN_RE.findall(low)
    tokens: list[str] = []
    cjk_buf: list[str] = []
    for tok in raw:
        if len(tok) == 1 and "\u4e00" <= tok <= "\u9fff":
            cjk_buf.append(tok)
            tokens.append(tok)
        else:
            if len(cjk_buf) >= 2:
                tokens.extend(cjk_buf[i] + cjk_buf[i + 1] for i in range(len(cjk_buf) - 1))
            cjk_buf = []
            tokens.append(tok)
    if len(cjk_buf) >= 2:
        tokens.extend(cjk_buf[i] + cjk_buf[i + 1] for i in range(len(cjk_buf) - 1))
    return tokens


def _as_str_list(val: Any) -> list[str]:
    """Normalize YAML list or accidental scalar into a clean list of non-empty strings."""
    if val is None or val == "":
        return []
    if isinstance(val, (list, tuple, set)):
        return [str(x).strip() for x in val if str(x).strip()]
    s = str(val).strip()
    return [s] if s else []


def parse_card_frontmatter(text: str) -> tuple[dict[str, Any], str, int]:
    """Parse minimal YAML frontmatter of a strategy card without PyYAML dependency."""
    if not text.startswith("---\n"):
        return {}, text, 1
    end = text.find("\n---", 4)
    if end == -1:
        return {}, text, 1
    fm_lines = text[4:end].splitlines()
    body = text[end + 4:].lstrip("\n")
    body_start_line = text[: end + 4].count("\n") + 1

    meta: dict[str, Any] = {}
    section_map: dict[str, dict[str, Any]] = {}
    cur_section: str | None = None
    cur_list_key: str | None = None

    def _parse_val(v: str) -> Any:
        v = v.strip()
        if v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            if not inner:
                return []
            return [x.strip().strip("\"'") for x in inner.split(",") if x.strip()]
        if v.lower() in ("true", "false"):
            return v.lower() == "true"
        if re.fullmatch(r"-?[0-9]+", v):
            return int(v)
        return v.strip("\"'")

    for raw in fm_lines:
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        stripped = raw.strip()
        if indent == 0 and ":" in stripped:
            cur_section = None
            cur_list_key = None
            k, _, v = stripped.partition(":")
            k, v = k.strip(), v.strip()
            if not v:
                section_map[k] = {}
                meta[k] = section_map[k]
                cur_section = k
            else:
                meta[k] = _parse_val(v)
        elif indent > 0 and cur_section is not None:
            if stripped.startswith("- ") and cur_list_key:
                lst = section_map[cur_section].setdefault(cur_list_key, [])
                if isinstance(lst, list):
                    lst.append(_parse_val(stripped[2:]))
            elif stripped.startswith("- ") and cur_list_key is None:
                # Top-level YAML block sequence (e.g. `topics:\n  - sve`)
                if not isinstance(meta.get(cur_section), list):
                    meta[cur_section] = []
                meta[cur_section].append(_parse_val(stripped[2:]))
            elif ":" in stripped:
                sk, _, sv = stripped.partition(":")
                sk, sv = sk.strip(), sv.strip()
                if not sv:
                    section_map[cur_section][sk] = []
                    cur_list_key = sk
                else:
                    section_map[cur_section][sk] = _parse_val(sv)
                    cur_list_key = None
    return meta, body, body_start_line


def extract_counterexample_section(body: str) -> str:
    """Extract Skip / Counterexample lines so positive hits always surface failure boundaries."""
    lines = body.splitlines()
    captured: list[str] = []
    in_skip = False
    for line in lines:
        if re.search(r"\b(?:Skip|Counterexample)\b|反例", line, re.I):
            in_skip = True
            captured.append(line.strip())
            continue
        if in_skip:
            if line.startswith("## ") or (line.strip().startswith("- **") and "Skip" not in line):
                break
            if line.strip():
                captured.append(line.strip())
    return " ".join(captured)


def discover_pack_roots(explicit_dirs: list[Path] | None = None, skill_dir: Path | None = None) -> list[Path]:
    roots: list[Path] = []
    for d in explicit_dirs or []:
        if d.is_dir():
            roots.append(d.resolve())
    env_dir = os.environ.get("KPBOT_STRATEGY_PACK_DIR")
    if env_dir:
        for part in env_dir.split(os.pathsep):
            p = Path(part)
            if p.is_dir():
                roots.append(p.resolve())
    cwd_pack = Path.cwd() / ".kpbot" / "strategy-pack"
    if cwd_pack.is_dir():
        roots.append(cwd_pack.resolve())
    home_pack = Path.home() / ".kpbot" / "strategy-packs"
    if home_pack.is_dir():
        roots.append(home_pack.resolve())
    if skill_dir is not None:
        seed_dir = skill_dir / "references" / "seed-cards"
        if seed_dir.is_dir():
            roots.append(seed_dir.resolve())
    # Deduplicate preserving order
    unique: list[Path] = []
    seen = set()
    for r in roots:
        if r not in seen:
            seen.add(r)
            unique.append(r)
    return unique


def load_cards(roots: list[Path]) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for root in roots:
        emb_file = root / "embeddings.json"
        embeddings: dict[str, list[float]] = {}
        if emb_file.is_file():
            try:
                embeddings = json.loads(emb_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                embeddings = {}
        for md in sorted(root.rglob("*.md")):
            text = md.read_text(encoding="utf-8", errors="replace")
            meta, body, body_line = parse_card_frontmatter(text)
            if meta.get("kind") not in ("strategy-card", "counterexample-card"):
                continue
            sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
            cid = str(meta.get("id") or md.stem)
            cards.append(
                {
                    "id": cid,
                    "kind": meta.get("kind"),
                    "domain": str(meta.get("domain") or "general"),
                    "topics": [x.lower() for x in _as_str_list(meta.get("topics"))],
                    "aliases": _as_str_list(meta.get("aliases")),
                    "scope": meta.get("scope") if isinstance(meta.get("scope"), dict) else {},
                    "evidence": meta.get("evidence") if isinstance(meta.get("evidence"), dict) else {},
                    "path": str(md),
                    "sha256": sha,
                    "read_id": f"{cid}@{sha[:12]}",
                    "line_range": [1, text.count("\n") + 1],
                    "body_start_line": body_line,
                    "counterexample_excerpt": extract_counterexample_section(body),
                    "body": body,
                    "full_text": text,
                    "embedding": embeddings.get(cid),
                }
            )
    return cards


def scope_compatibility(
    card_scope: dict[str, Any],
    cpu_part: str | None,
    isa: str | None,
    lang: str | None,
    surface: str | None = None,
) -> tuple[bool, float, list[str]]:
    """Return (compatible, multiplier, notes); penalizes or filters hardware/surface scope conflicts."""
    multiplier = 1.0
    notes: list[str] = []

    surfaces = [x.lower() for x in _as_str_list(card_scope.get("surface"))]
    if surface and surfaces:
        if surface.lower() in surfaces or surface.lower() == "hybrid":
            multiplier *= 1.2
            notes.append(f"surface={surface}")
        else:
            multiplier *= 0.5
            notes.append(f"cross-surface({surfaces} -> {surface})")

    parts = [x.lower() for x in _as_str_list(card_scope.get("cpu_part"))]
    if cpu_part and parts:
        if cpu_part.lower() in parts:
            multiplier *= 1.2
            notes.append(f"exact cpu_part={cpu_part}")
        else:
            return False, 0.0, [f"cpu_part mismatch: card requires {parts}, target is {cpu_part}"]

    isas = [x.lower() for x in _as_str_list(card_scope.get("isa"))]
    if isa and isas:
        req_isas = {x.strip().lower() for x in isa.split(",") if x.strip()}
        if req_isas & set(isas):
            multiplier *= 1.15
            notes.append(f"isa overlap={sorted(req_isas & set(isas))}")
        else:
            return False, 0.0, [f"isa mismatch: card requires {isas}, target has {sorted(req_isas)}"]

    langs = [x.lower() for x in _as_str_list(card_scope.get("lang"))]
    if lang and langs and lang.lower() not in langs:
        multiplier *= 0.4
        notes.append(f"cross-language adaptation needed ({langs} -> {lang})")

    return True, multiplier, notes


def bm25_rank(
    query: str,
    cards: list[dict[str, Any]],
    domain: str | None = None,
    cpu_part: str | None = None,
    isa: str | None = None,
    lang: str | None = None,
    surface: str | None = None,
    query_embedding: list[float] | None = None,
) -> list[dict[str, Any]]:
    q_tokens = tokenize_hybrid(query)
    if not cards:
        return []

    # Explicit domain routing first (avoids cross-domain noise just like openPangu-aoa!)
    routed: list[tuple[dict[str, Any], float, list[str]]] = []
    for c in cards:
        ok, mult, notes = scope_compatibility(c["scope"], cpu_part, isa, lang, surface=surface)
        if not ok:
            continue
        if domain and domain != "all":
            c_dom = c["domain"].lower()
            if domain.lower() not in c_dom and c_dom not in domain.lower():
                mult *= 0.35
                notes.append(f"out-of-domain({c_dom})")
            else:
                mult *= 1.25
        routed.append((c, mult, notes))

    if not routed:
        return []

    doc_tokens_list = []
    df: dict[str, int] = {}
    for c, _, _ in routed:
        header_boost = " ".join([c["id"], c["domain"], *c["topics"], *c["aliases"]]) * 2
        toks = tokenize_hybrid(header_boost + "\n" + c["body"])
        doc_tokens_list.append(toks)
        for ut in set(toks):
            df[ut] = df.get(ut, 0) + 1

    n_docs = len(routed)
    avg_dl = sum(len(t) for t in doc_tokens_list) / max(1, n_docs)
    k1, b = 1.5, 0.75

    scored: list[dict[str, Any]] = []
    for (c, mult, notes), d_toks in zip(routed, doc_tokens_list):
        tf: dict[str, int] = {}
        for t in d_toks:
            tf[t] = tf.get(t, 0) + 1
        dl = len(d_toks)
        bm25 = 0.0
        for qt in q_tokens:
            f = tf.get(qt, 0)
            if f == 0:
                continue
            idf = math.log(1.0 + (n_docs - df.get(qt, 0) + 0.5) / (df.get(qt, 0) + 0.5))
            bm25 += idf * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / max(1.0, avg_dl)))

        # Optional dense cosine fusion when precomputed embeddings are supplied
        dense_bonus = 0.0
        if query_embedding and isinstance(c.get("embedding"), list) and len(query_embedding) == len(c["embedding"]):
            dot = sum(x * y for x, y in zip(query_embedding, c["embedding"]))
            na = math.sqrt(sum(x * x for x in query_embedding)) or 1.0
            nb = math.sqrt(sum(y * y for y in c["embedding"])) or 1.0
            dense_bonus = max(0.0, dot / (na * nb)) * 4.0

        final_score = (bm25 + dense_bonus) * mult
        if final_score > 0 or not q_tokens:
            scored.append(
                {
                    "card": c,
                    "score": round(final_score, 4),
                    "scope_notes": notes,
                }
            )

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored


def stage_positive_and_counterexamples(
    ranked: list[dict[str, Any]], all_cards: list[dict[str, Any]], top_k: int = 3, max_bytes: int = 20480
) -> list[dict[str, Any]]:
    """Pair top positive strategy cards with matching counterexample boundaries within strict context budget."""
    positives = [r for r in ranked if r["card"]["kind"] == "strategy-card"]
    negatives = [c for c in all_cards if c["kind"] == "counterexample-card"]

    selected: list[dict[str, Any]] = []
    used_bytes = 0
    for item in positives[:top_k]:
        card = item["card"]
        card_topics = set(card["topics"])
        paired_negatives = []
        for neg in negatives:
            if card_topics & set(neg["topics"]) or neg["domain"] == card["domain"]:
                paired_negatives.append(
                    {
                        "id": neg["id"],
                        "read_id": neg["read_id"],
                        "sha256": neg["sha256"],
                        "counterexample": neg["counterexample_excerpt"] or neg["body"][:400],
                    }
                )
        entry = {
            "id": card["id"],
            "read_id": card["read_id"],
            "sha256": card["sha256"],
            "domain": card["domain"],
            "topics": card["topics"],
            "scope": card["scope"],
            "evidence_status": (card["evidence"] or {}).get("status", "unknown"),
            "line_range": card["line_range"],
            "score": item["score"],
            "scope_notes": item["scope_notes"],
            "inline_counterexample": card["counterexample_excerpt"],
            "paired_counterexample_cards": paired_negatives[:2],
            "content": card["full_text"],
        }
        entry_bytes = len(json.dumps(entry, ensure_ascii=False).encode("utf-8"))
        if selected and used_bytes + entry_bytes > max_bytes:
            break
        selected.append(entry)
        used_bytes += entry_bytes
    return selected


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", nargs="?", default="", help="Symptom, mechanism, intrinsic, or bottleneck query")
    parser.add_argument("--list", action="store_true", help="List available strategy cards in configured packs")
    parser.add_argument("--pack-dir", action="append", type=Path, help="Additional strategy-card directory")
    parser.add_argument("--no-seed", action="store_true", help="Ignore bundled seed cards (simulate missing content pack)")
    parser.add_argument("--domain", default="all", help="Explicit domain filter (simd, memory, concurrency, compiler, lib-swap, app-config, os-param, hw-param, all)")
    parser.add_argument("--surface", help="Optimization surface filter/boost (code, compiler, lib-swap, app-config, os-param, hw-param, hybrid)")
    parser.add_argument("--cpu-part", help="Target Kunpeng CPU part (e.g. 0xd01, 0xd03, 0xd06)")
    parser.add_argument("--isa", help="Comma-separated supported ISAs (e.g. neon,sve,lse)")
    parser.add_argument("--lang", help="Target language (c, cpp, rust)")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--max-bytes", type=int, default=20480)
    args = parser.parse_args(argv)

    skill_dir = None if args.no_seed else Path(__file__).resolve().parents[1]
    roots = discover_pack_roots(args.pack_dir, skill_dir=skill_dir)
    cards = load_cards(roots)

    if not cards:
        print(
            json.dumps(
                {
                    "schema_version": 1,
                    "pack_status": "empty_or_missing",
                    "pack_roots": [str(r) for r in roots],
                    "total_cards": 0,
                    "results": [],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.list:
        summary = [
            {
                "id": c["id"],
                "kind": c["kind"],
                "domain": c["domain"],
                "read_id": c["read_id"],
                "sha256": c["sha256"],
                "scope": c["scope"],
            }
            for c in cards
        ]
        print(
            json.dumps(
                {
                    "schema_version": 1,
                    "pack_status": "loaded",
                    "pack_roots": [str(r) for r in roots],
                    "total_cards": len(cards),
                    "cards": summary,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    ranked = bm25_rank(
        query=args.query,
        cards=cards,
        domain=args.domain,
        cpu_part=args.cpu_part,
        isa=args.isa,
        lang=args.lang,
        surface=args.surface,
    )
    staged = stage_positive_and_counterexamples(ranked, cards, top_k=args.top_k, max_bytes=args.max_bytes)
    print(
        json.dumps(
            {
                "schema_version": 1,
                "pack_status": "loaded",
                "pack_roots": [str(r) for r in roots],
                "query": args.query,
                "domain": args.domain,
                "total_indexed_cards": len(cards),
                "results": staged,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
