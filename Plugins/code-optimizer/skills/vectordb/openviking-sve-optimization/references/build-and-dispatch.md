# SVE 构建与运行时分派

## 1. 当前构建事实

- `src/CMakeLists.txt` 在非 x86 平台创建 `engine_index_native`，ARM 上链接 `third_party/krl`；没有 `-march`、`-mcpu` 或 SVE 选项。
- x86 通过 `OV_X86_BUILD_VARIANTS` 构建 `sse3/avx2/avx512` 变体，并用 Python 侧选择库；ARM 只构建一个 native 后端。
- `setup.py` 通过 CMake 构建 Python 扩展，`Makefile` 的 `build` 目标执行 `setup.py build_ext --inplace` 后再安装包；没有直接透传 SVE flags 的参数。
- `vector_base.h` 的 `OV_SIMD_SVE` 由 `__ARM_FEATURE_SVE` 决定，这是**编译期**宏，不是运行时能力。默认构建不会定义它。

先确认环境：

```bash
cat /proc/cpuinfo | grep -m1 -E 'Features|CPU part'
gcc --version
echo | gcc -march=armv8.2-a+sve -dM -E - | grep __ARM_FEATURE_SVE
```

运行时应分别确认 `AT_HWCAP` 的 SVE 位与 `AT_HWCAP2` 的 SVE2 位（两者是不同辅助向量中的不同位）；距离内核只需要 SVE 位，SVE2 位仅供可选的 `svqxtnb_*` 量化路径使用：

```c
#include <stdio.h>
#include <sys/auxv.h>
#include <asm/hwcap.h>

#ifndef HWCAP_SVE
#define HWCAP_SVE (1UL << 22)
#endif
#ifndef HWCAP2_SVE2
#define HWCAP2_SVE2 (1UL << 1)
#endif

int main(void) {
  const unsigned long hwcap = getauxval(AT_HWCAP);
  const unsigned long hwcap2 = getauxval(AT_HWCAP2);
  printf("SVE=%d SVE2=%d\n",
         (hwcap & HWCAP_SVE) != 0,
         (hwcap2 & HWCAP2_SVE2) != 0);
  return 0;
}
```

```bash
gcc probe_sve.c -o probe_sve && ./probe_sve
echo | gcc -march=armv8.2-a+sve2 -dM -E - | grep __ARM_FEATURE_SVE2
```

> `/proc/cpuinfo` 的 `Features` 与 `AT_HWCAP`/`AT_HWCAP2` 都是运行证据；编译器能接受 `-march=...+sve`/`...+sve2` 不代表当前机器能执行对应指令。Kunpeng-0xd01 基础版无 SVE，不能按其构建 SVE 二进制；SVE2 能力不能由 SVE 能力或 CPU 型号推断。

## 2. 方案 A：仅 SVE 部署（编译期分派）

适用：目标机器确定支持 SVE，或构建产物只在该机型发布。实现最简单，但二进制不可在非 SVE ARM 上运行。

在 `src/CMakeLists.txt` 中、`engine_index_native` 创建之后加入：

```cmake
option(OV_ENABLE_SVE "Build ARM engine with SVE distance kernels" OFF)

if(OV_PLATFORM_ARM AND OV_ENABLE_SVE)
    include(CheckCXXCompilerFlag)
    check_cxx_compiler_flag("-march=armv8.2-a+sve" OV_HAVE_SVE_FLAG)
    if(OV_HAVE_SVE_FLAG)
        target_compile_options(engine_index_native PRIVATE -march=armv8.2-a+sve)
    else()
        message(FATAL_ERROR "OV_ENABLE_SVE=ON but compiler does not accept -march=armv8.2-a+sve")
    endif()
endif()
```

- `-march=armv8.2-a+sve` 启用 SVE base，float L2/IP 与 int8 点积（`svdot_s32`）都可以在这个编译单元中使用。只有 `svqxtnb_*` 等 SVE2-only intrinsic 不能放进 base TU；需要时按方案 B 新建 `-march=armv8.2-a+sve2` 的独立编译单元，并验证目标硬件。
- 该 flags 作用于整个 `engine_index_native`，编译器的自动向量化也可能生成 SVE 指令；因此这是“整库要求 SVE”，不是“只有距离函数用 SVE”。
- float 与 int8 点积都使用 base SVE 目标；只有量化路径若引入 `svqxtnb_*` 才需要额外的 SVE2 编译单元，并把部署前提扩展到整机支持 SVE2。
- 方案 A 若为了可选的量化路径把整库目标提升到 `+sve2`，部署前提就变成“整机支持 SVE2”（编译期无回退）；这只能在发布机型确定支持 SVE2 时使用，不能拿它兼容仅有 SVE 的服务器。只要距离内核收益，保持 `+sve` 即可；混合形态优先用方案 B。
- 快速实验可以用干净的构建目录：

```bash
cd "$OV_ROOT"
rm -rf build
CXXFLAGS="-O3 -march=armv8.2-a+sve" python setup.py build_ext --inplace
```

但 `CXXFLAGS` 会影响所有 CMake target（包括 KRL、leveldb、spdlog）并依赖首次 configure；生产构建应使用上面的目标级选项或方案 B，不要把环境变量当正式接口。

## 3. 方案 B：通用 ARM 包（运行时分派，推荐）

适用：同一份 wheel/二进制要兼容非 SVE ARM。核心约束：**只有独立 SVE 编译单元可以带 SVE flags**，通用代码不能带。

### 3.1 文件布局

```text
src/index/detail/vector/common/sve/
├── space_sve.h          # 纯 C++ 声明，无 SVE 类型
├── space_sve.cpp        # 仅此文件用 -march=...+sve 编译（float L2/IP 与 int8 SDOT）
├── space_sve2_quant.cpp # 可选：仅此文件用 -march=...+sve2 编译（svqxtnb 量化）
└── sve_runtime.cpp      # HWCAP/HWCAP2 检测，普通 flags 编译
```

`space_sve.h`：

```cpp
#pragma once
#include <cstddef>
#include <cstdint>

namespace vectordb {

bool ov_sve_available();
bool ov_sve2_available();

float ov_l2_sqr_sve(const void* v1, const void* v2, const void* params);
float ov_inner_product_sve(const void* v1, const void* v2, const void* params);
int32_t ov_inner_product_int8_dot_sve(const void* v1, const void* v2,
                                      const void* params);

}  // namespace vectordb
```

`space_sve.cpp` 中实现 `l2_sqr_sve`/`inner_product_sve`/`inner_product_int8_sve`（导出 `ov_inner_product_int8_dot_sve`），只包含 `<arm_sve.h>`，用 `+sve` 目标编译。可选的 `space_sve2_quant.cpp` 才实现 `svqxtnb_*` 量化路径，用 `+sve2` 目标编译。int8 只导出原始 `int32_t` 点积，scale/norm 的外层计算仍留在 `space_int8.h`，避免把 L2/IP 语义复制到多个编译单元。`space_l2.h`/`space_ip.h`/`space_int8.h` 只在 `OV_HAVE_SVE_RUNTIME`（以及可选量化的 `OV_HAVE_SVE2_RUNTIME`）下包含 `sve/space_sve.h` 并在运行时分派时调用 `ov_*`。

`sve_runtime.cpp`：

```cpp
#include "index/detail/vector/common/sve/space_sve.h"

#if defined(__linux__) && defined(__aarch64__)
#include <sys/auxv.h>
#include <asm/hwcap.h>
#ifndef HWCAP_SVE
#define HWCAP_SVE (1UL << 22)
#endif
#ifndef HWCAP2_SVE2
#define HWCAP2_SVE2 (1UL << 1)
#endif
#endif

namespace vectordb {

bool ov_sve_available() {
#if defined(__linux__) && defined(__aarch64__)
  return (getauxval(AT_HWCAP) & HWCAP_SVE) != 0;
#else
  return false;
#endif
}

bool ov_sve2_available() {
#if defined(__linux__) && defined(__aarch64__)
  const unsigned long hwcap = getauxval(AT_HWCAP);
  const unsigned long hwcap2 = getauxval(AT_HWCAP2);
  // SVE2 内核同时含 SVE 指令；两者必须同时为真。
  return (hwcap & HWCAP_SVE) != 0 && (hwcap2 & HWCAP2_SVE2) != 0;
#else
  return false;
#endif
}

}  // namespace vectordb
```

- `HWCAP2_SVE2` 与 `HWCAP_SVE` 不是同一位：前者来自 `AT_HWCAP2`，后者来自 `AT_HWCAP`。不要用 `ov_sve_available()` 代替 `ov_sve2_available()`。
- 老内核可能不定义 `HWCAP2_SVE2`，此时按无 SVE2 处理（`#ifndef` 兜底），不要自行猜测位号之外的能力。

### 3.2 CMake 接入

在 `engine_index_native` 创建之后：

```cmake
option(OV_ENABLE_SVE_RUNTIME "Build optional SVE kernels with runtime dispatch" OFF)

if(OV_PLATFORM_ARM AND OV_ENABLE_SVE_RUNTIME)
    include(CheckCXXCompilerFlag)
    check_cxx_compiler_flag("-march=armv8.2-a+sve" OV_HAVE_SVE_FLAG)
    if(OV_HAVE_SVE_FLAG)
        add_library(ov_sve_kernels STATIC index/detail/vector/common/sve/space_sve.cpp)
        target_compile_options(ov_sve_kernels PRIVATE -O3 -fPIC -march=armv8.2-a+sve)
        target_include_directories(ov_sve_kernels PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
        set_target_properties(ov_sve_kernels PROPERTIES POSITION_INDEPENDENT_CODE ON)

        target_sources(engine_index_native PRIVATE index/detail/vector/common/sve/sve_runtime.cpp)
        target_link_libraries(engine_index_native PUBLIC ov_sve_kernels)
        target_compile_definitions(engine_index_native PRIVATE OV_HAVE_SVE_RUNTIME=1)

        # 可选量化路径使用 SVE2-only intrinsic（如 svqxtnb）：独立编译单元，独立能力门禁
        check_cxx_compiler_flag("-march=armv8.2-a+sve2" OV_HAVE_SVE2_FLAG)
        if(OV_HAVE_SVE2_FLAG)
            add_library(ov_sve2_kernels STATIC index/detail/vector/common/sve/space_sve2_quant.cpp)
            target_compile_options(ov_sve2_kernels PRIVATE -O3 -fPIC -march=armv8.2-a+sve2)
            target_include_directories(ov_sve2_kernels PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
            set_target_properties(ov_sve2_kernels PROPERTIES POSITION_INDEPENDENT_CODE ON)

            target_link_libraries(engine_index_native PUBLIC ov_sve2_kernels)
            target_compile_definitions(engine_index_native PRIVATE OV_HAVE_SVE2_RUNTIME=1)
        else()
            message(STATUS "SVE2 quantization kernels disabled: compiler lacks -march=armv8.2-a+sve2")
        endif()
    else()
        message(STATUS "SVE runtime dispatch disabled: compiler lacks -march=armv8.2-a+sve")
    endif()
endif()
```

- `space_sve.cpp` 与 `space_sve2_quant.cpp` 的自动向量化只影响各自编译单元；通用 `engine_index_native` 仍按基线 ARM 编译。SVE2 库中存在 SVE 指令（SVE2 是 SVE 超集），因此可选的 `OV_HAVE_SVE2_RUNTIME` 只在 `ov_sve2_available()` 为真时使用。
- 如果编译器不接受 `-march=armv8.2-a+sve2`，可尝试 `-march=armv8.5-a+sve2` 或 `-march=armv9-a`；仍不支持时保留 base SVE 的 float 与 int8 距离内核，可选的 SVE2 量化走标量。
- `space_sve.cpp`/`space_sve2_quant.cpp` 不要包含 OpenViking 的重头文件；只包含自己的头文件与 `<arm_sve.h>`，避免把业务代码拖进 SVE/SVE2 编译单元。
- 如果链接器因静态库未被引用而丢弃 SVE/SVE2 对象，确认 `ov_*` 函数确实被通用代码引用；必要时在 SVE/SVE2 源文件中使用正常的外部符号（不要加 `static`）。

### 3.3 分派写法

```cpp
#if defined(OV_HAVE_SVE_RUNTIME)
#include "index/detail/vector/common/sve/space_sve.h"
#endif

// L2Space 构造器
#if defined(OV_SIMD_SVE)
    metric_func_ = l2_sqr_sve;
#elif defined(OV_HAVE_SVE_RUNTIME)
    metric_func_ = ov_sve_available() ? ov_l2_sqr_sve : l2_sqr_neon;
#elif defined(OV_SIMD_NEON)
    metric_func_ = l2_sqr_neon;
#elif defined(OV_SIMD_AVX512)
    ...
```

- 方案 B 下通用 TU 不定义 `OV_SIMD_SVE`（也不定义 `__ARM_FEATURE_SVE2`），只有 `OV_HAVE_SVE_RUNTIME`/`OV_HAVE_SVE2_RUNTIME`；不要在同一份源码里同时走方案 A 的头文件内联 SVE 定义，否则符号/编译单元边界会混乱。
- float 与 int8 距离分支都用 `ov_sve_available()`；`space_int8.h` 的分派点在 `inner_product_distance_int8`/`l2_distance_int8` 内部，选择 `ov_inner_product_int8_dot_sve` 时使用与 float 相同的 `HWCAP_SVE` 能力位。该函数只返回原始 int32 点积，scale/norm 仍由 `space_int8.h` 计算。只有可选的 SVE2 量化路径才使用 `ov_sve2_available()`（其内部已交叉校验 `HWCAP_SVE`）。
- 如果运行时选择结果在对象生命周期内不变，优先在 `L2Space`/`InnerProductSpace` 构造器里选好函数指针；int8 可以把 `ov_sve2_available()` 结果缓存到函数局部静态布尔（C++11 起线程安全），不要把 `getauxval` 放进内层循环。

### 3.4 其他运行时检测方式

- Clang 提供 `__builtin_cpu_supports("sve")`/`__builtin_cpu_supports("sve2")`；GCC 的 AArch64 没有这个 builtin（C++ 下直接报 `not declared`，C 下到链接期失败），不要写成 GCC 可用。主线探测仍用 `getauxval`，若在 Clang 下使用该 builtin，必须固定编译器版本并验证其返回值与 `HWCAP`/`HWCAP2` 一致；不要把 `sve` 的检测结果用于 `sve2`。
- `prctl(PR_SVE_GET_VL)` 可读当前 VL，但代码本身应长度无关；不要为了“固定 VL”调用 `PR_SVE_SET_VL`，除非有独立实验证明收益且不影响进程其他库。
- 不要把 `__ARM_FEATURE_SVE`（编译期）误用作运行时判断；它只能决定“这份代码是否编译 SVE 分支”。

## 4. 编译目标与 flags 选择

| 目标 | 建议 | 说明 |
| --- | --- | --- |
| Kunpeng-0xd03 | float 与 int8 距离内核都用 `-march=armv8.2-a+sve`（base SVE）；可选的 `svqxtnb` 量化按编译器支持选择 `-march=armv8.2-a+sve2`/`armv8.5-a+sve2`/`armv9-a` | 距离内核只需要 `HWCAP_SVE`；是否可用 SVE2 以 `HWCAP2_SVE2` 为准，不按 CPU 型号推断；SVE2-only 内核独立 TU |
| Kunpeng-0xd06 | 同上；SVE 宽度可能为 256 位 | 代码必须 `svcntw()`，不能假设 256 位 |
| Kunpeng-0xd01 基础版 | 不启用 SVE/SVE2 | 硬件无 SVE，SVE 二进制会 SIGILL |
| 未知 ARM | 先探测 `HWCAP`/`HWCAP2`，再选择；保守用 NEON 回退 | 不按 CPU 系列名猜测 ISA |

- `-march=armv8.2-a+sve` 与 `-march=armv8.2-a+sve2` 是两档目标：base SVE 编译单元承载 float 与 int8 距离内核；含 `svqxtnb_*` 等 SVE2-only intrinsic 的量化单元不能退回到 `+sve`，也不能给 base SVE 编译单元盲目加 `+sve2`（自动向量化可能生成 SVE2-only 指令）后仍在只查 `HWCAP_SVE` 的分派点调用它。
- `-msve-vector-bits=256` 只在目标 VL 固定且经过验证时使用；它会牺牲可移植性，且与长度无关代码的收益关系需要实测。
- 不要在全局追加 `-ffast-math` 来“帮助”向量化；它会改变 NaN/Inf、舍入和收缩行为，使正确性验证失去意义。
- `-O3` 与 `-O2` 都可能是最优；用同一份源码、同一数据做对照，不要只凭优化级别判断。

## 5. 确认 SVE 真的被编译和执行

### 5.1 编译证据

```bash
# 查看实际编译命令（setup.py 已设置 CMAKE_VERBOSE_MAKEFILE=ON）
grep -R -- "-march=armv8.2-a+sve" build/ 2>/dev/null | head

# 查看目标文件/动态库中的 SVE 指令
objdump -d -C openviking/storage/vectordb/engine/_native*.so \
  | grep -E 'fmla[[:space:]]+z|faddv[[:space:]]+s|sdot[[:space:]]+z|whilelt[[:space:]]+p|ptrue[[:space:]]+p|ld1w[[:space:]]+z'
```

预期可见 `fmla z*.s, p*/m, z*.s, z*.s`、`faddv s*, p*, z*.s`、`whilelt p*.s`；int8 内核编进 base SVE 产物后应同时出现 `sdot z*.s, z*.b, z*.b`。只有可选的 SVE2 量化产物才应出现 `sqxtnb` 等 SVE2-only 指令；若 base SVE 产物里出现这些指令，说明 SVE2 代码被编进了错误的编译单元或 flags 被全局追加，必须修正而不是继续调代码。若完全没有 SVE 指令，先检查宏/flags。

### 5.2 运行证据

```bash
perf record -g -- .venv/bin/python -m benchmark.vectordb_perf.run ... --profile smoke
perf report --stdio | grep -E 'l2_sqr|inner_product|search_knn'
```

- 若距离函数被内联，perf 可能只显示 `BruteforceSearch::search_knn`；用 `perf annotate` 查看该符号内的 SVE 指令与占比。
- 在独立微基准中可以直接对 `l2_sqr_sve`/`inner_product_int8_sve` 取样，确认执行路径与 ns/vector。
- 对非 SVE 机器，必须验证回退路径不执行 SVE 指令；可用不启用 SVE 的构建产物运行同一测试，或在有非 SVE ARM 的环境执行。
- 对无 SVE 的机器，必须验证 int8 走标量且不执行 `SDOT`：在不启用 SVE 的基线构建（`OV_HAVE_SVE_RUNTIME` 未定义）以及测试驱动显式选择标量分支两种条件下复跑 int8 矩阵；有条件时在真实无 SVE 机器上执行。
- 对可选 SVE2 量化路径，另需验证 `HWCAP2_SVE2` 为假时不执行 `sqxtnb` 等 SVE2-only 指令，并回退到标量或 base SVE 版本。

## 6. 常见构建陷阱

| 陷阱 | 现象 | 处理 |
| --- | --- | --- |
| 只改头文件不加 flags | `OV_SIMD_SVE` 分支未编译，性能不变 | 检查 `-dM` 与编译日志 |
| 全局 `CXXFLAGS` 带 SVE 打 wheel | 非 SVE 机器 SIGILL | 用方案 B；或明确要求 SVE 机型 |
| 方案 B 的 SVE 源文件被通用 flags 编译 | `__ARM_FEATURE_SVE` 未定义，符号缺失或回退 | 只给 `ov_sve_kernels` 加 SVE flags |
| SVE2-only 源文件被 base SVE flags 编译 | `svqxtnb_*` 不可用，编译失败或符号缺失 | 单独 `ov_sve2_kernels` + `-march=...+sve2` |
| base SVE 源文件被 `+sve2` flags 编译 | 自动向量化可能生成 SVE2-only 指令，分派只查 `HWCAP_SVE` 时 SIGILL | 保持 base/SVE2 两档编译单元与两档能力检查一致 |
| 只查 `HWCAP_SVE` 就调用 SVE2-only 量化内核 | 无 SVE2 的机器执行 `sqxtnb` 等 → SIGILL | `ov_sve2_available()` 检查 `AT_HWCAP2` 的 `HWCAP2_SVE2`，并交叉校验 `HWCAP_SVE` |
| 把 `__ARM_FEATURE_SVE2` 当作 `svdot_s32` 的必需守卫 | int8 内核被错误排除在 base SVE 构建之外 | 用 `__ARM_FEATURE_SVE` + `+sve` TU + `HWCAP_SVE` |
| SVE/SVE2 源文件包含业务头文件 | 头文件内的非 SVE 代码也被 SVE 编译，污染/膨胀 | 只包含必要声明 |
| 每次距离调用都 `getauxval` | 系统调用/PLT 开销进入内层循环 | 构造器缓存函数指针或缓存布尔值 |
| 用 `svptrue` 处理尾部 | 越界/SIGSEGV | `svwhilelt_*_u64` |
| 编译期 SVE 但运行时 VL 被改变 | 若代码写死 lane 数会错 | 保持长度无关；不要写死 VL |
