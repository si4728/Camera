# GPU(CUDA/cuDNN)를 사용하는 비전 AI 파이프라인(onnxruntime-gpu, PaddleOCR)을 위해
# NVIDIA CUDA 베이스 이미지를 사용한다(python:slim에는 CUDA/cuDNN이 전혀 없음).
# 로컬 개발(Windows)에서 onnxruntime-gpu==1.23.2를 CUDA 12.8 기준으로 맞췄던 것과
# 동일한 조합을 유지하기 위해 12.8 계열을 사용한다.
FROM nvidia/cuda:12.8.0-runtime-ubuntu22.04

# libgl1/libglib2.0-0: opencv-python이 필요로 하는 시스템 라이브러리(창 없는
# 서버 환경에서도 필요). ffmpeg: 영상 디코딩/스트림 처리에 필요할 수 있음.
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3.11 python3.11-venv python3-pip \
    ca-certificates tzdata \
    libgl1 libglib2.0-0 ffmpeg \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv==0.8.17

WORKDIR /app

# 의존성만 먼저 복사해 레이어 캐싱 활용 (코드 변경 시 재설치 방지)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY app ./app
COPY alembic.ini ./
COPY alembic ./alembic

ENV PATH="/app/.venv/bin:${PATH}"
# torch가 로드하는 CUDA/cuDNN dll을 onnxruntime이 재사용하도록 하는 설정은
# app/main.py(파이썬 코드) 쪽에서 이미 처리함(import torch를 onnxruntime보다
# 먼저 두고 onnxruntime.preload_dlls() 호출) - 여기서는 별도 조치 불필요.

EXPOSE 8000

CMD ["uv", "run", "--no-dev", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
