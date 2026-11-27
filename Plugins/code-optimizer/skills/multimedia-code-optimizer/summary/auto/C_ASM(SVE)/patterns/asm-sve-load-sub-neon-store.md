# 修改要点

- 用 ptrue p0.h, vl8 固定 8 个 16 位 lane
- 用 ld1b {z.h} 把 8 个 8 位像素零扩展到 16 位
- 用 sub z.h 在 16 位域做差，避免 8 位回绕
- 用 NEON st1 {v.8h} 写 8 个半字，避免额外的 SVE 谓词和地址计算

# 修改代码示例

## 示例 1：8x16 块的逐元素像素差，SVE 计算 + NEON 存储

### 修改前

```c
static void sub_ps_8x16(int16_t *dst, intptr_t dstride,
                        const uint8_t *a, const uint8_t *b,
                        intptr_t astride, intptr_t bstride)
{
    for (int y = 0; y < 16; y++) {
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
lsl   x1, x1, #1
ptrue p0.h, vl8
.rept 8
    ld1b {z0.h}, p0/z, [x2]
    ld1b {z1.h}, p0/z, [x3]
    add  x2, x2, x4
    add  x3, x3, x5
    ld1b {z2.h}, p0/z, [x2]
    ld1b {z3.h}, p0/z, [x3]
    add  x2, x2, x4
    add  x3, x3, x5
    sub  z4.h, z0.h, z1.h
    sub  z5.h, z2.h, z3.h
    st1  {v4.8h}, [x0], x1
    st1  {v5.8h}, [x0], x1
.endr
ret
```
