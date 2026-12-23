#Requires -Version 5.1
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# Install KPBot skills from Windows PowerShell or PowerShell 7.

$ErrorActionPreference = 'Stop'
$useWin32Tree = [Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT

function Show-Usage {
    Write-Host @'
Usage: install.ps1 [project|global] [claude|opencode|dsh] [install_path] [--plugins <a,b,...>] [--list-plugins]
       install.ps1 -h | --help

Defaults: project, claude, current directory.
A global DSH path overrides DSH_HOME. Other global installs use the user config directory.
Options:
  --plugins <a,b,...>  Install only these plugins and their dependency closure
  --list-plugins       List plugins available for the target tool and exit
Examples:
  .\install.ps1 project claude 'C:\My Project'
  .\install.ps1 project claude 'C:\My Project' --plugins kpbot-db-mysql
  .\install.ps1 global opencode --list-plugins
  .\install.ps1 global dsh 'C:\My DSH Home'
'@
}

function Read-JsonFile($Path) {
    if ([IO.File]::Exists($Path)) {
        Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
    }
}

function Find-Python3 {
    $candidates = @()
    if ($env:KPBOT_PYTHON) { $candidates += $env:KPBOT_PYTHON }
    $candidates += @('python3', 'python')
    $savedPreference = $ErrorActionPreference
    foreach ($candidate in $candidates) {
        $exe = $null
        if ([IO.File]::Exists($candidate)) {
            $exe = $candidate
        } else {
            $command = Get-Command $candidate -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($command) { $exe = $command.Source }
        }
        if (-not $exe) { continue }
        # A stub (e.g., Windows Store alias exiting 9009) writes to stderr; under Stop that would throw before the exit code is read.
        $ErrorActionPreference = 'Continue'
        & $exe -c 'import sys; sys.exit(0 if sys.version_info[0] >= 3 else 1)' *> $null
        $ErrorActionPreference = $savedPreference
        if ($LASTEXITCODE -eq 0) { return $exe }
    }
    return $null
}


function Copy-Tree($Source, $Destination) {
    if ($useWin32Tree) {
        [KPBot.InstallTree]::Copy($Source, $Destination)
        return
    }
    [void][IO.Directory]::CreateDirectory($Destination)
    foreach ($child in Get-ChildItem -LiteralPath $Source -Force) {
        $target = Join-Path $Destination $child.Name
        if ($child.PSIsContainer) {
            Copy-Tree $child.FullName $target
        } else {
            [IO.File]::Copy($child.FullName, $target, $true)
        }
    }
}

function Remove-InstallItem($Path) {
    if ($useWin32Tree) {
        [KPBot.InstallTree]::Remove($Path)
        return
    }
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if ($null -eq $item) { return }
    if ($item.PSIsContainer -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        # Remove a Windows junction without following it into another directory.
        [IO.Directory]::Delete($item.FullName)
    } else {
        Remove-Item -LiteralPath $item.FullName -Recurse -Force
    }
}

function Assert-LeafName($Name) {
    if ($Name -isnot [string] -or $Name -in @('', '.', '..') -or
        $Name -match '[<>:"/\\|?*\x00-\x1f]|[. ]$') {
        throw "Invalid installation manifest entry: '$Name'"
    }
}

function Install-Config($Source, $Target, $Level, $ProjectRoot) {
    if (-not [IO.File]::Exists($Source) -or $Source -eq $Target) { return }

    $content = [IO.File]::ReadAllText($Source)
    if ($Level -eq 'global' -or $ProjectRoot -ne $PSScriptRoot) {
        $prefix = $PSScriptRoot.Replace('\', '/') + '/skills/'
        $content = [regex]::Replace($content, '\]\(skills/([^)\r\n]+)\)', {
            param($link)
            '](<' + $prefix + $link.Groups[1].Value + '>)'
        }).Replace('`skills/', '`' + $prefix)
    }
    if ([IO.File]::Exists($Target)) {
        $existing = [IO.File]::ReadAllText($Target)
        if ($content -ceq $existing) { return }

        $backup = "$Target.bak.$(Get-Date -Format 'yyyyMMdd_HHmmss_fffffff')"
        [IO.File]::Copy($Target, $backup)
        Write-Host "Backed up configuration to $backup"
        $nonInteractive = [Environment]::GetCommandLineArgs() -match '^[-/]noni(nteractive)?$'
        if ($Level -eq 'global' -and -not $nonInteractive -and $Host.Name -eq 'ConsoleHost' -and
            -not [Console]::IsInputRedirected -and -not [Console]::IsOutputRedirected) {
            $choice = Read-Host "Replace, merge, or skip $(Split-Path -Leaf $Target)? [O/M/S]"
            switch -Wildcard ($choice) {
                's*' { return }
                'm*' { $content += "`n`n<!-- === User custom content below === -->`n`n" + $existing }
            }
        }
    }

    $temp = "$Target.$([IO.Path]::GetRandomFileName())"
    try {
        [IO.File]::WriteAllText($temp, $content)
        Move-Item -LiteralPath $temp -Destination $Target -Force
    } finally {
        [IO.File]::Delete($temp)
    }
}

if ('--help' -in $args -or '-h' -in $args) {
    Show-Usage
    exit 0
}
if ($args.Count -eq 0) {
    Show-Usage
    exit 1
}

function Resolve-PluginClosure($PackageMap, [string[]]$Wanted) {
    $cleaned = @($Wanted | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($cleaned.Count -eq 0) {
        throw '--plugins needs a comma-separated list of plugin names (see --list-plugins)'
    }
    $closure = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
    $stack = New-Object 'System.Collections.Generic.Stack[string]'
    foreach ($n in $cleaned) { $stack.Push($n) }
    while ($stack.Count -gt 0) {
        $name = $stack.Pop()
        if ($closure.Contains($name)) { continue }
        if ($PackageMap.Keys -cnotcontains $name) {
            $known = ($PackageMap.Keys | Sort-Object) -join ', '
            throw "unknown plugin '$name'; known plugins: $known"
        }
        [void]$closure.Add($name)
        $pkg = $PackageMap[$name]
        if ($pkg.dependencies) {
            foreach ($dep in @($pkg.dependencies)) { $stack.Push([string]$dep) }
        }
    }
    return $closure
}

try {
    $positional = @()
    $pluginValues = @()
    $hasPlugins = $false
    $listPlugins = $false
    for ($i = 0; $i -lt $args.Count; $i++) {
        $arg = [string]$args[$i]
        if ($arg -ceq '--list-plugins') {
            $listPlugins = $true
        } elseif ($arg -ceq '--plugins') {
            $hasPlugins = $true
            if ($i + 1 -ge $args.Count) {
                throw '--plugins needs a comma-separated list of plugin names (see --list-plugins)'
            }
            $i++
            $pluginValues += [string]$args[$i]
        } elseif ($arg.StartsWith('--plugins=')) {
            $hasPlugins = $true
            $pluginValues += $arg.Substring('--plugins='.Length)
        } else {
            $positional += $arg
        }
    }
    $requestedPlugins = $null
    if ($hasPlugins) {
        $requestedPlugins = @($pluginValues | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
        if ($requestedPlugins.Count -eq 0) {
            throw '--plugins needs a comma-separated list of plugin names (see --list-plugins)'
        }
    }

    $level = 'project'
    $tool = 'claude'
    $position = 0
    if ($position -lt $positional.Count -and $positional[$position] -cin @('project', 'global')) {
        $level = $positional[$position]
        $position++
    }
    if ($position -lt $positional.Count -and $positional[$position] -cin @('claude', 'opencode', 'dsh')) {
        $tool = $positional[$position]
        $position++
    }
    if ($positional.Count - $position -gt 1) {
        throw 'Expected [project|global] [claude|opencode|dsh] [install_path]. See --help.'
    }
    $installPath = if ($position -lt $positional.Count) { $positional[$position] } else { $null }

    if ($tool -eq 'dsh') {
        $node = Get-Command node -CommandType Application | Select-Object -First 1
        $adapterArgs = @('install', $level, 'dsh')
        if ($installPath) { $adapterArgs += $installPath }
        if ($listPlugins) { $adapterArgs += '--list-plugins' }
        if ($requestedPlugins) { $adapterArgs += @('--plugins', ($requestedPlugins -join ',')) }
        & $node.Source (Join-Path $PSScriptRoot 'adapters/dsh/install.mjs') @adapterArgs
        exit $LASTEXITCODE
    }

    if ($useWin32Tree -and -not ('KPBot.InstallTree' -as [type])) {
        Add-Type -Path (Join-Path $PSScriptRoot 'adapters/windows/InstallTree.cs')
    }

    $projectRoot = $PWD.ProviderPath
    if ($level -eq 'project' -and $installPath) {
        $projectRoot = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($installPath)
    }
    $configName = 'CLAUDE.md'
    $configRoot = Join-Path $projectRoot '.claude'
    if ($tool -eq 'opencode') {
        $configName = 'AGENTS.md'
        $configRoot = Join-Path $projectRoot '.opencode'
    }
    $configTarget = Join-Path $projectRoot $configName
    if ($level -eq 'global') {
        if ($tool -eq 'opencode') {
            $configHome = $env:XDG_CONFIG_HOME
            if (-not $configHome) { $configHome = Join-Path $HOME '.config' }
            $configHome = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($configHome)
            $configRoot = Join-Path $configHome 'opencode'
        } else {
            $configRoot = Join-Path $HOME '.claude'
        }
        $configTarget = Join-Path $configRoot $configName
    }

    $pluginsRoot = Join-Path $PSScriptRoot 'skills'
    $skills = [ordered]@{}

    # --- Catalog selection (docs/governance/repo-structure.md section 1.1) ---
    # Same three rules as tools/catalog_select.py: package declares the tool, the
    # skill is not in the package's <tool>.exclude, and the skill's platforms
    # include the tool. catalog/skills.json + catalog/packages.json are the only
    # source of the install set: the skills live in two layouts (package skills/
    # trees and skills/domains, workflows, tools) and only the catalog describes
    # both, so a missing or unreadable catalog stops the install before anything
    # is touched.
    $catalogSkills = Join-Path $PSScriptRoot 'catalog/skills.json'
    $catalogPackages = Join-Path $PSScriptRoot 'catalog/packages.json'
    $builder = Join-Path $PSScriptRoot 'tools/build_catalog.py'
    $hasSkills = [IO.File]::Exists($catalogSkills)
    $hasPackages = [IO.File]::Exists($catalogPackages)
    $allowAuto = $env:KPBOT_NO_AUTOBUILD_CATALOG -ne '1'
    $hasBuilder = [IO.File]::Exists($builder)
    $pyExe = $null
    if ($allowAuto -and $hasBuilder) {
        $pyExe = Find-Python3
    }
    $skillDoc = $null
    $packageMap = New-Object 'System.Collections.Generic.Dictionary[string,object]' ([System.StringComparer]::Ordinal)
    if (-not $hasSkills -and -not $hasPackages -and $allowAuto -and $hasBuilder -and $pyExe) {
        try {
            $rawDerived = (& $pyExe $builder '--json-stdout' | Out-String)
            if ($LASTEXITCODE -ne 0) { throw "tools/build_catalog.py exited with code $LASTEXITCODE" }
            $derived = $rawDerived | ConvertFrom-Json
            $skillDoc = $derived.skills
            $packageDoc = $derived.packages
            foreach ($p in $packageDoc.packages.PSObject.Properties) { $packageMap[$p.Name] = $p.Value }
        } catch {
            throw "catalog unusable for $tool. Run tools/build_catalog.py and tools/validate_catalog.py, then retry. $_"
        }
    } else {
        if (-not ($hasSkills -and $hasPackages)) {
            throw 'catalog/skills.json or catalog/packages.json is missing; run tools/build_catalog.py to regenerate it.'
        }
        try {
            $skillDoc = Read-JsonFile $catalogSkills
            $packageDoc = Read-JsonFile $catalogPackages
            foreach ($p in $packageDoc.packages.PSObject.Properties) { $packageMap[$p.Name] = $p.Value }
        } catch {
            throw "catalog unusable for $tool. Run tools/build_catalog.py and tools/validate_catalog.py, then retry. $_"
        }
        if ($allowAuto -and $hasBuilder) {
            if (-not $pyExe) {
                throw 'Catalog freshness check failed: Python 3 is required to verify materialized catalog/*.json in source checkouts (set KPBOT_PYTHON or KPBOT_NO_AUTOBUILD_CATALOG=1)'
            }
            $savedPref = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            & $pyExe $builder '--check' '--require-files' *> $null
            $checkCode = $LASTEXITCODE
            $ErrorActionPreference = $savedPref
            if ($checkCode -ne 0) {
                throw 'catalog is stale, rerun tools/build_catalog.py (or remove materialized catalog/*.json in source checkouts)'
            }
        }
    }
    if ($listPlugins) {
        $counts = New-Object 'System.Collections.Generic.Dictionary[string,int]' ([System.StringComparer]::Ordinal)
        foreach ($s in $skillDoc.skills) {
            $pkg = $packageMap[$s.package]
            if (-not $pkg -or $tool -cnotin @($pkg.platforms)) { continue }
            $excl = @()
            if ($pkg.skills.exclude -and $pkg.skills.exclude.$tool) { $excl = @($pkg.skills.exclude.$tool) }
            if ($s.id -cin $excl) { continue }
            if ($tool -cnotin @($s.platforms)) { continue }
            $counts[$s.package] = ($(if ($counts.ContainsKey($s.package)) { $counts[$s.package] } else { 0 })) + 1
        }
        foreach ($name in ($packageMap.Keys | Sort-Object)) {
            $pkg = $packageMap[$name]
            if ($tool -cnotin @($pkg.platforms)) { continue }
            $kind = if ($pkg.kind) { [string]$pkg.kind } else { 'plugin' }
            $cnt = if ($counts.ContainsKey($name)) { $counts[$name] } else { 0 }
            if ($kind -ne 'bundle' -and $cnt -eq 0) { continue }
            $deps = if ($pkg.dependencies) { (@($pkg.dependencies) -join ',') } else { '' }
            Write-Output "$name`t$kind`t$cnt`t$deps"
        }
        exit 0
    }
    $allowedPackages = if ($requestedPlugins) { Resolve-PluginClosure $packageMap $requestedPlugins } else { $null }
    $skillPackages = New-Object 'System.Collections.Generic.Dictionary[string,string]' ([System.StringComparer]::Ordinal)
    try {
        foreach ($s in $skillDoc.skills) {
            if ($null -ne $allowedPackages -and -not $allowedPackages.Contains([string]$s.package)) { continue }
            $pkg = $packageMap[$s.package]
            if (-not $pkg -or $tool -cnotin @($pkg.platforms)) { continue }
            $excl = @()
            if ($pkg.skills.exclude -and $pkg.skills.exclude.$tool) { $excl = @($pkg.skills.exclude.$tool) }
            if ($s.id -cin $excl) { continue }
            if ($tool -cnotin @($s.platforms)) { continue }
            # catalog sources end with '/'; the Win32 extended-path copy used below
            # rejects a trailing separator, so normalise before Join-Path.
            $rel = $s.source.TrimEnd('/')
            $src = Join-Path $PSScriptRoot $rel
            # A listed skill whose SKILL.md is gone means the catalog is stale; skipping it
            # would silently retire an installed skill (same rule as tools/catalog_select.py).
            if (-not [IO.File]::Exists((Join-Path $src 'SKILL.md'))) {
                throw "catalog is stale, rerun tools/build_catalog.py: missing SKILL.md under $rel"
            }
            if (-not $skills.Contains($s.id)) {
                $skills[$s.id] = $src
                $skillPackages[[string]$s.id] = [string]$s.package
            }
        }
    } catch {
        throw "catalog unusable for $tool. Run tools/build_catalog.py and tools/validate_catalog.py, then retry. $_"
    }
    if ($skills.Count -eq 0) { throw "catalog selects no skill for $tool; run tools/build_catalog.py and tools/validate_catalog.py, then retry." }

    $skillsRoot = Join-Path $configRoot 'skills'
    $agentsRoot = Join-Path $configRoot 'agents'
    $manifestPath = Join-Path $configRoot 'kpbot-manifest.json'
    if ([IO.Directory]::Exists($manifestPath) -or [IO.Directory]::Exists($configTarget)) {
        throw 'Expected file paths for the manifest and tool configuration.'
    }
    $previous = Read-JsonFile $manifestPath
    $previousSkills = @()
    $previousAgents = @()
    # Bash manifests inventory all directories, including user skills.
    if ($previous.brand -eq 'KPBot' -and $previous.tool -eq $tool -and $previous.installer -eq 'powershell') {
        if ($previous.installed_skills) { $previousSkills = @($previous.installed_skills) }
        if ($previous.installed_agents) { $previousAgents = @($previous.installed_agents) }
    }
    foreach ($name in ($previousSkills + $previousAgents)) { Assert-LeafName $name }

    $package = Read-JsonFile (Join-Path $PSScriptRoot 'package.json')
    [void][IO.Directory]::CreateDirectory($configRoot)
    $stage = Join-Path $configRoot ([IO.Path]::GetRandomFileName())
    try {
        [void][IO.Directory]::CreateDirectory($stage)
        foreach ($name in $skills.Keys) {
            Copy-Tree $skills[$name] (Join-Path $stage $name)
        }

        $prepared = @(Get-ChildItem -LiteralPath $stage -Directory | Sort-Object Name)
        if ($prepared.Count -eq 0) { throw "No KPBot skills found for $tool." }

        if ($tool -eq 'opencode') {
            # Same step as install.sh: apply the OpenCode platform rules (docs/platforms/platform-adapters.md
            # section 3) to the staged KPBot skills with the shared renderer. The stage holds only
            # what this installer copied, so nothing outside its reach is touched.
            $renderPython = if ($pyExe) { $pyExe } else { Find-Python3 }
            if (-not $renderPython) {
                throw 'The opencode target needs Python 3 for platform rendering (tried KPBOT_PYTHON, python3, and python).'
            }
            $renderArgs = @((Join-Path $PSScriptRoot 'tools/render_skills.py'), '--installed-root', $stage, '--platform', 'opencode')
            foreach ($dir in $prepared) { $renderArgs += @('--skill', $dir.Name) }
            & $renderPython @renderArgs
            if ($LASTEXITCODE -ne 0) {
                throw "OpenCode platform rendering failed (exit $LASTEXITCODE). An agent definition that still carries a scalar tools key can stop OpenCode from starting, so the install stops here."
            }
        }
        $commonRoot = Join-Path $pluginsRoot 'shared/core'
        $commonScripts = @(Get-ChildItem -LiteralPath $commonRoot -Filter '*.sh' -File -ErrorAction SilentlyContinue)
        $agents = [ordered]@{}
        foreach ($skill in $prepared) {
            $content = [IO.File]::ReadAllText((Join-Path $skill.FullName 'SKILL.md'))
            foreach ($script in $commonScripts) {
                if (-not $content.Contains($script.Name)) { continue }
                $scriptsDir = Join-Path $skill.FullName 'scripts'
                $target = Join-Path $scriptsDir $script.Name
                if (-not [IO.File]::Exists($target)) {
                    [void][IO.Directory]::CreateDirectory($scriptsDir)
                    [IO.File]::Copy($script.FullName, $target)
                }
            }
            $agentDir = Join-Path $skill.FullName 'agents'
            if (-not [IO.Directory]::Exists($agentDir)) { continue }
            foreach ($agent in Get-ChildItem -LiteralPath $agentDir -Filter '*.md' -File) {
                $target = Join-Path $agentsRoot $agent.Name
                if (-not $agents.Contains($agent.Name) -and
                    ($agent.Name -in $previousAgents -or -not (Test-Path -LiteralPath $target))) {
                    $agents[$agent.Name] = Join-Path (Join-Path $skill.Name 'agents') $agent.Name
                }
            }
        }

        Write-Host "Installing $($prepared.Count) KPBot skills for $tool ($level) in $configRoot"
        [void][IO.Directory]::CreateDirectory($skillsRoot)
        [void][IO.Directory]::CreateDirectory($agentsRoot)
        foreach ($skill in $prepared) {
            $target = Join-Path $skillsRoot $skill.Name
            Remove-InstallItem $target
            [IO.Directory]::Move($skill.FullName, $target)
        }
        foreach ($name in $previousSkills) {
            if ($name -notin $prepared.Name) { Remove-InstallItem (Join-Path $skillsRoot $name) }
        }
        foreach ($name in $agents.Keys) {
            $target = Join-Path $agentsRoot $name
            if ($name -in $previousAgents) { Remove-InstallItem $target }
            [IO.File]::Copy((Join-Path $skillsRoot $agents[$name]), $target)
        }
        foreach ($name in $previousAgents) {
            if (-not $agents.Contains($name)) { Remove-InstallItem (Join-Path $agentsRoot $name) }
        }
        Remove-InstallItem (Join-Path $configRoot 'kpbot')
        Install-Config (Join-Path $PSScriptRoot 'CLAUDE.md') $configTarget $level $projectRoot

        $reqPluginList = if ($requestedPlugins) { [string[]]@($requestedPlugins | Sort-Object -Unique) } else { [string[]]@('*') }
        $instPluginSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
        foreach ($dir in $prepared) {
            if ($skillPackages.ContainsKey($dir.Name)) { [void]$instPluginSet.Add($skillPackages[$dir.Name]) }
        }
        $instPluginList = [string[]]@($instPluginSet | Sort-Object)

        $manifest = [ordered]@{
            brand = 'KPBot'
            version = $package.version
            level = $level
            tool = $tool
            requested_plugins = $reqPluginList
            installed_plugins = $instPluginList
            installed_skills = [string[]]@($prepared.Name)
            installed_agents = [string[]]@($agents.Keys)
            installer = 'powershell'
            brand_dir = $configRoot
            install_time = [DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ")
        }
        $tempManifest = Join-Path $stage 'kpbot-manifest.json'
        [IO.File]::WriteAllText($tempManifest, (($manifest | ConvertTo-Json) + "`n"))
        Move-Item -LiteralPath $tempManifest -Destination $manifestPath -Force
        Write-Host "KPBot installed successfully. Start $tool to use the skills."
    } finally {
        Remove-InstallItem $stage
    }
} catch {
    [Console]::Error.WriteLine("KPBot installation failed: $($_.Exception.Message)")
    exit 1
}
exit 0
