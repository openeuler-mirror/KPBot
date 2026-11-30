---
name: ort-build-test
description: 构建、编译和测试 ONNX Runtime 源码，选择配置与增量构建目标，定位 C++/Python 测试失败，并检查或修复代码格式。适用于 ORT 构建、EP 接入验证、wheel 构建、定向回归和 lint 请求；不自动扩展为模型性能优化或正式性能评测。
---

# ONNX Runtime 编译与测试

根据当前 checkout 和改动范围选择构建、测试及代码检查，交付实际产物、执行结果与日志。支持标准 ORT 和定制 EP 分支；KPBench/KDNN 的额外约束见 [专用参考](references/kpbench-kdnn.md)，仅在目标属于该任务包时读取。

## 确认源码和构建上下文

- 用 `tools/ci_build/build.py`、`onnxruntime/`、`cmake/` 定位源码根；分发仓库的外层目录可能不是 ORT 构建根。
- 先读目标仓库适用的 `AGENTS.md`、构建文档和已有构建配置。记录源码版本、工作区改动、平台、EP、配置、Python 环境及输出目录。保留已有用户修改。
- 优先复用现有虚拟环境；没有时在工作区创建 `python3 -m venv .venv` 并激活。依赖按该版本文档安装，遵守离线或冻结依赖约束。
- 从已有命令、option 文件、`CMakeCache.txt` 和 `build.py --help` 确认构建参数。沿用用户指定的平台、EP、工具链和配置；缺省可用 Release/CPU，不因示例切换已有 EP。只有关键选择无法确定时才询问。

## 选择构建阶段

`build.sh`、`build.bat` 转发到 `tools/ci_build/build.py`。为了明确阶段并保存日志，可以直接调用所选虚拟环境中的 Python。

| 阶段 | 何时执行 |
|---|---|
| `--update` | 新构建目录、增加源码文件、修改 CMake 或配置参数 |
| `--build` | 编译已有 `.cc`/`.h` 修改；没有配置变化时通常不必 update |
| `--test` | 已完成对应构建后，通过构建脚本执行配置中的测试 |

原生构建未指定阶段且未设置 `--skip_tests` 时，通常默认 update/build/test；交叉编译通常默认 update/build。显式指定阶段，避免意外触发完整流水线；版本差异以本地脚本为准。

以下 Bash 命令在源码根运行。`--build_dir` 是输出基目录，常见实际产物在其 `Release/` 下；示例中的阶段可按任务选择执行：

```bash
(
  mkdir -p .work/ort-logs &&
    attempt_dir=$(mktemp -d .work/ort-logs/attempt.XXXXXXXX) || exit "$?"
  printf 'Logs: %s\n' "$attempt_dir"

  run_stage() {
    local stage="$1" status=0
    shift
    python tools/ci_build/build.py --config Release --build_dir .work/ort-build \
      "$@" > "$attempt_dir/$stage.log" 2>&1 || status=$?
    printf '%s %s\n' "$stage" "$status" >> "$attempt_dir/status.txt" || return "$?"
    return "$status"
  }

  run_stage configure --update &&
    run_stage build --build --parallel 8 &&
    run_stage test --test
)
```

仅保留需要的阶段，并用 `&&` 串联。仅在对应构建已成功时单独运行测试。每次执行复用同一个构建目录和缓存，分别保存日志；`status.txt` 逐行记录已执行的阶段及退出码，首个失败会停止后续阶段并返回该退出码。

8 并发只是示例，按内存、用户约束及现有编译预算调整。长构建用环境支持的后台或任务会话持续运行，轮询进程退出状态和日志；日志出现完成文字不能替代退出码。

- 仅修改特定组件时可用 `--build --target onnxruntime_common` 或对应测试 target。需要交付的共享库或测试二进制仍须重链，不能把静态中间 target 构建成功当成交付成功。
- 新增源文件后重新 update。公共头文件、线程池或框架改动由构建系统重编全部依赖；不要只替换旧 provider 静态库。
- wheel 使用 `--build_wheel` 并检查实际生成的 wheel。GPU、KDNN 等 EP 参数仅在当前分支支持且依赖已就绪时添加，不能把定制 `--use_kdnn` 当成通用上游参数。
- option 文件可用 `python tools/ci_build/build.py @custom_options.opt --build` 复用参数。分阶段命令要保留相同 EP、库路径及 CMake 定义，避免配置漂移。
- Windows 可使用 `build.bat`；重定向和错误码处理遵守当前 shell 语法，必要时直接调用 Python，不能照抄 Bash 的目录和激活命令。

## C++ 定向回归

常见二进制为 `onnxruntime_test_all`（框架/图/优化器/Session）和 `onnxruntime_provider_test`（EP/算子）。用 `rg` 查找新增或受影响的 `TEST`/`TEST_F`，选择测试过滤器。

默认输出常为 `build/Linux/Release/`、`build/MacOS/Release/` 或 `build/Windows/Release/`；自定义目录和 Visual Studio 多配置生成器可能多一层配置目录。用 `rg --files --hidden --no-ignore <输出目录>` 查实际二进制，再从其所在目录执行，避免依赖和测试资产相对路径错误。

```bash
cd .work/ort-build/Release
./onnxruntime_provider_test --gtest_list_tests --gtest_filter='*MatMul*'
./onnxruntime_provider_test --gtest_filter='*MatMul*' \
  --gtest_output=xml:provider-results.xml > provider-test.log 2>&1
```

过滤器只是示例，需覆盖真实改动。核对实际执行 case 数、失败、disabled/skip 及退出码；匹配零项不能算通过。缺少模型资产时按仓库约定补齐或记录阻塞，不通过放宽断言或跳过失败解决。框架并发改动按需要增加多流、异步、终止和共享 Session 回归，不能只跑算子测试。

找不到二进制时，先检查 target、配置和输出目录，编译相应测试目标；不要直接运行另一工作区的旧二进制。

## Python 测试与产物身份

沿用仓库的 unittest/pytest 约定，优先受影响文件或用例：

```bash
python -m pytest onnxruntime/test/python/test_specific.py
python -m pytest onnxruntime/test/python/test_specific.py::TestClass::test_method
```

替换为实际存在的测试路径。涉及 C++ 绑定或 wheel 时，确认所选环境安装或加载的是当前产物。记录 `onnxruntime.__file__`、版本及实际 providers，避免测到系统旧 wheel；若源码目录影响导入路径，从合适的输出/测试目录按仓库方式运行。

动态库错配、RPATH 或多套 EP 库并存时，核对实际加载路径。Linux 可结合 `ldd`、运行日志与构件哈希定位，不能仅凭文件名或环境变量断言加载了新库。

## 格式与静态检查

遵守 checkout 的 `.lintrunner.toml`、`.clang-format`、`.clang-tidy` 和 `pyproject.toml`。该版本使用 lintrunner 时，在隔离环境安装其依赖并初始化：

```bash
python -m pip install -r requirements-lintrunner.txt
lintrunner init
lintrunner
```

`lintrunner` 用于检查，`lintrunner -a` 自动修复其选中的改动；明确指定文件时可用 `lintrunner -a path/to/file.py path/to/file.cc`。只处理任务涉及的文件，除非用户要求全仓检查。直接运行 ruff/clang-format 时使用仓库固定版本和配置。

C++ 遵守 ORT 修改版 Google 风格；常见行宽上限为 120，优先接近 80。Python 行宽通常为 120；当前 checkout 的配置优先。

## 失败处理和交付

按首个真实错误分清配置、编译、链接、库加载、资产缺失和断言失败；修复后只重跑受影响阶段，必要时扩大回归。不要在未改变前提时反复重编完整仓库。

最终说明源码版本、平台/EP/配置、构建目录和实际产物，列出执行的测试范围与结果、lint 结果和日志。标注未运行或未完成的检查。编译、单测和格式通过不等于性能提升；只有用户要求性能验证时，再按对应 benchmark 协议测量。

## 来源

工作方法源自内部仓库 [KPRSI/KPBench 的 ONNX Runtime 技能目录](https://gitcode.com/KPRSI/KPBench/tree/905a12f5ac4b6a2695bf9ee5777b4ab9fb043277/onnxruntime/onnxruntime/.agents/skills)（需访问权限），固定提交为 `905a12f5ac4b6a2695bf9ee5777b4ab9fb043277`，涉及 `ort-build/SKILL.md`、`ort-test/SKILL.md` 和 `ort-lint/SKILL.md`。本技能补充了构件身份及 KPBench 场景边界。移植到其他 ORT 版本时，以目标 checkout 的脚本、帮助和配置为准。
