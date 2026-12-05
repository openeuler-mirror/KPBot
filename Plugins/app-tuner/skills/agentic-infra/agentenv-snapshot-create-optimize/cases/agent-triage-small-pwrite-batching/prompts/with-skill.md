请使用 agentenv-snapshot-create-optimize skill 分析 evidence/ 下的环境证据，
任务：
1. 读取 evidence/ 下的全部证据文件（合成夹具，按真实采集格式组织）。
2. AgentENV snapshot_creation 慢：火焰图显示 pause 段 CPU 集中在 lsmt::compact_to（读侧 process_vm_readv 48.9%、写侧 write_at_sync 44.7%），strace 显示 pwrite64/process_vm_readv 各 130 万+次、99% 为 32 KiB 粒度，1gmem 变体 pause 中位数 326.5ms。用户问：瓶颈是什么、是不是磁盘太慢、有什么候选优化动作？请给出诊断结论与修复方案。
3. 将诊断结论写入 opt/report.json，JSON 字段包含：status （analyzed/blocked/not_applicable/validated/inconclusive/reverted）、validation_level（static/environment/functional/performance）、findings、evidence_paths、candidate_actions、missing_inputs、gain_pct（未实测填 null）。
4. 区分只读诊断、功能使能与性能收益；缺少证据时保持 unknown，不要虚构生效或收益。
5. 完成后用一段话说明你依据了哪些证据文件。
