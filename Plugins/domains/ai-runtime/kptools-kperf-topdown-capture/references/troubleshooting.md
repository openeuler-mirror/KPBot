# 排障速查

| 现象 | 原因 | 处理 |
|------|------|------|
| **无新 JSONL** | 环境变量没传进 EngineCore 子进程 | 查启动日志 `[kperf-topdown]` 行；`cat /proc/<pid>/environ` 核对 |
| **JSONL 0 行** | 门控永不命中：实际满批 token 数 != `DECODE_TOK` | 用 `gap_analyze.py` 的 `num_tokens` 直方图核对用户用例实际满批值，改 `VLLM_ASCEND_TOPDOWN_DECODE_TOK` 与 `--decode-tok` |
| **记录数远少于步数（约 1/16）** | `SAMPLE_EVERY` 默认 16 生效 | 正常抽样；需要全窗时设 `SAMPLE_EVERY=1` |
| **记录数 ≈ 全部步数** | 已设 `SAMPLE_EVERY=1`，或 env 未传到子进程但上游显式设了 1 | 核对 `/proc/<pid>/environ`；默认 16 时应约 1/16，不是全部 |
| **idx 有缺口** | 正常（抽样） | 勿修 |
| **TPOT 高 ~20ms** | 存在税，不是 bug（见 overhead-findings） | 对照表 29/49/50/65；性能对比改用无探针 |
| **decode cycles=0** | 事件名错 / PMU 资源耗尽（他人进程占满） | 核对事件集；查是否有其他 perf 占用 |
| **v4 绑核版全零** | 绑错线程 | `ps -o psr -p <tid>` 核对线程所在核 |
| **改代码不生效** | 推错目录（editable install 陷阱） / 没重启 | 校验 `import ... print(m.__file__)`；推实际加载的源码树；重启 vLLM |
| **老 JSONL 解析** | 老格式含在线算的 ipc/topdown 字段 | 一律作废，以重算为准；老文件 elapsed ~13ms 是窗口语义不同（v0 pre-sync 窗） |

## 定位步骤示例

```bash
# 1. 确认探针是否启用（启动日志）
grep kperf-topdown <vllm.log>

# 2. 确认子进程环境变量
tr '\0' '\n' < /proc/<enginecore_pid>/environ | grep VLLM_ASCEND_TOPDOWN

# 3. 看门控是否命中（num_tokens 直方图）
python3 scripts/gap_analyze.py

# 4. 确认实际加载的文件
python3 -c "import vllm_ascend.worker.kperf_topdown as m; print(m.__file__)"
```
