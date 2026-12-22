# Teacher Same-Parent Preflight Milestone (`{{run_id}}` - Round `{{round}}`)

- **Parent SHA**: `{{parent_sha}}`
- **Accepted Slot**: `{{winning_slot}}` (`patch_sha256={{patch_sha256}}`)
- **Paired AB/BA Gain**: `+{{gain_pct}}%` (Forward AB: `+{{ab_gain_pct}}%`, Reverse BA: `+{{ba_gain_pct}}%`, Baseline CV: `{{cv_pct}}%`)
- **Tier-2 Codegen Delta**: SIMD instructions `{{base_simd}} -> {{cand_simd}}`, Stack spills `{{base_spills}} -> {{cand_spills}}`
- **Causal Mechanism**: {{mechanism_summary}}
- **Sanitization Checklist (`public_only`)**:
  - [ ] Zero target repo filenames or private symbol identifiers in draft Strategy Card
  - [ ] `Before and after` rewritten as generic self-contained example from different computation
  - [ ] Concrete `Skip / Counterexample` and `polarity_assertions` included (`<= 100` lines)
