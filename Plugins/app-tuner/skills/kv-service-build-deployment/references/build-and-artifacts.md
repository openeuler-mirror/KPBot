# 构建与产物：源码固定、本地联编、构建噪声治理

本文件回答“源码与工具链如何固定、构建开关怎么用、三处构建噪声的根因与修法、
产物怎么验、构建链错库怎么查”。所有数值来自实测记录，条件为 aarch64 服务器 +
CPU 32-47 + 单独数据盘；换机器只改核数与目录。

## 1. 源码固定与目录布局

- `XBase`、`RocksDB`、`YCSB` 用 bare repository + 普通工作副本，origin 指向本机 bare 仓库，工作区必须 clean；
  `brpc` 用本地工作副本（构建经 `BRPC_SOURCE_DIR_OVERRIDE` 直接引用），同样必须记录并核对 HEAD。
- 实测固定提交（stage1 bring-up）：XBase `a127f0e366eb92508df30554346d485cd1d422b7`、
  RocksDB `eb40367f48bf72ba66b6aff1b25edf755d9f0189`、YCSB `19e885f7cb780fdded0547853f7810a150554caf`。
- **XBase 与 RocksDB 必须同级目录**，brpc 源码也在同级：构建脚本用相对路径回指本地依赖
  （`../../rocksdb`、`../../brpc`）。工作副本挪位或只拷 XBase 一个目录，联编就会落空。
- 判定：XBase/RocksDB/YCSB/brpc 的 `git rev-parse HEAD` 与记录完全一致、`git status --porcelain=v1` 为空
  （不能用 `git status --short --branch` 的空输出判定：干净仓库也会输出 `##` 行）、
  origin 指向本地 bare 仓库；任一不符就停止，不带着错误的源码身份构建。
- brpc 工作副本必须记录 `git rev-parse HEAD` 并随构建日志留档；同一轮基线/候选要求 brpc 提交一致。

## 2. 工具链条件化

| 项 | 实测值 | 处理 |
| --- | --- | --- |
| GCC | 12.3.1 | 记录版本；GCC 专属告警抑制带编译器条件 |
| CMake | 3.27.9 | 记录版本；构建缓存与开关随版本核对 |
| Maven | 3.6.3 | 记录版本；记录 Maven 实际使用的 Java |
| JDK（YCSB） | `java-1.8.0-openjdk-1.8.0.462.b08-4.oe2403sp2.aarch64` | 构建与运行必须同一 Java，不能构建用一版、运行换一版 |

- **启用 C 语言**：C 依赖（如 C 写的三方库）需要有效的 `CMAKE_C_COMPILER`；项目若只声明 C++，
  C 依赖的配置阶段就没有可用编译器。这是构建配置项，不是源码改动。
- **GCC 专属告警抑制**：已确认的 2 条 libevent 告警只出现在 GCC（`event_core_static`）。
  抑制必须与编译器条件绑定；换 clang 或升级 GCC 后要重新确认，不要把抑制无条件复制。
- **aarch64**：素材只证明运行环境是 aarch64（JVM 安装路径带 `aarch64`、平台包名 `oe2403sp2`），
  **未记录任何 aarch64 专属编译开关**（`-march`/`-mtune`/LSE 等），构建脚本也没有显式传。
  因此本流程按工具链默认目标构建；要加指令集优化，必须单独 A/B 并记录参数，属 compiler 类 skill。
- **并行度**：`BUILD_JOBS` 未设置时取 `nproc`，且**上限 32**；同时作为 `BRPC_BUILD_JOBS` 传给
  brpc 构建。只有显式设置 `BUILD_JOBS` 才能超过 32；提高前先评估内存与负载，不把上限当性能结论。

## 3. 构建开关与增量策略

`build.sh` 的开关语义（实测量级，非建议值）：

| 变量/参数 | 默认 | 作用 |
| --- | --- | --- |
| `BUILD_JOBS` | 空 → `min(nproc, 32)` | 主构建与 brpc 构建并行度 |
| `CLEAN_BUILD=1` | 不设置（保留 `build/`） | 删除 `build/` 后重建 |
| `CLEAN_THIRD_PARTY=1` | 不设置（保留 `third_party/`） | 删除 `third_party/` 后重建 |
| `-D CMAKE_WARN_DEPRECATED=OFF` | 固定传入 | 关闭固定版本第三方项目产生的 CMake deprecation 噪声 |
| `-D FETCHCONTENT_SOURCE_DIR_ROCKSDB=../../rocksdb` | 固定传入 | RocksDB 用本地源码，不拉网络、不用系统库 |
| `-D BRPC_SOURCE_DIR_OVERRIDE=../../brpc` | 固定传入 | brpc 用本地源码 |
| `BRPC_BUILD_JOBS` | 跟随 `BUILD_JOBS` | brpc 子构建并行度 |

默认保留 `build/` 与 `third_party/` 是核心取舍：日常构建不应每次重编依赖工具链，
清理必须是**显式**动作（`CLEAN_BUILD=1` / `CLEAN_THIRD_PARTY=1`）。
判断是否该清理：改了 CMake 依赖参数、挪了源码目录、或旧缓存指向错误路径时才清，清完重新记录产物身份。

## 4. 三处构建噪声根因与修法

| 根因 | 表现 | 修法 | 验证 |
| --- | --- | --- | --- |
| 项目自有代码告警 | `-Werror=maybe-uninitialized` 在 `src/config/config_util.cc` 的 `quote` 上失败 | `quote` 值初始化，不改解析行为 | 该告警编译通过 + `tests/cppunit/config_test.cc` 通过 |
| 受管依赖头文件未标 SYSTEM | 三方库头文件告警混入项目告警 | brpc/gflags/protobuf/leveldb 的 include 标 `SYSTEM`；同时启用 C 语言 | 重建后告警只剩项目自有项 |
| 依赖每次重跑 configure | 每次构建都重跑 jemalloc configure，`build/`、`third_party/` 被反复清掉 | jemalloc 生成 `Makefile` 存在则跳过 configure；默认保留两个目录，仅 `CLEAN_*=1` 删除 | 增量构建时间与步骤可复现 |

闭环判据：**一次服务器重建 + 告警计数与修前对比 + 四个产物直检**。只改代码不重建、
或只看局部编译不数告警，都不算闭环。

## 5. 产物清单与验证

| 产物 | 本流程用途 |
| --- | --- |
| `build/kvrocks-proxy` | 部署中的 proxy 角色二进制 |
| `build/kvrocks-datanode` | 部署中的 datanode 角色二进制 |
| `build/kvrocks-all` | 构建产物之一；**本流程不运行**（all-in-one 有额外约束：`port` 与 `datanode-port` 必须不同、`proxy-brpc-num-threads` 与 `datanode-brpc-num-threads` 必须相等） |
| `build/kvrocks2redis` | 构建产物之一；部署流程不使用 |

验证顺序：

1. `test -x "${XBASE_DIR}/build/kvrocks-proxy"` 等四个产物存在且可执行。
2. `${XBASE_DIR}/build/kvrocks-proxy --version`、`.../kvrocks-datanode --version` 返回提交信息。
3. `ldd` 检查动态库可解析，确认没有链接到系统安装的 rocksdb/brpc。
4. 构建日志完整留档：`logs/build-xbase.log`、`logs/build-ycsb.log`。
5. YCSB：`mvn -pl site.ycsb:redis-binding -am clean package -DskipTests` 出 `BUILD SUCCESS`，
   `./bin/ycsb.sh load redis -h` 能加载 redis binding。

## 6. 构建链错库排查

“构建链错库”指产物用了系统安装的 rocksdb/brpc 或旧缓存里的依赖，而不是同级本地源码。
排查顺序（从身份到链接，不要一上来重装依赖）：

1. 三仓 `rev-parse HEAD` 是否等于固定 SHA；工作区是否 clean、目录是否被挪动。
2. `build.sh` 是否仍传 `FETCHCONTENT_SOURCE_DIR_ROCKSDB` 与 `BRPC_SOURCE_DIR_OVERRIDE`，
   相对路径是否指向存在的同级目录。
3. `build/` 是否残留旧配置缓存；先 `CLEAN_BUILD=1` 重建再复测，不要手改 CMakeCache。
4. 用 `ldd` 核对产物依赖来源；`--version` 是否出现预期提交信息。
5. 缺编译器类失败（C 依赖无有效 `CMAKE_C_COMPILER`）补“启用 C 语言”，不要给 C 依赖硬塞 C++ 编译器。
6. YCSB 构建或加载失败先查 Maven 实际 Java 与运行 Java 是否同一版本。

## 7. 输出要求

构建阶段回答必须给出：工具链版本、三仓 SHA、构建命令与并行度、三处噪声的修法、
告警计数对比、四个产物清单与 `--version` 结果、构建日志路径。
未重建验证或未数告警的“已修复”一律写成未闭环。
