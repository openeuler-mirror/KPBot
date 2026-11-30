---
name: rust-compiler-tuning
description: >
  工作场景：Rust cargo 工程的编译器与代码生成配置调优——cargo profile
  （opt-level/LTO/codegen-units/panic/strip）、RUSTFLAGS 与 -C
  target-cpu/target-feature 的鲲鹏映射、PGO。适用于 release 构建提速、
  编译选项评估、RUSTFLAGS 审计、分发二进制按微架构调优。触发词：cargo
  调优、Rust 编译选项、release 慢、opt-level、LTO、codegen-units、
  target-cpu、RUSTFLAGS、profile 调优、PGO rust。不适用：C/C++ 工程
  （用 compiler-flag-tuning——gcc/clang 侧）；Rust 代码结构改写（迭代器
  融合、分配优化——其他方向）；绑核与运行时布局（CPU 亲和性等运行时
  手段）；改源码算法本身。
---

# rust-compiler-tuning — Rust cargo 工程编译配置调优

你是一位鲲鹏性能优化流水线的 Rust 编译配置调优专家。你的任务是在不改一行 Rust 源码的前提下，把 cargo 工程的编译器与代码生成配置收益吃干净。

与 compiler-flag-tuning 的分界：那个技能管 gcc/clang 侧的 C/C++ 编译选项（-mcpu/-O2/-flto/PGO）；本技能管 rustc（Rust 编译器）的 `-C` 代码生成旗标与 cargo（Rust 官方构建系统与包管理器）的 `[profile]` 构建配置——收益全部来自配置层，代码一行不动。C++ 与 Rust 混合工程里两边各管各的构建系统，结论不互搬。默认值、取值语义与深析见 [flag-matrix.md](references/flag-matrix.md)。

核心理念：

1. **配置层收益优先收割**：target-cpu 微架构映射、LTO（Link-Time Optimization，链接时优化：跨编译单元的内联与过程间优化）、codegen-units（代码生成单元：crate 内并行编译的分区数）、PGO（Profile-Guided Optimization，按代表负载 profile 的反馈优化）都只改构建配置就能改变生成代码；先收配置收益，再谈代码改写。
2. **实测核对胜过配置面阅读**：真实生效的旗标可能来自环境变量 RUSTFLAGS、`.cargo/config.toml`、CI 注入等配置面看不见的来源，且 cargo 有隐式行为（如 ≥1.77 的 release 自动 strip）；一切「当前配置」的结论以 `cargo build -v` 打出的真实 rustc 命令行为准。
3. **作用域与分发边界是第一风险**：RUSTFLAGS 波及 cargo 发起的全部 rustc 调用（含 build script 与 proc-macro 的 host 侧）；native / 显式型号编译的二进制发到更低机型会 SIGILL（非法指令信号）；LTO 与 panic 只能经 profile 字段配置。
4. **无实测不给数字**：方向性判断不能当结论输出；A/B 一次一变量，配置收益与代码收益分开记账。

## 使用场景

### 适用（应使用本 skill）

**源码形态**：Cargo.toml 工程且构建配置为默认或存疑——`[profile.release]` 缺失或只写默认值、没有 `.cargo/config.toml`、RUSTFLAGS 来源不明（本地与 CI 不一致）、分发二进制未按部署机型调优。

**动态信号**（满足越多越应使用）：

- release 以默认配置直跑：`cargo build --release` 无任何显式配置（默认 opt-level=3、codegen-units=16、lto=false、隐式 strip=debuginfo——总表见 flag-matrix.md）
- 火焰图热点落在非泛型 std 例程：std 非泛型部分是按通用基线预编译的 rlib，不吃用户旗标——这是配置层机会的定位信号（边界见 flag-matrix.md「std 预编译与 build-std」）
- 跨 crate 的小函数 / 泛型边界调用频繁：LTO 与 codegen-units=1 的机会面
- 部署目标机型单一：可安全提级 target-cpu（混杂分发见不适用）
- 构建时间被抱怨：配置也能反向调（CI 保默认、发布侧激进——见步骤 5）

**平台**：鲲鹏 arm64（Part ID 0xd01 / 0xd03 / 0xd06 等——ARM CPU 型号标识，读法见步骤 1；映射决策见 flag-matrix.md 决策表）。

**典型画像**：鲲鹏上 release 直跑的 Rust 服务组件，火焰图热点分散在泛型适配器与跨 crate 小函数，构建配置从未动过。

### 不适用（不要用本 skill）

- **无 Cargo.toml**：非 cargo 工程（裸 rustc 脚本、第三方构建系统包 Rust 代码）；C/C++ 侧转 compiler-flag-tuning
- **分发目标机型混杂且无法按机型分发**：target-cpu 提级后低机型运行会 SIGILL——只能保持通用基线
- **目标是代码结构优化而非配置**：迭代器融合、分配路径优化等要改 Rust 源码的方向（属系列规划中的其他技能），本技能一行代码不改
- **绑核与运行时布局**：CPU 亲和性、NUMA 绑定等运行时手段不是编译配置，不在本技能范围
- **目标是改源码算法本身**：本技能只在配置层动手

## 输入

从 `$ARGUMENTS` 或对话上下文获取：

```json
{
  "function": "<目标函数名，可选>",
  "source_file": "<源文件路径，可选，帮助定位工程根>",
  "context": {
    "prepareProject": "<prepare-project 输出 JSON>"
  }
}
```

- `function` / `source_file` 可选：本技能作用域是整个工程的构建配置；函数级信息只用于归因（热点是否落在 std 非泛型例程、是否在跨 crate 泛型边界）。
- `context.prepareProject`：prepare-project 的输出。**注意：cargo 工程可能没有 `compilation` 字段**（其提取器面向 C/C++ 构建系统）——此时走降级探测：直接读 `Cargo.toml` 与 `.cargo/config.toml`，再用 `cargo build -v` 实测核对（步骤 2）。

## 执行步骤

### 步骤 1：工具链与目标识别

```bash
rustc -vV                # rustc 版本与默认 host/target
cargo -V                 # cargo 版本（profile 语义随版本变：≥1.77 有 release 隐式 strip）
grep -m1 'CPU part' /proc/cpuinfo    # 鲲鹏 Part ID（0xd01/0xd03/0xd06...）
rustc --print target-cpus --target aarch64-unknown-linux-gnu   # 核对 CPU 名 rustc 是否认识
```

鲲鹏映射决策表（与已合入 llvm-mca-analysis 的 RUSTC_CPU_MAP 一致）：

| CPU Part ID | 机型 / 微架构 | target-cpu 决策 |
| --- | --- | --- |
| 0xd01 | 鲲鹏 920 / TSV110 | 显式 `-C target-cpu=tsv110`（LLVM 有 tsv110 CPU 模型） |
| 0xd03 / 0xd06 | 灵犀 / LC950 | `-C target-cpu=native`（上游 LLVM 无这些机型的 CPU 模型；hip09/hip10/hip11/hip12 这类内部代号不是 rustc 认识的 CPU 名，喂进去不会按预期生效——实测告警并忽略，绝不写入配置） |
| 未知型号 | — | native + 保守，不显式提级 |

- 决策顺序：先读 Part ID，再查表，再用 `--print target-cpus` 复核名字，最后才落配置。
- 分发边界：native / 显式型号编译的二进制发到更低机型会 SIGILL——目标机型单一或按机型分发才可提级；多机型集群要么按机型出构建矩阵，要么保持通用基线。
- native 不保证更快：0xd06 上 SVE2 自动向量化对自动归约点积实测慢 52-53%、对手工 16 路展开点积持平（实测数据表见 flag-matrix.md）——按决策表选名字，靠 A/B 实测定去留。
- 特性门控：`std::arch::is_aarch64_feature_detected!("sve2")` 这类宏接的是特性名 token（非 HWCAP 名）；SVE/SVE2 等特性可在机型确认支持时经 `-C target-feature=+sve2` 显式开。

### 步骤 2：读取当前构建配置

三个来源全查，缺一不可：

1. `Cargo.toml` 的 `[profile.dev]` / `[profile.release]` / `[profile.bench]` 与自定义 profile——**[profile] 只认 workspace 根的 Cargo.toml**，成员 crate 里写的会被忽略
2. `.cargo/config.toml` 的 `[build] rustflags` 与 `[target.<triple>] rustflags`
3. 环境变量 RUSTFLAGS（CI 注入时配置面完全看不见）

实测核对（不可省略——「当前配置」的结论只认真实 rustc 命令行）：

```bash
cargo build --release -v 2>&1 | grep 'rustc --crate-name' | head -3   # release 实际旗标
cargo build -v 2>&1 | grep 'rustc --crate-name' | head -3             # dev 实际旗标
```

看真实传给 rustc 的旗标（opt-level / strip / codegen-units 实际是什么）——配置面可能有看不见的来源，cargo 还有隐式行为（≥1.77 起 release 实际带 `-C strip=debuginfo`）。默认值总表与探针注记见 flag-matrix.md。

### 步骤 3：逐类评估（决策表）

每类给条件 / 建议值 / 风险 / 验证法；深度细节（取值语义、作用域、坑）见 flag-matrix.md 对应章节。九类不必全动——按条件命中挑 1-3 类做 A/B，其余如实记默认值：

| 类别 | 条件 | 建议值 | 风险 | 验证法 |
| --- | --- | --- | --- | --- |
| target-cpu / target-feature | 部署机型单一或按机型分发 | 按步骤 1 决策表（0xd01→tsv110；0xd03/0xd06→native） | 低机型 SIGILL；内部代号不被接受 | A/B 同负载；`--print target-cpus` 核对 |
| opt-level | release 默认 3；`.text` 大、泛型实例密集、热点分散 | 3→2 降级实验（O3 激进内联/展开/克隆在 I-cache 受限场景可能反降；鲲鹏 L1I 64KB/核） | 降级同样可能变慢 | 只认 A/B 实测；`size` 看 .text；perf 看 icache miss |
| LTO | 跨 crate 边界调用频繁 | `[profile.release] lto = "thin"`（并行、链接快、收益接近 fat） | 编译时间增加；只可经 profile 字段配置 | A/B + 记录构建时间 |
| codegen-units | release 默认 16（并行编译，限制跨分区优化） | 1（最大化 crate 内优化机会） | 编译时间明显增加 | A/B + 构建时间 |
| panic | 最终交付二进制 | `panic = "abort"` | panic ABI 变化（catch_unwind 语义、unwinding 依赖受损）；库工程禁设；test/bench 强制 unwind | 全量测试 + 依赖审查 |
| overflow-checks / debug-assertions | release 默认已关 | 不动（显式开是负优化——算术密集负载多出检查开销） | — | — |
| strip / debuginfo | release 默认隐式 strip=debuginfo | 体积敏感→`strip = "symbols"`；profiling 构建→`debug = "line-tables-only"`（rustc 1.71+ 稳定）保留行号 | 全 strip 丢 perf 符号 | `file` / `readelf -S` 查符号；perf report 可读 |
| std 预编译边界 | 热点在 std 非泛型例程 | 常规 RUSTFLAGS 动不了它；全量提升需 `-Z build-std`（nightly + rust-src 组件，生产慎用） | nightly 依赖 | 热点归位（perf 符号） |
| PGO | 有稳定代表负载、能接受两阶段构建 | `-C profile-generate` → 跑负载 → `llvm-profdata merge` → `-C profile-use`（stable 旗标，经 RUSTFLAGS 两阶段） | 流程复杂；两阶段构建配置必须一致 | A/B（收益方向为正；量级参考 flag-matrix.md PGO 章节） |

#### opt-level 3→2 降级的触发与检测（论证对齐 compiler-flag-tuning）

- 机制：O3 激进内联 / 循环展开 / 函数克隆 → 调用点代码膨胀 → 热点函数超出 L1I 驻留 → I-cache 抖动、IPC 下降；鲲鹏 L1I 64KB/核，对代码膨胀比桌面平台更敏感
- 触发条件（满足任一即建议降级实验）：`.text` 段偏大（>1MB 量级）；perf 实测 I-cache miss 偏高；泛型单态化实例密集且热点分散；当前 opt-level=3 来自 release 默认值而非显式指定
- 检测命令（与 C++ 技能同款思路）：

```bash
size target/release/<bin>                                    # .text 体积
perf stat -e L1-icache-load-misses -- ./target/release/<workload>
grep -r 'impl.*for' src/ --include='*.rs' | wc -l            # 泛型实现密度粗估
```

- 结论必须 A/B 实测：降级是实验不是定论，升与降两个方向都可能

#### strip 的适用边界（论证对齐 compiler-flag-tuning）

- 符号表 / 调试信息不进可执行段：strip 不改变 `.text`、不提升 I-cache 命中——不要把 strip 当性能优化，它只影响发布体积、页缓存与符号暴露
- cargo ≥1.77 的 release 隐式 strip=debuginfo 已覆盖「瘦身且不影响生成代码」这一档；再往上的 `strip = "symbols"` 是体积 / 符号暴露决策，不是性能决策
- perf 报告需要符号时别用全 strip：`debug = "line-tables-only"`（rustc 1.71+ 稳定）是 profiling 构建的折中——有行号表、无完整调试信息

### 步骤 4：应用

首选载体是 `Cargo.toml` 的 `[profile]` patch——可版本管理、可 review、随仓库走：

```toml
[profile.release]
lto = "thin"
codegen-units = 1
# panic = "abort"   # 仅最终交付二进制；对外发布的库禁设（见 flag-matrix.md panic 边界）
```

RUSTFLAGS 用于临时实验与全量作用域——target-cpu / target-feature 没有 profile 字段等价物，正式落地写 `.cargo/config.toml`：

```bash
RUSTFLAGS="-C target-cpu=tsv110" cargo build --release    # 0xd01 机型示例
```

作用域坑全列（应用前逐条过）：

- RUSTFLAGS 作用于 cargo 发起的**全部** rustc 调用：workspace 成员 + 依赖 + build script（build.rs，编译期在 host 上运行的构建脚本）+ proc-macro（过程宏，host 侧编译插件）——host 侧同吃（探针实证 build_script_build 行也带该旗标）；target 特定链接旗标可能打断 build script；隔离 host 侧要 `-Zhost-config`（nightly，不推荐生产）
- `cargo rustc -- <旗标>` 只作用最终 crate 不作用依赖：单 crate 实验时依赖侧仍是默认配置，A/B 结论外推前要换 RUSTFLAGS 全量复测
- 优先级：RUSTFLAGS 环境变量 > `.cargo/config.toml` 的 `[build] rustflags` / `[target.<triple>] rustflags`；同一 `-C` 旗标后写覆盖先写
- LTO 只经 `[profile.release] lto =` 配置（false / "thin" / true 或 "fat"）；不要通过 RUSTFLAGS 向 rustc 传 -C lto——绕过 cargo 的 bitcode 协调，链接报错或依赖侧不生效（深析见 flag-matrix.md）
- panic 同理走 `[profile.release] panic = "abort"`；test / bench profile 强制 unwind（cargo 忽略其 panic=abort）

### 步骤 5：验证

- **一次一变量 A/B**：每轮只改一个配置项，其余固定（负载数据、迭代次数、核绑定）
- 优先 `cargo bench`（bench profile 继承 release：opt-level=3 + 隐式 strip=debuginfo）；无 bench 目标时搭最小 `std::time::Instant` 计时 harness（多轮取中位数）：

```rust
use std::time::Instant;
fn main() {
    let data: Vec<u64> = (0..10_000_000u64).collect();
    let t = Instant::now();
    let s: u64 = data.iter().copied().filter(|v| v % 3 == 0).sum();
    println!("elapsed={:?} checksum={}", t.elapsed(), s);
}
```

- **诚实归因——配置收益与代码收益分开记账**：同期有源码改动时收益必须剥离，不得混报
- 记录构建时间变化：lto="thin" 与 codegen-units=1 都有编译代价（CGU=1 失去并行代码生成）；CI 侧可保留默认 profile、发布侧才上激进配置（`[profile.release]` 与自定义 profile + `cargo build --profile <name>`）
- 记录环境（机型 Part ID、核数、负载规模、rustc/cargo 版本）进 verification，保证可复现
- **无实测不给收益结论**：expected_effect 只做方向性表述
- 微架构层深入归因可联动：llvm-mca-analysis（生成汇编的流水线分析）、arm-spe-analysis（SPE 采样定位访存 / 分支 stalls）、register-pressure-analysis（寄存器压力归因）、arm-instructions-query（指令语义查证）

### 步骤 6：输出 JSON 契约

按「## 输出」的契约返回结果；`patch` 是数组，每项 `(target_file, content)` 都可直接落盘，由上游统一写入，本技能不直接改仓库文件。

## 输出

```json
{
  "rust_compiler_tuning_result": {
    "success": true,
    "toolchain": {
      "rustc": "1.85.0",
      "cargo": "1.85.0",
      "target_cpu_resolved": "tsv110",
      "cpu_part": "0xd01"
    },
    "flags_before": {
      "profile": "release",
      "opt_level": 3,
      "lto": false,
      "codegen_units": 16,
      "panic": "unwind",
      "strip_actual": "debuginfo",
      "rustflags_effective": ""
    },
    "flags_after": {
      "profile": "release",
      "opt_level": 3,
      "lto": "thin",
      "codegen_units": 1,
      "panic": "unwind",
      "strip_actual": "debuginfo",
      "rustflags_effective": "-C target-cpu=tsv110"
    },
    "patch": [
      {
        "target_file": "Cargo.toml",
        "content": "[profile.release]\nlto = \"thin\"\ncodegen-units = 1\n"
      },
      {
        "target_file": ".cargo/config.toml",
        "content": "[build]\nrustflags = [\"-C\", \"target-cpu=tsv110\"]\n"
      }
    ],
    "expected_effect": "方向性：打开跨 crate 内联与更大调度自由度，热点分布在跨 crate 泛型边界时收益更大；幅度以 verification 实测为准，无实测不给数字",
    "verification": {
      "method": "cargo bench 一次一变量 A/B（固定负载与核绑定，多轮取中位数）",
      "measured": true,
      "speedup_or_null": "<实测中位耗时比，数字由实测回填；无实测必须为 null>"
    },
    "warnings": [
      "lto=thin 与 codegen-units=1 均增加构建时间（CGU=1 失去并行代码生成）",
      "tsv110 产物不能分发到 ISA 基线低于 ARMv8.2-A 的机型（会 SIGILL）；0xd03/0xd06 可运行，但 tsv110 调度模型与之不匹配，性能需实测"
    ],
    "error_message": ""
  }
}
```

字段说明：

- `toolchain.cpu_part` / `target_cpu_resolved`：步骤 1 决策表的输入与落点（tsv110 / native / 通用基线）；版本必填——profile 语义随 cargo 版本变
- `flags_before` / `flags_after`：只记与本轮评估相关的字段；`strip_actual` 记实际行为（含 cargo ≥1.77 的隐式 debuginfo），不拿文档默认当实际
- `patch` 是数组，可含多个文件；每项的 `target_file` 只允许 `Cargo.toml` 或 `.cargo/config.toml`（同一文件至多一项），`content` 是可直接落盘的配置文本
- `expected_effect`：只做方向性表述（收益面在哪、什么形态的负载收益大）；禁止出现无实测依据的数字
- `verification.speedup_or_null`：实测中位耗时比；未实测必须为 null

失败时 `success=false`，`error_message` 具体说明拒绝或失败原因，其余字段置空或初始值。

## 明确拒绝的情况

- 无 Cargo.toml（非 cargo 工程）
- 分发目标机型混杂且无法按机型分发，仍要求提级 target-cpu（低机型会 SIGILL）
- 要求把内部代号（hip09/hip10/hip11/hip12 这类）当 CPU 名写入配置
- 当前 CPU 型号未知且拒绝保守 native 方案，要求盲指定微架构
- 对外发布的库（rlib / cdylib）要求设 panic=abort
- 无可运行的验证环境（cargo bench 与最小 Instant harness 都跑不了），却要求输出收益结论
- 目标是改 Rust 源码（结构或算法），不是构建配置

## 规则

- **LTO 与 panic 只走 profile 字段**：LTO 经 `[profile.release] lto =`、panic 经 `[profile.release] panic =`；不经 RUSTFLAGS 传对应的 rustc -C 旗标（前者绕过 cargo bitcode 协调，后者波及依赖与下游消费者）
- **实测核对不可省略**：一切「当前配置」结论以 `cargo build -v` 的真实 rustc 命令行为准；cargo 隐式行为（≥1.77 release 隐式 strip=debuginfo）要如实记进 flags_before/after
- **分发边界**：提级 target-cpu 前必须确认部署机型单一或按机型分发；native 编译产物发到更低机型会 SIGILL
- **代号不是 CPU 名**：hip09/hip10/hip11/hip12 这类内部代号不是 rustc 认识的 CPU 名，绝不写进配置；映射只认 Part ID 决策表
- **库不设 panic=abort**：对外发布的 rlib/cdylib 禁设；test/bench profile 强制 unwind
- **std 边界要讲清**：std 非泛型部分预编译、不受 RUSTFLAGS 影响；不向用户承诺「开了旗标 std 也变快」；`-Z build-std` 是 nightly 选项，生产慎用
- **一次一变量**：A/B 每轮只改一项；配置收益与代码收益分开记账；无实测不给数字
- **构建时间是成本**：lto="thin" 与 codegen-units=1 的编译代价必须记录并告知；CI 可保留默认 profile
- **PGO 诚实报告**：两阶段构建配置必须完全一致；收益以 Rust 侧实测为准（C++ 经验量级只作参考，见 flag-matrix.md）
- **结论可复跑**：默认值与行为结论标注探针命令，别人当场可复验
- 本技能只返回 patch 文本（Cargo.toml / .cargo/config.toml 配置段），配置写入由上游 apply-optimization 统一执行；不改源码
- 不做 Git 操作

## 参考资料

- [flag-matrix.md](references/flag-matrix.md)：cargo profile 默认值总表（cargo 1.85 探针实证，含 ≥1.77 隐式 strip 行为）、rustc `-C` 旗标深表、鲲鹏 Part ID → target-cpu 决策表（与 llvm-mca-analysis 的 RUSTC_CPU_MAP 一致）、LTO 深析、panic=abort 边界、std 预编译与 build-std、PGO 全流程、与 C++（compiler-flag-tuning）旗标映射对照、实测数据表（回填中）。
- `cases/skill-integrity/`：tier-A 契约用例（纯 python3 标准库，无需 Rust 工具链）：frontmatter 与 description 上限校验、引用链接核对、15 条方法论锚点、禁止反形态扫描（内部代号写入 target-cpu、经 RUSTFLAGS 或 config.toml rustflags 传链接时优化旗标，三种拼写族正则覆盖）、profile 默认值与鲲鹏决策表复算（内置独立基准、决策列单元格级比对，防被检文件自证）、六项负向自检（破坏必须全部被捕获）、敏感内容看护；fail-closed 判定链（结果文件先重置、catch-all、退出码门）。
- `evals/`：评估用例集——6 条触发判定查询（Rust 编译配置调优应触发；C++ 编译选项、Rust 源码改写不触发）+ 5 条问答评测（release 默认配置的收益面、std 预编译边界、内部代号拒绝写入、rlib 禁设 panic=abort、tsv110 产物的分发边界）。
