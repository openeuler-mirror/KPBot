# 负结果档案：FP8 指数/尾数分流压缩（arXiv:2508.19263）复现

> 复现对象：Intel《Lossless Compression of Neural Network Components: Weights,
> Checkpoints, and K/V Caches in Low-Precision Formats》(arXiv:2508.19263) 的 FP8 方案——
> 把 exponent 位与 sign+mantissa 位拆成两条流各自 Huffman 编码。
>
> 结论：**在 FP8 KV Cache 数据上压缩率无提升、带宽大幅劣化**。本档案记录方法、数据、
> 结果、根因，以及该方案在什么前提下才可能成立（含廉价验证方法），避免后续重复投入。

## 1. 方案与复现实现

论文对 E4M3 按其 Figure 7 做"两元素拼字节"的 4-bit 打包，E5M2 延伸为 5-bit/3-bit 位打包：

```python
# E4M3: [sign:1][exp:4][mant:3] → exp 流(4bit×2 打包成字节) + sm 流(sign+mant, 4bit×2)
def pack_e4m3(u):                       # u: uint8 数组
    n = u.shape[0] - (u.shape[0] & 1)   # 奇数尾部单独保留
    exp = (u >> 3) & 0x0F
    sm = ((u >> 7) << 3) | (u & 0x07)   # sign 移到高位，与 3bit 尾数拼成 4bit
    ep = ((exp[0:n:2] << 4) | exp[1:n:2]).astype(np.uint8)
    sp = ((sm[0:n:2] << 4) | sm[1:n:2]).astype(np.uint8)
    return ep, sp, u[n:]

# E5M2: [sign:1][exp:5][mant:2] → exp 流(5bit×8 → 5 字节) + sm 流(3bit×8 → 3 字节)
def pack_e5m2(u):
    n = u.shape[0] - (u.shape[0] & 7)
    exp = (u[:n] >> 2) & 0x1F
    sm = ((u[:n] >> 7) << 2) | (u[:n] & 0x03)
    sh5 = np.array([35, 30, 25, 20, 15, 10, 5, 0], dtype=np.uint64)
    sh3 = np.array([21, 18, 15, 12, 9, 6, 3, 0], dtype=np.uint64)
    pe = (exp.reshape(-1, 8).astype(np.uint64) << sh5).sum(axis=1)   # 8×5bit = 40bit = 5B
    ps = (sm.reshape(-1, 8).astype(np.uint64) << sh3).sum(axis=1)    # 8×3bit = 24bit = 3B
    ...
```

两条流各自走 Huffman（与 zipnn 相同的编码器），解包后按位还原并做逐字节无损校验。对照方案是 zipnn 现状：整字节单流 Huffman（`num_buf = 1`、`byte_reorder = 10`、chunk ≤128KB）。

## 2. 数据与口径

| 项 | 值 |
|---|---|
| 数据 | 真实 FP8 KV Cache 张量，E4M3 与 E5M2 各 256MB（同源同尺寸） |
| 口径 | 单物理核 `taskset -c 0` + `threads=1`；压缩 1 次 + 解压 N 次 + 逐字节无损校验 |
| 机器 | aarch64 鲲鹏 920G；Zen5 (EPYC 9755) 复测 E4M3 |
| 分流实现 | numpy 位打包参考实现（**非优化 C**，见 §5 的结论强度分级） |

## 3. 结果

### 压缩率

| 数据 | zipnn 整字节 | 论文分流方案 | 分流方案的分流明细 | 结论 |
|---|---|---|---|---|
| E4M3 256MB | **1.172x** | 1.162x | exp 流 1.39x、sm 流 1.00x | 无提升（略降） |
| E5M2 256MB | **1.348x** | 1.084x | exp 流 1.14x、sm 流 1.00x | **明显更差** |

### 带宽（单核 MB/s）

| 机器 | 方案 | E4M3 压缩 | E4M3 解压 | E5M2 压缩 | E5M2 解压 |
|---|---|---|---|---|---|
| aarch64 | zipnn 整字节 | **390.0** | **659.4** | **395.7** | **786.9** |
| aarch64 | 论文分流 | 164.5 | 284.9 | 38.8 | 41.3 |
| Zen5 | zipnn 整字节 | **654.2** | **1066.5** | — | — |
| Zen5 | 论文分流 | 135.6 | 438.8 | — | — |

相对劣化：压缩 **−58%（E4M3 aarch64）~ −90%（E5M2）**，解压 **−57% ~ −95%**。全部配置无损校验通过（即分流方案本身实现正确，不是 bug 导致的差结果）。

### order-0 分析的独立印证

在写实现之前，仅用熵就可以预测这个结果（8MB 样本，逐 chunk order-0）：

| 方案 | 各流熵 (bit) | Σ H | H_joint | Δ_B | 估算压缩率 |
|---|---|---|---|---|---|
| 整字节单流 | 7.1202 | — | 7.1202 | — | 1.1780x |
| exp / sm 字段分流 | 3.1561 / 3.9776 | 7.1337 | 7.1202 | **−0.014** | 1.1730x |

`Δ_B = −0.014 bit/元素` → 分流在 order-0 下**不可能**有压缩率收益，端到端复现（1.162x vs 1.172x）与此一致。推导见 [entropy-and-stream-splitting.md](entropy-and-stream-splitting.md) 的机制 B。

## 4. 三条根因

1. **本负载的指数分布远不如论文所述偏斜——但要注意论文对 KV Cache 也给了正面主张，本复现与之直接冲突。**

   本档案早期版本把论文的高收益归因为「只主张权重、不主张 KV Cache」，**这是对论文范围的错误转述**。核对 arXiv:2508.19263 原文，论文对 KV Cache 有明确的正面断言：

   | 论文位置 | 原文主张 | 本复现（E4M3 KV Cache） |
   |---|---|---|
   | §3.3 | 「to the best of our knowledge, the first demonstration of effective lossless compression of K/V cache tensors」 | — |
   | §4.3 | 「In FP8 caches, exponent compression ratios ranged from **0.25 to 0.45**, while in BF16 the ratios were often below 0.20. Mantissa values remained high-entropy and were stored without compression in most cases.」 | exp 流实测 **1.39x ≈ 0.72**，落在论文区间之外；sm 流 1.00x（**与论文「mantissa 高熵、多数不压」一致**） |
   | §5.2 | 「the exponent portion of FP8 and BF16 K/V cache tensors are consistently compressible. When using **static Huffman dictionaries trained on representative data**, we were able to reduce memory usage by **20 to 30 percent**」 | 整字节单流仅 1.172x（≈14.8% 节省），分流方案 1.162x，均未达到 20~30% |
   | 摘要 / §1 | checkpoint 场景 exp 流低至 **0.07**、整模型压到原始的 37% | 未复现（本次未测 checkpoint 负载） |

   因此本档案的负结果有**两层**含义，归因与适用边界不同，不能混为一谈：

   - **第一层（强，信息论层面）**：在 order-0 与字节级 Huffman 下，对 1 字节元素做子字节分流必然不优（`Δ_B ≤ 0`，见 `entropy-and-stream-splitting.md` 机制 B）。这一层与论文对错无关，是恒等式。
   - **第二层（弱，负载相关）**：论文报告的 FP8 KV Cache exp 流 0.25~0.45 在**本负载**上未能复现（实测 ≈0.72）。差异只能归因于负载与口径的不同——候选解释包括：模型与层/位置采样方式不同（论文提到「particularly in early decoding steps」指数高度集中，即收益可能集中在特定解码步而非全量平均）、论文用**训练好的静态 Huffman 字典**而本复现用 zipnn 的**逐 chunk 自适应字典**、以及「exponent compression ratio」的分母定义可能不同（按 exp 字段原始位宽 4 bit 计，还是按打包后字节计）。本档案未逐一排除这些解释，因此**第二层结论仅绑定本负载与本口径**，不得推广为「论文的 KV Cache 主张是错的」。

   要证伪或证实第二层，需要的是：同一模型、按解码步分层采样、分别实现静态字典与自适应字典两种编码、并明确 ratio 分母定义。这超出本档案范围。
2. **E5M2 的 5bit/3bit 位打包破坏字节对齐。** 8 个 5-bit 字段拼成 5 字节、8 个 3-bit 字段拼成 3 字节，导致：符号表退化（打包后的字节取值分布由多个字段耦合而成，不再是单字段分布）、拆装需要 64-bit 移位与跨字节拼接、且尾部必须按 8 元素对齐处理。这是 E5M2 从 1.348x 掉到 1.084x、带宽掉 90%+ 的直接原因。E4M3 的 4-bit 打包恰好字节对齐，因此劣化程度小得多——**同一方案在两个 dtype 上差一个数量级，差别只在是否字节对齐**。
3. **方案固有开销远超拆分收益。** 分流要付：一次位拆装（pack）+ 两次 Huffman 建表与编码 + 两条流的头部/偏移管理 + 解压侧两次解码 + 一次位重装（unpack）+ 重组。在 `Δ_B ≈ 0` 的前提下，这些开销全部是净损失。

## 5. 结论强度分级（哪些能直接引用，哪些不能）

| 结论 | 强度 | 依据 |
|---|---|---|
| 分流方案在 KV Cache 分布下**压缩率无收益** | **强**（可直接引用） | 信息论恒等式 `Δ_B ≤ 0` + 熵实测（−0.014 bit）+ 256MB 端到端复现三者一致，与实现质量无关 |
| E5M2 的非字节对齐打包会显著劣化 | **强** | 与 E4M3（字节对齐）的对照差一个数量级，机制明确（符号表退化 + 跨字节拆装） |
| 带宽劣化的**具体百分比**（−58%~−95%） | **弱**（不可直接引用为方案上限） | 分流侧是 numpy 参考实现，未做 C 优化；优化后差距会缩小 |
| 分流方案在任何情况下都不值得 | **不成立** | 见 §6：order-0 下对 1 字节元素分流必然不优是恒等式，但「整数码长粒度效应」只能在同一批 chunk 上用实际位数比较来判定，不能用熵阈值预判；权重/checkpoint 分布未在本次范围内实测 |
| 论文关于 FP8 KV Cache 的 exp 流 0.25~0.45、静态字典省 20~30% 内存的主张是错的 | **不成立（未证伪）** | 本复现在单一负载、自适应字典口径下得到 exp 流 ≈0.72，与论文冲突；但未排除负载采样、静态 vs 自适应字典、ratio 分母定义三个混淆因素，只能记为「本负载未复现」 |

引用纪律：报告负结果时必须区分"信息论层面的必然"与"参考实现的性能"，否则会被合理质疑"你只是没优化实现"。

## 6. 该方案可能成立的前提与廉价验证方法

分流（机制 B）在 order-0 下必然不优，唯一可能翻盘的是**整数码长粒度效应**：Huffman 码长是整数且下界 1 bit，联合字节表要为 256 个符号分配码字，对高概率符号的浪费可能大于分流后两张小表的浪费之和。

### 6.1 不要用熵阈值预判（一个曾写在本档案里的错误判据）

本档案早期版本给出的判据是「`H(field) ≲ 1 bit` 且联合字节熵 `≳ 7.5 bit`」。**这对 FP8 数学上不可满足**：

- 字段是字节的子集，故 `H(field) ≤ H(byte)`；
- 反向地，E4M3 的符号+尾数只占 4 bit，故 `H(byte) ≤ H(exp) + H(sm) ≤ H(exp) + 4`；E5M2 的符号+尾数只占 3 bit，上界是 `H(exp) + 3`。

于是 `H(exp) ≤ 1` 直接推出 `H(byte) ≤ 5`（E5M2 ≤ 4），永远到不了 7.5。**低熵字段必然意味着低熵字节**——整字节编码器本来就已经吃到了那份偏斜，分流没有可让出的空间。任何形如「字段熵低 + 字节熵高」的先验门槛对 FP8 都是空集，据此立项等于立一个不可能被满足的前提。

### 6.2 正确判据：同一批 chunk 上的实际编码位数比较

粒度效应是整数码长的性质，**只能算/测，不能由熵推出**。判据是在同一批 chunk 上比较两种方案的**实际位数**，并计入每 chunk 的码表/头部开销与位打包的对齐浪费：

```
分流值得做  ⟺  bits_split + 表头开销_split + 打包对齐浪费  <  bits_byte + 表头开销_byte
```

下面的脚本自包含（只用 numpy + 标准库 heapq，**不依赖任何姊妹 skill**），直接算出精确 Huffman 码长，因此天然包含整数码长粒度效应：

```python
import heapq
import numpy as np
import torch

TABLE_BITS_PER_CHUNK = 1024   # 每 chunk 码表/头部的实际开销，按目标格式实测后替换


def huffman_lengths(counts):
    """精确 Huffman 码长（体现整数码长粒度效应）。counts: 长度 256 的计数数组。"""
    items = [(int(c), [i]) for i, c in enumerate(counts) if c > 0]
    if not items:
        return {}
    if len(items) == 1:
        return {items[0][1][0]: 1}
    heapq.heapify(items)
    depth = {}
    while len(items) > 1:
        c1, s1 = heapq.heappop(items)
        c2, s2 = heapq.heappop(items)
        for s in s1 + s2:
            depth[s] = depth.get(s, 0) + 1
        heapq.heappush(items, (c1 + c2, s1 + s2))
    return depth


def load_flat_u8(path, max_bytes=8 << 20):
    """checkpoint 常是 state_dict、张量常是多维——两种情况都要显式处理。"""
    obj = torch.load(path, map_location="cpu", weights_only=True)
    if isinstance(obj, dict):                      # state_dict / 多张量 checkpoint
        flat = torch.cat([v.reshape(-1) for v in obj.values()
                          if torch.is_tensor(v) and v.is_floating_point()])
    elif torch.is_tensor(obj):
        flat = obj.reshape(-1)
    else:
        raise SystemExit(f"不支持的 .pt 内容类型：{type(obj).__name__}")
    # reshape(-1) 必须在 view 之前：多维张量 view(uint8) 不展平，
    # 之后的 [:max_bytes] 会切到第 0 维而不是扁平字节流，上限静默失效
    return flat.view(torch.uint8).numpy()[:max_bytes]


def encoded_bits(u8, chunk, split):
    """按 zipnn 的分块粒度算实际编码位数（含每 chunk 表头开销）。"""
    total = 0
    for i in range(0, u8.size, chunk):
        ch = u8[i:i + chunk]
        streams = ([ch] if not split else
                   [((ch >> 3) & 0xF).astype(np.uint8),      # E4M3 exp
                    ((ch & 0x80) | (ch & 0x7)).astype(np.uint8)])  # E4M3 sign+mant
        for s in streams:
            counts = np.bincount(s, minlength=256)
            L = huffman_lengths(counts)
            total += sum(int(counts[k]) * v for k, v in L.items())
            total += TABLE_BITS_PER_CHUNK
    return total


u = load_flat_u8("<weights.pt>")
CHUNK = 128 * 1024                                   # FP8 的 zipnn chunk 上限
b_byte = encoded_bits(u, CHUNK, split=False)
b_split = encoded_bits(u, CHUNK, split=True)
print(f"整字节  = {b_byte / 8 / u.size * 8:.4f} bit/元素  → ratio {u.size * 8 / b_byte:.4f}x")
print(f"字段分流 = {b_split / 8 / u.size * 8:.4f} bit/元素  → ratio {u.size * 8 / b_split:.4f}x")
print(f"分流 {'有利' if b_split < b_byte else '不利'}，差 {abs(b_split - b_byte) / u.size:.4f} bit/元素")
```

判读：

- `b_split ≥ b_byte` → **直接否决**，不要写实现。KV Cache 就是这个结果（`Δ_B = −0.014 bit/元素`）。
- `b_split < b_byte` 但差值 < 0.05 bit/元素 → 仍应否决：这点余量会被位拆装的 CPU 开销吃掉（本档案实测带宽 −57%~−95%）。
- `b_split < b_byte` 且差值可观 → 才值得做小规模 C 原型，且必须先验证字节对齐（E4M3 的 4+4 天然对齐，E5M2 的 5+3 不对齐，见 §4 根因 2）。
- `TABLE_BITS_PER_CHUNK` 必须按目标格式实测填入，不要沿用示例值：它随 chunk 大小与表编码方式变化，且对 128KB 的小 chunk 影响不可忽略。

**该方法在 E4M3 KV Cache 上的实跑结果**（8MB 样本、chunk=128KB、`TABLE_BITS_PER_CHUNK=1024`）：

```
整字节   = 6.8269 bit/元素  → ratio 1.1718x
字段分流 = 6.9061 bit/元素  → ratio 1.1584x
分流不利，差 0.0792 bit/元素
```

两个数分别与 §3 的**端到端实测**值 1.172x（zipnn 整字节）与 1.162x（论文分流方案）吻合到 0.3% 以内——即这套纯 Python 的精确码长计算可以在**不写任何 C 实现、不跑一次 zipnn** 的前提下复现并预判端到端结果。这正是"廉价验证"的意义：本档案的负结果原本可以在实现位打包之前 30 分钟内得出。

> 该脚本刻意自包含（不 import 姊妹 skill），使本档案的验证路径在单独合入时依然可达。
> 若 `zipnn-bench-protocol` 已安装，其 `scripts/prepare_data.py` 提供等价的熵统计与
> 逐 chunk 估算，并额外给出 `type=0` 回退率，可交叉核对。

## 7. 可迁移教训

1. **先算熵，再写代码。** 本案例的端到端复现花了完整的实现 + 三机测试，而 `Δ_B = −0.014 bit` 的熵计算在 10 分钟内就能给出同样的否决结论。
2. **转述他人结论时必须核对其主张范围，不能替对方缩小。** 本档案曾把论文写成「只主张权重收益」，而论文 §3.3/§4.3/§5.2 对 KV Cache 有明确正面断言（exp 流 0.25~0.45、静态字典省 20~30% 内存）。正确写法是如实记录「论文主张 X，本负载实测 Y，二者冲突，差异归因于负载/字典类型/ratio 分母口径，本结论仅绑定本负载」。把未复现的结果归因为「对方没这么说」，会让负结果档案失去它最该固定的信息——冲突本身。
3. **字节对齐是位打包方案的硬约束。** 4-bit 打包（E4M3）与 5/3-bit 打包（E5M2）的实测差一个数量级，差别只在对齐。任何子字节打包方案先检查对齐。
4. **负结果要分强度归档。** 信息论层面的否决可以长期引用；参考实现的性能数字必须标注实现状态，否则会随实现改进而失效。
5. **两个维度分开判定。** 本例压缩率与带宽同时劣化，判定容易；若一升一降（例如压缩率 +3% 而带宽 −20%），必须按业务权重（落盘 vs 实时编解码）分别裁定，不能用单一指标下结论。
