[CmdletBinding()]
param(
    [ValidateRange(1, 2147483647)][int]$Rounds = 4,
    [ValidateRange(0, 2147483647)][int]$Warmup = 2,
    [ValidateRange(1, 2147483647)][int]$Repeats = 5,
    [string]$Acceptance = 'benchmark/results/setup/acceptance.json',
    [string]$Budgets,
    [switch]$PlanOnly,
    [switch]$NoLiveProgress
)

$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Run setup.ps1 first.' }
    . (Join-Path $PSScriptRoot 'benchmark/workflow.ps1')
    if (-not (Test-Path -LiteralPath $Acceptance -PathType Leaf)) {
        throw 'Missing SF1 acceptance report. Run setup.ps1 or pass -Acceptance.'
    }
    if ($Budgets -and -not (Test-Path -LiteralPath $Budgets -PathType Leaf)) {
        throw 'Budget report not found. Check -Budgets or omit it to generate a new one.'
    }
    $checkArgs = @('-m', 'dataset.setup_environment', '--check', '--acceptance', $Acceptance)
    if ($Budgets) { $checkArgs += @('--budgets', $Budgets) }
    Invoke-ProjectPython @checkArgs

    $stamp = Get-Date -Format 'yyyy-MM-dd_HHmmss'
    $suffix = [guid]::NewGuid().ToString('N').Substring(0, 8)
    $batch = Join-Path 'benchmark/results' ('experiment_{0}_r{1}_w{2}_m{3}_{4}' -f $stamp, $Rounds, $Warmup, $Repeats, $suffix)
    New-Item -ItemType Directory -Path $batch | Out-Null
    Write-Host "Results: $batch"

    if (-not $Budgets) {
        $Budgets = Join-Path $batch 'index-budgets.json'
        Invoke-ProjectPython -m analysis.sf1_budget --acceptance $Acceptance --output $Budgets
    }
    $review = Join-Path $batch 'review'
    $plan = Join-Path $review 'plan.json'
    $run = Join-Path $batch 'run'
    Invoke-ProjectPython -m strategy_benchmark plan --source-3b $Budgets --acceptance $Acceptance --output-dir $review --rounds $Rounds --warmup $Warmup --repeats $Repeats --descriptive-filenames
    Invoke-ProjectPython -m strategy_benchmark dry-run --plan $plan --output (Join-Path $batch 'dry-run.json')

    $sha = (Get-Content -LiteralPath $plan -Encoding UTF8 -Raw | ConvertFrom-Json).plan_sha256
    Write-Host "Plan: $plan"
    Write-Host "Index preview: $(Join-Path $review 'planned-ddl.sql')"
    Write-Host "Target: advisor_benchmark. Groups: $([long]$Rounds * 12). Plan SHA-256: $sha"
    if ($PlanOnly) { return }
    $approval = Read-Host 'Review the plan. Type RUN to create, measure and clean up the experiment indexes'
    if ($approval -cne 'RUN') {
        Write-Host 'Plan and dry-run saved. Measurements were skipped.'
        return
    }

    $runArgs = @('-u', '-m', 'strategy_benchmark', 'run', '--plan', $plan, '--run-dir', $run, '--approve-plan-sha256', $sha)
    if (-not $NoLiveProgress) { $runArgs += '--live-progress' }
    Invoke-ProjectPython @runArgs
    Invoke-ProjectPython -m analysis.strategy_results --run-dir $run --output-dir (Join-Path $batch 'analysis')
    Write-Host "Analysis: $(Join-Path $batch 'analysis')"
}
finally {
    Pop-Location
}
