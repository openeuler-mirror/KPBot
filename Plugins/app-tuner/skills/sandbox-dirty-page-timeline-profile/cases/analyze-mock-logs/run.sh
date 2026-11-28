#!/usr/bin/env bash
# analyze-mock-logs 用例驱动：用合成 delta 日志跑 analyze_dirty_page_profile.mjs 并断言产物
# 用法: bash run.sh
set -euo pipefail

case_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
analyze_script="$case_dir/../../scripts/analyze_dirty_page_profile.mjs"
results_dir="$case_dir/results"
mkdir -p "$results_dir"

work=$(mktemp -d)
work_dup=$(mktemp -d)
work_int=$(mktemp -d)
trap 'rm -rf "$work" "$work_dup" "$work_int"' EXIT
cp -r "$case_dir/fixtures/." "$work/"

node "$analyze_script" "$work" \
  --csv-out "$work/stage-latency.csv" \
  --details-out "$work/dirty-page-details.jsonl" \
  > "$work/analysis.json"

# ── 重复 BEGIN 回归 fixture（评审：同名档位 last-wins 覆盖曾把窗口起点拖到
# 第二次执行，静默清零第一执行的阶段统计）。复现方式与评审探针一致：在
# run.log 末尾追加一条同名 BEGIN 后重跑分析器——keep-first 语义下统计必须
# 保持完整，且显式输出 duplicate_case_markers 告警。──
work_dup=$(mktemp -d)
cp -r "$case_dir/fixtures/." "$work_dup/"
printf '%s\n' "2026-01-01T00:00:30+08:00 SNAPSHOT_DIRTY_BEGIN name=profile-dp-d10-n3 dirty_mb=10 rounds=3" \
  >>"$work_dup/run.log"
node "$analyze_script" "$work_dup" --csv-out "$work_dup/stage-latency.csv" \
  > "$work_dup/analysis.json"

# ── 交错序守卫回归 fixture（评审：外部周期插入 save→clear_refs 敞口时，
# 纯位置 LIFO 锚定会把 clear_refs 静默错挂/丢样）。在 d10 轮 1 的 saved 与
# clear 之间插入一个外部周期（sb-ext-888）的 save，随后两条连续 clear——
# 守卫必须撤销暂挂、标记涉事周期 contaminated、交错值计入 advisory。──
work_int=$(mktemp -d)
cp -r "$case_dir/fixtures/." "$work_int/"
python3 - "$work_int/evidence/vmm-delta.log" <<'EOF'
import sys
path = sys.argv[1]
text = open(path, encoding="utf-8").read()
anchor = 'PagemapAnon snapshot saved: 11010048 anon bytes written to "/data/snap/sb-dp-101/snapshot"\n'
insert = (
    'Soft-dirty snapshot (anon \u2229 soft-dirty): total=134217728 bytes (32768 pages), '
    'dirty=4194304 bytes (1024 pages), savings=96.9%\n'
    'Soft-dirty snapshot saved: 4194304 dirty bytes written to "/data/snap/sb-ext-888/snapshot"\n'
)
extra_clear = "soft-dirty: clear_refs(4) took 18000 us (18.000 ms)\n"
assert anchor in text
# 外部 save 插到 dp-101 的 saved 之后（其 clear 25 之前）
text = text.replace(anchor, anchor + insert, 1)
# 在原有的 clear 25 之后补一条外部 clear 18，形成"相邻 save 之间两条 clear"
marker = "soft-dirty: clear_refs(4) took 25000 us (25.000 ms)\n"
assert marker in text
text = text.replace(marker, marker + extra_clear, 1)
open(path, "w", encoding="utf-8").write(text)
EOF
node "$analyze_script" "$work_int" --csv-out "$work_int/stage-latency.csv" \
  > "$work_int/analysis.json"

CASE_DIR="$case_dir" WORK="$work" DUP_ANALYSIS="$work_dup/analysis.json" INT_ANALYSIS="$work_int/analysis.json" RESULTS_DIR="$results_dir" python3 - <<'EOF'
import csv, json, os, sys

work = os.environ["WORK"]
results_dir = os.environ["RESULTS_DIR"]

with open(os.path.join(work, "stage-latency.csv"), newline="") as f:
    rows = {r["stage_id"]: r for r in csv.DictReader(f)}
with open(os.path.join(work, "analysis.json")) as f:
    analysis = json.load(f)

checks = []
def check(name, cond, detail=""):
    checks.append({"name": name, "pass": bool(cond), "detail": detail})

def approx(a, b, eps=1e-6):
    try:
        return abs(float(a) - float(b)) < eps
    except (TypeError, ValueError):
        return False

# ── 拓扑阶段存在性（15）──
for sid in ["api.snapshot", "master.snapshot-create", "master.job-validate",
            "cubelet.snapshot-service", "cubelet.derive-metadata",
            "shim.CreateSnapshot", "shim.PauseVm", "shim.SnapshotVm",
            "hypervisor.clear-refs", "hypervisor.write-dirty",
            "shim.ResumeVm", "shim.snapshot-request-total",
            "shim.snapshot-downtime", "cubelet.persist-snapshot",
            "master.runtime-ref"]:
    check(f"csv contains stage {sid}", sid in rows)

# ── 阶段均值手算值（7）──
check("api.snapshot avg == 40", approx(rows.get("api.snapshot", {}).get("avg_ms"), 40),
      rows.get("api.snapshot", {}).get("avg_ms"))
check("cubelet.snapshot-service avg == 40", approx(rows.get("cubelet.snapshot-service", {}).get("avg_ms"), 40),
      rows.get("cubelet.snapshot-service", {}).get("avg_ms"))
check("shim.CreateSnapshot avg == 38", approx(rows.get("shim.CreateSnapshot", {}).get("avg_ms"), 38),
      rows.get("shim.CreateSnapshot", {}).get("avg_ms"))
check("shim.SnapshotVm avg == 34", approx(rows.get("shim.SnapshotVm", {}).get("avg_ms"), 34),
      rows.get("shim.SnapshotVm", {}).get("avg_ms"))
check("hypervisor.clear-refs avg == 25", approx(rows.get("hypervisor.clear-refs", {}).get("avg_ms"), 25),
      rows.get("hypervisor.clear-refs", {}).get("avg_ms"))
check("hypervisor.write-dirty avg == 15 (40-25 residual)", approx(rows.get("hypervisor.write-dirty", {}).get("avg_ms"), 15),
      rows.get("hypervisor.write-dirty", {}).get("avg_ms"))
check("master.snapshot-create avg == 42", approx(rows.get("master.snapshot-create", {}).get("avg_ms"), 42),
      rows.get("master.snapshot-create", {}).get("avg_ms"))

# ── 父子拓扑（5）──
check("shim.SnapshotVm parent == shim.CreateSnapshot",
      rows.get("shim.SnapshotVm", {}).get("parent_stage_id") == "shim.CreateSnapshot")
check("hypervisor.clear-refs parent == shim.SnapshotVm",
      rows.get("hypervisor.clear-refs", {}).get("parent_stage_id") == "shim.SnapshotVm")
check("hypervisor.write-dirty parent == shim.SnapshotVm",
      rows.get("hypervisor.write-dirty", {}).get("parent_stage_id") == "shim.SnapshotVm")
check("cubelet.snapshot-service parent == master.snapshot-create",
      rows.get("cubelet.snapshot-service", {}).get("parent_stage_id") == "master.snapshot-create")
check("shim.CreateSnapshot parent == cubelet.snapshot-service",
      rows.get("shim.CreateSnapshot", {}).get("parent_stage_id") == "cubelet.snapshot-service")

# ── 基准统计（3）──
bench = analysis.get("benchmark", {})
check("benchmark successful == 3", bench.get("successful") == 3)
check("benchmark snap_ms avg == 40", approx(bench.get("snap_ms", {}).get("avg"), 40))
check("benchmark create_ms avg == 55", approx(bench.get("create_ms", {}).get("avg"), 55))

# ── 脏页派生指标（3）──
dm = analysis.get("dirty_metrics", {})
check("dirty_amplification == 1.05 (10.5/10)", approx(dm.get("dirty_amplification"), 1.05),
      dm.get("dirty_amplification"))
check("write_mib_per_ms == 0.2625 (10.5/40)", approx(dm.get("write_mib_per_ms"), 0.2625),
      dm.get("write_mib_per_ms"))
check("clear_refs_share == 0.625 (25/40)", approx(dm.get("clear_refs_share"), 0.625),
      dm.get("clear_refs_share"))

# ── vmm 软脏页周期统计（按 target_path 实例 ID 锚定归因）──
vmm = analysis.get("vmm_snapshot", {})
check("vmm cycle_count == 7 (5 rounds + foreign + additional)", vmm.get("cycle_count") == 7,
      vmm.get("cycle_count"))
check("vmm attributed_cycle_count == 5", vmm.get("attributed_cycle_count") == 5,
      vmm.get("attributed_cycle_count"))
check("vmm extra_cycle_count == 1 (foreign sb-foreign-777)", vmm.get("extra_cycle_count") == 1,
      vmm.get("extra_cycle_count"))
check("vmm additional_cycle_count == 1 (2nd snapshot of sb-dp-202)",
      vmm.get("additional_cycle_count") == 1, vmm.get("additional_cycle_count"))
check("vmm rounds_without_cycle_count == 0", vmm.get("rounds_without_cycle_count") == 0,
      vmm.get("rounds_without_cycle_count"))
check("vmm round_anchor_reliable == true", vmm.get("round_anchor_reliable") is True,
      vmm.get("round_anchor_reliable"))
check("vmm association == by_target_path", vmm.get("association") == "by_target_path",
      vmm.get("association"))
check("vmm first_snapshot_cycles == 5", vmm.get("first_snapshot_cycles") == 5,
      vmm.get("first_snapshot_cycles"))
check("vmm delta_cycles == 2 (foreign + sb-dp-202 delta)", vmm.get("delta_cycles") == 2,
      vmm.get("delta_cycles"))
check("vmm fast_restore_count == 9", vmm.get("fast_restore_count") == 9,
      vmm.get("fast_restore_count"))
check("vmm slow_restore_count == 1", vmm.get("slow_restore_count") == 1,
      vmm.get("slow_restore_count"))
check("vmm delta_written_bytes count == 2 (both delta-path cycles kept)",
      (vmm.get("delta_written_bytes") or {}).get("count") == 2, vmm.get("delta_written_bytes"))
check("vmm delta_written_bytes min == 2097152 (sb-dp-202 delta)",
      approx((vmm.get("delta_written_bytes") or {}).get("min"), 2097152),
      vmm.get("delta_written_bytes"))
# 归因回归锁 1：插在 d10 轮 1/2 之间的外部周期（sb-foreign-777，18ms clear、
# 5MiB 写入）不得错位污染 d10 的任何归因指标
check("foreign mid-cycle excluded from d10 (amplification still 1.05)",
      approx(dm.get("dirty_amplification"), 1.05), dm.get("dirty_amplification"))
check("foreign cycle round_case is null",
      next((c for c in vmm.get("cycles", []) if "sb-foreign-777" in str(c.get("target_path"))), {})
      .get("round_case", "missing") is None,
      [c.get("round_case") for c in vmm.get("cycles", [])])
check("d10 cycle 1 attributed to sb-dp-101 round 1",
      (vmm.get("cycles") or [{}])[0].get("round_instance") == "sb-dp-101" and
      (vmm.get("cycles") or [{}])[0].get("round_seq") == 1,
      (vmm.get("cycles") or [{}])[0])

# ── 快照详细子阶段（shim_req 嵌入式时间戳，4）──
detail = analysis.get("snapshot_detail", {})
timings = detail.get("direct_timings_ms", {})
check("snapshot_request_total avg == 41",
      approx(timings.get("snapshot_request_total", {}).get("avg"), 41),
      timings.get("snapshot_request_total"))
check("snapshot_downtime avg == 39",
      approx(timings.get("snapshot_downtime", {}).get("avg"), 39),
      timings.get("snapshot_downtime"))
check("snapshot_vm avg == 36",
      approx(timings.get("snapshot_vm", {}).get("avg"), 36),
      timings.get("snapshot_vm"))
check("snapshot attempt count == 3 (primary case)",
      detail.get("snapshot_attempt_count") == 3, detail.get("snapshot_attempt_count"))

# ── 第二档位（d100）分段统计 + 归因回归锁 2 ──
case100 = analysis.get("cases", {}).get("profile-dp-d100-n2", {})
check("case d100 snap_ms avg == 400",
      approx((case100.get("benchmark", {}) or {}).get("snap_ms", {}).get("avg"), 400),
      (case100.get("benchmark", {}) or {}).get("snap_ms"))
check("case d100 clear_refs_share == 0.0775 (31/400)",
      approx((case100.get("dirty_metrics", {}) or {}).get("clear_refs_share"), 0.0775),
      case100.get("dirty_metrics"))
check("case d100 snapshot_attempt_count == 2",
      (case100.get("snapshot_detail", {}) or {}).get("snapshot_attempt_count") == 2,
      (case100.get("snapshot_detail", {}) or {}).get("snapshot_attempt_count"))
# 归因回归锁 2：sb-dp-202 的第 2 次快照（2MiB 增量）不得计入 d100 的实测脏页
check("case d100 measured avg == 105.0 (2nd snapshot of sb-dp-202 excluded)",
      approx((case100.get("dirty_metrics", {}) or {}).get("dirty_mb_measured_avg"), 105.0),
      (case100.get("dirty_metrics", {}) or {}).get("dirty_mb_measured_avg"))

# ── 时间窗 clamp（缺 END 标记不得开放式吸收下一档位记录）──
check("d10 case_window end_clamped == true (END marker missing in fixture)",
      (analysis.get("case_window") or {}).get("end_clamped") is True,
      analysis.get("case_window"))
check("d10 correlated_instances == 3 (clamped window excludes d100 records)",
      analysis.get("correlated_instances") == 3, analysis.get("correlated_instances"))
check("d100 correlated_instances == 2",
      (case100.get("correlated_instances")) == 2, case100.get("correlated_instances"))

# ── host 采样（1）──
check("host sample_count == 4",
      (analysis.get("host_summary") or {}).get("sample_count") == 4,
      analysis.get("host_summary"))

# ── 重复 BEGIN 回归锁 ──
with open(os.path.join(os.environ["DUP_ANALYSIS"])) as f:
    analysis_dup = json.load(f)
dup_markers = analysis_dup.get("duplicate_case_markers", [])
check("duplicate BEGIN reported in duplicate_case_markers",
      len(dup_markers) == 1 and dup_markers[0]["case"] == "profile-dp-d10-n3",
      dup_markers)
check("duplicate BEGIN keeps first window (correlated_instances still 3)",
      analysis_dup.get("correlated_instances") == 3,
      analysis_dup.get("correlated_instances"))
check("duplicate BEGIN keeps d10 stage stats (snapshot-service avg still 40)",
      approx((analysis_dup.get("cubelet_stages") or {}).get("snapshot-service", {}).get("avg"), 40),
      (analysis_dup.get("cubelet_stages") or {}).get("snapshot-service"))

# ── 交错序守卫回归锁 ──
with open(os.path.join(os.environ["INT_ANALYSIS"])) as f:
    analysis_int = json.load(f)
vmm_int = analysis_int.get("vmm_snapshot", {})
check("interleaved clears recorded as advisory [25, 18]",
      vmm_int.get("interleaved_clear_refs_ms") == [25, 18],
      vmm_int.get("interleaved_clear_refs_ms"))
check("contaminated_cycle_count == 2 (dp-101 + sb-ext-888)",
      vmm_int.get("contaminated_cycle_count") == 2,
      vmm_int.get("contaminated_cycle_count"))
check("global clear_refs excludes interleaved value 25 (count 6 of 7)",
      (vmm_int.get("clear_refs_ms") or {}).get("count") == 6,
      vmm_int.get("clear_refs_ms"))
check("d10 clear stats degraded to 2 samples (round-1 clear excluded)",
      (analysis_int.get("vmm_stages") or {}).get("clear_refs_ms", {}).get("count") == 2,
      analysis_int.get("vmm_stages"))
check("cycles[0] (sb-dp-101) marked contaminated",
      (vmm_int.get("cycles") or [{}])[0].get("contaminated") is True,
      (vmm_int.get("cycles") or [{}])[0].get("contaminated"))

passed = sum(1 for c in checks if c["pass"])
result = {
    "success": passed == len(checks),
    "checks_total": len(checks),
    "checks_passed": passed,
    "stages_in_csv": len(rows),
    "failed_checks": [c for c in checks if not c["pass"]],
}
with open(os.path.join(results_dir, "result.json"), "w") as f:
    json.dump(result, f, indent=2, ensure_ascii=False)

print(f"checks: {passed}/{len(checks)} passed -> {results_dir}/result.json")
if result["failed_checks"]:
    print(json.dumps(result["failed_checks"], indent=2, ensure_ascii=False))
sys.exit(0 if result["success"] else 1)
EOF
