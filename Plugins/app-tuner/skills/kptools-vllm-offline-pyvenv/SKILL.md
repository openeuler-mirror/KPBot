---
name: kptools-vllm-offline-pyvenv
description: 离线精简 Python 运行环境（conda env → 免 conda 的 conda-pack venv），按真实运行证据删整包、裁剪包内文件、重定向 editable finder，保留 TPOT 不变。适用于为无 NPU 仿真基准制作瘦身离线包时对 Python 环境做收敛。
---

# pyvenv：Python 环境精简

**目标**：把母 conda 环境（实绩 8765MB）压成便携 venv（实绩 1697MB，-81%），且基准 RESULT/TPOT 不变。
**原则**：删什么看基准 import 闭包 + 删后冒烟；不删包自身 dist-info（个别库运行时查 importlib.metadata）。

## 阶段顺序（与其余离线精简 skill 配套）

离线包瘦身由三个 skill 组成。**下列 1→2→3 是依赖/执行序，与脚本文件名 `stageN`
的编号无关，请勿按 stage 数字直接执行**：

| 执行序 | skill | 脚本 |
|---|---|---|
| 1 | `kptools-vllm-offline-env-src` — 生成 `$B/env_src/{vllm,vllm-ascend}` 等源码/小件（**必须先于本 skill 的冒烟**，否则 finder 指向空目录） | `stage3_misc.sh` |
| 2 | **本 skill** — Python venv 精简 + finder 重定向到 `$B/env_src/...` | `stage1_env.sh` |
| 3 | `kptools-vllm-offline-cann` — CANN 库收敛（依赖实际基准运行） | `stage2_cann.sh` |

> **配套 skill 的获取**：阶段 1 的 `kptools-vllm-offline-env-src` 与阶段 3 的
> `kptools-vllm-offline-cann` 随同批 PR 合入（同批 PR #551 / #550，与本 PR 同一分支家族）；
> 它们**不在本 PR 的仓库树内**。若所在仓库尚未合入，请先合入/检出对应 PR 分支，
> 再执行本 skill；本 skill 缺少 env_src 时会直接 FATAL（不再静默 WARN 跳过）。
>
> 三者的 `$B` 必须是同一个目标树。本 skill 的 finder 重定向会把源路径改写成
> `$B/env_src/...`，因此冒烟前要确保 env_src 段已产出对应目录。

## 输入

| 参数 | 说明 |
|------|------|
| `B` | 目标树（固定绝对路径，包内路径写死），如 `/path/to/slim_bundle` |
| `M` | 母 conda 环境，如 `/path/to/conda/env`（Python 3.12） |
| `VLLM_SRC` / `VLLM_ASC_SRC` | editable 源码树，用于 finder 重定向 |
| `APP_PROC_PATTERN` | 可选；在跑基准的进程匹配模式，未设则跳过检查并告警 |

## 步骤

1. **前置**：确认无基准在跑（设 `APP_PROC_PATTERN` 后由脚本 `pgrep`；未设则跳过并告警），母环境 python 可用。
2. **conda-pack 化**：需 **conda-pack >= 0.7**。母环境含 vllm/vllm-ascend 的 editable 安装，
   必须用 `conda pack -p <M 路径> --ignore-editable-packages`，否则默认会因 editable 包直接失败。
   先打到独立临时归档并解包到 `$B/venv.new.<pid>`，把旧 `$B/venv` 备份为 `$B/venv.prev.<pid>`，
   **将新目录移动到最终位置 `$B/venv` 之后**再执行 `conda-unpack`（前缀按自身所在目录推导，
   必须在最终位置执行）与 python 校验；旧环境保留到 STAGE1_DONE 以便回滚，**任一步失败（含 finder
   校验/泄漏检查/前缀错位）由 EXIT trap 统一回滚并清理 `venv.prev.<pid>`**，不留半成品或全量母环境备份。
   finder 改写后校验两份映射指向 `$B/env_src`；env_src 已生成时再做一次真实门禁 import：
   **不带 PYTHONPATH**（避免绕过 .pth finder）且校验 `__file__` 落在 `$B/env_src` 下；
   `ImportError` 判 FATAL，无 CANN 的 `torch_npu` RuntimeError 判 WARN，其余异常/非 0 退出判 FATAL。
3. **删整包**：不在 import 闭包内的整包连同 `*.dist-info`（实绩删 pip/cmake/llvmlite/numba/nvidia/openai/... 共 8 类）；换环境须重新生成闭包清单、逐批删+冒烟，不要照抄。`PYVER`（仅 X.Y）与 `DROP_PKGS`（仅 `[A-Za-z0-9_.+-]`）在拼进 `rm -rf` 前做白名单校验，拒绝 `../` 越界删除。
4. **包内裁剪**：删 `tests/`、`cmake/`、非 torch/torch_npu 的 `*.a`；torch 文件数实绩 18149→13813。
5. **finder 重定向**：两个 finder 都要改，源路径统一替换为包内 env_src：
   - `sed -i "s|$VLLM_ASC_SRC|$B/env_src/vllm-ascend|g" $SP/__editable___vllm_ascend_*_finder.py`
   - `sed -i "s|$VLLM_SRC|$B/env_src/vllm|g" $SP/__editable___vllm_*_empty_finder.py`
6. **泄漏终检**：grep editable/pth 是否残留外部绝对路径，并检查 `$B/venv/bin/` 的 shebang
   与 `$B/venv/conda-meta/*.json` 是否仍含 `venv.new./venv.prev.` 或母环境前缀（conda-unpack
   顺序错位会被此检查拦下），应无输出；grep 退出码 2（文件不可读）与无匹配 1 分开处理，
   前者直接失败，避免“没检查也报无泄漏”。

## 脚本

`scripts/stage1_env.sh`（参数化，全部可用环境变量覆盖，默认值见脚本头部）：

```bash
B=/path/to/slim_bundle \
M=/path/to/conda/env \
VLLM_SRC=/path/to/vllm \
VLLM_ASC_SRC=/path/to/vllm-ascend \
APP_PROC_PATTERN='<你的基准进程匹配模式>' \
bash scripts/stage1_env.sh
```

必填：`B`。可覆盖变量：`M` `VLLM_SRC` `VLLM_ASC_SRC` `PYVER`（默认 3.12）`DROP_PKGS`（空格分隔的整包清单）`APP_PROC_PATTERN`。

## 验收

- `grep -m1 'MAPPING: dict' __editable__*finder.py`：两个均指 `$B/env_src/...`。
- 泄漏 grep 无输出（脚本对 grep 错误单独失败，不打印假“无泄漏”）。
- 删后冒烟基准 RESULT PASS、TPOT 与精简前一致。

## 坑

- 裸测 `import vllm`（无 CANN 环境）报 `torch_npu` RuntimeError 属预期，以 MAPPING grep 为准。
- 别删保留包的 dist-info。
- 可选再省：删 `__pycache__`（删前冒烟）。
- 脚本上传后先 `sed -i 's/\r$//'`、`bash -n` 再跑；用 `set -uo pipefail`，可失败步骤 `{ ...; } || true`。
