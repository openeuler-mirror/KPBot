# 调用形态证据：objdump 判据与 libevent 标定产物

## 0. 先分清“形态”与“成本”

- **调用形态**：编译器/链接器为一次 C 调用生成的指令序列（直接 `bl`、PLT 跳转、GOT 间接、
  函数指针）。由编译与链接决定，可以从产物读出来。
- **成本**：这条形态在目标机器上实际付出的周期、访存、分支预测代价。只能测。

形态差异是机制前提：形态没变，链接方式不可能通过“调用成本”这条路径制造差异。反过来，
形态变了也不代表成本变了——标定案例里 9755 形态侧未取证，方向观察为“无明显变化”，正式判定未定（不能写“不敏感”）。

## 1. 产物身份

| 文件 | 产物形态 | 架构 | 链接方式 | 函数 | 入口 |
|---|---|---|---|---|---|
| `KP950-libevent_core-evbuffer_add.asm` | 共享库 `./build/lib/libevent_core-2.1.so.7`（第 2 行） | aarch64 | 动态 | `evbuffer_add` | `0xaf24`（第 11 行） |
| `evbuffer_add_static.asm` | 可执行文件片段，无 `file format` 头 | aarch64（指令判读） | 静态 | `evbuffer_add` | `0x40a5f0`（第 1 行） |
| `evbuffer_add_static_9755.asm` | 可执行文件片段，无 `file format` 头 | x86-64（`push %r15`，第 2 行） | 静态 | `evbuffer_add` | `0x40b4c0`（第 1 行） |
| `evbuffer_invoke_callbacks_static.asm` | 可执行文件片段 | aarch64 | 静态 | `evbuffer_invoke_callbacks_` | `0x408444`（第 1 行） |
| `evbuffer_invoke_callbacks_static_9755.asm` | 可执行文件片段 | x86-64 | 静态 | `evbuffer_invoke_callbacks_` | `0x409180`（第 1 行） |

架构判读方式：`stp x29, x30` 属 aarch64，`push %r15`、`movabs` 属 x86-64。四份静态文件
都没有 `file format` 头，编译器版本、构建命令、产物哈希在素材中均未记录——这是复验时要
补的构建身份，不是可以推断的已知量。

## 2. 判据表（形态 → 含义）

| 指令形态 | 含义 | 注意 |
|---|---|---|
| `bl <sym>@plt>` / `call <sym>@plt>` | 经 PLT 桩，符号在运行期解析，调用点间接跳转 | 只说明该符号是动态导入，不能推出 libc 是否静态 |
| `bl <sym>` / `call <sym>` | 链接期已解析的直接调用 | 只说明符号在本次链接内可解析 |
| `adrp; ldr [GOT]; ldr [x2,#0x18]; blr` | 取符号地址 → 取结构体成员 → 间接跳转 | PIC 下默认可见性的全局数据典型形态 |
| `adrp; ldr [x2,#0x408]; blr` | 直接寻址全局函数指针（页内偏移） | 非 PIC 可执行文件的典型形态 |
| `call *off(%rip) # <sym>+0x18` | x86-64 直接间接调用到结构体成员 | objdump 会把目标符号写进注释 |

判据单位是“**同一个 C 调用点**在两种链接方式下的形态”，不是“整个产物里哪种指令多”。

## 3. 950：动态 .so 与静态可执行文件逐点对照

### 3.1 同源同 flag 的强证据

两侧 `evbuffer_add` 的前 10 条指令逐条对应（动态第 12–21 行 / 静态第 2–11 行）：同样的
`stp x29, x30, [sp, #-80]!`、`mov x29, sp`、寄存器保存顺序，直到
`ldr x1, [x0, #48]` 与 `cbz x1, <返回分支>`；结构体字段偏移 `+48`、`+56`、`+24`、`+16`
两侧一致。前 10 条一致只能作辅助证据：不同提交或不同 flag 也可能产生相同序言；必须先核对
源码 commit、编译器版本与实际编译命令，序言对照仅作辅助，不能单独证明同源同 flag。

### 3.2 调用点对照

| 调用点 | 动态（950 .so） | 静态（950 可执行文件） | 判读 |
|---|---|---|---|
| `event_mm_malloc_` | `bl 75b0 <event_mm_malloc_@plt>`（第 67 行；另见 125、154 行） | `bl 41f284 <event_mm_malloc_>`（第 56 行；另见 112、141 行） | 库导出函数：动态走 PLT，静态链接期解析为直接调用 |
| `evbuffer_chain_insert` | `bl aa50 <evbuffer_chain_insert>`（第 87、168 行） | `bl 40a140 <evbuffer_chain_insert>`（第 76、155 行） | 库内 hidden 符号：两侧都是直接调用 |
| `evbuffer_invoke_callbacks_` | `bl 8cb0 <evbuffer_invoke_callbacks_>`（第 93 行） | `bl 408444 <evbuffer_invoke_callbacks_>`（第 82 行） | 同上 |
| `memcpy` | `bl 7510 <memcpy@plt>`（第 83、176、195 行） | `bl 4071f0 <memcpy@plt>`（第 72、163、182 行） | 两侧都经 PLT，形态未变 |
| `memmove` | `bl 7540 <memmove@plt>`（第 206 行） | `bl 407200 <memmove@plt>`（第 193 行） | 同上 |

### 3.3 锁回调路径（默认可见性全局数据）

| 位置 | 动态（950 .so） | 静态（950 可执行文件） |
|---|---|---|
| lock | `adrp x2, 4f000`；`ldr x2, [x2, #3944]`；`mov w0, #0`；`ldr x2, [x2, #24]`；`blr x2`（第 22–26 行） | `adrp x2, 450000`；`mov w0, #0`；`ldr x2, [x2, #1032]`；`blr x2`（第 12–15 行） |
| unlock | 同前缀 + `ldr x2, [x2, #32]`；`blr x2`（第 97–101 行） | `adrp x2, 450000`；`ldr x2, [x2, #1040]`；`blr x2`（第 86–89 行） |

判读：

- 两处都在 `buf->lock`（`+48`）非空时进入，调用的是同一对函数指针。
- 动态侧多一次载入：先经 GOT 取符号地址，再取 `+0x18`/`+0x20` 字段；静态侧一次载入直接
  取到字段。字段偏移由 9755 静态产物的 objdump 注释交叉确认：
  `evthread_lock_fns_+0x18`（第 16 行）与 `evthread_lock_fns_+0x20`（第 98 行），正是
  动态产物的 `#24`/`#32`。
- `evbuffer_invoke_callbacks_static.asm` 里同一对字段以相同形态出现（`#1032`/`#1040`，
  第 19–24、31–36 行），说明这不是单个函数里的偶发现象。

### 3.4 没变的部分同样重要

内部 hidden 符号（`evbuffer_chain_insert`、`evbuffer_invoke_callbacks_`、
`evbuffer_run_callbacks` 尾跳转见 `evbuffer_invoke_callbacks_static.asm` 第 14 行）在两种
链接方式下都是直接 `bl`/`b`。因此“静态链接把所有调用都变直接了”这个说法不成立：变的只是
**默认可见性符号**的寻址方式，库内 hidden 符号两侧一致；把它当普遍结论会写错机制。

## 4. 9755：静态侧能看到什么、缺什么

静态产物是 x86-64，能看到与 950 静态侧同构的现象：

- `call *0x28f2a(%rip)        # 434418 <evthread_lock_fns_+0x18>`（第 16 行）、
  `call *0x28de7(%rip)        # 434420 <evthread_lock_fns_+0x20>`（第 98 行）：函数指针
  从数据段直接取，无 GOT 中转。
- `call 420ad0 <event_mm_malloc_>`（第 65 行）、`call 40aed0 <evbuffer_chain_insert>`
  （第 88 行）、`call 409180 <evbuffer_invoke_callbacks_>`（第 93 行）：直接调用。
- `call 408310 <memcpy@plt>`（第 84、180、204 行）、`call 408450 <memmove@plt>`
  （第 197 行）：仍经 PLT。
- `evbuffer_invoke_callbacks_static_9755.asm` 复现同一模式：`event_deferred_cb_schedule_`
  直接调用（第 15 行）、锁/解锁以 `evthread_lock_fns_+0x18/+0x20` 调用（第 22、32 行）、
  `bufferevent_incref` 直接调用（第 27 行）。

**缺的是 9755 的动态产物**：素材里没有 9755 的动态反汇编，因此“9755 的调用形态是否因链接
方式改变”没有证据。判定只能写“计时方向未变（仅单点，未达判定门槛）”，正式判定未定；不能写“形态没变”。

## 5. 自己做复验时的对照步骤

1. 先核对源码 commit、编译器版本与实际编译命令确认同源同 flag；再对齐函数入口与前 10 条
   指令作辅助检查。
2. 列出全部调用点（`bl ` / `call `），按符号分三类：库导出函数、库内 hidden、libc。
3. 对同一个 C 调用点做“两侧形态”表，写清行号。
4. 对同一结构体字段做偏移表（本例 `+48`/`+56`/`+24`），确认数据布局未变。
5. 只在同 ISA 内比较指令形态；跨 ISA 只比语义，不比条数。
6. 需要确认 GOT 槽语义时用 `readelf -r`；素材不含重定位表，本节只能按指令位置描述。

取函数反汇编的命令：

```bash
objdump -d --no-show-raw-insn build/lib/libevent_core-2.1.so.7 \
  | sed -n '/<evbuffer_add>:/,/^$/p'
objdump -d --no-show-raw-insn ./<静态产物> | sed -n '/<evbuffer_add>:/,/^$/p'
```

## 6. 误判清单

| 误判 | 为什么错 | 正确做法 |
|---|---|---|
| 出现 `@plt` 就说明 libc 是动态链接 | glibc 的 `memcpy` 等是 IFUNC，静态链接也可能保留 PLT 形态 | 用 `file`/`ldd`/`readelf -d` 判链接边界 |
| 直接 `bl` 就说明一定是静态链接 | 同 DSO 内 hidden 符号本来就是直接调用 | 先看符号可见性与所在 DSO |
| 动态产物多一条指令就说明更慢 | 形态差异不等于成本差异 | 同机 A/B 实测，必要时加 perf 计数 |
| GOT 两级一定是链接方式造成的 | PIC、可见性、编译选项都会影响 | 单点对照（`-Bsymbolic`/`-fvisibility`/`-fno-plt`） |
| 跨架构比指令条数 | ISA 不同，条数不可比 | 只比同 ISA，跨 ISA 只比语义 |

## 7. 待验证

- 锁回调路径多出的一次载入对成本的贡献未测（没有 perf 计数证据）。
- `-fno-plt`、`-Bsymbolic`、bind-now 会改变上述形态，本案例未执行。
- GOT 槽的具体重定位类型需 `readelf -r` 确认；素材无重定位信息。
- 9755 动态产物缺失，“不敏感”的机制侧未闭环。
