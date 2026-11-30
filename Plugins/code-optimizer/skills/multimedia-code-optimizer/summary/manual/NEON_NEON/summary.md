# 通道前后换位可用 vextq_s16 替换 vcombine_s16

场景：NEON 实现里把向量的高半部与低半部交换，需要一次前后换位。

修改前：

```c
E1 = vcombine_s16(vget_high_s16(E_tmp), vget_low_s16(E_tmp));
```

修改后：

```c
E1 = vextq_s16(E_tmp, E_tmp, 4);
```

把取高低位再组合的逻辑改成一条 vextq_s16 直接拼接，减少指令数。
