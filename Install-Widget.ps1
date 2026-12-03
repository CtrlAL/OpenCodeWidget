[CmdletBinding()]
param(
    [string] $Source = $PSScriptRoot,
    [string] $ConfigRoot = (Join-Path $HOME ".config\opencode"),
    [string] $ConfigPath = "",
    [string] $PluginPath = "",
    [string] $PythonLauncher = "py",
    [switch] $ConfigOnly,
    [switch] $SkipServiceRestart
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$script:ManualPluginRegistrationSkipped = $false

$InstallDir = Join-Path $ConfigRoot "widget"
$PluginDir = if ([string]::IsNullOrWhiteSpace($PluginPath)) {
    Join-Path $InstallDir "plugin"
} else {
    $PluginPath
}
$VenvDir = Join-Path $InstallDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvPythonw = Join-Path $VenvDir "Scripts\pythonw.exe"

function Normalize-Spec([string] $Value) {
    $text = $Value.Trim()
    if ($text -match '^file:///') {
        $text = [Uri]::UnescapeDataString($text.Substring(8))
    }
    return $text.Replace('\', '/').TrimEnd('/').ToLowerInvariant()
}

function Get-ConfigFile {
    if (-not [string]::IsNullOrWhiteSpace($ConfigPath)) {
        return [System.IO.Path]::GetFullPath($ConfigPath)
    }
    $jsonc = Join-Path $ConfigRoot "opencode.jsonc"
    if (Test-Path $jsonc) {
        return $jsonc
    }
    return (Join-Path $ConfigRoot "opencode.json")
}

function Has-LocalPlugin($ConfigObject, [string] $Spec) {
    $property = $ConfigObject.PSObject.Properties["plugins"]
    if ($null -eq $property) {
        return $false
    }
    $wanted = Normalize-Spec $Spec
    foreach ($entry in @($property.Value)) {
        $spec = if ($entry -is [string]) { $entry }
        elseif ($entry -is [pscustomobject] -and $entry.PSObject.Properties["package"]) { [string] $entry.package }
        else { $null }
        if ($spec -and (Normalize-Spec $spec) -eq $wanted) {
            return $true
        }
    }
    return $false
}

function Add-LocalPlugin($ConfigObject, [string] $Spec) {
    $property = $ConfigObject.PSObject.Properties["plugins"]
    $existing = @()
    if ($null -ne $property -and $null -ne $property.Value) {
        $existing = @($property.Value)
    }
    $updated = @($existing) + @($Spec)
    if ($null -eq $property) {
        $ConfigObject | Add-Member -NotePropertyName "plugins" -NotePropertyValue $updated
    } else {
        $ConfigObject.plugins = $updated
    }
}

function Merge-PluginConfig {
    $path = Get-ConfigFile
    $spec = [System.IO.Path]::GetFullPath($PluginDir).Replace('\', '/')
    if ($path.EndsWith(".jsonc", [System.StringComparison]::OrdinalIgnoreCase)) {
        $script:ManualPluginRegistrationSkipped = $true
        Write-Warning "Automatic plugin registration is skipped for .jsonc configs because comments and formatting would be lost. Add the local plugin path manually: $spec"
        return $false
    }

    $hadFile = Test-Path $path
    $original = ""
    if ($hadFile) {
        $original = Get-Content -Raw -LiteralPath $path
    }

    $configObject = $null
    if ($hadFile -and -not [string]::IsNullOrWhiteSpace($original)) {
        $configObject = $original | ConvertFrom-Json
    }
    if ($null -eq $configObject) {
        $configObject = [pscustomobject][ordered]@{}
    }
    if (Has-LocalPlugin $configObject $spec) {
        return $false
    }

    New-Item -ItemType Directory -Force -Path (Split-Path $path -Parent) | Out-Null
    if ($hadFile) {
        $stamp = Get-Date -Format "yyyyMMdd-HHmmss-fff"
        Copy-Item -LiteralPath $path -Destination "$path.bak.$stamp"
    }

    Add-LocalPlugin $configObject $spec
    $json = $configObject | ConvertTo-Json -Depth 32
    Set-Content -LiteralPath $path -Value $json -Encoding utf8 -NoNewline
    return $true
}

function Copy-Runtime {
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    foreach ($file in @("widget.py", "start_widget.bat", "requirements.txt")) {
        $from = Join-Path $Source $file
        if (-not (Test-Path $from)) {
            throw "Missing runtime file: $file"
        }
        Copy-Item -LiteralPath $from -Destination (Join-Path $InstallDir $file) -Force
    }
    foreach ($directory in @("assets", "plugin")) {
        $from = Join-Path $Source $directory
        if (Test-Path $from) {
            $to = Join-Path $InstallDir $directory
            if (Test-Path $to) {
                Remove-Item -LiteralPath $to -Recurse -Force
            }
            Copy-Item -LiteralPath $from -Destination $to -Recurse -Force
        }
    }
}

function Install-PrivateVenv {
    if (-not (Test-Path $VenvPython)) {
        & $PythonLauncher -m venv $VenvDir
        if ($LASTEXITCODE -ne 0) {
            throw "Could not create the private widget virtual environment."
        }
    }
    if (-not (Test-Path $VenvPython)) {
        throw "The private widget virtual environment is incomplete."
    }

    $requirements = Join-Path $InstallDir "requirements.txt"
    & $VenvPython -m pip install --disable-pip-version-check -r $requirements
    if ($LASTEXITCODE -ne 0) {
        throw "Could not install the widget requirements into the private environment."
    }
    if (-not (Test-Path $VenvPythonw)) {
        Write-Warning "The private environment has no pythonw.exe; install Python with GUI support."
    }
}

function Restart-OpenCodeService {
    if ($ConfigOnly -or $SkipServiceRestart) {
        return
    }
    if (-not (Get-Command opencode -ErrorAction SilentlyContinue)) {
        Write-Warning "The opencode CLI is not on PATH; run 'opencode service restart' when available."
        return
    }
    & opencode service restart
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Automatic restart failed. Run 'opencode service restart' manually."
    }
}

if (-not $ConfigOnly) {
    Copy-Runtime
    Install-PrivateVenv
}

$configChanged = Merge-PluginConfig
Restart-OpenCodeService

Write-Host "Aurora widget installed in $InstallDir"
if ($configChanged) {
    Write-Host "Added the local Aurora plugin to OpenCode; a timestamped backup of the config was kept."
} elseif (-not $script:ManualPluginRegistrationSkipped) {
    Write-Host "The local Aurora plugin was already configured."
}
Write-Host "Existing OpenCode TUIs must be restarted once to load the TUI plugin."
