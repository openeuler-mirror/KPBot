# 修改要点

- 用 ld2 一次加载偶/奇两路，省掉逐元素取相邻像素
- 用 urhadd 在 8 位域内完成 (a+b+1)>>1，不做扩宽
- 用后索引指针一次推进 32 字节，两段用 .rept 展开
- 用 st1 连续写出 4 个结果向量，尾部由固定块尺寸保证

# 修改代码示例

## 示例 1：两行 8 位像素的 2:1 水平抽取

### 修改前

```c
static void scale1d_2to1(uint8_t *dst, const uint8_t *src)
{
    const uint8_t *row0 = src;
    const uint8_t *row1 = src + 128;
    for (int x = 0; x < 128; x += 2) {
        int a = row0[x] + row0[x + 1];
        int b = row1[x] + row1[x + 1];
        dst[x >> 1] = (uint8_t)((a + 1) >> 1);
        dst[64 + (x >> 1)] = (uint8_t)((b + 1) >> 1);
    }
}
```

### 修改后

```asm
// x0 = dst, x1 = src；每轮处理 128 字节源，写出 64 字节
.rept 2
    ld2  {v0.16b, v1.16b}, [x1], #32
    ld2  {v2.16b, v3.16b}, [x1], #32
    ld2  {v4.16b, v5.16b}, [x1], #32
    ld2  {v6.16b, v7.16b}, [x1], #32
    urhadd v0.16b, v0.16b, v1.16b
    urhadd v1.16b, v2.16b, v3.16b
    urhadd v2.16b, v4.16b, v5.16b
    urhadd v3.16b, v6.16b, v7.16b
    st1  {v0.16b-v3.16b}, [x0], #64
.endr
ret
```
