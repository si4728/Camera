param(
    [ValidateSet("Auto", "Cpu", "Cuda")]
    [string]$Device = "Auto",
    [ValidateSet("cu126", "cu130", "cu132")]
    [string]$CudaVersion = "cu130"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$trainingDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$venvDir = Join-Path $trainingDir ".venv-cpu"
$python = Join-Path $venvDir "Scripts\python.exe"

if ($Device -eq "Auto") {
    $Device = if (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue) { "Cuda" } else { "Cpu" }
}

if (-not (Test-Path $python)) {
    py -3.14 -m venv $venvDir
}

$torchIndex = if ($Device -eq "Cuda") {
    "https://download.pytorch.org/whl/$CudaVersion"
} else {
    "https://download.pytorch.org/whl/cpu"
}

Write-Host "Installing the $Device PyTorch runtime from $torchIndex"
& $python -m pip install --upgrade pip
& $python -m pip install --upgrade --force-reinstall --index-url $torchIndex `
    "torch==2.14.0" "torchvision==0.29.0"
& $python -m pip install --upgrade "ultralytics==8.4.167" "onnx>=1.19,<2"
& $python -c "import torch, ultralytics; print('torch', torch.__version__, 'ultralytics', ultralytics.__version__, 'cuda', torch.cuda.is_available(), 'gpu', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none')"

if ($Device -eq "Cuda") {
    $cudaCheck = & $python -c "import torch; raise SystemExit(0 if torch.cuda.is_available() else 1)"
    if ($LASTEXITCODE -ne 0) {
        throw "CUDA PyTorch was installed but no usable NVIDIA CUDA device was detected."
    }
}

Write-Host "Training environment ready: $python"
