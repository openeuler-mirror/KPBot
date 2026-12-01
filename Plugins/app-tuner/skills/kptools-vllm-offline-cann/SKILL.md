---
name: kptools-vllm-offline-cann
description: 用动态证据（/proc/PID/maps 加载清单）收敛精简 CANN 离线包：按 soname 搜索的库扁平进 libflat，按路径 dlopen 的 opp 算子保结构，配套工具链与空壳骨架补齐。以用户自己的实际基准验证 RESULT/TPOT 不变。适用于 CANN 9.x 离线包瘦身（实绩 12761MB→1744MB，-86%）。
---

# cann：CANN 精简（libflat 收敛法）

**目标**：只保留一次实际基准运行加载的库（实绩 12761MB→1744MB，-86%），用用户自己的实际基准验证 RESULT/TPOT 不变。
**原则**：
- 动态库看 `/proc/PID/maps`；python 侧 .py（tbe）maps 抓不到，靠实际基准兜底。
- 扁平化只对按 **soname** 搜索的库（进 `libflat`）；按 **路径 dlopen** 的（opp 算子、`_cann_ops_custom/vendors`）必须保目录结构。
- 收敛文件与源树 md5 一致；每阶段用实际基准冒烟。
- `lib64` 与 `libflat` 前缀重叠：`lib64` 的库统一进 `libflat`（soname 搜索），`lib64/`
  目录用相对符号链接指回 `libflat`，避免热库双份落盘。
- 清单对账：`total/libflat/lib64/opp/other` 逐桶计数；未落入任何桶的条目显式告警，
  不静默丢弃。libflat 同名库内容不同时显式失败，不让后 copy 静默覆盖。

## 阶段顺序（与其余离线精简 skill 配套）

离线包瘦身由三个 skill 组成，本 skill 是其中的 CANN 库段：

1. `kptools-vllm-offline-env-src` — 生成 `$B/env_src/...` 与 `$B/cann-9.1.0/.../acl.so`。
2. `kptools-vllm-offline-pyvenv` — Python venv 精简 + finder 重定向。
3. **本 skill** — 采集 maps 清单后收敛主 CANN（`$B/cann-9.3.0/...`）。

> **配套 skill 的获取**：阶段 1/2 的 `kptools-vllm-offline-env-src` 与
> `kptools-vllm-offline-pyvenv` 随同批 PR 合入（同批 PR #551 / #549，与本 PR 同一分支家族），
> 它们**不在本 PR 的仓库树内**；若所在仓库尚未合入，请先检出/合入对应 PR 分支。
>
> `$B` 必须与另外两个 skill 相同。**版本差异属预期**：本 skill 收敛主运行时
> CANN `9.3.0`；`env_src` 只额外取 `9.1.0` 的 pyACL `acl.so`。若现场版本不同，
> 分别覆盖 `C93` / `CANN910`，不要把两者当成同一份安装。

## 输入

| 参数 | 说明 |
|------|------|
| `SRC_CANN` | CANN 源树（活树或 .run 装出），如 `/path/to/cann`（末尾斜杠会被去掉） |
| `B` / `C93` | 目标树 / 精简 CANN 根（`$B/cann-9.3.0/cann-9.3.0`） |
| benchmark.log | 用户实际基准日志，用于判定采集何时结束 |
| `PAT` | 用户实际负载的进程匹配模式（必填，不预设） |

## 脚本

### 1. 采集加载清单 `scripts/capture_maps.sh`（基准运行期间并行执行）

```bash
PAT='<用户实际负载进程匹配模式>' bash scripts/capture_maps.sh /path/to/benchmark.log
```

`PAT` 必填，按用户自己的实际负载进程名填写；`OUT`（输出路径，默认 `/tmp/loaded_libs.txt`）可覆盖。
采集只认启动后 **本轮新增** 的日志（记录起始偏移），复用追加日志不会把上一轮结束标记当结束；
启动时等待负载出现（`MAX_WAIT` 默认 3600s），整个采集另有总上限 `TOTAL_WAIT`（默认 7200s），
负载出现后若迟迟等不到结束标记也会到期以非零码退出，不会永久挂起。结束标记可用
`RESULT_MARKER`（默认 `RESULT:`）覆盖；`pgrep` 会显式排除自身与父 shell，避免 `bash -c`
包装导致 pids 永不为空、退出分支失效。退出码语义：`0` 正常（见到结束标记）；`1` 未采到
任何 `.so` 或等待负载超时；`2` 总时长超上限；`3` **负载已退出但本轮日志未见结束标记**
（清单可能残缺，下游需显式处理，不可当作完整清单）。

> 清单来自 `/proc/PID/maps`，**必然包含 `SRC_CANN` 之外的系统库**（ld-linux/libc/libstdc++）
> 与 venv/torch 库；`stage2_cann.sh` 会把这些归入 `other` 桶（告警但不中止），只拷贝
> `SRC_CANN` 内的库。

### 2. 收敛构建 `scripts/stage2_cann.sh`

```bash
SRC_CANN=/path/to/cann B=/path/to/slim_bundle LIST=/tmp/loaded_libs.txt \
bash scripts/stage2_cann.sh
```

`B` `SRC_CANN` 必填；`C93` `LIST` 可覆盖。`B`/`C93`/`SRC_CANN` 都会被 `realpath -m`
归一化并去尾斜杠，带尾斜杠不会误判越界。

## 验收

- **清单驱动** md5 校验：对清单里每个热库比对 libflat 目标与源树同名文件，全部一致；
  源侧已不存在记 SKIP（版本差异，不误杀），源存在但目标缺失记 MISS、内容不一致记 DIFF，
  MISS/DIFF 均以退出码 1 失败。固定名单已降级为可选抽样 `MD5_SPOT`（默认空，不硬编码）；
  `find CANN -xtype l` 为空。
- 清单项规范化后必须落在 `SRC_CANN` 内且为普通文件，否则直接失败（防 `..` 越界）；
  opp 拷贝目标父目录也校验在包树内。
- 用用户自己的实际基准跑一遍：RESULT PASS、TPOT 与精简前一致。

## 坑

- opp 下 PYTHONPATH 挂的 tbe `.py` maps 抓不到 → 实际基准兜底。
- 扁平化仅限 soname 搜索库；opp、benchmark 的 vendors 必须保结构。
- 上传脚本先 `sed -i 's/\r$//'`、`bash -n`；用 `set -uo pipefail`。
- libflat 扁平化与 CANN .run 安装 vs 活树，均需用实际基准复核 TPOT（热库 md5 应全同）。
