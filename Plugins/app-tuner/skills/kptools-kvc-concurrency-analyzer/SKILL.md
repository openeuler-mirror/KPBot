---
name: kptools-kvc-concurrency-analyzer
description: >
  KVC 传输并发弹性分析：在多并发档 get 打点序列上验证"单条耗时 = 传输量 ÷ 有效带宽 +
  固定项"仿射两段式管道，由脚本拟合各档斜率带宽/固定项/每 key 斜率并检验跨档重合，
  计算聚合吞吐曲线、隐含在传流数（= 聚合 ÷ 单条 p50 带宽，不是 ÷ 并发数）、封顶点、
  "带宽 vs 时延"两工作区分界，以及 load_kv Σ ÷ m_store_get Σ 双口径自洽（调度开销）。
  当用户问"KVC/KV 传输是带宽敏感还是时延敏感""并发加上去单条耗时会不会劣化"
  "是流水管道还是时延主导""分界批量/分界 token 数多大""聚合吞吐封顶在多少并发"
  "再加并发还有没有收益"，或给出多并发档（conc4/conc8/…）KVC get 打点数据目录
  要求做并发弹性/扫参分析时，必须使用本技能。定量计算一律由
  scripts/analyze_concurrency.py 完成，禁止手算拟合/分位数/占比。输入为
  kptools-kvc-engine-log-collect 收集回传的 get 打点序列（多并发档，v0 目录
  布局见 references/input-format.md）；只做分析出报告，日志收集回传走
  kptools-kvc-engine-log-collect，打点部署走 kptools-tpsplit-log-trace。
license: Proprietary
compatibility: >
  本地 Windows/Linux，Python 3.8+ 纯标准库（无第三方依赖）；输入为已回传本地的
  扫参采集根目录（远端采集/打点部署不在本 skill 范围）；输入格式 v0 为推断格式，
  行级字段以打点部署（kptools-tpsplit-log-trace）与 kptools-kvc-engine-log-collect
  定稿为准对齐（见 references/input-format.md）。上游 kptools-kvc-engine-log-collect
  为同批 MR !495——若本 MR 先合入，master 上该上游暂缺，采集入口等 !495 合入
  后可见（合入顺序敏感，见 PR 描述声明）。
metadata:
  skill_type: tool_assisted
  category: diagnostics
  domain: kvc_transfer_analysis
  activation_mode: active
  version: "0.1.0"
---

# kptools-kvc-concurrency-analyzer：KVC 传输并发弹性与仿射管道分析

本 skill 回答一类问题：**多并发档扫参下，KVC get 传输这条管道到底是什么形态**
—— 单条耗时由什么构成、并发升高会不会劣化、聚合吞吐封顶在哪、隐含同时在传几条流、
大批量与小批量分别对什么敏感。**全部定量计算由 `scripts/analyze_concurrency.py`
完成**：拟合/检验/分位数/占比脚本化才可复现，LLM 手算这些量必然出错且无法回归。

不做的事：远端日志收集与回传（上游 kptools-kvc-engine-log-collect）、打点部署
（kptools-tpsplit-log-trace）、修复建议落地。

## 1. 核心公式（先验证再用）

```
单条耗时 = 传输量 ÷ 有效带宽 + 固定项
```

为什么必须先验证：这个公式成立，才允许把管道解读为"带宽段 + 固定段"两段式、
才允许算两工作区分界、才允许把封顶归因到带宽/结构上限。若各档独立拟合出现
**斜率带宽漂移**（说明高并发引入拥塞，单条边际成本变了）或**固定项膨胀**
（说明调度/同步耦合随并发增长），两段式解读失效——此时先归因（哪一档、
什么性质、多大幅度），再谈结论。

验证标准（脚本内置，阈值可调）：

| 检验 | 判据 | 默认阈值 |
| --- | --- | --- |
| 斜率带宽重合 | 各档拟合带宽偏离跨档中位最大值 | ≤ ±10% |
| 固定项一致 | 各档固定项偏离中位最大值 | ≤ ±10% |
| 每 key 耗时中位数稳定 | 各档 per-key 中位偏离中位最大值 | ≤ ±10% |
| 传输量恒定（控制变量） | 各档 Σ传输量偏离均值最大值 | ≤ ±5% |

传输量未恒定 → 判定"**不可比**"（未控制变量的扫参，斜率不可比，先修扫参设计），
报告仍会列出各档带宽/固定项偏离，但结论回退。
任一档仿射拟合失败/数据不足（有效行 <3、size 无差异）或部分档缺 keys 字段 →
判定"**不可判定**"（空列表偏差按无数据处理，绝不当作 0 偏差空洞通过），
先补数据或修打点，不给"成立"。

## 2. 脚本清单（全部已打包在 skill 内）

| 脚本 | 用途 |
| --- | --- |
| `scripts/analyze_concurrency.py` | 核心分析器：多档目录 → Markdown 报告（6 节，见 §5） |
| `scripts/gen_synth_data.py` | 合成多并发档 get 打点序列（演示/测试/口径样例；支持注入违规负样本） |
| `scripts/test_regression.py` | 回归自检：干净样本全断言 + 脏样本全检出，改动分析器后必跑 |
| `references/input-format.md` | 输入格式 v0 契约（目录结构/行格式/字段语义/对齐指引） |

依赖：Python 3.8+ 纯标准库。改动 `analyze_concurrency.py` 后必须跑通
`test_regression.py` 再交付。

## 3. 输入（v0 推断格式）

```
ROOT/                     # 一轮扫参的采集根目录
├── conc4/
│   ├── m_store_get.log   # 传输器 get 打点（主口径）
│   └── load_kv.log       # 上层 load_kv 打点（对照口径）
├── conc8/ …
```

行格式（key=value，顺序无关）：`[KVC][M_STORE_GET] ts=<秒> rank=<r> keys=<n> size_mb=<MB> cost_ms=<ms>`

字段语义、单位、口径选择、与 kptools-kvc-engine-log-collect 的对齐指引见
`references/input-format.md`。**若用户给的目录/行格式与 v0 不一致**
（如单文件带 conc= 字段、字段名不同）：先向用户确认实际产物格式，写一次性
转换脚本映射到 v0 目录结构再分析，不要为每种变体改分析器。

## 4. 使用流程

1. **确认前置**（向用户或数据自检）：
   - ≥2 个并发档目录（`conc<N>/`），档内有 get 打点 .log
   - 双口径是否齐全（缺 load_kv → 报告跳过 §5 双口径自洽并注明）
   - keys 字段是否存在（缺 → 算不了每 key 斜率与分界，报告注明）
   - rank 字段是否存在（缺 → 算不了 rank 利用率表，结构上限佐证缺一层）
2. **可选参数**：
   - `--mb-per-token X`：把分界换算成 token（用户问"分界 token 数"时才需要，须由用户提供该模型每 token KV MB）
   - `--max-streams N`：结构上限（活跃 rank × 每卡 1 流；须有结构侧证据，用户给定才传）
3. **跑分析器**：

   ```bash
   python "<skill目录>/scripts/analyze_concurrency.py" <ROOT> -o kvc_concurrency_report.md
   ```

   报告同时打印到 stdout 并落盘 `-o` 指定文件。
4. **读报告、按问题对号回答**：

   | 用户问 | 用报告哪节 |
   | --- | --- |
   | 带宽敏感还是时延敏感 | §4 两工作区 + §6（两区分开说） |
   | 并发上去会不会劣化 | §2 单条不劣化检验 |
   | 是管道还是时延 | §1 公式判定 + §2 |
   | 分界批量多大 | §4（keys/MB，--mb-per-token 时含 token） |
   | 聚合吞吐封顶在多少并发 / 再加并发有无收益 | §3 封顶判定 + 在传流数 vs 结构上限 |
   | 调度开销多大 | §5 双口径比值 |
5. **解读纪律**：结论里的每个数字都引用报告算出的值；报告没算的不要编；
   公式不成立/不可比/不可判定时，先复述归因表或点名缺档，不给两工作区/封顶
   的定性结论。

## 5. 输出报告结构（分析器生成，固定 6 节）

1. **公式验证**：各档拟合带宽/固定项/R²/每 key 斜率/每 key 中位表 + 跨档重合判定 + 公式判定（成立/不成立/不可比 + 归因表）
2. **单条不劣化检验**：同传输量桶 p50 跨档表 + 主桶最大/最低档比（阈值 1.10）+ 劣化桶点名
 3. **聚合吞吐曲线与封顶**：Σ传输量/load 窗口/聚合吞吐/增长/在传流数/活跃 rank/利用率表 + 封顶判定（并发升高而增长 <3% 即封顶于前一档；无"并发翻倍"前置，细粒度档序同样可判）。**封顶判定仅在传输量恒定、各档口径一致且公式成立时给出**——否则 §3/§6 只保留吞吐观测值、封顶与"继续加并发"判断暂缓（观测与判定分开，章节间不自相矛盾）
4. **两工作区分界**：固定项 ÷ 每 key 斜率 → keys → MB（→ token）；大批量区带宽敏感 / 小批量区固定项主导；固定项在主桶的占比（防"把固定项当时延敏感证据"）
5. **双口径自洽**：Σ load_kv ÷ Σ m_store_get 比值 + 条目数比 + 调度开销解读
6. **结论（分区说话）**：公式判定、不劣化、封顶与在传流数、两工作区，一段式可引用结论

## 6. 锚例口径示例（仅作量级参考，禁止照抄）

锚例是一次真实扫参的量级（合成复现在 `gen_synth_data.py` 默认参数里，
`test_regression.py` 断言分析器能复现同量级）。用途：① 判断"算出来的数字
量级合不合理"；② 演示各指标的口径。**所有交付给用户的数字必须由脚本对
当前输入算出（即报告里的数字）；锚例数字禁止出现在结论里。**

| 指标 | 锚例量级 |
| --- | --- |
| 斜率带宽（五档重合） | 13.1–14.0 GB/s |
| 固定项 | ~5.7 ms |
| 每 key 耗时中位数（跨档不变） | 1.03–1.06 ms |
| 主桶 597 MB/get p50（conc4→64 五档） | 46–50 ms 不劣化 |
| 聚合吞吐 | 28.3 → 85.6 GB/s，conc32 后封顶 |
| 隐含在传流数 | 2.5 → 7.2 |
| 两工作区分界 | 5.7 ms ÷ 0.903 ms/key ≈ 6.3 keys ≈ 77 MB ≈ 800 token |
| 双口径 Σ 比 | 恒 1.10 = 调度开销 ~10% |

## 7. 陷阱（脚本已内置防护，解读时同样不要犯）

1. **聚合吞吐 ÷ 并发数 = "单流带宽"**：错。单 rank get 严格串行、每卡同时 1 流，
   并发数 ≠ 在传流数。正确：在传流数 = 聚合 ÷ 单条 p50 带宽（报告 §3 已算）。
2. **未控制传输量恒定的扫参 → 斜率不可比**：脚本先做恒定检查，不恒定直接判"不可比"
   并指向漂移档。解读时不要跨过这一步谈带宽重合。
3. **把固定项当"时延敏感"证据**：固定项在大批量区仅占 ~12%（报告 §4 算了实际占比），
   只有"固定项膨胀（跨档漂移）"或"小批量区分界内"才构成时延证据，
   两工作区分开说话。

## 8. 前提与控制变量（扫参设计侧，分析前向用户核对）

- 同请求集、同命中率、总传输量恒定（锚例五档 672–685 GB），唯一变量 = 客户端并发；
  不满足则结论回退为"先修扫参设计"。
- **rank 级结构上限需结构侧证据确认**（源码/结构分析：单 rank get 是否严格串行、
  每卡是否同时只有 1 流）。报告的 rank 利用率表可佐证"活跃 rank 数 × 利用率"，
  但结构结论本身不要只凭打点数据下——结构前提错了，在传流数与封顶解读会错。

## 9. 姊妹 skill 分工

| 需求 | Skill |
| --- | --- |
| KVC 引擎/存储层日志收集、过滤、打包回传（prefill/decode/master/offload/diskstats，tar.gz + manifest） | kptools-kvc-engine-log-collect |
| TTFT 打点部署与生效排查 | kptools-tpsplit-log-trace |
| TTFT 四件套采集与解析出表 | kptools-tpsplit-log-collector / kptools-tpsplit-log-analysis |
| 引擎/存储环境快照（内核/CANN/cgroup） | kptools-ascend-pd-env |

数据从采集到本 skill 的典型链路：kptools-kvc-engine-log-collect 按并发档各收一轮
（kvc_\<场景\>_\<机器标识\>.tar.gz，log/\<轮次\>/ 布局，prefill 过滤件含
TTFT_DEBUG m_store_get/nkeys 打点行）→ 回传本地后按 `references/input-format.md`
转成 conc\<N\>/ 多档目录 → 本 skill 出并发弹性报告。注：kptools-kvc-engine-log-collect
为同批 MR !495，合入前 master 暂缺（合入顺序声明见 PR 描述；!495 未合入期间，
按 references/input-format.md 的 v0 布局自备/自构数据不受影响）。
