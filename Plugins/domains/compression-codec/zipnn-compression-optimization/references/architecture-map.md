# ZipNN 架构与代码路径速查

> **行号基准**：本文行号取自 **v0.5.4 + 本 Skill 两项已验证杠杆的优化分支**，不是上游 v0.5.4。
> 两个优化提交只改 `csrc/zipnn_core.c`，因此该文件的偏移分两段恒定：
> `compression_worker` 内改动之后 **+20 行**（+37/−17），`decompression_chunk_worker` 内改动之后再 **+7 行**（+18/−11，累计 +27）。
> `zipnn/zipnn.py`、`csrc/data_manipulation_dtype*.c`、`csrc/zipnn_core_module.c` 与 `zipnn_core.c` 低段（`:56`/`:110`/`:280`/`:283-292`）未受影响，行号与 v0.5.4 一致。
>
> 若你用的是上游 v0.5.4，`zipnn_core.c` 高段锚点按下表换算：
>
> | 锚点 | 本文（优化分支） | 上游 v0.5.4 | 偏移 |
> |---|---|---|---|
> | `py_zipnn_core` | `:407` | `:387` | +20 |
> | `PyBytes_FromStringAndSize` | `:587` | `:567` | +20 |
> | `decompression_chunk_worker` | `:779` | `:759` | +20 |
> | 解压动态认领块 | `:782-790` | `:762-770` | +20 |
> | `py_combine_dtype` | `:899` | `:872` | +27 |
> | 压缩流布局解析段 | `:945-1024` | 约 `:918-997`（`compCumulativeChunksPos` 在 `:929`/`:957`） | +27 |
> | `PyByteArray_FromStringAndSize` | `:1051` | `:1024` | +27 |
>
> 行号随版本漂移，定位时以函数名与调用关系为准，行号仅作起点；优化前必须自行核对当前分支的实际行号与分派条件。

## 四层结构

| 层 | 位置 | 职责 | 优化可达性 |
|---|---|---|---|
| Python 分派层 | `zipnn/zipnn.py` | dtype 识别 → `num_buf`/`byte_reorder`/`bit_reorder` 决策、header 读写、chunk 尺寸约束、张量 view 还原 | 高（口径与协议变更在此，但改 header 布局 = 格式变更） |
| C 扩展 worker 层 | `csrc/zipnn_core.c` | pthread 分块压缩/解压、Huffman 调用、阈值判定、交织拷贝、零拷贝返回 Python 缓冲 | **最高**（本 Skill 两个已验证杠杆都在此层） |
| dtype 分组层 | `csrc/data_manipulation_dtype16.c`、`csrc/data_manipulation_dtype32.c` | 字节分组（split）、位重排（reorder/revert）、重组（combine） | 中（恒等拷贝可消除，真实分组不可省） |
| vendored 熵内核 | `include/FiniteStateEntropy/lib/{huf,fse,entropy_common,hist}_*.c` | `HUF_compress`/`HUF_decompress`/`HUF_isError`、CTable/DTable、直方图 | 受限（第三方代码，需先确认可合入边界） |

`include/zstd/` 是 vendored 但**不参与 C 扩展编译**（Python 侧 zstd 方法走 pip 的 `zstandard` 包）；C 扩展实际编译源见 `setup.py` 的 `sources=[...]`：4 个 `csrc/*.c` + 6 个 FSE 库文件，`-O3 -Wall -Wextra`。

## 关键代码路径

| 想要 | 看哪里 |
|---|---|
| 压缩入口与配置 | `zipnn/zipnn.py:560`（`compress`） |
| dtype → 分组参数决策 | `zipnn/zipnn.py:748`（`compress_torch_numpy_byte`，浮点分派在 `:788-816`） |
| FP8 chunk 上限约束 | `zipnn/zipnn.py:721`（`min(128*1024, compression_chunk)`，Huffman 缓冲限制） |
| header 读写 | `zipnn/zipnn.py:330`（`_update_header_dtype`）、`:355`（`_update_header`）、`:396`（`_retrieve_header`） |
| 解压入口 / 二进制解压 | `zipnn/zipnn.py:928`（`decompress`）、`:1072`（`decompress_bin`） |
| HF / safetensors 插件 | `zipnn/zipnn.py:1221`（`zipnn_hf`）、`:1592`（`SafeOpen`）、`:1638`（`zipnn_safetensors`） |
| 多线程分块压缩 | `csrc/zipnn_core.c:280`（`compression_worker`）、`:407`（`py_zipnn_core` 入口与建线程） |
| 多线程分块解压 | `csrc/zipnn_core.c:779`（`decompression_chunk_worker`）、`:899`（`py_combine_dtype` 入口） |
| 压缩结果交织拷贝 | `csrc/zipnn_core.c:56`（`copy_compressed_data_interleaved`）、`:110`（`prepare_python_return_buffer`） |
| 字节分组 / 位重排 | `csrc/data_manipulation_dtype16.c:33`（`split_bytearray_dtype8`）、`:64`（`split_bytearray_dtype16`）、`:167`（`combine_buffers_dtype16`）；`csrc/data_manipulation_dtype32.c:219`（`split_bytearray_dtype32`）、`:78`（`handle_split_mode_220`）、`:391`（`combine_buffers_dtype32`） |
| CPython 模块定义 | `csrc/zipnn_core_module.c`（`SplitMethods[]` + `splitmodule`） |

## dtype 分派表（`compress_torch_numpy_byte`）

| dtype | `num_buf` | `byte_reorder` | `bit_reorder` | C 侧 split | 备注 |
|---|---|---|---|---|---|
| FP8 E4M3FN / E5M2 | **1** | 10 | 1 | `split_bytearray_dtype8` | 恒等拷贝（可惰性化）；张量先 `view(torch.uint8)`；chunk ≤128KB |
| BFLOAT16 | 2 | 10 | 1 | `split_bytearray_dtype16` | torch 输入先 `view(torch.uint16)` |
| FLOAT16 / HALF | 2 | 10 | 0 | `split_bytearray_dtype16` | 与 BF16 共用路径，仅 `bit_reorder` 不同 |
| FLOAT32 | 4 | 220 | 1 | `split_bytearray_dtype32` → `handle_split_mode_220` | 4 流分组，解压侧伴生 `revert_all_floats_dtype32` |
| uint32 + numpy | — | — | — | — | 当前被显式 `raise`（上游未实现），不要在此投入 |

`num_buf` 决定 C 侧一切分支：`1` = 单字节流（FP8）、`2` = 双流（16-bit）、`4` = 四流（32-bit）。**任何特例快路径的启用门都应建立在 `numBuf` 与 `bytes_mode` 上，而不是 dtype 名字**——C 侧看不到 torch dtype。

## 线程模型

- 纯 pthread，**动态认领**：共享 `next_chunk` 计数器 + `next_chunk_mutex`，每个 worker 循环取 chunk id 直到耗尽（压缩 `:283-292`、解压 `:782-790`）。不是静态均分，因此单 chunk 耗时不均不会造成尾部空转，但也意味着**无法按 chunk 做确定性归属分析**。
- 一次压缩调用有三个线程阶段：compression workers → `copy_compressed_data_interleaved` 拷贝 workers → join。
- `threads=1` 仍然创建并 join 线程：小载荷下 pthread create+join 独立微基准 ≈13.1 µs，占 4KB 级解压 27.7 µs 热态时延的 ≈47%，是最大单项（分解口径见 `hotspot-attribution.md` §4）。
- 输出零拷贝：压缩用 `PyBytes_FromStringAndSize(NULL, resBufSize)` 预分配后原地写（`:587-591`），解压用 `PyByteArray_FromStringAndSize`（`:1051-1055`，上游 v0.5.4 为 `:1024`）。**这两个缓冲归 Python 所有，C 侧任何直写优化都不得 free 它们。**

## 压缩流布局

```
[header (Python 侧, 含 byte_reorder/bit_reorder/dtype_code/log2(chunk))]
[chunk types: 每 chunk 每流 1 字节, 1=Huffman 压缩 / 0=原始]
[cumulative sizes: 各流各 chunk 的累计偏移]
[data]
```

`py_combine_dtype`（`:945-1024`）按该布局解析并计算 `compCumulativeChunksPos`。改动布局即格式变更，需 header 版本演进，不得混入性能提交。

## 阈值判定（决定输出位流，慎改）

`compression_worker` 中 `HUF_compress` 返回后：

```c
if (compSize != 0 && compSize < uncompSize * compThreshold) → type = 1（保留压缩输出）
else                                                       → type = 0（保留原始数据）
```

该判定直接决定输出字节，属于格式语义；性能优化只能改"如何得到这两个缓冲"，不能改判定本身。
