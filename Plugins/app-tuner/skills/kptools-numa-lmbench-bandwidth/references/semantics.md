# bw_mem rd/wr 语义、输出与单位

## 本 skill 只解释什么

仅解释 `bw_mem -P P -N N size rd|wr` 的原生两列结果。它不混入 `cp/fcp/bcopy` 的双 buffer 口径，也不把 `rd/wr` 改称 `frd/fwr`。

## 参数与访问方式

- `-P` 是并行 **benchmark 进程数**，不是线程数。官方 `lmbench(8)` 将 parallelism 定义为并行运行的 benchmark 进程数量。
- `-N` 是计时框架执行的测量重复次数，用于提高统计强度；不能期待它打印 N 行彼此独立的样本。本脚本的 `--rounds` 才是独立进程执行轮次。
- Debian lmbench 3.0-a9 源码中 `TYPE=int`，`rd` 对整数数组求和，`wr` 写常量；二者都访问每第四个 4 字节 word，即 4 字节访问、16 字节跨步。逐 word 访问对应 `frd/fwr`，不在本 skill 范围。
- `rd/wr` 的 `init_loop` 各分配并清零一块 `state.nbytes` 主 buffer；`cp/fcp/bcopy` 才设置 `need_buf2`。并行时每个 benchmark 进程有自己的 buffer，所以本脚本用 `P × size` 估算 rd/wr 主 buffer 下限，而不是只算一份。
- size 参数的 `k/m` 分别是 1024、1024×1024。脚本同样按二进制后缀解释，并同时保存用户 token 和精确字节数。

## 为什么不能再乘 P

`bw_mem.c` 在 rd/wr 结束后调用：

```c
adjusted_bandwidth(gettime(), nbytes,
                   get_n() * parallel, state.overhead);
```

并行度已进入原生带宽计算。解析后的值就是该次 `-P` 配置的聚合结果；再乘 P 会重复计算。JSON 的 `parallelism_already_aggregated=true` 用于显式记录这一点。

## 原生输出与失败条件

`adjusted_bandwidth()` 输出两列：buffer size 和带宽，通常为：

```text
67.11 1234.56
```

常见 lmbench 版本默认 `ftiming=stderr`，所以该行可能只出现在 stderr。脚本分别保存 stdout/stderr，在两个流中要求**合计恰好一行**严格的两列数值；诊断文本可保留但不能替代结果。

仅进程退出 0 不足以判定成功：源码在修正后的计时秒数 `secs <= 0` 时直接返回，可能不打印结果。缺行、多行、NaN/Inf、非正值、非零退出或超时都不会生成成功 summary。

## MB/MiB 口径不能猜

上述 Debian 3.0-a9 源码明确：

```c
#define MB (1000. * 1000.)
```

因此同一源码下 `64m`（67,108,864 字节）的 size 列应约为 `67.11`，原生第二列是十进制 MB/s。其他构建或旧示例可能让 `64m` 显示为 `64.00`，对应 1,048,576 字节的 MiB 口径。不能对所有版本统一除 1000 或 1024。

脚本用**已知输入字节数与原生第一列**识别当前二进制：

| size 列匹配 | 原生第二列解释 | 十进制 GB/s 换算 |
| --- | --- | --- |
| `size_bytes / 1,000,000` | `decimal_MB` | 原生值 ÷ 1000 |
| `size_bytes / 1,048,576` | `binary_MiB` | 原生值 × 1,048,576 ÷ 1,000,000,000 |

容差只覆盖该 token 自身显示位数的四舍五入。零个或两个口径都匹配时 fail closed；建议增大工作集后重试，不猜测单位。JSON 同时保留原始 token、原生数值、`unit_basis`、`gb_per_s` 和 `gib_per_s`。

## “观测上限”的边界

多轮时取每个操作所有有效独立轮次的最大值；单轮时就是该轮值。结论限定为当前节点、CPU 集合、P、size、N 和轮次内的观测上限。它不表示：

- 内存控制器或总线的理论峰值；
- 扫描所有并行度后的机器绝对上限；
- 硬件实际总线读／写流量；
- DIMM、通道或内存健康状态正常的证明。

官方 man 也提醒，软件报告的 data moved 不必然等于实际 memory bandwidth used。怀疑硬件故障时，应结合同口径健康基线、其他节点对照以及平台 EDAC／RAS 等证据，不能由单个带宽值直接下结论。

## 可定位出处

- [lmbench(8)：parallelism、warmup、repetitions 与带宽解释边界](https://lmbench.sourceforge.net/man/lmbench.8.html)
- [bw_mem(8)：两列输出、size 后缀及 rd/wr/frd/fwr 语义](https://lmbench.sourceforge.net/man/bw_mem.8.html)
- [Debian Sources：lmbench 3.0-a9 bw_mem.c](https://sources.debian.org/src/lmbench/3.0-a9%2Bdebian.1-3/src/bw_mem.c)：`TYPE=int`、buffer 初始化、`get_n() * parallel`、stderr 和 decimal MB 的具体实现。

- 上游文件头的“32 byte stride”注释与代码不符；实际为每 4 个 int 取一个，即 4 字节访问、16 字节跨步，512 字节块内 32 次访问（512/16=32）。
- 压测进程从 `Popen` 返回起即进入异常清理保护，覆盖进入 `wait()` 前的启动窗口；清理发送信号前确认 leader 尚未回收，避免把已回收 PID 当作本次进程组。
