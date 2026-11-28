# CPython C-API 与跨架构可移植性陷阱

> 这些不是 ZipNN 独有的问题，而是"Python 包 + C 扩展 + 跨架构"这一组合的高发缺陷。
> 每一项都曾在真实优化流程中造成过错误归因，因此单列成册。

## 1. `PyMethodDef` 数组缺哨兵：aarch64 段错误、x86 侥幸不暴露

### 现象

`import zipnn_core` 在 aarch64 上直接段错误，同一份源码在 x86_64 上正常。

### 根因

```c
/* 缺陷形态：只有 2 个方法，没有终止哨兵 */
static PyMethodDef SplitMethods[] = {
    {"zipnn_core",   py_zipnn_core,   METH_VARARGS, "..."},
    {"combine_dtype", py_combine_dtype, METH_VARARGS, "..."},
};
```

CPython 要求 `PyMethodDef` 数组以 `{NULL, NULL, 0, NULL}` 结尾，靠它判定数组边界。而 C 标准里**不存在隐式哨兵**：按 C11 6.7.9p22，未知大小数组的长度由"显式初始化项的最大下标"决定，编译器不会为 `{a, b}` 追加第三个零元素（可用 `_Static_assert(sizeof(SplitMethods) == 2 * sizeof(PyMethodDef), "")` 验证，GCC 行为符合标准）。

于是 `PyModule_Create` 越界读到紧随其后的 `splitmodule` 对象，把它的 `ob_refcnt = 1` 当作 `ml_name` 指针解引用 → 段错误。**x86 上因 `.data` 段相邻布局恰好读到零字节而未暴露**——这是纯粹的布局运气，不是代码正确。

### 修复

```c
static PyMethodDef SplitMethods[] = {
    {"zipnn_core",    py_zipnn_core,    METH_VARARGS, "..."},
    {"combine_dtype", py_combine_dtype, METH_VARARGS, "..."},
    {NULL, NULL, 0, NULL},          /* 必需 */
};
```

（`PyModuleDef` 的字段补齐不是必需的——结构体缺少的成员按标准必补零——但显式写全可避免同类问题。）

### 可迁移纪律

1. **跨架构移植时"在 x86 上能跑"不构成正确性证据**。数组哨兵、越界读、未初始化填充、`.data`/`.bss` 相邻布局都是 arch 敏感缺陷高发区。
2. 段错误出现在 **import 阶段**（而非调用阶段）时，优先怀疑模块/方法表定义，不要先怀疑业务函数。
3. 用 `_Static_assert(sizeof(...))` 把"数组长度符合预期"变成编译期断言，比事后调试便宜得多。
4. 该缺陷会伪装成别的 bug：本仓库曾出现哨兵修复被环境还原后，解压报"流内容 16 字节错位"的假象——重新应用修复并重编后现象消失。**遇到无法解释的数据错位，先确认二进制与源码一致（见第 4 节）。**

## 2. 零拷贝返回缓冲的所有权

ZipNN 的 C 扩展用两种方式把结果直接交给 Python，避免额外 memcpy：

| 场景 | 调用 | 位置 | 所有权 |
|---|---|---|---|
| 压缩返回 | `PyBytes_FromStringAndSize(NULL, resBufSize)` 后原地写 | `csrc/zipnn_core.c:587`（上游 v0.5.4 为 `:567`） | **Python** |
| 解压返回 | `PyByteArray_FromStringAndSize(NULL, origSize)` 后原地写 | `csrc/zipnn_core.c:1051`（上游 v0.5.4 为 `:1024`） | **Python** |

行号基准与完整换算表见 [architecture-map.md](architecture-map.md) 文首。

传 `NULL` 表示"只分配、内容由我随后填"，返回的对象由 Python GC 管理。因此：

- C 侧**任何**直写优化（如杠杆 2 的 `HUF_decompress` 直写 `resultBuf`）都不得对该指针调 `free`；
- 需要区分"自己 malloc 的中间缓冲"与"Python 拥有的结果缓冲"时，用显式标记（本仓库为 `freeDeCompressedDataPtr[]`），不要靠指针对象比较或位置推断；
- 错误路径（`HUF_isError`、`pthread_exit`）最容易漏判标记——每条提前退出路径都要过一遍所有权清单。

## 3. 命名空间包遮蔽：基准测的到底是哪份代码

在仓库根目录运行基准脚本时，cwd 下的 `zipnn/` 源码目录会**遮蔽**已安装的 `zipnn` 包；而 C 扩展 `zipnn_core` 只存在于安装/编译产物中。结果有两种典型故障：

- `import zipnn` 拿到源码目录，但 `zipnn_core` 找不到或拿到旧 `.so`；
- 改了 C 代码、重编了，但基准跑的是另一份产物，收益"测不出来"。

纪律：

```bash
python3 -c "import zipnn, zipnn_core; print(zipnn.__file__); print(zipnn_core.__file__)"
```

**每次基线与每轮 A/B 之前都核对这两条路径**，并把结果记进测量记录。需要时在包目录内运行脚本，或显式设置 `PYTHONPATH`，不要依赖 cwd 的巧合。

## 4. 构建产物新鲜度：假 bug 的头号来源

优化验证前必须确认"正在测的二进制 == 当前源码"：

1. 记录 `.so` 的 mtime 与 `csrc/*.c` 的 mtime，前者必须晚于后者；
2. `pip install -e .` 失败或被中断后，旧产物可能仍在原位并可正常 import；
3. 环境还原/checkout/清理脚本可能把已修复的源文件回退到上游形态（本仓库真实发生过，见第 1 节）；
4. 跨机复测时**不要传输编译产物**（`.so` 与架构绑定），在目标机重新编译。

判据：任何"无法用代码解释"的现象（数据错位、收益消失、行为回退），先做产物新鲜度核对，再做代码归因。

## 5. 内存泄漏与 free 配对

直写/惰性化类优化改动的正是 malloc/free 配对关系，因此**每次改动后必须跑泄漏检测**，而不是只在功能测试通过后就收尾：

```bash
python3 tests/test_memory_leak.py --iterations 200     # 观察 memory ratio 与后半段波动
```

配套纪律：

- 输入侧 `Py_buffer` 用完必须 `PyBuffer_Release`（上游曾有此泄漏）；
- 每 chunk 的中间缓冲在"压缩无收益"分支会被转交给输出数组，转交后原指针不得再 free；
- 泄漏的表现常常不是崩溃，而是长迭代下吞吐缓慢下降——**多轮基准里逐轮变慢就是泄漏信号**，不要当成噪声。

## 6. 小载荷固定成本的分解方法

吞吐口径会把固定成本摊薄到不可见；小批量场景必须单独分解。可迁移的四步法（ZipNN FP8 4KB 级解压实测见 [hotspot-attribution.md](hotspot-attribution.md) 第 4 节）：

1. **热态端到端 p50/p90**：每迭代 `perf_counter_ns`，流常驻 L1/L2，取分位数而非均值；
2. **分层剥离**：绕过上层直接调 C 入口（如 `zipnn_core.combine_dtype`），差值即上层成本；
3. **尺寸扫描 + 线性拟合**：`latency = fixed + slope × size`，`fixed` 里就是线程创建/调用边界/分配，`slope` 才是内核效率（实测 1417 ns/KB）；
4. **缓存态阶梯**：热态 / input-cold（数 MB 冲刷 → 输入落 L3）/ all-cold（数十 MB 冲刷 → 落 DRAM），三档差值给出访存敏感度上界。

判据：若 `fixed` 中线程机制（pthread create+join）占比接近一半，则**去线程化/线程池/批量合并**的优先级高于任何内核优化。
