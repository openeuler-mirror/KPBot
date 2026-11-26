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
- 想先看全链再决定干不干：`plan` 给出逐条命令（解释器+绝对路径+每步 why），所见即所授权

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

缺口按组翻译（详见 [setup-table.md](references/setup-table.md)）：build_env / repos / java 组缺口 → `flink-velox-build-env-prepare apply --yes`；flink 组或 nexmark 检查缺口 → `flink-velox-runtime-install apply --yes`；lib 组现状不是 GlutenFlink 完整集（仅 e2e）→ `flink-velox-stack-build apply --yes`；lib 现状不是 native、或 cluster 组的 cluster 检查失败 → `flink-velox-cluster-switch apply --yes --to native`（停着的集群由该重启拉起；切不动时如实停在下一步）。链序固定：**修复在前（build-env-prepare → runtime-install → stack-build）、切栈在后**。

e2e 的 GlutenFlink 集：检查家族看不见 `<lib>.gfv-backup/`，所以 lib 为 native 时集算"未确认"→ 链含 stack-build；切到 native 的同一步会把完整集存入备份目录，**只有本运行里跑过的切栈算"已存"**——这是 e2e 终态判 ready 的依据之一（也是重跑 e2e 目标会重建栈的原因，如实代价）。

## 流程

1. `plan`（默认）：委派第一层 env-check（`--for performance-verify`→`--goal native`；`--for e2e-verify`→`--goal build`；定位参数 `--flink-home` / `--nexmark-home` / `--repos-dir` 按各 skill 自己的 CLI 形态透传），把缺口翻译成**完整将执行命令链**打印（每步带解释器+绝对路径与 why），**不执行、零写盘**（`--out` 除外）。env-check 报缺检查 skill → NOT VERIFIED 退出 1（链不可推导，如实说缺谁）；链上某安装 skill 未装 → 链停在该步前，next_step 指名补装
2. `apply --yes-chain`：先有 plan、后加 `--yes-chain` 才执行（见「同意门」）。按序委派：`python3 <子脚本> apply --yes --json`（安装类步骤默认 3600s 超时，`--timeout` 可配），记录命令 / exit / 输出摘要进 `steps[]`；**每步执行后重新诊断**、按最新缺口继续——上一步已满足的自动跳过（幂等续跑）；同一命令要跑第二遍 = 诊断没前进 → 如实停（不原地打转）；**步骤失败即停**：`steps[]` / `changes[]`（各步子 skill changes 摘要聚合）全保留，`next_step` 指修复并注明修复后重跑即续
3. 终态：最新诊断全绿且 lib 为 native（e2e 另需集已存）→ `ready: true`，`next_step` 交棒下游完整命令

## 同意门（红线）

子 skill 的 `--yes` 是安装家族自己的用户同意记录；本 skill 的 apply **必须 `--yes-chain`**——一次显式授权覆盖链上各步，且 plan 已逐条列出全部命令：**所见即所授权**。绝不禁默代授权：无 `--yes-chain` 一律拒绝（退出 2，零执行）；切栈含集群重启，授权范围就是 plan 列出的那几条 `apply --yes`，链外一步不多跑。

## 输出

`--json` 打印的即契约；对话里汇报时给出同一结构，`success`、`command`、`for`、`ready`、`diagnosis`（最新 env-check 的 groups 摘要 + missing + next_step）、`steps[]`、`changes[]`、`next_step`、`error_message` 必须保留（下例 plan --for performance-verify：java 组缺口 → 链一步，节选）：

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
    "next_step": "run python3 …/setup.py apply --yes-chain --for performance-verify to execute the chain (…); when the goal is ready, the hand-off is: goal performance-verify is ready: run the benchmark: python3 …/performance_verify.py run --yes",
    "error_message": "the goal is not ready: 1 step(s) in the chain"
  }
}
```

- `steps[]` 条目键集恒定（`skill` / `command` / `why` / `status` / `exit` / `summary`）：plan 记 `planned`；apply 记 `done` / `failed`（含 exit 与子 skill 的 next_step/错误摘要）
- `changes[]`：apply 各步子 skill `changes` 摘要聚合（每条带 `skill` / `step` / `action` / `detail`），失败步骤已做的部分同样保留
- 中止态（env-check 崩溃 / 超时 / 无结果——含 env-check 拒绝显式定位符（如 `--flink-home` 下无 `bin/flink`），其 stderr 原因原样带入 `error_message`）与拒绝态（apply 无 `--yes-chain`）输出**同一套全键**，观测位（diagnosis.groups / steps / changes）为空值；中止态 `error_message` 以 `tool aborted:` 开头、退出码 2
- 退出码：plan **0** 链已产出（ready 与否）、**1** 诊断 NOT VERIFIED 或链上安装 skill 缺、**2** 拒绝/工具中止/`--out` 被拒/命令行非法；apply **0** 目标达成（终态诊断全绿且在 native 侧）、**1** 中途停（步骤失败/不前进/NOT VERIFIED）、**2** 同上
- 人读报告：诊断按组一行、链按步（含 why）、apply 另列 changes；结论行 READY / NOT READY / STOPPED / NOT VERIFIED / REFUSED + `next:` 行

## 环境约定

- **只委派、不重实现**：所有子 skill（第一层 env-check、安装家族四 skill）一律子进程调用（`python3 <脚本> --json`），绝不 import / 进程内调用；本 skill 自身零探测
- **plan 零执行零写盘**：不跑任何安装/下游子 skill，除 `--out` 外不写任何文件
- 子 skill 定位：`SETUP_SKILLS_ROOT` 指向的 skills 根优先（tier-A 桩专用），否则按本 skill 旁的源码树布局与安装后平铺各留一个候选（`flink-velox-env/<check>/`、`flink-velox-install/<skill>/` 或平铺 `<skill>/`）
- 定位参数透传：`--flink-home` → env-check / stack-build / cluster-switch；`--nexmark-home` → env-check / runtime-install；`--repos-dir` → env-check / build-env-prepare / runtime-install / stack-build（各按其 CLI 形态，不收该参数的 skill 留给其自己的发现逻辑）
- 超时：每个委派子进程默认 3600s（`--timeout` 覆盖，须为正数）；委派子进程在自有会话运行，**超时对整个进程组 SIGKILL**——它派生的 dnf / mvn / git / flink 孙进程一并收掉，报超时的步骤不会再留在机器上继续改
- `--out` 留档受限：目标必须是项目目录（即运行时的当前工作目录）内的常规路径——项目目录之外、符号链接（含指向项目内的）一律拒绝；已存在的文件不覆盖，除非显式加 `--overwrite`；非普通文件（fifo 等）即使 `--overwrite` 也拒绝；**校验发生在任何子进程启动之前**

## 边界与相邻 skill

- `flink-velox-env-check`（第一层）：诊断的唯一事实来源；本 skill 消费其 groups/missing/next_step，绝不自诊
- `flink-velox-install` 家族四 skill：链上每步的真正执行者（build-env-prepare / runtime-install / stack-build / cluster-switch），`--yes` 是它们各自的同意记录
- `flink-velox-performance-verify` / `flink-velox-e2e-verify`：终态交棒对象；交棒命令照抄可跑（e2e 侧 `NNN_intent` 为用例名占位，按其证据树约定替换）
- 检查家族单项细节、双跑/基准的运行协议 → 各自 skill 自己的 SKILL.md
