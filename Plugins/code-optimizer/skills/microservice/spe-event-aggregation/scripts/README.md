# scripts/spe_aggr.sh

ARM SPE 采样后离线事件聚合（纯 bash + awk，只读）。

## 用法

```bash
bash scripts/spe_aggr.sh <perf-script 输出> [进程名|topN] [topN]
```

## 输出

| 输出 | 含义 |
|------|------|
| 事件类型统计 | tlb-access/memory/l1d-access/l1d-miss/llc-miss/branch-miss 等 |
| 按函数 miss TopN | l1d/llc/tlb/branch miss 按函数**样本计数**聚合（用户态；SPE 按操作量加权，非比率） |
| 全事件 Top 函数 | 样本最多的用户态函数 TopN |

## 退出码

| 码 | 语义 |
|----|------|
| 0 | 成功（至少解析出目标进程的事件统计） |
| 1 | 无有效样本：目标进程零样本行（comm 精确匹配）或样本行无可解析事件 token |
| 2 | 参数错误：缺参数 / 输入文件不存在 / topN 非正整数 |

## 匹配与解析口径

- 进程名按 perf script 输出第一列 comm **精确匹配**（手动指定与自动探测
  同一规则；前缀匹配会把 mybench-helper 等无关进程混入统计）
- 事件列按 `^[a-z][a-z0-9-]*:$` 形态的字段识别（带冒号的事件 token），
  进程名含连字符（如 my-bench）不会误入事件表
