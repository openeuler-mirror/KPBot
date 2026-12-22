#!/usr/bin/env python3
"""Deliverable report compiler (`DELIVERY_REPORT.md`) for kpbot-adaptive-optimizer.

Aggregates `context_manifest.json`, `dynamic_workflow.json`, `session_state.json`,
`evidence_ledger.json`, and optional `offline_analysis.json` into a structured,
confidence-tagged delivery report covering S0-S5 (including S4 dual-track split
and S5 manual-relay SHA-256 audit trail).
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from asset_probe import ASSET_KEYS


def build_delivery_report(
    manifest: dict[str, Any],
    workflow: dict[str, Any],
    state: dict[str, Any],
    ledger: dict[str, Any],
    offline_analysis: dict[str, Any] | None = None,
) -> str:
    entries = ledger.get("entries", [])
    conf_counts = Counter(e.get("confidence", "L3_INFERRED") for e in entries)
    archetype = manifest.get("scenario_archetype", "UNKNOWN")
    tier = manifest.get("deliverable_tier", "UNKNOWN")

    lines = [
        f"# 鲲鹏自适应性能优化交付报告（`{manifest['run_id']}`）",
        "",
        f"> 生成时间：{datetime.now(timezone.utc).isoformat()}  ",
        f"> 场景原型：`{archetype}` ｜ 交付等级：**`{tier}`** ｜ 交互模式：`{state.get('interaction_mode')}` ｜ 会话终态：`{state.get('state')}`",
        "",
        "## 1. 任务目标与六维资产画像",
        "",
        f"- **优化目标**：{manifest.get('problem_statement') or '（未指定）'}",
        f"- **识别领域线索**：`{', '.join(manifest.get('domain_hints') or []) or '通用'}`",
        f"- **证据置信度分布**：`L1_MEASURED={conf_counts.get('L1_MEASURED', 0)}`, "
        f"`L2_STATIC_PROVEN={conf_counts.get('L2_STATIC_PROVEN', 0)}`, "
        f"`L3_INFERRED={conf_counts.get('L3_INFERRED', 0)}`",
        "",
        "| 资产维度 | 三态可达性 | 区域 / 权限修饰 |",
        "|---|---|---|",
    ]
    for k in ASSET_KEYS:
        a = manifest["assets"].get(k, {})
        qual = a.get("zone") or a.get("access") or "-"
        lines.append(f"| `{k}` | `{a.get('state', 'absent')}` | `{qual}` |")

    if offline_analysis:
        td = offline_analysis.get("topdown_diagnosis") or {}
        ps = offline_analysis.get("perf_stat_metrics") or {}
        lines.extend([
            "",
            "## 2. 离线观测自动解析摘要（S1）",
            "",
            f"- **Top-Down 主瓶颈**：`{td.get('primary_bottleneck', 'UNKNOWN')}`（占比 `{td.get('dominant_pct', '-')}%`）",
            f"- **符号与计数器触发领域线索**：`{', '.join(offline_analysis.get('detected_domain_triggers') or []) or '无'}`",
        ])
        if ps:
            ps_str = ", ".join(f"`{k}={v}`" for k, v in ps.items())
            lines.append(f"- **硬件计数器（`perf stat -d`）**：{ps_str}")
        if offline_analysis.get("top_hotspots"):
            lines.extend(["", "| 热点符号 | 占比 (%) | 口径 | 来源文件 |", "|---|---|---|---|"])
            for h in offline_analysis["top_hotspots"][:10]:
                lines.append(f"| `{h['symbol']}` | {h['pct']:.2f}% | `{h.get('metric', 'self')}` | `{h['source']}` |")

    # Main findings section — split into Track A / Track B for S4 DualTrack
    lines.extend(["", "## 3. 实证结论与优化交付清单（含置信度标签）", ""])
    if archetype == "S4_SOURCE_RUNTIME_NO_BUILD":
        track_a = [e for e in entries if e.get("track") == "A_runtime_tune"]
        track_b = [e for e in entries if e.get("track") == "B_source_patch"]
        shared = [e for e in entries if e.get("track") not in ("A_runtime_tune", "B_source_patch")]

        lines.append("### 3.1 联合白盒诊断结论")
        lines.append("")
        for e in shared:
            lines.append(f"- **[{e['confidence']}]** `{e['node_id']}` (`{e['skill_id']}`): {e['summary']}")
        lines.extend(["", "### 3.2 A 轨：非编译态当场调优闭环（立即可生效）", ""])
        if track_a:
            for e in track_a:
                lines.append(f"- **[{e['confidence']}]** `{e['node_id']}` (`{e['skill_id']}`): {e['summary']}")
        else:
            lines.append("- （本轮未记录 A 轨执行条目）")
        lines.extend(["", "### 3.3 B 轨：待外部编译源码补丁包（需外部构建验证）", ""])
        if track_b:
            for e in track_b:
                lines.append(f"- **[{e['confidence']}]** `{e['node_id']}` (`{e['skill_id']}`): {e['summary']}")
        else:
            lines.append("- （本轮未记录 B 轨执行条目）")
    else:
        if entries:
            lines.extend([
                "| 证据 ID | 节点 | Skill | 置信度 | 核心结论 |",
                "|---|---|---|---|---|",
            ])
            for e in entries:
                summary_clean = str(e.get("summary", "")).replace("|", "\\|").replace("\n", " ")
                lines.append(
                    f"| `{e['entry_id']}` | `{e['node_id']}` | `{e['skill_id']}` | **`{e['confidence']}`** | {summary_clean} |"
                )
        else:
            lines.append("- （尚未记录任何节点执行证据）")

    # S5 Relay Handoff Audit Trail
    relay_nodes = [n for n in workflow.get("nodes", []) if n.get("node_type") == "relay_checkpoint"]
    if relay_nodes:
        lines.extend(["", "## 4. 人工摆渡接力审计台账（S5）", ""])
        lines.extend([
            "| 检查点 ID | 隔离区 (Zone) | 摆渡类型 | 状态 | 已验真回传文件（SHA-256 前 12 位） |",
            "|---|---|---|---|---|",
        ])
        for rn in relay_nodes:
            matched_ev = [e for e in entries if e.get("node_id") == rn["id"]]
            art_strs: list[str] = []
            adj_tag = ""
            for ev in matched_ev:
                if ev.get("pending_adjudication"):
                    adj_tag = " (已校验完整性/待裁决)"
                for a in ev.get("artifacts", []):
                    fname = a.get("filename") or Path(a.get("path", "")).name
                    sha = (a.get("sha256") or "")[:12]
                    art_strs.append(f"`{fname}` ({sha})" if sha else f"`{fname}`")
            lines.append(
                f"| `{rn['id']}` | `{rn.get('zone', '-')}` | `{rn.get('relay_kind', '-')}` | `{rn.get('status')}`{adj_tag} | {', '.join(art_strs) or '-'} |"
            )

    # Hypotheses & Open Questions
    all_hyps = [h for e in entries for h in (e.get("hypotheses") or [])]
    all_qs = [q for e in entries for q in (e.get("open_questions") or [])]
    if all_hyps or all_qs:
        lines.extend(["", "## 5. 关键假设与待补证问题", ""])
        if all_hyps:
            lines.append("**当前假设列表：**")
            for h in dict.fromkeys(all_hyps):
                lines.append(f"- {h}")
        if all_qs:
            lines.append("")
            lines.append("**待补证问题（Open Questions）：**")
            for q in dict.fromkeys(all_qs):
                lines.append(f"- {q}")

    # Degradations & Missing-asset upgrade guidance
    lines.extend(["", "## 6. 降级说明与资产补齐升级指引", ""])
    if workflow.get("degradations"):
        for d in workflow["degradations"]:
            lines.append(f"- **降级 `{d['slot']}`**：原 `{d['original']}` → `{d['fallback']}`（{d['reason']}）")
    else:
        lines.append("- 本次工作流无验证或执行槽位降级。")

    if workflow.get("missing_asset_advisories"):
        lines.append("")
        lines.append("**补齐以下资产可进一步提升交付等级：**")
        for adv in workflow["missing_asset_advisories"]:
            lines.append(f"- 补齐 **`{adv['missing_asset']}`** → 解锁：{adv['unlocks']}（最小动作：{adv['minimal_action']}）")

    if offline_analysis and offline_analysis.get("minimal_recollect_cmds"):
        lines.extend(["", "**推荐最小补采命令单：**", "", "```bash"])
        lines.extend(offline_analysis["minimal_recollect_cmds"])
        lines.append("```")

    lines.append("")
    return "\n".join(lines)
