#!/usr/bin/env python3
"""Merge the current phase manifest into the existing run manifest.

Every phase keeps its own target/item states under ``phases`` and a merged
top-level ``items`` view is maintained so later ``compare`` phases do not lose
earlier collection data.  Any read/parse failure is reported and aborts the
merge so the caller can keep the previous manifest.
"""
import json
import sys


def _load(path, label):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"merge_manifest: 无法读取{label} {path}: {exc}")
    if not isinstance(data, dict):
        raise SystemExit(f"merge_manifest: {label} {path} 不是 JSON 对象")
    return data


def main(old_path, new_path, phase):
    new = _load(new_path, "新 manifest")
    try:
        old = _load(old_path, "旧 manifest")
    except SystemExit as exc:
        # 旧 manifest 损坏时不静默清史：保留旧文件，交给调用方回滚。
        print(str(exc), file=sys.stderr)
        return 3

    phases = old.get("phases") if isinstance(old.get("phases"), dict) else {}
    # 第一个阶段写 manifest 时还没有 "phases"；按旧 manifest 自身的 phase 回填。
    old_phase = old.get("phase")
    if old_phase and old_phase not in phases:
        phases[old_phase] = {
            "target": old.get("target"),
            "requested_items": old.get("requested_items"),
            "items": old.get("items"),
        }
    phases[phase] = {
        "target": new.get("target"),
        "requested_items": new.get("requested_items"),
        "items": new.get("items"),
    }
    items = old.get("items") if isinstance(old.get("items"), dict) else {}
    if isinstance(new.get("items"), dict):
        items.update(new["items"])
    new["items"] = items
    new["phases"] = phases
    try:
        with open(new_path, "w", encoding="utf-8") as fh:
            json.dump(new, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    except (OSError, UnicodeEncodeError) as exc:
        print(f"merge_manifest: 写入失败 {new_path}: {exc}", file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print("usage: merge_manifest.py <old> <new> <phase>", file=sys.stderr)
        sys.exit(2)
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3]))
