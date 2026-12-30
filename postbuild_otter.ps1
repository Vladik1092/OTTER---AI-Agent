# postbuild_otter.ps1 - copies runtime files next to OTTER.exe and creates desktop shortcut.
# Run AFTER PyInstaller: powershell -ExecutionPolicy Bypass -File postbuild_otter.ps1
#
# Why files go NEXT TO exe (not into _internal):
#   .env             - config.py looks it up in sys.executable.parent
#   ARCHITECTURE.md  - chat.py reads BASE_DIR/ARCHITECTURE.md
#   .otter_state.md  - session memory, written to BASE_DIR
#   xray\            - vpn_on.ps1 runs $PSScriptRoot\xray\xray.exe
#   vpn_on.ps1 / vpn_off.ps1 - VPN control scripts
#   VPN_README.md    - instructions
# history.json is NOT copied: OTTER starts with fresh history.
#
# NOTE: ASCII only. PowerShell 5.1 without BOM mangles UTF-8 Cyrillic.

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$dist = Join-Path $root 'dist\OTTER'
$exe  = Join-Path $dist 'OTTER.exe'

if (-not (Test-Path $exe)) {
    Write-Host "[!] Not found: $exe - build first: python -m PyInstaller otter.spec" -ForegroundColor Red
    exit 1
}

Write-Host "[*] dist: $dist"

# --- 1. files that must sit next to exe ---
$files = @('.env', 'ARCHITECTURE.md', '.otter_state.md', 'VPN_README.md', 'vpn_on.ps1', 'vpn_off.ps1')
foreach ($f in $files) {
    $src = Join-Path $root $f
    if (Test-Path $src) {
        Copy-Item $src (Join-Path $dist $f) -Force
        Write-Host "  [+] $f"
    } else {
        Write-Host "  [ ] $f - not in project, skip" -ForegroundColor DarkYellow
    }
}

# --- 2. xray folder ---
$xraySrc = Join-Path $root 'xray'
$xrayDst = Join-Path $dist 'xray'
if (Test-Path $xraySrc) {
    if (Test-Path $xrayDst) { Remove-Item $xrayDst -Recurse -Force }
    Copy-Item $xraySrc $xrayDst -Recurse -Force
    $zip = Join-Path $xrayDst 'xray.zip'
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Write-Host "  [+] xray\"
} else {
    Write-Host "  [ ] xray\ - missing, skip" -ForegroundColor DarkYellow
}

# --- 2b. .otter_backups must exist before first start ---
# selftest checks BACKUP_DIR.exists(); the folder is only created on first write,
# so a fresh install would fail that check. Create it empty up front.
$bk = Join-Path $dist '.otter_backups'
if (-not (Test-Path $bk)) {
    New-Item -ItemType Directory -Path $bk -Force | Out-Null
    Write-Host "  [+] .otter_backups\ (created)"
} else {
    Write-Host "  [+] .otter_backups\ (exists)"
}

# --- 3. desktop shortcut ---
$desktop = [Environment]::GetFolderPath('Desktop')
$lnk = Join-Path $desktop 'OTTER.lnk'
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($lnk)
$sc.TargetPath = $exe
$sc.WorkingDirectory = $dist
$sc.IconLocation = $exe
$sc.Description = 'OTTER - otter engineer'
$sc.Save()
Write-Host "  [+] shortcut: $lnk"

Write-Host ""
Write-Host "[OK] Done. Run: $exe" -ForegroundColor Green
