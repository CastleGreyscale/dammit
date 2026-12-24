# DAMMIT installer for Windows (no admin, no WSL).
#
#   irm https://github.com/CastleGreyscale/dammit/releases/latest/download/install.ps1 | iex
#
# Deliberately thin: it gets uv, the release and the Python environment in
# place, adds a `dammit` command and a Start Menu entry, then hands over to
# `dammit setup`, where all the real install logic lives (in Python, shared with
# Linux and the future desktop app). Re-running it updates DAMMIT.
#
# Everything goes under your user profile:
#   %LOCALAPPDATA%\cuss\apps\dammit\versions\<version>\   the app + its .venv
#   %LOCALAPPDATA%\cuss\bin\dammit.cmd                     launcher (added to your user PATH)
#   %APPDATA%\cuss\, %LOCALAPPDATA%\cuss\dammit\     settings, index, generations (kept on update)
#
# Environment overrides: DAMMIT_VERSION, DAMMIT_CUDA (cu132|cu126), CUSS_INSTALL_ROOT,
# DAMMIT_NO_SETUP=1.

$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is 10x slower with the bar on

$Repo = 'CastleGreyscale/dammit'
$InstallerUrl = "https://github.com/$Repo/releases/latest/download/install.ps1"
$Root = if ($env:CUSS_INSTALL_ROOT) { $env:CUSS_INSTALL_ROOT } else { Join-Path $env:LOCALAPPDATA 'cuss\apps\dammit' }
$BinDir = Join-Path $env:LOCALAPPDATA 'cuss\bin'
$Log = Join-Path ([IO.Path]::GetTempPath()) 'dammit-install.log'

function Step($m) { Write-Host "-> $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "OK $m" -ForegroundColor Green }
# Die throws rather than exits: under `irm | iex` this script runs inside your
# PowerShell session, and `exit` would close that window before you could read
# the error. The handler at the bottom prints it and keeps the window open.
function Die($m)  { throw $m }

function Install-Dammit {
$ErrorActionPreference = 'Stop'   # inside the function, so it doesn't leak into your session

if (-not [Environment]::Is64BitOperatingSystem) { Die 'DAMMIT needs 64-bit Windows.' }

# -- torch build --------------------------------------------------------------
$Cuda = $env:DAMMIT_CUDA
if (-not $Cuda) {
    $Cuda = 'cu132'
    $smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if ($smi) {
        # Guarded: in Windows PowerShell 5.1 any stderr from a native command
        # becomes a terminating error under ErrorActionPreference Stop.
        $driver = $null
        try { $driver = (& nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>$null | Select-Object -First 1) } catch { }
        if ($driver -and ($driver -match '^\s*(\d+)') -and [int]$Matches[1] -lt 580) {
            $Cuda = 'cu126'
            Write-Host "NVIDIA driver $driver is older than 580: using the CUDA 12.6 build."
        }
    } else {
        Write-Host 'nvidia-smi not found. Installing anyway; install the NVIDIA driver before embedding or generating.'
    }
}
if ($Cuda -notin @('cu132', 'cu126')) { Die 'DAMMIT_CUDA must be cu132 or cu126' }

# -- uv -----------------------------------------------------------------------
$uv = Get-Command uv -ErrorAction SilentlyContinue
if ($uv) { $Uv = $uv.Source } else {
    $Uv = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
    if (-not (Test-Path $Uv)) {
        Step 'Installing uv (Python and package manager, astral.sh)'
        # In its own PowerShell process: uv's installer calls `exit` when it
        # fails, which would otherwise close this window too.
        $ps = (Get-Process -Id $PID).Path
        & $ps -NoProfile -ExecutionPolicy Bypass -Command 'irm https://astral.sh/uv/install.ps1 | iex'
        if (-not (Test-Path $Uv)) {
            Die "uv didn't install (see its messages above). Install it from https://docs.astral.sh/uv/ and run this again."
        }
    }
}
Ok "uv: $(& $Uv --version)"

# -- Release ------------------------------------------------------------------
$Url = if ($env:DAMMIT_ARCHIVE_URL) { $env:DAMMIT_ARCHIVE_URL }   # testing: a local build
elseif ($env:DAMMIT_VERSION) {
    "https://github.com/$Repo/releases/download/v$($env:DAMMIT_VERSION.TrimStart('v'))/dammit.zip"
} else { "https://github.com/$Repo/releases/latest/download/dammit.zip" }
$Tmp = Join-Path ([IO.Path]::GetTempPath()) ("dammit-install-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $Tmp | Out-Null
try {
    Step 'Downloading DAMMIT'
    if (Test-Path $Url) { Copy-Item $Url (Join-Path $Tmp 'dammit.zip') }
    else { Invoke-WebRequest -Uri $Url -OutFile (Join-Path $Tmp 'dammit.zip') -UseBasicParsing }
    Expand-Archive -Path (Join-Path $Tmp 'dammit.zip') -DestinationPath (Join-Path $Tmp 'x')
    $Src = Join-Path $Tmp 'x\dammit'
    if (-not (Test-Path (Join-Path $Src 'pyproject.toml'))) { Die 'Unexpected archive layout.' }
    $Version = (Select-String -Path (Join-Path $Src 'dammit\__init__.py') -Pattern '^__version__ = "(.*)"').Matches[0].Groups[1].Value
    if (-not $Version) { Die "Couldn't read the version from the archive." }

    $Dest = Join-Path $Root "versions\$Version"
    New-Item -ItemType Directory -Path (Join-Path $Root 'versions') -Force | Out-Null
    if (Test-Path $Dest) {
        # Same version again (a repair, or a re-test of a local build): take the
        # new files, but keep the built environment.
        Ok "DAMMIT $Version is already installed; replacing its files, keeping its environment"
        if (Test-Path (Join-Path $Dest '.venv')) { Move-Item (Join-Path $Dest '.venv') (Join-Path $Src '.venv') }
        Remove-Item -Recurse -Force $Dest
    }
    Move-Item $Src $Dest
} finally {
    Remove-Item -Recurse -Force $Tmp -ErrorAction SilentlyContinue
}

# -- Environment --------------------------------------------------------------
# uv hardlinks wheels from its cache, so with FUK installed torch isn't
# downloaded again.
Step 'Building the Python environment (first install downloads ~6 GB of PyTorch/CUDA)'
Push-Location $Dest
try {
    & $Uv sync --frozen --extra $Cuda --no-progress
    if ($LASTEXITCODE -ne 0) { Die 'Environment build failed. Re-run the installer; completed downloads are cached.' }
} finally { Pop-Location }
Ok 'Environment ready'

@{ app = 'dammit'; version = $Version; install_root = $Root; cuda_extra = $Cuda; installer_url = $InstallerUrl } |
    ConvertTo-Json -Compress | ForEach-Object {
        # No BOM (Set-Content -Encoding UTF8 adds one in Windows PowerShell 5.1,
        # and older `update` commands can't read it). WriteAllText's default is BOM-less.
        [IO.File]::WriteAllText((Join-Path $Dest '.cuss-install.json'), $_)
    }

# -- Launcher, PATH, Start Menu -----------------------------------------------
New-Item -ItemType Directory -Path $BinDir -Force | Out-Null
$Launcher = Join-Path $BinDir 'dammit.cmd'
# The launcher comes from the release (install\launcher.cmd: it checks Python
# starts, and repairs a Smart App Control block with install\check_python.ps1).
# Releases before 0.1.4 don't have it; they get the plain launcher.
$Template = Join-Path $Dest 'install\launcher.cmd'
if (Test-Path $Template) { $cmd = Get-Content -Raw $Template } else {
    $cmd = "@echo off`r`nset PYTHONUTF8=1`r`n`"@DEST@\.venv\Scripts\python.exe`" -m @MODULE@.cli %*`r`n"
}
$cmd = $cmd.Replace('@DEST@', $Dest).Replace('@APP@', 'DAMMIT').Replace('@MODULE@', 'dammit')
# cmd.exe wants CRLF; the template is stored with LF.
Set-Content -Encoding ASCII -NoNewline -Path $Launcher -Value ($cmd -replace "`r?`n", "`r`n")
Set-Content -Path (Join-Path $Root 'current') -Value $Version

$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if (-not ($userPath -split ';' | Where-Object { $_ -eq $BinDir })) {
    [Environment]::SetEnvironmentVariable('Path', ($userPath.TrimEnd(';') + ";$BinDir"), 'User')
    Write-Host "Added $BinDir to your PATH (new terminals will see it)."
}
$env:Path = "$env:Path;$BinDir"

$Shell = New-Object -ComObject WScript.Shell
$Lnk = $Shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Programs')) 'DAMMIT.lnk'))
$Lnk.TargetPath = $Launcher
$Lnk.Arguments = 'run'
$Lnk.WorkingDirectory = $env:USERPROFILE
$Lnk.Description = 'DAMMIT: sound library search, matching and generation (CUSS)'
# Icon copied out of the version folder so the shortcut survives updates.
$Icon = Join-Path $Root 'dammit.ico'
Copy-Item (Join-Path $Dest 'dammit\assets\icon.ico') $Icon -Force -ErrorAction SilentlyContinue
if (Test-Path $Icon) { $Lnk.IconLocation = "$Icon,0" }
$Lnk.Save()
Ok "Installed DAMMIT $Version - command: dammit (Start Menu: DAMMIT)"

# Keep the previous version as a fallback; remove anything older.
Get-ChildItem (Join-Path $Root 'versions') -Directory | Sort-Object LastWriteTime -Descending |
    Select-Object -Skip 2 | Where-Object { $_.Name -ne $Version } |
    ForEach-Object { Remove-Item -Recurse -Force $_.FullName -ErrorAction SilentlyContinue }

# -- Setup --------------------------------------------------------------------
if ($env:DAMMIT_NO_SETUP -ne '1') {
    & $Launcher setup
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Setup reported a problem (above). Fix it, then run: dammit setup" -ForegroundColor Yellow
    }
}
}  # end Install-Dammit

# -- Run ----------------------------------------------------------------------
try { Start-Transcript -Path $Log -Force | Out-Null } catch { }
$failed = $null
try { Install-Dammit } catch { $failed = $_ }
try { Stop-Transcript | Out-Null } catch { }
if ($failed) {
    Write-Host ''
    Write-Host "XX DAMMIT install failed: $($failed.Exception.Message)" -ForegroundColor Red
    $where = $failed.InvocationInfo
    # Where it broke, for unexpected errors (Die's messages already say).
    if ($where -and $where.ScriptLineNumber -and $where.Line -notmatch 'throw \$m') {
        Write-Host ("   at line {0}: {1}" -f $where.ScriptLineNumber, $where.Line.Trim()) -ForegroundColor DarkGray
    }
    Write-Host "   Log: $Log"
    Write-Host '   Run the same command again to retry; finished downloads are kept.'
    # Run as a file (CI, `powershell -File`): give the caller a real exit code.
    if ($PSCommandPath) { exit 1 }
    # Run through `irm | iex`: never exit (it would close the window). Pause in
    # case this window closes on its own when the command ends (Run dialog,
    # `dammit update`'s new window).
    if ([Environment]::UserInteractive -and -not $env:CI) { Read-Host 'Press Enter to continue' | Out-Null }
}
