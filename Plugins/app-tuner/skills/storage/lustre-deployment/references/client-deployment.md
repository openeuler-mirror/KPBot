# Lustre 客户端部署（CentOS 7.6 / 鲲鹏 aarch64）

> 来源：《鲲鹏 BoostKit 分布式存储使能套件 Lustre 部署指南》（文档版本 01，2026-11-17）
> 第 1 章 §1.4 安装 Lustre 客户端（§1.4.1 配置安装环境 / §1.4.2 安装 Lustre）与
> §1.3.6 步骤1「配置 LNet 网络」。命令与配置片段逐字保留。文档对客户端只写到「配置
> LNet 网络，具体请参考《LNet 路由器配置指南》」，未给出客户端挂载与验证；§4 为
> 「本仓补充」，已单独标注，不得当作原文引用。

## 0. 版本与适用矩阵

| 项 | 版本/取值 |
|---|---|
| 处理器 | 鲲鹏 920 5220（aarch64） |
| 操作系统 | CentOS 7.6 |
| Lustre 客户端 | 源码包 `lustre-2.12.9-1.src.rpm`、`lustre-client-dkms-2.12.9-1.el7.src.rpm`；解压目录以 `SOURCES` 中实际归档为准（原文为 `lustre-2.12.7`，见 §6 偏差） |
| 内核 | 使用 CentOS 7.6 发行版内核 + `kmod-lustre-client`（DKMS 构建） |
| 网络前置 | 已有可用 LNet：客户端与服务端同处一个 `tcp1` 网络，MGS 的 NID（`<MGS_IP>@tcp1`）可达 |
| 服务端依赖 | 已有可用的 MGS 节点与 `--mgsnode=<MGS NID>`，且 `tcp1` 网络可达 |
| 权限 | 安装 RPM、配置 LNet、挂载需 root |

## 1. 配置安装环境（§1.4.1）

安装相关依赖。

```bash
yum install -y libyaml libyaml-devel zlib-devel zlib libselinux-devel
```

> 原文只要求关闭/放通对应仓库可用；若 `libyaml-devel` 缺失，参考服务端 §1.2 的
> `libyaml-devel-0.1.7-5.el8.aarch64.rpm` 方式补齐（注意该包为 el8 构建，CentOS 7.6
> 客户端应改用 el7 对应版本，不得直接混装 el8 包）。

## 2. 安装 Lustre 客户端（§1.4.2）

步骤1 获取源码包 `lustre-2.12.9-1.src.rpm`、`lustre-client-dkms-2.12.9-1.el7.src.rpm`。

> **本仓补充（来源与校验）**：源文档只写“源码包下载页面”，既没有 URL/仓库路径也没有摘要，
> 无法据此核验构建输入。现场必须从可信来源（厂商镜像或内部制品库）取得固定版本，并记录来源
> 与摘要：
>
> ```bash
> sha256sum lustre-2.12.9-1.src.rpm lustre-client-dkms-2.12.9-1.el7.src.rpm | tee source-sha256.txt
> ```
>
> 无公开摘要时，以「来源 + 摘要」作为版本锚点并在台账记录，变更需评审确认；不得使用来源不明
> 的 tar 包替代 SRPM。

步骤2 安装源码包。

```bash
rpm -ivh lustre-2.12.9-1.src.rpm lustre-client-dkms-2.12.9-1.el7.src.rpm
```

步骤3 进入安装目录并查看 SRPM 展开的归档。

```bash
cd /root/rpmbuild/SOURCES
ls -l
```

步骤4 解压源码包。**本仓修正**：原文固定写 `tar -xvf lustre-2.12.7.tar.gz`，而安装的是
2.12.9 SRPM，二者对不上；以 `SOURCES` 中实际存在的归档为准：

```bash
tar -xvf lustre-*.tar.gz
ls -d lustre-*/
```

步骤5 进入解压目录并编译（以步骤4 列出的目录为准，原文为 `lustre-2.12.7`）。

```bash
cd lustre-*/
./configure
make rpms
```

成功后可以查看到相关 RPM 包。

步骤6 用 RPM 包安装 Lustre。

```bash
rpm -ivh --nodeps kmod-lustre-client*.rpm lustre-client*.rpm lustre-iokit*.rpm
```

> `--nodeps` 跳过依赖检查是原文做法；现场先 `rpm -qpR` 或 `yum deplist` 核对内核版本与
> 依赖，确认没有未满足的 `kernel`/`dkms` 依赖后再用 `--nodeps`，并在台账记录原因。

步骤7 确认 LNet 网络（见 §3；配置本身不在本文档范围）。

## 3. 确认 LNet 网络（前置条件，本 skill 不覆盖配置）

本 skill 从「客户端已有可用 LNet」开始：客户端与服务端处于同一 `tcp1` 网络，MGS 的 NID
（`<MGS_IP>@tcp1`）可被客户端访问。源文档只写“配置 LNet 网络，具体请参考《LNet 路由器
配置指南》”，未给出该指南的版本与章节，本 skill 不复制其配置命令；LNet 未就绪时本路径标
`blocked`，先按该指南完成配置再继续。

逐节点核对：

```bash
lsmod | grep -E '^(lnet|lustre)'
lctl list_nids
ip -br addr
lctl ping <MGS_IP>@tcp1
```

- `lctl list_nids` 应显示本客户端已配置的 NID（形如 `192.0.2.11@tcp1`），与服务端
  `--mgsnode` 同网段；
- `lctl ping <MGS_IP>@tcp1` 应能通，否则后续挂载必然失败；
- 无 NID 或 ping 不通时不得继续，按《LNet 路由器配置指南》配置后重试。

## 4. 客户端挂载与验证（本仓补充，非原文）

> 文档未给出客户端挂载示例，只指向《LNet 路由器配置指南》。以下为 Lustre 通用挂载方式，
> 作为本 skill 的客户端验收口径；现场以实际 fsname 与 MGS NID 替换。

```bash
mkdir -p /mnt/lustre
mount -t lustre 192.0.2.10@tcp1:/lustre /mnt/lustre
lfs df -h /mnt/lustre
```

- 示例 IP 为 RFC 5737 文档保留地址（`192.0.2.0/24`；原文档示例为私网地址），现场按 MGS 实际地址替换；
- `/lustre` 为服务端 `--fsname=lustre` 的取值，须与服务端一致（见 server-deployment §9.2）；
- `lfs df -h` 应显示 `lustre-MDT0000` 与各 OST 及可用空间（服务端阶段只做 `findmnt`/
  `lctl dl` 验收，targets 容量核对在本步完成）；
- 需要开机自动挂载时写入 `/etc/fstab`：`192.0.2.10@tcp1:/lustre /mnt/lustre lustre
  defaults,_netdev 0 0`，并用 `mount -a` 验证后再重启；
- 挂载失败先查 `dmesg | grep -i lustre`、`lctl list_nids` 与服务端 MGS 状态。

## 5. 回退与清理（本仓补充）

1. `umount /mnt/lustre`，从 `/etc/fstab` 删除对应行，`findmnt` 确认已卸载。
2. `rpm -qa | grep -i lustre` 留清单后 `yum remove 'kmod-lustre-client*' 'lustre-client*'
   'lustre-iokit*'`；确认 `modinfo lustre` 报未找到。
3. 清理 `/root/rpmbuild` 下的源码树与构建产物（删除前确认无其他构建复用）。
4. LNet 配置回退：撤掉本客户端新增的 LNet 配置并重启 `lnet`（具体以《LNet 路由器配置
   指南》为准），`lctl list_nids` 不再显示该 NID。

## 6. 偏差与说明（本仓补充）

| 位置 | 原文 | 说明 |
|---|---|---|
| 表 1-2 客户端版本 | 2.12.7 | 安装的是 2.12.9 SRPM，解压归档以 `SOURCES` 实际内容为准；现场记录实际版本 |
| 源码包来源 | 仅写“源码包下载页面”，无 URL/摘要 | 本仓要求可信来源 + `sha256sum` 台账，见 §2 步骤1 |
| LNet 配置 | 只指向《LNet 路由器配置指南》，无版本/章节 | 本仓将其列为前置条件并给核对命令，不复制配置，见 §3 |
| 客户端 OS | CentOS 7.6 | 与服务端 CentOS 8.0 不同机；不得把服务端 `2.13.x` RPM 装到客户端 |
| 挂载步骤 | 未给出 | 文档只指向《LNet 路由器配置指南》；§4 为本仓补充 |
| `--nodeps` | 原文使用 | 跳过依赖检查有风险，须先核对内核与 dkms 依赖，记录使用原因 |
