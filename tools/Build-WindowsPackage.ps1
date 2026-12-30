[CmdletBinding()]
param(
    [string]$CraftRoot = 'C:/CraftRoot',
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [ValidateSet('All', 'Source', 'Bootstrap', 'Dependencies', 'Compile', 'Package')]
    [string]$Stage = 'All',
    [switch]$PrepareSource,
    [switch]$Bootstrap,
    [switch]$CheckOnly
)
$ErrorActionPreference = 'Stop'
$ProjectRoot = [IO.Path]::GetFullPath($ProjectRoot)
$CraftRoot = [IO.Path]::GetFullPath($CraftRoot)
$artifacts = Join-Path $ProjectRoot 'artifacts/windows'
New-Item -ItemType Directory -Force -Path $artifacts | Out-Null
Start-Transcript -Path (Join-Path $artifacts "build-$($Stage.ToLowerInvariant()).log") -Force | Out-Null
function Run-Native([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with exit code $LASTEXITCODE" }
}
try {
    Write-Host "Starting $Stage stage at $([DateTimeOffset]::UtcNow.ToString('o'))"
    if ($env:OS -ne 'Windows_NT') { throw 'This build requires Windows x64.' }
    $env:PYTHONUTF8 = '1'
    $python = (Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    $git = (Get-Command git -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    $manifest = Get-Content -LiteralPath (Join-Path $ProjectRoot 'source-manifest.json') -Raw | ConvertFrom-Json
    if ($manifest.tag -ne 'v26.12.0' -or $manifest.archive_sha256 -ne 'c06cf3c9e2d270cf47f190168059c2afe6c70577caa7ec5c640a0ac42ae53e1d') { throw 'Unexpected source version or archive hash.' }
    $source = Join-Path $ProjectRoot $manifest.source_directory
    $archive = Join-Path $ProjectRoot $manifest.archive_path
    if ($PrepareSource -and $Stage -in @('All', 'Source')) {
        if (-not (Test-Path -LiteralPath $archive)) {
            New-Item -ItemType Directory -Force -Path (Split-Path $archive) | Out-Null
            Invoke-WebRequest -Uri $manifest.archive_url -OutFile $archive
        }
        if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant() -ne $manifest.archive_sha256) { throw 'Source archive hash mismatch.' }
        if (-not (Test-Path -LiteralPath $source)) {
            Run-Native 'tar' @('-xzf', $archive, '-C', $ProjectRoot)
            Push-Location $source
            try { Run-Native $git @('apply', '--check', (Join-Path $ProjectRoot $manifest.patch_path)); Run-Native $git @('apply', (Join-Path $ProjectRoot $manifest.patch_path)) } finally { Pop-Location }
        }
    }
    if ($Stage -in @('All', 'Source', 'Compile', 'Package') -or $CheckOnly) {
        Write-Host 'Verifying the pinned source archive, private patch and Chinese source assets.'
        Run-Native $python @((Join-Path $PSScriptRoot 'verify_source.py'), '--root', $ProjectRoot, '--output', (Join-Path $artifacts 'source-verification.json'))
    }
    if ($Stage -eq 'Source') { Write-Host 'Source stage completed; no build tools were required.'; return }
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
    if (-not (Test-Path -LiteralPath $vswhere)) { throw 'Preflight failed: Visual Studio Installer/vswhere.exe is missing.' }
    $visualStudio = & $vswhere -latest -version '[17.0,18.0)' -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (-not $visualStudio) { throw 'Preflight failed: MSVC 2022 C++ x64 tools are not installed. Use the windows-2022 workflow.' }
    $craftEnv = Join-Path $CraftRoot 'craft/craftenv.ps1'
    if (-not (Test-Path -LiteralPath $craftEnv)) {
        if ($Stage -notin @('All', 'Bootstrap') -or -not $Bootstrap -or $CheckOnly) { throw "Preflight failed: Craft is missing at $CraftRoot. Run -Stage Bootstrap -Bootstrap only on a prepared build machine." }
        if (Test-Path -LiteralPath $CraftRoot) { throw 'Refusing to bootstrap into an existing directory. Choose a new CraftRoot.' }
        # Pin Craft and its KDE blueprints to the available MSVC 2022 cache.
        Run-Native $python @((Join-Path $PSScriptRoot 'bootstrap_craft.py'), '--root', $ProjectRoot, '--craft-root', $CraftRoot)
        if (-not (Test-Path -LiteralPath $craftEnv)) { throw 'Craft bootstrap returned success but craftenv.ps1 is missing.' }
    }
    if ($CheckOnly) { Write-Host 'Source, MSVC and Craft preflight passed; no build executed.'; return }
    if ($Stage -eq 'Bootstrap') { Write-Host 'Bootstrap stage completed; MSVC and Craft are available.'; return }
    # The pinned craftenv.ps1 starts with cls, which requires a console on Windows.
    # Suppress only that screen clear while it exports the environment and global craft function.
    & {
        function Clear-Host {}
        . $craftEnv
    }
    if ($LASTEXITCODE -ne 0 -or -not (Get-Command craft -CommandType Function -ErrorAction SilentlyContinue)) {
        throw 'Craft environment initialization failed.'
    }
    Set-Location $ProjectRoot
    $package = 'kde/applications/kdeconnect-kde'
    # Inherit the verified CraftSettings.ini build type so packaging finds bootstrap dependency images.
    $common = @('--ci-mode', '--options', "$package.packageAppx=False", '--options', '[Packager]PackageType=NullsoftInstallerPackager', '--options', "[Packager]Destination=$artifacts")
    function Invoke-Craft([string[]]$CraftArguments) { craft @CraftArguments; if ($LASTEXITCODE -ne 0) { throw "Craft failed with exit code $LASTEXITCODE" } }
    if ($Stage -in @('All', 'Dependencies')) {
        Write-Host 'Installing dependencies and NSIS using the Craft binary cache when available.'
        # Resolve/download dependencies before --src-dir enables offline source mode.
        Invoke-Craft ($common + @('--use-cache', '--install-deps', $package))
        Invoke-Craft ($common + @('--use-cache', 'nsis'))
    }
    if ($Stage -eq 'Dependencies') { Write-Host 'Dependencies stage completed.'; return }
    $local = $common + @('--target', '26.12.0', '--src-dir', $source, '--no-cache')
    if ($Stage -in @('All', 'Compile')) {
        Write-Host 'Compiling and installing the verified patched source without a source-package binary cache.'
        Invoke-Craft ($local + @('--unpack', '--compile', '--install', '--qmerge', $package))
    }
    if ($Stage -eq 'Compile') { Write-Host 'Compile stage completed.'; return }
    Write-Host 'Checking the installed Chinese catalogs before creating the NSIS package.'
    $catalogNames = @('kdeconnect-app.mo', 'kdeconnect-plugins.mo')
    $catalogDirectory = $null
    foreach ($relativeDirectory in @('bin/data/locale/zh_CN/LC_MESSAGES', 'share/locale/zh_CN/LC_MESSAGES')) {
        $candidateDirectory = Join-Path $CraftRoot $relativeDirectory
        $missingCatalogs = @($catalogNames | Where-Object { -not (Test-Path -LiteralPath (Join-Path $candidateDirectory $_) -PathType Leaf) })
        if ($missingCatalogs.Count -eq 0) { $catalogDirectory = $candidateDirectory; break }
    }
    if (-not $catalogDirectory) { throw 'Compiled Chinese GUI/plugin translation catalogs are missing from a common locale directory; packaging stopped.' }
    $catalogVerification = [ordered]@{
        checked_at_utc = [DateTimeOffset]::UtcNow.ToString('o')
        language = 'zh_CN'
        catalog_directory = [IO.Path]::GetRelativePath($CraftRoot, $catalogDirectory).Replace('\', '/')
        catalogs = @($catalogNames | ForEach-Object {
            $catalogFile = Join-Path $catalogDirectory $_
            [ordered]@{
                path = [IO.Path]::GetRelativePath($CraftRoot, $catalogFile).Replace('\', '/')
                sha256 = (Get-FileHash -LiteralPath $catalogFile -Algorithm SHA256).Hash.ToLowerInvariant()
            }
        })
    }
    $catalogVerification | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $artifacts 'translation-verification.json') -Encoding utf8
    Write-Host "Verified Chinese catalogs: $($catalogVerification.catalog_directory)"
    Invoke-Craft ($local + @('--package', $package))
    $packages = @(Get-ChildItem -LiteralPath $artifacts -Filter '*kdeconnect*.exe' -File)
    if (-not $packages) { throw 'Craft returned success but no KDE Connect EXE installer was found.' }
    $packages | ForEach-Object { '{0}  {1}' -f (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant(), $_.Name } | Set-Content -LiteralPath (Join-Path $artifacts 'SHA256SUMS.txt') -Encoding utf8
    Write-Host "Installer output: $artifacts"
} finally { Stop-Transcript | Out-Null }
