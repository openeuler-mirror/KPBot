# 鲲鹏全栈 Tier 0–3 分层实证诊断与多态实效门控规范

按证据获取成本由低到高逐级收窄，确保每一次昂贵的独占核/整服务基准测试都建立在“执行层改动已真实生效且未越过安全红线”的确证之上，统一覆盖源码算子（`code`）、编译参数（`compiler`）、性能库替换（`lib-swap`）以及应用/OS/硬件配置调优（`app-config` / `os-param` / `hw-param`）。

## 1. 四层证据阶梯

1. **Tier 0（零采集代表例定靶，`evo_diagnose.py --cases-json`）**：根据基准耗时与硬件理论锚点（内存带宽/峰值 FLOPS/IOPS）差距排序，锁定最高收益潜力的代表负载。
2. **Tier 1（免插桩 PMU Top-Down 与前后对比，`evo_diagnose.py --perf-stat --compare-before`）**：
   - 归一化鲲鹏 PMU 事件（`r0011` cycles、`r0008` instructions、`r0003` L1D refill、`r0037` L3D refill、`r0005` dTLB refill、`r0010` branch mispred、`r0023`/`r0024` 前后端停顿），自动定位瓶颈域。
   - 晋升轮次通过 `--compare-before` 核查总周期与后端停顿/访存失效率真实下降，拦截跨线程开销转移假象。
3. **Tier 2（零跑分多态前置实效门控，`audit_tier2_gate.py --surface <surface>`）**：
   - **`code` / `compiler`**：调用 `audit_arm_binary.py` 核验单个或成对符号（`--extra-symbol` / `target_symbols`）机器码差分、SVE/NEON/LSE 指令生成、热循环零新增严重栈帧溢出（自动区分函数序言/尾声的 AAPCS64 `x19..x28`/`d8..d15` 标准保存恢复与热循环寄存器溢出），支持 `functional_probe` 命令级运行期分派核验，并校验构建日志/ELF `.comment` 确认编译标志未被构建系统吞没；
   - **`lib-swap`**：核验动态链接表（`readelf -d` `DT_NEEDED`）或 `LD_PRELOAD` 命中目标性能库，并通过 `nm -D` 确认热点符号确实由替换库导出（拦截 `--as-needed` 静默丢弃或回退 `libc`）；
   - **`app-config` / `os-param` / `hw-param`**：① **运行态实效值回读**（读取 `/proc/sys`、`sysfs`、配置文件键值或服务只读探针命令，核验 `actual == expected` 且相对基线已实际改变，拦截未 reload 或拼写错误被静默忽略的假实验）；② **物理资源安全红线预检**（核验内存预算 `<= 85%` 节点物理内存、线程池未超配、绑核 `cpulist` 严格收敛于单 NUMA 节点内）。
4. **Tier 3（独占核 `AB/BA` 或有状态 `A→B→A` 配对验收，`verify_binding.py`）**：
   - 防作弊检查 `patch_fairness`（任何改动 `tests/*`、`bench*/*` 的候选直接判 `invalid`）；
   - 无状态/进程级候选（含 `--cand-env LD_PRELOAD=...`）执行 `AB -> BA -> AB -> BA` 双序交替配对；
   - 宿主机/守护进程级有状态候选配合 `lease_manager.py capture-snapshot / restore-snapshot` 执行 `--stateful-aba`（`A1 -> Apply(B)+Health -> B -> Restore(A2)+零漂移回读 -> A2`），要求回滚后 `A2` 相对 `A1` 漂移 `<= 5%` 且 `B` 对 `A1/A2` 正反双向收益一致达标。

## 2. 多态 `.evo_expected_delta.json` 示例

```json
{
  "compiler_checks": { "must_present_flags": ["-mcpu=tsv110", "+lse"], "must_absent_flags": ["-O0"] },
  "lib_checks": { "binding_mode": "preload", "replacement_libs": ["/usr/lib64/libjemalloc.so.2"], "expected_symbols": ["malloc"] },
  "effective_checks": [
    { "source": "sysfs", "path": "/sys/kernel/mm/transparent_hugepage/enabled", "op": "eq", "expected": "madvise", "baseline_value": "always" },
    { "source": "kv", "path": "app.conf", "key": "worker_threads", "op": "eq", "expected": 32, "baseline_value": 128 }
  ],
  "resource_guards": { "memory_budget_bytes": 34359738368, "max_memory_ratio": 0.85, "thread_count": 32, "cpulist": "0-31" }
}
```

## 3. AArch64 / SVE2 GNU Assembler (`gas`) 与实机探针常见陷阱速查

1. **`movprfx` 无后缀形式**：在 GNU `as` 中，非谓词寄存器移动前缀必须写作不带元素宽度后缀的 `movprfx zD, zS`（写 `movprfx z7.d, z3.d` 会触发 `operand 1 must be an SVE vector register`），且 `movprfx` 必须紧邻目标破坏性指令之前，中间不得插入任何指令，目的寄存器 `zD` 不得与被前缀指令的其他源操作数同名。
2. **SVE2 位三元逻辑指令 4 操作数破坏形式**：`bsl`、`nbsl`、`bsl1n`、`bsl2n` 在 GNU `as` 中要求显式写出两次 `Zdn`（如 `movprfx z7, z3` 后紧跟 `bsl z7.d, z7.d, z4.d, z2.d`，语义为 `(z3 & z2) | (z4 & ~z2)`），三操作数写法会被 `gas` 拒绝。
3. **SVE 向量位宽只读探测**：C 探针若使用内联汇编 `rdsvl`，编译时必须显式携带 `-march=armv8.2-a+sve`；若仅需在用户态读取宿主机默认 SVE VL，可直接只读解析 `/proc/sys/abi/sve_default_vector_length`（字节数 × 8 即 bits）避免架构标志缺失报错。
