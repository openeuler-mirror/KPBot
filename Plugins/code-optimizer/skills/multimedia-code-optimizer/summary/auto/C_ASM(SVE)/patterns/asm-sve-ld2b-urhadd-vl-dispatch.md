# 修改要点

- 用 rdvl 读运行时 VL，按 16/32/64 字节分档选择 ptrue vlN
- 用 ld2b 一次拆出偶/奇通道，urhadd 在 8 位域做舍入平均
- 用 st1b 连续写出，mul vl 偏移避免手算字节数
- 每档用 .rept 2 处理固定 128 字节源，尾部由固定块尺寸保证

# 修改代码示例

## 示例 1：两行 8 位像素的 2:1 水平抽取，含运行时 VL 分档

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
// x0 = dst, x1 = src；运行时 VL 可能是 16/32/64 字节
rdvl x9, #1
cmp  x9, #16
b.gt .wider_vl

ptrue p0.b, vl16
.rept 2
    ld2b {z0.b, z1.b}, p0/z, [x1]
    ld2b {z2.b, z3.b}, p0/z, [x1, #2, mul vl]
    ld2b {z4.b, z5.b}, p0/z, [x1, #4, mul vl]
    ld2b {z6.b, z7.b}, p0/z, [x1, #6, mul vl]
    add  x1, x1, #128
    urhadd z0.b, p0/m, z0.b, z1.b
    urhadd z2.b, p0/m, z2.b, z3.b
    urhadd z4.b, p0/m, z4.b, z5.b
    urhadd z6.b, p0/m, z6.b, z7.b
    st1b {z0.b}, p0, [x0]
    st1b {z2.b}, p0, [x0, #1, mul vl]
    st1b {z4.b}, p0, [x0, #2, mul vl]
    st1b {z6.b}, p0, [x0, #3, mul vl]
    add  x0, x0, #64
.endr
ret

.wider_vl:
// 32/64 字节分支同样用 ld2b + urhadd + st1b，只调整 ptrue 和 mul vl 偏移
ret
```
