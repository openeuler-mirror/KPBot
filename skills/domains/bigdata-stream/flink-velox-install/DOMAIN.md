# Flink + GlutenFlink 安装构建与集群切栈（bigdata-stream 子领域）

Flink + GlutenFlink（velox 向量化执行栈）全链调度、构建环境准备、Flink 运行时与 Nexmark 安装、源码编译部署以及原生 Flink 与 GlutenFlink 双栈切换。

- 发布插件：`kpbot-bigdata-flink-velox-install`（Claude Code：`/plugin install kpbot-bigdata-flink-velox-install@kpbot-marketplace`；install.sh：`--plugins kpbot-bigdata-flink-velox-install`）
- 所属领域：[大数据与流处理域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`flink-velox-build-env-prepare`](flink-velox-build-env-prepare/SKILL.md) | `kpbot-bigdata-flink-velox-install` | public | Flink + GlutenFlink（velox 向量化栈）构建环境准备——克隆 velox / velox4j / gluten 三个源码仓、装 openEuler 系统包 （工具链 + 构建工具 + 13 个 C++ 库 + JDK… |
| [`flink-velox-cluster-switch`](flink-velox-cluster-switch/SKILL.md) | `kpbot-bigdata-flink-velox-install` | public | 在 native 与 GlutenFlink 构建之间切换 Flink 的 lib 并重启集群：`--to native` 把 lib 里所有 gluten/velox jar 挪到 lib.gfv-backup/（不删、不覆盖）， `--… |
| [`flink-velox-runtime-install`](flink-velox-runtime-install/SKILL.md) | `kpbot-bigdata-flink-velox-install` | public | 安装 Flink + GlutenFlink（velox 向量化栈）所依赖的 Flink 运行时与 nexmark 基准件——官方 Flink 1.19.x 二进制包 （镜像下载，sha512 恒取 archive.apache.org 校… |
| [`flink-velox-setup`](flink-velox-setup/SKILL.md) | `kpbot-bigdata-flink-velox-install` | public | Flink + GlutenFlink（velox 向量化栈）第二层全链薄调度：按目标（--for performance-verify 原生侧基准 / --for e2e-verify 双跑验证）先委派第一层 flink-velox-en… |
| [`flink-velox-stack-build`](flink-velox-stack-build/SKILL.md) | `kpbot-bigdata-flink-velox-install` | public | 编译并部署 GlutenFlink 构建（Flink + GlutenFlink，velox 向量化栈）：在 velox4j 源码仓 mvn 构建（对着工作区 velox 源码编原生 .so）， 在 gluten-flink 源码仓构建 p… |
<!-- END GENERATED:members -->

## 子域说明（原 `flink-velox-install/` 分组文档）

> 以下为迁入前分组文档正文；完整成员与发布插件以上方生成的成员表为准。

Flink + GlutenFlink（gluten-flink + velox4j + velox 向量化执行栈）环境的**动作类** skill 家族：每一步都会改动机器，所以共用一个执行模型：`plan`（默认）只打印将执行的命令与变更，`apply --yes` 才执行（幂等、失败即停、记录变更清单），`verify` 调 [Flink + GlutenFlink 环境只读检查](../flink-velox-env/DOMAIN.md) 家族复查。它是检查家族各项 `fix` / `next_step` 的执行者：检查只说"缺什么"，本子域负责"装上"。成员按"构建环境 → 运行时 → 编译部署 → 切栈"的顺序互相衔接，由 `flink-velox-setup` 统一薄调度。

### 准入判据

新增成员须同时满足：

1. **plan 默认、apply 显式确认**：不带 `--yes` 的 apply 必须拒绝；plan 不写任何文件、不运行任何改动机器的命令；
2. **幂等与失败即停**：每步先探测、已满足则跳过；第一步失败即停并报告已做 / 未做，重跑安全；不自动删除用户已有的目录；
3. **可核对**：变更清单（装了什么、克隆了什么、写了什么、挪了什么）进 JSON；需 root 的步骤在非 root 下拒绝而非降级；回退路径文档化（备份目录、变更清单），不自动卸载。

### 与其他子领域的边界

- "缺什么"的诊断 → [Flink + GlutenFlink 环境只读检查](../flink-velox-env/DOMAIN.md)（只读，随本插件依赖自动一并安装）；
- SQL 双跑等价性验证 → [Flink Native 向量化算子优化与语义校验](../flink-native/DOMAIN.md)（`flink-velox-e2e-verify`）；
- Nexmark 吞吐基准 → [Flink + GlutenFlink Nexmark 吞吐基准](../flink-nexmark/DOMAIN.md)（`flink-velox-performance-verify`）。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/bigdata-stream/flink-velox-install/**`
