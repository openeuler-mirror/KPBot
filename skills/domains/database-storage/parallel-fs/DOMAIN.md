# 并行文件系统（3FS / Lustre）（database-storage 子领域）

DeepSeek 3FS 与 Lustre 并行文件系统的部署、参数调优与热点代码优化。

- 发布插件：`kpbot-storage-parallel-fs`（Claude Code：`/plugin install kpbot-storage-parallel-fs@kpbot-marketplace`；install.sh：`--plugins kpbot-storage-parallel-fs`）
- 所属领域：[数据库与存储域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`3fs-deployment-installation`](3fs-deployment-installation/SKILL.md) | `kpbot-storage-parallel-fs` | public | 鲲鹏平台（aarch64，920 实测）/ openEuler 24.03 上 DeepSeek 3FS (hf3fs) 分布式存储的部署安装与 日常变更：全集群组件部署（mgmtd / meta / storage / FUSE / Cl… |
| [`3fs-hotspot-code-optimization`](3fs-hotspot-code-optimization/SKILL.md) | `kpbot-storage-parallel-fs` | public | 3FS 热点识别与代码级优化：对 DeepSeek 3FS 分布式存储（storage_main / meta_main / hf3fs_fuse_main）的性能热点与慢点，提供火焰图与 ClickHouse 写路径耗时取证、天花板归因、… |
| [`3fs-parameter-tuning`](3fs-parameter-tuning/SKILL.md) | `kpbot-storage-parallel-fs` | public | 3FS 分布式存储集群参数调优：覆盖 storage/FUSE/meta/mgmtd 配置项（sync_when_write、 enableChecksum、traffic_control 等）、拓扑与数据放置（副本数、chain tabl… |
| [`lustre-deployment`](lustre-deployment/SKILL.md) | `kpbot-storage-parallel-fs` | public | 鲲鹏平台 Lustre 2.13.0 集群文件系统部署 SOP（CentOS 8.0 aarch64）：服务端依赖安装与 SELinux permissive 配置、Lustre 2.13.0 源码准备（固定 commit 4e05f3b7… |
<!-- END GENERATED:members -->

## 域内路由

- DeepSeek 3FS（hf3fs）集群部署安装与日常变更 → `3fs-deployment-installation`；集群参数调优与 A/B → `3fs-parameter-tuning`；热点识别与代码级优化（crc32c 选型、写路径耗时）→ `3fs-hotspot-code-optimization`
- Lustre 2.13 集群文件系统部署 → `lustre-deployment`

本子领域技能数少于其他子领域：3FS 与 Lustre 同属 AI/HPC 并行文件系统，用户群与 Ceph 不同，单独成插件可避免 Ceph 用户加载这部分 description（约 1.4k tokens）。
