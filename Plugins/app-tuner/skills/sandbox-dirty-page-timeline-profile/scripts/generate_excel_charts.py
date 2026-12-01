#!/usr/bin/env python3
"""
将脏页快照时序分析结果(JSON)写入Excel表格并生成图片。
用法: python3 generate_excel_charts.py <profile_results_dir> [output_dir]
"""
import sys
import os
import json
import subprocess
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

def run_analyze(profile_dir):
    """运行analyze脚本获取JSON结果"""
    analyze_script = str(Path(__file__).resolve().parent / "analyze_dirty_page_profile.mjs")
    result = subprocess.run(
        ["node", analyze_script, profile_dir],
        capture_output=True, text=True, timeout=30
    )
    if result.returncode != 0:
        print(f"analyze failed: {result.stderr}", file=sys.stderr)
        sys.exit(1)
    return json.loads(result.stdout)

def style_header(ws, row, cols, fill_color="4472C4"):
    """设置表头样式"""
    fill = PatternFill(start_color=fill_color, end_color=fill_color, fill_type="solid")
    font = Font(bold=True, color="FFFFFF", size=11)
    align = Alignment(horizontal="center", vertical="center")
    border = Border(
        bottom=Side(style="thin", color="000000"),
        top=Side(style="thin", color="000000"),
        left=Side(style="thin", color="000000"),
        right=Side(style="thin", color="000000")
    )
    for col in range(1, cols + 1):
        cell = ws.cell(row=row, column=col)
        cell.fill = fill
        cell.font = font
        cell.alignment = align
        cell.border = border

def auto_width(ws):
    """自动调整列宽"""
    for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            try:
                val = str(cell.value) if cell.value else ""
                if len(val) > max_len:
                    max_len = len(val)
            except:
                pass
        ws.column_dimensions[col_letter].width = min(max_len + 4, 30)

def fmt_num(value, digits=1, suffix=""):
    """数值格式化；None（上游无 host 采样/全轮失败时为 null）显示 n/a"""
    return f"{value:.{digits}f}{suffix}" if isinstance(value, (int, float)) else "n/a"

def write_benchmark_sheet(wb, data):
    """写入bench总体结果"""
    ws = wb.create_sheet("Bench总体", 0)

    bench = data.get("benchmark", {})
    snap = bench.get("snap_ms") or {}
    create = bench.get("create_ms") or {}
    dirty = bench.get("dirty_mb_measured") or {}
    dm = data.get("dirty_metrics") or {}

    headers = ["指标", "值"]
    for col, h in enumerate(headers, 1):
        ws.cell(row=1, column=col, value=h)
    style_header(ws, 1, 2)

    rows = [
        ("case", data.get("case", "")),
        ("dirty_mb (requested)", bench.get("dirty_mb", "")),
        ("rounds", bench.get("rounds", "")),
        ("successful", bench.get("successful", "")),
        ("errors", bench.get("errors", "")),
        ("success_rate", fmt_num((bench.get("success_rate") or 0) * 100, 1, "%")),
        ("throughput_snap_s", fmt_num(bench.get("throughput_snap_s"), 1)),
        ("total_time_s", fmt_num(bench.get("total_time_s"), 3)),
        ("", ""),
        ("snapshot wall latency", ""),
        ("min", fmt_num(snap.get("min"), 1, "ms")),
        ("avg", fmt_num(snap.get("avg"), 1, "ms")),
        ("P50", fmt_num(snap.get("p50"), 1, "ms")),
        ("P95", fmt_num(snap.get("p95"), 1, "ms")),
        ("max", fmt_num(snap.get("max"), 1, "ms")),
        ("", ""),
        ("restore wall latency", ""),
        ("min", fmt_num(create.get("min"), 1, "ms")),
        ("avg", fmt_num(create.get("avg"), 1, "ms")),
        ("P50", fmt_num(create.get("p50"), 1, "ms")),
        ("P95", fmt_num(create.get("p95"), 1, "ms")),
        ("max", fmt_num(create.get("max"), 1, "ms")),
        ("", ""),
        ("dirty page metrics", ""),
        ("dirty_mb measured (vmm.log)", fmt_num(dirty.get("avg"), 1)),
        ("dirty amplification", fmt_num(dm.get("dirty_amplification"), 3)),
        ("effective write (MiB/ms)", fmt_num(dm.get("write_mib_per_ms"), 4)),
        ("clear_refs stall share", fmt_num(dm.get("clear_refs_share"), 4)),
        ("write+filter residual avg (ms)", fmt_num(dm.get("write_and_filter_residual_ms_avg"), 1)),
    ]

    for row_idx, (label, value) in enumerate(rows, 2):
        ws.cell(row=row_idx, column=1, value=label)
        ws.cell(row=row_idx, column=2, value=value)

    auto_width(ws)

def write_rounds_sheet(wb, data):
    """写入分轮时延"""
    ws = wb.create_sheet("分轮时延")

    rounds = data.get("benchmark_rounds", [])
    headers = ["round", "dirty_mb", "snap_ms", "create_ms"]

    for col, h in enumerate(headers, 1):
        ws.cell(row=1, column=col, value=h)
    style_header(ws, 1, len(headers))

    for row_idx, r in enumerate(rounds, 2):
        ws.cell(row=row_idx, column=1, value=r.get("seq", ""))
        ws.cell(row=row_idx, column=2, value=round(r.get("dirty_mb", 0), 1))
        ws.cell(row=row_idx, column=3, value=round(r.get("snap_ms", 0), 1))
        ws.cell(row=row_idx, column=4, value=round(r.get("create_ms", 0), 1))

    auto_width(ws)

def write_vmm_sheet(wb, data):
    """写入VMM软脏页机制统计"""
    ws = wb.create_sheet("VMM软脏页")

    vmm = data.get("vmm_snapshot", {})
    headers = ["指标", "值"]
    for col, h in enumerate(headers, 1):
        ws.cell(row=1, column=col, value=h)
    style_header(ws, 1, 2)

    def st(label, s, digits=1):
        if not s or not s.get("count"):
            return (label, "n/a")
        return (label, f"count={s['count']} avg={s['avg']:.{digits}f} "
                       f"min={s['min']:.{digits}f} p95={s.get('p95', 'n/a')} max={s['max']:.{digits}f}")

    rows = [
        ("event_source", vmm.get("event_source", "")),
        ("association", vmm.get("association", "")),
        ("cycle_count", vmm.get("cycle_count", "")),
        ("attributed_cycle_count", vmm.get("attributed_cycle_count", "")),
        ("extra_cycle_count", vmm.get("extra_cycle_count", "")),
        ("additional_cycle_count", vmm.get("additional_cycle_count", "")),
        ("rounds_without_cycle_count", vmm.get("rounds_without_cycle_count", "")),
        ("round_anchor_reliable", vmm.get("round_anchor_reliable", "")),
        ("first_snapshot_cycles (PagemapAnon)", vmm.get("first_snapshot_cycles", "")),
        ("delta_cycles (Soft-dirty)", vmm.get("delta_cycles", "")),
        ("", ""),
        st("clear_refs_ms (post-save)", vmm.get("clear_refs_ms")),
        st("first_snapshot_written_bytes", vmm.get("first_snapshot_written_bytes")),
        st("delta_written_bytes", vmm.get("delta_written_bytes")),
        st("first_snapshot_savings_pct", vmm.get("first_snapshot_savings_pct")),
        st("delta_savings_pct", vmm.get("delta_savings_pct")),
        ("", ""),
        ("fast_restore_count", vmm.get("fast_restore_count", "")),
        ("slow_restore_count", vmm.get("slow_restore_count", "")),
        ("fallback_disarm_count", vmm.get("fallback_disarm_count", "")),
        ("orphan_clear_refs_ms", vmm.get("orphan_clear_refs_ms", [])),
        ("interleaved_clear_refs_count", len(vmm.get("interleaved_clear_refs_ms") or [])),
        ("contaminated_cycle_count", vmm.get("contaminated_cycle_count", "")),
        ("", ""),
        ("bpftrace clear_refs kernel samples", (data.get("bpftrace") or {}).get("clear_refs_kernel_samples", "")),
    ]

    for row_idx, (label, value) in enumerate(rows, 2):
        ws.cell(row=row_idx, column=1, value=label)
        ws.cell(row=row_idx, column=2, value=str(value) if value != "" else "")

    auto_width(ws)

def write_stage_sheet(wb, title, stages):
    """通用阶段sheet"""
    ws = wb.create_sheet(title)

    headers = ["阶段", "count", "avg(ms)", "min(ms)", "P50(ms)", "P95(ms)", "max(ms)"]
    for col, h in enumerate(headers, 1):
        ws.cell(row=1, column=col, value=h)
    style_header(ws, 1, len(headers))

    row_idx = 2
    for name, s in stages.items():
        if not s or s.get("count", 0) <= 0:
            continue
        ws.cell(row=row_idx, column=1, value=name)
        ws.cell(row=row_idx, column=2, value=s.get("count", ""))
        ws.cell(row=row_idx, column=3, value=round(s.get("avg", 0), 1))
        ws.cell(row=row_idx, column=4, value=round(s.get("min", 0), 1))
        ws.cell(row=row_idx, column=5, value=round(s.get("p50", 0), 1))
        ws.cell(row=row_idx, column=6, value=round(s.get("p95", 0), 1))
        ws.cell(row=row_idx, column=7, value=round(s.get("max", 0), 1))
        row_idx += 1

    auto_width(ws)

def write_detail_sheet(wb, data):
    """写入详细子阶段"""
    ws = wb.create_sheet("详细子阶段")

    detail = data.get("snapshot_detail", {})
    timings = detail.get("direct_timings_ms", {})

    headers = ["子阶段", "count", "avg(ms)", "min(ms)", "P50(ms)", "P95(ms)", "max(ms)"]
    for col, h in enumerate(headers, 1):
        ws.cell(row=1, column=col, value=h)
    style_header(ws, 1, len(headers))

    row_idx = 2
    for name, t in timings.items():
        if not t or t.get("count", 0) <= 0:
            continue
        ws.cell(row=row_idx, column=1, value=name)
        ws.cell(row=row_idx, column=2, value=t.get("count", ""))
        ws.cell(row=row_idx, column=3, value=round(t.get("avg", 0), 1))
        ws.cell(row=row_idx, column=4, value=round(t.get("min", 0), 1))
        ws.cell(row=row_idx, column=5, value=round(t.get("p50", 0), 1))
        ws.cell(row=row_idx, column=6, value=round(t.get("p95", 0), 1))
        ws.cell(row=row_idx, column=7, value=round(t.get("max", 0), 1))
        row_idx += 1

    auto_width(ws)

def write_host_sheet(wb, data):
    """写入host资源"""
    ws = wb.create_sheet("Host资源")

    summary = data.get("host_summary") or {}
    headers = ["指标", "值"]
    for col, h in enumerate(headers, 1):
        ws.cell(row=1, column=col, value=h)
    style_header(ws, 1, 2)

    rows = [
        ("sample_count", summary.get("sample_count", "")),
        ("max_runnable", summary.get("max_runnable", "")),
        ("max_procs_running", summary.get("max_procs_running", "")),
        ("max_procs_blocked", summary.get("max_procs_blocked", "")),
        ("max_threads", summary.get("max_threads", "")),
        ("max_shims", summary.get("max_shims", "")),
        ("max_iowait_pct", fmt_num(summary.get("max_iowait_pct"), 3, "%")),
        ("max_system_pct", fmt_num(summary.get("max_system_pct"), 2, "%")),
        ("max_ctxt_per_s", fmt_num(summary.get("max_ctxt_per_s"), 0)),
        ("max_processes_per_s", fmt_num(summary.get("max_processes_per_s"), 0)),
        ("max_dirty_kib", summary.get("max_dirty_kib", "")),
        ("max_writeback_kib", summary.get("max_writeback_kib", "")),
    ]

    for row_idx, (label, value) in enumerate(rows, 2):
        ws.cell(row=row_idx, column=1, value=label)
        ws.cell(row=row_idx, column=2, value=value)

    auto_width(ws)

def generate_stage_chart(data, output_dir, case_name):
    """生成各阶段avg对比柱状图"""
    fig, axes = plt.subplots(2, 2, figsize=(16, 12))
    fig.suptitle(f"Dirty-Page Snapshot Timing Stages - {case_name}", fontsize=16, fontweight="bold")

    charts = [
        ("Cubelet", data.get("cubelet_stages", {}), axes[0, 0]),
        ("Shim", data.get("shim_stages", {}), axes[0, 1]),
        ("CubeMaster", data.get("cubemaster_stages", {}), axes[1, 0]),
    ]

    for title, stages, ax in charts:
        names, avgs, p50s, p95s = [], [], [], []
        for name, s in stages.items():
            if not s or s.get("count", 0) <= 0:
                continue
            names.append(name)
            avgs.append(s.get("avg", 0))
            p50s.append(s.get("p50", 0))
            p95s.append(s.get("p95", 0))

        if not names:
            ax.set_title(f"{title} (no data)")
            continue

        x = np.arange(len(names))
        width = 0.25
        ax.bar(x - width, avgs, width, label="avg", color="#4472C4")
        ax.bar(x, p50s, width, label="P50", color="#ED7D31")
        ax.bar(x + width, p95s, width, label="P95", color="#A5A5A5")

        ax.set_title(title, fontsize=13, fontweight="bold")
        ax.set_ylabel("Latency (ms)")
        ax.set_xticks(x)
        ax.set_xticklabels(names, rotation=30, ha="right", fontsize=9)
        ax.legend()
        ax.grid(axis="y", alpha=0.3)

    # VMM 软脏页内部阶段
    ax = axes[1, 1]
    vmm_stages = data.get("vmm_stages", {})
    names, avgs, p50s, p95s = [], [], [], []
    for name, t in vmm_stages.items():
        if not t or t.get("count", 0) <= 0:
            continue
        names.append(name)
        avgs.append(t.get("avg", 0))
        p50s.append(t.get("p50", 0))
        p95s.append(t.get("p95", 0))

    if names:
        x = np.arange(len(names))
        width = 0.25
        ax.bar(x - width, avgs, width, label="avg", color="#F9A825")
        ax.bar(x, p50s, width, label="P50", color="#ED7D31")
        ax.bar(x + width, p95s, width, label="P95", color="#A5A5A5")
        ax.set_title("CubeVmm soft-dirty internals", fontsize=13, fontweight="bold")
        ax.set_ylabel("Latency (ms)")
        ax.set_xticks(x)
        ax.set_xticklabels(names, rotation=30, ha="right", fontsize=9)
        ax.legend()
        ax.grid(axis="y", alpha=0.3)
    else:
        ax.set_title("CubeVmm soft-dirty internals (no data)")

    plt.tight_layout()
    chart_path = os.path.join(output_dir, f"stages_chart_{case_name}.png")
    plt.savefig(chart_path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"Chart saved: {chart_path}")

def generate_rounds_chart(data, output_dir, case_name):
    """生成分轮时延折线图（快照与恢复双曲线）"""
    rounds = data.get("benchmark_rounds", [])
    if not rounds:
        return

    fig, ax = plt.subplots(figsize=(14, 6))

    seqs = [r.get("seq", 0) for r in rounds]
    snaps = [r.get("snap_ms", 0) for r in rounds]
    creates = [r.get("create_ms", 0) for r in rounds]
    dirty = [r.get("dirty_mb", 0) for r in rounds]

    ax.plot(seqs, snaps, "o-", label="snap_ms", color="#4472C4", linewidth=2)
    ax.plot(seqs, creates, "s-", label="create_ms (restore)", color="#ED7D31", linewidth=2)

    for x, d in zip(seqs, dirty):
        if isinstance(d, (int, float)) and d >= 0:
            ax.annotate(f"{d:.1f}MiB", (x, max(snaps + creates)), fontsize=8,
                        ha="center", va="bottom", color="#70AD47")

    ax.set_title(f"Dirty-Page Snapshot & Restore Latency by Round - {case_name}",
                 fontsize=14, fontweight="bold")
    ax.set_xlabel("Round (annotations = measured dirty MiB)")
    ax.set_ylabel("Latency (ms)")
    ax.set_xticks(seqs)
    ax.legend()
    ax.grid(alpha=0.3)

    plt.tight_layout()
    chart_path = os.path.join(output_dir, f"rounds_timeline_{case_name}.png")
    plt.savefig(chart_path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"Chart saved: {chart_path}")

def generate_scaling_chart(data, output_dir):
    """生成脏页量-时延缩放曲线（跨档位，脏页场景核心图）"""
    cases = data.get("cases", {})
    points = []
    for name in sorted(cases):
        section = cases[name]
        bench = section.get("benchmark") or {}
        snap = (bench.get("snap_ms") or {}).get("avg")
        create = (bench.get("create_ms") or {}).get("avg")
        dm = section.get("dirty_metrics") or {}
        points.append({
            "case": name,
            "requested": bench.get("dirty_mb"),
            "measured": dm.get("dirty_mb_measured_avg"),
            "snap": snap,
            "create": create,
        })
    if len(points) < 1:
        return

    fig, axes = plt.subplots(1, 2, figsize=(16, 6))
    fig.suptitle("Dirty-Page Scaling (across cases)", fontsize=15, fontweight="bold")

    xs_req = [p["requested"] for p in points]
    xs_meas = [p["measured"] if isinstance(p["measured"], (int, float)) else p["requested"]
               for p in points]
    snaps = [p["snap"] or 0 for p in points]
    creates = [p["create"] or 0 for p in points]
    labels = [p["case"] for p in points]

    ax = axes[0]
    ax.plot(xs_req, snaps, "o-", label="snapshot wall (vs requested MB)", color="#4472C4", linewidth=2)
    ax.plot(xs_meas, snaps, "s--", label="snapshot wall (vs measured MiB)", color="#70AD47", linewidth=2)
    for x, y, lbl in zip(xs_meas, snaps, labels):
        ax.annotate(lbl, (x, y), fontsize=8, textcoords="offset points", xytext=(4, 6))
    ax.set_xlabel("Dirty size (MB/MiB, log)")
    ax.set_ylabel("Snapshot wall (ms)")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_title("Snapshot latency vs dirty size")
    ax.legend()
    ax.grid(alpha=0.3, which="both")

    ax = axes[1]
    ax.plot(xs_req, creates, "o-", label="restore wall (vs requested MB)", color="#ED7D31", linewidth=2)
    ax.plot(xs_meas, creates, "s--", label="restore wall (vs measured MiB)", color="#A5A5A5", linewidth=2)
    for x, y, lbl in zip(xs_meas, creates, labels):
        ax.annotate(lbl, (x, y), fontsize=8, textcoords="offset points", xytext=(4, 6))
    ax.set_xlabel("Dirty size (MB/MiB, log)")
    ax.set_ylabel("Restore wall (ms)")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_title("Restore latency vs dirty size (restore ∝ total snapshot size)")
    ax.legend()
    ax.grid(alpha=0.3, which="both")

    plt.tight_layout()
    chart_path = os.path.join(output_dir, "dirty_page_scaling.png")
    plt.savefig(chart_path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"Chart saved: {chart_path}")

def generate_host_chart(data, output_dir, case_name):
    """生成host资源时间线图（含 Dirty/Writeback 页缓存证据）"""
    intervals = data.get("host_intervals", [])
    if not intervals:
        return

    fig, axes = plt.subplots(2, 2, figsize=(14, 10))
    fig.suptitle(f"Host Resources - {case_name}", fontsize=14, fontweight="bold")

    times = [i.get("end_s", 0) for i in intervals]

    # runnable + shims
    ax = axes[0, 0]
    runnable = [i.get("runnable") or 0 for i in intervals]
    shims = [i.get("shim_count") or 0 for i in intervals]
    ax.plot(times, runnable, "o-", label="runnable", color="#4472C4")
    ax.plot(times, shims, "s-", label="shims", color="#ED7D31")
    ax.set_title("Runnable threads & Shim count")
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Count")
    ax.legend()
    ax.grid(alpha=0.3)

    # CPU usage
    ax = axes[0, 1]
    busy = [i.get("busy_pct") or 0 for i in intervals]
    system = [i.get("system_pct") or 0 for i in intervals]
    iowait = [(i.get("iowait_pct") or 0) * 10 for i in intervals]  # scale for visibility
    ax.plot(times, busy, "o-", label="busy%", color="#4472C4")
    ax.plot(times, system, "s-", label="system%", color="#ED7D31")
    ax.plot(times, iowait, "^-", label="iowait%x10", color="#A5A5A5")
    ax.set_title("CPU Usage")
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Percentage")
    ax.legend()
    ax.grid(alpha=0.3)

    # Host dirty page cache (dirty-page scenario core evidence)
    ax = axes[1, 0]
    dirty_kib = [(i.get("dirty_kib") or 0) / 1024 for i in intervals]  # MiB
    writeback_kib = [(i.get("writeback_kib") or 0) / 1024 for i in intervals]
    ax.plot(times, dirty_kib, "o-", label="Dirty (MiB)", color="#C00000")
    ax.plot(times, writeback_kib, "s-", label="Writeback (MiB)", color="#ED7D31")
    ax.set_title("Host page-cache dirty/writeback")
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("MiB")
    ax.legend()
    ax.grid(alpha=0.3)

    # Context switches
    ax = axes[1, 1]
    ctxt = [(i.get("ctxt_per_s") or 0) / 1000 for i in intervals]  # K/s
    ax.plot(times, ctxt, "o-", label="ctxt K/s", color="#4472C4")
    ax.set_title("Context Switches")
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("K switches/s")
    ax.legend()
    ax.grid(alpha=0.3)

    plt.tight_layout()
    chart_path = os.path.join(output_dir, f"host_resources_{case_name}.png")
    plt.savefig(chart_path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"Chart saved: {chart_path}")

def main():
    if len(sys.argv) < 2:
        print("Usage: python3 generate_excel_charts.py <profile_results_dir> [output_dir]")
        sys.exit(1)

    profile_dir = sys.argv[1]
    output_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.dirname(profile_dir)

    os.makedirs(output_dir, exist_ok=True)

    print(f"Analyzing: {profile_dir}")
    data = run_analyze(profile_dir)

    case_name = data.get("case", "unknown")
    print(f"Case: {case_name}")

    # 生成Excel
    wb = Workbook()
    wb.remove(wb.active)  # 删除默认sheet

    write_benchmark_sheet(wb, data)
    write_rounds_sheet(wb, data)
    write_vmm_sheet(wb, data)
    write_stage_sheet(wb, "Cubelet阶段", data.get("cubelet_stages", {}))
    write_stage_sheet(wb, "Shim阶段", data.get("shim_stages", {}))
    write_detail_sheet(wb, data)
    write_stage_sheet(wb, "CubeMaster阶段", data.get("cubemaster_stages", {}))
    write_host_sheet(wb, data)

    excel_path = os.path.join(output_dir, f"dirty_page_timing_report_{case_name}.xlsx")
    wb.save(excel_path)
    print(f"Excel saved: {excel_path}")

    # 生成图片
    generate_stage_chart(data, output_dir, case_name)
    generate_rounds_chart(data, output_dir, case_name)
    generate_scaling_chart(data, output_dir)
    generate_host_chart(data, output_dir, case_name)

    print(f"\nDone! Output in: {output_dir}")
    print(f"  Excel: dirty_page_timing_report_{case_name}.xlsx")
    print(f"  Charts: stages_chart_{case_name}.png, rounds_timeline_{case_name}.png, "
          f"dirty_page_scaling.png, host_resources_{case_name}.png")

if __name__ == "__main__":
    main()
