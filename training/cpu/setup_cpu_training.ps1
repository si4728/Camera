$trainingDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$setup = Join-Path $trainingDir "setup_training.ps1"
& $setup -Device Cpu
