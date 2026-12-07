$ErrorActionPreference = 'Continue'
$inf = Join-Path $PSScriptRoot 'extracted\groups\DDPU_Win10_64_Usb_Driver\sonyddpu.inf'
$log = Join-Path $PSScriptRoot 'install_driver.log'

$out = & pnputil.exe /add-driver $inf /install 2>&1
$code = $LASTEXITCODE
@(
  "Timestamp: $(Get-Date -Format 'o')"
  "INF: $inf"
  "ExitCode: $code"
  "--- Output ---"
  $out
) | Out-File -FilePath $log -Encoding utf8
exit $code
