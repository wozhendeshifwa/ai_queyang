#Requires -Version 7.2
# Read PE metadata only. Never load the game or run a mod initializer.
param([string]$Mod, [string]$Game, [switch]$Lab)
$ErrorActionPreference = 'Stop'
$bridge = [Reflection.PortableExecutable.PEReader]::new([IO.File]::OpenRead($Mod))
$native = [Reflection.PortableExecutable.PEReader]::new([IO.File]::OpenRead($Game))
try {
    $a = [Reflection.Metadata.PEReaderExtensions]::GetMetadataReader($bridge)
    $b = [Reflection.Metadata.PEReaderExtensions]::GetMetadataReader($native)
    $targets = @()
    foreach ($handle in $a.CustomAttributes) {
        $attribute = $a.GetCustomAttribute($handle)
        if ($attribute.Constructor.Kind -ne 'MemberReference') { continue }
        $ctor = $a.GetMemberReference([Reflection.Metadata.MemberReferenceHandle]$attribute.Constructor)
        if ($ctor.Parent.Kind -ne 'TypeReference') { continue }
        $type = $a.GetTypeReference([Reflection.Metadata.TypeReferenceHandle]$ctor.Parent)
        if ($a.GetString($type.Namespace) -cne 'HarmonyLib' -or
            $a.GetString($type.Name) -cne 'HarmonyPatch') { continue }
        $blob = $a.GetBlobReader($attribute.Value)
        if ($blob.ReadUInt16() -ne 1) { throw 'Malformed patch attribute' }
        $target = $blob.ReadSerializedString().Split(',')[0]
        $targets += $target + '.' + $blob.ReadSerializedString()
    }
    $expected = 'Game.Update','Game.SetIsLoading','Game.OnCleanUp',
        'SpeedControlScreen.Pause','SpeedControlScreen.Unpause'
    if ($Lab) { $expected += 'MainMenu.Update','MainMenu.ResumeGame' }
    if (Compare-Object -CaseSensitive $targets $expected) { throw 'Unexpected Harmony patch set' }
    $found = @()
    foreach ($handle in $b.TypeDefinitions) {
        $type = $b.GetTypeDefinition($handle)
        $name = $b.GetString($type.Name)
        if ($name -cnotin 'Game','SpeedControlScreen','MainMenu' -or
            !$type.Namespace.IsNil -or !$type.GetDeclaringType().IsNil) { continue }
        foreach ($methodHandle in $type.GetMethods()) {
            $method = $b.GetMethodDefinition($methodHandle)
            $key = $name + '.' + $b.GetString($method.Name)
            if ($key -cin $targets -and $method.RelativeVirtualAddress -gt 0) { $found += $key }
        }
    }
    if (Compare-Object -CaseSensitive $targets $found) { throw 'Missing or ambiguous game method' }
    $found
}
finally {
    $native.Dispose()
    $bridge.Dispose()
}
