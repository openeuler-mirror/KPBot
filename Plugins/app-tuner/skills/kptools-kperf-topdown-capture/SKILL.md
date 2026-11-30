---
name: kptools-kperf-topdown-capture
description: >
  用 libkperf COUNTING 模式在 vLLM-Ascend 的 model_runner 里埋探针，以
  "两次 read 夹区间"采集每个 engine step 的 Kunpeng 920G TopDown L1 原始 PMU
  计数（CPU_CYCLES/INST_RETIRED/IF_FETCH_BUBBLE/INST_SPEC），落盘 JSONL，
  IPC/TopDown 全部离线计算。当用户需要对 vLLM-Ascend 推理引擎做宿主机 CPU
  微架构分析、采集 decode step 的 TopDown L1 / IPC、评估 host 侧 CPU 瓶颈、
  使用 kperf / libkperf / PMU counting 插桩 vLLM worker、或排查探针"存在税"
  导致 TPOT 抬升时使用。
compatibility: aarch64 (Kunpeng 920G) + libkperf (https://atomgit.com/openeuler/libkperf, kperf Python API) + vLLM-Ascend 源码树 (editable install)
metadata:
  skill_type: tool_assisted
  category: profiling
  domain: cpu_topdown
  version: "1.0.0"
---

# kptools-kperf-topdown-capture — vLLM-Ascend host 侧 CPU TopDown 采集

在 vLLM-Ascend worker 的 `model_runner` 里埋两个探针调用点，用 libkperf Python
API 的 COUNTING 模式，以"两次 `read()` 夹区间"的方式采集每个 engine step 的
4 个原始 PMU 计数（Kunpeng 920G TopDown L1 事件集），落盘 JSONL；IPC 与
TopDown 全部离线计算。采集端零派生计算。

libkperf 使用 openEuler 项目：<https://atomgit.com/openeuler/libkperf>。

## 工作流程

1. **确认环境**：Kunpeng 920G（或已校准事件集的同类核）+ `import kperf` 可用
   + vLLM-Ascend 可编辑安装。**vLLM / vLLM-Ascend 的实际加载路径、python、
   模型目录、服务 host/port、并发数需用户提供，勿写死**（见
   `references/environment-recipes.md`）。
2. **部署探针**：把 `scripts/kperf_topdown.py` 与 `scripts/kperf_topdown_decode16.py`
   推送到 vllm 实际加载的源码树（用
   `python -c "import vllm_ascend.worker.model_runner_v1 as m; print(m.__file__)"`
   探测到的目录，**不是** site-packages），按 §插桩 在 `model_runner_v1.py` 加
   5 处调用。
3. **双端校验**：部署源与远端文件 md5 两两比对（不一致即 FATAL）+ 远端 `py_compile`；重启 vLLM 后确认启动日志出现
   `[kperf-topdown] enabled: pid=... mode=... out=...`。
4. **采集**：按用户用例跑推理，JSONL 落在 `VLLM_ASCEND_TOPDOWN_DIR`（用户指定，
   默认 `~/.cache/vllm_topdown`）的 `topdown_pid<PID>.jsonl`。
5. **离线解析**：`scripts/parse_vllm_topdown.py`（IPC/TopDown L1/分组/CSV），
   `scripts/gap_analyze.py`（多 JSONL 横向对比、num_tokens 直方图、idx 连续性）。
6. **解读**：对照 `references/overhead-findings.md`，采集期 TPOT 不能当性能结论，
   性能对比必须用 `VLLM_ASCEND_TOPDOWN=0` 无探针跑。

## 三条架构铁律（务必遵守）

1. 计数器 `start()` 时一次性 `open+enable`，之后**永久常开**；`enable/disable`
   每对约 15ms/step，绝不用于每窗门控。
2. 窗口隔离**只靠两次 `read()` 夹区间**（`read()` = 距上次 read 的增量）。
3. JSONL 只存原始 counts，**采集端不算派生指标**（IPC/TopDown 离线算）。

## 采集命令

```bash
# 启动 vLLM 时注入环境变量（需传进 EngineCore 子进程）
export VLLM_ASCEND_TOPDOWN=1
export VLLM_ASCEND_TOPDOWN_MODE=decode16
export VLLM_ASCEND_TOPDOWN_DIR=<输出目录>       # 用户指定；默认 ~/.cache/vllm_topdown
export VLLM_ASCEND_TOPDOWN_DECODE_TOK=<max_num_seqs>  # 用户用例的稳态满批并发
export VLLM_ASCEND_TOPDOWN_SAMPLE_EVERY=16    # 每 N 个 decode 窗采 1 窗
# 可选但**要在同一目录区分多次采集时必设**：缺省复用 .session，两次采集会被当作同一批次
export VLLM_ASCEND_TOPDOWN_SESSION=<会话ID>

# ... 按用户用例跑 bench ...

# 离线解析（stdout 报告；--csv 导出逐窗明细）
python3 scripts/parse_vllm_topdown.py                 # 最新文件
python3 scripts/parse_vllm_topdown.py --all           # 聚合多 rank；仅当每次采集设了不同 SESSION 才会识别出多 session 并只取最新
python3 scripts/parse_vllm_topdown.py --csv out.csv   # 导出 CSV
python3 scripts/gap_analyze.py                        # 多文件横向对比
```

## 插桩（model_runner_v1.py 共 5 处）

| # | 位置 | 代码 |
|---|------|------|
| 1 | `load_model()` 末尾（模型 wrap 后） | `try: from ...kperf_topdown import KperfTopDownProbe; self._kperf_topdown = KperfTopDownProbe.from_env()\n except Exception: self._kperf_topdown = None`（import 也需保护） |
| 2 | `execute_model()` "Run forward pass" 后、forward context 前 | `self._kperf_topdown.begin(num_input_tokens)` |
| 3 | PP 中间 rank 返 hidden_states 前 | `self._kperf_topdown.end("forward_pp", num_input_tokens)` |
| 4 | pooling 模型返 pool_output 前 | `self._kperf_topdown.end("pool", num_input_tokens)` |
| 5 | `sample_tokens()` 的 `_bookkeeping_sync(...)` 之后 | `self._kperf_topdown.end("forward+logits+sync")` |

全部用 `getattr(self, "_kperf_topdown", None) is not None` 防御；`from_env`
失败时打印 disabled 并返回 None，**绝不搞挂 serving 进程**。dummy run
（cudagraph capture/warmup）不走 `execute_model` 的 forward 路径，天然排除。
完整锚点与语义见 `references/architecture.md`。

## 环境变量

| 变量 | 默认 | 说明 |
|------|------|------|
| `VLLM_ASCEND_TOPDOWN` | 1 | `0` 完全禁用（无探针对照跑用） |
| `VLLM_ASCEND_TOPDOWN_MODE` | all | `all` \| `decode16`；采集用 `decode16` |
| `VLLM_ASCEND_TOPDOWN_DIR` | ~/.cache/vllm_topdown | 输出目录（**由用户指定**） |
| `VLLM_ASCEND_TOPDOWN_EVENTS` | 920G 四事件 | 逗号分隔覆盖事件集 |
| `VLLM_ASCEND_TOPDOWN_SKIP` | all=2 / decode16=0 | 丢弃启动 warmup 窗数 |
| `VLLM_ASCEND_TOPDOWN_DECODE_TOK` | 16 | decode16 门控 token 数（**设为用户用例的 max_num_seqs**） |
| `VLLM_ASCEND_TOPDOWN_SAMPLE_EVERY` | 16 | 每 N 个 decode 窗采 1 窗（=1 即全窗） |

> 上表"默认"仅为代码缺省值。`DIR` 与 `DECODE_TOK` **必须按用户环境与用例显式
> 设置**，不可沿用默认值。

## 数据格式（JSONL，每行一窗）

```json
{"idx":0,"session":"<会话ID>","phase":"forward+logits+sync","num_tokens":<D>,"elapsed_ms":<ms>,
 "counts":{"r0011":<CPU_CYCLES>,"r0008":<INST_RETIRED>,"r1f21":<IF_FETCH_BUBBLE>,"r001b":<INST_SPEC>}}
```

`session` 缺省时从输出目录的 `.session` 复用，用于让同一批次的多个 rank 对齐；
**它不会自动区分同一目录下的多次采集**：复用目录重采时若未显式设置
`VLLM_ASCEND_TOPDOWN_SESSION`，两次采集会被当作同一 session，`--all` 会把旧负载混入。
建议每次采集用独立输出目录，或为每次采集显式设置不同的 `VLLM_ASCEND_TOPDOWN_SESSION`
（复用命中时探针会打印 WARN 提示）。

`<D>` = 用户用例的稳态满批 token 数；`<ms>` = 该窗实测耗时；counts 为原始
PMU 计数。

TopDown L1 公式（`denom = 8 * cycles`）：`Frontend_Bound = IF_FETCH_BUBBLE/denom`、
`Retiring = INST_RETIRED/denom`、`Bad_Speculation = (INST_SPEC-INST_RETIRED)/denom`、
`BackEnd_Bound = 100 - 其余三项`。**四个事件缺一不可**：缺项的窗口不算 TopDown，
解析器只用完整窗口聚合，并保留原始 counts。

## 离线回归测试

`scripts/test/run_tests.sh` 不依赖 kperf / PMU / 硬件，构造 JSONL 样本断言：
`pct` nearest-rank 分位、TopDown L1 公式与缺事件/零分母分支、跨 session 只保留最新、
prefill/decode 分组、CSV 行数与字段。修改解析逻辑后先跑：

```bash
bash scripts/test/run_tests.sh    # 期望输出 ALL TESTS PASSED
```

## 约束

- **prefill/decode 区分是启发式**：唯一信号是 **padded** `num_tokens`。它的上界分别是
  用户 `max_num_seqs`（decode）与 `max-num-batched-tokens`（prefill），但 padding 后
  实际值可能小于上界，等值门控只在恰好顶满时命中。上线前先用 `gap_analyze.py` 的
  `num_tokens` 直方图确认实际峰值，再同步改 `DECODE_TOK`/`--decode-tok` 等门控，
  否则可能零命中（JSONL 空）或把爬坡窗口误判。
- **采集期存在税**（§overhead-findings）：只要 per-thread perf 事件挂在进程
  全部线程上，每步多约 20ms（安静环境 ~8-9ms），与 read 次数无关。采集期 TPOT
  不能当性能结论；性能对比必须用 `VLLM_ASCEND_TOPDOWN=0`。counts 数据本身有效。
- **vLLM / vLLM-Ascend 的 editable 源码路径、python、模型目录、host/port、并发数
  一律由用户提供**（或用 `__file__` 探测），本文档不写死任何机器/路径。
- 只推 editable install 实际加载的源码树，不要推 site-packages（改了不生效陷阱）。
- 共享机纪律：不随意启动/杀他人 vLLM；推生产前确认；部署后 md5 + py_compile
  双校验。

## 参考

- [architecture.md](references/architecture.md) — 设计铁律、测量窗口、kperf API 实测语义、插桩锚点、版本演进
- [environment-recipes.md](references/environment-recipes.md) — 前提、部署验证、环境参数（用户提供）、bench 配方
- [overhead-findings.md](references/overhead-findings.md) — "存在税"开销研究与已否定假设（避免走弯路）
- [troubleshooting.md](references/troubleshooting.md) — 无 JSONL / 0 行 / 记录数异常 / cycles=0 等速查
