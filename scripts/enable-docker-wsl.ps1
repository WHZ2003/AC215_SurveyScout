# Run elevated once. Never reboot automatically or unregister any WSL distribution.
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path $PSScriptRoot -Parent
$resultFile = Join-Path $repoRoot '.local/installers/wsl-feature-result.json'
$results = @()
try {
    foreach ($feature in @('VirtualMachinePlatform', 'Microsoft-Windows-Subsystem-Linux')) {
        $current = Get-WindowsOptionalFeature -Online -FeatureName $feature
        if ($current.State -eq 'Enabled') {
            $results += @{ feature=$feature; state='Enabled'; restartNeeded=$false }
            continue
        }
        $result = Enable-WindowsOptionalFeature -Online -FeatureName $feature -All -NoRestart
        $state = (Get-WindowsOptionalFeature -Online -FeatureName $feature).State.ToString()
        $results += @{ feature=$feature; state=$state; restartNeeded=$result.RestartNeeded }
    }
    @{ status='completed'; features=$results } | ConvertTo-Json -Depth 4 |
        Set-Content -LiteralPath $resultFile -Encoding utf8
} catch {
    @{ status='failed'; features=$results; error=$_.Exception.Message } | ConvertTo-Json -Depth 4 |
        Set-Content -LiteralPath $resultFile -Encoding utf8
    exit 1
}
