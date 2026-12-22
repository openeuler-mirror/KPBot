# `kpbot-adaptive-optimizer` 场景参考模板

本目录保存通过 `adaptive_ctl.py export-template` 导出的 5 个典型残缺/隔离场景标准模板，供团队快速参考、复用或做回归基线比对：

- `s1-offline-telemetry.json`：仅离线火焰图 + Top-Down（`Tier-D`）
- `s2-source-only.json`：只有源码，无运行环境（`Tier-C`）
- `s3-runtime-blackbox.json`：有运行环境，无源码（`Tier-B`）
- `s4-dualtrack-no-build.json`：有源码 + 运行环境，无编译环境（`Tier-B-DualTrack`）
- `s5-isolated-relay.json`：源码/编译/运行三者齐全但物理隔离（`Tier-A-Relay`）
