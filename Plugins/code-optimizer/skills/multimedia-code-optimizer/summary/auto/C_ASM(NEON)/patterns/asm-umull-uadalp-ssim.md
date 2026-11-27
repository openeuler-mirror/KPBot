# 修改要点

- 用 ld1 8 字节一次读两路像素，每条加载覆盖相邻两个 4x4 块的对应行
- 用 umull 把 8 位乘积累加到 16 位，uaddlp/uadalp 再成对累加到 32 位
- 平方和与点积各用独立累加器，最后 addp 横向合并
- 把两个 4x4 块并行处理，减少标量循环和中间标量

# 修改代码示例

## 示例 1：4x4 块的和、平方和、点积统计

### 修改前

```c
static void ssim_4x4x2(const uint8_t *pix1, intptr_t stride1,
                      const uint8_t *pix2, intptr_t stride2,
                      uint32_t sums[2][4])
{
    for (int z = 0; z < 2; z++) {
        uint32_t s1 = 0, s2 = 0, ss = 0, s12 = 0;
        for (int y = 0; y < 4; y++) {
            for (int x = 0; x < 4; x++) {
                uint32_t a = pix1[x + y * stride1];
                uint32_t b = pix2[x + y * stride2];
                s1 += a;
                s2 += b;
                ss += a * a + b * b;
                s12 += a * b;
            }
        }
        sums[z][0] = s1;
        sums[z][1] = s2;
        sums[z][2] = ss;
        sums[z][3] = s12;
        pix1 += 4;
        pix2 += 4;
    }
}
```

### 修改后

```asm
// x0=pix1, x1=stride1, x2=pix2, x3=stride2, x4=sums
// 每条 8 字节加载同时取得相邻两个 4x4 块的对应行。
ld1   {v0.8b}, [x0], x1
ld1   {v1.8b}, [x0], x1
ld1   {v2.8b}, [x0], x1
ld1   {v3.8b}, [x0], x1
ld1   {v4.8b}, [x2], x3
ld1   {v5.8b}, [x2], x3
ld1   {v6.8b}, [x2], x3
ld1   {v7.8b}, [x2], x3

umull  v16.8h, v0.8b, v0.8b
umull  v17.8h, v1.8b, v1.8b
uaddlp v30.4s, v16.8h
uadalp v30.4s, v17.8h
umull  v24.8h, v0.8b, v4.8b
umull  v25.8h, v1.8b, v5.8b
uaddlp v31.4s, v24.8h
uadalp v31.4s, v25.8h

uaddl  v28.8h, v0.8b, v1.8b
uaddl  v29.8h, v4.8b, v5.8b
uaddw  v28.8h, v28.8h, v2.8b
uaddw  v29.8h, v29.8h, v6.8b
uaddw  v28.8h, v28.8h, v3.8b
uaddw  v29.8h, v29.8h, v7.8b
uaddlp v28.4s, v28.8h
uaddlp v29.4s, v29.8h
addp   v28.4s, v28.4s, v28.4s
addp   v29.4s, v29.4s, v29.4s
ret
// 其余行同理累加；最后对 v30/v31 做横向合并并写回统计量
```
