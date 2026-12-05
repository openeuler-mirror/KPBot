# 验证协议与判据（agentenv-snapshot-create-optimize）

正确性先于性能；任何一步失败则停止性能验收并回退。结果字段与状态口径遵循
共享 `references/validation.md`。

## 1. 参考补丁身份

| 项 | 值 |
|---|---|
| 文件 | `references/optim-snapcrea-01.patch` |
| SHA256 | `dccee53b00235ebd104f4d7ca8ac15fe69d6ea0fca351c14a4b8d627c82b9090` |
| 基线 | AgentENV @ eb9d335 |
| 改动面 | 仅 `src/overlaybd/compact.rs`（Raw 分支写出口 + 常量定义） |

```bash
# 从 agentenv-snapshot-create-optimize 目录执行；脚本与补丁在同级 skill
# kptools-agentenv-tuning 下（源码树与安装树布局相同）。两个命令都必须显式校验固定 SHA256。
python3 ../kptools-agentenv-tuning/scripts/check_patch.py ../kptools-agentenv-tuning/references/optim-snapcrea-01.patch \
  --expect-sha256 dccee53b00235ebd104f4d7ca8ac15fe69d6ea0fca351c14a4b8d627c82b9090
python3 ../kptools-agentenv-tuning/scripts/check_patch.py ../kptools-agentenv-tuning/references/optim-snapcrea-01.patch \
  --expect-sha256 dccee53b00235ebd104f4d7ca8ac15fe69d6ea0fca351c14a4b8d627c82b9090 \
  --repo /path/to/AgentENV
```

源码树与安装树中两个 skill 均为同级目录，上述相对路径可直接执行。只有退出码为 0 才能继续。

静态校验：LF 字节、无 BOM、hunk 头与正文行数一致、目标文件唯一，且
`diff --git`、`---`、`+++` 三类文件头路径一致；
`RAW_COMPACT_BUFFER_BYTES = 1024 * 1024` 与 `from_writer` 迁移存在。
`--repo` 追加 `git apply --check`。哈希不一致时停止并核对来源。

## 2. 正确性门禁（AgentENV 仓库根目录）

```bash
make fmt            # workspace 格式检查
make clippy         # all targets/features, -D warnings
make test-unit      # 含 overlaybd 相关单测
```

语义核对（人工）：

- LSMT 磁盘格式不变、ZFile 分支不动、`ProcessVmReader` 不变；
- finalize 语义不变（该路径本就不含 fsync，仅临时文件 rename）；
- `snapshot_resume` 基准回归：变化应在噪声内（历史 +1.8%）。恢复失败 =
  终止，不得以性能理由放行；
- 每写出口额外 1 MiB 内存在目标规格可接受。

## 3. 批量化机理证据（必须，先于收益解读）

strace 计数（采集法见 [snapshot-create-reproduction.md](snapshot-create-reproduction.md) 第 5 节）：

| 判据 | 阈值 |
|---|---|
| pwrite64 次数比（before/after） | ≥ 20×（历史 31.8×） |
| after pwrite64 粒度分布 | ≥ 99% 样本为 1 MiB（边界尾写除外） |
| process_vm_readv 次数比 | 连续置脏负载下 ≥ 20×；离散脏区间不设阈值并如实报告 |

计数不达标时，收益不能归因给本补丁——先排查补丁未生效或置脏方式变化。

## 4. 性能验收

- A/B 交错多轮（≥2 轮独立对比），每臂每变体 ≥50 样本，中位数对比；
- 三变体分别报告；参考量级（aarch64/96C/NVMe）：1gmem 墙钟 -48%~-61%、
  1gdisk -36%~-52%、plain -54%。达不到时如实报告差异并核对环境因素
  （后台负载、affinity、文件系统），不裁剪样本凑数；
- 吞吐类（concurrent_pause/capture_throughput）单独报告，不与单次 pause
  降幅混写；
- 可选结构证据：火焰图写侧 `write_at_sync` 塌缩 ≥2×、无恶化型新热点；
- 未实测时 `gain_pct` 保持 null，不引用历史区间代替实测。

## 5. 回退

```bash
git apply -R /absolute/path/to/optim-snapcrea-01.patch
make
```

回退后复跑一次基准确认回到基线水平，记录回退验证结果。

## 6. 报告口径

- CPU 口径（火焰图折算）与墙钟口径分开；两者历史互证差 ~1 个百分点。
- 区分：目标实测、历史报告引用、未验证假设（如 large folio 机理解释）。
- 声明局限：离散脏区间场景、1 MiB 后收益平台未证、锁风险在多写者场景需重评。
