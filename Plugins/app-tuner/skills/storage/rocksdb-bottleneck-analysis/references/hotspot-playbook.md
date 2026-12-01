# RocksDB 热点分析 Playbook（perf 采样与火焰图执行细节）

> 本文件是 `rocksdb-bottleneck-analysis` SKILL.md Phase 3 的执行细节层；瓶颈类别与输出契约以 SKILL.md 为单一事实源。
> 方法骨架源自本仓 `nginx-bottleneck-analysis` 的 hotspot-playbook（FlameGraph 工具链纪律），按 RocksDB 6.26.1 目标进程实测改写；符号可见性结论均为实测。

## 0. 符号可见性：用前必查

```bash
# 验证目标库/二进制的 rocksdb 内部符号可用性（0 = 已 strip，内部热点不可判读）
nm -C <lib_or_bin> 2>/dev/null | grep -c "rocksdb::" || echo 0
```

实测结论（6.26.1，aarch64）：

| 目标 | 内部符号 | 说明 |
|---|---|---|
| 官方 jar 的 `librocksdbjni-linux-aarch64.so` | **0（已 strip）** | 仅 `Java_org_rocksdb_*` JNI 包装可见 |
| 本地 `make db_bench` 产物 | 完整 | 未 strip，含 `.symtab`；Makefile:118 全局 `-fno-omit-frame-pointer` |
| 本地 `make rocksdbjava` 产物 | 完整 | 未 strip（strip 仅发生在 publish 流程），构建后仍按上面命令验证 |

**需要 YCSB 口径的内部热点时，重建本地 JNI 库**：

```bash
# 1) 从 deploy.env 拿源码树
. /path/to/deploy.env && cd "$ROCKSDB_SRC"
# 2) 构建带符号的 JNI 库（保持基线的 release 口径，DEBUG_LEVEL=0；性能特征与官方 jar 可比）
make -j"$(nproc)" rocksdbjava DEBUG_LEVEL=0 PORTABLE=1 DISABLE_JEMALLOC=1
JNI_SO=$(find java -name 'librocksdbjni*.so' | head -1)
nm -C "$JNI_SO" | grep -c "rocksdb::"   # 必须 > 0，否则重查构建目标
# 3) 让 NativeLibraryLoader 优先加载本地库（java.library.path 先于 jar 内提取）
export LD_LIBRARY_PATH="$(dirname "$JNI_SO"):$LD_LIBRARY_PATH"
# 4) 运行 YCSB 后确认实际加载路径（不能只信 export）
grep librocksdbjni /proc/"$YCSB_PID"/maps | head -1
```

## 1. 目标进程定位

```bash
# YCSB（基线链，bin/ycsb 是 wrapper，真实进程是 java）
pgrep -af 'java.*ycsb|YCSB' | head
# 确认实际加载的 JNI 库（判断是官方 jar 还是重建版）
grep librocksdbjni /proc/"$YCSB_PID"/maps | head -1
# db_bench：直接按进程名
pgrep -af db_bench
```

## 2. db_bench 负载对应表（与 YCSB 基线口径近似）

| YCSB 阶段/负载 | db_bench 近似 | 说明 |
|---|---|---|
| load | `fillrandom` | 随机写入建库 |
| workloadc（100% 读） | `readrandom` | 纯点查 |
| workloada（读 50 / 更新 50） | `readrandomwriterandom` 或 `readwhilewriting` | 混合读写 |
| b/d/e/f | `readrandom` + 组合写比例 | 近似混合形态 |

定位用 db_bench 复现"负载形态"（读写比例、并发、value 大小），不是等价复现；结果与 YCSB 基线数字不直接可比，只用于热点判读。

## 3. on-CPU 采样（30s @99Hz，绑核与基线一致）

```bash
# perf record 需要权限时优先 CAP_PERFMON / perf_event_paranoid，不默认整链 root
# 绑核采样（基线口径 CPU 0-15）：
perf record -F 99 -C 0-15 -g -o rocksdb_oncpu.data -- sleep 30
# 或按进程：
perf record -F 99 -p "$YCSB_PID" -g -o rocksdb_oncpu.data -- sleep 30
```

采样纪律：在 **load 稳态、warmup 收敛后、各 workload 稳态**分别抓 30s，不要跨阶段混合；Java 目标启动时加 `-XX:+PreserveFramePointer`（BiSheng/OpenJDK 8u102+ 支持，实测 1.8.0_512 可用）。

## 4. 火焰图（FlameGraph 固定到已审阅 commit；生成步骤尽量非 root）

```bash
FLAMEGRAPH_COMMIT=41fee1f99f9276008b7cd112fca19dc3ea84ac32
[ -d FlameGraph ] || git clone https://github.com/brendangregg/FlameGraph.git
if [ "$(git -C FlameGraph rev-parse HEAD 2>/dev/null)" != "$FLAMEGRAPH_COMMIT" ]; then
  git -C FlameGraph fetch --depth 1 origin "$FLAMEGRAPH_COMMIT" \
    && git -C FlameGraph checkout --detach "$FLAMEGRAPH_COMMIT"
fi
[ "$(git -C FlameGraph rev-parse HEAD)" = "$FLAMEGRAPH_COMMIT" ] \
  || { echo "ERROR: FlameGraph commit mismatch; refuse to use unreviewed scripts" >&2; exit 1; }
# 生产/隔离不足的目标机不要直接从公网拉取——预置内网镜像或打包分发后校验
# 生成火焰图步骤尽量以非 root 运行（perf.data 可读即可），避免以 root 执行第三方脚本：
perf script -i rocksdb_oncpu.data > perf.unfold
FlameGraph/stackcollapse-perf.pl perf.unfold > perf.folded
FlameGraph/flamegraph.pl perf.folded > rocksdb_oncpu.svg
```

## 5. 热点排名与按库聚合

```bash
perf report -i rocksdb_oncpu.data --stdio --no-children | head -40
# 按库聚合（区分 rocksdb 引擎 / libjvm / libc / 内核）
perf report -i rocksdb_oncpu.data --stdio --no-children --sort dso,symbol | head -40
```

Java 侧补充：Java 方法名可用 perf-map-agent 生成 `/tmp/perf-<pid>.map`（可选）；本 skill 的瓶颈判读主体是 native 侧，无 perf-map-agent 也能判读 JNI 边界与 native 帧。

## 6. off-CPU 分析（写路径常为 IO/锁等待，不是 CPU 热点）

on-CPU 火焰图占比低不能排除引擎瓶颈。写 P99 高时必做 off-CPU 侧取证：

```bash
# sched:sched_switch 是 tracepoint：需要 root 或放宽 perf_event_paranoid
perf record -e sched:sched_switch -g -o rocksdb_offcpu.data -p "$YCSB_PID" -- sleep 30
perf script -i rocksdb_offcpu.data | FlameGraph/stackcollapse-perf.pl > offcpu.folded
FlameGraph/flamegraph.pl --color=io offcpu.folded > rocksdb_offcpu.svg
# 同窗口对齐的系统证据：
iostat -x 1 30        # %util、await：区分 IO 等待
vmstat 1 30           # wa 列、上下文切换
mpstat -P 0-15 1 30   # 每核分布（%soft/%irq/%idle）
```

判读：

- off-CPU 等待占比高 + `iostat %util` 高 → **IO 等待型**：指向写方向（rate limiter、后台作业、flush/memtable 参数），证据引用 await/util 数值。
- off-CPU 等待高但 `%util` 不高 → **锁/条件等待型**：查等待栈落在哪个 `rocksdb::` 帧（需要符号，回 §0），指向并发与锁方向。
- on-CPU 热点聚合显著 → 记录 top 符号聚合 % 与所属子系统（读路径 / 过滤器 / compaction / 压缩 / 校验 / memtable / 锁），写入 `bottleneck_conclusion`；热点函数→优化动作的映射待专属优化 skill 逐个补充。

## 7. 符号缺失与 `[unknown]` 处理

- **优先用用户态符号做热点判读**（JNI 边界、libjvm、libc、重建后的 rocksdb 帧），不要先动内核配置。
- 内核符号确需可见时：仅在隔离压测机/性能基线机、且用户确认后临时调整——先 `cat /proc/sys/kernel/kptr_restrict` 记录原值，再 `sysctl -w kernel.kptr_restrict=0`；结束后立即 `sysctl -w kernel.kptr_restrict=<原值>` 恢复。生产与共享/多租户节点禁止该变更。
- perf 权限优先 CAP_PERFMON / `perf_event_paranoid`，不默认整链 root。

## 8. 采样开销与产物记录

- 99Hz 采样对目标进程的额外开销约 <5%，写入报告（采样参数、窗口、目标进程 PID 与加载库路径）。
- 产物归档：`rocksdb_oncpu.data`、`rocksdb_oncpu.svg`、`rocksdb_offcpu.data/svg`、`perf report` 文本、`iostat`/`vmstat`/`mpstat` 输出，与采样窗口（阶段、时长、频率、核列表）一起作为 `hotspot_evidence` 交付。

## off-CPU 火焰图局限性

`stackcollapse-perf.pl` 对 `sched:sched_switch` 事件的折叠只反映**事件计数**，不累计目标线程从切出到重新上 CPU 的**等待时长**。一次 100ms 长等待与一次 1ms 短等待在图上可能呈现相同宽度（各一个事件）。据此判断 IO 或锁等待类型时须注意：

- 图宽 = 事件数，不是时间
- 需要时长数据时改用 `offcputime`（BCC 工具）或 `perf script` 后手动累计切出→切入对

