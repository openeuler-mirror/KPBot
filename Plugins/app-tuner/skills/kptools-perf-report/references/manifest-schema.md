# kptools-perf-collect manifest 契约（本 skill 消费）

本 skill 不 import `kptools-perf-collect` 的代码，唯一耦合是它输出的
`manifest.json` 结构。字段如下（缺失时按降级路径处理）：

```json
{
  "schema_version": 1,
  "tool": "kptools-perf-collect",
  "run_dir": "<绝对路径>",
  "phase": "before | during | compare",
  "target": {
    "pid": 12345,
    "name": "vllm",
    "cmdline": "python3 ...",
    "start_time": "2026-11-27T11:00:00+0800",
    "duration_s": 30
  },
  "environment": {"kernel": "...", "arch": "aarch64", "perf": true},
  "requested_items": ["topdown", "perf_hotspot", "..."],
  "items": {
    "hotspot": {"status": "ok|failed|skipped", "cmd": "...", "files": ["perf_hotspot/x.txt"], "note": "..."}
  },
  "degradations": ["..."]
}
```

约束：

- `items` 是对象；`files` 是相对 `<run-dir>` 的路径，绝对路径和包含 `..` 的路径会被拒绝。
- item 主名：`hotspot`、`threads`、`npu_smi`、`nmon`；同时接受旧 CLI 名
  `perf_hotspot`、`ps_threads`、`npu_util`、`cpu_util`。
- 旧版 `manifest.duration_s` 顶层字段仍兼容；优先使用 `target.duration_s`。
- 同一 run dir 复用多阶段时，`phases` 保存各阶段 target/items，顶层 `items` 为合并视图。
