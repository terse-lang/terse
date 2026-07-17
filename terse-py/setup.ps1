# setup.ps1 — one-shot dev setup for terse-py on Windows.
# Creates .venv, installs the package in editable mode, runs a smoke test.
# Usage: .\setup.ps1            (uses the python on PATH)
#        .\setup.ps1 -Python py (uses the py launcher; pass any python you want)

[CmdletBinding()]
param(
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# 1. Verify Python.
try {
    $version = & $Python --version 2>&1
    Write-Host "Found: $version"
} catch {
    Write-Error "Could not run '$Python'. Install Python 3.12+ from https://www.python.org/downloads/ and re-run."
    exit 1
}

# 2. Create venv if missing.
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating .venv ..."
    & $Python -m venv .venv
} else {
    Write-Host ".venv already exists, reusing."
}

$venvPython = ".\.venv\Scripts\python.exe"

# 3. Install in editable mode with dev extras.
Write-Host "Installing terse-py[dev] in editable mode ..."
& $venvPython -m pip install --upgrade pip --quiet
& $venvPython -m pip install -e ".[dev]" --quiet

# 4. Smoke test: write a state file, query it.
Write-Host ""
Write-Host "Running smoke test ..."
$smokeFile = ".\.smoke.terse"
"# World`nHello(nice to meet you)" | Set-Content $smokeFile -NoNewline
$expected = "# World`nHello(nice to meet you)"
$actual = & ".\.venv\Scripts\terse-py.exe" query $smokeFile "?World" 2>$null
Remove-Item $smokeFile -Force

if ($actual.Trim() -eq $expected.Trim()) {
    Write-Host ""
    Write-Host "Setup complete."
    Write-Host "Activate the venv with:  .\.venv\Scripts\Activate.ps1"
    Write-Host "Run tests with:          pytest"
} else {
    Write-Error "Smoke test failed."
    Write-Host "Expected: $expected"
    Write-Host "Got:      $actual"
    exit 1
}
