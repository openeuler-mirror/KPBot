---
name: flink-velox-setup
description: >
  Flink + GlutenFlink（velox 向量化栈）第二层全链薄调度：按目标（--for performance-verify 原生侧基准 /
  --for e2e-verify 双跑验证）先委派第一层 flink-velox-env-check 拿诊断（perf→--goal native、
  e2e→--goal build），把六组缺口翻译成安装家族的将执行命令链——build_env/repos/java 缺口→
  flink-velox-build-env-prepare apply --yes、flink/nexmark 缺口→flink-velox-runtime-install apply --yes、
  GlutenFlink 集未确认（仅 e2e）→flink-velox-stack-build apply --yes、lib 非 native 或 cluster 组失败→
  flink-velox-cluster-switch apply --yes --to native（修复在前、切栈在后）；plan 只打印不执行、零写盘，
  每步带解释器+绝对路径；apply --yes-chain 按序委派、每步后重新诊断按最新缺口继续（幂等续跑、
  已满足自动跳过、不前进即停），步骤失败即停（保留 steps/changes、next_step 指修复），终态交棒
  performance-verify 的 run --yes 或 e2e-verify 的双侧 run-sql.sh + changelog_diff。
  触发词：环境到基准一条龙、把环境弄到能跑性能验证、把环境弄到能跑双跑验证、按目标串环境、
  装到能跑为止、全链环境调度。不负责：单项环境细节 → flink-velox-env 检查家族（诊断事实来源）；
  安装/编译/切栈的实际动作 → flink-velox-install 安装家族四 skill（本 skill 只排序与委派，绝不重实现）；
  跑基准/双跑本身 → flink-velox-performance-verify / flink-velox-e2e-verify（终态交棒对象）。
compatibility: Linux（openEuler 验证），Python 3.7+ 标准库；须 flink-velox-env-check、flink-velox-install 四 skill 与下游 flink-velox-performance-verify / flink-velox-e2e-verify 装在本 skill 旁（源码树同域或安装后平铺均可），缺谁如实报缺；apply 会经委派真实改动机器（装包/克隆/编译/切栈重启）
metadata:
  skill_type: tool_assisted
  category: deployment
  domain: bigdata
  side_effect_free: "false"
  version: "1.0.0"
---

# flink-velox 全链目标调度（检查 → 安装 → 切栈 → 交棒）

「把这台机器弄到能跑 \<目标\>」不该靠人把工单一张张贴给每个 skill：`--for performance-verify`（原生侧 nexmark 基准）或 `--for e2e-verify`（双跑 SQL 验证）一条命令给全链。本 skill 是**薄调度层**：诊断永远是第一层 flink-velox-env-check 的（子进程委派，本 skill 不做任何探测），缺口翻译成安装家族**各自的** `apply --yes` 命令与切栈步骤，plan 逐条打印所将执行命令链；`apply --yes-chain` 按序委派执行，**每步执行后重新诊断**、按最新缺口继续——已满足的自动跳过、修不动的不原地打转、失败即停。它绝不 import、绝不在进程内调子 skill 的逻辑，也绝不重新实现任何一项探测或安装动作。目标→链路映射、组→步骤翻译与判据在 [setup-table.md](references/setup-table.md)。

## 术语

这套栈的官方叫法是 GlutenFlink；本 skill 自身不使用该缩写，它只原样出现在子 skill 的契约值里并按原样透传：切栈目标 `--to gfv`（与 `--to native` 相对）、备份目录 `<lib>.gfv-backup/`、lib-state 检查转述里的 `gfv` 构建判定（本 skill 据此识别 lib 现状）。`native` 不是缩写：指 lib 里没有 gluten/velox jar 的普通 Flink 构建。

## 使用场景

### 适用（应使用本 skill）

- 「把环境弄到能跑 performance-verify / e2e-verify」——要的不是又一份诊断，而是从现状到目标的完整执行链
- 装到一半断过（上一步装完、后面的还没跑）：`apply --yes-chain` 重跑即续（重诊断后已满足的自动跳过）
- 想先看全链再决定干不干：`plan --out FILE` 把逐条命令（解释器+绝对路径+每步 why）记成计划记录给用户看；`apply --yes-chain --plan FILE` 执行的**就是记录里的那条链**，链外一步不多跑

### 不适用（不要用本 skill）

- 想知道环境还差什么、单项细节判据 → `flink-velox-env-check` 及检查家族（本 skill 的诊断就是它，别绕过它看细节）
- 单步安装 / 编译 / 切栈要自己控制 → `flink-velox-install` 家族四 skill 直接用（plan 的链就是它们的命令）
- 跑基准 / 双跑本身 → `flink-velox-performance-verify` / `flink-velox-e2e-verify`（本 skill 终态交棒给它们）
- 既要目标又不是这两个目标（如只装 JDK）→ 直接用对应安装 skill，不必过全链

## 目标与链路映射

| --for | 第一层 goal | 链的终态 | 终态交棒 |
|---|---|---|---|
| `performance-verify` | `--goal native`（构建侧 4 项 disabled） | 诊断全绿且 lib 为 native（基准只跑原生侧，不编译） | `python3 …/performance_verify.py run --yes …` |
| `e2e-verify` | `--goal build`（全 9 项） | 诊断全绿、lib 为 native（双跑先跑原生侧）、GlutenFlink 集已由切栈存入 `<lib>.gfv-backup/` | 双侧 `bash …/run-sql.sh` + 中段切栈 + `changelog_diff.py` |

缺口按组翻译（详见 [setup-table.md](references/setup-table.md)）：build_env / repos / java 组缺口 → `flink-velox-build-env-prepare apply --yes`；flink 组或 nexmark 检查缺口 → `flink-velox-runtime-install apply --yes --prefix <父目录>`——**安装目标绑定诊断目标**：父目录取自显式 `--flink-home` 或 flink-dist 验证过的 home（契约文本 `ready: Flink <v> at <path>` 被 env-check 原样透传），只有 `<prefix>/flink` 形态的 home 是 runtime-install 能表示的目标（它建 `<prefix>/flink-<ver>` + `<prefix>/flink` 软链），否则 plan 直接 BLOCKED、apply 不动任何东西——修另一套 Flink 只会留下原缺口还改了别人；lib 组现状不是 GlutenFlink 完整集（仅 e2e）→ `flink-velox-stack-build apply --yes`；lib 现状不是 native、或 cluster 组的 cluster 检查失败 → `flink-velox-cluster-switch apply --yes --to native`（停着的集群由该重启拉起；切不动时如实停在下一步）。 lib 现状**优先读 lib-state 的结构化 `build` 字段**（env-check 透传，warn 不抹掉它），旧版 env-check 没有该字段才回退解析契约文本；lib-state 带 warn 而判据不可得时**不排切栈也不排重建**（未知 ≠ 非 native），不判 ready，next_step 转述第一层对该 warn 的工单。链序固定：**修复在前（build-env-prepare → runtime-install → stack-build）、切栈在后**。

e2e 的 GlutenFlink 集：检查家族看不见 `<lib>.gfv-backup/`，所以 lib 为 native 时集算"未确认"——但安排重建（stack-build）之前**先委派 `flink-velox-cluster-switch plan --to gfv --json`（只读）问备份能否恢复完整集**（完整性定义与 stack-build 相同；它的 plan **`success` 恒为 true，判定看 `steps[].status` 是否 `blocked`**，拒绝原因取该步原文），能则直接复用、跳过重建；没有备份才重建、再切回；备份非空却不可恢复（残缺）→ plan BLOCKED——重建的 jar 会与它在切回 native 时冲突，先清理或补全备份。集算"已存"的两种来源：本运行里跑过的 `--to native` 切栈（把完整集存入备份目录），或备份里已有可恢复的完整集（上次运行的，或本运行切栈后被中断）——这是 e2e 终态判 ready 的依据之一。已有可用备份还重建，lib 里会出现与备份同名的 jar，切回 native 时 cluster-switch 拒绝移动，重跑失败且 lib 留下新部署的 GlutenFlink jar。

## 流程

1. `plan`（默认）：委派第一层 env-check（`--for performance-verify`→`--goal native`；`--for e2e-verify`→`--goal build`；定位参数 `--flink-home` / `--nexmark-home` / `--repos-dir` 按各 skill 自己的 CLI 形态透传），把缺口翻译成**完整将执行命令链**打印（每步带解释器+绝对路径与 why），**不执行、零写盘**（`--out` 除外）。`--out FILE` 把本次 plan 记成**计划记录**（含完整契约 JSON），是 apply 授权的依据；不带 `--out` 时 next_step 提示先 `plan --out`。env-check 报缺检查 skill → NOT VERIFIED 退出 1（链不可推导，如实说缺谁）；链上某安装 skill 未装 → 链停在该步前，next_step 指名补装
2. `apply --yes-chain --plan FILE`：必须有 `--yes-chain` 与 `--plan FILE`（`plan --out FILE` 写出的计划记录）才执行（见「同意门」），记录缺失 / 不可读 / 不是 plan 记录 / 目标不符 / 不是完整 plan → 拒绝（退出 2，零子进程）。按序委派：`python3 <子脚本> apply --yes --json`（安装类步骤默认 3600s 超时，`--timeout` 可配），记录命令 / exit / 输出摘要进 `steps[]`；**授权范围 = 计划记录里列出的那条链**（apply 自己不推导授权），**每步执行后重新诊断**、按最新缺口在该链内继续——上一步已满足的自动跳过（幂等续跑）；诊断冒出记录里没有的步骤（机器在 plan 后变了，或某步的效果暴露了新缺口） → 不跑、如实停（exit 1），next_step 给出重新 `plan --out … --overwrite` 与再 `apply --plan` 的命令；同一命令要跑第二遍 = 诊断没前进 → 如实停（不原地打转）；**步骤失败即停**：先重新诊断一次（`diagnosis` 是该步之后的状态），`steps[]` / `changes[]`（各步子 skill changes 摘要聚合）全保留，`next_step` 指修复并注明修复后重跑即续
3. 终态：最新诊断全绿且 lib 为 native（e2e 另需集已存）→ `ready: true`，`next_step` 交棒下游完整命令——**每条交棒命令都带诊断验证过的 Flink home**（显式 `--flink-home`，否则 flink-dist 验证过的路径——检查带 warn 也算验证过，从其 next_step 的 `ready: Flink <v> at <path>` 读取，路径须真有 `bin/flink`）：run-sql 以 `FLINK_HOME=…` 前缀、中段切栈与 performance-verify 以 `--flink-home`，否则它们会退回各自的发现逻辑

## 同意门（红线）

子 skill 的 `--yes` 是安装家族自己的用户同意记录；本 skill 的 apply **必须同时有 `--yes-chain` 与 `--plan FILE`**——`--yes-chain` 是一次显式授权，`--plan FILE` 指名它覆盖的那份计划记录（`plan --out FILE` 写出、给用户看过的那条链；plan 打印的 apply 命令指向的正是刚写出的那个文件）：**授权到命令级——记录里列出的每条命令（含 `--flink-home` / `--prefix` 等定位参数）是唯一可能执行的**，apply 每步把本次拼出的命令与记录里的逐字比对，不一致（apply 带了不同的定位参数、或诊断出的 home 变了导致 `--prefix` 不同）即停、给出记录里那条与现在这条、要求重新 plan 与重新授权；冒出记录里没有的步骤同样即停。绝不禁默代授权：缺 `--yes-chain` 或缺 / 不可用 `--plan` 一律拒绝（退出 2，零执行）；`--yes`（含 `--y` 等前缀缩写）是子 skill 的同意位，本 skill 不接受；切栈含集群重启，它只有在链里才会跑，链外一步不多跑。

## 输出

`--json` 打印的即契约；对话里汇报时给出同一结构，`success`、`command`、`for`、`ready`、`diagnosis`（最近一次成功诊断的摘要：每步之后、以及失败/超时的步骤之后都重新诊断；链中止时为中止前最后一次）、`steps[]`、`changes[]`、`next_step`、`error_message` 必须保留。三个节选：plan --for performance-verify（java 组缺口 → 链一步）：

```json
{
  "flink_velox_setup_result": {
    "success": true,
    "command": "plan",
    "for": "performance-verify",
    "ready": false,
    "checked_at": "2026-11-26T14:00:00+08:00",
    "diagnosis": {
      "goal": "native",
      "success": false,
      "groups": [
        {"name": "java", "checks": [
          {"name": "jdk", "skill": "flink-velox-jdk-check", "status": "fail",
           "detail": "1 item(s) missing: JAVA_HOME", "next_step": "point JAVA_HOME at …, then rerun"}]},
        {"name": "lib", "checks": [
          {"name": "lib-state", "skill": "flink-velox-lib-state-check", "status": "ok",
           "detail": "ready: lib holds the native build", "next_step": "ready: lib holds the native build"}]}
      ],
      "missing": ["JAVA_HOME: …"],
      "next_step": "point JAVA_HOME at the JDK 17 …, then rerun"
    },
    "steps": [
      {"skill": "flink-velox-build-env-prepare",
       "command": "python3 /abs/flink-velox-install/flink-velox-build-env-prepare/scripts/build_env_prepare.py apply --yes --json",
       "why": "the build-preparation side reports gaps: jdk: 1 item(s) missing: JAVA_HOME",
       "status": "planned", "exit": null, "summary": ""}
    ],
    "changes": [],
    "next_step": "run python3 …/setup.py plan --for performance-verify --out setup-plan.json to record this chain for approval and show it to the user, then run python3 …/setup.py apply --yes-chain --plan setup-plan.json --for performance-verify (…); when the goal is ready, the hand-off is: goal performance-verify is ready: run the benchmark: python3 …/performance_verify.py run --yes",
    "error_message": "the goal is not ready: 1 step(s) in the chain"
  }
}
```

apply --yes-chain --plan setup-plan.json --for performance-verify 达成（步骤 done、changes 聚合、交棒下游）：

```json
{
  "flink_velox_setup_result": {
    "success": true,
    "command": "apply",
    "for": "performance-verify",
    "ready": true,
    "checked_at": "2026-11-26T14:20:00+08:00",
    "diagnosis": {
      "goal": "native", "success": true,
      "groups": [
        {"name": "java", "checks": [
          {"name": "jdk", "skill": "flink-velox-jdk-check", "status": "ok",
           "detail": "ready: JAVA_HOME points at the JDK 17", "next_step": "ready: JAVA_HOME points at the JDK 17"}]}],
      "missing": [], "next_step": "goal native is ready: all checks pass"},
    "steps": [
      {"skill": "flink-velox-build-env-prepare",
       "command": "python3 /abs/flink-velox-install/flink-velox-build-env-prepare/scripts/build_env_prepare.py apply --yes --json",
       "why": "the build-preparation side reports gaps: jdk: 1 item(s) missing: JAVA_HOME",
       "status": "done", "exit": 0, "summary": "flink-velox-build-env-prepare apply done"}],
    "changes": [
      {"skill": "flink-velox-build-env-prepare", "step": "packages", "action": "installed", "detail": "…"}],
    "next_step": "goal performance-verify is ready: run the benchmark: python3 /abs/flink-velox-performance-verify/scripts/performance_verify.py run --yes",
    "error_message": ""
  }
}
```

apply --yes-chain --plan setup-plan.json --for e2e-verify 中途停（切栈被拒；`diagnosis` 是失败那步之后重新诊断的状态——stack-build 已把 GlutenFlink 集部署进 lib）：

```json
{
  "flink_velox_setup_result": {
    "success": false,
    "command": "apply",
    "for": "e2e-verify",
    "ready": false,
    "checked_at": "2026-11-26T14:40:00+08:00",
    "diagnosis": {
      "goal": "build", "success": true,
      "groups": [
        {"name": "lib", "checks": [
          {"name": "lib-state", "skill": "flink-velox-lib-state-check", "status": "ok",
           "detail": "ready: lib holds the gfv build", "next_step": "ready: lib holds the gfv build"}]}],
      "missing": [], "next_step": "goal build is ready: all checks pass"},
    "steps": [
      {"skill": "flink-velox-stack-build",
       "command": "python3 /abs/flink-velox-install/flink-velox-stack-build/scripts/stack_build.py apply --yes --json",
       "why": "the GlutenFlink set is not confirmed in lib (lib-state: ready: lib holds the native build) — the double run needs the GlutenFlink side built",
       "status": "done", "exit": 0, "summary": "flink-velox-stack-build apply done"},
      {"skill": "flink-velox-cluster-switch",
       "command": "python3 /abs/flink-velox-install/flink-velox-cluster-switch/scripts/cluster_switch.py apply --yes --to native --json",
       "why": "the stack-build deploy leaves lib holding the GlutenFlink build",
       "status": "failed", "exit": 2,
       "summary": "cannot confirm that no job is running: REST … did not answer with jobs-running …"}],
    "changes": [
      {"skill": "flink-velox-stack-build", "step": "gluten", "action": "installed", "detail": "…"}],
    "next_step": "cannot confirm that no job is running: REST … did not answer with jobs-running …; after the fix, rerun python3 /abs/flink-velox-setup/scripts/setup.py apply --yes-chain --plan setup-plan.json --for e2e-verify — the chain resumes where it stopped",
    "error_message": "stopped at the flink-velox-cluster-switch step (exit 2)"
  }
}
```

- `steps[]` 条目键集恒定（`skill` / `command` / `why` / `status` / `exit` / `summary`）：plan 记 `planned`；apply 记 `done` / `failed`（含 exit 与子 skill 的 next_step/错误摘要）
- `changes[]`：apply 各步子 skill `changes` 摘要聚合（每条带 `skill` / `step` / `action` / `detail`），失败步骤已做的部分同样保留
- 中止态（env-check 崩溃 / 超时 / 无结果——含 env-check 拒绝显式定位符（如 `--flink-home` 下无 `bin/flink`），其 stderr 原因原样带入 `error_message`；以及 Ctrl-C / SIGTERM 中断）与拒绝态（apply 无 `--yes-chain`，或无 / 不可用的 `--plan`）输出**同一套全键**，中止态 `error_message` 以 `tool aborted:` 开头、退出码 2。观测位分两态：**首轮中止**与拒绝态为空值（diagnosis.groups / steps / changes）；**链中中止**（某步之后的重诊断失败、Ctrl-C / SIGTERM）保留已跑的 `steps[]` / `changes[]`（中断时正在跑的那步记 `failed` + interrupted）与中止前最后一次成功的诊断——已发生的事实不丢，但该 `diagnosis` 是上一步执行前的状态、不是现状
- 退出码：plan **0** 链已产出（ready 与否）、**1** 诊断 NOT VERIFIED 或链上安装 skill 缺、**2** 拒绝/工具中止/中断/`--out` 被拒/命令行非法（含 `--yes` 等未知选项）；apply **0** 目标达成（终态诊断全绿且在 native 侧）、**1** 中途停（步骤失败/超时/链外步骤/不前进/NOT VERIFIED）、**2** 同上
- 人读报告：诊断按组一行、链按步（含 why）、apply 另列 changes；结论行 READY / NOT READY / STOPPED / NOT VERIFIED / REFUSED + `next:` 行

## 环境约定

- **只委派、不重实现**：所有子 skill（第一层 env-check、安装家族四 skill）一律子进程调用（`python3 <脚本> --json`），绝不 import / 进程内调用；本 skill 自身零探测
- **plan 零执行零写盘**：不跑任何安装/下游子 skill，除 `--out` 外不写任何文件
- 子 skill 定位：`SETUP_SKILLS_ROOT` 指向的 skills 根优先（tier-A 桩专用），否则按本 skill 旁的源码树布局与安装后平铺各留一个候选（`flink-velox-env/<check>/`、`flink-velox-install/<skill>/` 或平铺 `<skill>/`）
- 定位参数透传：`--flink-home` → env-check / stack-build / cluster-switch；`--nexmark-home` → env-check / runtime-install；`--repos-dir` → env-check / build-env-prepare / runtime-install / stack-build（各按其 CLI 形态，不收该参数的 skill 留给其自己的发现逻辑）
- 超时：每个委派子进程默认 3600s（`--timeout` 覆盖，须为正数）；委派子进程在自有会话运行，**超时对整个进程组 SIGKILL**——它派生的 dnf / mvn / git / flink 孙进程一并收掉，报超时的步骤不会再留在机器上继续改。**Ctrl-C / SIGTERM 同样**：子进程在自有会话收不到终端的 SIGINT，本 skill 自己把整个进程组收掉，再以全键 JSON（exit 2、`tool aborted: interrupted…`）退出，不留裸 traceback、不留孤儿
- `--out` 留档受限：目标必须是项目目录（即运行时的当前工作目录）内的常规路径——**校验的路径就是写入的路径**：对原始参数逐段 lstat，任何一段是符号链接（含被链接的中间目录、`link/..`）一律拒绝；再对完整解析后的目标做项目目录包含性检查；存在性 / fifo 判断基于解析后的路径；写入用 `os.open(O_WRONLY|O_CREAT|O_NOFOLLOW, O_EXCL 或 O_TRUNC)` 打开**解析后的路径**，不跟随链接；项目目录之外一律拒绝；已存在的文件不覆盖，除非显式加 `--overwrite`；非普通文件（fifo 等）即使 `--overwrite` 也拒绝；**校验发生在任何子进程启动之前**
- `--plan`（apply 必填）：`plan --out FILE` 写出的计划记录（完整契约 JSON，`command` 为 plan）；apply 只执行记录里列出的链，记录缺失 / 不可读 / 不是 plan 记录 / 目标不符 / `success` 为 false → 拒绝启动

## 边界与相邻 skill

- `flink-velox-env-check`（第一层）：诊断的唯一事实来源；本 skill 消费其 groups/missing/next_step，绝不自诊
- `flink-velox-install` 家族四 skill：链上每步的真正执行者（build-env-prepare / runtime-install / stack-build / cluster-switch），`--yes` 是它们各自的同意记录
- `flink-velox-performance-verify` / `flink-velox-e2e-verify`：终态交棒对象；交棒命令照抄可跑（e2e 侧 `NNN_intent` 为用例名占位，按其证据树约定替换）
- 检查家族单项细节、双跑/基准的运行协议 → 各自 skill 自己的 SKILL.md
