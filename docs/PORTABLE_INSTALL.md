# 다른 Windows PC에 설치하기

이 ZIP에는 서버 소스, 설정, 테스트, 실행에 필요한 ONNX 모델 및 학습용 스크립트가 포함되어 있습니다. 녹화 영상, 데이터셋, 분석 결과와 캐시는 용량이 커서 포함하지 않았습니다.

## 사전 준비

- Python 3.11 이상 (현재 개발 환경과 동일한 실행 환경을 원하면 Python 3.14.6 권장)
- FFmpeg 및 FFprobe 설치 후 두 명령을 PATH에서 실행할 수 있도록 설정

## 설치

1. ZIP을 원하는 폴더에 풀고 PowerShell에서 해당 폴더로 이동합니다.
2. 가상 환경을 만들고 프로젝트와 런타임 의존성을 설치합니다.

   ```powershell
   py -3.14 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install --upgrade pip
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

   Python 3.14가 설치되어 있지 않다면 `py -3.14`를 설치한 버전에 맞게 변경합니다.

3. 테스트와 데모로 설치를 확인합니다.

   ```powershell
   .\.venv\Scripts\python.exe -m unittest discover -s tests -v
   .\.venv\Scripts\python.exe -m edge_vision --demo --seconds 3
   ```

4. 실제 카메라 서버를 실행합니다.

   ```powershell
   $env:EDGE_CAMERA1_URL = '<camera-url>'
   .\.venv\Scripts\python.exe -m edge_vision.server
   ```

   브라우저에서 `http://127.0.0.1:8080`을 엽니다. 카메라 주소는 새 PC의 네트워크 환경에 맞게 지정하세요. 인증정보가 포함된 URL을 소스나 설정 파일에 저장하지 마세요.

## 참고

- `requirements.txt`에는 개발 가상환경의 설치 패키지와 버전이 기록되어 있습니다. 프로젝트 기본 의존성은 `pyproject.toml`에도 정의되어 있습니다.
- RTSP 스트림에는 FFmpeg/FFprobe가 필요합니다. HTTP MJPEG 연결에는 FFmpeg가 필요하지 않습니다.
- 라벨링 이미지, 녹화 영상 및 이벤트 데이터는 실행 중 `data` 아래에 생성됩니다.
- 학습 스크립트와 기본 학습 모델 파일은 포함되어 있지만 데이터셋과 학습용 가상 환경은 포함되지 않았습니다. 학습을 하려면 데이터와 학습용 의존성을 별도로 준비해야 합니다.
