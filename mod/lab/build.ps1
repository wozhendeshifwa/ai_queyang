#Requires -Version 7.2
[CmdletBinding()]
param([Parameter(Mandatory)][string]$GameDir, [switch]$Test)
$ErrorActionPreference = 'Stop'
$managed = Join-Path $GameDir 'OxygenNotIncluded_Data\Managed'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$stage = Join-Path ([IO.Path]::GetTempPath()) ('oni-lab-build-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage | Out-Null
$trial = Join-Path $PSScriptRoot 'Trial.cs'
$refs = 'Assembly-CSharp','Assembly-CSharp-firstpass','0Harmony','Newtonsoft.Json',
    'UnityEngine','UnityEngine.CoreModule','UnityEngine.UI','UnityEngine.UIModule',
    'netstandard','mscorlib','System','System.Core' | ForEach-Object {
        '/reference:' + (Get-Item -LiteralPath (Join-Path $managed "$_.dll")).FullName
    }
$src = 'Trial.cs','Native.cs','../core/BridgeArguments.cs','../game/NativeWorld.cs','../game/Worksites.cs',
       '../core/Orders.cs','../core/BedClearance.cs','../core/Session.cs','../core/Request.cs','../core/GasWindow.cs' |
    ForEach-Object { (Get-Item -LiteralPath (Join-Path $PSScriptRoot $_)).FullName }
$artifact = Join-Path $stage 'OniAiLab'
New-Item -ItemType Directory -Path $artifact | Out-Null
$dll = Join-Path $artifact 'OniAiLab.dll'
& $csc /nologo /target:library /noconfig /nostdlib+ /warnaserror+ /optimize+ /utf8output "/out:$dll" $refs $src
if ($LASTEXITCODE) {throw 'Lab compilation failed'}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'mod.yaml'),(Join-Path $PSScriptRoot '../mod_info.yaml') -Destination $artifact
$game = Join-Path $managed 'Assembly-CSharp.dll'
$hooks = @(& (Join-Path $PSScriptRoot '../tests/verify-hooks.ps1') -Mod $dll -Game $game -Lab)
if ($Test) {
    $hostPath = Join-Path $stage 'Controlled.exe'
    $json = Join-Path $managed 'Newtonsoft.Json.dll'
    $argsSource = Join-Path $PSScriptRoot '../core/BridgeArguments.cs'
    & $csc /nologo /target:exe /warnaserror+ /utf8output "/out:$hostPath" "/reference:$json" $trial $argsSource (Join-Path $PSScriptRoot 'Fixture.cs')
    if ($LASTEXITCODE) {throw 'Controlled build failed'}
    & python -B -X utf8 (Join-Path $PSScriptRoot 'test_process.py') $hostPath $managed $GameDir $artifact
    if ($LASTEXITCODE) {throw 'Controlled test failed'}
}
[ordered]@{
    artifact = $artifact
    dll_sha256 = (Get-FileHash -LiteralPath $dll).Hash
    game_sha256 = (Get-FileHash -LiteralPath $game).Hash
    verified_hooks = $hooks
    controlled_tests = [bool]$Test
    installed = $false
} | ConvertTo-Json
