# scripts/ — protobuf-optimization 配套脚本

一个脚本落地 SKILL.md 流程中的验证环节（交付产物指纹），与构建系统无关，知识出处见 SKILL.md 对应步骤。

> 交替 A/B 协议（原 alternating_ab.sh，步骤 4）已拆分至 `alternating-ab-protocol` skill（microservice 域），用法与退出码契约见该 skill 的 scripts/README.md。
>
> SPE 事件聚合（原 spe_aggr.sh，步骤 6）已拆分至 `spe-event-aggregation` skill（microservice 域），用法与退出码契约见该 skill 的 scripts/README.md。

## verify_pb_patch.sh

产物级 patch 使能验证（基线零命中特征名法）。

```bash
bash scripts/verify_pb_patch.sh /path/to/服务二进制              # 产物级（需 -g）
bash scripts/verify_pb_patch.sh /path/to/二进制 /path/to/pb源码根  # 无 -g 时降级源码级
```

原理：优化 patch 新增的函数名（`FindFieldEntryInline`/`IsStructurallyValidFast`/`InternalMergeFrom`，上游基线零命中）只进 debug info——strings 扫产物即判定。静态库自动抽成员。退出码 = FAIL 数。

## 通用纪律

- 只读产物/只跑命令，不修改被测对象；无 third-party 依赖（binutils + awk）
- 失败语义明确：exit 2 = 参数错误；verify 的 exit N = N 项 FAIL
