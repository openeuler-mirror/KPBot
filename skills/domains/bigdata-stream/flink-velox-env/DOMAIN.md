# Flink + GlutenFlink 环境只读检查（bigdata-stream 子领域）

Flink + GlutenFlink（velox 向量化执行栈）开发与运行环境的只读检查：统筹诊断与工具链、构建工具、C++ 依赖、JDK、Flink 发行版、源码仓、lib 部署状态、集群状态与 Nexmark 准备度检查。

- 发布插件：`kpbot-bigdata-flink-velox-env`（Claude Code：`/plugin install kpbot-bigdata-flink-velox-env@kpbot-marketplace`；install.sh：`--plugins kpbot-bigdata-flink-velox-env`）
- 所属领域：[大数据与流处理域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`flink-velox-build-tools-check`](flink-velox-build-tools-check/SKILL.md) | `kpbot-bigdata-flink-velox-env` | public | Flink + GlutenFlink（velox 向量化栈）构建辅助工具只读检查：在 PATH 上找 ninja、ccache、autoconf、 automake、libtool、flex、bison、python3、patchelf… |
| [`flink-velox-cluster-check`](flink-velox-cluster-check/SKILL.md) | `kpbot-bigdata-flink-velox-env` | public | Flink + GlutenFlink（velox 向量化栈）本安装的 Flink 集群只读检查：从 /proc 找归属本安装的守护进程（按 classpath 里 flink-dist jar 的真实路径），判它们实际加载的是 nativ… |
| [`flink-velox-cpp-deps-check`](flink-velox-cpp-deps-check/SKILL.md) | `kpbot-bigdata-flink-velox-env` | public | Flink + GlutenFlink（velox 向量化栈）C++ 依赖只读检查，两层：包管理器级 13 个库按头文件在 /usr/include（含 <triplet>/ 子目录）与 /usr/local/include 探测，缺的给… |
| [`flink-velox-env-check`](flink-velox-env-check/SKILL.md) | `kpbot-bigdata-flink-velox-env` | public | Flink + GlutenFlink（velox 向量化栈）环境统筹检查：一条命令按 --goal build\|native 依次调 flink-velox-env 检查家族的 9 个子 skill（只读子进程、各自超时），把各项 ok… |
| [`flink-velox-flink-dist-check`](flink-velox-flink-dist-check/SKILL.md) | `kpbot-bigdata-flink-velox-env` | public | Flink + GlutenFlink（velox 向量化栈）所依赖的 Flink 发行版只读检查：定位安装目录（FLINK_HOME 设了即唯一目标、按原样判 |
| [`flink-velox-jdk-check`](flink-velox-jdk-check/SKILL.md) | `kpbot-bigdata-flink-velox-env` | public | Flink + GlutenFlink（velox 向量化栈）Java 环境只读检查，一遍回答三件事：机器上有没有 JDK 17（构建要用）、 JAVA_HOME 是不是构建脚本该取的那个（它们优先读 JAVA_HOME）、Flink 守护… |
| [`flink-velox-lib-state-check`](flink-velox-lib-state-check/SKILL.md) | `kpbot-bigdata-flink-velox-env` | public | Flink + GlutenFlink（velox 向量化栈）在 `$FLINK_HOME/lib` 里部署状态的只读检查：按 jar 把 lib 判成三种构建之一—— native（没有任何 gluten/velox jar）、gfv（p… |
| [`flink-velox-nexmark-check`](flink-velox-nexmark-check/SKILL.md) | `kpbot-bigdata-flink-velox-env` | public | Flink + GlutenFlink（velox 向量化栈）跑 nexmark 基准所需两件东西的只读检查：Flink `lib/` 里的 nexmark-flink jar （nexmark 没有发布件，要从 github.com/ne… |
| [`flink-velox-source-repos-check`](flink-velox-source-repos-check/SKILL.md) | `kpbot-bigdata-flink-velox-env` | public | Flink + GlutenFlink（velox 向量化栈）三个源码仓的只读检查：velox、velox4j、gluten 各自存在、标志文件齐全（可用的 checkout）、经 git 读出分支与 HEAD，与构建基线分支（velox… |
| [`flink-velox-toolchain-check`](flink-velox-toolchain-check/SKILL.md) | `kpbot-bigdata-flink-velox-env` | public | Flink + GlutenFlink（velox 向量化栈）编译工具链只读检查：在 PATH 上找 git、cmake、gcc、g++、mvn 五件并取各自版本，逐项 ok/fail，缺的给 openEuler 包名（g++ → gcc-… |
<!-- END GENERATED:members -->

## 子域说明（原 `flink-velox-env/` 分组文档）

> 以下为迁入前分组文档正文；完整成员与发布插件以上方生成的成员表为准。

Flink + GlutenFlink（gluten-flink + velox4j + velox 向量化执行栈）开发与验证环境的**检查类** skill 家族：若干具体项检查子 skill 各自回答一个会单独提出的问题，一个统筹 skill（`flink-velox-env-check`）按目标（build / native）调度它们、聚合出 ok/warn/fail 与唯一 next_step。所有成员只扫不改——不装包、不克隆、不写 lib、不起停集群；修复动作是交给安装/构建/切换类 skill 的工单。

### 准入判据

新增成员须同时满足：

1. **只读**：不改动机器（不装包、不克隆、不写 lib、不起停集群）；输出 ok/warn/fail + 逐项 fix，fix 是工单不是动作；
2. **单一诉求**：回答一个会单独提出的问题（工具链 / 构建工具 / C++ 依赖 / JDK / Flink 发行版 / 源码仓 / lib 构建 / 集群 / nexmark），触发词与兄弟成员不重叠，负例互相指向；
3. **自带契约**：独立脚本（仅 Python 标准库）+ tier-A 契约用例 + 触发评估集；探测路径可经根前缀（sysroot / proc）整机造假，用例不触真机、不访问真实集群。

### 与其他子领域的边界

- 修复动作（克隆源码、装依赖、装 Flink 运行时、编译部署、切栈重启）→ [Flink + GlutenFlink 安装构建与集群切栈](../flink-velox-install/DOMAIN.md)（`flink-velox-build-env-prepare`、`flink-velox-runtime-install`、`flink-velox-stack-build`、`flink-velox-cluster-switch`、`flink-velox-setup`）；
- SQL 双跑等价性验证 → [Flink Native 向量化算子优化与语义校验](../flink-native/DOMAIN.md)（`flink-velox-e2e-verify`、`flink-velox-quick-verify`）；
- Nexmark 吞吐基准 → [Flink + GlutenFlink Nexmark 吞吐基准](../flink-nexmark/DOMAIN.md)。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/bigdata-stream/flink-velox-env/**`
