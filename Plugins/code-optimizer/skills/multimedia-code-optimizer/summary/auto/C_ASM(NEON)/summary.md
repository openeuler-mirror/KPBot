<!-- simd-methods:toc:start -->
## 方法目录

1. [用去交织加载和舍入平均把两行 2:1 抽取合并成一条向量链](#用去交织加载和舍入平均把两行-21-抽取合并成一条向量链)
2. [用成对扩宽加法和舍入窄化实现 2x2 盒式下采样](#用成对扩宽加法和舍入窄化实现-2x2-盒式下采样)
3. [用窄加载和无符号扩宽减法把 8 位像素差写成 16 位](#用窄加载和无符号扩宽减法把-8-位像素差写成-16-位)
4. [用扩宽乘加和成对累加统计平方和与点积](#用扩宽乘加和成对累加统计平方和与点积)

<!-- simd-methods:toc:end -->

# 用去交织加载和舍入平均把两行 2:1 抽取合并成一条向量链
- 场景：两行连续像素各自做 2:1 水平抽取，输出为相邻两像素的舍入平均，源和目标都连续
- 手法：[patterns/asm-ld2-urhadd-2to1.md](patterns/asm-ld2-urhadd-2to1.md)

# 用成对扩宽加法和舍入窄化实现 2x2 盒式下采样
- 场景：2x2 像素块取平均 (sum+2)>>2，输出为源的一半宽高，行步长固定
- 手法：[patterns/asm-uaddlp-uqrshrn-box2x2.md](patterns/asm-uaddlp-uqrshrn-box2x2.md)

# 用窄加载和无符号扩宽减法把 8 位像素差写成 16 位
- 场景：两个 8 位像素块逐元素相减，结果写入 16 位输出，块宽是 8 的倍数
- 手法：[patterns/asm-usubl-widen-subtract.md](patterns/asm-usubl-widen-subtract.md)

# 用扩宽乘加和成对累加统计平方和与点积
- 场景：4x4 块逐像素累加和、平方和与两路点积，输出 32 位统计量
- 手法：[patterns/asm-umull-uadalp-ssim.md](patterns/asm-umull-uadalp-ssim.md)
