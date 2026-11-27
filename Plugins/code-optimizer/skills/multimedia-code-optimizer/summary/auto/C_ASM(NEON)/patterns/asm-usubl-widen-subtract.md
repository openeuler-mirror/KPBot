# 修改要点

- 用 ld1 {v.8b} 一次读 8 个像素，usubl 直接得到 16 位差值
- 用 st1 {v.8h} 写半字，输出步长按半字换算成字节
- 固定块用 .rept 展开，后索引同时推进源和目标
- 差值符号由 16 位二补码承载，不额外做饱和

# 修改代码示例

## 示例 1：8x8 块的逐元素像素差

### 修改前

```c
static void sub_ps_8x8(int16_t *dst, intptr_t dstride,
                       const uint8_t *a, const uint8_t *b,
                       intptr_t astride, intptr_t bstride)
{
    for (int y = 0; y < 8; y++) {
        for (int x = 0; x < 8; x++)
            dst[x] = (int16_t)(a[x] - b[x]);
        a += astride;
        b += bstride;
        dst += dstride;
    }
}
```

### 修改后

```asm
// x0=dst, x1=dstride（半字）, x2=a, x3=b, x4=astride, x5=bstride
lsl  x1, x1, #1
.rept 4
    ld1   {v0.8b}, [x2], x4
    ld1   {v1.8b}, [x3], x5
    ld1   {v2.8b}, [x2], x4
    ld1   {v3.8b}, [x3], x5
    usubl v4.8h, v0.8b, v1.8b
    usubl v5.8h, v2.8b, v3.8b
    st1   {v4.8h}, [x0], x1
    st1   {v5.8h}, [x0], x1
.endr
ret
```
