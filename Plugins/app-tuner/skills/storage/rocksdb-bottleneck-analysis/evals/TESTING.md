# 瓶颈定位验收用例

## 成功路径：LOG 判停顿 + 灶热定位

### 前置条件

- RocksDB 6.26.1 实例运行中，有 LOG 文件可读
- 火焰图工具链（FlameGraph 固定 commit）已就位

### 验收步骤

```bash
# 1. LOG 分析（脚本路径）
python3 scripts/parse_rocksdb_log.py --json <LOG_PATH>
# 期望：输出 JSON 含 stall 事件计数与阶段摘要

# 2. property 采集
bash scripts/collect_properties.sh <DATA_DIR>
# 期望：输出 rocksdb.num-files-at-level0 等 property

# 3. 灶热定位
perf record -F 99 -C 0-15 -g -o perf.data -- sleep 30
perf script -i perf.data | FlameGraph/stackcollapse-perf.pl | FlameGraph/flamegraph.pl > flame.svg
# 期望：SVG 生成，RocksDB 符号可见
```

### 通过判据

- LOG 分析识别出 stall 事件（Stalling/Stopping）
- property 采集返回 L0 文件数等关键指标
- 火焰图 SVG 非空且含 RocksDB 符号

### 失败语义

- LOG 无事件 → 输出 `{"events": 0}`，正常退出（该实例无 stall）
- property 采集失败 → 退出码 2（ldb 不可用）
- perf 无权限 → 建议调整 perf_event_paranoid 或用 LOG/property 降级分析

## 异常路径：perf 不可用时的降级

### 前置条件

- 无 perf 权限（perf_event_paranoid < 1 且无 CAP_PERFMON）

### 验收步骤

```bash
perf record -F 99 -g -o /tmp/test.data -- sleep 1
# 期望：报错 "Permission denied" 或 "perf_event_paranoid"
```

### 通过判据

- Skill 应建议降级到 Phase 1/2（LOG/property/Statistics 已有数据）
- 报告标注"缺少 perf 采样，CPU 热点未定位"
- 仍输出瓶颈结论（基于 LOG/property 证据），置信档标为"疑似"
