---
name: kptools-vllm-ttft-report
description: 仅为使用已有 TTFT 采集交接 JSON 生成离线 HTML 报告的任务自动触发。仅从原始 Prefill 日志生成报告的独立任务走 kptools-vllm-ttft；编排 skill 可显式调用本入口处理原始日志。不发请求、不部署或回滚打点。
compatibility: Python 3.10+; requires the installed sibling TTFT base skill (KPBot !181); JSON input also requires the sibling collect skill (KPBot !222).
---

# 离线 TTFT 报告

输入：采集 skill 的交接 JSON、与其对应且已授权用于本次报告的本地日志源，以及新 HTML 输出路径。显式调用本 Skill 时也可直接提供原始 Prefill 日志和可选的请求 ID，不需要交接 JSON。无需 NPU。

临时文件：需要复制快照或截取片段时，将本次报告生成的文件放入新建的独用临时目录。在成功确认 HTML 后、或复制/截取、`verify`、`check`、`report` 失败及中止时，都清理该目录中的本次生成文件再返回。仅在用户明确要求留存时保留并报告路径；清理失败也报告残留路径。不要删除用户提供的原日志、交接单、采集阶段提供的快照或最终 HTML。

1. 基座技能 `kptools-vllm-ttft` 与 `kptools-vllm-ttft-collect` 在仓内位于 `Plugins/domains/profiling-observability/`，安装后与本技能同为宿主 Skills 目录下的同级技能；本技能自身位于 `Plugins/domains/benchmark-methodology/`，两者在源码树中不在同一目录，因此不要用 `SKILL.md` 的父目录推导基座技能的位置，安装后则按同级目录 `../kptools-vllm-ttft/scripts/ttft.py` 引用。`TTFT_CLI` 是基座技能目录下 `kptools-vllm-ttft/scripts/ttft.py` 的绝对路径；`TTFT_CLI` 是该根目录下 `kptools-vllm-ttft/scripts/ttft.py` 的绝对路径；运行前确认 `python3` 可用且该脚本是可读文件，否则报缺少基础包（KPBot !181）并停止。
2. JSON 输入时，`RECEIPT` 是交接单路径，`HANDOFF` 是同级根目录下 `kptools-vllm-ttft-collect/scripts/handoff.py` 的绝对路径；缺脚本则报缺少采集 Skill（KPBot !222）并停止。`HANDOFF` 同样是基座技能目录下的 `kptools-vllm-ttft-collect/scripts/handoff.py`（仓内 `Plugins/domains/profiling-observability/kptools-vllm-ttft-collect/scripts/handoff.py`）。选择本轮已授权且与交接单对应的本地日志源，例如用户提供的副本或本轮采集已授权保存的快照；仅在没有此类来源时请用户提供，并在取得前停止。交接单的 `prefill_log` 仅记录采集来源，即使同机也不据此打开文件。将选定的来源按字节复制到本次报告独用的临时目录，设 `LOG` 为快照的绝对路径；采集服务和其他进程不写入该快照。运行 `python3 "$HANDOFF" verify "$RECEIPT" --log "$LOG"`。失败立即停止；成功后从校验结果获取 `REQUEST_ID`。后续检查和报告都只读同一份已校验的快照，不再读取原路径或截取快照。
3. 显式调用并直接输入日志时，`LOG` 为用户提供的日志路径，请求 ID 可省略。若有多条 BREAKDOWN，保留原日志，在本次报告独用的临时目录中另存包含一条 BREAKDOWN 及其完整关联记录的单请求片段，并将 `LOG` 改为片段路径。无法确定目标请求或完整边界时，停止并请用户提供片段；`--req` 不能替代截取。
4. 对最终选定的 `LOG` 运行 `python3 "$TTFT_CLI" check "$LOG"`；缺必需标记时停止，不使用 `--force` 绕过。如果直接输入的 `LOG` 在这一步才被发现有多条 BREAKDOWN，按上一步选定片段，更新 `LOG` 并对片段重新运行 `check`，再生成报告。
5. `HTML` 是用户指定的新报告路径。已知请求 ID 时运行 `python3 "$TTFT_CLI" report "$LOG" --req "$REQUEST_ID" --mode prefill -o "$HTML"`；未指定 ID 时完全省略 `--req`，由 CLI 选择唯一请求。确认输出存在；不覆盖已有报告或源日志。

输出：HTML 路径、请求、计量单位和缺失证据。缺失不是零；Python put 耗时不等同 Mooncake 原生传输耗时。
