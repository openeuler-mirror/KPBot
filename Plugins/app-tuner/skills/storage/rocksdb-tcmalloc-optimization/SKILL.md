---
name: rocksdb-tcmalloc-optimization
description: 当瓶颈定位到 malloc/free 内存分配热点时使用。通过 LD_PRELOAD 动态加载 tcmalloc 替换 glibc malloc，消除多线程 arena 锁竞争。输出加载验证、A/B 性能数据与回退方法。
license: MulanPSL-2.0
compatibility: Linux aarch64/x86_64, requires gperftools-libs (distro) or gperftools source build.
metadata:
  skill_type: optimization
  category: tuning
  domain: rocksdb
  activation_mode: active
  side_effect_free: "false"
  version: "1.0.0"
---

# RocksDB Tcmalloc 分配器优化

## 现场特征

**问题**：RocksDB 多线程负载下，火焰图观察到 `malloc`/`free`/`_int_malloc`/`_int_free`/`arena_get` 等内存分配相关符号，glibc per-thread arena 锁竞争导致分配路径开销大。

**环境**：RocksDB 6.26.1，YCSB 5 线程，glibc 2.34+，aarch64 Linux。

**可观察现象**：
1. 火焰图 `malloc`/`free` 及 glibc 内部分配符号出现为热点
2. 增加线程数不提升吞吐（分配锁竞争限制扩展性）
3. `perf record` 中 `__libc_malloc` 调用栈含 `arena_get`/`_int_malloc`

## 判断依据

**识别到 malloc/free 热点即说明 tcmalloc 值得尝试**。热点占比阈值不做硬性规定——不同负载、线程数、分配尺寸下占比差异很大，设定固定阈值会误导判断。

判据：
- 火焰图中 malloc/free 相关符号可观察到（不是"是否有 ≥ X%"，而是"是否出现在热点列表中"）
- 负载是多线程（threads ≥ 2），单线程无 arena 锁竞争
- 尚未使用其他预加载分配器（jemalloc/mimalloc 互斥）

反例（不应使用）：
- 单线程负载（无锁竞争，tcmalloc 无优势）
- 热点在 Java 堆分配（JVM 自身管理，LD_PRELOAD 不影响）
- 热点在 RocksDB block cache 内部分配（有自己的 allocator，不走 malloc）

## 处置动作

### 1. 安装 tcmalloc

**分支 A：发行版包**（推荐，openEuler 自带）

```bash
dnf install -y gperftools-libs
TCMALLOC_LIB=/usr/lib64/libtcmalloc_and_profiler.so.4
```

**分支 B：源码构建**（需固定版本时）

```bash
dnf install -y autoconf automake libtool
git clone https://github.com/gperftools/gperftools && cd gperftools
git checkout gperftools-2.9.1  # 固定 tag，禁止 master HEAD
./autogen.sh && ./configure --prefix=/opt/gperftools-2.9.1
make -j64 && make install
TCMALLOC_LIB=/opt/gperftools-2.9.1/lib/libtcmalloc.so
# 注意：此路径仅在当前 shell 有效
# 持久使用：写入 ~/.bashrc 或调用脚本时显式传入 TCMALLOC_LIB 环境变量
# check_tcmalloc.sh 会按 TCMALLOC_LIB、/usr/lib64、/opt/gperftools 顺序查找
```

**安装后必须确认库文件真实存在**：

```bash
[ -r "$TCMALLOC_LIB" ] || { echo "ERROR: lib not readable" >&2; exit 1; }
```

### 2. 应用 LD_PRELOAD

```bash
export LD_PRELOAD=$TCMALLOC_LIB
# 然后正常启动 YCSB 或 db_bench
```

**注意**：
- `LD_PRELOAD` 影响目标进程及全部子进程
- 与其他预加载分配器（jemalloc、mimalloc）**互斥**——同时预加载多个分配器会导致段错误
- 对 YCSB（Java+JNI）：tcmalloc 影响 JNI 层 native 分配，**不影响** Java 堆（由 JVM 自身管理）

### 3. 生效验证

```bash
YCSB_PID=$(pgrep -f "ycsb" | head -1)
grep -c tcmalloc /proc/$YCSB_PID/maps  # ≥ 1 才生效
```

### 4. A/B 性能验证

用 `rocksdb-test-baseline` 同口径跑两轮（对照组 unset LD_PRELOAD，实验组 export LD_PRELOAD）。

## 实测效果

### 微基准（8 线程，128B 分配）

| 分配器 | 耗时 | 吞吐/线程 |
|---|---|---|
| glibc 2.34 | 0.043s | 23.2M allocs/s |
| tcmalloc 2.15 | 0.008s | 118.4M allocs/s |
| **加速比** | | **5.1x** |

### 1M 全流程 A/B（RocksDB 6.26.1，YCSB 5 线程，鲲鹏 920 类）

| Phase | glibc (ops/s) | tcmalloc (ops/s) | Δ |
|---|---|---|---|
| load | 138,274 | 138,026 | -0.2% |
| warmup (workloadc) | 153,752 | **180,799** | **+17.6%** |
| workloada (R/W 50/50) | 153,846 | **169,033** | **+9.9%** |
| workloadb (read mostly) | 208,160 | **234,137** | **+12.5%** |
| workloadc (100% read) | 218,007 | **252,207** | **+15.7%** |
| workloadd (read latest) | 285,796 | **303,767** | **+6.3%** |
| workloade (scan) | 20,353 | **25,983** | **+27.7%** |
| workloadf (R/MW 95/5) | 132,031 | **145,497** | **+10.2%** |

**延迟对比**（workloada）：
- READ 平均延迟：11.89µs → 9.76µs（**-18%**）
- UPDATE 平均延迟：30.56µs → 28.40µs（**-7%**）

**解读**：
- load 无差异（写入 WAL + memtable 频率主导，分配速度不是瓶颈）
- 读密集 workload（b/c）提升 12-16%（每次读分配 block handle 和迭代器对象）
- scan（e）提升 27.7%（扫描大量分配迭代器 + 合并迭代器，分配开销占比最大）
- 全部 6 个 workload 均为正收益或持平，无回归

## 复验方法

1. 确认平台：`ls /usr/lib64/libtcmalloc*`（是否已安装）
2. 运行 `scripts/check_tcmalloc.sh` 微基准，确认加速比 ≥ 3x
3. 用 YCSB 同负载 A/B，确认读密集 workload 提升可观察（≥ 3%）
4. 火焰图前后对比，确认 malloc/free 聚合占比下降

## 适用边界

| 情形 | 为什么不适用 | 区分线索 |
|---|---|---|
| 单线程负载 | 无 arena 锁竞争 | threads=1 |
| Java 堆分配 | JVM 有自己的分配器 | 火焰图热点在 `jvm.*` 而非 `malloc` |
| block cache 内部分配 | RocksDB block cache 有自己的 allocator | 热点在 `LRUCache` 而非 `malloc` |
| 大块分配（>256KB） | tcmalloc 走 system malloc（span），无优势 | 分配尺寸 > 256KB 为主 |
| 已用其他分配器 | jemalloc/mimalloc 与 tcmalloc 互斥 | `echo $LD_PRELOAD` 非空 |

## 依赖

| 组件 | 版本 | 获取 |
|---|---|---|
| gperftools-libs | ≥ 2.9（openEuler 24.03 自带 2.15） | `dnf install gperftools-libs` |
| glibc | ≥ 2.34（对比基线） | 系统自带 |
| RocksDB | 6.26.1 | 基线链已部署 |

## 权限

- 安装：root（`dnf install`）或编译到用户目录
- 运行：无需 root，`LD_PRELOAD` 对用户进程生效
- 与其他预加载库**互斥**，启动前须确认无其他 `LD_PRELOAD` 项

## 降级与备选

| 场景 | 降级方案 | 效果 |
|---|---|---|
| gperftools-libs 不可获取 | 源码构建（固定 gperftools-2.9.1 tag） | 等效 |
| 与其他预加载库冲突 | 移除其他预加载项后再试 | 不移除则段错误 |
| tcmalloc 不可用 | 适度调大 `MALLOC_ARENA_MAX`（如 2×线程数，不要设为 1） | 增加 arena 数减轻锁竞争（多 arena 是 glibc 的降竞争机制，设为 1 反而恶化） |
| 段错误/不兼容 | `unset LD_PRELOAD` 立即回退 | 回到 glibc 基线 |

## AI 可读输出

```json
{
  "status": "ok",
  "tcmalloc_lib": "/usr/lib64/libtcmalloc_and_profiler.so.4",
  "target_process": "ycsb",
  "loaded": true,
  "micro_benchmark": {"glibc_allocs_per_s": 23219395, "tcmalloc_allocs_per_s": 118363336, "speedup": 5.1},
  "ycsb_1m_ab": {
    "workloadc": {"glibc": 218007, "tcmalloc": 252207, "improvement_pct": 15.7},
    "workloade": {"glibc": 20353, "tcmalloc": 25983, "improvement_pct": 27.7},
    "workloada": {"glibc": 153846, "tcmalloc": 169033, "improvement_pct": 9.9},
    "load": {"glibc": 138274, "tcmalloc": 138026, "improvement_pct": -0.2}
  },
  "rollback": "kill $TARGET_PID; unset LD_PRELOAD; restart; verify maps=0"
}
```

失败语义：`{"status": "conflict", "reason": "another allocator already in LD_PRELOAD"}`。

## 输出一致性

JSON 中 `loaded: true` 必须对应 `grep -c tcmalloc /proc/<pid>/maps` ≥ 1。微基准数字必须可由 scripts/check_tcmalloc.sh 复现（±20%）。

## 脚本工具

| 脚本 | 作用 | 退出码 |
|---|---|---|
| `scripts/check_tcmalloc.sh` | 检查安装状态 + 运行微基准 + 验证加载 | 0=已验证目标加载，1=未安装，2=加载失败（maps 未命中），3=仅已安装（TARGET_PID 未设），4=加速比不足（<2x），5=gcc 不可用（跳过微基准），6=TARGET_PID 不在运行 |

## 安全

- `LD_PRELOAD` 影响目标进程及全部子进程，生产环境须确认影响范围
- 与其他预加载分配器互斥，同时加载可致段错误（服务中断）
- 库版本与运行时不匹配可致段错误，固定版本 tag 构建
- 回退需完整步骤（`unset LD_PRELOAD` 只影响后续启动的进程，不影响已运行实例）：先 `kill $TARGET_PID` 停止当前实例 → `unset LD_PRELOAD` → 重新启动 → 用新 PID 验证 `grep -c tcmalloc /proc/$NEW_PID/maps` 期望 0

## 信息来源与置信度

| 层 | 内容 | 置信度 |
|---|---|---|
| A. 本 skill 作者实测 | 微基准 5.1x（8 线程 128B）、1M 全流程 8 个 phase 的 A/B 数据（含延迟对比） | 高，可复现 |
| B. nginx-kunpeng-tuning skill | LD_PRELOAD 方法、安装路径、风险清单、回退步骤 | 参考引用 |
| C. gperftools 文档 | 安装方式、ThreadCache 机制 | 官方文档 |
