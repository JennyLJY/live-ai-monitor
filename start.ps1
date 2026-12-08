param(
  [double]$Minutes = 0,
  [ValidateSet('tiny','base','small','medium')]
  [string]$Model = 'small',
  [string]$Role = '唱歌才艺/聊天/PK直播间',
  [string]$Wav = ''
)

$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $root '.venv\Scripts\python.exe'
$script = Join-Path $root 'monitor.py'

$argsList = @($script, '--model', $Model, '--role', $Role)
if ($Minutes -gt 0) { $argsList += @('--minutes', $Minutes) }
if ($Wav -ne '') { $argsList += @('--wav', $Wav) }

& $py @argsList
