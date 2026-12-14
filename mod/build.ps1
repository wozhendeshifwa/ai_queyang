<#
.SYNOPSIS
Build a fresh, uninstalled KMod against a local Windows Steam installation.
.EXAMPLE
./mod/build.ps1 -GameDir $installation -Test
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$GameDir,
    [switch]$Test
)
$ErrorActionPreference = 'Stop'
$managed = Join-Path $GameDir 'OxygenNotIncluded_Data\Managed'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$refs = 'Assembly-CSharp','Assembly-CSharp-firstpass','0Harmony','Newtonsoft.Json',
    'UnityEngine','UnityEngine.CoreModule','UnityEngine.UI','UnityEngine.UIModule',
    'netstandard','mscorlib','System','System.Core' | ForEach-Object {
        '/reference:' + (Get-Item -LiteralPath (Join-Path $managed "$_.dll")).FullName
    }
$sources = foreach ($folder in 'core','game') {
    Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot $folder) -File -Filter '*.cs' |
        Sort-Object Name | ForEach-Object FullName
}
$stage = Join-Path ([IO.Path]::GetTempPath()) ('oni-bridge-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage | Out-Null
$dll = Join-Path $stage 'OniBridge.dll'
& $csc /nologo /target:library /noconfig /nostdlib+ /warnaserror+ /optimize+ /utf8output "/out:$dll" $refs $sources
if ($LASTEXITCODE -ne 0) { throw "Bridge compilation failed ($LASTEXITCODE)" }
foreach ($header in 'mod.yaml','mod_info.yaml') {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $header) -Destination $stage
}
$hooks = @()
$harness = $null
if ($Test) {
    $hooks = @(& (Join-Path $PSScriptRoot 'tests\verify-hooks.ps1') -Mod $dll -Game (Join-Path $managed 'Assembly-CSharp.dll'))
    $testStage = Join-Path ([IO.Path]::GetTempPath()) ('oni-controlled-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $testStage | Out-Null
    $harness = Join-Path $testStage 'Controlled.exe'
    $core = Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'core') -File -Filter '*.cs' | ForEach-Object FullName
    $json = Join-Path $managed 'Newtonsoft.Json.dll'
    & $csc /nologo /target:exe /warnaserror+ /utf8output "/out:$harness" "/reference:$json" $core (Join-Path $PSScriptRoot 'tests\Controlled.cs')
    if ($LASTEXITCODE -ne 0) { throw "Controlled compilation failed ($LASTEXITCODE)" }
    & python -B -X utf8 (Join-Path $PSScriptRoot 'tests\test_bridge.py') --managed $managed --harness $harness
    if ($LASTEXITCODE -ne 0) { throw "Controlled protocol checks failed ($LASTEXITCODE)" }
    & python -B -X utf8 (Join-Path $PSScriptRoot 'tests\test_embedded.py') --game-dir $GameDir --harness $harness
    if ($LASTEXITCODE -ne 0) { throw "Embedded Mono checks failed ($LASTEXITCODE)" }
}
[ordered]@{
    artifact = $stage
    bytes = (Get-Item -LiteralPath $dll).Length
    game_sha256 = (Get-FileHash -LiteralPath (Join-Path $managed 'Assembly-CSharp.dll')).Hash
    controlled_tests = [bool]$Test
    verified_hooks = $hooks
    controlled_host = $harness
    installed = $false
} | ConvertTo-Json
