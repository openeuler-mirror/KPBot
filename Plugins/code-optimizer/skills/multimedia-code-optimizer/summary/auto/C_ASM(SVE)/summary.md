<!-- simd-methods:toc:start -->
## 方法目录

1. [用运行时 VL 分档和去交织加载完成 2:1 抽取](#用运行时-vl-分档和去交织加载完成-21-抽取)
2. [用谓词化窄加载和移位加偏置把像素批量转成 16 位](#用谓词化窄加载和移位加偏置把像素批量转成-16-位)
3. [用 SVE 谓词加载/扩展减法配 NEON 存储桥接](#用-sve-谓词加载扩展减法配-neon-存储桥接)
4. [用 SVE 点积指令累加 int16 平方和](#用-sve-点积指令累加-int16-平方和)

<!-- simd-methods:toc:end -->

# 用运行时 VL 分档和去交织加载完成 2:1 抽取
- 场景：两行像素做 2:1 水平抽取，编译期不假定固定向量长度，需在 16/32/64 字节 VL 下都正确
- 手法：[patterns/asm-sve-ld2b-urhadd-vl-dispatch.md](patterns/asm-sve-ld2b-urhadd-vl-dispatch.md)

# 用谓词化窄加载和移位加偏置把像素批量转成 16 位
- 场景：逐像素执行 src << SHIFT - OFFSET 并写入 16 位输出，块宽小于一个 SVE 向量，固定 4x2 小核
- 手法：[patterns/asm-sve-narrow-load-shift-add.md](patterns/asm-sve-narrow-load-shift-add.md)

# 用 SVE 谓词加载/扩展减法配 NEON 存储桥接
- 场景：两个 8 位像素块逐元素相减并写入 16 位输出，SVE 负责计算、NEON 负责 8 个半字存储
- 手法：[patterns/asm-sve-load-sub-neon-store.md](patterns/asm-sve-load-sub-neon-store.md)

# 用 SVE 点积指令累加 int16 平方和
- 场景：int16 块逐元素平方和，块尺寸固定且行步长以字节给出
- 手法：[patterns/asm-sve-sdot-square-accumulate.md](patterns/asm-sve-sdot-square-accumulate.md)
