# Automatic GPU/CPU forklift/person training

This folder is isolated from the edge server runtime. It automatically uses an
available NVIDIA CUDA GPU and otherwise falls back to CPU. It converts the verified
COCO dataset to normalized YOLO labels, fine-tunes a small pretrained detector
on CPU, evaluates `test`, and exports a raw-output ONNX model compatible with
the server's `YoloObjectDetector`.

## 1. Create the isolated training environment

From `C:\access\Camera\ai-edge-server` in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\training\cpu\setup_training.ps1
```

`setup_training.ps1` detects `nvidia-smi`: NVIDIA systems receive the CUDA 13.0
PyTorch build and other systems receive the CPU build. Override when necessary:

```powershell
powershell -ExecutionPolicy Bypass -File .\training\cpu\setup_training.ps1 -Device Cuda
powershell -ExecutionPolicy Bypass -File .\training\cpu\setup_training.ps1 -Device Cpu
```

## 2. Validate the runtime and all 421 images without training

```powershell
.\training\cpu\.venv-cpu\Scripts\python.exe .\training\cpu\train_cpu.py --check-only
```

## 3. Train, test, and export on CPU

```powershell
.\training\cpu\.venv-cpu\Scripts\python.exe .\training\cpu\train_cpu.py
```

Train with the combined Hugging Face + Roboflow dataset. The original 42-image
test split and the sequence-isolated Roboflow external test split are both
evaluated automatically:

```powershell
.\training\cpu\.venv-cpu\Scripts\python.exe .\training\cpu\train_cpu.py `
  --data-yaml .\datasets\person_forklift_combined\dataset.yaml `
  --name person_forklift_combined `
  --deploy-output .\models\person_forklift_combined.onnx
```

The trainer prints the selected `cuda:0` or `cpu` device before it starts.
Defaults are deliberately conservative so they also work on Windows CPU: 30 epochs,
320-pixel input, batch 4, data-loader workers 0, AMP off, and the first 10
layers frozen. Checkpoints and plots are written below `training/cpu/runs`.
The exported deployment model is `models/person_forklift_cpu.onnx`.

For a faster functional run:

```powershell
.\training\cpu\.venv-cpu\Scripts\python.exe .\training\cpu\train_cpu.py --epochs 1 --batch 2 --name smoke
```

If memory is insufficient, reduce `--batch` to 2 or 1. To train every layer,
use `--freeze 0`; this is slower. Existing deployment ONNX files are protected
unless `--overwrite` is supplied.

To override automatic device selection:

```powershell
.\training\cpu\.venv-cpu\Scripts\python.exe .\training\cpu\train_cpu.py --device cpu
.\training\cpu\.venv-cpu\Scripts\python.exe .\training\cpu\train_cpu.py --device cuda:0
```

## 4. Run the server with the trained two-class model

```powershell
C:\access\Camera\Scripts\python.exe -m edge_vision.server `
  --camera-url "YOUR_CAMERA_URL" `
  --object-model .\models\person_forklift_cpu.onnx `
  --object-classes forklift,person `
  --object-input-size 320
```

The training framework and pretrained weights have their own license terms.
Review the current Ultralytics licensing terms before commercial distribution.
