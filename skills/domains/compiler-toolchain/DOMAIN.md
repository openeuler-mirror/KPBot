# 编译器与工具链域

编译选项、PGO / BOLT、Rust 编译器、覆盖率、源码变换（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。本域目录随技能从各包目录迁入而建立；技能一律按名引用，安装后与其他技能平铺同级。

## 成员

| Skill | 职责 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|
| [`arm64-gcc-pgo-tuning`](arm64-gcc-pgo-tuning/SKILL.md) | 仅在用户主动要求 PGO 或显式调用 /arm64-gcc-pgo-tuning 时，对 Linux ARM64 上可重编译的通用 C/C++ 库执行 GCC 插桩 PGO 实验 |
| [`compiler-flag-tuning`](compiler-flag-tuning/SKILL.md) | 调优编译选项以充分利用鲲鹏硬件能力，包括 -march、-ffast-math、LTO、PGO、strip 二进制优化等 |
| [`compiler-optimization`](compiler-optimization/SKILL.md) | 根据热点函数、topdown/PMU、构建日志、二进制反汇编和源码可变更边界，分析编译器版本、架构参数、LTO、PGO/AutoFDO、代码布局、向量化、原子/CRC 指令和源码配套优化，作为 kpbot-app-tuner 的子 skill 使用（内部子技能，父技能 `kpbot-app-tuner`） |
| [`gcov-coverage-analysis`](gcov-coverage-analysis/SKILL.md) | 覆盖率 HTML 驱动的性能优化点识别 |
| [`rust-compiler-tuning`](rust-compiler-tuning/SKILL.md) | 工作场景：Rust cargo 工程的编译器与代码生成配置调优——cargo profile （opt-level/LTO/codegen-units/panic/strip）、RUSTFLAGS 与 -C target-cpu/target-feature 的鲲鹏映射、PGO |

## 目录约定

- 技能直接平铺为 `skills/domains/compiler-toolchain/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。
- 新增成员只在本文件登记；`skill.yaml` 以 `domain: compiler-toolchain` 声明位置、以 `package` 声明所属发布包。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`skills/domains/compiler-toolchain/**`
