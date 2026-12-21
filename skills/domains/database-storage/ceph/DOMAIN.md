# Ceph（database-storage 子领域）

Ceph 块/文件/对象存储的源码编译、安装、部署、扩容与参数调优。

- 发布插件：`kpbot-storage-ceph`（Claude Code：`/plugin install kpbot-storage-ceph@kpbot-marketplace`；install.sh：`--plugins kpbot-storage-ceph`）
- 所属领域：[数据库与存储域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`ceph-ansible-deployment`](ceph-ansible-deployment/SKILL.md) | `kpbot-storage-ceph` | public | 鲲鹏平台 Ceph ceph-ansible 部署全链路（CentOS 7.6 / openEuler 20.03，Ansible 2.9.0 + ceph-ansible stable-4.0）：部署环境配置、安装 ceph-ansibl… |
| [`ceph-block-expansion`](ceph-block-expansion/SKILL.md) | `kpbot-storage-ceph` | public | 鲲鹏平台 Ceph 块存储扩容 SOP：鲲鹏节点加入既有 x86 集群（扩容基线 Ceph 12.2.11 + ceph-deploy 2.0.1，CentOS 7.6/RHEL 7.5） |
| [`ceph-block-storage-deployment`](ceph-block-storage-deployment/SKILL.md) | `kpbot-storage-ceph` | public | 鲲鹏平台 Ceph 块存储手工部署 SOP（CentOS 7.6 / openEuler 20.03&22.03，ceph-deploy 2.0.1/2.1.0， Ceph 14.2.8/16.2.7）：镜像源配置与 ceph-deploy… |
| [`ceph-build`](ceph-build/SKILL.md) | `kpbot-storage-ceph` | public | 鲲鹏平台 Ceph 14.2.8 源码编译 SOP：CentOS 7.6 / openEuler 20.03&22.03 三条编译路径的依赖 环境、openEuler 22.03 路径的 isa-l 升级与 22.03_adaptation… |
| [`ceph-file-expansion`](ceph-file-expansion/SKILL.md) | `kpbot-storage-ceph` | public | 鲲鹏平台 Ceph 文件存储扩容 SOP：鲲鹏节点加入既有 x86 集群（扩容基线 Ceph 12.2.11 + ceph-deploy 2.0.1，CentOS 7.6/RHEL 7.5） |
| [`ceph-file-storage-deployment`](ceph-file-storage-deployment/SKILL.md) | `kpbot-storage-ceph` | public | 鲲鹏平台 Ceph 文件存储手工部署 SOP（CentOS 7.6 / openEuler 20.03&22.03，ceph-deploy 2.0.1/2.1.0，Ceph 14.2.8/16.2.7）：镜像源配置与 ceph-deploy… |
| [`ceph-install`](ceph-install/SKILL.md) | `kpbot-storage-ceph` | public | 鲲鹏平台 Ceph 16.2.7 repo 安装 SOP：openEuler 22.03 上基于系统镜像源（已集成 Ceph 16.2.7 Pacific）的本地源/在线源两种安装路径——备份 openEuler.repo、挂载 openE… |
| [`ceph-object-expansion`](ceph-object-expansion/SKILL.md) | `kpbot-storage-ceph` | public | 鲲鹏平台 Ceph 对象存储扩容 SOP：鲲鹏节点加入既有 x86 集群（扩容基线 Ceph 12.2.11 + ceph-deploy 2.0.1，CentOS 7.6/RHEL 7.5） |
| [`ceph-object-storage-deployment`](ceph-object-storage-deployment/SKILL.md) | `kpbot-storage-ceph` | public | 鲲鹏平台 Ceph 对象存储 RGW 部署双路径：路径一 ceph-deploy（CentOS 7.6 / openEuler 20.03&22.03，Ceph 14.2.8/16.2.7，civetweb 多实例：存储池 crush ru… |
| [`ceph-optimization`](ceph-optimization/SKILL.md) | `app-tuner` | internal（随父技能 `kpbot-app-tuner` 所在的 `app-tuner` 发布） | 针对 Ceph 存储集群（RBD 块存储 / RGW 对象存储 / CephFS 文件存储）的系统级与集群级调优体检，输出调优候选动作或已达标结论 |
| [`ceph-parameter-tuning`](ceph-parameter-tuning/SKILL.md) | `kpbot-storage-ceph` | public | Ceph 存储集群参数调优：OS 系统层（vm.swappiness/MTU/pid_max/file_max/read_ahead/IO 调度器/ nr_requests）、Ceph 配置层（ceph.conf 全量参数：副本/PG 阈值… |
<!-- END GENERATED:members -->

## 域内路由（取自原 `storage/` 分组文档）

- Ceph 集群参数/PG/绑核/OS 层调优 → `ceph-parameter-tuning`；由 `kpbot-app-tuner` 编排的系统级与集群级体检 → `ceph-optimization`（内部子技能，随 `app-tuner` 发布）
- Ceph 14.2.8 源码编译 → `ceph-build`；Ceph 16.2.7 repo 安装 → `ceph-install`
- ceph-ansible 自动化部署 → `ceph-ansible-deployment`
- RBD 块存储部署 → `ceph-block-storage-deployment`；RGW 对象存储部署 → `ceph-object-storage-deployment`；CephFS 文件存储部署 → `ceph-file-storage-deployment`
- 块 / 文件 / 对象存储扩容 → `ceph-block-expansion` / `ceph-file-expansion` / `ceph-object-expansion`
- 问题落在系统栈（磁盘 IO 调度、挂载参数、页缓存、NVMe 队列、网络存储）→ [os-system-tuning 域](../../os-system-tuning/DOMAIN.md) 对应技能

## 验收口径

Ceph 参数体检以目标集群版本（`ceph -v`）、`ceph -s` 健康状态与 `ceph daemon config show` 配置快照为验收口径，不套用 RocksDB 的 YCSB 基线。构建/部署类成员须附产物清单、清理路径与回退方案。
