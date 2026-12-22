#!/usr/bin/env python3
"""Manual relay handoff packager & inbox verifier for kpbot-adaptive-optimizer.

Handles air-gapped / isolated-zone execution (especially S5_ISOLATED_RELAY and
optional S1/S4 recollection):
  - `pack_handoff`: materializes `handoff/<checkpoint_id>/` with manifest.json,
    README.md, executable run_relay.sh, expected_outputs.json, and copied patches.
  - `ingest_inbox`: validates returned files in `inbox/<checkpoint_id>/` against
    expected_outputs.json (existence, non-empty size, SHA-256) and writes a
    verified entry into `evidence_ledger.json`.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _default_expected_outputs(kind: str) -> list[dict[str, Any]]:
    if kind == "collect":
        return [
            {
                "filename": "profile_summary.txt",
                "required": True,
                "min_bytes": 16,
                "description": "采集的 perf report / 火焰图摘要或 Top-Down 指标输出",
            },
            {
                "filename": "env_snapshot.txt",
                "required": False,
                "min_bytes": 8,
                "description": "目标机 CPU/NUMA/内核与进程参数快照",
            },
        ]
    if kind == "build":
        return [
            {
                "filename": "build.log",
                "required": True,
                "min_bytes": 8,
                "description": "隔离编译机完整构建日志（确认编译退出码为 0）",
            },
            {
                "filename": "disasm_hotspots.txt",
                "required": False,
                "min_bytes": 16,
                "description": "目标热点符号 objdump -d 反汇编摘要（供本地 Tier-2 静态核验）",
            },
        ]
    if kind == "verify":
        return [
            {
                "filename": "benchmark_ab.txt",
                "required": True,
                "min_bytes": 16,
                "description": "基线 A 与候选 B 交替压测结果与正确性校验日志",
            },
        ]
    return [
        {
            "filename": "relay_output.txt",
            "required": True,
            "min_bytes": 8,
            "description": "隔离区执行输出日志",
        }
    ]


def _render_relay_script(checkpoint: dict[str, Any], expected: list[dict[str, Any]]) -> str:
    kind = checkpoint.get("relay_kind", "custom")
    cid = checkpoint["id"]
    zone = checkpoint.get("zone", "isolated-zone")
    skills = ", ".join(checkpoint.get("covered_skills", [])) or checkpoint.get("skill_id", "custom")

    if kind == "collect":
        body = """
echo "[1/2] Collecting environment snapshot..."
{
  uname -a
  lscpu 2>/dev/null || true
  numactl --hardware 2>/dev/null || true
} > "${OUT_DIR}/env_snapshot.txt"

echo "[2/2] Collecting performance profile (override PERF_CMD to customize)..."
if [ -n "${PERF_CMD:-}" ]; then
  eval "${PERF_CMD}" > "${OUT_DIR}/profile_summary.txt" 2>&1
elif command -v perf >/dev/null 2>&1 && [ -n "${TARGET_PID:-}" ]; then
  perf stat -d -p "${TARGET_PID}" -- sleep "${DURATION:-15}" > "${OUT_DIR}/profile_summary.txt" 2>&1 || true
else
  echo "Set TARGET_PID=<pid> or PERF_CMD='<your perf/topdown command>' and rerun." > "${OUT_DIR}/profile_summary.txt"
fi
"""
    elif kind == "build":
        body = """
echo "[1/2] Applying patches (if any in ./patches) and building..."
if [ -d "${SCRIPT_DIR}/patches" ] && ls "${SCRIPT_DIR}/patches"/*.patch >/dev/null 2>&1; then
  for p in "${SCRIPT_DIR}/patches"/*.patch; do
    echo "Applying patch: ${p}"
    git apply "${p}" || patch -p1 < "${p}"
  done
fi

BUILD_CMD="${BUILD_CMD:-make -j$(nproc 2>/dev/null || echo 4)}"
echo "Running: ${BUILD_CMD}"
eval "${BUILD_CMD}" > "${OUT_DIR}/build.log" 2>&1

if [ -n "${TARGET_BINARY:-}" ] && command -v objdump >/dev/null 2>&1; then
  echo "[2/2] Exporting disassembly fingerprint..."
  objdump -d "${TARGET_BINARY}" | head -n 4000 > "${OUT_DIR}/disasm_hotspots.txt" 2>&1 || true
fi
"""
    elif kind == "verify":
        body = """
echo "[1/1] Running alternating A/B verification (set BENCH_CMD / TEST_CMD)..."
{
  echo "=== Correctness Check ==="
  if [ -n "${TEST_CMD:-}" ]; then
    eval "${TEST_CMD}"
  else
    echo "SKIP: TEST_CMD not set"
  fi
  echo "=== Alternating A/B Benchmark ==="
  if [ -n "${BENCH_CMD:-}" ]; then
    eval "${BENCH_CMD}"
  else
    echo "Set BENCH_CMD='<your benchmark command>' and rerun."
  fi
} > "${OUT_DIR}/benchmark_ab.txt" 2>&1
"""
    else:
        body = """
echo "Running custom relay command (set RELAY_CMD)..."
if [ -n "${RELAY_CMD:-}" ]; then
  eval "${RELAY_CMD}" > "${OUT_DIR}/relay_output.txt" 2>&1
else
  echo "Set RELAY_CMD='<command>' and rerun." > "${OUT_DIR}/relay_output.txt"
fi
"""

    expected_names = " ".join(item["filename"] for item in expected)
    return f"""#!/usr/bin/env bash
# KPBot Adaptive Optimizer - Manual Relay Handoff Script
# Checkpoint : {cid}
# Target Zone: {zone}
# Kind       : {kind}
# Skills     : {skills}
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
OUT_DIR="${{OUT_DIR:-${{SCRIPT_DIR}}/out}}"
mkdir -p "${{OUT_DIR}}"
{body}
echo "=== Done. Copy contents of ${{OUT_DIR}} ({expected_names}) back to inbox/{cid}/ ==="
"""


def _render_readme(
    run_dir: Path,
    checkpoint: dict[str, Any],
    expected: list[dict[str, Any]],
    copied_patches: list[str],
) -> str:
    cid = checkpoint["id"]
    zone = checkpoint.get("zone", "isolated-zone")
    kind = checkpoint.get("relay_kind", "custom")
    goal = checkpoint.get("title") or checkpoint.get("description") or cid
    skills = ", ".join(checkpoint.get("covered_skills", [])) or checkpoint.get("skill_id", "-")

    lines = [
        f"# 人工摆渡执行卡：`{cid}`",
        "",
        f"- **目标隔离区（Zone）**：`{zone}`",
        f"- **摆渡类型**：`{kind}`",
        f"- **本段目标**：{goal}",
        f"- **对应 KPBot Skills**：`{skills}`",
        "",
        "## 执行步骤",
        "",
        f"1. 将本目录 `handoff/{cid}/` 拷贝至 `{zone}`。",
        "2. 按现场环境设置环境变量并执行 `./run_relay.sh`（或按需手动执行等效命令）。",
    ]
    if copied_patches:
        lines.append(f"3. 本包附带补丁文件：{', '.join(copied_patches)}（位于 `patches/` 目录）。")
    lines.extend(
        [
            f"4. 将产出文件带回并放入 `{run_dir}/inbox/{cid}/`。",
            "5. 在本地运行以下恢复命令完成验真并推进下一段：",
            "",
            "```bash",
            f"python3 adaptive_ctl.py relay-ingest --run-dir \"{run_dir}\" --checkpoint-id \"{cid}\"",
            "```",
            "",
            "## 预期回传文件清单（`expected_outputs.json`）",
            "",
            "| 文件名 | 必需 | 最小字节 | 说明 |",
            "|---|---|---|---|",
        ]
    )
    for item in expected:
        req = "是" if item.get("required", True) else "否"
        lines.append(f"| `{item['filename']}` | {req} | {item.get('min_bytes', 1)} | {item.get('description', '')} |")
    lines.append("")
    return "\n".join(lines)


def pack_handoff(
    run_dir: Path,
    checkpoint: dict[str, Any],
    patch_files: list[str] | None = None,
) -> dict[str, Any]:
    """Create handoff/<checkpoint_id>/ bundle and empty inbox/<checkpoint_id>/ directory."""
    cid = checkpoint["id"]
    handoff_dir = run_dir / "handoff" / cid
    inbox_dir = run_dir / "inbox" / cid
    patches_dir = handoff_dir / "patches"
    handoff_dir.mkdir(parents=True, exist_ok=True)
    inbox_dir.mkdir(parents=True, exist_ok=True)

    expected = checkpoint.get("expected_outputs") or _default_expected_outputs(checkpoint.get("relay_kind", "custom"))
    copied_patches: list[str] = []
    if patch_files:
        patches_dir.mkdir(parents=True, exist_ok=True)
        for p_str in patch_files:
            src = Path(p_str).expanduser().resolve()
            if src.is_file():
                dst = patches_dir / src.name
                shutil.copy2(src, dst)
                copied_patches.append(src.name)

    manifest = {
        "schema_version": "1.0",
        "checkpoint_id": cid,
        "zone": checkpoint.get("zone", "isolated-zone"),
        "relay_kind": checkpoint.get("relay_kind", "custom"),
        "title": checkpoint.get("title", cid),
        "covered_skills": checkpoint.get("covered_skills", []),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "patches": copied_patches,
        "inbox_dir": str(inbox_dir),
    }

    (handoff_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (handoff_dir / "expected_outputs.json").write_text(json.dumps(expected, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (handoff_dir / "README.md").write_text(_render_readme(run_dir, checkpoint, expected, copied_patches), encoding="utf-8")

    script_path = handoff_dir / "run_relay.sh"
    script_path.write_text(_render_relay_script(checkpoint, expected), encoding="utf-8")
    script_path.chmod(script_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    return {
        "checkpoint_id": cid,
        "handoff_dir": str(handoff_dir),
        "inbox_dir": str(inbox_dir),
        "script_path": str(script_path),
        "expected_outputs": expected,
        "patches": copied_patches,
    }


def ingest_inbox(
    run_dir: Path,
    checkpoint_id: str,
    inbox_override: Path | None = None,
) -> dict[str, Any]:
    """Verify returned artifacts in inbox/<checkpoint_id>/ against expected_outputs.json.

    Checks existence, minimum size, optional `contains` / `contains_any` / `json_fields`
    content contracts, and SHA-256 checksums. Unknown extra files are reported separately
    under `extra_files` and never mixed into `verified_files`.
    """
    handoff_dir = run_dir / "handoff" / checkpoint_id
    expected_path = handoff_dir / "expected_outputs.json"
    if not expected_path.is_file():
        raise FileNotFoundError(f"Handoff bundle not packed yet: missing {expected_path}")

    expected = json.loads(expected_path.read_text(encoding="utf-8"))
    inbox_dir = inbox_override.resolve() if inbox_override else (run_dir / "inbox" / checkpoint_id)

    verified: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    invalid_format: list[dict[str, Any]] = []
    optional_missing: list[str] = []
    extra_files: list[dict[str, Any]] = []

    for rule in expected:
        fname = rule["filename"]
        min_bytes = int(rule.get("min_bytes", 1))
        required = bool(rule.get("required", True))
        fpath = inbox_dir / fname
        if not fpath.is_file():
            if required:
                missing.append({"filename": fname, "reason": "missing"})
            else:
                optional_missing.append(fname)
            continue
        size = fpath.stat().st_size
        if size < min_bytes:
            if required:
                missing.append({"filename": fname, "reason": f"too_small ({size} < {min_bytes} bytes)"})
            else:
                optional_missing.append(f"{fname} (too small)")
            continue

        # Optional content/format validation rules
        format_errors: list[str] = []
        raw_text: str | None = None
        if rule.get("contains") or rule.get("contains_any") or rule.get("json_fields"):
            raw_text = fpath.read_text(encoding="utf-8", errors="replace")
        if rule.get("contains"):
            for needle in rule["contains"]:
                if str(needle) not in (raw_text or ""):
                    format_errors.append(f"missing expected text {needle!r}")
        if rule.get("contains_any"):
            if not any(str(needle) in (raw_text or "") for needle in rule["contains_any"]):
                format_errors.append(f"none of expected patterns {rule['contains_any']!r} found")
        if rule.get("json_fields"):
            try:
                parsed = json.loads(raw_text or "")
                if not isinstance(parsed, dict):
                    format_errors.append("JSON root must be an object")
                else:
                    missing_fields = [k for k in rule["json_fields"] if k not in parsed]
                    if missing_fields:
                        format_errors.append(f"missing JSON field(s): {', '.join(missing_fields)}")
            except json.JSONDecodeError as exc:
                format_errors.append(f"invalid JSON: {exc.msg}")

        if format_errors:
            if required:
                invalid_format.append({"filename": fname, "errors": format_errors})
            else:
                optional_missing.append(f"{fname} (format invalid: {'; '.join(format_errors)})")
            continue

        verified.append(
            {
                "filename": fname,
                "path": str(fpath),
                "size_bytes": size,
                "sha256": sha256_file(fpath),
            }
        )

    # Record unknown extra files separately (never merged into verified_files)
    known_names = {r["filename"] for r in expected}
    if inbox_dir.is_dir():
        for extra in sorted(inbox_dir.iterdir()):
            if extra.is_file() and not extra.name.startswith(".") and extra.name not in known_names:
                extra_files.append(
                    {
                        "filename": extra.name,
                        "path": str(extra),
                        "size_bytes": extra.stat().st_size,
                        "sha256": sha256_file(extra),
                    }
                )

    status = "verified" if (not missing and not invalid_format) else "incomplete"
    return {
        "checkpoint_id": checkpoint_id,
        "status": status,
        "inbox_dir": str(inbox_dir),
        "verified_files": verified,
        "extra_files": extra_files,
        "missing_required": missing,
        "invalid_format": invalid_format,
        "missing_optional": optional_missing,
        "ingested_at": datetime.now(timezone.utc).isoformat(),
    }
