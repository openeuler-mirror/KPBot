# 修改要点

- 用 ldr d16 把 4 个 int16 装入 64 位，再用 sdot z0.d, z16.h, z16.h 做点积
- sdot 把乘加和归约合并，累加器用 .d 形式
- 4x4 块用四条 sdot 覆盖四行，无需标量循环
- 最后用 fmov 取 32 位结果

# 修改代码示例

## 示例 1：4x4 int16 块的平方和

### 修改前

```c
static int32_t ssd_4x4(const int16_t *a, intptr_t stride)
{
    int32_t sum = 0;
    for (int y = 0; y < 4; y++) {
        for (int x = 0; x < 4; x++)
            sum += a[x] * a[x];
        a += stride;
    }
    return sum;
}
```

### 修改后

```asm
// x0 = a, x1 = stride（字节）
movi v0.4s, #0
add  x1, x1, x1
ldr  d16, [x0]
ldr  d17, [x0, x1]
sdot z0.d, z16.h, z16.h
sdot z0.d, z17.h, z17.h
add  x0, x0, x1, lsl #1
ldr  d16, [x0]
ldr  d17, [x0, x1]
sdot z0.d, z16.h, z16.h
sdot z0.d, z17.h, z17.h
fmov w0, s0
ret
```
