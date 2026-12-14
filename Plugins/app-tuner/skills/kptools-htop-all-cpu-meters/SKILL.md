---
name: kptools-htop-all-cpu-meters
description: 当需要用 htop 查看所有逻辑 CPU 的实时使用率，并要把用户 htoprc 的左右 CPU 仪表改为 LeftCPUs4/RightCPUs4 时使用。默认预览四个新式及四个旧版兼容配置项，获写入授权后备份、原子更新并回读校验；完整新式四键配置保持新式形态，保留其他配置，检测运行中的 htop，不安装软件、不杀进程，也不把文本校验冒充 TUI 实测。
license: MulanPSL-2.0
metadata:
  compatibility: Linux；Python 3.8+；目标 htop 版本需识别 LeftCPUs4/RightCPUs4；无需 sudo
  skill_type: tool_assisted
  category: configuration
  domain: profiling-observability
  version: 1.0.0
---

# 配置 htop 全核 CPU 实时仪表

## 职责与安全边界

将用户 htoprc 的左右 CPU 仪表设为 LeftCPUs4／RightCPUs4 多列布局，用于观察每个逻辑 CPU 的实时使用情况。脚本管理四个 `column_*` 键；新建、缺项、纯旧版或新旧混合配置同步四个旧版 `left/right_*` 键，避免仍读取旧键的 htop 继续使用旧布局。htop 规范化后只含完整四个 `column_*` 键的配置可独立合规，预览、应用和重复检查均保持新式四键，不反复补旧键。受管键统一折叠并放在最后一个 `header_layout` 之后；其他 htop 设置、整行注释和无关字节保留。受管行会按固定键值规范化重写，其行内注释随该管理行替换，不承诺保留。

默认只预览，不修改文件。只有用户在本轮明确授权修改目标配置时才使用 `--apply`。脚本不安装 htop、不使用 sudo、不启动或终止 htop，也不修改系统配置。拒绝 root／sudo、系统路径（包括 `//etc/htoprc` 等多余斜杠等价写法）、非 `htoprc` basename、父目录符号链接、非普通文件和不含有效 htop 配置键值行的已有文件。`--apply` 只写入当前用户拥有的已有目标；新文件必须在当前用户拥有的最近已有目录之下创建，校验先于父目录创建，所有新建父目录权限固定为 0700，既有目录权限不变。管理键和 `header_layout` 的键名两侧空白会被规范化，`column_*` 数字索引的前导零按同一索引识别，不能用缩进或变体键绕过检查。单栏 `header_layout=0` 或 `one_100` 需先由用户改为双栏，本工具不擅自改变布局。

htop 正常退出时会重写配置，因此应用前必须关闭当前用户的所有 htop；脚本检测到同名同 UID 进程时会拒绝写入，而不是替用户 kill。只读 `--check` 允许跟随最终 `htoprc` 符号链接，预览和写入仍拒绝。

## 用法

在本 skill 根目录执行。默认目标遵循 htop 的实际优先级：`$HTOPRC` 已设置时只选择该路径，目标缺失也不检查 XDG／`~/.htoprc` 后备；空 `$HTOPRC` 直接报错。未设置 `$HTOPRC` 时，只在非空 `$XDG_CONFIG_HOME/htop/htoprc` 与 `~/.config/htop/htoprc` 中二选一；前者存在环境设置时不再并列检查后者。相对 `$XDG_CONFIG_HOME` 无法保证被 htop 读取，直接报错。显式 `--config` 可覆盖默认选择，但仍受 `htoprc` basename 和安全边界约束。不要使用 sudo。仅在 `$HTOPRC` 未设置且所选 XDG／默认文件不存在时，按实际后备顺序检查 `~/.htoprc` 和 `/etc/htoprc`；发现后备配置时先通过 htop 生成实际生效文件或迁移后备配置，避免新文件遮蔽排序、颜色等原有设置。`--apply` 必须完整拼写，`--a` 等缩写会作为参数错误拒绝。

先预览差异：

```bash
python3 scripts/configure_htop_cpu_meters.py
```

确认目标路径和差异，且已获本轮写入授权后，正常关闭 htop 并应用：

```bash
python3 scripts/configure_htop_cpu_meters.py --apply
python3 scripts/configure_htop_cpu_meters.py --check
```

需要在隔离路径验收时，显式传入 `--config /实际路径/htoprc`；该参数优先于 `$HTOPRC` 和 XDG／默认路径。状态行中的目标与备份路径会转义终端控制字符。

新建、缺项、纯旧版或新旧混合配置应用以下八个值；完整新式四键配置只应用前四个 `column_*` 值。两种情况都不额外修改 `show_cpu_usage`、`header_layout` 等设置：

```ini
column_meters_0=LeftCPUs4 CPU Memory Swap
column_meter_modes_0=1 1 1 1
column_meters_1=RightCPUs4 Tasks LoadAverage Uptime
column_meter_modes_1=1 2 2 2
left_meters=LeftCPUs4 CPU Memory Swap
left_meter_modes=1 1 1 1
right_meters=RightCPUs4 Tasks LoadAverage Uptime
right_meter_modes=1 2 2 2
```

已有文件在写入前生成同目录备份；重复运行且配置已符合要求时不写入，也不新增备份。新文件权限为 0600，新建父目录逐级为 0700，已有文件和目录权限保持不变。写入使用同目录临时文件和原子替换，替换前核对原文件 dev/inode，随后重新读取并精确核对受管键及顺序。备份保留与恢复方法、失败语义见 [output-contract.md](references/output-contract.md)。

## 结果判读

- `would_change`：仅预览，未创建目录、备份或配置文件。
- `updated`：已写入并回读校验成功；输出备份路径，重新启动 htop 后生效。
- `unchanged`：已符合要求，没有写入副作用。
- `--check` 的 `ok` 与 `--apply` 的 `unchanged` 使用同一文本精确匹配判据，包括受管八键或完整新式四键的顺序和位置；它不证明当前 htop 进程已加载，也不证明终端能完整显示所有核。
- 重新打开 htop 后，核对左右表头合计覆盖预期逻辑 CPU，并观察百分比随负载变化。终端过小、`--no-meters`、离线 CPU 或旧版 htop 不支持这些 meter 时，不得声称视觉验收通过。

退出码：`0=预览／更新／符合检查成功`，`1=配置不符合、运行中 htop 阻断、权限或 I/O／回读校验失败`，`2=参数错误`，`130=用户中断`。

## 契约回归

```bash
python3 tests/test_contract.py
```

tier-A 使用临时 htoprc、合成 procfs 和一个受控真实子进程，覆盖预览零写入、精确八值、完整新式四键幂等、旧键同步、HTOPRC 优先级、键名及数字索引规范化、新建目录 0700、路径控制字符转义、无关字节保留、重复键与 header 顺序、CRLF、非 UTF-8、缺失文件、权限、备份、root／路径／符号链接拒绝、htop 运行阻断、中断清理和替换竞态。本契约未在真实交互式 htop TUI 上验收；现场应用后仍需按 [output-contract.md](references/output-contract.md) 做 tier-B。
