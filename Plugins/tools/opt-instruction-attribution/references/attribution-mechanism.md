# 归因机制与口径

本文件承载"指令级归因"的机制细节：perf 的三种百分比口径、完整命令链、归因表规范、
判据的机械检查，以及与相邻 skill 的交接。标定数字只在
[case-evbuffer-add.md](case-evbuffer-add.md) 一处给全，本文引用时不重复条件表。

## 1. perf 数据模型的三种百分比

| 口径 | 出处 | 分母 | 能否跨符号相加 |
|---|---|---|---|
| 符号 `overhead` | `perf report` 的行（`--no-children` 时为 self） | 本次 perf 会话的全部样本 | 能（self 口径） |
| 指令级百分比 | `perf annotate` 行的 `Percent` 列 | **该符号自身**的样本（表头 `percent: local period`） | 不能 |
| 指令的全局贡献 | 需换算 | 全部样本 | 换算后才可相加 |

两个换算公式（本 skill 的机械规则，操作数必须来自同一 `perf.data`）：

```text
全局折算占比 ≈ 符号 overhead × 该指令的符号内占比
路径覆盖率   = Σ(路径上各符号 self overhead) + 未归因余量
```

标定案例里的换算示例：`42.28% × 26.44% ≈ 11.18%`；三符号 self 占比
`42.28% + 26.95% + 27.47% ≈ 96.70%`，剩下约 3.30% 是 `--percent-limit 10` 过滤掉的尾部，
必须在报告里显式写成"未归因余量"，不能当成 0。

**样本数决定分辨率。** `perf annotate` 的 `Percent` 是按采样周期加权的 `local period` 占比；
采样周期变化时，用“占比 × 符号样本总数”推算逐指令命中数会失真。要取实际命中数请另跑
`perf annotate --stdio --show-nr-samples -i perf.data -s <symbol> -d <dso>`，把结果填入归因表。
素材三份导出的符号样本总数分别为 2112、1345、1371；0.05% 一级的条目只对应个位数样本，
只能作为"表里有、但不解释"的行。

## 2. 命令链与每步产物

```bash
# 0. 身份门禁：perf 记录的 build-id vs 当前分析对象
perf buildid-list -i perf.data | grep <dso>
readelf -n <dso> | grep -i 'build id'

# 1. 采集（新采集入口；复用已有 perf.data 时跳过）
perf record -e cycles:P -g -- <负载命令>

# 2. 热点排序（素材头部记录的实际命令）
perf report --stdio --no-children -g --percent-limit 10 -i perf.data --sort comm,dso,symbol

# 3. annotate 导出（命名沿用素材：<pct>pct__<dso>__<symbol>.asm.txt）
perf annotate --stdio -i perf.data -s <symbol> -d <dso> > <pct>pct__<dso>__<symbol>.asm.txt

# 4/5. 交叉验证
objdump -d --disassemble=<symbol> <binary> > <symbol>.objdump.txt
addr2line -e <与 perf.data 同 build-id 的带 debuginfo 二进制> -f -C <addr>
```

| 步骤 | 产物 | 门禁 |
|---|---|---|
| 0 身份 | 身份块：机器、负载命令、构建选项、采样事件、样本数、dso 路径、build-id | build-id 不一致即停 |
| 1 采集 | `perf.data` + 采集命令原文 | 记录事件名与样本数 |
| 2 排序 | report 输出（含 `-g` 调用者） | 用 `--no-children`，写清未归因余量 |
| 3 annotate | `<pct>pct__<dso>__<symbol>.asm.txt`（头六项齐全） | 文件名/头信息可归档、可排序 |
| 4 整理 | 归因表（见 §3） | 每条挂证据；样本不足只记录 |
| 5 交叉 | objdump 清单 + addr2line 行号 | 地址/字节一致；行号缺失记 null |
| 6 差异清单 | `expected-codegen-diff.md` | 每条可机械判定 |
| 7 复验 | `reverify.md` + 三态结论 | 同机器/同负载/同构建 |

`-g` 的价值：素材中 `main`（26.95%）与 `evbuffer_add`（42.28%）共用同一份
`/home/<user>/libevent/perf.data`，调用关系要靠 `-g` 的调用者列确认，而不是凭符号名猜。
注意 `perf.data` 头部记录的是**采集时**的路径与构建，不能默认它在当前机器上还能解析。

## 3. 归因表规范（十列）

| 列 | 填法 | 反例 |
|---|---|---|
| `id` | 稳定编号（A1、A2…），复验时按 id 对账 | 按行号当 id，新轮次全错位 |
| `dso/symbol` | 完整 dso 名 + 符号，含版本段 | 只写"libevent" |
| 指令地址+反汇编 | 地址 + 助记符 + 操作数（原样抄 annotate） | 只写"一条 load" |
| 符号内占比 | annotate `Percent` 原值 | 把局部值当全局 |
| 全局折算 | 按 §1 公式算，写明操作数 | 省略换算直接说"占 26.44%" |
| 样本数 | `perf annotate --show-nr-samples` 的实际命中数；周期加权占比×总数不能替代 | 不写样本数就下结论 |
| 源码位置 | `file:line`，来自 annotate 源码列或 addr2line；缺失写 `null` | 猜行号、写"大概在 copy 附近" |
| 机制假设 | 一句可证伪的话（谁在等谁、哪条依赖链） | "访存慢"这类不可证伪表述 |
| 证据 | 指向原始行：annotate 行号、objdump 行、设计文档小节、对照实验 | 只写"从 perf 看" |
| 置信度 | `confirmed` / `hypothesis` / `unverified` 三态 | 全填 confirmed |

标定案例的实际行（数字来源见 case 文件）：

| id | dso/symbol | 指令 | 符号内 | 全局折算 | 样本 | 源码位置 | 机制假设 | 证据 | 置信度 |
|---|---|---|---|---|---|---|---|---|---|
| A1 | libevent_core-2.1.so.7.0.1 / evbuffer_add | `b20c ldr x3,[x23,#40]` | 26.44% | ≈11.18% | ≈558 › 待复核 | null（无 DWARF） | memcpy 目标基址加载，样本可能含调用前等待 | annotate 行 + 紧邻 `b220 bl memcpy@plt` | hypothesis |
| A2 | bench_kvrocks_evbuffer_add / main | `400e28 mov x1,x25` | 18.61% | ≈5.02% | ≈250 › 待复核 | null | 长度分发循环里调用前的参数准备 | annotate 行 + 下一条 `400e34 bl evbuffer_add@plt` | hypothesis |
| A3 | libc.so.6 / __memcpy_kunpeng950 | `99f24 ld1b {z1.b}, p1/z, [x1,#1,mul vl]` | 41.94% | ≈11.52% | ≈575 › 待复核 | null | 短拷贝走 SVE 谓词两向量路径，主开销在第一向量尾加载 | annotate 行 + 头部 `cmp x2,#0x80` 分支 | hypothesis |

**合并规则。** 同一源码字段常被编译成多份指令（入口一份、出口一份、分支各一份），
按指令行逐条列，再在"机制"列合并成一条结论；不要按源码行把百分比摊分。
标定案例里同一 `[x20,#48]` 加载出现两次（`af54` 0.28% 与 `b088` 2.86%），就是入口/出口各一份。

## 4. 判据的机械检查

**判据 1：build-id 匹配。** `perf buildid-list` 与 `readelf -n` 的 Build ID 必须相等；
同时核对 dso 文件名/版本段（素材是 `libevent_core-2.1.so.7.0.1`）。不匹配 → 重录或重建，
**不进入归因**。历史 `perf.data` 的采集路径与本机不一致时，优先怀疑构建不同。

**判据 2：百分比能解释总时长。** 先用 self 口径把目标路径上的符号占比加总（标定案例
≈96.70%），再显式写未归因余量；符号内指令占比加总应在该符号内部闭合。
若路径加总远小于 100%，说明热点分散或采样覆盖不足，归因表必须标"覆盖不足"。

**判据 3：改动后目标指令确实消失。** 重编后不能按旧地址区间直接判“消失”（指令增删会让仍存在的
重载移出旧区间）；按符号、分支条件和 copy 调用定位同一逻辑路径，在新旧二进制中对照对应基本块与
数据依赖，地址只作辅助索引。
设计文档给出的判据形式：目标反汇编必须显示新的直通路径、且不再有 copy 后的
`chain->off` 重载（见 case 文件的 codegen 清单）。

**判据 4：非目标指令不意外变化。** 非目标路径、非目标架构代码的反汇编逐条对照；
无法解释的差异记为 `unexplained change`，追查清楚前不得判 pass。
性能侧的回归门限（如 `readln`/`drain`/`readcb`/`writecb` 各自 ≤1%）属验收，交
`verify-optimization` 判，本 skill 只负责指出"哪条指令变了"。

**判据 5：机制有独立证据。** 占比只能提出假设；机制行必须挂一条独立证据：
源码行/DWARF、对照实验、设计文档、或 objdump 能看到的等价指令序列。

**判据 6：样本量足够。** 把百分比换算成样本数并填入归因表；样本数不足以区分假设时只记录、不解释。

## 5. 门禁执行顺序

1. 硬门禁（失败即停）：build-id 匹配、annotate 导出头六项齐全、地址/字节与 objdump 一致。
2. 覆盖门禁（可带病继续但必须标注）：路径占比加总、未归因余量、样本量。
3. 机制门禁：每条机制挂独立证据，否则降级 `hypothesis`。
4. 差异清单门禁：三类条件（应消失/应出现/应不变）齐全且可机械判定。
5. 复验门禁：同机器/同负载/同构建，三态结论明确。

## 6. 与相邻 skill 的交接

- **来自 `analyze-hotspot`**：它输出 `perf_annotate_used` 与 `perf_annotate_top5`
  （`instruction` / `cpu_pct` / `source_line`），用于判断瓶颈类型；本 skill 接过来做机制归因、
  多指令合并与改动后复验，并补上它没有的口径换算与 build-id 门禁。
- **交给 `verify-optimization`**：`expected_instruction_delta` 与 `instruction_delta_verified`
  是它的验收字段；本 skill 产出的 `expected-codegen-diff.md` 直接作为其输入，但**判 verdict
  不在本 skill**。
- **不重复的邻域**：相位采集（`opt-measurement-infra`）、干净归因/混杂因素（`opt-clean-attribution`）、
  量化决策（`opt-quantify-and-decide`）各自有专门 skill，本 skill 只在需要时引用其结果。

## 7. 归档与溯源

- 一次采集一个目录：`perf.data` + report 输出 + 每符号 `<pct>pct__<dso>__<symbol>.asm.txt` +
  objdump 清单 + 归因表 + 复验记录；文件命名沿用"条件在前、证据在后"，保证可排序、可回查。
- 归因表每行可回查到原始行；无法回查的结论移入"边界/待验证"，不留在表内当作事实。
- 跨轮次/跨负载/跨构建的数字分表存放，禁止合并成一张"总表"（口径条件不同，混表即失真）。
