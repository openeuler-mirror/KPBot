---
name: agentenv-snapshot-create-optimize
description: 优化 AgentENV snapshot_creation（pause 落盘）的写路径调用粒度。当快照创建 CPU 集中在 process_vm_readv 远程读 + 32 KiB 小粒度 pwrite 写内存层文件、strace 显示 pwrite64/process_vm_readv 数万次小调用、或要求实施 LSMT 封层写缓冲批量化（32 KiB→1 MiB）补丁时使用。文件系统/内核写路径档位问题（ext4/XFS、大 folio）用 agentenv-snapshot-fs；仅部署或基准协议问题不选本技能。
---

# AgentENV snapshot_creation 写缓冲批量化

## 输入与共享约定

需要目标 AgentENV 源码与 commit、构建工具链、目标机授权、snapshot_creation
基准入口与 `run_dir`；可选 strace/perf 权限。读取共享
`../kptools-agentenv-tuning/references/validation.md`。
共享优化流程见 `../kptools-agentenv-tuning/references/optimization-process.md`。补采使用共享
`../kptools-agentenv-tuning/scripts/collect_environment.sh`。

本专项机理 `../kptools-agentenv-tuning/references/snapshot-create-mechanism.md`、复现协议
`../kptools-agentenv-tuning/references/snapshot-create-reproduction.md`、验证判据
`../kptools-agentenv-tuning/references/snapshot-create-validation.md`。参考补丁与校验脚本在包内 `../kptools-agentenv-tuning/references/optim-snapcrea-01.patch`、
`../kptools-agentenv-tuning/scripts/check_patch.py`、`../kptools-agentenv-tuning/scripts/count_syscalls.py`。

## 诊断

1. 确认症状归属：pause 计时段 CPU 占用集中在 `lsmt::compact_to`，读写两侧
   近似对半（火焰图口径），没有其他显著热点。
2. strace 计数确认粒度特征：`strace --seccomp-bpf -f -s 0 -e
   trace=pwrite64,process_vm_readv` 限制缓冲区内容输出，再用
   `python3 ../kptools-agentenv-tuning/scripts/count_syscalls.py` 汇总。
   pwrite64 以 32 KiB 为主、每内存层数千至数万次 → 本专项；粒度已是 1 MiB →
   转后续方向（读路径），本专项仅在报告中记录。
3. 与 `agentenv-snapshot-fs` 分流：本专项是应用写批量问题（缓冲写、DDR→DDR
   流水线，瓶颈不是磁盘速度）；`work_dir` 文件系统档位（kallsyms/folio 构成）
   问题走该专项。两者正交可叠加，收益分别归因。
4. 核对目标源码 `src/overlaybd/compact.rs` 的 Raw 分支写出口现状；已有
   `from_writer`/非默认缓冲实现时记录 `already_present`，不重复应用。

## 实施

1. 校验补丁身份与可应用性（源码树与安装树中两个 skill 均为同级目录）：

   ```bash
   python3 ../kptools-agentenv-tuning/scripts/check_patch.py ../kptools-agentenv-tuning/references/optim-snapcrea-01.patch \
     --expect-sha256 dccee53b00235ebd104f4d7ca8ac15fe69d6ea0fca351c14a4b8d627c82b9090 \
     --repo <AgentENV 根>
   ```

   只有退出码为 0 才继续；SHA256
   不一致或 `git apply --check` 失败时停止，不应用补丁。
2. 上述校验通过后应用补丁；版本不匹配时按机理文档 E 节迁移边界
   合成等义 diff，保持最小改动，不改 LSMT 磁盘格式与 ZFile 分支。
3. 按目标仓库 Makefile 构建，记录产物 SHA256 与运行进程 `/proc/<pid>/exe`
   哈希一致性；不修改依赖迁就补丁。

## 验证与回退

1. 正确性门禁先于性能：`make fmt` / `make clippy` / `make test-unit`，
   `snapshot_resume` 回归变化在噪声内；恢复失败即终止。
2. 批量化机理证据：两态 strace 计数对比，pwrite64 调用次数比（优化前/优化后）
   ≥20× 且优化后 ≥99% 为 1 MiB；离散脏区间场景如实报告读侧不降。
3. 性能验收：A/B 交错多轮、每臂每变体 ≥50 样本取中位数，三变体分别报告；
   未实测 `gain_pct` 为 null，不引用历史区间（1gmem -48%~-61% 等）代替实测。
4. 回退：`git apply -R` 后重建并复跑一轮基线确认回到基线水平。
