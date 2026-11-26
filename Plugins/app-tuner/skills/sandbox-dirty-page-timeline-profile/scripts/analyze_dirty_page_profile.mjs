#!/usr/bin/env node
// analyze_dirty_page_profile.mjs - 脏页快照时序阶段与软脏页机制统计 + 拓扑 CSV
//
// 用法:
//   node analyze_dirty_page_profile.mjs PROFILE_DIR \
//     [--details-out FILE] [--csv-out FILE]
//
// 输入: PROFILE_DIR/evidence/*-delta.log（含 vmm-delta.log 软脏页证据）,
//       PROFILE_DIR/dirty-page-latency/*.summary.json,
//       PROFILE_DIR/run.log（SNAPSHOT_DIRTY_BEGIN/END 时间窗标记，可选）
// 输出: stdout 为 analysis.json（顶层对应第一组档位，cases 字段为各档位分段统计）,
//       同时生成 stage-latency.csv 与 dirty-page-details.jsonl
//
// vmm 快照周期对齐契约：vmm.log 行不带可解析时间戳，快照周期（一条
// "snapshot saved: N bytes" 收尾的连续行组）与基准轮次按出现顺序一一配对
//（每成功轮恰好一次打快照）；周期数多于成功轮次时，多出部分标记为
// extra_cycle（不归因到任何轮次，保留在全局统计中），并在 association
// 字段标注 count_mismatch，不静默丢弃证据。

import fs from "node:fs";
import path from "node:path";

const profileDir = process.argv[2];
if (!profileDir) {
  console.error(
    "usage: analyze_dirty_page_profile.mjs PROFILE_DIR [--details-out FILE] [--csv-out FILE]",
  );
  process.exit(2);
}

let detailsOut = null;
let csvOut = path.join(profileDir, "stage-latency.csv");
for (let index = 3; index < process.argv.length; index += 1) {
  if (process.argv[index] === "--details-out" && process.argv[index + 1]) {
    detailsOut = process.argv[++index];
  } else if (process.argv[index] === "--csv-out" && process.argv[index + 1]) {
    csvOut = process.argv[++index];
  } else {
    throw new Error(`unknown or incomplete argument: ${process.argv[index]}`);
  }
}

const evidenceDir = path.join(profileDir, "evidence");
const latencyDir = path.join(profileDir, "dirty-page-latency");
const caseSummaries = fs
  .readdirSync(latencyDir)
  .map((name) => (name.endsWith(".summary.json") ? name.slice(0, -".summary.json".length) : null))
  .filter(Boolean)
  .sort();

if (caseSummaries.length === 0) {
  throw new Error(`no case summary found under ${latencyDir}`);
}

// ── stats helpers ─────────────────────────────────────────────────────
function quantile(values, percentile) {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.ceil((percentile / 100) * sorted.length) - 1;
  return sorted[Math.max(0, index)];
}

function stats(values) {
  if (values.length === 0) return null;
  const sum = values.reduce((total, value) => total + value, 0);
  return {
    count: values.length,
    avg: sum / values.length,
    min: Math.min(...values),
    p50: quantile(values, 50),
    p95: quantile(values, 95),
    max: Math.max(...values),
  };
}

function readJsonLines(file) {
  return fs
    .readFileSync(file, "utf8")
    .split("\n")
    .filter(Boolean)
    .flatMap((line) => {
      try {
        return [JSON.parse(line)];
      } catch {
        return [];
      }
    });
}

function groupStageStats(records, stageKey) {
  const groups = new Map();
  for (const record of records) {
    const stage = record[stageKey];
    const cost = Number(record.CostTime);
    if (!stage || !Number.isFinite(cost)) continue;
    if (!groups.has(stage)) groups.set(stage, []);
    groups.get(stage).push(cost);
  }
  return Object.fromEntries(
    [...groups.entries()]
      .map(([stage, values]) => [stage, stats(values)])
      .sort((left, right) => (right[1].avg ?? 0) - (left[1].avg ?? 0)),
  );
}

function parseTimestamp(value) {
  if (typeof value !== "string") return null;
  const precise = value.match(
    /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})$/,
  );
  if (precise) {
    const seconds = Date.parse(`${precise[1]}${precise[3]}`);
    const fractionalMs = Number(`0.${precise[2] ?? "0"}`) * 1000;
    return Number.isFinite(seconds) && Number.isFinite(fractionalMs)
      ? seconds + fractionalMs
      : null;
  }
  const timestamp = Date.parse(value);
  return Number.isFinite(timestamp) ? timestamp : null;
}

function setFirst(target, key, value) {
  if (target[key] == null && value != null) target[key] = value;
}

function difference(end, start) {
  return Number.isFinite(end) && Number.isFinite(start) ? end - start : null;
}

function numericStats(records, key) {
  return stats(records.map((record) => record[key]).filter(Number.isFinite));
}

function csvValue(value) {
  if (value == null) return "";
  const text = typeof value === "number" && !Number.isInteger(value)
    ? value.toFixed(6).replace(/0+$/, "").replace(/\.$/, "")
    : String(value);
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

// ── CubeVmm 软脏页证据解析 ─────────────────────────────────────────────
// 证据行来自 hypervisor/vmm/src/soft_dirty.rs 与 memory_manager.rs（措辞见
// SKILL.md 契约表）；regex 不锚定行首，容忍时间戳/级别等行前缀。
function parseVmmCycles(vmmText) {
  const lines = vmmText.split("\n");
  const cycles = [];
  let open = null;
  let sawNotArmed = true; // 首个周期之前没有 armed 证据，默认按未武装处理
  let fallbackDisarmCount = 0;
  let fastRestoreCount = 0;
  let slowRestoreCount = 0;
  let orphanClearRefsUs = [];

  const newCycle = (path, statsLine) => {
    open = {
      path,
      armed_before: !sawNotArmed,
      total_bytes: Number(statsLine[1]),
      total_pages: Number(statsLine[2]),
      changed_bytes: Number(statsLine[3]),
      changed_pages: Number(statsLine[4]),
      savings_pct: Number(statsLine[5]),
      written_bytes: null,
      target_path: null,
      post_save_clear_refs_ms: null,
    };
  };

  for (const line of lines) {
    if (line.includes("restore non-shared map, speed up restore by share map memory file")) {
      fastRestoreCount += 1;
      continue;
    }
    if (line.includes("restore shared map, fall back to slow restore")) {
      slowRestoreCount += 1;
      continue;
    }
    if (line.includes("Soft-dirty: clear_soft_dirty() failed after writing delta")) {
      fallbackDisarmCount += 1;
      continue;
    }
    if (line.includes("Soft-dirty: tracker not yet armed, writing full anon-page snapshot")) {
      sawNotArmed = true;
      continue;
    }
    if (line.includes("Soft-dirty: tracker armed for next snapshot cycle")) {
      sawNotArmed = false;
      continue;
    }

    const pagemapStats = line.match(
      /PagemapAnon snapshot: total=(\d+) bytes \((\d+) pages\), anon=(\d+) bytes \((\d+) pages\), savings=([\d.]+)%/,
    );
    if (pagemapStats) {
      newCycle("pagemap_anon", pagemapStats);
      continue;
    }
    const deltaStats = line.match(
      /Soft-dirty snapshot \(anon[^)]*\): total=(\d+) bytes \((\d+) pages\), dirty=(\d+) bytes \((\d+) pages\), savings=([\d.]+)%/,
    );
    if (deltaStats) {
      newCycle("soft_dirty", deltaStats);
      continue;
    }

    const saved = line.match(/snapshot saved: (\d+) (?:anon|dirty) bytes written to (.+)$/);
    if (saved && open) {
      open.written_bytes = Number(saved[1]);
      open.target_path = saved[2].trim().replace(/^"|"$/g, "");
      cycles.push(open);
      open = null;
      continue;
    }

    const clear = line.match(/soft-dirty: clear_refs\(4\) took (\d+) us/);
    if (clear) {
      const ms = Number(clear[1]) / 1000;
      // clear_refs 发生在 save 之后（首个周期为 arm、稳态为 re-arm）：
      // 归属到最近一次已收尾的周期；周期尚未开始时记为孤儿样本
      if (cycles.length > 0 && cycles[cycles.length - 1].post_save_clear_refs_ms == null) {
        cycles[cycles.length - 1].post_save_clear_refs_ms = ms;
      } else {
        orphanClearRefsUs.push(ms);
      }
    }
  }

  return {
    cycles,
    fast_restore_count: fastRestoreCount,
    slow_restore_count: slowRestoreCount,
    fallback_disarm_count: fallbackDisarmCount,
    orphan_clear_refs_ms: orphanClearRefsUs,
  };
}

// ── 脏页阶段拓扑定义 ───────────────────────────────────────────────────
// 快照链（对应源码：CubeMaster snapshot.go CreateSnapshot job → Cubelet
// snapshot-service → Shim task Update(CreateSnapshot) → CubeVmm
// send_soft_dirty_memory / send_pagemap_anon_memory → persist）：
//   api.snapshot → master.snapshot-create → cubelet.snapshot-service
//     → shim.CreateSnapshot → {PauseVm, SnapshotVm{clear-refs, write-dirty}, ResumeVm}
// vmm 内部只有 clear_refs 有独立计时；写+过滤是快照 wall 减 clear_refs 的派生残差，
// 不得拆称独立连续阶段。字段含义与创建/回滚版本一致；source 为 result JSON 取值路径。
function buildStageRelationshipCsv(result) {
  const definitions = [
    {
      order: 10, depth: 0, component: "API", id: "api.snapshot", name: "Snapshot API latency",
      parent: "", containment: "root", group: "request", index: 1, previous: "",
      related: "", kind: "direct_outer", additivity: "outer_total",
      source: "benchmark.snap_ms",
      note: "客户端观测边界；一轮 = 一次 create_snapshot 的 wall（注入脏页后的快照制作）。",
    },
    {
      order: 20, depth: 1, component: "CubeMaster", id: "master.snapshot-create", name: "snapshot-create",
      parent: "api.snapshot", containment: "observed_within", group: "request", index: 2,
      previous: "api.snapshot", related: "", kind: "direct_outer", additivity: "do_not_sum",
      source: "cubemaster_stages.snapshot-create",
      note: "CreateSnapshot Job 主计时；跨进程，不与 API 边界逐样本相减。",
    },
    {
      order: 25, depth: 2, component: "CubeMaster", id: "master.job-validate", name: "job-validate",
      parent: "master.snapshot-create", containment: "inside", group: "master-phases", index: 1,
      previous: "", related: "", kind: "direct_inner", additivity: "do_not_sum",
      source: "cubemaster_stages.job-validate",
      note: "快照 Job 校验（写锁/沙箱状态/gen 分配）。",
    },
    {
      order: 30, depth: 2, component: "Cubelet", id: "cubelet.snapshot-service", name: "snapshot-service",
      parent: "master.snapshot-create", containment: "remote_child", group: "master-snapshot", index: 1,
      previous: "", related: "", kind: "direct_outer", additivity: "do_not_sum",
      source: "cubelet_stages.snapshot-service",
      note: "CubeMaster 调用 Cubelet 快照服务的窗口；跨进程计时。",
    },
    {
      order: 35, depth: 3, component: "Cubelet", id: "cubelet.derive-metadata", name: "derive-metadata",
      parent: "cubelet.snapshot-service", containment: "partial_observation", group: "cubelet-snapshot", index: 1,
      previous: "", related: "", kind: "thresholded_direct", additivity: "do_not_sum",
      source: "cubelet_stages.derive-metadata",
      note: "快照元数据/gen 派生；仅超过日志阈值的样本可见。",
    },
    {
      order: 40, depth: 3, component: "CubeShim", id: "shim.CreateSnapshot", name: "CreateSnapshot",
      parent: "cubelet.snapshot-service", containment: "cross_component_inside", group: "cubelet-snapshot", index: 2,
      previous: "cubelet.derive-metadata", related: "", kind: "direct_outer", additivity: "partial_children",
      source: "shim_stages.CreateSnapshot",
      note: "task.Update(CreateSnapshot) 的 Shim 主窗口；PauseVm/SnapshotVm/ResumeVm 顺序执行但不覆盖连接残差。",
    },
    {
      order: 41, depth: 4, component: "CubeShim", id: "shim.PauseVm", name: "PauseVm",
      parent: "shim.CreateSnapshot", containment: "inside", group: "shim-snapshot", index: 1,
      previous: "", related: "", kind: "direct_inner", additivity: "partial_sequential_child",
      source: "shim_stages.PauseVm", note: "暂停 vCPU/沙箱，进入快照停机窗口。",
    },
    {
      order: 42, depth: 4, component: "CubeShim", id: "shim.SnapshotVm", name: "SnapshotVm",
      parent: "shim.CreateSnapshot", containment: "inside", group: "shim-snapshot", index: 2,
      previous: "shim.PauseVm", related: "hypervisor.clear-refs", kind: "direct_outer", additivity: "partial_children",
      source: "shim_stages.SnapshotVm",
      note: "VmSnapshot 主窗口；内含 CubeVmm 软脏页机制（clear-refs 固定停顿 + write-dirty 可变项）。",
    },
    {
      order: 42.1, depth: 5, component: "Hypervisor", id: "hypervisor.clear-refs", name: "clear_refs PTE walk",
      parent: "shim.SnapshotVm", containment: "inside", group: "vmm-dirty", index: 1,
      previous: "", related: "", kind: "direct_inner", additivity: "partial_sequential_child",
      source: "vmm_stages.clear_refs_ms",
      note: "soft-dirty: clear_refs(4) 写 /proc/self/clear_refs 的全量 PTE 遍历停顿；与脏页量无关的固定开销（大 guest 主项）。",
    },
    {
      order: 42.2, depth: 5, component: "Hypervisor", id: "hypervisor.write-dirty", name: "filter + write dirty bytes",
      parent: "shim.SnapshotVm", containment: "inside", group: "vmm-dirty", index: 2,
      previous: "hypervisor.clear-refs", related: "", kind: "derived_residual", additivity: "do_not_sum",
      source: "vmm_stages.write_and_filter_residual_ms",
      note: "快照 wall − clear_refs 的派生残差：pagemap 过滤 + 脏页落盘 + 调度开销；vmm.log 无独立计时，不得当作独立连续阶段相加。",
    },
    {
      order: 43, depth: 4, component: "CubeShim", id: "shim.ResumeVm", name: "ResumeVm",
      parent: "shim.CreateSnapshot", containment: "inside", group: "shim-snapshot", index: 3,
      previous: "shim.SnapshotVm", related: "", kind: "direct_inner", additivity: "partial_sequential_child",
      source: "shim_stages.ResumeVm", note: "恢复 vCPU，结束快照停机窗口。",
    },
    {
      order: 44, depth: 4, component: "CubeShim", id: "shim.snapshot-request-total", name: "snapshot request total",
      parent: "shim.CreateSnapshot", containment: "equivalent_window", group: "", index: "",
      previous: "", related: "shim.CreateSnapshot", kind: "direct_boundary", additivity: "do_not_sum",
      source: "snapshot_detail.direct_timings_ms.snapshot_request_total",
      note: "snapshot req 起止边界，与 CreateSnapshot 近似同窗；不可相加。",
    },
    {
      order: 45, depth: 4, component: "CubeShim", id: "shim.snapshot-downtime", name: "snapshot downtime",
      parent: "shim.CreateSnapshot", containment: "overlapping_window", group: "", index: "",
      previous: "", related: "shim.PauseVm|shim.SnapshotVm|shim.ResumeVm",
      kind: "direct_boundary", additivity: "do_not_sum",
      source: "snapshot_detail.direct_timings_ms.snapshot_downtime",
      note: "pause vm start → resume vm finish；guest 停机窗口，与 Pause/Snapshot/Resume 重叠。",
    },
    {
      order: 50, depth: 3, component: "Cubelet", id: "cubelet.persist-snapshot", name: "persist-snapshot",
      parent: "cubelet.snapshot-service", containment: "inside", group: "cubelet-snapshot", index: 3,
      previous: "shim.CreateSnapshot", related: "", kind: "direct_inner", additivity: "do_not_sum",
      source: "cubelet_stages.persist-snapshot",
      note: "快照元数据持久化与引用登记；best-effort。",
    },
    {
      order: 70, depth: 2, component: "CubeMaster", id: "master.runtime-ref", name: "runtime-ref",
      parent: "master.snapshot-create", containment: "inside", group: "master-phases", index: 2,
      previous: "master.job-validate", related: "", kind: "direct_inner", additivity: "do_not_sum",
      source: "cubemaster_stages.runtime-ref",
      note: "快照运行时引用绑定；失败→FAILED。",
    },
  ];

  const get = (object, dottedPath) => dottedPath
    .split(".")
    .reduce((value, key) => value?.[key], object);
  const knownSources = new Set(definitions.map((definition) => definition.source));
  const fallback = [];
  for (const [section, component, prefix] of [
    ["cubelet_stages", "Cubelet", "cubelet"],
    ["shim_stages", "CubeShim", "shim"],
    ["cubemaster_stages", "CubeMaster", "master"],
    ["vmm_stages", "Hypervisor", "hypervisor"],
  ]) {
    for (const name of Object.keys(result[section] ?? {})) {
      const source = `${section}.${name}`;
      if (knownSources.has(source)) continue;
      fallback.push({
        order: 900 + fallback.length, depth: "", component, id: `${prefix}.${name}`,
        name, parent: "", containment: "unknown", group: "", index: "", previous: "",
        related: "", kind: "direct_unknown", additivity: "do_not_sum", source,
        note: "分析器尚未定义该阶段的顺序和包含关系，请结合源码补充拓扑。",
      });
    }
  }

  const allDefinitions = [...definitions, ...fallback];
  const includedDefinitions = allDefinitions.filter((definition) => get(result, definition.source));
  const definitionsById = new Map(allDefinitions.map((definition) => [definition.id, definition]));
  const effectiveSequence = new Map();
  for (const group of new Set(includedDefinitions.map((definition) => definition.group).filter(Boolean))) {
    const members = includedDefinitions
      .filter((definition) => definition.group === group)
      .sort((left, right) => Number(left.index) - Number(right.index));
    members.forEach((definition, index) => {
      effectiveSequence.set(definition.id, {
        index: index + 1,
        previous: index > 0 ? members[index - 1].id : "",
      });
    });
  }
  const hierarchyPath = (definition, visited = new Set()) => {
    if (!definition.parent || visited.has(definition.id)) return definition.id;
    const parent = definitionsById.get(definition.parent);
    if (!parent) return `${definition.parent} > ${definition.id}`;
    const nextVisited = new Set(visited).add(definition.id);
    return `${hierarchyPath(parent, nextVisited)} > ${definition.id}`;
  };
  const headers = [
    "flow_order", "depth", "component", "stage_id", "stage_name", "parent_stage_id",
    "hierarchy_path", "containment_relation", "sequence_group", "sequence_index", "previous_stage_id",
    "related_stage_ids", "timing_kind", "additivity", "source_field", "count", "avg_ms",
    "min_ms", "p50_ms", "p95_ms", "max_ms", "notes",
  ];
  const rows = includedDefinitions.flatMap((definition) => {
    const stageStats = get(result, definition.source);
    const sequence = effectiveSequence.get(definition.id);
    return [[
      definition.order, definition.depth, definition.component, definition.id, definition.name,
      definition.parent, hierarchyPath(definition), definition.containment, definition.group,
      sequence?.index ?? definition.index, sequence?.previous ?? definition.previous,
      definition.related, definition.kind, definition.additivity,
      definition.source, stageStats.count, stageStats.avg, stageStats.min, stageStats.p50,
      stageStats.p95, stageStats.max, definition.note,
    ]];
  });
  return `${[headers, ...rows].map((row) => row.map(csvValue).join(",")).join("\n")}\n`;
}

// ── 快照详细子阶段（嵌入式时间戳解析）──────────────────────────────────
// 同一沙箱可能被多次快照（多轮基准/重试）：明细按"每次快照尝试"分段——同一实例
// 再次出现 "snapshot req start" 即开启新的 attempt。
function buildSnapshotDetail(shimRequestRecords, ids, eventSource) {
  const requestsByInstance = new Map();
  for (const record of shimRequestRecords) {
    if (!ids.has(record.InstanceId) || typeof record.LogContent !== "string") continue;
    if (!requestsByInstance.has(record.InstanceId)) requestsByInstance.set(record.InstanceId, []);
    requestsByInstance.get(record.InstanceId).push(record);
  }

  const details = [];
  for (const [instanceId, records] of requestsByInstance) {
    let attempt = null;
    let attemptIndex = 0;
    const openAttempt = () => {
      attemptIndex += 1;
      attempt = { instance_id: instanceId, snapshot_attempt: attemptIndex, path: "unknown" };
      details.push(attempt);
    };
    for (const record of records) {
      const content = record.LogContent.trim();
      const hostTimestamp = parseTimestamp(record.Timestamp);
      if (content === "snapshot req start" || !attempt) openAttempt();

      if (content === "snapshot req start") setFirst(attempt, "snapshot_req_start_host_ms", hostTimestamp);
      else if (content === "pause vm start") setFirst(attempt, "pause_vm_start_host_ms", hostTimestamp);
      else if (content === "pause vm finish") setFirst(attempt, "pause_vm_finish_host_ms", hostTimestamp);
      else if (content === "snapshot vm start") setFirst(attempt, "snapshot_vm_start_host_ms", hostTimestamp);
      else if (content === "snapshot vm finish") setFirst(attempt, "snapshot_vm_finish_host_ms", hostTimestamp);
      else if (content === "resume vm start") setFirst(attempt, "resume_vm_start_host_ms", hostTimestamp);
      else if (content === "resume vm finish") setFirst(attempt, "resume_vm_finish_host_ms", hostTimestamp);
      else if (content === "snapshot req finish") setFirst(attempt, "snapshot_req_finish_host_ms", hostTimestamp);
    }
  }

  for (const detail of details) {
    detail.path ??= "unknown";
    detail.snapshot_request_total_ms = difference(
      detail.snapshot_req_finish_host_ms,
      detail.snapshot_req_start_host_ms,
    );
    detail.pause_vm_ms = difference(detail.pause_vm_finish_host_ms, detail.pause_vm_start_host_ms);
    detail.snapshot_vm_ms = difference(
      detail.snapshot_vm_finish_host_ms,
      detail.snapshot_vm_start_host_ms,
    );
    detail.resume_vm_ms = difference(detail.resume_vm_finish_host_ms, detail.resume_vm_start_host_ms);
    detail.snapshot_downtime_ms = difference(
      detail.resume_vm_finish_host_ms,
      detail.pause_vm_start_host_ms,
    );
  }

  const markerKeys = [
    "snapshot_request_total_ms", "pause_vm_ms", "snapshot_vm_ms",
    "resume_vm_ms", "snapshot_downtime_ms",
  ];
  const coverage = Object.fromEntries(
    markerKeys.map((key) => [key, details.filter((detail) => detail[key] != null).length]),
  );
  const pathCounts = {};
  for (const detail of details) pathCounts[detail.path] = (pathCounts[detail.path] ?? 0) + 1;

  return {
    summary: {
      schema_version: 1,
      event_source: eventSource,
      raw_event_count: shimRequestRecords.length,
      instance_count: new Set(details.map((detail) => detail.instance_id)).size,
      snapshot_attempt_count: details.length,
      path_counts: pathCounts,
      marker_coverage: coverage,
      direct_timings_ms: {
        snapshot_request_total: numericStats(details, "snapshot_request_total_ms"),
        pause_vm: numericStats(details, "pause_vm_ms"),
        snapshot_vm: numericStats(details, "snapshot_vm_ms"),
        resume_vm: numericStats(details, "resume_vm_ms"),
        snapshot_downtime: numericStats(details, "snapshot_downtime_ms"),
      },
      interpretation: {
        snapshot_vm_ms: "Same-process timestamp difference; directly comparable with Shim SnapshotVm.",
        snapshot_downtime: "pause_vm_start → resume_vm_finish; guest fully unavailable, overlaps Pause/Snapshot/Resume.",
        snapshot_request_total: "Equivalent window of CreateSnapshot; do not add to sub-stages.",
        snapshot_attempt: "Details are segmented per snapshot attempt (a new 'snapshot req start' opens a new attempt).",
      },
    },
    details,
  };
}

// ── 主流程 ─────────────────────────────────────────────────────────────
// run.log 中 SNAPSHOT_DIRTY_BEGIN/END 标记给出每档位的采集时间窗，组件日志按窗口
// 关联到对应档位（多档位互不混入；run.log 缺失时回退为不过滤）。
// 档位执行顺序以 run.log BEGIN 出现顺序为准（vmm 周期对齐依赖它）。
const caseWindows = new Map();
const caseOrder = [];
const runLogFile = path.join(profileDir, "run.log");
if (fs.existsSync(runLogFile)) {
  for (const line of fs.readFileSync(runLogFile, "utf8").split("\n")) {
    let match = line.match(/^(\S+)\s+SNAPSHOT_DIRTY_BEGIN name=(\S+)/);
    if (match) {
      const begin = parseTimestamp(match[1]);
      if (begin != null && !caseWindows.has(match[2])) caseOrder.push(match[2]);
      if (begin != null) caseWindows.set(match[2], { begin, end: null });
      continue;
    }
    match = line.match(/^(\S+)\s+SNAPSHOT_DIRTY_END name=(\S+)/);
    if (match) {
      const window = caseWindows.get(match[2]);
      const end = parseTimestamp(match[1]);
      if (window && end != null) window.end = end;
    }
  }
}
const orderedCases = caseOrder.length > 0 ? caseOrder : caseSummaries;

// vmm 周期与基准轮次的全局顺序对齐
const vmmText = fs.existsSync(path.join(evidenceDir, "vmm-delta.log"))
  ? fs.readFileSync(path.join(evidenceDir, "vmm-delta.log"), "utf8")
  : "";
const vmmParsed = parseVmmCycles(vmmText);
const roundsByCase = new Map(); // case → 逐轮 {snap_ms, dirty_mb}
for (const name of orderedCases) {
  const summaryFile = path.join(latencyDir, `${name}.summary.json`);
  if (!fs.existsSync(summaryFile)) continue;
  const summary = JSON.parse(fs.readFileSync(summaryFile, "utf8"));
  const rawFile = path.join(latencyDir, `${name}.json`);
  const raw = fs.existsSync(rawFile) ? JSON.parse(fs.readFileSync(rawFile, "utf8")) : {};
  roundsByCase.set(name, {
    summary,
    rounds: (raw.raw ?? []).filter((round) => Number.isFinite(round.snap_ms)),
  });
}
// 成功轮的全局序列（跨档位按执行顺序），vmm 周期按此对齐
const globalRounds = [];
for (const [name, entry] of roundsByCase) {
  for (const round of entry.rounds) {
    globalRounds.push({ case: name, seq: round.seq, snap_ms: round.snap_ms });
  }
}
const attributedCount = Math.min(vmmParsed.cycles.length, globalRounds.length);
for (let index = 0; index < attributedCount; index += 1) {
  vmmParsed.cycles[index].round_case = globalRounds[index].case;
  vmmParsed.cycles[index].round_seq = globalRounds[index].seq;
}
const vmmAssociation = vmmParsed.cycles.length === globalRounds.length
  ? "aligned"
  : "count_mismatch";

function analyzeCase(currentCaseName) {
  const analysisWindow = caseWindows.get(currentCaseName) ?? null;
  const inWindow = analysisWindow && analysisWindow.begin != null
    ? (record) => {
        const timestamp = parseTimestamp(record.Timestamp);
        return timestamp != null && timestamp >= analysisWindow.begin &&
          (analysisWindow.end == null || timestamp <= analysisWindow.end);
      }
    : () => true;

  const entry = roundsByCase.get(currentCaseName);
  const summary = entry.summary;
  const rawRounds = entry.rounds;
  const benchmark = {
    case: summary.case,
    dirty_mb: summary.dirty_mb,
    rounds: summary.rounds,
    bench_exit: summary.bench_exit,
    successful: summary.successful,
    errors: summary.errors,
    success_rate: summary.success_rate,
    total_time_s: summary.total_time_s,
    throughput_snap_s: summary.throughput_snap_s,
    snap_ms: summary.snap_ms,
    create_ms: summary.create_ms,
    dirty_mb_measured: summary.dirty_mb_measured,
  };
  const benchmarkRounds = rawRounds;

  const cubeletRecords = readJsonLines(path.join(evidenceDir, "cubelet_stat-delta.log"))
    .filter(inWindow);
  const snapshotRoots = cubeletRecords.filter(
    (record) => record.Action === "Snapshot" && record.Callee === "snapshot-service",
  );
  const instanceIds = new Set(snapshotRoots.map((record) => record.InstanceId));
  const cubeletSnapshot = cubeletRecords.filter(
    (record) => record.Action === "Snapshot" && instanceIds.has(record.InstanceId),
  );

  const shimRecords = readJsonLines(path.join(evidenceDir, "shim_stat-delta.log"))
    .filter(inWindow);
  const shimSnapshot = shimRecords.filter(
    (record) => record.Action === "Snapshot" && instanceIds.has(record.InstanceId),
  );
  const focusedSnapshotFile = path.join(evidenceDir, "snapshot-events.jsonl");
  const shimRequestFile = fs.existsSync(focusedSnapshotFile)
    ? focusedSnapshotFile
    : path.join(evidenceDir, "shim_req-delta.log");
  const shimRequestRecords = fs.existsSync(shimRequestFile)
    ? readJsonLines(shimRequestFile).filter(inWindow)
    : [];
  const snapshotDetail = buildSnapshotDetail(
    shimRequestRecords,
    instanceIds,
    path.relative(profileDir, shimRequestFile),
  );

  const masterRecords = readJsonLines(path.join(evidenceDir, "master-delta.log"))
    .filter(inWindow);
  const masterExtensions = [];
  for (const record of masterRecords) {
    if (typeof record.LogContent !== "string") continue;
    if (!record.LogContent.startsWith("CreateSnapshot_rsp:")) continue;
    try {
      const response = JSON.parse(record.LogContent.slice("CreateSnapshot_rsp:".length));
      if (instanceIds.has(response.sandbox_id)) masterExtensions.push(response.ext_info ?? {});
    } catch {
      // Ignore incomplete or unrelated request log records.
    }
  }

  const masterStages = {};
  for (const stage of ["snapshot-create", "job-validate", "runtime-ref"]) {
    masterStages[stage] = stats(
      masterExtensions
        .map((extension) => Number(extension[stage]))
        .filter(Number.isFinite),
    );
  }

  // 本档位归因的 vmm 周期 → vmm_stages + 脏页派生指标
  const attributedCycles = vmmParsed.cycles.filter(
    (cycle) => cycle.round_case === currentCaseName,
  );
  const clearRefsValues = attributedCycles
    .map((cycle) => cycle.post_save_clear_refs_ms)
    .filter(Number.isFinite);
  const snapByRound = new Map(rawRounds.map((round) => [round.seq, round.snap_ms]));
  const residualValues = attributedCycles
    .filter((cycle) => Number.isFinite(cycle.post_save_clear_refs_ms) &&
      Number.isFinite(snapByRound.get(cycle.round_seq)))
    .map((cycle) => snapByRound.get(cycle.round_seq) - cycle.post_save_clear_refs_ms);
  const vmmStages = {
    clear_refs_ms: stats(clearRefsValues),
    write_and_filter_residual_ms: stats(residualValues),
  };

  const writtenBytesValues = attributedCycles
    .map((cycle) => cycle.written_bytes)
    .filter(Number.isFinite);
  const mib = (bytes) => bytes / (1024 * 1024);
  const measuredMibStats = stats(writtenBytesValues.map(mib));
  const snapAvg = benchmark.snap_ms?.avg;
  const clearAvg = vmmStages.clear_refs_ms?.avg;
  const dirtyMetrics = {
    dirty_mb_requested: benchmark.dirty_mb,
    dirty_mb_measured_avg: measuredMibStats?.avg ?? benchmark.dirty_mb_measured?.avg ?? null,
    dirty_amplification: null,
    write_mib_per_ms: null,
    clear_refs_share: null,
    write_and_filter_residual_ms_avg: vmmStages.write_and_filter_residual_ms?.avg ?? null,
  };
  if (Number.isFinite(dirtyMetrics.dirty_mb_measured_avg) &&
      Number.isFinite(benchmark.dirty_mb) && benchmark.dirty_mb > 0) {
    dirtyMetrics.dirty_amplification =
      dirtyMetrics.dirty_mb_measured_avg / benchmark.dirty_mb;
  }
  if (Number.isFinite(dirtyMetrics.dirty_mb_measured_avg) && Number.isFinite(snapAvg) &&
      snapAvg > 0) {
    dirtyMetrics.write_mib_per_ms = dirtyMetrics.dirty_mb_measured_avg / snapAvg;
  }
  if (Number.isFinite(clearAvg) && Number.isFinite(snapAvg) && snapAvg > 0) {
    dirtyMetrics.clear_refs_share = clearAvg / snapAvg;
  }

  return {
    section: {
      case: currentCaseName,
      benchmark,
      benchmark_rounds: benchmarkRounds,
      case_window: analysisWindow
        ? { begin: analysisWindow.begin, end: analysisWindow.end }
        : null,
      correlated_instances: instanceIds.size,
      cubelet_stages: groupStageStats(cubeletSnapshot, "Callee"),
      shim_stages: groupStageStats(shimSnapshot, "CalleeAction"),
      snapshot_detail: snapshotDetail.summary,
      cubemaster_stages: masterStages,
      vmm_stages: vmmStages,
      dirty_metrics: dirtyMetrics,
      attributed_vmm_cycles: attributedCycles.length,
    },
    details: snapshotDetail.details,
  };
}

const cases = {};
const detailsByCase = {};
for (const name of orderedCases) {
  if (!roundsByCase.has(name)) continue;
  const analysis = analyzeCase(name);
  cases[name] = analysis.section;
  detailsByCase[name] = analysis.details;
}
// 顶层字段对第一组档位（沿用 stage-latency.csv / Excel 报表的口径）；
// cases 字段携带每档位的分段统计
const primaryCase = orderedCases.find((name) => cases[name]) ?? caseSummaries[0];
const primary = cases[primaryCase];

// 全局 vmm 汇总（跨档位；周期明细含轮次归因字段）
const firstCycles = vmmParsed.cycles.filter((cycle) => cycle.path === "pagemap_anon");
const deltaCycles = vmmParsed.cycles.filter((cycle) => cycle.path === "soft_dirty");
const vmmSnapshot = {
  event_source: vmmText ? "evidence/vmm-delta.log" : null,
  association: vmmAssociation,
  cycle_count: vmmParsed.cycles.length,
  attributed_cycle_count: Math.min(vmmParsed.cycles.length, globalRounds.length),
  extra_cycle_count: Math.max(0, vmmParsed.cycles.length - globalRounds.length),
  unattributed_round_count: Math.max(0, globalRounds.length - vmmParsed.cycles.length),
  first_snapshot_cycles: firstCycles.length,
  delta_cycles: deltaCycles.length,
  clear_refs_ms: stats(
    vmmParsed.cycles.map((cycle) => cycle.post_save_clear_refs_ms).filter(Number.isFinite),
  ),
  first_snapshot_written_bytes: stats(
    firstCycles.map((cycle) => cycle.written_bytes).filter(Number.isFinite),
  ),
  delta_written_bytes: stats(
    deltaCycles.map((cycle) => cycle.written_bytes).filter(Number.isFinite),
  ),
  first_snapshot_savings_pct: stats(
    firstCycles.map((cycle) => cycle.savings_pct).filter(Number.isFinite),
  ),
  delta_savings_pct: stats(
    deltaCycles.map((cycle) => cycle.savings_pct).filter(Number.isFinite),
  ),
  fast_restore_count: vmmParsed.fast_restore_count,
  slow_restore_count: vmmParsed.slow_restore_count,
  fallback_disarm_count: vmmParsed.fallback_disarm_count,
  orphan_clear_refs_ms: vmmParsed.orphan_clear_refs_ms,
  cycles: vmmParsed.cycles,
};

const hostSamplesFile = path.join(evidenceDir, "host-samples.csv");
const hostLines = fs.existsSync(hostSamplesFile)
  ? fs.readFileSync(hostSamplesFile, "utf8").trim().split("\n")
  : [];
const hostHeaders = hostLines.length > 0 ? hostLines[0].split(",") : [];
const hostRows = hostLines.slice(1).map((line) =>
  Object.fromEntries(
    line.split(",").map((value, index) => [hostHeaders[index], Number(value)]),
  ),
);

const cpuFields = ["user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal"];
const hostIntervals = [];
for (let index = 1; index < hostRows.length; index += 1) {
  const previous = hostRows[index - 1];
  const current = hostRows[index];
  const delta = Object.fromEntries(
    cpuFields.map((field) => [field, current[field] - previous[field]]),
  );
  const total = cpuFields.reduce((sum, field) => sum + delta[field], 0);
  const busy = total - delta.idle - delta.iowait - delta.steal;
  const elapsed = current.uptime_s - previous.uptime_s;
  hostIntervals.push({
    end_s: current.uptime_s - hostRows[0].uptime_s,
    elapsed_s: elapsed,
    busy_pct: (busy / total) * 100,
    system_pct: (delta.system / total) * 100,
    iowait_pct: (delta.iowait / total) * 100,
    idle_pct: (delta.idle / total) * 100,
    ctxt_per_s: (current.ctxt - previous.ctxt) / elapsed,
    processes_per_s: (current.processes - previous.processes) / elapsed,
    intr_per_s: (current.intr - previous.intr) / elapsed,
    softirq_per_s: (current.softirq_total - previous.softirq_total) / elapsed,
    runnable: current.runnable,
    procs_running: current.procs_running,
    procs_blocked: current.procs_blocked,
    threads: current.threads,
    shim_count: current.shim_count,
    dirty_kib: current.dirty_kib,
    writeback_kib: current.writeback_kib,
  });
}

const bpfFile = path.join(evidenceDir, "bpftrace-profile.txt");
const bpfText = fs.existsSync(bpfFile) ? fs.readFileSync(bpfFile, "utf8") : "";
// clear_refs 停顿的内核态证据：vm 内核栈中出现 clear_refs_write / walk_page_range
const clearRefsKernelSamples = [...bpfText.matchAll(/@(vm_kernel\[[\s\S]*?(?:clear_refs_write|walk_page_range)[\s\S]*?\]): (\d+)/g)]
  .map((match) => Number(match[2]))
  .reduce((sum, value) => sum + value, 0);

const maxHostValue = (field) =>
  hostRows.length > 0 ? Math.max(...hostRows.map((row) => row[field])) : null;
const maxIntervalValue = (field) =>
  hostIntervals.length > 0 ? Math.max(...hostIntervals.map((row) => row[field])) : null;

const result = {
  case: primary.case,
  benchmark: primary.benchmark,
  benchmark_rounds: primary.benchmark_rounds,
  case_window: primary.case_window,
  correlated_instances: primary.correlated_instances,
  cubelet_stages: primary.cubelet_stages,
  shim_stages: primary.shim_stages,
  snapshot_detail: primary.snapshot_detail,
  cubemaster_stages: primary.cubemaster_stages,
  vmm_stages: primary.vmm_stages,
  dirty_metrics: primary.dirty_metrics,
  vmm_snapshot: vmmSnapshot,
  host_summary:
    hostRows.length > 0
      ? {
          sample_count: hostRows.length,
          max_runnable: maxHostValue("runnable"),
          max_procs_running: maxHostValue("procs_running"),
          max_procs_blocked: maxHostValue("procs_blocked"),
          max_threads: maxHostValue("threads"),
          max_shims: maxHostValue("shim_count"),
          max_iowait_pct: maxIntervalValue("iowait_pct"),
          max_system_pct: maxIntervalValue("system_pct"),
          max_ctxt_per_s: maxIntervalValue("ctxt_per_s"),
          max_processes_per_s: maxIntervalValue("processes_per_s"),
          max_dirty_kib: maxHostValue("dirty_kib"),
          max_writeback_kib: maxHostValue("writeback_kib"),
        }
      : null,
  host_intervals: hostIntervals,
  bpftrace: { clear_refs_kernel_samples: clearRefsKernelSamples },
  cases,
  generated_files: {
    stage_latency_csv: path.relative(profileDir, csvOut),
    dirty_page_details_jsonl: detailsOut
      ? path.relative(profileDir, detailsOut)
      : null,
  },
};

if (detailsOut) {
  fs.mkdirSync(path.dirname(detailsOut), { recursive: true });
  fs.writeFileSync(
    detailsOut,
    `${detailsByCase[primaryCase].map((detail) => JSON.stringify(detail)).join("\n")}\n`,
  );
}

fs.mkdirSync(path.dirname(csvOut), { recursive: true });
fs.writeFileSync(csvOut, buildStageRelationshipCsv(result));

process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
