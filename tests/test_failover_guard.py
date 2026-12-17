"""Exercise the Windows fallback's read-only decision, with no LM Studio calls."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

GUARD = (
    Path(__file__).resolve().parents[1]
    / "scripts/windows/scawfulbot_failover_guard.ps1"
)
SHELL = shutil.which("pwsh") or shutil.which("powershell.exe")

CASES = r"""
$ErrorActionPreference = 'Stop'
$env:USERPROFILE = 'C:\Users\fixture'
function Get-Process {
    [pscustomobject]@{ Path = $null }
    [pscustomobject]@{ Path = $global:ExamplePath }
}
function Test-Path { throw 'Check must not poll drives' }
function Start-Process { throw 'Check must not start services' }
function New-Item { throw 'Check must not modify storage' }
function Add-Content { throw 'Check must not write logs' }
$tests = @(
    @{ path='d:\FORTNITE\FortniteGame\Binaries\Win64\FortniteClient.exe'; gaming=$true },
    @{ path='D:\FortniteBackup\browser.exe'; gaming=$false },
    @{ path='D:\SteamLibrary\steamapps\common\game\main.exe'; gaming=$true },
    @{ path='C:\Program Files\Epic Games\game\main.exe'; gaming=$true },
    @{ path='C:\Program Files\Epic Games Extra\other.exe'; gaming=$false },
    @{ path='C:\Games\play.exe'; gaming=$true },
    @{ path='C:\Windows\System32\explorer.exe'; gaming=$false },
    @{ path=$null; gaming=$false }
)
foreach ($case in $tests) {
    $global:ExamplePath = $case.path
    $response = (& $guard -CheckOnly | ConvertFrom-Json)
    if ($null -eq $response -or $response.gaming -ne $case.gaming) {
        throw "Unexpected result for $($case.path)"
    }
}
$global:ExamplePath = 'D:\Fortnite\game.exe'
if ((& $guard -CheckOnly -GameRoots @('','D:\','rel') | ConvertFrom-Json).gaming) {
    throw 'An empty, volume-wide or relative root must not match'
}
$global:ExamplePath = 'E:\Play\game.exe'
if (-not (& $guard -CheckOnly -GameRoots @('E:/Play/') | ConvertFrom-Json).gaming) {
    throw 'Custom install location did not match'
}
'10 game detection checks passed'
"""


def test_guard_has_read_only_check_before_service_side_effects():
    source = GUARD.read_text()
    assert "'D:\\Fortnite'" in source
    assert source.index("if ($CheckOnly)") < source.index("New-Item")
    assert "Test-Path" not in source
    assert "return $process" in source


@pytest.mark.skipif(not SHELL, reason="Windows PowerShell or PowerShell 7 required")
def test_live_powershell_decisions():
    # Compose an in-memory fixture so the checks also run under pwsh on Unix.
    script = "$guard = {\n" + GUARD.read_text() + "\n}\n" + CASES
    checked = subprocess.run(
        [SHELL, "-NoLogo", "-NonInteractive", "-NoProfile", "-Command", script],
        check=True,
        text=True,
        capture_output=True,
        timeout=40,
    )
    assert checked.stdout.strip() == "10 game detection checks passed"
