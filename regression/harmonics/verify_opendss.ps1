# Requires PowerShell and the registered EPRI OpenDSS COM engine (same bitness).
$ErrorActionPreference = 'Stop'
$reference = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'reference.json') | ConvertFrom-Json
$model = Join-Path $PSScriptRoot 'case.dss'
$dss = New-Object -ComObject OpenDSSEngine.DSS
if (!$dss.Start(0)) { throw 'Unable to start EPRI OpenDSS' }
$dss.AllowForms = $false
$text = $dss.Text

function Send-DssCommand([string]$command) {
    $text.Command = $command
    $number = $dss.Error.Number
    if ($number) { throw "OpenDSS error $number ($command) $($dss.Error.Description)" }
}
function Check-Phasor($actual, $expected, [string]$label) {
    $r = $actual[0] - $expected[0]
    $i = $actual[1] - $expected[1]
    $delta = [Math]::Sqrt($r * $r + $i * $i)
    if ($delta -gt $reference.absolute_phasor_tolerance) { throw "$label deviation $delta" }
}
$scratch = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ('harmonic-case-' + [Guid]::NewGuid().ToString('N')))
$originalDirectory = [Environment]::CurrentDirectory
$localModel = Join-Path $scratch.FullName 'case.dss'
Copy-Item -LiteralPath $model -Destination $localModel
try {

    Send-DssCommand ('Compile "' + $localModel + '"')
$c = $dss.ActiveCircuit
foreach ($point in $reference.phasors) {
    $h = $point.order
    Send-DssCommand 'Solve Mode=Snapshot'
    if ($h -ne 1) {
        Send-DssCommand 'Set Mode=Harmonics'
        Send-DssCommand ('Set Harmonics=[' + $h + ']')
        Send-DssCommand 'Solve'
    }
    if (!$c.Solution.Converged -or [Math]::Abs($c.Solution.Frequency - $point.frequency_hz) -gt 1e-8) {
        throw "Missing solution at order $h"
    }
    [void]$c.SetActiveBus('site')
    Check-Phasor $c.ActiveBus.Voltages $point.site_v "site voltage, h=$h"
    [void]$c.SetActiveElement('Reactor.feeder')
    Check-Phasor $c.ActiveCktElement.Currents $point.feeder_a "feeder current, h=$h"
    [void]$c.SetActiveElement('Isource.inject')
    $i = $c.ActiveCktElement.Currents
    $injected = @(-$i[0], -$i[1])
    Check-Phasor $injected $point.injection_a "site injection, h=$h"
    Write-Output "PASS h=$h frequency=$($c.Solution.Frequency) Hz"
}
Write-Output $dss.Version
} finally {
    [Environment]::CurrentDirectory = $originalDirectory
    Remove-Item -LiteralPath $localModel -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath (Join-Path $scratch.FullName 'hbench_SavedVoltages.dbl') -ErrorAction SilentlyContinue
    [IO.Directory]::Delete($scratch.FullName)
}
