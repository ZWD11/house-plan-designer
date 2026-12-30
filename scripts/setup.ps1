# 电脑上没有能用的 Python 时，由 hpd.cmd 调用：下载一个独立的 Python 到 用户目录\.house-plan-designer\python。不要管理员权限，不改系统设置。
$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072 } catch { }
$root = if ($env:HPD_HOME) { $env:HPD_HOME } else { Join-Path $env:USERPROFILE '.house-plan-designer' }
$sys = Join-Path $env:SystemRoot 'System32'; $tmp = $null
# 输出被 AI 助手接走时统一用 UTF-8；直接在窗口里看时不动
if ([Console]::IsErrorRedirected) { try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false } catch { } }
function Say($t) { [Console]::Error.WriteLine($t) }
try {
  $rt = @{}; foreach ($l in [IO.File]::ReadAllLines((Join-Path $PSScriptRoot 'runtime.txt'))) { $p = $l.Trim() -split '\s+'; if ($p.Count -ge 2 -and $p[0] -ne '#') { $rt[$p[0]] = $p } }
  $sha = $rt['python-win-x64'][1]; $file = $rt['python-win-x64'][2]; $rel = $rt['python-release'][1]; $q = [Uri]::EscapeDataString($file)
  if (-not [Environment]::Is64BitOperatingSystem) { throw '这台电脑是 32 位 Windows，识图组件只支持 64 位。请换一台 64 位电脑。' }
  if (-not (Test-Path -LiteralPath "$sys\tar.exe")) { throw 'Windows 版本太旧（需要 Windows 10 1803 以上）。请先更新 Windows，或到 https://www.python.org/downloads/ 安装 Python 3.12，再运行一次。' }
  [void][IO.Directory]::CreateDirectory($root); $tmp = Join-Path $root ('tmp-' + [Guid]::NewGuid().ToString('N').Substring(0, 8)); [void][IO.Directory]::CreateDirectory($tmp)
  $zip = Join-Path $tmp 'python.tar.gz'; $done = $false; $errs = @()
  Say '电脑上没有可用的 Python，正在下载一个独立的（22 MB，不影响其他软件）…'
  foreach ($u in @("https://registry.npmmirror.com/-/binary/python-build-standalone/$rel/$q", "https://github.com/astral-sh/python-build-standalone/releases/download/$rel/$q")) {
    $h = ([Uri]$u).Host
    try {
      if (Test-Path -LiteralPath "$sys\curl.exe") {
        & "$sys\curl.exe" -fsSL --connect-timeout 20 --speed-limit 30000 --speed-time 25 --retry 2 -o $zip $u
        if ($LASTEXITCODE -ne 0) { throw "curl 错误 $LASTEXITCODE" }
      } else { Invoke-WebRequest -UseBasicParsing -Uri $u -OutFile $zip -TimeoutSec 600 }
      $s = [Security.Cryptography.SHA256]::Create(); $fs = [IO.File]::OpenRead($zip)
      try { $got = ([BitConverter]::ToString($s.ComputeHash($fs)) -replace '-', '').ToLower() } finally { $fs.Close() }
      if ($got -ne $sha) { throw '文件校验不对（没下完整，或被网络篡改）' }
      $done = $true; break
    } catch { $errs += "  $h：$($_.Exception.Message)"; Say "  从 $h 下载没成功，换一个来源" }
  }
  if (-not $done) { throw ("Python 下载失败，多半是网络问题：检查能不能上网，公司网络或代理软件可能拦截了下载，换个网络（比如手机热点）再运行一次。`n" + ($errs -join "`n")) }
  # 进到文件夹里用相对路径解压：tar.exe 对带中文的绝对路径不可靠
  $pi = New-Object Diagnostics.ProcessStartInfo "$sys\tar.exe", '-xzf python.tar.gz'; $pi.WorkingDirectory = $tmp; $pi.UseShellExecute = $false
  $pr = [Diagnostics.Process]::Start($pi); $pr.WaitForExit(); if ($pr.ExitCode -ne 0) { throw '解压失败，可能磁盘满了，或被杀毒软件拦截。' }
  $dst = Join-Path $root 'python'
  if (Test-Path -LiteralPath "$dst\python.exe") { exit 0 }  # 另一个窗口已经装好了
  if (Test-Path -LiteralPath $dst) { Remove-Item -LiteralPath $dst -Recurse -Force }
  for ($i = 0; ; $i++) { try { [IO.Directory]::Move((Join-Path $tmp 'python'), $dst); break } catch { if ($i -ge 20) { throw }; Start-Sleep -Milliseconds 500 } }
  exit 0
} catch { Say "`n【环境还没准备好】`n  $($_.Exception.Message)"; exit 3 }
finally { if ($tmp -and (Test-Path -LiteralPath $tmp)) { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue } }
