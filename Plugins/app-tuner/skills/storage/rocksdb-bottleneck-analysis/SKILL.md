---
name: rocksdb-bottleneck-analysis
description: 当 RocksDB 慢读慢写、P99 尾延迟、写停顿、compaction 抖动原因不明或用户要求热点分析时使用。输出瓶颈类别、证据（火焰图/property/LOG 行引用）与优化方向。
license: MulanPSL-2.0

# ???references/ ? 5 ???? scripts/ ? 2 ?????? rocksdb-perf-diagnostics????? skill????? PR ??????????????????????
compatibility: Linux aarch64/x86_64, requires bash, python3, perf. Read-only analysis is the default.
metadata:
  skill_type: debugging
  category: diagnostics
  domain: rocksdb
  activation_mode: active
  side_effect_free: "false"
  version: "1.0.0"
---

# RocksDB 瓶颈定位分析

## 适用范围

能回答的问题：RocksDB 的当前瓶颈类别是什么（写放大/读放大/空间放大/资源背压），证据是什么，下一步该采集什么。
不能回答的问题：具体参数改多少能优化（由后续优化 skill 承接）。

## 触发条件

- 基线不达标或现象说不清"慢在哪一段"：CPU 打满但热点未知、延迟高但 stall/compaction 指标正常
- 用户要求热点分析、火焰图、perf 采样、off-CPU 分析
- 优化前的瓶颈取证

## 依赖

Linux aarch64/x86_64，需要 bash、python3。perf 采样需 `perf_event_paranoid >= 1` 或 CAP_PERFMON。火焰图生成需 FlameGraph 工具链（固定 commit `41fee1f9`）。

## 权限

默认只读分析：LOG/property/Statistics 不改代码、不重启。perf 采样对目标进程有 ~5% 开销（99Hz），须用户确认。生产/共享节点 kptr_restrict 调整须先记录原值，结束立即恢复。

## 工作流程

### Phase 0 — 侦察

| 确认项 | 方法 |
|---|---|
| RocksDB 版本 | `include/rocksdb/version.h` 或 `RocksDB.rocksdbVersion()` |
| 接入方式 | YCSB(JNI) / db_bench(C++) / 自研服务 |
| 负载与目标 | 读密集还是写密集，目标指标与基线数字 |
| 复测形态 | 能否再跑一轮 |

完成标准：一句话说清"谁的、什么负载、什么指标不达标、基线是多少"。

### Phase 1 — 观测面阶梯（由便宜到贵）

| 层级 | 手段 | 改代码 | 能回答 | 详见 |
|---|---|---|---|---|
| 1 | LOG | 否 | stall 原因、compaction/flush 频率 | `references/log-analysis.md` |
| 2 | properties | 否 | L0 文件数、pending bytes、cache 占用 | `references/properties-tools.md` |
| 3 | Statistics | 挂 options.statistics | 操作延迟直方图、stall 计数 | `references/statistics-perf.md` |
| 4 | perf_context | 开 PerfLevel，仅 C++ | 单次读写耗时拆解 | `references/statistics-perf.md` |
| 5 | EventListener 等 | 需改代码 | 精确 stall 原因、LSM 形状 | `references/properties-tools.md` |
| 6 | 系统层 perf | 否 | CPU 热点、锁竞争 | Phase 3 |

经验：先 1+2 就能得出大部分结论；"到底慢在哪一段"说不清时升到 Phase 3。

### Phase 2 — 症状 → 瓶颈类别

按 `references/symptom-to-cause.md` 矩阵，把症状映射到四类瓶颈之一。

**基线**：需要一份同负载的基线报告（`rocksdb-test-baseline` 的 `summary.json`），或至少一轮无干扰的观测窗口。

**指标**：瓶颈类别（枚举），证据引用（LOG 行/property 值/火焰图路径/符号聚合%），置信档（确认/疑似/无法定位）。

**通过条件**：能写出"瓶颈 = X，证据 = 具体的 LOG 行 / property 值 / 直方图"。定位结论分三档——确认（≥2 类独立证据）/ 疑似（单一证据）/ 无法定位（列下一步采集计划）。不存在"可能是参数问题"这种结论。

**不可比条件**：观测窗口内混入 compaction/预热/后台任务时，该窗口数据不可用于结论。重新观测后标注"前窗口污染，已重测"。

### Phase 3 — perf 热点与火焰图

**何时上**：Phase 1/2 仍是"CPU 饱和但热点未知"、"慢在等待还是计算分不清"时。

**路径选择**：

| 采样路径 | 符号可见性 | 适用 |
|---|---|---|
| db_bench（本地构建） | 完整（未 strip） | 首选基准路径 |
| YCSB+JNI（官方 jar） | 仅 JNI 边界（内部被 strip） | 业务口径复现 |
| 自研 C++ 服务 | 取决于构建 | 需先验证符号 |

Java 侧：YCSB 启动加 `-XX:+PreserveFramePointer`（BiSheng/OpenJDK 8u102+ 支持）。

完整命令见 `references/hotspot-playbook.md`。

热点函数 → 优化 skill 路由（逐热点补充，每条对应一个已就位的优化 skill）：

| 热点符号（前缀匹配） | 优化 skill |
|---|---|
| `rocksdb::crc32c` / `Slow_CRC32` / `crc32c_arm64` | `rocksdb-crc-optimization` |
| `malloc` / `free` / `_int_malloc` / `_int_free` / `arena_get` | `rocksdb-tcmalloc-optimization` |

无匹配条目时：记录 top N 符号聚合 % + 所属子系统，写入 `bottleneck_conclusion` 的 `next_steps`，不猜优化方向。

### off-CPU 分析

on-CPU 占比低不能排除引擎瓶颈。用 `sched:sched_switch` 采样 + `iostat`/`vmstat` 同窗口对齐，区分 IO 等待型与 CPU 热点型。

## 输出契约

### AI 可读输出

```json
{
  "bottleneck": "write_amplification",
  "evidence": ["LOG: Stalling writes because we have 32 level-0 files", "property: rocksdb.num-files-at-level0=32"],
  "confidence": "confirmed",
  "hotspot": {
    "top_symbols": [{"name": "rocksdb::crc32c::Extend", "pct": 18.4}],
    "flamegraph": "evidence/oncpu.svg",
    "sample_window": {"phase": "workload_c", "duration_s": 30, "freq_hz": 99, "cores": "0-15"}
  },
  "next_steps": ["采集 rocksdb.estimate-pending-compaction-bytes 时间线", "路由到 crc 优化 skill"]
}
```

失败语义：`{"bottleneck": "unresolved", "confidence": "insufficient_evidence", "next_steps": ["采集 Statistics 直方图"]}`。

### 人读输出

火焰图 SVG 路径 + 符号聚合排名 + 瓶颈结论表格（类别、证据、置信档）。

### 输出一致性

JSON 中引用的每个证据路径必须实际存在且可读；火焰图 SVG 中的符号名与 JSON `top_symbols` 一致。

## 降级与备选

- 无 perf 权限：改用 Phase 1/2 的 LOG/property/Statistics 已有数据，报告标注"缺少 perf 采样，CPU 热点未定位"
- 无 FlameGraph 工具链：用 `perf report --stdio` 文本排名代替 SVG，报告标注"无火焰图，仅文本排名"
- YCSB 符号不可见：改走 db_bench 路径复现负载形态（近似，非等价），报告标注"符号来自 db_bench 口径"

## 脚本工具

| 脚本 | 作用 | 退出码 |
|---|---|---|
| `scripts/parse_rocksdb_log.py` | 从 LOG 抽取 stall/compaction/flush 事件汇总 | 0=解析成功，2=文件缺失/参数错误 |
| `scripts/collect_properties.sh` | 用 `ldb` 零改代码采集关键 property | 0=采集成功，1=ldb 不可用，2=用法/目录无效，3=全量 property 不可用（活库 LOCK/路径错误，采集失败与成功可区分） |

## 参考资料

- `references/observability.md` — 全部观测面、C++/Java 差异矩阵
- `references/log-analysis.md` — LOG 结构与 stall 读法
- `references/statistics-perf.md` — Statistics/perf_context/PerfLevel
- `references/properties-tools.md` — properties/EventListener/ldb/sst_dump/db_bench
- `references/symptom-to-cause.md` — 症状→瓶颈→方向对照表
- `references/hotspot-playbook.md` — perf/火焰图/off-CPU 完整命令（RocksDB 专属）

## 安全

- 默认只读，不改配置、不重启
- perf 采样开销写入报告（99Hz ~5%），用户确认后执行
- 生产/共享节点 `kptr_restrict` 临时调整须记录原值、结束恢复，禁止在多租户节点执行
- FlameGraph 脚本以非 root 运行（perf.data 可读即可）

## 信息来源与置信度

- RocksDB 源码 6.26.1：类名与头文件逐一核对
- 符号可见性：`nm` 实测 rocksdbjni 6.26.1 官方 jar 内部符号为 0（已 strip），`Makefile:118` 全局 `-fno-omit-frame-pointer`
- perf/火焰图方法骨架源自本仓 `nginx-bottleneck-analysis` 的 hotspot-playbook（FlameGraph 固定 commit），按 RocksDB 目标进程实测改写
- JDK 结论基于 BiSheng 1.8.0_512 实测：`-XX:+PreserveFramePointer` 可用
- 判定阈值为判读参考线非硬性规格，需与场景标签结合
