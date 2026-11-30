---
name: kptools-kvc-bench-matrix
description: 执行 KVC 传输特征压测矩阵（输入长度档 × 并发档 × 发送模式 × 场景开关），逐请求记录 t0/ttft epoch 与 usage 实测 token 数，与 RoCE 计数器采集窗口联动启停。当用户需要跑 KVC 特征压测、4K/8K/16K/32K 输入档、conc1/conc4/conc16、串行 N 发 vs 并发 N 发、压测窗口对齐、生成 bench 明细 JSON 时触发——即使只说"跑一轮 KVC 压测"或"把 16K 档再压一遍"。只管压测执行与窗口标记；RoCE 计数器轮询与引擎日志收集由采集侧技能并行挂载，环境差异排查走 P/D 环境快照对比。
license: MulanPSL-2.0
compatibility: 纯 LLM 执行编排（无随包脚本、有副作用）：需要压测机对推理服务 OpenAI 兼容入口的 HTTP 流式访问、与采集侧（RoCE 计数器轮询 / 引擎日志收集）的启停协同通道、压测机与采集机时钟对齐（NTP 或实测偏差记录）。执行副作用为向服务发压测流量、写 bench 产物与窗口标记；不做数据采集、不做日志解析、不下对账结论；采集挂载与日志回传由采集侧技能完成。
metadata:
  skill_type: tool_assisted
  category: benchmark
  domain: kvc_bench_matrix
  activation_mode: active
  side_effect_free: "false"
  version: "0.1.0"
---

# kptools-kvc-bench-matrix：KVC 压测矩阵执行与窗口对齐

只做"压测执行 + 逐请求 epoch 落盘 + 窗口对齐标记"，不做采集、不做解析、不下对账结论。产出的 bench 明细 JSON 与窗口标记是下游分析（速率归属、block 对账、并发弹性、总量对账）的输入——下游要什么字段，本技能就必须收什么字段。

## 职责边界

- 只管压测执行、逐请求 epoch 落盘、窗口对齐标记
- 采集由 RoCE 计数器轮询 / 引擎日志收集等采集侧技能并行挂载；本技能负责窗口协同（通知启动 → 确认在写 → 压测 → 补跑周期 → 通知停止），不代做采集
- 环境差异排查走 P/D 容器环境快照对比，不在压测轮内做

## 矩阵维度（锚例：GLM-5.2 PD 分离 2026-11-25/26）

- 输入长度档：1K / 4K / 8K / 16K / 32K（名义 ≠ 实测：16K 档实测 13,946 token、32K 档 27,871——必须收 usage）
- 并发档：conc1 / conc4 / conc16（16 = max_num_seqs 上限，超出进排队）
- 发送模式：串行 N 发（serial 8 发）/ 并发 N 发（conc4 8 发）
- 场景开关：ssd_offload on/off 各一轮

## 输出

**交付物三件**（均可参数化复跑）：

1. **可参数化压测 runner 骨架**（Python + `requests` 流式；参数：输入长度档 / 并发档 / 发送模式（串行 N 发 / 并发 N 发）/ 组标签 / 输出路径；逐请求边跑边落盘，失败请求同样落盘不中断）
2. `bench_<标签>.json`：逐请求 + 组级汇总（下游速率归属 / block 对账 / 并发弹性的输入，字段是下游对账生命线）
3. 窗口对齐标记：每组起止 epoch 落进采集目录（见下）

**bench JSON 字段契约（worked example）**——`requests[]` 每项：

| 字段 | 类型/单位 | 语义 |
| --- | --- | --- |
| `seq` | int | 组内序号（1 起） |
| `group` | string | 组标签（与 `groups[].name` 对应，即窗口名） |
| `t0_epoch` / `ttft_epoch` | float，秒（epoch，毫秒精度） | 压测机时钟的请求发出 / 首 token 到达时刻 |
| `ok` | bool | **客户端视角**：流式读取完成且未抛错；false ≠ 服务端未完成（实测教训：流式 bug 客户端 ok=false 但服务端已全量传输） |
| `usage_tokens` | int | 引擎回包 usage 的**实测** token 数（名义 16K 档实测 13,946——block 对账用它，不用名义档） |

`groups[]` 每项：`name`（组标签）/ `start_epoch` / `end_epoch`（float 秒，压测机时钟的组起止）/ `wall_s`（组级墙钟——含排队与空闲，不可当传输能力解读）。

```json
{
  "tag": "s1b_16k_conc4",
  "groups": [
    {"name": "s1b_16k_conc4", "start_epoch": 1764493200.123,
     "end_epoch": 1764495011.456, "wall_s": 1811.3}
  ],
  "requests": [
    {"seq": 1, "group": "s1b_16k_conc4", "t0_epoch": 1764493200.456,
     "ttft_epoch": 1764493203.581, "ok": true, "usage_tokens": 13946},
    {"seq": 2, "group": "s1b_16k_conc4", "t0_epoch": 1764493201.002,
     "ttft_epoch": 1764493201.000, "ok": false, "usage_tokens": 0,
     "fail_reason": "stream reset by peer"}
  ]
}
```

（失败请求必须落盘：`ok=false` + `fail_reason`——失败样本是客户端/服务端口径分歧与对账排除项的依据，丢了就没法对账。）

**窗口对齐标记（格式定义）**：每组起止 epoch 落两处——①`bench_<标签>.json` 的 `groups[]`（自包含）；②写入采集目录的全部 chip CSV（行格式：`# WINDOW,<组标签>,<start|end>,<epoch>`，由 RoCE 计数器轮询技能的窗口标记机制落盘——配套 MR 交付中，交付前用一次性命令追加同格式行即可）——②是速率分析把请求归属到窗口的**时钟桥锚点**（组名同名桥接换算两侧时钟偏移），只写 ① 不写 ② 会让下游无法归属。

## 流程

1. 记录引擎启动参数（max_num_batched_tokens / max_num_seqs / DP / TP / block_size）——供给端归因的必要上下文
2. 通知采集侧启动 → 等 1–2 个周期确认 CSV 在写（确认不了则本组作废重跑，不带缺口压完整轮）
3. 按矩阵逐组执行：记录起止 epoch + 组级 wall
4. ok 计数与失败原因落盘——客户端失败 ≠ 服务端未完成（实测教训：流式 bug 客户端 ok=0 但服务端已全量传输，总量对账以服务端为准）
5. 采集再跑 1–2 个周期后停止，回收窗口标记

## 陷阱

- TTFT 口径分客户端/服务端（流式 bug 教训：客户端 TTFT 失真时改由服务端 BREAKDOWN 日志提供）
- 不收 usage 实测 token 数 → block 对账、每 token 大小全部失准
- 并发 16 组受 P 串行容量扭曲（queue_wait 89–115s），组级 wall 不可当传输能力解读
