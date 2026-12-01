# 目标→链路映射表（setup-table）

> `flink-velox-setup` 的调度判据：goal 映射、组→步骤翻译、链序、重诊断循环、同意门。
> 事实来源：`scripts/setup.py`（实现）。

## 1. 目标映射

| --for | 第一层 env-check goal | 链的终态 | 终态交棒 |
|---|---|---|---|
| `performance-verify` | `--goal native`（构建侧 4 项 disabled，jdk 按 native 口径 8/11/17） | 最新诊断全绿且 lib 为 native（不编译、不需要 GlutenFlink 集） | `python3 <abs>/performance_verify.py run --yes [--flink-home …] [--nexmark-home …]` |
| `e2e-verify` | `--goal build`（全 9 项，jdk 要 17） | 最新诊断全绿、lib 为 native（双跑先跑原生侧）、GlutenFlink 集已存入 `<lib>.gfv-backup/`（由本运行跑过的 `cluster-switch --to native` 存入） | 原生侧 `bash <abs>/run-sql.sh native …` → 中段经用户同意 `cluster-switch apply --yes --to gfv` → `bash <abs>/run-sql.sh gfv …` → `python3 <abs>/changelog_diff.py …` |

交棒命令一律带解释器+绝对路径照抄可跑；e2e 侧 `NNN_intent` 为用例名占位（按 flink-velox-e2e-verify 的项目根 `e2e/` 证据树约定替换）；`run-sql.sh` 读环境变量 FLINK_HOME，交棒命令带 `FLINK_HOME=… ` 前缀、切栈与 performance-verify 带 `--flink-home`——值是诊断验证过的 Flink home（显式 `--flink-home`，否则 flink-dist 契约文本里的路径）。

## 2. 组→步骤翻译（诊断缺口 → 安装家族各自的命令）

链序固定：**修复在前（build-env-prepare → runtime-install → stack-build），切栈在后**。每步即该 skill 自己的 `apply --yes`（定位参数按 §4 透传）。

| 诊断信号（第一层 groups） | 链上步骤 | 判据说明 |
|---|---|---|
| build_env / repos / java 任一组有 fail | `flink-velox-build-env-prepare apply --yes` | 工具链、构建工具、C++ 依赖、源码仓、JDK 都归它装（与第一层工单路由一致） |
| flink 组 fail，或 cluster 组的 nexmark 检查 fail | `flink-velox-runtime-install apply --yes --prefix <父目录>` | Flink 发行版与 nexmark 运行树都归它装。**安装目标绑定诊断目标**：`--prefix` 取显式 `--flink-home` 或 flink-dist 验证过的 home（契约文本 `ready: Flink <v> at <path>`）的父目录；只有 `<prefix>/flink` 形态可表示（installer 建 `<prefix>/flink-<ver>` + `<prefix>/flink` 软链），其它形态 → plan BLOCKED（exit 1）、apply 不执行；两者都没有（flink 检查失败且未传 `--flink-home`）→ installer 默认 /opt，步骤 why 如实注明 |
| （仅 e2e）lib 组现状不是完整 GlutenFlink 集 | `flink-velox-stack-build apply --yes` | lib 现状**优先读 lib-state 的结构化 `build`**（`native` / `gfv` / `partial`，env-check 透传；lib-state 带 warn（如同名多版本 jar）时它仍在），没有该字段（旧版 env-check）才回退到契约文本 `holds the gfv build` / `holds the native build`；native / partial 算未确认（重建），warn 且判据丢失（见下）不重建 |
| lib 组现状不是 native，或 cluster 组的 cluster 检查 fail | `flink-velox-cluster-switch apply --yes --to native` | lib 持 GlutenFlink（或半个）要挪出去；cluster 检查失败多由一次干净重启解决（停着的集群由切栈的 start 拉起；切不动时步骤失败如实停）。两个来源合并为**一个**切栈步 |

- goal=native 时 build_env / repos 两组为 disabled（第一层语义），不构成缺口——performance-verify 的链只可能含 build-env-prepare（java 缺口）、runtime-install、cluster-switch 三步
- **已满足 → 无步**：performance-verify 且 lib 已 native、cluster 全绿 → 链为空、ready
- **e2e 永远以切栈收尾**：lib=gfv → 只剩切栈；lib=native/partial → stack-build 后切栈（部署进 lib 的集被 `--to native` 存入备份，正是 gfv 侧后用的）
- **缺检查 skill（NOT VERIFIED）**：链不可推导——不猜，next_step 指名补装
- **链上安装 skill 未装**：链停在该步之前，next_step 指名补装（所列即所执行：列不出的命令不给）

## 3. 重诊断循环与停止判据（apply --yes-chain）

```
while True:
    诊断 = 委派 env-check（--goal <g>）
    若有 missing 检查 skill        → NOT VERIFIED 停（exit 1）
    缺口 = 按 §2 依最新诊断翻译
    授权范围                       → --plan FILE 记录里列出的那条链（apply 启动前读入；缺/不可用 → 拒绝 exit 2）
    若无缺口                      → 终态：ready 判定、交棒
    若该步不在记录的链内           → 停（exit 1；不跑，next_step 给重新 plan --out 与再 apply --plan 的命令）
    若该步命令本运行已执行过        → 不前进停（exit 1，转述第一层 next_step）
    执行该步（子进程 apply --yes --json，自有会话，默认 3600s）
    记录 steps[]（命令/exit/摘要）；聚合其 changes[]
    超时                          → 杀整个进程组；重新诊断；停（exit 1）
    Ctrl-C / SIGTERM              → 杀整个进程组；停（exit 2，全键 JSON，该步记 interrupted）
    失败                          → 重新诊断；停（exit 1，diagnosis 为该步之后的状态）
    成功且为切栈 --to native       → GlutenFlink 集标记已存（e2e 的 ready 判据）
```

- **授权范围 = 计划记录，到命令级**：`plan --out FILE` 写出的记录是用户看过的那条链（plan 打印的 apply 命令 `--plan` 指向的正是这个 FILE）；`apply --yes-chain --plan FILE` 只执行记录里列出的步骤，apply 自己不推导授权；每步把本次拼出的命令与记录里该 skill 的命令**逐字比对**——apply 带了不同的定位参数、或诊断出的 home 变了导致 `--prefix` 不同，都是"不是用户批准的那条命令"，停下并给出两条命令（记录里那条、现在这条）要求重新 plan 与重新授权。每步后的重诊断只在记录的链内续跑——诊断冒出记录里没有的步骤（plan 之后机器变了、或某步的效果暴露了新缺口，如切栈重启）**不跑**，exit 1 并要求重新 `plan --out … --overwrite` 与再 `apply --plan`。记录里已不需要的步骤自然跳过（记录 ⊇ 实际执行）。所见即所授权
- **幂等续跑**：断点续跑就是重跑 `apply --yes-chain`——每步后重诊断，上一步已满足的缺口自动消失
- **不前进即停**：同一条命令要跑第二遍，说明该步没治好它覆盖的缺口（如固定了检查路径不认的 `--flink-home`）——不原地打转，如实停并转述第一层的工单
- **失败即停**：链上不再前进；**失败后重新诊断一次**，返回的 `diagnosis` 是该步之后机器的状态（该步可能已经改了一半），重诊断本身失败则保留该步之前的那次；子 skill 的 next_step/错误进 `steps[].summary` 与顶层 `next_step`（注明修复后重跑即续）
- **e2e 的 ready**：诊断全绿 + lib native + 集"已存"三条件。"已存"两种来源：本运行切过栈（`--to native` 把完整集存入 `<lib>.gfv-backup/`），或**备份里已有可恢复的完整集**——安排 stack-build 之前先委派 `cluster-switch plan --to gfv --json`（只读，带验证过的 `--flink-home`）核实，完整性定义与 stack-build 相同；可恢复 → 跳过重建、视为已存（上次成功后重跑、或切栈后中断再续跑都落在这里：链为空直接 ready）；无备份 → 重建再切回（首次 e2e 的 plan 仍是非空链）；备份非空但不可恢复 → plan BLOCKED、apply 不执行（重建的 jar 切回时会与备份同名冲突，提示先清理/补全 `<lib>.gfv-backup`，附 cluster-switch 的原话）。lib 已是 GlutenFlink 时不问备份。
- **交棒绑定验证过的 home**：`FLINK_HOME=`（run-sql）/ `--flink-home`（切栈、performance-verify）取显式 `--flink-home`，否则 flink-dist 验证过的路径——检查成功时 env-check 把它的 `ready: Flink <v> at <path>` 放在 detail 里，检查带 warn（如没有 conf 文件）时 detail 被改写成 `warning: …`、原文保留在 next_step（末尾带 `(warnings above)`）：两种状态都算"已验证"，本工具先解析 next_step 再回退 detail；摘要里的 next_step 不截断（截断的路径就是错的 home）；解析出的路径必须真有 `bin/flink` 才绑定，否则不绑定（installer 默认前缀，why 注明）。
- **lib 判据丢失时不排任何步骤**：lib-state 带 warn 而判据不可得（旧版 env-check 没传 `build`、warn 文本里也没有构建名）→ "未知"不等于"非 native"：不排切栈（可能白白重启一个本就 native 的集群）、不排重建（可能为一个不存在的缺口编一整栈）；不判 ready，next_step 转述第一层对该 warn 的工单原文（如 remove the stale duplicate jars … and restart），error_message 为 `the lib build is unconfirmed: <warn detail>`。

## 4. 定位参数透传矩阵

| 本工具参数 | env-check | build-env-prepare | runtime-install | stack-build | cluster-switch | performance-verify（交棒） |
|---|---|---|---|---|---|---|
| `--flink-home DIR` | `--flink-home` | — | — | `--flink-home` | `--flink-home` | `--flink-home`（CLI） |
| `--nexmark-home DIR` | `--nexmark-home` | — | `--nexmark-home` | — | — | `--nexmark-home`（CLI） |
| `--repos-dir DIR` | `--repos-dir` | `--repos-dir` | `--repos-dir` | `--repos-dir` | — | — |
| （未传） | 留给各 skill 自己的发现逻辑（FLINK_HOME / NEXMARK_HOME / GFV_REPOS_DIR 或默认目录）；本工具不注入任何环境变量 | | | | | |

e2e 交棒的 `run-sql.sh` 不收 CLI 定位参数：读环境变量 FLINK_HOME，故以 `FLINK_HOME=… ` 前缀透传（值 = 诊断验证过的 home）；中段切栈命令带 `--flink-home`（同值）。

## 5. 同意门

| 形态 | 约定 |
|---|---|
| 子 skill 的 `--yes` | 安装家族各自的用户同意记录（含集群重启），由链上每步自带 |
| 本 skill 的 `--yes-chain` + `--plan FILE` | 一次显式授权，覆盖的正是 `--plan FILE` 计划记录（`plan --out FILE`）里列出的那条链；apply 只执行记录里的步骤，诊断冒出记录外的步骤即停、要求重新 plan 与重新授权——链外一步不多跑。缺 `--yes-chain`、缺 / 不可用 `--plan`（缺失、不可读、不是 plan 记录、目标不符、`success` 为 false）一律拒绝 exit 2 零子进程。`--yes` 是子 skill 的同意位，本工具不接受（含 `--y` 等前缀缩写） |
| 无 `--yes-chain` 的 apply | 一律拒绝（exit 2，完整契约 JSON、`error_message` 以 `refused:` 开头、零子进程） |
| 静默代授权 | 绝不：本 skill 不会替用户补任何同意位 |

## 6. 输出契约（键集恒定）

顶层键：`success` / `command`（`plan` | `apply`）/ `for` / `ready` / `diagnosis` / `steps` / `changes` / `next_step` / `error_message` / `checked_at`。

- `diagnosis` 键集恒定：`goal` / `success` / `groups`（每组 `name` + `checks`，每检查 `name` / `skill` / `status` / `detail` / `next_step` / `build`——`build` 为 lib-state 的结构化构建判定（原样透传，其它检查为 null），`next_step` 不截断；为第一层结果的摘要转述）/ `missing` / `next_step`（第一层原文）
- `steps[]` 条目键集恒定：`skill` / `command` / `why` / `status`（`planned` | `done` | `failed`）/ `exit` / `summary`
- `changes[]`：apply 聚合的各步子 skill changes 摘要（`skill` / `step` / `action` / `detail`）
- 中止态（`tool aborted:`）与拒绝态（`refused:`）同一套全键；观测位分两态：**首轮中止**（诊断未发生 / 被拒绝）与拒绝态为空值；**链中中止**（重诊断失败、Ctrl-C / SIGTERM）保留已跑的 `steps[]` / `changes[]` 与中止前最后一次成功的诊断——已发生的事实不丢，但该 `diagnosis` 是上一步执行前的状态、不是现状
- 退出码：plan 0 链已产出 / 1 NOT VERIFIED 或链上 skill 缺 / 2 拒绝·中止·`--out`·命令行；apply 0 目标达成 / 1 中途停 / 2 同 plan

`--out` 护栏（校验的路径就是写入的路径）：对原始参数**逐段** lstat，任何一段是符号链接（含中间目录、`link/..`）即拒；完整解析后的目标须在当前工作目录（realpath）内；已存在需 `--overwrite`、非普通文件即使 `--overwrite` 也拒绝（均基于解析后的路径）；写入用 `os.open(O_WRONLY|O_CREAT|O_NOFOLLOW, O_EXCL / O_TRUNC)` 打开解析后的路径、不跟随链接；**校验发生在任何子进程启动之前**，写入时再校验一遍。`plan --out FILE` 的记录同时是 apply 的 `--plan FILE`。

## 7. 子 skill 定位

1. `SETUP_SKILLS_ROOT` 指向 skills 根时权威：只查其下候选（tier-A 桩专用）
2. 否则按本 skill 旁的布局，每个 skill 两个候选：源码树形（`flink-velox-env/<check>/`、`flink-velox-install/<skill>/`）与安装后平铺形（`<skill>/`，安装器会把子域拍平）；下游两 verify 在两种布局下同形
3. 定位失败按 §2 的"链上 skill 未装"如实报（缺 env-check 本身：plan/apply 都退出 1，不假装诊断过）
