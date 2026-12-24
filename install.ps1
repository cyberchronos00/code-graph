# cg installer for Windows (PowerShell 5.1+): installs (or updates / removes) the `cg` command with uv or pipx, then
# sets up the Node / PHP / Dart extractor dependencies in the user cache. Never elevates; prints each step.
#
#   irm https://raw.githubusercontent.com/cyberchronos00/code-graph/main/install.ps1 | iex
#   .\install.ps1 [-Update] [-Version vX.Y.Z] [-Source PATH|URL] [-With rust,c,kotlin,java,swift,go,csharp]
#                 [-NoExtractors] [-Uninstall] [-DryRun]
[CmdletBinding()]
param(
    [switch]$Update,
    [switch]$Uninstall,
    [string]$Version = "",
    [string]$Source = "",
    [string]$With = "",
    [switch]$NoExtractors,
    [switch]$DryRun
)
$ErrorActionPreference = "Stop"
# Windows PowerShell 5.1 may still default to TLS 1.0; GitHub and PyPI need TLS 1.2.
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
} catch { }

$RepoUrl = "https://github.com/cyberchronos00/code-graph"
$Pkg = "cg-code-graph"
$OldPkg = "codegraph"   # the package name up to v0.9.0 (installs from the git URL)
$MinPy = [version]"3.11"

function Say($msg) { Write-Host "cg-install: $msg" }
function Run([string]$exe, [string[]]$argv) {
    Say "+ $exe $($argv -join ' ')"
    if ($DryRun) { return }
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"   # PS 5.1 turns native stderr into errors when Stop is set
    try {
        & $exe @argv
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    if ($null -ne $code -and $code -ne 0) { throw "$exe exited with $code" }
}
function Have($name) { [bool](Get-Command $name -ErrorAction SilentlyContinue) }
function Invoke-Native([string]$exe, [string[]]$argv) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $out = & $exe @argv 2>$null
        return $out
    } catch {
        return $null
    } finally {
        $ErrorActionPreference = $prev
    }
}

function Install-ScipJavaLauncher([string]$ver, [string]$range) {
    # POSIX sh launchers run on Windows through `java -jar` (the payload is a JAR with a shell header).
    $dest = Join-Path $localBin "scip-java-$ver"
    $cmd = "$dest.cmd"
    if ((Test-Path $dest) -and (Test-Path $cmd)) { Say "scip-java ${ver}: already installed"; return }
    if (-not (Have "java") -and -not $env:JAVA_HOME) { Say "scip-java ${ver}: no JDK on PATH yet; cg setup will try a user-directory JDK" }
    if ($DryRun) { Say "scip-java ${ver}: would download the launcher ($range) and wrap it as $cmd"; return }
    New-Item -ItemType Directory -Force -Path $localBin | Out-Null
    $base = "https://github.com/scip-code/scip-java/releases/download/v$ver/scip-java-v$ver"
    Say "scip-java ${ver}: downloading the launcher ($range) and wrapping it as $cmd"
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $base -OutFile "$dest.part"
        Invoke-WebRequest -UseBasicParsing -Uri "$base.sha256" -OutFile "$dest.sha256"
        $want = ((Get-Content "$dest.sha256" -Raw).Trim() -split '\s+')[0]
        $got = (Get-FileHash "$dest.part" -Algorithm SHA256).Hash.ToLowerInvariant()
        Remove-Item "$dest.sha256" -ErrorAction SilentlyContinue
        if ($want -and ($want.ToLowerInvariant() -eq $got)) {
            Move-Item -Force "$dest.part" $dest
            Set-Content -Path $cmd -Encoding ASCII -Value "@echo off`r`njava -jar `"%~dp0scip-java-$ver`" %*`r`n"
        } else {
            Remove-Item "$dest.part" -ErrorAction SilentlyContinue
            Say "scip-java ${ver}: checksum mismatch, not installed"
        }
    } catch {
        Say "scip-java ${ver}: download failed ($($_.Exception.Message))"
    }
}

function Get-Spec {
    if ($Source) {
        if ($Source -match '^(git\+|https?://)' -or $Source -match '\.(whl|tar\.gz)$') { $s = $Source }
        elseif (Test-Path (Join-Path $Source "pyproject.toml")) { $s = (Resolve-Path $Source).Path }
        else { throw "-Source ${Source}: no pyproject.toml there" }
    } else { $s = "git+$RepoUrl" }
    if ($Version) {
        if ($s -notmatch '^git\+') { throw "-Version only applies to the git source" }
        $s = "$s@$Version"
    }
    return $s
}

function Find-Python {
    foreach ($c in @("py -3", "python3", "python")) {
        $parts = $c.Split(" ")
        if (-not (Have $parts[0])) { continue }
        try {
            $extra = @()
            if ($parts.Length -gt 1) { $extra = $parts[1..($parts.Length - 1)] }
            $v = & $parts[0] @extra -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
            if ($v -and ([version]$v -ge $MinPy)) { return $c }
        } catch { }
    }
    return $null
}

function Installed-With {
    if (Have "uv") {
        $listed = Invoke-Native "uv" @("tool", "list")
        if ($listed -match "^$Pkg ") { return "uv" }
    }
    if (Have "pipx") {
        $listed = Invoke-Native "pipx" @("list", "--short")
        if ($listed -match "^$Pkg ") { return "pipx" }
    }
    return "none"
}

function Remove-OldName {
    # an install under the pre-0.9.1 package name owns the `cg` command: remove it first
    if (Have "uv") {
        $listed = Invoke-Native "uv" @("tool", "list")
        if ($listed -match "^$OldPkg ") { Say "removing the install under the old package name $OldPkg (now $Pkg)"; Run "uv" @("tool", "uninstall", $OldPkg) }
    }
    if (Have "pipx") {
        $listed = Invoke-Native "pipx" @("list", "--short")
        if ($listed -match "^$OldPkg ") { Say "removing the install under the old package name $OldPkg (now $Pkg)"; Run "pipx" @("uninstall", $OldPkg) }
    }
}

function Refresh-UserPath {
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$localBin;$(Join-Path $HOME '.cargo\bin');$user;$machine;$env:Path"
}

$localBin = Join-Path $HOME ".local\bin"
Refresh-UserPath

if ($Uninstall) {
    Remove-OldName
    switch (Installed-With) {
        "uv" { Run "uv" @("tool", "uninstall", $Pkg) }
        "pipx" { Run "pipx" @("uninstall", $Pkg) }
        default { Say "cg is not installed with uv or pipx (nothing to uninstall)" }
    }
    $cache = if ($env:CG_CACHE) { $env:CG_CACHE } elseif ($env:CODEGRAPH_CACHE) { $env:CODEGRAPH_CACHE } elseif ($env:CODEGRAPH_CACHE_DIR) { $env:CODEGRAPH_CACHE_DIR } else { Join-Path $env:LOCALAPPDATA "cg" }
    $ex = Join-Path $cache "extractors"
    if ((Test-Path $ex) -and -not $DryRun) { Say "removing the extractor dependencies in $ex"; Remove-Item -Recurse -Force $ex }
    elseif (Test-Path $ex) { Say "would remove the extractor dependencies in $ex" }
    Say "left in place: index caches in $cache, uv / pipx themselves"
    exit 0
}

$installer = if (Have "uv") { "uv" } elseif (Have "pipx") { "pipx" } else { "none" }
if ($installer -eq "none") {
    Say "neither uv nor pipx found: installing uv for this user (https://astral.sh/uv, no elevation)"
    if ($DryRun) { Say "+ irm https://astral.sh/uv/install.ps1 | iex" }
    else {
        Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
        Refresh-UserPath
    }
    $installer = "uv"
}
$spec = Get-Spec
$py = Find-Python
Remove-OldName
Say "installing with $installer from $spec"
if ($installer -eq "uv") {
    if (-not $py) { Say "no Python >= $MinPy found: uv downloads a managed Python for cg's environment" }
    if ($Update -and -not $Source -and -not $Version -and (Installed-With) -eq "uv") { Run "uv" @("tool", "upgrade", $Pkg) }
    else { Run "uv" @("tool", "install", "--force", "--reinstall", "--python", ">=$MinPy", $spec) }
    try { if (-not $DryRun) { uv tool update-shell | Out-Null } } catch { }
} else {
    if (-not $py) { throw "Python >= $MinPy not found (install it from python.org, or install uv)" }
    # pipx upgrade only reinstalls a git install when its version changed: reinstall to get the latest commit
    Run "pipx" @("install", "--force", $spec)
}

Refresh-UserPath
$cg = $null
$cmd = Get-Command cg -ErrorAction SilentlyContinue
if ($cmd) { $cg = $cmd.Source }
if (-not $cg) { $cg = Join-Path $localBin "cg.exe" }
if (-not $NoExtractors) {
    Say "setting up extractor dependencies (TypeScript: npm, PHP: Composer, Dart: pub) for the toolchains present"
    if ($DryRun) { Say "+ $cg setup" }
    else {
        & $cg setup
        if ($LASTEXITCODE -ne 0) { Say "some extractor dependencies were not installed; ``cg doctor`` says which and how" }
    }
}
foreach ($w in ($With.Split(",") | Where-Object { $_ })) {
    switch ($w.Trim()) {
        "rust" {
            if (Have "rust-analyzer") { Say "rust: rust-analyzer already installed" }
            elseif (Have "rustup") { Run "rustup" @("component", "add", "rust-analyzer") }
            else { Say "rust: install Rust from https://rustup.rs, then: rustup component add rust-analyzer" }
        }
        { $_ -in "c", "cpp" } { Say "c: scip-clang has no Windows release binary; C / C++ stays heuristic (docs/native.md)" }
        "kotlin" {
            Say "kotlin: installing a user-directory JDK / coursier / scip-java when missing (same path as -With java)"
            if ($DryRun) { Say "+ $cg setup kotlin" } else { & $cg setup kotlin }
            Install-ScipJavaLauncher "0.13.1" "Kotlin 2.2.0 - 2.2.10"
            Install-ScipJavaLauncher "0.14.2" "Kotlin 2.2.20+"
        }
        "java" {
            Say "java: installing a user-directory JDK / coursier / scip-java when missing. Heuristic Java indexing does not need a JDK."
            if ($DryRun) { Say "+ $cg setup java" } else { & $cg setup java }
            Install-ScipJavaLauncher "0.13.1" "Kotlin 2.2.0 - 2.2.10"
            Install-ScipJavaLauncher "0.14.2" "Kotlin 2.2.20+"
        }
        "swift" {
            Say "swift: install the Swift toolchain (https://www.swift.org/install/windows/); opt in with CG_SWIFT_INDEX=1"
            if (-not $DryRun) { & $cg setup swift }
        }
        "go" { Say "go: install Go (https://go.dev/dl/) and scip-go; exact mode is on when both are on PATH (CG_GO_SCIP=0 turns it off)" }
        "csharp" {
            if (Have "dotnet") {
                Say "csharp: installing scip-dotnet with dotnet tool install --global scip-dotnet"
                Run "dotnet" @("tool", "install", "--global", "scip-dotnet")
                Say "csharp: exact mode stays opt-in (scip-dotnet runs dotnet restore): CG_CSHARP_SCIP=1"
            } else {
                Say "csharp: install the .NET 8+ SDK (https://dotnet.microsoft.com/download), then: dotnet tool install --global scip-dotnet. Heuristic C# indexing does not need it."
            }
        }
        default { Say "-With: unknown '$w' (rust, c, kotlin, java, swift, go, csharp)" }
    }
}
if ($DryRun) { Say "dry run: no install, doctor skipped" }
else {
    try { & $cg doctor } catch { Say "cg doctor reported a problem (see above)" }
}
Say "done. Update later with: .\install.ps1 -Update   (or: uv tool upgrade $Pkg / pipx upgrade $Pkg)"
