#!/usr/bin/env bash
# analyze-mock-logs 用例驱动：用合成 delta 日志跑 analyze_dirty_page_profile.mjs 并断言产物
# 用法: bash run.sh
set -euo pipefail

case_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
analyze_script="$case_dir/../../scripts/analyze_dirty_page_profile.mjs"
results_dir="$case_dir/results"
mkdir -p "$results_dir"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp -r "$case_dir/fixtures/." "$work/"

node "$analyze_script" "$work" \
  --csv-out "$work/stage-latency.csv" \
  --details-out "$work/dirty-page-details.jsonl" \
  > "$work/analysis.json"

CASE_DIR="$case_dir" WORK="$work" RESULTS_DIR="$results_dir" python3 - <<'EOF'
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

# ── vmm 软脏页周期统计（8）──
vmm = analysis.get("vmm_snapshot", {})
check("vmm cycle_count == 6", vmm.get("cycle_count") == 6, vmm.get("cycle_count"))
check("vmm attributed_cycle_count == 5", vmm.get("attributed_cycle_count") == 5,
      vmm.get("attributed_cycle_count"))
check("vmm extra_cycle_count == 1", vmm.get("extra_cycle_count") == 1,
      vmm.get("extra_cycle_count"))
check("vmm first_snapshot_cycles == 5", vmm.get("first_snapshot_cycles") == 5,
      vmm.get("first_snapshot_cycles"))
check("vmm delta_cycles == 1", vmm.get("delta_cycles") == 1, vmm.get("delta_cycles"))
check("vmm fast_restore_count == 9", vmm.get("fast_restore_count") == 9,
      vmm.get("fast_restore_count"))
check("vmm slow_restore_count == 1", vmm.get("slow_restore_count") == 1,
      vmm.get("slow_restore_count"))
check("vmm association == count_mismatch (6 cycles vs 5 rounds)",
      vmm.get("association") == "count_mismatch", vmm.get("association"))
check("vmm delta_written_bytes avg == 2097152",
      approx((vmm.get("delta_written_bytes") or {}).get("avg"), 2097152),
      vmm.get("delta_written_bytes"))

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

# ── 第二档位（d100）分段统计（3）──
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

# ── host 采样（1）──
check("host sample_count == 4",
      (analysis.get("host_summary") or {}).get("sample_count") == 4,
      analysis.get("host_summary"))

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
