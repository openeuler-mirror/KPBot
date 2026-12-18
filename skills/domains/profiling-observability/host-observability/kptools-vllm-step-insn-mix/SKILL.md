---
name: kptools-vllm-step-insn-mix
description: 采集 vLLM / vLLM-Ascend 单个 engine step 的宿主机（host CPU）指令类型构成（五类 dp-gpr / ld-st / br / asimd / scalar-fp），基于 DynamoRIO app 模式（dr_app_setup 休眠装载 → 第 N 步 dr_app_start 协作接管 → orr marker 开窗逐 bb 计数 → 下一入口写盘并 dr_app_stop_and_cleanup 脱离）。触发词：vLLM 指令构成、engine step 指令占比、host CPU 指令类型、instruction mix、DynamoRIO / DR / drrun / dr_app_start / app 模式、ROICLASS_END、libstart_stop、libroi_classify、dp-gpr ld-st br asimd scalar-fp。所有 vllm / vllm_ascend 源码路径均在运行时动态发现，不硬编码。
---

# vLLM Engine Step 指令构成采集（DynamoRIO app 模式）

采集 vLLM-Ascend 推理引擎**单个 engine step** 的 host CPU 指令类型构成。
本 skill 是方法论 + 可执行资产的打包；所有可能变化的路径（vllm 源码树、
vllm_ascend、CANN、DynamoRIO）都由**运行时发现或 env 传入**，不在 skill 内写死。

## 交互语言

运行本 skill 时，agent 与用户的交流（提问、确认、状态汇报、失败项展示、
最终总结）一律用**中文**；脚本输出、dump、JSON 字段保持原样。

## 1. 测量口径

- **窗口** = 第 N 次 `_process_engine_step` 入口 → 第 N+1 次入口（EngineCore
  忙循环完整迭代：scheduler + forward + 同步 + output queue + post_step + 下轮
  input queue）。
- **默认采第 100 步**（前 99 步跑稳态），`VLLM_DR_CAPTURE_AFTER=99` 控制。
- **只在 EngineCore 主线程计数**（其他线程 `in_roi=0`）。
- 五类指令：`dp-gpr` / `ld-st` / `br` / `asimd` / `scalar-fp`。
- marker 解析在窗口外执行（hook 自身开销不计入）。
- 当前基线均为 **decode 步**构成（负载设计让第 100 步落在 decode 段：并发 16、
  in/out 1024、ignore-eos → ≈ 2 步 prefill + 上千步 decode/波）；prefill/eager 未测。

## 2. 硬性约束（违反必失败）

1. **裸跑，绝不 `drrun` 包装**：launch 模式拖慢 CANN init 40–100x，撞
   `GetHdcConctStatus` 握手死线，必报 `507899 OOM`。
2. **`DYNAMORIO_OPTIONS` 必带 `-code_api`**：否则客户端“装了但聋了”，bb 事件
   永不触发，dump 为空（最隐蔽的坑）。
3. **三件接管旋钮**（`-unsafe_ignore_takeover_timeout -takeover_timeout_ms 10000
   -sleep_between_takeovers`）不能省，否则顽固线程触发 DR fatal 自杀。
4. **顺序铁律**：`dr_app_start` 早于 `roi_mark_start`；`roi_mark_end` 早于
   `dr_app_stop_and_cleanup`。`dr_capture_hook.py` 已按此实现，勿改顺序。
5. **不写死 vllm / vllm_ascend 源码路径**：用 `scripts/discover_paths.py`
   在目标解释器上 import 定位，或 `deploy.py --vllm-dir` 指向你自己的备份树。

## 3. 资产与获取策略

| 资产 | 类型 | 怎么办 |
| --- | --- | --- |
| `scripts/dr_capture_hook.py` | 文本（已验证） | 本 skill 自带，直接部署 |
| core.py 两处补丁 | 文本 | `scripts/deploy.py` 自动按锚点幂等打入 |
| `scripts/libstart_stop.c` | 文本 | `build_helpers.sh` 编译，或直接拷现成 `.so` |
| `scripts/roi_classify_client.c` | 文本（**参考实现，未在本仓编译验证**） | 优先拷现成 `libroi_classify.so`；拷不出再编译并做 bb 事件探针 |
| `scripts/capture_appmode.sh` / `analyze_dump.py` | 文本 | 直接用 |
| DynamoRIO | 开源 | 拷 build 产物，或外网 clone 自编（见 references） |
| <model> / CANN / conda env / NPU | 环境 | 自备等价物 |

**强烈建议先拷两个 `.so`**：`libroi_classify.so`（计数客户端）与
`libstart_stop.so`（marker + dr_app_* 封装）。前者自写工作量最大。

## 4. 前置条件

- Linux **aarch64**；能编译（`gcc`）；能 import 到目标 `vllm`（及可选
  `vllm_ascend`）的解释器。
- DynamoRIO build（`build/lib64/release`、`build/ext/lib64/release`）。
- 两个 helper `.so`（见 §3）。
- vLLM 服务/负载场景可按 reference 矩阵准备（真卡启动需用户批准）。

约定：下文 `$SKILL` = 本 SKILL.md 所在目录；`$PY` = 目标解释器（conda env）。
所有命令用 `python3`/`bash` 直接跑。

## 5. 工作流

### Step 1 — 发现路径（不硬编码）

```bash
python3 "$SKILL/scripts/discover_paths.py" --python "$PY"
# 机器可读：  --json
# 指定备份树（不 import）：  --vllm-dir <你的 vllm 包目录>
```

输出 `vllm dir`、`PYTHONPATH root`、**engine-core 文件**（通过扫描
`def _process_engine_step` 定位，不依赖固定模块路径）、`vllm_ascend dir`。
先确认 engine-core 文件就是你要插桩的树。

### Step 2 — 部署补丁 + hook（幂等）

```bash
python3 "$SKILL/scripts/deploy.py" --python "$PY" --dry-run   # 先看会改什么
python3 "$SKILL/scripts/deploy.py" --python "$PY"             # 应用
# 只改自己的备份树：  --vllm-dir <备份树>/vllm
# 还原全部改动：      --restore
```

做的事：
- 补丁 A（早注入）：`maybe_register_config_serialize_by_value()` 后插入
  `setup_engine_core()`（app 模式装载点）。
- 补丁 B（roi4 开窗）：`_process_engine_step` 体内 `# Step the engine core.`
  之前插入 begin/finish（窗口 = 本入口 → 下一入口）。
- 把 `dr_capture_hook.py` 拷到 `vllm` 的 **PYTHONPATH root**，使
  `from dr_capture_hook import ...` 可解析。
- 每个被改文件保留一次 `<file>.dr_bak`（补丁前）与 `<file>.dr_patched`（补丁后）；
  重复运行 = no-op。`--restore` 发现当前文件已被人工改动（与 `.dr_patched` 不一致）时
  默认保留并报 `skipped-modified`，需加 `--force` 才回滚。

> 共享原树场景：**不要**直接改他人安装树。先把 vllm 包拷成自己的备份树，
> 用 `--vllm-dir` 指向它，并设 `PYTHONPATH_EXTRA=<备份树根>` 遮蔽。

### Step 3 — 准备 .so 与 DynamoRIO

优先拷贝现成的 `libstart_stop.so` / `libroi_classify.so`。需要自建时：

```bash
DR_ROOT=<DR 构建根> bash "$SKILL/scripts/build_helpers.sh"          # 建 libstart_stop.so 并链接 libdynamorio
DR_ROOT=<DR 构建根> bash "$SKILL/scripts/build_helpers.sh" --client # 另建 libroi_classify.so
# 产物默认在 $SKILL/build/
```

> `libstart_stop.so` 的 `dr_app_*` 来自 `libdynamorio.so`。给了 `DR_ROOT` 时脚本会
> `-ldynamorio` 链接并自检 `DT_NEEDED(libdynamorio)`（缺失即 FATAL）；未给 `DR_ROOT`
> 时产物保留未定义符号，由 `dr_capture_hook.py` 以 `RTLD_GLOBAL` 预加载
> `libdynamorio.so`。仅把 DR lib 目录加进 `LD_LIBRARY_PATH` **不足以**解析未链接符号。

`libstart_stop.c` 用 `objdump | grep aa040084` 自检 marker 编码。
`roi_classify_client.c` 是参考实现：编译后**必须**先用 bb 事件探针验证
`dr_app_running_under_dynamorio()` 与 bb 计数确实触发，再采正式数据。

### Step 4 — 采集（env 驱动，裸跑）

```bash
PY="$PY" \
APP_CMD="python -m vllm.entrypoints.openai.api_server --model <model> --tp 1 --port <port> --gpu-memory-utilization 0.95 --max-num-seqs 16 --max-model-len 8192 --block-size 128 --compilation-config '{\"cudagraph_mode\":\"FULL_DECODE_ONLY\"}'" \
DR_ROOT="<DR>" \
CANN_ENV="<CANN>/set_env.sh" \
START_STOP_LIB="$SKILL/build/libstart_stop.so" \
CLASSIFY_LIB="$SKILL/build/libroi_classify.so" \
CAPTURE_AFTER=99 \
BASELINE="$SKILL/references/baseline.json" BASELINE_GROUP=self-case-stub \
bash "$SKILL/scripts/capture_appmode.sh"
```

关键 env（完整列表见脚本头）：

| env | 作用 |
| --- | --- |
| `APP_CMD` | 裸跑启动命令（**不要**加 `drrun`） |
| `PY` | 预检/分析用解释器 |
| `DR_ROOT` | 拼 `LD_LIBRARY_PATH` 的 DR lib64 目录 |
| `CANN_ENV` | 要 source 的 CANN `set_env.sh` |
| `DRIVER_LIBS` | 追加驱动 lib64（真卡） |
| `PYTHONPATH_EXTRA` | 前置 `PYTHONPATH`（遮蔽到你打过补丁的树） |
| `CAPTURE_AFTER` | 采第 N+1 步（默认 99 → 第 100 步） |
| `BIND_CMD` / `PRE_CMD` | 可选绑核 / 采集前命令 |
| `RES_DIR` / `SCENARIO` | 结果目录 / 归档标签 |
| `RUN_ID` / `RUN_DIR` | 本次运行唯一标识 / 私有目录（默认 `$RES_DIR/run_$RUN_ID`） |

脚本会：source CANN → 组装环境 → 预检（`import vllm` 指向目标树 +
`import dr_capture_hook`）→ **只杀自己的进程**地重试 → 等 `ROICLASS_END` →
归档 dump/日志 → 自动调用 `analyze_dump.py` 打印构成表并可选对照基线。
它 setsid 自脱离；每次运行使用私有 `RUN_DIR`（dump/log 不再共享 `/tmp` 固定名），
停止用 `kill -TERM <detached pid>`（脚本 EXIT/INT/TERM trap 只清理本次 `VLLM_DR_RUN_ID`
的 PID 树，勿 `pkill -f`）。

也可不经脚本、按 §references 环境配方手工裸跑；只要保证环境变量齐全。

### Step 5 — 分析

```bash
python3 "$SKILL/scripts/analyze_dump.py" "$RUN_DIR/roiclass_dump.txt" \
    --baseline "$SKILL/references/baseline.json" --group self-case-stub
```

输出五类计数/占比，并对照基线（total ±5%、三类占比差、`asimd+scalar-fp <0.1%`）。
空 dump 会给出针对性诊断（多半是缺 `-code_api`）。

### Step 6 — 还原

```bash
python3 "$SKILL/scripts/deploy.py" --python "$PY" --restore
```

`--restore` 只撤销本次 deploy 的改动：覆盖过的 hook 从 `.dr_bak` 还原；首次部署新建的
hook 仅在其内容仍与安装时一致时删除，之后人工改过的 hook 保留不动。core.py 的补丁用
`.dr_patched` 判断部署后是否被人工改动：一致才回滚，不一致默认 `skipped-modified`
并保留，确认要丢弃人工修改时加 `--force`。

## 6. 脚本清单（`$SKILL/scripts/`）

| 文件 | 用途 |
| --- | --- |
| `discover_paths.py` | 运行时定位 vllm / vllm_ascend / engine-core 文件（不硬编码） |
| `deploy.py` | 幂等打两处 core.py 补丁 + 安装 hook；`--dry-run` / `--restore` / `--force` |
| `dr_capture_hook.py` | app 模式按步开窗 hook（已验证版本，勿改顺序） |
| `libstart_stop.c` | 20 行替代：dr_app_* 封装 + `orr x4/x5` marker |
| `roi_classify_client.c` | 计数客户端**参考实现**（§5 Step 3–4 语义；编译后需探针验证） |
| `build_helpers.sh` | 编译上述 `.so`（`--client` 需 `DR_ROOT`） |
| `capture_appmode.sh` | 通用采集骨架（env 驱动、裸跑、安全清理、重试、归档） |
| `analyze_dump.py` | 解析 dump → 五类构成表 + 基线对照 |

## 7. 环境/基线/排查

详见 `references/environment.md`（环境配方、技术选型裁决、场景矩阵、验收基线、
DynamoRIO 构建、排查手册、安全纪律、外网开发顺序）与
`references/baseline.json`（机读基线）。

最常见失败速查：
- `507899 OOM` → 用了 `drrun`，改裸跑。
- `~21s SEGFAULT` → 用了 `drrun -attach`，改 app 模式。
- `dump 0 字节` → 缺 `-code_api`；其次用探针二分 DR 核心 / 客户端 bb 事件。

## 8. 安全纪律（共享机，一票否决级）

- **绝不杀他人进程**：只杀自己启动的 PID 树，或 `/proc/PID/environ` 含
  `VLLM_DR_RUN_ID` 指纹的残留（注意不是每次运行都导出的 `VLLM_DR_CAPTURE_AFTER`）；绝不按进程名裸杀。
- **不改他人代码树**：只在自己的备份树上打补丁，`PYTHONPATH` 遮蔽生效；脚本
  自动生成 `.dr_bak`，`--restore` 可回退。
- 不切换 CANN/conda 环境；真卡启动前获用户批准。
