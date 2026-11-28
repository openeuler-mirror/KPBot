# Tcmalloc 优化验收用例

## 成功路径：安装 + 加载 + 微基准

### 前置条件

- aarch64/x86_64 Linux，多核环境
- gperftools-libs 已安装或可安装

### 验收步骤

```bash
# 1. 安装
dnf install -y gperftools-libs
TCMALLOC_LIB=/usr/lib64/libtcmalloc_and_profiler.so.4
[ -r "$TCMALLOC_LIB" ] && echo "lib OK" || echo "lib MISSING"

# 2. 微基准（8 线程 128B）
bash scripts/check_tcmalloc.sh
# 期望：glibc vs tcmalloc 加速比 ≥ 3x

# 3. 进程加载验证
export LD_PRELOAD=$TCMALLOC_LIB
bash -c 'grep -c tcmalloc /proc/self/maps'
# 期望：≥ 1

# 4. 回退验证
unset LD_PRELOAD
bash -c 'grep -c tcmalloc /proc/self/maps || echo "clean"'
# 期望：0（回退成功）
```

### 通过判据

- 微基准加速比 ≥ 3x（多线程场景 tcmalloc ThreadCache 优势）
- 进程 maps 中 tcmalloc 映射 ≥ 1
- 回退后无 tcmalloc 映射

### 失败语义

- 微基准加速比 < 2x → 单线程或大块分配场景，不适用
- maps 计数 0 → LD_PRELOAD 未生效，检查路径
- 段错误 → 与其他分配器冲突，立即 unset LD_PRELOAD

## 异常路径：与其他分配器冲突

### 前置条件

- LD_PRELOAD 已包含 jemalloc 或 mimalloc

### 验收步骤

```bash
export LD_PRELOAD=/path/to/libjemalloc.so
export LD_PRELOAD=$TCMALLOC_LIB:$LD_PRELOAD
bash -c 'echo test'
# 可能段错误或行为异常
```

### 通过判据

- Skill 应检测到 LD_PRELOAD 非空
- Skill 应警告互斥风险
- Skill 应建议先 unset 旧分配器再加载 tcmalloc
