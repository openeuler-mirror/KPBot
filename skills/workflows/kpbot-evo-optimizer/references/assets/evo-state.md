# KPBot Self-Evolving Run State (`{{run_id}}`)

- **Mode**: `{{mode}}` | **State**: `{{state}}` | **Updated**: `{{updated_at}}`
- **Target**: `{{target_symbol}}` in `{{project_path}}`
- **Machine**: `{{kunpeng_model}}` (`cpu_part={{cpu_part}}`, `isa={{isa}}`)
- **Initial Parent SHA**: `{{initial_parent_sha}}`
- **Accepted Parent SHA**: `{{accepted_parent_sha}}` (Cumulative Gain: `{{cumulative_gain_pct}}%`)
- **Baseline Metric**: `{{baseline_metric}}` (`direction={{direction}}`, `cv={{baseline_cv_pct}}%`)
- **Progress & Circuit Breakers**: Round `{{current_round}}/{{max_rounds}}` | Consecutive `<1%` Rounds: `{{consecutive_low_gain_rounds}}/3` | Frozen Directions: `{{frozen_directions}}`

## Round History

| Round | Direction | Best Verdict | Stage Gain % | Accepted Parent | Active Strategy Card |
|---:|---|---|---:|---|---|
| 1 | `simd` | `accepted` | +15.20% | `a1b2c3d4e5` | `kunpeng-sve-accumulator-split-fp32` |
