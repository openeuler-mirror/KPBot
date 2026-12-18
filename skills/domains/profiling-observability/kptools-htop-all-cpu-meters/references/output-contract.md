# 配置、输出与现场复核契约

## 固定配置范围

脚本接受并管理以下八组键值，不推断额外设置；完整且不含旧键的新式四键配置作为独立合规形态，只管理其中四个 `column_*` 键：

| 键 | 固定值 |
|---|---|
| `column_meters_0` | `LeftCPUs4 CPU Memory Swap` |
| `column_meter_modes_0` | `1 1 1 1` |
| `column_meters_1` | `RightCPUs4 Tasks LoadAverage Uptime` |
| `column_meter_modes_1` | `1 2 2 2` |
| `left_meters` | `LeftCPUs4 CPU Memory Swap` |
| `left_meter_modes` | `1 1 1 1` |
| `right_meters` | `RightCPUs4 Tasks LoadAverage Uptime` |
| `right_meter_modes` | `1 2 2 2` |

四个旧版 `left/right_*` 键与四个 `column_*` 键在新建、缺项、纯旧版及新旧混合配置中同步，避免仍读取旧键的 htop 使用旧布局。若文件已含全部四个 `column_*` 键且不含任何旧键，则视为 htop 规范化后的新式四键形态，检查、预览和应用都不补旧键。LeftCPUs4／RightCPUs4 分别覆盖 shown CPU 序列的前半和后半；不是按 NUMA 节点分组，也不是进程 last-CPU 列。

只替换非注释管理键的 `key=value` 行；键名两侧空白会去除，`column_meters_N`／`column_meter_modes_N` 的数字索引前导零会规范化，因此尾随空格、缩进或 `column_meters_00` 不能绕过重复键和值检查。重复的管理键折叠为一行，受管键统一放在最后一个 `header_layout` 之后；没有 header 时放在首个原管理键的位置。`header_layout` 使用同样的键名空白规范化，缩进不能绕过单栏拒绝或顺序检查。整行注释、其他配置和非 UTF-8 无关字节保持原值；受管行内注释随该管理行的规范化重写而移除，不纳入保留承诺。已有 CRLF 文件继续使用 CRLF。`header_layout=0` 或 `one_100` 是单栏布局，脚本拒绝应用且不擅自改成双栏。

## 路径与权限边界

- 拒绝 root／sudo；由目标配置所属的非特权用户执行。
- `$HTOPRC` 已设置时只选择该路径，不查询 XDG 或 `~/.htoprc`；空值报错。未设置 `$HTOPRC` 时，在非空 `$XDG_CONFIG_HOME/htop/htoprc` 与 `~/.config/htop/htoprc` 中二选一，不并列回退；相对 `$XDG_CONFIG_HOME` 报错。显式 `--config` 覆盖默认选择。
- basename 必须是 `htoprc`；拒绝 `/etc`、`/usr`、`/bin`、`/sbin`、`/boot`、`/proc`、`/sys`、`/dev` 下的目标。路径先按 POSIX 组件做词法规范化，`//etc/htoprc` 等写法与 `/etc/htoprc` 同等拒绝；该步骤不跟随最终或父目录符号链接。
- 逐段拒绝父目录符号链接。预览和写入拒绝最终文件符号链接；只读 `--check` 可跟随最终符号链接，但仍要求普通文件。
- `--apply` 要求已有目标属于当前用户；新文件的最近已有祖先必须是当前用户拥有的目录，校验在任何父目录创建之前完成。所有新建父目录逐级创建并 chmod 为 0700，不受 umask 影响；既有目录不改权限。显式 `--config` 不豁免这些归属和权限检查。
- 已存在文件必须含有效 htop 配置键值行；空文件、纯注释、被注释的键和任意包含类似字符串的文本均不满足。
- 仅在 `$HTOPRC` 未设置时，所选 XDG／默认文件缺失才继续检查 `~/.htoprc`、`/etc/htoprc`；发现后备配置时，预览和 `--apply` 都停止并提示先生成实际生效文件或迁移后备配置，不创建只含仪表键的新用户文件。`$HTOPRC` 已设置时不做这项后备阻断。

## 为什么必须关闭 htop

htop 在 clean exit 时会用界面内 Setup 配置覆盖用户 htoprc。脚本因此在 `--apply` 前扫描 `/proc`，只检测目标 UID 且 `comm` 精确为 `htop` 的进程；非 UTF-8 或相似进程名不匹配。

检测到实例时返回 1，列出 PID，不创建目录、备份或新配置，也不发送信号。其他用户的 htop 不会被本工具终止或修改。检查结束到写入之间仍存在用户手动启动 htop 的竞态，因此调用方应在本轮应用期间保持 htop 关闭。

预览和 `--check` 不检测或改变进程。脚本不自动运行 htop，不自动安装依赖，不处理 pcp-htop 的独立配置。预览 diff 明确标为不可信配置数据；状态行中的目标、备份路径和 diff 均使用同一转义规则，除换行和制表符外，C0／C1、ESC、OSC 等终端控制字符以反斜杠十六进制形式展示，不原样送往终端或 agent 上下文。

## 写入、备份与恢复

1. 对已存在普通文件先在同目录创建随机后缀的 `htoprc.kpbot-backup-*`，内容与原文件逐字节一致。
2. 新文件先写同目录临时文件，flush／fsync 后用 `os.replace` 原子替换目标；中断或异常清理本次临时文件。
3. 已有文件保留 mode，新文件使用 0600，新建父目录逐级使用 0700，既有目录权限不变。脚本不删除旧备份。
4. 替换前核对原文件 dev/inode；若读取后目标已被替换，则拒绝覆盖。
5. 写入后重新读取并核对受管键各只有一个精确值，且全部位于最后一个 `header_layout` 之后；新式四键与兼容八键分别按原配置形态校验。失败返回 1，不输出 updated 成功结论。

需要恢复时，先关闭 htop，再把输出的备份逐字节复制回目标路径。例如：

```bash
cp -- /实际路径/htoprc.kpbot-backup-随机后缀 /实际路径/htoprc
```

恢复后也应重新启动 htop。备份包含完整 htoprc，应按原配置文件权限和授权范围处理，不主动外发。

## 状态与退出码

| 状态／退出码 | 含义 | 写入副作用 |
|---|---|---|
| `would_change`，0 | 默认预览，有差异 | 无 |
| `unchanged`，0 | 受管八键或完整新式四键及顺序已精确匹配 | 无，不创建备份 |
| `updated`，0 | 原子写入及回读校验通过 | 有备份（原文件存在时） |
| `ok`，0 | `--check` 与 `--apply` 的 `unchanged` 判据一致，受管键文本、顺序及位置精确匹配 | 无 |
| `noncompliant`，1 | 文件缺失、键缺失、值错误、重复、顺序或位置不精确、布局不支持 | 无 |
| 1 | htop 运行、路径不安全、权限、I/O 或回读失败 | 阻断时无；写入后失败保留备份 |
| 2 | 参数错误 | 无 |
| 130 | 用户中断 | 本次临时文件已清理 |

## 视觉验收边界

`--check` 不是 htop TUI 测试。以下情况仍需人工核对：

- 目标 htop 构建是否识别 LeftCPUs4／RightCPUs4；不要为旧版本自动改写其他键。
- 是否使用 `htop --no-meters` 隐藏了整个表头。
- 终端宽高是否足以显示全部 CPU；必要时放大终端或降低字体。
- `show_cpu_usage` 控制数值使用率的显示。本工具不修改该键；若只有条形图而没有数值，应在 htop Setup 中另行核对。
- 离线 CPU 可能显示 offline／absent；不能把它当成脚本漏配。

## tier-A 与 tier-B

在 skill 根目录运行离线契约：

```bash
python3 tests/test_contract.py
```

现场验收必须在已备份且获授权的用户配置上进行：先预览并确认路径，正常关闭 htop，运行 `--apply` 和 `--check`，再重新启动 htop。确认左右 CPU 仪表覆盖预期逻辑 CPU，施加一个已知 CPU 负载后对应核的百分比发生变化，并检查 Memory、Swap、Tasks、LoadAverage、Uptime 仍按给定布局出现。若目标版本不识别 meter 或终端不足，只报告实际阻塞，不宣称成功。
