# 熵与分流判据：推导、实测数据与复现方法

> 数据来源：ZipNN v0.5.4 + FiniteStateEntropy（HUF，字节级 256 符号字母表）。
> 负载：真实 FP8 KV Cache（E4M3/E5M2 各 256MB）、由 E4M3 KV Cache 升精度得到的
> 真实分布 BF16（8MB）、合成正态 BF16（16MB）。
> 熵均为 **order-0、逐 chunk** 口径（chunk = zipnn 实际分块大小：FP8 128KB、BF16 256KB）。

## 1. 两个机制的推导

### 机制 A：字节平面分组（w ≥ 2）

编码器字母表只有 256 符号，w 字节元素的 `256^w` 个联合符号无法建表，只能按字节编码。设第 `i` 个字节平面的分布为 `P_i`，混合分布为 `M = (1/w) Σ P_i`：

```
不分组成本 = w × H(M)                    [bit/元素]
分组成本   = Σ_i H(P_i)                  [bit/元素]
Δ_A       = w × H(M) − Σ_i H(P_i)
          = w × [ H(M) − (1/w) Σ_i H(P_i) ]
          ≥ 0                            （熵的凹性；等号 ⟺ 所有 P_i 相同）
```

推论：

1. **平面分组恒不劣**，所以 `num_buf = 2/4` 的字节分组不是可选优化而是必需项；
2. **驱动量是分布差异，不是熵的高低差**。`H(M) − mean H(P_i)` 是"把不同分布混成一个直方图"的损失，两个平面熵值接近但分布形状不同时损失依然很大（实测案例见 §2）；
3. 各平面分布趋同时（例如数据已被量化到极少取值、或大面积零填充）`Δ_A → 0`，此时分组只剩建表与重组开销。

位重排（`reorder_all_floats_dtype16/32`）的作用是**放大 `Δ_A`**：把符号位从高位字节挪到与指数同一平面，使"指数+符号"平面的分布更集中、"尾数"平面更接近均匀，两个平面的分布差异因此变大。

### 机制 B：子字节字段分流（w = 1，或把字段拆到位级）

```
Δ_B = H(X_1..X_k) − Σ_i H(X_i) ≤ 0        （链式法则：H(X,Y) = H(X) + H(Y|X) ≤ H(X) + H(Y)）
```

独立编码各字段等于丢弃字段间相关性，order-0 下**必然不优**；再叠加位拆装、k 次建表、k 次解码与重组开销，净收益必为负。

**唯一可能翻盘的机制**：整数码长粒度与表规模。Huffman 码长是整数且下界为 1 bit，当

- 某字段的真实熵 `H(field) ≲ 1 bit`（接近确定性），且
- 联合字节熵接近 8 bit（联合表里 256 个符号都得分到码字）

时，联合编码为该字段付出的实际码长可能显著高于其真实熵，而分流后用小字母表（如 16 符号）可以更贴近真实熵。这是**二阶效应**，量级通常 <1 bit/元素，且必须实测——不能用 order-0 熵差预测。

KV Cache 数据不满足前提：`H(exp) = 3.16 bit`（远大于 1），联合字节熵 7.12 bit（未接近 8）。

## 2. 实测数据

### 机制 A（BF16，两组分布）

| 负载 | plane0（尾数）H | plane1（符号+指数）H | 混合字节 H | Δ_A | 不分组估算 | 分组估算 | 增益 | zipnn 实测 |
|---|---|---|---|---|---|---|---|---|
| 合成正态 16MB | 7.9719 | 2.5471 | 6.1853 | +1.852 | 1.2936x | 1.5173x | **+17.3%** | 1.5105x |
| 真实 KV 分布 8MB | 3.8948 | 3.5434 | 4.5952 | +1.752 | 1.8203x | 2.3050x | **+26.6%** | 2.2812x |

第二组是关键反例：两平面熵只差 0.35 bit，增益反而更大（+26.6% vs +17.3%）。**"熵差大才值得分组"是错的判据，正确的是"分布差异大"。**

### 机制 B（FP8 E4M3 真实 KV Cache，8MB 样本）

**两个口径分列**（不可混算）：熵列是**全局 order-0**（整份样本一张直方图），压缩率列是**逐 chunk order-0**（每 128KB 一张表，与 zipnn 实际行为一致）。因此 `8 / H_joint = 8 / 7.1202 = 1.1236x` 是全局口径的参照值，**不等于**同行的 1.1780x；后者逐 chunk 建表，非平稳数据上更优。Δ_B 由全局熵算出（口径一致，可直接相减），压缩率增益则由逐 chunk 口径算出。

| 方案 | 各流全局熵 (bit) | Σ H | H_joint | Δ_B（全局口径） | 逐 chunk 估算压缩率 | 全局口径参照 `8/H` | 相对整字节 |
|---|---|---|---|---|---|---|---|
| 整字节单流（zipnn 现状） | 7.1202 | — | 7.1202 | — | **1.1780x** | 1.1236x | 基线 |
| 指数 / 符号+尾数 字段分流 | exp 3.1561、sm 3.9776 | 7.1337 | 7.1202 | **−0.014** | 1.1730x | 1.1214x（8/7.1337） | −0.4% |
| 高 nibble / 低 nibble 分流 | hi 3.1886、lo 3.9769 | 7.1655 | 7.1202 | **−0.045** | 1.1624x | 1.1164x（8/7.1655） | −1.3% |

两个口径给出的结论方向一致（分流均为负），量级略有差别；报告时必须写明用的是哪一个。

全量 256MB 上的端到端复现（含位打包实现与带宽）见 [paper-repro-2508.19263.md](paper-repro-2508.19263.md)：E4M3 分流方案压缩率 1.162x vs zipnn 1.172x；带宽劣化按该机该方向逐项复算为 **aarch64 压缩 −58%（164.5/390.0）、解压 −57%（284.9/659.4）；Zen5 压缩 −79%（135.6/654.2）、解压 −59%（438.8/1066.5）**，E5M2 更差（aarch64 压缩 −90%、解压 −95%）。

### 估算器精度（四组交叉校验）

逐 chunk order-0 估算恒**略乐观**（真实 Huffman 是整数码长，且每 chunk 带表与头开销）：

| 负载 | 逐 chunk 估算 | 实测 | 偏差 | 全局 order-0 参照 |
|---|---|---|---|---|
| FP8 E4M3 KV 256MB | 1.179x | 1.172x | +0.6% | 1.129x |
| FP8 E5M2 KV 256MB | 1.361x | 1.348x | +1.0% | 1.294x |
| BF16 合成正态 16MB | 1.5173x | 1.5105x | +0.5% | 1.521x |
| BF16 真实 KV 分布 8MB | 2.305x | 2.2812x | +1.0% | — |

偏差稳定在 +0.5~1.0%，因此**估算可用于方案排序与否决**（差 <1% 的两个方案视为等价，不要为此写代码）；但报告压缩率必须用实测值。

> 口径说明：合成 BF16 一行的 1.5173x 已计入 `type=0` 回退——该负载的近随机平面（H=7.97）在 64/64 个块上都压不动，zipnn 会按「流 × 块」粒度把它回退为原样存储，因此其成本按原始大小计而非熵估算。若只做纯熵估算（不计回退）会得到 1.5215x，比实测偏乐观 +0.7%；计入回退后偏差收窄到 +0.5%。真实 KV 分布那组两个平面都能压动（回退 0/64），故两种口径同值。

注意全局 order-0 参照在 FP8 上明显低于实测（1.129x vs 1.172x）——数据非平稳时逐 chunk 自适应表优于单张全局表，**不要把"实测超过全局熵"误判为实现错误**。

## 3. 复现方法

熵与估算全部可用 `zipnn-bench-protocol` 的脚本复现（该 skill 是测量工具的真源）：

```bash
# 每流熵、top-k 覆盖率、逐 chunk 估算压缩率、type=0 回退率
python3 <zipnn-bench-protocol>/scripts/prepare_data.py kv_e4m3.pt --no-slice --json p.json
python3 <zipnn-bench-protocol>/scripts/prepare_data.py kv_e5m2.pt --no-slice --json p.json

# 实测压缩率与吞吐（单核口径 + 无损门禁）
python3 <zipnn-bench-protocol>/scripts/bench_zipnn.py --data kv_e4m3.pt --cpu 0 --threads 1 -n 5
```

候选分流方案的 Δ 计算（复用同一套函数，保证与 zipnn 的分流规则一致）：

```python
import sys, numpy as np, torch
sys.path.insert(0, "<zipnn-bench-protocol>/scripts")
from prepare_data import entropy_from_counts, hist256, split_chunk

CHUNK = 256 * 1024          # FP8 用 128 * 1024

def est_ratio(u8, streams_fn, chunk=CHUNK):
    # 必须是一维：u8[i:i+chunk] 切的是第 0 维，多维张量（KV Cache 的常态形状）
    # 会让第一片吞下整份数据、其余全为空片，而块数仍按 size/chunk 递增
    assert u8.ndim == 1, f"需要一维字节数组，收到 shape={u8.shape}"
    est = 0.0
    for i in range(0, u8.size, chunk):
        ch = u8[i:i + chunk]
        for arr in streams_fn(ch):
            est += arr.size * entropy_from_counts(hist256(arr)) / 8.0
    return u8.size / est


def flat_u8(path, dtype=None):
    """.pt → 一维 uint8。checkpoint 常是 state_dict、张量常是多维，两者都要处理；
    reshape(-1) 必须在 view 之前，否则 view(uint8) 不展平、[:N] 会切到第 0 维。"""
    obj = torch.load(path, map_location="cpu", weights_only=True)
    if isinstance(obj, dict):
        obj = torch.cat([v.reshape(-1) for v in obj.values()
                         if torch.is_tensor(v) and v.is_floating_point()])
    elif not torch.is_tensor(obj):
        raise SystemExit(f"不支持的 .pt 内容类型：{type(obj).__name__}")
    t = obj.reshape(-1).to(dtype) if dtype else obj.reshape(-1)
    return t.contiguous().view(torch.uint8).numpy()


# 机制 A：平面分组 vs 不分组（BF16）
b = flat_u8("kv.pt", torch.bfloat16)
print("unsplit", est_ratio(b, lambda ch: [ch]))
print("split  ", est_ratio(b, lambda ch: split_chunk(ch, 2, 1, 2)))

# 机制 B：字段分流 vs 整字节（FP8 E4M3）
u = flat_u8("kv_e4m3.pt")
print("byte   ", est_ratio(u, lambda ch: [ch], 128 * 1024))
print("exp/sm ", est_ratio(u, lambda ch: [((ch >> 3) & 0xF).astype(np.uint8),
                                          ((ch & 0x80) | (ch & 0x7)).astype(np.uint8)],
                           128 * 1024))
```

`split_chunk(b, num_buf, bit_reorder, elem)` 复刻 C 侧的位重排与平面分流，因此机制 A 的估算与 HUF 的实际输入一致；机制 B 的字段抽取需按目标 dtype 的位布局自行写出（E4M3：`[sign:1][exp:4][mant:3]`；E5M2：`[sign:1][exp:5][mant:2]`）。

## 4. 判据使用顺序（最省事的否决路径）

1. **先看元素宽度**：`w = 1` → 机制 B，默认否决一切子字节分流，除非有 §1 的二阶效应前提；
2. **算 `Δ_A`**：`w ≥ 2` 时确认现有分组已启用（zipnn 的 `num_buf` 已是 2/4），并检查位重排是否把符号位集中——这是唯一还能放大 `Δ_A` 的旋钮；
3. **算候选方案的 `Δ`**：`|Δ| < 0.1 bit/元素` → 视为等价，否决（估算器本身有 +0.5~1.0% 偏差，小于该量级的差异不可分辨）；
4. **只有 `Δ` 显著为正且字节对齐**时才进入实现，并按 `zipnn-bench-protocol` 的门禁验证（压缩率 + 逐字节往返 + 吞吐 + 噪声带）；
5. **想突破 order-0 极限**（例如 FP8 的 1.17x）时，方向不是重排字段，而是：换更低熵 dtype、上 order-1/上下文建模、或换 codec（FSE/算术编码/rANS）——这些都会改变输出位流，属格式演进，需单独立项。

## 5. 适用边界

- 全部结论基于 **order-0 熵与字节级 Huffman**。换 FSE（tANS）、算术编码或 rANS 时，机制 B 的"必然不优"仍成立（链式法则与编码器无关），但机制 A 的增益幅度会变（不同编码器对表规模与符号概率粒度的敏感度不同）。
- 熵估算假设 chunk 内平稳。若数据有长程结构（如按层/按 head 排列的 KV Cache），更小的 chunk 或按语义分段会改变结论——用 `prepare_data.py` 在不同 `--threshold`/chunk 假设下复算。
- 合成正态数据只用于验证估算器与链路（其绝对压缩率与真实负载差 1.5 倍以上：1.51x vs 2.28x），**不得用于选型结论**。
