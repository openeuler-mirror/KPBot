# 台账、标定案例数字链与反例

本文件承载 `opt-acceptance-gate` 的"测量后"部分：一个 cycle 的台账怎么记、标定案例里哪些数字
有出处、两次拒绝说明了什么、分支模型与合入规则、以及常见反例。**标定案例数字只在该案例条件下
成立**（Kunpeng 920G AArch64、GCC 12.3.1；`evbuffer_add` 案例用 CPU 0 固定、`-d 3`），
不是对其他系统的收益承诺。

## 1. 台账字段

一行一个 cycle，字段固定；拒绝行不得删除、不得改写为"未实施"。

| 字段 | 内容 |
|---|---|
| cycle | 编号与日期 |
| 假设 | 一句可证伪命题；预期机制变化 |
| 身份 | 基线 commit、候选 commit、实验分支、迭代号 |
| 环境 | 机型、CPU 编号/NUMA、负载参数、warmup 次数、采样对数 |
| RED | 基线数字 + 条件 |
| 主统计 | 均值/中位数、CI、百分比变化、原始数据路径 |
| guard | 预注册冻结的 guard 列表逐项 delta 与是否超限 |
| 机制 | 反汇编观察、计数器移动、profile 归因 |
| 正确性 | CTest 是否全量 PASS、sanitizer 是否无报告 |
| 判定 | `accept` / `reject` / `inconclusive` + 触发失败的那道门禁 |
| 原因与教训 | 哪个假设被排除、下一个瓶颈 |
| 方向计数 | 该方向累计失败次数（到 3 即停方向） |
| 分支处置 | 合入的 squash commit / 保留供审计后再清理 |

## 2. cycle 记录模板

```text
cycle: <N>  date: <YYYY-MM-DD>
hypothesis: <单假设 + 预期反汇编/计数器变化>
baseline commit: <sha>   candidate commit: <sha>   branch: perf/<name>#<iter>
env: <machine> CPU=<n> NUMA=<n> load=<args> warmup=<k> pairs=<5 prescreen / 11 main>
RED: <value + condition>
primary: mean|median = <..> -> <..> (Δ <..>%), CI95 [<..>, <..>]
guards: <预注册冻结列表，逐项> <..>%  (limit 1%；案例候选为 readcb/writecb/drain/readln)
mechanism: <disasm observation> / <counter movement>
correctness: ctest full PASS|FAIL; asan/ubsan clean|report
decision: accept|reject|inconclusive  because <gate failed>
lesson / next bottleneck: <...>
direction failures: <n>/3
branch disposition: squash <sha> into dev | keep for audit then clean
```

## 3. 标定案例数字链（全部带条件）

| 量 | 值 | 条件 | 出处 |
|---|---|---|---|
| dev 基线均值 | 7.4218 ns/op | `evbuffer_add`，11 样本，CPU 0，`-d 3` | `hot-width-copy.md` L32；`hot-width-copy-design.md` L48 |
| 候选 ceiling | 7.2734 ns/op | 同上，对应 2% 门禁 | `hot-width-copy-design.md` L48 |
| `drain` RED 基线 | 76.9714 ns/op | `evbuffer_drain`，未改代码，零改善 | `drain-empty-callback.md` L30；`drain-empty-callback-design.md` L15 |
| 基线 libc `memcpy` 占比 | 26.45% 采样周期 | baseline perf | `hot-width-copy-design.md` L11 |
| 长度 5 占比 | 50% | 该 benchmark 的调用分布 | `hot-width-copy-design.md` L13-14；`len5-leaf-cache-design.md` L11-12 |
| 长度 4/6/2 合计占比 | 40% | 同上 | `hot-width-copy-design.md` L24-25 |
| 首次常数宽度实验 | 均值 +1.43% | 未达 >2% 门禁 | `hot-width-copy-design.md` L13 |
| computed jump 实验 | IPC 5.45→5.19，均值 −0.34% | 指令数下降但更慢 | `hot-width-copy-design.md` L15-17 |
| cycle-5 短 leaf 占比 | 67.91% 周期 | 已接受的 cycle-5 profile | `len5-leaf-cache-design.md` L10 |
| 依赖 load 占比 | 17.29% leaf 采样 | 五字节 leaf 复制后的 `chain->off` reload | `len5-leaf-cache-design.md` L12-13 |
| cycle-7 基线 reload 占比 | 12.77% leaf 采样 | 2/4/6 leaf 的 post-copy reload | `short-metadata-cache-design.md` L10 |

读法：这张表是"数字必须带条件"的示范——同一个百分比，换了 load 参数、CPU 或样本数就不再可比。

## 4. 接受侧：只有结构性证据

素材对接受案例只留了结构痕迹，没有记录收益百分比：

- `len5-leaf-cache-design.md` L10 称 "The accepted cycle-5 profile"，可读出 cycle 5 已被接受。
- `len5-leaf-cache.md` L7 称 2/4/6 的 dynamic leaf 为 "accepted implementation"；
  `short-metadata-cache-design.md` L5-6 称 2/4/6-byte leaf 为 accepted，L10 以 cycle-7 baseline 为起点。
- `hot-width-copy.md` L54 表明频率序复制实验的 artifacts 落在 `cycle3` 目录，但素材未写其判定结果。

**台账纪律**：接受行的"实测收益"如果素材没有，就留 `not recorded`，不得用相邻 cycle 的数字回填。
素材也没有给出逐 cycle 的判定表，所以本 skill 不构造逐 cycle 的完整判定历史。

## 5. 拒绝侧：两次可溯源的拒绝

### 5.1 首次常数宽度实验：+1.43%，未达门禁

- 假设：把短 `memcpy` 替换为编译器展开的常数宽度复制。
- 结果：均值提升 1.43%（`hot-width-copy-design.md` L13）。
- 判定：未达门禁。按 cycle 1 的 ≥5% 口径差距更大；按后续 >2% 口径仍不足。素材未直接写"拒绝"
  字样，本 skill 按门禁推断为不通过。
- 教训：即使机制方向对（生成代码确实变成 scalar load/store），幅度不足也不能接受。

### 5.2 computed jump：指令更少，反而更慢

- 假设：用计算跳转 + 逐字节复制减少分支与指令数。
- 结果：指令数下降，IPC 从 5.45 降到 5.19，均值回归 0.34%（`hot-width-copy-design.md` L15-17）。
- 判定：拒绝（负收益；素材以"regressed"记录，后续主候选换成频率序方案——"放弃"为按上下文推断，
  素材未直写判定字样）。
- 教训：计数器"变好"不等于性能变好；IPC 下降是必须解释的信号。这条直接支撑
  "机制与统计必须同向"的规则。

## 6. 方向记录、分支模型与合入

- **方向记录**：方向也要记账——依据（profile 占比）、已识别的子问题、仍未识别的点。案例的方向记录
  写着沿 libevent 方向收敛出两个差异点、且"仍有其他点未识别"（标定项目记录 L5-12）；热点占比
  （tokenize 5%、`evbuffer_add` 3.5%、snapshot 4%）是方向的量化依据（标定项目记录 L16-20）。
- **分支模型**：`dev` 是稳定线；每轮从最新 `dev` 拉一个以可证伪假设命名的分支，本地编译、提交后
  推到 `bench` remote，目标机 worktree 再 checkout（`performance-design.md` L21-27）。只有全部门禁
  通过才进 `dev`；失败分支永不进 `dev`，新一轮从推进后的 `dev` 重新开始（`performance-design.md` L29-33）。
- **合入**：只把生产提交 cherry-pick 进 `dev`，design/plan 文档留在实验分支
  （`small-copy.md` L457-468）；后续 cycle 用 squash 成单个本地 `dev` commit
  （`len5-leaf-cache.md` L48-55；`short-metadata-cache.md` L48-54）。
- **失败分支处置**：`dev` 原地不动，分支与服务器 artifacts 保留供审计，不把新猜测叠在失败分支上
  （`small-copy.md` L470-472；`performance-design.md` L31-32、L87-88）。"记录完成后清理分支"是台账
  闭环后的动作（本 skill 的台账纪律；素材只明确"保留"）。
- **停方向**：同一方向 3 次实现失败即停止，要求新的 profile 驱动假设（`performance-design.md` L89-90）。

## 7. 反例清单

| 现象 | 为什么错 | 正确做法 |
|---|---|---|
| 噪声轮被判成小赢 | 噪声不是收益（`performance-design.md` L84-85） | 判 `inconclusive`，加样本/换安静 CPU |
| 用指令数下降证明提速 | computed jump 指令更少但慢 0.34% | 均值与计数器同向才算机制成立 |
| 主指标超额抵消 guard 回归 | 门禁是 AND，无补偿 | 任一 guard 超限即 reject |
| 性能过、机制没生效就放行 | 收益无法归因 | 反汇编确认后再判 |
| 在 `dev` 上直接验证 | 未验证实验不得进 `dev`（`performance-design.md` L21-33） | 实验分支 + `bench` remote + 服务器 worktree |
| 失败分支上继续叠改动 | 归因被污染 | 回 `dev`，新分支重新开始 |
| 同一方向第 4 次再试 | 已触发停方向规则 | 换 profile 驱动的新假设 |
| 事后更换统计口径 | 预注册失效 | 口径在测量前写死，换口径即换 cycle |
| 只用单侧/非交替数字 | 无法排除慢漂移 | 交替执行交给 `alternating-ab-protocol` |

## 8. 未闭环与边界

- 素材只提供 2 个可溯源拒绝数值（+1.43%、−0.34%）；台账字段要求记录全部拒绝，缺失数字留
  `not recorded`，不得补写。
- 接受案例的收益百分比素材未记录。
- 5 对预筛的 "promising" 无量化阈值。
- 门禁从 cycle 1（≥5%/≤2%）收紧为后续（>2%/≤1%）的**原因**素材未给出，本 skill 不解释动机。
- 各 cycle 的 design/plan 文档与 git 历史的完整对应关系素材未给出，
  本 skill 只引用可见文件。

