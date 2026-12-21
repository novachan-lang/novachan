# NOVA installer for Windows (PowerShell 5.1 or later).
#
#   irm https://novachan.org/install.ps1 | iex
#
# Downloads the NOVA release archive (nova-windows-x64.zip) from GitHub Releases
# (github.com/novachan-lang/novachan), checks it against the release's checksums.txt, and installs
# it into %LOCALAPPDATA%\Programs\nova (bin\nova.exe, its runtime, the standard library and a
# bundled clang/lld + mingw-w64 toolchain). It changes nothing outside that folder unless
# NOVA_MODIFY_PATH=1 is set.
#
# Environment:
#   NOVA_VERSION           release tag to install, e.g. v0.2.0 (default: the latest release)
#   NOVA_RELEASE_BASE_URL  folder holding the release assets, instead of GitHub Releases:
#                          an https:// or file:/// URL, or a local path
#   NOVA_INSTALL_DIR       where to install (default: %LOCALAPPDATA%\Programs\nova)
#   NOVA_SKIP_VERIFY=1     install without checking the SHA256 checksum (not recommended)
#   NOVA_MODIFY_PATH=1     add NOVA's bin folder to your user PATH
#
# Everything runs inside one script block invoked on the last line, so a partly downloaded copy
# runs nothing, and errors stop the install without closing the caller's PowerShell window.

& {
    Set-StrictMode -Version 2.0
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is many times slower with it on

    $Repo = 'novachan-lang/novachan'
    function Say([string]$msg) { Write-Host "nova-install: $msg" }
    function Warn([string]$msg) { Write-Warning "nova-install: $msg" }
    function Fail([string]$msg) { throw "nova-install: error: $msg" }

    try {
        # -- platform ----------------------------------------------------------------------------
        $isWin = $true
        if (Test-Path variable:IsWindows) { $isWin = [bool](Get-Variable IsWindows -ValueOnly) }
        if (-not $isWin) {
            Fail 'this installer is for Windows; on Linux or macOS use: curl -fsSL https://novachan.org/install.sh | sh'
        }
        $cpu = $env:PROCESSOR_ARCHITEW6432
        if (-not $cpu) { $cpu = $env:PROCESSOR_ARCHITECTURE }
        switch ($cpu) {
            'AMD64' { $target = 'windows-x64' }
            'ARM64' { Fail 'no NOVA release is published for windows-arm64 yet (available: windows-x64, linux-x64, macos-arm64)' }
            default { Fail "unsupported CPU architecture: $cpu" }
        }
        $asset = "nova-$target.zip"

        # -- where from, where to ----------------------------------------------------------------
        $version = $env:NOVA_VERSION
        if ($version -eq 'latest') { $version = '' }
        if ($version -and -not $version.StartsWith('v')) { $version = "v$version" }
        if ($env:NOVA_RELEASE_BASE_URL) {
            $base = $env:NOVA_RELEASE_BASE_URL.TrimEnd('/', '\')
        } elseif ($version) {
            $base = "https://github.com/$Repo/releases/download/$version"
        } else {
            $base = "https://github.com/$Repo/releases/latest/download"
        }

        if ($env:NOVA_INSTALL_DIR) {
            $installDir = $env:NOVA_INSTALL_DIR
        } else {
            if (-not $env:LOCALAPPDATA) { Fail 'LOCALAPPDATA is not set; set NOVA_INSTALL_DIR' }
            $installDir = Join-Path $env:LOCALAPPDATA 'Programs\nova'
        }
        $installDir = [System.IO.Path]::GetFullPath($installDir).TrimEnd('\', '/')
        $root = [System.IO.Path]::GetPathRoot($installDir).TrimEnd('\', '/')
        $profileDir = ''
        if ($env:USERPROFILE) { $profileDir = $env:USERPROFILE.TrimEnd('\', '/') }
        if ($installDir -eq $root -or $installDir -eq $profileDir) {
            Fail "refusing to install into '$installDir\' itself; pick a folder of its own (NOVA_INSTALL_DIR)"
        }
        # Only ever replace a folder that is empty or holds a NOVA install, never anything else.
        if (Test-Path -LiteralPath $installDir) {
            if (-not (Test-Path -LiteralPath $installDir -PathType Container)) { Fail "$installDir exists and is not a folder" }
            $isNova = (Test-Path -LiteralPath (Join-Path $installDir '.nova-install')) -or
                      (Test-Path -LiteralPath (Join-Path $installDir 'bin\nova.exe'))
            $isEmpty = -not (Get-ChildItem -LiteralPath $installDir -Force | Select-Object -First 1)
            if (-not $isNova -and -not $isEmpty) {
                Fail "$installDir exists and does not look like a NOVA install; move it away or set NOVA_INSTALL_DIR"
            }
        }

        $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ('nova-install-' + [System.Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $tmp | Out-Null
        $parent = Split-Path -Parent $installDir
        $stage = $null
        try {
            # -- download ------------------------------------------------------------------------
            function Get-Asset([string]$url, [string]$dest) {
                if ($url -match '^file:') {
                    Copy-Item -LiteralPath ([System.Uri]$url).LocalPath -Destination $dest
                } elseif ($url -match '^[a-zA-Z][a-zA-Z0-9+.-]+://') {
                    if ($url -notmatch '^https://') { Fail "refusing a non-https download URL: $url" }
                    # PowerShell 5.1 may default to TLS 1.0; GitHub needs 1.2.
                    try {
                        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
                    } catch { }
                    Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing
                } else {
                    Copy-Item -LiteralPath $url -Destination $dest
                }
            }

            $zip = Join-Path $tmp $asset
            $ver = ''
            if ($version) { $ver = " ($version)" }
            Say "downloading $asset$ver from $base"
            try { Get-Asset "$base/$asset" $zip } catch { Fail "download failed: $base/$asset ($($_.Exception.Message))" }
            if (-not (Test-Path -LiteralPath $zip) -or (Get-Item -LiteralPath $zip).Length -eq 0) {
                Fail "downloaded file is empty: $base/$asset"
            }

            # -- verify --------------------------------------------------------------------------
            if ($env:NOVA_SKIP_VERIFY -eq '1') {
                Warn 'NOVA_SKIP_VERIFY=1: installing WITHOUT checking the SHA256 checksum'
            } else {
                $sums = Join-Path $tmp 'checksums.txt'
                try { Get-Asset "$base/checksums.txt" $sums } catch { Fail "download failed: $base/checksums.txt ($($_.Exception.Message))" }
                $expected = $null
                foreach ($line in Get-Content -LiteralPath $sums) {
                    $parts = $line.Trim() -split '\s+', 2
                    if ($parts.Count -eq 2 -and ($parts[1] -eq $asset -or $parts[1] -eq "*$asset")) {
                        $expected = $parts[0].ToLowerInvariant()
                        break
                    }
                }
                if (-not $expected) { Fail "checksums.txt has no entry for $asset" }
                $actual = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
                if ($actual -ne $expected) {
                    Fail "checksum mismatch for $asset (expected $expected, got $actual); nothing was installed"
                }
                Say "checksum OK ($actual)"
            }

            # -- extract next to the destination, then swap it in --------------------------------
            if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent | Out-Null }
            $stage = Join-Path $parent ('.nova-install.' + [System.Guid]::NewGuid().ToString('N').Substring(0, 8))
            New-Item -ItemType Directory -Path $stage | Out-Null
            Expand-Archive -LiteralPath $zip -DestinationPath $stage -Force
            $new = Join-Path $stage "nova-$target"
            $newExe = Join-Path $new 'bin\nova.exe'
            if (-not (Test-Path -LiteralPath $newExe)) { Fail "$asset does not contain nova-$target\bin\nova.exe" }
            # PowerShell 5.1 turns a native program's stderr into errors under 'Stop'; just collect it.
            $ErrorActionPreference = 'Continue'
            $newVersion = (& $newExe --version 2>&1 | Out-String).Trim()
            $rc = $LASTEXITCODE
            $ErrorActionPreference = 'Stop'
            if ($rc -ne 0) { Fail "the downloaded nova.exe does not run on this system: $newVersion" }
            $label = $version
            if (-not $label) { $label = 'latest' }
            Set-Content -LiteralPath (Join-Path $new '.nova-install') -Value @("version=$label", "source=$base/$asset") -Encoding ASCII

            if (Test-Path -LiteralPath $installDir) {
                $old = Join-Path $parent ('.nova-old.' + [System.Guid]::NewGuid().ToString('N').Substring(0, 8))
                try {
                    Move-Item -LiteralPath $installDir -Destination $old
                } catch {
                    Fail "cannot move the existing install aside (is nova or its clang still running?): $installDir"
                }
                try {
                    Move-Item -LiteralPath $new -Destination $installDir
                } catch {
                    Move-Item -LiteralPath $old -Destination $installDir -ErrorAction SilentlyContinue
                    Fail 'cannot move the new install into place; the previous install was left as it was'
                }
                Remove-Item -LiteralPath $old -Recurse -Force -ErrorAction SilentlyContinue
                Say "replaced the previous install in $installDir"
            } else {
                Move-Item -LiteralPath $new -Destination $installDir
            }
            Say "installed $newVersion into $installDir"
        } finally {
            Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
            if ($stage) { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue }
        }

        # -- PATH --------------------------------------------------------------------------------
        $bin = Join-Path $installDir 'bin'
        $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
        if (-not $userPath) { $userPath = '' }
        $inUserPath = @($userPath -split ';' | Where-Object { $_.TrimEnd('\') -ieq $bin }).Count -gt 0
        if ($env:NOVA_MODIFY_PATH -eq '1') {
            if ($inUserPath) {
                Say "$bin is already on your user PATH"
            } else {
                $newPath = $bin
                if ($userPath) { $newPath = $userPath.TrimEnd(';') + ';' + $bin }
                [Environment]::SetEnvironmentVariable('Path', $newPath, 'User')
                Say "added $bin to your user PATH (open a new terminal to use it)"
            }
            if (-not (($env:Path -split ';') -contains $bin)) { $env:Path = "$bin;$env:Path" }
        } elseif (-not $inUserPath) {
            Say ''
            Say 'To use nova, add its bin folder to your PATH. For this window:'
            Say "    `$env:Path = `"$bin;`$env:Path`""
            Say 'To keep it, re-run this installer with $env:NOVA_MODIFY_PATH = "1", or add the folder'
            Say 'under Settings > System > About > Advanced system settings > Environment Variables.'
        }
        Say ''
        Say 'Try:  nova toolchain status   then   nova run hello.nova'
    } catch {
        Write-Host $_.Exception.Message -ForegroundColor Red
        # Exit with an error code when run as a script file, but never close an interactive
        # window that piped this script into iex.
        if ($MyInvocation.ScriptName -or $PSCommandPath) { exit 1 }
    }
}
