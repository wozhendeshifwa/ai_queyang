#Requires -Version 7.2
# Read process identity and PE metadata without executing a bridge or loading Unity.
param([string]$Game, [string]$Mod, [ValidateSet("ordinary", "lab")][string]$Mode)
$ErrorActionPreference = "Stop"
$evidence = [ordered]@{pid=0}
if ($Game) {
    $exe = Join-Path $Game 'OxygenNotIncluded.exe'
    $managed = Join-Path $Game 'OxygenNotIncluded_Data/Managed/Assembly-CSharp.dll'
    $evidence.exe_sha256 = (Get-FileHash -LiteralPath $exe).Hash
    $evidence.assembly_sha256 = (Get-FileHash -LiteralPath $managed).Hash
    if ($evidence.exe_sha256 -ne 'E5074437153A81E93C4588DA4E90F6F34856B65C83A65BE899DD458CD3189489' -or
        $evidence.assembly_sha256 -ne 'CBA727D58FBF6DEB267BAE45FA79F00F1138C24B594902308DA1EE90794EF9E5') {
        throw 'unsupported game build'
    }
    $evidence.build = 766861
    $pe = [Reflection.PortableExecutable.PEReader]::new([IO.File]::OpenRead($Mod))
    try {
        $metadata = [Reflection.Metadata.PEReaderExtensions]::GetMetadataReader($pe)
        $assembly = $metadata.GetString($metadata.GetAssemblyDefinition().Name)
        $entry = if ($Mode -eq 'lab') {'LabMod'} else {'LocalMod'}
        $found = foreach ($h in $metadata.TypeDefinitions) {
            $type = $metadata.GetTypeDefinition($h)
            if ($type.BaseType.Kind -ne 'TypeReference') {continue}
            $base = $metadata.GetTypeReference([Reflection.Metadata.TypeReferenceHandle]$type.BaseType)
            if ($metadata.GetString($base.Name) -ceq 'UserMod2' -and
                $metadata.GetString($base.Namespace) -ceq 'KMod') {
                $metadata.GetString($type.Namespace) + '.' + $metadata.GetString($type.Name)
            }
        }
        if ($assembly -cne [IO.Path]::GetFileNameWithoutExtension($Mod) -or
            @($found).Count -ne 1 -or $found -cne "OniBridge.$entry") {throw 'wrong bridge'}
    }
    finally { $pe.Dispose() }
}
$processes = @(Get-Process | Where-Object ProcessName -In 'OxygenNotIncluded', 'Restarter')
if ($processes.Count -gt 1) {throw 'ambiguous processes'}
if ($processes.Count) {
    $running = $processes[0]
    if (!$Game -or $running.Path -ne $exe) {throw 'unknown process'}
    $evidence.pid = $running.Id
    $evidence.started_ns = ($running.StartTime.ToUniversalTime().Ticks - [DateTime]::UnixEpoch.Ticks) * 100L
}
$evidence | ConvertTo-Json -Compress
