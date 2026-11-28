---
name: kptools-ebpf-funclatency
description: >
  使用 bcc funclatency 采集指定内核函数的单次耗时直方图（kprobe 进/出对），为火焰图中发现的厚内核函数提供延迟分布确证。当用户提到某函数单次多慢、函数延迟分布、内核函数耗时确认时触发。on-CPU 全景 → kptools-devkit。
license: Apache-2.0
compatibility: Linux 内核 5.x+；openEuler 24.03 + bcc 0.31 实测验证；root（或 CAP_BPF）
metadata:
  skill_type: tool_assisted
  category: profiling
  domain: kernel_dynamic_tracing
  version: "1.0.0"
---

# kptools-ebpf-funclatency — 内核函数延迟分布

## 采集（非交互）

```bash
bash scripts/collect.sh --symbol __kmalloc -d 5
bash scripts/collect.sh --symbol vfs_read -d 5
# 输出目录默认 ./ebpf-funclatency-evidence/<时间戳>/，含 raw.txt 与 manifest.json
```

调用形态：**funclatency -d 5 SYMBOL（duration 型；符号为位置参数——bcc 0.31 的 -u 是无参的 --microseconds，误传符号会把直方图单位切到 µs）**

退出码：0 成功；2 先决缺失（bcc 未装/权限）；3 参数错误；1 采集失败。

## 判读

- 符号必须可 attach（kprobe 可达）：notrace/inlined 函数报 attach 失败属正常，换相邻符号
- avg 与 count 结合看：avg 小但 count 巨大 → 热点在调用频率（缓存/批量方向）
- 分布宽（跨多个数量级桶）→ 路径内分支多，考虑细分子函数
- uprobe 用户态函数同机制可用（-p PID + 符号），开销大于 kprobe

## 先决与约束

先决（详见下方约束）：`/usr/share/bcc/tools/` 存在（openEuler: yum install bcc-tools）；
root（或 CAP_BPF/CAP_PERFMON）；内核 tracingfs 可达。BTF（/sys/kernel/btf/vmlinux）
缺失时 CO-RE 受限但 kprobe/tracepoint 场景通常仍可用。

工程纪律（实测固化，collect.sh 已内置）：
- **timeout 兜底**：一切 bcc 调用包 `timeout`；流式工具被杀（退出码 124）= 正常收束（数据已实时打印）
- **PYTHONUNBUFFERED=1**：bcc 是 python 脚本，重定向到文件默认块缓冲，timeout 杀进程会丢输出尾（实测复现）
- 只读观测：写操作类 eBPF（sockmap/XDP 路由变更）不在范围，启用需走独立授权 A/B
- 容器场景：BPF 由内核全局共享，宿主机执行即可观测容器内目标（与 kptools-jvmjit 的"必须在容器内"相反）

## 参考

eBPF 家族同场景其余入口：`kptools-ebpf-runqlat / offcpu / biolatency / syscount /
execsnoop / memleak / tcplatecy / funclatency / opensnoop`（同级独立 skill，
按判读表中的路由线索互相衔接）。
