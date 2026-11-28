# 鲲鹏 PMU 事件修正映射（人读版）

> 本文件与 `event-map.json` 内容一一对应，JSON 为机器查询的唯一事实来源；
> 修改映射时两边同步更新。

## 背景

部分鲲鹏型号上，perf 标准 PMU 事件名映射到的事件编码与实际硬件行为不符，
导致统计结果不准。此时不能沿用标准事件口径，也不能在无依据的情况下自创
修正公式，应按本表使用修正后的事件名称/编码与配套计算公式。

## 型号：Kunpeng-920B（鲲鹏 920B）

- 识别特征：`CPU implementer = 0x48`；按型号名匹配（`lscpu` 的 Model name 含
  Kunpeng 920B / 鲲鹏 920B，支持别名查询）。
- 出处：CPU 性能团队鲲鹏 920B 推荐采集口径（2026-11）。
- 验证状态：团队实测推荐口径。

### L1-icache-load-misses（L1i cache miss）

- **偏差表现**：标准 `L1-icache-load-misses` 事件统计口径不准，L1i cache miss
  指标需改用修正后的 PMU 寄存器组合采集计算。
- **修正事件**：`R0001`、`R102F`、`R0014` 三个原始事件编码组合采集。
- **修正公式**：

  ```text
  l1i_cache_miss_rate = (R0001 - R102F) / R0014
  ```

  各编码在公式中的角色：

  | 编码 | 公式角色 |
  |---|---|
  | `R0001` | 分子主项 |
  | `R102F` | 分子扣减项 |
  | `R0014` | 分母 |

- **采集示例**：

  ```bash
  # 同时采集三个原始事件，再按上式计算 L1i cache miss 率
  perf stat -e r0001 -e r102f -e r0014 -- <目标命令>
  ```

  事件组与公式必须成对使用：不得只替换事件名而沿用标准 miss 率公式，
  也不得将本公式套用到其他事件组合上。

- **验证方法**：与独立证据路径对照（如已知访问模式的微基准、SPE 采样口径），
  确认修正口径下指标量级与行为一致。

## 新增型号的填写步骤

1. 在 `event-map.json` 的 `models` 中新增条目，先写 `match` 识别特征与 `aliases`；
2. 每个事件按 `status / issue / remap / formula / source / verification` 填齐；
3. 本文件追加对应人读小节；
4. 运行 `KPBOT_RELEASE_GATE=1 python3 cases/unit-event-map/test_event_map.py`
   确认无占位残留、字段完整。
