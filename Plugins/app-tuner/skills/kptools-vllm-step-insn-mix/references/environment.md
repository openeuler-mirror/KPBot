# 环境配方、场景矩阵与排查手册

本文件存放易变的环境知识，SKILL.md 只讲流程。所有 `vllm / vllm_ascend`
路径都由 `scripts/discover_paths.py` 或调用者（`--vllm-dir` / env）提供，
**本文件不写死任何源码路径**。`<...>` 为占位符，按现场填空。

## 1. 核心环境配方（三场景通用）

```bash
export VLLM_DR_MODE=app
export VLLM_DR_CAPTURE_AFTER=99                    # 采第 100 步
export START_STOP_LIB=<build>/libstart_stop.so
export LD_LIBRARY_PATH="<DR>/build/lib64/release:<DR>/build/ext/lib64/release:<原 LD_LIBRARY_PATH>"
export DYNAMORIO_OPTIONS="-code_api -client_lib <build>/libroi_classify.so;0;/tmp/roiclass_dump.txt -unsafe_ignore_takeover_timeout -takeover_timeout_ms 10000 -sleep_between_takeovers"
# 之后【裸跑】应用 —— 绝不能用 drrun 包装！
```

三件不可省：

1. **裸跑** —— `drrun` 包装 = launch 模式 = CANN init 死线 OOM。
2. **`-code_api`** —— 裸注册 `DYNAMORIO_OPTIONS` 时没人替你加。缺了客户端
   “装了但聋了”：thread/exit 事件正常，**唯独 bb 事件永不触发**，dump 静默为空
   （最隐蔽的坑）。
3. **接管旋钮** —— 默认每线程 30s 超时后 DR fatal 自杀；旋钮让卡在驱动 ioctl
   的顽固线程跳过、保持原生（不影响主线程计数口径）。

`LD_LIBRARY_PATH` 前置 DR 两个 `lib64` 目录，是因为 `libstart_stop.so` 的
`DT_NEEDED` 引用 `libdynamorio.so`。

dump 语义：只在 marker `1→0` 跳变时写一行
`ROICLASS_END tid=... ld-st=... br=... asimd=... scalar-fp=... dp-gpr=... total=...`；
**空 dump = end marker 未被识别**。

## 2. 技术选型（不要重走弯路）

| 模式 | 机制 | 结局 |
| --- | --- | --- |
| launch（`drrun` 从头插桩） | DR 包装进程全程插桩 | ❌ DR 拖慢 CANN init 40–100x，撞 `GetHdcConctStatus` 握手死线，必报 `507899 OOM` |
| attach（`drrun -attach`） | ptrace-seize 半路接管 | ❌ 300+ 线程 EngineCore ~21s 确定性 SEGFAULT（DR 核心 bug，不加载客户端也崩） |
| **app（最终方案）** | 裸跑；EngineCore 入口 `dr_app_setup` 休眠装载；第 N 步 `dr_app_start` 协作接管；第 N+1 步入口脱离 | ✅ 三场景全过 |

**时序铁律**：
- `dr_app_start` 必须在 `roi_mark_start` **之前**（接管后本线程才在 DR 代码缓存里，客户端才能看到 marker）。
- `roi_mark_end` 必须在 `dr_app_stop_and_cleanup` **之前**（写盘要在脱离前完成）。

## 3. 场景差异矩阵

| 项 | serve 真卡 | 自定用例 真卡 | 自定用例 无卡 stub |
| --- | --- | --- | --- |
| CANN | `<CANN>/set_env.sh` | `<CANN>/set_env.sh` | `<CANN>/set_env.sh` + <stub load_env> |
| 驱动库 | LD_LIBRARY_PATH 加 `<driver>/lib64` | 同左 | 不需要 |
| PYTHONPATH（插桩树） | `<你备份的 vllm 树根>` | `<fake_runtime/instr>` | 同自定用例 |
| PYTHONPATH 尾部 | `<cann>/python/site-packages`（acl 包） | 同左 | 同左 |
| 绑核 | 不绑 | `numactl -C <cpus> -m <node>` | 同左 |
| 启动命令 | `python -m vllm.entrypoints.openai.api_server ...` | `<你的用例入口>` | 同自定用例（换 stub 环境） |
| 负载 | 另起 `vllm bench serve`：random 1024/1024，conc 16，ignore-eos | 用例自带注入 | 用例自带注入 |
| NPU 空闲等待 | 是（`npu-smi info`） | 是 | 否 |
| 时间线参考 | READY ~62s → 全程 ~4.5min | ~36s steady → ~2.5min | 最快，先跑通它 |

真卡启动需用户明确批准；stub 可直接跑。

## 4. 验收基线（vllm3 栈，2026-11-15/16 实测）

| 组 | ld-st | br | asimd | scalar-fp | dp-gpr | total | 占比(dp-gpr/ld-st/br) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 自定用例 无卡 stub | 7,891,734 | 4,171,856 | 16,037 | 4,038 | 8,891,254 | 20,974,919 | 42.39/37.63/19.89% |
| serve 真卡 | 7,819,868 | 4,106,320 | 15,888 | 4,008 | 8,767,145 | 20,713,229 | 42.33/37.75/19.83% |
| 自定用例 真卡 | 7,846,604 | 4,141,673 | 15,925 | 4,183 | 8,847,969 | 20,856,354 | 42.42/37.62/19.86% |

验收标准：total 2000 万 ±5%；`dp-gpr`/`ld-st`/`br` 三类占比组间差 <1pp；`asimd+scalar-fp` 合计 <0.1%；dump 仅一行 `ROICLASS_END`。
`asimd+scalar-fp <0.1%` 是预期（engine step host 侧无向量化/浮点）。三组间绝对差实测仅 ±0.6%。
结论：构成由 Python 调度器/model runner 主导，与有无真卡无关。
机读版本见 `references/baseline.json`。

## 5. DynamoRIO 获取与构建（外网）

二选一：

- **拷内网 build 产物**：`<DR>/build/lib64/release`、`<DR>/build/ext/lib64/release`、
  `<DR>/build/include`、`<DR>/ext/include`。
- **外网自编**（aarch64 linux）：
  ```bash
  git clone https://github.com/DynamoRIO/dynamorio.git
  cd dynamorio && mkdir -p build && cd build
  cmake -DBUILD_TESTS=OFF -DBUILD_DOCS=OFF ..
  make -j"$(nproc)"
  # 产物: build/lib64/release, build/ext/lib64/release
  ```
  客户端若要自写（`--client`），还需要 `ext/include`、`build/include`、
  `ext/drmgr`、`core/lib/include` 等头文件（`build_helpers.sh` 已按这些目录探测）。

版本注意：`roi_classify_client.c` 是参考实现，SIMD/FP 寄存器枚举名与 clean-call
签名随 DR 版本可能不同，**先编译再验证**；dump 非空且五类数值与基线同量级才可信。

分类口径：`is_simd_reg()` 只认 NEON `Q0..Q31`（`DR_REG_Q0..Q31`），**不含 SVE `Z`
寄存器**——含 SVE 的指令会落到 `dp-gpr`/`scalar-fp` 计数。engine step host 侧通常
无 SVE 热点（基线 `asimd+scalar-fp<0.1%` 亦印证），若你的负载有 SVE 需扩展该函数。

## 6. 排查手册（症状 → 检查）

| 症状 | 原因 → 解法 |
| --- | --- |
| init 阶段 `507899 OOM` | 用了 `drrun` 包装（launch 死线）→ 改裸跑 |
| 启动 ~21s 段错误 | 用了 `drrun -attach`（ptrace bug）→ 判死，改 app 模式 |
| `dr_app_start` 后 ~30s 进程消失 | 接管 fatal → 检查三个接管旋钮是否在 `DYNAMORIO_OPTIONS` 里 |
| 接管成功、应用正常、**dump 0 字节** | **缺 `-code_api`**（最常见）；其次用探针二分：`dr_app_running_under_dynamorio()` 排除 DR 核心，再查客户端 bb 事件 |
| dump 文件没创建 | `DYNAMORIO_OPTIONS` 格式（`;` 分隔）或客户端路径错 |
| 日志无 “DynamoRIO attached” | 早注入补丁缺失 / `VLLM_DR_MODE≠app` / `VLLM_DR_CAPTURE_AFTER=-1` |
| 日志有 `ROICLASS tid` 行但 dump 空 | 正常噪音（thread-exit 事件）；写盘只认 end marker |
| 多行 `ROICLASS_END` | 多次采集未清 dump → 每次 `rm -f` dump；`analyze_dump.py` 取最后一行并告警 |
| 五类数值与基线差很多 | 确认窗口是“第 N 步入口→第 N+1 步入口”；确认 `CAPTURE_AFTER` 与稳态步一致 |

关键背景：release 版 DR 对 “client_lib 无 API flag” 只警告不报错——这就是
`-code_api` 缺失如此隐蔽的原因。

## 7. 安全纪律（共享机，一票否决级）

- **绝不杀他人进程**：只杀 (a) 自己启动的 PID 树，(b) `/proc/PID/environ` 含本次
  `VLLM_DR_RUN_ID` 指纹的残留。绝不按进程名裸杀。
- **不改他人代码树**：共享原树时，只在自己备份树上打补丁，用 `PYTHONPATH`
  遮蔽；`deploy.py --vllm-dir <你的备份树>` 可指定树。改前必备份（脚本自动
  生成 `.dr_bak`）。
- 不切换 CANN/conda 环境，在当前栈解决。
- 采集脚本 setsid 自脱离；每次运行使用私有 `RUN_DIR`（dump/log 不共享固定 `/tmp` 名），
  停止用 `kill -TERM <detached pid>`（脚本 trap 只清理本次 `VLLM_DR_RUN_ID` 的 PID 树，勿 `pkill -f`）。
- 部署脚本幂等（已打补丁则跳过；`--restore` 可还原）。
- 真卡场景启动前获用户批准。

## 8. 外网开发顺序建议

1. **先拿二进制**：`libroi_classify.so` + `libstart_stop.so`（拷不出再走自写；
   `libstart_stop` 几乎零风险，`libroi_classify` 工作量最大）。
2. **无卡链路验证**：stub 场景（或任何多线程纯 C 程序）先跑通 app 模式最小闭环：
   `dr_app_setup → 多线程跑 → dr_app_start → marker → dump`。
3. **打补丁**：`deploy.py` 应用到你的 vllm 备份树 + 放 `dr_capture_hook.py`；
   预检确认 `import vllm` 指向目标树、`import dr_capture_hook` 成功。
4. **stub 场景全流程** → 对照 §4 基线。
5. **真卡场景**：先 serve 后自定用例（或反之），接管耗时 ~100s 属正常。
6. **增强项**（可选）：hook 里读 `SchedulerOutput` 给每步打 prefill/decode 标签，
   支持按步类型开窗；`VLLM_DR_ARM_FILE` 外部触发开窗（内网增强项）。
