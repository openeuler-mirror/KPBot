---
name: agentenv-chrome-trace
description: 将 AgentENV create/pause/resume profiling 的 chain-summary.json 导出为可导入 Perfetto UI 或 chrome://tracing 的 Chrome Trace JSON。适用于 API/函数/阶段 span、Firecracker 动作、首触页探针和多节点生命周期时间线导出；输入不完整时拒绝错位关联，不负责远端采集或任意日志解析。
---

# AgentENV Chrome Trace 导出

把已经完成采集和解析的 AgentENV `chain-summary.json` 转成 Chrome Trace Event Format。
本 Skill 只做离线转换，不启动 benchmark、不修改 AgentENV，也不把普通 benchmark
summary 或任意文本日志伪装成完整调用链。

## 输入

每个节点需要一份由 AgentENV 链路解析器生成的 `chain-summary.json`，其中包含：

- 每轮 sandbox ID 及 create、pause、resume 操作；
- API root、function spans 和 stage spans；
- Firecracker 匹配结果及 resume 后首触页数据；
- `validation` 中全部必需检查通过。

详细契约见共享 `references/chrome-trace.md`；源码布局下为
`../../references/chrome-trace.md`。如果只有原始 `server-console.jsonl`、Firecracker
日志和客户端 JSONL，先使用与当前 AgentENV 源码及观测补丁匹配的链路解析器生成
该文件；不要直接套用到未核实的版本。

## 导出

`SKILL_DIR` 指本 Skill 根目录。安装后导出器为 `$SKILL_DIR/scripts/export_chrome_trace.py`；
源码布局下为 `$SKILL_DIR/../../scripts/export_chrome_trace.py`。每个 `--input` 使用
`节点显示名=文件路径`，重复该参数即可合并多个节点。输出文件必须不存在，避免覆盖上一轮证据。

```bash
EXPORTER="$SKILL_DIR/scripts/export_chrome_trace.py"
# 源码布局改用：EXPORTER="$SKILL_DIR/../../scripts/export_chrome_trace.py"
python3 "$EXPORTER" \
  --input '1650 · aarch64=/data/agentenv-profile/1650/chain-summary.json' \
  --input 'Zen 5 EPYC 9755=/data/agentenv-profile/zen5/chain-summary.json' \
  --output /data/agentenv-profile/agentenv-combined-trace.json
```

单节点只保留一个 `--input`。节点显示名可以包含空格和非 ASCII 字符，等号只用于
分隔显示名和路径。命令仅依赖 Python 3 标准库。

成功时 stdout 是导出摘要 JSON，包含输出路径、事件总数及各节点的 rounds、complete
spans、request roots、lifecycle links 和 counters。退出码 2 表示输入或输出错误；
此时不要交付部分文件。

## 导入与检查

将生成的 JSON 直接加载到 Perfetto UI（`https://ui.perfetto.dev`）或
`chrome://tracing`。检查：

1. 每个节点有独立 process，每轮每个操作有独立逻辑 track。
2. create、pause、resume span 的层级和时间范围符合原始数据。
3. resume track 包含 first_exec、second_exec、read_cold。
4. create → pause → resume flow 连线连接到同一 sandbox 的对应操作。
5. 多节点时间轴是否可比已由采集口径决定；显示在同一文件不代表已经控制硬件、
   内核、代码、探针和时钟差异。

如果上游 span 窗口部分重叠，Perfetto 可能报告
`SLICE_SPILL_OVERLAPPING_COMPLETE_EVENT`：事件被移到 overflow track，未丢失数据，
但同轨道的嵌套布局有歧义。应保留提示并检查上游时间戳和轨道定义，不能为了消除告警
篡改耗时或丢弃事件。数值 flow ID 不合法导致的 `FLOW_INVALID_ID` 则属于导出错误，
当前导出器使用跨节点唯一的整数 ID。

## 失败与边界

- 四个 validation 标志任一缺失或不为 `true`，拒绝导出。
- rounds、operations、root、span、首触页必需探针字段缺失，时间戳无效或没有时区，拒绝导出。
- 不假设固定节点名、固定轮数或固定 stage 数量，也不自动删除异常样本。
- `tid` 是逻辑 sandbox 操作轨道，不是 OS 线程；span 起点按 close timestamp 减 duration
  计算，不能解释为函数入口的独立时间戳。
- 本 Skill 不计算性能收益。性能归因与 A/B 结论遵循共享
  `../../references/validation.md`，并保留原始输入和导出摘要。

## 自检

```bash
python3 "$SKILL_DIR/scripts/run_chrome_trace_contract.py"
# 源码布局改用：python3 "$SKILL_DIR/../../scripts/run_chrome_trace_contract.py"
```

该 Tier-A 用例使用合成数据检查单轮、多轮、多节点、不同轮次操作数、事件结构、负差值、
可选字节数缺失、全部首触页时间戳、无效输入和并发覆盖保护，不代替真实 AgentENV
profiling 或 Perfetto 人工视觉检查。
