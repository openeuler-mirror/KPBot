# rust-compiler-tuning 旗标与 profile 矩阵

本文件是 [SKILL.md](../SKILL.md) 的深度参考：cargo profile 默认值总表、rustc `-C` 旗标深表、鲲鹏 Part ID → target-cpu 决策、LTO / panic / std 预编译边界、PGO 全流程、与 C++（compiler-flag-tuning）的旗标映射对照。**全部默认值有实证出处**：本机 cargo 1.85.0 / rustc 1.85.0 探针实测（2026-11-28），探针命令随各节给出；cargo 的隐式行为以 `-v` 实测为准，不照抄文档默认。

## cargo profile 默认值总表

profile 是 cargo 的构建配置档：dev（日常开发）、release（发布）、bench（基准）；test 走 dev 系。未显式配置时的默认值与实际行为：

| 字段 | dev | release | bench |
| --- | --- | --- | --- |
| opt-level | 0 | 3 | 3（继承 release） |
| debug | true | false | false |
| 实际 rustc 调用 | 带 `-C debuginfo=2` | 不带 debuginfo 旗标 | 同 release |
| lto | false | false | false |
| codegen-units | 256（dev 系增量编译默认；cargo 不显式传） | 16 | 16 |
| panic | "unwind" | "unwind" | "unwind" |
| overflow-checks | true | false | false |
| debug-assertions | true | false | false |
| incremental | 开（`-C incremental=<path>`） | 关 | 关 |
| strip 实际行为 | none | **debuginfo（隐式）** | debuginfo（隐式） |

读表须知：

- `debug` 是 profile 字段（true/false/数字/`"line-tables-only"`），映射到 rustc 的 `-C debuginfo`（true→2、false→0）；「实际 rustc 调用」一行是探针看到的真实命令行，与字段值分开读
- **release / bench 的 strip=debuginfo 是隐式行为**：cargo ≥1.77 起，条件 = debug=0 且未显式设 strip，实际给 rustc 传 `-C strip=debuginfo`（产物瘦身，不影响生成代码）；profile 文档写的默认 strip 仍是 none——审计与文档必须区分「文档默认」与「实际行为」（cargo 1.85 探针实证）
- bench 继承 release（opt-level=3 + 隐式 strip=debuginfo）；test 走 dev 系（debuginfo=2）；`cargo test --release` 则让测试二进制也吃 release 配置（含 panic / strip 语义）
- dev 的 opt-level=0 是 rustc 级默认（cargo 不显式传 opt-level 旗标）；dev 行可见 `-C debuginfo=2` 与 `-C incremental=...`
- **[profile] 只认 workspace 根的 Cargo.toml**：成员 crate 里写的 [profile] 会被忽略——审计时别被成员配置文件误导
- 自定义 profile：`[profile.<name>]` 配 `inherits = "release"` 继承，构建用 `cargo build --profile <name>`——CI 档 / 发布档分设的正规姿势
- incremental 在 release 关是刻意的：与全量优化（尤其 LTO）不兼容、增量产物体积大
- overflow-checks / debug-assertions 在 dev 开、release 关——release 里显式开是负优化（算术密集负载多出检查开销），审计见即删

探针命令（任何 cargo 工程可复跑）：

```bash
cargo build --release -v 2>&1 | grep 'rustc --crate-name'   # release 实际旗标：-C opt-level=3 -C strip=debuginfo ...
cargo build -v 2>&1 | grep 'rustc --crate-name'             # dev 实际旗标：-C debuginfo=2 -C incremental=...
cargo build --release -v 2>&1 | grep -c 'rustc --crate-name'  # 编译单元数（依赖的 rustc 行也在——RUSTFLAGS 作用域实证用）
```

复跑注意：第二次构建只显示 Fresh、看不到 rustc 行——`cargo clean -p <crate>` 或改动配置触发重编后再抓。

## rustc -C 旗标深表

rustc 的 `-C` 旗标控制代码生成；cargo 经 profile 字段 / RUSTFLAGS 间接设置（cargo 拿 profile 字段自行换算成 rustc 命令行），一般不手写。rustc 级默认可用 `rustc -C help` 现查（本机 1.85 实测：debuginfo=0、opt-level=0、strip=none、embed-bitcode=yes）：

| 旗标 | 取值 | rustc 级默认 | 作用域 | 风险 / 注意 |
| --- | --- | --- | --- | --- |
| `-C target-cpu=<name>` | native 或具体 CPU 名 | 编译目标的通用基线 | 每次 rustc 调用（经 RUSTFLAGS 全量生效） | 提级后二进制在更低机型 SIGILL；内部代号不被接受（见决策表） |
| `-C target-feature=<feat>` | `+feat` / `-feat` 列表 | 空（由 target-cpu 隐含） | 同上 | 硬开特性前必须确认机型支持；rustc 标记此旗标为 unsafe，误用有未定义行为风险 |
| `-C opt-level=<n>` | 0-3 / s / z | 0 | 每个编译单元 | 3 的激进内联 / 展开 / 克隆在 I-cache 受限场景可能反降（鲲鹏 L1I 64KB/核） |
| `-C lto` | —（见 LTO 深析） | — | — | 不经 RUSTFLAGS 设置：LTO 只经 `[profile.release] lto` |
| `-C panic=<val>` | unwind / abort | unwind | 受影响的全部 crate | 库工程禁设；test/bench 强制 unwind（见 panic 边界） |
| `-C codegen-units=<n>` | 1-256 | 16（cargo release 侧） | 每个 crate | 1 最大化优化机会、失去并行代码生成、编译变慢 |
| `-C strip=<val>` | none / debuginfo / symbols | none | 链接输出 | symbols 影响调试与 perf 符号化 |
| `-C debuginfo=<val>` | 0-2 / line-tables-only 等 | 0 | 每个编译单元 | profiling 要行号时用 line-tables-only（1.71+ 稳定；profile 写 `debug = "line-tables-only"`） |
| `-C incremental=<path>` | 路径 / none | 关（rustc 级） | 编译单元 | cargo 仅 dev 系默认开 |
| `-C embed-bitcode=<val>` | yes / no | yes | crate 编译 | cargo 在非 LTO 构建实际传 no（探针实证），省编译时间；LTO 构建保留 bitcode |

补注（每旗标一句话）：

- target-cpu：定 LLVM 调度模型与指令基线；native = 探测**构建机**（host）的 CPU——交叉编译时它描述的不是目标机（目标架构不认识会告警回退），只在目标机上本机编译时用
- target-feature：`+` 开 `-` 关、可多项连写；与 target-cpu 叠加不互斥，最终 ISA = target-cpu 基线 ± 显式特性
- opt-level：s/z 面向体积（z 最小），服务端吞吐场景一般只在 2 / 3 之间选
- strip：none 不动 / debuginfo 只去调试信息（符号表保留）/ symbols 连符号表一起去（perf 函数级符号也没了）
- debuginfo：0 无 / 1 部分 / 2 完整；line-tables-only 只要行号表——profiling 与体积的折中
- embed-bitcode：yes 时 rlib 里带 LLVM bitcode（LTO 的原料）；非 LTO 构建传 no 省体积与编译时间，LTO 构建必须保留

常见误配三例（审计时优先排掉）：

- 在 workspace 成员 crate 的 Cargo.toml 里写 `[profile.release]`——被忽略，白改
- RUSTFLAGS 环境变量与 `.cargo/config.toml` 同时设同一旗标——环境变量赢，配置文件那行是死字
- 以为 strip 能提速——strip 只动符号 / 调试信息，不碰 `.text`（论证见 SKILL.md 步骤 3）

## 鲲鹏 Part ID → target-cpu 决策表

**与已合入的 llvm-mca-analysis 一致**：`Plugins/code-optimizer/skills/llvm-mca-analysis/scripts/mca_analyze.py` 的 RUSTC_CPU_MAP（tsv110→tsv110；其余鲲鹏型号→native）。本表与之一致，改动必须两边同步。

| CPU Part ID | 机型 / 微架构 | target-cpu 决策 | 依据 |
| --- | --- | --- | --- |
| 0xd01 | 鲲鹏 920 / TSV110 | `-C target-cpu=tsv110`（可显式） | LLVM 有 tsv110 CPU 模型（`--print target-cpus` 在列） |
| 0xd03 | 灵犀 | `-C target-cpu=native` | 上游 LLVM 无该机型 CPU 模型 |
| 0xd06 | 灵犀 LC950 | `-C target-cpu=native` | 同上 |
| 未知 | — | native + 保守，不显式提级 | 型号不明时盲指定必错 |

- **读取 Part ID**：`grep -m1 'CPU part' /proc/cpuinfo`（与 compiler-flag-tuning 同姿势）。
- **现场核对 CPU 名**：`rustc --print target-cpus --target aarch64-unknown-linux-gnu`——tsv110 在列（rustc 1.85 实测）；hip09/hip10/hip11/hip12 这类内部代号不在列。
- **交叉核对**：`--print target-cpus` 从任意 host 都能查目标架构的名单（本机 x86_64 host 查 aarch64 列表，tsv110 在列）——CI 上也能做这个核对。
- **喂内部代号的下场**：rustc 1.85 实测为告警 `not a recognized processor (ignoring processor)` 并忽略——代码退回通用基线，提级静默失效；无论报错还是忽略，结论一样：绝不写进配置。
- **0xd06 上 native 不保证更快**：native 会启用 SVE2 自动向量化（`--print cfg` 实证 sve2/sve/dotprod/fp16 在列），本技能基准实测自动归约点积慢 52-53%、手工 16 路展开点积持平（见文末实测数据表）——决策表只回答「该用哪个名字」，提速与否必须 A/B 实测。
- **SIGILL 分发边界**：native / 显式型号编译的二进制发到更低机型会 SIGILL——目标机型单一或按机型分发才可提级；分发混杂只可保持通用基线，或按机型出构建矩阵。
- **特性门控**：`std::arch::is_aarch64_feature_detected!("sve2")` 接的是特性名 token（非 HWCAP 名）；SVE/SVE2 等特性可在机型确认支持时以 `-C target-feature=+sve2` 显式开：

```rust
if std::arch::is_aarch64_feature_detected!("sve2") {
    // SVE2 快路径
} else {
    // 通用基线路径
}
```

各机型 ISA 能力对照 compiler-flag-tuning 的 ISA 表（0xd01 基础版无 SVE；0xd03 / 0xd06 支持 SVE / SVE2）。

机型能力拿不准时保守：不开特性、只定 target-cpu 或干脆 native——错开特性（SIGILL / UB）比不开更贵。

## LTO 深析

- **只经 `[profile.release]` 的 `lto =` 配置**：false / "thin" / true（或 "fat"）。不要通过 RUSTFLAGS 向 rustc 传 -C lto——绕过 cargo 的 bitcode 协调，链接报错或依赖侧不生效。
- **为什么绕过 cargo 会坏**：cargo 要为 LTO 协调 rlib 里 bitcode 的保留（embed-bitcode）与链接顺序；手动从 RUSTFLAGS 传链接时优化旗标破坏这套协调。

| lto 值 | 行为 | 链接时间 | 适用 |
| --- | --- | --- | --- |
| false（默认） | 无跨 crate LTO | 基线 | CI 快速构建 |
| "thin" | 分块并行 LTO | 增加、可控 | 发布默认建议 |
| true / "fat" | 单体 LTO | 显著增加 | 实测证实比 thin 有增量收益时 |

- **thin 优先**：thin 并行、链接快、收益接近 fat；未实测前的发布默认建议 thin。
- **与 codegen-units 的交互**：LTO 打开跨 crate 的内联与过程间优化；crate 内部仍受 codegen-units 分区限制——`lto = "thin"` + `codegen-units = 1` 是激进组合，优化机会最大化。
- **单 crate 实验的坑**：`cargo rustc -- <旗标>` 只作用最终 crate——用它试 LTO 时依赖侧没被纳入，结论不可外推，必须换 profile / RUSTFLAGS 全量复测。
- **构建时间**：lto="thin" 与 codegen-units=1 都增加编译时间（CGU=1 失去并行代码生成）；CI 侧可保留默认 profile、发布侧才上激进配置（`[profile.release]` 与自定义 profile + `cargo build --profile <name>`）。
- **收益面**：取决于跨 crate 调用占比（泛型边界、跨 crate 小函数内联）；单 crate 工程基本无 LTO 收益。结论必须 A/B 实测。

## panic=abort 边界

- `[profile.release] panic = "abort"` 只对**最终交付二进制**有意义：

```toml
[profile.release]
panic = "abort"   # 仅最终交付二进制；对外发布的库禁设
```

- 影响 panic ABI（栈展开协议）：catch_unwind 语义变化、依赖 unwinding 的设施受损（panic 后恢复、部分测试框架）。
- **对外发布的库（rlib / cdylib 的消费方）禁设**：消费方可能需要 unwind 语义。
- **test / bench profile 强制 unwind**：cargo 忽略其 panic=abort（测试框架要捕获 panic 记失败）。
- **上 abort 前的依赖审查**：`grep -rnE 'catch_unwind|resume_unwind' src/` 与 Cargo.toml 里 panic-hook / 恢复类依赖逐一过——有命中就别上 abort。
- 收益方向：去掉 unwind 表与 landing pad、缩小二进制、改善代码布局；幅度以实测为准。

## std 预编译与 build-std

- std / core 是**预编译 rlib**（按 target 通用基线编译、随工具链分发）：其非泛型部分（memcpy、分配器内部、非泛型例程）不受 RUSTFLAGS 影响——热点落在这里时常规旗标动不了它。
- **为什么 std 不吃 RUSTFLAGS**：rlib 早已编译完成，用户构建只是链接它、没有重编译机会；build-std 才把 std 源码纳入本次编译。
- 怎么确认热点在预编译 std：perf 报告符号落在 `std::...` 且不带泛型实例化段（无 `<...>` 单态化后缀）——这是「配置层机会」的定位信号。
- 泛型代码（Iterator 适配器、collections 等）随单态化编进用户 crate、吃当前旗标——RUSTFLAGS 对泛型实例生效。
- 全量提升 std 的代码生成需 `-Z build-std`（nightly 工具链 + rust-src 组件，生产慎用）：

```bash
# nightly 全量重建（含 std）——评估用，生产慎用
cargo +nightly build --release -Z build-std --target aarch64-unknown-linux-gnu
```

## PGO 全流程

PGO（Profile-Guided Optimization，按代表负载 profile 的反馈优化）：更准的分支预测、内联决策与代码布局。旗标是 stable 的，经 RUSTFLAGS 分两阶段：

```bash
# 阶段 1：插桩构建（RUSTFLAGS 作用于全部 crate，含依赖）
RUSTFLAGS="-C profile-generate=$PWD/profdata" cargo build --release

# 阶段 2：跑代表负载（在 profdata/ 下生成 .profraw）
./target/release/<workload> <representative-args>

# 阶段 3：合并 profile
llvm-profdata merge -o profdata/merged.profdata profdata/*.profraw

# 阶段 4：按 profile 重建（两阶段构建配置必须完全一致，只换 profile 旗标）
RUSTFLAGS="-C profile-use=$PWD/profdata/merged.profdata" cargo build --release
```

- llvm-profdata 来自 llvm-tools-preview 组件：`rustup component add llvm-tools-preview`（装在 `$(rustc --print sysroot)/lib/rustlib/<host-triple>/bin/` 下，必要时加入 PATH）。
- 负载要有代表性：profile 决定内联与布局决策，跑偏了优化也偏；`cargo bench` 的负载也可作为代表负载（RUSTFLAGS 对 bench 同样生效，bench profile 继承 release）。
- **两阶段一致性核对**：两阶段的 `cargo build -v` rustc 命令行除 profile 旗标外应完全一致，可 diff 复核。
- 阶段 2 的负载命令与数据集固定进记录，保证阶段 4 之后的 A/B 可复现。
- 插桩构建有运行时开销：别拿插桩版测性能，A/B 的对照双方是「未插桩 baseline」与「profile-use 版」。
- 未设 `LLVM_PROFILE_FILE` 时，.profraw 默认写到 `-C profile-generate` 指定的目录（`default_%m.profraw`）；`LLVM_PROFILE_FILE` 可覆盖该路径。
- PGO 与 LTO 可叠加使用（常见组合），叠加后同样一次一变量验证，不把两者收益混算。
- profile 数据与代码版本绑定：代码变更后需重新采集。
- 流程复杂、收益高：compiler-flag-tuning（C++ 侧）给的典型量级是 5-15%——**此为 C++ 经验值，不外推到 Rust，Rust 侧以实测为准**。

## 与 C++（compiler-flag-tuning）旗标映射对照

| 语义 | gcc / clang 侧 | Rust 侧 | 不对等注意 |
| --- | --- | --- | --- |
| 按微架构调代码生成 | `-mcpu=tsv110` | `-C target-cpu=tsv110` | rustc 无 -mtune 拆分：target-cpu 同时定 ISA 与调度模型 |
| 链接时优化 | `-flto=thin` | `[profile.release] lto = "thin"` | Rust 侧只经 profile 字段，不经 RUSTFLAGS 的 -C 旗标 |
| 优化级别 | `-O2` / `-O3` | `opt-level = 2` / `opt-level = 3` | rustc 的 3 与 gcc 的 O3 策略细节不同（内联 / 展开 / 克隆阈值），降级实验结论不互搬 |
| PGO | `-fprofile-generate` / `-fprofile-use` | `-C profile-generate=<dir>` / `-C profile-use=<file>` | Rust 中间产物 .profraw 需 llvm-profdata merge 成 .profdata |
| 调试信息 | `-g` | `debug = 2`（dev 默认即此档） | release 默认无 debuginfo 且隐式 strip=debuginfo，profiling 要显式开 |
| 去符号 | `-s` / `--strip-all` | `[profile.release] strip = "symbols"` | cargo ≥1.77 release 默认已隐式 strip=debuginfo（见总表） |
| 指令集特性 | `-march=armv8.2-a+sve` | `-C target-feature=+sve` | Rust 无独立 -march：ISA 基线由 target-cpu 与目标三元组决定，特性用 `+`/`-` 叠加 |
| 循环展开 | `-funroll-loops` | 无直接对等（由 opt-level 统一驱动） | 想控制展开密度只有 opt-level 一档可动 |

对照表只救急不替代理解：每行「不对等注意」都要看，跨语言搬运结论前先想差异。

## 实测数据表（鲲鹏 arm64 验证机，CPU Part 0xd06，2026-11-30）

采集口径：一次一变量链、每配置 5 轮交错取中位数（判别共享机噪声）、单核绑核、CHECK 位级一致校验；机器地址不写入仓库（本地 ssh config 管理）。

### 维度一：target-cpu（宿主 rustc/cargo 1.99.1；负载 = 自动归约点积 DOT + 小函数链 PIPE，同包 bin+lib）

| 配置组合 | 负载 | 耗时中位数（ns/元素） | vs 默认 | 构建时间 |
| --- | --- | --- | --- | --- |
| A0 默认 release | DOT / PIPE | 0.829 / 0.852 | 1.000x / 1.000x | 0.3s |
| A1 = A0 + target-cpu=native | DOT / PIPE | 1.263 / 1.304 | 0.656x / 0.653x（慢 52-53%） | 0.5s |
| A1b = A0 + target-cpu=tsv110 | DOT / PIPE | 0.815 / 0.858 | 1.017x / 0.993x（噪声量级） | 0.5s |
| A2 = A1 + lto=thin | DOT / PIPE | 1.262 / 1.304 | 0.657x / 0.653x（同 A1） | 2.6s |
| A3 = A2 + codegen-units=1 | DOT / PIPE | 1.262 / 1.306 | 0.657x / 0.653x（同 A1） | 2.5s |

- native 的慢因指向 SVE2 自动向量化劣于 NEON 基线（本负载类、本工具链版本）；全配置 CHECK 位级一致（rustc 默认无 FMA 收缩、无快速数学）。
- A2/A3 无变化的原因：该负载全部函数已被跨 crate MIR 内联进 bin，无跨 crate 调用可优化——LTO 维度用维度二补测。

### 维度二：lto / codegen-units（openEuler 24.03 容器 rustc/cargo 1.86.0，lib 代码生成健康；负载 = 手工 16 路展开点积 DOT16 + 跨 crate 分支链 STEP，真跨 crate 调用）

| 配置组合 | 负载 | 耗时中位数（ns/元素） | vs 默认 | 构建时间 |
| --- | --- | --- | --- | --- |
| B0 默认 release | DOT16 / STEP | 0.524 / 38.47 | 1.000x / 1.000x | 0.4s |
| B1 = B0 + lto=thin | DOT16 / STEP | 0.524 / 38.46 | 1.000x / 1.000x | 3.3s（约 8 倍） |
| B2 = B1 + codegen-units=1 | DOT16 / STEP | 0.524 / 38.47 | 1.000x / 1.000x | 3.3s |
| C1 = B0 + target-cpu=native | DOT16 / STEP | 0.524 / 38.46 | 1.000x / 1.000x | 0.7s |

- B1/B2 零增益证据：两个跨 crate 大内核（约百行）均未被 ThinLTO 内联，二进制符号表仍含 lib 符号；代价是构建时间约 8 倍。
- C1 与 B0 持平：该负载（手工 16 路展开）SVE2 与 NEON 吞吐相同，二进制确含 SVE 指令（反汇编实证）——与维度一的负收益并存，说明 native 的效果随负载形态与 rustc 版本分化，提速与否必须 A/B 实测。
- 环境注记：维度一在宿主工具链测得（该机宿主双 rustc 存在 -O+lib 空代码产物怪癖，但该负载全部函数经 MIR 内联进 bin、CHECK 与开发机一致，数字有效）；维度二在容器工具链测得（lib 代码生成正常，rlib 符号在）。

**读表须知**：以上数字只代表当日负载与工具链组合，禁止外推到任何未实测负载；引用必须连口径（负载形态 / 工具链版本 / 轮次）一起引用。回填新数据时旧数据不删改，按日期追加。
