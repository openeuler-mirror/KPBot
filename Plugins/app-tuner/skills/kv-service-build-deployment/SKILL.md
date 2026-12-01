---
name: kv-service-build-deployment
description: >
  KV 双角色服务（kvrocks fork：kvrocks-proxy + kvrocks-datanode）的可复现构建、部署与快照恢复：
  kvrocks 与本地 rocksdb/brpc 联编及构建噪声治理、aarch64/工具链条件化、proxy 与 datanode 两份配置、
  端口与目录规划、CPU/NUMA 绑核、启动顺序与就绪校验、start/stop/status/smoke 契约、
  TCP 与 UDS 连接方式切换、固定数据快照恢复（确认变量/sha256/文件系统/reflink 复验）与常见失败排查。
  用于从源码重建双角色环境、日常启停与验收、换数据快照、排查起不来/连不上/绑核不符/恢复失败；
  不适用压测协议与有效性判定（→ kv-service-test-verification）、采样归因（→ kv-service-hotspot-analysis）、调优决策（→ kv-service-performance-optimization）。
  触发词：kvrocks 构建、kvrocks 部署、kvrocks-proxy、kvrocks-datanode、XBase 部署、brpc 联编、
  rocksdb 联编、NUMA 绑核、membind、UDS、快照恢复、reflink、smoke。
license: MulanPSL-2.0
compatibility: Kvrocks/XBase fork（proxy + datanode 双角色）；aarch64 + openEuler 24.03（oe2403sp2）实测环境；Linux、CMake/GCC、numactl、Bash
metadata:
  skill_type: tool_assisted
  category: deployment
  domain: kv_service
  version: "1.0.0"
---
# KV 双角色服务的构建、部署与快照恢复

## 定位

**一句话定位**：KV 双角色服务的可复现构建、部署与快照恢复。
在单台服务器上从源码构建 kvrocks fork，并以“一个 proxy + 一个 datanode”双进程形态部署：
proxy 与 datanode 各自独立配置、PID、日志与 CPU affinity，proxy 连接本机 datanode，
客户端连 proxy；数据盘整盘 XFS 挂载到独立目录，只承载服务数据。
把“盘准备 → 源码/工具链 → 构建与噪声治理 → 双角色配置 → 启动就绪 → smoke → 受控重启 →
快照恢复 → 脚本沉淀”固化为可复现流程；本 skill 不产出性能结论。
**实测基线**：aarch64 服务器、CPU 32-47（NUMA node 0）、proxy 7666 / datanode 7667、
数据根 `/nosql-data`（XFS，约 1.8 TiB）、XBase 提交 a127f0e…；其他机型只改变核数、split 与目录。

## 何时使用（触发词）

- 从源码重建/首建双角色 kvrocks 环境，或构建产物缺失、需换分支或换依赖重新联编。
- 规划或调整 proxy/datanode 配置、端口、目录、CPU split 与 NUMA 绑核。
- 日常启停、状态核对、smoke 验收、受控重启后持久性确认。
- 在 TCP 与 UDS 两种 proxy→datanode 连接方式之间切换。
- 恢复固定数据快照，或排查快照校验不过、端点未释放。
- 起不来/连不上/绑核不符/端口冲突等部署类故障排查。

## 不适用

- 压测协议、workload 选择与有效性判定（→ `kv-service-test-verification`）：本 skill 只定义 smoke 验收，不定义基线口径、轮次与噪声判定。
- 采样、火焰图、热点归因（→ `kv-service-hotspot-analysis`）；调优决策与参数收益（→ `kv-service-performance-optimization`）。
- RocksDB jar / YCSB distribution 单实例部署 → `app-tuner/storage` 的 `rocksdb-deploy-baseline`；
  本 skill 的对象是双角色服务，不是单实例基准环境。
- OS/BIOS/网络/编译指令集专项调优 → 对应 os、bios、network、compiler 类相邻 skill；
  本 skill 只做部署所需的只读环境判据。

## 变量约定

示例值为脱敏占位（真实环境路径见素材），执行前按目标环境改写；正文统一引用变量。

| 变量 | 含义 | 示例 |
| --- | --- | --- |
| `${BENCH_ROOT}` | 本次 benchmark 工作目录（配置/运行/日志/脚本） | `/data/bench/xbase-benchmark` |
| `${XBASE_DIR}` / `${YCSB_DIR}` | XBase、YCSB 工作副本 | `/opt/src/XBase`、`/opt/src/YCSB` |
| `${SIBLING_ROCKSDB}` / `${SIBLING_BRPC}` | 与 `${XBASE_DIR}` 同级的本地 rocksdb/brpc 源码 | `/opt/src/rocksdb`、`/opt/src/brpc` |
| `${DATA_MOUNT}` | 独立数据盘挂载点 | `/nosql-data` |
| `${PROXY_PORT}` / `${DATANODE_PORT}` | proxy 客户端端口、datanode 服务端口 | `7666` / `7667` |
| `${XBASE_CPUS}` / `${PROXY_CPUS}` / `${DATANODE_CPUS}` | 双角色可用 CPU 总范围与两角色切分 | `32-47` / `32-37` / `38-47` |
| `${NOFILE_LIMIT}` | 启动前 nofile 软限下限 | `65536` |
| `${BUILD_JOBS}` | 构建并行度（未设置时取 nproc，上限 32） | `32` |
| `${CONFIRM_STAGE2_RESTORE}` | 快照恢复确认变量，值必须等于目标数据目录 | 目标目录全路径 |
| `${SNAPSHOT_SHA256}` | 快照元数据指纹（按数据集取值，见 references） | 见快照恢复章节常量 |

## 输入

- 固定提交的源码：XBase、RocksDB、YCSB 三个仓库（实测固定 SHA 见门禁表）。
- 独立数据盘（整盘可用、可格式化、XFS）与已挂载的数据根目录。
- 工具链：CMake/GCC、Maven + JDK（YCSB）、Bash、numactl。
- 两份配置模板与其角色键覆盖值；数据快照目录及其元数据指纹。
- 目标 CPU split、端口、目录规划；环境基线（`uname -r`、`lscpu`、`numactl -H`）。

## 流程

### 1. 数据盘与环境预检

- 目标盘最终只读预检：`lsblk -o NAME,SIZE,TYPE,PTTYPE,FSTYPE,UUID,MOUNTPOINTS`、`wipefs -n`、`blkid`、
  `findmnt -rn -S`、`pvs --noheadings -o pv_name`、`swapon --show` 均须表明该盘“无签名、无分区、无挂载、无 LVM/RAID/swap”才可格式化。
- `mkfs.xfs -f` 后校验输出含 `ftype=1`；备份 `/etc/fstab` 原文，只追加一行
  `UUID=<实际UUID> <挂载点> xfs defaults,noatime,nofail 0 0`，UUID 只出现一次。
- 挂载后校验 source 与类型、`xfs_info`、容量（实测约 1.8 TiB）与可写测试；格式化不进日常脚本。
- 运行前确认 benchmark/XBase/brpc/YCSB 仓库 clean，且 `${XBASE_CPUS}` 上无 >10% 的外部负载。

### 2. 源码与工具链门禁

- 三个仓库用 bare repository + 普通工作副本固定 SHA；XBase 与 RocksDB 必须同级目录（供构建脚本回指）。
- 记录 `gcc --version`、`cmake --version`、`java -version`、`mvn -version`（实测 GCC 12.3.1、CMake 3.27.9、
  Maven 3.6.3）；同一次 YCSB 构建与运行必须使用同一 Java。
- 判定：三仓 `rev-parse HEAD` 与门禁表一致、`status` 为空、origin 指向本地 bare 仓库，否则停止。

### 3. 构建与噪声治理

- 只走 `build.sh`：并行度取 `${BUILD_JOBS}`，未设置时 `nproc` 且上限 32；默认保留 `build/` 与
  `third_party/`，只有 `CLEAN_BUILD=1` / `CLEAN_THIRD_PARTY=1` 才删除。
- 联编本地依赖：`-D FETCHCONTENT_SOURCE_DIR_ROCKSDB=../../rocksdb`、`-D BRPC_SOURCE_DIR_OVERRIDE=../../brpc`；
  构建链必须指向同级源码，不得落到系统安装的 rocksdb/brpc。
- 三处噪声根因修完才算闭环：项目自有 `-Werror=maybe-uninitialized`（`quote` 值初始化）；
  受管依赖头文件标 `SYSTEM`；已生成依赖（jemalloc `Makefile` 存在）不重跑 configure，
  并默认保留 `build/`、`third_party/`。GCC 专属告警抑制要带条件，换 clang 不应生效。
- 复测门禁：四个产物 `kvrocks-proxy`、`kvrocks-datanode`、`kvrocks-all`、`kvrocks2redis` 存在、
  动态库可解析、`--version` 返回提交信息；告警数量与修前对比并记录。
- 构建出 `kvrocks-all` 不等于要运行它：本部署形态明确不运行 `kvrocks-all`。

### 4. 双角色配置

- 由同一份 `kvrocks.conf` 复制两份，按角色精确覆盖键；同名活动键只允许出现一次。
- proxy：`bind`、`port ${PROXY_PORT}`、`workers`、`storage-backend-addrs 127.0.0.1:${DATANODE_PORT}`、
  `proxy-brpc-num-threads`；datanode：`bind`、`port ${DATANODE_PORT}`、`dir`（数据目录）、
  `datanode-brpc-num-threads`、`core-threads`。两份都需 `daemonize no`、独立 `log-dir`、`pidfile`、`dir`。
- 硬约束：proxy 模式必须有 `storage-backend-addrs`；`proxy-brpc-num-threads`/`datanode-brpc-num-threads`
  只能为 0 或 ≥4；`workers` 取值 1-256。
- 已知遗留：角色专属键会同时留在另一份文件里（模板拷贝产物），不生效但会误导读者；
  每次启动前用 `grep -c '^<key> '` 校验活动值唯一，并把本轮实际配置复制到运行目录留档。

### 5. 启动与就绪

- 顺序固定：先 datanode、后 proxy；停止顺序相反。启动前用 `ss` 确认 `${PROXY_PORT}`、
  `${DATANODE_PORT}`（或 UDS 路径）均空闲。
- 绑核：`numactl --physcpubind=${DATANODE_CPUS} --membind=0` / `--physcpubind=${PROXY_CPUS}`，
  两角色 CPU 不重叠、内存绑定 node 0。
- 就绪必须同时满足 6 条：pidfile 非空、PID 存活、`/proc/<pid>/exe` 等于预期二进制（`(deleted)` 判否）、
  `Cpus_allowed_list` 精确等于规划范围、`numa_maps` 全部 `bind:0`、端点由该 PID 监听；
  等待窗口 30 次 × 1 秒，任一不满足即失败停手。nofile 软限低于 `${NOFILE_LIMIT}` 时先提升。

### 6. smoke 与受控重启

- RESP smoke 至少断言 `PING→PONG`、`SET→OK`、`GET→value`、`DEL→1`，并写入一个持久键。
- YCSB smoke（redis binding）三连：load、workloada、workloadc，`recordcount=1000`、
  `operationcount=1000`、`threadcount=16`，要求 exit 0 且 return=ERROR 为 0；结果只作 smoke，不进性能基线。
- 受控停止：读 PID、核对 `/proc/<pid>/exe` 后发 SIGTERM，30 秒不退即停手上报，不自动 SIGKILL；
  重启后读持久键应返回预期值。

### 7. 快照恢复

- 前置五判据：`CONFIRM_STAGE2_RESTORE` 等于目标目录、目标与快照 `readlink -f` 后等于自身
  （拒绝符号链接）、两侧 `db/` 存在、`${DATA_MOUNT}` 文件系统为 xfs、目标与快照 canonical 后不相交
  （不相同也不互为父子目录，快照不得位于目标内）。
- 指纹口径：对 `db/` 顶层文件的“文件名 + 大小”排序后取 sha256（元数据指纹，不覆盖内容）；
  与数据集常量不符即停止，不覆盖目标。
- 停进程（proxy→datanode）并等待退出（脚本未二次断言，需人工确认），再确认 `${PROXY_PORT}` 与 datanode endpoint（含 UDS 路径）已释放。
- 恢复顺序：先在同一文件系统准备新副本 `<目标>.restore-<时间戳>`，`cp -a --reflink=always <快照>/. <临时目录>/`
  并在临时目录复算指纹；通过后停服（proxy→datanode），显式确认两个 PID 已不存在（`kill -0 <pid>` 非零）
  且 `${PROXY_PORT}` 与 datanode endpoint 已释放；把目标顶层改名为 `<目标>.bak-<时间戳>` 保留旧数据，
  再把临时目录改名为目标目录；复算目标指纹等于预期后启动（datanode→proxy）并跑 smoke，备份保留到
  验收通过。禁止先清空目标再复制，也不要把“通过后才停服”写成流程。

### 8. 脚本与留档

- 沉淀 `start/stop/status/smoke-ycsb/collect-env` 五个职责单一的脚本；统一 `set -euo pipefail`，
  `bash -n` 全过，静态扫描不得出现 `pkill`、`killall`、`rm -rf`、`mkfs`、`wipefs`。
- 留档：构建日志、两份配置、PID/affinity/端点证据、smoke 日志、快照指纹、工具链版本与四个 SHA（XBase/RocksDB/YCSB/brpc）；
  任一条验收未满足即标记未通过，不得只写“成功”。

## 门禁 checklist

| 门禁 | 检查 | 通过标准 |
| --- | --- | --- |
| 数据盘 | `findmnt -no FSTYPE ${DATA_MOUNT}`；格式化时看 `mkfs.xfs` 输出 | 挂载类型 `xfs`，格式化输出含 `ftype=1` |
| 源码身份 | 三仓 `rev-parse HEAD` | XBase `a127f0e366eb92508df30554346d485cd1d422b7`、RocksDB `eb40367f48bf72ba66b6aff1b25edf755d9f0189`、YCSB `19e885f7cb780fdded0547853f7810a150554caf` |
| 构建产物 | `test -x ${XBASE_DIR}/build/kvrocks-proxy` 等 | proxy/datanode/all/kvrocks2redis 四个可执行，`--version` 有提交信息 |
| 配置唯一 | `grep -c '^<key> ' <conf>` | 每个同名活动键计数为 1；proxy 的 `storage-backend-addrs` 非空 |
| 端口空闲 | `ss -H -ltn "sport = :7666"` 等 | 无输出（UDS 用 `ss -H -xln` 查路径） |
| 就绪 | `${BENCH_ROOT}/scripts/status-xbase.sh`（部署侧辅助脚本，随 `${BENCH_ROOT}` 提供，不在本 skill 内） | 6 条就绪判据全过，exit 0 |
| smoke | RESP 五项 + 三个 YCSB 命令 | 全 PASS，return=ERROR 为 0 |
| 快照 | 恢复后重新计算指纹 | 等于数据集常量，端点全释放 |

## 产物与输出契约

- **构建**：工具链版本、三仓 SHA、构建命令与并行度、告警计数对比、四个产物及其 `--version`。
- **部署**：两份配置（含本轮覆盖值与副本路径）、端口/目录/CPU split/NUMA 绑核、PID 与端点证据、nofile。
- **验收**：RESP smoke 明细、YCSB 三连日志路径、受控重启后的持久键结果。
- **快照**：数据集、目标目录、预期与实际指纹、释放的端点、恢复耗时与后续 smoke 结果。
- **失败**：失败阶段、观测值 vs 期望值、已回滚/未回滚、下一步确认项。

## 证据边界与限制

- 实测环境为单机 aarch64、整盘 XFS、`${XBASE_CPUS}=32-47`、一 proxy 一 datanode；其他机器只改核数与 split，
  结论不得当通用规格。
- 素材未记录 aarch64 专属编译开关（`-march`/`-mtune`/LSE 等），构建脚本也未显式传；不得凭空补参数，
  指令集优化属 compiler 类 skill（待验证）。
- `bind unix:` 的解析实现不在本 skill 素材内（配置层另有 `unixsocket` 键）；切换后必须以实际监听端点验证，
  不能只看配置行。
- 快照指纹只覆盖 `db/` 顶层文件的名字与大小，不保证内容一致；内容级校验与压测有效性不在本 skill。
- 素材脚本是 source 型库文件（非独立 CLI），本 skill 只给契约与判据，不复制脚本；需要脚本时按契约重写并自检。

## 参考

| 文件 | 何时读 |
| --- | --- |
| `references/build-and-artifacts.md` | 源码/工具链固定、构建开关、三处噪声根因、产物与构建失败排查 |
| `references/deploy-and-runtime.md` | 双角色配置键、端口目录规划、绑核与就绪判据、启停/状态契约、TCP/UDS 切换、smoke |
| `references/snapshot-and-failure-modes.md` | 快照恢复前置/指纹/端点释放/reflink 复验，以及构建链、端口、绑核、快照四类失败的排查顺序 |
| 相邻 skill | `app-tuner/storage` 的 `rocksdb-deploy-baseline`（单实例 RocksDB/YCSB 环境）；同域 `kv-service-test-verification` / `kv-service-hotspot-analysis` / `kv-service-performance-optimization` |
