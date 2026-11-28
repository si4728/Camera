# 실시간 영상 스크린샷 라벨링

## 사용 순서

1. 대시보드에서 대상 Camera의 **라벨링** 버튼을 누른다.
2. 서버가 그 시점의 최신 Frame을 고정 JPEG로 먼저 저장한다.
3. 미리 정의된 Class를 선택한다.
4. 이미지에서 객체의 왼쪽 위부터 오른쪽 아래까지 드래그해 Box를 만든다.
5. 필요한 경우 마지막 Box 취소, 개별 삭제 또는 전체 삭제를 사용한다.
6. **라벨 저장**을 누르면 JSON 원본 주석과 YOLO TXT가 함께 저장된다.

Class 편집에서는 한 줄에 하나씩 Class 이름을 입력한다. 기본값과 기존 모델 순서는
`0=forklift`, `1=person`, `2=drum`이다. Class 순서는 해당 저장 시점의 YOLO class ID이며, 각 JSON 주석에
그때 사용한 전체 Class 목록을 함께 보존한다. 따라서 이후 Class 목록을 바꾸더라도
과거 주석을 이름 기준으로 다시 매핑할 수 있다.

## 저장 위치

기본 Root는 `data/labeling`이다.

- `images/<capture-id>.jpg`: 버튼을 누른 시점의 원본 스크린샷
- `annotations/<capture-id>.json`: Camera, Frame, Class 목록과 정규화 Box 좌표
- `labels/<capture-id>.txt`: YOLO 형식 라벨
- `classes.json`: 사용자가 편집한 현재 Class 목록

스크린샷은 버튼을 누를 때 즉시 저장되며, 아직 라벨을 저장하지 않은 자료는 JSON의
`review_status`가 `pending`이다. 라벨 저장 후에는 `labeled`로 변경된다.

## API

- `GET /api/v1/labeling/classes`: 현재 Class 목록
- `PUT /api/v1/labeling/classes`: Class 목록 변경
- `POST /api/v1/cameras/{camera-id}/labeling/captures`: 최신 Frame 고정 저장
- `GET /api/v1/labeling/captures/{capture-id}`: 주석 정보
- `GET /api/v1/labeling/captures/{capture-id}/image`: 저장 이미지
- `PUT /api/v1/labeling/captures/{capture-id}/annotations`: Box 저장 및 YOLO 변환

모든 Box 좌표는 이미지 너비와 높이에 대한 `0..1` 정규화 좌표다. 한 이미지에는
최대 500개 Box, Class 목록에는 최대 100개 항목을 저장할 수 있다.

## 운영 화면 추가 학습

대시보드 하단의 **기존 가중치 추가 학습**에서 Epoch, Batch, Image size와 Device를
선택하고 작업을 시작한다. 조건은 다음과 같다.

- `라벨 저장`까지 완료된 이미지가 최소 5장이어야 한다.
- 기존 2-class Weight와 의미를 맞추기 위해 Class 0과 1은 각각 `forklift`,
  `person`이어야 한다. `drum` 및 사용자 Class는 그 뒤에 추가한다.
- 시작 Weight는
  `training/cpu/runs/person_forklift_combined/weights/best.pt`다.
- Device `자동 GPU/CPU`는 CUDA 사용 가능 시 GPU 0, 아니면 CPU를 선택한다.
- 실행 시점의 이미지·JSON Box·Class 목록을 작업 전용 Dataset으로 복사하며,
  80% train/20% validation으로 결정론적으로 분리한다.
- 학습은 별도 Process로 실행된다. 운영 서버가 학습 완료를 기다리며 멈추지는 않지만
  같은 장비의 CPU/GPU·메모리 부하는 증가한다.

결과는 `training/incremental/jobs/<job-id>` 아래에 저장된다. `candidate.onnx`, 학습
로그, Dataset Snapshot, `best.pt`와 평가 보고서를 포함한다. 후보 모델은 현재 운영
모델을 자동으로 덮어쓰지 않는다. 정확도 및 현장 오검출 검증 후 별도 배포해야 한다.
