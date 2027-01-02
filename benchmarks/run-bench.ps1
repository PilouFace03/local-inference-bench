# Usage : benchmarks\run-bench.ps1 profiles\<famille>\<profil>.yaml [--models-dir DIR] [--attach URL]
$root = Split-Path -Parent $PSScriptRoot
$python = if ($env:PYTHON) { $env:PYTHON } else { 'python' }
$previous = $env:PYTHONPATH
$env:PYTHONPATH = if ($previous) { $root + [IO.Path]::PathSeparator + $previous } else { $root }
try {
    & $python -m bench run @args
    $code = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $previous
}
exit $code
