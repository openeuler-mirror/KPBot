# 大数据与流处理域

Spark / Flink、SQL 执行算子、搜推 DAG（领域范围见 [仓库结构与技能规范 §4](../../../docs/repo-structure.md)）。本域目录由 `app-tuner` 与 `code-optimizer` 两个包中 `domain: bigdata-stream` 的技能迁入而成；原先的 `bigdata/`、`flink-velox-env/`、`flink-velox-install/`、`flink-native/`、`sra/` 分组各有领域文档，其正文作为子域说明保留在文末。技能一律按名引用，安装后与其他技能平铺同级。

## 成员

| Skill | 所属包 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|---|
| [`codegen-interface-threading`](codegen-interface-threading/SKILL.md) | code-optimizer | 工作场景：为配置驱动的代码生成器新增一个算子语义参数，或把已有语义从编译期 固定改为运行期可传入 |
| [`codegen-openmp-integration`](codegen-openmp-integration/SKILL.md) | code-optimizer | 工作场景：为已调优的单线程内核接入多线程运行时，或排查多线程版本的性能与 正确性异常 |
| [`codegen-semantic-path-split`](codegen-semantic-path-split/SKILL.md) | code-optimizer | 工作场景：配置驱动的代码生成器需要决定某个语义分支落在生成期还是运行期， 典型情形是纯 GEMM 与累加 GEMM 的区分 |
| [`flink-native-bench-protocol`](flink-native-bench-protocol/SKILL.md) | app-tuner | 工作场景：Flink SQL 流作业在 native 向量化栈与原生 Flink 之间做性能对比、或 为向量化栈优化工作建立可信基线时使用 |
| [`flink-native-jni-transport-tax`](flink-native-jni-transport-tax/SKILL.md) | code-optimizer | 工作场景：JVM 与 native（C/C++）混合引擎中，跨语言数据桥成为性能瓶颈——算子或 内核已优化、端到端仍差数倍，或每行/每批的固定开销占比异常时使用 |
| [`flink-native-stateful-operator-tuning`](flink-native-stateful-operator-tuning/SKILL.md) | code-optimizer | 工作场景：Flink SQL 有状态流算子（Top-N、ROW_NUMBER 去重、分组聚合、Join 等 keyed 算子）运行在向量化执行栈（Flink planner 影子翻译 + velox C++ 引擎）上，出现内存占用 数倍于原生实现、或算子逻辑已对齐原生仍残余数倍性能差距时使用 |
| [`flink-nexmark-bench`](flink-nexmark-bench/SKILL.md) | app-tuner | Flink + GlutenFlink（velox 向量化栈）nexmark 基准的**引擎**：一份 runner 跑固定口径 （1 亿 events / 5e7 tps / blackhole / warmup，口径文件 conf/nexmark-bench.yaml 与家族五成员逐字节相同）， 按查询集 × 并行度逐格提交 nexmark 作业、REST 跟到结束、捕获 "Nexmark Results" 指标表， 每格记录**回执 jid**（runner 自己打印的 JobID——共享集群上唯一的归属凭据，消费方据此去取 plan） |
| [`flink-velox-build-env-prepare`](flink-velox-build-env-prepare/SKILL.md) | app-tuner | Flink + GlutenFlink（velox 向量化栈）构建环境准备——克隆 velox / velox4j / gluten 三个源码仓、装 openEuler 系统包 （工具链 + 构建工具 + 13 个 C++ 库 + JDK 17）、按 velox 自带 setup 脚本装源码级 C++ 库进 /usr/local |
| [`flink-velox-build-tools-check`](flink-velox-build-tools-check/SKILL.md) | app-tuner | Flink + GlutenFlink（velox 向量化栈）构建辅助工具只读检查：在 PATH 上找 ninja、ccache、autoconf、 automake、libtool、flex、bison、python3、patchelf 九件并取各自版本，逐项 ok/fail，缺的给 openEuler 包名（ninja → ninja-build），末尾唯一 next_step |
| [`flink-velox-cluster-check`](flink-velox-cluster-check/SKILL.md) | app-tuner | Flink + GlutenFlink（velox 向量化栈）本安装的 Flink 集群只读检查：从 /proc 找归属本安装的守护进程（按 classpath 里 flink-dist jar 的真实路径），判它们实际加载的是 native 还是 GlutenFlink 构建（classpath 上的 gluten/velox jar）、是否一致（mixed）、 lib 是否在集群启动后改过（加载的 jar 与磁盘上的不等、或有 jar 晚于最早进程启动时间）、REST /overview 是否应答及版本 / TaskManager 数 / 在跑作业（忽略环境代理） |
| [`flink-velox-cluster-switch`](flink-velox-cluster-switch/SKILL.md) | app-tuner | 在 native 与 GlutenFlink 构建之间切换 Flink 的 lib 并重启集群：`--to native` 把 lib 里所有 gluten/velox jar 挪到 lib.gfv-backup/（不删、不覆盖）， `--to gfv` 从备份挪回（lib 已是完整 GlutenFlink 集时只重启） |
| [`flink-velox-cpp-deps-check`](flink-velox-cpp-deps-check/SKILL.md) | app-tuner | Flink + GlutenFlink（velox 向量化栈）C++ 依赖只读检查，两层：包管理器级 13 个库按头文件在 /usr/include（含 <triplet>/ 子目录）与 /usr/local/include 探测，缺的给 openEuler -devel 包名 |
| [`flink-velox-e2e-verify`](flink-velox-e2e-verify/SKILL.md) | app-tuner | Flink SQL 双栈端到端等价性验证——同一条 SQL 在原生 Flink 与 GlutenFlink （velox 向量化栈）上以完全相同的固定输入双跑，把 print sink 的 changelog 输出（+I/-U/+U/-D）按多重集折叠还原为最终结果集，两侧零容差精确对比， 产出 MATCH/MISMATCH 等价性裁决 |
| [`flink-velox-env-check`](flink-velox-env-check/SKILL.md) | app-tuner | Flink + GlutenFlink（velox 向量化栈）环境统筹检查：一条命令按 --goal build\|native 依次调 flink-velox-env 检查家族的 9 个子 skill（只读子进程、各自超时），把各项 ok/warn/fail 聚合进六个组（build_env / repos / java / flink / lib / cluster），按组优先级给唯一 next_step（工单指向安装家族对应的修复 skill） |
| [`flink-velox-flink-dist-check`](flink-velox-flink-dist-check/SKILL.md) | app-tuner | Flink + GlutenFlink（velox 向量化栈）所依赖的 Flink 发行版只读检查：定位安装目录（FLINK_HOME 设了即唯一目标、按原样判 |
| [`flink-velox-jdk-check`](flink-velox-jdk-check/SKILL.md) | app-tuner | Flink + GlutenFlink（velox 向量化栈）Java 环境只读检查，一遍回答三件事：机器上有没有 JDK 17（构建要用）、 JAVA_HOME 是不是构建脚本该取的那个（它们优先读 JAVA_HOME）、Flink 守护进程跑的是哪个 Java 以及重启会选到哪个 （conf env.java.home → JAVA_HOME → PATH，/proc 读运行中进程） |
| [`flink-velox-lib-state-check`](flink-velox-lib-state-check/SKILL.md) | app-tuner | Flink + GlutenFlink（velox 向量化栈）在 `$FLINK_HOME/lib` 里部署状态的只读检查：按 jar 把 lib 判成三种构建之一—— native（没有任何 gluten/velox jar）、gfv（planner + runtime + loader + velox4j + 14 个运行依赖齐全）、partial（只有一部分， 类加载会在半途炸） |
| [`flink-velox-nexmark-agg`](flink-velox-nexmark-agg/SKILL.md) | app-tuner | 测 GlutenFlink 对窗口聚合本身的加速：nexmark 七个聚合语义查询 q4（MAX(price) 嵌套 AVG(final) 两层聚合）/ q5（hopping 2s/10s）/ q11（session gap 10s）/ q12（processing-time tumble 10s）/ q15（15 个 count/filter 含 distinct）/ q16（channel 高基数分组）/ q17（按天基础聚合）硬编码成集 ——无 --queries，覆写即 unrecognized |
| [`flink-velox-nexmark-check`](flink-velox-nexmark-check/SKILL.md) | app-tuner | Flink + GlutenFlink（velox 向量化栈）跑 nexmark 基准所需两件东西的只读检查：Flink `lib/` 里的 nexmark-flink jar （nexmark 没有发布件，要从 github.com/nexmark/nexmark 源码构建）和可运行树（`bin/run_query.sh` + 查询/资源文件， 按 NEXMARK_HOME → /usr/local/nexmark → /opt/nexmark 找） |
| [`flink-velox-nexmark-expr`](flink-velox-nexmark-expr/SKILL.md) | app-tuner | nexmark 表达式 / 函数 / UDF 类查询吞吐基准：固定跑 q1/q2/q10/q14/q21/q22——六个逐行表达式语义查询 （标量算术 / 谓词+内建函数 / datetime / 正则与字符串拆分 / 标量 UDF 各有形态），查询集钉死不接受 --queries 覆写 |
| [`flink-velox-nexmark-join`](flink-velox-nexmark-join/SKILL.md) | app-tuner | nexmark Join 类查询吞吐基准：固定跑 q3/q7/q8/q13/q20/q23 六个 join 语义查询（不接受 --queries 覆写）， 口径与 flink-velox-performance-verify 逐字节同一份（1 亿 events / 5000 万 tps / blackhole / warmup， conf 文件直接复制，跨 skill 数字可比），p=1/4/8/16 逐档（可裁剪），跑在当前侧（lib 有无 gluten/velox jar 只决定 side，不设门） |
| [`flink-velox-nexmark-rank`](flink-velox-nexmark-rank/SKILL.md) | app-tuner | 要量化 GlutenFlink 对排名 / Top-N / 去重本身的加速时使用：固定跑 nexmark 三个排名语义查询—— q9（join 之上 ROW_NUMBER rank≤1 取赢家出价）、q18（按 (bidder, auction) 留最新一条的最新值去重）、 q19（价格降序 Top-10）——查询集钉死、无 --queries 覆写 |
| [`flink-velox-performance-verify`](flink-velox-performance-verify/SKILL.md) | app-tuner | 在 Flink 原生侧（lib 里没有 gluten/velox jar 的纯 Apache Flink）跑 nexmark 吞吐基准——固定口径 1 亿 events / 5000 万 tps / blackhole sink / warmup 一轮，p=1/4/8/16 逐档（可裁剪），r0（object-reuse=false） 必跑、`--object-reuse` 可加跑 r1 第二基线 |
| [`flink-velox-quick-verify`](flink-velox-quick-verify/SKILL.md) | app-tuner | Flink SQL 单侧快速语义校验：内置场景库（v1：datetime-expr 十个时间提取函数、 agg-changelog GROUP BY 聚合折叠、filter-project 谓词投影、two-way-join 双流 join）固定 CSV 输入经 sql-client 提交到当前在跑的那一侧（原生 Flink 或 GlutenFlink，从 lib 判定并记录），从 TM .out 快照差集捕获 print changelog， 折叠为终态结果集后与场景自带 Python 参考模型（ground-truth 子进程运行）做 行级多重集比对 |
| [`flink-velox-runtime-install`](flink-velox-runtime-install/SKILL.md) | app-tuner | 安装 Flink + GlutenFlink（velox 向量化栈）所依赖的 Flink 运行时与 nexmark 基准件——官方 Flink 1.19.x 二进制包 （镜像下载，sha512 恒取 archive.apache.org 校验）解压到 /opt/flink-<版本> + /opt/flink 软链 + Flink 实际读的那份 conf 全是注释时补最小配置 |
| [`flink-velox-setup`](flink-velox-setup/SKILL.md) | app-tuner | Flink + GlutenFlink（velox 向量化栈）第二层全链薄调度：按目标（--for performance-verify 原生侧基准 / --for e2e-verify 双跑验证）先委派第一层 flink-velox-env-check 拿诊断（perf→--goal native、 e2e→--goal build），把六组缺口翻译成安装家族的将执行命令链——build_env/repos/java 缺口→ flink-velox-build-env-prepare apply --yes、flink/nexmark 缺口→flink-velox-runtime-install apply --yes、 GlutenFlink 集未确认（仅 e2e）→flink-velox-stack-build apply --yes、lib 非 native 或 cluster 组失败→ flink-velox-cluster-switch apply --yes --to native（修复在前、切栈在后） |
| [`flink-velox-source-repos-check`](flink-velox-source-repos-check/SKILL.md) | app-tuner | Flink + GlutenFlink（velox 向量化栈）三个源码仓的只读检查：velox、velox4j、gluten 各自存在、标志文件齐全（可用的 checkout）、经 git 读出分支与 HEAD，与构建基线分支（velox / velox4j 为 bigo-sg 的 gluten-20260829，gluten 为 apache main）对比——偏离只提示不判负 |
| [`flink-velox-stack-build`](flink-velox-stack-build/SKILL.md) | app-tuner | 编译并部署 GlutenFlink 构建（Flink + GlutenFlink，velox 向量化栈）：在 velox4j 源码仓 mvn 构建（对着工作区 velox 源码编原生 .so）， 在 gluten-flink 源码仓构建 planner / loader / runtime 三模块，把 velox4j + 三个 gluten jar + 14 个运行依赖（guava / arrow / jackson / flatbuffers / commons-io，构建后从 ~/.m2 取）部署进 `$FLINK_HOME/lib` |
| [`flink-velox-toolchain-check`](flink-velox-toolchain-check/SKILL.md) | app-tuner | Flink + GlutenFlink（velox 向量化栈）编译工具链只读检查：在 PATH 上找 git、cmake、gcc、g++、mvn 五件并取各自版本，逐项 ok/fail，缺的给 openEuler 包名（g++ → gcc-c++、mvn → maven），末尾唯一 next_step |
| [`kafka-deployment-benchmark`](kafka-deployment-benchmark/SKILL.md) | app-tuner | 部署或验证 Apache Kafka，运行健康检查、正确性验证与可复现的性能基准 |
| [`kptools-kafka-benchmark`](kptools-kafka-benchmark/SKILL.md) | app-tuner | 'Kafka 压测、Kafka 性能基准、producer 吞吐与延迟测量、消息正确性核对、 配置变更前后可复现多轮对比、已有 Kafka 服务合成负载测试时使用 |
| [`kptools-kafka-environment-check`](kptools-kafka-environment-check/SKILL.md) | app-tuner | 'Kafka 环境检查、压测前置检查、已有 Kafka 服务只读探针、客户端版本/JDK 兼容性核查、SASL/SSL 连接与认证排查、非默认 bootstrap 端点核查时使用 |
| [`sql-hash-join-fast-path`](sql-hash-join-fast-path/SKILL.md) | code-optimizer | 优化列式 SQL 引擎中重复的哈希连接探测和键判等 |
| [`sql-join-string-materialization`](sql-join-string-materialization/SKILL.md) | code-optimizer | 优化 Velox 等列式引擎连接输出中的字符串物化 |
| [`sql-q51-cumulative-window`](sql-q51-cumulative-window/SKILL.md) | code-optimizer | 诊断和优化 TPC-DS SQL51 的累计 SUM、累计 MAX 和窗口前排序 |
| [`sql-q51-daily-preaggregation`](sql-q51-daily-preaggregation/SKILL.md) | code-optimizer | 诊断和优化 TPC-DS SQL51 两条销售分支的日聚合与 Shuffle |
| [`sql-q51-final-topn`](sql-q51-final-topn/SKILL.md) | code-optimizer | 诊断和优化 TPC-DS SQL51 在累计过滤之后的 ORDER BY 与 LIMIT 100 |
| [`sql-q51-full-outer-alignment`](sql-q51-full-outer-alignment/SKILL.md) | code-optimizer | 诊断和验证 TPC-DS SQL51 两条渠道累计结果的全外连接与对齐 |
| [`sql-q72-bloom-partition-binding`](sql-q72-bloom-partition-binding/SKILL.md) | code-optimizer | 从 Gluten/Velox 扫描剩余过滤提取可独立否决 split 的原生 Bloom 必要条件，并绑定整型分区列 |
| [`sql-q72-join-filter-bitmask`](sql-q72-join-filter-bitmask/SKILL.md) | code-optimizer | 优化 Velox 内哈希连接执行剩余条件后的输出压缩 |
| [`sql-q72-join-quantity-pruning`](sql-q72-join-quantity-pruning/SKILL.md) | code-optimizer | 为 Spark、Gluten、Velox 的内哈希连接评估整数数量上界预筛 |
| [`sql-q72-parquet-split-pruning`](sql-q72-parquet-split-pruning/SKILL.md) | code-optimizer | 消费已验证的分区 Bloom 绑定，在 Gluten 提交普通 Hive Parquet split 前求值并剪枝 |
| [`sql-rollup-reuse`](sql-rollup-reuse/SKILL.md) | code-optimizer | 优化列式 SQL 引擎的 ROLLUP 与按组聚合，复用同一批输入的确定性表达式、共享分组键前缀和同组定位，并验证定点 SUM 的快路径和回退 |
| [`sql-runtime-filter-pushdown`](sql-runtime-filter-pushdown/SKILL.md) | code-optimizer | 排查并优化列式 SQL 引擎中从哈希连接到扫描端的运行时过滤 |
| [`sql-shuffle-fixed-width-copy`](sql-shuffle-fixed-width-copy/SKILL.md) | code-optimizer | 优化原生 Shuffle 序列化热路径中的短字符串拷贝 |
| [`sql-shuffle-string-codec`](sql-shuffle-string-codec/SKILL.md) | code-optimizer | 定位列式 SQL 连接输出与原生 Shuffle 跨阶段的字符串和压缩瓶颈，并选择专用技能组织组合验收 |
| [`sql-shuffle-string-reconstruction`](sql-shuffle-string-reconstruction/SKILL.md) | code-optimizer | 优化原生 Shuffle 解压后逐条字符串视图重建 |
| [`sra-dag-tuning`](sra-dag-tuning/SKILL.md) | code-optimizer | 鲲鹏搜推DAG场景全栈优化方法总表与分类使能指南 |
| [`sra-scenario-analysis`](sra-scenario-analysis/SKILL.md) | code-optimizer | 从已有文档、源码、配置、测试与运行记录编写中文搜推场景报告，说明业务用例、架构、部署、时序、上下游关系，以及测试方法、业务指标和系统性能 |

## 目录约定

- 技能直接平铺为 `Plugins/domains/bigdata-stream/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。目录内不放置共享的 `references/` 或 `scripts/`。
- 新增成员只在本文件登记；`skill.yaml` 以 `domain: bigdata-stream` 声明位置、以 `package` 声明所属发布包。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/bigdata-stream/**`

## 子域：Flink + GlutenFlink 环境检查（原 flink-velox-env/ 分组文档）


Flink + GlutenFlink（gluten-flink + velox4j + velox 向量化执行栈）开发与验证环境的**检查类** skill 家族：
若干具体项检查子 skill 各自回答一个会单独提出的问题，一个统筹 skill 按目标（build / native）调度它们、
聚合出 ok/warn/fail 与唯一 next_step。所有成员只扫不改——不装包、不克隆、不写 lib、不起停集群；
修复动作是交给安装/构建/切换类 skill 的工单。

### 为什么是一个子域

环境检查的诉求天然分两层：「这台机器能不能编译 / 跑 GlutenFlink 栈」是统筹问题；「缺不缺 cmake」「Flink 版本对不对」
「集群加载的是哪套 jar」是各自独立、会单独提出的问题。拆成统筹 + 具体项两层后，每个具体项可单独安装、
单独评审、单独触发，统筹 skill 只负责按目标聚合并给出唯一下一步；新的检查项按准入判据追加，不必改统筹。

### 准入判据

新增成员须同时满足：

1. **只读**：不改动机器（不装包、不克隆、不写 lib、不起停集群）；输出 ok/warn/fail + 逐项 fix，fix 是工单不是动作；
2. **单一诉求**：回答一个会单独提出的问题（工具链 / 构建工具 / C++ 依赖 / JDK / Flink 发行版 / 源码仓 / lib 构建 / 集群 / nexmark），
   触发词与兄弟成员不重叠，负例互相指向；
3. **自带契约**：独立脚本（仅 Python 标准库）+ tier-A 契约用例 + 触发评估集；探测路径可经根前缀（sysroot / proc）整机造假，
   用例不触真机、不访问真实集群。

### 成员

| skill | 定位 |
|---|---|
| [`flink-velox-lib-state-check`](flink-velox-lib-state-check/SKILL.md) | lib 部署状态：按 jar 把 lib 判成 native / gfv（planner + runtime + loader + velox4j + 14 运行依赖）/ partial（判 fail 并点名缺件），多版本（含 14 个运行依赖）warn；`--expect native|gfv` 声明想要的构建 |
| [`flink-velox-cluster-check`](flink-velox-cluster-check/SKILL.md) | 集群状态：/proc 找归属本安装的守护进程（按 flink-dist 真实路径），加载的构建（native / gfv / mixed）、lib 是否在启动后改过、REST /overview（忽略代理）；不在跑 / 缺 JM 或 TM（TM 注册自别处为 warn）/ mixed / lib 改过（逐进程比对）判 fail；有作业在跑时重启类建议改为先等作业 |
| [`flink-velox-nexmark-check`](flink-velox-nexmark-check/SKILL.md) | nexmark 准备：lib 里的 nexmark-flink jar 与按清单完整的可运行树（bin/run_query.sh、bin/config.sh、conf、queries；NEXMARK_HOME → /usr/local/nexmark → /opt/nexmark）都在才 READY，缺哪个、树缺什么都列出来 |
| [`flink-velox-toolchain-check`](flink-velox-toolchain-check/SKILL.md) | 编译工具链：PATH 上找 git / cmake / gcc / g++ / mvn 并取版本；缺的给 openEuler 包名（g++ → gcc-c++、mvn → maven） |
| [`flink-velox-build-tools-check`](flink-velox-build-tools-check/SKILL.md) | 构建辅助工具：ninja / ccache / autoconf / automake / libtool / flex / bison / python3 / patchelf（ninja → ninja-build） |
| [`flink-velox-cpp-deps-check`](flink-velox-cpp-deps-check/SKILL.md) | C++ 依赖两层：13 个包管理器级库按头文件探测（给 -devel 包名）；源码级库清单解析自 velox checkout 自带 setup 脚本，按 /usr/local 探测 |
| [`flink-velox-jdk-check`](flink-velox-jdk-check/SKILL.md) | Java：JDK 17 在不在、JAVA_HOME 是否指向它、Flink 守护进程实际 Java 与重启会选的 Java（conf env.java.home → JAVA_HOME → PATH，env.java.home 只读 Flink 实际读的那份配置）；本安装的每个守护进程逐个判定；goal=build 要求 17，native 只接受 8 / 11 / 17 |
| [`flink-velox-flink-dist-check`](flink-velox-flink-dist-check/SKILL.md) | Flink 发行版：安装定位（`FLINK_HOME` 设了即唯一目标、不回退，否则 PATH / 默认目录）、stock 脚本齐全、lib 下递归只有一个 flink-dist jar（点前缀子目录也进，与 find 同范围）、版本在 1.19 版本线（只比 major.minor；REST 地址只取自 Flink 实际读的那份配置，jar 名 → MANIFEST 回退）、conf 存在、REST 地址解析 |
| [`flink-velox-source-repos-check`](flink-velox-source-repos-check/SKILL.md) | 源码仓：velox / velox4j / gluten 各自存在、标志文件齐全、经 git 读分支与 HEAD（远端地址脱敏后输出）并与基线分支对比（偏离只提示）；仓库根 --repos-dir → GFV_REPOS_DIR → 向上找 repos/，单仓可用 VELOX_HOME 等指定 |

### 其它成员（分 PR 提交，合入后移入上表）

- 规划中：统筹 `flink-velox-env-check`（按 goal 调度各项检查、聚合裁决与唯一 next_step；等各具体项检查合入后提交）

### 与其它域的边界

- 修复动作（克隆源码、装依赖、装 Flink 运行时、编译部署、切栈重启）→ 同族安装 / 构建 / 切换类 skill（审中 !322–!325：`build-env-prepare`、`runtime-install`、`stack-build`、`cluster-switch`，各成家族文件夹），不在本子域；
- SQL 双跑等价性验证 → `flink-velox-e2e-verify`（规划中，后续 PR）；nexmark 吞吐基准 → 基准类 skill（规划中）；
- Flink 参数推荐与资源计算 → 上级 bigdata 域的框架层调优内容。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/bigdata-stream/**`

## 子域：Flink + GlutenFlink 安装部署（原 flink-velox-install/ 分组文档）


Flink + GlutenFlink（gluten-flink + velox4j + velox 向量化执行栈）环境的**动作类** skill 家族：
每一步都会改动机器，所以共用一个执行模型：`plan`（默认）只打印将执行的命令与变更，`apply --yes` 才执行
（幂等、失败即停、记录变更清单），`verify` 调 `flink-velox-env` 检查家族复查。它是检查家族各项 `fix` /
`next_step` 的执行者：检查只说"缺什么"，本子域负责"装上"。成员按"构建环境 → 运行时 → 编译部署 → 切栈"
的顺序互相衔接，分 PR 提交。

### 为什么是一个子域

动作类 skill 与只读检查的纪律不同（默认不动机器、显式同意、可回退），放在一个子域里统一评审与约束；
每个成员各自独立可装、可单独触发，又按上面的顺序前后衔接。

### 准入判据

新增成员须同时满足：

1. **plan 默认、apply 显式确认**：不带 `--yes` 的 apply 必须拒绝；plan 不写任何文件、不运行任何改动机器的命令；
2. **幂等与失败即停**：每步先探测、已满足则跳过；第一步失败即停并报告已做 / 未做，重跑安全；不自动删除用户已有的目录；
3. **可核对**：变更清单（装了什么、克隆了什么、写了什么、挪了什么）进 JSON；需 root 的步骤在非 root 下拒绝而非降级；回退路径文档化（备份目录、变更清单），不自动卸载。

| skill | 定位 |
|---|---|
| [`flink-velox-build-env-prepare`](flink-velox-build-env-prepare/SKILL.md) | 准备构建环境：克隆 velox / velox4j / gluten，dnf 装 28 个 openEuler 包（工具链、构建工具、C++ 库、JDK 17），按 velox setup 脚本装源码级 C++ 库进 /usr/local（脚本来源与 sha256 留档）；克隆先落独占临时目录、已有的目录一律不删，经 sudo 时克隆以原用户执行；verify 调 env 家族五个检查 |
| [`flink-velox-runtime-install`](flink-velox-runtime-install/SKILL.md) | 安装 Flink 运行时与 nexmark：官方 Flink 1.19.x tgz（镜像下载、sha512 恒取 archive.apache.org）解压到 /opt/flink-<版本> + /opt/flink 软链，Flink 实际读的那份 conf 全是注释时补最小键；nexmark 源码取到固定 commit、mvn 构建 nexmark-flink jar 进该版本的 lib（记 sha256）、按清单铺 /opt/nexmark 可运行树；verify 调 flink-dist-check 与 nexmark-check |

### 其它成员（分 PR 提交，合入后移入上表）

- `flink-velox-stack-build`：编译并部署 GlutenFlink 构建；审中 !324
- `flink-velox-cluster-switch`：在 native 与 GlutenFlink 之间切换并重启集群；审中 !325

### 与其它域的边界

- "缺什么"的诊断 → `flink-velox-env` 检查子域（只读）；本子域只执行修复
- SQL 双跑等价性验证 → `flink-velox-e2e-verify`；nexmark 正确性校验 / 吞吐基准 → 校验 / 基准类 skill
- Flink 参数推荐与资源计算 → 上级 bigdata 域的框架层调优内容

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/bigdata-stream/**`

## 子域：Flink Native 向量化执行（原 flink-native/ 分组文档）


Flink SQL 流作业在 native 向量化执行栈（Flink planner 影子翻译 + velox C++ 执行引擎 + 跨语言
数据桥）上的**算子与执行层**性能优化技能。覆盖：有状态算子（Top-N/去重/聚合/Join）的状态形态
优化、跨语言数据桥传输开销消除、原生语义对照、以及改码收益的行为冻结核验。

技术栈说明：Flink 是 Apache 开源项目；velox 与 velox4j 是开源项目；gluten（含 gluten-flink
模块）是 Apache 孵化开源项目。本域技能面向**修改这些仓库源码**的优化工作。

### 成员

| Skill | 职责 |
|---|---|
| [`flink-native-stateful-operator-tuning`](flink-native-stateful-operator-tuning/SKILL.md) | 有状态流算子（Top-N/去重等 keyed 算子）在向量化引擎上的端到端性能优化：状态值形态与驻留审计（批式向量引用结构导致内存爆炸的机制与修复）、跨语言传输开销归因、三层拆账（算子/传输/内存）、分阶段实施与 changelog 行为冻结核验；references 承载架构、计划节点契约、语义对照与网络边序列化机制 |
| [`flink-native-jni-transport-tax`](flink-native-jni-transport-tax/SKILL.md) | JVM↔native 数据桥的通用传输税诊断与消除：引用结构未实体化（gather 欠账）、编码税（Base64 类）、字符串拷贝链、小批固定开销四类反模式的账单法定位与逐税消除；适用于任何跨语言混合引擎，附 Flink×velox 案例实录 |

### 与其它域的边界

- **框架层配置**（TaskManager/JobManager 内存配比、并行度、table.exec.\* 参数、集群资源配置）→
  `app-tuner` 侧 `Plugins/domains/bigdata-stream/` 域；本域只管改源码。
- **基准口径**（nexmark 类查询集双端对比协议、同日锚定纪律）→ app-tuner 侧
  `flink-native-bench-protocol`；本域 skill 只引用该协议做改码验证。
- **JVM JIT / 纯 Java 热点**（不涉及 native 边界的 Java 代码优化）→ 域外既有 skill
  （`kptools-jvmjit` 采样 + 通用优化技能）。
- **纯 native 内核优化**（不涉及流语义与跨语言桥的 velox 批式内核）→ 域外通用优化技能
  （向量化/循环展开等）；本域只管"流式语义 + 跨语言边界"叠加的问题。

### 成员登记纪律

- 新增成员只在本文件登记，不要改 `skills/kpbot-code-optimizer/SKILL.md` 的全局路由表——
  共享行会让并行 PR 必然冲突。
- 目录约定（已随迁移变更）：技能平铺为 `Plugins/domains/bigdata-stream/<skill>/SKILL.md`；域目录必须带 `DOMAIN.md`
  （安装器据此识别为分组）。
- 引用纪律：锚点一律用**类名/方法名/机制描述**（可 grep 定位），不写行号、不写 commit
  hash——上游 rebase 与分支演进会让行号和 hash 立即失效；量化收益一律标注测量条件与
  口径（自测/厂商/独立验证）。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/bigdata-stream/**`
- 判定口径：路径即归属——改动落在本域目录内由本域 reviewer 评审；跨域改动另行指定。

## 子域：搜推 SRA（原 sra/ 分组文档）


搜索 / 推荐 / 广告链路的场景分析、架构文档与业务层性能优化技能。

本域建议把 `skills/` 顶层平铺的 skill 按领域归并、并在域目录放一份 `DOMAIN.md` 登记成员与 reviewer。
约定见 `docs/STANDARDS.md` 的「领域分组」：含 `SKILL.md` 的目录是 skill，含 `DOMAIN.md` 的目录是领域分组（可再嵌一层子域），
安装时一律展开为 `<tool>/skills/<skill>/`，Claude Code 与 OpenCode 侧的可见性与平铺时完全一致。

### 成员

| Skill | 职责 |
|---|---|
| [`sra-scenario-analysis`](sra-scenario-analysis/SKILL.md) | 根据已有材料梳理客户搜推业务用例、架构、部署、时序与上下游关系，说明测试方法、业务指标和系统性能 |
| [`sra-dag-tuning`](sra-dag-tuning/SKILL.md) | 搜推 DAG 全栈优化方法总表：业务/DAG（1.1–1.24）→ 基础库 → 编译器 → OS → 芯片/BIOS → 通用，共 6 层 60 条方法，每条按 使用场景 / 使能方法 / 预期收益 组织；自带 `cases/recall-topk` 评测容器 |

**场景收益**（原仓库首页场景表条目）：优化召回、粗排、精排和重排中的关键路径并行、批量打分、Top-K、特征缓存与锁竞争；可结合 **app-tuner** 完成绑核、系统配置和性能库调优。

向量检索层已独立成 `skills/vectordb/`（见 vectordb-ann 领域文档）（Faiss / DiskANN / VSAG / 通用 CP0–CP7 归该域），
本域只保留业务链路层；embedding 侧 skill（`parallel-unique-pytorch`、`kunpeng-llama-cpp-tuning`）待迁入。

### 成员登记纪律

- **新增成员只在本文件登记，不要改 `skills/kpbot-code-optimizer/SKILL.md` 的全局路由表。**
  全局路由表是跨域共享行，每个新 skill 都往里加一行会让并行 PR 必然冲突；域内登记后，冲突范围收敛到本域。
- 目录约定：`skills/<域>/<skill>/SKILL.md`，子域再深一层 `skills/<域>/<子域>/<skill>/SKILL.md`。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/bigdata-stream/**`
- 判定口径：路径即归属——改动落在本域目录内由本域 reviewer 评审；跨域改动（`install.sh`、`docs/STANDARDS.md`、`kpbot-code-optimizer` 路由入口）另行指定。

## 子域：大数据框架调优（原 app-tuner 侧 bigdata/ 分组文档）

大数据**框架层**的性能调优：Spark / Flink 在 ARM（鲲鹏）上的参数推荐、资源计算与基准执行协议；后续可扩展到 Hive / ClickHouse / Doris / Kafka 等组件。

### 现状：框架调优知识与脚本位置

除本域已独立的 `flink-velox-*` 与 `kafka-*` 技能外，Spark / Flink 通用框架调优方法与脚本位于同级技能 `application-config-optimization`（已迁入 `Plugins/domains/os-system-tuning/`）：

| 位置 | 内容 |
|---|---|
| [`application-config-optimization/references/bigdata-playbook.md`](../os-system-tuning/application-config-optimization/references/bigdata-playbook.md) | Spark / Flink 参数推荐（ARM）、容器内存计算公式、Benchmark 执行流程与 Spark on YARN 资源自动计算 |
| `../os-system-tuning/application-config-optimization/scripts/` | `apply_spark_config.sh`、`apply_flink_config.sh`、`run_tpcds_benchmark.sh`、`start_tm.sh`、`cleanup_benchmark_env.sh` |
| [`application-config-optimization/SKILL.md`](../os-system-tuning/application-config-optimization/SKILL.md)「大数据框架专项承接」 | 承接路由：`workload_type` 命中 spark/flink 或检测到 `spark-defaults.conf` / `flink-conf.yaml` 时引用上述 playbook |

### 准入判据与边界

1. 结论落在**框架层**（Spark/Flink/计算引擎的配置、资源模型、shuffle/状态后端、并行度与内存配比），不是单机 OS 层也不是业务 SQL 改写；
2. 带**可复现的 benchmark 口径**（数据集、查询集如 TPC-DS 的规模因子、并发、SLA 指标）；
3. 有环境检测与候选命令输出的分离（推荐器模式：先出 JSON 候选动作，再由主框架安全门控执行）。
4. 边界：算子/编译器层归对应 `code-optimizer` 技能；单机系统层与分布式存储客户端归 `os-system-tuning` / `database-storage`；容器与沙箱归 `agentic-infra`。

### 规划中的候选成员

- `bigdata-framework-tuning`（规划中，尚未提交）：待原作者确认后将 `bigdata-playbook.md` 与 5 个脚本抽成独立技能。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/bigdata-stream/**`
