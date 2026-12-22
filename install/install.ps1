<#
九闸 NineGates 安装器，第一段。只做三件事：列清单、放好 Python 3.12、把活交给 install\installer.py。

  install.cmd                  装运行环境、引擎、三家客户端入口，自检；然后问要不要接着装模型
  install.cmd -DryRun          只列要取的东西和它们的地址，不联网、不下载、不写入
  install.cmd -Models          装模型：按许可一组一组确认
  install.cmd -Mirror D:\pkgs  安装包改从本地目录取（照样核哈希）
  install.cmd -CheckUrls       逐个问下载地址的文件总大小，和清单比（不下载文件；要先装好 Python）

每个文件的地址、大小、哈希都在 install\manifest.json。哈希不符就删掉并停下。
在 Windows PowerShell 5.1 和 PowerShell 7 下都能跑。
退出码：0 完成；1 停下（哈希、下载或文件不对）；2 参数或清单不对；3 模型那一步还有许可组没下载。
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$CheckUrls,
    [switch]$Models,
    [string]$Mirror = '',
    [string]$Only = '',
    [string]$AcceptLicense = '',
    [string]$Character = '',
    [string]$CharacterSource = '',
    [string]$CharacterLicense = '',
    [switch]$ConfirmRights,
    [switch]$Yes,
    [switch]$KeepCache,
    [string]$Manifest = ''
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }
$env:PYTHONUTF8 = '1'

$Root = Split-Path -Parent $PSScriptRoot
if (-not $Manifest) { $Manifest = Join-Path $PSScriptRoot 'manifest.json' }
$PyDir = Join-Path $Root 'system\python312'
$PyExe = Join-Path $PyDir 'python.exe'
$PyStamp = Join-Path $Root 'var\install\python.json'
$Cache = Join-Path $Root 'var\cache\install'

function Say([string]$Text) { Write-Host $Text }
function Stop-Install([string]$Text) { Write-Host ('停: ' + $Text) -ForegroundColor Red; exit 1 }
function Stop-Usage([string]$Text) { Write-Host ('停: ' + $Text) -ForegroundColor Red; exit 2 }
function Format-Size([double]$Bytes) {
    if ($Bytes -ge 1GB) { return ('{0:N2} GiB' -f ($Bytes / 1GB)) }
    return ('{0:N1} MiB' -f ($Bytes / 1MB))
}
function Get-FileSha([string]$Path, [string]$Algo) {
    if ($Algo -eq 'SHA512') { $h = [Security.Cryptography.SHA512]::Create() } else { $h = [Security.Cryptography.SHA256]::Create() }
    $s = [IO.File]::OpenRead($Path)
    try { return ([BitConverter]::ToString($h.ComputeHash($s)) -replace '-', '').ToLowerInvariant() } finally { $s.Dispose(); $h.Dispose() }
}

Say '九闸 NineGates 安装器'
Say ('工作区: ' + $Root)
if ($DryRun -and $CheckUrls) { Stop-Usage '-DryRun 不联网，-CheckUrls 要联网问大小，两个不能一起用。' }
if (($Only -or $AcceptLicense) -and -not $Models) { Stop-Usage '-Only 和 -AcceptLicense 要和 -Models 一起用。' }
if ($Character -and -not ($CharacterSource -and $CharacterLicense)) { Stop-Usage '登记角色要同时给 -CharacterSource 和 -CharacterLicense。' }
if (-not $Character -and ($CharacterSource -or $CharacterLicense -or $ConfirmRights)) { Stop-Usage '-CharacterSource、-CharacterLicense、-ConfirmRights 要和 -Character 一起用。' }
if ($Mirror.Length -gt 3) { $Mirror = $Mirror.TrimEnd('\', '/') }
if ($Character.Length -gt 3) { $Character = $Character.TrimEnd('\', '/') }
try { $M = Get-Content -LiteralPath $Manifest -Raw -Encoding UTF8 | ConvertFrom-Json } catch { Stop-Usage ('读不了安装清单 ' + $Manifest) }
if ("$($M.python.name)" -notmatch '^[A-Za-z0-9][A-Za-z0-9._+-]*$' -or "$($M.python.url)" -notmatch '^https://') { Stop-Usage '安装清单里 python 的 name 或 url 不对。' }

if ($env:OS -ne 'Windows_NT' -or -not [Environment]::Is64BitOperatingSystem) { Stop-Install '只支持 64 位 Windows。' }
if ($Root -match '[^\x21-\x7E]') { Say '提示: 路径里有空格或非英文字符。安装器在这种路径下自测过，Tela 和出图引擎没有在这种路径下跑过。' }
$gpu = $null
try { $gpu = & nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>$null | Select-Object -First 1 } catch { }
if ($gpu) { Say ('显卡: ' + $gpu) } else { Say '没找到 nvidia-smi：出图和出视频要 NVIDIA 显卡和新驱动，其余步骤可以先装。' }
$drive = Get-PSDrive -Name $Root.Substring(0, 1) -ErrorAction SilentlyContinue
if ($drive) { Say ('工作区所在盘剩余: ' + (Format-Size $drive.Free)) }

function Show-Plan {
    Say ''
    Say '运行环境和引擎（都核对哈希）：'
    $rows = @($M.python) + @($M.wheels) + @($M.engines)
    $sum = 0
    foreach ($r in $rows) {
        $sum += $r.bytes
        Say ('  {0,-58} {1,10}  {2,-28} {3}' -f $r.name, (Format-Size $r.bytes), ([Uri]$r.url).Host, $r.license)
    }
    Say ('  合计 ' + (Format-Size $sum))
    Say ''
    Say '模型（另一步，install.cmd -Models；按许可逐组确认，不确认不下载）：'
    foreach ($g in $M.license_groups) {
        $ms = @($M.models | Where-Object { $_.group -eq $g.id })
        $gs = ($ms | Measure-Object -Property bytes -Sum).Sum
        Say ('  [{0}] {1}: {2} 个, {3}' -f $g.id, $g.title, $ms.Count, (Format-Size $gs))
        Say ('      ' + $g.note)
    }
}

function Show-Sources {
    Say ''
    Say '离线安装：把下面的文件下到同一个目录，存成左边的文件名，再用 -Mirror 指过去。'
    foreach ($r in (@($M.python) + @($M.wheels) + @($M.engines))) { Say ('  ' + $r.name + '  <-  ' + $r.url) }
    foreach ($x in $M.models) { Say ('  ' + [IO.Path]::GetFileName($x.path) + '  <-  ' + $x.url) }
}

function Get-Verified($Item, [string]$Dest) {
    # 文件只有在哈希对上以后才会出现在最终的名字下
    $want = ([BitConverter]::ToString([Convert]::FromBase64String($Item.sha512_base64)) -replace '-', '').ToLowerInvariant()
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Dest) | Out-Null
    if ((Test-Path -LiteralPath $Dest) -and (Get-FileSha $Dest 'SHA512') -eq $want) { return }
    $part = $Dest + '.part'
    if ($Mirror) {
        $src = Join-Path $Mirror $Item.name
        if (-not (Test-Path -LiteralPath $src)) { Stop-Install ('镜像目录里没有 ' + $Item.name) }
        Copy-Item -LiteralPath $src -Destination $part -Force
    } else {
        Say ('  下载 ' + $Item.name + ' (' + (Format-Size $Item.bytes) + ')')
        $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
        if ($curl) {
            & $curl.Source -L --proto '=https' --proto-redir '=https' --fail --silent --show-error --retry 3 -o $part $Item.url
            if ($LASTEXITCODE -ne 0) { Stop-Install ('下载失败: ' + $Item.url) }
        } else {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -UseBasicParsing -Uri $Item.url -OutFile $part
        }
    }
    if ((Get-FileSha $part 'SHA512') -ne $want) {
        Remove-Item -LiteralPath $part -Force
        Stop-Install ($Item.name + ' 的 SHA-512 不符，已删除。')
    }
    Move-Item -LiteralPath $part -Destination $Dest -Force
}

function Get-PythonBinaries {
    return @(Get-ChildItem -LiteralPath $PyDir -File -ErrorAction SilentlyContinue | Where-Object { $_.Extension -eq '.exe' -or $_.Extension -eq '.dll' } | Sort-Object Name)
}

function Test-PythonStamp {
    # python.exe 光是在那里不算数：要有这一版安装包留下的记录，顶层的 exe 和 dll 的哈希也要对得上
    if (-not (Test-Path -LiteralPath $PyExe) -or -not (Test-Path -LiteralPath $PyStamp)) { return $false }
    try { $s = Get-Content -LiteralPath $PyStamp -Raw -Encoding UTF8 | ConvertFrom-Json } catch { return $false }
    if ($s.package_sha512_base64 -ne $M.python.sha512_base64) { return $false }
    $bins = @($s.binaries)
    if ($bins.Count -eq 0 -or -not ($bins | Where-Object { $_.name -eq 'python.exe' })) { return $false }
    foreach ($b in $bins) {
        $p = Join-Path $PyDir $b.name
        if (-not (Test-Path -LiteralPath $p) -or (Get-FileSha $p 'SHA256') -ne $b.sha256) { return $false }
    }
    return $true
}

function Install-Python {
    Say ''
    Say '== Python 3.12（NuGet 官方包，只进工作区，不动系统）'
    $pkg = Join-Path $Cache $M.python.name
    Get-Verified $M.python $pkg
    if (Test-Path -LiteralPath $PyStamp) { Remove-Item -LiteralPath $PyStamp -Force }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $base = [IO.Path]::GetFullPath($PyDir).TrimEnd('\') + '\'
    $zip = [IO.Compression.ZipFile]::OpenRead($pkg)
    $count = 0
    try {
        foreach ($entry in $zip.Entries) {
            $name = [Uri]::UnescapeDataString($entry.FullName)
            if (-not $name.StartsWith($M.python.strip) -or $name.EndsWith('/')) { continue }
            $target = [IO.Path]::GetFullPath((Join-Path $PyDir $name.Substring($M.python.strip.Length)))
            if (-not $target.StartsWith($base, [StringComparison]::OrdinalIgnoreCase)) { Stop-Install ('压缩包里有越界路径: ' + $name) }
            [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target)) | Out-Null
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $true)
            $count++
        }
    } finally { $zip.Dispose() }
    if (-not (Test-Path -LiteralPath $PyExe)) { Stop-Install '解开后没有 python.exe。' }
    # 全部解完才写安装记录；中途断了，下次会重解
    $bins = @(Get-PythonBinaries | ForEach-Object { [ordered]@{ name = $_.Name; sha256 = (Get-FileSha $_.FullName 'SHA256') } })
    $stamp = [ordered]@{ package = $M.python.name; package_sha512_base64 = $M.python.sha512_base64; files = $count; binaries = $bins }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $PyStamp) | Out-Null
    [IO.File]::WriteAllText($PyStamp, ($stamp | ConvertTo-Json -Depth 4), (New-Object Text.UTF8Encoding $false))
    Say ('  ' + $count + ' 个文件 -> system\python312')
    if (-not $KeepCache) { Remove-Item -LiteralPath $pkg -Force }
}

if ($CheckUrls) {
    if (-not (Test-Path -LiteralPath $PyExe)) { Stop-Install '核对下载地址要用工作区里的 Python，先跑一次 install.cmd。' }
    & $PyExe -I -B -X utf8 (Join-Path $PSScriptRoot 'installer.py') --root $Root --manifest $Manifest --check-urls
    exit $LASTEXITCODE
}
if ($DryRun -and -not $Models -and -not $Character) { Show-Plan; Show-Sources; Say ''; Say '只是预演：没有联网，什么都没下载，什么都没写。'; exit 0 }

$havePython = Test-PythonStamp
if (-not $havePython) {
    if ($DryRun) { Show-Plan; Say ''; Say 'Python 还没装好，先跑一次 install.cmd。只是预演：什么都没写。'; exit 0 }
    if (-not $Models -and -not $Character) { Show-Plan }
    if (Test-Path -LiteralPath $PyExe) { Say ''; Say 'system\python312 里有 python.exe，但没有对得上的安装记录，要按清单重新解一遍。' }
    if (-not $Yes) {
        Say ''
        $answer = Read-Host '把上面“运行环境和引擎”装进这个工作区？[y/N]'
        if ($answer -notmatch '^[yY]') { Say '没有安装。'; exit 0 }
    }
    Install-Python
} elseif (-not $Models -and -not $Character -and -not $Yes) {
    Show-Plan
    Say ''
    $answer = Read-Host 'Python 已在位，安装记录对得上。继续装其余部分？[y/N]'
    if ($answer -notmatch '^[yY]') { Say '没有安装。'; exit 0 }
}

$base = @('-I', '-B', '-X', 'utf8', (Join-Path $PSScriptRoot 'installer.py'), '--root', $Root, '--manifest', $Manifest)
if ($Mirror) { $base += @('--mirror', $Mirror) }
if ($KeepCache) { $base += '--keep-cache' }
$argv = $base
if ($DryRun) { $argv += '--dry-run' }
if ($Models) { $argv += '--models' }
if ($Only) { $argv += @('--only', $Only) }
if ($AcceptLicense) { $argv += @('--accept-license', $AcceptLicense) }
if ($Character) {
    $argv += @('--character', $Character, '--character-source', $CharacterSource, '--character-license', $CharacterLicense)
    if ($ConfirmRights) { $argv += '--confirm-rights' }
}
& $PyExe @argv
$rc = $LASTEXITCODE

# 双击安装的那一路：运行环境装好以后，接着问要不要装模型（许可照样一组一组确认）
if ($rc -eq 0 -and -not ($DryRun -or $Models -or $Character -or $Yes)) {
    $total = ($M.models | Measure-Object -Property bytes -Sum).Sum
    Say ''
    $answer = Read-Host ('接着装模型吗？一共 ' + (Format-Size $total) + '，按许可一组一组问你，不确认的那组不下载。[y/N]')
    if ($answer -match '^[yY]') {
        $more = $base + '--models'
        & $PyExe @more
        $rc = $LASTEXITCODE
    } else {
        Say '没有装模型。以后跑 install.cmd -Models。'
    }
}
exit $rc
