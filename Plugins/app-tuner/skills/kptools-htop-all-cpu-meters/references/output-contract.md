# 配置、输出与现场复核契约

## 固定配置范围

脚本只接受并管理以下四组键值，不推断额外设置：

| 键 | 固定值 |
|---|---|
| `column_meters_0` | `LeftCPUs4 CPU Memory Swap` |
| `column_meter_modes_0` | `1 1 1 1` |
| `column_meters_1` | `RightCPUs4 Tasks LoadAverage Uptime` |
| `column_meter_modes_1` | `1 2 2 2` |

htop 官方 `CPUMeter.c` 将 LeftCPUs4 描述为“first half in 4 shorter columns”，RightCPUs4 为“second half in 4 shorter columns”；二者分别覆盖完整 shown CPU 序列的前半和后半。它不是按 NUMA 节点分组，也不是进程 last-CPU 列。

只替换精确匹配的非注释 `key=value` 行。重复的管理键折叠为一行；注释、旧版 `left_meters`／`right_meters`、其他配置和非 UTF-8 无关字节保持原值。缺失键按给定顺序追加。已有 CRLF 文件继续使用 CRLF。

## 为什么必须关闭 htop

htop man 页明确说明：用户配置默认是 `~/.config/htop/htoprc`，htop 在 clean exit 时会用界面内 Setup 配置覆盖该文件。脚本因此在 `--apply` 前扫描 `/proc`，只检测与脚本有效 UID 相同且 `comm` 精确为 `htop` 的进程。

检测到实例时返回 1，列出 PID，不创建目录、备份或新配置，也不发送信号。其他用户的 htop 不会被本工具终止或修改。检查结束到写入之间仍存在用户手动启动 htop 的竞态，因此调用方应在本轮应用期间保持 htop 关闭。

预览和 `--check` 不检测或改变进程。脚本不自动运行 htop，不自动安装依赖，不处理 pcp-htop 的独立配置。

## 写入、备份与恢复

1. 对已存在普通文件先在同目录创建随机后缀的 `htoprc.kpbot-backup-*`，内容与原文件逐字节一致。
2. 新文件先写同目录临时文件，flush／fsync 后用 `os.replace` 原子替换目标。
3. 已有文件保留 mode；root 在明确指定他人文件时还保留 UID/GID。新文件使用 0600。脚本不删除旧备份。
4. 写入后重新读取并核对每个管理键只有一个精确值；失败返回 1，不输出 updated 成功结论。
5. 符号链接、目录和其他非普通文件一律拒绝，避免越界覆盖。

需要恢复时，先关闭 htop，再把输出的备份逐字节复制回目标路径。例如：

```bash
cp -- /实际路径/htoprc.kpbot-backup-随机后缀 /实际路径/htoprc
```

恢复后也应重新启动 htop。备份包含完整 htoprc，应按原配置文件权限和授权范围处理，不主动外发。

## 状态与退出码

| 状态／退出码 | 含义 | 写入副作用 |
|---|---|---|
| `would_change`，0 | 默认预览，有差异 | 无 |
| `unchanged`，0 | 四键已精确匹配 | 无，不创建备份 |
| `updated`，0 | 原子写入及回读校验通过 | 有备份（原文件存在时） |
| `ok`，0 | `--check` 文本检查通过 | 无 |
| `noncompliant`，1 | 文件缺失、键缺失、值错误或重复 | 无 |
| 1 | htop 运行、路径不安全、权限、I/O 或回读失败 | 阻断时无；写入后失败保留备份 |
| 2 | 参数错误 | 无 |

## 视觉验收边界

`--check` 不是 htop TUI 测试。以下情况仍需人工核对：

- 目标 htop 构建是否识别 LeftCPUs4／RightCPUs4；不要为旧版本自动改写其他键。
- 是否使用 `htop --no-meters` 隐藏了整个表头。
- 终端宽高是否足以显示全部 CPU；必要时放大终端或降低字体。
- `show_cpu_usage` 控制数值使用率的显示。本工具按用户要求不修改该键；若只有条形图而没有数值，应在 htop Setup 中另行核对。
- 离线 CPU 可能显示 offline／absent；不能把它当成脚本漏配。

## tier-A 与 tier-B

在 skill 根目录运行离线契约：

```bash
python3 tests/test_contract.py
```

现场验收必须在已备份且获授权的用户配置上进行：先预览并确认路径，正常关闭 htop，运行 `--apply` 和 `--check`，再重新启动 htop。确认左右 CPU 仪表覆盖预期逻辑 CPU，施加一个已知 CPU 负载后对应核的百分比发生变化，并检查 Memory、Swap、Tasks、LoadAverage、Uptime 仍按给定布局出现。若目标版本不识别 meter 或终端不足，只报告实际阻塞，不宣称成功。
