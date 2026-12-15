---
name: compiler-optimization
description: 根据热点函数、topdown/PMU、构建日志、二进制反汇编和源码可变更边界，分析编译器版本、架构参数、LTO、PGO/AutoFDO、代码布局、向量化、原子/CRC 指令和源码配套优化，作为 kpbot-app-tuner 的子 skill 使用。也覆盖 A+K 场景（昇腾 NPU + 鲲鹏 CPU）的编译优化，包括毕昇编译器选型、Python/PyTorch/torch_npu 的 LTO/PGO 编译优化，以及 BRBE/CSSPGO 采样式 PGO 备选路径（免插桩，perf+llvm-profgen 采集）。
---

# Compiler Optimization

当证据显示性能仍可能受编译器、编译选项、代码生成或源码形态影响时使用本子 skill。分析阶段只生成候选动作；重编译、替换二进制、打补丁、切换运行库都必须回到主流程串行执行验证阶段。

## 何时触发

满足任一条件即进入本 skill：

- topdown 显示 Frontend Bound、Bad Speculation、I-cache/ITLB、branch miss 或代码布局问题。
- 热点函数落在 CRC/checksum、atomic/lock、memcpy/memset、字符串、加密、数学、循环、解析或第三方库代码生成路径。
- 当前二进制使用通用架构参数，或 `-mcpu/-march/-mtune` 与 CPU flags、热点路径不匹配。
- 项目允许重编译，且可能通过 PGO、AutoFDO、LTO、ThinLTO、BOLT、目标平台编译器释放收益。
- ARM/aarch64、鲲鹏、Graviton、Grace 等平台需要验证 LSE、CRC、NEON/SVE、crypto 或平台编译器。
- 用户询问 Python/PyTorch/torch_npu 编译优化、毕昇编译器选型、AI 训练推理框架编译参数。
- 用户要求编译优化 A+K 场景（昇腾 NPU + 鲲鹏 CPU）下的 Python/PyTorch/torch_npu。

## 必读 Reference

按需加载：

- 通用编译优化策略、知识库技术与案例、输出契约：`references/compiler-playbook.md`
- ARM64 编译选项 5 阶段操作工作流（项目分析→CPU特性检测→运行时分析→优化配置生成→验证）：`references/compiler-option-playbook.md`
- MySQL ARM64/LSE/CRC 专项、补丁和二进制等价门控：`references/mysql-arm64-playbook.md`
- MySQL LSE outline-atomics：方法见 `references/mysql-arm64-playbook.md`「LSE Atomics」节（`-moutline-atomics` 入 CMAKE_C_FLAGS；补丁按目标版本现场生成）
- A+K 场景毕昇编译器自动化编译脚本（BiSheng Python/PyTorch/torch_npu LTO+PGO 编译流程，含 css_pgo BRBE 路径）：`scripts/ak_compile_optimize.sh`
- A+K 训练场景全链编译实战（源码获取/毕昇安装/容器处理/ABI 双栈共存/rpath）：`references/ak-compiler-playbook.md`
- BRBE/CSSPGO 采样式 PGO（免插桩备选路径：gen/collect/use 三段流程、决策矩阵、与插桩 PGO 的优劣对比、实测数据）：`references/csspgo-brbe-playbook.md`
- torch_npu Wheel 打包（setuptools≥84 绕过 build_py 导致 csrc/include/third_party 缺失）、BdistWheelBuild 修复、增量 vs 全新构建、whl 内容指纹与多机一致性：`references/torchnpu-wheel-packaging-playbook.md`
- 公共依赖、perf/PMU 权限和降级：`../kpbot-app-tuner/references/prerequisites.md`

> **⚠️ 涉及 A+K 场景（昇腾 NPU + 鲲鹏 CPU）的 Python/PyTorch/torch_npu 编译优化时，必须加载 `references/ak-compiler-playbook.md`。**
> 毕昇编译器选型、编译参数、LTO/PGO 配置、编译顺序依赖均以经验库为准。

## Input Modes

本 skill 支持两种入口：

### 独立运行（standalone）

- **触发**: 未提供 `evidence_snapshot_dir` 和 `environment_backup_dir`
- **行为**: 自采集编译环境信息（编译器版本、当前二进制编译方式、Python/PyTorch/torch_npu 版本等）
- **压测用例**: 采集后主动询问。有压测用例则走 precise 模式（编译前基线 → 编译 → 复测 → 收益对比 → 保留/回退）;无则走 quick 模式（只给推荐，标注 verified=false）
- **执行**: 逐项询问用户编译范围和优化手段

### 主SKILL调用（subagent）

- **触发**: 主SKILL 提供了 `evidence_snapshot_dir` 和/或 `environment_backup_dir`
- **行为**: 直接读取主SKILL 已采集的证据
- **执行**: 不执行,输出 candidate_actions 供主SKLL 处理

## 输入证据

优先使用本轮 `current_run_id` 的当前证据：

- `perf report`、火焰图、topdown、`perf stat`、PMU 事件可用性诊断。
- 构建系统、编译器版本、构建命令、`CFLAGS/CXXFLAGS/LDFLAGS`、CMake cache、链接器。
- CPU 架构、flags/features、虚拟化/容器限制。
- `readelf -A`、`objdump -d`、`perf annotate`、`nm`、编译器 vectorization/optimization report。
- 源码是否允许修改、热点函数对应源码文件、三方库源码或构建方式。
- 基线二进制身份：版本、hash、`/proc/<pid>/exe`、启动参数、链接库和配置。

## 采集脚本

- `scripts/perf_hotspot.sh <pid> [duration] [output_dir] [-k]` — 采集 ARM64 热点函数（flat top 50 文本），用于编译选项推荐。仅只读采集，不修改环境。加 `-k` 保留 `perf.data` 供火焰图/离线二次分析（默认删除以省空间）。
  - 用法详见 `references/compiler-option-playbook.md` 阶段 3。
- `scripts/brbe_env_check.sh [--container <name>] [--workdir <dir>] [--json-only]` — BRBE/CSSPGO 收益验证前置门控（只读）：鲲鹏 CPU/昇腾 NPU(/dev/davinci*)/CANN/毕昇/llvm-profgen/BRBE 硬件（**真实分支栈校验，非 perf 退出码**）、当前 torch 栈编译器身份（readelf .comment）、磁盘。逐项 PASS/FAIL + JSON 总结（`ready|blocked` + blocked_reasons + next_steps）。
  - **NPU 检出语义（KPBOT_SOURCE_CANN 环境变量）**：默认 `0`——npu-smi 判定仅认 `/dev/davinci*` 设备节点或已在 PATH 中的 npu-smi，**不会** source CANN `set_env.sh` 深度探测（保证检测及其 UT 在任何宿主上结果一致）。CANN 已安装但未 source 的宿主（如未初始化的登录 shell）且无 `/dev/davinci*` 的容器场景，需显式 `KPBOT_SOURCE_CANN=1` 启用深度探测；`--container` 模式下该开关经 `docker exec -e` 传入容器内生效。
- `scripts/brbe_ab_benchmark.sh` — A/B 收益验证 harness：`--mode run --label <baseline|gen|use> --cmd "<压测命令>" [--rounds 5] [--metric-regex 'tok/s']` 多轮压测+指标提取+均值/CV 统计；`--mode compare` 增益判定（accept / reject(gain<=noise) / reject(below_min_gain) / regression→rollback），对应候选动作 `rejection_criteria`。
  - 目标节点完整验证序列（门控→基线→gen→collect→use→compare）见 `references/csspgo-brbe-playbook.md`。
- `scripts/ak_compile_optimize.sh --env-snapshot <dir>` — 环境指纹快照：解释器/编译器/ABI/关键 so sha256/pip freeze 指纹/CANN 版本/关键环境变量 → `<dir>/env_snapshot.json`。
- `scripts/ak_compile_optimize.sh --env-verify <dir>` — 当前环境与历史快照逐键对比；**编译/优化前后各快照一次，A/B 前先校验**，差异键即"优化数据不可复现"的风险来源（precise 模式基线-复测一致性门禁的一部分）。
- `scripts/ak_profile_workload.py` — PGO 标准采集负载模板（CPU 路径）：四形态（matmul/小算子/MLP前后向/排序）可参数化加权，防"窄负载 profile 导致 PGO2 把未覆盖路径判冷去优化"（实测：matmul-only profile 使 torch.sort 比 gcc 慢 66%，混合形态反超 11%）。`--profile_use` 前的 `check_profile` 形态执行门禁会校验 manifest 声明的形态计数（防采集早退/形态未执行，集中度仅作建议值）。

## 分析流程

1. **确认收益空间**
   - 若 perf/PMU 不可用，明确降级范围；不能假设编译优化有效。
   - 若 Retiring 已高且热点已是平台快路径，优先把收益空间转给应用算法或配置。
   - **收益空间确认必须对照经验库实测锚点，不得只做减法**：hostbound NPU 场景历史实测——解释器层 LTO+PGO **+71.6%**、PyTorch/torch_npu dispatch 层 **+13.3% 增量**、CPU 算子 LTO **-26%/-11%**。热点形态匹配 PGO 甜点（解释器/dispatch/分支密集）时按锚点预期，**不得按热点占比线性折算收益**（实测教训：6.4% 解释器占比被折算成 0.4-0.7% 收益而停止，实际 -9.16% staged——解释器加速缩短全部经它派发的路径，见「候选排除纪律」7/8）。

2. **A+K 场景识别（两步判断）**

   **第 1 步: 判断是否为 AI 训练推理场景**

   Agent 从用户提示词中匹配以下关键词:
   - 框架/工具: PyTorch、torch_npu、MindSpore、MindSpeed、CANN、Transformers、vLLM、DeepSpeed
   - 场景: 模型训练、推理、大模型、大语言模型、fine-tune、预训练、微调、多模态、serving、推理服务
   - 硬件: Atlas、昇腾、Ascend、NPU
   - 编译: 毕昇编译器、BiSheng、Python 编译、PyTorch 编译、torch_npu 编译、LTO、PGO

   命中任一关键词 → 判定为 AI 训练推理场景，进入第 2 步。
   未命中 → 询问用户应用场景类型，用户回答 AI 训练推理 → 进入第 2 步；否则按通用编译优化流程处理。

   **第 2 步: 检测硬件是否为 Ascend NPU + 鲲鹏 CPU**

   Agent 用 Bash 工具检测昇腾 NPU 设备（**不要用 `lspci "processing accelerators"`**：该 PCI 类别是通用"加速器"，会命中 HiSilicon ZIP 压缩引擎，从而把**无 NPU 的机器误判为有 NPU**）：

   ```
   bash -c 'ls /dev/davinci[0-9]* 2>/dev/null | head -1; command -v npu-smi 2>/dev/null'
   ```

   有 `/dev/davinci*` 设备节点（或 `npu-smi` 可见）才是真昇腾 NPU —— ZIP 压缩引擎不会产生 `/dev/davinci*`。

   CPU 是否为鲲鹏通过 `lscpu`（`Vendor ID: HiSilicon`）确认。

   - NPU 检测到 + CPU 为鲲鹏 → 判定为 A+K 场景，加载 `references/ak-compiler-playbook.md`，进入步骤 2a
   - 不匹配 → 按通用编译优化流程处理

   **2a. 编译范围判断与顺序管理（A+K 场景专用）**

   加载 A+K 编译经验库后，Agent 判断编译范围:

   - 用户明确指定组件（如"帮我优化 PyTorch 编译"）→ 只编译指定组件
     - 检查前置依赖：编译 PyTorch 需 Python 为毕昇版；编译 torch_npu 需 PyTorch 为毕昇版
     - 前置依赖满足 → 直接编译指定组件
     - 前置依赖不满足 → 提示"当前 Python/PyTorch 非毕昇编译，建议先编译前置组件"，用户可选择继续或跳过
   - 用户未指定组件（如"优化 A+K 场景的编译"）→ 推荐完整组合编译（Python → PyTorch → torch_npu）
     - 向用户展示组合方案，用户可选择全编或只编部分

   编译顺序规则:
   - Python → PyTorch → torch_npu（严格顺序）
   - 允许从中间开始（前置依赖已满足时）
   - 前一个未完成不能开始下一个（组合编译时）

3. **先证实当前二进制**
   - 记录编译器、选项、架构属性、目标实例身份和运行二进制路径。
   - 确认建议参数是否真的进入目标二进制，而不是只出现在命令行或历史日志。
   - A+K 场景下：确认当前 Python/PyTorch/torch_npu 的编译方式（是否毕昇编译、是否已开 LTO/PGO）

4. **三层诊断**
   - 编译选项层：`-O2/-O3`、`-mcpu/-march/-mtune`、LTO、PGO、宏、链接器。
   - 代码生成层：指令、内联、向量化、LSE/CRC/crypto、函数布局。
   - 软件实现层：runtime dispatch、数据布局、循环/分支/锁/原子/批处理粒度。

5. **生成候选动作**
   - 每个动作必须有适用前提、构建命令、验证命令、功能 smoke test、性能 A/B、回退路径和不采纳条件。
   - 若需要源码修改且 `source_change_allowed=false`，只能进入 `blocked_source_candidates`。
   - A+K 场景下：根据经验库的优化手段决策表排序候选动作（LTO 优先于 LTO+PGO，按编译顺序排列）。
   - PGO 路径选择：默认插桩 PGO（`lto_pgo`）；仅当无法部署插桩版（只能对生产进程采样）或需要低侵入快速验证时，才把 BRBE/CSSPGO（`css_pgo`）列为候选，选型规则见 `references/csspgo-brbe-playbook.md` 决策矩阵。

## 候选优先级

1. 低风险构建事实修正【category=build_fact_check】：确认 `-O3` 未被构建系统覆盖、目标架构 flag 真正生效、链接器/库一致。
2. 热点匹配的架构能力【category=arch_flags】：ARM LSE/CRC/NEON/SVE/crypto，x86 SSE/AVX/AVX2/AVX-512，按机器池可移植性评估。
3. Profile-guided 路径【category=pgo/lto】：PGO、AutoFDO、ThinLTO/LTO、BOLT 或函数布局，仅在 profile 代表性可验证时进入。
4. 编译器选型【category=compiler_upgrade】：GCC 版本升级、LLVM/Clang、BiSheng/GCC for openEuler，必须做 ABI/功能/性能回归。
5. 源码配套【category=source_patch】：runtime dispatch、构建宏、热点循环、数据布局、锁/原子模型，按风险分层。

### 候选排除纪律（耗时/成本裁决权归属用户）

实测教训（DSv4 hostbound E2E，2026-11-17）：主 agent 曾在任务包中以"时间预算与供应链不可行"预排除 torch/torch_npu 重编译——但用户从未设时限、供应链假设源自旧实验未现场验证、且引用 LTO-only 负收益证据与被拒的 LTO+PGO 配置错配（同案例 LTO+PGO 为正收益）。编译候选的排除权受以下纪律约束：

1. **耗时不是拒绝理由**：用户未设时限时，预计耗时长短不得作为排除编译候选的依据——耗时属**用户裁决维度**。本规则与 references/ak-compiler-playbook.md「编译耗时纪律」的执行层规则（禁止因耗时跳过/缩短已开始的编译）共同覆盖决策层与执行层。
2. **正收益候选必须保留**：有正收益证据（热点匹配 + 同类场景实测收益）的重编候选必须进入 candidate_actions 呈现，不得在任务包/分析层静默排除。
3. **证据对齐**：拒绝某配置必须引用**该配置自身**的负收益证据——拒绝 LTO+PGO 不得引用 LTO-only 数据。
4. **可行性假设当次验证**：供应链/环境类"不可行"必须现场探测核实；历史经验只能作为待验证假设标注，不得直接当硬约束。
5. **高成本候选上浮**：正收益但实施成本高（重编译类、预计耗时超阈值、或可行性无法现场确认）的候选，生成成本-收益卡片（预计耗时/收益依据/风险/回退）交用户裁决——主流程按"成本等级升级"回到用户确认门控，不得静默拒绝。
6. **报告披露义务**：change_scope 含 compiler 却被排除的编译候选，报告必须列"已排除项 + 依据 + 推翻条件"（如"提供源码链可重评估 torch 重编"）。
7. **经验库实测优先于 agent 估算**：收益估算与经验库实测案例冲突时，以经验库为预期锚点、A/B 实测为最终裁决——**不得以自行推算的低估算直接 stopped/拒绝**。实测教训（DSv4 首次 E2E，2026-11-13）：agent 估算"Python 解释器占 6.4% → PGO 收益 0.4-0.7% < 1% 阈值"而停止编译优化；经验库同类 hostbound 场景实测为 Python LTO+PGO **+71.6%**，后续 E2E 实测该层 **-9.16% staged（参与 -21.9% 累计）**——估算偏差 10 倍以上，预期收益因估算未验证。热点占比 ≠ 该层优化后对端到端的影响占比（解释器加速会同时缩短全部经它派发的路径）。
8. **机制性不适用只降级、不单独停止**："热点是忙等/IO 等待，编译无收益机制"类机制推理只能**降低候选优先级**，不得单独作为 stopped 依据——等待路径周边的派发/调度/解释器代码仍可能显著收益（同案例实证：ReadQueue 忙等结论下，解释器层优化仍产出 -9.16%）；stopped 必须有实测证据（A/B 已做且无收益），纯推理只能标注"低优先级/待验证假设"并保留候选。

## 二进制等价门控

任何重编译、补丁或替换二进制候选，在正式收益归因前必须记录：

- 源码来源、branch/tag/commit、补丁路径、构建日志。
- 基线与候选二进制版本、hash、构建选项、链接库、启动参数、配置差异。
- 候选启动后的 `/proc/<pid>/exe`、`cmdline`、`maps`、端口和健康检查。
- 代码生成证据和功能 smoke test。

若候选同时改变了源码、配置、运行库、数据目录、cpuset、NUMA 绑定或启动参数，本轮只能标记为 `confounded_binary_test`，不得把收益直接归因给编译动作。

## 输出字段

subagent 模式下，输出 JSON 必须同时满足主流程 merge gate（`../kpbot-app-tuner/scripts/merge_subagent_results.py` 对 14 个顶层字段做硬校验，缺一即被拒）——编译域字段放在 `findings` 内。

**顶层必填字段**（主 SKILL 契约，见 `../kpbot-app-tuner/references/subagent-orchestration.md`「Subagent 输出 JSON」）：

- `subskill_name`、`current_run_id`、`current_evidence_status`（必须为 `current` 才能输出候选动作）
- `status`（`ok`/`degraded`/`blocked`/`failed`）、`confidence`（`high`/`medium`/`low`）、`analysis_timestamp`（ISO 8601）
- `evidence_sources`、`findings`、`candidate_actions`、`required_evidence`、`fallback_notes`、`timing`
- `subagent_id`、`result_path`
- `independent_analysis_confirmation`（声明独立执行了本 SKILL 完整流程）、`steps_covered`（覆盖的分析步骤与手段类别——须覆盖 `build_fact_check`、`arch_flags`、`pgo`、`lto`、`compiler_upgrade`、`source_patch` 六类，`verify-skill-completeness` 会校验；被明确排除的类别在 `fallback_notes` 说明理由）

**`findings` 内的编译域字段**：

- `compiler_profile_mode`
- `recommended_compiler`
- `recommended_arch_flags`
- `arch_flag_gap`
- `codegen_verification`
- `profile_guided_candidates`
- `source_change_candidates`
- `blocked_source_candidates`
- `binary_equivalence_check`
- `confounded_binary_test`
- `further_compiler_optimization_potential`
- `next_round_candidate`

若证据不足，输出 `status=degraded|blocked` 和最小补采命令。不要仅凭知识库案例承诺固定收益；收益必须由当前 workload A/B 验证。

## Candidate Action Contract

每个 `candidate_actions[]` 必须包含 `action_id`、`title`、`category`、`priority`、`change_mode`、`requires_root`、`risk`、`implementation_plan`、`validation_plan`、`rollback`、`expected_effect`、`expected_gain_metric`、`rejection_criteria` 和 `evidence_refs`（字段名与 `../kpbot-app-tuner/scripts/merge_subagent_results.py` 的 REQUIRED_ACTION_FIELDS 逐字对齐；模板见 `references/compiler-playbook.md`）。存在互斥/替代关系的动作（如 LTO vs LTO+PGO vs 编译器升级、同函数只能选其一的 flag 组合）必须声明 `mutually_exclusive_with`，供主流程排程时识别。重编译、补丁、PGO/LTO/BOLT、编译器切换和二进制替换必须在 rollback 中记录恢复基线二进制、配置、运行库和目标实例身份复核步骤。

## NPU 推理 PGO Profile 采集

NPU 推理场景的 PGO profile 采集与 CPU 通用场景有本质区别，必须用真实推理负载在 instrumented build 上运行采集，不能用传统 `perf record` / `perf cpi` 栈采样替代。

### 为什么不能用传统 perf 采样

- NPU 算子在 device 侧（NPU 上）执行，host 侧 `perf` 只能采到 CPU 侧的 launch/wait/拷贝路径，采不到算子内部热点。
- PGO 需要的是"哪些函数被调用、调用频率、分支走向"，而 perf 栈采样给的是"CPU 上热点函数排名"，两者目标不同。
- 因此 NPU 推理 PGO 必须用编译器插桩（`-fprofile-generate`）+ 真实负载运行的方式采集。

### vLLM 推理 PGO 采集流程

完整流程（针对 PyTorch + torch_npu 两层）：

```
1. 编译 PGO1 instrumented 版本
   - PyTorch: -flto=thin -fprofile-generate=/tmp/profile
   - torch_npu: --enable_lto --enable_pgo=1
   - 安装到运行环境（pip install --force-reinstall --no-deps）

2. 启动 vLLM 服务，用真实模型和请求负载运行
   export LLVM_PROFILE_FILE=/tmp/profile/default_%m.profraw
   export OMP_PROC_BIND=false
   # 启动 vLLM 服务（真实模型，如 qwen2.5-1.5b）
   # 用真实请求负载压测，覆盖主要推理路径（prefill/decode）

3. 收集 .profraw 文件，合并为 .profdata
   llvm-profdata merge /tmp/profile -o /tmp/profile/default.profdata

4. 用 profdata 编译 PGO2 版本
   - PyTorch: -flto=thin -fprofile-use=/tmp/profile/default.profdata
   - torch_npu: --enable_lto --enable_pgo=2
   - 安装到运行环境
```

### vLLM v1 多进程 PGO 采集（实战要点）

> **上述基础流程在 vLLM v1 多进程模型（APIServer/EngineCore/Worker）下不适用**：CANN 子进程初始化会重建环境变量，导致 `LLVM_PROFILE_FILE` 丢失、Worker 不落盘，需 `sitecustomize.py` 注入 + 全进程一次性 SIGINT 刷盘。完整实战细节（排查命令、PGO2 不再产 profraw、多机一致性坑）见 `references/ak-compiler-playbook.md` § 多机分布式 vLLM PGO 采集与多机一致性实战坑（A+K 场景必读，见"必读 Reference"）。

### Profile 必须匹配目标负载

实战对比（Ascend910 + vLLM qwen2.5-1.5b）：

| Profile 来源 | 收益（相对 PGO1 基线） | 说明 |
|-------------|---------------------|------|
| 通用 profile（非目标负载采集） | 基准 | profile 与目标负载不匹配 |
| qwen2.5-1.5b 真实推理负载 profile | +1.33% | profile 与目标负载匹配 |

- 用目标模型 + 目标请求形态采集的 profile，PGO2 收益显著高于通用 profile。
- profile 采集时必须覆盖推理主要路径：prefill、decode、KV cache 读写、sampling。
- 若服务有多种请求形态（不同 seq length、batch size），采集时应混合覆盖，否则 PGO2 只优化到部分路径。

### Profile 覆盖率指标

采集后用 `llvm-profdata` + `llvm-cov` 评估 profile 质量：

```
llvm-profdata show /tmp/profile/default.profdata -o text | head
# 关注: 函数覆盖率、最大函数计数、总计数

llvm-cov export -instr-profile=/tmp/profile/default.profdata \
  -object <libtorch_cpu.so 路径> -summary-only > coverage.json
```

实战指标（qwen2.5-1.5b profile）：

| 指标 | 实测值 | 说明 |
|-----|-------|------|
| profdata 大小 | 97MB | PyTorch + torch_npu 合并 |
| 覆盖函数数 | 242610 | PyTorch libtorch_cpu.so + torch_npu libtorch_npu.so |
| libtorch_cpu.so 大小（PGO2 产物） | 218MB | ThinLTO + PGO2 |
| libtorch_npu.so 大小（PGO2 产物） | 108MB | ThinLTO + PGO2 |

- 函数覆盖率过低（< 30%）→ profile 代表性不足，PGO2 收益打折，应延长采集时间或增加负载覆盖。
- 热点函数命中率低 → 推理主路径未走 instrumented build，检查是否真的安装了 PGO1 版本。

### CPU 算子负载的 LTO/PGO 实测校准（鲲鹏950/毕昇5.2.0/pytorch2.5.1，2026-11-17）

纯 CPU 算子负载（matmul/elementwise/sort/autograd，64 线程，gcc -O3 为基线）上的分解实验结论：

- **收益主力是 ThinLTO**：毕昇 LTO-only 即得 matmul -26%、sort -11%；本负载集上 **PGO 净贡献 ≈ 0**（数值内核循环静态优化已充分——与下文 NPU/vLLM 场景的 PGO 收益不矛盾：解释器/dispatch 路径分支密集才是 PGO 甜点）。
- **PGO 的风险面实测成立**：窄 profile（matmul-only）使未覆盖路径 sort 劣化 66%（LTO-only 无此问题）。采集必须用 `scripts/ak_profile_workload.py` 多形态覆盖，`check_profile` 的形态执行门禁会校验 manifest 声明的形态计数。
- **ThinLTO 在 autograd 路径有固有退化**（MLP 前后向 +43% vs gcc，LTO-only 即有，与 profile 权重无关——权重实验已证伪冷路径假设）。
- **`-mcpu=native` 在毕昇 5.2.0 上净有害**：SVE 自动向量化使 autograd 路径 3.2× 劣化（SVE 缺陷家族比 ReduceOpsKernel 崩溃更广）。`AK_ARCH_FLAGS` 默认关闭，启用前必须多负载基准验证。

决策指引：CPU 算子密集型目标 → `--optimize lto` 优先，PGO 按需且必须过窄 profile 警惕 + 多负载验收；解释器/dispatch 密集（Python/torch_npu/vLLM）→ LTO+PGO（实战数据支撑）。

### PGO 是必须的，不能省

实战对比（Ascend910 + vLLM qwen2.5-1.5b，相对 PGO1 基线）：

| 编译方式 | tok/s | 相对基线 |
|---------|-------|---------|
| 纯 ThinLTO torch_npu（无 PGO） | 86.18 | -22.4% |
| ThinLTO + PGO torch_npu | 125.71 | +0%（满收益） |

- 纯 ThinLTO（无 PGO）不仅没收益反而退步 22.4%，说明 torch_npu 在无 profile 引导下 ThinLTO 的内联/布局决策劣于原版。
- NPU 适配层有大量 device launch 路径，ThinLTO 的跨模块内联若无 profile 引导，可能把冷路径内联进热路径。
- **结论：NPU 推理场景 torch_npu 必须 PGO，不能只做 ThinLTO。**

## BRBE/CSSPGO 采样 PGO（css_pgo 备选路径）

BRBE（Branch Record Buffer Extension）是 ARM 硬件分支记录扩展；CSSPGO 用 `perf` BRBE 采样 + `llvm-profgen` 生成 sample profile，**免插桩**即可指导编译（`-fprofile-sample-use`）。定位是插桩 PGO 的低侵入备选，不是替代。

### 决策规则

| 条件 | 选择 |
|---|---|
| 默认 / 追求最大收益（插桩版可部署、负载可复现） | 插桩 PGO（`lto_pgo`）——torch 侧比 BRBE 多约 3~4%，实测 +18.1% vs +15.1% |
| 无法把插桩版装进目标环境，只能对现有生产进程采样 | `css_pgo` |
| 插桩多进程刷盘坑不可解（vLLM v1 子进程环境重建，无法注入 sitecustomize.py） | `css_pgo`（perf -p 逐进程采样，无环境变量依赖） |
| 低侵入快速验证编译器迁移收益 | `css_pgo` |
| Python 侧单独评估 | 两者等价（实测差异噪声级 +0~0.4%） |
| 磁盘敏感（gen 产物需完整 -g：torch whl 972MB / .so 2.9GB）或无 llvm-profgen / 无 BRBE 硬件 | 插桩 PGO |

### 脚本用法

```
# gen：伪探针 + 完整 -g 构建（产物含 DWARF，供 llvm-profgen 枚举函数）
ak_compile_optimize.sh --component pytorch --optimize css_pgo --stage gen --source-dir <dir>
# collect：附加采样运行中的 gen 版进程（只读，不需源码/编译环境）
ak_compile_optimize.sh --component pytorch --optimize css_pgo --stage collect --pid <pid> --binary <gen产物.so> [--duration 90] [--page-size 65536]
# collect 离线模式：短生命周期命令用 perf 包裹执行（命令执行期间采样，--duration 不适用）
ak_compile_optimize.sh --component pytorch --optimize css_pgo --stage collect --cmd "<命令>" --binary <gen产物.so>
# use：用 sample profile 重编译（去 -g，必须保留 -fpseudo-probe-for-profiling）
ak_compile_optimize.sh --component pytorch --optimize css_pgo --stage use --source-dir <dir>
```

- profile 产物：`<profile-dir>/<component>.spgo.profraw`（可用 `--css-profile` 覆盖）。
- 必读坑（完整清单见 `references/csspgo-brbe-playbook.md`）：共享库必须完整 `-g`（`-gline-tables-only` 不够）；use 阶段必须保留 `-fpseudo-probe-for-profiling`（Python 的 LDFLAGS 也要带，否则 profile 被忽略）；`-page-size` 须与目标 OS 页大小一致；vLLM v1 采集须选对进程（Worker 承担算子计算）。
- **`--binary` 与 perf mmap 事件名必须一致**：`llvm-profgen` 按 mmap 事件里的文件名匹配二进制，传软链（如 `python3 -> python3.10`）会**静默产出 0 字节空 profile**。collect 阶段已自动 `readlink -f` 解析真实路径并交叉校验 mmap 名，不匹配直接报 `binary_mmap_mismatch`。
- **use 阶段必须真正重编**：复用 gen 的 `--source-dir` 时 `make` 会跳过重编、静默沿用 gen 产物。脚本已强制 `make clean`；仍推荐 gen/use 分树（更快且无 configure 残留）。
- 实测数据（鲲鹏+昇腾 vLLM，8 配置同窗口对比、决策根因分析）见 `references/csspgo-brbe-playbook.md`。

## vLLM 算子编译优化

vLLM 包含 C++/CUDA 扩展算子（attention、layernorm、activation、rotary embedding 等），在 NPU 场景下由 vLLM-Ascend 适配层用 AscendC/C++ 实现对应 NPU 算子。

### vLLM 算子结构

| 算子类别 | CPU/GPU 实现 | NPU 实现（vLLM-Ascend） |
|---------|------------|----------------------|
| attention | FlashAttention / xformers | AscendC flash attention |
| layernorm | CUDA kernel | AscendC kernel |
| activation | CUDA kernel（silu/gelu） | AscendC kernel |
| KV cache | paged attention | paged attention NPU 版 |
| sampling | CUDA kernel | AscendC kernel |

### NPU 场景编译优化点

- **算子内联**：vLLM-Ascend 的 C++ 适配层调用 torch_npu op，跨层内联能减少 dispatch 开销。
- **LTO**：vLLM-Ascend 的 .so 用 `-flto=thin` 编译，与 PyTorch/torch_npu 一致。
- **目标架构参数**：aarch64 + SVE，`-mcpu=native -march=armv8.6-a+sve2+bf16`。
  说明：`-mcpu` 交给编译器自适应（脚本 `--mcpu auto` 默认）——`-mcpu=native -###` 解析出具体型号才采用，解析为 `generic` 则不添加；实测依据与候选型号数据见 `references/csspgo-brbe-playbook.md`。
  `-march` 是显式特性集，与 `-mcpu` 同时出现时以两者交集为准，需实测确认无冲突。
- **PGO**：理论上可用 PyTorch/torch_npu 同一份 profdata 覆盖 vLLM-Ascend 算子路径。

### 编译命令（vLLM-Ascend，理论路径）

```
export CC=clang
export CXX=clang++
export CMAKE_C_FLAGS="-flto=thin -fuse-ld=lld -mcpu=native -march=armv8.6-a+sve2+bf16"
export CMAKE_CXX_FLAGS="-flto=thin -fuse-ld=lld -mcpu=native -march=armv8.6-a+sve2+bf16"
# 若做 PGO:
# export CMAKE_C_FLAGS="${CMAKE_C_FLAGS} -fprofile-use=/tmp/profile/default.profdata"
# export CMAKE_CXX_FLAGS="${CMAKE_CXX_FLAGS} -fprofile-use=/tmp/profile/default.profdata"

cd vllm-ascend
pip install -e . --no-build-isolation
# 或:
# python setup.py bdist_wheel && pip install dist/*.whl --force-reinstall --no-deps
```

### 实战收益说明

实战（Ascend910 + vLLM qwen2.5-1.5b，+94.5%）中 vLLM 本身未重编译，收益主要来自 PyTorch/torch_npu 重编译：

| 优化轮次 | 动作 | tok/s | 累计收益 |
|---------|------|-------|---------|
| 基线 | gcc 预编译版 | 64.63 | 0% |
| C6 | BiSheng 编译 Python LTO+PGO | 110.92 | +71.6% |
| C7 | PyTorch ThinLTO+PGO + torch_npu ThinLTO+PGO + BiSheng tcmalloc | 125.71 | +94.5% |

- vLLM-Ascend 算子层有增量空间，但优先级低于 PyTorch/torch_npu（后两者是基础库，影响所有算子 dispatch 路径）。
- 若 PyTorch/torch_npu 已优化到顶，再考虑 vLLM-Ascend 重编译。
- vLLM-Ascend 重编译需 profile 覆盖其算子调用路径，可复用 PyTorch/torch_npu 的 profdata。

## torch_npu Adapter 编译

torch_npu 是 PyTorch → CANN 的适配层，把 PyTorch op 调用转译为 CANN ge_graph 或 npugraph_ex 执行图。

### 编译期图执行模式选择

| 模式 | 编译开关 | 说明 |
|-----|---------|------|
| ge_graph | 默认 | 通过 GE（Graph Engine）构图执行 |
| npugraph_ex | `-DENABLE_NPU_GRAPH_EX=ON` | 实验性 NPU 图执行，部分算子融合更激进 |

- 推理场景默认 ge_graph 即可。
- 若开启 npugraph_ex 需 CANN 版本匹配，且需回归验证算子融合正确性。

### ThinLTO + PGO 编译参数

编译命令与 PGO1/PGO2 两阶段完整流程见 `references/ak-compiler-playbook.md`「编译优化-torch_npu」（`bash ci/build.sh --python=<版本> --enable_lto --enable_pgo=1/2`，`--python` 从 `python3 --version` 采集不硬编码）。

参数说明：

| 参数 | 作用 | 必要性 |
|-----|------|-------|
| `--enable_lto` | 开启 ThinLTO | 必须（NPU 推理场景） |
| `--enable_pgo=1` | 一次编译（插桩） | PGO 流程必须 |
| `--enable_pgo=2` | 二次编译（使用 profile） | PGO 流程必须 |

### ABI 兼容性（关键）

**vLLM-Ascend、PyTorch、torch_npu 三者 ABI 必须一致，默认配置 `ABI=1`（NEW/cxx11）**：

```
# 检查 PyTorch 的 ABI 值（默认 1）
python3 -c "import torch; print(torch._C._GLIBCXX_USE_CXX11_ABI)"

# torch_npu 编译时必须设置相同值（默认 1）
export CMAKE_CXX_FLAGS="${CMAKE_CXX_FLAGS} -D_GLIBCXX_USE_CXX11_ABI=1"
```

- 默认配置 `ABI=1`（NEW/cxx11，与新版 PyTorch 官方构建及 vLLM-Ascend 生态一致），全链统一，不可混用。
- 三者任一不符都会导致运行时 std::string/std::vector 等 STL 类型的符号不兼容，崩溃或乱码。

> **⚠️ ABI 实战大坑（详见 `references/ak-compiler-playbook.md`）**：
> 1. **变量名不同**（DeepSeek-V4-Flash 实测）：**PyTorch** 读 `GLIBCXX_USE_CXX11_ABI`（**无下划线**，设带下划线变量对 PyTorch 无效，按默认编成新 ABI=1）；**torch_npu** 的 `setup.py` 读 `_GLIBCXX_USE_CXX11_ABI`（**有下划线**）——显式设置须**分变量名且值统一（=1）**，否则两者 ABI 错配、torch_npu import 直接失败。错配报错解析与 `nm` 核实命令见「多机分布式 vLLM PGO 采集与多机一致性实战坑」§ 2。
> 2. **双栈共存**（训练场景）：毕昇栈与生产 GCC 栈并存时（ABI 统一为 1），inductor `_compiler.py` 的 ABI 硬编码是全链唯一真源，处理不当会让 ABI=1 栈的 wrapper.so 全部编译成错误 ABI，**清 JIT 缓存无效**（勿误判为 kernel 缓存污染）。ABI 判断以 `_GLIBCXX_USE_CXX11_ABI` 环境变量为准（`torch.compiled_with_cxx11_abi()` 历史版本有误报，勿作唯一判据）。修复方案见「ABI 双栈共存」章节。

### PyTorch ThinLTO 内部化 inline 弱符号（`new_qtensor`）

PyTorch 用 `-flto=thin` 时，lld 会把「仅被 DSO 内部引用的 inline 弱符号」**内部化**（internalization；IR 层 `linkonce_odr` + comdat，静态符号表可见 `.local` 克隆）——**不是 COMDAT 折叠**——最常见 `at::new_qtensor`，导致 torch_npu import 报 undefined symbol（`nm -D libtorch_cpu.so | grep -c new_qtensor` 为 0 = 已内部化）。修复：源码级去 inline（脚本已内置自动修复回路；`-Wl,-u`/`--export-dynamic` 等链接旗标实测无效，且 `-Wl,-u` 进全局 LDFLAGS 会破坏 cmake try_compile）；同源码双机可能出现一个导出、一个不导出（与源码/构建环境相关），必须逐节点 `nm` 核实。完整机制与 mangled 符号见 `references/ak-compiler-playbook.md`「PyTorch ThinLTO 内部化 inline 函数 new_qtensor」节。

### -D_GNU_SOURCE 解决 PGO 下 CLOCK_MONOTONIC_RAW 未声明

PGO 编译时若报 `CLOCK_MONOTONIC_RAW` 未声明：

```
export CMAKE_CXX_FLAGS="${CMAKE_CXX_FLAGS} -D_GNU_SOURCE"
```

- `CLOCK_MONOTONIC_RAW` 是 GNU 扩展，需 `_GNU_SOURCE` 才能声明。
- PGO 插桩路径会引入额外的时钟读取代码，触发此问题。

### torch_npu / PyTorch 重编译环境与多机一致性实战坑

DeepSeek-V4-Flash（P/D 双机）实测 6 类坑：**隔离 venv 构建被跳过**（`build/packages/torch_npu 不存在`，构建日志无 `[n/m] Building` 记录）、**`Python.h` not found**（构建 python 的 include 路径解析错误）、**op-plugin `reinterpret_cast ... casts away qualifiers`**（clang17 严格，改源码加 `const_cast` 最可靠）、**`setuptools.command.bdist_wheel` / `wheel` 模块缺失**（PyTorch 与 torch_npu 的 setup.py 依赖不同）、**`ls dist/*.whl | head -1` 按字母序选错旧包**（须显式 `--force-reinstall --no-deps` 指定新 whl 并用 `direct_url.json` 复核来源）、**容器 `/usr/local` 本地层持久性**（SIGKILL 后 `docker start` 重启同一容器，勿重建）。各坑现象/根因/排查/解法命令见 `references/ak-compiler-playbook.md`「多机分布式 vLLM PGO 采集与多机一致性实战坑」§ 4。

### 编译时间与产物

实战数据（Ascend910 + vLLM qwen2.5-1.5b 优化）：

| 阶段 | 编译时间 | 产物 | 产物大小 |
|-----|---------|------|---------|
| torch_npu PGO2 | 850s | libtorch_npu.so | 108MB |
| PyTorch PGO2 | 502s | libtorch_cpu.so | 218MB |

- torch_npu PGO2 编译时间约 14 分钟，需预留编译窗口。
- 产物体积大（ThinLTO + PGO 保留大量元数据），运行环境磁盘需预留空间。

## NPU 推理编译顺序依赖

NPU 推理场景全链编译必须严格按依赖顺序，且全链 ABI、编译器、profile 一致。

### 依赖图

```
Python (LTO+PGO) → PyTorch (ThinLTO+PGO) → torch_npu (ThinLTO+PGO) → vLLM-Ascend / MindSpeed-LLM
```

### 一致性要求

| 一致项 | 要求 | 检查方法 |
|-------|------|---------|
| ABI | vLLM-Ascend/PyTorch/torch_npu 三者统一，默认 `GLIBCXX_USE_CXX11_ABI=1` | `readelf -p .comment <so> \| grep bisheng` + `python3 -c "import torch; print(torch._C._GLIBCXX_USE_CXX11_ABI)"` |
| 编译器 | 全链用同一毕昇编译器 | `readelf -p .comment <so> \| grep -i bisheng` |
| Profile | PGO profile 在最终组合上采集 | profdata 覆盖所有目标组件的函数 |

### 编译顺序规则

1. **Python 先编译**：`--with-lto --enable-optimizations`，PGO 内置（Python 自带 benchmark）。
2. **PyTorch 次之**：依赖毕昇版 Python，ThinLTO + PGO（需跑模型采集）。
3. **torch_npu 再次**：依赖毕昇版 PyTorch，ThinLTO + PGO（需跑模型采集）。
4. **vLLM-Ascend / MindSpeed-LLM 最后**：依赖毕昇版 torch_npu。

- 前一层未完成不能开始后一层（组合编译时）。
- 允许从中间开始：若前置已满足（毕昇版），可直接编译后续组件。
- PGO profile 采集必须在最终组合上跑：先用 PGO1 编译 PyTorch + torch_npu，安装后跑真实负载采集，再用 profdata 编译 PGO2 版本。

### 实战收益（Ascend910 + vLLM qwen2.5-1.5b）

收益数据（基线 gcc 64.63 → C6 BiSheng Python LTO+PGO 110.92（+71.6%）→ C7 PyTorch+torch_npu ThinLTO+PGO+BiSheng tcmalloc 125.71（+94.5%））见上文「实战收益说明」表。要点：

- Python LTO+PGO 单步收益最大（+71.6%），因为 Python 解释器是 vLLM 调度路径的核心。
- PyTorch + torch_npu ThinLTO+PGO 增量 +13.3%，主要来自算子 dispatch 路径优化。
- BiSheng tcmalloc 替换 glibc malloc 是 C7 增量的一部分，需与编译优化同轮验证。
- 全链 PGO 是必须的：纯 ThinLTO（无 PGO）torch_npu 反而退步 22.4%（详见上文「PGO 是必须的，不能省」）。
