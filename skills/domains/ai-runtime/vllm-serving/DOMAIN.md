# vLLM 推理与服务（ai-runtime 子领域）

vLLM 与 vLLM-Ascend 首 token 延迟（TTFT）打点与诊断、源码版本锚点、CANN/Python 离线包裁剪、libkperf TopDown 采集、MoE 专家负载均衡（EPLB）、fastokens 段缓存迁移、Proxy Prompt 采集分析与 P/D 容器环境对比。

- 发布插件：`kpbot-ai-vllm-serving`（Claude Code：`/plugin install kpbot-ai-vllm-serving@kpbot-marketplace`；install.sh：`--plugins kpbot-ai-vllm-serving`）
- 所属领域：[AI 运行时域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`adapt-proxy-capture`](adapt-proxy-capture/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-prompt-capture` 所在的 `kpbot-ai-vllm-serving` 发布） | 为未接入采集的 Python proxy 准备并验证 prompt 采集改造 |
| [`analyze-environment`](analyze-environment/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-ascend-pd-env` 所在的 `kpbot-ai-vllm-serving` 发布） | 离线分析一份 vLLM-Ascend P 或 D 容器快照，检查采集完整性并按角色解读 资源、软件栈和启动配置 |
| [`analyze-request-distribution`](analyze-request-distribution/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-prompt-capture` 所在的 `kpbot-ai-vllm-serving` 发布） | 对已有 prompt 采集分段做宏观分析，交付请求结构、会话规模、缓存与可用时延指标的分布 |
| [`analyze-session-prompts`](analyze-session-prompts/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-prompt-capture` 所在的 `kpbot-ai-vllm-serving` 发布） | 从已有 prompt 采集分段分析指定或抽样会话的轮次、内容结构和前缀复用，交付逐轮报告 |
| [`ascend-vllm-src`](ascend-vllm-src/SKILL.md) | `kpbot-prof-ascend-core` | internal（随父技能 `kptools-ascend-profiling-analysis` 所在的 `kpbot-prof-ascend-core` 发布） | vllm / vllm-ascend 源码解读子 skill（kptools-ascend-profiling-analysis 的配套） |
| [`capture-prompts`](capture-prompts/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-prompt-capture` 所在的 `kpbot-ai-vllm-serving` 发布） | 在已接入采集的 proxy 上按授权和时限采集 prompt，确认 worker 开关及写盘状态，交付采集分段 |
| [`collect-environment`](collect-environment/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-ascend-pd-env` 所在的 `kpbot-ai-vllm-serving` 发布） | 只读采集用户指定的 vLLM-Ascend 容器，按 P、D 分别保存环境快照 |
| [`compare-d-over-time`](compare-d-over-time/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-ascend-pd-env` 所在的 `kpbot-ai-vllm-serving` 发布） | 离线对比旧 D 与新 D 的 vLLM-Ascend 容器快照，以旧 D 为基线定位环境漂移 |
| [`compare-p-and-d`](compare-p-and-d/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-ascend-pd-env` 所在的 `kpbot-ai-vllm-serving` 发布） | 离线比较指定的 vLLM-Ascend P 与 D 容器快照，区分角色差异和待核实的环境差异 |
| [`compare-p-over-time`](compare-p-over-time/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-ascend-pd-env` 所在的 `kpbot-ai-vllm-serving` 发布） | 离线对比旧 P 与新 P 的 vLLM-Ascend 容器快照，以旧 P 为基线定位环境漂移 |
| [`correlate-vllm-logs`](correlate-vllm-logs/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-prompt-capture` 所在的 `kpbot-ai-vllm-serving` 发布） | 将已有 prompt 分析请求表与 vLLM 日志按请求 ID 对齐，交付匹配覆盖率和可用耗时分布 |
| [`generate-replay-sessions`](generate-replay-sessions/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `vllm-fastokens-segment-cache-migration` 所在的 `kpbot-ai-vllm-serving` 发布） | 生成参数可复现的合成多轮会话 JSONL，作为 fastokens 分词回放的输入 |
| [`inspect-proxy-capture`](inspect-proxy-capture/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-prompt-capture` 所在的 `kpbot-ai-vllm-serving` 发布） | 检查指定 proxy 的运行入口和采集接入情况，判断当前实例是否已支持 prompt 采集，并列出判断依据和待确认项 |
| [`inspect-tokenizer-backend`](inspect-tokenizer-backend/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `vllm-fastokens-segment-cache-migration` 所在的 `kpbot-ai-vllm-serving` 发布） | 检查 vLLM 当前生效的分词后端、段缓存配置和迁移条件 |
| [`kptools-ascend-pd-env`](kptools-ascend-pd-env/SKILL.md) | `kpbot-ai-vllm-serving` | public | 采集并对比 vLLM-Ascend P/D 容器环境：系统内核、cgroup 配额、CPU/NUMA 拓扑、 CANN 与驱动版本、npu-smi 快照、进程命令行与环境变量、Python 包清单 |
| [`kptools-kperf-topdown-capture`](kptools-kperf-topdown-capture/SKILL.md) | `kpbot-ai-vllm-serving` | public | 用 libkperf COUNTING 模式在 vLLM-Ascend 的 model_runner 里埋探针，以 "两次 read 夹区间"采集每个 engine step 的 Kunpeng 920G TopDown L1 原始 PMU… |
| [`kptools-prompt-capture`](kptools-prompt-capture/SKILL.md) | `kpbot-ai-vllm-serving` | public | 采集并分析 Python proxy 转发给 vLLM 的 prompt：根据用户提供的节点、容器、源码与启动方式接入采集模块，经授权替换并重启 proxy，按指定时间采集请求，分析宏观分布与多轮会话，生成报告，并在用户授权后恢复原版 |
| [`kptools-vllm-ascend-ttft-instrumentation`](kptools-vllm-ascend-ttft-instrumentation/SKILL.md) | `kpbot-ai-vllm-serving` | public | 只为 vLLM-Ascend 源码预检、应用或回滚 v0.27.1rc TTFT Python 打点 |
| [`kptools-vllm-offline-cann`](kptools-vllm-offline-cann/SKILL.md) | `kpbot-ai-vllm-serving` | public | 用动态证据（/proc/PID/maps 加载清单）收敛精简 CANN 离线包：按 soname 搜索的库扁平进 libflat，按路径 dlopen 的 opp 算子保结构，配套工具链与空壳骨架补齐 |
| [`kptools-vllm-offline-env-src`](kptools-vllm-offline-env-src/SKILL.md) | `kpbot-ai-vllm-serving` | public | 精简 baseline 离线包中的 env_src 与配套小件：拷 editable 源码（去 .git/tests）、只留 pyACL 的 acl.so、model 只留元数据、root_cache 只留命中 key |
| [`kptools-vllm-offline-pyvenv`](kptools-vllm-offline-pyvenv/SKILL.md) | `kpbot-ai-vllm-serving` | public | 离线精简 Python 运行环境（conda env → 免 conda 的 conda-pack venv），按真实运行证据删整包、裁剪包内文件、重定向 editable finder，保留 TPOT 不变 |
| [`kptools-vllm-src-analysis`](kptools-vllm-src-analysis/SKILL.md) | `kpbot-ai-vllm-serving` | public | vLLM / vLLM-Ascend 源码侧版本知识：回答“某个特性/架构（如 ModelRunner V1、ModelRunner V2） 是哪版引入、哪版默认开启、哪版移除”，提取每个成熟版本（vllm-ascend 有 tag 的版本… |
| [`kptools-vllm-ttft`](kptools-vllm-ttft/SKILL.md) | `kpbot-ai-vllm-serving` | public | 诊断 vLLM / vLLM-Ascend v0.27.1rc 的首 token 延迟（TTFT），预检已有 Prefill 日志并生成按请求、执行步和 TP 展示的 HTML 报告 |
| [`kptools-vllm-ttft-collect`](kptools-vllm-ttft-collect/SKILL.md) | `kpbot-ai-vllm-serving` | public | 为已经运行的 vLLM P/D 服务采集一次可关联的 TTFT 请求证据并生成 JSON 交接 |
| [`kptools-vllm-ttft-instrumentation`](kptools-vllm-ttft-instrumentation/SKILL.md) | `kpbot-ai-vllm-serving` | public | 只为 vLLM v0.27.1 源码预检、应用或回滚 TTFT Python 打点 |
| [`kptools-vllm-ttft-report`](kptools-vllm-ttft-report/SKILL.md) | `kpbot-ai-vllm-serving` | public | 仅为使用已有 TTFT 采集交接 JSON 生成离线 HTML 报告的任务自动触发 |
| [`kptools-vllm-ttft-workflow`](kptools-vllm-ttft-workflow/SKILL.md) | `kpbot-ai-vllm-serving` | public | 编排跨两个或更多阶段的 vLLM TTFT 任务，检查打点、采集和报告之间的证据与授权 |
| [`prepare-fastokens-candidate`](prepare-fastokens-candidate/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `vllm-fastokens-segment-cache-migration` 所在的 `kpbot-ai-vllm-serving` 发布） | 在独立目录准备指定 fastokens 官方版本，并用 vLLM 的分词器入口验证版本和后端是否生效 |
| [`snapshot-tokenizer-environment`](snapshot-tokenizer-environment/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `vllm-fastokens-segment-cache-migration` 所在的 `kpbot-ai-vllm-serving` 发布） | 记录 vLLM 迁移前的依赖、相关环境变量和 fastokens 原构建，生成回退说明 |
| [`summarize-capture-findings`](summarize-capture-findings/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-prompt-capture` 所在的 `kpbot-ai-vllm-serving` 发布） | 根据已有采集状态和分析产物汇总中文报告，说明结果、指标来源、数据限制和运行状态 |
| [`summarize-environment-findings`](summarize-environment-findings/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-ascend-pd-env` 所在的 `kpbot-ai-vllm-serving` 发布） | 根据已有的 vLLM-Ascend P/D 单环境分析和环境对比结果生成汇总报告，列出证据、 缺口和待核实项 |
| [`summarize-fastokens-migration`](summarize-fastokens-migration/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `vllm-fastokens-segment-cache-migration` 所在的 `kpbot-ai-vllm-serving` 发布） | 根据已有探测、候选验证、回放和快照生成中文迁移报告，说明是否具备切换条件 |
| [`validate-prompt-tokenization`](validate-prompt-tokenization/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `kptools-prompt-capture` 所在的 `kpbot-ai-vllm-serving` 发布） | 使用已有后端 golden 与本地 tokenizer 核对 prompt 分词一致性，报告比对范围和不一致项 |
| [`verify-tokenizer-replay`](verify-tokenizer-replay/SKILL.md) | `kpbot-ai-vllm-serving` | internal（随父技能 `vllm-fastokens-segment-cache-migration` 所在的 `kpbot-ai-vllm-serving` 发布） | 对比 vLLM 当前分词配置与候选 fastokens 段缓存开启组，检查 token ID、并发、缓存命中、耗时和 RSS |
| [`vllm-eplb-analysis`](vllm-eplb-analysis/SKILL.md) | `kpbot-ai-vllm-serving` | public | 用多个独立指标判断 vLLM MoE 推理服务到底有没有专家负载不均衡，再决定要不要上 EPLB |
| [`vllm-eplb-benefit-analysis`](vllm-eplb-benefit-analysis/SKILL.md) | `kpbot-ai-vllm-serving` | public | 基于 EPLB 三组对照压测的原始测量，计算 dynamic 相对 off 的收益、距 force 上限的剩余空间，并判定保留 dynamic、回退 off、重调参数还是结论不足 |
| [`vllm-eplb-deploy-validate`](vllm-eplb-deploy-validate/SKILL.md) | `kpbot-ai-vllm-serving` | public | 把 EPLB 参数方案确定性落到 vLLM P 节点启动模板，并组织 off/dynamic/force 三态对照压测、采集原始数据 |
| [`vllm-eplb-optimization`](vllm-eplb-optimization/SKILL.md) | `kpbot-ai-vllm-serving` | public | 在 vLLM 的 P/D 分离部署里启用、切换或还原 MoE 专家负载均衡（EPLB），并验证它到底有没有收益 |
| [`vllm-eplb-parameter-analysis`](vllm-eplb-parameter-analysis/SKILL.md) | `kpbot-ai-vllm-serving` | public | 把 vLLM MoE 的 EPLB 诊断结论收敛成一套确定、可解释的参数方案（模式、ep_size、num_redundant_experts、window_size、step_interval、显存预算） |
| [`vllm-fastokens-segment-cache-migration`](vllm-fastokens-segment-cache-migration/SKILL.md) | `kpbot-ai-vllm-serving` | public | 评估 vLLM 部署将分词后端切换为 fastokens 官方最新发行版并启用段缓存（segment cache）的可行性：以合成多轮会话对比基线组与段缓存开启组，验证 token ID 一致性与并发稳定性，测量分词耗时与内存占用，并生成迁… |
<!-- END GENERATED:members -->

## 子域说明：Ascend + Kunpeng 异构协同（原 `ascend_kunpeng/` 分组文档）

> 以下为迁入前分组文档正文，跨目录链接与评审范围按子领域目录同步更新；成员与发布插件以上方生成的成员表为准。

同一套部署里**同时**涉及昇腾 NPU 与鲲鹏 CPU 的问题：P/D 两侧环境一致性、Host 侧 KV/内存分层与 offload、NUMA 绑核与 NPU/HCCS 亲和、Host 侧预处理与 tokenizer 并行、RoCE 网卡亲和与 HCCL 联动。

### 边界判据

- **属于本子域**：结论只有把 NPU 与 CPU 两侧放在一起看才成立（例：P/D 两侧 cpuset 配额不一致导致 decode 抖动；Host 侧 NUMA 跨 node 取 KV 拖慢 TTFT；RoCE 网卡与 NPU device 不在同一 NUMA node）。
- **不属于本子域**：只在 NPU 侧成立（单卡/集群状态采集、CANN/算子、HCCL 通信自身）→ 归昇腾采集/算子侧；只在 CPU 侧成立（Kunpeng 上的算子与系统调优）→ 归 `code-optimizer` 的鲲鹏侧或 [microservice 域](../../microservice/DOMAIN.md)。

### 成员（按领域分置）

| Skill | 职责 |
|---|---|
| [`kptools-ascend-pd-env`](kptools-ascend-pd-env/SKILL.md) | 采集并对比 vLLM-Ascend P/D 容器环境：内核、cgroup 配额、CPU/NUMA 拓扑、CANN 与驱动版本、npu-smi 快照、进程命令行与环境变量、Python 包清单。单容器出单环境报告，多容器或搭配已有采集包则自动对比并标差异 |
| [`kptools-shell-format-quality-checker`](../../../tools/kptools-shell-format-quality-checker/SKILL.md)（已迁入 `skills/tools/`） | 只读检查 Linux 部署 Shell 脚本的 CRLF/BOM、续行、解释器语法和 ShellCheck 告警；不执行脚本或验证 P/D 拓扑 |
| [`kptools-ascend-profiling-analysis`](../../profiling-observability/ascend-trace-core/kptools-ascend-profiling-analysis/SKILL.md)（已迁入 [profiling-observability 域](../../profiling-observability/DOMAIN.md)） | 昇腾 NPU profiling trace 的深度分析：`build_index` / `query` 工作流解析 chrome trace，拆 step、算子级耗时、AI Core / AICPU / HCCL 占比与空泡，配合 `calltree` 与 HTML 报告定位 P/D 两侧的算子与通信瓶颈 |

### 域内路由

- 怀疑 **P/D 两侧环境不一致**（版本漂移、cpuset/cgroup 配额、HCCL 变量、跨机跨时间快照对比）→ `kptools-ascend-pd-env`。
- 已有 NPU **profiling trace，要拆 step / 算占比 / 找空泡与通信瓶颈** → `kptools-ascend-profiling-analysis`。
- 要在 A+K 上做**端到端调优**（PD 分离部署参数、Host 侧瓶颈归因、NUMA/亲和、HCCL 与 RoCE 联动）→ 规划中的主线技能（尚未入仓）。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/ai-runtime/vllm-serving/**`（跨领域成员随所在领域评审）
