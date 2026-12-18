# vLLM 线程名、匹配与过滤口径

## 默认关注线程（vLLM 推理）

| 逻辑角色 | 默认匹配 pattern | 现场常见 comm（15 字节截断） |
|---|---|---|
| vLLM 主进程/主线程 | `vllm` | `vllm` |
| EngineCore | `vllm_enginecor` | `VLLM::EngineCor` |
| DP Coordinator | `vllm_dpcoordin` | `VLLM::DPCoordin` |
| EngineCore（vLLM v0.10.1，DP>1） | `vllm_dpengine*` | `VLLM::DPEngineC` |
| Worker（DP/TP） | `vllm_worker*` | `VLLM::Worker_DP`、`VLLM::Worker_TP`、`vllm_worker` |
| ACL 线程 | `acl_thread` | `acl_thread` |
| 资源释放线程 | `release_thread` | `release_thread` |
| 资源回收线程 | `rt_recycle*` | `RT_RECYCLE_<n>` |

> `VLLM::` 系 `comm` 由 vLLM ≥ 0.10 经 `setproctitle`（内部用 prctl 写主线程
> `comm`）产生，prctl/写 `/proc/<pid>/task/<tid>/comm` 路径会截断到 15 字节，所以
> `VLLM::EngineCore` 显示为 `VLLM::EngineCor`。`pthread_setname_np` 不截断（超长返回
> ERANGE），且 vLLM 源码并未使用它。
> 版本边界：vLLM v0.9.x 及以下没有 setproctitle，EngineCore/Worker 主线程 `comm` 为
> `python3`，默认 pattern 中的 `vllm*` 均不命中；此类部署请用 `--tid` 或 `--threads`
> 显式指定 comm。vLLM v0.10.1 在 DP>1 时把 EngineCore 命名为
> `DPEngineCore_DP<rank>`（截断后 `VLLM::DPEngineC`），由 `vllm_dpengine*` 命中；
> v0.10.2 起改回 `EngineCore_DP<rank>`。

## 匹配规则

1. 匹配前统一小写并去掉非字母数字字符：
   - `VLLM::EngineCor` → `vllmenginecor`
   - `vllm_enginecor` → `vllmenginecor`
   - `VLLM::Worker_DP` → `vllmworkerdp`
2. 默认 **精确匹配**，避免 `vllm` 误匹配 `vllm*` 其他线程。
3. pattern 以 `*` 结尾时按**前缀匹配**：
   - `vllm_worker*` 匹配 `VLLM::Worker_DP` / `VLLM::Worker_TP`
   - `rt_recycle*` 匹配 `RT_RECYCLE_12`
4. 自定义线程：`--threads "my_thread,worker_*,scheduler"`，同样支持大小写/分隔符归一化。
5. 如果完全匹配不到，脚本列出现场发现的 `comm: tids` 并返回非零，不生成空报告。

## 过滤与占比口径

- 先用 `perf script -i perf.data -F comm,pid,tid` 发现 comm→TID 映射（逐行流式解析，
  不把整份输出读入内存）。
- 再用 `perf report --tid <T1,T2,...>` 只保留目标线程的样本。
- 用 `-g none --no-children` 去掉调用栈，输出扁平热点。
- 用 `--percentage relative` **只按过滤后的样本重算占比**（过滤后总和为 100%）。
  若现场 perf 版本不支持该选项，脚本自动回退并在 manifest 记录降级。
- 函数报告：`--sort symbol`；库报告：`--sort dso`。
- 火焰图：对**整份 perf.data** 生成，不按线程过滤（按需求不过滤）。

## 现场发现的 comm 示例

```text
vllm               100
VLLM::EngineCor    101
VLLM::DPCoordin    102
VLLM::Worker_DP    103
VLLM::Worker_TP    104
acl_thread         105
release_thread     106
RT_RECYCLE_12      107
python3            108   # 其他线程，默认不关注；会出现在发现列表中但不进入报告
```

## 与其他 skill 的分工

- `kptools-perf-collect` 的 `perf_hotspot`：进程级热点/火焰图，不按线程过滤。
  （同批 PR 交付；合入前暂用 `kptools-devkit` 承接。）
- `kptools-perf-collect` 的 `ps_threads`：线程资源快照（%CPU/%MEM/状态），不含符号热点。
  （同批 PR 交付；合入前暂用 `kptools-proc-collector` 承接。）
- 本 skill：**按线程过滤后的符号/库热点**，关注 vLLM 关键线程；自定义线程同理。
- `kptools-vllm-src-analysis` 可提供线程清单，但本 skill 不依赖它；用 `--threads` 传入即可。
