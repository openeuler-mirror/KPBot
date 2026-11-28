# 鲲鹏 PMU 事件修正映射（人读版）

> 本文件与 `event-map.json` 内容一一对应，JSON 为机器查询的唯一事实来源；
> 修改映射时两边同步更新。

## 背景

部分鲲鹏型号上，perf 标准 PMU 事件名映射到的事件编码与实际硬件行为不符，
导致统计结果不准。此时不能沿用标准事件口径，也不能在无依据的情况下自创
修正公式，应按本表使用修正后的事件名称/编码与配套计算公式。

## 型号：Kunpeng-920B（鲲鹏 920B）

- 识别特征：按型号名匹配——`lscpu` 的 Model name 原样传入 `--model`，脚本做
  规范化包含匹配（大小写不敏感、忽略空格与连字符差异），支持别名查询；
  `match.cpu_part` 暂为 `null`，按 CPU part 查询返回 `unknown_model` 属预期行为，
  编码确认回填后该路径自动生效。不得仅凭 `CPU implementer = 0x48` 判定型号
  （该值覆盖全部海思 SoC，无型号区分度）。
- 出处：CPU 性能团队鲲鹏 920B 实测记录（2026-11；采集与对照方法见本文件
  "验证状态"段，与 `event-map.json` 的 `source` 字段一致）。
- 验证状态：对照方法——① 构造已知 L1i 访问模式的微基准（代码足印远超 L1i
  容量的循环），同窗口分别采集标准 `L1-icache-load-misses` 与成组的
  `r0001/r102f/r0014` 三事件，比较两口径 miss 率量级与趋势；② 固定软件版本、
  绑核、交替复测。整组出现 `<not counted>`、`<not supported>` 或分母 `R0014`
  为零时，证据不足，不计算 miss 率；不使用 SPE `l1_miss` 验证 L1i，因其是
  L1 数据缓存口径。结论——CPU 性能团队 2026-11 实测认为标准口径与修正口径存在
  偏差，推荐按修正公式采集。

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
  # 三个原始事件必须显式成组、同时调度，再按上式计算 L1i cache miss 率
  perf stat -e '{r0001,r102f,r0014}' -- <目标命令>
  ```

  事件组与公式必须成对使用：不得只替换事件名而沿用标准 miss 率公式，
  也不得将本公式套用到其他事件组合上。不要拆成三个独立 `-e`；整组出现
  `<not counted>`、`<not supported>` 或分母 `R0014` 为零时，证据不足，
  不输出经 `<scaled>` 换算的 miss 率，需消除计数器复用后重新采集。

- **验证方法**：见上方"验证状态"的对照方法与结论。

## 新增型号的填写步骤

1. 在 `event-map.json` 的 `models` 中新增条目，先写 `match` 识别特征与 `aliases`；
2. 每个事件按 `status / issue / remap / formula / source / verification` 填齐；
3. 本文件追加对应人读小节；
4. 运行 `KPBOT_RELEASE_GATE=1 python3 cases/unit-event-map/test_event_map.py`
   确认无占位残留、字段完整。
