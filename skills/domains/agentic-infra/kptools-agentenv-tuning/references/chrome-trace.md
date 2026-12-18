# chain-summary 输入与时间语义

## 输入身份

每个输入文件必须是一个 JSON object，包含非空 `rounds` 和以下 `validation` 标志：

```json
{
  "validation": {
    "all_required_stages_complete": true,
    "all_native_api_links": true,
    "firecracker_links_complete": true,
    "first_touch_complete": true
  }
}
```

这些值必须由上游采集和解析过程实际验证。不要为让导出通过而手工把失败或未知改为
`true`；缺失数据应回到采集阶段补齐。

每轮结构至少包括：

```text
rounds[]
├── sandbox_id
└── operations.<operation>
    ├── root                 API 根窗口，用于生命周期 flow
    ├── function_spans[]     函数 close 记录
    ├── stages[]             sandbox_stage close 记录
    ├── client_ms            可选客户端总耗时
    ├── firecracker          FC 动作匹配结果，按 stage 按需读取
    ├── memory[]             memory_read_compact 对应的计数记录
    └── first_touch          resume 必需，首触页探针及 ISO 时间戳
```

操作名不限于 create、pause、resume；这三个名称按生命周期顺序排列，其余名称按字母
顺序排列。只有 create → pause 和 pause → resume 之间生成 flow。resume 存在时必须提供
完整 first_exec、second_exec、read_cold 探针。`readColdBytes` 及首触页差值字段可选；
缺少 `readColdBytes` 时省略 `read_bytes` 和 `cold read MiB`，保留其他首触页事件与计数。

## Span 记录

function span 和 stage 的公共必需字段：

| 字段 | 含义 |
|---|---|
| `name` | 原始 span 名称；stage 的显示名优先使用 `key` |
| `path` | 从 API 根到当前 span 的名称路径 |
| `timestamp` | span close 的 ISO 8601 时间戳，必须带时区 |
| `duration_ms` | 有限且非负的耗时，单位 ms |

`busy_ms`、`idle_ms`、`line`、`fields` 可选。stage 还可携带 `key`、`operation`、
`stage` 和 `status`。以下 stage 会关联当前 operation 的 Firecracker 匹配结果：

| Stage key | Firecracker 字段 |
|---|---|
| `capture:fc_pause` | `pause_vm` |
| `capture:vm_state_snapshot` | `diff_snapshot` |
| `launch:load_snapshot` | `load_snapshot` |
| `launch:resume_vm` | `resume_vm` |

其他 stage 不需要列入固定表，也会作为 complete event 导出。

## Chrome Trace 映射

- `X`：function、stage 和客户端首触页完整事件，`ts/dur` 单位为微秒。
- `M`：节点 process 和每轮操作 track 的显示名称及排序。
- `C`：内存快照和首触页计数。
- `s/f`：同一 sandbox 的 create → pause → resume flow，使用跨节点唯一的数值 ID。
- `pid`：按命令行输入顺序分配；`tid`：每轮每个操作的逻辑轨道。

顶层 `displayTimeUnit` 为 `ms`。`otherData` 保存输入文件、节点统计和时间语义。

函数及 stage 的起点计算为：

```text
start = close_timestamp - duration_ms
```

函数耗时来自上游 `time.busy + time.idle`，stage 使用精确 `elapsed_ms`。因此轨道可以
展示调用关系，但不能把推导出的起点当成独立采集的函数入口时间戳。

首触页使用客户端 ISO 时间戳定位，duration 使用测得的 elapsed 值。首触页差值允许为负，
负值表示对应快慢关系与预期方向相反，不应被改成零或删除。

Chrome complete event 要求同一 track 上的窗口能够严格嵌套。上游推导窗口发生部分重叠时，
Perfetto 会将事件移到 overflow track 并记录 `SLICE_SPILL_OVERLAPPING_COMPLETE_EVENT`；
数据仍保留，但布局含义需要复核。该提示不能通过选择性删除或调整 duration 来隐藏。
flow 的 `s/f` 事件必须使用数值 ID；字符串 ID 会产生 `FLOW_INVALID_ID`。

## 安全与可复现性

导出是只读输入、写新输出的离线操作。输出文件已存在时退出码为 2，不覆盖旧文件；
临时文件通过同目录硬链接原子发布，发布时目标已被竞争创建也同样拒绝并清理临时文件。
保留原始 `chain-summary.json`、实际命令和 stdout 摘要。Perfetto 中能打开文件只证明
格式可展示，不证明上游性能归因、跨节点可比性或优化收益成立。
