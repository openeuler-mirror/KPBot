#!/usr/bin/env bash
#
# Regression tests for platform-aware KPBot installation.
#
# Verifies that install.sh:
#   - claude   mode: installs code-optimizer + app-tuner, keeps claude-only
#                   skills
#   - opencode mode: installs both plugins, skips claude-only skills
#                   declared via plugin.json `opencode.exclude`
#
# Usage:
#   bash tests/platforms/test_install_platform.sh

set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
INSTALLER="$ROOT/install.sh"
TMPROOT="$(mktemp -d "${TMPDIR:-/tmp}/kpbot-install-test.XXXXXX")"
trap 'rm -rf "$TMPROOT"' EXIT

# Python launcher: prefer python3, fall back to python (Windows Git Bash has no python3 alias)
PY3="python3"
if ! "$PY3" -c 'import sys; sys.exit(0)' >/dev/null 2>&1; then
    PY3="python"
fi

pass=0
fail=0

check() {
    local desc="$1"
    local cond="$2"
    if eval "$cond"; then
        echo "  PASS  $desc"
        pass=$((pass + 1))
    else
        echo "  FAIL  $desc"
        fail=$((fail + 1))
    fi
}

run_install() {
    local tool="$1"
    local dir="$TMPROOT/$tool"
    mkdir -p "$dir"
    bash "$INSTALLER" project "$tool" "$dir" >/dev/null 2>&1
}

check_vector_install() {
    local config_root="$1"
    local skill_root="$config_root/skills"
    local role skill
    for skill in diskann-optimize diskann-source-analysis diskann-benchmark-baseline; do
        check "installs $skill" '[ -f "$skill_root/$skill/SKILL.md" ]'
    done
    check "installs DiskANN native performance case" '[ -f "$skill_root/diskann-benchmark-baseline/cases/rust-memory-search/run.py" ]'
    check "installs common vector workflow" '[ -f "$skill_root/vector-search-optimize/SKILL.md" ] && [ -f "$skill_root/vector-search-optimize/references/cp0-cp7.md" ]'
    check "routes vector tasks through the common workflow" 'grep -q "向量检索接管.*vector-search-optimize" "$skill_root/kpbot-code-optimizer/SKILL.md"'
    check "preserves the OpenZL route alongside vector search" 'grep -Fq openzl-compression-tuning "$skill_root/kpbot-code-optimizer/SKILL.md" && [ -f "$skill_root/openzl-compression-tuning/SKILL.md" ]'
    check "routes to installed Faiss and DiskANN workflows" 'grep -Fq faiss-optimize "$skill_root/vector-search-optimize/SKILL.md" && grep -Fq diskann-optimize "$skill_root/vector-search-optimize/SKILL.md" && [ -f "$skill_root/faiss-optimize/SKILL.md" ]'
    for role in analyzer profiler candidate-planner implementer reviewer; do
        check "registers DiskANN $role as subagent" 'grep -q "^mode: subagent$" "$config_root/agents/diskann-$role.md"'
    done
    check "keeps vector and DiskANN workflows out of the agent registry" '[ ! -e "$config_root/agents/vector-search-optimize.md" ] && [ ! -e "$config_root/agents/diskann-optimize.md" ]'
}

check_agentenv_package() {
    local skills="$1"
    local name source_skill
    local found=0
    check "installs AgentENV entry" '[ -f "$skills/kptools-agentenv-tuning/SKILL.md" ]'
    check "AgentENV entry name matches directory" \
        'grep -qx "name: kptools-agentenv-tuning" "$skills/kptools-agentenv-tuning/SKILL.md"'
    check "app-tuner handoff resolves" \
        '[ -r "$skills/kpbot-app-tuner/../kptools-agentenv-tuning/SKILL.md" ]'
    for source_skill in "$ROOT"/skills/domains/agentic-infra/agentenv/agentenv-*/SKILL.md; do
        [ -f "$source_skill" ] || continue
        name="$(basename "$(dirname "$source_skill")")"
        found=$((found + 1))
        check "discovers $name" '[ -f "$skills/$name/SKILL.md" ]'
        # Since PR14 the agentenv-* skills are siblings of kptools-agentenv-tuning
        # and reach its shared references/scripts through ../kptools-agentenv-tuning/
        # (no physical copy), so assert on the sibling path the skills themselves use.
        local shared="$skills/$name/../kptools-agentenv-tuning"
        check "$name shared references resolve" \
            '[ -r "'"$shared"'/references/validation.md" ]'
        check "$name shared collector works" \
            'bash "'"$shared"'/scripts/collect_environment.sh" --help >/dev/null'
        check "$name functional validation guide resolves" \
            '[ -r "'"$shared"'/references/functional-validation.md" ]'
        check "$name benchmark checker works" \
            '"$PY3" "'"$shared"'/scripts/check_benchmark_output.py" --help >/dev/null'
        check "$name case supervisor resolves" \
            '[ -r "'"$shared"'/scripts/agent_case_supervisor.py" ]'
        if [ "$name" = "agentenv-cluster-tlbi" ]; then
            check "$name benchmark guide resolves" \
                '[ -r "'"$shared"'/references/tlbi-benchmark.md" ]'
        fi
    done
    check "at least one AgentENV specialization is present" '[ "$found" -gt 0 ]'
    check "invalid PID rejected without creating output" \
        '! bash "$skills/kptools-agentenv-tuning/scripts/collect_environment.sh" --output "$TMPROOT/invalid-pid" --pid ../self >/dev/null 2>&1 && [ ! -e "$TMPROOT/invalid-pid" ]'
    check "existing output is not overwritten" \
        '! bash "$skills/kptools-agentenv-tuning/scripts/collect_environment.sh" --output "$TMPROOT" >/dev/null 2>&1'
}

check_pdenv_package() {
    local skills="$1"
    local tool="${2:-claude}"
    local source="$ROOT/skills/domains/ai-runtime/vllm-serving/kptools-ascend-pd-env"
    local parent="$skills/kptools-ascend-pd-env"
    local source_skill name
    check "installs P/D environment entry at skill root" '[ -f "$parent/SKILL.md" ]'
    # Since PR14 the P/D subskills are flattened to siblings of the parent skill
    # (declared via skill.yaml parent) and install at the top level like any
    # other skill; the parent no longer carries a subskills/ directory.
    check "parent skill no longer embeds subskills" '[ ! -e "$parent/subskills" ]'
    check "installs P/D summary subskill at top level" \
        '[ -r "$skills/summarize-environment-findings/SKILL.md" ]'
    for source_skill in "$ROOT/skills/domains/ai-runtime/vllm-serving"/*/SKILL.md; do
        [ -f "$source_skill" ] || continue
        name="$(basename "$(dirname "$source_skill")")"
        case "$name" in collect-environment|analyze-environment|compare-p-over-time|compare-d-over-time|compare-p-and-d|summarize-environment-findings) ;; *) continue ;; esac
        if [ "$tool" = claude ]; then
            # claude installs the main source as is
            check "installs flattened P/D $name from its own directory" \
                "cmp -s \"$source_skill\" \"$skills/$name/SKILL.md\""
        else
            # opencode renders on install: the installed file must equal the renderer's output
            # (these skills are internal, so OpenCode's autoinject line is added to the frontmatter)
            local expected="$TMPROOT/expected-$name.md"
            "$PY3" - "$ROOT" "$source_skill" "$expected" <<'PYEOF' >/dev/null 2>&1
import sys
from pathlib import Path
root, source, expected = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
sys.path.insert(0, str(root / "tools"))
import render_skills as rs
platform = rs.load_platforms(["opencode"])["opencode"]
text = source.read_bytes().decode("utf-8")  # keep the source's line endings, as the installer does
expected.write_bytes(rs.render_skill_md(text, platform, rs.is_internal(source.parent)).encode("utf-8"))
PYEOF
            check "installs flattened P/D $name rendered for opencode" \
                "cmp -s \"$expected\" \"$skills/$name/SKILL.md\""
        fi
    done
}

check_cubesandbox_split() {
    local skills="$1"
    local skill
    for skill in \
        cubesandbox-bench-preflight cubesandbox-bench-prepare \
        cubesandbox-template-create-bench cubesandbox-density-bench \
        cubesandbox-snapshot-bench cubesandbox-dirty-page-bench \
        cubesandbox-snapshot-create-bench cubesandbox-rollback-bench \
        cubesandbox-clone-bench cubesandbox-pause-resume-bench; do
        check "installs $skill with executable entry" \
            '[ -f "$skills/$skill/SKILL.md" ] && [ -x "$skills/$skill/scripts/run.sh" ]'
    done
    check "installs shared CubeSandbox focused executor" \
        '[ -f "$skills/cubesandbox-lifecycle-bench/scripts/cubesandbox_skill.py" ]'
    check "installed focused entry expands its fixed section" \
        '"$skills/cubesandbox-density-bench/scripts/run.sh" --repo /mock/CubeSandbox --dry-run 2>&1 | grep -Fq "[density / batch4]"'
    check "installed focused entry rejects section escape" \
        '! "$skills/cubesandbox-density-bench/scripts/run.sh" --repo /mock/CubeSandbox --dry-run --sections all >/dev/null 2>&1'
    check "installed prepare entry can render prepare-only approval" \
        '"$skills/cubesandbox-bench-prepare/scripts/run.sh" --show-plan --repo /mock/CubeSandbox --template-id tpl-confirmed --numa-node 0 --tap-evidence aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 2>&1 | grep -q "operation.*prepare"'
}

check_sandbox_profile_install() {
    local skills="$1"
    local spec skill case_name
    check "installs sandbox profile workflow" '[ -f "$skills/sandbox-timeline-profile/SKILL.md" ]'
    check "sandbox workflow entry resolves after flattening" 'bash "$skills/sandbox-timeline-profile/scripts/run_profile_workflow.sh" --help >/dev/null'
    check "sandbox interpretation reference survives install" '[ -r "$skills/sandbox-timeline-profile/references/interpretation.md" ]'
    check "stage-analysis interpretation link resolves after flattening" \
        'grep -Fq "(../sandbox-timeline-profile/references/interpretation.md)" "$skills/sandbox-stage-latency-analyze/SKILL.md" && [ -r "$skills/sandbox-stage-latency-analyze/../sandbox-timeline-profile/references/interpretation.md" ]'
    for spec in \
        sandbox-profile-evidence-collect:collect-external-workload \
        sandbox-stage-latency-analyze:analyze-and-reject-bad-logs \
        sandbox-timeline-svg-render:render-json-csv \
        sandbox-profile-report:reuse-analysis; do
        skill=${spec%%:*}
        case_name=${spec#*:}
        check "installs $skill" '[ -f "$skills/$skill/SKILL.md" ]'
        check "installs $skill independent tier-A case" '[ -f "$skills/$skill/cases/$case_name/run.sh" ]'
        check "$skill entry resolves shared implementation" 'bash "$skills/$skill/scripts/run.sh" --help >/dev/null'
    done
}

check_cubesandbox_deployment_package() {
    local skills="$1"
    local skill
    for skill in cubesandbox-deployment cubesandbox-deployment-preflight cubesandbox-single-node-install cubesandbox-deployment-verify; do
        check "installs $skill" '[ -f "$skills/$skill/SKILL.md" ]'
        check "$skill has an executable entry" \
            '[ -f "$skills/$skill/scripts/run.sh" ] || [ "$skill" = cubesandbox-deployment ]'
    done
    check "CubeSandbox shared deploy and internal helpers resolve" \
        '[ -f "$skills/cubesandbox-deployment/scripts/deploy.sh" ] && [ -f "$skills/cubesandbox-deployment/scripts/discover_release.py" ] && [ -f "$skills/cubesandbox-deployment/scripts/parse_env.py" ] && [ -f "$skills/cubesandbox-deployment/scripts/report_safety.py" ]'
    check "CubeSandbox shared verifier resolves" \
        '[ -f "$skills/cubesandbox-deployment/scripts/verify.sh" ]'
    check "CubeSandbox shared references resolve from preflight" \
        '[ -r "$skills/cubesandbox-deployment-preflight/../cubesandbox-deployment/references/deployment.md" ]'
    check "CubeSandbox Workflow routes all focused skills" \
        'grep -Fq cubesandbox-deployment-preflight "$skills/cubesandbox-deployment/SKILL.md" && grep -Fq cubesandbox-single-node-install "$skills/cubesandbox-deployment/SKILL.md" && grep -Fq cubesandbox-deployment-verify "$skills/cubesandbox-deployment/SKILL.md"'
    check "preflight installed entry is executable without host checks" \
        'bash "$skills/cubesandbox-deployment-preflight/scripts/run.sh" --help >/dev/null'
    check "install installed entry is executable without authorization" \
        'bash "$skills/cubesandbox-single-node-install/scripts/run.sh" --help >/dev/null'
    check "verify installed entry is executable without host checks" \
        'bash "$skills/cubesandbox-deployment-verify/scripts/run.sh" --help >/dev/null'
    check "focused skills do not duplicate Release/env implementations" \
        '! find "$skills/cubesandbox-deployment-preflight" "$skills/cubesandbox-single-node-install" "$skills/cubesandbox-deployment-verify" -name discover_release.py -o -name parse_env.py | grep -q .'
    check "CubeSandbox shared tier-A fixture helper survives install" \
        '[ -f "$skills/cubesandbox-deployment/cases/lib/deployment_fixture.py" ]'
    for skill in cubesandbox-deployment-preflight:cases/preflight-contract cubesandbox-single-node-install:cases/install-contract cubesandbox-deployment-verify:cases/verify-contract; do
        local name="${skill%%:*}" case_path="${skill#*:}"
        check "$name tier-A case survives install" \
            '[ -f "$skills/$name/$case_path/run.sh" ] && [ -f "$skills/$name/$case_path/case.yaml" ]'
        check "$name installed tier-A contract passes" \
            'bash "$skills/$name/$case_path/run.sh" >"$TMPROOT/$name-case.log" 2>&1'
    done
}

echo "== claude mode =="
run_install claude
CLAUDE_SKILLS="$TMPROOT/claude/.claude/skills"
check "installs code-optimizer skills"        '[ -d "$CLAUDE_SKILLS/kpbot-code-optimizer" ]'
check "installs app-tuner skills"             '[ -d "$CLAUDE_SKILLS/kpbot-app-tuner" ]'
check "installs dplb optimization skill"     '[ -f "$CLAUDE_SKILLS/kptools-dplb-optimization/SKILL.md" ]'
check "dplb optimization templates survive install" '[ -f "$CLAUDE_SKILLS/kptools-dplb-optimization/references/templates/user_config.json" ] && [ -f "$CLAUDE_SKILLS/kptools-dplb-optimization/references/templates/register.sh" ] && [ -f "$CLAUDE_SKILLS/kptools-dplb-optimization/references/templates/start_motor.sh" ]'
check "installs prompt capture runtime"       '[ -f "$CLAUDE_SKILLS/kptools-prompt-capture/scripts/capture_runtime.py" ]'
check "prompt capture controller loads"       '"$PY3" "$CLAUDE_SKILLS/kptools-prompt-capture/scripts/capturectl.py" --help >/dev/null'
check "prompt capture report assets load"     '"$PY3" "$CLAUDE_SKILLS/kptools-prompt-capture/scripts/session_view.py" --help >/dev/null'
check "excludes OpenCode-only knowledge skill" '[ ! -e "$CLAUDE_SKILLS/kunpeng-knowledge" ]'
check "keeps claude-only drive skill"         '[ -d "$CLAUDE_SKILLS/drive-claude-optimize-pipeline" ]'
check "keeps claude-only batch skill"         '[ -d "$CLAUDE_SKILLS/batch-drive-optimize-pipeline" ]'
check "keeps claude-only media skill"         '[ -d "$CLAUDE_SKILLS/multimedia-code-optimizer" ]'
check "installs Faiss domain entry"           '[ -f "$CLAUDE_SKILLS/faiss-optimize/SKILL.md" ]'
check "installs libco context-switch"         '[ -f "$CLAUDE_SKILLS/libco-aarch64-context-switch/SKILL.md" ] && [ -f "$CLAUDE_SKILLS/libco-aarch64-context-switch/references/libco-baseline-and-method-map.md" ]'
check "includes Faiss workflow initializer"   '[ -f "$CLAUDE_SKILLS/faiss-optimize/workflows/scripts/init_run.py" ]'
check "registers Faiss reviewer agent"        '[ -f "$TMPROOT/claude/.claude/agents/faiss-reviewer.md" ]'
check_agentenv_package "$CLAUDE_SKILLS"
check_pdenv_package "$CLAUDE_SKILLS"
check_cubesandbox_split "$CLAUDE_SKILLS"
check_sandbox_profile_install "$CLAUDE_SKILLS"
check_cubesandbox_deployment_package "$CLAUDE_SKILLS"
check_vector_install "$TMPROOT/claude/.claude"

echo "== opencode mode =="
run_install opencode
OPENCODE_SKILLS="$TMPROOT/opencode/.opencode/skills"
check "installs code-optimizer skills"        '[ -d "$OPENCODE_SKILLS/kpbot-code-optimizer" ]'
check "installs app-tuner skills"             '[ -d "$OPENCODE_SKILLS/kpbot-app-tuner" ]'
check "installs dplb optimization skill"     '[ -f "$OPENCODE_SKILLS/kptools-dplb-optimization/SKILL.md" ]'
check "dplb optimization templates survive install" '[ -f "$OPENCODE_SKILLS/kptools-dplb-optimization/references/templates/user_config.json" ]'
check "installs prompt capture entry"         '[ -f "$OPENCODE_SKILLS/kptools-prompt-capture/SKILL.md" ]'
check "prompt capture assets survive install" '[ -f "$OPENCODE_SKILLS/kptools-prompt-capture/assets/session.json" ]'
check "prompt capture analysis loads"         '"$PY3" "$OPENCODE_SKILLS/kptools-prompt-capture/scripts/analyze.py" --help >/dev/null'
check "installs knowledge skill"              '[ -f "$OPENCODE_SKILLS/kunpeng-knowledge/SKILL.md" ]'
check "includes knowledge connection guide"    '[ -f "$OPENCODE_SKILLS/kunpeng-knowledge/references/connection.md" ]'
check "excludes claude-only drive skill"      '[ ! -e "$OPENCODE_SKILLS/drive-claude-optimize-pipeline" ]'
check "excludes claude-only batch skill"      '[ ! -e "$OPENCODE_SKILLS/batch-drive-optimize-pipeline" ]'
check "excludes claude-only media skill"      '[ ! -e "$OPENCODE_SKILLS/multimedia-code-optimizer" ]'
check "installs Faiss domain entry"           '[ -f "$OPENCODE_SKILLS/faiss-optimize/SKILL.md" ]'
check "installs libco context-switch"         '[ -f "$OPENCODE_SKILLS/libco-aarch64-context-switch/SKILL.md" ] && [ -f "$OPENCODE_SKILLS/libco-aarch64-context-switch/references/libco-baseline-and-method-map.md" ]'
check "preserves Faiss benchmark contract"    '[ -f "$OPENCODE_SKILLS/faiss-ivfpq-optimization/references/benchmark-contract.json" ]'
check "opencode install keeps base references" '[ -f "$OPENCODE_SKILLS/kpbot-code-optimizer/references/experiment-contract.md" ]'
check "opencode install keeps base scripts"    '[ -f "$OPENCODE_SKILLS/kpbot-code-optimizer/scripts/experiment_feedback.py" ]'
check "opencode install keeps base prompts"    '[ -f "$OPENCODE_SKILLS/kpbot-code-optimizer/prompts/stage.validate-experiment.md" ]'
# PR14 flattened the subskills: the former subskill is a top-level skill in the opencode install.
check "opencode install keeps app-tuner parts" '[ -f "$OPENCODE_SKILLS/kpbot-app-tuner/SKILL.md" ] && [ -d "$OPENCODE_SKILLS/accelerator-optimization" ]'
# The opencode overlays are gone (the main sources are neutral): prompts/ is installed from the
# main source untouched, since the renderer only rewrites SKILL.md and agents/*.md.
check "installs neutral stage prompt from main source" 'cmp -s "$OPENCODE_SKILLS/kpbot-code-optimizer/prompts/stage.parse-intent.md" "$ROOT/skills/workflows/kpbot-code-optimizer/prompts/stage.parse-intent.md"'
for role in analyzer profiler candidate-planner implementer reviewer; do
    check "registers Faiss $role agent" '[ -f "$TMPROOT/opencode/.opencode/agents/faiss-'"$role"'.md" ]'
done
check_agentenv_package "$OPENCODE_SKILLS"
check_pdenv_package "$OPENCODE_SKILLS" opencode
check_cubesandbox_split "$OPENCODE_SKILLS"
check_sandbox_profile_install "$OPENCODE_SKILLS"
check_cubesandbox_deployment_package "$OPENCODE_SKILLS"
check_vector_install "$TMPROOT/opencode/.opencode"

echo "== preview count vs installed count =="
PREVIEW_ROOT="$TMPROOT/preview"
mkdir -p "$PREVIEW_ROOT"
bash "$INSTALLER" project claude "$PREVIEW_ROOT" > "$TMPROOT/preview.log" 2>&1
PREVIEW_COUNT="$(grep -o 'Skills ([0-9]\+' "$TMPROOT/preview.log" | head -1 | tr -dc '0-9')"
INSTALLED_COUNT="$(ls -d "$PREVIEW_ROOT/.claude/skills"/*/ 2>/dev/null | wc -l | tr -d ' ')"
check "preview reports a skill count"          '[ -n "$PREVIEW_COUNT" ]'
check "preview count matches installed count"  '[ "$PREVIEW_COUNT" = "$INSTALLED_COUNT" ]'
check "preview lists nested package skills"    'grep -q "agentenv-kernel-hz" "$TMPROOT/preview.log"'

echo "== domain group gate (fixture: DOMAIN.md marks a group) =="
FIX="$TMPROOT/fixture"
mkdir -p "$FIX/skills/demo/.claude-plugin" \
         "$FIX/skills/demo/skills/alpha" \
         "$FIX/skills/demo/skills/dom/beta" \
         "$FIX/skills/demo/skills/nodom/gamma" \
         "$FIX/proj"
cp "$INSTALLER" "$FIX/install.sh"
# install.sh reads only catalog/*.json: generate the fixture catalog with the real generator.
mkdir -p "$FIX/tools"
cp "$ROOT/tools/build_catalog.py" "$ROOT/tools/catalog_select.py" "$FIX/tools/"
printf '{"name":"demo","platforms":["claude","opencode"]}\n' > "$FIX/skills/demo/.claude-plugin/plugin.json"
printf '{"version":"test"}\n' > "$FIX/package.json"
printf -- '---\nname: alpha\ndescription: flat skill\n---\n' > "$FIX/skills/demo/skills/alpha/SKILL.md"
printf '# dom domain\n' > "$FIX/skills/demo/skills/dom/DOMAIN.md"
printf -- '---\nname: beta\ndescription: grouped skill\n---\n' > "$FIX/skills/demo/skills/dom/beta/SKILL.md"
printf -- '---\nname: gamma\ndescription: orphan skill\n---\n' > "$FIX/skills/demo/skills/nodom/gamma/SKILL.md"
"$PY3" "$FIX/tools/build_catalog.py" >/dev/null 2>&1
bash "$FIX/install.sh" project claude "$FIX/proj" > "$TMPROOT/fixture.log" 2>&1
FIX_SKILLS="$FIX/proj/.claude/skills"
check "flat skill installed"                   '[ -f "$FIX_SKILLS/alpha/SKILL.md" ]'
check "grouped skill installed flat"           '[ -f "$FIX_SKILLS/beta/SKILL.md" ]'
check "group dir not installed"                '[ ! -e "$FIX_SKILLS/dom" ]'
check "group without DOMAIN.md not installed"  '[ ! -e "$FIX_SKILLS/gamma" ]'

echo "== catalog gate (fixture: auto-build in source tree, fail when builder & catalog both absent) =="
mv "$FIX/catalog" "$FIX/catalog.off"
bash "$FIX/install.sh" project claude "$FIX/proj_auto" > "$TMPROOT/fixture-autobuild.log" 2>&1
check "source tree without catalog/*.json auto-builds in memory" '[ -f "$FIX/proj_auto/.claude/skills/alpha/SKILL.md" ]'
mv "$FIX/tools/build_catalog.py" "$FIX/tools/build_catalog.py.off"
bash "$FIX/install.sh" project claude "$FIX/proj2" > "$TMPROOT/fixture-nocatalog.log" 2>&1
status=$?
check "missing catalog fails the install"        '[ "$status" -ne 0 ]'
check "missing catalog names the remedy"         'grep -q "catalog/skills.json or catalog/packages.json is missing" "$TMPROOT/fixture-nocatalog.log"'
check "missing catalog creates nothing"          '[ ! -e "$FIX/proj2" ]'

echo
echo "Result: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
