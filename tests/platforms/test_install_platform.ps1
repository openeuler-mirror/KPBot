#Requires -Version 5.1
# Run with powershell or pwsh -NoProfile -NonInteractive -File tests/platforms/test_install_platform.ps1.
$ErrorActionPreference = 'Stop'

function Assert-True($Condition, $Message) {
    if (-not $Condition) { throw $Message }
}

function Write-Fixture($Path, $Content) {
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $Path))
    [IO.File]::WriteAllText($Path, $Content)
}

function Build-Catalog($Root) {
    # install.ps1 reads only catalog/*.json: generate the fixture catalog with the real generator.
    $python = $null
    $savedPreference = $ErrorActionPreference
    foreach ($candidate in 'python3', 'python') {
        $command = Get-Command $candidate -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $command) { continue }
        $ErrorActionPreference = 'Continue'
        & $command.Source -c 'import sys; sys.exit(0 if sys.version_info[0] >= 3 else 1)' *> $null
        $ErrorActionPreference = $savedPreference
        if ($LASTEXITCODE -eq 0) { $python = $command; break }
    }
    Assert-True ($null -ne $python) 'Python 3 is required to build the fixture catalog'
    & $python.Source (Join-Path $Root 'tools/build_catalog.py') | Out-Null
    Assert-True ($LASTEXITCODE -eq 0) "Building the fixture catalog failed for $Root"
}

function Invoke-Install($Installer, $Level, $Tool, $Path) {
    $installArgs = @($Level, $Tool)
    if ($Path) { $installArgs += $Path }
    & $Installer @installArgs
    Assert-True ($LASTEXITCODE -eq 0) "Installation failed for $Level $Tool"
}

$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$installer = Join-Path $repo 'install.ps1'
$temp = Join-Path ([IO.Path]::GetTempPath()) ('kpbot test [local] ' + [IO.Path]::GetRandomFileName())
$originalConfigHome = $env:XDG_CONFIG_HOME
$windows = [Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT
try {
    $project = Join-Path $temp 'actual project'
    Invoke-Install $installer 'project' 'claude' $project
    $claude = Join-Path $project '.claude'
    Assert-True (Test-Path -LiteralPath (Join-Path $claude 'skills/drive-claude-optimize-pipeline/SKILL.md')) 'Missing Claude-only skill'
    Assert-True (-not (Test-Path -LiteralPath (Join-Path $claude 'skills/kunpeng-knowledge'))) 'Installed OpenCode-only plugin in Claude'

    Invoke-Install $installer 'project' 'opencode' $project
    $open = Join-Path $project '.opencode'
    Assert-True (Test-Path -LiteralPath (Join-Path $open 'skills/kunpeng-knowledge/SKILL.md')) 'Missing OpenCode-only skill'
    Assert-True (-not (Test-Path -LiteralPath (Join-Path $open 'skills/drive-claude-optimize-pipeline'))) 'OpenCode exclusion failed'
    # Since PR14 the subskills are flattened to siblings and reach the parent's
    # resources through ../<parent>/ references instead of a physical copy.
    Assert-True (Test-Path -LiteralPath (Join-Path $open 'skills/kptools-agentenv-tuning/references/validation.md')) 'Parent skill resource missing'
    $kernelHzBody = [IO.File]::ReadAllText((Join-Path $open 'skills/agentenv-kernel-hz/SKILL.md'))
    Assert-True ($kernelHzBody.Contains('../kptools-agentenv-tuning/references/validation.md')) 'Flattened subskill does not reference its parent by relative path'
    Assert-True (Test-Path -LiteralPath (Join-Path $open 'agents/faiss-reviewer.md')) 'Agent registration missing'
    Assert-True (Test-Path -LiteralPath (Join-Path $open 'skills/kpbot-code-optimizer/references/experiment-contract.md')) 'OpenCode install dropped base resources'
    # The opencode overlays are gone (the main sources are neutral): prompts/ is installed from the
    # main source untouched, since the renderer only rewrites SKILL.md and agents/*.md.
    $promptFile = 'kpbot-code-optimizer/prompts/stage.parse-intent.md'
    $actualPrompt = [IO.File]::ReadAllText((Join-Path $open "skills/$promptFile"))
    $expectedPrompt = [IO.File]::ReadAllText((Join-Path $repo "skills/workflows/$promptFile"))
    Assert-True ($actualPrompt -ceq $expectedPrompt) 'Neutral stage prompt was altered on install'

    # Platform rendering runs on install (same renderer as install.sh): an internal skill gets
    # OpenCode's autoinvoke injection, a public one does not, and a converged skill is the main source.
    $internal = [IO.File]::ReadAllText((Join-Path $open 'skills/accelerator-optimization/SKILL.md'))
    Assert-True ($internal.Contains("metadata:`n" + '  opencode/autoinvoke: false') -or $internal.Contains("metadata:`r`n" + '  opencode/autoinvoke: false')) 'Internal skill was not hidden for OpenCode by the renderer'
    $public = [IO.File]::ReadAllText((Join-Path $open 'skills/compiler-flag-tuning/SKILL.md'))
    Assert-True (-not $public.Contains('opencode/autoinvoke')) 'Public skill unexpectedly hidden for OpenCode'
    $main = [IO.File]::ReadAllText((Join-Path $repo 'skills/domains/compiler-toolchain/compiler-flag-tuning/SKILL.md'))
    Assert-True ($public -ceq $main) 'Converged skill differs from its neutral main source after rendering'

    $fixture = Join-Path $temp ('source fixture ' + ('s' * 77))
    [void][IO.Directory]::CreateDirectory($fixture)
    $fixtureInstaller = Join-Path $fixture 'install.ps1'
    [IO.File]::Copy($installer, $fixtureInstaller)
    $windowsAdapter = 'adapters/windows/InstallTree.cs'
    $fixtureAdapter = Join-Path $fixture $windowsAdapter
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $fixtureAdapter))
    [IO.File]::Copy((Join-Path $repo $windowsAdapter), $fixtureAdapter)
    # install.ps1 renders the opencode install with the shared renderer; the fixture needs it too.
    foreach ($toolFile in 'tools/render_skills.py', 'tools/platform_yaml.py', 'tools/catalog_select.py', 'tools/build_catalog.py', 'skills/platform/opencode.yaml') {
        $target = Join-Path $fixture $toolFile
        [void][IO.Directory]::CreateDirectory((Split-Path -Parent $target))
        [IO.File]::Copy((Join-Path $repo $toolFile), $target)
    }
    Write-Fixture (Join-Path $fixture 'package.json') '{"version":"test"}'
    Write-Fixture (Join-Path $fixture 'CLAUDE.md') '[Reference](skills/demo/guide.md)'
    Write-Fixture (Join-Path $fixture 'skills/demo/.claude-plugin/plugin.json') '{"name":"demo","platforms":["claude","opencode"]}'
    Write-Fixture (Join-Path $fixture 'skills/demo/skills/group/DOMAIN.md') 'Group'
    Write-Fixture (Join-Path $fixture 'skills/demo/skills/group/old-skill/SKILL.md') 'Old skill'
    Write-Fixture (Join-Path $fixture 'skills/demo/skills/group/old-skill/agents/old-agent.md') 'Old agent'
    Write-Fixture (Join-Path $fixture 'skills/demo/skills/ungrouped/hidden/SKILL.md') 'Ungrouped skill'

    # Build the data under a short path, then rename only its shallow directory.
    # Windows PowerShell 5.1 can construct this fixture even with MAX_PATH enabled.
    $resource = (('r' * 48), ('r' * 48), ('r' * 48), 'payload.txt') -join [IO.Path]::DirectorySeparatorChar
    $sourceSkill = Join-Path $fixture 'skills/demo/skills/group/old-skill'
    $resourceRoot = Join-Path $temp 'data'
    Write-Fixture (Join-Path $resourceRoot $resource) 'Long-path resource'
    [IO.Directory]::Move($resourceRoot, (Join-Path $sourceSkill 'references'))
    Assert-True ((Join-Path $sourceSkill "references/$resource").Length -gt 260) 'Source fixture did not exceed MAX_PATH'

    $env:XDG_CONFIG_HOME = Join-Path $temp ('global config ' + ('g' * 83))
    $globalConfig = Join-Path $env:XDG_CONFIG_HOME 'opencode'
    $instructions = Join-Path $globalConfig 'AGENTS.md'
    Write-Fixture $instructions 'User configuration'
    Write-Fixture (Join-Path $globalConfig 'skills/custom/SKILL.md') 'User skill'
    Write-Fixture (Join-Path $globalConfig 'agents/custom.md') 'User agent'
    Build-Catalog $fixture
    Invoke-Install $fixtureInstaller 'global' 'opencode'

    $installedConfig = [IO.File]::ReadAllText($instructions)
    $reference = $fixture.Replace('\', '/') + '/skills/demo/guide.md'
    Assert-True ($installedConfig.Contains("](<$reference>)")) 'Config contains an invalid path'
    $backup = Get-ChildItem -LiteralPath $globalConfig -Filter 'AGENTS.md.bak.*' -File
    Assert-True ([IO.File]::ReadAllText($backup.FullName) -eq 'User configuration') 'Config backup is missing or wrong'
    Assert-True (Test-Path -LiteralPath (Join-Path $globalConfig 'skills/old-skill/SKILL.md')) 'Domain skill not discovered'
    Assert-True (-not (Test-Path -LiteralPath (Join-Path $globalConfig 'skills/hidden'))) 'Ungrouped skill was installed'

    $installedSkill = Join-Path $globalConfig 'skills/old-skill'
    Assert-True ((Join-Path $installedSkill "references/$resource").Length -gt 260) 'Installed fixture did not exceed MAX_PATH'
    $verified = Join-Path $temp 'verify'
    [IO.Directory]::Move((Join-Path $installedSkill 'references'), $verified)
    Assert-True ([IO.File]::ReadAllText((Join-Path $verified $resource)) -ceq 'Long-path resource') 'Long-path resource was not copied'
    [IO.Directory]::Move($verified, (Join-Path $installedSkill 'references'))

    Build-Catalog $fixture
    Invoke-Install $fixtureInstaller 'global' 'opencode'
    [IO.Directory]::Move((Join-Path $installedSkill 'references'), $verified)
    Assert-True ([IO.File]::ReadAllText((Join-Path $verified $resource)) -ceq 'Long-path resource') 'Long-path resource was lost on reinstall'
    [IO.Directory]::Move($verified, (Join-Path $installedSkill 'references'))

    # A catalog entry whose SKILL.md is gone is stale: the install stops and the
    # previous installation stays as it was.
    [IO.Directory]::Move((Join-Path $sourceSkill 'references'), $resourceRoot)
    Remove-Item -LiteralPath (Join-Path $sourceSkill 'SKILL.md')
    & $fixtureInstaller 'global' 'opencode'
    Assert-True ($LASTEXITCODE -ne 0) 'A stale catalog entry did not fail the installation'
    Assert-True (Test-Path -LiteralPath (Join-Path $globalConfig 'skills/old-skill/SKILL.md')) 'Stale catalog entry removed an installed skill'
    Write-Fixture (Join-Path $sourceSkill 'SKILL.md') 'Old skill'
    [IO.Directory]::Move($resourceRoot, (Join-Path $sourceSkill 'references'))

    [IO.Directory]::Move((Join-Path $sourceSkill 'references'), $resourceRoot)
    Remove-Item -LiteralPath $sourceSkill -Recurse -Force
    Write-Fixture (Join-Path $fixture 'skills/demo/skills/new-skill/SKILL.md') 'New skill'
    Build-Catalog $fixture
    Invoke-Install $fixtureInstaller 'global' 'opencode'

    Assert-True (-not (Test-Path -LiteralPath (Join-Path $globalConfig 'skills/old-skill'))) 'Stale skill was not removed'
    Assert-True (-not (Test-Path -LiteralPath (Join-Path $globalConfig 'agents/old-agent.md'))) 'Stale agent was not removed'
    Assert-True (Test-Path -LiteralPath (Join-Path $globalConfig 'skills/custom/SKILL.md')) 'User skill was removed'
    Assert-True (Test-Path -LiteralPath (Join-Path $globalConfig 'agents/custom.md')) 'User agent was removed'
    $manifest = Get-Content -LiteralPath (Join-Path $globalConfig 'kpbot-manifest.json') -Raw | ConvertFrom-Json
    Assert-True (@($manifest.installed_skills).Count -eq 1 -and $manifest.installed_skills[0] -eq 'new-skill') 'Wrong managed skills in manifest'
    Assert-True (@(Get-ChildItem -LiteralPath $globalConfig -Filter 'AGENTS.md.bak.*' -File).Count -eq 1) 'Unchanged config was backed up again'

    # Selective plugin installation (--plugins / --list-plugins) and dependency closure
    $selectiveProject = Join-Path $temp 'selective project'
    $listed = & $installer 'project' 'claude' '--list-plugins'
    Assert-True ($LASTEXITCODE -eq 0 -and ($listed -match '^kpbot-db-redis\tplugin\t')) '--list-plugins failed in PowerShell'
    & $installer 'project' 'claude' $selectiveProject '--plugins' 'kpbot-db-redis'
    Assert-True ($LASTEXITCODE -eq 0) 'PowerShell --plugins kpbot-db-redis failed'
    Assert-True (Test-Path -LiteralPath (Join-Path $selectiveProject '.claude/skills/redis-optimize/SKILL.md')) 'Missing redis skill'
    Assert-True (Test-Path -LiteralPath (Join-Path $selectiveProject '.claude/skills/arm-spe-analysis/SKILL.md')) 'Missing transitive dependency skill'
    Assert-True (-not (Test-Path -LiteralPath (Join-Path $selectiveProject '.claude/skills/mysql-architecture'))) 'Unselected plugin was installed'
    & $installer 'project' 'claude' (Join-Path $temp 'bad-empty') '--plugins='
    Assert-True ($LASTEXITCODE -ne 0 -and -not (Test-Path -LiteralPath (Join-Path $temp 'bad-empty/.claude'))) 'Empty --plugins= should fail closed'
    $badCaseOut = & $installer 'project' 'claude' (Join-Path $temp 'bad-case') '--plugins' 'KPBOT-DB-REDIS' 2>&1 | Out-String
    Assert-True ($LASTEXITCODE -ne 0 -and $badCaseOut -match 'unknown plugin' -and -not (Test-Path -LiteralPath (Join-Path $temp 'bad-case/.claude'))) 'Uppercase plugin name should fail with unknown plugin'

    # OpenCode platform rendering in install.ps1 must honor KPBOT_PYTHON when python3/python are absent from PATH.
    $kpbotPyProject = Join-Path $temp 'kpbot-python-opencode'
    $savedPath = $env:PATH
    $savedKpbotPython = $env:KPBOT_PYTHON
    $savedNoAuto = $env:KPBOT_NO_AUTOBUILD_CATALOG
    try {
        $resolvedPy = $null
        foreach ($cand in 'python3', 'python') {
            $cmd = Get-Command $cand -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($cmd) {
                $savedPref = $ErrorActionPreference
                $ErrorActionPreference = 'Continue'
                & $cmd.Source -c 'import sys; sys.exit(0 if sys.version_info[0] >= 3 else 1)' *> $null
                $ErrorActionPreference = $savedPref
                if ($LASTEXITCODE -eq 0) { $resolvedPy = $cmd.Source; break }
            }
        }
        Assert-True ($null -ne $resolvedPy) 'Python 3 is required for KPBOT_PYTHON PowerShell regression check'
        $emptyPath = Join-Path $temp 'empty-path'
        [void][IO.Directory]::CreateDirectory($emptyPath)
        $env:PATH = $emptyPath
        # Disable catalog auto-build so this check exercises the opencode rendering Find-Python3 path directly ($pyExe is $null).
        $env:KPBOT_NO_AUTOBUILD_CATALOG = '1'
        Remove-Item Env:KPBOT_PYTHON -ErrorAction SilentlyContinue
        $noPyOut = & $fixtureInstaller 'project' 'opencode' (Join-Path $temp 'kpbot-python-opencode-fail') 2>&1 | Out-String
        Assert-True ($LASTEXITCODE -ne 0 -and $noPyOut -match 'KPBOT_PYTHON') 'install.ps1 opencode should fail mentioning KPBOT_PYTHON when no Python 3 is available'
        $env:KPBOT_PYTHON = $resolvedPy
        Invoke-Install $fixtureInstaller 'project' 'opencode' $kpbotPyProject
        Assert-True (Test-Path -LiteralPath (Join-Path $kpbotPyProject '.opencode/skills/new-skill/SKILL.md')) 'install.ps1 opencode failed to use KPBOT_PYTHON'
    } finally {
        $env:PATH = $savedPath
        if ($null -eq $savedKpbotPython) { Remove-Item Env:KPBOT_PYTHON -ErrorAction SilentlyContinue } else { $env:KPBOT_PYTHON = $savedKpbotPython }
        if ($null -eq $savedNoAuto) { Remove-Item Env:KPBOT_NO_AUTOBUILD_CATALOG -ErrorAction SilentlyContinue } else { $env:KPBOT_NO_AUTOBUILD_CATALOG = $savedNoAuto }
    }

    Write-Host 'PowerShell installation regression checks passed.'
} finally {
    $env:XDG_CONFIG_HOME = $originalConfigHome
    if ($windows -and ('KPBot.InstallTree' -as [type])) {
        [KPBot.InstallTree]::Remove($temp)
    } elseif (Test-Path -LiteralPath $temp) {
        Remove-Item -LiteralPath $temp -Recurse -Force
    }
}
