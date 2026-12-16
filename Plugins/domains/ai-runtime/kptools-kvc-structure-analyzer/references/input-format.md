# 输入格式 v0 契约（kptools-kvc-structure-analyzer）

> **v0 = 推断格式**：本契约由结构分析需求反推定义，kvc-engine-log-collect 定稿后需以其
> 实际产物为准对齐（对齐方式见文末）。分析器 `analyze_structure.py` 以本契约为准。

## 1. 输入形态

单份 `prefill.log`（一个节点一轮采集的产物）。给目录时分析器读取目录下全部 `*.log`
按文件顺序合并解析，并在报告注明合并了几个文件（**仅限同节点同轮产物**；跨节点
req= 可能冲突，跨节点请逐文件分析）。

行格式 key=value 键值对，字段顺序无关。解析器**仅提取十进制数值字段**（`(\w+)=(-?\d+(?:\.\d+)?)`，
数值前缀负号、小数可选；与仓内其他 kptools-* 解析 skill 的规则并不相同——真实产物若含
科学计数（如 ts=1.0e-4）或字符串字段值会被静默丢弃、整行按缺字段剔除，对齐前先抽样核对），
marker 按行内 `[KVC][<MARKER>]` 判别。

## 2. 五类 marker 与字段语义

### 2.1 `[KVC][M_STORE_GET]` — 传输器 get（主口径）

```
[KVC][M_STORE_GET] ts=1.002037 rank=3 req=17 keys=49 size_mb=524.87 cost_ms=41.97
```

| 字段 | 单位 | 必填 | 语义 |
| --- | --- | --- | --- |
| `ts` | 秒 | 是 | 该条 get 的打点时刻 |
| `rank` | 编号 | 是 | 产生该条 get 的 rank |
| `req` | id | 建议 | 关联请求 id（用于逐请求对账） |
| `keys` | 个 | 是 | 该条 get 的 key 数（nkeys） |
| `size_mb` | MB | 是 | 该条 get 传输量（**二进制 MB，1024 MB = 1 GB**；示例 49 keys × 11,232,000 B = 550,368,000 B = 524.87 二进制 MB，与生成器/fixture 同口径——十进制 550.4 与本字段单位定义不符） |
| `cost_ms` | ms | 建议 | 该条 get 耗时（**v0 分析器不消费，仅随行保留**；结构分析不依赖该字段） |

缺 `ts`/`rank`/`keys`/`size_mb` 任一项的行被跳过（注明"缺字段"）；字段齐但值非法
（keys<=0 / size_mb<=0）同样跳过（注明"值非法"）。

### 2.2 `[KVC][LOOKUP]` — key 元数据（每 key 字节口径）

```
[KVC][LOOKUP] ts=1.001998 rank=3 req=17 key_tokens=128 key_bytes=12189696 nkeys=49
[KVC][LOOKUP] ts=1.001999 rank=3 req=17 key_tokens=32 key_bytes=3047424 nkeys=196
```

| 字段 | 单位 | 必填 | 语义 |
| --- | --- | --- | --- |
| `key_tokens` | token | 是 | 该档 key 的 token 数（传输档=传输块大小；小于它的档=本地分配粒度） |
| `key_bytes` | B | 是 | 该档单个 key 的字节数（示例为口径 B 锚例：95,232 B/token × 128 = 12,189,696；本地档 × 32 = 3,047,424，与 fixture/evals 同口径） |
| `nkeys` | 个 | 是 | 该批该档 key 的数量 |

同一请求可出现多档（key_tokens=128 传输档 + key_tokens=32 本地档）。每 token
字节口径 B = Σ(key_bytes×nkeys) ÷ Σ(key_tokens×nkeys)。key_bytes<=0 或
nkeys<=0 的行按"值非法"跳过（负值/零值会使口径 B 出假健康结论或静默消失）。

### 2.3 `[KVC][NEED_TO_LOAD]` — 每 rank 每请求的待加载 token（复制/分片判别依据）

```
[KVC][NEED_TO_LOAD] ts=1.001100 rank=3 req=17 tokens=6272
```

同一请求**每个 rank 各一行**。跨 rank 模式是判别依据，但**须有实测 prompt 参照**
（DELAYING_FREE 的 tokens）才能定性：各 rank tokens 相同且实测参照佐证"相同 = 全量"
→ 复制；各 rank tokens 互补（Σ ≈ 实测 prompt tokens）→ 分片。**无实测参照时，
"各 rank tokens 相同"不构成复制证据**——该形态同样兼容等分分片（每 rank
need = 全量 ÷ rank 数，闭环同样精确成立），分析器此时只记"相同-仅推断"并判
"证据不足（缺实测 prompt 参照，相同≠全量）"。

### 2.4 `[KVC][GET_TOKEN_LEN]` — 每 get 的实际获取范围（全量性检查）

```
[KVC][GET_TOKEN_LEN] ts=1.002037 rank=3 req=17 token_len_chunk=6272 get_token_len=6272
```

`get_token_len == token_len_chunk` → 该 get 整段拉取（本地缓存没有截短）。
全量性 = 相等行的占比；100% → 每次整段拉取。

### 2.5 `[KVC][DELAYING_FREE]` — 延迟释放 block 数（block 对账）

```
[KVC][DELAYING_FREE] ts=1.102000 req=17 blocks=49 tokens=6272
```

`tokens` = 该请求**实测** prompt token 数（不是名义长度）。对账：
`blocks == ceil(tokens ÷ 传输块大小)`。

## 3. 口径选择

- **主口径 = M_STORE_GET**（nkeys 分布、rank 对账、Σsize_mb、每 token 字节口径 A）。
- **元数据口径 = LOOKUP**（每 key/每 token 字节口径 B、key_tokens 档识别）。
- 两口径的每 token 字节预期存在口径差（锚例 ~9%），各自恒定即健康，禁止平均/混算。
- 结构闭环的"传输块大小"默认取 LOOKUP 中 key_tokens 的最大档；显式 `--block-size`
  可覆盖（须有结构侧证据）。

## 4. 与 kvc-engine-log-collect 对齐（上游定稿后）

1. 拿一份真实采集产物，对照本契约列差异表（marker 命名 / 字段名 / 单位 /
   ts 语义 / req 语义 / LOOKUP 批粒度）。
2. 差异只影响**解析层**（`parse_log` / marker 正则 / 字段映射），分析逻辑不动；
   优先方案：写一次性转换脚本把真实产物映射到本契约，而不是在分析器里堆变体。
3. 用真实产物跑一遍 `analyze_structure.py`，人工核对 §2 层级数字量级合理后，
   把差异表与决定（转换 vs 改解析层）回填到本文件并升版本号到 v1。

## 5. 单位换算备忘

- 每 key 字节（口径 A）：Σsize_mb ÷ Σkeys（MB）；× 1024×1024 换 B。
- 每 token 字节（口径 A）：(Σsize_mb ÷ Σkeys) ÷ 传输块 token 数。
- 每 token 字节（口径 B）：Σ(key_bytes×nkeys) ÷ Σ(key_tokens×nkeys)。
- 帧数估算：Σsize_mb × 1024×1024 ÷ frame_bytes（默认 4096）。
- 闭环期望值：Σ_(rank,req) ⌈need tokens ÷ 传输块 token 数⌉（逐请求 ceil 再求和，
  不是 Σtokens ÷ 块大小——块填充会引入差值，差值单独报"块填充开销"）。
