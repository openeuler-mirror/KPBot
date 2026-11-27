# 修改要点

- 用 ld1 一次读两行各 16 字节，uaddlp 把相邻两像素成对加到 16 位
- 两行的成对和再 add，避免 8 位中间结果溢出
- 用 uqrshrn/uqrshrn2 带舍入地窄化回 8 位并一次写出
- 用固定行数循环和后索引推进两行

# 修改代码示例

## 示例 1：64x64 到 32x32 的 2x2 盒式下采样

### 修改前

```c
static void scale2d_2to1(uint8_t *dst, const uint8_t *src, intptr_t stride)
{
    for (int y = 0; y < 64; y += 2) {
        for (int x = 0; x < 64; x += 2) {
            int sum = src[y * stride + x] + src[y * stride + x + 1]
                    + src[(y + 1) * stride + x]
                    + src[(y + 1) * stride + x + 1];
            dst[(y / 2) * 32 + x / 2] = (uint8_t)((sum + 2) >> 2);
        }
    }
}
```

### 修改后

```asm
// x0 = dst, x1 = src, x2 = stride；每轮处理两行，写出 32 字节
mov  w12, #32
1:
    ld1    {v0.16b-v3.16b}, [x1], x2
    sub    w12, w12, #1
    ld1    {v4.16b-v7.16b}, [x1], x2
    uaddlp v0.8h, v0.16b
    uaddlp v1.8h, v1.16b
    uaddlp v2.8h, v2.16b
    uaddlp v3.8h, v3.16b
    uaddlp v4.8h, v4.16b
    uaddlp v5.8h, v5.16b
    uaddlp v6.8h, v6.16b
    uaddlp v7.8h, v7.16b
    add    v0.8h, v0.8h, v4.8h
    add    v1.8h, v1.8h, v5.8h
    add    v2.8h, v2.8h, v6.8h
    add    v3.8h, v3.8h, v7.8h
    uqrshrn  v0.8b, v0.8h, #2
    uqrshrn2 v0.16b, v1.8h, #2
    uqrshrn  v1.8b, v2.8h, #2
    uqrshrn2 v1.16b, v3.8h, #2
    st1    {v0.16b-v1.16b}, [x0], #32
    cbnz   w12, 1b
ret
```
