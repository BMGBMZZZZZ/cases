param(
    [string]$Model = (Join-Path $PSScriptRoot '../../public/ieee-feeders/models/13Bus/IEEE13Nodeckt.dss'),
    [string]$Output
)
$ErrorActionPreference = 'Stop'
$modelFile = (Resolve-Path -LiteralPath $Model).Path
$dss = New-Object -ComObject OpenDSSEngine.DSS
if (!$dss.Start(0)) { throw 'Unable to start OpenDSS' }
$dss.AllowForms = $false
$dss.Text.Command = 'Compile "' + $modelFile + '"'
if ($dss.Error.Number) { throw $dss.Error.Description }
$dss.Text.Command = 'Solve'
if ($dss.Error.Number) { throw $dss.Error.Description }
$circuit = $dss.ActiveCircuit
if (!$circuit.Solution.Converged) { throw 'Base-case power flow did not converge' }
$phaseLabels = @('ground','A','B','C')
$voltages = foreach ($name in $circuit.AllBusNames) {
    [void]$circuit.SetActiveBus($name)
    $bus = $circuit.ActiveBus
    $nodes = @($bus.Nodes)
    $v = $bus.VMagAngle
    $pu = $bus.puVmagAngle
    for ($n=0; $n -lt $nodes.Count; $n++) {
        $phase = [int]$nodes[$n]
        if ($phase -eq 0) { continue }
        if ($phase -lt 1 -or $phase -gt 3) { throw "Unknown phase node $name.$phase" }
        [ordered]@{
            bus = $name.ToLowerInvariant()
            node = $phase
            phase = $phaseLabels[$phase]
            v_ln_v = [double]$v[2*$n]
            v_ln_pu = [double]$pu[2*$n]
            angle_deg = [double]$v[2*$n+1]
        }
    }
}
$tapRows = @()
$rc = $circuit.RegControls
$present = $rc.First
while ($present -gt 0) {
    $transformer = $rc.Transformer
    $winding = [int]$rc.TapWinding
    $tx = $circuit.Transformers
    $tx.Name = $transformer
    $tx.Wdg = $winding
    $tapRows += [ordered]@{
        control = $rc.Name.ToLowerInvariant()
        transformer = $transformer.ToLowerInvariant()
        winding = $winding
        position = [int]$rc.TapNumber
        ratio = [double]$tx.Tap
    }
    $present = $rc.Next
}
$record = [ordered]@{
    model_id = 'ieee-13-node'
    solver = $dss.Version.Trim()
    bus_count = [int]$circuit.NumBuses
    phase_node_count = [int]$circuit.NumNodes
    voltages = @($voltages)
    regulators = @($tapRows)
}
$json = $record | ConvertTo-Json -Depth 5
if ($Output) {
    [IO.File]::WriteAllText($Output,$json+[Environment]::NewLine,[Text.UTF8Encoding]::new($false))
} else {
    Write-Output $json
}
