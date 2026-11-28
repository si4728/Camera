# Forklift + Person dataset

Source: [keremberke/forklift-object-detection](https://huggingface.co/datasets/keremberke/forklift-object-detection)

- License: CC BY 4.0
- Downloaded: 2026-09-30
- Format: COCO object detection
- Classes: `forklift` (source category ID 0), `person` (source category ID 1)
- Total: 421 images, 873 annotations

| Split | Images | Forklift | Person | Total boxes |
|---|---:|---:|---:|---:|
| train | 295 | 319 | 296 | 615 |
| valid | 84 | 96 | 75 | 171 |
| test | 42 | 43 | 44 | 87 |

The downloaded archives and expanded images are local build inputs and are
excluded from Git. Prepare or revalidate the YOLOX layout from the project root:

```powershell
C:\access\Camera\Scripts\python.exe scripts\prepare_forklift_dataset.py
```

The output is written to `datasets/person_forklift` with `train2017`,
`val2017`, `test2017`, and `annotations` directories. The source annotations
are preserved without remapping category IDs.

Archive SHA-256 checksums:

- `train.zip`: `BF5C3364B39160D4D212A454B9A7689F8B89E81EAB3EA3DA50031C4E7BF92FE0`
- `valid.zip`: `0F8013A437DC85E8F218B252CE8CFFA32B2724C8021CF6B983FEBD3A9145D53F`
- `test.zip`: `9BAACE711B989E84C731FA3B3E2B45F8A636880D475C2C2D6B91B8CDFF803CBE`

This dataset prepares training inputs; it does not make the existing COCO
YOLOX-Tiny ONNX model detect forklifts. A two-class checkpoint must be trained,
exported to ONNX, evaluated on `test2017`, and then selected by the server.

## Combined Roboflow v2 dataset

Roboflow source: [forklift-uo0vm v2](https://universe.roboflow.com/forklift-4ulnu/forklift-uo0vm/dataset/2)

- License reported by the source: Public Domain
- Roboflow images: 6,375
- Combined images: 6,796
- Classes after name-based remapping: `forklift=0`, `person=1`
- Exact SHA-256 duplicates found: 0

The Roboflow export contains consecutive frames from seven CCTV videos. Its
original random image split placed frames from every video in train, valid, and
test. The merge script therefore groups by the source-video name and assigns
whole videos to one split, preventing adjacent frames from leaking across
training and evaluation.

| Combined split | Images | Boxes | Purpose |
|---|---:|---:|---|
| train | 4,730 | 8,990 | Hugging Face train + sequence-grouped Roboflow train |
| val | 1,357 | 2,611 | Hugging Face validation + complete Roboflow sequences |
| test | 42 | 87 | Original Hugging Face locked test |
| external_test | 667 | 949 | One complete, unseen Roboflow CCTV sequence |

Rebuild the combined dataset from the extracted sources with:

```powershell
.\training\cpu\.venv-cpu\Scripts\python.exe .\training\cpu\merge_yolo_datasets.py
```
