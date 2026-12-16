---
name: compare-d-over-time
description: >
  离线对比旧 D 与新 D 的 vLLM-Ascend 容器快照，以旧 D 为基线定位环境漂移。
---

# D 环境变更前后对比

## 工作流程

1. 确认旧 D 和新 D 两份不同的快照。核对 `collection_meta.json` 的
   `targets`、`role`、节点和采集时间，以及目标 `inventory.json` 是否存在。
   比较器会展开包内全部容器，因此每份包只接受一个对象。角色缺失或标为 `PD`
   时，请用户确认 D 角色并注明来源。遇到角色或采集时间与指定的新旧顺序不符，
   先核对输入。
2. 在父 skill 目录运行现有比较器，先传旧 D，再传新 D；输出目录须为空或不存在。

```bash
python3 ../kptools-ascend-pd-env/scripts/compare.py <旧D采集包> <新D采集包> --require-process-args --out <D前后对比目录>
```

3. 检查 `对比结果.json`：应有两个环境和一个组合，且组合中的 `left`、`right`
   分别指向旧 D、新 D。以来源和采集时间为准；同一快照的目录和压缩包不能
   充当两侧。若 `comparisons[0].comparable` 为 `false`，将整组记为
   「无法比较」，引用失败侧 `environments[].error`；退出码 0 或零差异不代表相同。
4. 核对两侧的进程采集状态及实际 `processes[].args`。任一侧跳过、失败、未开始，
   或没有服务进程参数时，把这组参数记为「无法比较」，不统计为配置变化；
   Docker 启动默认值不能替代进程实参。

## 输出

记录旧 D 和新 D 的节点、容器、角色来源、采集时间、采集包路径，以及对比状态
（完成 / 部分完成 / 无法比较）和 `对比结果.json` 路径。优先说明变更前后的
解码与 KV transfer 启动参数、内存配额、设备映射及其他性能相关差异。缺采按
「无法比较」说明，不算配置变化；配置差异也不等于性能回退。敏感字段只引用
名称和受限证据位置。
