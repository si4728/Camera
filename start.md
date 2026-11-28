# 웹 UI 시작 방법

## 1. 서버 실행

PowerShell을 열고 프로젝트 폴더에서 실행합니다.

```powershell
cd C:\access\Camera\ai-edge-server
.\scripts\start_analysis.cmd
```

실행 중에는 PowerShell 창을 열어 둡니다. 서버를 종료하려면 `Ctrl+C`를 누릅니다.

## 2. 웹 UI 열기

브라우저에서 다음 주소를 엽니다.

<http://127.0.0.1:8080>

## 3. Camera 1 사용

기본 설정에서 Camera 1(`camera1`)은 활성화돼 있습니다. 웹 UI에서 Camera 1 카드를 확인하고 영상이 표시되는지 확인합니다.

영상이 나오지 않으면 [config/cameras.json](config/cameras.json)의 `camera1` 항목에서 `stream_url`이 실제 카메라의 HTTP MJPEG 또는 RTSP 스트림 주소와 일치하는지 확인합니다. 설정을 변경했다면 서버를 종료한 뒤 다시 실행합니다.

카메라 주소에 인증정보가 포함된 경우 파일이나 채팅에 공유하지 마세요.

## 참고: 데모 실행

아래 명령은 웹 UI가 아니라 합성 영상으로 약 3초간 실행하는 콘솔 데모입니다.

```powershell
cd C:\access\Camera\ai-edge-server
..\Scripts\python.exe -m edge_vision --demo --seconds 3
```
