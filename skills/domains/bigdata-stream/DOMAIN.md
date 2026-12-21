# 大数据与流处理域

Spark / Gluten / Velox 列式 SQL 执行算子、Flink + GlutenFlink 流计算栈、Apache Kafka、搜推业务 DAG（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。

本域已按子领域拆分（[仓库结构 §1.2](../../../docs/governance/repo-structure.md)）：**每个子领域是一个目录、一个可单独安装的插件，也是一个负责人边界**。子领域在 [`domain.yaml`](domain.yaml) 中登记（插件名、范围、owners），各子领域目录下的 `DOMAIN.md` 记录其成员、域内路由与评审口径。原归本域的 3 个通用算子微内核代码生成技能（`codegen-interface-threading`、`codegen-openmp-integration`、`codegen-semantic-path-split`）已归位至 [simd-codegen 域](../simd-codegen/DOMAIN.md)。技能一律按名引用，安装后与其他技能平铺同级。

## 子领域

<!-- BEGIN GENERATED:subdomains (tools/build_domain_docs.py) -->
| 子领域 | 目录 | 插件 | 技能数 | 范围 |
|---|---|---|---|---|
| [Flink + GlutenFlink 环境只读检查](flink-velox-env/DOMAIN.md) | `flink-velox-env/` | `kpbot-bigdata-flink-velox-env` | 10 | Flink + GlutenFlink（velox 向量化执行栈）开发与运行环境的只读检查：统筹诊断与工具链、构建工具、C++ 依赖、JDK、Flink 发行版、源码仓、lib 部署状态、集群状态与 Nexmark 准备度检查 |
| [Flink + GlutenFlink 安装构建与集群切栈](flink-velox-install/DOMAIN.md) | `flink-velox-install/` | `kpbot-bigdata-flink-velox-install` | 5 | Flink + GlutenFlink（velox 向量化执行栈）全链调度、构建环境准备、Flink 运行时与 Nexmark 安装、源码编译部署以及原生 Flink 与 GlutenFlink 双栈切换 |
| [Flink + GlutenFlink Nexmark 吞吐基准](flink-nexmark/DOMAIN.md) | `flink-nexmark/` | `kpbot-bigdata-flink-nexmark` | 6 | Flink 与 GlutenFlink（velox 向量化栈）Nexmark 固定口径基准引擎、原生侧吞吐基线核验，以及窗口聚合、表达式/UDF、双流 Join 与 Top-N/排名四类语义查询专项吞吐基准 |
| [Flink Native 向量化算子优化与语义校验](flink-native/DOMAIN.md) | `flink-native/` | `kpbot-bigdata-flink-native` | 5 | Flink SQL 在 Velox C++ 向量化栈上的有状态流算子优化、JVM↔native JNI 传输税消除、双端对比基准协议，以及双栈端到端与单侧快速 changelog 语义等价校验 |
| [列式 SQL 引擎算子与 Shuffle 优化](columnar-sql/DOMAIN.md) | `columnar-sql/` | `kpbot-bigdata-columnar-sql` | 15 | Spark / Gluten / Velox 列式 SQL 引擎的哈希连接快路径、字符串物化、运行时过滤下推、ROLLUP 聚合复用、TPC-DS Q51/Q72 专项算子剪枝与原生 Shuffle 字符串序列化优化 |
| [Apache Kafka 部署检查与性能基准](kafka/DOMAIN.md) | `kafka/` | `kpbot-bigdata-kafka` | 3 | Apache Kafka 集群只读环境探针、部署与健康校验，以及可复现的多轮合成负载吞吐与延迟基准测试 |
| [搜推业务链路与 DAG 全栈优化](sra-dag/DOMAIN.md) | `sra-dag/` | `kpbot-bigdata-sra` | 2 | 搜索、推荐与广告（SRA）业务链路的场景架构梳理报告与鲲鹏全栈 DAG 优化使能方法总表 |

整域安装用 bundle 插件 `kpbot-bigdata-stream`（依赖上表全部插件，本身不含技能）。
<!-- END GENERATED:subdomains -->

## 安装

- 单个子领域：Claude Code 用 `/plugin install <插件>@kpbot-marketplace`；install.sh 用 `bash install.sh project <claude|opencode|codex|dsh> --plugins <插件>[,<插件>...]`。插件声明的依赖会一并安装（例如安装 `kpbot-bigdata-flink-velox-install` 会自动安装其验证所需的 `kpbot-bigdata-flink-velox-env`）。
- 整个领域：安装 bundle 插件 `kpbot-bigdata-stream`。
- 不带 `--plugins` 时，安装器仍安装全部插件（含本域全部子领域），行为与拆分前一致。

## 目录约定

- 领域根目录只放 `domain.yaml`、`DOMAIN.md` 与已登记的子领域目录；子领域目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（`tools/validate_catalog.py` R10）。
- 新增技能：放进对应子领域目录，`skill.yaml` 声明 `domain: bigdata-stream`、`subdomain: <子领域>`、`package: <子领域插件>`（R11）；正文按名提到的其他插件的技能写进 `requires`（硬依赖，安装时一并装上）或 `suggests`（软依赖，运行时提示）（R12）。
- 新增子领域：新建目录、目录下的 `DOMAIN.md`（含 `<!-- BEGIN GENERATED:members -->` 生成区块）与 `.claude-plugin/plugin.json`，在 `domain.yaml` 登记，再依次运行 `tools/build_catalog.py`、`tools/build_domain_docs.py`、`tools/build_claude_plugins.py`。
- 成员表与子领域索引由 `tools/build_domain_docs.py` 生成，不手改；手写内容放在生成区块之外。

## 附：原 `app-tuner` 侧 `bigdata/` 框架调优分组说明

除本域各子领域插件外，Spark / Flink 通用框架参数调优方法与脚本位于同级技能 [`application-config-optimization`](../os-system-tuning/application-config-optimization/SKILL.md)（位于 [os-system-tuning 域](../os-system-tuning/DOMAIN.md)）：

| 位置 | 内容 |
|---|---|
| [`application-config-optimization/references/bigdata-playbook.md`](../os-system-tuning/application-config-optimization/references/bigdata-playbook.md) | Spark / Flink 参数推荐（ARM）、容器内存计算公式、Benchmark 执行流程与 Spark on YARN 资源自动计算 |
| `../os-system-tuning/application-config-optimization/scripts/` | `apply_spark_config.sh`、`apply_flink_config.sh`、`run_tpcds_benchmark.sh`、`start_tm.sh`、`cleanup_benchmark_env.sh` |
| [`application-config-optimization/SKILL.md`](../os-system-tuning/application-config-optimization/SKILL.md)「大数据框架专项承接」 | 承接路由：`workload_type` 命中 spark/flink 或检测到 `spark-defaults.conf` / `flink-conf.yaml` 时引用上述 playbook |

边界：算子与跨语言桥代码优化归本域 `columnar-sql/`、`flink-native/` 子领域；单机系统层归 [os-system-tuning 域](../os-system-tuning/DOMAIN.md)；OLAP/KV/分布式存储归 [database-storage 域](../database-storage/DOMAIN.md)；容器与沙箱归 [agentic-infra 域](../agentic-infra/DOMAIN.md)。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 子领域 | 发布插件 | description 首句 |
|---|---|---|---|
| [`flink-native-bench-protocol`](flink-native/flink-native-bench-protocol/SKILL.md) | Flink Native 向量化算子优化与语义校验 | `kpbot-bigdata-flink-native` | 工作场景：Flink SQL 流作业在 native 向量化栈与原生 Flink 之间做性能对比、或 为向量化栈优化工作建立可信基线时使用 |
| [`flink-native-jni-transport-tax`](flink-native/flink-native-jni-transport-tax/SKILL.md) | Flink Native 向量化算子优化与语义校验 | `kpbot-bigdata-flink-native` | 工作场景：JVM 与 native（C/C++）混合引擎中，跨语言数据桥成为性能瓶颈——算子或 内核已优化、端到端仍差数倍，或每行/每批的固定开销占比异常时使用 |
| [`flink-native-stateful-operator-tuning`](flink-native/flink-native-stateful-operator-tuning/SKILL.md) | Flink Native 向量化算子优化与语义校验 | `kpbot-bigdata-flink-native` | 工作场景：Flink SQL 有状态流算子（Top-N、ROW_NUMBER 去重、分组聚合、Join 等 keyed 算子）运行在向量化执行栈（Flink planner 影子翻译 + velox C++ 引擎）上，出现内存占用 数倍于原… |
| [`flink-nexmark-bench`](flink-nexmark/flink-nexmark-bench/SKILL.md) | Flink + GlutenFlink Nexmark 吞吐基准 | `kpbot-bigdata-flink-nexmark` | Flink + GlutenFlink（velox 向量化栈）nexmark 基准的**引擎**：一份 runner 跑固定口径 （1 亿 events / 5e7 tps / blackhole / warmup，口径文件 conf/ne… |
| [`flink-velox-build-env-prepare`](flink-velox-install/flink-velox-build-env-prepare/SKILL.md) | Flink + GlutenFlink 安装构建与集群切栈 | `kpbot-bigdata-flink-velox-install` | Flink + GlutenFlink（velox 向量化栈）构建环境准备——克隆 velox / velox4j / gluten 三个源码仓、装 openEuler 系统包 （工具链 + 构建工具 + 13 个 C++ 库 + JDK… |
| [`flink-velox-build-tools-check`](flink-velox-env/flink-velox-build-tools-check/SKILL.md) | Flink + GlutenFlink 环境只读检查 | `kpbot-bigdata-flink-velox-env` | Flink + GlutenFlink（velox 向量化栈）构建辅助工具只读检查：在 PATH 上找 ninja、ccache、autoconf、 automake、libtool、flex、bison、python3、patchelf… |
| [`flink-velox-cluster-check`](flink-velox-env/flink-velox-cluster-check/SKILL.md) | Flink + GlutenFlink 环境只读检查 | `kpbot-bigdata-flink-velox-env` | Flink + GlutenFlink（velox 向量化栈）本安装的 Flink 集群只读检查：从 /proc 找归属本安装的守护进程（按 classpath 里 flink-dist jar 的真实路径），判它们实际加载的是 nativ… |
| [`flink-velox-cluster-switch`](flink-velox-install/flink-velox-cluster-switch/SKILL.md) | Flink + GlutenFlink 安装构建与集群切栈 | `kpbot-bigdata-flink-velox-install` | 在 native 与 GlutenFlink 构建之间切换 Flink 的 lib 并重启集群：`--to native` 把 lib 里所有 gluten/velox jar 挪到 lib.gfv-backup/（不删、不覆盖）， `--… |
| [`flink-velox-cpp-deps-check`](flink-velox-env/flink-velox-cpp-deps-check/SKILL.md) | Flink + GlutenFlink 环境只读检查 | `kpbot-bigdata-flink-velox-env` | Flink + GlutenFlink（velox 向量化栈）C++ 依赖只读检查，两层：包管理器级 13 个库按头文件在 /usr/include（含 <triplet>/ 子目录）与 /usr/local/include 探测，缺的给… |
| [`flink-velox-e2e-verify`](flink-native/flink-velox-e2e-verify/SKILL.md) | Flink Native 向量化算子优化与语义校验 | `kpbot-bigdata-flink-native` | Flink SQL 双栈端到端等价性验证——同一条 SQL 在原生 Flink 与 GlutenFlink （velox 向量化栈）上以完全相同的固定输入双跑，把 print sink 的 changelog 输出（+I/-U/+U/-D）… |
| [`flink-velox-env-check`](flink-velox-env/flink-velox-env-check/SKILL.md) | Flink + GlutenFlink 环境只读检查 | `kpbot-bigdata-flink-velox-env` | Flink + GlutenFlink（velox 向量化栈）环境统筹检查：一条命令按 --goal build\|native 依次调 flink-velox-env 检查家族的 9 个子 skill（只读子进程、各自超时），把各项 ok… |
| [`flink-velox-flink-dist-check`](flink-velox-env/flink-velox-flink-dist-check/SKILL.md) | Flink + GlutenFlink 环境只读检查 | `kpbot-bigdata-flink-velox-env` | Flink + GlutenFlink（velox 向量化栈）所依赖的 Flink 发行版只读检查：定位安装目录（FLINK_HOME 设了即唯一目标、按原样判 |
| [`flink-velox-jdk-check`](flink-velox-env/flink-velox-jdk-check/SKILL.md) | Flink + GlutenFlink 环境只读检查 | `kpbot-bigdata-flink-velox-env` | Flink + GlutenFlink（velox 向量化栈）Java 环境只读检查，一遍回答三件事：机器上有没有 JDK 17（构建要用）、 JAVA_HOME 是不是构建脚本该取的那个（它们优先读 JAVA_HOME）、Flink 守护… |
| [`flink-velox-lib-state-check`](flink-velox-env/flink-velox-lib-state-check/SKILL.md) | Flink + GlutenFlink 环境只读检查 | `kpbot-bigdata-flink-velox-env` | Flink + GlutenFlink（velox 向量化栈）在 `$FLINK_HOME/lib` 里部署状态的只读检查：按 jar 把 lib 判成三种构建之一—— native（没有任何 gluten/velox jar）、gfv（p… |
| [`flink-velox-nexmark-agg`](flink-nexmark/flink-velox-nexmark-agg/SKILL.md) | Flink + GlutenFlink Nexmark 吞吐基准 | `kpbot-bigdata-flink-nexmark` | 测 GlutenFlink 对窗口聚合本身的加速：nexmark 七个聚合语义查询 q4（MAX(price) 嵌套 AVG(final) 两层聚合）/ q5（hopping 2s/10s）/ q11（session gap 10s）/ q… |
| [`flink-velox-nexmark-check`](flink-velox-env/flink-velox-nexmark-check/SKILL.md) | Flink + GlutenFlink 环境只读检查 | `kpbot-bigdata-flink-velox-env` | Flink + GlutenFlink（velox 向量化栈）跑 nexmark 基准所需两件东西的只读检查：Flink `lib/` 里的 nexmark-flink jar （nexmark 没有发布件，要从 github.com/ne… |
| [`flink-velox-nexmark-expr`](flink-nexmark/flink-velox-nexmark-expr/SKILL.md) | Flink + GlutenFlink Nexmark 吞吐基准 | `kpbot-bigdata-flink-nexmark` | nexmark 表达式 / 函数 / UDF 类查询吞吐基准：固定跑 q1/q2/q10/q14/q21/q22——六个逐行表达式语义查询 （标量算术 / 谓词+内建函数 / datetime / 正则与字符串拆分 / 标量 UDF 各有形… |
| [`flink-velox-nexmark-join`](flink-nexmark/flink-velox-nexmark-join/SKILL.md) | Flink + GlutenFlink Nexmark 吞吐基准 | `kpbot-bigdata-flink-nexmark` | nexmark Join 类查询吞吐基准：固定跑 q3/q7/q8/q13/q20/q23 六个 join 语义查询（不接受 --queries 覆写）， 口径与 flink-velox-performance-verify 逐字节同一份（… |
| [`flink-velox-nexmark-rank`](flink-nexmark/flink-velox-nexmark-rank/SKILL.md) | Flink + GlutenFlink Nexmark 吞吐基准 | `kpbot-bigdata-flink-nexmark` | 要量化 GlutenFlink 对排名 / Top-N / 去重本身的加速时使用：固定跑 nexmark 三个排名语义查询—— q9（join 之上 ROW_NUMBER rank≤1 取赢家出价）、q18（按 (bidder, aucti… |
| [`flink-velox-performance-verify`](flink-nexmark/flink-velox-performance-verify/SKILL.md) | Flink + GlutenFlink Nexmark 吞吐基准 | `kpbot-bigdata-flink-nexmark` | 在 Flink 原生侧（lib 里没有 gluten/velox jar 的纯 Apache Flink）跑 nexmark 吞吐基准——固定口径 1 亿 events / 5000 万 tps / blackhole sink / war… |
| [`flink-velox-quick-verify`](flink-native/flink-velox-quick-verify/SKILL.md) | Flink Native 向量化算子优化与语义校验 | `kpbot-bigdata-flink-native` | Flink SQL 单侧快速语义校验：内置场景库（v1：datetime-expr 十个时间提取函数、 agg-changelog GROUP BY 聚合折叠、filter-project 谓词投影、two-way-join 双流 join… |
| [`flink-velox-runtime-install`](flink-velox-install/flink-velox-runtime-install/SKILL.md) | Flink + GlutenFlink 安装构建与集群切栈 | `kpbot-bigdata-flink-velox-install` | 安装 Flink + GlutenFlink（velox 向量化栈）所依赖的 Flink 运行时与 nexmark 基准件——官方 Flink 1.19.x 二进制包 （镜像下载，sha512 恒取 archive.apache.org 校… |
| [`flink-velox-setup`](flink-velox-install/flink-velox-setup/SKILL.md) | Flink + GlutenFlink 安装构建与集群切栈 | `kpbot-bigdata-flink-velox-install` | Flink + GlutenFlink（velox 向量化栈）第二层全链薄调度：按目标（--for performance-verify 原生侧基准 / --for e2e-verify 双跑验证）先委派第一层 flink-velox-en… |
| [`flink-velox-source-repos-check`](flink-velox-env/flink-velox-source-repos-check/SKILL.md) | Flink + GlutenFlink 环境只读检查 | `kpbot-bigdata-flink-velox-env` | Flink + GlutenFlink（velox 向量化栈）三个源码仓的只读检查：velox、velox4j、gluten 各自存在、标志文件齐全（可用的 checkout）、经 git 读出分支与 HEAD，与构建基线分支（velox… |
| [`flink-velox-stack-build`](flink-velox-install/flink-velox-stack-build/SKILL.md) | Flink + GlutenFlink 安装构建与集群切栈 | `kpbot-bigdata-flink-velox-install` | 编译并部署 GlutenFlink 构建（Flink + GlutenFlink，velox 向量化栈）：在 velox4j 源码仓 mvn 构建（对着工作区 velox 源码编原生 .so）， 在 gluten-flink 源码仓构建 p… |
| [`flink-velox-toolchain-check`](flink-velox-env/flink-velox-toolchain-check/SKILL.md) | Flink + GlutenFlink 环境只读检查 | `kpbot-bigdata-flink-velox-env` | Flink + GlutenFlink（velox 向量化栈）编译工具链只读检查：在 PATH 上找 git、cmake、gcc、g++、mvn 五件并取各自版本，逐项 ok/fail，缺的给 openEuler 包名（g++ → gcc-… |
| [`kafka-deployment-benchmark`](kafka/kafka-deployment-benchmark/SKILL.md) | Apache Kafka 部署检查与性能基准 | `kpbot-bigdata-kafka` | 部署或验证 Apache Kafka，运行健康检查、正确性验证与可复现的性能基准 |
| [`kptools-kafka-benchmark`](kafka/kptools-kafka-benchmark/SKILL.md) | Apache Kafka 部署检查与性能基准 | `kpbot-bigdata-kafka` | Kafka 压测、Kafka 性能基准、producer 吞吐与延迟测量、消息正确性核对、 配置变更前后可复现多轮对比、已有 Kafka 服务合成负载测试时使用 |
| [`kptools-kafka-environment-check`](kafka/kptools-kafka-environment-check/SKILL.md) | Apache Kafka 部署检查与性能基准 | `kpbot-bigdata-kafka` | Kafka 环境检查、压测前置检查、已有 Kafka 服务只读探针、客户端版本/JDK 兼容性核查、SASL/SSL 连接与认证排查、非默认 bootstrap 端点核查时使用 |
| [`sql-hash-join-fast-path`](columnar-sql/sql-hash-join-fast-path/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 优化列式 SQL 引擎中重复的哈希连接探测和键判等 |
| [`sql-join-string-materialization`](columnar-sql/sql-join-string-materialization/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 优化 Velox 等列式引擎连接输出中的字符串物化 |
| [`sql-q51-cumulative-window`](columnar-sql/sql-q51-cumulative-window/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 诊断和优化 TPC-DS SQL51 的累计 SUM、累计 MAX 和窗口前排序 |
| [`sql-q51-daily-preaggregation`](columnar-sql/sql-q51-daily-preaggregation/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 诊断和优化 TPC-DS SQL51 两条销售分支的日聚合与 Shuffle |
| [`sql-q51-final-topn`](columnar-sql/sql-q51-final-topn/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 诊断和优化 TPC-DS SQL51 在累计过滤之后的 ORDER BY 与 LIMIT 100 |
| [`sql-q51-full-outer-alignment`](columnar-sql/sql-q51-full-outer-alignment/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 诊断和验证 TPC-DS SQL51 两条渠道累计结果的全外连接与对齐 |
| [`sql-q72-bloom-partition-binding`](columnar-sql/sql-q72-bloom-partition-binding/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 从 Gluten/Velox 扫描剩余过滤提取可独立否决 split 的原生 Bloom 必要条件，并绑定整型分区列 |
| [`sql-q72-join-filter-bitmask`](columnar-sql/sql-q72-join-filter-bitmask/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 优化 Velox 内哈希连接执行剩余条件后的输出压缩 |
| [`sql-q72-join-quantity-pruning`](columnar-sql/sql-q72-join-quantity-pruning/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 为 Spark、Gluten、Velox 的内哈希连接评估整数数量上界预筛 |
| [`sql-q72-parquet-split-pruning`](columnar-sql/sql-q72-parquet-split-pruning/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 消费已验证的分区 Bloom 绑定，在 Gluten 提交普通 Hive Parquet split 前求值并剪枝 |
| [`sql-rollup-reuse`](columnar-sql/sql-rollup-reuse/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 优化列式 SQL 引擎的 ROLLUP 与按组聚合，复用同一批输入的确定性表达式、共享分组键前缀和同组定位，并验证定点 SUM 的快路径和回退 |
| [`sql-runtime-filter-pushdown`](columnar-sql/sql-runtime-filter-pushdown/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 排查并优化列式 SQL 引擎中从哈希连接到扫描端的运行时过滤 |
| [`sql-shuffle-fixed-width-copy`](columnar-sql/sql-shuffle-fixed-width-copy/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 优化原生 Shuffle 序列化热路径中的短字符串拷贝 |
| [`sql-shuffle-string-codec`](columnar-sql/sql-shuffle-string-codec/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 定位列式 SQL 连接输出与原生 Shuffle 跨阶段的字符串和压缩瓶颈，并选择专用技能组织组合验收 |
| [`sql-shuffle-string-reconstruction`](columnar-sql/sql-shuffle-string-reconstruction/SKILL.md) | 列式 SQL 引擎算子与 Shuffle 优化 | `kpbot-bigdata-columnar-sql` | 优化原生 Shuffle 解压后逐条字符串视图重建 |
| [`sra-dag-tuning`](sra-dag/sra-dag-tuning/SKILL.md) | 搜推业务链路与 DAG 全栈优化 | `kpbot-bigdata-sra` | 鲲鹏搜推DAG场景全栈优化方法总表与分类使能指南 |
| [`sra-scenario-analysis`](sra-dag/sra-scenario-analysis/SKILL.md) | 搜推业务链路与 DAG 全栈优化 | `kpbot-bigdata-sra` | 从已有文档、源码、配置、测试与运行记录编写中文搜推场景报告，说明业务用例、架构、部署、时序、上下游关系，以及测试方法、业务指标和系统性能 |
<!-- END GENERATED:members -->
