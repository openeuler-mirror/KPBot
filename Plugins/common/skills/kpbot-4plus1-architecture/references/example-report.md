# KPBot Codex 项目安装器的 4+1 架构

范围为 KPBot 提交 `edac937f571b031aa41d59fc8acc41ccc2107e73` 的 Python CLI，从安装请求到项目目录写入完成或拒绝写入。2026-11-29 在 macOS arm64 的两个临时项目中分别重放以下场景。文中“实测”来自这两次命令执行，“源码”表示从该提交追踪的实现。Codex 后续如何加载技能超出本例范围。[安装器源码][adapter]

- [1. 用例与场景](#cases)
  - [1.1 安装到空项目](#empty)
  - [1.2 遇到用户的同名技能](#collision)
- [2. 逻辑视图](#logical)
- [3. 进程视图](#process)
- [4. 开发视图](#development)
- [5. 物理视图](#physical)
  - [5.1 主机 CPU 在安装中的职责](#cpu)

<a id="cases"></a>
## 1. 用例与场景

```text
                    +----------- KPBot Codex installer -----------+
                    |         .--------------------------.        |
          +---------|--------( UC1  Install project skills )      |
          |         |         '--------------------------'        |
   O------+         |                                             |
  /|\     |         |         .--------------------------.        |
  / \     +---------|--------( UC2  Preserve my own skill )       |
Developer           |         '--------------------------'        |
                    +---------------------------------------------+
```

框外是发起安装的项目开发者，椭圆表示可观察的目标，实线表示开发者与目标的关联。两种场景调用同一个命令，区别在于目标目录的初始内容。

<a id="empty"></a>
### 1.1 安装到空项目（UC1）

在上述版本的仓库根目录运行以下命令。输入为当前检出中的技能包和一个空项目路径。`project` 选择项目级安装，`codex` 选择适配器。

```sh
project=$(mktemp -d)
python3 adapters/codex/install.py install project codex "$project"
```

**实测。** 退出码为 0，标准输出为 `KPBot Codex: install completed in <project>/.agents/skills`。项目下出现 `.agents/kpbot-codex-manifest.json`。其中 `installed_skills` 数组含 389 个不同的技能根名称，含 `kpbot-milestone-gantt`。此处按清单名称计数。[计数回归][counts]

<a id="collision"></a>
### 1.2 遇到用户的同名技能（UC2）

```sh
project=$(mktemp -d)
skill="$project/.agents/skills/kpbot-milestone-gantt"
mkdir -p "$skill"
printf 'user skill\n' > "$skill/SKILL.md"
python3 adapters/codex/install.py install project codex "$project"
```

**实测。** 输入增加了一个同名技能目录，只有一份 11 字节的用户文件。命令以 1 退出，标准错误指出缺失的 `$skill/.kpbot-codex-owner.json`。安装后用户文件的 11 个字节均与输入一致，项目内仍只有这一个技能目录，也未生成安装清单。仓库回归用两个候选技能验证了同一属性。[同名冲突回归][collision-test]

<a id="logical"></a>
## 2. 逻辑视图

```text
discover_skills -- candidate names and source paths --> install
managed_state   -- previously managed names ---------> install
install         -- each destination -----------------> verify_owned
                                                        |
                           UC1 accepted <---------------+----> UC2 error
                           prepare_skill -> publish             CLI exit 1
```

箭头标明传递的数据或控制结果。**源码。** 插件以 `platforms` 声明 Codex 支持范围，技能名称来自 `SKILL.md` 的 frontmatter。清单描述项目上一次管理的技能集合，目录内的所有权标记则用于判断已有目录能否被安装器改动。UC1 中目标路径为空，安装器可继续准备技能。UC2 中名称匹配而所有权无法验证，安装器拒绝替换该目录。[技能发现及所有权判断][adapter]

<a id="process"></a>
## 3. 进程视图

```text
Developer            Python CLI                         Filesystem
  |-- install ------->|-- discover skills / read state --->|
  |                   |-- verify destination ownership --->|
  |   UC2: exit 1 <---|<-- owner marker missing -----------|
  |                   |
  |                   |   UC1: prepare skills in stage --->|
  |                   |-- recheck state and ownership ---->|
  |                   |-- rename skills, replace manifest >|
  |   UC1: exit 0 <---|<-- operations complete ------------|
```

从上向下读，UC2 在所有权检查处返回。**源码。** UC1 在准备完成后重新读取清单并复查目标目录，再逐个发布技能，最后用 `os.replace` 发布清单。发布过程中出错时，安装器尝试恢复已保存的目录。代码在同一 Python 调用链中驱动这些操作，图中的文件系统是操作系统接口。[安装与恢复代码][install]

<a id="development"></a>
## 4. 开发视图

```text
tests/test_codex_install.py -- exercises --> adapters/codex/install.py
                                               main -> install
install -- calls --> discover_skills   reads Plugins/<plugin>/ metadata
        |----------> verify_owned      reads project ownership (UC1/UC2)
        '----------> prepare_skill     copies source resources (UC1)
```

上方箭头标出测试覆盖的模块，下方箭头标出安装过程调用的内部函数。公共入口是 CLI，`main` 将命令行参数转换为 `install(repository, root, level)`。改变插件发现范围先查 `plugin_config`、`discover_skills` 与计数回归。改变已有目录处理规则先查 `verify_owned`、`install` 内的两次核对及同名冲突回归。[适配器][adapter] · [安装测试][tests]

<a id="physical"></a>
## 5. 物理视图

```text
macOS arm64 host
  shell -> python3 adapters/codex/install.py
                |-- read ---- checkout/Plugins/ and package.json
                |-- UC1 ----> project/.agents/.kpbot-codex-*/new/
                |             -> project/.agents/skills/ + manifest
                '-- UC2 ----> project/.agents/skills/kpbot-milestone-gantt/
                              owner marker lookup -> exit 1
```

箭头表示文件操作和执行位置。**实测。** `uname -sm` 返回 `Darwin arm64`，`getconf _NPROCESSORS_ONLN` 返回 10 个在线逻辑 CPU。两个场景均以本地项目目录为目标。**待核实。** 此次运行没有取得具体 CPU 型号、内存容量、存储介质和容器配额，也未采集线程轨迹。源码所示路径只涉及本地进程和文件系统，没有设备计算或远程服务调用。[安装器源码][adapter]

<a id="cpu"></a>
### 5.1 主机 CPU 在安装中的职责

**源码。** 在 UC1，开发者传入的路径由 Python 进程中的 `main`、`config_root` 解析。该进程读取插件 JSON 和技能正文，在内存中建立技能目录表，随后 `prepare_skill` 复制资源、转换安装副本并写入所有权标记。`install` 通过文件系统调用移动准备好的目录，发布清单后，`main` 输出成功状态。UC2 共用发现阶段，`verify_owned` 读取所有权文件时失败，`main` 输出诊断并返回 1。**待核实。** 两次重放验证了退出码和文件状态，未计量各阶段 CPU 时间或 I/O 等待，无法据此判定性能瓶颈。[安装、发布与 CLI 返回路径][install]

[adapter]: https://gitcode.com/openeuler/KPBot/blob/edac937f571b031aa41d59fc8acc41ccc2107e73/adapters/codex/install.py
[install]: https://gitcode.com/openeuler/KPBot/blob/edac937f571b031aa41d59fc8acc41ccc2107e73/adapters/codex/install.py#L268
[tests]: https://gitcode.com/openeuler/KPBot/blob/edac937f571b031aa41d59fc8acc41ccc2107e73/tests/test_codex_install.py
[collision-test]: https://gitcode.com/openeuler/KPBot/blob/edac937f571b031aa41d59fc8acc41ccc2107e73/tests/test_codex_install.py#L325
[counts]: https://gitcode.com/openeuler/KPBot/blob/edac937f571b031aa41d59fc8acc41ccc2107e73/tests/test_codex_install.py#L893
