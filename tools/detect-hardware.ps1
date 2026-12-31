# CPU / RAM / GPU / pilote -> recommande un profil. -Json : sortie machine pour le runner.
# Ce qui n'est pas détecté reste null, jamais deviné.
param([switch]$Json)
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$inv = [Globalization.CultureInfo]::InvariantCulture
$root = Split-Path -Parent $PSScriptRoot

$osInfo = Get-CimInstance Win32_OperatingSystem
$os = if ($osInfo) { "$($osInfo.Caption) $($osInfo.Version)" } else { $null }
$cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name
if ($cpu) { $cpu = $cpu.Trim() }
$bytes = (Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory
$ram = if ($bytes) { [math]::Round($bytes / 1GB, 1) } else { $null }

# Win32_VideoController.AdapterRAM plafonne à 4 Go : la vraie taille est dans le registre
$gpus = @()
$class = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
foreach ($key in Get-ChildItem $class | Where-Object { $_.PSChildName -match '^\d{4}$' }) {
    $p = Get-ItemProperty $key.PSPath
    if ($p.DriverDesc -notmatch 'AMD|Radeon|NVIDIA|GeForce') { continue }
    $size = $p.'HardwareInformation.qwMemorySize'
    $gpus += [pscustomobject]@{
        name    = $p.DriverDesc
        vram_gb = if ($size) { [math]::Round($size / 1GB, 1) } else { $null }
        driver  = $p.DriverVersion
    }
}

if ($Json) {
    # @() : une seule carte doit rester un tableau
    [ordered]@{ os = $os; cpu = $cpu; ram_gb = $ram; gpus = @($gpus) } | ConvertTo-Json -Depth 4 -Compress
    exit 0
}

"OS   : $os"
"CPU  : $cpu"
"RAM  : $ram Gio"
$best = 0
$dirs = @('cpu-only-edge')
foreach ($g in $gpus) {
    "GPU  : $($g.name), $($g.vram_gb) Gio, pilote $($g.driver)"
    # le GPU le plus doté décide : un iGPU ne doit pas masquer la carte dédiée
    if ($g.vram_gb -ge 4 -and $g.vram_gb -gt $best) {
        $best = $g.vram_gb
        $dirs = if ($g.name -match 'NVIDIA|GeForce') { @('nvidia-cuda') } else { @('hybrid-amd-vulkan', 'hybrid-amd-rocm') }
    }
}
if (-not $gpus) { 'GPU  : aucun GPU AMD ou NVIDIA détecté' }

''
"Famille recommandée : $(($dirs | ForEach-Object { "profiles/$_" }) -join ' ')"
$found = $false
foreach ($f in $dirs | ForEach-Object { Get-ChildItem (Join-Path $root "profiles/$_") -Filter *.yaml }) {
    $dir = $f.Directory.Name
    $text = Get-Content $f.FullName -Raw -Encoding UTF8
    $vram = if ($text -match '(?m)^  vram_gb:\s*([\d.]+)') { [double]::Parse($Matches[1], $inv) } else { 0 }
    $need = if ($text -match '(?m)^  ram_gb:\s*([\d.]+)') { [double]::Parse($Matches[1], $inv) } else { 0 }
    # 10 % de tolérance : la mémoire visible est toujours inférieure à la mémoire vendue
    if ($best -ge $vram * 0.9 -and $ram -ge $need * 0.9) {
        "  -> profiles/$dir/$($f.Name)"
        $found = $true
    } else {
        "     profiles/$dir/$($f.Name) (demande $vram Go de VRAM et $need Go de RAM)"
    }
}
if (-not $found) { "  Aucun profil adapté pour l'instant : voir « Ajouter un profil » dans le README." }
