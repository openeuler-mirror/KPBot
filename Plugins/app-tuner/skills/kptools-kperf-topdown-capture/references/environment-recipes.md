# 环境与部署配方

## 前提

- **平台**：aarch64 / Kunpeng 920G（TopDown L1 raw 事件集为 `r0011/r0008/r1f21/r001b`）。
- **libkperf**：使用 openEuler libkperf（<https://atomgit.com/openeuler/libkperf>），
  目标 python 环境可 `import kperf`（COUNTING 模式，`PmuAttr`，可选 `EvtAttr`
  分组 API；老库无 `EvtAttr` 也能跑）。安装/编译见该项目 README。
- **vLLM / vLLM-Ascend**：源码可编辑安装（editable install）。探针随源码树走。

## 环境参数（需用户提供，勿写死）

以下路径/参数因机器、安装方式、模型不同而不同，**必须向用户确认后再执行**，
不要套用任何示例值：

| 参数 | 说明 | 如何获得（向用户确认或现场探测） |
|------|------|----------------------------------|
| `VLLM_ASCEND_WORKER_DIR` | vLLM-Ascend **实际加载**的 `vllm_ascend/worker/` 目录 | `python -c "import vllm_ascend.worker.model_runner_v1 as m; print(m.__file__)"`（在 vllm 运行的同一 python 环境执行），取其所在目录 |
| `VLLM_DIR` | vLLM **实际加载**的源码根（如需要改 vllm 侧代码） | `python -c "import vllm,os; print(os.path.dirname(vllm.__file__))"` |
| `VLLM_PYTHON` | 运行 vLLM 且可 `import kperf` 的 python 解释器 | 向用户确认；`which python` / conda env 路径 |
| `MODEL_DIR` | 被测模型目录 | 向用户确认 |
| 服务 host/port | vLLM 服务地址 | 向用户确认 |
| `max_num_seqs` (mc) | 稳态满批 decode 并发 | 启动参数；决定 `DECODE_TOK` |

> **editable install 陷阱**：editable 安装时实际加载的源码树可能不是
> site-packages 里的副本。始终用上面 `__file__` 探测拿到真实路径再部署，
> 绝不要把文件写死到 site-packages。

## 部署

1. 只推两个文件到上面探测到的 `VLLM_ASCEND_WORKER_DIR`（vllm **实际加载**的
   源码树）：
   - `scripts/kperf_topdown.py` → `$VLLM_ASCEND_WORKER_DIR/kperf_topdown.py`
   - `scripts/kperf_topdown_decode16.py` → `$VLLM_ASCEND_WORKER_DIR/kperf_topdown_decode16.py`

   > 千万不要推 site-packages 里的树（editable install 陷阱，改了不生效）。
2. `model_runner_v1.py`（同目录）的 5 处插桩是**持久改动**，随源码树走（见
   [architecture.md](architecture.md) §5）。

## 回滚/卸载

部署是**持久改写**第三方源码树（推入 2 个文件 + `model_runner_v1.py` 5 处插桩），
采集结束或部署失败时必须能精确还原。部署前先记录基线。

```bash
W=$("$VLLM_PYTHON" -c "import vllm_ascend.worker.model_runner_v1 as m,os; print(os.path.dirname(m.__file__))")
md5sum "$W/model_runner_v1.py" | tee "$W/model_runner_v1.py.baseline.md5"   # 部署前基线
git -C "$(dirname "$W")" status --short 2>/dev/null || true                # 受 git 管理时记录干净状态
```

撤销步骤：

1. 删除两个推入文件：`rm -f "$W/kperf_topdown.py" "$W/kperf_topdown_decode16.py"`。
2. 按锚点撤销 `model_runner_v1.py` 的 5 处插桩（锚点文本见
   [architecture.md](architecture.md) §5）：
   - 修改1：删除 `from vllm_ascend.worker.kperf_topdown import KperfTopDownProbe`
     与 `self._kperf_topdown = KperfTopDownProbe.from_env()`；
   - 修改2：删除 `execute_model()` 内 `if getattr(self, "_kperf_topdown", None) is not None:`
     包裹的 `begin(...)`；
   - 修改3/4：删除 PP 旁路 `end("forward_pp", ...)` 与 pooling 旁路 `end("pool", ...)`；
   - 修改5：删除 `sample_tokens()` 中 `_bookkeeping_sync` 之后的
     `end("forward+logits+sync")`。
   若源码树受 git 管理，最稳妥是 `git -C <vllm-ascend 源码根> checkout -- <path>/model_runner_v1.py`。
3. 校验已恢复：

   ```bash
   md5sum -c "$W/model_runner_v1.py.baseline.md5"      # 期望 OK
   grep -n "_kperf_topdown\|kperf_topdown" "$W/model_runner_v1.py" || echo "已无探针残留"
   ```

4. 采集收尾：`VLLM_ASCEND_TOPDOWN=0` 跑对照基线，并重启 vLLM 使残留改动彻底卸载。

## 校验三件套

```bash
# 0. 先探测真实路径（填到 $VLLM_ASCEND_WORKER_DIR，勿写死）
W=$("$VLLM_PYTHON" -c "import vllm_ascend.worker.model_runner_v1 as m,os; print(os.path.dirname(m.__file__))")
echo "worker dir = $W"

# 1. 双端 md5 对照（部署源 vs 远端实际文件）——必须是两两比对，不是只哈希远端
SKILL_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)   # kptools-kperf-topdown-capture 根
for f in kperf_topdown.py kperf_topdown_decode16.py; do
  src=$(md5sum "$SKILL_DIR/scripts/$f" | cut -d' ' -f1)
  dst=$(md5sum "$W/$f" | cut -d' ' -f1)
  if [ -z "$dst" ] || [ "$src" != "$dst" ]; then
    echo "FATAL: $f 部署源($src) 与远端($dst) 不一致"; exit 1
  fi
  echo "OK $f $dst"
done

# 2. 远端语法检查
"$VLLM_PYTHON" -m py_compile "$W/kperf_topdown.py" \
                               "$W/kperf_topdown_decode16.py" \
                               "$W/model_runner_v1.py"

# 3. 验证实际加载路径（应与部署目标一致）
"$VLLM_PYTHON" -c "import vllm_ascend.worker.model_runner_v1 as m; print(m.__file__)"
```

4. 重启 vLLM 后看启动日志是否出现：
   `[kperf-topdown] enabled: pid=... mode=decode16 ... out=...`

## 启动环境变量（注入 EngineCore 子进程）

```bash
export VLLM_ASCEND_TOPDOWN=1
export VLLM_ASCEND_TOPDOWN_MODE=decode16
export VLLM_ASCEND_TOPDOWN_DIR=<输出目录>       # 用户指定；默认 ~/.cache/vllm_topdown
export VLLM_ASCEND_TOPDOWN_DECODE_TOK=<max_num_seqs>  # 用户用例的稳态满批并发
export VLLM_ASCEND_TOPDOWN_SAMPLE_EVERY=16    # 每 N 个 decode 窗采 1 窗
```

对照跑（无探针性能基线）：`VLLM_ASCEND_TOPDOWN=0`。

## vLLM 启动关键参数

- `--compilation-config '{"cudagraph_mode": "FULL_DECODE_ONLY"}'`

## bench 配方

```bash
vllm bench serve --model <模型名> --tokenizer "$MODEL_DIR/" --backend "openai-chat" \
  --endpoint "/v1/chat/completions" --host <host> --port <port> \
  --dataset-name <dataset> --random-input-len <input-len> --random-output-len <output-len> \
  --num-prompts <num-prompts> --max-concurrency <mc> --ignore-eos
```

`<模型名>`、`$MODEL_DIR`、`<host>`、`<port>`、`<dataset>`、`<input-len>`、
`<output-len>`、`<num-prompts>`、`<mc>` **全部由用户用例提供**；`<mc>` 必须与
采集端 `VLLM_ASCEND_TOPDOWN_DECODE_TOK`（= `D`）一致。

## 预期基线与判读（随用户用例变化）

本 skill 不内置具体模型/长度/并发基准。以下为**不变量**，具体数值按用户用例填入：

- **记录数** ≈ 采样命中次数：`SAMPLE_EVERY=N` 时约 `decode 步数 / N`；
  `SAMPLE_EVERY=1` 时约等于总步数
- **elapsed p50**：post-sync 窗口含 NPU 等待，量级随用户用例；对照
  [overhead-findings.md](overhead-findings.md) 判断是否异常
- **idx 有缺口正常**（抽样）；`num_tokens` 直方图应**只在 `D` 上成簇、无杂项**
  = 门控与解析判据一致
- **cycles / inst / IPC**：先在该用例无探针跑确认基线，再对照采集数据看微架构形态

> 需要一组历史参考观测（特定机型/模型的 cycles/inst/IPC/TPOT 量级）时，向用户确认
> 是否可比后，再参考 [overhead-findings.md](overhead-findings.md)；不可直接套用。

## 解析

```bash
python3 scripts/parse_vllm_topdown.py [FILE.jsonl] [--dir <输出目录>] [--all] \
                                      [--csv out.csv] [--prefill-tok <P>] [--decode-tok <D>]
python3 scripts/gap_analyze.py [--dir <输出目录>] [--decode-tok <D>] [--prefill-tok <P>]
```

`<D>` = 用户 `max_num_seqs`，`<P>` = 用户 `max-num-batched-tokens`（默认 16/8192
仅为代码缺省，须按用例覆盖）。

## 环境信息采集（执行前必做）

本 skill **不内置任何服务器/路径/模型/端口硬编码值**。开始前先向用户确认
上表"环境参数"各项，或按以下命令现场探测并回填：

```bash
"$VLLM_PYTHON" -c "import vllm_ascend.worker.model_runner_v1 as m; print('worker:', m.__file__)"
"$VLLM_PYTHON" -c "import vllm, os; print('vllm:', os.path.dirname(vllm.__file__))"
"$VLLM_PYTHON" -c "import kperf; print('kperf ok')"
```

探测结果与用户确认值一致后再部署与采集。

## 开发坑备忘

- Windows PowerShell 5.1 下写 `.ps1` 含中文：无 BOM 的 UTF-8 会被当 GBK 解析
  导致语法错误 —— ps1 用纯 ASCII；本地 PowerShell 不用 `&&`；多行 python 一律
  本地写文件 → scp → ssh 执行，不做内联 heredoc。
- 共享机纪律：绝不随意启动/杀 vLLM 和他人进程；推生产前需确认；部署后必须
  md5 + py_compile 双校验。
