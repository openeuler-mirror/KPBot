# 预注册与验收门禁：机制与判据

本文件承载 `opt-acceptance-gate` 的"测量前"部分：预注册单写什么、RED 怎么写、采样规模怎么定、
统计口径怎么选、门禁怎么判。标定案例里的实测数字与拒绝记录在 `ledger-and-case-chain.md`，
这里只写通用方法与必须落盘的条件。

## 1. 预注册单的八个字段

预注册的第一性要求是：**在看到候选数字之前**把判定条件写成可机械检查的形式。缺任何一项，
后面的判定都能被"事后调参"污染。

| # | 字段 | 写什么 | 为什么可机械检查 |
|---|---|---|---|
| 1 | 单假设 | 一个可证伪的命题 + 预期计数器/指令变化 | 一分支一假设；diff 只服务该假设 |
| 2 | RED | 未改代码时的基线数字、条件（二进制 commit、样本数、CPU、负载参数） | 基线自比 0% 天然不达门禁 |
| 3 | 主门禁 | 主指标阈值（默认 >2%）与统计口径 | 阈值与口径二选一写死 |
| 4 | guard 门禁 | 阈值（默认 ≤1%）与 guard 全集合（案例为 4 个 benchmark） | 集合可枚举，逐项核对 |
| 5 | 固定环境 | CPU 编号与 NUMA、`taskset`、warmup 次数、负载参数、构建脚本 | 换机器/换 CPU 即违规，可复核 |
| 6 | 采样规模 | 5 对预筛 + 11 对主测；guard 7 或 11 对，近阈值加测 15 | 对数可数 |
| 7 | 统计口径 | 算术均值或中位数 + bootstrap 95% CI，二选一 | 口径写死，禁止按结果换 |
| 8 | 判定与不结论 | `accept` / `reject` / `inconclusive` 三态与触发条件 | 每种状态有明确触发条件 |

单据建议直接落成 `prereg-<cycle>.md`，开头写基线 commit 与候选 commit（候选可为空），末尾写
"本单在候选首次测量前冻结"与时间戳。预注册单之后若要改阈值，必须开新 cycle，不得原地改。

## 2. RED 的三种写法

RED 指"未改代码时这个门禁必然不达标"，它是失败性能测试的基线。案例中出现过三种写法：

1. **自比 0%**：未修改的树相对自己没有收益（0%），因此不满足 >2% 的主门禁。素材原文为
   "the unmodified tree has zero relative gain over itself and therefore fails the new >2% goal"
   （`len5-leaf-cache.md` L23-24，`short-metadata-cache.md` L25；`drain-empty-callback-design.md` L15 同义）。
   cycle 1 的更严口径下同理：未改基线 0% 低于 5% 门禁，故为 RED（`small-copy.md` L82）。
2. **派生 ceiling**：由基线均值乘以 (1 − 门禁) 得到候选必须低于的 ceiling。案例给出基线
   7.4218 ns/op 与 candidate ceiling 7.2734 ns/op（`hot-width-copy-design.md` L48；`hot-width-copy.md` L32）。
   这两个数字与 2% 门禁自洽（7.4218 × 0.98 ≈ 7.2734，属推算核对，非新测量）。
3. **直接记录 RED 基线**：只给门禁与基线绝对值，如 `evbuffer_drain` 的 76.9714 ns/op 作为 RED，
   未修改代码零改善因而不满足 >2%（`drain-empty-callback.md` L30，`drain-empty-callback-design.md` L15）。

**写法要求**：RED 必须带条件（哪个 commit、多少样本、哪颗 CPU、什么负载参数）。只写"基线
7.4218 ns/op"不可复核；写成"dev commit 的 11 个 `-d 3` 样本在 CPU 0 的算术均值 = 7.4218 ns/op"
才可复核。

## 3. 固定核与固定负载

- 基线与候选来自**独立源码/构建树**，用**同一份 `build.sh` Release 配置**编译；两侧固定到同一颗物理
  CPU，warmup 后交替执行，以限制 NUMA、邻居负载、温度和频率漂移（`performance-design.md` L37-40）。
- 案例用 CPU 0：先用 `lscpu -e=CPU,NODE,CORE,ONLINE,MAXMHZ,MINMHZ` 确认在线且属于 NUMA node 0，
  然后全程 `BENCH_CPU=0`（`small-copy.md` L58-67）。
- warmup 不计入样本：cycle 1 用 2 次 warmup + 11 个样本（`small-copy.md` L69-80）；交替 A/B 每侧
  1 次 warmup（`small-copy.md` L334）。
- 负载参数写死：`-d 3` 用于采样（`small-copy.md` L75、L343），profiling 轮用 `-d 10`
  （`small-copy.md` L95、L432），两者数据永不相混。
- guard 集合**由预注册按本轮主指标选择**，案例四项（`bufferevent_readcb`、`bufferevent_writecb`、
  `evbuffer_drain`、`evbuffer_readln`，`small-copy.md` L17）只是候选：主指标不得重复作 guard；
  主指标是 `evbuffer_drain` 时须补其他受影响路径。`-v` 候选 16/64/512/4096 同样在预注册中逐项冻结。
  门禁表、checklist 与台账必须引用**同一份** guard 列表（不得各自维护）。

## 4. 采样规模：5 对预筛 → 11 对主测

- **5 对预筛**：先在 5 对上判断收益是否有希望；"reject if the gain is not promising"
  （`len5-leaf-cache.md` L44）；`short-metadata-cache.md` L44 同样要求先跑 5 对再决定是否跑长测。
- **11 对主测**：主指标与每个 guard 都用 11 对交替样本（`len5-leaf-cache.md` L45；
  `len5-leaf-cache-design.md` L30-31；`hot-width-copy.md` L61）。cycle 1 的口径是主指标 11 个样本、
  guard 各 7 个（`performance-design.md` L42-43；`small-copy.md` L400-416）。
- **加测**：guard 观测回归接近 2% 时加到 15 个样本（`performance-design.md` L46）；`small-copy.md` L418
  给出的触发线是超过 1.50%。
- 样本缺失或异常时不许补零计入；测量侧的 fail-closed 契约由 `alternating-ab-protocol` 负责，
  本 skill 的台账只记录"本轮不结论"及其原因。

**未闭环**：5 对预筛的 "promising" 在素材里没有量化阈值。预注册单必须自己写死（例如"5 对算术均值
方向一致且点估计为正才继续"），不得由本 skill 编造默认阈值。

## 5. 统计口径

案例存在两套口径，**同一 cycle 只能选一套并写进预注册**：

| 口径 | 计算 | 通过判据 | 出处 |
|---|---|---|---|
| 中位数 + bootstrap（cycle 1） | 中位数、MAD、百分比变化；10 万次重采样 bootstrap，seed 20260710，取 2.5%/97.5% 分位 | 中位数改善 ≥5% 且 bootstrap 95% CI 下界 >0 | `small-copy.md` L369-390、L394 |
| 算术均值（后续 cycle） | 从 TSV 重算算术均值与百分比变化 | 主指标 >2% 且 bootstrap 95% CI 下界 >0；每个 guard ≤1% | `hot-width-copy-design.md` L55-56；`len5-leaf-cache.md` L15；`short-metadata-cache.md` L15 |

- 报告项固定：raw samples、均值（或中位数）与离散度、百分比变化、CI、全部 guard 的 delta、
  计数器/热点变化、判定与下一瓶颈（`small-copy.md` L476）。
- 禁止按结果挑口径。若预注册写中位数，就不能因为均值更好看而改报均值；反之亦然。
- 噪声结果不是小赢：素材明确 "A noisy result is inconclusive, not a win"
  （`performance-design.md` L84-85），处理方式是加样本或换安静 CPU 重测，而不是继续改代码。

## 6. 门禁表（AND，无补偿）

| 序 | 门禁 | 默认判据 | 证据形式 |
|---|---|---|---|
| 1 | 机制 | 预期反汇编/计数器变化出现 | disasm 摘要、perf stat（见 `mechanism-and-correctness.md`） |
| 2 | 主指标 | >2%（cycle 1：≥5%）**且 bootstrap 95% CI 下界 >0** | 11 对交替样本的均值/中位数 + 配对 bootstrap（预注册固定重采样次数与 seed） |
| 3 | guard | 每个 ≤1%（cycle 1：≤2%） | 预注册冻结的 guard 列表各 11 对（或 7 对 + 加测） |
| 4 | 正确性 | `CTest` 全量 PASS + ASan/UBSan 无报告 | 日志与构建参数 |
| 5 | 健康度/方向 | 非噪声、同向可判 | `alternating-ab-protocol` 的输出 |
| 6 | 归因 | profile 能解释收益来源 | `perf report`/`annotate` |

关系是 **AND**：主指标超额不能抵 guard 回归，性能不能抵正确性，正确性不能抵机制。素材的接受条件
同样是复合式——正确性全过、主指标达标、CI 不含零、guard 不超限、profile 与假设一致
（`small-copy.md` L455；`performance-design.md` L29-31）。**CI 的作用写死**：主指标点估计达标但
95% CI 跨零 → `inconclusive`（重测/加样本），既不得判 `accept`，也不得因“跨零”直接判 `reject`；
只有有效证据表明效应方向为负时才 `reject`。

## 7. 判定三态

- `accept`：六道门禁全过（主指标点估计达标且 CI 下界 >0），且有可复述的机制解释；随后按分支模型合入。
- `reject`：**仅当有效证据**证明某道门禁未达标——机制预期未出现、主指标/guard 超限且样本有效、
  正确性失败；性能 miss 时回到 `dev`（`performance-design.md` L87-88），正确性失败先停性能验证
  并回实验分支查根因（L85-86）。
- `inconclusive`：健康度不过（噪声/混向）、样本不足、CV 超限、CI 跨零、机制与收益矛盾且原因不明、
  依赖缺失。加样本、换时间窗或换 CPU 重测；不得作为"接近达标"记入接受台账。
- **优先级**：正确性失败 > 机制预期未出现 > 主指标 CI/guard 未达标；健康度、样本量、CV、依赖
  缺失一律落 `inconclusive`，不得判 `reject`。

同一方向累计 3 次实现失败即停止该方向，要求新的 profile 驱动假设（`performance-design.md` L89-90）。
"3 次"约束的是同一方向下的实现尝试，不是任意跨方向累计。

