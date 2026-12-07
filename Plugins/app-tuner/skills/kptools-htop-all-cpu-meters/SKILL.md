---
name: kptools-htop-all-cpu-meters
description: 当需要用 htop 查看所有逻辑 CPU 的实时使用率，并要把 ~/.config/htop/htoprc 的左右 CPU 仪表改为 LeftCPUs4/RightCPUs4 时使用。默认预览四个指定配置项，获写入授权后备份、原子更新并回读校验；保留其他配置，检测运行中的 htop，不安装软件、不杀进程，也不把文本校验冒充 TUI 实测。
license: MulanPSL-2.0
metadata:
  compatibility: Linux；Python 3.8+；目标 htop 版本需识别 LeftCPUs4/RightCPUs4；无需 sudo
  skill_type: tool_assisted
  category: configuration
  domain: cpu
  version: 1.0.0
---

# 配置 htop 全核 CPU 实时仪表

## 职责与安全边界

将用户指定的四个 htop 配置项设为 LeftCPUs4／RightCPUs4 的多列 CPU 仪表，用于观察每个逻辑 CPU 的实时使用情况。只管理这四个键，保留其他 htop 设置、旧版键和注释。

默认只预览，不修改文件。只有用户在本轮明确授权修改目标配置时才使用 `--apply`。脚本不安装 htop、不使用 sudo、不启动或终止 htop，也不修改 `/etc/htoprc`。htop 正常退出时会重写配置，因此应用前必须关闭当前用户的所有 htop；脚本检测到同名同 UID 进程时会拒绝写入，而不是替用户 kill。

## 用法

在本 skill 根目录执行。默认目标是当前用户的 `~/.config/htop/htoprc`，不要使用 sudo。

先预览差异：

```bash
python3 scripts/configure_htop_cpu_meters.py
```

确认目标路径和差异，且已获本轮写入授权后，正常关闭 htop 并应用：

```bash
python3 scripts/configure_htop_cpu_meters.py --apply
python3 scripts/configure_htop_cpu_meters.py --check
```

使用 `$HTOPRC` 自定义配置位置或需要在隔离路径验收时，显式传入 `--config /实际路径/htoprc`。不要从 `$HTOPRC` 隐式猜测目标。

应用只修改以下值，不额外修改 `show_cpu_usage` 等设置：

```ini
column_meters_0=LeftCPUs4 CPU Memory Swap
column_meter_modes_0=1 1 1 1
column_meters_1=RightCPUs4 Tasks LoadAverage Uptime
column_meter_modes_1=1 2 2 2
```

已有文件在写入前生成同目录备份；重复运行且配置已符合要求时不写入，也不新增备份。新文件权限为 0600，已有文件权限保持不变。写入使用同目录临时文件和原子替换，随后重新读取并精确核对四个键。备份保留与恢复方法、失败语义见 [output-contract.md](references/output-contract.md)。

## 结果判读

- `would_change`：仅预览，未创建目录、备份或配置文件。
- `updated`：已写入并回读校验成功；输出备份路径，重新启动 htop 后生效。
- `unchanged`：已符合要求，没有写入副作用。
- `--check` 的 `ok` 只表示文本配置精确匹配，不证明当前 htop 进程已加载，也不证明终端能完整显示所有核。
- 重新打开 htop 后，核对左右表头合计覆盖预期逻辑 CPU，并观察百分比随负载变化。终端过小、`--no-meters`、离线 CPU 或旧版 htop 不支持这些 meter 时，不得声称视觉验收通过。

退出码：`0=预览／更新／符合检查成功`，`1=配置不符合、运行中 htop 阻断、权限或 I/O／回读校验失败`，`2=参数错误`。

## 契约回归

```bash
python3 tests/test_contract.py
```

tier-A 使用临时 htoprc 和合成 procfs，覆盖预览零写入、精确四值、无关字节保留、重复键、CRLF、无末尾换行、非 UTF-8 无关字节、缺失文件、权限保留、幂等、备份、符号链接拒绝、htop 运行阻断和检查失败。本契约未在真实交互式 htop TUI 上验收；现场应用后仍需按 [output-contract.md](references/output-contract.md) 做 tier-B。
