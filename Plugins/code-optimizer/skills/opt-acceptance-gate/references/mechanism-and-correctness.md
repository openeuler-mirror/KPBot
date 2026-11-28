# 机制核对与正确性门禁

本文件承载 `opt-acceptance-gate` 的两道一票否决门禁：**机制核对**（改动是否真的生效、收益能否
归因）与**正确性全量**（`CTest` + sanitizer）。统计本身不证明因果，机制证据才把"数字变好"与
"代码改动"连起来。

## 1. 为什么机制先于统计

素材的接受条件里，"profiling evidence explains the change"与数值门禁并列
（`performance-design.md` L29-31），cycle 计划也要求记录 perf stat/profile 以解释结果
（`hot-width-copy.md` L62-63）。原因很直接：

- 编译器可能把改动折叠、改走回原路径，或让改动只作用于非热点分支——此时性能变化来自别处。
- 构建路径、二进制布局、缓存对齐都能制造小幅差异，没有机制证据无法排除。
- 机制未确认而数值变好，按本 skill 判 `reject`（预期变化根本没出现）；预期变化与统计互相矛盾
  且原因不明时判 `inconclusive`。两种情况下都不得 `accept`。

本 skill 只核对"预期变化在不在"，不产出完整指令级归因；完整归因转 `opt-instruction-attribution`。

## 2. 反汇编判据

| 改动类型 | 接受所需观察 | 拒绝条件 | 出处 |
|---|---|---|---|
| 频率序常数宽度复制 | 长度 5 路径只做一次比较；固定宽度 scalar load/store；无 indirect branch | 出现间接跳转、仍走 libc `memcpy`、或多重比较 | `hot-width-copy.md` L43、L47 |
| 五字节 leaf | 存在直接的五字节路径；复制后不再 reload `chain->off` | 依赖未消除就判拒 | `len5-leaf-cache-design.md` L29-31；`len5-leaf-cache.md` L43 |
| 短 add 元数据缓存 | 两处 post-copy reload 都被移除 | "Reject unless disassembly removes the two intended reloads" | `short-metadata-cache-design.md` L29-30；`short-metadata-cache.md` L43 |

操作口径：用候选二进制反汇编（`perf annotate` 或编译器产物），把"预期指令变化"写成清单逐条打勾；
任何一条缺失即不通过。反汇编结论要归档成文本摘要，附在 `evidence/` 下，便于复核。

## 3. 计数器判据

- `perf stat` 固定六项：`cycles`、`instructions`、`branches`、`branch-misses`、`cache-references`、
  `cache-misses`，重复 5 次（`-r 5`）（`small-copy.md` L90-92；`performance-design.md` L48-49）。
- 归因用 `perf record -e cycles:P -g` + `perf report --stdio --no-children --percent-limit 1`
  （`small-copy.md` L94-98），必要时 `perf annotate --stdio --no-source`（`small-copy.md` L435-436）。
- 基线归因示例：26.45% 采样周期落在 Kunpeng libc `memcpy`（`hot-width-copy-design.md` L11）。
  基线热点占比是"这个方向值不值得做"的依据，不是收益承诺。
- 判读原则：`instructions` 或 `cycles` 下降只说明"执行的工作变了"，必须与均值同向才支持假设；
  IPC 下降是危险信号——更少指令但更慢。案例中 computed jump 方案降低了指令数，却把 IPC 从 5.45
  压到 5.19，均值回归 0.34%（`hot-width-copy-design.md` L15-17），这是"计数器好看但不能接受"的反例。
- 期望的归因形态：`__memcpy_kunpeng950` 的时间/采样下降，和/或每操作 cycles/instructions 下降，
  且没有新的主导回归（`small-copy.md` L439）。

## 4. 与 opt-instruction-attribution 的交接（对方为独立 PR，当前 master 未合入）

满足以下任一条件时，把机制核对升级为完整归因，并引用对方的结论而不是自己重写方法：
- 机制观察与统计结论矛盾（看到预期变化但没提速，或提速了但变化不在）。
- 需要区分多条依赖链、多个计数器同时移动，单看六项计数器无法判断。
- 需要解释 IPC 变化或具体的 stall 归属。

本 skill 的交付物只引用其归因结论（如"收益来自移除 post-copy reload"），不复制其分析步骤。

**依赖缺失时的处理**：当前环境没有 `opt-instruction-attribution` 时，不得伪造其结论；按本节 checklist
用 `perf report`/`annotate` 做最小归因（指令级定位、基本块对照、依赖模式是否消失），并把台账状态
写 `inconclusive` + 待补证据清单；补齐完整归因后才能落最终判定。

## 5. 正确性协议

1. **Release `CTest` 全量**在目标服务器上跑，focused 用例先跑；全量失败即整体拒绝
   （`performance-design.md` L54；`small-copy.md` L293-299）。
2. **focused 覆盖**：`evbuffer/add_short_alignments` 覆盖源/目的偏移 0–7 与长度 0–8
   （`small-copy.md` L103-160），或长度 `{0,1,...,9,128}`（`hot-width-copy.md` L30）。内存拷贝类改动
   另需覆盖长度 0–32、对齐、剩余链边界、frozen buffer、callbacks、locked buffer
   （`performance-design.md` L55-58）。
3. **ASan/UBSan**：Debug + `-fsanitize=address,undefined -fno-omit-frame-pointer` 构建，
   `ASAN_OPTIONS=detect_leaks=1` 跑 focused 用例，无报告才算过
   （`small-copy.md` L306-315；`performance-design.md` L58）。
4. **语义不变量**：公共 API/ABI、返回值、锁、freeze、callback、分配、链管理、溢出与错误路径保持
   不变（`small-copy.md` L15；`hot-width-copy.md` L17）。
5. **失败处理**：任一正确性失败在性能验收前就拒绝（`performance-design.md` L58-59）；失败后停止性能
   验证，回实验分支做根因分析（`performance-design.md` L85-86）。
6. **禁令**：不接受通过删除断言、跳过用例、修改失败标签或篡改期望值让套件变绿。资源侧只写到
   "全部通过 + 任一失败即拒"，"不让套件变绿以换放行"是本 skill 的执行纪律（本 skill 的硬性纪律）：改绿套件等于伪造证据，与直接编造数字同级。

**反例（不要为了可测性动热路径）**：`evbuffer_drain` 的空 callback 快速路径因为没有公开可观测行为，
素材明确拒绝在生产热路径上加 test-only hook，改用既有 drain/callback/pinned-chain/freeze 覆盖作为
语义护栏（`drain-empty-callback.md` L34）。正确性是护栏，不是继续加钩子的理由。

## 6. 门禁顺序

素材里两种顺序都出现过：

- cycle 1：先正确性（Task 4），后性能验收（Task 5）——`small-copy.md` L265、L320。
- 后续 cycle：主指标先过，再跑全量 CTest 与 sanitizer，最后跑 guard——`hot-width-copy.md` L63-64。

本 skill 固定顺序为：**机制预检 → 5 对预筛 → 11 对主测 → 正确性全量 → guard 全量 → 判定**。
理由：机制不过不值得烧机时；主指标不过不必跑全量；但最终 `accept` 必须六道门禁齐全，
任何正确性失败都不能被性能收益抵消。若本轮预注册写了不同顺序，按预注册执行并在台账注明。

## 7. checklist

- [ ] 反汇编预期变化逐条核对，结论归档为文本摘要
- [ ] `perf stat` 六项与基线同口径对比，IPC/cycles/instructions 移动方向已记录
- [ ] 机制与统计矛盾时已升级到 `opt-instruction-attribution`（未合入时做最小归因），或明确标为 `inconclusive` 并列出待补证据
- [ ] Release `CTest` 全量 PASS，focused 用例覆盖对齐/边界/frozen/callback/locked
- [ ] ASan/UBSan 无报告；构建参数已记录
- [ ] 没有删断言/跳过用例/改失败标签；失败已回实验分支做根因

