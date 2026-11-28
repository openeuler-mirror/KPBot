# 测试矩阵（S5）

矩阵覆盖六类风险，每行都有可复现命令与断言；数字均为案例参数，条件见正文标注；标定素材未随仓分发。

## 1. 原则

- **先红后绿**：每层先写失败测试、确认编译或断言失败，再实现；避免"写完才发现测的是旧路径"。
- **一条断言对应一条语义不变项**：S3 的不变清单必须能在矩阵里找到对应行，找不到就补测试或缩小改造范围。
- **超时即失败**：所有等待都有上界，超时按失败处理，不得用重试掩盖。
- **异步与同步对照**：凡是能走同步路径的场景，异步结果必须与同步逐字段一致。

## 2. 矩阵总表

| ID | 层 | 场景 | 失败判据 |
|---|---|---|---|
| T1 | L1 完成队列 | 回调落在 event loop 线程；Stop 后 Post 被拒 | handler 线程错、Stop 后仍回调、析构泄漏 fd |
| T2 | L2 dispatcher | 异步 HMSET/HMGET 与同步语义一致 | 值/存在标记/错误文本不一致，回调超时 |
| T3 | L4 状态机 | 同连接流水线保持执行与回复顺序 | 期望字节不匹配、回复交错 |
| T4 | L4 生命周期 | RPC 在途断开而不崩溃、不写错 fd | 崩溃、UAF、超时、停机挂起 |
| T5 | L3/L2 语义 | 后端超时、连接失败、Redis 错误回复保持原语义 | 错误文本或 RESP 包装变化 |
| T6 | L1/L4 停机 | 有在途 RPC 时安全停机 | 崩溃、挂起、回调访问已销毁对象 |
| T7 | 全域 | ASAN/LSan 覆盖生命周期与并发 | ASAN/LSan/UAF/double-free 报告 |
| T8 | 全域 | 全量单元回归 | 任一用例失败 |
| T9 | 集成 | proxy + datanode 真实 socket 冒烟 | 命令结果不符、进程起不来 |

## 3. T1 完成队列

构造：把队列挂到独立 event_base；生产者线程 Post 一条记录；handler 内断言线程 id 与 event loop 线程相等、记录字段原样（构造值 `fd=11`、`connection_id=22`、status OK、reply `"+OK\r\n"`），然后 `event_base_loopbreak` 收尾。

断言：handler 在 event loop 线程执行；字段无损；Stop 之后 `Post` 返回 false 且 handler 不再被调用；析构后无 fd 泄漏（用 `/proc/<pid>/fd` 计数、fd 复用或 close 拦截复核；ASAN/LSan 只用于内存与 UAF，不跟踪 fd）。

## 4. T2 typed async dispatcher 等价性

构造：提供一个 `AwaitAsync` 辅助——用 promise/future 包装完成回调，等待上界 3 秒，超时返回错误而不是无限阻塞。

断言：先异步 HMSET 再异步 HMGET，与同步路径结果一致；HMGET 返回命中值与未命中值都要正确（案例期望 `{"value0", ""}` 与 `{true, false}`）。提交失败（请求构造失败）时**不触发回调**。

## 5. T3 同连接流水线顺序

构造：真实 socket 连到 proxy，一次性发出三条命令（案例：两次 HMSET 写同一 field，再 HMGET 读回），按 RESP 精确读取字节。

期望字节（案例）：

```text
+OK\r\n
+OK\r\n
*1\r\n$6\r\nsecond\r\n
```

断言：回复顺序与请求顺序一致，读取内容为第二条写入的值；不允许出现回复交错或提前回复。这是"每连接最多 1 在途"最直接的回归。

## 6. T4 在途断开

构造：用可控/桩后端（或故障注入）让第一条 RPC 停在“已发送未返回”；客户端立即关闭 socket；重连后确认新连接**复用同一 fd**（连接日志或 `/proc/<pid>/fd` 跟踪），再释放旧响应。

断言：旧响应不会写入复用后的 fd、不会发给新连接；新连接 PING 正常；进程不崩溃、无 UAF；停机在超时内完成。普通断开 + 固定等待无法替代：它不能保证 RPC 在途，也不能保证旧完成发生在新连接复用 fd 之后。

## 7. T5 后端超时/错误语义

构造：在真实 datanode 前置故障点或注入配置（案例：`storage_rpc_timeout_ms=1000`、`storage_rpc_max_retry=1`），分别制造 RPC 超时、连接失败、Redis 错误回复。

断言：错误文本、RESP 包装（`-ERR ...` 或原有包装）与同步路径逐字一致；错误后连接状态机继续推进（下一条命令仍可执行）；不因为错误路径重复回调。

## 8. T6 停机安全

构造：发起一批在途请求后立即停止 proxy（`Stop` + `Join`）。

断言：进程退出不挂起；已进入完成队列但未处理的记录随队列销毁；回调不访问已销毁的 worker/连接；没有"Post after Stop"的崩溃。

## 9. T7 ASAN/LSan 门禁

案例命令（换仓时按构建系统替换，语义保留）：

```bash
cmake -S . -B build-asan -DENABLE_ASAN=ON -DDISABLE_JEMALLOC=ON \
  -DENABLE_STATIC_LIBSTDCXX=OFF -DENABLE_BRPC=ON
cmake --build build-asan -j32 --target unittest
ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 timeout 120 ./build-asan/unittest \
  --gtest_filter=WorkerCompletionQueueTest.*:YcsbProxyIntegrationTest.*:ProxyAsyncIntegrationTest.*
```

断言：退出码 0，无 ASAN、LSan、UAF、double-free 报告。TSAN 可用时补一轮并发检查。

## 10. T8/T9 回归与集成

T8：`./build.sh` 后跑全量单元测试，超时上界 600 秒，要求全绿且无新增警告。

T9：复用仓库既有集成脚本骨架（案例 `test_integration.sh`，299 行）——`set -euo pipefail`、`assert_eq`、启动前 `wait_ready`（sleep 3）、`trap cleanup EXIT`、split（proxy + datanode，端口 16666/17777）与 all-in-one 两个场景。可直接复用的检查：PING、SET/GET、MSET/MGET、HSET/HGET、二进制值往返（案例期望 hex `616c70686100626574610d0a67616d6d612064656c7461`）。

需新增（脚本骨架未覆盖）：T3 流水线顺序、T4 在途断开、T6 停机、错误注入。

## 11. 执行顺序与门禁

```text
build.sh → 焦点用例（每条 ≤30 秒超时）→ 顺序/生命周期用例（≤60 秒）
        → 全量单元（≤600 秒）→ ASAN/LSan（≤120 秒）→ 集成脚本
```

每步退出码为 0 才进入下一步；失败项先定性（见第 12 节）再修，不允许跳过或用重试掩盖。

## 12. 失败定性表

| 现象 | 优先怀疑 | 检查点 |
|---|---|---|
| 停机挂起 | 队列 Stop 与 event loop 退出顺序 | 是否先停接收再退 loop；event 是否已删除 |
| ASAN 报 UAF | 回调捕获了裸连接/worker 指针 | 捕获清单 grep；fd+id 校验是否生效 |
| 回复顺序错 | pending 未清就重入队列，或读事件提前恢复 | 状态机重入保护；恢复读的时机 |
| 错误文本变化 | 异步分支绕过了共用解析/编码 | parser 映射表；错误包装是否复用同步路径 |
| 回调等待超时 | 回调未被调用或调用了两次 | 请求构造失败路径；一次性回调保证 |
| 吞吐或利用率不达标 | 同步等待仍在，或新引入锁/队列争用 | 回 S1 复采栈；见 `04-measurement-and-acceptance.md` §7 诊断顺序 |
