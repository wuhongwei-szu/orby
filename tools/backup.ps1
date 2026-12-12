param(
    [string]$BotRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$CcDataDir = (Join-Path $env:USERPROFILE ".cc-connect"),
    [string]$DestinationRoot = "",
    [switch]$Full,
    [switch]$NoPrune,
    [int]$DailyKeepDays = 14,
    [int]$FullKeepDays = 28,
    [int]$LegacyKeepDays = 7,
    [ValidateRange(1, 2147483647)][int]$DailyKeepCount = 7,
    [ValidateRange(1, 2147483647)][int]$FullKeepCount = 1
)

$ErrorActionPreference = "Stop"
$BotRoot = [IO.Path]::GetFullPath($BotRoot)
$CcDataDir = [IO.Path]::GetFullPath($CcDataDir)

if (-not $DestinationRoot) {
    if (Test-Path "G:\") {
        $DestinationRoot = "G:\cc-weixin-backups"
    } else {
        $DestinationRoot = Join-Path $BotRoot "backups"
    }
}
$DestinationRoot = [IO.Path]::GetFullPath($DestinationRoot)
# A destination inside a recursively copied directory would copy its own stage.
$recursiveSources = @("memory", "tools", "config", "assets", "maintenance") |
    ForEach-Object { Join-Path $BotRoot $_ }
$recursiveSources += @((Join-Path $CcDataDir "crons"), (Join-Path $CcDataDir "sessions"),
                       (Join-Path $CcDataDir "timers"), (Join-Path $BotRoot ".cc-connect\attachments"))
foreach ($source in $recursiveSources) {
    $sourcePath = [IO.Path]::GetFullPath($source).TrimEnd('\', '/')
    if ($DestinationRoot.Equals($sourcePath, [StringComparison]::OrdinalIgnoreCase) -or
        $DestinationRoot.StartsWith($sourcePath + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Backup destination must be outside copied source directories."
    }
}
# Missing core sources must never produce a plausible but empty recovery point.
foreach ($sourcePath in @((Join-Path $BotRoot "memory"), (Join-Path $BotRoot "tools"),
                         (Join-Path $BotRoot "config"), (Join-Path $CcDataDir "config.toml"),
                         (Join-Path $CcDataDir "crons"), (Join-Path $CcDataDir "sessions"))) {
    if (-not (Test-Path -LiteralPath $sourcePath)) { throw "Required backup source missing: $sourcePath" }
}
New-Item -ItemType Directory -Force -Path $DestinationRoot | Out-Null

$isFull = $Full.IsPresent -or ((Get-Date).DayOfWeek -eq "Sunday")
$mode = if ($isFull) { "full" } else { "daily" }
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$stage = Join-Path $DestinationRoot ("stage-" + $stamp + "-" + [Guid]::NewGuid().ToString("N"))
$pendingZip = Join-Path $DestinationRoot ("pending-" + [Guid]::NewGuid().ToString("N") + ".zip")
$lockPath = Join-Path $DestinationRoot ".cc-weixin-backup.lock"
$lock = [IO.File]::Open($lockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
try {
    $botDir = Join-Path $stage "bot"
    $ccDir = Join-Path $stage "cc-connect"
    $codexDir = Join-Path $stage "codex"
    New-Item -ItemType Directory -Force -Path $botDir, $ccDir, $codexDir | Out-Null

    function Copy-Safe([string]$src, [string]$dst) {
        if (Test-Path -LiteralPath $src) {
            Copy-Item -LiteralPath $src -Destination $dst -Recurse -Force -ErrorAction Stop
        }
    }

    # Always small: identity, memory, tools, config, docs and wrappers.
    foreach ($name in @("PERSONA.md", "AGENTS.md", "README.md", "MAINTENANCE-TIMERS.md")) {
        Copy-Safe (Join-Path $BotRoot $name) $botDir
    }
    $binDir = Join-Path $botDir "bin"
    New-Item -ItemType Directory -Force -Path $binDir | Out-Null
    foreach ($tree in @("memory", "tools")) {
        $treeDest = Join-Path $botDir $tree
        $null = [IO.Directory]::CreateDirectory($treeDest)
        foreach ($child in (Get-ChildItem -LiteralPath (Join-Path $BotRoot $tree) -Force)) {
            if (-not $child.PSIsContainer -and $child.Name -match '\.(py|json)\.bak-\d{8}($|[-.])') { continue }
            Copy-Safe $child.FullName $treeDest
        }
    }
    Copy-Safe (Join-Path $BotRoot "config") $botDir
    $chatSkill = Join-Path $BotRoot ".agents\skills\weixin-conversation\SKILL.md"
    if (Test-Path -LiteralPath $chatSkill -PathType Leaf) {
        $skillDir = Join-Path $botDir ".agents\skills\weixin-conversation"
        $null = [IO.Directory]::CreateDirectory($skillDir)
        Copy-Safe $chatSkill $skillDir
    }
    Copy-Safe (Join-Path $BotRoot "bin\codex.exe") $binDir

    if ($isFull) {
        # Weekly full: also retain received original audio without growing daily ZIPs.
        $attachments = Join-Path $BotRoot ".cc-connect\attachments"
        if (Test-Path -LiteralPath $attachments) {
            $localCcDir = Join-Path $botDir ".cc-connect"
            New-Item -ItemType Directory -Force -Path $localCcDir | Out-Null
            Copy-Safe $attachments $localCcDir
        }
        Copy-Safe (Join-Path $BotRoot "assets") $botDir
        $maintenance = Join-Path $BotRoot "maintenance"
        if (Test-Path -LiteralPath $maintenance -PathType Container) {
            # Keep release manifests and sources. The runnable program is already in bot/bin.
            foreach ($file in (Get-ChildItem -LiteralPath $maintenance -Recurse -File -Force)) {
                if ($file.Name -in @("cc-connect.before.exe", "cc-connect.previous.exe")) { continue }
                $relative = $file.FullName.Substring($maintenance.Length + 1)
                $copy = Join-Path (Join-Path $botDir "maintenance") $relative
                $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($copy))
                Copy-Item -LiteralPath $file.FullName -Destination $copy -Force -ErrorAction Stop
            }
        }
        Copy-Safe (Join-Path $BotRoot "bin\cc-connect.exe") $binDir
        Copy-Safe (Join-Path $BotRoot "bin\cc-connect-patched.exe") $binDir
    } else {
        # Daily light: keep sticker metadata only; images live in the weekly full.
        $assetDir = Join-Path $botDir "assets\stickers"
        New-Item -ItemType Directory -Force -Path $assetDir | Out-Null
        foreach ($name in @("manifest.json", "sticker_tags.json", "feedback.json", "CATEGORIES.md", "SOURCES.md")) {
            Copy-Safe (Join-Path $BotRoot ("assets\stickers\" + $name)) $assetDir
        }
        $maintDir = Join-Path $botDir "maintenance"
        New-Item -ItemType Directory -Force -Path $maintDir | Out-Null
        foreach ($name in @("active-memory-release.json", "active-timer-release.json")) {
            Copy-Safe (Join-Path $BotRoot ("maintenance\" + $name)) $maintDir
        }
    }

    # Isolated Codex config (auth.json intentionally excluded).
    Copy-Safe (Join-Path $BotRoot ".codex\config.toml") $codexDir

    # cc-connect config, schedules, sessions, launchers.
    Copy-Safe (Join-Path $CcDataDir "config.toml") $ccDir
    foreach ($name in @("crons", "sessions", "timers")) {
        $source = Join-Path $CcDataDir $name
        if (-not (Test-Path -LiteralPath $source -PathType Container)) { continue }
        $target = Join-Path $ccDir $name
        $null = [IO.Directory]::CreateDirectory($target)
        foreach ($file in (Get-ChildItem -LiteralPath $source -Force -File -Recurse)) {
            $relative = $file.FullName.Substring($source.Length + 1).Replace('\', '/')
            if ($name -eq "sessions" -and $relative.StartsWith('legacy-backup/', [StringComparison]::OrdinalIgnoreCase)) { continue }
            if ($file.Name -match '\.json\.bak-(?:[a-z0-9_-]*-)?\d{8}($|[-.])|\.before-[^/]+-\d{8}(?:[-.][^/]*)?\.json$') { continue }
            $out = Join-Path $target $relative
            $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($out))
            Copy-Safe $file.FullName $out
        }
    }
    Copy-Safe (Join-Path $CcDataDir "start_cc.bat") $ccDir
    Copy-Safe (Join-Path $CcDataDir "start_cc_hidden.vbs") $ccDir

    # Version / restore notes.
    $versions = @()
    $versions += "Backup mode: " + $mode
    $versions += "Bot root: " + $BotRoot
    $bridge = if ($isFull) { Join-Path $binDir "cc-connect.exe" } else { Join-Path $BotRoot "bin\cc-connect.exe" }
    if (Test-Path -LiteralPath $bridge -PathType Leaf) {
        $hashAlgorithm = [Security.Cryptography.SHA256]::Create()
        $binary = [IO.File]::OpenRead($bridge)
        try {
            $digest = [BitConverter]::ToString($hashAlgorithm.ComputeHash($binary)).Replace("-", "").ToLowerInvariant()
        } finally { $binary.Dispose(); $hashAlgorithm.Dispose() }
        $versions += "Bridge SHA256: $digest"
        $manifestRoot = if ($isFull) { $botDir } else { $BotRoot }
        $releases = Join-Path $manifestRoot "maintenance\releases"
        if (Test-Path -LiteralPath $releases -PathType Container) {
            foreach ($manifest in (Get-ChildItem -LiteralPath $releases -File -Recurse -Filter "release.json")) {
                try { $release = Get-Content -Raw -Encoding UTF8 -LiteralPath $manifest.FullName | ConvertFrom-Json -ErrorAction Stop }
                catch { continue }
                $recorded = @($release.newHash, $release.binary_sha256, $release.files_sha256.'bin/cc-connect.exe')
                if ($release.version -and $digest -in $recorded) {
                    $versions += "Bridge version: $($release.version)"
                    break
                }
            }
        }
    } else {
        $cc = Join-Path $env:APPDATA "npm\node_modules\cc-connect\bin\cc-connect.exe"
        if (Test-Path -LiteralPath $cc) { $versions += "npm bridge: " + (& $cc --version 2>&1 | Out-String).Trim() }
    }
    $pkg = Get-AppxPackage -Name "OpenAI.Codex" -ErrorAction SilentlyContinue
    if ($pkg) {
        $versions += "Codex MSIX: " + $pkg.Version
    }
    $versions += "Backup time: " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss zzz")
    $versions | Set-Content -Path (Join-Path $stage "VERSIONS.txt") -Encoding UTF8

    # Startup shortcut.
    $startup = [Environment]::GetFolderPath("Startup")
    if (-not [string]::IsNullOrWhiteSpace($startup)) {
        Copy-Safe (Join-Path $startup "cc-connect-weixin.lnk") $stage
    }

    $zip = Join-Path $DestinationRoot ("cc-weixin-" + $mode + "-" + $stamp + ".zip")
    Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $pendingZip -ErrorAction Stop
    # Verify staged bytes before removing any previous recovery point.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($pendingZip)
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $entries = @{}
        foreach ($entry in $archive.Entries) {
            $entryName = $entry.FullName.Replace('\', '/')
            if ($entryName.EndsWith('/')) { continue }
            if ($entries.ContainsKey($entryName)) { throw "Duplicate backup entry: $entryName" }
            $entries[$entryName] = $entry
        }
        foreach ($file in (Get-ChildItem -LiteralPath $stage -Recurse -Force -File)) {
            $relative = $file.FullName.Substring($stage.Length + 1).Replace('\', '/')
            $entry = $entries[$relative]
            if ($null -eq $entry -or $entry.Length -ne $file.Length) { throw "Backup entry missing or truncated: $relative" }
            $stream = $entry.Open()
            try {
                $sourceStream = $file.OpenRead()
                try {
                    $expected = [Convert]::ToBase64String($sha.ComputeHash($sourceStream))
                } finally { $sourceStream.Dispose() }
                if ([Convert]::ToBase64String($sha.ComputeHash($stream)) -cne $expected) {
                    throw "Backup content mismatch: $relative"
                }
            } finally { $stream.Dispose() }
            $entries.Remove($relative)
        }
        if ($entries.Count) { throw "Unexpected backup entries: $($entries.Count)" }
    } finally { $sha.Dispose(); $archive.Dispose() }
    Move-Item -LiteralPath $pendingZip -Destination $zip -ErrorAction Stop
    function Prune-Archives([string]$kind, [int]$days, [int]$count) {
        if ($NoPrune) { return }
        $types = if ($kind -eq "full") { "full|backup" } else { "daily" }
        $names = "^cc-weixin-($types)-\d{8}-\d{6}\.zip$"
        $items = @(Get-ChildItem -LiteralPath $DestinationRoot -File |
                   Where-Object { $_.Name -match $names } | Sort-Object LastWriteTime, Name -Descending)
        if ($kind -eq $mode) {
            $items = @((Get-Item -LiteralPath $zip)) + @($items | Where-Object { $_.FullName -ne $zip })
        }
        for ($i = 0; $i -lt $items.Count; $i++) {
            $item = $items[$i]
            $keepDays = if ($item.Name.StartsWith("cc-weixin-backup-")) { $LegacyKeepDays } else { $days }
            if ($keepDays -le 0 -or $item.FullName -eq $zip) { continue }
            if ($i -ge $count -or $item.LastWriteTime -lt (Get-Date).AddDays(-$keepDays)) {
                Remove-Item -LiteralPath $item.FullName -Force -ErrorAction Stop
                Write-Output ("PRUNE " + $item.Name)
            }
        }
    }

    Prune-Archives "daily" $DailyKeepDays $DailyKeepCount
    if ($isFull) {
        Prune-Archives "full" $FullKeepDays $FullKeepCount
    }
} finally {
    try {
        # These two names belong to this invocation. Never sweep other staging directories.
        $resolvedStage = [IO.Path]::GetFullPath($stage)
        if ([IO.Path]::GetDirectoryName($resolvedStage).TrimEnd('\', '/') -ne $DestinationRoot.TrimEnd('\', '/') -or
            [IO.Path]::GetFileName($resolvedStage) -notmatch '^stage-\d{8}-\d{6}-[0-9a-f]{32}$') {
            throw "Refusing cleanup outside backup destination."
        }
        if (Test-Path -LiteralPath $pendingZip) { Remove-Item -LiteralPath $pendingZip -Force }
        if (Test-Path -LiteralPath $resolvedStage) { Remove-Item -LiteralPath $resolvedStage -Recurse -Force }
    } finally { $lock.Dispose() }
}

# Rotate launch logs older than 14 days; trim the launcher log.
$logDir = Join-Path $CcDataDir "logs"
if (Test-Path -LiteralPath $logDir) {
    Get-ChildItem -Path $logDir -Filter "*.log" -File -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-14) } |
        Remove-Item -Force -ErrorAction SilentlyContinue
}
$launcher = Join-Path $CcDataDir "launcher.log"
if (Test-Path -LiteralPath $launcher) {
    $tail = Get-Content -LiteralPath $launcher -Tail 500 -ErrorAction SilentlyContinue
    if ($tail) { $tail | Set-Content -LiteralPath $launcher -Encoding UTF8 }
}

$log = Join-Path $DestinationRoot "backup.log"
Add-Content -Path $log -Value ((Get-Date -Format "yyyy-MM-dd HH:mm:ss") + " BACKUP_OK " + $zip + " mode=" + $mode)
Write-Output ("BACKUP_OK " + $zip + " mode=" + $mode)
