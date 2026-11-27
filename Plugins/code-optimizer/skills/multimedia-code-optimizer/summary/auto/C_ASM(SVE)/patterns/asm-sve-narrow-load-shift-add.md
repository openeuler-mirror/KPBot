# 修改要点

- 用 ptrue p0.h, vl4 精确覆盖 4 个 16 位 lane
- 用 ld1b {z.h} 零扩展加载 4 个 8 位像素到 16 位 lane
- 用 lsl + add 合并移位和偏置，st1h 写回
- 两行共用同一谓词，后索引推进源和目标

# 修改代码示例

## 示例 1：4x2 像素到 16 位的移位加偏置

### 修改前

```c
static void pixel_to_short(const uint8_t *src, intptr_t src_stride,
                           int16_t *dst, intptr_t dst_stride)
{
    for (int y = 0; y < 2; y++) {
        for (int x = 0; x < 4; x++)
            dst[x] = (int16_t)((src[x] << SHIFT) - OFFSET);
        src += src_stride;
        dst += dst_stride;
    }
}
```

### 修改后

```asm
// x0=src, x1=srcStride, x2=dst, x3=dstStride
// z31 预置 OFFSET；SHIFT 为项目常量
ptrue p0.h, vl4
ld1b  {z0.h}, p0/z, [x0]
add   x0, x0, x1
ld1b  {z1.h}, p0/z, [x0]
lsl   z0.h, p0/m, z0.h, #SHIFT
lsl   z1.h, p0/m, z1.h, #SHIFT
add   z0.h, p0/m, z0.h, z31.h
add   z1.h, p0/m, z1.h, z31.h
st1h  {z0.h}, p0, [x2]
add   x2, x2, x3
st1h  {z1.h}, p0, [x2]
ret
```
