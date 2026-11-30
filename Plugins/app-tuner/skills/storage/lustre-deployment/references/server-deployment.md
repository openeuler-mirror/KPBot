# Lustre 2.13.0 服务端部署（CentOS 8.0 / 鲲鹏 aarch64）

> 来源：《鲲鹏 BoostKit 分布式存储使能套件 Lustre 部署指南》（文档版本 01，2026-11-17）
> 第 1 章「Lustre 2.13.0 部署指南（CentOS 8.0）」§1.1 介绍、§1.2 环境要求、
> §1.3 安装 Lustre 服务端（§1.3.1 配置安装环境 / §1.3.2 准备 Lustre 源 /
> §1.3.3 内核合入 Lustre 补丁 / §1.3.4 生成 Lustre RPM 包 / §1.3.5 安装 Lustre /
> §1.3.6 配置 Lustre 文件系统）。本文件按 SOP 步骤组织，命令与配置片段逐字保留
> （PDF 换行断词已复原为完整命令行）。文档未给出的回退与设备核准口径为本仓补充，
> 见 §8、§9 的「本仓补充」标注。

## 0. 版本与适用矩阵

| 项 | 版本/取值 |
|---|---|
| 处理器 | 鲲鹏 920 5220（2*32 核，2600MHz） |
| 内存 | 8*16GB，2933MHz |
| 网卡 | IN200 网卡 4*25GE |
| 硬盘 | 系统盘 RAID1（2*960GB SATA SSD）；数据盘 RAID 模式下使能 JBOD（12*4TB SATA HDD） |
| NVMe SSD | 1*ES3000 V5 3.2TB |
| RAID 卡 | Avago SAS 3508 |
| 操作系统（服务端） | CentOS 8.0 |
| 操作系统（客户端） | CentOS 7.6 |
| Lustre 服务端 | 2.13.0 源码，commit `4e05f3b70b73de54690ec08a4638d80e8f8c6e4e` |
| Lustre 客户端 | 源码包 2.12.9（文档表 1-2 记 2.12.7，见 §9 偏差） |
| 内核 | 4.18.0-80.11.2.el8_0 源码 + Lustre 补丁，安装后 `uname -r` 为 `4.18.0-80.11.2.el8_lustre.aarch64` |
| 构建用户 | `build`（普通用户），安装/挂载用 root |

> 表 1-2 原文同时列出「Lustre 服务端 2.14.53」与正文 2.13.0；构建产物实际为
> `2.13.57_47_g475173d`。以正文源码 commit 与 `make rpms` 产物为准，见 §9.1。

### 0.1 示例拓扑与磁盘规划

文档示例为单机最小拓扑：一台服务端同时承担 MGS/MDT 与两个 OST，三块块设备分别用于
元数据目标与两个对象存储目标：

| 角色 | 示例设备 | 挂载点 | 关键参数 |
|---|---|---|---|
| MGS/MDT（组合） | `/dev/sdb2`（仅示例） | `/mnt/mdt` | `--mgs --mdt --index=0` |
| OST0 | `/dev/sdb3`（仅示例） | `/mnt/ost0` | `--ost --index=0`，`--mgsnode=192.0.2.10@tcp1` |
| OST1 | `/dev/sdb4`（仅示例） | `/mnt/ost1` | `--ost --index=1`，`--mgsnode=192.0.2.10@tcp1` |

- 文档只给出 MGS 的 LNet NID 示例（原文示例使用私网地址；本仓改用 RFC 5737 文档保留地址
  `192.0.2.0/24` 内的 `192.0.2.10@tcp1`，避免内网地址误用），未给出多节点 IP 规划与主机名；
  多节点部署时按角色拆机，NID 一律填 MGS 节点实际地址，`tcp1` 为 LNet 网络接口编号，
  不得写成 `tcp`。
- 正文描述「名为 temp 的文件系统」，而全部命令使用 `--fsname=lustre`；本文件按命令
  记录为 `lustre`，现场须全集群统一（见 §9.2）。
- **盘符只作示意**：`/dev/sdb2`、`/dev/sdb3`、`/dev/sdb4` 必须替换为现场核准的
  `/dev/disk/by-id/...` 路径（§7.1 有核对命令），不得照抄。

## 1. 配置安装环境（§1.3.1）

### 1.1 安装编译工具组

步骤1 以 root 用户登录，安装 kernel development tools。

```bash
yum -y groupinstall "Development Tools"
```

### 1.2 安装其他依赖

步骤2 安装其他依赖（长命令按原文顺序拼接，PDF 断行已复原）。

```bash
yum -y install audit-libs-devel binutils-devel elfutils-devel kabi-dw ncurses-devel newt-devel numactl-devel openssl-devel pciutils-devel perl perl-devel python2 python3-docutils xmlto xz-devel elfutils-libelf-devel libcap-devel libcap-ng-devel llvm-toolset libyaml libyaml-devel kernel-rpm-macros kernel-abi-whitelists java-devel python3-devel libnl3-devel
```

> 说明：如果 `libyaml-devel` 无法安装，则下载 RPM 包进行安装。

```bash
rpm -ivh https://repo.almalinux.org/almalinux/8/PowerTools/aarch64/os/Packages/libyaml-devel-0.1.7-5.el8.aarch64.rpm
```

### 1.3 添加 mockbuild 用户

步骤3 添加 mockbuild。

```bash
useradd -s /sbin/nologin mockbuild
```

### 1.4 安装 e2fsprogs 包

步骤4 安装 e2fsprogs 包。

1. 获取 RPM 包。
   > 说明：每一个包需要单独点击下载，若选择“all files in zip”一次性下载需要登录。
2. 将下载的 RPM 包上传至服务器。
3. 安装 RPM 包。**本仓修正**：原文建议“安装报错不成功时，在命令后加上 `--force` 进行强制
   安装”，但节点可能已装更高版本 e2fsprogs，`--force` 会导致降级或替换系统库。先做事务
   检查，再按报错类型处理：

```bash
rpm -q e2fsprogs e2fsprogs-libs libcom_err libss || true
rpm -Uvh --test ./*.aarch64.rpm
```

| 报错类型 | 判别 | 处理 |
|---|---|---|
| 已装更高版本 | `rpm -q e2fsprogs` 显示更高版本 | 不降级；改从系统源安装匹配版本，或经评审批准后跳过该包 |
| 文件冲突 | `rpm -q --whatprovides <冲突文件>` | 由该文件归属包统一版本，禁止用 `--force` 覆盖 |
| 依赖缺失 | `rpm -qpR ./<包名>.rpm` | 先补齐依赖，或用同批次 RPM 一起安装 |

仅在隔离的一次性构建节点、且已记录包清单与恢复方式（重装系统源版本）时，才允许用
`rpm -ivh --force` 兜底，并在台账写明原因。

```bash
rpm -ivh libcom_err-1.46.2.wc3-0.el8.aarch64.rpm e2fsprogs-debuginfo-1.46.2.wc3-0.el8.aarch64.rpm libcom_err-debuginfo-1.46.2.wc3-0.el8.aarch64.rpm libcom_err-devel-1.46.2.wc3-0.el8.aarch64.rpm libss-1.46.2.wc3-0.el8.aarch64.rpm libss-debuginfo-1.46.2.wc3-0.el8.aarch64.rpm libss-devel-1.46.2.wc3-0.el8.aarch64.rpm e2fsprogs-libs-1.46.2.wc3-0.el8.aarch64.rpm e2fsprogs-1.46.2.wc3-0.el8.aarch64.rpm e2fsprogs-debugsource-1.46.2.wc3-0.el8.aarch64.rpm e2fsprogs-devel-1.46.2.wc3-0.el8.aarch64.rpm e2fsprogs-libs-debuginfo-1.46.2.wc3-0.el8.aarch64.rpm e2fsprogs-static-1.46.2.wc3-0.el8.aarch64.rpm
```

### 1.5 设置 SELinux permissive 模式

步骤5 设置 permissive 模式。

0. **记录原状态并备份（本仓修正）**：SELinux 模式是持久配置，回退内核后仍会沿用改后的值。
   修改前记录并写入台账：

```bash
getenforce
sestatus
cp -a /etc/selinux/config /etc/selinux/config.bak.$(date +%F)
grep -E '^SELINUX=' /etc/selinux/config
```

1. 修改 `/etc/selinux/config` 文件。

```bash
vi /etc/selinux/config
```

将 `SELINUX=enforcing` 改为 `SELINUX=permissive`。修改后文件关键内容如下：

```text
# This file controls the state of SELinux on the system.
# SELINUX= can take one of these three values:
#     enforcing - SELinux security policy is enforced.
#     permissive - SELinux prints warnings instead of enforcing.
#     disabled - No SELinux policy is loaded.
SELINUX=permissive
# SELINUXTYPE= can take one of these three values:
#     targeted - Targeted processes are protected,
#     minimum - Modification of targeted policy. Only selected processes are protected.
#     mls - Multi Level Security protection.
SELINUXTYPE=targeted
```

2. 重启服务器。

```bash
reboot
```

> 原文第 3 页此处印作 `reoot`，按 `reboot` 执行；重启后以 `getenforce` 回显
> `Permissive` 作为完成证据。若修改前为 `Enforcing`，回退时须恢复备份并在 §8 验证
> `getenforce` 回到 `Enforcing`。

## 2. 准备 Lustre 源（§1.3.2）

步骤1 创建 build 用户。

```bash
useradd -m build
```

步骤2 进入 build 用户和改变当前目录。

```bash
su build
cd $HOME
```

步骤3 下载 Lustre 源。

- 方式一：若可以访问外部网络，则可以使用 `wget` 下载。

```bash
wget 'https://git.whamcloud.com/?p=fs/lustre-release.git;a=snapshot;h=4e05f3b70b73de54690ec08a4638d80e8f8c6e4e;sf=tgz' -O lustre-release.tar.gz
```

- 方式二：本地下载。打开源码包下载页面（获取链接），选择 2.13.0 版本点击 Snapshot
  下载压缩包，上传至服务端 `build` 用户家目录。

步骤4 解压并进入 Lustre 源下载目录。

```bash
tar -zxvf lustre-release.tar.gz
ln -sfn "$HOME/lustre-release-4e05f3b" "$HOME/lustre-release"   # 统一后续路径（本仓补充）
ls -ld ~/lustre-release
cd ~/lustre-release
```

> **本仓修正（路径统一）**：原文此处为 `cd lustre-release-4e05f3b`，而 §3（内核配置文件、
> 补丁 series）与 §5（`./configure`）都使用 `~/lustre-release`；从干净的 `build` 家目录执行
> 时该目录并不存在，复制与配置会失败。这里用软链接把解压目录固定为 `~/lustre-release`。
> 若快照解压目录前缀不是 `4e05f3b`（例如换用其他 commit），按实际目录名替换链接目标。
> 下载后记录 `sha256sum lustre-release.tar.gz`：snapshot 包以 URL 中的 commit `h=` 为版本锚点，
> 无官方摘要时以 commit 号 + 摘要记账，不使用未固定版本的 tar 包。

步骤5 运行 `sh ./autogen.sh`。

```bash
sh ./autogen.sh
```

结果如下（关键行）：

```text
configure.ac:15: installing 'config/compile'
configure.ac:10: installing 'config/config.guess'
configure.ac:10: installing 'config/config.sub'
configure.ac:12: installing 'config/install-sh'
configure.ac:12: installing 'config/missing'
libcfs/libcfs/autoMakefile.am: installing 'config/depcomp'
```

## 3. 内核合入 Lustre 补丁（§1.3.3）

### 3.1 准备内核源码

步骤1 创建目录结构。

```bash
cd $HOME
mkdir -p kernel/rpmbuild/{BUILD,RPMS,SOURCES,SPECS,SRPMS}
cd kernel
echo '%_topdir %(echo $HOME)/kernel/rpmbuild' > ~/.rpmmacros
```

步骤2 安装内核源码。

```bash
rpm -ivh https://vault.centos.org/8.0.1905/BaseOS/Source/SPackages/kernel-4.18.0-80.11.2.el8_0.src.rpm
```

步骤3 用 rpmbuild 准备内核源码。

```bash
cd ~/kernel/rpmbuild
rpmbuild -bp --target=`uname -m` ./SPECS/kernel.spec
```

结果输出如下（节选）：

```text
...
Processed configfiles are in /home/build/kernel/rpmbuild/BUILD/kernel-4.18.0-80.11.2.el8_0/
linux-4.18.0-80.11.2.el8.aarch64/configs
+ cd ..
+ find ~ . '(' -name '*.orig' -o -name '*~' ')' -exec rm -f '{}' ';'
+ find . -name .gitignore -exec rm -f '{}' ';'
+ cd ..
+ exit 0
```

步骤4 复制内核文件到 lustre tree。

```bash
cp ~/kernel/rpmbuild/BUILD/kernel-4.18.0-80.11.2.el8_0/linux-4.18.0-80.11.2.el8.aarch64/configs/kernel-4.18.0-aarch64.config ~/lustre-release/lustre/kernel_patches/kernel_configs/kernel-4.18.0-4.18-rhel8-aarch64.config
```

步骤5 编辑内核文件。

```bash
vim ~/lustre-release/lustre/kernel_patches/kernel_configs/kernel-4.18.0-4.18-rhel8-aarch64.config
```

找到 `# IO Schedulers`，在下面插入以下内容：

```text
CONFIG_IOSCHED_DEADLINE=y
CONFIG_DEFAULT_IOSCHED="deadline"
```

### 3.2 合入 Lustre 补丁

步骤1 将所有补丁聚集到一个文件中。

```bash
cd ~
rm -f ~/lustre-kernel-aarch64-lustre.patch  #Note:没有这个文件就不用
cd ~/lustre-release/lustre/kernel_patches/series
for patch in $(<"4.18-rhel8.series"); do \
patch_file="$HOME/lustre-release/lustre/kernel_patches/patches/${patch}"; \
cat "${patch_file}" >> "$HOME/lustre-kernel-aarch64-lustre.patch"; \
done
```

步骤2 复制内核补丁 build tree。

```bash
cp ~/lustre-kernel-aarch64-lustre.patch ~/kernel/rpmbuild/SOURCES/patch-4.18.0-lustre.patch
```

步骤3 编辑文件 `~/kernel/rpmbuild/SPECS/kernel.spec`。

```bash
vim ~/kernel/rpmbuild/SPECS/kernel.spec
```

1. 找到 `find $RPM_BUILD_ROOT/lib/modules/$KernelVer`，在下面插入如下内容。

```text
cp -a fs/ext4/* $RPM_BUILD_ROOT/lib/modules/$KernelVer/build/fs/ext4
```

2. 找到 `# empty final patch to facilitate testing of kernel patches`，在下面插入如下内容。

```text
# adds Lustre patches
Patch99995: patch-%{version}-lustre.patch
```

3. 找到 `ApplyOptionalPatch linux-kernel-test.patch`，在下面插入如下内容。

```text
# lustre patch
ApplyOptionalPatch patch-%{version}-lustre.patch
```

步骤4 覆盖内核配置文件
`~/lustre-release/lustre/kernel_patches/kernel_configs/kernel-4.18.0-4.18-rhel8-aarch64.config`。

```bash
echo '# arm64' > ~/kernel/rpmbuild/SOURCES/kernel-4.18.0-aarch64.config
cat ~/lustre-release/lustre/kernel_patches/kernel_configs/kernel-4.18.0-4.18-rhel8-aarch64.config >> ~/kernel/rpmbuild/SOURCES/kernel-4.18.0-aarch64.config
```

### 3.3 生成内核 RPM 包

用 rpmbuild 构建内核 RPM 包。

```bash
cd ~/kernel/rpmbuild
buildid="_lustre" # Note: change to any string that identify your work
rpmbuild -ba --with firmware --target aarch64 --with baseonly \
--without kabichk --define "buildid ${buildid}" \
~/kernel/rpmbuild/SPECS/kernel.spec
```

构建成功后返回以下结果（`Wrote:` 关键行，节选）：

```text
Checking for unpackaged file(s): /usr/lib/rpm/check-files /home/build/kernel/rpmbuild/BUILDROOT/
kernel-4.18.0-80.11.2.el8_lustre.aarch64
Wrote: /home/build/kernel/rpmbuild/SRPMS/kernel-4.18.0-80.11.2.el8_lustre.src.rpm
Wrote: /home/build/kernel/rpmbuild/RPMS/aarch64/kernel-4.18.0-80.11.2.el8_lustre.aarch64.rpm
Wrote: /home/build/kernel/rpmbuild/RPMS/aarch64/kernel-headers-4.18.0-80.11.2.el8_lustre.aarch64.rpm
Wrote: /home/build/kernel/rpmbuild/RPMS/aarch64/kernel-cross-headers-4.18.0-80.11.2.el8_lustre.aarch64.rpm
...
Wrote: /home/build/kernel/rpmbuild/RPMS/aarch64/kernel-core-4.18.0-80.11.2.el8_lustre.aarch64.rpm
Wrote: /home/build/kernel/rpmbuild/RPMS/aarch64/kernel-modules-4.18.0-80.11.2.el8_lustre.aarch64.rpm
Wrote: /home/build/kernel/rpmbuild/RPMS/aarch64/kernel-devel-4.18.0-80.11.2.el8_lustre.aarch64.rpm
...
Executing(%clean): /bin/sh -e /var/tmp/rpm-tmp.SqV3vr
+ umask 022
+ cd /home/build/kernel/rpmbuild/BUILD
+ cd kernel-4.18.0-80.11.2.el8_0
+ rm -rf /home/build/kernel/rpmbuild/BUILDROOT/kernel-4.18.0-80.11.2.el8_lustre.aarch64
+ exit 0
```

## 4. 安装内核

步骤0 安装前记录现状（本仓补充）：

```bash
rpm -qa 'kernel*' | sort
grubby --default-kernel
grubby --info=ALL | grep -E '^(index|title|kernel)='
ls -l /boot/vmlinuz-* /boot/initramfs-*
```

步骤1 切换至 root 用户，分批安装内核 RPM 包。**本仓修正**：原文用一条 `rpm -Uvh` 安装全部
包；`-U` 对同名的 `kernel-core`、`kernel-modules` 等是替换升级，会移除旧内核及其模块，
新内核启动失败时无法按 §8 回退。改为可并存包并行安装、单实例配套包单独升级：

```bash
su root
cd /home/build/kernel/rpmbuild/RPMS/aarch64/
# 可并存的内核包：并行安装（-i），旧内核保留
rpm -ivh kernel-core-4.18.0-80.11.2.el8_lustre.aarch64.rpm kernel-modules-4.18.0-80.11.2.el8_lustre.aarch64.rpm kernel-modules-extra-4.18.0-80.11.2.el8_lustre.aarch64.rpm kernel-4.18.0-80.11.2.el8_lustre.aarch64.rpm kernel-devel-4.18.0-80.11.2.el8_lustre.aarch64.rpm
# 单实例配套包（同路径不并存）：单独升级并逐个确认
rpm -Uvh kernel-headers-4.18.0-80.11.2.el8_lustre.aarch64.rpm
rpm -Uvh kernel-tools-4.18.0-80.11.2.el8_lustre.aarch64.rpm kernel-tools-libs-4.18.0-80.11.2.el8_lustre.aarch64.rpm
```

步骤2 重启前核对（本仓补充）：

```bash
rpm -q kernel-core-4.18.0-80.11.2.el8_0             # 旧内核仍在
rpm -q kernel-core-4.18.0-80.11.2.el8_lustre        # 新内核已安装
ls -l /boot/vmlinuz-4.18.0-80.11.2.el8_0* /boot/vmlinuz-4.18.0-80.11.2.el8_lustre*
grubby --info=ALL | grep -E '^(index|title|kernel)='
grubby --default-kernel                             # 默认为新内核
```

步骤3 重启系统。

```bash
reboot
```

步骤4 查看内核版本。

```bash
uname -r
```

预期输出：

```text
4.18.0-80.11.2.el8_lustre.aarch64
```

> **本仓补充（内核可回退）**：安装前记录 `uname -r`、`rpm -qa 'kernel*'` 与
> `grubby --default-kernel`；安装后用 `rpm -q` 确认旧内核包仍在、GRUB 中同时存在新旧条目，
> 再重启。`uname -r` 不符预期时从 BMC/串口选择旧内核条目启动，不得直接删除任一套内核 RPM，
> 也不得在未验证新内核前清理旧内核。

## 5. 生成 Lustre RPM 包（§1.3.4）

步骤1 切换至 build 用户，配置 Lustre 源。

```bash
su build
cd ~/lustre-release/
./configure --with-linux=/home/build/kernel/rpmbuild/BUILD/kernel-4.18.0-80.11.2.el8_0/linux-4.18.0-80.11.2.el8_lustre.aarch64/
```

配置输出关键行如下：

```text
...
config.status: executing libtool commands
CC:            gcc
LD:            /usr/bin/ld
CPPFLAGS:      -include /home/build/lustre-release/undef.h -include /home/build/lustre-release/config.h -I/
home/build/lustre-release/lnet/include/uapi -I/home/build/lustre-release/lustre/include/uapi -I/home/build/
lustre-release/libcfs/include -I/home/build/lustre-release/lnet/utils -I/home/build/lustre-release/lustre/
include
CFLAGS:        -g -O2
EXTRA_KCFLAGS: -include /home/build/lustre-release/undef.h -include /home/build/lustre-release/config.h
-I/home/build/lustre-release/libcfs/include -I/home/build/lustre-release/libcfs/include/libcfs -I/home/build/
lustre-release/lnet/include/uapi -I/home/build/lustre-release/lnet/include -I/home/build/lustre-release/lustre/
include/uapi -I/home/build/lustre-release/lustre/include -Wno-format-truncation -Wno-stringop-truncation
-Wno-stringop-overflow
Type 'make' to build Lustre.
```

步骤2 生成 Lustre RPM 包。

```bash
make rpms
```

`Wrote:` 关键行（节选，版本形如 `2.13.57_47_g475173d-1.el8`）：

```text
Wrote: /tmp/rpmbuild-lustre-build-UPMee2HJ/RPMS/aarch64/lustre-2.13.57_47_g475173d-1.el8.aarch64.rpm
Wrote: /tmp/rpmbuild-lustre-build-UPMee2HJ/RPMS/aarch64/kmod-lustre-2.13.57_47_g475173d-1.el8.aarch64.rpm
Wrote: /tmp/rpmbuild-lustre-build-UPMee2HJ/RPMS/aarch64/kmod-lustre-osd-ldiskfs-2.13.57_47_g475173d-1.el8.aarch64.rpm
Wrote: /tmp/rpmbuild-lustre-build-UPMee2HJ/RPMS/aarch64/lustre-osd-ldiskfs-mount-2.13.57_47_g475173d-1.el8.aarch64.rpm
Wrote: /tmp/rpmbuild-lustre-build-UPMee2HJ/RPMS/aarch64/lustre-resource-agents-2.13.57_47_g475173d-1.el8.aarch64.rpm
Wrote: /tmp/rpmbuild-lustre-build-UPMee2HJ/RPMS/aarch64/lustre-devel-2.13.57_47_g475173d-1.el8.aarch64.rpm
Wrote: /tmp/rpmbuild-lustre-build-UPMee2HJ/RPMS/aarch64/lustre-tests-2.13.57_47_g475173d-1.el8.aarch64.rpm
Wrote: /tmp/rpmbuild-lustre-build-UPMee2HJ/RPMS/aarch64/lustre-iokit-2.13.57_47_g475173d-1.el8.aarch64.rpm
Wrote: /tmp/rpmbuild-lustre-build-UPMee2HJ/RPMS/aarch64/lustre-debugsource-2.13.57_47_g475173d-1.el8.aarch64.rpm
Wrote: /tmp/rpmbuild-lustre-build-UPMee2HJ/RPMS/aarch64/lustre-debuginfo-2.13.57_47_g475173d-1.el8.aarch64.rpm
...
```

> **本仓补充（产物路径）**：`make rpms` 默认把 RPM 写到 `/tmp/rpmbuild-lustre-build-*/RPMS/aarch64/`，
> 不是源码树内。安装前先定位实际目录并记录（`find /tmp -path '*rpmbuild-lustre-build*/RPMS/aarch64/*.rpm'`），
> 不要假设 §6 的 `cd /home/build/lustre-release/` 下必然有 RPM。

## 6. 安装 Lustre（§1.3.5）

步骤1 切换至 root 用户，进入 `/home/build/lustre-release/`。

```bash
su root
cd /home/build/lustre-release/
```

步骤2 安装 Lustre。

```bash
yum localinstall *.aarch64.rpm
```

> 原文把 `*.aarch64.rpm` 放在源码目录执行；实际 RPM 在 §5 的临时构建目录。现场把 RPM
> 复制/软链到执行目录，或直接在 RPM 所在目录执行 `yum localinstall *.aarch64.rpm`，并在
> 台账记录实际路径与 RPM 清单。

## 7. 配置 Lustre 文件系统（§1.3.6）

创建 MGS/MDT 组合和两个 OST 以构成名为 `lustre` 的文件系统。使用三个块设备，一个用于
MGS/MDT 的组合节点，另两个用于 OST 节点。

### 7.1 设备核对（本仓补充，执行 mkfs 前必做）

```bash
lsblk -o NAME,SIZE,TYPE,MOUNTPOINT,FSTYPE
ls -l /dev/disk/by-id/
df -l /
findmnt
blkid
```

把三块目标盘替换为 `by-id` 路径并写入台账；排除根盘、已挂载盘与已有文件系统后再执行
§7.2。

### 7.2 创建并挂载目标

步骤1 确认 LNet 已就绪（前置条件，本 skill 不覆盖配置）。

本 skill 从「已有可用 LNet」开始：MGS/MDT 与各 OST 节点均已加载 LNet、配置同一 `tcp1`
网络，且 MGS 拥有其他节点可访问的 NID（形如 `<MGS_IP>@tcp1`）。源文档只写“配置 LNet
网络，具体请参考《LNet 路由器配置指南》”，未给出该指南的版本与章节，本 skill 不复制其
配置命令；LNet 未就绪时本路径标 `blocked`，先按该指南完成配置再回到本步骤。

```bash
lsmod | grep -E '^(lnet|lustre)'
lctl list_nids
lctl ping <MGS_IP>@tcp1
```

步骤2 创建挂载点（本仓补充）。从零部署时这些目录并不存在，先创建再格式化，否则挂载失败：

```bash
mkdir -p /mnt/mdt /mnt/ost0 /mnt/ost1
ls -ld /mnt/mdt /mnt/ost0 /mnt/ost1
```

步骤3 块设备上创建一个 MGS/MDT 组合文件系统，并进行挂载。

```bash
mkfs.lustre --fsname=lustre --mgs --mdt --index=0 /dev/sdb2
mount -t lustre /dev/sdb2 /mnt/mdt
```

步骤4 创建并挂载 ost0。

```bash
mkfs.lustre --reformat --fsname=lustre --mgsnode=192.0.2.10@tcp1 --ost --index=0 /dev/sdb3
mount -t lustre /dev/sdb3 /mnt/ost0
```

步骤5 创建并挂载 ost1。

```bash
mkfs.lustre --reformat --fsname=lustre --mgsnode=192.0.2.10@tcp1 --ost --index=1 /dev/sdb4
mount -t lustre /dev/sdb4 /mnt/ost1
```

### 7.3 服务端验收（本仓补充）

服务端此时只挂载了 MGS/MDT 与 OST targets，尚无客户端文件系统挂载，因此这里不要求
`lfs df -h` 列出 targets：

```bash
findmnt -t lustre
lctl dl
dmesg | grep -i lustre | tail -n 50
```

- `findmnt -t lustre` 应显示 `/mnt/mdt`、`/mnt/ost0`、`/mnt/ost1` 三个 lustre 挂载点；
- `lctl dl` 中 `lustre-MDT0000`、`lustre-OST0000`、`lustre-OST0001` 状态为 `UP`；
- `dmesg` 无 Lustre 致命错误（`LBUG`、`ASSERTION`）。任一不符不进入客户端部署。

> **本仓修正（验收顺序）**：targets 容量核对放在客户端成功挂载之后执行，即
> `client-deployment.md` §4 的 `lfs df -h`；服务端阶段只用 `findmnt`、`lctl dl` 与服务日志
> 验收，避免在无客户端挂载时误判。

## 8. 回退与清理（本仓补充）

按「先停业务、后拆文件系统、再恢复系统配置、最后退内核」的逆序执行，每步留回显：

1. **停业务与卸载**：客户端先 `umount /mnt/lustre`（见 client-deployment §5）；服务端
   `umount /mnt/ost0 /mnt/ost1 /mnt/mdt`，确认 `findmnt` 不再出现对应挂载点。
2. **卸载 Lustre RPM**：`yum remove 'lustre*' 'kmod-lustre*'`（先 `rpm -qa | grep -i lustre`
   留清单）；卸载后 `modinfo lustre` 应报未找到。
3. **回退内核**：`grubby --set-default /boot/vmlinuz-<原内核>` 或从 GRUB 选择原内核，重启后
   `uname -r` 确认已恢复；用 `rpm -q kernel-core-<原版本>` 确认旧内核包仍在。确认旧内核可正常
   启动后，再 `rpm -e kernel-core-4.18.0-80.11.2.el8_lustre kernel-modules-4.18.0-80.11.2.el8_lustre
   kernel-modules-extra-4.18.0-80.11.2.el8_lustre kernel-4.18.0-80.11.2.el8_lustre
   kernel-devel-4.18.0-80.11.2.el8_lustre` 移除新内核包；配套包（kernel-headers/kernel-tools）
   按原版本 `yum downgrade` 或 `rpm -Uvh --oldpackage` 恢复。
4. **恢复 SELinux**：若修改前为 `Enforcing`，`cp -a /etc/selinux/config.bak.<日期>
   /etc/selinux/config` 后重启，`getenforce` 应回到 `Enforcing`；未恢复则该节点会长期以
   permissive 运行。
5. **恢复 e2fsprogs（如曾用 `--force` 替换系统库）**：`yum reinstall e2fsprogs e2fsprogs-libs
   libcom_err libss`，执行 `ldconfig`，再用 `rpm -V e2fsprogs libcom_err` 确认文件校验通过。
6. **清理构建物**：`/home/build/kernel/rpmbuild`、`/home/build/lustre-release`（及软链接）、
   `/tmp/rpmbuild-lustre-build-*` 按台账记录清理，删除前确认无其他构建在复用。
7. **破坏性操作二次确认**：`mkfs.lustre --reformat` 覆盖、`yum remove`、`rpm -e` 内核、
   SELinux 恢复重启四项执行前二次确认并写明回退路径；`/dev/sdb*` 一律替换为 by-id。

## 9. 偏差与说明（本仓补充）

### 9.1 版本口径

| 位置 | 原文 | 说明 |
|---|---|---|
| 表 1-2 服务端 | Lustre 服务端 2.14.53 | 与正文 2.13.0、产物 2.13.57 不一致；以源码 commit 与 `make rpms` 产物为准 |
| 表 1-2 客户端 | Lustre 客户端 2.12.7 | 客户端章节使用 2.12.9 源码包并解压 2.12.7 目录，见 client-deployment §6 |
| 页眉 | Lustre 2.13.0 部署指南 | 与正文一致 |

### 9.2 fsname 与示例设备

- 正文「名为 temp 的文件系统」与命令 `--fsname=lustre` 冲突；本文件按命令记录 `lustre`，
  现场全集群（MGS/MDT 与所有 OST）必须统一为同一 fsname，并写入台账。
- `/dev/sdb2`、`/dev/sdb3`、`/dev/sdb4` 为原文示例盘符，禁止直接使用；一律按 §7.1 核准
  后取 `/dev/disk/by-id/...`。

### 9.3 已知命令笔误

- §1.5 原文 `reoot` 按 `reboot` 执行。
- §3.3 `rpmbuild -ba --with firmware ...` 与后续行按原文续行符拼接为同一条命令，复制时注意
  反斜杠与空格。

### 9.4 安装与验收口径偏离（本仓修正）

| 原文步骤 | 原文做法 | 本仓做法与原因 |
|---|---|---|
| §1.4 e2fsprogs | 报错就加 `--force` | 先事务检查（`rpm -Uvh --test`）并按版本/文件冲突/缺依赖分流，避免降级替换系统库 |
| §1.5 SELinux | 直接改 `/etc/selinux/config` | 改前备份并记录 `getenforce`，回退时恢复，避免长期 permissive |
| §2 源码目录 | `cd lustre-release-4e05f3b`，后续却用 `~/lustre-release` | 软链接统一为 `~/lustre-release`，否则复制/配置目标不存在 |
| §4 安装内核 | 一条 `rpm -Uvh` 安装全部包 | 可并存内核包用 `rpm -ivh` 并行安装，单实例配套包分开升级，保证旧内核可回退 |
| §7.3 验收 | 服务端要求 `lfs df -h` 列出 targets | 服务端用 `findmnt`/`lctl dl`/日志验收，targets 容量检查移到客户端挂载后 |
