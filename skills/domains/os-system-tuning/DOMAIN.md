# 操作系统与系统调优域

BIOS / OS / 网络 / CPU 亲和性 / 编译参数 / 加速器配置等不改动业务源码的调优（领域范围见 [仓库结构与技能规范 §4](../../../docs/repo-structure.md)）。本域目录由各包目录中 `domain: os-system-tuning` 的技能迁入而成（原在本域的 `kptools-dpdk-tuning` 已归位至 [microservice 域 dpdk 子领域](../microservice/dpdk/DOMAIN.md)）；其中 6 个是 `kpbot-app-tuner` 的内部子技能，安装后与其他技能平铺同级，主流程按 ID 路由。技能一律按名引用。

## 成员

| Skill | 职责 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|
| [`agent-memory-runtime-config`](agent-memory-runtime-config/SKILL.md) | L6 运行配置：绑核、连接池、JDK/运行时版本、预热轮数——不改代码但常被误报为"优化收益" |
| [`application-config-optimization`](application-config-optimization/SKILL.md) | 综合瓶颈分析结果输出线程数、队列、批量、缓存、连接等应用层最佳性能配置建议，作为 kpbot-app-tuner 的子 skill 使用（内部子技能，父技能 `kpbot-app-tuner`） |
| [`bios-optimization`](bios-optimization/SKILL.md) | 分析和调优 BIOS/固件层性能参数，覆盖 Power Profile、SMT、NUMA/Node Interleaving、C-State、Turbo、DDR Speed、Hardware Prefetcher、PCIe ASPM（内部子技能，父技能 `kpbot-app-tuner`） |
| [`cpu-affinity-optimization`](cpu-affinity-optimization/SKILL.md) | 在确认瓶颈主要位于 CPU 侧后，基于线程、NUMA 和中断分布进行绑核、绑内存与中断亲和性优化，作为 kpbot-app-tuner 的子 skill 使用（内部子技能，父技能 `kpbot-app-tuner`） |
| [`io-optimization`](io-optimization/SKILL.md) | 非 CPU 瓶颈统一预筛子 skill，基于 iostat、vmstat、sar、perf 等工具采集的 CPU、iowait、磁盘利用率、内存压力和内存带宽代理指标输出瓶颈分类（内部子技能，父技能 `kpbot-app-tuner`） |
| [`kptools-ascend-hccn`](kptools-ascend-hccn/SKILL.md) | 使用 hccn_tool 采集昇腾 NPU 集群网络状态：RoCE 网卡 IP、网口 link 状态、 收发包统计、错包计数、实时带宽速率、网络健康状态，以及 RoCE 带宽时延 主动测试 |
| [`kptools-openeuler-agentenv`](kptools-openeuler-agentenv/SKILL.md) | 在 openEuler 上安装和排障 AgentENV（kvcache-ai） |
| [`kptools-openeuler-swegym-image-rebuilding`](kptools-openeuler-swegym-image-rebuilding/SKILL.md) | 在 openEuler/aarch64 上重建 SWE-Gym 任务镜像（sweb.eval.arm64.*） |
| [`network-optimization`](network-optimization/SKILL.md) | 在识别到网络侧瓶颈或次级网络瓶颈时，分析网卡、IRQ、队列、RSS/RPS/XPS、协议栈、丢包和远程压测网络影响，输出可验证、可回退的网络优化候选动作，作为 kpbot-app-tuner 的子 skill 使用（内部子技能，父技能 `kpbot-app-tuner`） |
| [`os-optimization`](os-optimization/SKILL.md) | 分析和调优操作系统层性能参数，覆盖 governor、THP、HugePages、numa_balancing、irqbalance、sysctl、ulimit、I/O scheduler、tuned/A-Tune、GRUB 调度参数和容器边界（内部子技能，父技能 `kpbot-app-tuner`） |

## 目录约定

- 技能直接平铺为 `skills/domains/os-system-tuning/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。目录内不放置共享的 `references/` 或 `scripts/`（安装器会把它们回退复制给本域每个缺少该目录的技能）。
- 用例镜像的构建上下文取 `skills/`（从 `cases/<case>/` 起上溯五级），`dockerfile` 与 `COPY` 路径以 `domains/os-system-tuning/<skill>/` 为前缀。
- 新增成员只在本文件登记；`skill.yaml` 以 `domain: os-system-tuning` 声明位置、以 `package` 声明所属发布包。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`skills/domains/os-system-tuning/**`
