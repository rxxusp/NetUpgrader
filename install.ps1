$ErrorActionPreference = "Stop"

$RepoUrl = if ($env:NETUPGRADER_REPO_URL) { $env:NETUPGRADER_REPO_URL } else { "https://github.com/rxxusp/NetUpgrader.git" }
$ArchiveUrl = if ($env:NETUPGRADER_ARCHIVE_URL) { $env:NETUPGRADER_ARCHIVE_URL } else { "https://github.com/rxxusp/NetUpgrader/archive/refs/heads/main.zip" }
$InstallDir = if ($env:NETUPGRADER_INSTALL_DIR) { $env:NETUPGRADER_INSTALL_DIR } else { Join-Path $env:USERPROFILE ".netupgrader" }
$VenvDir = Join-Path $InstallDir "venv"
$VenvScripts = Join-Path $VenvDir "Scripts"

function Write-Step([string]$Message) {
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Find-Python {
    $candidates = @(
        @{ Cmd = "py"; Args = @("-3") },
        @{ Cmd = "python"; Args = @() },
        @{ Cmd = "python3"; Args = @() }
    )

    foreach ($candidate in $candidates) {
        if (Get-Command $candidate.Cmd -ErrorAction SilentlyContinue) {
            try {
                $checkArgs = $candidate.Args + @("-c", "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)")
                & $candidate.Cmd @checkArgs *> $null
                if ($LASTEXITCODE -eq 0) {
                    return $candidate
                }
            } catch {
                continue
            }
        }
    }
    return $null
}

Write-Step "Installing NetUpgrader (Internet Speed Watchdog)..."

$pythonInfo = Find-Python
if (-not $pythonInfo) {
    Write-Host "Error: Python 3.10 or newer is required." -ForegroundColor Red
    Write-Host "Install it with: winget install Python.Python.3.12"
    Write-Host "Or download from: https://www.python.org/downloads/"
    exit 1
}

$versionArgs = $pythonInfo.Args + @("-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')")
$pythonVersion = & $pythonInfo.Cmd @versionArgs
Write-Step "Using Python $pythonVersion ($($pythonInfo.Cmd))"

if (-not (Test-Path $InstallDir)) {
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
}

if (-not (Test-Path $VenvDir)) {
    Write-Step "Creating isolated environment in $VenvDir"
    $venvArgs = $pythonInfo.Args + @("-m", "venv", $VenvDir)
    & $pythonInfo.Cmd @venvArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create virtual environment in $VenvDir"
    }
}

$venvPython = Join-Path $VenvScripts "python.exe"
$venvPip = Join-Path $VenvScripts "pip.exe"

try {
    & $venvPython -m pip install --quiet --upgrade pip *> $null
} catch {
    # Ignore offline pip upgrade failure
}

$localSource = $null
if ($PSScriptRoot) {
    $pyproject = Join-Path $PSScriptRoot "pyproject.toml"
    $pkgInit = Join-Path (Join-Path $PSScriptRoot "netupgrader") "__init__.py"
    if ((Test-Path $pyproject) -and (Test-Path $pkgInit)) {
        $localSource = $PSScriptRoot
    }
}

if ($localSource) {
    Write-Step "Installing NetUpgrader from local directory: $localSource"
    & $venvPip install --upgrade $localSource
} elseif (Get-Command git -ErrorAction SilentlyContinue) {
    Write-Step "Downloading and installing NetUpgrader from GitHub..."
    & $venvPip install --upgrade "git+$RepoUrl"
} else {
    Write-Step "Downloading and installing NetUpgrader archive from GitHub..."
    & $venvPip install --upgrade $ArchiveUrl
}

if ($LASTEXITCODE -ne 0) {
    throw "Failed to install NetUpgrader."
}

# Add venv Scripts folder to User PATH cleanly if not already present.
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
$pathEntries = @()
if ($userPath) {
    $pathEntries = $userPath -split ";" | Where-Object { $_ -and $_.Trim() -ne "" }
}

$normalizedTarget = $VenvScripts.TrimEnd("\").ToLowerInvariant()
$alreadyInUserPath = $false
foreach ($entry in $pathEntries) {
    if ($entry.TrimEnd("\").ToLowerInvariant() -eq $normalizedTarget) {
        $alreadyInUserPath = $true
        break
    }
}

if (-not $alreadyInUserPath) {
    $newUserPath = if ($userPath) { "$userPath;$VenvScripts" } else { $VenvScripts }
    [Environment]::SetEnvironmentVariable("Path", $newUserPath, "User")
    Write-Step "Added $VenvScripts to your User PATH."
}

if (($env:Path -split ";" | ForEach-Object { $_.TrimEnd("\").ToLowerInvariant() }) -notcontains $normalizedTarget) {
    $env:Path = "$VenvScripts;$env:Path"
}

Write-Host ""
Write-Host "NetUpgrader installed successfully!" -ForegroundColor Green
Write-Host ""
Write-Host "Next steps:"
Write-Host "  netupgrader                  # Open the simple Web UI in your browser"
Write-Host "  netupgrader setup            # Run the guided terminal setup wizard"
Write-Host "  netupgrader schedule install # Enable automatic hourly speed checks"
Write-Host ""
Write-Host "(Open a new terminal window if 'netupgrader' is not recognized in other sessions.)"
