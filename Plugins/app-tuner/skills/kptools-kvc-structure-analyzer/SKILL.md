---
name: kptools-kvc-structure-analyzer
description: >
  从引擎打点还原 KV 传输应用层结构：get→key→token 层级、nkeys 分布与 get_token_len 全量性、
  每 token 字节数与两栈口径、rank 等量对账（MLA 复制 vs TP 分片判定）、block 对账闭环、
  connector 聚合与总量闭环，全部定量计算由 scripts/analyze_structure.py 完成，禁止手算
  众数/闭环/ceil 验证。当用户问"每 token 多大 / 一个 key 多大 / 传了多少 key /
  是复制还是分片 / MLA 还是 TP 分片 / 4KB 报文承载什么 / block 对不对得上 / nkeys 分布"，
  或给出 prefill.log（含 m_store_get / lookup / Delaying free 打点）要求做 KV 结构还原、
  传输单元还原、闭环对账时，必须使用本技能——即使只问"这个 key 大小正常吗"或"帮我核一下
  这些结构数"。输入为 kvc-engine-log-collect 产物 prefill.log（上游采集 skill 暂未
  随本仓库交付；v0 推断格式见 references/input-format.md）。
license: Proprietary
compatibility: >
  本地 Windows/Linux，Python 3.8+ 纯标准库（无第三方依赖）；输入为已回传本地的
  prefill.log（远端日志采集/打点部署归 kptools-tpsplit-log-collector /
  kptools-tpsplit-log-trace，不在本 skill 范围；上游 kvc-engine-log-collect 暂未
  随本仓库交付）；输入格式 v0 为推断格式，kvc-engine-log-collect 定稿后需对齐
  （见 references/input-format.md）。
metadata:
  skill_type: tool_assisted
  category: diagnostics
  domain: kvc_transfer_analysis
  activation_mode: active
  version: "0.1.0"
---

# kptools-kvc-structure-analyzer：KV 传输应用层结构还原

本 skill 回答一类问题：**从打点数字还原 KV 传输在应用层的结构**——一次 get 里面装了
什么、一个 key 多大、一个 token 占多少字节、传了多少个 key、每个 rank 拉的是全量
还是分片、block 数对不对得上。**全部定量计算由 `scripts/analyze_structure.py`
完成**：众数/均值/闭环/ceil 验证脚本化才可复现，LLM 手算这些量必然出错且无法回归。

不做的事：远端日志采集与打点部署（kptools-tpsplit-log-collector /
kptools-tpsplit-log-trace；上游 kvc-engine-log-collect 暂未随本仓库交付）、并发
弹性分析（kvc-concurrency-analyzer，暂未随本仓库交付）、跨源总量对账
（kvc-crosscheck-analyzer，暂未随本仓库交付）。本 skill 是**结构层**：把一次传输拆成
"get → keys → token → 帧"的层级并对账闭环。

## 1. 层级还原（先建立结构，再逐项对账）

```
get（一次拉取）→ keys（每 key = block_size 个 token 的整块）→ token → 传输帧
```

锚例量级：1 key = 128 token × 87.75 KB = 11.2 MB；单 get 众数 49 keys ≈ 550 MB
（帧估算 ~1.4×10⁵ 个 4KB 帧）。所有交付数字必须由脚本对当前输入算出，锚例只作
量级先验——新结果与锚例差出一个数量级时，先怀疑口径与单位，再怀疑物理。

## 2. 脚本清单（全部已打包在 skill 内）

| 脚本 | 用途 |
| --- | --- |
| `scripts/analyze_structure.py` | 核心分析器：prefill.log → Markdown 结构闭环对账报告（8 节，见 §6） |
| `scripts/gen_synth_logs.py` | 合成结构打点日志（演示/构造测试数据；支持复制/分片/破坏注入负样本） |
| `scripts/test_regression.py` | 回归自检：干净样本全断言 + 负样本全检出，改动分析器后必跑 |
| `references/input-format.md` | 输入格式 v0 契约（marker/字段/语义/对齐指引） |

依赖：Python 3.8+ 纯标准库。改动 `analyze_structure.py` 后必须跑通
`test_regression.py` 再交付。

## 3. 输入（v0 推断格式）

单份 prefill.log（或多文件目录，同节点产物），行内按 marker 分派五类打点：

```
[KVC][M_STORE_GET]    ts=<s> rank=<r> req=<id> keys=<n> size_mb=<MB> cost_ms=<ms>
[KVC][LOOKUP]         ts=<s> rank=<r> req=<id> key_tokens=<t> key_bytes=<B> nkeys=<n>
[KVC][NEED_TO_LOAD]   ts=<s> rank=<r> req=<id> tokens=<t>
[KVC][GET_TOKEN_LEN]  ts=<s> rank=<r> req=<id> token_len_chunk=<t> get_token_len=<t>
[KVC][DELAYING_FREE]  ts=<s> req=<id> blocks=<n> tokens=<t>
```

字段语义、口径选择、与 kvc-engine-log-collect 的对齐指引见 `references/input-format.md`。
**若用户给的行格式与 v0 不一致**（marker 名不同、字段缺失）：先向用户确认实际产物格式，
写一次性转换脚本映射到 v0 再分析，不要为每种变体改分析器。

## 4. 使用流程

1. **确认前置**（向用户或数据自检，`analyze_structure.py` 缺项会自动降级并注明）：
   - 主输入 prefill.log，含 `[KVC][M_STORE_GET]` 行（结构分析的主口径）
   - LOOKUP 行齐 → 每 key/token 字节数可算；缺 → 每 token 字节只剩 m_store_get 单口径
   - NEED_TO_LOAD + DELAYING_FREE 行齐 → rank 对账/block 对账可闭环；缺谁降级谁
   - GET_TOKEN_LEN 行齐 → get_token_len 全量性可检
2. **可选参数**：
   - `--nominal 1024,4096,16384,32768`：名义长度档（用于"名义 vs 实测"表；**禁止**
     用名义长度当实测 token 做对账——对账只用打点里的实测 tokens）
   - `--frame-bytes 4096`：帧大小（用户问"4KB 报文承载什么"时换算帧数）
   - 两栈每 token 字节口径差无固定上限判定（口径差 ~9% 属锚例形态、非故障，
     各自恒定即健康；报告只在 §3/§7 呈现 gap 值与恒定性判定）
3. **跑分析器**：

   ```bash
   python "<skill目录>/scripts/analyze_structure.py" prefill.log -o kvc_structure_report.md
   ```

   报告同时打印到 stdout 并落盘 `-o` 指定文件。
4. **读报告、按问题对号回答**：

   | 用户问 | 用报告哪节 |
   | --- | --- |
   | 一个 key 多大 / 一次 get 装什么 | §1 层级还原 + §3 每 token 字节数 |
   | 总共传了多少 key / nkeys 分布 | §2 nkeys 分布 |
   | 每 token 多大 | §3 每 token 字节数（两栈口径分开说） |
   | 是复制还是分片（MLA vs TP） | §4 rank 等量对账（判定 + 证据） |
   | block 对不对得上 | §5 block 对账（逐长度档 ✓/✗） |
   | 4KB 报文承载什么 | §6 总量闭环（帧估算） |
   | 2.8MB 是什么 | §3 本地分配粒度识别（不是传输变体） |
5. **解读纪律**：结论里的每个数字都引用报告算出的值；报告没算的不要编；
   闭环失败的项先复述归因，不给该维度的定性结论。

## 5. 分析项与判定依据

### 5.1 nkeys 分布与 get_token_len 全量性

- nkeys 众数/均值/直方图（众数大 + 均值低 → 大请求整段拉满 + 尾部小 get 的混合形态）。
- get_token_len 全量性：`get_token_len == token_len_chunk` 的行占比 = 100% →
  每次整段拉取（本地缓存没有截短 get 范围）；< 100% 时列出被截短的请求。
  **全量结论须打点全覆盖**：只有 GET_TOKEN_LEN 行数 == GET 总数（覆盖率 100%）
  时才可写"每次整段拉取"；覆盖不全时报告已观测/未观测量并降级（如 100 次 GET
  只有 1 条打点时，观测内全量不得外推为全部全量）。

### 5.2 每 token 字节数（两栈口径分开说）

- 口径 A（传输栈）：m_store_get 的 Σsize_mb ÷ Σkeys ÷ 传输块 token 数。
- 口径 B（元数据栈）：lookup 的 Σ(key_bytes×nkeys) ÷ Σ(key_tokens×nkeys)。
- 各自恒定性验证（口径内波动 > 容忍值 → 恒定性失败，先归因）。
- 两口径差 ~9%（锚例 87.75KB vs 95,232B）是**两栈口径差**，各自恒定即为健康，
  禁止取平均、禁止把口径差说成"传输膨胀"。
- **本地分配粒度识别**：lookup 里 key_tokens < 传输块 token 数的档（锚例 32-token /
  2.8MB 档）是本地 block 分配粒度，**不是更小的传输变体**——它的每 token 字节与传输档
  一致即证明只是切法不同。

### 5.3 rank 等量对账（复制 vs 分片判定）

- 每 rank Σkeys 是否恒等（恒等 → 各 rank 行为对称）。
- 每 req 的 need_to_load tokens 跨 rank 模式判别（**须有实测 prompt 参照**）：
  - 各 rank 报的 tokens **相同**，且该 req 有 DELAYING_FREE 实测 tokens 佐证
    "相同 = 全量" → 每 rank 都要全量 KV → **复制**（每 rank 拉全量，MLA 形态）。
    **无实测参照时"相同"不构成复制证据**：各 rank 报相同 tokens 在数学上同样兼容
    等分分片（每 rank need = 全量 ÷ rank 数，Σnkeys 闭环同样精确成立），此时只记
    "相同-仅推断"，判"证据不足（缺实测 prompt 参照，相同≠全量）"
  - 各 rank 报的 tokens **互补**（Σ rank ≈ 该 req 实测 prompt tokens）→ **分片**
    （合计一份，TP 形态）
- 总量精确闭环 + **逐 (rank,req) 分组对账**：Σnkeys vs Σ_(rank,req) ⌈need tokens ÷
  传输块 token 数⌉——精确相等才算闭环（锚例 2,880 次 get，Σnkeys = 3,120×32 =
  99,840 精确闭环，与 gen_synth_logs.py 默认参数及回归断言同口径）。请求可关联时**逐组**核对实测与期望：Σ 恰好抵消的组内错位
  （如各应取 2、实取 1+3）在总量检查下不可见，存在错组即暂停定性（分组对账失败，
  归因表列出不一致组）。闭环失败时给归因表（哪个 rank / 哪个 req 差多少），不硬给
  判定。注意闭环对"复制 vs 等分分片"无区分力（两种形态期望值都按各 rank need 推导），
  区分靠实测 prompt 参照。
- **两种形态并存即混合**：实测 multi-rank 请求中复制形态与分片形态各有支持时，
  分别报告两种模式的支持率与数量（复制 X/N、分片 Y/N），判定为"混合模式"，
  **不按多数票归并成单一形态**；纯形态判定才用"复制/分片"。
- **单 rank 视角不可判结构**：仅观测到一个 rank 的 GET 且缺跨 rank NEED_TO_LOAD
  模式时（输入看不到其他 rank 的行为），数值对账照常输出，复制/分片结构判定
  为证据不足（缺跨 rank 行为证据）。
- **判定输出**：复制 / 分片 / 混合模式 / 证据不足（缺 NEED_TO_LOAD、闭环失败、
  分组对账失败、缺实测 prompt 参照或单 rank 视角）。禁止把"每 rank keys 恒等"
  单独当作复制证据——分片时每 rank keys 也可以恒等，判别依据是跨 rank 的
  need 模式 + 实测参照 + 分组对账，不是单一恒等。

### 5.4 block 对账（Delaying free）

- 每条 Delaying free：blocks == ⌈实测 prompt tokens ÷ 128⌉？逐长度档列表
  （锚例 1K→7、4K→28、16K(实测 13,946)→109、32K(实测 27,871)→218）。
- 名义 vs 实测：名义 16K 的请求实测 token 是 13,946（-15%）——**对账只用实测**，
  名义长度只进"名义 vs 实测"参考表。

### 5.5 connector 聚合

- P 本地 block（key_tokens=32 档）→ 传输 key（key_tokens=128 档）的聚合比 4:1，
  两侧恒定（与对端 block_size=128 对齐）。两侧 block_size 不一致时，此节识别出的
  聚合比就是解释——没有这节，会把本地粒度档当成"另一种传输"。

## 6. 输出报告结构（分析器生成，固定 8 节）

报告头为输入概览（文件/各 marker 行数/rank 数/请求数/get 数/缺项降级注明），
正文固定 8 节：

1. **层级还原**：get→keys→token→帧 四级数字（全部当前输入算出）
2. **nkeys 分布**：众数/均值/直方图 + get_token_len 全量性判定
3. **每 token 字节数**：两栈口径各值 + 恒定性 + 口径差 + 本地分配粒度档识别
4. **rank 等量对账**：每 rank 表 + 跨 rank need 模式 + Σnkeys 闭环 + 复制/分片判定
5. **block 对账**：逐长度档 blocks vs ⌈tokens/128⌉ ✓/✗ 表 + 名义 vs 实测参考
6. **总量闭环**：结构闭环对账表（推导列 + 实测列 + ✓/✗）+ 帧估算 + 块填充开销
7. **结论**
8. **方向口径注（必附）**

方向口径注（报告自动附加，解读时不得省略）：

> 拉取方打点（存储池→P）与被测 P→D P2P 段是两个传输段：批量量级可佐证，
> 复制/分片行为不可跨方向外推（锚例：池→P 实证全量复制，P→D 实测每 rank
> 字节 < 复制预期 → 疑分片，两条路径行为不一致）。跨方向引用结论必须标注"推断"。

## 7. 锚例口径示例（仅作量级参考，禁止照抄）

锚例是一次真实采集的量级（合成复现在 `gen_synth_logs.py` 默认参数里，
`test_regression.py` 断言分析器能复现同量级结构）。用途：① 判断算出的数字量级
合不合理；② 演示各指标的口径。**所有交付给用户的数字必须由脚本对当前输入算出；
锚例数字禁止出现在结论里。**

| 指标 | 锚例量级 |
| --- | --- |
| 传输块（key）token 数 | 128 |
| 每 key 字节（传输栈口径） | 11.2 MB（= 128 × 87.75 KB） |
| 每 token 字节 | 传输栈 87.75 KB / 元数据栈 95,232 B（口径差 ~9%，各自恒定） |
| 单 get nkeys | 众数 49 / 均值 34.7（49 keys ≈ 550 MB ≈ 1.4×10⁵ 帧） |
| Σnkeys 闭环 | 2,880 gets：Σnkeys = 3,120×32 = 99,840 = Σ⌈need/128⌉ 精确闭环 |
| 复制/分片 | 池→P：每 rank need 相同 → 全量复制；P→D：疑分片（不可跨方向外推） |
| block 对账 | 1K→7、4K→28、16K(13,946)→109、32K(27,871)→218 全 ✓ |
| 本地分配粒度 | key_tokens=32 档（2.8 MB/key），与传输档 4:1，不是传输变体 |

## 8. 陷阱（脚本已内置防护，解读时同样不要犯）

1. **名义长度当实测 token 用**：名义 16K 的请求实测 13,946 token，直接拿 16,384 做
   block 对账/字节对账必然对不上。对账一律用打点里的实测 tokens；名义值只能进参考表。
2. **跨方向混用复制结论**：池→P 的复制判定不能推出 P→D 也是复制（锚例两条路径
   行为不一致）。跨方向引用必须标注"推断"，且方向口径注必附。
3. **把本地分配粒度当传输变体**：2.8 MB 档是本地 block-32 分配粒度（11.2 MB 的 1/4，
   每 token 字节一致），不是"另一种大小的传输 key"。两侧 block_size 不一致时，
   connector 聚合（4:1）是解释，不是异常。
4. **两栈口径差当传输膨胀**：87.75KB vs 95,232B 是口径差（各自恒定），不是数据在
   传输中放大/缩小了 ~9%。禁止取平均、禁止混算。
5. **闭环不精确就说"约等于闭环"**：rank 等量对账的价值在精确闭环（99,840 == 99,840）。
   差一个 block 都要进归因表，"约等于"是把对不上包装成对上。
