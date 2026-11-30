# 已验证杠杆：代码骨架、启用门与所有权不变量

> 两项杠杆均在 `csrc/zipnn_core.c` 内，作用方向不重叠（杠杆 1 只在压缩路径、杠杆 2 只在解压路径），
> 因此同批实施后可按方向分别归因，无需单独回退实验。
> 收益数字为 aarch64 鲲鹏单物理核、`threads=1`、256MB FP8 KV Cache 张量口径，**必须在目标机重测**。

---

## 杠杆 1：FP8 恒等 split 惰性化（压缩侧，`special-case-optimization`）

### 机制

`numBuf == 1 && bytes_mode == 10`（FP8 路径）下，`split_bytearray_dtype8` 做的是 `malloc(len)` + 逐字节**原样复制**——没有任何重排、没有位变换。这份拷贝的唯一消费者是紧随其后的 `HUF_compress`，而 `HUF_compress` 只需要一个 `const void *src`。因此整份 malloc + memcpy 是纯冗余，可让编码器直接读原始 bytearray。

每 chunk 省下：1 次 `malloc(len)` + 1 次全量字节拷贝 + 1 次 `free`。

### 启用门（三重）

| 门 | 条件 | 不满足时 |
|---|---|---|
| 流数 | `thread_data->numBuf == 1` | 走原 `split_bytearray_dtype8/16/32` 路径 |
| 模式语义 | `thread_data->bytes_mode == 10`（恒等） | 真实分组模式（如 220）必须拷贝，走原路径 |
| 缓冲所有权 | 惰性路径下 `buffers[chunk][0] = NULL` 作为"未分配"哨兵 | 所有 free 点必须先判 NULL |

### 代码骨架

```c
/* --- split 阶段：恒等模式不分配、不拷贝 --- */
if (thread_data->numBuf == 1) {
  if (thread_data->bytes_mode == 10) {
    thread_data->buffers[current_chunk][0] = NULL;              /* 哨兵：未分配 */
    thread_data->unCompChunksSize[current_chunk][0] = curOrigChunkSize;
  } else if (split_bytearray_dtype8(thread_data->data->buf + offset,
                                    curOrigChunkSize,
                                    thread_data->buffers[current_chunk],
                                    thread_data->unCompChunksSize[current_chunk],
                                    thread_data->bytes_mode) != 0) {
    pthread_exit((void *)-1);
  }
}

/* --- 编码阶段：源指针回退到原始 bytearray --- */
uint8_t *src = thread_data->buffers[current_chunk][b];
if (src == NULL) {
  src = (uint8_t *)thread_data->data->buf + offset;   /* 惰性路径：直读输入 */
}
if (src != NULL) {
  size_t uncompSize = thread_data->unCompChunksSize[current_chunk][b];

  /* 压缩长度必须写回 compChunksSize：下游按它切分块边界，
     只在 type=0 分支记录 uncompSize 会让压缩块的长度丢失 */
  thread_data->compChunksSize[b][current_chunk] =
      HUF_compress(thread_data->compressedData[b][current_chunk],
                   thread_data->origChunkSize, src, uncompSize);

  if (thread_data->compChunksSize[b][current_chunk] != 0 &&
      thread_data->compChunksSize[b][current_chunk] <
          uncompSize * thread_data->compThreshold) {
    /* type = 1：保留压缩输出，释放 split 缓冲（惰性路径下为 NULL，必须判空） */
    thread_data->compChunksType[b][current_chunk] = 1;
    if (thread_data->buffers[current_chunk][b] != NULL) {
      free(thread_data->buffers[current_chunk][b]);
      thread_data->buffers[current_chunk][b] = NULL;   /* free 后必须置 NULL */
    }
  } else {
    /* type = 0：保留原始数据 */
    thread_data->compChunksSize[b][current_chunk] = uncompSize;
    thread_data->compChunksType[b][current_chunk] = 0;
    if (thread_data->buffers[current_chunk][b] != NULL) {
      free(thread_data->compressedData[b][current_chunk]);
      thread_data->compressedData[b][current_chunk] = thread_data->buffers[current_chunk][b];
      /* 所有权已移交 compressedData，由它独占；split 缓冲不再单独 free。
         必须置 NULL，否则 NULL 哨兵失效，错误路径会二次 free 同一块内存 */
      thread_data->buffers[current_chunk][b] = NULL;
    } else {
      /* 关键：惰性路径下必须把原始数据拷进"预分配的 compressedData"，
         以维持「compressedData 恒为 malloc 所有」这一不变量 ——
         copy_compressed_data_interleaved() 会对每个 compressedData 调 free() */
      memcpy(thread_data->compressedData[b][current_chunk], src, uncompSize);
    }
  }
}
```

### 不变量清单（漏一条就是随机崩溃或泄漏）

1. **`buffers[chunk][b] == NULL` 是"未分配"哨兵**：所有 `free(buffers[...])` 点必须先判空。
2. **任何 `free` 或所有权移交之后必须立即把 `buffers` 指针置 NULL**——NULL 哨兵是唯一判据。这不是防御性写法：`py_zipnn_core` 的错误路径在 `pthread_join` **之后**仍可达（`csrc/zipnn_core.c:537-544` 的 `cleanup_threads` → `:661-674` 的 `compression_error`，以及 `:589`/`:599`），而该路径会对每个非 NULL 的 `buffers[c][b]` 再 free 一次。worker 在 `type=1` 分支 free 后不置 NULL，就是一条**可达的 double free**（正常路径的 `:614-617` 那句 free 被注释掉了，所以只在错误路径暴露）。
3. **`compressedData` 恒为 malloc 所有**：下游 `copy_compressed_data_interleaved`（`:56`）无条件 free 它。惰性路径的 `type=0` 分支因此**必须**做一次 memcpy 进预分配缓冲——这里省不掉，但只在"压缩无收益"的 chunk 上发生，且省掉的是压缩成功路径上的全量拷贝。
4. **`compChunksSize` 在两个分支都必须写**：`type=1` 写 `HUF_compress` 的返回值，`type=0` 写 `uncompSize`。漏写前者会让下游按错误长度切块边界。
5. **`src` 回退只在 `numBuf == 1` 成立**：多流路径的 `offset` 语义与单流不同，不得复用该回退。
6. **阈值判定与 `compChunksType` 语义未变**：输出位流逐字节一致。
7. **验证输入必须同时包含 `type=1` 与 `type=0` 的 chunk**：只测"全部压缩成功"的数据不会走到 `type=0` 分支，块边界与所有权移交的错误都测不出来。用 `zipnn-bench-protocol` 的 `prepare_data.py` 先看回退率，回退率为 0 时需构造高熵片段（如混入一段随机字节）强制产生 `type=0` 块。

### 实测收益（aarch64 单核，256MB，压缩率不变）

| dtype | 基线压缩 | 优化后（3 轮） | 增益 | 压缩率 |
|---|---|---|---|---|
| E4M3 | 407.2 MB/s | 492.2 / 498.5 / 501.7 | **+21~23%** | 1.172x（不变） |
| E5M2 | 453.8 MB/s | 508.8 / 505.9 / 511.0 | **+11~13%** | 1.348x（不变） |

---

## 杠杆 2：解码直写结果缓冲（解压侧，`operation-fusion`）

### 机制

`numBuf == 1` 时原实现是两步：`HUF_decompress` 写入 `malloc(decomp_length)` 的中间缓冲 → combine 阶段 `memcpy` 到 `resultBuf + origChunkSize * chunk`。单流情况下"重组"就是原样搬运，两步可融合为一步：让 `HUF_decompress` 直接写最终位置。

每 chunk 省下：1 次 `malloc` + 1 次全 chunk `memcpy` + 1 次 `free`；同时消除中间缓冲的缓存污染。

### 启用门

| 门 | 条件 | 不满足时 |
|---|---|---|
| 流数 | `data->numBuf == 1` | `numBuf == 2/4` 需要真实的字节交织重组（`combine_buffers_dtype16/32`），不可直写 |
| chunk 类型 | `compChunksType == 1`（Huffman 压缩）才可直写 | `type == 0` 的原样块指向压缩流、不进入解码分支，但 **combine 阶段仍必须把它拷进结果槽位**（见不变量 4） |
| 目标缓冲 | `resultBuf` 来自 `PyByteArray_FromStringAndSize(NULL, origSize)`，**归 Python 所有** | C 侧不得 free |

### 代码骨架

```c
uint8_t *combinePtr = data->resultBuf + data->origChunkSize * current_chunk;

for (uint32_t b = 0; b < data->numBuf; b++) {
  if (data->compChunksType[b * data->chunk_id + current_chunk] == 0) {
    /* type == 0：原样块。指针指向压缩流内部，并没有写入 combinePtr，
       因此 combine 阶段仍必须把它拷进结果槽位（见下）*/
    freeDeCompressedDataPtr[b] = 0;
    data->deCompressedDataPtr[b][current_chunk] =
        data->ptrCompressData[b] +
        data->compCumulativeChunksPos[b * (data->chunk_id + 1) + current_chunk];
    continue;
  }

  /* type == 1：Huffman 压缩块 */
  size_t decomp_length = data->decompLen[current_chunk * data->numBuf + b];

  if (data->numBuf == 1) {
    data->deCompressedDataPtr[b][current_chunk] = combinePtr;  /* 直写最终位置 */
    freeDeCompressedDataPtr[b] = 0;                            /* 关键：不拥有 */
  } else {
    data->deCompressedDataPtr[b][current_chunk] = malloc(decomp_length);
    freeDeCompressedDataPtr[b] = 1;
    if (!data->deCompressedDataPtr[b][current_chunk]) pthread_exit((void *)-1);
  }

  size_t decompressedSize =
      HUF_decompress(data->deCompressedDataPtr[b][current_chunk], decomp_length,
                     (void *)(data->ptrCompressData[b] + /* 累计偏移 */ pos),
                     data->compChunksLen[b * data->chunk_id + current_chunk]);
  if (HUF_isError(decompressedSize)) {
    if (freeDeCompressedDataPtr[b] == 1) {          /* 只 free 自己分配的 */
      free(data->deCompressedDataPtr[b][current_chunk]);
    }
    pthread_exit((void *)-1);
  }
}

/* combine 阶段：单流只对"已直写"的块跳过，原样块仍要拷贝 */
if (data->numBuf == 1) {
  if (data->compChunksType[current_chunk] == 0) {
    /* type == 0：deCompressedDataPtr 指向压缩流，必须拷进结果槽位，
       否则这段输出保留 PyByteArray 的初始零字节 → 静默数据损坏 */
    memcpy(combinePtr, data->deCompressedDataPtr[0][current_chunk],
           data->decompLen[current_chunk * data->numBuf]);
  }
  /* type == 1：已直接写入 combinePtr，无需重组 */
} else if (data->numBuf == 2) {
  combine_buffers_dtype16(...);
} else {
  combine_buffers_dtype32(...);
}
```

### 不变量清单

1. **`freeDeCompressedDataPtr[b] = 0`**：该标记是唯一的"我拥有这块内存"凭证；漏改会 free 掉 Python 的 bytearray → 立即或延迟崩溃。
2. **错误路径按标记 free**：`HUF_isError` 分支必须判 `freeDeCompressedDataPtr[b] == 1`，不能无条件 free。
3. **`combinePtr` 提前到循环外计算**：`resultBuf + origChunkSize * current_chunk`，与 combine 阶段原公式一致；动态认领模型下 `current_chunk` 每轮变化，必须在认领后重算。
4. **直写只对 `type == 1` 成立；`type == 0` 必须保留拷贝**。融合前的原实现对所有 `numBuf == 1` 的块都做一次 `memcpy(combinePtr, deCompressedDataPtr[0][chunk], len)`，因此原样块也被正确搬运；把 combine 整体改成 no-op 会让 `type == 0` 的块**没有任何字节写入结果缓冲**，输出保留 `PyByteArray_FromStringAndSize(NULL, n)` 的初始零字节 → 静默数据损坏。跳过重组的条件是"该块已写入目标"，不是"该路径是单流"。
5. **`numBuf == 2/4` 路径完全不变**：融合只对单流成立。
6. **`decomp_length` 与 `origChunkSize` 的一致性**：直写要求解码输出长度不超过 chunk 槽位；末块（`origChunkSize` 大于剩余数据）需确认 `decompLen` 已是真实长度。
7. **验证输入必须同时包含 `type=1` 与 `type=0` 的块**：`type=0` 只在"压缩无收益"时出现。本轮 FP8 KV Cache 数据的估算回退率为 0%（见 `zipnn-bench-protocol` 的 `prepare_data.py`），所以无损校验全过而缺陷未暴露——**回退率为 0 的数据集不能用来验证这条路径**。需混入高熵片段（如一段随机字节）强制产生 `type=0` 块后再做逐字节往返校验。

> 已验证杠杆的上游提交（`1e34222`）在 combine 阶段对 `numBuf == 1` 直接写成 no-op，未区分 `type`，因此带有上述第 4 条描述的**潜在数据损坏**；因该数据集回退率为 0 而未被触发。照抄骨架前请先核对目标分支这一点。

### 实测收益（aarch64 单核，256MB，压缩率不变）

| dtype | 基线解压（均 / 峰） | 优化后（3 轮） | 对均值基线 | 对峰值基线 | 可判定性 |
|---|---|---|---|---|---|
| E4M3 | 590.9 / 595.2 MB/s | 714.6 / 710.4 / 716.4 | **+20~21%** | +19~20% | 超噪声带，可判定 |
| E5M2 | 804.5 / 810.4 MB/s | 864.0 / 862.2 / 858.2 | **+7%** | +6~7% | **接近该机噪声带，需同轮交错 A/B 或低噪声机复核** |

> 诚实标注：优化后 3 轮自身离散度 <1.5%（E4M3 压缩 492.2~501.7、解压 710.4~716.4），但基线来自另一次运行；aarch64 单核历史波动在 BF16 CLI 口径下可达 ±15%（x86 服务器 ±0.1~0.3%）。因此 ≤7% 级别的收益在该机上**不可与噪声区分**，只能记为"方向正确、量级待复核"。增益必须写明基线口径（均值还是峰值），否则同一批数据可以差出一个百分点量级。

---

## 两项杠杆的共性模式（可迁移到其他分块压缩库）

| 模式 | 判据 | 动作 | 门禁 |
|---|---|---|---|
| 恒等变换惰性化 | split/copy 函数在某模式下输出 == 输入 | 置 NULL 哨兵 + 消费者源指针回退 | 模式门 + 所有 free 点判空 + 下游所有权不变量 |
| 解码直写最终缓冲 | 单流且"重组"退化为原样搬运 | 目标指针改为结果缓冲槽位 | 流数门 + 所有权标记 + 错误路径条件 free |
| 分配消除 | 每 chunk 一次 malloc/free 且生命周期不跨调用 | 复用调用方持有的缓冲或直写 | 线程安全（每 worker 独立槽位）+ NULL 回退 |

三者共同的验证要求：**压缩率不变 + 往返逐字节一致 + 全量测试通过 + 零新增告警**（`-Wall -Wextra` 已在 `setup.py` 打开）。
