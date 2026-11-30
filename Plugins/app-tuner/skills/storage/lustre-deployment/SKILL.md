---
name: lustre-deployment
description: >
  鲲鹏平台 Lustre 2.13.0 集群文件系统部署 SOP（CentOS 8.0 aarch64）：服务端依赖安装与
  SELinux permissive 配置、Lustre 2.13.0 源码准备（固定 commit 4e05f3b7 的 snapshot 包）、
  内核合入 Lustre 补丁（4.18-rhel8 series、IO 调度改 deadline、ext4 模块随内核安装、
  SPEC 增加 Patch99995）与 kernel RPM 构建安装（rpmbuild -ba --target aarch64、
  buildid=_lustre、uname -r 验证 4.18.0-80.11.2.el8_lustre.aarch64）、
  ./configure --with-linux 后 make rpms 生成并安装 Lustre RPM、mkfs.lustre 创建
  MGS/MDT 与两个 OST 并挂载；客户端在 CentOS 7.6 上安装依赖与客户端 RPM，并配置 LNet
  网络。当需要在鲲鹏（aarch64）CentOS 8.0 上从源码部署 Lustre 服务端/客户端，或排查
  内核补丁、kernel RPM 与 Lustre RPM 构建问题时使用；Ceph 块/文件/对象存储部署 → 姊妹
  skill `ceph-block-storage-deployment` / `ceph-file-storage-deployment` /
  `ceph-object-storage-deployment`，Ceph 集群参数调优 → `ceph-parameter-tuning`；
  LNet 路由与多网段配置不在本文档范围。
license: MulanPSL-2.0
compatibility: 鲲鹏 920 5220（aarch64）；服务端 CentOS 8.0（内核源码 4.18.0-80.11.2.el8_0），客户端 CentOS 7.6；Lustre 2.13.0 源码（commit 4e05f3b70b73de54690ec08a4638d80e8f8c6e4e）与客户端源码包 2.12.9/2.12.7；构建用户 build（非 root），内核与文件系统操作需 root
metadata:
  skill_type: tool_assisted
  category: deployment
  domain: distributed_storage
  version: "1.0.0"
---

# lustre-deployment — 鲲鹏平台 Lustre 集群文件系统部署

## 简介

从零部署 Lustre（示例 fsname=lustre）：服务端在鲲鹏 aarch64 CentOS 8.0 上装依赖并把
SELinux 设为 permissive → 用固定 commit 的 Lustre 2.13.0 源码准备 build 用户工作区 →
把 Lustre 补丁合入 4.18.0-80.11.2.el8 内核源码（IO 调度改 deadline、ext4 模块随内核
安装、SPEC 增加 Patch99995）并 rpmbuild 出带 `_lustre` buildid 的内核 → 安装内核、
重启后 `uname -r` 确认 → `./configure --with-linux=...` 后 `make rpms` 生成 Lustre
RPM 并 `yum localinstall` → 用 `mkfs.lustre` 依次创建 MGS/MDT 与两个 OST 并挂载，
组成 fsname=lustre 的文件系统；客户端在 CentOS 7.6 上装依赖、装客户端 RPM，最后配置
LNet 网络。内容提炼自《鲲鹏 BoostKit 分布式存储使能套件 Lustre 部署指南》（文档版本
01，2026-11-17）第 1 章「Lustre 2.13.0 部署指南（CentOS 8.0）」，命令与配置片段逐字
保留；文档未覆盖的客户端挂载与回退步骤在 references 中明确标注为「本仓补充」。

## 边界表

| 场景 | 归属 |
|---|---|
| 鲲鹏 aarch64 上 Lustre 服务端源码编译（内核补丁 + 内核 RPM + Lustre RPM）与 MGS/MDT/OST 创建挂载 | **本 skill**（`references/server-deployment.md`） |
| Lustre 客户端（CentOS 7.6）依赖安装、客户端 RPM 安装与 LNet 网络配置 | **本 skill**（`references/client-deployment.md`） |
| LNet 路由、多网段与 router 配置 | 外部《LNet 路由器配置指南》，本文档只指向、不覆盖 |
| Ceph 块/文件/对象存储部署 | 姊妹 skill `ceph-block-storage-deployment` / `ceph-file-storage-deployment` / `ceph-object-storage-deployment` |
| Ceph 集群参数/PG/绑核调优 | 姊妹 skill `ceph-parameter-tuning` |
| Lustre 运行期参数调优（ldlm、RPC、OST 队列、页缓存） | 暂无对应 skill，本 skill 不覆盖，不得套用 Ceph 调优参数 |

## 铁律

1. **只读探测先行**：动手前只读采集现状（`uname -r`、`lscpu`、`free -g`、`lsblk -o
   NAME,SIZE,TYPE,MOUNTPOINT`、`ip add show`、`yum repolist`、`cat /etc/selinux/config`）
   并留存 before 证据；现状（尤其内核版本、已装 lustre RPM、目标盘是否在用）不明不开跑。
2. **版本矩阵锁定**：服务端 CentOS 8.0 + 内核源码 4.18.0-80.11.2.el8_0 + Lustre 2.13.0
   源码（commit 4e05f3b7）；客户端 CentOS 7.6 + 客户端源码包 2.12.9/2.12.7。表 1-2 中
   「Lustre 服务端 2.14.53」与正文 2.13.0、构建产物 2.13.57 不一致，属原文口径偏差，
   现场以正文源码与 `make rpms` 实际产物为准并在台账记录，不得跨版本套用补丁与 RPM。
3. **内核替换窗口与可回退**：自编译内核用 `rpm -ivh` 并行安装（`kernel-core`/`kernel-modules`/
   `kernel-modules-extra`/`kernel`/`kernel-devel`），单实例配套包（`kernel-headers`/
   `kernel-tools`/`kernel-tools-libs`）单独 `rpm -Uvh`；不得用一条 `rpm -Uvh` 替换同名内核包，
   否则旧内核被移除、无法回退。重启前核对旧内核包仍在（`rpm -q kernel-core-<旧版本>`）、
   GRUB 同时存在新旧条目，且有 BMC/串口带外通道；`uname -r` 未显示
   `4.18.0-80.11.2.el8_lustre.aarch64` 视为失败，回退旧内核后再排查；不得删除任一套内核 RPM。
4. **构建用户隔离**：内核与 Lustre 编译一律在 `build` 普通用户下执行（`useradd -m build`），
   仅安装内核、装 RPM、mkfs/mount 时 `su root`；`~/.rpmmacros` 指向
   `$HOME/kernel/rpmbuild`，不得在 root 家目录复用同一构建树。
5. **源码与补丁可追溯**：Lustre 源用固定 commit 的 snapshot（`h=4e05f3b7...`），内核源与
   依赖 RPM 用固定 URL；不得为联网构建关闭 TLS 校验（不写 `sslverify=false`、不用
   `wget --no-check-certificate`）；下载物与构建产物记 sha256 与 `Wrote:` 清单。
6. **磁盘操作二重核对**：`mkfs.lustre --reformat` 不可逆，执行前逐机核准稳定设备名
   （`/dev/disk/by-id` 与 `lsblk -o NAME,SIZE,TYPE,MOUNTPOINT` 对照），排除根盘
   （`df -l /` 反查）、已挂载盘（`findmnt`）与已有文件系统（`blkid`）；`/dev/sdb2`、
   `/dev/sdb3`、`/dev/sdb4` 只是原文示例，禁止照抄盘符。
7. **命名与 NID 全集群一致**：`--fsname` 在 MGS/MDT 与所有 OST 上必须一致（原文正文说
   「名为 temp 的文件系统」而命令用 `--fsname=lustre`，以命令为准并在台账记录现场取值）；
   OST 的 `--mgsnode=<IP>@tcp1` 必须是 MGS 节点实际 LNet NID，`tcp1` 不得写成 `tcp`。
8. **顺序与逐段验证**：先 MGS/MDT 后 OST；服务端每段用 `findmnt -t lustre`、`lctl dl`、
   `dmesg | grep -i lustre` 验收到 targets 为 `UP` 后再进入下一段；`lfs df -h` 的 targets
   容量核对放在客户端挂载成功后执行。MGS 未就绪时创建 OST 必然失败，不得跳过验证。
9. **证据台账与破坏性操作二次确认**：每步记录节点、命令与关键回显（`uname -r`、
   `Wrote:` 行、mkfs 与 mount 输出），无回显不标记完成；`--reformat`、`yum remove`、
   `rpm -e` 内核、修改 SELinux 等持久配置等操作执行前备份原值、二次确认并写明回退路径。

## 关键动作表

| 序 | 动作 | 参考 |
|---|---|---|
| ① | 版本与适用矩阵、节点角色、LNet 前置条件与磁盘规划（示例 MGS NID 192.0.2.10@tcp1） | `references/server-deployment.md` §0 |
| ② | 服务端配置安装环境（Development Tools、依赖包、mockbuild、e2fsprogs 事务检查、SELinux 备份后设 permissive） | `references/server-deployment.md` §1 |
| ③ | 准备 Lustre 源（创建 build 用户、固定 commit snapshot、解压并统一为 `~/lustre-release`、autogen.sh） | `references/server-deployment.md` §2 |
| ④ | 内核合入 Lustre 补丁（rpmbuild 准备内核源码、deadline IO 调度、series 聚合成补丁、kernel.spec 三处插入、覆盖 aarch64 配置） | `references/server-deployment.md` §3 |
| ⑤ | 生成内核 RPM 包（`rpmbuild -ba --with firmware --target aarch64`、buildid=_lustre），`rpm -ivh` 并行安装、配套包单独 `-Uvh`，重启前核对旧内核并 `uname -r` 验证 | `references/server-deployment.md` §3.3–§4 |
| ⑥ | 生成 Lustre RPM 包（`./configure --with-linux=...`、`make rpms`）与安装 Lustre（`yum localinstall *.aarch64.rpm`） | `references/server-deployment.md` §5–§6 |
| ⑦ | 配置 Lustre 文件系统（先建 `/mnt/mdt`、`/mnt/ost0`、`/mnt/ost1`，`mkfs.lustre` 创建 MGS/MDT 与两个 OST、`mount -t lustre`，用 `findmnt`/`lctl dl`/日志验收） | `references/server-deployment.md` §7 |
| ⑧ | 客户端安装（依赖、可信来源源码包与 sha256、按实际归档解压、`make rpms`、`rpm -ivh --nodeps` 安装客户端 RPM） | `references/client-deployment.md` §1–§2 |
| ⑨ | 客户端 LNet 前置核对与挂载验证（`lctl list_nids`/`lctl ping`、`mount -t lustre <MGS NID>:/<fsname>` 为补充步骤） | `references/client-deployment.md` §3–§4 |
| ⑩ | 回退与清理（旧内核回退、SELinux 恢复、e2fsprogs 恢复、卸载 Lustre RPM、umount 与 mkfs 覆盖前确认） | `references/server-deployment.md` §8、`references/client-deployment.md` §5 |

## 输出契约

- **部署清单**：节点角色表（MGS/MDT、OST、客户端）、LNet NID（服务端 `@tcp1`）与 fsname、
  三块块设备的 by-id 与 `mkfs.lustre` 参数，与实际执行回显一致；原文示例拓扑为单机
  MGS/MDT + 两个 OST 块设备，现场多节点时按角色展开。
- **构建证据**：内核 `uname -r` 回显 `4.18.0-80.11.2.el8_lustre.aarch64`；内核 RPM 与
  Lustre RPM 的 `Wrote:` 清单（示例版本 `2.13.57_47_g475173d-1.el8`）；`lfs --version`、
  `modinfo lustre` 回显。
- **服务端验证**：`mkfs.lustre` 输出、`findmnt -t lustre` 显示 `/mnt/mdt`、`/mnt/ost0`、
  `/mnt/ost1`、`lctl dl` 中 MDT/OST 为 `UP`、`dmesg | grep -i lustre` 无致命错误。targets
  容量在本阶段不要求（服务端无客户端挂载，`lfs df -h` 不足以判定）。
- **客户端验证**：`lctl list_nids` 显示配置的 NID 且 `lctl ping <MGS_IP>@tcp1` 可通；挂载
  `mount -t lustre <MGS NID>:/<fsname> /mnt/lustre`（本仓补充，非原文）后 `lfs df -h` 显示
  同一文件系统的 MDT/OST 与容量。
- **回退步骤**：与 `references/server-deployment.md` §8「回退与清理」一一对应——服务端
  按「停业务 → umount OST/MDT → 卸 Lustre RPM → 恢复 SELinux（如改过）→ 回退旧内核并重启验证」
  逆序执行；客户端按 client-deployment §5「umount → 卸客户端 RPM → 清理 LNet 配置」执行；
  `--reformat`、`yum remove`、`rpm -e` 内核、SELinux 恢复等破坏性操作二次确认后执行。

## Dependencies

| 工具/资源 | 用途 | 缺失影响与降级 |
|---|---|---|
| CentOS 8.0 aarch64 基础环境与 `Development Tools` | 编译内核与 Lustre | 缺失时 §1 依赖装配 blocked，先补齐 groupinstall 与依赖列表 |
| 内核源码 `kernel-4.18.0-80.11.2.el8_0.src.rpm`（vault.centos.org） | 内核补丁与 kernel RPM 构建 | 缺失且无内网镜像时内核构建路径 blocked，不得改用其他内核版本套用 4.18-rhel8 series |
| Lustre 2.13.0 源码 snapshot（git.whamcloud.com，commit 4e05f3b7） | 服务端编译与内核补丁 | 缺失时整条部署路径 blocked；不得用未固定版本的 tar 包替代 |
| `kmod-lustre-client` / `lustre-client` 源码包 2.12.9（客户端 CentOS 7.6） | 客户端 RPM 构建 | 缺失时客户端路径 blocked，先确认 CentOS 7.6 与 2.12.x 源包匹配 |
| 已有可用 LNet（服务端与客户端同处 `tcp1`，MGS NID 可达） | `mkfs.lustre --mgsnode` 与客户端挂载 | 缺失时文件系统与客户端路径 blocked；本 skill 不覆盖 LNet 配置，只做 `lctl list_nids`/`lctl ping` 核对，配置见《LNet 路由器配置指南》 |
| `references/server-deployment.md`、`references/client-deployment.md` | 全量命令 SOP | 缺失时输出 blocked，不得凭记忆拼命令或补丁路径 |
