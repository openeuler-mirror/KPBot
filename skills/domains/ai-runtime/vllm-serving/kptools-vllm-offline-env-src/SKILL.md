---
name: kptools-vllm-offline-env-src
description: 精简 baseline 离线包中的 env_src 与配套小件：拷 editable 源码（去 .git/tests）、只留 pyACL 的 acl.so、model 只留元数据、root_cache 只留命中 key。适用于为无 NPU 仿真基准制作瘦身离线包时收敛源码与小件。
---

# env_src：源码与小件精简

**目标**：收敛 env_src 及配套小件，显著缩减体积，基准结果不变。
**原则**：editable 源码只留运行必需；运行期按路径 dlopen 的产物不可删；缓存以一次成功运行后的 `$TRITON_CACHE` 为准。

## 阶段顺序（与其余离线精简 skill 配套）

离线包瘦身由三个 skill 组成。**下列 1→2→3 是依赖/执行序，与脚本文件名 `stageN`
的编号无关，请勿按 stage 数字直接执行**：

| 执行序 | skill | 脚本 |
|---|---|---|
| 1 | **本 skill** — 生成 `$B/env_src/{vllm,vllm-ascend}` 与 `$B/cann-9.1.0/.../acl.so`（pyvenv 的 finder 会指向这里，必须先跑） | `stage3_misc.sh` |
| 2 | `kptools-vllm-offline-pyvenv` — Python venv 精简 + finder 重定向 | `stage1_env.sh` |
| 3 | `kptools-vllm-offline-cann` — 主 CANN（`9.3.0`）库收敛 | `stage2_cann.sh` |

> **配套 skill 的获取**：阶段 2 的 `kptools-vllm-offline-pyvenv` 与阶段 3 的
> `kptools-vllm-offline-cann` 随同批 PR 合入（同批 PR #549 / #550，与本 PR 同一分支家族），
> 它们**不在本 PR 的仓库树内**；若所在仓库尚未合入，请先检出/合入对应 PR 分支再串联执行。
>
> `$B` 三者必须相同。本 skill 产出的布局契约（供后续 skill 消费）：`$B/env_src/vllm`、
> `$B/env_src/vllm-ascend` 为源码仓库根（其下才是同名的 `vllm/`、`vllm_ascend/` 包目录），
> `$B/cann-9.1.0/cann-9.1.0/python/site-packages/acl.so`，`$B/root_cache/triton`。本 skill 只取 `9.1.0` 的 pyACL `acl.so`，与 cann skill 收敛的
> 主运行时 `9.3.0` **不是同一份安装**；现场版本不同则分别覆盖 `CANN910` / `C93`。

## 输入

| 参数 | 说明 |
|------|------|
| `B` | 目标树，如 `/path/to/slim_bundle` |
| `VLLM_SRC` / `VLLM_ASC_SRC` | vllm / vllm-ascend editable 源码树 |
| `CANN910` | CANN 9.1.0 完整安装（仅取 acl.so；与 cann skill 的 9.3.0 不同） |
| `TRITON_CACHE` | 一次成功运行后的 triton 缓存目录（必填） |
| `MODEL_SRC` | 模型原位置（仅按元数据加载，不要权重） |

## 脚本

`scripts/stage3_misc.sh`（参数化，全部可用环境变量覆盖，默认值见脚本头部）：

```bash
B=/path/to/slim_bundle \
VLLM_SRC=/path/to/vllm \
VLLM_ASC_SRC=/path/to/vllm-ascend \
CANN910=/path/to/cann-9.1.0 \
TRITON_CACHE=/path/to/.triton \
MODEL_SRC=/path/to/model \
bash scripts/stage3_misc.sh
```

必填：`B` `TRITON_CACHE` `MODEL_SRC`；其余默认值见脚本头部。脚本会先校验
`VLLM_SRC`/`VLLM_ASC_SRC`/`acl.so`/`TRITON_CACHE`/`MODEL_SRC` 是否存在，缺失即 FATAL。
复用 `$B` 时 env_src 用 `--delete --delete-excluded` 清理源树已删除的旧模块（首次会在
`$B/env_src/.kptools-env-src-managed` 打标记；`vllm` 与 `vllm-ascend` **任一无标记的非空目录**
都拒绝清理，任一为软链接也拒绝；env_src 本身越出目标树同样拒绝）；model 用 `rsync -aL`
解引用缓存快照软链接并校验目标无断链；`root_cache/triton` 若是软链接或越出目标树则拒绝同步。

## 验收（脚本内程序化判定，任一失败即 exit 1）

- env_src 无 `.git`/`tests` 残留；`_cann_ops_custom` 的 so 数量与源树一致（不写死实绩值）。
- root_cache 条目数与源 `TRITON_CACHE/cache` 一致（脚本对照计数，不一致失败）。
- 目标树 `acl.so` 存在；rsync/cp 任一步失败立即退出，不打印 STAGE3_DONE。
- 冒烟基准通过（PASS），关键指标与精简前一致。

## 不可删 & 坑

- 不可删：`env_src/vllm-ascend/.../_cann_ops_custom`（全部 so）、`cann-9.1.0/.../acl.so`。
- `set -uo pipefail`，可失败步骤 `{ ...; } || true`；脚本上传先去 CRLF、`bash -n`。
- 共享机：杀进程前 `pgrep -af` 确认，模式写 `<APP_PROC_PATTERN>`，绝不宽匹配 pkill。
